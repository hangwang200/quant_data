import datetime as dt

import numpy as np
import pandas as pd
import pytest

from backend.backtest import universe as U
from backend.backtest.engine import BacktestParams, FactorSpec, run_backtest, score_cross_section
from backend.db.conn import connect, upsert_df
from backend.formula import FormulaError, base_columns, evaluate, invalidate, validate


@pytest.fixture()
def df():
    return pd.DataFrame({
        "date": [1, 1, 1, 2, 2, 2],
        "industry": ["A", "A", "B", "A", "A", "B"],
        "pe_ttm": [10.0, 20.0, np.nan, 5.0, -3.0, 40.0],
        "roe_ann": [20.0, 10.0, 5.0, 30.0, 8.0, 1.0],
        "ep": [10.0, 5.0, 2.0, 20.0, 1.0, 2.5],
    })


def test_formula_arithmetic_and_nan(df):
    v = evaluate("ep * 2 + roe_ann / 10", df)
    assert v.tolist() == pytest.approx([22, 11, 4.5, 43, 2.8, 5.1])
    v = evaluate("1 / pe_ttm", df)
    assert np.isnan(v.iloc[2])
    assert evaluate("where(pe_ttm > 0, 1 / pe_ttm, 0)", df).iloc[4] == 0


def test_formula_logic(df):
    v = evaluate("(roe_ann > 9) and (pe_ttm < 15)", df)
    assert v.tolist()[:2] == [1.0, 0.0]
    assert np.isnan(v.iloc[2]) is False or v.iloc[2] == 0.0  # roe 5 不满足 → 假，与缺失无关
    assert evaluate("10 < roe_ann <= 20", df).tolist() == [1, 0, 0, 0, 0, 0]
    # Python 优先级：not a | b == not (a | b)
    assert evaluate("not (roe_ann > 9) | (ep > 15)", df).tolist() == [0, 0, 1, 0, 1, 1]
    assert evaluate("(not roe_ann > 9) or ep > 15", df).tolist() == [0, 0, 1, 1, 1, 1]


def test_formula_cross_section_by_date(df):
    r = evaluate("rank(roe_ann)", df)
    assert r.tolist() == pytest.approx([1, 2 / 3, 1 / 3, 1, 2 / 3, 1 / 3])
    r = evaluate("ind_rank(roe_ann)", df)
    assert r.tolist() == pytest.approx([1, 0.5, 1, 1, 0.5, 1])


@pytest.mark.parametrize("bad", ["__import__('os')", "ep.real", "foo + 1", "lambda: 1", "rank(ep, 2)", "ep[0]",
                                 "'abc'", "open('x')"])
def test_formula_rejects_unsafe(df, bad):
    with pytest.raises(FormulaError):
        evaluate(bad, df)


def test_custom_factor_cycle_and_backtest(synth_db):
    with connect(read_only=False) as con:
        con.execute("DELETE FROM custom_factor")
        con.execute("INSERT INTO custom_factor (name, label, expr, better) VALUES "
                    "('neg_mom', '反向动量', '-mom_60', 'high'), ('neg2', 'x', 'neg_mom * 2', 'high')")
    invalidate()
    assert base_columns(["neg2"]) == {"mom_60"}
    with pytest.raises(FormulaError, match="循环"):
        validate("neg2 + 1", "neg_mom")
    r = run_backtest(BacktestParams(factors=[FactorSpec("neg2")], start=dt.date(2019, 6, 1), top_n=1,
                                    commission=0, slippage=0))
    assert [s["code"] for s in r["holdings"]["stocks"]] == ["sh.600003"]
    with connect(read_only=False) as con:
        con.execute("DELETE FROM custom_factor")
    invalidate()


