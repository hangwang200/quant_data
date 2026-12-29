"""港股估值口径、AH 溢价率、按指数更新、局部更新保护。"""
import datetime as dt

import numpy as np
import pandas as pd
import pytest

from backend.backtest import universe as U
from backend.db import conn
from backend.etl import hk, pipeline
from backend.factors.build import drop_partial_days, narrow_factors
from backend.factors.hk_build import build_hk
from backend.market import market_of, use_market

D = dt.date


def _fin(rows):
    cols = ["report_date", "kind", "op_income", "per_oi", "net_profit", "bps"]
    return pd.DataFrame(rows, columns=cols).assign(code="hk.00001")


def test_valuation_uses_actual_shares_and_ttm():
    # 2025-06-10 1 拆 2。拆股前股本 100，之后 200（没有增发），折到现在的口径应始终为 200
    adj = pd.DataFrame({"code": "hk.00001", "date": [D(1900, 1, 1), D(2025, 6, 10)], "split_f": [0.5, 1.0], "div_adj": [0.0, 0.0]})
    fin = _fin([(D(2024, 6, 30), "002", 100.0, 1.0, 40.0, 1.0), (D(2024, 12, 31), "001", 220.0, 2.2, 100.0, 2.0),
                (D(2025, 6, 30), "002", 120.0, 0.6, 50.0, 3.0)])
    rate = pd.Series([0.5], index=pd.to_datetime(["2020-01-01"]))   # 1 港元 = 0.5 人民币
    v = hk.valuation_frame(fin, adj, rate)
    assert v.shares.tolist() == pytest.approx([200, 200, 200])
    assert np.isnan(v.np_ttm[0]) and v.np_ttm[1:].tolist() == pytest.approx([200, 220])   # (50 + 100 − 40) / 0.5
    assert v.equity.tolist() == pytest.approx([400, 800, 1200])       # bps 按现在的 200 股折算
    assert v.effective_date.tolist() == [D(2024, 8, 31), D(2025, 4, 2), D(2025, 8, 31)]


def test_adj_table_converts_sina_factor():
    raw = pd.DataFrame({"date": ["2020-01-10", "2020-01-05", "1900-01-01"], "hfq_factor": ["5", "1", "1"], "cash": ["2.5", "0.5", "0"]})
    a = hk.adj_table(raw)
    assert a.split_f.tolist() == [0.2, 0.2, 1.0] and a.div_adj.tolist() == pytest.approx([0, 0.1, 0.5])


def test_hk_factor_table(tmp_path, monkeypatch):
    monkeypatch.setattr(conn, "HK_DB_PATH", tmp_path / "hk.duckdb")
    days = [d.date() for d in pd.bdate_range("2024-01-01", periods=80)]
    c = "hk.00001"
    with use_market("hk"):
        conn.upsert_df("stock_basic", pd.DataFrame([{"code": c, "name": "甲", "ipo_date": D(2010, 1, 1), "status": 1}]), ["code"])
        conn.upsert_df("daily_bar", pd.DataFrame({"code": c, "date": days, "open": 10.0, "high": 10.0, "low": 10.0, "close": 10.0,
                                                  "volume": 1e6, "amount": 1e7}), ["code", "date"])
        conn.upsert_df("hk_adj", pd.DataFrame({"code": c, "date": [D(1900, 1, 1)], "split_f": 1.0, "div_adj": 0.0}), ["code", "date"])
        conn.upsert_df("hk_val", pd.DataFrame({"code": c, "report_date": [D(2023, 12, 31)], "effective_date": [days[30]], "shares": 100.0,
                                               "np_ttm": 50.0, "equity": 500.0}), ["code", "report_date"])
        conn.upsert_df("financial_report", pd.DataFrame({"code": c, "report_date": [D(2023, 12, 31)], "net_profit": 50.0, "roe_ann": 10.0,
                                                         "is_annual": True}), ["code", "report_date"])
        conn.upsert_df("ah_price", pd.DataFrame({"code": c, "date": [days[70]], "other_close": 13.5}), ["code", "date"])
        conn.upsert_df("hkd_rate", pd.DataFrame({"date": [D(2020, 1, 1)], "hkdcny": [0.9]}), ["date"])
        build_hk()
        f = conn.query_df("SELECT * FROM factor_daily ORDER BY date")
    assert f.pe_ttm.isna()[:30].all() and f.pe_ttm.iloc[-1] == pytest.approx(20)    # 1000 / 50，披露日前不可用
    assert f.pb.iloc[-1] == pytest.approx(2) and f.roe_ann.iloc[-1] == pytest.approx(10)
    assert f.ah_premium.iloc[:70].isna().all()
    assert f.ah_premium.iloc[70] == pytest.approx(50)                              # 13.5 / (10 × 0.9) − 1
    assert f.ah_premium.iloc[-1] != f.ah_premium.iloc[-1]                          # A 股超过 7 天没有价格则为空


def test_ah_sql_differs_by_market():
    base = "CREATE OR REPLACE TABLE factor_daily AS\nSELECT 1"
    assert "p.other_close * r.hkdcny" in narrow_factors(base)
    with use_market("hk"):
        assert "q.close * r.hkdcny" in narrow_factors(base)
    with use_market("us"):
        assert "NULL::DOUBLE AS ah_premium" in narrow_factors(base)


def test_partial_days_are_dropped_from_breadth():
    b = pd.DataFrame({"date": pd.bdate_range("2024-01-01", periods=60), "n": [5000] * 57 + [600, 610, 5001]})
    assert len(drop_partial_days(b)) == 60                 # 末日完整则不动
    assert len(drop_partial_days(b.iloc[:59])) == 57


def test_scope_parsing_and_members(synth_db, monkeypatch):
    conn.upsert_df("index_member", pd.DataFrame({"index_code": ["kc50"] * 2 + ["zz500"] * 3, "date": [D(2020, 6, 1), D(2020, 7, 1)] + [D(2019, 6, 30)] * 2 + [D(2020, 6, 30)],
                                                 "code": ["sh.600001", "sh.600002", "sh.600001", "sh.600003", "sh.600003"]}), ["index_code", "date", "code"])
    U.clear_cache()
    assert pipeline.universe_codes("kc50") == ["sh.600002"]
    assert pipeline.universe_codes("kc50,zz500") == ["sh.600002", "sh.600003"]
    with pytest.raises(ValueError):
        pipeline.universe_codes("nope")
    # 各指数快照日期不同，互不影响；没有历史的指数固定用当前名单
    assert U.universe_codes("zz500", D(2020, 7, 15)) == {"sh.600003"}
    assert U.universe_codes("zz500", D(2019, 7, 15)) == {"sh.600001", "sh.600003"}
    assert U.universe_codes("kc50", D(2019, 7, 15)) == {"sh.600002"}
    with conn.connect(read_only=False) as con:
        con.execute("DELETE FROM index_member")
    U.clear_cache()


def test_market_of():
    assert [market_of(x) for x in ("sh.600519", "hk.00700", "AAPL", "BRK.B")] == ["cn", "hk", "us", "us"]
