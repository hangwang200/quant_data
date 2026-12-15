"""纳斯达克100 数据：历史成分股、日线与复权、单季财报，写入 data/us.duckdb。

来源：成分股变动 github.com/jmccarrell/n100tickers；行情与指数为新浪（经 AkShare）；财报为东方财富。
"""
from __future__ import annotations

import datetime as dt
import logging
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import requests
import yaml

from backend.config import ETL_WORKERS, PRICE_START
from backend.db.conn import connect, log_etl, query_df, upsert_df
from backend.etl.us_derive import build_tables, sync_fx
from backend.etl.sina_src import _retry
from backend.market import use_market

log = logging.getLogger("us")

MEMBERS_URL = ("https://raw.githubusercontent.com/jmccarrell/n100tickers/main/"
               "src/nasdaq_100_ticker_history/n100-ticker-changes-{year}.yaml")
# 公司改代码后，行情和财报只挂在新代码下
RENAMES = {"FB": "META", "PCLN": "BKNG", "CTRP": "TCOM", "SYMC": "NLOK"}
# 数据源漏记的拆合股：{代码: (生效日, 生效日之前的价格应乘的倍数)}，复权因子和 EPS 换算一起修正
MISSING_SPLITS = {"SIRI": (dt.date(2024, 9, 10), 10.0),   # 1:10 合股
                  "AZN": (dt.date(2026, 2, 2), 2.0),       # ADS 改为普通股直接上市
                  "GOOGL": (dt.date(2014, 4, 3), 0.5),     # 增发 C 类股，相当于 1 拆 2
                  "TCOM": (dt.date(2015, 12, 2), 0.5)}     # ADS 比例调整
# 数据源的原始价已经复权过、又被因子复权一次：只把原始价还原
ADJUSTED_RAW = {"FISV": (dt.date(2018, 3, 20), 2.0), "FTNT": (dt.date(2014, 1, 13), 4.0)}
MAX_GAP = dt.timedelta(days=30)


