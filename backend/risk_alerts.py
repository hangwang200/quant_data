"""关注公司的风险警示（仅 A 股）：四类规则，每条给出等级 high / mid / low 和一句原因。

ST 与退市   已被 ST；最新年报亏损且营收低于 3 亿（创业板、科创板 1 亿）；净资产为负；审计意见非标；
            股价低于 1 元 / 2 元；流通市值低于 5 亿（退市线为总市值，这里只有流通市值，偏严）
财务恶化   营收、净利润连续两期同比下滑；净利润同比降幅超过 50%；最新年报亏损；
            经营现金流为负或不到净利润一半；应收、存货增速比营收高 30 个百分点以上（且占同期营收 5% 以上）；一年内到期有息债务超过可用现金
股价与估值 近 20 日跌幅超过 20%；距一年高点回撤超过 40%；接近一年低点；20 日波动率是 60 日的 1.8 倍以上；
            PE 处于自身近 5 年 95% 分位以上
公告与质押 近 180 天公告标题含立案、处罚、资金占用（高），问询、监管、冻结、风险提示（中），诉讼、减持（低）；
            控股股东等质押比例 30% 以上（中）、50% 以上（高）

阈值都是经验值，只用于提醒，不代表判断。公告、质押、审计意见需先"检查新数据"（refresh）拉取。
"""
from __future__ import annotations

import datetime as dt
import logging
import re

import numpy as np
import pandas as pd

from backend import user_store
from backend.db.conn import query_df

log = logging.getLogger(__name__)
LEVELS = {"high": 3, "mid": 2, "low": 1}
CATS = ["ST 与退市", "财务恶化", "股价与估值", "公告与质押"]
NOTICE_DAYS = 180
NOTICE_RULES = [  # (等级, 标签, 标题正则)
    ("high", "立案处罚", r"立案|行政处罚|事先告知|市场禁入"),
    ("high", "资金占用担保", r"(?<!非经营性)资金占用(?!及其他|情况)|违规担保"),
    ("high", "退市风险", r"终止上市|退市风险警示"),
    ("mid", "监管问询", r"问询函|关注函|监管函|警示函|监管措施"),
    ("mid", "冻结", r"冻结|司法拍卖"),
    ("mid", "风险提示", r"风险提示|风险警示"),
    ("low", "诉讼仲裁", r"诉讼|仲裁"),
    ("low", "股东减持", r"减持"),
]


def _f(v) -> float | None:
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return x if np.isfinite(x) else None


def _yi(v: float) -> str:
    return f"{v / 1e8:.2f} 亿"


def watch_codes() -> list[dict]:
    return [w for w in user_store.list_watch("cn")]


# ---------------- 各类检查：输入为该股票的数据，返回 [(等级, 原因)] ----------------
def check_st(snap: dict, annual: dict | None, bps, opinion) -> list[tuple[str, str]]:
    out = []
    code = snap["code"]
    if snap.get("is_st") == 1 or "ST" in str(snap.get("name") or ""):
        out.append(("high", "已被实施风险警示（ST）"))
    if annual:
        limit = 1e8 if code.startswith(("sz.30", "sh.688")) else 3e8
        np_, rev = _f(annual.get("net_profit")), _f(annual.get("revenue"))
        if np_ is not None and rev is not None and np_ < 0 and rev < limit:
            out.append(("high", f"{annual['year']} 年报亏损且营收 {_yi(rev)}，低于 {_yi(limit)}（*ST 财务条件）"))
    if bps is not None and bps < 0:
        out.append(("high", "净资产为负"))
    if isinstance(opinion, str) and opinion and opinion != "标准无保留意见":
        lv = "high" if ("无法表示" in opinion or "否定" in opinion) else "mid"
        out.append((lv, f"审计意见：{opinion}"))
    close = _f(snap.get("close"))
    if close is not None and close < 1:
        out.append(("high", f"股价 {close:.2f} 元，低于 1 元（面值退市风险）"))
    elif close is not None and close < 2:
        out.append(("mid", f"股价 {close:.2f} 元，接近 1 元面值线"))
    mv = _f(snap.get("float_mv"))
    if mv is not None and mv < 5:
        out.append(("mid", f"流通市值 {mv:.1f} 亿，低于 5 亿"))
    return out


