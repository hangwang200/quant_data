"""组合归因：把组合收益与波动（或相对基准的超额）拆成市场、行业、风格、特质与交易部分。

因子模型（Barra 式的简化版）：每个交易日对全市场股票做截面加权回归（权重 sqrt(流通市值)）
    r_i = Σ 行业哑变量 + Σ 风格暴露 × 风格收益 + e_i
行业大类收益按流通市值占比加权得到"市场"收益，各行业收益 = 回归系数 − 市场。
风格暴露为去极值标准化值，零点取流通市值加权均值（缺失记为零）。
暴露在每月最后一个交易日更新，只用于其后的交易日。

组合部分用上一交易日收盘持仓权重；实际净值收益与"持仓权重 × 个股收益"之差记为"交易与成本"
（调仓日开盘成交、佣金印花税滑点）。基准按成分股流通市值加权近似，指数实际收益与近似组合之差记为
"基准复制误差"。因此各项每日之和严格等于组合收益（或超额收益）。

风险贡献 = cov(分项, 总收益) / std(总收益) × sqrt(252)，各项之和等于年化波动（或跟踪误差）。
收益贡献 = 分项日均值 × 252（算术年化，与复合年化收益不同）。
"""
from __future__ import annotations

import bisect

import numpy as np
import pandas as pd

from backend.market import current as current_market
from backend.backtest import universe as U
from backend.db.conn import query_df
from backend.factor_diag import SECTOR_OF, STYLES
from backend.fin_deciles import SECTORS

TRADING_DAYS = 252
SECTOR_NAMES = list(SECTORS) + ["未分类"]
STYLE_NAMES = list(STYLES.values())
GROUPS = {"market": "市场", "industry": "行业", "style": "风格", "specific": "特质",
          "trading": "交易与成本", "bench_error": "基准复制误差"}


def exposures(snap: pd.DataFrame, codes_index: dict) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """截面 -> (股票下标, 设计矩阵[行业哑变量 | 风格 z 值], 流通市值)。缺失的风格值记为 0（中性）。"""
    df = snap[snap.code.isin(codes_index) & (snap.float_mv > 0)]
    j = df.code.map(codes_index).values.astype(int)
    sec = df.industry.map(SECTOR_OF).fillna("未分类")
    dummies = pd.get_dummies(sec, dtype=float).reindex(columns=SECTOR_NAMES, fill_value=0.0).values
    cols = []
    for name in STYLES:
        x = df[name].astype(float)
        if name == "float_mv":
            x = np.log(x.where(x > 0))
        ok = x.notna()
        z = pd.Series(0.0, index=df.index)
        if ok.sum() >= 20:
            zz = U.winsor_z(x[ok])
            # 以流通市值加权均值为零点，使"市场"对应市值加权组合
            z[ok] = zz - np.average(zz, weights=df.float_mv[ok])
        cols.append(z.values)
    return j, np.hstack([dummies, np.column_stack(cols)]), df.float_mv.values.astype(float)


def solve_day(X: np.ndarray, r: np.ndarray, mv: np.ndarray) -> tuple[np.ndarray, float, float]:
    """单日截面回归。返回 (系数, 市场收益, 加权 R²)。"""
    sw = np.sqrt(np.sqrt(mv))
    y = np.clip(r, -0.3, 0.3)   # 仅回归时截尾，持仓的特质收益仍按实际收益计算
    f, *_ = np.linalg.lstsq(X * sw[:, None], y * sw, rcond=None)
    n_sec = len(SECTOR_NAMES)
    share = X[:, :n_sec].T @ mv / mv.sum()
    market = float(share @ f[:n_sec])
    w = np.sqrt(mv)
    resid = y - X @ f
    tss = float(w @ (y - np.average(y, weights=w)) ** 2)
    return f, market, 1 - float(w @ resid ** 2) / tss if tss > 0 else np.nan


