"""单因子诊断：原始 / 行业中性 / 市值中性 / 行业+市值中性 四个版本的分层、多空、IC，
以及与风格因子、行业大类的截面相关性。

- 分层与 IC 口径同 backend.analysis。
- 风格相关性：每期截面的 Spearman 秩相关（因子已按方向调整，风格因子为原始方向），对时间取均值。
- 行业相关性：每期因子值与"是否属于该行业大类"哑变量的 Pearson 相关，按年取均值。
"""
from __future__ import annotations

from dataclasses import replace

import numpy as np
import pandas as pd

from backend.analysis import AnalysisParams, _clean, _factor_panel, analyze_factor
from backend.fin_deciles import SECTORS

VARIANTS = {
    "raw": ("原始", []),
    "industry": ("行业中性", ["industry"]),
    "size": ("市值中性", ["size"]),
    "both": ("行业+市值中性", ["industry", "size"]),
}
STYLES = {
    "float_mv": "规模", "bp": "价值", "mom_12_1": "动量", "vol_60": "波动",
    "turnover_20": "流动性(换手)", "roe_ann": "质量", "revenue_yoy": "成长", "beta_60": "Beta",
}
SECTOR_OF = {ind: sector for sector, inds in SECTORS.items() for ind in inds}


def _style_corr(panel: dict, factor: str, styles: dict) -> list:
    rows = []
    for d, z in panel.items():
        if d not in styles:
            continue
        s = styles[d].set_index("code")[list(STYLES)].reindex(z.code)
        x = pd.Series(z[factor].values, index=s.index)
        ok = x.notna()
        if ok.sum() < 20:
            continue
        rows.append(s[ok].rank().corrwith(x[ok].rank()).reindex(list(STYLES)).values)
    if not rows:
        return [None] * len(STYLES)
    return [_clean(v) for v in pd.DataFrame(rows).mean().values]


def _sector_corr(panel: dict, factor: str) -> dict:
    sectors = list(SECTORS) + ["未分类"]
    rows, years = [], []
    for d, z in panel.items():
        ok = z[factor].notna()
        if ok.sum() < 20:
            continue
        sec = z.industry[ok].map(SECTOR_OF).fillna("未分类")
        dummies = pd.get_dummies(sec, dtype=float).reindex(columns=sectors, fill_value=0.0)
        dummies = dummies.loc[:, dummies.std() > 0]
        rows.append(dummies.corrwith(z[factor][ok]).reindex(sectors))
        years.append(d.year)
    m = pd.DataFrame(rows).groupby(np.array(years)).mean()
    m = m.loc[:, m.notna().any()]
    return {"years": [int(y) for y in m.index], "sectors": list(m.columns),
            "matrix": [[_clean(v) for v in m[s]] for s in m.columns],
            "mean": [_clean(v) for v in m.mean()]}


def diagnose_factor(p: AnalysisParams) -> dict:
    style_panel = None
    variants = []
    for key, (label, how) in VARIANTS.items():
        q = replace(p, neutralize=how)
        keep: dict = {}
        r = analyze_factor(q, keep=keep)
        panel = keep["panel"]
        if style_panel is None:  # 风格因子只需取一次（原始值，方向固定为"越大越大"）
            names = list(STYLES)
            style_panel = _factor_panel(replace(p, neutralize=[]), names, list(panel),
                                        {n: "high" for n in names})
        variants.append({
            "key": key, "label": label, "stats": r["stats"], "ic": r["ic"], "quantiles": r["quantiles"],
            "style_corr": _style_corr(panel, p.factor, style_panel),
            "sector_corr": _sector_corr(panel, p.factor),
        })
        meta = {"factor": r["factor"], "label": r["label"], "groups": r["groups"]}
    return {**meta, "styles": list(STYLES.values()), "variants": variants}
