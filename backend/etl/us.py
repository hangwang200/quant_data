"""美股数据（标普500 + 纳斯达克100）：历史成分股、日线与复权、单季财报，写入 data/us.duckdb。

来源：成分股 github.com/fja05680/sp500 与 github.com/jmccarrell/n100tickers；行情与指数为新浪（经 AkShare）；
财报为东方财富。每次运行：在市股票的行情全量重取；财报只取新一期该出来的公司；已退市且取过的不再请求。
"""
from __future__ import annotations

import bisect
import datetime as dt
import io
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed

import numpy as np
import pandas as pd
import requests
import yaml

from backend.config import ETL_WORKERS, PRICE_START
from backend.db.conn import connect, log_etl, query_df, upsert_df
from backend.etl.us_derive import build_tables, sync_fx
from backend.etl.sina_src import _retry
from backend.etl.vix import sync_vix
from backend.market import use_market

log = logging.getLogger("us")

MEMBERS_URL = ("https://raw.githubusercontent.com/jmccarrell/n100tickers/main/"
               "src/nasdaq_100_ticker_history/n100-ticker-changes-{year}.yaml")
SPX_URL = "https://raw.githubusercontent.com/fja05680/sp500/master/"
# 公司改代码后，行情和财报只挂在新代码下
RENAMES = {"FB": "META", "PCLN": "BKNG", "CTRP": "TCOM", "SYMC": "NLOK"}
# 成分变动表没有收录、但会让两家公司的行情接在一起的改名：(生效日, 新代码, 旧代码)
EXTRA_RENAMES = [("2020-07-21", "CZR", "ERI"), ("2016-07-13", "INFO", "MRKT")]
# 数据源漏记的拆合股：{代码: [(生效日, 生效日之前的价格应乘的倍数)]}，复权因子和 EPS 换算一起修正
MISSING_SPLITS = {"SIRI": [(dt.date(2024, 9, 10), 10.0)],   # 1:10 合股
                  "AZN": [(dt.date(2026, 2, 2), 2.0)],       # ADS 改为普通股直接上市
                  "GOOGL": [(dt.date(2014, 4, 3), 0.5)],     # 增发 C 类股，相当于 1 拆 2
                  "TCOM": [(dt.date(2015, 12, 2), 0.5)],     # ADS 比例调整
                  "BF.B": [(dt.date(2016, 8, 19), 0.5), (dt.date(2018, 3, 1), 0.8)],
                  "ESV": [(dt.date(2019, 4, 11), 4.0)], "WIN": [(dt.date(2018, 5, 29), 5.0)],
                  "AMCR": [(dt.date(2019, 6, 11), 1 / 5.1)]}   # 1 股 Bemis 换 5.1 股 Amcor
# 数据源的原始价已经复权过、又被因子复权一次：只把原始价还原
ADJUSTED_RAW = {"FISV": [(dt.date(2018, 3, 20), 2.0)], "FTNT": [(dt.date(2014, 1, 13), 4.0)],
                "ALK": [(dt.date(2014, 7, 10), 2.0)], "EW": [(dt.date(2015, 12, 14), 2.0), (dt.date(2020, 6, 1), 3.0)]}
# 数据源在代码交接前后混入的另一家公司的行情：{代码: (起, 止)}，止日不含
WRONG_BARS = {"DLPH": (dt.date(2017, 11, 21), dt.date(2017, 12, 5))}   # 分拆前的 Delphi Technologies 预发行交易
MAX_GAP = dt.timedelta(days=30)
INDEXES = {"us.NDX": ".NDX", "us.SPX": ".INX"}
# 东方财富按企业类型分三套主要指标表
FIN_REPORTS = {"G": "一般企业", "B": "银行", "I": "保险与地产等"}
FIN_DUE = dt.timedelta(days=100)   # 距最近报告期超过这么久，才可能有新一期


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


def rename_chain(changes: pd.DataFrame):
    """changes: 标普成分变动表。返回 f(代码, 当时日期) -> 现在的代码。
    按日期追溯，避免把后来被别的公司复用的旧代码也改掉。"""
    r = changes[(changes.reason == "rename") & (changes.action == "add")].sort_values("date")
    nxt: dict[str, list] = {}
    for old, new, d in zip(r.related, r.ticker, r.date):
        nxt.setdefault(old, []).append((dt.date.fromisoformat(str(d)[:10]), new))

    def now(code: str, d: dt.date) -> str:
        while True:
            hop = next(((day, new) for day, new in nxt.get(code, []) if day > d), None)
            if hop is None:
                return code
            d, code = hop
    return now