def test_dividend_yield_and_payout(synth_db, con):
    ex = synth_db["ex"]
    y = con.execute("SELECT date, dividend_yield FROM factor_daily WHERE code = 'sh.600002' ORDER BY date").df()
    y["date"] = pd.to_datetime(y.date).dt.date
    assert y[y.date < ex].dividend_yield.max() == 0
    assert y[y.date == ex].dividend_yield.iloc[0] == pytest.approx(10.0)
    pr = con.execute("SELECT date, payout_ratio FROM factor_daily WHERE code = 'sh.600003' ORDER BY date").df()
    pr["date"] = pd.to_datetime(pr.date).dt.date
    assert pr[pr.date >= dt.date(2020, 4, 27)].payout_ratio.iloc[0] == pytest.approx(30.0)
    # 2018 年报（无分红）公告后分红率为 0；之前无数据
    assert pr[pr.date < dt.date(2019, 3, 1)].payout_ratio.isna().all()
    assert (pr[(pr.date >= dt.date(2019, 3, 1)) & (pr.date < dt.date(2020, 4, 25))].payout_ratio == 0).all()


def test_historical_universe(synth_db):
    upsert_df("index_member", pd.DataFrame({"index_code": "hs300", "date": [dt.date(2019, 5, 31)] * 2,
                                            "code": ["sh.600002", "sh.600003"]}), ["index_code", "date", "code"])
    U.clear_cache()
    assert U.universe_codes("hs300", dt.date(2019, 7, 31)) == {"sh.600002", "sh.600003"}
    r = run_backtest(BacktestParams(factors=[FactorSpec("mom_60")], start=dt.date(2019, 6, 1), top_n=1,
                                    universe="hs300", commission=0, slippage=0))
    assert [s["code"] for s in r["holdings"]["stocks"]] == ["sh.600002"]  # 600001 不在历史成分中
    with connect(read_only=False) as con:
        con.execute("DELETE FROM index_member")
    U.clear_cache()


def test_neutralize_removes_industry_mean():
    df = pd.DataFrame({"industry": ["A"] * 10 + ["B"] * 10, "float_mv": np.linspace(10, 100, 20)})
    z = pd.Series([1.0] * 10 + [-1.0] * 10) + np.random.default_rng(0).normal(0, 0.01, 20)
    r = U.neutralize(z, df, ["industry"])
    assert abs(r[:10].mean() - r[10:].mean()) < 1e-6


def test_ts_formula_and_concentration(synth_db, con):
    from backend.formula import evaluate_ts
    m = con.execute("SELECT * FROM market_sentiment ORDER BY date").df()
    # 3 只股票成交额相同 → 前 5%（ceil = 1 只）占 1/3
    assert m.amt_top5.dropna().iloc[-1] == pytest.approx(100 / 3)
    v = evaluate_ts("ma(amt_top5, 5) - lag(amt_top5, 1)", m)
    assert v.iloc[-1] == pytest.approx(0)
    v = evaluate_ts("where(score > 50, 1, 0) + mix * 0", m, {"mix": "ts_zscore(amount_yi, 20)"})
    assert set(v.dropna().unique()) <= {0.0, 1.0}
    with pytest.raises(FormulaError):
        evaluate_ts("ma(amt_top5, x)", m)
    with pytest.raises(FormulaError):
        evaluate_ts("rank(score)", m)  # 截面函数不可用于时间序列


def test_market_field_in_stock_formula(synth_db):
    from backend import screener
    df = screener.screen([], expr="mkt_amt_top5 > 30")
    assert len(df) == 3
    df = screener.screen([], expr="mkt_amt_top5 > 50")
    assert len(df) == 0


def test_screen_weighted_score(synth_db):
    from backend import screener
    w = [{"field": "roe_ann", "weight": 2, "desc": True}, {"field": "pe_ttm", "weight": 1, "desc": False}]
    assert screener.score_expr(w) == "(2 * fillna(rank(roe_ann), 0) + 1 * fillna(rank(-pe_ttm), 0)) * 100 / 3"
    df = screener.screen([], weights=w, order=[{"field": "_score", "desc": True}])
    s = df["_score"].tolist()
    assert s == sorted(s, reverse=True) and 0 <= min(s) and max(s) <= 100
    asc = screener.screen([], weights=w, order=[{"field": "_score", "desc": False}])
    assert asc.code.tolist() == df.code.tolist()[::-1] or asc["_score"].is_monotonic_increasing
    with pytest.raises(ValueError):
        screener.score_expr([{"field": "roe_ann", "weight": 0}])


