"""财务指标分层：按指标从大到小分 10 组，看各组的年化收益（对应参考图的柱状图）。

交易口径（同参考图）：月末最后一个交易日收盘后，用已公告（effective_date <= 信号日）的最新财报排序分组，
下月第一个交易日开盘等权买入，下月最后一个交易日收盘卖出；不计成本。第 0-10% 组指标最大，90-100% 组最小。
样本：全 A 股（含退市），剔除 ST、上市不满 365 天、买入日开盘缺失或一字涨停的股票。

指标定义（均取自参考图）：
  cash_out_profit_gap   现金支出利润差 = 经营现金支出单季同比 - 归母净利润单季同比
  profit_revenue_gap    利润收入增速差 = 营业利润单季同比 - 营业收入单季同比
  inventory_other_pay   存货与其他应付比 = 存货 ÷ 其他应付款
  ocf_net_margin        经营现金净余率 = (经营活动现金流量净额 - 应交税费 - 其他应付款 - 其他流动负债) ÷ 销售收现
  receivable_other_pay  应收账款其他应付比 = 应收账款 ÷ 其他应付款
单季值 = 本期累计 - 上期累计（一季度即累计值）；单季同比 = (本季 - 去年同季) / |去年同季|。
行业属性：sector 只在某一行业大类内选股排序；neutral=True 时在每个证监会细分行业内按指标排名百分位分组
（行业中性，少于 10 只的行业不参与；无行业信息的股票合并为"未分类"）。行业取库内当前分类，并非历史时点分类。
库内缺少某指标所需的字段时，该指标返回 available=False 和缺失字段清单，前端用空白占位。
"""
from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
import polars as pl

from backend import market
from backend.backtest import universe as U
from backend.db.conn import query_df

GROUPS = 10
MIN_INDUSTRY = 10   # 行业中性时，细分行业至少需要的股票数