def code_periods(changes: pd.DataFrame, code: str) -> list[tuple[str, dt.date, dt.date]]:
    """现在的代码 -> 各时期实际使用的代码 [(代码, 起, 止)]，按时间顺序，止日不含。
    数据源不会把改名前后的行情接起来；新代码在改名日之前的行情则属于别的公司。"""
    r = changes[(changes.reason == "rename") & (changes.action == "add")]
    ren = sorted((dt.date.fromisoformat(str(d)[:10]), new, old) for d, new, old in zip(r.date, r.ticker, r.related))
    out, end, c = [], dt.date.max, code
    while True:
        hop = next(((d, old) for d, new, old in reversed(ren) if new == c and d < end), None)
        # 代码原来的主人改名离开后，才轮到现在这家公司使用
        left = max((d for d, _, old in ren if old == c and d < end), default=dt.date.min)
        start = max(hop[0], left) if hop else left
        out.append((c, start, end))
        if hop is None or hop[0] < left:
            return out[::-1]
        end, c = hop


def stitch(parts: list[tuple[pd.DataFrame, pd.DataFrame]], starts: list[dt.date]):
    """把同一家公司先后使用的几个代码的 (行情, 复权) 接成一段，复权折算到最后一段的口径。"""
    bars, adj = parts[-1]
    for (b0, a0), start in zip(parts[-2::-1], starts[::-1]):
        at = lambda a, d: a[a.date <= d].sort_values("date").tail(1)  # noqa: E731
        # 交接日之前一刻，后一段的复权系数（含交接日当天的拆股、分红）
        k = at(adj, start - dt.timedelta(days=1))
        k = k if len(k) else adj.sort_values("date").head(1)
        sf, da = float(k.split_f.iloc[0]), float(k.div_adj.iloc[0])
        a0 = a0[a0.date < start]
        e = a0.sort_values("date").tail(1)   # 前一段自身的末值归一为 (1, 0)
        sf0, da0 = float(e.split_f.iloc[0]), float(e.div_adj.iloc[0])
        a0 = a0.assign(split_f=a0.split_f / sf0 * sf, div_adj=(a0.div_adj - da0) / sf0 * sf + da)
        now = at(adj, start)
        head = (now if len(now) else k).assign(date=start)
        adj = pd.concat([a0, head, adj[adj.date > start]])
        bars = pd.concat([b0, bars])
    return bars, adj


def spx_snapshots(hist: pd.DataFrame, dates: list[dt.date]) -> dict[dt.date, set]:
    """hist: 每次变动后的完整名单（date, tickers）。取每个日期当天有效的名单。"""
    h = hist.sort_values("date")
    days = [dt.date.fromisoformat(str(x)[:10]) for x in h.date]
    return {d: set(h.tickers.iloc[bisect.bisect_right(days, d) - 1].split(",")) for d in dates}


def _csv(name: str) -> pd.DataFrame:
    r = _retry(lambda: requests.get(SPX_URL + requests.utils.quote(name), timeout=60))
    r.raise_for_status()
    return pd.read_csv(io.StringIO(r.text), keep_default_na=False)  # 代码 NA 之类不能当成空值


def _changes() -> pd.DataFrame:
    c = _csv("inputs/sp500_changes.csv")
    c.loc[(c.ticker == "TT") & (c.related == "IR"), "date"] = "2020-03-02"   # 行情在这天就换了代码
    extra = pd.DataFrame([{"date": d, "action": "add", "ticker": new, "reason": "rename", "related": old}
                          for d, new, old in EXTRA_RENAMES])
    return pd.concat([c, extra], ignore_index=True)


