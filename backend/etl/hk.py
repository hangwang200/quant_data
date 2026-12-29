"""港股数据：中证港股通综合（930930）成分 + 全部 A+H 公司，写入 data/hk.duckdb。

恒生综合指数（HSCI）的完整名单是收费数据，官网只公开前 10 大；这里用"中证港股通综合"代替，它收录全部港股通标的。
来源：成分股与港股通中国100 指数为中证官网；行情、复权、恒生系列指数为新浪；财报、行业、A/H 代码对应为东方财富；
汇率为外管局人民币中间价。
局限：成分股只有当前名单，没有历史，也没有已退市公司，历史回测有幸存者偏差。
"""
from __future__ import annotations

import datetime as dt
import io
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed

import numpy as np
import pandas as pd
import requests

from backend.config import ETL_WORKERS, PRICE_START
from backend.db.conn import connect, log_etl, query_df, upsert_df
from backend.etl.sina_src import _retry
from backend.market import use_market

log = logging.getLogger("hk")
MEMBERS = {"hkc": "930930", "hkc100": "930957"}     # 中证港股通综合、中证港股通中国100
INDEXES = {"hk.HSI": "HSI", "hk.HSCEI": "HSCEI", "hk.HSTECH": "HSTECH", "hk.VHSI": "VHSI",
           "hk.HSCI": "HSCI", "hk.HSAHP": "HSAHP"}  # 后两个新浪只有最近几个月
CONS_URL = "https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/autofile/cons/{}cons.xls"
EM_URL = "https://datacenter.eastmoney.com/securities/api/data/v1/get"
UA = {"User-Agent": "Mozilla/5.0"}
FIN_COLS = {"REPORT_DATE": "report_date", "DATE_TYPE_CODE": "kind", "OPERATE_INCOME": "op_income", "PER_OI": "per_oi",
            "HOLDER_PROFIT": "net_profit", "BASIC_EPS": "eps", "BPS": "bps", "GROSS_PROFIT_RATIO": "gross_margin",
            "OPERATE_INCOME_YOY": "revenue_yoy", "HOLDER_PROFIT_YOY": "net_profit_yoy", "ROE_AVG": "roe",
            "ROE_YEARLY": "roe_ann", "PER_NETCASH_OPERATE": "ocf_ps"}


def csindex_members(symbol: str) -> pd.DataFrame:
    """中证官网当前成分：code（6 位或 H 股 5 位数字）, name。文件较大，网络慢时需要重试。"""
    def get():
        r = requests.get(CONS_URL.format(symbol), timeout=90, headers=UA)
        r.raise_for_status()
        return pd.read_excel(io.BytesIO(r.content), dtype=str)
    d = _retry(get, tries=4)
    return pd.DataFrame({"code": d.iloc[:, 4].str.strip(), "name": d.iloc[:, 5].str.strip()})


def hk_code(x: str) -> str:
    return "hk." + x.split(".")[0].zfill(5)


def _em(report: str, flt: str, columns: str = "ALL", source: str = "F10") -> list[dict]:
    def page(n):
        r = requests.get(EM_URL, timeout=30, headers=UA, params={
            "reportName": report, "columns": columns, "filter": flt, "pageSize": 500, "pageNumber": n,
            "source": source, "client": "PC"})
        r.raise_for_status()
        return r.json().get("result") or {}
    first = _retry(lambda: page(1))
    rows = first.get("data") or []
    for n in range(2, (first.get("pages") or 1) + 1):
        rows += _retry(lambda: page(n)).get("data") or []
    return rows


def _chunks(xs: list, n: int):
    return [xs[i:i + n] for i in range(0, len(xs), n)]


def _in(codes: list[str]) -> str:
    return "(" + ",".join(f'"{c[3:]}.HK"' for c in codes) + ")"