# 行业大类 -> 证监会细分行业
SECTORS = {
    "资源能源": "煤炭开采和洗选业|石油和天然气开采业|黑色金属矿采选业|有色金属矿采选业|非金属矿采选业|开采专业及辅助性活动|石油、煤炭及其他燃料加工业",
    "原材料": "化学原料和化学制品制造业|化学纤维制造业|橡胶和塑料制品业|非金属矿物制品业|黑色金属冶炼和压延加工业|有色金属冶炼和压延加工业|造纸和纸制品业|木材加工和木、竹、藤、棕、草制品业|废弃资源综合利用业",
    "装备制造": "通用设备制造业|专用设备制造业|汽车制造业|铁路、船舶、航空航天和其他运输设备制造业|电气机械和器材制造业|仪器仪表制造业|金属制品业|金属制品、机械和设备修理业",
    "科技传媒": "计算机、通信和其他电子设备制造业|软件和信息技术服务业|互联网和相关服务|电信、广播电视和卫星传输服务|新闻和出版业|广播、电视、电影和录音制作业",
    "消费": "农业|林业|畜牧业|渔业|农、林、牧、渔专业及辅助性活动|农副食品加工业|食品制造业|酒、饮料和精制茶制造业|纺织业|纺织服装、服饰业|皮革、毛皮、羽毛及其制品和制鞋业|家具制造业|印刷和记录媒介复制业|文教、工美、体育和娱乐用品制造业|其他制造业|批发业|零售业|住宿业|餐饮业|教育|体育|文化艺术业|机动车、电子产品和日用产品修理业",
    "医药卫生": "医药制造业|卫生",
    "公用交运环保": "电力、热力生产和供应业|燃气生产和供应业|水的生产和供应业|水上运输业|道路运输业|航空运输业|铁路运输业|多式联运和运输代理业|装卸搬运和仓储业|邮政业|公共设施管理业|水利管理业|生态保护和环境治理业",
    "地产建筑": "房地产业|土木工程建筑业|建筑装饰、装修和其他建筑业|建筑安装业|房屋建筑业",
    "金融": "货币金融服务|资本市场服务|保险业|其他金融业",
    "商务科研服务": "商务服务业|专业技术服务业|研究和试验发展|科技推广和应用服务业|租赁业|综合",
}
# 美股（GICS 子行业，东方财富中文名）
US_SECTORS = {
    "资源能源": "石油天然气设备与服务|石油与天然气的勘探与生产|石油与天然气钻井|石油与天然气的储存和运输|石油与天然气的炼制和营销|综合性石油与天然气企业|黄金|多种金属与采矿|煤与消费用燃料",
    "原材料": "商品化工|特种化学制品|多种化学制品|化肥与农用药剂|工业气体|钢铁|建筑材料|纸质和塑料包装产品及材料|金属、玻璃及塑料器皿|纸制品",
    "装备制造": "航天航空与国防|汽车制造商|工业集团企业|电气部件与设备|建筑机械与重型运输设备|工业机械、物料与部件|建筑产品|汽车零件与设备|轮胎与橡胶|摩托车制造商|复合型工业",
    "科技传媒": "应用软件|半导体产品|互联网服务与基础设施|半导体材料与设备|电脑硬件、储存设备及电脑周边|互动媒体与服务|有线和卫星电视|通信设备|系统软件|广播|无线电信业务|电影与娱乐|技术产品经销商|信息科技咨询与其它服务|出版|互动家庭娱乐|电子设备和仪器|电子制造服务|电子元件|综合电信业务|消费电子产品|广告",
    "消费": "酒店、度假村与豪华游轮|多品类零售|软饮料与不含酒精饮料|消闲设施|消闲用品|日常消费品零售|包装食品与肉类|其他专卖店|服装、服饰与奢侈品|汽车零售|服装零售|餐馆|赌场与赌博|居家用品|酿酒商与葡萄酒商|鞋类|个人护理用品|烟草|家庭装潢零售|家庭装饰零售|电脑与电子产品零售|食品零售|农产品与服务|食品分销商|药品零售|家用电器|家用器具与特殊消费品|家庭装饰品|啤酒酿造商|经销商|特殊消费者服务",
    "医药卫生": "生物科技|医疗保健设备|医疗保健用品|制药|保健护理产品经销商|生命科学工具和服务|管理型保健护理|医疗保健技术|保健护理服务",
    "公用交运环保": "电力公用事业|客运航空公司|航空货运与物流|地面货运|铁路|复合型公用事业|独立电力生产商与能源贸易商|燃气公用事业|水公用事业|公路与铁路|环境与设施服务",
    "地产建筑": "建筑与工程|其他专门REIT|多户住宅REIT|零售REIT|写字楼REIT|多样化房地产投资信托|酒店及度假村REIT|工业REIT|住宅建筑|房地产服务|多元化房地产业务",
    "金融": "资产管理与托管银行|区域性银行|人寿与健康保险|财产与意外伤害保险|特殊金融服务|投资银行业与经纪业|保险经纪商|综合性银行|多元化保险|消费信贷|综合金融服务|再保险|综合性资本市场|多领域控股",
    "商务科研服务": "数据处理与外包服务|综合支持服务|贸易公司与经销商|调查和咨询服务|人力资源与就业服务|办公服务与用品",
}
# 港股（恒生行业分类，东方财富名称）；"消费"类里的汽车、旅游等按恒生口径归入消费
HK_SECTORS = {
    "资源能源": "煤炭|石油及天然气|黄金及贵金属|一般金属及矿石",
    "原材料": "原材料",
    "装备制造": "工业工程",
    "科技传媒": "资讯科技器材|软件服务|半导体|电讯|媒体及娱乐",
    "消费": "农业产品|食物饮品|纺织及服饰|旅游及消闲设施|消费者主要零售商|专业零售|家庭电器及用品|汽车",
    "医药卫生": "药品及生物科技|其他医疗保健",
    "公用交运环保": "公用事业|工用运输",
    "地产建筑": "地产|建筑",
    "金融": "银行|保险|其他金融",
    "商务科研服务": "支援服务|工用支援|综合企业",
}
SECTORS = {k: [x for t in (v, US_SECTORS[k], HK_SECTORS[k]) for x in t.split("|") if x] for k, v in SECTORS.items()}
_SECTOR_OF = {ind: k for k, v in SECTORS.items() for ind in v}