def sync_members(changes: pd.DataFrame) -> dict[str, str]:
    """写入两个指数的月末成分股快照，返回 {现在的代码: 公司名}。"""
    today = dt.date.today()
    years = {}
    for year in range(2015, today.year + 1):
        r = requests.get(MEMBERS_URL.format(year=year), timeout=30)
        if r.status_code == 404 and year == today.year:  # 新一年的文件可能尚未发布
            continue
        r.raise_for_status()
        years[year] = yaml.load(r.text, Loader=yaml.BaseLoader)  # 全部按字符串读，否则代码 ON 会被当成布尔值
    ndx = month_end_snapshots(years, today)
    spx = spx_snapshots(_csv("S&P 500 Historical Components.csv"), sorted(ndx))
    now = rename_chain(changes)
    rows = {(i, d, now(c, d)) for i, snaps in (("ndx", ndx), ("spx", spx)) for d, m in snaps.items() for c in m}
    df = pd.DataFrame(sorted(rows), columns=["index_code", "date", "code"])
    with connect(read_only=False) as con:
        con.execute("DELETE FROM index_member")
    upsert_df("index_member", df, ["index_code", "date", "code"])
    log_etl("members", "ok", f"{len(ndx)} snapshots x 2")
    # 公司名：历史名单按起始日取最后一个，再用当前名单覆盖
    iv = _csv("S&P 500 Ticker Intervals.csv").sort_values("start_date")
    iv = iv[(iv.end_date == "") | (iv.end_date >= "2015")]
    names = {now(t, dt.date.fromisoformat(s)): n for t, s, n in zip(iv.ticker, iv.start_date, iv.company)}
    cur = _csv("S&P 500 Current Components.csv")
    names = _ndx_names() | names | dict(zip(cur.Symbol, cur.Security))
    return {c: names.get(c, c) for c in sorted(df.code.unique())}


def _ndx_names() -> dict:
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
    # 刚加入的公司只有今天的快照，而最后一根 K 线是上一交易日：末端放宽几天
    keep = [k for k, r in span.iterrows() if any(r["min"] <= d <= r["max"] + dt.timedelta(days=7) for d in member_dates)]
    return bars[seg.isin(keep)]


def sync_index():
    import akshare as ak
    n = 0
    for code, symbol in INDEXES.items():
        d = _retry(lambda: ak.index_us_daily_sina(symbol=symbol))
        d["date"] = pd.to_datetime(d.date).dt.date
        d = d[d.date >= dt.date.fromisoformat(PRICE_START)].sort_values("date")
        d = d.assign(code=code, amount=None, pct_chg=d.close.pct_change() * 100)
        n += upsert_df("index_daily", d[["code", "date", "open", "high", "low", "close", "amount", "pct_chg"]],
                       ["code", "date"])
    log_etl("index", "ok", f"{n} rows")
    sync_vix()


def _fetch_one_code(ak, code: str, start: dt.date, end: dt.date):
    """一个代码在 [start, end) 内的不复权行情与复权系数，以及它最早的交易日。"""
    bars = _retry(lambda: ak.stock_us_hist_sina(symbol=code, adjust=""), tries=2)
    adj = _retry(lambda: ak.stock_us_hist_sina(symbol=code, adjust="qfq-factor"), tries=2)
    bars["date"] = pd.to_datetime(bars.date).dt.date
    bars = bars[(bars.date >= start) & (bars.date < end)]
    first = bars.date.min() if len(bars) else None
    bars = bars[(bars.date >= dt.date.fromisoformat(PRICE_START)) & (bars.close > 0) & (bars.volume > 0)]
    bars = bars.drop_duplicates("date").sort_values("date")
    if code in WRONG_BARS:
        a, b = WRONG_BARS[code]
        bars = bars[(bars.date < a) | (bars.date >= b)]
    bars = bars.astype({c: float for c in ("open", "high", "low", "close")})
    for day, k in ADJUSTED_RAW.get(code, []):
        bars.loc[bars.date < day, ["open", "high", "low", "close"]] *= k
    adj = pd.DataFrame({"date": pd.to_datetime(adj.date).dt.date,
                        "split_f": adj.qfq_factor.astype(float), "div_adj": adj.adjust.astype(float)})
    for day, k in MISSING_SPLITS.get(code, []):
        if not (adj.date == day).any():
            prev = adj[adj.date < day].sort_values("date").tail(1)
            adj = pd.concat([adj, prev.assign(date=day)])
        adj.loc[adj.date < day, "split_f"] *= k
    return bars, adj, first


