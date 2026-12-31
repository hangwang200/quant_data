"""用户自己录入的内容：关注列表（标签、手动打分）、公司笔记、选股器保存的条件（股票池）。

存 data/user.db（SQLite），不放进行情库：quant.duckdb / us.duckdb 会被 `hf_data.py download` 整个覆盖。
A 股和美股共用一个文件，用 market 列区分。
"""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
from contextlib import contextmanager

from backend import config
from backend.market import market_of

# 建表之后新增的列：已有的 user.db 打开时补上
_NEW_COLUMNS = {"val_manual_pb": "REAL",   # 按 PB 看时的手动估值分
                "val_metric": "TEXT",      # 这家公司固定用 pe_ttm / pb；空 = 跟随看板
                "fair_pe": "REAL",         # 手动设定的合理 PE；空 = 用同行业整体 PE
                "fair_pb": "REAL"}         # 手动设定的合理 PB
WATCH_FIELDS = ("tags", "val_manual", "val_manual_pb", "val_metric", "biz_manual", "fair_pe", "fair_pb")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS watch (
    code       TEXT PRIMARY KEY,
    market     TEXT NOT NULL,
    tags       TEXT NOT NULL DEFAULT '[]',   -- JSON 字符串数组
    val_manual REAL,                         -- 按 PE 看时的手动估值分 0 便宜 - 100 贵；空 = 用自动分
    biz_manual REAL,                         -- 手动生意模式分 0 坏 - 100 好；空 = 用自动分
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS note (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    code       TEXT NOT NULL,
    market     TEXT NOT NULL,
    content    TEXT NOT NULL,
    created_at TEXT NOT NULL,                -- 本地时间 YYYY-MM-DD HH:MM:SS
    updated_at TEXT                          -- 最近一次修改；未改过为空
);
CREATE INDEX IF NOT EXISTS note_code ON note (code);
CREATE TABLE IF NOT EXISTS pool (
    pool_id    TEXT PRIMARY KEY,
    market     TEXT NOT NULL,
    name       TEXT NOT NULL,
    rules      TEXT NOT NULL,                -- JSON：过滤条件、行业、公式、排序、前几只、打分权重
    created_at TEXT NOT NULL
);
-- 一次性迁移的标记：各市场行情库里旧的 stock_pool 是否已导入
CREATE TABLE IF NOT EXISTS migrated (key TEXT PRIMARY KEY, at TEXT NOT NULL);
"""


def _now() -> str:
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")


@contextmanager
def _connect():
    con = sqlite3.connect(config.USER_DB_PATH, timeout=10)
    con.row_factory = sqlite3.Row
    try:
        con.executescript(_SCHEMA)
        have = {r["name"] for r in con.execute("PRAGMA table_info(watch)")}
        for col, typ in _NEW_COLUMNS.items():
            if col not in have:
                con.execute(f"ALTER TABLE watch ADD COLUMN {col} {typ}")
        with con:  # 正常结束提交，出错回滚
            yield con
    finally:
        con.close()


def clean_tags(tags: list[str]) -> list[str]:
    """去首尾空格、去空、去重，保持原顺序。"""
    return list(dict.fromkeys(t.strip() for t in tags if t.strip()))


def _watch_row(r: sqlite3.Row) -> dict:
    return dict(r) | {"tags": json.loads(r["tags"])}


def list_watch(market: str | None = None) -> list[dict]:
    with _connect() as con:
        rows = con.execute("SELECT * FROM watch WHERE ? IS NULL OR market = ? ORDER BY created_at DESC, code",
                           [market, market]).fetchall()
    return [_watch_row(r) for r in rows]


def save_watch(code: str, changes: dict) -> dict:
    """加关注；已关注时只更新 changes 里出现的字段（见 WATCH_FIELDS）。"""
    fields = {k: changes[k] for k in WATCH_FIELDS if k in changes}
    if "tags" in fields:
        fields["tags"] = json.dumps(clean_tags(fields["tags"] or []), ensure_ascii=False)
    with _connect() as con:
        con.execute("INSERT OR IGNORE INTO watch (code, market, created_at) VALUES (?, ?, ?)",
                    [code, market_of(code), _now()])
        for k, v in fields.items():  # k 只会是 WATCH_FIELDS 里的固定列名
            con.execute(f"UPDATE watch SET {k} = ? WHERE code = ?", [v, code])
        return _watch_row(con.execute("SELECT * FROM watch WHERE code = ?", [code]).fetchone())


def delete_watch(code: str) -> None:
    """取消关注，连同标签和手动打分；笔记保留。"""
    with _connect() as con:
        con.execute("DELETE FROM watch WHERE code = ?", [code])


def list_notes(market: str | None = None, code: str | None = None) -> list[dict]:
    with _connect() as con:
        rows = con.execute("""SELECT * FROM note WHERE (? IS NULL OR market = ?) AND (? IS NULL OR code = ?)
                              ORDER BY created_at DESC, id DESC""", [market, market, code, code]).fetchall()
    return [dict(r) for r in rows]


def add_note(code: str, content: str) -> dict:
    with _connect() as con:
        cur = con.execute("INSERT INTO note (code, market, content, created_at) VALUES (?, ?, ?, ?)",
                          [code, market_of(code), content, _now()])
        return dict(con.execute("SELECT * FROM note WHERE id = ?", [cur.lastrowid]).fetchone())


def update_note(note_id: int, content: str) -> dict | None:
    with _connect() as con:
        con.execute("UPDATE note SET content = ?, updated_at = ? WHERE id = ?", [content, _now(), note_id])
        r = con.execute("SELECT * FROM note WHERE id = ?", [note_id]).fetchone()
    return dict(r) if r else None


def delete_note(note_id: int) -> bool:
    with _connect() as con:
        return con.execute("DELETE FROM note WHERE id = ?", [note_id]).rowcount > 0


# ---------------- 股票池（选股器保存的条件） ----------------
def _pool_row(r: sqlite3.Row) -> dict:
    return dict(r) | {"rules": json.loads(r["rules"])}


def list_pools(market: str) -> list[dict]:
    with _connect() as con:
        rows = con.execute("SELECT * FROM pool WHERE market = ? ORDER BY created_at DESC, pool_id", [market]).fetchall()
    return [_pool_row(r) for r in rows]


def get_pool(pool_id: str) -> dict | None:
    with _connect() as con:
        r = con.execute("SELECT * FROM pool WHERE pool_id = ?", [pool_id]).fetchone()
    return _pool_row(r) if r else None


def add_pool(pool_id: str, market: str, name: str, rules: dict) -> None:
    with _connect() as con:
        con.execute("INSERT INTO pool (pool_id, market, name, rules, created_at) VALUES (?, ?, ?, ?, ?)",
                    [pool_id, market, name, json.dumps(rules, ensure_ascii=False), _now()])


def delete_pool(pool_id: str) -> bool:
    with _connect() as con:
        return con.execute("DELETE FROM pool WHERE pool_id = ?", [pool_id]).rowcount > 0


def import_pools_once(market: str, load_old) -> int:
    """把行情库里旧的 stock_pool 导入一次（每个市场一次）。之后删掉的不会因重新下载行情库而回来。
    load_old() -> [{pool_id, name, rules(JSON 字符串或 dict), created_at}]。返回导入条数。"""
    key = f"pools:{market}"
    with _connect() as con:
        if con.execute("SELECT 1 FROM migrated WHERE key = ?", [key]).fetchone():
            return 0
    rows = load_old()
    with _connect() as con:
        n = 0
        for r in rows:
            rules = r["rules"] if isinstance(r["rules"], str) else json.dumps(r["rules"], ensure_ascii=False)
            n += con.execute("INSERT OR IGNORE INTO pool (pool_id, market, name, rules, created_at) VALUES (?, ?, ?, ?, ?)",
                             [r["pool_id"], market, r["name"] or "", rules, str(r["created_at"])[:19]]).rowcount
        con.execute("INSERT OR IGNORE INTO migrated (key, at) VALUES (?, ?)", [key, _now()])
    return n
