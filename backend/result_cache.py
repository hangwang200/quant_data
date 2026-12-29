"""分析结果缓存（data/cache.db）：重启服务后仍在，可随时删除，不含任何用户录入的内容。

每个请求只留最近一次结果，并记下算它时的数据版本和代码版本：
- 数据版本一致：直接返回。
- 数据已更新：调用方允许时先返回旧结果（stale），由前端随后请求重算；不允许则直接重算。
- 计算代码改过：旧结果的结构或口径可能不同，一律不用。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass

import orjson

from backend import config

KEEP = 500
_CODE_FILES = ("analysis.py", "factor_diag.py", "formula.py", "fin_deciles.py", "backtest/universe.py", "backtest/engine.py",
               "backtest/attribution.py")
_locks: dict[str, threading.Lock] = {}
_guard = threading.Lock()


@dataclass
class Result:
    body: bytes
    at: str
    stale: bool


def _code_version() -> str:
    h = hashlib.sha256()
    for f in _CODE_FILES:
        h.update((config.ROOT / "backend" / f).read_bytes())
    return h.hexdigest()[:16]


CODE_VERSION = _code_version()


@contextmanager
def _connect():
    con = sqlite3.connect(config.CACHE_DB_PATH, timeout=10)
    try:
        con.execute("CREATE TABLE IF NOT EXISTS result (req TEXT PRIMARY KEY, version TEXT, code TEXT, at TEXT, used TEXT, body BLOB)")
        with con:
            yield con
    finally:
        con.close()


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def _load(req: str, version: str, allow_stale: bool) -> Result | None:
    try:
        with _connect() as con:
            r = con.execute("SELECT version, at, body FROM result WHERE req = ? AND code = ?", [req, CODE_VERSION]).fetchone()
            if r is None or (r[0] != version and not allow_stale):
                return None
            con.execute("UPDATE result SET used = ? WHERE req = ?", [_now(), req])
        return Result(r[2], r[1], r[0] != version)
    except sqlite3.Error:   # 缓存坏了不该影响使用
        return None


def _save(req: str, version: str, r: Result) -> None:
    try:
        with _connect() as con:
            con.execute("INSERT OR REPLACE INTO result VALUES (?, ?, ?, ?, ?, ?)", [req, version, CODE_VERSION, r.at, r.at, r.body])
            con.execute("DELETE FROM result WHERE req NOT IN (SELECT req FROM result ORDER BY used DESC LIMIT ?)", [KEEP])
    except sqlite3.Error:
        pass


def cached(req: str, version: str, compute, allow_stale: bool = False) -> Result:
    """compute 的返回值须能转成 JSON。同一请求同时进来时只算一次。"""
    hit = _load(req, version, allow_stale)
    if hit:
        return hit
    with _guard:
        lock = _locks.setdefault(req, threading.Lock())
    with lock:
        hit = _load(req, version, False)
        if hit:
            return hit
        r = Result(orjson.dumps(compute(), option=orjson.OPT_SERIALIZE_NUMPY, default=str), _now(), False)
        _save(req, version, r)
        return r