def _fetch_prices(code: str, member_dates: list[dt.date], periods: list[tuple[str, dt.date, dt.date]]):
    import akshare as ak
    try:
        parts, starts, first = [], [], None
        for c, start, end in reversed(periods):  # 从现在往回接，某一段取不到就到此为止
            if end <= dt.date.fromisoformat(PRICE_START):
                break
            try:
                bars, adj, f0 = _fetch_one_code(ak, c, start, end)
            except Exception as e:  # noqa: BLE001
                if not parts:
                    raise
                log.warning("%s: 改名前的 %s 取不到行情: %s", code, c, e)
                break
            if bars.empty:
                if not parts:
                    raise ValueError("无行情")
                log.warning("%s: 改名前的 %s 没有行情", code, c)
                break
            parts.insert(0, (bars, adj))
            starts.insert(0, start)
            first = f0
        bars, adj = stitch(parts, starts[1:])
        begin = bars.date.min()
        bars = member_segments(bars, member_dates)
        if bars.empty:
            raise ValueError("指数期间无行情")
        if bars.date.min() > begin:  # 更早的行情属于别的证券，上市日从本段起算
            first = bars.date.min()
        bars = bars.assign(code=code, amount=bars.close * bars.volume, turnover=None, pct_chg=None,
                           float_share=None, trade_status=1)
        cols = ["code", "date", "open", "high", "low", "close", "volume", "amount", "turnover", "pct_chg",
                "float_share", "trade_status"]
        return code, first, bars[cols], adj.assign(code=code)[["code", "date", "split_f", "div_adj"]].drop_duplicates("date")
    except Exception as e:  # noqa: BLE001
        log.warning("%s prices: %s", code, e)
        return code, None, None, None


def _em_code(code: str) -> str:
    """东方财富的 B 类股代码用下划线：BRK.B -> BRK_B。"""
    return code.replace(".", "_")


def _em_query(report: str, flt: str, columns: str = "ALL") -> list[dict]:
    """东方财富数据中心查询；没有数据返回空列表，网络错误抛出异常。"""
    def get():
        r = requests.get("https://datacenter.eastmoney.com/securities/api/data/v1/get", timeout=30, params={
            "reportName": report, "columns": columns, "filter": flt, "source": "SECURITIES", "client": "PC",
            "pageNumber": 1, "pageSize": 500})
        r.raise_for_status()
        return r.json()
    return (_retry(get, tries=3).get("result") or {}).get("data") or []


def indicator_frame(code: str, rows: list[dict]) -> pd.DataFrame:
    """单季主要指标 -> us_fin 的列。银行、保险表的收入和 EPS 字段名与一般企业不同，且没有毛利率。"""
    x = pd.DataFrame(rows).sort_values("REPORT_DATE", ascending=False)
    col = lambda *cs: next((pd.to_numeric(x[c], errors="coerce") for c in cs if c in x), np.nan)  # noqa: E731
    eps = pd.Series(col("DILUTED_EPS", "DILUTED_EPS_CS"), index=x.index)
    out = pd.DataFrame({
        "code": code, "report_date": pd.to_datetime(x.REPORT_DATE).dt.date,
        "notice_date": pd.to_datetime(x.NOTICE_DATE).dt.date, "revenue": col("OPERATE_INCOME", "TOTAL_INCOME"),
        "net_profit": col("PARENT_HOLDER_NETPROFIT"), "eps": eps.fillna(col("BASIC_EPS", "BASIC_EPS_CS")),
        "gross_margin": col("GROSS_PROFIT_RATIO"),
        "currency": x["CURRENCY_NAME"] if "CURRENCY_NAME" in x else x.CURRENCY})
    out = out.drop_duplicates("report_date").reset_index(drop=True)
    cap = pd.Series([d + dt.timedelta(days=75) for d in out.report_date], index=out.index)
    out["effective_date"] = [c if pd.isna(n) else min(n, c) for n, c in zip(out.notice_date, cap)]
    out["notice_date"] = out.notice_date.where(out.notice_date.notna(), cap)
    return out


def _report(ak, em: str, table: str, period: str):
    try:
        return ak.stock_financial_us_report_em(em, table, period)
    except TypeError:  # AkShare 对空结果取下标报 TypeError：这家公司没有这种口径的报表
        return None


