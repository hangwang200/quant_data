"""流动性口径：用手算的小表核对缺口、覆盖倍数和缺失值处理。"""
import numpy as np
import pandas as pd

from backend import liquidity as L


def frame(**kw):
    base = dict(cash=0.0, trade_fin=np.nan, short_loan=np.nan, due_1y=np.nan, short_bond=np.nan,
                note_payable=np.nan, total_cur_liab=1.0)
    return pd.DataFrame([{**base, **row} for row in kw["rows"]])


def test_gap_and_cover():
    d = L.compute(frame(rows=[dict(cash=30, trade_fin=10, short_loan=50, due_1y=20, short_bond=10, note_payable=5)]))
    r = d.iloc[0]
    assert (r.short_debt, r.cash_avail, r.gap, r.gap_notes) == (80, 40, 40, 45)
    assert r.cover == 0.5


def test_no_debt_has_no_cover_and_negative_gap():
    r = L.compute(frame(rows=[dict(cash=100)])).iloc[0]
    assert r.short_debt == 0 and r.gap == -100 and np.isnan(r.cover)


def test_drops_rows_missing_cash_or_total_liab():
    d = L.compute(frame(rows=[dict(cash=np.nan, short_loan=5), dict(cash=1, total_cur_liab=np.nan), dict(cash=1)]))
    assert len(d) == 1


def test_summary_does_not_net_surplus_against_gap():
    d = L.compute(frame(rows=[dict(cash=10, short_loan=30), dict(cash=100, short_loan=10)]))
    s = L._summary(d)
    assert s["gap_total"] == 20 and s["net_gap"] == -70 and s["n_gap"] == 1
