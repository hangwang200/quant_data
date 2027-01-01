"""关注看板：给关注的股票算「估值」「生意模式」两个 0–100 分，供四象限散点图使用。

估值分（越高越贵），PE(TTM) 和 PB 各算一份，由前端切换；每份两种口径：
  self    当前值在自己近 N 年里的分位
  market  当前值在同市场全部股票里的分位
  亏损（PE 无效）或净资产为负（PB 无效）时该指标为空；前端选 PE 而 PE 无效时改用 PB 并标明。

生意模式分（越高越好）= 下列各项在同市场内分位的平均，数据取最近 5 份年报，每项至少要有 3 份；
少于两项有数据时不给自动分：
  roe      ROE 平均值
  roe_min  最差一年的 ROE（稳定性）
  gm       毛利率平均值（金融业不计）
  cash     经营现金流净额合计 ÷ 归母净利润合计（金融业不计；合计亏损的记最低）
这只是财务结果的代理指标，不含竞争格局、管理层等判断，所以允许手动打分覆盖。

估值价格（fair_value）：每家公司只用一个指标（val_metric，未选时同四象限：跟随看板，PE 亏损时改用 PB）。
每股收益 = 现价 ÷ PE(TTM)，每股净资产 = 现价 ÷ PB，都按当时已公布的财报。
  底裤价  每股数据 × 自身近 N 年该指标的 10% 分位
  合理价  每股数据 × 合理倍数；合理倍数可手动设定（fair_pe / fair_pb），默认取同行业整体估值。整体 PE = 总流通市值 ÷ 总利润
          （按市值加权的调和平均），不用简单中位数：A 股小盘股估值普遍偏高，中位数会把大公司都判成低估。
          只算该指标为正的公司；同行业不足 10 家时改用行业大类，再不足用全市场
  差额比率 现价 ÷ 合理价 − 1：≤ −20% 低估，≥ +20% 高估，其间合理
  自身有效历史不足约一年时没有底裤价。
"""
from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd

from backend import screener, user_store
from backend.db.conn import query_df
from backend.fin_deciles import sector_of
from backend.market import current

VAL_METRICS = ("pe_ttm", "pb")
N_ANNUAL, MIN_ANNUAL, MIN_PARTS = 5, 3, 2
FLOOR_Q, MIN_PEERS, MIN_HIST, GAP_BAND = 0.10, 10, 240, 0.20
BIZ_PARTS = {"roe": "ROE 五年平均", "roe_min": "最差一年 ROE", "gm": "毛利率五年平均", "cash": "现金流 ÷ 净利润"}


def _num(v):
    return None if v is None or not np.isfinite(v) else round(float(v), 2)


def _rank(s: pd.Series) -> pd.Series:
    return s.rank(pct=True) * 100


def _positive(v) -> bool:
    return v is not None and np.isfinite(v) and v > 0


def biz_scores(annual: pd.DataFrame, industry: pd.Series) -> pd.DataFrame:
    """annual: code, report_date, roe, gross_margin, net_profit, op_cash_net（年报）；industry: 以 code 为索引，
    同时限定参与排名的股票。返回各分项原值、分位（*_rank）和总分 biz_auto。"""
    a = annual[annual.code.isin(industry.index)].sort_values("report_date", ascending=False).groupby("code").head(N_ANNUAL)
    g = a.groupby("code")
    enough = lambda c: g[c].count() >= MIN_ANNUAL  # noqa: E731
    out = pd.DataFrame({"roe": g.roe.mean().where(enough("roe")), "roe_min": g.roe.min().where(enough("roe")),
                        "gm": g.gross_margin.mean().where(enough("gross_margin"))})
    both = a.dropna(subset=["net_profit", "op_cash_net"]).groupby("code")
    profit, ocf = both.net_profit.sum(), both.op_cash_net.sum()
    cash = (ocf / profit).where(profit > 0, -np.inf).where(both.size() >= MIN_ANNUAL)
    out["cash"] = cash.reindex(out.index)
    fin = out.index.map(lambda c: sector_of(industry.get(c)) == "金融")
    out.loc[fin, ["gm", "cash"]] = np.nan
    for k in BIZ_PARTS:
        out[f"{k}_rank"] = _rank(out[k])
    ranks = out[[f"{k}_rank" for k in BIZ_PARTS]]
    out["biz_auto"] = ranks.mean(axis=1).where(ranks.notna().sum(axis=1) >= MIN_PARTS)
    return out


