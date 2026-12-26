"""AH 溢价看板。溢价率 = A 股价 ÷（H 股价 × 港元汇率）− 1，为正表示 A 股更贵。数据来自 A 股库的 factor_daily.ah_premium。

A+H 名单是当前名单，不含已退市的公司；市场整体用各公司溢价率的中位数，不受个别极端值影响。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

from backend.db.conn import query_df


def _num(v, nd=2):
    return None if v is None or not np.isfinite(v) else round(float(v), nd)


def board(years: int = 3) -> dict:
    d = query_df("""SELECT f.code, f.date, f.ah_premium FROM factor_daily f
                    WHERE f.code IN (SELECT code FROM ah_pair) AND f.ah_premium IS NOT NULL ORDER BY f.date""")
    if d.empty:
        return {"date": None, "years": years, "rows": [], "timeline": {"dates": [], "median": [], "n": []}}
    d["date"] = pd.to_datetime(d.date)
    last = d.date.max()
    info = query_df("""SELECT p.code, p.h_code, f.name, f.industry, f.date, f.close, f.pct_chg, f.pe_ttm, f.pb, f.dividend_yield, f.float_mv,
                              h.other_close, r.hkdcny
                       FROM ah_pair p JOIN factor_daily f ON f.code = p.code AND f.date = ?
                       ASOF LEFT JOIN ah_price h ON h.code = f.code AND f.date >= h.date
                       ASOF LEFT JOIN hkd_rate r ON f.date >= r.date""", [last.date()]).set_index("code")
    w = d[d.date > last - pd.DateOffset(years=years)]
    rows = []
    for code, g in w.groupby("code"):
        if code not in info.index or g.date.iloc[-1] != last:
            continue
        i, x = info.loc[code], g.ah_premium
        now = x.iloc[-1]
        rows.append({"code": code, "h_code": i.h_code, "name": i["name"], "industry": i.industry, "a_close": _num(i.close),
                     "h_close": _num(i.other_close, 3), "h_cny": _num(i.other_close * i.hkdcny, 3), "pct_chg": _num(i.pct_chg),
                     "premium": _num(now), "pctile": _num((x < now).mean() * 100, 0) if len(x) >= 240 else None, "mean": _num(x.mean()),
                     "chg_20d": _num(now - x.iloc[-21]) if len(x) > 21 else None, "pe_ttm": _num(i.pe_ttm), "pb": _num(i.pb),
                     "dividend_yield": _num(i.dividend_yield), "float_mv": _num(i.float_mv, 0)})
    t = d.groupby("date").ah_premium.agg(["median", "size"])
    t = t[t["size"] >= 30]
    return {"date": str(last.date()), "years": years, "rows": rows,
            "timeline": {"dates": [str(x.date()) for x in t.index], "median": t["median"].round(2).tolist(), "n": t["size"].tolist()}}


def history(code: str) -> dict:
    """code 可以是 A 股或 H 股代码。"""
    d = query_df("""SELECT f.date, f.ah_premium FROM factor_daily f JOIN ah_pair p USING (code)
                    WHERE (p.code = ? OR p.h_code = ?) AND f.ah_premium IS NOT NULL ORDER BY f.date""", [code, code])
    return {"dates": pd.to_datetime(d.date).dt.strftime("%Y-%m-%d").tolist(), "values": d.ah_premium.round(2).tolist()}
