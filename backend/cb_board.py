"""可转债看板：当前全市场筛选 + 同一套选券规则的历史回测。

选券规则只定义一次（STRATEGIES），回测用历史截面，看板用当前截面，口径一致。
回测只含价格涨跌：不含票息（约 1%/年）、不计交易成本，成交按信号日次一交易日收盘价。
"""
from __future__ import annotations

import re
from functools import lru_cache

import numpy as np
import pandas as pd

from backend.db.conn import data_version, query_df

TOP_N = 20
PRICE_LO, PRICE_HI, MIN_YEARS = 80.0, 150.0, 0.5
LOW_RATINGS = {"A", "A-", "BBB+", "BBB", "BBB-", "BB+", "BB", "BB-", "B+", "B", "B-", "CCC", "CC", "C"}

# key -> (名称, 说明, 筛选函数, 排序函数)。输入是基础过滤后的截面（列 close/premium/pure_premium/conv_value），
# 返回按优先级排好的分数，越小越优先。
STRATEGIES = {
    "dual_low": ("双低", "价格 + 转股溢价率(%) 最小的 20 只", lambda c: c, lambda c: c.close + c.premium),
    "low_price": ("低价", "价格最低的 20 只（价格 ≥80）", lambda c: c, lambda c: c.close),
    "low_premium": ("低溢价进攻", "转股价值 ≥90 中，转股溢价率最低的 20 只",
                    lambda c: c[c.conv_value >= 90], lambda c: c.premium),
    "bond_floor": ("债底保护", "价格 ≤115 中，离纯债价值最近(纯债溢价率最低)的 20 只",
                   lambda c: c[c.close <= 115], lambda c: c.pure_premium),
}


def base_filter(c: pd.DataFrame) -> pd.DataFrame:
    return c[(c.close >= PRICE_LO) & (c.close <= PRICE_HI) & (c.years_left >= MIN_YEARS)
             & c.premium.notna() & c.pure_premium.notna()]


def pick(c: pd.DataFrame, key: str, n: int = TOP_N) -> list[str]:
    _, _, sel, score = STRATEGIES[key]
    c = sel(base_filter(c))
    return score(c).nsmallest(n).index.tolist() if len(c) else []


# ---------------- 历史回测 ----------------
def _panels() -> dict:
    d = query_df("""SELECT d.code, d.date, d.close, d.pure_value, d.conv_value, d.premium, d.pure_premium
                    FROM cb_daily d WHERE d.close IS NOT NULL""")
    d["date"] = pd.to_datetime(d.date)
    b = query_df("SELECT code, maturity_date, delist_date FROM cb_basic")
    mat = pd.to_datetime(b.set_index("code").maturity_date)
    out = {k: d.pivot(index="date", columns="code", values=k) for k in ("close", "conv_value", "premium", "pure_premium")}
    out["maturity"] = mat.reindex(out["close"].columns)
    return out


def _month_signals(cal: pd.DatetimeIndex, close: pd.DataFrame) -> list[int]:
    n = close.notna().sum(axis=1).values
    s = pd.Series(np.arange(len(cal)), index=cal)
    last = s.groupby([cal.year, cal.month]).max().values
    return [int(i) for i in last if n[i] >= 30]


def _stats(r: list[float], dates: list[pd.Timestamp]) -> dict:
    a = np.array(r)
    nav = np.cumprod(1 + a)
    n = len(a)
    ann = float(nav[-1] ** (12 / n) - 1) * 100
    vol = float(a.std(ddof=1) * np.sqrt(12)) * 100
    peak = np.maximum.accumulate(np.r_[1.0, nav])[1:]
    by_year = pd.Series(a, index=dates).groupby(lambda x: x.year).apply(lambda x: float(np.prod(1 + x) - 1) * 100)
    return {"ann": round(ann, 1), "vol": round(vol, 1), "ret_vol": round(ann / vol, 2) if vol else None,
            "mdd": round(float((nav / peak - 1).min()) * 100, 1), "win": round(float((a > 0).mean()) * 100, 0),
            "n_periods": n, "years": {str(k): round(v, 1) for k, v in by_year.items()},
            "nav": [[str(d.date()), round(float(v), 4)] for d, v in zip(dates, nav)]}