def _fetch_fin(code: str):
    """返回 (指标表, 报表科目, 是否完整)；东方财富没有这家公司时前两项为 None。"""
    import akshare as ak
    em, x, complete = _em_code(code), None, True
    try:
        for kind in FIN_REPORTS:
            rows = _em_query(f"RPT_USF10_FN_{kind}MAININDICATOR",
                             f'(SECURITY_CODE="{em}")(DATE_TYPE_CODE in ("003","006","007","008"))')
            if rows:
                x = indicator_frame(code, rows)
                break
    except Exception as e:  # noqa: BLE001
        log.warning("%s financials: %r", code, e)
        return None, None, False
    if x is None:
        return None, None, True
    stmts = []
    # 资产负债表：部分公司的"单季报"只有一季度，三种口径合并（时点值，可直接合并）；流量表只取单季
    for kind, table, periods in (("balance", "资产负债表", ("年报", "累计季报", "单季报")),
                                 ("income", "综合损益表", ("单季报",)), ("cashflow", "现金流量表", ("单季报",))):
        for period in periods:
            try:
                t = _retry(lambda: _report(ak, em, table, period), tries=3)
            except Exception as e:  # noqa: BLE001
                log.warning("%s %s %s: %r", code, table, period, e)
                complete = False
                continue
            if t is None:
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
    return x, stmt, complete


def _fetch_industry(code: str):
    try:
        rows = _em_query("RPT_USF10_INFO_ORGPROFILE", f'(SECURITY_CODE="{_em_code(code)}")', "BELONG_INDUSTRY")
        return rows[0]["BELONG_INDUSTRY"] if rows else None
    except Exception as e:  # noqa: BLE001
        log.warning("%s industry: %r", code, e)
        return None


def fin_due(codes: list[str], full: bool = False) -> set[str]:
    """需要请求财报的公司：没取过的，或在市且新一期该出来的。"""
    if full:
        return set(codes)
    seen = query_df("""SELECT c.code, s.status, max(f.report_date) AS last FROM us_fin_check c
                       LEFT JOIN stock_basic s USING (code) LEFT JOIN us_fin f USING (code) GROUP BY 1, 2""")
    today = pd.Timestamp(dt.date.today())
    fresh = seen[(seen.status == 0) | (pd.to_datetime(seen["last"]) + FIN_DUE > today)]
    return set(codes) - set(fresh.code)


def _save_fins(fins: list):
    got = [f for f in fins if f[1] is not None]
    if got:
        upsert_df("us_fin", pd.concat([f[1] for f in got]), ["code", "report_date"])
        stmts = [f[2] for f in got if len(f[2])]
        if stmts:
            upsert_df("us_stmt", pd.concat(stmts), ["code", "kind", "report_date", "item"])
    done = [f[0] for f in fins if f[3]]
    if done:
        upsert_df("us_fin_check", pd.DataFrame({"code": done, "checked": dt.date.today()}), ["code"])


