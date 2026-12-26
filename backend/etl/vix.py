"""恐慌指数日线，存入 index_daily：美股 us.VIX（芝加哥期权交易所官网），A 股 cn.QVIX（50ETF 期权波动率，optbbs）。

QVIX 由第三方网站计算，曾长时间停更（2026-11-19 起）；缺的日期在情绪指数里用沪深300 实际波动率代替，见 factors/build.py。
"""
from __future__ import annotations

import io
import logging

import pandas as pd
import requests

from backend.config import PRICE_START
from backend.db.conn import log_etl, upsert_df
from backend.etl.sina_src import _retry
from backend.market import VIX_CODE, current

log = logging.getLogger("etl")
VIX_URL = "https://cdn.cboe.com/api/global/us_indices/daily_prices/VIX_History.csv"


def clean(df: pd.DataFrame, code: str) -> pd.DataFrame:
    """date/open/high/low/close -> index_daily 的列；去掉空值、0 值和重复日期。"""
    d = df[["date", "open", "high", "low", "close"]].copy()
    d["date"] = pd.to_datetime(d["date"], errors="coerce").dt.date
    for c in ("open", "high", "low", "close"):
        d[c] = pd.to_numeric(d[c], errors="coerce")
    d = d[d["date"].notna() & (d["close"] > 0)].drop_duplicates("date", keep="last").sort_values("date")
    d = d.assign(code=code, amount=None, pct_chg=d["close"].pct_change() * 100)
    d = d[d["date"] >= pd.Timestamp(PRICE_START).date()]
    return d[["code", "date", "open", "high", "low", "close", "amount", "pct_chg"]]


def _fetch_us() -> pd.DataFrame:
    r = requests.get(VIX_URL, headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
    r.raise_for_status()
    return pd.read_csv(io.StringIO(r.text)).rename(columns=str.lower)


def _fetch_cn() -> pd.DataFrame:
    import akshare as ak
    return ak.index_option_50etf_qvix()


def sync_vix() -> None:
    """取不到时只记日志：恐慌指数缺失不应中断行情更新。"""
    code = VIX_CODE[current()]
    try:
        df = clean(_retry(_fetch_us if current() == "us" else _fetch_cn), code)
        upsert_df("index_daily", df, ["code", "date"])
        log_etl("vix", "ok", f"{code} 至 {df['date'].iloc[-1]}")
    except Exception as e:  # noqa: BLE001
        log.warning("%s failed: %r", code, e)
        log_etl("vix", "error", f"{code}: {e!r}"[:300])