def sync_pairs() -> pd.DataFrame:
    """A+H 公司对应表：腾讯给出有 H 股的公司，东方财富给出对应的 A 股代码（按代码匹配，不靠名称）。"""
    import akshare as ak
    h = [hk_code(c) for c in _retry(ak.stock_zh_ah_name_tx)["代码"].astype(str)]
    rows = []
    for part in _chunks(sorted(set(h)), 60):
        rows += _em("RPT_F10_BASIC_ORGINFO", f"(STR_CODEH in {_in(part)})", "SECUCODE,STR_CODEH,SECURITY_NAME_ABBR", "HSF10")
    d = pd.DataFrame(rows)
    out = pd.DataFrame({"code": [s[-2:].lower() + "." + s[:6] for s in d.SECUCODE], "h_code": d.STR_CODEH.map(hk_code),
                        "name": d.SECURITY_NAME_ABBR})
    out = out[out.code.str.match(r"^(sh|sz)\.[036]")].drop_duplicates("code")   # 去掉 B 股与北交所
    with use_market("cn"):
        with connect(read_only=False) as con:
            con.execute("DELETE FROM ah_pair")
        upsert_df("ah_pair", out, ["code"])
    log.info("ah pairs: %d (tencent %d)", len(out), len(h))
    return out


def sync_members() -> dict[str, str]:
    """港股通综合、港股通中国100 当前成分，按月累积快照。返回 {代码: 名称}。"""
    today, names = dt.date.today(), {}
    for index, symbol in MEMBERS.items():
        d = csindex_members(symbol)
        d["code"] = d.code.map(hk_code)
        if len(d) < 50:
            raise ValueError(f"{symbol} 成分只有 {len(d)} 只，疑似数据源异常")
        names |= dict(zip(d.code, d.name))
        with connect(read_only=False) as con:   # 当月只留最新一份
            con.execute("DELETE FROM index_member WHERE index_code = ? AND date_trunc('month', date) = date_trunc('month', ?::DATE)",
                        [index, today])
        upsert_df("index_member", pd.DataFrame({"index_code": index, "date": today, "code": d.code.unique()}),
                  ["index_code", "date", "code"])
    return names


def sync_index():
    import akshare as ak
    frames = []
    for code, symbol in INDEXES.items():
        try:
            d = _retry(lambda: ak.index_hk_daily_sina(symbol=symbol))
            d["date"] = pd.to_datetime(d.date).dt.date
            frames.append(d.assign(code=code))
        except Exception as e:  # noqa: BLE001
            log.warning("%s: %r", code, e)
    try:
        r = _retry(lambda: requests.get("https://www.csindex.com.cn/csindex-home/perf/index-perf", timeout=40, headers=UA, params={
            "indexCode": "930957", "startDate": "20141101", "endDate": dt.date.today().strftime("%Y%m%d")}))
        d = pd.DataFrame(r.json()["data"])
        frames.append(pd.DataFrame({"code": "hk.HKC100", "date": pd.to_datetime(d.tradeDate).dt.date, "open": d.open,
                                    "high": d.high, "low": d.low, "close": d.close}))
    except Exception as e:  # noqa: BLE001
        log.warning("930957: %r", e)
    out = []
    for d in frames:
        d = d[(d.date >= dt.date.fromisoformat(PRICE_START)) & (pd.to_numeric(d.close) > 0)].sort_values("date").drop_duplicates("date")
        out.append(d.assign(amount=None, pct_chg=pd.to_numeric(d.close).pct_change() * 100)[
            ["code", "date", "open", "high", "low", "close", "amount", "pct_chg"]])
    n = upsert_df("index_daily", pd.concat(out), ["code", "date"])
    log_etl("index", "ok", f"{n} rows")


def adj_table(raw: pd.DataFrame) -> pd.DataFrame:
    """新浪后复权因子（后复权价 = 价 × hfq_factor + cash）-> 当前股本口径的 split_f、div_adj。"""
    a = pd.DataFrame({"date": pd.to_datetime(raw.date).dt.date, "f": raw.hfq_factor.astype(float),
                      "c": raw.cash.astype(float)}).sort_values("date").drop_duplicates("date", keep="last")
    last = a.f.iloc[-1]
    return pd.DataFrame({"date": a.date, "split_f": a.f / last, "div_adj": a.c / last})