def _backtest() -> dict:
    P = _panels()
    close = P["close"]
    cal = close.index
    cf = close.ffill()
    sig = _month_signals(cal, close)
    keys = [*STRATEGIES, "all"]
    rets = {k: [] for k in keys}
    counts = {k: [] for k in keys}
    dates, buckets = [], []
    for a, b in zip(sig[:-1], sig[1:]):
        buy, sell = a + 1, min(b + 1, len(cal) - 1)
        if buy >= sell:
            continue
        t = cal[a]
        c = pd.DataFrame({k: P[k].iloc[a] for k in ("close", "premium", "pure_premium", "conv_value")})
        c = c[c.close.notna()]
        c["years_left"] = (P["maturity"].reindex(c.index) - t).dt.days / 365
        buy_px, sell_px = close.iloc[buy], cf.iloc[sell]
        fwd = (sell_px / buy_px - 1)

        def ret(codes):
            x = fwd.reindex(codes).dropna()
            return float(x.mean()) if len(x) else None
        r_all = ret(base_filter(c).index.tolist())
        if r_all is None:
            continue
        row = {"all": (r_all, len(base_filter(c)))}
        for k in STRATEGIES:
            codes = pick(c, k)
            row[k] = (ret(codes), len(codes))
        if any(v[0] is None for v in row.values()):
            continue
        for k in keys:
            rets[k].append(row[k][0])
            counts[k].append(row[k][1])
        dates.append(cal[sell])
        # 双低五分位：基础过滤后按 价格+溢价率 分五组，看下一个月的平均涨跌
        bf = base_filter(c)
        s = (bf.close + bf.premium)
        if len(bf) >= 25:
            q = pd.qcut(s.rank(method="first"), 5, labels=False)
            buckets.append([float(fwd.reindex(bf.index[q == g]).dropna().mean()) for g in range(5)])
    if len(dates) < 24:
        raise ValueError("可转债历史数据不足，请先运行 python -m backend.cli cb")
    out = []
    for k in keys:
        label, desc = ("全部（基础过滤后等权）", f"价格 {PRICE_LO:.0f}–{PRICE_HI:.0f}、剩余期限 ≥{MIN_YEARS} 年的全部转债等权") \
            if k == "all" else STRATEGIES[k][:2]
        out.append({"key": k, "label": label, "desc": desc, "avg_n": round(float(np.mean(counts[k])), 1),
                    **_stats(rets[k], dates)})
    bk = np.array(buckets)
    return {"strategies": out, "start": str(dates[0].date()), "end": str(dates[-1].date()),
            "buckets": [{"label": f"第{g + 1}组" + ("（双低最小）" if g == 0 else "（双低最大）" if g == 4 else ""),
                         "month_ret": round(float(bk[:, g].mean()) * 100, 2),
                         "win": round(float((bk[:, g] > 0).mean()) * 100, 0)} for g in range(5)],
            "n_bucket_months": len(bk)}


