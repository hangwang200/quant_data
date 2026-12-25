"""ST 看板的补充数据：只拉当前 ST 股票的扣非净利润、审计意见和公告标题（东方财富，约 2 分钟）。"""
from __future__ import annotations

import datetime as dt
import logging
import re
import time

import pandas as pd
import requests

from backend import st_text
from backend.db.conn import log_etl, query_df, upsert_df
from backend.etl import akshare_src
from backend.etl.fin_extra import URL

log = logging.getLogger("etl")
NOTICE_URL = "https://np-anotice-stock.eastmoney.com/api/security/ann"
CONTENT_URL = "https://np-cnotice-stock.eastmoney.com/api/content/ann"
FORECAST_ITEMS = ("归属于上市公司股东的净利润", "扣除非经常性损益后的净利润", "利润总额", "营业收入",
                  "扣除后营业收入", "扣除与主营业务无关的业务收入和不具备商业实质的收入后的营业收入", "期末净资产")


def current_st_codes() -> list[str]:
    return query_df("""SELECT code FROM factor_daily
                       WHERE date = (SELECT max(date) FROM factor_daily) AND is_st = 1 ORDER BY code""").code.tolist()


def _get(url: str, params: dict, retries: int = 4) -> dict:
    for k in range(retries):
        try:
            return requests.get(url, params=params, timeout=30).json()
        except Exception:  # noqa: BLE001
            if k == retries - 1:
                raise
            time.sleep(2 * (k + 1))


def _secucode(code: str) -> str:
    ex, num = code.split(".")
    return f"{num}.{ex.upper()}"


def _fetch(report: str, codes: list[str], period: dt.date) -> list[dict]:
    rows = []
    for i in range(0, len(codes), 50):
        inlist = ",".join(f'"{_secucode(c)}"' for c in codes[i:i + 50])
        res = _get(URL, {"reportName": report, "columns": "ALL", "pageSize": 500, "pageNumber": 1,
                         "filter": f"(SECUCODE in ({inlist}))(REPORT_DATE='{period.isoformat()}')"}).get("result")
        rows += res["data"] if res else []
        time.sleep(0.2)
    return rows


def fetch_fin(codes: list[str], period: dt.date) -> pd.DataFrame:
    inc = pd.DataFrame(_fetch("RPT_F10_FINANCE_GINCOME", codes, period))
    bal = pd.DataFrame(_fetch("RPT_F10_FINANCE_GBALANCE", codes, period))
    if inc.empty:
        return pd.DataFrame()
    inc = inc.reindex(columns=["SECUCODE", "TOTAL_OPERATE_INCOME", "TOTAL_PROFIT", "DEDUCT_PARENT_NETPROFIT",
                               "OPINION_TYPE"])
    bal = bal.reindex(columns=["SECUCODE", "TOTAL_PARENT_EQUITY"])
    d = inc.drop_duplicates("SECUCODE").merge(bal.drop_duplicates("SECUCODE"), on="SECUCODE", how="left")
    return pd.DataFrame({
        "code": d.SECUCODE.map(lambda s: akshare_src.to_bs_code(s.split(".")[0])), "report_date": period,
        "revenue": pd.to_numeric(d.TOTAL_OPERATE_INCOME), "total_profit": pd.to_numeric(d.TOTAL_PROFIT),
        "deduct_profit": pd.to_numeric(d.DEDUCT_PARENT_NETPROFIT),
        "parent_equity": pd.to_numeric(d.TOTAL_PARENT_EQUITY), "opinion": d.OPINION_TYPE,
    })


def delisted_without_fin() -> list[str]:
    """历史上被 ST、已退市、且 financial_report 里没有任何财报的股票（已补过的跳过）。"""
    return query_df("""SELECT code FROM stock_basic WHERE status = 0
                       AND code IN (SELECT code FROM factor_daily WHERE is_st = 1)
                       AND code NOT IN (SELECT code FROM financial_report)
                       AND code NOT IN (SELECT code FROM st_hist_fin) ORDER BY code""").code.tolist()