def decompose(weights: np.ndarray, r: np.ndarray, j: np.ndarray, X: np.ndarray, f: np.ndarray, market: float):
    """weights / r 为全部股票的向量。返回 (市场, 行业贡献[], 风格贡献[], 特质, Σw·r, 行业暴露[], 风格暴露[])。"""
    n_sec = len(SECTOR_NAMES)
    expo = X.T @ weights[j]
    covered = float(weights[j].sum())
    total = float(weights @ r)
    ind = expo[:n_sec] * (f[:n_sec] - market)
    sty = expo[n_sec:] * f[n_sec:]
    mkt = covered * market
    return mkt, ind, sty, total - mkt - ind.sum() - sty.sum(), total, expo[:n_sec], expo[n_sec:]


def risk_contrib(parts: pd.DataFrame, total: pd.Series) -> pd.Series:
    sd = total.std()
    if not sd:
        return pd.Series(0.0, index=parts.columns)
    return parts.apply(lambda c: c.cov(total)) / sd * np.sqrt(TRADING_DAYS)


def _num(x):
    return None if x is None or not np.isfinite(x) else round(float(x), 6)


def _view(group: pd.DataFrame, ind: pd.DataFrame, sty: pd.DataFrame, ind_x: pd.DataFrame, sty_x: pd.DataFrame,
          total: pd.Series) -> dict:
    vol = float(total.std() * np.sqrt(TRADING_DAYS))
    rc = risk_contrib(group, total)

    def table(ret: pd.DataFrame, expo: pd.DataFrame):
        r = risk_contrib(ret, total)
        return [{"name": n, "exposure": _num(expo[n].mean()), "ret": _num(ret[n].mean() * TRADING_DAYS),
                 "risk": _num(r[n])} for n in ret.columns if expo[n].abs().max() > 1e-9]

    weekly = group.cumsum().resample("W-FRI").last().dropna(how="all")
    yearly = group.groupby(group.index.year).sum()
    return {
        "ann_return": _num(total.mean() * TRADING_DAYS), "ann_vol": _num(vol),
        "groups": [{"key": k, "label": GROUPS[k], "ret": _num(group[k].mean() * TRADING_DAYS), "risk": _num(rc[k]),
                    "risk_share": _num(rc[k] / vol) if vol else None} for k in group.columns],
        "industry": table(ind, ind_x), "style": table(sty, sty_x),
        "cumulative": {"dates": [str(d.date()) for d in weekly.index],
                       **{k: [_num(v) for v in weekly[k]] for k in group.columns}},
        "yearly": {"years": [int(y) for y in yearly.index], **{k: [_num(v) for v in yearly[k]] for k in group.columns}},
    }


def _bench_codes(benchmark: str):
    """返回函数 d -> 基准成分代码集合。"""
    if benchmark.startswith("hk."):
        return lambda d, codes: U.universe_codes("hkc100" if benchmark == "hk.HKC100" else "all", d) or set(codes)
    if benchmark.startswith("us."):
        return lambda d, codes: U.universe_codes("ndx" if benchmark == "us.NDX" else "spx", d)
    idx = {"sh.000300": "hs300", "sh.000905": "zz500"}.get(benchmark)
    if idx is None:  # 没有历史成分的指数用整个板块近似
        prefix = {"sz.399006": ("sz.300", "sz.301"), "sh.000688": ("sh.688", "sh.689")}.get(benchmark, ("sh.",))
        return lambda d, codes: {c for c in codes if c.startswith(prefix)}
    return lambda d, codes: U.universe_codes(idx, d)


