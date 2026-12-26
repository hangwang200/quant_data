"""市场情绪：恐慌分项的方向、断更时的替代、旧数据兼容。"""
import numpy as np
import pandas as pd

from backend.etl.vix import clean
from backend.factors.build import compute_sentiment, fear_score

DAYS = pd.bdate_range("2020-01-01", periods=400)


def _s(v):
    return pd.Series(np.asarray(v, dtype=float), index=DAYS)


def test_fear_is_inverted_and_uses_ma_deviation():
    calm = 20 + np.sin(np.arange(400) / 7)
    spike = calm.copy()
    spike[-1] = 45
    drop = calm.copy()
    drop[-1] = 10
    rv = _s(calm)
    assert fear_score(_s(spike), rv).fear.iloc[-1] == 0      # 恐慌指数飙升 → 最恐惧
    assert fear_score(_s(drop), rv).fear.iloc[-1] == 100
    # 长期处在高位但不再上升：偏离均线接近 0，不会一直判为极度恐慌
    high = fear_score(_s(np.r_[np.full(200, 15.0), np.full(200, 40.0)]), rv)
    assert abs(high.vix_dev.iloc[-1]) < 1e-9 and high.fear.iloc[-1] > 0


def test_falls_back_to_realized_vol_after_gap():
    rng = np.random.default_rng(0)
    v = _s(20 + rng.normal(0, 1, 400))
    v.iloc[-20:] = np.nan
    r = fear_score(v, _s(15 + rng.normal(0, 1, 400)))
    assert r.fear_src.iloc[-21] == "vix"
    assert r.fear_src.iloc[-18] == "vix"     # 缺 3 天以内沿用
    assert r.fear_src.iloc[-17] == "rv" and pd.isna(r.vix.iloc[-1])
    assert r.fear.iloc[-20:].notna().all()


def test_sentiment_averages_six_parts_and_works_without_vix():
    rng = np.random.default_rng(1)
    b = pd.DataFrame({"date": DAYS, "up": 60, "down": 40, "flat": 0, "n": 100, "above_ma20": 0.5, "new_high": 5,
                      "new_low": 5, "amount": rng.uniform(1, 2, 400) * 1e10})
    idx = pd.DataFrame({"date": DAYS, "close": 1000 * np.exp(np.cumsum(rng.normal(0, 0.01, 400)))})
    parts = ["breadth", "above_ma20", "high_low", "volume", "momentum", "fear"]
    for vix in (None, pd.DataFrame({"date": DAYS, "close": rng.uniform(15, 25, 400)})):
        s = compute_sentiment(b, idx, vix).iloc[-1]
        assert s.score == np.mean([s[p] for p in parts]) and s.fear_src == ("rv" if vix is None else "vix")


def test_clean_drops_zero_blank_and_duplicates():
    d = pd.DataFrame({"date": ["2020-01-02", "2020-01-03", "2020-01-03", "2020-01-06", "bad"], "close": [20, 21, 22, 0, 5]})
    out = clean(d.assign(open=1, high=1, low=1), "cn.QVIX")
    assert out.close.tolist() == [20, 22] and round(out.pct_chg.iloc[-1], 6) == 10


def test_realized_vol_does_not_jump_when_shock_leaves_window():
    ret = np.random.default_rng(2).normal(0, 0.005, 400)
    ret[-40] = 0.06
    b = pd.DataFrame({"date": DAYS, "up": 1, "down": 1, "flat": 0, "n": 2, "above_ma20": 0.5, "new_high": 1, "new_low": 1, "amount": 1e10})
    rv = compute_sentiment(b, pd.DataFrame({"date": DAYS, "close": np.exp(np.cumsum(ret))})).rv
    assert (rv.iloc[-39:] / rv.iloc[-39:].shift(1)).min() > 0.9
