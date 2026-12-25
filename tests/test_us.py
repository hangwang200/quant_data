"""美股：成分股快照、代码复用切段、拆股与分红复权、市场隔离。"""
import asyncio
import datetime as dt

import pandas as pd
import pytest

from backend.db import conn
from backend.etl.us import member_segments, month_end_snapshots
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