# 跨大类的行业子集：只用于指标分层的行业筛选，不参与 SECTORS（归因、诊断按 SECTORS 互斥分类做回归）
SUBSETS = {
    "快消": ["农副食品加工业", "食品制造业", "酒、饮料和精制茶制造业", "零售业",
             "软饮料与不含酒精饮料", "包装食品与肉类", "日常消费品零售"],
}


def sector_of(industry) -> str:
    """细分行业 -> 行业大类；不在归类表里的返回"未分类"。"""
    return _SECTOR_OF.get(industry, "未分类")

# key -> (名称, 公式, 所需字段 {字段: 说明}, 计算函数名或 None)
INDICATORS = {
    "cash_out_profit_gap": {
        "label": "现金支出利润差",
        "formula": "经营现金支出单季同比 − 归母净利润单季同比",
        "needs": {"op_cash_out": "经营活动现金流出小计（现金流量表）", "net_profit": "归母净利润"},
    },
    "profit_revenue_gap": {
        "label": "利润收入增速差",
        "formula": "营业利润单季同比 − 营业收入单季同比",
        "needs": {"op_profit": "营业利润", "revenue": "营业收入"},
    },
    "inventory_other_pay": {
        "label": "存货与其他应付比",
        "formula": "存货 ÷ 其他应付款",
        "needs": {"inventory": "存货（资产负债表）", "other_payable": "其他应付款（资产负债表）"},
    },
    "ocf_net_margin": {
        "label": "经营现金净余率",
        "formula": "(经营活动现金流量净额 − 应交税费 − 其他应付款 − 其他流动负债) ÷ 销售收现",
        "needs": {"op_cash_net": "经营活动现金流量净额", "tax_payable": "应交税费", "other_payable": "其他应付款",
                  "other_cur_liab": "其他流动负债", "sales_cash": "销售商品、提供劳务收到的现金"},
    },
    "sale_expense_ratio": {
        "label": "销售费用率",
        "formula": "销售费用 ÷ 营业收入（报告期累计）",
        "needs": {"sale_expense": "销售费用（利润表）", "revenue": "营业收入"},
    },
    "receivable_other_pay": {
        "label": "应收账款其他应付比",
        "formula": "应收账款 ÷ 其他应付款",
        "needs": {"receivable": "应收账款（资产负债表）", "other_payable": "其他应付款（资产负债表）"},
    },
}


def _available_fields() -> set[str]:
    """库里实际有数据（非空 >= 1000 行）的财务字段，来自 financial_report 与 fin_extra。"""
    out = set()
    for table in ("financial_report", "fin_extra"):
        cols = query_df("SELECT column_name FROM information_schema.columns WHERE table_name = ?", [table]).column_name
        if len(cols) == 0:
            continue
        sel = ", ".join(f"count({c}) AS {c}" for c in cols)
        cnt = query_df(f"SELECT {sel} FROM {table}").iloc[0]
        out |= {c for c in cols if cnt[c] >= 1000}
    return out