def test_group_members_match_quantile_returns(synth_db, monkeypatch):
    """分组列表与分层回测口径一致；可试算未保存的公式，且不影响其他请求。"""
    from fastapi.testclient import TestClient

    from backend import analysis, formula
    from backend.api.main import app
    rng = np.random.default_rng(3)
    codes = [f"c{i:02d}" for i in range(30)]
    base = {d: pd.DataFrame({"code": codes, "date": d, "name": codes, "industry": ["A"] * 29 + [np.nan], "listed_days": 999, "is_st": 0, "close": 1.0,
                             "close_hfq": 1.0, "float_mv": 1.0, "amount_20": 1.0, "pe_ttm": 5.0, "pb": rng.permutation(30) + 1.0,
                             "ep": rng.permutation(30) + 1.0}) for d in U.signal_dates(synth_db["days"], "M")}
    ret = {d: pd.Series(rng.normal(0, .05, 30), index=codes) for d in base}
    monkeypatch.setattr(U, "load_snapshots", lambda dates, cols: {d: base[d] for d in dates})
    monkeypatch.setattr(analysis, "_forward_returns", lambda P, sig: {d: ret[d] for d in sig[:-1]})
    p = analysis.AnalysisParams(factor="ep", start=synth_db["days"][0])
    full, sig = analysis.analyze_factor(p), sorted(base)
    m = analysis.group_members(p, sig[4])
    nav = full["quantiles"]["nav"]
    for g in range(1, 6):
        got = [x["ret"] for x in m["rows"] if x["group"] == g]
        assert len(got) == 6 and np.mean(got) == pytest.approx(nav[f"G{g}"][5] / nav[f"G{g}"][4] - 1, abs=1e-5)
    assert min(x["value"] for x in m["rows"] if x["group"] == 5) > max(x["value"] for x in m["rows"] if x["group"] == 1)
    last = analysis.group_members(p)
    assert last["date"] == str(sig[-1]) and last["next_date"] is None and all(x["ret"] is None for x in last["rows"])
    assert {x["industry"] for x in m["rows"]} == {"A", None}      # 缺行业信息时输出 null，而不是无法序列化的 NaN
    # 试算公式：方向取反后分组颠倒
    c = TestClient(app)
    body = {"factor": "ep", "start": str(synth_db["days"][0]), "date": str(sig[4])}
    a = c.post("/api/analysis/members", json=body).json()
    b = c.post("/api/analysis/members", json=body | {"draft_expr": "-1 * zscore(ep)"}).json()
    top = lambda r, g: {x["code"] for x in r["rows"] if x["group"] == g}  # noqa: E731
    assert top(a, 5) == top(b, 1) and top(a, 1) == top(b, 5)
    assert formula.DRAFT not in formula.all_factors()
    assert c.post("/api/analysis/members", json=body | {"draft_expr": "nope + 1"}).status_code == 400
    assert c.post("/api/analysis/members", json=body | {"draft_expr": "draft + 1"}).status_code == 400


def test_top_and_bottom_functions():
    from backend.formula import FormulaError, evaluate, validate
    df = pd.DataFrame({"date": ["a"] * 4 + ["b"] * 3, "ep": [1.0, 3, 3, np.nan, 5, 4, 9], "roe_ann": [1.0, 2, 3, 4, 5, 6, 7]})
    assert evaluate("top(ep, 1)", df).fillna(-1).tolist() == [0, 1, 0, -1, 0, 0, 1]      # 按日期分别取；并列取靠前；缺失仍缺失
    assert evaluate("bottom(ep, 2)", df).fillna(-1).tolist() == [1, 1, 0, -1, 1, 1, 0]
    assert evaluate("where(top(roe_ann, 2), ep, 1 / 0)", df, by=None).dropna().tolist() == [4, 9]
    for bad in ("top(ep, 0)", "top(ep, 2.5)", "top(ep, roe_ann)", "top(ep)"):
        with pytest.raises(FormulaError):
            validate(bad)