def _fetch_prices(code: str):
    import akshare as ak
    try:
        b = _retry(lambda: ak.stock_hk_hist_sina(symbol=code[3:], adjust=""))
        a = adj_table(_retry(lambda: ak.stock_hk_hist_sina(symbol=code[3:], adjust="hfq-factor")))
        b["date"] = pd.to_datetime(b.date).dt.date
        first = b.date.min()
        b = b[(b.date >= dt.date.fromisoformat(PRICE_START)) & (b.close > 0) & (b.volume > 0)].drop_duplicates("date").sort_values("date")
        if b.empty:
            raise ValueError("无行情")
        amount = b.amount.where(b.amount > 0, b.close * b.volume)
        b = b.assign(code=code, amount=amount, turnover=None, pct_chg=None, float_share=None, trade_status=1)
        return code, first, b[["code", "date", "open", "high", "low", "close", "volume", "amount", "turnover", "pct_chg",
                               "float_share", "trade_status"]], a.assign(code=code)[["code", "date", "split_f", "div_adj"]]
    except Exception as e:  # noqa: BLE001
        log.warning("%s prices: %r", code, e)
        return code, None, None, None


def sync_prices(codes: list[str]) -> dict:
    """整只重取（复权因子会随分红变化）。抓取失败的保留旧行情。返回 {代码: 上市首日}。"""
    first, buf = {}, []

    def flush():
        if buf:
            cs = [b[0] for b in buf]
            with connect(read_only=False) as con:
                for t in ("daily_bar", "hk_adj"):
                    con.execute(f"DELETE FROM {t} WHERE code IN (SELECT unnest(?::VARCHAR[]))", [cs])
            upsert_df("daily_bar", pd.concat([b[2] for b in buf]), ["code", "date"])
            upsert_df("hk_adj", pd.concat([b[3] for b in buf]), ["code", "date"])
            buf.clear()

    head = _fetch_prices(codes[0])   # 新浪接口依赖 V8，先在主线程初始化
    with ThreadPoolExecutor(ETL_WORKERS) as ex:
        jobs = [ex.submit(_fetch_prices, c) for c in codes[1:]] + [ex.submit(lambda: head)]
        for k, f in enumerate(as_completed(jobs), 1):
            r = f.result()
            if r[2] is not None:
                first[r[0]] = r[1]
                buf.append(r)
            if len(buf) >= 60:
                flush()
                log.info("hk prices %d/%d", k, len(codes))
    flush()
    failed = sorted(set(codes) - set(first))
    log_etl("prices", "ok" if not failed else "partial", f"{len(first)}/{len(codes)}; 未取到: {' '.join(failed) or '无'}")
    return first


def sync_financials(codes: list[str]):
    n = 0
    for part in _chunks(codes, 8):   # 每家最多约 100 期，8 家一批
        rows = _em("RPT_HKF10_FN_MAININDICATOR", f"(SECUCODE in {_in(part)})")
        if not rows:
            continue
        d = pd.DataFrame(rows)
        x = d[list(FIN_COLS)].rename(columns=FIN_COLS).assign(code="hk." + d.SECURITY_CODE)
        x["report_date"] = pd.to_datetime(x.report_date).dt.date
        for c in set(FIN_COLS.values()) - {"report_date", "kind"}:
            x[c] = pd.to_numeric(x[c], errors="coerce")
        n += upsert_df("hk_fin", x.drop_duplicates(["code", "report_date"]), ["code", "report_date"])
    log_etl("financials", "ok", f"{n} rows")


def sync_fx():
    import akshare as ak
    d = _retry(ak.fx_central_parity_safe)
    x = pd.DataFrame({"date": pd.to_datetime(d["日期"]).dt.date, "hkdcny": pd.to_numeric(d["港元"], errors="coerce") / 100}).dropna()
    with use_market("cn"):
        upsert_df("hkd_rate", x[x.date >= dt.date(2005, 1, 1)], ["date"])


def effective_date(report_date: dt.date, annual: bool) -> dt.date:
    """数据源没有公告日，按上市规则的最迟披露时间：年报 3 个月，中报 2 个月；自愿披露的季报也按 2 个月。"""
    return report_date + dt.timedelta(days=92 if annual else 62)


