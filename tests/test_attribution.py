"""归因分解：各项之和等于总量。"""
import numpy as np
import pandas as pd

from backend.backtest import attribution as A


def test_decompose_adds_up():
    rng = np.random.default_rng(1)
    n, ns = 200, len(A.SECTOR_NAMES)
    X = np.hstack([np.eye(ns)[rng.integers(0, ns, n)], rng.normal(size=(n, len(A.STYLE_NAMES)))])
    mv = rng.lognormal(3, 1, n)
    r = rng.normal(0, 0.02, n)
    f, market, r2 = A.solve_day(X, r, mv)
    w = np.zeros(n)
    w[:20] = 0.05
    mkt, ind, sty, spec, total, _, _ = A.decompose(w, r, np.arange(n), X, f, market)
    assert np.isclose(mkt + ind.sum() + sty.sum() + spec, total)
    assert np.isclose(total, w @ r)
    assert 0 <= r2 <= 1


def test_risk_contributions_sum_to_vol():
    parts = pd.DataFrame(np.random.default_rng(2).normal(0, 0.01, (500, 3)), columns=list("abc"))
    total = parts.sum(axis=1)
    assert np.isclose(A.risk_contrib(parts, total).sum(), total.std() * np.sqrt(252))