def _quarterly(df: pd.DataFrame, col: str) -> pd.DataFrame:
    """累计值 -> 单季值 -> 单季同比(%)。返回 (code, year, q, eff, yoy)。"""
    d = df[["code", "report_date", "effective_date", col]].dropna(subset=[col]).copy()
    d["year"], d["q"] = d.report_date.dt.year, d.report_date.dt.quarter
    prev = d[["code", "year", "q", col]].assign(q=lambda x: x.q + 1).rename(columns={col: "prev"})
    d = d.merge(prev, on=["code", "year", "q"], how="left")
    d["single"] = np.where(d.q == 1, d[col], d[col] - d.prev)   # 缺上季累计则为 NaN
    ly = d[["code", "year", "q", "single"]].assign(year=lambda x: x.year + 1).rename(columns={"single": "ly"})
    d = d.merge(ly, on=["code", "year", "q"], how="left")
    d["yoy"] = (d.single - d.ly) / d.ly.abs().where(d.ly.abs() > 1e-9) * 100
    return d[["code", "report_date", "effective_date", "yoy"]]


def _profit_revenue_gap() -> pd.DataFrame:
    fr = query_df("SELECT code, report_date, effective_date, op_profit, revenue FROM financial_report")
    for c in ("report_date", "effective_date"):
        fr[c] = pd.to_datetime(fr[c])
    a, b = _quarterly(fr, "op_profit"), _quarterly(fr, "revenue")
    m = a.merge(b[["code", "report_date", "yoy"]], on=["code", "report_date"], suffixes=("_op", "_rev"))
    m["value"] = (m.yoy_op - m.yoy_rev).clip(-1e4, 1e4)
    return m.dropna(subset=["value"])[["code", "report_date", "effective_date", "value"]]


def _extra() -> pd.DataFrame:
    d = query_df("SELECT * FROM fin_extra")
    for c in ("report_date", "effective_date"):
        d[c] = pd.to_datetime(d[c])
    return d


def _ratio(num: pd.Series, den: pd.Series) -> pd.Series:
    return (num / den.where(den > 0)).clip(-1e4, 1e4)


def _result(d: pd.DataFrame, value: pd.Series) -> pd.DataFrame:
    d = d.assign(value=value)
    return d.dropna(subset=["value"])[["code", "report_date", "effective_date", "value"]]


def _inventory_other_pay() -> pd.DataFrame:
    d = _extra()
    return _result(d, _ratio(d.inventory, d.other_payable))


def _receivable_other_pay() -> pd.DataFrame:
    d = _extra()
    return _result(d, _ratio(d.receivable, d.other_payable))


def _sale_expense_ratio() -> pd.DataFrame:
    d = _extra()[["code", "report_date", "effective_date", "sale_expense"]]
    fr = query_df("SELECT code, report_date, effective_date AS eff_fr, revenue FROM financial_report")
    fr["report_date"] = pd.to_datetime(fr.report_date)
    fr["eff_fr"] = pd.to_datetime(fr.eff_fr)
    m = d.merge(fr, on=["code", "report_date"])
    m["effective_date"] = m[["effective_date", "eff_fr"]].max(axis=1)
    # 销售费用为 0 通常是未披露而非真的没有，按缺失处理
    return _result(m, _ratio(m.sale_expense.where(m.sale_expense > 0), m.revenue) * 100)


def _ocf_net_margin() -> pd.DataFrame:
    d = _extra()
    num = d.op_cash_net - d.tax_payable.fillna(0) - d.other_payable.fillna(0) - d.other_cur_liab.fillna(0)
    return _result(d, _ratio(num, d.sales_cash))


def _cash_out_profit_gap() -> pd.DataFrame:
    a = _quarterly(_extra(), "op_cash_out")
    fr = query_df("SELECT code, report_date, effective_date, net_profit FROM financial_report")
    for c in ("report_date", "effective_date"):
        fr[c] = pd.to_datetime(fr[c])
    b = _quarterly(fr, "net_profit")
    m = a.merge(b, on=["code", "report_date"], suffixes=("_a", "_b"))
    m["effective_date"] = m[["effective_date_a", "effective_date_b"]].max(axis=1)
    m["value"] = (m.yoy_a - m.yoy_b).clip(-1e4, 1e4)
    return m.dropna(subset=["value"])[["code", "report_date", "effective_date", "value"]]