def valuation_frame(fin: pd.DataFrame, adj: pd.DataFrame, rate: pd.Series) -> pd.DataFrame:
    """hk_fin -> 每期的总股本（当前股本口径）、TTM 净利润和净资产（港元）。rate: 日期索引的 1 港元 = x 人民币。"""
    out = []
    adj = {c: g.sort_values("date") for c, g in adj.groupby("code")}
    for code, g in fin.groupby("code"):
        g = g.sort_values("report_date").reset_index(drop=True)
        a, d = adj.get(code), pd.to_datetime(g.report_date)
        k = np.ones(len(g))
        if a is not None:
            i = np.searchsorted(pd.to_datetime(a.date).to_numpy(), d.to_numpy(), side="right") - 1
            k = a.split_f.to_numpy()[np.maximum(i, 0)]
        shares = (g.op_income / g.per_oi.where(g.per_oi != 0)).where(lambda s: s > 0) / k   # 当时股本折到现在的口径
        now = shares.dropna()
        by_date = dict(zip(d, g.net_profit))
        annual = g[g.kind == "001"]
        ttm = []
        for t, kind, np_ in zip(d, g.kind, g.net_profit):
            if kind == "001":
                ttm.append(np_)
                continue
            prev = annual[pd.to_datetime(annual.report_date) < t]
            ly = by_date.get(t - pd.DateOffset(years=1) + pd.offsets.MonthEnd(0))
            fresh = len(prev) and (t - pd.Timestamp(prev.report_date.iloc[-1])).days < 320
            ttm.append(np_ + prev.net_profit.iloc[-1] - ly if fresh and ly is not None else np.nan)
        r = rate.reindex(rate.index.union(d)).ffill().reindex(d).to_numpy()
        out.append(pd.DataFrame({
            "code": code, "report_date": g.report_date, "shares": shares, "np_ttm": np.array(ttm, dtype=float) / r,
            "equity": g.bps * (now.iloc[-1] if len(now) else np.nan) / r,
            "effective_date": [effective_date(pd.Timestamp(x).date(), y == "001") for x, y in zip(g.report_date, g.kind)]}))
    return pd.concat(out, ignore_index=True)


def build_tables():
    """须在 use_market("hk") 内调用。"""
    with use_market("cn"):
        fx = query_df("SELECT date, hkdcny FROM hkd_rate ORDER BY date")
    rate = pd.Series(fx.hkdcny.to_numpy(), index=pd.to_datetime(fx.date))
    fin = query_df("SELECT * FROM hk_fin")
    val = valuation_frame(fin, query_df("SELECT * FROM hk_adj"), rate)
    m = fin.merge(val, on=["code", "report_date"])
    r = rate.reindex(rate.index.union(pd.to_datetime(m.report_date).unique())).ffill().reindex(pd.to_datetime(m.report_date)).to_numpy()
    names = query_df("SELECT code, name, industry FROM stock_basic")
    m = m.merge(names, on="code", how="left")
    fr = pd.DataFrame({
        "code": m.code, "report_date": m.report_date, "name": m["name"], "announce_date": m.effective_date,
        "effective_date": m.effective_date, "revenue": m.op_income / r, "revenue_yoy": m.revenue_yoy,
        "net_profit": m.net_profit / r, "net_profit_yoy": m.net_profit_yoy, "eps": m.net_profit / r / m.shares,
        "bps": m.equity / m.shares, "roe": m.roe, "roe_ann": m.roe_ann, "gross_margin": m.gross_margin,
        "ocf_ps": m.ocf_ps / r, "industry_em": m.industry, "is_annual": m.kind == "001"})
    # 与其他市场的现金流口径统一：经营现金流总额 = 每股值 × 当时股本
    raw_shares = m.op_income / m.per_oi.where(m.per_oi != 0)
    fe = pd.DataFrame({"code": m.code, "report_date": m.report_date, "notice_date": m.effective_date,
                       "effective_date": m.effective_date, "op_cash_net": m.ocf_ps * raw_shares / r})
    with connect(read_only=False) as con:
        for table, df in (("hk_val", val), ("financial_report", fr), ("fin_extra", fe)):
            df = df.replace([np.inf, -np.inf], np.nan)
            con.register("_in", df)
            cols = ", ".join(df.columns)
            con.execute(f"DELETE FROM {table}")
            con.execute(f"INSERT INTO {table} ({cols}) SELECT {cols} FROM _in")
            con.unregister("_in")
        con.execute("DELETE FROM dividend")
        con.execute("""
            INSERT INTO dividend (code, report_date, name, dps, ex_date, progress)
            SELECT x.code, x.date, s.name, x.dps, x.date, '已实施'
            FROM (SELECT b.code, b.date, round(coalesce(a.div_adj, 0) - lag(coalesce(a.div_adj, 0))
                                               OVER (PARTITION BY b.code ORDER BY b.date), 4) AS dps
                  FROM daily_bar b ASOF LEFT JOIN hk_adj a ON b.code = a.code AND b.date >= a.date) x
            JOIN stock_basic s USING (code) WHERE x.dps > 0""")