def fetch_history(code: str) -> pd.DataFrame:
    """单只股票的全部历史报告期（利润表 + 资产负债表 + 现金流量表）。金融类格式不同的缺项留空。"""
    cols = {"RPT_F10_FINANCE_GINCOME": {"TOTAL_OPERATE_INCOME": "revenue", "PARENT_NETPROFIT": "net_profit",
                                        "PARENT_NETPROFIT_YOY": "net_profit_yoy", "TOTAL_PROFIT": "total_profit"},
            "RPT_F10_FINANCE_GBALANCE": {"TOTAL_PARENT_EQUITY": "equity", "SHARE_CAPITAL": "shares"},
            "RPT_F10_FINANCE_GCASHFLOW": {"NETCASH_OPERATE": "ocf"}}
    out = None
    for report, mp in cols.items():
        res = _get(URL, {"reportName": report, "columns": "ALL", "pageSize": 500,
                         "filter": f'(SECUCODE="{_secucode(code)}")'}).get("result")
        d = pd.DataFrame(res["data"] if res else [], columns=None)
        d = d.reindex(columns=["REPORT_DATE", "NOTICE_DATE", *mp]).rename(columns=mp)
        d = d.drop_duplicates("REPORT_DATE")
        if out is None:
            if d.empty:
                return d
            out = d
        else:
            out = out.merge(d.drop(columns="NOTICE_DATE"), on="REPORT_DATE", how="left")
    num = {c: pd.to_numeric(out[c], errors="coerce") for mp in cols.values() for c in mp.values()}
    period = pd.to_datetime(out.REPORT_DATE).dt.date
    notice = pd.to_datetime(out.NOTICE_DATE, errors="coerce").dt.date
    res = pd.DataFrame({
        "code": code, "report_date": period,
        # 公告日可能是更正后的日期，取它与法定披露截止日的较早者
        "effective_date": [min(n, akshare_src.deadline(p)) if pd.notna(n) else akshare_src.deadline(p)
                           for p, n in zip(period, notice)],
        **{c: num[c] for c in ["revenue", "net_profit", "net_profit_yoy", "total_profit"]},
        "bps": num["equity"] / num["shares"].where(num["shares"] > 0),
        "roe": num["net_profit"] / num["equity"].where(num["equity"] > 0) * 100,
        "ocf_ps": num["ocf"] / num["shares"].where(num["shares"] > 0),
    })
    return res[[p.month in (3, 6, 9, 12) and p.day >= 30 for p in res.report_date]]


def sync_st_history():
    codes, errors = delisted_without_fin(), []
    log.info("st history: %d delisted stocks", len(codes))
    for k, c in enumerate(codes, 1):
        try:
            upsert_df("st_hist_fin", fetch_history(c), ["code", "report_date"])
        except Exception as e:  # noqa: BLE001
            errors.append(f"{c}: {e!r}"[:200])
        if k % 40 == 0:
            log.info("st history %d/%d (%d errors)", k, len(codes), len(errors))
    log_etl("st_hist", "ok" if not errors else "partial",
            f"{len(codes)} stocks, {len(errors)} errors; " + "; ".join(errors[:3]))


def fetch_notices(code: str, since: dt.date) -> pd.DataFrame:
    num = code.split(".")[1]
    rows = []
    for page in (1, 2, 3):
        data = _get(NOTICE_URL, {"page_size": 100, "page_index": page, "ann_type": "A", "stock_list": num,
                                 "f_node": 0, "s_node": 0}).get("data") or {}
        items = data.get("list") or []
        rows += [{"code": code, "notice_date": dt.date.fromisoformat(x["notice_date"][:10]),
                  "title": x["title"], "art_code": x["art_code"]} for x in items]
        if len(items) < 100 or rows[-1]["notice_date"] < since:
            break
    return pd.DataFrame([r for r in rows if r["notice_date"] >= since])


def _fetch_all(params: dict) -> list[dict]:
    rows, page, pages = [], 1, 1
    while page <= pages:
        res = _get(URL, params | {"columns": "ALL", "pageSize": 500, "pageNumber": page}).get("result")
        if not res:
            break
        pages, rows, page = res["pages"], rows + res["data"], page + 1
    return rows