_COMPUTE = {"profit_revenue_gap": _profit_revenue_gap, "inventory_other_pay": _inventory_other_pay,
            "receivable_other_pay": _receivable_other_pay, "ocf_net_margin": _ocf_net_margin,
            "cash_out_profit_gap": _cash_out_profit_gap, "sale_expense_ratio": _sale_expense_ratio}


def _asof(values: pd.DataFrame, dates: list[dt.date], cidx: dict[str, int]) -> np.ndarray:
    """返回 [信号日, 股票下标] 的指标值矩阵，没有的为 NaN。
    每只股票取 effective_date <= 信号日 且报告期不早于 400 天前的最新一期。"""
    out = np.full((len(dates), len(cidx)), np.nan)
    v = pl.DataFrame({"j": values.code.map(cidx).to_numpy(dtype=float, na_value=np.nan),
                      "e": values.effective_date.to_numpy("datetime64[ms]"), "r": values.report_date.to_numpy("datetime64[ms]"),
                      "x": values.value.to_numpy(dtype=float)})
    v = v.lazy().filter(pl.col("j").is_not_nan()).with_columns(pl.col("j").cast(pl.Int32)).sort("j", "e", "r")
    day = [dt.datetime.combine(d, dt.time()) for d in dates]
    parts = pl.collect_all([
        v.filter((pl.col("e") <= d) & (pl.col("r") >= d - dt.timedelta(days=400)))
         .group_by("j", maintain_order=True).agg(pl.col("x").last()) for d in day])
    for k, p in enumerate(parts):
        out[k, p["j"].to_numpy()] = p["x"].to_numpy()
    return out


def _in_sector(df: pd.DataFrame, sector: str | None) -> pd.DataFrame:
    if not sector:
        return df
    if sector in SUBSETS:
        return df[df.industry.isin(SUBSETS[sector])]
    if sector not in SECTORS:
        raise ValueError(f"未知行业大类: {sector}")
    return df[df.industry.isin(SECTORS[sector])]


def _min_stocks(sector: str | None) -> int:
    if market.current() != "cn":
        return GROUPS * (2 if sector else 5)
    return GROUPS * (5 if sector else 20)


def _eligible(industry: pd.Series, ok: np.ndarray, neutral: bool) -> np.ndarray:
    """行业中性时再剔除可交易股票数不足 MIN_INDUSTRY 的细分行业。"""
    if not neutral:
        return ok
    ind = industry.fillna("未分类").values
    size = pd.Series(ind[ok]).value_counts()
    least = 3 if market.current() != "cn" else MIN_INDUSTRY
    return ok & (pd.Series(ind).map(size).fillna(0).values >= least)


def _group_of(x: np.ndarray, industry: np.ndarray, neutral: bool) -> np.ndarray:
    """按指标从大到小分组，0 = 指标最大。neutral 时在细分行业内按排名百分位分组。"""
    x = pd.Series(x)
    if neutral:
        g = x.groupby(pd.Series(industry).fillna("未分类"))
        pct = (g.rank(ascending=False, method="first") - 0.5) / g.transform("size")
    else:
        pct = (x.rank(ascending=False, method="first") - 1) / len(x)
    return np.minimum((pct * GROUPS).astype(int), GROUPS - 1).values


def _empty(key: str, missing: list[str]) -> dict:
    meta = INDICATORS[key]
    return {"key": key, "label": meta["label"], "formula": meta["formula"], "available": False,
            "missing": [f"{k}：{meta['needs'][k]}" for k in missing], "groups": None}