def check_fin(fin: pd.DataFrame, extra: pd.DataFrame) -> list[tuple[str, str]]:
    """fin: financial_report 该股按报告期升序；extra: fin_extra 该股按报告期升序。"""
    out = []
    both_down = False
    if len(fin) >= 2:
        a, b = fin.iloc[-2], fin.iloc[-1]
        if all(_f(x) is not None and _f(x) < 0 for x in (a.revenue_yoy, b.revenue_yoy, a.net_profit_yoy, b.net_profit_yoy)):
            both_down = True
            out.append(("mid", f"营收、净利润连续两期同比下滑（{str(b.report_date)[:10]} 营收 {b.revenue_yoy:+.1f}%、"
                               f"净利润 {b.net_profit_yoy:+.1f}%）"))
    if len(fin):
        b = fin.iloc[-1]
        y = _f(b.net_profit_yoy)
        if y is not None and y < -50 and not both_down:
            out.append(("mid", f"{str(b.report_date)[:10]} 净利润同比 {y:+.1f}%"))
        ann = fin[pd.to_datetime(fin.report_date).dt.month == 12]
        if len(ann) and _f(ann.iloc[-1].net_profit) is not None and ann.iloc[-1].net_profit < 0:
            out.append(("mid", f"{str(ann.iloc[-1].report_date)[:4]} 年报亏损 {_yi(ann.iloc[-1].net_profit)}"))
    if len(extra) and len(fin):
        e = extra.iloc[-1]
        same = fin[fin.report_date == e.report_date]
        np_ = _f(same.iloc[0].net_profit) if len(same) else None
        ocf = _f(e.op_cash_net)
        if ocf is not None and ocf < 0:
            out.append(("mid", f"{str(e.report_date)[:10]} 经营现金流为负（{_yi(ocf)}）"))
        elif ocf is not None and np_ and np_ > 0 and ocf < 0.5 * np_:
            out.append(("low", f"{str(e.report_date)[:10]} 经营现金流只有净利润的 {ocf / np_ * 100:.{0 if ocf / np_ >= 0.1 else 1}f}%"))
        prev = extra[pd.to_datetime(extra.report_date) == pd.Timestamp(e.report_date) - pd.DateOffset(years=1)]
        rev_y = _f(same.iloc[0].revenue_yoy) if len(same) else None
        rev = _f(same.iloc[0].revenue) if len(same) else None
        if len(prev) and rev_y is not None and rev:
            p = prev.iloc[0]
            for col, label in (("receivable", "应收账款"), ("inventory", "存货")):
                now, old = _f(e[col]), _f(p[col])
                if now and old and old > 0:
                    g = (now / old - 1) * 100
                    # 占同期营收不到 5% 的不算（茅台应收 0.26→3.6 亿，只占营收 0.3%）
                    if g - rev_y > 30 and now > 1e8 and now / rev > 0.05:
                        out.append(("low", f"{label}同比 {g:+.0f}%，营收 {rev_y:+.0f}%"))
        try:
            from backend.liquidity import compute
            liq = compute(extra.tail(1))
            if len(liq) and liq.iloc[0].short_debt > 0 and _f(liq.iloc[0].cover) is not None and liq.iloc[0].cover < 1:
                r = liq.iloc[0]
                out.append(("mid" if r.cover < 0.5 else "low",
                            f"一年内到期有息债务 {_yi(r.short_debt)}，可用现金 {_yi(r.cash_avail)}（覆盖 {r.cover * 100:.0f}%）"))
        except Exception:  # noqa: BLE001 — 缺流动性字段（较早报告期）时跳过
            pass
    return out