def exchange_ah_prices():
    """把对方市场的不复权收盘价写进两个库，供 AH 溢价率因子使用。"""
    with use_market("cn"):
        pair = query_df("SELECT code, h_code FROM ah_pair")
        a = query_df("SELECT code, date, close FROM daily_bar WHERE code IN (SELECT code FROM ah_pair)")
        fx = query_df("SELECT date, hkdcny FROM hkd_rate")
    with use_market("hk"):
        h = query_df("SELECT code AS h_code, date, close FROM daily_bar WHERE code IN (SELECT unnest(?::VARCHAR[]))", [pair.h_code.tolist()])
        with connect(read_only=False) as con:
            con.execute("DELETE FROM hkd_rate")
        upsert_df("hkd_rate", fx, ["date"])
    for mkt, df in (("cn", h.merge(pair, on="h_code")), ("hk", a.merge(pair, on="code").assign(code=lambda x: x.h_code))):
        with use_market(mkt):
            with connect(read_only=False) as con:
                con.execute("DELETE FROM ah_price")
            upsert_df("ah_price", df[["code", "date", "close"]].rename(columns={"close": "other_close"}), ["code", "date"])


def sync_hk(ah_only: bool = False, skip_financials: bool = False):
    """ah_only: 只更新 A+H 公司的 H 股行情和溢价率（约 2 分钟），不更新成分、财报。"""
    from backend.factors.build import build_all
    from backend.factors.hk_build import build_hk
    from backend.etl.vix import sync_vix  # noqa: F401 — 港股恐慌指数 VHSI 已随指数一起更新
    pair = sync_pairs()
    sync_fx()
    with use_market("hk"):
        sync_index()
        known = query_df("SELECT * FROM stock_basic").set_index("code")
        if ah_only and len(known):
            names, codes = known.name.to_dict(), sorted(set(pair.h_code) & set(known.index))
        else:
            names = sync_members()
            codes = sorted(set(names) | set(pair.h_code))
        first = sync_prices(codes)
        if not (ah_only and len(known)):
            info = {}
            for part in _chunks(codes, 50):
                info |= {"hk." + x["SECURITY_CODE"]: x for x in
                         _em("RPT_HKF10_INFO_ORGPROFILE", f"(SECUCODE in {_in(part)})", "SECURITY_CODE,SECURITY_NAME_ABBR,BELONG_INDUSTRY,LISTING_DATE")}
            m = query_df("SELECT index_code, code FROM index_member WHERE date = (SELECT max(date) FROM index_member)")
            src = m.groupby("code").index_code.agg(lambda s: "+".join(sorted(s))).to_dict()
            have = set(query_df("SELECT DISTINCT code FROM daily_bar").code)
            rows = []
            for c in (set(codes) | set(known.index)) & have:
                i = info.get(c, {})
                old = known.loc[c] if c in known.index else {}
                ipo = i.get("LISTING_DATE") or old.get("ipo_date") or first.get(c)
                rows.append({"code": c, "name": i.get("SECURITY_NAME_ABBR") or names.get(c) or old.get("name") or c,
                             "industry": i.get("BELONG_INDUSTRY") or old.get("industry"), "ipo_date": pd.Timestamp(ipo).date() if ipo else None,
                             "status": 1, "in_universe": c in codes, "universe_src": src.get(c)})
            with connect(read_only=False) as con:
                con.execute("DELETE FROM stock_basic")
            upsert_df("stock_basic", pd.DataFrame(rows), ["code"])
            if not skip_financials:
                sync_financials(codes)
            build_tables()
    exchange_ah_prices()
    with use_market("hk"):
        build_hk()
        n = query_df("SELECT count(*) n, count(DISTINCT code) k, max(date) d FROM factor_daily").iloc[0]
        log.info("hk done: %d stocks, %d rows, latest %s", n.k, n.n, n.d)
    log.info("rebuilding A-share factors with AH premium ...")
    build_all()