def decile_returns(start: dt.date = dt.date(2015, 1, 1), end: dt.date | None = None,
                   sector: str | None = None, neutral: bool = False) -> list[dict]:
    """返回 INDICATORS 中每个指标的分层结果（缺数据的指标 available=False）。"""
    have = _available_fields()
    results, runnable = [], []
    for key, meta in INDICATORS.items():
        missing = [f for f in meta["needs"] if f not in have]
        if missing or key not in _COMPUTE:
            results.append(_empty(key, missing or list(meta["needs"])))
        else:
            runnable.append(key)
    if not runnable:
        return results

    end = end or dt.date.today()
    P = U.price_panel()
    cal_all, codes, cidx = P["cal"], P["codes"], P["cidx"]
    i0 = next((i for i, d in enumerate(cal_all) if d >= start), len(cal_all))
    i1 = max((i for i, d in enumerate(cal_all) if d <= end), default=-1) + 1
    cal = cal_all[i0:i1]
    if len(cal) < 60:
        raise ValueError("分析区间交易日不足")
    open_, close_ = P["open"][i0:i1].astype(float), P["close"][i0:i1].astype(float)
    limup = P["limup"][i0:i1]
    didx = {d: i for i, d in enumerate(cal)}

    sig = U.signal_dates(cal, "M")[:-1]
    month_end_idx = [didx[d] for d in U.signal_dates(cal, "M")]
    snaps = U.load_snapshots(sig, U.snapshot_columns([]))

    # 每个信号日的可选股票只与日期、行业有关，六个指标共用
    pools = {}
    for k, d in enumerate(sig):
        buy, sell = didx[d] + 1, month_end_idx[k + 1]
        if d not in snaps or buy >= len(cal) or sell < buy:
            continue
        df = _in_sector(U.filter_cross_section(snaps[d], d, "all", True, 365), sector)
        df = df[df.code.isin(cidx)]
        j = df.code.map(cidx).to_numpy(dtype=int)
        o, c = open_[buy, j], close_[sell, j]
        pools[k] = (j, df.industry, o, c, np.isfinite(o) & np.isfinite(c) & (o > 0) & ~limup[buy, j])

    least = _min_stocks(sector)
    for key in runnable:
        vals = _asof(_COMPUTE[key](), sig, cidx)
        rets = [[] for _ in range(GROUPS)]
        counts = []
        for k, (j, industry, o, c, ok) in pools.items():
            x = vals[k, j]
            has = np.isfinite(x)
            if has.sum() < least:
                continue
            x, industry, o, c = x[has], industry[has], o[has], c[has]
            ok = _eligible(industry, ok[has], neutral)
            if ok.sum() < least:
                continue
            r = c[ok] / o[ok] - 1
            q = _group_of(x[ok], industry.values[ok], neutral)
            means = [r[q == g].mean() if (q == g).any() else np.nan for g in range(GROUPS)]
            if not np.isfinite(means).all():
                continue
            for g in range(GROUPS):
                rets[g].append(float(means[g]))
            counts.append(int(ok.sum()))
        n = len(rets[0])
        if n < 12:
            results.append(_empty(key, []) | {"missing": ["有效调仓月份不足"]})
            continue
        ann = [float(np.prod(1 + np.array(x)) ** (12 / n) - 1) * 100 for x in rets]
        meta = INDICATORS[key]
        results.append({
            "key": key, "label": meta["label"], "formula": meta["formula"], "available": True, "missing": [],
            "groups": [{"label": f"{g * 10}%-{(g + 1) * 10}%", "ann_return": round(ann[g], 2)} for g in range(GROUPS)],
            "n_periods": n, "avg_stocks": int(np.mean(counts)),
            "start": str(sig[0]), "end": str(cal[month_end_idx[-1]] if month_end_idx else cal[-1]),
        })
    order = list(INDICATORS)
    return sorted(results, key=lambda r: order.index(r["key"]))


# ---------------- 单期截面：选择任意日期 -> 最近的报告期 ----------------
def _quarter_ends(lo: int = 2013, hi: int | None = None) -> list[dt.date]:
    hi = hi or dt.date.today().year + 1
    return [dt.date(y, m, d) for y in range(lo, hi + 1) for m, d in ((3, 31), (6, 30), (9, 30), (12, 31))]


