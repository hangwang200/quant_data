"""指标分层：单季同比、分组方向、行业内分组、无未来函数。"""
import datetime as dt

import numpy as np
import pandas as pd

from backend import fin_deciles as F


def test_quarterly_single_and_yoy():
    d = pd.DataFrame({"code": "a", "report_date": pd.to_datetime(
        ["2024-03-31", "2024-06-30", "2025-03-31", "2025-06-30"]), "v": [10.0, 30.0, 15.0, 25.0]})
    d["effective_date"] = d.report_date
    r = F._quarterly(d, "v").set_index("report_date").yoy
    assert r[pd.Timestamp("2025-03-31")] == 50          # 15 对 10
    assert r[pd.Timestamp("2025-06-30")] == -50         # 单季 10 对 20
    assert np.isnan(r[pd.Timestamp("2024-03-31")])


def test_group_zero_is_largest():
    g = F._group_of(np.arange(20.0), np.array(["x"] * 20), neutral=False)
    assert g[-1] == 0 and g[0] == 9


def test_neutral_groups_within_industry():
    x = np.r_[np.arange(10.0), np.arange(10.0) + 1000]
    g = F._group_of(x, np.array(["a"] * 10 + ["b"] * 10), neutral=True)
    assert g[9] == 0 and g[19] == 0 and g[0] == 9 and g[10] == 9


def test_asof_ignores_unannounced_and_stale():
    v = pd.DataFrame({"code": ["a", "a", "b"], "value": [1.0, 2.0, 3.0],
                      "report_date": pd.to_datetime(["2024-12-31", "2025-03-31", "2022-12-31"]),
                      "effective_date": pd.to_datetime(["2025-03-01", "2025-04-30", "2023-04-30"])})
    out = F._asof(v, [dt.date(2025, 4, 1)])[dt.date(2025, 4, 1)]
    assert out.to_dict() == {"a": 1.0}


def test_sector_of():
    assert F.sector_of("医药制造业") == "医药卫生" and F.sector_of("不存在") == "未分类"