def _in_codes(codes: list[str]) -> str:
    return ",".join(f'"{c.split(".")[1]}"' for c in codes)


def sync_forecasts(codes: list[str], today: dt.date):
    """今年和去年年报、今年各期的业绩预告。同一项取公告日最新的一条。"""
    rows = []
    for period in [dt.date(today.year - 1, 12, 31), dt.date(today.year, 9, 30), dt.date(today.year, 12, 31)]:
        for i in range(0, len(codes), 50):
            rows += _fetch_all({"reportName": "RPT_PUBLIC_OP_NEWPREDICT",
                                "filter": f"(SECURITY_CODE in ({_in_codes(codes[i:i + 50])}))"
                                          f"(REPORT_DATE='{period.isoformat()}')"})
    if not rows:
        return 0
    d = pd.DataFrame(rows)
    d = pd.DataFrame({
        "code": d.SECURITY_CODE.map(akshare_src.to_bs_code),
        "report_date": pd.to_datetime(d.REPORT_DATE).dt.date, "item": d.PREDICT_FINANCE,
        "notice_date": pd.to_datetime(d.NOTICE_DATE).dt.date,
        "lower": pd.to_numeric(d.PREDICT_AMT_LOWER), "upper": pd.to_numeric(d.PREDICT_AMT_UPPER)})
    d = d[d["item"].isin(FORECAST_ITEMS)].sort_values("notice_date")
    return upsert_df("st_forecast", d.drop_duplicates(["code", "report_date", "item"], keep="last"),
                     ["code", "report_date", "item"])


def sync_pledge(codes: list[str]):
    latest = _get(URL, {"reportName": "RPT_CSDC_LIST", "columns": "TRADE_DATE", "pageSize": 1,
                        "sortColumns": "TRADE_DATE", "sortTypes": -1})["result"]["data"][0]["TRADE_DATE"][:10]
    found = {}
    for i in range(0, len(codes), 50):
        for x in _fetch_all({"reportName": "RPT_CSDC_LIST",
                             "filter": f"(SECURITY_CODE in ({_in_codes(codes[i:i + 50])}))(TRADE_DATE='{latest}')"}):
            found[akshare_src.to_bs_code(x["SECURITY_CODE"])] = x["PLEDGE_RATIO"]
    if not found:
        raise ValueError("质押数据为空")
    return upsert_df("st_pledge", pd.DataFrame(
        {"code": codes, "trade_date": dt.date.fromisoformat(latest), "ratio": [found.get(c, 0.0) for c in codes]}),
        ["code"])


def fetch_content(art_code: str, max_pages: int = 2) -> str:
    text = ""
    for page in range(1, max_pages + 1):
        d = _get(CONTENT_URL, {"art_code": art_code, "client_source": "web", "page_index": page}).get("data") or {}
        text += d.get("notice_content") or ""
        time.sleep(1.5)   # 正文接口请求过快会被重置连接
        if page >= (d.get("page_size") or 1):
            break
    return text