def nearest_period(d: dt.date) -> dt.date:
    """离 d 最近的报告期末（按日历天数，不要求 d 恰好是期末）；不晚于库里最新有数据的报告期。"""
    last = query_df("SELECT max(report_date) m FROM financial_report").m.iloc[0]
    cands = [p for p in _quarter_ends() if p <= pd.Timestamp(last).date()]
    return min(cands, key=lambda p: abs((p - d).days))


def decile_at(d: dt.date, sector: str | None = None, neutral: bool = False) -> list[dict]:
    """选择日期 d -> 最近报告期 R：按 R 的指标值分 10 组，
    从 R 的法定披露截止日之后第一个交易日开盘买入（此时全部公司已披露，无未来函数），
    持有到下一个披露截止日（尚未到则到最新交易日）收盘，等权，返回各组区间收益（%，不计成本）。"""
    from backend.etl import akshare_src
    period = nearest_period(d)
    have = _available_fields()
    P = U.price_panel()
    cal, cidx = P["cal"], P["cidx"]
    if market.current() != "cn":  # 与 effective_date 的上限一致
        def deadline(p):
            return p + dt.timedelta(days=75)
    else:
        deadline = akshare_src.deadline
    buy_d = next((x for x in cal if x > deadline(period)), None)
    if buy_d is None:
        raise ValueError(f"报告期 {period} 的披露截止日之后暂无行情")
    dl = deadline(period)
    # 下一个不同的披露截止日（年报与一季报同为 4/30，需跳过）
    nxt_dl = next(deadline(p) for p in _quarter_ends() if p > period and deadline(p) > dl)
    sell_d = max((x for x in cal if x <= nxt_dl), default=cal[-1])
    if sell_d <= buy_d:
        raise ValueError(f"报告期 {period} 的持有区间尚不足一个交易日")
    bi, si = cal.index(buy_d), cal.index(sell_d)
    snap = U.load_snapshots([buy_d], U.snapshot_columns([]))
    base = U.filter_cross_section(snap[buy_d], buy_d, "all", True, 365) if buy_d in snap else None
    out = []
    for key, meta in INDICATORS.items():
        missing = [f for f in meta["needs"] if f not in have]
        if missing or key not in _COMPUTE or base is None:
            out.append(_empty(key, missing or list(meta["needs"])))
            continue
        vals = _COMPUTE[key]()
        pool = _in_sector(base, sector)
        v = vals[vals.report_date == pd.Timestamp(period)].drop_duplicates("code").set_index("code").value
        df = pool.assign(x=pool.code.map(v).astype(float).values).dropna(subset=["x"])
        df = df[df.code.isin(cidx)]
        j = df.code.map(cidx).values
        o, c = P["open"][bi, j].astype(float), P["close"][si, j].astype(float)
        ok = np.isfinite(o) & np.isfinite(c) & (o > 0) & ~P["limup"][bi, j]
        ok = _eligible(df.industry, ok, neutral)
        if ok.sum() < _min_stocks(sector):
            out.append(_empty(key, []) | {"missing": [f"该报告期有效样本不足（{int(ok.sum())} 只）"]})
            continue
        r = c[ok] / o[ok] - 1
        q = _group_of(df.x.values[ok], df.industry.values[ok], neutral)
        if len(np.unique(q)) < GROUPS:
            out.append(_empty(key, []) | {"missing": ["样本过少，无法分满 10 组"]})
            continue
        out.append({
            "key": key, "label": meta["label"], "formula": meta["formula"], "available": True, "missing": [],
            "groups": [{"label": f"{g * 10}-{(g + 1) * 10}%", "ann_return": round(float(r[q == g].mean()) * 100, 2)}
                       for g in range(GROUPS)],
            "mode": "single", "period": str(period), "buy": str(buy_d), "sell": str(sell_d), "n": int(ok.sum()),
        })
    return out
