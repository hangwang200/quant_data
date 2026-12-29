"""美股：成分股快照、代码复用切段、拆股与分红复权、市场隔离。"""
import asyncio
import datetime as dt

import pandas as pd
import pytest

from backend.db import conn
from backend.etl import us
from backend.etl.us import code_periods, indicator_frame, member_segments, month_end_snapshots, rename_chain, spx_snapshots, stitch
from backend.etl.us_derive import quarter_end, year_to_date
from backend.factors.us_build import build_us
from backend.market import MarketMiddleware, current, use_market

D = dt.date


def test_month_end_snapshots_applies_changes_and_renames():
    doc = {"tickers_on_Jan_1": ["AAA", "FB"], "changes": {"2020-02-10": {"difference": ["AAA"], "union": ["ON"]}}}
    s = month_end_snapshots({2020: doc}, D(2020, 3, 15))
    assert s == {D(2020, 1, 31): {"AAA", "META"}, D(2020, 2, 29): {"ON", "META"}, D(2020, 3, 15): {"ON", "META"}}


def test_member_segments_drops_reused_ticker():
    bars = pd.DataFrame({"date": [D(2018, 1, 2), D(2018, 1, 3), D(2025, 5, 1)]})
    assert member_segments(bars, [D(2018, 1, 31), D(2018, 1, 2)]).date.tolist() == [D(2018, 1, 2), D(2018, 1, 3)]


def test_split_and_dividend_adjustment(tmp_path, monkeypatch):
    monkeypatch.setattr(conn, "US_DB_PATH", tmp_path / "us.duckdb")
    days = [D(2020, 1, 2), D(2020, 1, 3), D(2020, 1, 6)]
    with use_market("us"):
        conn.upsert_df("stock_basic", pd.DataFrame([{"code": "X", "name": "X", "ipo_date": days[0], "status": 1}]),
                       ["code"])
        # 第 2 天 1 拆 2（原始价 100 -> 50），第 3 天除息 1 元（50 -> 49）：总收益应为 0
        conn.upsert_df("daily_bar", pd.DataFrame(
            [{"code": "X", "date": d, "open": p, "high": p, "low": p, "close": p, "volume": 10.0, "amount": p * 10}
             for d, p in zip(days, [100.0, 50.0, 49.0])]), ["code", "date"])
        conn.upsert_df("us_adj", pd.DataFrame({"code": "X", "date": [D(1970, 1, 1), days[1], days[2]],
                                               "split_f": [0.5, 1.0, 1.0], "div_adj": [-1.0, -1.0, 0.0]}),
                       ["code", "date"])
        build_us()
        f = conn.query_df("SELECT close_hfq, ret, dividend_yield FROM factor_daily ORDER BY date")
    assert f.close_hfq.tolist() == pytest.approx([50.0, 50.0, 50.0])
    assert f.ret.iloc[1:].tolist() == pytest.approx([0.0, 0.0])
    assert f.dividend_yield.iloc[-1] == pytest.approx(1 / 49 * 100)
    # 不影响 A 股库
    assert conn.db_path() != tmp_path / "us.duckdb"


def test_quarter_snapping_and_year_to_date():
    assert quarter_end(D(2026, 1, 25)) == D(2025, 12, 31)
    assert quarter_end(D(2026, 9, 26)) == D(2026, 9, 30)
    df = pd.DataFrame({"code": "X", "report_date": [D(2024, 3, 31), D(2024, 6, 30), D(2024, 12, 31), D(2025, 3, 31)],
                       "v": [1.0, 2.0, 4.0, 8.0]})
    out = year_to_date(df, ["v"]).v
    assert out.iloc[:2].tolist() == [1.0, 3.0] and pd.isna(out.iloc[2]) and out.iloc[3] == 8.0  # 缺三季度


def test_market_header_selects_database():
    async def app(scope, receive, send):
        seen.append(current())

    seen: list = []
    for headers in ([(b"x-market", b"us")], []):
        asyncio.run(MarketMiddleware(app)({"type": "http", "headers": headers}, None, None))
    assert seen == ["us", "cn"]