def self_percentile(hist: pd.DataFrame, start: dt.date, metric: str) -> float | None:
    """hist: 单只股票按日期升序的 date / pe_ttm / pb。返回当前 metric 在 start 以来的分位（0 最便宜）。"""
    last = hist.iloc[-1]
    if not _positive(last[metric]):
        return None
    s = hist.loc[pd.to_datetime(hist.date) >= pd.Timestamp(start), metric]
    s = s[s > 0]
    # 有效数据不足约一年时，分位没有意义
    return _num((s < last[metric]).mean() * 100) if len(s) >= 240 else None


def peer_multiple(snap: pd.DataFrame, metric: str, industry) -> tuple[float | None, str | None, int]:
    """snap: 当前截面，含 industry / sector / float_mv / metric 列。依次在同行业、行业大类、全市场里，
    用指标为正的公司算整体估值（总市值 ÷ 总利润或总净资产），即群体中枢。"""
    ok = (snap[metric] > 0) & (snap.float_mv > 0)
    sector = sector_of(industry) if industry else None
    for label, mask in ((industry, snap.industry == industry), (sector, snap.sector == sector), ("全市场", None)):
        if mask is not None and (not label or label == "未分类"):
            continue
        g = snap[ok if mask is None else ok & mask]
        if len(g) >= MIN_PEERS:  # 整体法：总市值 ÷ 总利润（或总净资产），即按市值加权的调和平均
            return float(g.float_mv.sum() / (g.float_mv / g[metric]).sum()), label, len(g)
    return None, None, 0


def fair_value(hist: pd.DataFrame, start: dt.date, snap: pd.DataFrame, industry) -> dict | None:
    """hist: 单只股票按日期升序的 date / close / pe_ttm / pb。返回现价和 PE、PB 各自的每股数据、
    底裤倍数（自身近 N 年 10% 分位）、群体中枢倍数；价格由前端按所选指标和手动倍数计算。"""
    last = hist.iloc[-1]
    if not _positive(last.close):
        return None
    win = hist[pd.to_datetime(hist.date) >= pd.Timestamp(start)]
    parts = {}
    for m in VAL_METRICS:
        if not _positive(last[m]):
            parts[m] = None
            continue
        h = win[m][win[m] > 0]
        peer, group, n = peer_multiple(snap, m, industry)
        parts[m] = {"current": _num(last[m]), "per_share": float(last.close / last[m]),
                    "floor_mult": _num(h.quantile(FLOOR_Q)) if len(h) >= MIN_HIST else None,
                    "peer_mult": _num(peer), "group": group, "n_peers": n}
    return {"close": _num(last.close), "parts": parts}