def attribute(weights: dict, nav: pd.Series, benchmark: str) -> dict:
    """weights: {日期: (股票下标数组, 收盘权重数组)}；nav: 日频组合净值（DatetimeIndex）。"""
    P = U.price_panel()
    codes, cidx, didx, close, cf = P["codes"], P["cidx"], P["didx"], P["close"], P["close_ff"]
    days = [d.date() for d in nav.index]
    month_ends = U.signal_dates([d for d in P["cal"] if d <= days[-1]], "M")
    first = max(bisect.bisect_left(month_ends, days[0]) - 1, 0)
    sig = [d for d in month_ends[first:] if d < days[-1]]
    cols = sorted(set(STYLES) | {"float_mv", "industry"})
    snaps = U.load_snapshots(sig, cols)
    sig = [d for d in sig if d in snaps]
    members = _bench_codes(benchmark)
    idx_close = query_df("SELECT date, close FROM index_daily WHERE code = ? AND date <= ? ORDER BY date",
                         [benchmark, days[-1]])
    bench_s = pd.Series(idx_close.close.values, index=pd.to_datetime(idx_close.date)).reindex(nav.index).ffill()
    bench_ret = bench_s.pct_change()
    port_ret = nav.pct_change()

    n = len(codes)
    cache: dict = {}
    rows, r2s, coverage = [], [], []
    for t in range(1, len(days)):
        prev, d = days[t - 1], days[t]
        held = weights.get(prev)
        if held is None or len(held[0]) == 0:
            continue
        k = bisect.bisect_left(sig, d) - 1      # 严格早于当日的最近月末
        if k < 0:
            continue
        s = sig[k]
        if s not in cache:
            j, X, mv = exposures(snaps[s], cidx)
            mem = members(s, codes)
            inb = np.array([codes[i] in mem for i in j])
            bw = np.zeros(n)
            bw[j[inb]] = mv[inb] / mv[inb].sum()
            cache = {s: (j, X, mv, bw)}
        j, X, mv, bw = cache[s]
        i, ip = didx[d], didx[prev]
        with np.errstate(all="ignore"):
            r = cf[i].astype(float) / cf[ip].astype(float) - 1
        r = np.nan_to_num(r)
        traded = np.isfinite(close[i, j])
        if traded.sum() < (50 if current_market() != "cn" else 100):
            continue
        f, market, r2 = solve_day(X[traded], r[j[traded]], mv[traded])
        w = np.zeros(n)
        w[held[0]] = held[1]
        p = decompose(w, r, j, X, f, market)
        b = decompose(bw, r, j, X, f, market)
        rows.append((nav.index[t], p, b, float(port_ret.iloc[t]), float(bench_ret.iloc[t])))
        r2s.append(r2)
        coverage.append(w[j].sum() / w.sum())
    if len(rows) < 60:
        raise ValueError("可归因的交易日不足 60 天")

    dates = pd.DatetimeIndex([x[0] for x in rows])
    rp = pd.Series([x[3] for x in rows], index=dates)
    rb = pd.Series([x[4] for x in rows], index=dates).fillna(0)

    def frames(side):
        get = lambda k: np.array([x[side][k] for x in rows])
        return (pd.Series(get(0), index=dates), pd.DataFrame(get(1), index=dates, columns=SECTOR_NAMES),
                pd.DataFrame(get(2), index=dates, columns=STYLE_NAMES), pd.Series(get(3), index=dates),
                pd.Series(get(4), index=dates), pd.DataFrame(get(5), index=dates, columns=SECTOR_NAMES),
                pd.DataFrame(get(6), index=dates, columns=STYLE_NAMES))

    pm, pi, ps, pe, pt, pix, psx = frames(1)
    bm, bi, bs, be, bt, bix, bsx = frames(2)
    total = pd.DataFrame({"market": pm, "industry": pi.sum(axis=1), "style": ps.sum(axis=1), "specific": pe,
                          "trading": rp - pt})
    excess = pd.DataFrame({"market": pm - bm, "industry": (pi - bi).sum(axis=1), "style": (ps - bs).sum(axis=1),
                           "specific": pe - be, "trading": rp - pt, "bench_error": bt - rb})
    return {
        "start": str(dates[0].date()), "end": str(dates[-1].date()), "days": len(dates),
        "r2": _num(np.nanmean(r2s)), "coverage": _num(np.mean(coverage)),
        "total": _view(total, pi, ps, pix, psx, rp),
        "excess": _view(excess, pi - bi, ps - bs, pix - bix, psx - bsx, rp - rb),
    }