def sync_texts(codes: list[str]) -> int:
    """按标题挑公告，取正文摘录。每类最多试 3 篇；已摘录过同一篇的跳过。"""
    notes = query_df("""SELECT code, art_code, notice_date, title FROM st_notice
                        WHERE code IN (SELECT unnest(?::VARCHAR[])) ORDER BY notice_date DESC""", [codes])
    have = query_df("SELECT code, kind, art_code FROM st_text")
    have = {(r.code, r.kind): r.art_code for r in have.itertuples()}
    out, cache, total, failed = [], {}, 0, 0

    def pick(code, kind, rows, extract):
        for x in rows[:3]:
            if have.get((code, kind)) == x.art_code:
                return
            if x.art_code not in cache:
                cache[x.art_code] = fetch_content(x.art_code)
            excerpt = extract(cache[x.art_code])
            if excerpt:
                out.append({"code": code, "kind": kind, "art_code": x.art_code, "notice_date": x.notice_date,
                            "title": x.title, "excerpt": excerpt})
                return

    for k, (code, g) in enumerate(notes.groupby("code"), 1):
        if k % 40 == 0:
            log.info("st text %d", k)
        items = [x for x in g.itertuples() if not re.search(st_text.SKIP_TITLE, x.title)]
        ranked = sorted((x for x in items if st_text.reason_rank(x.title) is not None),
                        key=lambda x: st_text.reason_rank(x.title))   # 稳定排序：同级仍是新的在前
        try:
            pick(code, "reason", ranked, st_text.reason_excerpt)
            pick(code, "occupy", [x for x in items if "占用" in x.title], st_text.occupy_excerpt)
            pick(code, "investor", [x for x in items if re.search(r"投资(人|协议)", x.title) and "重整" in x.title],
                 st_text.investor_excerpt)
            failed = 0
        except Exception as e:  # noqa: BLE001
            failed += 1
            log.warning("st text %s failed: %r", code, e)
        if out:  # 逐只落库：中断后重跑时，已摘录的会跳过
            total += upsert_df("st_text", pd.DataFrame(out), ["code", "kind"])
            out.clear()
        if failed >= 5:
            raise ConnectionError(f"公告正文连续 {failed} 只抓取失败，可能被限流；已入库 {total} 条，稍后重跑会续抓")
    return total


def sync_notices(codes: list[str], today: dt.date) -> list[str]:
    """增量：从库内最新公告日往前 7 天开始；没拉过的取近一年。"""
    last = query_df("SELECT code, max(notice_date) d FROM st_notice GROUP BY code")
    last = {r.code: pd.Timestamp(r.d).date() for r in last.itertuples()}
    errors = []
    for k, c in enumerate(codes, 1):
        since = last[c] - dt.timedelta(days=7) if c in last else today - dt.timedelta(days=365)
        try:
            upsert_df("st_notice", fetch_notices(c, since), ["code", "art_code"])
        except Exception as e:  # noqa: BLE001
            errors.append(f"{c}: {e!r}"[:200])
        if k % 40 == 0:
            log.info("st notices %d/%d", k, len(codes))
        time.sleep(0.1)
    return errors


def refresh(codes: list[str]):
    """只更新给定股票的公告、摘录和业绩预告（看板上关注股的"检查新公告"）。"""
    today = dt.date.today()
    errors = sync_notices(codes, today)
    sync_forecasts(codes, today)
    sync_texts(codes)
    return errors


def _periods(today: dt.date) -> list[dt.date]:
    """最近两个年报、最新三季度内的报告期及其去年同期。"""
    done = [p for p in akshare_src.report_periods(today.year - 3, today)]
    annual = [p for p in done if p.month == 12][-2:]
    recent = done[-2:]
    return sorted(set(annual + recent + [p.replace(year=p.year - 1) for p in recent]))


def sync_st_info():
    codes = current_st_codes()
    if not codes:
        raise ValueError("因子表里没有 ST 股票，请先运行 etl")
    sync_st_history()
    today = dt.date.today()
    errors = []
    for p in _periods(today):
        try:
            n = upsert_df("st_fin", fetch_fin(codes, p), ["code", "report_date"])
            log.info("st_fin %s: %d rows", p, n)
        except Exception as e:  # noqa: BLE001
            errors.append(f"{p}: {e!r}"[:200])
    errors += sync_notices(codes, today)
    for name, job in (("forecast", lambda: sync_forecasts(codes, today)), ("pledge", lambda: sync_pledge(codes)),
                      ("text", lambda: sync_texts(codes))):
        try:
            log.info("st %s: %d rows", name, job())
        except Exception as e:  # noqa: BLE001
            errors.append(f"{name}: {e!r}"[:200])
    log_etl("st_info", "ok" if not errors else "partial",
            f"{len(codes)} stocks, {len(errors)} errors; " + "; ".join(errors[:3]))
    log.info("st_info done: %d stocks, %d errors", len(codes), len(errors))
