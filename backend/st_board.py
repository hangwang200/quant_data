"""ST 看板：警示等级、摘帽条件清单、连续改善、历史摘帽概率。仅 A 股。

历史样本：2015 年起每年 11 月 20 日（或之前最近交易日）处于 ST 的股票，用当时已公告的财报做特征，
观察一年后是否"仍在交易且已不是 ST"（记为摘帽）。用逻辑回归估计当前 ST 股的摘帽概率，
校准表按年份向前滚动检验（只用更早年份训练）。
局限：退市规则 2024 年大改，历史样本多数在旧规则下；历史上无法区分 ST 与 *ST；概率不代表收益。

摘帽条件按财务类指标判断（沪深现行规则的简化版）：利润总额/净利润/扣非孰低为负且营业收入低于门槛
（主板 3 亿，创业板、科创板 1 亿）、净资产为负、审计意见为保留/无法表示/否定（带强调事项段的无保留意见只作提示）。营业收入未扣除与主业无关部分。
规范类、重大违法类情形只能从公告标题提示，需自行阅读公告。
"""
from __future__ import annotations

import datetime as dt
import re

import numpy as np
import pandas as pd

from backend import st_text
from backend.db.conn import data_version, query_df
from backend.fin_deciles import sector_of

FEATURES = ["bps_pos", "ytd_profit", "annual_profit", "revenue_ok", "profit_up", "ocf_pos",
            "streak", "log_price", "log_mv", "st_years"]
FLAT = 0.05      # 单季利润同比降幅在 5% 以内视为持平
ROE_FLAT = 0.5   # ROE 同比下降 0.5 个百分点以内视为持平
EVENTS = {
    "摘帽进展": r"撤销.{0,12}风险警示",
    "重整": r"重整",
    "立案处罚": r"立案|行政处罚|事先告知",
    "终止上市风险": r"终止上市",
    "资金占用担保": r"(?<!非经营性)资金占用(?!及其他|情况)|违规担保",
    "业绩预告": r"业绩预告",
    "风险警示": r"风险警示",
}


def threshold(code: str) -> float:
    return 1e8 if code.startswith(("sz.30", "sh.688")) else 3e8