def test_top_n_portfolio_uses_highest_scores(synth_db, monkeypatch):
    from backend import analysis
    codes = [f"c{i:02d}" for i in range(30)]
    dates = U.signal_dates(synth_db["days"], "M")
    base = {d: pd.DataFrame({"code": codes, "date": d, "name": codes, "industry": "A", "listed_days": 999, "is_st": 0, "close_hfq": 1.0,
                             "float_mv": 1.0, "amount_20": 1.0, "ep": np.arange(30.0)}) for d in dates}
    ret = pd.Series([0.0] * 20 + [0.01] * 5 + [0.02] * 5, index=codes)     # 分数最高的 5 只每期涨 2%，其次 5 只涨 1%
    monkeypatch.setattr(U, "load_snapshots", lambda ds, cols: {d: base[d] for d in ds})
    monkeypatch.setattr(analysis, "_forward_returns", lambda P, sig: {d: ret for d in sig[:-1]})
    t = {x["n"]: x for x in analysis.analyze_factor(analysis.AnalysisParams(factor="ep", start=synth_db["days"][0]))["tops"]}
    assert set(t) == {5, 10}                       # 只有 30 只候选，前 20 只没有意义
    assert t[5]["annual"] == pytest.approx(1.02 ** 12 - 1, abs=1e-5) and t[10]["annual"] == pytest.approx(1.015 ** 12 - 1, abs=1e-5)
    assert t[5]["turnover"] == 0 and t[5]["win"] == 1
    # 最好一组自身的表现，单因子页与因子看板口径一致
    p = analysis.AnalysisParams(factor="ep", start=synth_db["days"][0])
    s = analysis.analyze_factor(p)["stats"]
    assert s["top_max_drawdown"] == 0 and s["top_annual"] == pytest.approx((1 + 0.11 / 6) ** 12 - 1, abs=1e-5)   # 6 只：5×2% + 1×1%


def test_extreme_values_keep_their_order():
    """截断后不能并列：前几名必须是真正最大的。"""
    x = pd.Series(np.r_[np.zeros(500) + np.arange(500) * 1e-3, np.arange(100, 0, -1) * 10.0])
    z = U.winsor_z(x)
    assert z.max() < 10 and z.nlargest(20).index.tolist() == x.nlargest(20).index.tolist()
    snap = pd.DataFrame({"code": [f"c{i:03d}" for i in range(600)], "date": pd.Timestamp("2020-01-31").date(), "industry": "A",
                         "listed_days": 999, "is_st": 0, "close_hfq": 1.0, "float_mv": 1.0, "amount_20": 1.0, "ep": x})
    p = BacktestParams(factors=[FactorSpec("ep")], top_n=20)
    assert score_cross_section(snap, p).code.head(3).tolist() == ["c500", "c501", "c502"]


def test_scoreboard_top_n_matches_single_factor_page(synth_db, monkeypatch):
    from backend import analysis
    from backend.backtest.engine import round_trip_cost
    codes = [f"c{i:02d}" for i in range(60)]
    dates = U.signal_dates(synth_db["days"], "M")
    rng = np.random.default_rng(5)
    cols = [c for c in U.snapshot_columns(list(analysis.all_factors()))]
    base = {}
    for d in dates:
        df = pd.DataFrame({c: rng.lognormal(0, 1, 60) for c in cols})
        base[d] = df.assign(code=codes, date=d, name=codes, industry="A", listed_days=999, is_st=0, close_hfq=1.0)
    P = dict(U.price_panel())
    n = len(P["cal"])
    P |= {"codes": codes, "cidx": {c: i for i, c in enumerate(codes)}, "close_ff": np.exp(np.cumsum(rng.normal(0, .01, (n, 60)), axis=0))}
    monkeypatch.setattr(U, "price_panel", lambda: P)
    monkeypatch.setattr(U, "load_snapshots", lambda ds, cs: {d: base[d] for d in ds})
    for neutral in ([], ["size"]):
        board = {r["factor"]: r for r in analysis.factor_scoreboard(synth_db["days"][0], None, neutralize=neutral)}
        one = analysis.analyze_factor(analysis.AnalysisParams(factor="ep", start=synth_db["days"][0], neutralize=neutral))
        t = next(x for x in one["tops"] if x["n"] == 20)
        for k in ("net_annual", "annual", "max_drawdown", "turnover", "beat", "recent"):
            assert board["ep"][k] == pytest.approx(t[k], abs=1e-6), (neutral, k)
        assert board["ep"]["net_annual"] < board["ep"]["annual"] and round_trip_cost() == pytest.approx(0.003)
