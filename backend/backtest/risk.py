"""风险指标：回撤与修复期、滚动回撤及分位数、历史法 VaR / CVaR、下行波动率与 Sortino / Calmar。

约定：回撤、VaR、CVaR 均以收益率表示（负数 = 亏损）；天数为交易日。
  VaR(c)   = 收益率的 (1-c) 分位数（历史模拟法，不假设正态）
  CVaR(c)  = 不高于 VaR(c) 的收益率均值
  下行波动率 = sqrt(mean(min(r, 0)^2)) * sqrt(252)，目标收益 MAR = 0，分母为全部交易日
  Sortino  = 日均收益 * 252 / 下行波动率；Calmar = 年化收益 / |最大回撤|
"""
from __future__ import annotations

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

TRADING_DAYS = 252
WINDOWS = {"6m": 126, "1y": 252}
LEVELS = (0.95, 0.99)


def _num(x):
    return None if x is None or not np.isfinite(x) else round(float(x), 6)


def episodes(nav: pd.Series) -> list[dict]:
    """逐段水下期：从前高开始，到净值重新达到前高为止（未修复则 recover=None）。"""
    v = nav.values.astype(float)
    dd = v / np.maximum.accumulate(v) - 1
    under = dd < -1e-12
    out, i, n = [], 0, len(v)
    while i < n:
        if not under[i]:
            i += 1
            continue
        j = i
        while j < n and under[j]:
            j += 1
        peak, trough = i - 1, i + int(np.argmin(dd[i:j]))
        recovered = j < n
        end = j if recovered else n - 1
        out.append({
            "peak": str(nav.index[peak].date()),
            "trough": str(nav.index[trough].date()),
            "recover": str(nav.index[j].date()) if recovered else None,
            "depth": _num(dd[trough]),
            "fall_days": int(trough - peak),
            "recover_days": int(j - trough) if recovered else None,
            "total_days": int(end - peak),
        })
        i = j
    return out


def rolling_mdd(nav: pd.Series, window: int) -> pd.Series:
    """每个交易日回看 window 个交易日（含期初净值，共 window+1 个点）内的最大回撤。"""
    v = nav.values.astype(float)
    if len(v) <= window:
        return pd.Series(dtype=float)
    w = sliding_window_view(v, window + 1)
    mdd = (w / np.maximum.accumulate(w, axis=1) - 1).min(axis=1)
    return pd.Series(mdd, index=nav.index[window:])


def var_cvar(ret: np.ndarray, level: float) -> tuple[float | None, float | None, int]:
    """返回 (VaR, CVaR, 尾部样本数)。"""
    ret = ret[np.isfinite(ret)]
    if len(ret) < 20:
        return None, None, 0
    q = np.quantile(ret, 1 - level)
    tail = ret[ret <= q]
    return _num(q), _num(tail.mean()), int(len(tail))


def downside_vol(ret: np.ndarray) -> float:
    return float(np.sqrt(np.mean(np.minimum(ret, 0) ** 2)) * np.sqrt(TRADING_DAYS)) if len(ret) else 0.0


def _period_returns(nav: pd.Series, rule: str | None) -> np.ndarray:
    s = nav if rule is None else pd.concat([nav.iloc[:1], nav.resample(rule).last().dropna()])
    return s.pct_change().dropna().values


def _profile(nav: pd.Series) -> dict:
    ret = nav.pct_change().dropna().values
    dd = nav / nav.cummax() - 1
    eps = episodes(nav)
    worst = min(eps, key=lambda e: e["depth"]) if eps else None
    longest = max(eps, key=lambda e: e["total_days"]) if eps else None
    current = eps[-1] if eps and eps[-1]["recover"] is None else None
    ann = nav.iloc[-1] ** (TRADING_DAYS / (len(nav) - 1)) - 1
    mdd = float(dd.min())
    dvol = downside_vol(ret)

    rolling = {}
    for key, w in WINDOWS.items():
        r = rolling_mdd(nav, w)
        if r.empty:
            rolling[key] = None
            continue
        # p75 = 有 75% 的窗口回撤浅于该值，p95 同理（越靠后越极端）
        rolling[key] = {"current": _num(r.iloc[-1]), "worst": _num(r.min()),
                        **{f"p{p}": _num(np.quantile(r.values, 1 - p / 100)) for p in (50, 75, 90, 95)}}

    tail = []
    for label, rule in (("单日", None), ("单周", "W-FRI"), ("单月", "ME")):
        x = _period_returns(nav, rule)
        for level in LEVELS:
            v, cv, n = var_cvar(x, level)
            tail.append({"period": label, "level": level, "var": v, "cvar": cv, "n": int(len(x)), "n_tail": n})

    return {
        "max_drawdown": _num(mdd),
        "worst_episode": worst,
        "longest_episode": longest,
        "current_drawdown": _num(dd.iloc[-1]),
        "current_days": current["total_days"] if current else 0,
        "underwater_ratio": _num(float((dd < -1e-12).mean())),
        "deep_ratio": _num(float((dd <= -0.10).mean())),
        "top_episodes": sorted(eps, key=lambda e: e["depth"])[:5],
        "rolling": rolling,
        "tail": tail,
        "downside_vol": _num(dvol),
        "annual_vol": _num(float(np.std(ret, ddof=1) * np.sqrt(TRADING_DAYS))),
        "sortino": _num(ret.mean() * TRADING_DAYS / dvol) if dvol else None,
        "calmar": _num(ann / abs(mdd)) if mdd else None,
    }


def risk_report(nav: pd.Series, bench: pd.Series) -> dict:
    """nav / bench 为日频净值（DatetimeIndex）。"""
    rolling = pd.DataFrame({f"{name}_{key}": rolling_mdd(s, w)
                            for name, s in (("nav", nav), ("bench", bench)) for key, w in WINDOWS.items()},
                           index=nav.index).resample("W-FRI").last().dropna(how="all")
    underwater = pd.DataFrame({"nav": nav / nav.cummax() - 1, "bench": bench / bench.cummax() - 1}
                              ).resample("W-FRI").min().dropna(how="all")
    ret = nav.pct_change().dropna().values
    counts, edges = np.histogram(ret, bins=60) if len(ret) else (np.array([]), np.array([]))

    def series(df):
        return {"dates": [str(d.date()) for d in df.index],
                **{c: [_num(x) for x in df[c]] for c in df.columns}}

    return {
        "strategy": _profile(nav),
        "bench": _profile(bench),
        "rolling_series": series(rolling),
        "underwater_series": series(underwater),
        "histogram": {"centers": [_num(x) for x in (edges[:-1] + edges[1:]) / 2], "counts": [int(x) for x in counts]},
    }