def month_end_snapshots(years: dict[int, dict], until: dt.date) -> dict[dt.date, set]:
    """{年份: 解析后的 yaml} -> {月末日期: 成分股代码}；当月用 until 当天。"""
    snaps = {}
    for year in sorted(years):
        doc = years[year]
        changes = sorted((dt.date.fromisoformat(str(k)), v) for k, v in (doc.get("changes") or {}).items())
        members, i = set(doc["tickers_on_Jan_1"]), 0
        for month in range(1, 13):
            if dt.date(year, month, 1) > until:
                break
            end = dt.date(year + month // 12, month % 12 + 1, 1) - dt.timedelta(days=1)
            end = min(end, until)
            while i < len(changes) and changes[i][0] <= end:
                members -= set(changes[i][1].get("difference") or [])
                members |= set(changes[i][1].get("union") or [])
                i += 1
            snaps[end] = {RENAMES.get(c, c) for c in members}
    return snaps


def sync_members() -> list[str]:
    today = dt.date.today()
    years = {}
    for year in range(2015, today.year + 1):
        r = requests.get(MEMBERS_URL.format(year=year), timeout=30)
        if r.status_code == 404 and year == today.year:  # 新一年的文件可能尚未发布
            continue
        r.raise_for_status()
        years[year] = yaml.load(r.text, Loader=yaml.BaseLoader)  # 全部按字符串读，否则代码 ON 会被当成布尔值
    snaps = month_end_snapshots(years, today)
    df = pd.DataFrame([{"index_code": "ndx", "date": d, "code": c} for d, m in snaps.items() for c in sorted(m)])
    with connect(read_only=False) as con:
        con.execute("DELETE FROM index_member WHERE index_code = 'ndx'")
    upsert_df("index_member", df, ["index_code", "date", "code"])
    log_etl("members", "ok", f"{len(snaps)} snapshots")
    return sorted(df.code.unique())


def _names() -> dict:
    try:
        r = requests.get("https://api.nasdaq.com/api/quote/list-type/nasdaq100",
                         headers={"User-Agent": "Mozilla/5.0"}, timeout=30)
        return {x["symbol"]: x["companyName"].replace(" Common Stock", "") for x in r.json()["data"]["data"]["rows"]}
    except Exception as e:  # noqa: BLE001 — 名称缺失时用代码代替
        log.warning("names: %s", e)
        return {}


def member_segments(bars: pd.DataFrame, member_dates: list[dt.date]) -> pd.DataFrame:
    """退市后代码会被别的证券复用：按超过 30 天的断档切段，只保留在指数期间的那几段。bars 须按日期排序。"""
    gap = pd.to_datetime(bars.date).diff() > MAX_GAP
    seg = gap.cumsum()
    span = bars.groupby(seg).date.agg(["min", "max"])
    keep = [k for k, r in span.iterrows() if any(r["min"] <= d <= r["max"] for d in member_dates)]
    return bars[seg.isin(keep)]


def sync_index():
    import akshare as ak
    d = _retry(lambda: ak.index_us_daily_sina(symbol=".NDX"))
    d["date"] = pd.to_datetime(d.date).dt.date
    d = d[d.date >= dt.date.fromisoformat(PRICE_START)].sort_values("date")
    d = d.assign(code="us.NDX", amount=None, pct_chg=d.close.pct_change() * 100)
    upsert_df("index_daily", d[["code", "date", "open", "high", "low", "close", "amount", "pct_chg"]],
              ["code", "date"])
    log_etl("index", "ok", f"{len(d)} rows")


def _fetch_prices(code: str, member_dates: list[dt.date]):
    import akshare as ak
    try:
        bars = _retry(lambda: ak.stock_us_hist_sina(symbol=code, adjust=""), tries=2)
        adj = _retry(lambda: ak.stock_us_hist_sina(symbol=code, adjust="qfq-factor"), tries=2)
        bars["date"] = pd.to_datetime(bars.date).dt.date
        first = bars.date.min()
        bars = bars[(bars.date >= dt.date.fromisoformat(PRICE_START)) & (bars.close > 0) & (bars.volume > 0)]
        bars = bars.drop_duplicates("date").sort_values("date")
        start = bars.date.min()
        bars = member_segments(bars, member_dates)
        if bars.empty:
            raise ValueError("指数期间无行情")
        if bars.date.min() > start:  # 更早的行情属于别的证券，上市日从本段起算
            first = bars.date.min()
        if code in ADJUSTED_RAW:
            day, k = ADJUSTED_RAW[code]
            bars = bars.astype({c: float for c in ("open", "high", "low", "close")})
            bars.loc[bars.date < day, ["open", "high", "low", "close"]] *= k
        adj = pd.DataFrame({"code": code, "date": pd.to_datetime(adj.date).dt.date,
                            "split_f": adj.qfq_factor.astype(float), "div_adj": adj.adjust.astype(float)})
        if code in MISSING_SPLITS:
            day, k = MISSING_SPLITS[code]
            if not (adj.date == day).any():
                prev = adj[adj.date < day].sort_values("date").tail(1)
                adj = pd.concat([adj, prev.assign(date=day)])
            adj.loc[adj.date < day, "split_f"] *= k
        bars = bars.assign(code=code, amount=bars.close * bars.volume, turnover=None, pct_chg=None,
                           float_share=None, trade_status=1)
        cols = ["code", "date", "open", "high", "low", "close", "volume", "amount", "turnover", "pct_chg",
                "float_share", "trade_status"]
        return code, first, bars[cols], adj.drop_duplicates("date")
    except Exception as e:  # noqa: BLE001
        log.warning("%s prices: %s", code, e)
        return code, None, None, None


def _fetch_fin(code: str):
    import akshare as ak
    try:
        x = _retry(lambda: ak.stock_financial_us_analysis_indicator_em(symbol=code, indicator="单季报"), tries=2)
        x = pd.DataFrame({
            "code": code, "report_date": pd.to_datetime(x.REPORT_DATE).dt.date,
            "notice_date": pd.to_datetime(x.NOTICE_DATE).dt.date, "revenue": x.OPERATE_INCOME,
            "net_profit": x.PARENT_HOLDER_NETPROFIT, "eps": x.DILUTED_EPS, "gross_margin": x.GROSS_PROFIT_RATIO,
            "currency": x.CURRENCY}).drop_duplicates("report_date")
        cap = pd.Series([d + dt.timedelta(days=75) for d in x.report_date], index=x.index)
        x["effective_date"] = [c if pd.isna(n) else min(n, c) for n, c in zip(x.notice_date, cap)]
        x["notice_date"] = x.notice_date.where(x.notice_date.notna(), cap)
    except Exception as e:  # noqa: BLE001 — 已退市公司多数没有数据
        log.warning("%s financials: %s", code, type(e).__name__)
        return None
    stmts = []
    # 资产负债表：部分公司的"单季报"只有一季度，三种口径合并（时点值，可直接合并）；流量表只取单季
    for kind, table, periods in (("balance", "资产负债表", ("年报", "累计季报", "单季报")),
                                 ("income", "综合损益表", ("单季报",)), ("cashflow", "现金流量表", ("单季报",))):
        for period in periods:
            try:
                t = _retry(lambda: ak.stock_financial_us_report_em(code, table, period), tries=2)
            except Exception as e:  # noqa: BLE001
                log.warning("%s %s %s: %s", code, table, period, type(e).__name__)
                continue
            stmts.append(pd.DataFrame({"code": code, "kind": kind, "report_date": pd.to_datetime(t["报告期"]).dt.date,
                                       "item": t["项目名称"], "amount": pd.to_numeric(t["金额"], errors="coerce")}))
    stmt = pd.concat(stmts) if stmts else pd.DataFrame(columns=["code", "kind", "report_date", "item", "amount"])
    stmt = stmt.dropna(subset=["amount"]).drop_duplicates(["kind", "report_date", "item"], keep="last")
    eq = {}
    for item in ("股东权益合计", "归属于母公司股东权益"):  # 后者优先
        r = stmt[(stmt.kind == "balance") & (stmt["item"] == item)]
        eq.update(zip(r.report_date, r.amount))
    x["equity"] = x.report_date.map(eq)
    return x, stmt


def _fetch_industry(code: str):
    for suffix in ("O", "N", "A"):
        try:
            r = requests.get("https://datacenter.eastmoney.com/securities/api/data/v1/get", timeout=30, params={
                "reportName": "RPT_USF10_INFO_ORGPROFILE", "columns": "BELONG_INDUSTRY",
                "filter": f'(SECUCODE="{code}.{suffix}")', "source": "SECURITIES", "client": "PC"}).json()
            if r.get("result"):
                return r["result"]["data"][0]["BELONG_INDUSTRY"]
        except Exception as e:  # noqa: BLE001
            log.warning("%s industry: %s", code, e)
    return None


def sync_us(skip_financials: bool = False):
    from backend.factors.us_build import build_us
    with use_market("us"):
        codes = sync_members()
        sync_index()
        m = query_df("SELECT code, date FROM index_member")
        member_dates = {c: list(pd.to_datetime(g.date).dt.date) for c, g in m.groupby("code")}
        with ThreadPoolExecutor(ETL_WORKERS) as ex:
            fetched = list(ex.map(lambda c: _fetch_prices(c, member_dates[c]), codes))
        names = _names()
        with ThreadPoolExecutor(ETL_WORKERS) as ex:
            industry = dict(zip(codes, ex.map(_fetch_industry, codes)))
        ok = [f for f in fetched if f[2] is not None and len(f[2])]
        last_day = max(f[2].date.max() for f in ok)
        basic = pd.DataFrame([{
            "code": c, "name": names.get(c, c), "industry": industry.get(c), "ipo_date": first, "out_date": None,
            "status": 1, "in_universe": c in names, "universe_src": "ndx"} for c, first, _, _ in ok])
        for i, f in enumerate(ok):
            end = f[2].date.max()
            if end < last_day - dt.timedelta(days=10):
                basic.loc[i, ["out_date", "status"]] = [end, 0]
        with connect(read_only=False) as con:  # 整表重建，避免残留上次的脏数据
            for t in ("stock_basic", "daily_bar", "us_adj"):
                con.execute(f"DELETE FROM {t}")
        upsert_df("stock_basic", basic, ["code"])
        upsert_df("daily_bar", pd.concat([f[2] for f in ok]), ["code", "date"])
        upsert_df("us_adj", pd.concat([f[3] for f in ok]), ["code", "date"])
        missing = sorted(set(codes) - set(basic.code))
        log_etl("prices", "ok", f"{len(ok)}/{len(codes)}; missing: {' '.join(missing)}")
        if not skip_financials:
            with ThreadPoolExecutor(ETL_WORKERS) as ex:
                fins = [x for x in ex.map(_fetch_fin, list(basic.code)) if x is not None and len(x[0])]
            if fins:
                upsert_df("us_fin", pd.concat([x for x, _ in fins]), ["code", "report_date"])
                upsert_df("us_stmt", pd.concat([t for _, t in fins]), ["code", "kind", "report_date", "item"])
            log_etl("financials", "ok", f"{len(fins)}/{len(basic)} companies")
        sync_fx()
        build_tables()
        build_us()
        n = query_df("SELECT count(*) n FROM factor_daily").n[0]
        log.info("us done: %d symbols, %d missing, %d factor rows", len(ok), len(missing), n)