def check_price(snap: dict, px: pd.DataFrame, pe_pct: float | None) -> list[tuple[str, str]]:
    """px: 近一年 close_hfq（升序）。"""
    out = []
    m20 = _f(snap.get("mom_20"))
    if m20 is not None and m20 < -20:
        out.append(("mid", f"近 20 日下跌 {m20:.1f}%"))
    if len(px) >= 120:
        c = px.close_hfq.to_numpy(dtype=float)
        dd = c[-1] / c.max() - 1
        if dd < -0.4:
            out.append(("mid", f"距一年高点回撤 {dd * 100:.0f}%"))
        if c[-1] <= c.min() * 1.02:
            out.append(("low", "股价接近一年最低点"))
    v20, v60 = _f(snap.get("vol_20")), _f(snap.get("vol_60"))
    if v20 and v60 and v20 > 1.8 * v60:
        out.append(("low", f"20 日波动率 {v20:.0f}%，是 60 日的 {v20 / v60:.1f} 倍"))
    if pe_pct is not None and pe_pct > 95:
        out.append(("low", f"PE 处于近 5 年 {pe_pct:.0f}% 分位"))
    return out


def check_notice(notices: pd.DataFrame, pledge) -> list[tuple[str, str, str | None]]:
    out = []
    # "撤销风险警示"是好消息，不算；一条公告只归入最先（最严重）命中的一类
    left = notices[~notices.title.str.contains(r"撤销.{0,12}风险警示", regex=True, na=False)] if len(notices) else notices
    for lv, tag, pat in NOTICE_RULES:
        mask = left.title.str.contains(pat, regex=True, na=False) if len(left) else pd.Series(dtype=bool)
        hit, left = (left[mask], left[~mask]) if len(left) else (left, left)
        if len(hit):
            h = hit.sort_values("notice_date").iloc[-1]
            more = f"等 {len(hit)} 条" if len(hit) > 1 else ""
            out.append((lv, f"{tag}：{h.title}{more}", str(h.notice_date)[:10]))
    p = _f(pledge)
    if p is not None and p >= 50:
        out.append(("high", f"股权质押比例 {p:.1f}%", None))
    elif p is not None and p >= 30:
        out.append(("mid", f"股权质押比例 {p:.1f}%", None))
    return out


# ---------------- 汇总 ----------------
def _pe_pct(codes: list[str], since: dt.date) -> dict[str, float]:
    d = query_df("""SELECT code, date, pe_ttm FROM factor_daily
                    WHERE code IN (SELECT unnest(?::VARCHAR[])) AND date >= ? AND pe_ttm > 0 ORDER BY code, date""",
                 [codes, since])
    out = {}
    for c, g in d.groupby("code"):
        v = g.pe_ttm.to_numpy(dtype=float)
        if len(v) > 250:
            out[c] = float((v < v[-1]).mean() * 100)
    return out