def test_ads_eps_and_fx_rates():
    import pandas as pd

    from backend.etl.us_derive import eps_current, period_rates, usd_rates

    fin = pd.DataFrame({"code": ["PDD", "BIDU", "BIDU", "AAPL"], "eps": [5.0, 100.0, 1.0, 8.0],
                        "net_profit": [2.95e10, 3.5e9, 3e9, 1e10], "split_f": [1.0, 1.0, 1.0, 0.25]})
    assert eps_current(fin).tolist() == [20.0, 10.0, 8.0, 2.0]

    fx = usd_rates(pd.DataFrame({"日期": ["2026-06-30", "2026-09-30"], "美元": [700.0, 800.0],
                                 "欧元": [770.0, 880.0], "卢布": [1000.0, 1000.0]}))
    p = pd.DataFrame({"code": list("abc"), "report_date": ["2026-09-30"] * 3, "currency": ["人民币", "欧元", "美元"]})
    r = period_rates(p, fx)
    assert [round(x, 4) for x in r.end_rate] == [0.125, 1.1, 1.0]


def test_rename_chain_is_date_aware():
    ch = pd.DataFrame([("2017-11-16", "add", "WELL", "rename", "HCN"), ("2019-11-05", "add", "GEN1", "rename", "SYMC"),
                       ("2022-11-08", "add", "GEN", "rename", "GEN1"), ("2020-01-01", "add", "ZZ", "replacement", "YY")],
                      columns=["date", "action", "ticker", "reason", "related"])
    now = rename_chain(ch)
    assert now("SYMC", D(2016, 1, 31)) == "GEN"      # 连续改名
    assert now("SYMC", D(2020, 1, 31)) == "SYMC"     # 改名之后出现的同名代码是另一家公司
    assert now("YY", D(2016, 1, 31)) == "YY"         # 替换不是改名


def test_spx_snapshots_uses_list_effective_on_date():
    h = pd.DataFrame({"date": ["2020-01-02", "2020-02-03"], "tickers": ["A,BRK.B", "A,C"]})
    assert spx_snapshots(h, [D(2020, 1, 31), D(2020, 2, 3)]) == {D(2020, 1, 31): {"A", "BRK.B"}, D(2020, 2, 3): {"A", "C"}}


def test_indicator_frame_for_banks():
    x = indicator_frame("JPM", [dict(REPORT_DATE="2026-09-30", NOTICE_DATE=None, TOTAL_INCOME=50, CURRENCY="USD", CURRENCY_NAME="美元",
                                     PARENT_HOLDER_NETPROFIT=15, BASIC_EPS_CS=5.58, DILUTED_EPS_CS=None)]).iloc[0]
    assert (x.revenue, x.eps, x.currency, x.effective_date) == (50, 5.58, "美元", D(2026, 12, 14))
    assert pd.isna(x.gross_margin)


def test_failed_price_fetch_keeps_old_bars(tmp_path, monkeypatch):
    """一次抓取失败不能让公司从库里消失；已退市且取过的不再请求。"""
    monkeypatch.setattr(conn, "US_DB_PATH", tmp_path / "us.duckdb")
    today = dt.date.today()
    days = [d.date() for d in pd.bdate_range(end=today, periods=80)]
    asked, fail = [], set()

    def members(changes):
        rows = [(i, today, c) for i, c in (("spx", "AAA"), ("spx", "BBB"), ("ndx", "AAA"))] + [("spx", days[0], "OLD")]
        with conn.connect(read_only=False) as con:
            con.execute("DELETE FROM index_member")
        conn.upsert_df("index_member", pd.DataFrame(rows, columns=["index_code", "date", "code"]), ["index_code", "date", "code"])
        return {"AAA": "A Co", "BBB": "B Co", "OLD": "Old Co"}

    def prices(code, dates, periods):
        asked.append(code)
        if code in fail:
            return code, None, None, None
        ds = days[:30] if code == "OLD" else days
        bars = pd.DataFrame({"code": code, "date": ds, "open": 10.0, "high": 10.0, "low": 10.0, "close": 10.0, "volume": 1e6, "amount": 1e7,
                             "turnover": None, "pct_chg": None, "float_share": None, "trade_status": 1})
        return code, ds[0], bars, pd.DataFrame({"code": [code], "date": [D(1970, 1, 1)], "split_f": [1.0], "div_adj": [0.0]})

    for name, f in dict(sync_members=members, _fetch_prices=prices, _fetch_industry=lambda c: "银行", sync_fx=lambda: None,
                        build_tables=lambda: None, sync_index=lambda: None, sync_vix=lambda: None,
                        _changes=lambda: pd.DataFrame(columns=["date", "action", "ticker", "reason", "related"])).items():
        monkeypatch.setattr(us, name, f)
    us.sync_us(skip_financials=True)
    fail.add("BBB")
    asked.clear()
    us.sync_us(skip_financials=True)
    assert sorted(asked) == ["AAA", "BBB"]
    with use_market("us"):
        b = conn.query_df("SELECT code, status, in_universe, universe_src FROM stock_basic ORDER BY code")
        assert b.values.tolist() == [["AAA", 1, True, "spx+ndx"], ["BBB", 1, True, "spx"], ["OLD", 0, False, "spx"]]
        assert conn.query_df("SELECT count(*) n FROM daily_bar WHERE code = 'BBB'").n[0] == 80
        # 同时属于两个指数的股票在市场指标里只算一次
        assert conn.query_df("SELECT n FROM market_sentiment ORDER BY date DESC LIMIT 1").n[0] == 2