def board(years: int = 5) -> dict:
    items = user_store.list_watch(current())
    base = {"years": years, "biz_parts": BIZ_PARTS, "date": None, "rows": [],
            "fair_rule": {"floor_q": FLOOR_Q * 100, "min_peers": MIN_PEERS, "gap_band": GAP_BAND * 100}}
    if not items:
        return base
    latest = pd.Timestamp(screener.latest_date()).date()
    snap = query_df("SELECT code, industry, pe_ttm, pb, float_mv FROM factor_daily WHERE date = ?", [latest])
    snap = screener.current_members(snap).set_index("code")
    ranks = {c: _rank(snap[c].where(snap[c] > 0)) for c in VAL_METRICS}
    snap["sector"] = snap.industry.map(lambda i: sector_of(i) if i else None)
    annual = query_df("""SELECT f.code, f.report_date, f.roe, f.gross_margin, f.net_profit, e.op_cash_net
                         FROM financial_report f LEFT JOIN fin_extra e USING (code, report_date)
                         WHERE {annual} AND f.report_date >= ?""".format(
        annual="f.is_annual" if current() == "hk" else "month(f.report_date) = 12"), [dt.date(latest.year - 7, 1, 1)])
    codes = [i["code"] for i in items]
    basic = query_df("SELECT code, name, industry, status FROM stock_basic WHERE code IN (SELECT unnest(?::VARCHAR[]))",
                     [codes]).set_index("code")
    # 不在最新截面里的关注股（停牌、退市、美股已调出成分）也参与排名，才有分可看
    industry = pd.concat([snap.industry, basic.industry[~basic.index.isin(snap.index)]])
    biz = biz_scores(annual, industry)
    hist = query_df("""SELECT code, date, close, pct_chg, pe_ttm, pb, float_mv, roe_ann, gross_margin, dividend_yield
                       FROM factor_daily WHERE code IN (SELECT unnest(?::VARCHAR[])) ORDER BY code, date""", [codes])
    hist = dict(list(hist.groupby("code")))
    start = (pd.Timestamp(latest) - pd.DateOffset(years=years)).date()
    notes: dict[str, list] = {}
    for n in user_store.list_notes(current()):
        notes.setdefault(n["code"], []).append(n)

    rows = []
    for it in items:
        c = it["code"]
        b = basic.loc[c] if c in basic.index else None
        r = it | {"name": b["name"] if b is not None else c, "industry": b["industry"] if b is not None else None,
                  "n_notes": len(notes.get(c, [])), "last_note": notes[c][0] if c in notes else None,
                  "date": None, "val": {k: {"self": None, "market": None} for k in VAL_METRICS}, "fair": None}
        h = hist.get(c)
        if h is not None:
            last = h.iloc[-1]
            r |= {k: _num(last[k]) for k in ("close", "pct_chg", "pe_ttm", "pb", "float_mv", "roe_ann", "gross_margin",
                                             "dividend_yield")}
            r["date"] = str(last.date)[:10]
            r["val"] = {k: {"self": self_percentile(h, start, k), "market": _num(ranks[k].get(c, np.nan))}
                        for k in VAL_METRICS}
            r["fair"] = fair_value(h, start, snap, r["industry"])
        s = biz.loc[c] if c in biz.index else None
        r["biz_auto"] = _num(s.biz_auto) if s is not None else None
        r["biz_parts"] = {k: {"value": _num(s[k]), "rank": _num(s[f"{k}_rank"])} for k in BIZ_PARTS} if s is not None else {}
        rows.append(r)
    return base | {"date": str(latest), "rows": rows}


def search_notes(q: str = "", market: str | None = None, code: str | None = None,
                 start: str | None = None, end: str | None = None) -> list[dict]:
    """笔记检索：空格分隔的关键字须全部命中（正文、公司名、代码或标签，不分大小写）；start/end 按记录日期（含）。"""
    from backend.market import use_market

    notes = user_store.list_notes(market, code)
    names: dict[str, str] = {}
    for m in {n["market"] for n in notes}:
        cs = sorted({n["code"] for n in notes if n["market"] == m})
        with use_market(m):
            df = query_df("SELECT code, name FROM stock_basic WHERE code IN (SELECT unnest(?::VARCHAR[]))", [cs])
        names |= dict(zip(df.code, df.name))
    tags = {w["code"]: w["tags"] for w in user_store.list_watch(market)}
    words = q.casefold().split()
    out = []
    for n in notes:
        day = n["created_at"][:10]
        if (start and day < start) or (end and day > end):
            continue
        r = n | {"name": names.get(n["code"], n["code"]), "tags": tags.get(n["code"], [])}
        text = "\n".join([r["content"], r["name"], r["code"], *r["tags"]]).casefold()
        if all(w in text for w in words):
            out.append(r)
    return out
