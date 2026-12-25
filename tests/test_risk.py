"""风险指标：用可手算的短序列核对。"""
import numpy as np
import pandas as pd

from backend.backtest import risk as R


def nav(values):
    return pd.Series(values, index=pd.bdate_range("2020-01-01", periods=len(values)), dtype=float)


def test_episodes_recovered_and_open():
    first, second = R.episodes(nav([1.0, 1.2, 0.9, 1.0, 1.2, 1.3, 1.17]))
    assert first["depth"] == -0.25
    assert (first["fall_days"], first["recover_days"], first["total_days"]) == (1, 2, 3)
    assert second["recover"] is None and second["recover_days"] is None
    assert second["depth"] == -0.1 and second["total_days"] == 1


def test_rolling_mdd_only_looks_inside_window():
    r = R.rolling_mdd(nav([2.0, 1.0, 1.0, 1.0, 1.1]), 2)
    np.testing.assert_allclose(r.values, [-0.5, 0.0, 0.0])


def test_var_cvar():
    ret = np.arange(-50, 50) / 1000
    v, cv, n = R.var_cvar(ret, 0.95)
    assert n == 5
    assert v == round(float(np.quantile(ret, 0.05)), 6)
    assert cv == -0.048


def test_downside_vol_ignores_gains():
    ret = np.array([0.05, -0.01, 0.05, -0.01])
    assert np.isclose(R.downside_vol(ret), np.sqrt(0.0001 / 2) * np.sqrt(252))


def test_report_on_short_series():
    rep = R.risk_report(nav([1.0, 1.01, 0.99]), nav([1.0, 1.0, 1.0]))
    assert rep["strategy"]["rolling"]["1y"] is None
    assert rep["bench"]["max_drawdown"] == 0.0 and rep["bench"]["worst_episode"] is None
