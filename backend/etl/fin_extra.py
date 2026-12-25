"""补充财务字段：按报告期一次拉全市场的资产负债表 + 现金流量表（东方财富 datacenter，每期约 30 个请求）。"""
from __future__ import annotations

import datetime as dt
import logging
import time

import pandas as pd
import requests

from backend.config import FIN_START_YEAR
from backend.db.conn import connect, log_etl, query_df, upsert_df
from backend.etl import akshare_src

log = logging.getLogger("etl")
URL = "https://datacenter.eastmoney.com/securities/api/data/v1/get"
BAL = {"INVENTORY": "inventory", "ACCOUNTS_RECE": "receivable", "TOTAL_OTHER_PAYABLE": "other_payable",
       "OTHER_PAYABLE": "_other_payable_alt", "TAX_PAYABLE": "tax_payable", "OTHER_CURRENT_LIAB": "other_cur_liab",
       "MONETARYFUNDS": "cash", "TRADE_FINASSET": "trade_fin", "SHORT_LOAN": "short_loan",
       "NONCURRENT_LIAB_1YEAR": "due_1y", "SHORT_BOND_PAYABLE": "short_bond", "NOTE_PAYABLE": "note_payable",
       "TOTAL_CURRENT_LIAB": "total_cur_liab"}
INCOME = {"SALE_EXPENSE": "sale_expense"}
CASH = {"TOTAL_OPERATE_OUTFLOW": "op_cash_out", "NETCASH_OPERATE": "op_cash_net", "SALES_SERVICES": "sales_cash"}


def _fetch(report: str, period: dt.date, retries: int = 4) -> pd.DataFrame:
    rows, page, pages = [], 1, 1
    while page <= pages:
        params = {"reportName": report, "columns": "ALL", "pageSize": 500, "pageNumber": page,
                  "sortColumns": "SECUCODE", "sortTypes": 1, "filter": f"(REPORT_DATE='{period.isoformat()}')"}
        for k in range(retries):
            try:
                res = requests.get(URL, params=params, timeout=30).json().get("result")
                break
            except Exception:  # noqa: BLE001
                if k == retries - 1:
                    raise
                time.sleep(2 * (k + 1))
        if not res:
            break
        pages = res["pages"]
        rows += res["data"]
        page += 1
        time.sleep(0.2)
    return pd.DataFrame(rows)


def _code(secucode: str) -> str:
    return akshare_src.to_bs_code(str(secucode).split(".")[0])


def fetch_period(period: dt.date) -> pd.DataFrame:
    bal, cash = _fetch("RPT_F10_FINANCE_GBALANCE", period), _fetch("RPT_F10_FINANCE_GCASHFLOW", period)
    inc = _fetch("RPT_F10_FINANCE_GINCOME", period)
    parts = []
    for df, mp in ((bal, BAL), (cash, CASH), (inc, INCOME)):
        if df.empty:
            continue
        d = df[["SECUCODE", "NOTICE_DATE"] + [c for c in mp if c in df.columns]].rename(columns=mp)
        d["code"] = d.SECUCODE.map(_code)
        d["notice_date"] = pd.to_datetime(d.NOTICE_DATE, errors="coerce").dt.date
        parts.append(d.drop(columns=["SECUCODE", "NOTICE_DATE"]).drop_duplicates("code", keep="last"))
    if not parts:
        return pd.DataFrame()
    out = parts[0]
    for p in parts[1:]:
        out = out.merge(p, on="code", how="outer", suffixes=("", "_c"))
        out["notice_date"] = out.notice_date.combine_first(out.get("notice_date_c"))
        out = out.drop(columns=[c for c in out.columns if c.endswith("_c")])
    if "_other_payable_alt" in out:
        out["other_payable"] = out.get("other_payable", pd.Series(dtype=float)).combine_first(out["_other_payable_alt"])
        out = out.drop(columns="_other_payable_alt")
    dl = akshare_src.deadline(period)
    out["report_date"] = period
    out["effective_date"] = out.notice_date.map(lambda x: min(x, dl) if pd.notna(x) else dl)
    cols = ["code", "report_date", "notice_date", "effective_date", "inventory", "receivable", "other_payable",
            "tax_payable", "other_cur_liab", "op_cash_out", "op_cash_net", "sales_cash",
            "cash", "trade_fin", "short_loan", "due_1y", "short_bond", "note_payable", "total_cur_liab", "sale_expense"]
    for c in cols:
        if c not in out:
            out[c] = None
    return out[cols]


def sync_sale_expense(periods: list[dt.date] | None = None):
    """只补销售费用一列（利润表，每期约 12 个请求）；不动 fin_extra 的其他字段。已有该字段的期跳过。"""
    all_p = periods or akshare_src.report_periods(FIN_START_YEAR)
    if periods is None:
        have = query_df("SELECT report_date, count(sale_expense) n FROM fin_extra GROUP BY 1")
        have = {pd.Timestamp(d).date() for d in have.report_date[have.n > 1000]}
        all_p = [p for p in all_p if p not in have]
    log.info("sale_expense: %d periods", len(all_p))
    errors = []
    for p in all_p:
        try:
            d = _fetch("RPT_F10_FINANCE_GINCOME", p)
            if d.empty or "SALE_EXPENSE" not in d:
                continue
            d = pd.DataFrame({"code": d.SECUCODE.map(_code), "sale_expense": pd.to_numeric(d.SALE_EXPENSE)})
            d = d.dropna().drop_duplicates("code", keep="last").assign(report_date=p)
            with connect(read_only=False) as con:
                con.register("_se", d)
                con.execute("""UPDATE fin_extra t SET sale_expense = s.sale_expense FROM _se s
                               WHERE t.code = s.code AND t.report_date = s.report_date""")
                con.unregister("_se")
            log.info("sale_expense %s: %d rows", p, len(d))
        except Exception as e:  # noqa: BLE001
            errors.append(f"{p}: {e!r}"[:200])
            log.warning("sale_expense %s failed: %r", p, e)
    log_etl("sale_expense", "ok" if not errors else "partial", f"{len(all_p)} periods; " + "; ".join(errors[:3]))


def sync_fin_extra(periods: list[dt.date] | None = None, refresh_recent: int = 2):
    """补齐历史报告期（已有 >1000 行的期跳过，最近 refresh_recent 期总是刷新）。"""
    all_p = periods or akshare_src.report_periods(FIN_START_YEAR)
    if periods is None:
        have = query_df("SELECT report_date, count(*) n FROM fin_extra GROUP BY 1")
        have = {pd.Timestamp(d).date() for d in have.report_date[have.n > 1000]}
        recent = set(all_p[-refresh_recent:])
        all_p = [p for p in all_p if p not in have or p in recent]
    log.info("fin_extra: %d periods", len(all_p))
    errors = []
    for p in all_p:
        try:
            n = upsert_df("fin_extra", fetch_period(p), ["code", "report_date"])
            log.info("fin_extra %s: %d rows", p, n)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{p}: {e!r}"[:200])
            log.warning("fin_extra %s failed: %r", p, e)
    log_etl("fin_extra", "ok" if not errors else "partial", f"{len(all_p)} periods; " + "; ".join(errors[:3]))
