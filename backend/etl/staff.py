"""员工人数与人均经营指标（仅 A 股）。

数据源：东方财富 F10 公司概况（RPT_F10_BASIC_ORGINFO.EMP_NUM），只给最新一期员工数，不给年份。
这里把它视为"拉取时已公告的最新年报"的员工数，按 (code, report_year) 存入 staff_count；
每年重新同步一次，历史就逐年积累下来。人均指标 = 该年年报的营收 / 营业利润 / 净利润 ÷ 员工数。
"""
from __future__ import annotations

import datetime as dt
import logging

import pandas as pd
import requests

from backend.db.conn import connect, query_df

log = logging.getLogger(__name__)
_URL = "https://datacenter.eastmoney.com/securities/api/data/v1/get"
_REPORT = "RPT_F10_BASIC_ORGINFO"
TTL_DAYS = 30

# 接入 factor_view 的字段（万元/人），选股器、公式、回测、因子分析都能用；在年报可用日（effective_date）后才生效
STAFF_FIELDS = {
    "revenue_pc":    {"label": "人均营收", "group": "经营", "unit": "万", "better": "high"},
    "op_profit_pc":  {"label": "人均营业利润", "group": "经营", "unit": "万", "better": "high"},
    "net_profit_pc": {"label": "人均净利润", "group": "经营", "unit": "万", "better": "high"},
    # 控股型、委托运营的公司员工极少（如京沪高铁 89 人），人均值偏大，可用员工人数下限排除
    "emp_num":       {"label": "员工人数", "group": "经营", "unit": "人", "better": "high"},
}


def per_capita_sql() -> str:
    return """SELECT s.code, f.effective_date AS avail_date, s.emp_num::DOUBLE AS emp_num,
                     f.revenue / s.emp_num / 1e4 AS revenue_pc,
                     f.op_profit / s.emp_num / 1e4 AS op_profit_pc,
                     f.net_profit / s.emp_num / 1e4 AS net_profit_pc
              FROM staff_count s
              JOIN financial_report f ON f.code = s.code AND f.report_date = make_date(s.report_year, 12, 31)
              WHERE s.emp_num > 0"""


def _to_code(secucode: str) -> str | None:
    """600519.SH -> sh.600519；北交所等不在库内的返回 None。"""
    num, _, ex = str(secucode).partition(".")
    return f"{ex.lower()}.{num}" if ex in ("SH", "SZ") else None


def _latest_annual_year() -> pd.DataFrame:
    """每只股票已公告的最新年报年度。"""
    return query_df("""SELECT code, max(year(report_date)) AS report_year FROM financial_report
                       WHERE month(report_date) = 12 AND coalesce(announce_date, effective_date) <= current_date
                       GROUP BY code""")


def _save(raw: pd.DataFrame) -> int:
    """raw: code, emp_num。按各自最新年报年度写入（同一年度重复同步时覆盖）。"""
    raw = raw.dropna(subset=["code", "emp_num"])
    raw = raw[raw.emp_num > 0]
    df = raw.merge(_latest_annual_year(), on="code", how="inner")
    if df.empty:
        return 0
    df["report_year"] = df.report_year.astype(int)
    df["emp_num"] = df.emp_num.astype("int64")
    df["fetched_at"] = dt.datetime.now()
    with connect(read_only=False) as con:
        con.register("sc_new", df[["code", "report_year", "emp_num", "fetched_at"]])
        con.execute("""DELETE FROM staff_count USING sc_new
                       WHERE staff_count.code = sc_new.code AND staff_count.report_year = sc_new.report_year""")
        con.execute("INSERT INTO staff_count SELECT code, report_year, emp_num, fetched_at FROM sc_new")
    return len(df)


def _fetch(filter_: str | None = None) -> pd.DataFrame:
    rows, page, pages = [], 1, 1
    while page <= pages:
        params = {"reportName": _REPORT, "columns": "SECUCODE,EMP_NUM", "pageSize": 500, "pageNumber": page}
        if filter_:
            params["filter"] = filter_
        r = requests.get(_URL, params=params, timeout=20).json().get("result") or {}
        rows += r.get("data") or []
        pages = r.get("pages") or 0
        page += 1
    df = pd.DataFrame(rows, columns=["SECUCODE", "EMP_NUM"])
    return pd.DataFrame({"code": df.SECUCODE.map(_to_code), "emp_num": pd.to_numeric(df.EMP_NUM, errors="coerce")})


def sync_all() -> int:
    """全市场同步（约 50 页，1 分钟左右）。"""
    df = _fetch()
    known = query_df("SELECT code FROM stock_basic")
    n = _save(df[df.code.isin(known.code)])
    log.info("员工人数：写入 %d 只", n)
    return n


def _ensure(code: str) -> None:
    """单只股票缺数据或过期时按需拉取；失败不报错（沿用旧数据）。"""
    have = query_df("SELECT max(fetched_at) AS t FROM staff_count WHERE code = ?", [code])
    t = have.t.iloc[0]
    if pd.notna(t) and dt.datetime.now() - pd.Timestamp(t).to_pydatetime() < dt.timedelta(days=TTL_DAYS):
        return
    num, ex = code.split(".")[1], code.split(".")[0].upper()
    try:
        _save(_fetch(f'(SECUCODE="{num}.{ex}")'))
    except Exception as e:  # noqa: BLE001
        log.warning("员工人数拉取失败 %s: %s", code, e)


def per_capita(code: str) -> dict:
    """各年人均营收 / 营业利润 / 净利润（元/人），及最新一年在同行业（证监会行业）中的中位数与分位。"""
    _ensure(code)
    rows = query_df("""SELECT s.report_year, s.emp_num, f.revenue, f.op_profit, f.net_profit
                       FROM staff_count s JOIN financial_report f
                         ON f.code = s.code AND f.report_date = make_date(s.report_year, 12, 31)
                       WHERE s.code = ? ORDER BY s.report_year""", [code])
    for c in ("revenue", "op_profit", "net_profit"):
        rows[f"{c}_pc"] = rows[c] / rows.emp_num
    out = {"source": "东方财富 F10 公司概况（员工人数）", "rows": rows.astype(object).where(rows.notna(), None).to_dict("records"), "industry": None}
    if rows.empty:
        return out
    year = int(rows.report_year.iloc[-1])
    peers = query_df("""SELECT s.code, f.revenue / s.emp_num AS revenue_pc, f.op_profit / s.emp_num AS op_profit_pc,
                               f.net_profit / s.emp_num AS net_profit_pc
                        FROM staff_count s
                        JOIN financial_report f ON f.code = s.code AND f.report_date = make_date(s.report_year, 12, 31)
                        JOIN stock_basic b ON b.code = s.code
                        WHERE s.report_year = ? AND b.industry = (SELECT industry FROM stock_basic WHERE code = ?)""",
                     [year, code])
    if len(peers) >= 5:
        me = rows.iloc[-1]
        out["industry"] = {
            "name": query_df("SELECT industry FROM stock_basic WHERE code = ?", [code]).industry.iloc[0],
            "year": year, "n": len(peers),
            **{f"{c}_median": float(peers[c].median()) for c in ("revenue_pc", "op_profit_pc", "net_profit_pc")},
            **{f"{c}_pctile": float((peers[c] < me[c]).mean() * 100) for c in ("revenue_pc", "op_profit_pc", "net_profit_pc")},
        }
    return out
