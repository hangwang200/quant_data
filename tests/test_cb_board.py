"""可转债看板：选券规则、强赎进度解析、风险旗、回测不含未来数据。"""
import numpy as np
import pandas as pd

from backend import cb_board as B


def _cs(**cols):
    n = len(next(iter(cols.values())))
    d = pd.DataFrame(cols, index=[f"c{i}" for i in range(n)])
    d["years_left"] = d.get("years_left", 3.0)
    return d


def test_base_filter_drops_extreme_prices_and_short_life():
    c = _cs(close=[70.0, 100.0, 160.0, 100.0], premium=[1.0] * 4, pure_premium=[1.0] * 4, conv_value=[100.0] * 4,
            years_left=[3, 3, 3, 0.2])
    assert B.base_filter(c).index.tolist() == ["c1"]


def test_dual_low_sorts_by_price_plus_premium():
    c = _cs(close=[100.0, 110.0, 120.0], premium=[30.0, 5.0, 1.0], pure_premium=[5.0] * 3, conv_value=[100.0] * 3)
    assert B.pick(c, "dual_low", 2) == ["c1", "c2"]          # 115、121 小于 130


def test_low_premium_requires_conv_value_and_bond_floor_requires_price():
    c = _cs(close=[100.0, 100.0, 120.0], premium=[1.0, 2.0, 0.5], pure_premium=[9.0, 3.0, 1.0],
            conv_value=[80.0, 98.0, 120.0])
    assert B.pick(c, "low_premium", 5) == ["c2", "c1"]                             # 转股价值 <90 的 c0 被排除
    assert B.pick(c, "bond_floor", 5) == ["c1", "c0"]                              # 价格 >115 的 c2 被排除，纯债溢价率小者在前


def test_count_parse():
    assert B._count("14/15 | 30  临近到期 !") == (14, 15, 30)
    assert B._count(None) == (None, None, None)


def _bond(**kw):
    base = dict(count_text="3/15 | 30", redeem_status="", last_trade=pd.NaT, is_st=0, rating="AA", years_left=2.0,
                size_left=5.0, price=110.0, premium=10.0)
    return pd.Series(base | kw)


def test_flags():
    ns = lambda s: type("R", (), s.to_dict())()  # noqa: E731
    assert B._flags(ns(_bond()))[0] == []
    assert "已公告强赎" in B._flags(ns(_bond(redeem_status="已公告强赎")))[0]
    assert "接近强赎 11/15" in B._flags(ns(_bond(count_text="11/15 | 30")))[0]
    assert "公告不强赎" in B._flags(ns(_bond(redeem_status="公告不强赎", count_text="14/15 | 30")))[1]
    assert "正股ST" in B._flags(ns(_bond(is_st=1)))[0]
    assert "评级A" in B._flags(ns(_bond(rating="A")))[0]
    assert B._flags(ns(_bond(rating="A+")))[0] == []


def test_stats_annualise_and_years():
    d = list(pd.to_datetime(["2020-01-31", "2020-02-29", "2021-01-31"]))
    s = B._stats([0.1, -0.1, 0.05], d)
    assert s["years"] == {"2020": -1.0, "2021": 5.0}
    assert round(s["nav"][-1][1], 4) == round(1.1 * 0.9 * 1.05, 4)
    assert s["win"] == 67 and s["mdd"] == -10.0


def test_clean_rating_strips_outlook_suffix():
    assert [B.clean_rating(x) for x in ["AA+sti", "AAsti", "AAA", "A-", "A+pi", None]] == ["AA+", "AA", "AAA", "A-", "A+", None]


def test_current_excludes_unlisted_new_bonds(monkeypatch):
    live = pd.DataFrame({"code": ["a", "b"], "name": ["老债", "新债"], "price": [110.0, 100.0], "stock_code": ["s1", "s2"],
                         "stock_name": ["x", "y"], "stock_price": [10.0, 10.0], "conv_price": [10.0, 10.0],
                         "size_left": [5.0, 5.0], "last_trade": [pd.NaT] * 2, "redeem_status": ["", ""],
                         "count_text": [None, None], "trigger_price": [13.0, 13.0], "is_st": [0, 0],
                         "rating": ["AA", None], "pure_value": [100.0, None], "prev_close": [109.0, None],
                         "maturity_date": pd.to_datetime(["2030-01-01"] * 2), "c0": [110.0, np.nan]})
    live["conv_value"] = 100.0
    live["premium"] = [10.0, 0.0]
    live["pure_premium"] = [10.0, np.nan]
    live["dual_low"] = [120.0, 100.0]
    live["years_left"] = 3.0
    live["close"] = live.price
    monkeypatch.setattr(B, "_live", lambda: live)
    monkeypatch.setattr(B, "query_df", lambda *a, **k: pd.DataFrame({"d": [pd.Timestamp("2026-12-23")]}))
    assert [r["code"] for r in B.current()["rows"]] == ["a"]