def sync_us(skip_financials: bool = False, full: bool = False, only: list[str] | None = None):
    """only: 只重新请求这些代码（修数据用）。full: 忽略"已取过"的记录，全部重新请求（财报更正、数据修复时用）。"""
    from backend.factors.us_build import build_us
    with use_market("us"):
        changes = _changes()
        names = sync_members(changes)
        codes = list(names)
        sync_index()
        m = query_df("SELECT index_code, code, date FROM index_member")
        m["date"] = pd.to_datetime(m.date).dt.date
        member_dates = {c: list(g.date) for c, g in m.groupby("code")}
        cur = {i: set(g.code[g.date == g.date.max()]) for i, g in m.groupby("index_code")}
        old = query_df("SELECT * FROM stock_basic")
        gone = set() if full else set(old.code[old.status == 0]) - cur["spx"] - cur["ndx"]
        todo = [c for c in codes if c not in gone]
        due = set() if skip_financials else fin_due(codes, full)
        if only is not None:
            todo, due = [c for c in codes if c in only], due & set(only)
        periods = {c: code_periods(changes, c) for c in todo}
        log.info("us: %d symbols, %d prices, %d financials to fetch", len(codes), len(todo), len(due))

        # 行情（新浪）与财报（东方财富）是两个来源，各用一组线程同时跑；分批落盘，中断后可续
        bars, fins, first = [], [], {}
        n_px = n_fin = 0

        def flush_bars():
            if bars:
                cs = [b[0] for b in bars]
                with connect(read_only=False) as con:  # 整只替换，避免残留旧数据
                    for t in ("daily_bar", "us_adj"):
                        con.execute(f"DELETE FROM {t} WHERE code IN (SELECT unnest(?::VARCHAR[]))", [cs])
                upsert_df("daily_bar", pd.concat([b[2] for b in bars]), ["code", "date"])
                upsert_df("us_adj", pd.concat([b[3] for b in bars]), ["code", "date"])
                bars.clear()

        with ThreadPoolExecutor(ETL_WORKERS) as px, ThreadPoolExecutor(ETL_WORKERS) as fx:
            # 新浪接口依赖 V8，多线程同时首次初始化会崩溃：先在主线程跑一只
            head = _fetch_prices(todo[0], member_dates[todo[0]], periods[todo[0]])
            jobs = {px.submit(_fetch_prices, c, member_dates[c], periods[c]): "px" for c in todo[1:]}
            jobs |= {fx.submit(lambda c=c: (c, *_fetch_fin(c))): "fin" for c in sorted(due)}
            jobs[px.submit(lambda: head)] = "px"
            for f in as_completed(jobs):
                r = f.result()
                if jobs[f] == "px":
                    n_px += 1
                    if r[2] is not None and len(r[2]):
                        bars.append(r)
                        first[r[0]] = r[1]
                    if len(bars) >= 40:
                        flush_bars()
                        log.info("prices %d/%d", n_px, len(todo))
                else:
                    n_fin += 1
                    fins.append(r)
                    if len(fins) >= 40:
                        _save_fins(fins)
                        fins.clear()
                        log.info("financials %d/%d", n_fin, len(due))
        flush_bars()
        _save_fins(fins)

        known = old.set_index("code")
        span = query_df("SELECT code, min(date) AS a, max(date) AS b FROM daily_bar GROUP BY code").set_index("code")
        have = [c for c in codes if c in span.index]  # 本次没取到但库里有的，沿用旧行情
        kept = [c for c in have if c in todo and c not in first]
        need = [c for c in have if c not in known.index or pd.isna(known.industry[c])]
        with ThreadPoolExecutor(ETL_WORKERS) as ex:
            industry = dict(zip(need, ex.map(_fetch_industry, need)))
        last_day = pd.Timestamp(span.b.max())
        rows = []
        for c in have:
            end = pd.Timestamp(span.b[c])
            out = c not in cur["spx"] | cur["ndx"] and end < last_day - pd.Timedelta(days=10)
            src = [i for i in ("spx", "ndx") if c in cur[i]] or [i for i in ("spx", "ndx") if c in set(m.code[m.index_code == i])]
            rows.append({"code": c, "name": names[c], "industry": industry.get(c) or (known.industry.get(c)),
                         "ipo_date": first.get(c) or pd.Timestamp(known.ipo_date.get(c, span.a[c])).date(),
                         "out_date": end.date() if out else None, "status": 0 if out else 1,
                         "in_universe": c in cur["spx"] | cur["ndx"], "universe_src": "+".join(src)})
        # 退市后代码被新公司使用，东方财富给的是新公司的财报：首份财报晚于退市日的一律不要
        ff = query_df("SELECT code, min(report_date) AS a FROM us_fin GROUP BY code").set_index("code").a
        wrong = [r["code"] for r in rows if r["out_date"] and r["code"] in ff.index
                 and pd.Timestamp(ff[r["code"]]).date() > r["out_date"]]
        for r in rows:
            if r["code"] in wrong:
                r["industry"] = None
        with connect(read_only=False) as con:
            for t in ("us_fin", "us_stmt"):
                con.execute(f"DELETE FROM {t} WHERE code IN (SELECT unnest(?::VARCHAR[]))", [wrong])
            con.execute("DELETE FROM stock_basic")
            for t in ("daily_bar", "us_adj", "us_fin", "us_stmt"):  # 不再属于范围内的代码（如已改名的旧代码）
                con.execute(f"DELETE FROM {t} WHERE code NOT IN (SELECT unnest(?::VARCHAR[]))", [codes])
        upsert_df("stock_basic", pd.DataFrame(rows), ["code"])
        missing = sorted(set(codes) - set(have))
        log_etl("prices", "partial" if kept else "ok",
                f"{len(have)}/{len(codes)}; 沿用旧行情: {' '.join(kept) or '无'}; missing: {' '.join(missing)}")
        if not skip_financials:
            n = query_df("SELECT count(DISTINCT code) n FROM us_fin").n[0]
            log_etl("financials", "ok", f"{n}/{len(have)} companies, {len(due)} requested")
        sync_fx()
        build_tables()
        build_us()
        n = query_df("SELECT count(*) n FROM factor_daily").n[0]
        log.info("us done: %d symbols, %d missing, %d factor rows", len(have), len(missing), n)