# ---------------- 当前截面 ----------------
def _count(text: str | None) -> tuple[int | None, int | None, int | None]:
    m = re.search(r"(\d+)\s*/\s*(\d+)\s*\|\s*(\d+)", text or "")
    return (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else (None, None, None)


def clean_rating(x) -> str | None:
    """东方财富评级带展望后缀（如 AA+sti、AAsti）；只留信用等级本身。"""
    m = re.match(r"^(AAA|AA\+|AA-|AA|A\+|A-|A|BBB[+-]?|BB[+-]?|B[+-]?|CCC|CC|C)", x) if isinstance(x, str) else None
    return m.group(1) if m else None


def _live() -> pd.DataFrame:
    live = query_df("SELECT * FROM cb_live")
    if live.empty:
        raise ValueError("没有可转债数据，请先运行 python -m backend.cli cb")
    recent = query_df("""SELECT code, date, close, pure_value FROM cb_daily
                         QUALIFY row_number() OVER (PARTITION BY code ORDER BY date DESC) <= 2""")
    recent = recent.sort_values(["code", "date"], ascending=[True, False])
    last = recent.groupby("code").agg(pure_value=("pure_value", "first"), c0=("close", "first"),
                                      c1=("close", "last")).reset_index()
    basic = query_df("SELECT code, rating, listing_date FROM cb_basic")
    st = query_df("""SELECT code AS stock_code, is_st FROM factor_daily
                     WHERE date = (SELECT max(date) FROM factor_daily)""")
    d = live.merge(last, on="code", how="left").merge(basic, on="code", how="left").merge(st, on="stock_code", how="left")
    # 库里最新一日若已等于实时价（收盘后同步），昨收取前一日；否则最新一日就是昨收
    d["prev_close"] = np.where((d.c0 - d.price).abs() < 1e-6, d.c1, d.c0)
    d["rating"] = d.rating.map(clean_rating)
    d["conv_value"] = d.stock_price / d.conv_price * 100
    d["premium"] = (d.price / d.conv_value - 1) * 100
    d["pure_premium"] = (d.price / d.pure_value - 1) * 100
    d["dual_low"] = d.price + d.premium
    d["years_left"] = (pd.to_datetime(d.maturity_date) - pd.Timestamp.today().normalize()).dt.days / 365
    d["close"] = d.price
    return d


def _flags(r) -> tuple[list[str], list[str]]:
    """(风险旗, 提示旗)。风险旗为真的不进入选券。"""
    risk, note = [], []
    hit, need, win = _count(r.count_text)
    status = r.redeem_status or ""
    if status in ("已公告强赎", "公告要强赎"):
        risk.append("已公告强赎")
    elif status == "公告不强赎":
        note.append("公告不强赎")
    elif hit is not None and need and hit >= need - 5:
        risk.append(f"接近强赎 {hit}/{need}")
    if pd.notna(r.last_trade):
        risk.append("已定最后交易日")
    if r.is_st == 1:
        risk.append("正股ST")
    if r.rating in LOW_RATINGS:
        risk.append(f"评级{r.rating}")
    if pd.notna(r.years_left) and r.years_left < MIN_YEARS:
        risk.append("临近到期")
    if pd.notna(r.size_left) and r.size_left < 1:
        note.append("剩余规模<1亿")
    if pd.notna(r.price) and r.price > PRICE_HI:
        note.append("价格>150")
    if pd.notna(r.premium) and r.premium > 30:
        note.append("溢价率>30%")
    return risk, note


def _num(x):
    return None if x is None or (isinstance(x, float) and not np.isfinite(x)) or pd.isna(x) else float(x)


def current() -> dict:
    d = _live()
    # 还在申购、没有交易日行情的新债（面值 100）不是可交易标的
    d = d[d.price.notna() & d.stock_price.notna() & d.conv_price.notna() & d.c0.notna()].copy()
    d = d.set_index("code", drop=False)
    flags = {c: _flags(r) for c, r in zip(d.code, d.itertuples())}
    ok = d[[not flags[c][0] for c in d.code]]
    picks = {k: pick(ok, k) for k in STRATEGIES}
    rows = []
    rank = d.dual_low.rank(method="min")
    for c, r in zip(d.code, d.itertuples()):
        risk, note = flags[c]
        rows.append({
            "code": c, "name": r.name, "stock_code": r.stock_code, "stock_name": r.stock_name,
            "price": _num(r.price), "pct_chg": _num((r.price / r.prev_close - 1) * 100) if pd.notna(r.prev_close) and r.prev_close else None,
            "conv_value": _num(r.conv_value), "premium": _num(r.premium), "pure_value": _num(r.pure_value),
            "pure_premium": _num(r.pure_premium), "dual_low": _num(r.dual_low), "dual_rank": int(rank[c]),
            "years_left": _num(r.years_left), "size_left": _num(r.size_left), "rating": r.rating if pd.notna(r.rating) else None,
            "stock_price": _num(r.stock_price), "conv_price": _num(r.conv_price), "trigger_price": _num(r.trigger_price),
            "redeem_status": r.redeem_status or None, "count_text": r.count_text, "maturity": str(r.maturity_date)[:10] if pd.notna(r.maturity_date) else None,
            "risk": risk, "note": note, "in": [k for k in STRATEGIES if c in picks[k]],
        })
    asof = query_df("SELECT max(date) d FROM cb_daily").d.iloc[0]
    return {"rows": rows, "asof": str(asof)[:10], "picks": picks, "n": len(rows),
            "n_risk": sum(bool(x["risk"]) for x in rows),
            "median_price": _num(d.price.median()), "median_premium": _num(d.premium.median())}


@lru_cache(maxsize=2)
def _cached(stamp: tuple) -> dict:
    return {"current": current(), "backtest": _backtest()}


def board() -> dict:
    out = _cached(data_version("cb_basic", "cb_daily", "cb_live", "factor_daily"))
    return out | {"strategies": [{"key": k, "label": v[0], "desc": v[1]} for k, v in STRATEGIES.items()]}