def board() -> dict:
    watch = watch_codes()
    codes = [w["code"] for w in watch]
    if not codes:
        return {"date": None, "rows": [], "cats": CATS, "fetched": {}}
    date = query_df("SELECT max(date) d FROM factor_daily").d.iloc[0]
    snap = query_df("""SELECT code, name, is_st, close, float_mv, mom_20, vol_20, vol_60, pe_ttm
                       FROM factor_daily WHERE date = ? AND code IN (SELECT unnest(?::VARCHAR[]))""", [date, codes])
    snap = {r["code"]: r for r in snap.to_dict("records")}
    d0 = pd.Timestamp(date).date()
    px = query_df("""SELECT code, date, close_hfq FROM factor_daily
                     WHERE code IN (SELECT unnest(?::VARCHAR[])) AND date >= ? ORDER BY code, date""",
                  [codes, d0 - dt.timedelta(days=365)])
    pe_pct = _pe_pct(codes, d0 - dt.timedelta(days=365 * 5))
    fin = query_df("""SELECT code, report_date, revenue, revenue_yoy, net_profit, net_profit_yoy, bps
                      FROM financial_report WHERE code IN (SELECT unnest(?::VARCHAR[])) AND report_date >= ?
                      ORDER BY code, report_date""", [codes, d0 - dt.timedelta(days=365 * 3)])
    extra = query_df("""SELECT * FROM fin_extra WHERE code IN (SELECT unnest(?::VARCHAR[])) AND report_date >= ?
                        ORDER BY code, report_date""", [codes, d0 - dt.timedelta(days=365 * 3)])
    opinion = query_df("""SELECT code, opinion FROM st_fin WHERE code IN (SELECT unnest(?::VARCHAR[]))
                          AND month(report_date) = 12 QUALIFY row_number() OVER (PARTITION BY code ORDER BY report_date DESC) = 1""",
                       [codes])
    opinion = dict(zip(opinion.code, opinion.opinion))
    pledge = query_df("SELECT code, ratio, trade_date FROM st_pledge WHERE code IN (SELECT unnest(?::VARCHAR[]))", [codes])
    pledge_d = dict(zip(pledge.code, pledge.ratio))
    notices = query_df("""SELECT code, notice_date, title FROM st_notice WHERE code IN (SELECT unnest(?::VARCHAR[]))
                          AND notice_date >= ?""", [codes, dt.date.today() - dt.timedelta(days=NOTICE_DAYS)])
    rows = []
    for w in watch:
        c = w["code"]
        s = snap.get(c)
        if s is None:
            rows.append({"code": c, "name": w.get("name") or c, "level": 0, "alerts": [], "note": "没有最新行情（可能已退市或停牌）"})
            continue
        f = fin[fin.code == c].reset_index(drop=True)
        ann = f[pd.to_datetime(f.report_date).dt.month == 12]
        annual = ({"year": str(ann.iloc[-1].report_date)[:4], "net_profit": ann.iloc[-1].net_profit,
                   "revenue": ann.iloc[-1].revenue} if len(ann) else None)
        bps = _f(f.iloc[-1].bps) if len(f) else None
        alerts = []
        for cat, items in (("ST 与退市", check_st(s, annual, bps, opinion.get(c))),
                           ("财务恶化", check_fin(f, extra[extra.code == c].reset_index(drop=True))),
                           ("股价与估值", check_price(s, px[px.code == c], pe_pct.get(c)))):
            alerts += [{"cat": cat, "level": lv, "text": t, "date": None} for lv, t in items]
        alerts += [{"cat": "公告与质押", "level": lv, "text": t, "date": d}
                   for lv, t, d in check_notice(notices[notices.code == c], pledge_d.get(c))]
        alerts.sort(key=lambda a: (-LEVELS[a["level"]], CATS.index(a["cat"])))
        rows.append({"code": c, "name": s.get("name") or c, "level": max((LEVELS[a["level"]] for a in alerts), default=0),
                     "alerts": alerts})
    rows.sort(key=lambda r: (-r["level"], -len(r["alerts"]), r["code"]))
    fetched = {
        "notice": str(query_df("SELECT max(notice_date) d FROM st_notice WHERE code IN (SELECT unnest(?::VARCHAR[]))", [codes]).d.iloc[0] or "")[:10] or None,
        "pledge": str(pledge.trade_date.max())[:10] if len(pledge) else None,
        "opinion": len(opinion),
    }
    return {"date": str(date)[:10], "rows": rows, "cats": CATS, "fetched": fetched, "notice_days": NOTICE_DAYS}


def refresh() -> dict:
    """拉取关注公司的近期公告、质押比例和最新年报审计意见（复用 ST 看板的抓取与表）。"""
    from backend.db.conn import upsert_df
    from backend.etl import st_info

    codes = [w["code"] for w in watch_codes()]
    if not codes:
        return {"errors": []}
    today = dt.date.today()
    errors = st_info.sync_notices(codes, today)
    try:
        st_info.sync_pledge(codes)
    except Exception as e:  # noqa: BLE001
        errors.append(f"质押：{e!r}"[:200])
    try:
        year = int(query_df("""SELECT max(year(report_date)) y FROM financial_report
                               WHERE month(report_date) = 12 AND announce_date <= current_date""").y.iloc[0])
        d = st_info.fetch_fin(codes, dt.date(year, 12, 31))
        if len(d):
            upsert_df("st_fin", d, ["code", "report_date"])
    except Exception as e:  # noqa: BLE001
        errors.append(f"审计意见：{e!r}"[:200])
    return {"errors": errors}