def test_code_periods():
    ch = pd.DataFrame([("2023-06-07", "add", "FI", "rename", "FISV"), ("2025-11-11", "add", "FISV", "rename", "FI"),
                       ("2020-03-03", "add", "TT", "rename", "IR"), ("2023-08-30", "add", "COR", "rename", "ABC")],
                      columns=["date", "action", "ticker", "reason", "related"])
    lo, hi = D.min, D.max
    assert code_periods(ch, "FISV") == [("FISV", lo, D(2023, 6, 7)), ("FI", D(2023, 6, 7), D(2025, 11, 11)), ("FISV", D(2025, 11, 11), hi)]
    assert code_periods(ch, "COR") == [("ABC", lo, D(2023, 8, 30)), ("COR", D(2023, 8, 30), hi)]
    assert code_periods(ch, "IR") == [("IR", D(2020, 3, 3), hi)]   # 旧 IR 已改名 TT，之前的行情不是现在这家
    assert code_periods(ch, "TT") == [("IR", lo, D(2020, 3, 3)), ("TT", D(2020, 3, 3), hi)]
    assert code_periods(ch, "AAPL") == [("AAPL", lo, hi)]


def test_stitch_converts_old_code_to_current_basis():
    bars = lambda days, px: pd.DataFrame({"date": days, "close": px})  # noqa: E731
    adj = lambda rows: pd.DataFrame(rows, columns=["date", "split_f", "div_adj"])  # noqa: E731
    d = [D(2020, 1, i) for i in (2, 3, 6, 7, 8)]
    # 旧代码 100 元、除息 2 元到 98；改名当天 1 拆 2 -> 49；之后新代码除息 1 元 -> 48
    old = (bars(d[:2], [100.0, 98.0]), adj([(D(1900, 1, 1), 1.0, -2.0), (d[1], 1.0, 0.0)]))
    new = (bars(d[2:], [49.0, 49.0, 48.0]), adj([(D(1900, 1, 1), 0.5, -1.0), (d[2], 1.0, -1.0), (d[4], 1.0, 0.0)]))
    b, a = stitch([old, new], [d[2]])
    m = pd.merge_asof(b.assign(date=pd.to_datetime(b.date)), a.assign(date=pd.to_datetime(a.date)).sort_values("date"), on="date")
    assert (m.close * m.split_f + m.div_adj).tolist() == pytest.approx([48.0] * 5)


def test_saved_formulas_are_cached_per_market(tmp_path, monkeypatch):
    """两个市场的请求同时进来时，不能读到对方的公式因子。"""
    from concurrent.futures import ThreadPoolExecutor

    from backend import formula
    monkeypatch.setattr(conn, "US_DB_PATH", tmp_path / "us.duckdb")
    monkeypatch.setattr(conn, "HK_DB_PATH", tmp_path / "hk.duckdb")
    for m in ("us", "hk"):
        with use_market(m), conn.connect(read_only=False) as con:
            con.execute("INSERT INTO custom_factor (name, label, expr, better) VALUES (?, ?, 'ep', 'high')", [f"f_{m}", m])
    formula.invalidate()

    def read(i):
        m = ("us", "hk")[i % 2]
        with use_market(m):
            return all(list(formula.custom_factors(refresh=k % 3 == 0)) == [f"f_{m}"] for k in range(20))

    with ThreadPoolExecutor(8) as ex:
        assert all(ex.map(read, range(16)))
    formula.invalidate()
