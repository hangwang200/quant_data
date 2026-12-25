"""可转债数据：发行列表、F10 基本信息、每日价格与估值、当前强赎状态。

东方财富 push2 行情接口容易被限流，这里只用 datacenter 与集思录接口。逐只抓取，已退市的只抓一次，可中断重跑。
"""
from __future__ import annotations

import datetime as dt
import logging
import re
import time

import akshare as ak
import pandas as pd

from backend.db.conn import log_etl, query_df, upsert_df
from backend.etl.akshare_src import to_bs_code

log = logging.getLogger("etl")


def _date(s):
    return pd.to_datetime(s, errors="coerce").dt.date


def universe() -> pd.DataFrame:
    """2017 年以来上市过的全部转债（含已退市）。"""
    ths = ak.bond_cb_list_ths()
    ths["ld"] = pd.to_datetime(ths["上市日期"], errors="coerce")
    ths = ths[ths.ld.notna() & (ths.ld <= pd.Timestamp.today())]
    return pd.DataFrame({
        "code": ths["债券代码"].astype(str), "name": ths["债券简称"], "stock_code": ths["正股代码"].map(to_bs_code),
        "stock_name": ths["正股简称"], "listing_date": ths.ld.dt.date,
        "maturity_date": _date(ths["到期时间"]), "issue_size": pd.to_numeric(ths["实际发行量"], errors="coerce")})


def sync_basic() -> int:
    u = universe()
    have = query_df("SELECT code FROM cb_basic WHERE rating IS NOT NULL OR delist_date IS NOT NULL")
    todo = u[~u.code.isin(set(have.code))]
    rows = []
    for k, r in enumerate(todo.itertuples(), 1):
        info = {}
        try:
            x = ak.bond_cb_info_em(symbol=r.code)
            info = x.iloc[0].to_dict() if len(x) else {}
        except Exception as e:  # noqa: BLE001
            log.warning("cb info %s: %r", r.code, e)
        rows.append({"code": r.code, "name": r.name, "stock_code": r.stock_code, "stock_name": r.stock_name,
                     "listing_date": r.listing_date,
                     "delist_date": pd.to_datetime(info.get("DELIST_DATE"), errors="coerce"),
                     "maturity_date": pd.to_datetime(info.get("EXPIRE_DATE"), errors="coerce") if info.get("EXPIRE_DATE")
                     else r.maturity_date,
                     "rating": info.get("RATING"),
                     "issue_size": pd.to_numeric(info.get("ACTUAL_ISSUE_SCALE"), errors="coerce"),
                     "coupon_text": info.get("INTEREST_RATE_EXPLAIN")})
        if k % 50 == 0 or k == len(todo):
            df = pd.DataFrame(rows)
            for c in ("delist_date", "maturity_date"):
                df[c] = pd.to_datetime(df[c], errors="coerce").dt.date
            upsert_df("cb_basic", df, ["code"])
            rows.clear()
            log.info("cb basic %d/%d", k, len(todo))
        time.sleep(0.3)
    # 发行列表里有、但 F10 没取到的，至少保留基础字段
    missing = u[~u.code.isin(set(query_df("SELECT code FROM cb_basic").code))]
    if len(missing):
        upsert_df("cb_basic", missing.assign(delist_date=None, rating=None, coupon_text=None), ["code"])
    return len(todo)


def fetch_daily(code: str) -> pd.DataFrame:
    d = ak.bond_cb_value_analysis_em(symbol=code)
    return pd.DataFrame({
        "code": code, "date": _date(d["日期"]), "close": pd.to_numeric(d["收盘价"]),
        "pure_value": pd.to_numeric(d["纯债价值"]), "conv_value": pd.to_numeric(d["转股价值"]),
        "premium": pd.to_numeric(d["转股溢价率"]), "pure_premium": pd.to_numeric(d["纯债溢价率"])}).dropna(subset=["date"])


def sync_daily(refresh_live: bool = True) -> int:
    """没抓过的全抓；仍在交易的（未退市且未到期）每次刷新。连续 8 只失败即停，避免限流时硬撞。"""
    b = query_df("""SELECT b.code, b.delist_date, b.maturity_date, (SELECT max(date) FROM cb_daily d WHERE d.code = b.code) last
                    FROM cb_basic b ORDER BY b.code""")
    today = pd.Timestamp.today().normalize()
    live = b.delist_date.isna() & (b.maturity_date.isna() | (pd.to_datetime(b.maturity_date) >= today))
    todo = b[b["last"].isna() | (live & refresh_live)]
    log.info("cb daily: %d bonds", len(todo))
    n = failed = 0
    for k, r in enumerate(todo.itertuples(), 1):
        try:
            n += upsert_df("cb_daily", fetch_daily(r.code), ["code", "date"])
            failed = 0
        except Exception as e:  # noqa: BLE001
            failed += 1
            log.warning("cb daily %s: %r", r.code, e)
            if failed >= 8:
                raise ConnectionError(f"连续 {failed} 只失败，可能被限流；已写入 {n} 行，稍后重跑续抓") from e
        if k % 50 == 0:
            log.info("cb daily %d/%d", k, len(todo))
        time.sleep(0.3)
    return n


def sync_live() -> int:
    d = ak.bond_cb_redeem_jsl()
    clean = lambda s: re.sub(r"<[^>]+>", " ", str(s)).replace("\n", " ").strip() if pd.notna(s) else None  # noqa: E731
    out = pd.DataFrame({
        "code": d["代码"].astype(str), "name": d["名称"], "price": d["现价"], "stock_code": d["正股代码"].map(to_bs_code),
        "stock_name": d["正股名称"], "issue_size": d["规模"], "size_left": d["剩余规模"],
        "conv_start": _date(d["转股起始日"]), "last_trade": _date(d["最后交易日"]), "maturity_date": _date(d["到期日"]),
        "conv_price": d["转股价"], "trigger_ratio": d["强赎触发比"], "trigger_price": d["强赎触发价"],
        "stock_price": d["正股价"], "redeem_price": d["强赎价"], "count_text": d["强赎天计数"].map(clean),
        "redeem_status": d["强赎状态"].map(lambda s: (s or "").strip() if isinstance(s, str) else ""),
        "redeem_clause": d["强赎条款"].map(clean)})
    from backend.db.conn import connect
    with connect(read_only=False) as con:
        con.execute("DELETE FROM cb_live")
    return upsert_df("cb_live", out, ["code"])


def sync_cb():
    errors = []
    for name, job in (("live", sync_live), ("basic", sync_basic), ("daily", sync_daily)):
        try:
            log.info("cb %s: %s", name, job())
        except Exception as e:  # noqa: BLE001
            errors.append(f"{name}: {e!r}"[:200])
            log.warning("cb %s failed: %r", name, e)
    log_etl("cb", "ok" if not errors else "partial", "; ".join(errors))
