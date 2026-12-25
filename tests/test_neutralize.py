"""中性化的快速实现应与直接对哑变量 + 对数市值做 OLS 的结果一致。"""
import numpy as np
import pandas as pd
import pytest

from backend.backtest import universe as U


@pytest.mark.parametrize("how", [["industry"], ["size"], ["industry", "size"]])
def test_neutralize_matches_ols(how):
    rng = np.random.default_rng(0)
    n = 300
    df = pd.DataFrame({"industry": rng.choice(["a", "b", "c", None], n), "float_mv": rng.lognormal(3, 1, n)},
                      index=np.arange(n) * 2)
    df.loc[df.index[:5], "float_mv"] = np.nan
    z = pd.Series(rng.normal(size=n) + 0.3 * np.log(df.float_mv.fillna(1).values), index=df.index)
    cols = [pd.get_dummies(df.industry.fillna("未知"), dtype=float).values if "industry" in how else np.ones((n, 1))]
    if "size" in how:
        lmv = np.log(df.float_mv)
        cols.append(lmv.fillna(lmv.median()).values.reshape(-1, 1))
    X = np.hstack(cols)
    r = z.values - X @ np.linalg.lstsq(X, z.values, rcond=None)[0]
    expected = (r - r.mean()) / r.std(ddof=1)
    np.testing.assert_allclose(U.neutralize(z, df, how).values, expected, atol=1e-9)
