"""由美股原始数据生成与 A 股同结构的表：financial_report / fin_extra / balance_sheet / dividend。

财季归到最近的自然季末，流量科目按自然年累计，使"累计值相减得单季"的既有算法原样适用。
金额按汇率折成美元，同比、毛利率、ROE 等比率用报告币种计算；EPS、每股分红为当前股本（ADS）口径。
"""
from __future__ import annotations

import datetime as dt
import json

import numpy as np
import pandas as pd

from backend.db.conn import connect, query_df, upsert_df

# 财报 EPS 按每普通股披露、股价按每 ADS 报价的公司：{代码: 每 ADS 对应的普通股数}
ADS_RATIO = {"PDD": 4.0, "JD": 2.0, "NTES": 5.0, "BIDU": 8.0, "TCOM": 1.0,
             "BRK.B": 1 / 1500}   # 财报 EPS 按 A 类股披露，1 股 A 类 = 1500 股 B 类
# 普通股拆细前的旧口径（隐含股数不足 2 亿）下的比例
ADS_RATIO_OLD = {"BIDU": 0.1, "TCOM": 0.125}
CURRENCIES = {"人民币": ("美元", None), "欧元": ("美元", "欧元"), "俄罗斯卢布": ("美元", "卢布")}

# 资产负债表：美股科目 -> 资产负债结构页使用的字段名（与东方财富 A 股字段一致）
BALANCE_KEYS = {
    "现金及现金等价物": "MONETARYFUNDS", "应收账款": "ACCOUNTS_RECE", "存货": "INVENTORY",
    "物业、厂房及设备": "FIXED_ASSET", "无形资产": "INTANGIBLE_ASSET", "商誉": "GOODWILL",
    "总资产": "TOTAL_ASSETS", "流动资产合计": "TOTAL_CURRENT_ASSETS", "非流动资产合计": "TOTAL_NONCURRENT_ASSETS",
    "短期债务": "SHORT_LOAN", "长期负债(本期部分)": "NONCURRENT_LIAB_1YEAR", "应付账款": "ACCOUNTS_PAYABLE",
    "应付票据(流动)": "NOTE_PAYABLE", "递延收入(流动)": "CONTRACT_LIAB", "长期负债": "LONG_LOAN",
    "总负债": "TOTAL_LIABILITIES", "流动负债合计": "TOTAL_CURRENT_LIAB", "非流动负债合计": "TOTAL_NONCURRENT_LIAB",
    "股东权益合计": "TOTAL_EQUITY", "归属于母公司股东权益": "TOTAL_PARENT_EQUITY",
}


def quarter_end(d: dt.date) -> dt.date:
    """离 d 最近的自然季末。"""
    ends = [dt.date(y, m, day) for y in (d.year - 1, d.year) for m, day in ((3, 31), (6, 30), (9, 30), (12, 31))]
    return min(ends, key=lambda e: abs((e - d).days))