# ---------------- 财报序列 ----------------
def streaks(fin: pd.DataFrame) -> dict:
    """一只股票已公告的财报（report_date 升序去重）-> 截至最新一期连续改善或持平的季数。"""
    by = {(r.report_date.year, r.report_date.month // 3): r for r in fin.itertuples()}
    if not by:
        return {"profit_streak": 0, "roe_streak": 0, "quarters": []}

    def single(y, q):
        cur, prev = by.get((y, q)), by.get((y, q - 1))
        if cur is None or pd.isna(cur.net_profit):
            return np.nan
        if q == 1:
            return cur.net_profit
        return cur.net_profit - prev.net_profit if prev is not None else np.nan

    quarters = []
    for y, q in sorted(by):
        a, b = single(y, q), single(y - 1, q)
        r, ly = by[(y, q)], by.get((y - 1, q))
        quarters.append({
            "period": f"{y}Q{q}", "single_profit": None if pd.isna(a) else float(a),
            "profit_ok": bool(pd.notna(a) and pd.notna(b) and a >= b - FLAT * abs(b)),
            "roe": None if pd.isna(r.roe) else float(r.roe),
            "roe_ok": bool(ly is not None and pd.notna(r.roe) and pd.notna(ly.roe) and r.roe >= ly.roe - ROE_FLAT),
        })

    def run(key):
        n, last = 0, None
        for x, (y, q) in zip(reversed(quarters), sorted(by, reverse=True)):
            idx = y * 4 + q
            if not x[key] or (last is not None and last - idx != 1):
                break
            n, last = n + 1, idx
        return n

    return {"profit_streak": run("profit_ok"), "roe_streak": run("roe_ok"), "quarters": quarters[-12:]}


def _fin_features(code: str, fin: pd.DataFrame) -> dict:
    last = fin.iloc[-1]
    ann = fin[fin.report_date.dt.month == 12]
    a = ann.iloc[-1] if len(ann) else None
    q = last.report_date.month // 3
    # 全年营收估计 = 本期累计 × 去年(全年 / 同期累计)；缺数据时按季度数线性外推
    est = last.revenue * 4 / q if pd.notna(last.revenue) else np.nan
    if q == 4:
        est = last.revenue
    elif a is not None and a.report_date.year == last.report_date.year - 1:
        same = fin[(fin.report_date.dt.year == a.report_date.year) & (fin.report_date.dt.month == 3 * q)]
        if len(same) and same.revenue.iloc[0] > 0 and pd.notna(a.revenue):
            est = last.revenue * min(a.revenue / same.revenue.iloc[0], 3 * 4 / q)
    return {
        "period": last.report_date.date(), "ytd_np": last.net_profit, "ytd_np_yoy": last.net_profit_yoy,
        "ytd_revenue": last.revenue, "revenue_est": est, "bps": last.bps, "roe": last.roe, "ocf_ps": last.ocf_ps,
        "annual_year": None if a is None else int(a.report_date.year),
        "annual_np": np.nan if a is None else a.net_profit, "annual_revenue": np.nan if a is None else a.revenue,
        "annual_total_profit": np.nan if a is None else a.total_profit,
        "bps_pos": float(last.bps > 0), "ytd_profit": float(last.net_profit > 0),
        "annual_profit": float(a is not None and a.net_profit > 0), "revenue_ok": float(est >= threshold(code)),
        "profit_up": float(last.net_profit_yoy >= 0), "ocf_pos": float(last.ocf_ps > 0),
    }


def _load_fin(codes: list[str]) -> dict[str, pd.DataFrame]:
    d = query_df("""SELECT code, report_date, effective_date, revenue, net_profit, net_profit_yoy, total_profit,
                           bps, roe, ocf_ps
                    FROM financial_report WHERE code IN (SELECT unnest($1::VARCHAR[]))
                    UNION ALL
                    SELECT code, report_date, effective_date, revenue, net_profit, net_profit_yoy, total_profit,
                           bps, roe, ocf_ps
                    FROM st_hist_fin WHERE code IN (SELECT unnest($1::VARCHAR[]))
                      AND code NOT IN (SELECT code FROM financial_report)
                    ORDER BY code, report_date""", [codes])
    for c in ("report_date", "effective_date"):
        d[c] = pd.to_datetime(d[c])
    return {k: g for k, g in d.groupby("code")}


def features(dates: list[dt.date]) -> pd.DataFrame:
    """各信号日处于 ST 的股票及其特征（只用当时已生效的财报）。"""
    base = query_df("""SELECT code, date, name, industry, close, close_hfq, float_mv, pe_ttm, pb
                       FROM factor_daily WHERE is_st = 1 AND date IN (SELECT unnest(?::DATE[]))""", [dates])
    if base.empty:
        return base
    codes = sorted(base.code.unique())
    fins = _load_fin(codes)
    # 当前这段 ST 从什么时候开始：信号日之前最后一个非 ST 交易日之后
    clean = query_df("""SELECT code, date FROM factor_daily WHERE is_st = 0
                        AND code IN (SELECT unnest(?::VARCHAR[])) ORDER BY date""", [codes])
    clean = {k: g.date.values for k, g in clean.groupby("code")}
    rows = []
    for r in base.itertuples():
        d = pd.Timestamp(r.date)
        fin = fins.get(r.code)
        if fin is None:
            continue
        fin = fin[(fin.effective_date <= d) & (fin.report_date >= d - pd.Timedelta(days=365 * 5))]
        if fin.empty or fin.report_date.iloc[-1] < d - pd.Timedelta(days=400):
            continue
        s = streaks(fin)
        prior = clean.get(r.code, np.array([], dtype="datetime64[ns]"))
        i = np.searchsorted(prior, d.to_datetime64())
        since = pd.Timestamp(prior[i - 1]) if i else None
        years = (d - since).days / 365 if since is not None else 5.0
        rows.append({
            "code": r.code, "date": d.date(), "name": r.name, "industry": r.industry, "close": r.close,
            "close_hfq": r.close_hfq, "float_mv": r.float_mv, "pe_ttm": r.pe_ttm, "pb": r.pb,
            **_fin_features(r.code, fin), **s,
            "st_since": None if since is None else str(since.date()), "st_years": min(years, 5.0),
            "streak": min(s["profit_streak"], 4) / 4,
            "log_price": np.log(max(r.close, 0.1)),
            "log_mv": np.log(max(r.float_mv, 0.1)) if pd.notna(r.float_mv) else np.log(20),
        })
    return pd.DataFrame(rows)


# ---------------- 历史样本与模型 ----------------
def fit_logit(X: np.ndarray, y: np.ndarray, l2: float = 1.0, iters: int = 50) -> tuple:
    """L2 逻辑回归（牛顿法），特征内部标准化。返回 (均值, 标准差, 系数)。"""
    mu, sd = X.mean(0), X.std(0)
    sd[sd == 0] = 1
    Z = np.column_stack([np.ones(len(X)), (X - mu) / sd])
    w = np.zeros(Z.shape[1])
    pen = np.eye(len(w)) * l2
    pen[0, 0] = 0
    for _ in range(iters):
        p = 1 / (1 + np.exp(-Z @ w))
        step = np.linalg.solve((Z * (p * (1 - p))[:, None]).T @ Z + pen, Z.T @ (y - p) - pen @ w)
        w += step
        if np.abs(step).max() < 1e-8:
            break
    return mu, sd, w


def predict(model: tuple, X: np.ndarray) -> np.ndarray:
    mu, sd, w = model
    return 1 / (1 + np.exp(-(w[0] + (X - mu) / sd @ w[1:])))


def history() -> pd.DataFrame:
    """每年 11 月 20 日的 ST 样本及一年后结果。只含已走满一年的年份。"""
    cal = pd.to_datetime(query_df("SELECT DISTINCT date FROM index_daily WHERE code = 'sh.000300'").date)
    last = cal.max()

    def on_or_before(d):
        return cal[cal <= pd.Timestamp(d)].max().date()

    pairs = {on_or_before(f"{y}-11-20"): on_or_before(f"{y + 1}-11-20")
             for y in range(2015, last.year) if pd.Timestamp(f"{y + 1}-11-20") <= last}
    f = features(list(pairs))
    ends = query_df("SELECT code, date, is_st, close_hfq FROM factor_daily WHERE date IN (SELECT unnest(?::DATE[]))",
                    [list(pairs.values())])
    ends["date"] = pd.to_datetime(ends.date).dt.date
    f["end"] = f.date.map(pairs)
    m = f.merge(ends.rename(columns={"date": "end", "close_hfq": "end_hfq"}), on=["code", "end"], how="left")
    info = query_df("SELECT code, out_date FROM stock_basic")
    out_date = dict(zip(info.code, pd.to_datetime(info.out_date)))
    m["removed"] = (m.is_st == 0).astype(float)
    m["delisted"] = [float(pd.isna(e) and pd.notna(out_date.get(c)) and out_date[c] <= pd.Timestamp(d))
                     for c, d, e in zip(m.code, m.end, m.end_hfq)]
    # 一年后无行情（退市或长期停牌）：按最后一个收盘价计算收益
    lastpx = query_df("""SELECT p.code, p.date AS end, arg_max(f.close_hfq, f.date) AS last_hfq
                         FROM (SELECT unnest(?::VARCHAR[]) AS code, unnest(?::DATE[]) AS date) p
                         JOIN factor_daily f ON f.code = p.code AND f.date <= p.date GROUP BY 1, 2""",
                      [m.code.tolist(), m.end.tolist()])
    lastpx["end"] = pd.to_datetime(lastpx.end).dt.date
    m = m.merge(lastpx, on=["code", "end"], how="left")
    m["ret"] = (m.end_hfq.fillna(m.last_hfq) / m.close_hfq - 1) * 100
    return m


BINS = [(0.0, 0.2), (0.2, 0.4), (0.4, 0.6), (0.6, 1.01)]


def calibration(h: pd.DataFrame, first_test: int = 2019) -> list[dict]:
    """滚动样本外：每年只用更早年份训练，按预测概率分档统计实际结果。"""
    h = h.assign(year=[d.year for d in h.date])
    parts = []
    for y in sorted(h.year.unique()):
        train, test = h[h.year < y], h[h.year == y]
        if y < first_test or len(train) < 100:
            continue
        model = fit_logit(train[FEATURES].values.astype(float), train.removed.values)
        parts.append(test.assign(p=predict(model, test[FEATURES].values.astype(float))))
    if not parts:
        return []
    t = pd.concat(parts)
    out = []
    for lo, hi in BINS:
        g = t[(t.p >= lo) & (t.p < hi)]
        if len(g) == 0:
            continue
        out.append({"bin": f"{int(lo * 100)}–{min(int(hi * 100), 100)}%", "n": len(g),
                    "removed": float(g.removed.mean() * 100), "delisted": float(g.delisted.mean() * 100),
                    "ret_median": float(g.ret.median()), "ret_mean": float(g.ret.mean()),
                    "loss_half": float((g.ret < -50).mean() * 100)})
    return out


# ---------------- 当前看板 ----------------
def event_tags(title: str) -> list[str]:
    if re.search(r"专项(说明|审核|报告)|汇总表|往来|制度|管理办法", title):  # 年报例行附件，不是风险事件
        return []
    if re.search(r"债券|可转债|转债", title):
        return []
    return [k for k, pat in EVENTS.items() if re.search(pat, title)]


def removal_announced(notices: list[dict]) -> str | None:
    """公告已撤销全部风险警示（停复牌公告）的日期；"申请撤销"、"部分撤销后继续实施"不算。"""
    for n in notices:
        t = n["title"]
        if re.search(r"撤销.{0,16}风险警示(情形)?暨.{0,4}停", t) and not re.search(r"申请|部分|继续|叠加|进展", t):
            return n["date"]
    return None


def _nonstandard(op) -> bool:
    return isinstance(op, str) and "无保留" not in op  # 保留 / 无法表示 / 否定


def forecast_check(code: str, items: dict, revenue_est) -> tuple[bool | None, str]:
    """年报业绩预告 {项目: (下限, 上限)} -> (是否达标, 说明)。区间跨过门槛时返回 None。"""
    th = threshold(code)
    profits = [v for k, v in items.items() if k in ("归属于上市公司股东的净利润", "扣除非经常性损益后的净利润", "利润总额")]
    rev = next((v for k, v in items.items() if k.startswith(("扣除与", "扣除后"))), None) or items.get("营业收入")
    equity = items.get("期末净资产")
    parts = [f"{k.replace('归属于上市公司股东的', '归母').replace('扣除非经常性损益后的', '扣非')[:8]} "
             f"{lo / 1e8:.2f}~{hi / 1e8:.2f} 亿" for k, (lo, hi) in items.items()]
    if rev is None and pd.notna(revenue_est):
        rev = (revenue_est, revenue_est)
        parts.append(f"营收未预告，按累计外推 {revenue_est / 1e8:.2f} 亿")
    detail = "，".join(parts)
    if equity and equity[1] < 0:
        return False, detail
    if not profits:
        return None, detail
    worst_low, worst_high = min(v[0] for v in profits), min(v[1] for v in profits)
    if worst_low >= 0 or (rev and rev[0] >= th):
        ok = True
    elif worst_high < 0 and rev and rev[1] < th:
        ok = False
    else:
        ok = None
    if ok and equity and equity[0] < 0:
        ok = None
    return ok, detail


def checklist(r: dict, fin: dict, forecast: dict | None = None) -> list[dict]:
    """fin: {report_date: st_fin 行}。ok=True 通过 / False 不通过 / None 无数据。"""
    th = threshold(r["code"])
    yi = lambda v: "—" if v is None or pd.isna(v) else f"{v / 1e8:.2f} 亿"  # noqa: E731
    ann = fin.get(dt.date(r["annual_year"], 12, 31)) if r["annual_year"] else None
    ann = ann or {}

    def revenue_profit(rev, profits):
        ps = [p for p in profits if p is not None and pd.notna(p)]
        if not ps or rev is None or pd.isna(rev):
            return None
        return bool(min(ps) >= 0 or rev >= th)

    items = [
        {"label": f"{r['annual_year']} 年报：盈利或营收达 {th / 1e8:.0f} 亿",
         "ok": revenue_profit(r["annual_revenue"], [r["annual_np"], r["annual_total_profit"], ann.get("deduct_profit")]),
         "detail": f"营收 {yi(r['annual_revenue'])}，归母 {yi(r['annual_np'])}，扣非 {yi(ann.get('deduct_profit'))}"},
    ]
    cur = fin.get(r["period"]) or {}
    items.append({"label": f"本年预估（{r['period']} 累计外推）",
                  "ok": revenue_profit(r["revenue_est"], [r["ytd_np"], cur.get("deduct_profit")]),
                  "detail": f"全年营收约 {yi(r['revenue_est'])}，累计归母 {yi(r['ytd_np'])}，扣非 {yi(cur.get('deduct_profit'))}"})
    if forecast:  # 年报业绩预告比累计外推准，有就替换
        ok, detail = forecast_check(r["code"], forecast["items"], r["revenue_est"])
        items[-1] = {"label": f"{forecast['year']} 年报业绩预告（{forecast['date']} 公告）", "ok": ok,
                     "detail": detail + ("；区间跨过门槛，需看年报" if ok is None else "")}
    equity = cur.get("parent_equity")
    equity = equity if equity is not None and pd.notna(equity) else None
    items.append({"label": "最新净资产为正", "ok": bool(r["bps"] > 0) if pd.notna(r["bps"]) else None,
                  "detail": f"归母净资产 {yi(equity)}，每股 {r['bps']:.2f}" if pd.notna(r["bps"]) else "无数据"})
    op = ann.get("opinion")
    items.append({"label": "上年审计意见为无保留", "ok": (not _nonstandard(op)) if isinstance(op, str) else None,
                  "detail": op if isinstance(op, str) else "未同步"})
    items.append({"label": "股价远离面值退市线（≥1.5 元）", "ok": bool(r["close"] >= 1.5), "detail": f"{r['close']:.2f} 元"})
    bad = [t for t in ("立案处罚", "终止上市风险", "资金占用担保") if t in r["tags"]]
    items.append({"label": "近一年无立案、终止上市、占用类公告", "ok": (not bad) if r["has_notice"] else None,
                  "detail": "、".join(bad) if bad else ("无" if r["has_notice"] else "未同步")})
    return items


def warning_level(r: dict, opinion) -> tuple[int, list[str]]:
    """4 退市高危 / 3 *ST / 2 ST 且有实质问题 / 1 其他 ST。返回 (等级, 依据)。"""
    star = r["name"].startswith("*")
    high = []
    if r["close"] < 1.5:
        high.append("股价接近 1 元")
    if pd.notna(r["float_mv"]) and r["float_mv"] < 6:
        high.append("流通市值低于 6 亿")
    if pd.notna(r["bps"]) and r["bps"] < 0:
        high.append("净资产为负")
    if isinstance(opinion, str) and ("无法表示" in opinion or "否定" in opinion):
        high.append(f"审计{opinion}")
    issues = []
    if pd.notna(r["annual_np"]) and r["annual_np"] < 0:
        issues.append("上年亏损")
    if _nonstandard(opinion):
        issues.append("审计非标")
    elif isinstance(opinion, str) and opinion != "标准无保留意见":
        issues.append(f"审计{opinion}")
    if "立案处罚" in r["tags"]:
        issues.append("立案/处罚")
    if "资金占用担保" in r["tags"]:
        issues.append("资金占用/担保")
    if high:
        return 4, high + issues
    if star:
        return 3, issues or ["退市风险警示"]
    if issues:
        return 2, issues
    return 1, ["其他风险警示"]


_cache: dict = {}


def board() -> dict:
    # 只看用到的表：保存回测、刷新资产负债表等无关写入不触发重算
    base = data_version("factor_daily", "financial_report", "st_hist_fin", "stock_basic")
    stamp = base + data_version("st_fin", "st_notice", "st_forecast", "st_pledge", "st_text")
    if _cache.get("stamp") == stamp:
        return _cache["data"]
    latest = pd.to_datetime(query_df("SELECT max(date) d FROM factor_daily").d.iloc[0]).date()
    cur = features([latest])
    if cur.empty:
        raise ValueError("最新交易日没有 ST 股票数据")
    if _cache.get("hist_key") != base:
        h = history()
        _cache.update(hist_key=base, model=fit_logit(h[FEATURES].values.astype(float), h.removed.values),
                      calib=calibration(h), n_hist=len(h), base_rate=float(h.removed.mean() * 100))
    cur["prob"] = predict(_cache["model"], cur[FEATURES].values.astype(float)) * 100

    fin = query_df("SELECT * FROM st_fin")
    fin["report_date"] = pd.to_datetime(fin.report_date).dt.date
    fins: dict = {}
    for x in fin.to_dict("records"):
        fins.setdefault(x["code"], {})[x["report_date"]] = x
    notes = query_df("SELECT * FROM st_notice ORDER BY notice_date DESC")
    notes["notice_date"] = notes.notice_date.astype(str).str[:10]
    notices = {k: g for k, g in notes.groupby("code")}

    fc = query_df("SELECT * FROM st_forecast WHERE month(report_date) = 12")
    forecasts: dict = {}
    for x in fc.sort_values("report_date").itertuples():
        year = pd.Timestamp(x.report_date).year
        f = forecasts.get(x.code)
        if f is None or f["year"] != year:
            f = forecasts[x.code] = {"year": year, "date": "", "items": {}}
        if pd.notna(x.lower) or pd.notna(x.upper):
            lo, hi = (x.lower if pd.notna(x.lower) else x.upper), (x.upper if pd.notna(x.upper) else x.lower)
            f["items"][x.item] = (float(min(lo, hi)), float(max(lo, hi)))
            f["date"] = max(f["date"], str(x.notice_date)[:10])
    pledge = query_df("SELECT code, ratio FROM st_pledge")
    pledge = dict(zip(pledge.code, pledge.ratio))
    tx = query_df("SELECT * FROM st_text")
    tx["notice_date"] = tx.notice_date.astype(str).str[:10]
    texts: dict = {}
    for x in tx.to_dict("records"):
        texts.setdefault(x["code"], {})[x["kind"]] = {k: x[k] for k in ("art_code", "notice_date", "title", "excerpt")}

    rows = []
    for r in cur.to_dict("records"):
        g = notices.get(r["code"])
        tagged = [] if g is None else [
            {"date": d, "title": t, "art_code": a, "tags": event_tags(t)}
            for d, t, a in zip(g.notice_date, g.title, g.art_code) if event_tags(t)]
        r["tags"] = sorted({t for n in tagged for t in n["tags"]}, key=list(EVENTS).index)
        r["notices"] = tagged[:25]
        r["has_notice"] = g is not None
        gone = removal_announced(tagged)
        # 只认行情日期前一周之后的：更早撤销而现在仍是 ST 的，说明之后又被实施
        r["removal_date"] = gone if gone and gone >= str(latest - dt.timedelta(days=7)) else None
        mine = fins.get(r["code"], {})
        opinion = (mine.get(dt.date(r["annual_year"] or 1900, 12, 31)) or {}).get("opinion")
        r["level"], r["reasons"] = warning_level(r, opinion)
        # 只用尚未出年报的那一年的预告
        ahead = forecasts.get(r["code"])
        if ahead and (not ahead["items"] or ahead["year"] <= (r["annual_year"] or 0)):
            ahead = None
        r["has_forecast"] = ahead is not None
        r["checks"] = checklist(r, mine, ahead)
        r["pledge"] = pledge.get(r["code"])
        r["texts"] = texts.get(r["code"], {})
        r["st_types"] = st_text.categories((r["texts"].get("reason") or {}).get("excerpt"))
        r["restructure"] = None if g is None else st_text.restructure_stage(list(zip(g.notice_date, g.title)))
        r["sector"] = sector_of(r["industry"])
        rows.append(r)
    rows.sort(key=lambda r: -r["prob"])
    drop = set(FEATURES) - {"bps", "st_years"} | {"close_hfq", "date"}
    for r in rows:
        for k in drop:
            r.pop(k, None)
        for k, v in r.items():
            if isinstance(v, (float, np.floating)):
                r[k] = float(v) if np.isfinite(v) else None
            elif isinstance(v, dt.date):
                r[k] = str(v)
    synced = query_df("SELECT updated_at FROM etl_log WHERE task = 'st_info'")
    data = {"date": str(latest), "rows": rows, "calibration": _cache["calib"], "n_history": _cache["n_hist"],
            "base_rate": _cache["base_rate"], "synced_at": str(synced.updated_at.iloc[0])[:16] if len(synced) else None}
    _cache.update(stamp=stamp, data=data)
    return data
