"""用户自己录入的内容：关注列表（标签、手动打分）与公司笔记。

存 data/user.db（SQLite），不放进行情库：quant.duckdb / us.duckdb 会被 `hf_data.py download` 整个覆盖。
A 股和美股共用一个文件，用 market 列区分。
"""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
from contextlib import contextmanager

from backend import config

# 建表之后新增的列：已有的 user.db 打开时补上
_NEW_COLUMNS = {"val_manual_pb": "REAL",   # 按 PB 看时的手动估值分
                "val_metric": "TEXT"}      # 这家公司固定用 pe_ttm / pb；空 = 跟随看板
WATCH_FIELDS = ("tags", "val_manual", "val_manual_pb", "val_metric", "biz_manual")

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
"""


def market_of(code: str) -> str:
    return "cn" if code.startswith(("sh.", "sz.", "bj.")) else "us"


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