def year_to_date(df: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    """单季值 -> 自然年累计值；当年此前有缺季时为空。df 每个 (code, report_date) 一行，report_date 为季末。"""
    df = df.sort_values(["code", "report_date"]).reset_index(drop=True)
    d = pd.to_datetime(df.report_date)
    g = [df.code, d.dt.year]
    complete = df.groupby(g).cumcount() + 1 == d.dt.quarter
    out = df.copy()
    for c in cols:
        v = pd.to_numeric(df[c], errors="coerce")
        cum = v.fillna(0).groupby(g).cumsum()
        whole = v.notna().astype(int).groupby(g).cumsum() == d.dt.quarter
        out[c] = cum.where(complete & whole)
    return out


def usd_rates(parity: pd.DataFrame) -> pd.DataFrame:
    """外管局中间价表 -> (currency, date, usd)。美元、欧元列为 100 外币合人民币，卢布列为 100 人民币合卢布。"""
    cny_per_usd = pd.to_numeric(parity["美元"], errors="coerce") / 100
    cny = {"人民币": 1.0, "欧元": pd.to_numeric(parity.get("欧元"), errors="coerce") / 100,
           "俄罗斯卢布": 100 / pd.to_numeric(parity.get("卢布"), errors="coerce")}
    out = [pd.DataFrame({"currency": k, "date": pd.to_datetime(parity["日期"]).dt.date, "usd": v / cny_per_usd})
           for k, v in cny.items()]
    return pd.concat(out).replace([np.inf, -np.inf], np.nan).dropna(subset=["usd"])


def sync_fx():
    import akshare as ak
    upsert_df("fx_rate", usd_rates(ak.fx_central_parity_safe()), ["currency", "date"])


def period_rates(periods: pd.DataFrame, fx: pd.DataFrame) -> pd.DataFrame:
    """periods(code, report_date, currency) 加上 avg_rate（报告日前 91 天均值）和 end_rate（报告日前最后一个值）。
    美元为 1；没有汇率的币种为空。"""
    series = {c: g.set_index(pd.to_datetime(g.date)).usd.sort_index() for c, g in fx.groupby("currency")}
    avg, end = [], []
    for currency, d in zip(periods.currency, pd.to_datetime(periods.report_date)):
        if currency == "美元" or pd.isna(currency):
            a = e = 1.0
        else:
            s = series.get(currency)
            w = None if s is None else s[d - pd.Timedelta(days=90):d]
            a, e = (w.mean(), w.iloc[-1]) if w is not None and len(w) else (np.nan, np.nan)
        avg.append(a)
        end.append(e)
    return periods.assign(avg_rate=avg, end_rate=end)


def eps_current(fin: pd.DataFrame) -> pd.Series:
    """换算到当前股本口径的 EPS。ADS 公司按 ADS 比例，其余按公告日的拆股因子。"""
    out = fin.eps * fin.split_f
    implied = fin.net_profit / fin.eps.where(fin.eps != 0)
    for code, k in ADS_RATIO.items():
        m = fin.code == code
        ratio = pd.Series(k, index=fin.index)
        if code in ADS_RATIO_OLD:
            ratio[implied.abs() < 2e8] = ADS_RATIO_OLD[code]
        out = out.where(~m, fin.eps * ratio)
    return out


def _wide(stmt: pd.DataFrame, kind: str) -> pd.DataFrame:
    s = stmt[stmt.kind == kind]
    return s.pivot_table(index=["code", "report_date"], columns="item", values="amount", aggfunc="last").reset_index()


def _col(df: pd.DataFrame, *names) -> pd.Series:
    """按优先顺序取科目，缺失时为空。"""
    out = pd.Series(np.nan, index=df.index)
    for n in names:
        if n in df.columns:
            out = out.fillna(df[n])
    return out


def _snap(df: pd.DataFrame) -> pd.DataFrame:
    df = df.sort_values(["code", "report_date"])
    df["report_date"] = [quarter_end(pd.Timestamp(d).date()) for d in df.report_date]
    return df.drop_duplicates(["code", "report_date"], keep="last")


def build_tables():
    """须在 use_market("us") 内调用。"""
    stmt = query_df("SELECT * FROM us_stmt")
    fin = query_df("""SELECT f.*, coalesce(a.split_f, 1.0) AS split_f
                      FROM us_fin f ASOF LEFT JOIN us_adj a ON f.code = a.code AND f.notice_date >= a.date""")
    fin["eps_cur"] = eps_current(fin)
    fx = query_df("SELECT * FROM fx_rate")
    conv = period_rates(fin[["code", "report_date", "currency", "eps_cur"]], fx).drop(columns="currency")
    meta = query_df("SELECT code, name, industry FROM stock_basic")
    fin = _snap(fin)
    inc, cf, bs = (_snap(_wide(stmt, k)) for k in ("income", "cashflow", "balance"))
    # 每个 (公司, 季末) 的汇率：币种取当期指标表，缺失的期沿用相邻期
    keys = pd.concat([x[["code", "report_date"]] for x in (fin, inc, cf, bs)]).drop_duplicates()
    keys = keys.merge(fin[["code", "report_date", "currency"]], how="left").sort_values(["code", "report_date"])
    keys["currency"] = keys.groupby("code").currency.transform(lambda s: s.ffill().bfill())
    rates = period_rates(keys, fx).set_index(["code", "report_date"])[["avg_rate", "end_rate"]]

    def rate(df: pd.DataFrame, col: str) -> np.ndarray:
        return rates.reindex(pd.MultiIndex.from_frame(df[["code", "report_date"]]))[col].to_numpy()

    r = fin.merge(inc, on=["code", "report_date"], how="left").merge(meta, on="code", how="left")
    fr = pd.DataFrame({
        "code": r.code, "report_date": r.report_date, "name": r["name"], "announce_date": r.notice_date,
        "effective_date": r.effective_date, "revenue": r.revenue, "net_profit": r.net_profit,
        "op_profit": _col(r, "营业利润"), "total_profit": _col(r, "持续经营税前利润"),
        "op_cost": _col(r, "主营成本", "营业成本"), "sell_exp": _col(r, "营销费用"),
        "admin_exp": _col(r, "其他营业费用"), "rd_exp": _col(r, "研发费用"), "eps": r.eps_cur,
        "gross_margin": r.gross_margin, "industry_em": r.industry, "equity": r.equity,
    })
    fr["total_expense"] = fr.revenue - fr.op_profit
    flow_cols = ["revenue", "net_profit", "op_profit", "total_profit", "op_cost", "sell_exp",
                 "admin_exp", "rd_exp", "eps", "total_expense"]
    avg = rate(fr, "avg_rate")
    usd = fr[["code", "report_date"]].assign(**{c: pd.to_numeric(fr[c], errors="coerce") * avg for c in flow_cols})
    usd = year_to_date(usd, flow_cols)
    fr = year_to_date(fr, flow_cols)
    d = pd.to_datetime(fr.report_date)
    fr["_y"], fr["_q"] = d.dt.year, d.dt.quarter
    prev = fr[["code", "_y", "_q", "revenue", "net_profit"]].assign(_y=lambda x: x._y + 1)
    fr = fr.merge(prev, on=["code", "_y", "_q"], how="left", suffixes=("", "_ly"))
    for c in ("revenue", "net_profit"):
        base = fr[f"{c}_ly"].abs()
        fr[f"{c}_yoy"] = (fr[c] - fr[f"{c}_ly"]) / base.where(base > 0) * 100
    fr["roe"] = fr.net_profit / fr.equity.where(fr.equity > 0) * 100
    fr["roe_ann"] = fr.roe * 4 / fr._q
    fr = fr.drop(columns=["_y", "_q", "revenue_ly", "net_profit_ly", "equity"] + flow_cols)
    fr = fr.merge(usd, on=["code", "report_date"])

    flows = _snap(cf)
    flows = pd.DataFrame({"code": flows.code, "report_date": flows.report_date,
                          "op_cash_net": _col(flows, "经营活动产生的现金流量净额") * rate(flows, "avg_rate")})
    flows = year_to_date(flows, ["op_cash_net"])
    x = bs.merge(flows, on=["code", "report_date"], how="left").merge(
        fin[["code", "report_date", "notice_date", "effective_date"]], on=["code", "report_date"])
    trade = _col(x, "短期投资").fillna(0) + _col(x, "有价证券投资(流动)").fillna(0)
    extra = pd.DataFrame({
        "code": x.code, "report_date": x.report_date, "notice_date": x.notice_date,
        "effective_date": x.effective_date, "inventory": _col(x, "存货"), "receivable": _col(x, "应收账款"),
        "other_cur_liab": _col(x, "其他流动负债"), "op_cash_net": x.op_cash_net,
        "cash": _col(x, "现金及现金等价物", "现金及存放同业款项"), "trade_fin": trade, "short_loan": _col(x, "短期债务"),
        "due_1y": _col(x, "长期负债(本期部分)"), "note_payable": _col(x, "应付票据(流动)"),
        "total_cur_liab": _col(x, "流动负债合计"),
    })

    money = ["inventory", "receivable", "other_cur_liab", "cash", "trade_fin", "short_loan", "due_1y",
             "note_payable", "total_cur_liab"]
    extra[money] = extra[money].mul(rate(extra, "end_rate"), axis=0)

    now = dt.datetime.now()
    sheets = []
    for row, k in zip(bs.to_dict("records"), rate(bs, "end_rate")):
        if pd.isna(k):
            continue
        data = {key: float(row[item]) * k for item, key in BALANCE_KEYS.items() if pd.notna(row.get(item))}
        invest = [row.get(k) for k in ("短期投资", "有价证券投资(流动)")]
        long_inv = [row.get(k) for k in ("长期投资", "有价证券投资(非流动)")]
        data["TRADE_FINASSET"] = float(np.nansum(np.array(invest, dtype=float)) * k)
        data["LONG_EQUITY_INVEST"] = float(np.nansum(np.array(long_inv, dtype=float)) * k)
        sheets.append({"code": row["code"], "report_date": row["report_date"], "data": json.dumps(data),
                       "fetched_at": now})

    with connect(read_only=False) as con:
        con.execute("DELETE FROM us_conv")
    upsert_df("us_conv", conv, ["code", "report_date"])
    with connect(read_only=False) as con:
        for table, df in (("financial_report", fr), ("fin_extra", extra), ("balance_sheet", pd.DataFrame(sheets))):
            con.execute(f"DELETE FROM {table}")
            con.register("_in", df)
            cols = ", ".join(df.columns)
            con.execute(f"INSERT INTO {table} ({cols}) SELECT {cols} FROM _in")
            con.unregister("_in")
        # 现金分红：相邻交易日的累计分红调整之差即该除息日每股分红
        con.execute("DELETE FROM dividend")
        con.execute("""
            INSERT INTO dividend (code, report_date, name, dps, ex_date, progress)
            SELECT x.code, x.date, s.name, x.dps, x.date, '已实施'
            FROM (SELECT b.code, b.date,
                         round(coalesce(a.div_adj, 0) - lag(coalesce(a.div_adj, 0))
                               OVER (PARTITION BY b.code ORDER BY b.date), 4) AS dps
                  FROM daily_bar b ASOF LEFT JOIN us_adj a ON b.code = a.code AND b.date >= a.date) x
            JOIN stock_basic s USING (code) WHERE x.dps > 0""")
