"""流动性看板：一年内到期债务 vs 账上现金，计算缺口。

口径（均取自资产负债表，报告期末时点值）：
  有息短债 = 短期借款 + 一年内到期的非流动负债 + 应付短期债券
  可用现金 = 货币资金 + 交易性金融资产
  缺口     = 有息短债 - 可用现金（>0 表示现金不足以覆盖一年内到期债务）
  覆盖倍数 = 可用现金 / 有息短债（有息短债为 0 时无意义，返回 None）
  含票据缺口 = 缺口 + 应付票据（把应付票据也当作一年内要付的刚性支出，更保守）
局限：货币资金含受限资金（保证金、冻结款）但库内没有受限金额；一年内到期的非流动负债含一年内到期的租赁负债；
未计入经营现金流入和未使用的授信额度，缺口为正只说明账面现金不够，不等于违约。
金融行业（银行/券商/保险）的负债结构不同，不参与计算。缺货币资金的记录丢弃，债务字段缺失按 0 处理（要求流动负债合计非空）。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from backend import market
from backend.db.conn import query_df
from backend.fin_deciles import SECTORS, sector_of

DEBT_PARTS = ["short_loan", "due_1y", "short_bond"]
CASH_PARTS = ["cash", "trade_fin"]
MIN_PERIOD_ROWS = 1000


def compute(df: pd.DataFrame) -> pd.DataFrame:
    """输入 fin_extra 的相关列，返回加上 short_debt / cash_avail / gap / cover / gap_notes 的表（单位：元）。"""
    d = df.dropna(subset=["cash", "total_cur_liab"]).copy()
    for c in DEBT_PARTS + CASH_PARTS + ["note_payable"]:
        d[c] = d[c].fillna(0.0)
    d["short_debt"] = d[DEBT_PARTS].sum(axis=1)
    d["cash_avail"] = d[CASH_PARTS].sum(axis=1)
    d["gap"] = d.short_debt - d.cash_avail
    d["gap_notes"] = d.gap + d.note_payable
    d["cover"] = np.where(d.short_debt > 0, d.cash_avail / d.short_debt.where(d.short_debt > 0), np.nan)
    return d


def _load(period, universe_only: bool) -> pd.DataFrame:
    df = query_df(f"""
        SELECT f.code, s.name, s.industry, f.report_date, f.effective_date, f.cash, f.trade_fin, f.short_loan,
               f.due_1y, f.short_bond, f.note_payable, f.total_cur_liab, f.op_cash_net
        FROM fin_extra f JOIN stock_basic s USING (code)
        WHERE f.report_date = ? AND s.status = 1 {"AND s.in_universe" if universe_only else ""}""", [period])
    df["sector"] = df.industry.map(sector_of)
    df = df[df.sector != "金融"]
    return compute(df)


def periods() -> list:
    """已补齐流动性字段的报告期（降序）。"""
    p = query_df("SELECT report_date, count(cash) n FROM fin_extra GROUP BY 1 HAVING count(cash) >= ? ORDER BY 1 DESC",
                 [50 if market.current() == "us" else MIN_PERIOD_ROWS])
    return [pd.Timestamp(x).date() for x in p.report_date]


def _summary(d: pd.DataFrame) -> dict:
    g = d[d.gap > 0]
    return {"n": int(len(d)), "n_gap": int(len(g)), "n_has_debt": int((d.short_debt > 0).sum()),
            "short_debt": float(d.short_debt.sum()), "cash_avail": float(d.cash_avail.sum()),
            "gap_total": float(g.gap.sum()),                       # 只加总有缺口的公司，不让富余现金抵消别人的缺口
            "net_gap": float(d.gap.sum()),
            "gap_notes_total": float(d[d.gap_notes > 0].gap_notes.sum())}


def snapshot(period=None, sector: str | None = None, universe_only: bool = False, limit: int = 200) -> dict:
    ps = periods()
    if not ps:
        raise ValueError("库内还没有流动性字段，请先运行: python -m backend.cli finextra --date <报告期>")
    period = period if period in ps else ps[0]
    d = _load(period, universe_only)
    if sector:
        if sector not in SECTORS:
            raise ValueError(f"未知行业大类: {sector}")
        d = d[d.sector == sector]
    by = []
    for k, x in d.groupby("sector"):
        s = _summary(x)
        s["sector"] = k
        by.append(s)
    by.sort(key=lambda r: -r["gap_total"])
    rows = d[d.gap > 0].sort_values("gap", ascending=False).head(limit)
    cols = ["code", "name", "industry", "sector", "cash", "trade_fin", "short_loan", "due_1y", "short_bond",
            "note_payable", "short_debt", "cash_avail", "gap", "cover", "gap_notes", "op_cash_net", "effective_date"]
    trend = []
    for p in sorted(ps)[-8:]:
        t = _summary(_load(p, universe_only) if p != period or sector else d)
        t["report_date"] = str(p)
        trend.append(t)
    return {"report_date": str(period), "periods": [str(p) for p in ps], "summary": _summary(d),
            "by_sector": by, "trend": trend, "rows": rows[cols]}
