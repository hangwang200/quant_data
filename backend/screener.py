"""选股器：按规则过滤截面。规则格式 {"field": "roe_ann", "min": 15, "max": null}。
同一套规则既用于选股器（最新截面），也用于回测（每个信号日动态筛选，避免用未来数据）。
"""
from __future__ import annotations

import pandas as pd

from backend import market
from backend.db.conn import query_df
from backend.factors.build import FACTORS, MARKET_FIELDS

SNAPSHOT_COLS = ["code", "name", "industry", "close", "pct_chg", "amount", "listed_days", "is_st",
                 "close_hfq", "fin_report_date"] + list(FACTORS) + list(MARKET_FIELDS)


def snapshot_cols() -> list[str]:
    """A 股的 factor_view 另有人均经营指标列。"""
    if market.current() != "cn":
        return SNAPSHOT_COLS
    from backend.etl.staff import STAFF_FIELDS
    return SNAPSHOT_COLS + list(STAFF_FIELDS)


def apply_rules(df: pd.DataFrame, rules: list[dict], industries: list[str] | None = None) -> pd.DataFrame:
    from backend.formula import all_factors, materialize

    known = all_factors()
    for r in rules or []:
        if r.get("field") not in known:
            raise ValueError(f"未知字段: {r.get('field')}")
    df = materialize(df, [r["field"] for r in rules or []], by=None)
    mask = pd.Series(True, index=df.index)
    for r in rules or []:
        f = r.get("field")
        col = df[f]
        if r.get("min") is not None:
            mask &= col >= float(r["min"])
        if r.get("max") is not None:
            mask &= col <= float(r["max"])
    if industries:
        mask &= df["industry"].isin(industries)
    return df[mask]


def latest_date():
    return query_df("SELECT max(date) d FROM factor_daily").d.iloc[0]


def current_members(df: pd.DataFrame) -> pd.DataFrame:
    """美股库里还有历史成分股，最新截面只保留当前成分。"""
    if market.current() != "us":
        return df
    return df[df.code.isin(query_df("SELECT code FROM stock_basic WHERE in_universe").code)]


def snapshot(date=None, with_custom: bool = True) -> pd.DataFrame:
    """最新截面（含全部公式因子列）。"""
    from backend.formula import custom_factors, materialize

    date = date or latest_date()
    df = query_df(f"SELECT {', '.join(snapshot_cols())} FROM factor_view WHERE date = ?", [date])
    df = current_members(df)
    if with_custom:
        for name in custom_factors():
            try:
                df = materialize(df, [name], by=None)
            except Exception:  # noqa: BLE001 — 单个公式出错不影响整体
                df[name] = None
    return df


SCORE = "_score"


def score_expr(weights: list[dict]) -> str:
    """权重 [{field, weight, desc}] -> 综合分公式。各指标先取全市场百分位排名（desc=True 越高越好，
    否则取负号让越低越好的排名高），缺值记 0，再按权重加权，归一到 0–100。"""
    from backend.formula import all_factors

    known = all_factors()
    parts, total = [], 0.0
    for w in weights:
        f, v = w.get("field"), float(w.get("weight") or 0)
        if f not in known:
            raise ValueError(f"未知打分字段: {f}")
        if v <= 0:
            continue
        x = f if w.get("desc", True) else f"-{f}"
        parts.append(f"{v:g} * fillna(rank({x}), 0)")
        total += v
    if not parts:
        raise ValueError("打分权重需要大于 0")
    return f"({' + '.join(parts)}) * 100 / {total:g}"


def screen(rules: list[dict], industries: list[str] | None = None, exclude_st: bool = True,
           date=None, sort: str | None = None, desc: bool = True, expr: str | None = None,
           order: list[dict] | None = None, weights: list[dict] | None = None) -> pd.DataFrame:
    """WHERE = 规则 + 行业 + 过滤公式；ORDER BY = order（多个键依次排序，desc 为空时按因子"好的方向"）。
    weights 给出时先在全市场（剔除 ST 后、过滤前）算综合分列 _score，排序里可用 "_score"。"""
    from backend.formula import all_factors, evaluate

    df = snapshot(date)
    if exclude_st:
        df = df[df.is_st != 1]
    if weights:
        # 在过滤前算：排名相对全市场，不随过滤条件变化
        df = df.assign(**{SCORE: evaluate(score_expr(weights), df, by=None)})
    df = apply_rules(df, rules, industries)
    if expr:
        df = df[evaluate(expr, df, by=None).fillna(0) != 0]
    if order:
        known = all_factors()
        keys, asc = [], []
        for o in order:
            f = o.get("field")
            if f == SCORE and SCORE in df.columns:
                if f not in keys:
                    keys.append(f)
                    asc.append(o.get("desc") is False)
                continue
            if f not in known or f not in df.columns:
                raise ValueError(f"未知排序字段: {f}")
            if f in keys:
                continue
            d = o.get("desc")
            keys.append(f)
            asc.append(not (d if d is not None else known[f].get("better") != "low"))
        # 空值排最后；同值按代码，保证每次顺序一致
        df = df.sort_values(keys + ["code"], ascending=asc + [True], na_position="last", kind="mergesort")
    elif sort and sort in df.columns:
        df = df.sort_values(sort, ascending=not desc, na_position="last")
    return df
