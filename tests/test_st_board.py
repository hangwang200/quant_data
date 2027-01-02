"""ST 看板：连续改善、警示等级、摘帽清单、公告关键词和逻辑回归。"""
import datetime as dt

import pandas as pd

from backend import st_board as S
from backend import st_text as T


def fin(rows):
    d = pd.DataFrame(rows, columns=["report_date", "net_profit", "roe"])
    d["report_date"] = pd.to_datetime(d.report_date)
    return d


def test_streak_uses_single_quarter_and_tolerates_flat():
    d = fin([("2025-03-31", 100, 1), ("2025-06-30", 200, 2), ("2025-09-30", 300, 3),
             ("2026-03-31", 50, 1.2), ("2026-06-30", 146, 1.4), ("2026-09-30", 260, 3.1)])
    s = S.streaks(d)
    # 单季：26Q1 50<100 不算；26Q2 96 在 100 的 5% 容忍内；26Q3 114>100
    assert s["profit_streak"] == 2
    assert s["roe_streak"] == 1  # 26Q2 ROE 1.4 比 2.0 低超过 0.5，只剩最新一季


def test_streak_breaks_on_missing_quarter():
    d = fin([("2025-03-31", 1, 1), ("2025-09-30", 3, 3), ("2026-03-31", 2, 2), ("2026-09-30", 9, 9)])
    assert S.streaks(d)["roe_streak"] == 1


def row(**kw):
    base = dict(code="sh.600001", name="ST甲", close=5.0, float_mv=20.0, bps=2.0, annual_np=1e7, tags=[],
                annual_year=2025, annual_revenue=5e8, annual_total_profit=1e7, period=dt.date(2026, 9, 30),
                revenue_est=5e8, ytd_np=1e7, has_notice=True, last_event={})
    return base | kw


def test_warning_levels():
    assert S.warning_level(row(), "标准无保留意见")[0] == 1
    assert S.warning_level(row(annual_np=-1.0), None)[0] == 2
    assert S.warning_level(row(name="*ST甲"), None)[0] == 3
    assert S.warning_level(row(float_mv=5.0), None)[0] == 4   # float_mv 单位是亿元
    assert S.warning_level(row(), "无法表示意见")[0] == 4


def test_checklist_loss_needs_revenue_threshold():
    bad = row(annual_np=-1e7, annual_revenue=2e8)
    assert S.checklist(bad, {})[0]["ok"] is False
    assert S.checklist(row(annual_np=-1e7, annual_revenue=4e8), {})[0]["ok"] is True
    gem = row(code="sz.300001", annual_np=-1e7, annual_revenue=2e8)  # 创业板门槛 1 亿
    assert S.checklist(gem, {})[0]["ok"] is True
    assert S.checklist(row(), {})[3]["ok"] is None  # 没同步审计意见


def test_checklist_ignores_notices():
    # 立案处罚等公告只作信息展示，不进条件清单
    items = S.checklist(row(last_event={"立案处罚": "2026-05-10"}), {})
    assert len(items) == 4 and all("立案" not in x["label"] and "股价" not in x["label"] for x in items)


def test_event_tags_skip_routine_attachments():
    assert S.event_tags("关于收到中国证监会立案告知书的公告") == ["立案处罚"]
    assert S.event_tags("关于收到《行政处罚事先告知书》的公告") == ["立案处罚"]
    assert S.event_tags("关于立案调查进展暨风险提示公告") == ["立案处罚"]
    assert S.event_tags("关于公司提起上诉案件受理立案暨诉讼的进展公告") == []
    assert S.event_tags("关于全资子公司收到《税务处理决定书》及《税务行政处罚决定书》的公告") == []
    assert S.event_tags("2025年度非经营性资金占用及其他关联资金往来情况专项说明") == []
    assert S.event_tags("防范控股股东资金占用制度") == []
    assert "资金占用担保" in S.event_tags("关于控股股东资金占用整改进展的公告")


def test_removal_announced_only_for_full_removal():
    n = lambda t: [{"date": "2026-11-25", "title": t}]  # noqa: E731
    assert S.removal_announced(n("关于撤销其他风险警示暨停牌的公告")) == "2026-11-25"
    assert S.removal_announced(n("关于申请撤销公司股票其他风险警示的公告")) is None
    assert S.removal_announced(n("关于撤销部分其他风险警示暨停复牌的公告")) is None


def test_forecast_check_replaces_estimate():
    net, rev = "归属于上市公司股东的净利润", "营业收入"
    assert S.forecast_check("sh.600001", {net: (1e7, 2e7)}, None)[0] is True
    assert S.forecast_check("sh.600001", {net: (-2e7, -1e7), rev: (1e8, 2e8)}, 9e8)[0] is False  # 预告营收优先
    assert S.forecast_check("sh.600001", {net: (-2e7, -1e7), rev: (2e8, 4e8)}, None)[0] is None  # 跨门槛
    assert S.forecast_check("sh.600001", {net: (1e7, 2e7), "期末净资产": (-2e8, -1e8)}, None)[0] is False
    items = S.checklist(row(), {}, {"year": 2026, "date": "2027-01-20", "items": {net: (-2e7, -1e7)}})
    assert "业绩预告" in items[1]["label"] and len(items) == 4


def test_reason_extraction():
    assert T.reason_rank("甲:关于公司股票被实施其他风险警示暨停牌的公告") == 0
    assert T.reason_rank("甲:关于公司股票可能被终止上市的风险提示公告") is None
    assert T.reason_rank("甲:关于撤销其他风险警示暨停牌的公告") is None
    text = "本公司保证内容不存在任何虚假记载、误导性陈述。因内部控制被出具否定意见，公司股票被实施\n其他风险警示。若仍未整改，将因此被实施退市风险警示。"
    e = T.reason_excerpt(text)
    assert e == "因内部控制被出具否定意见，公司股票被实施其他风险警示。"
    assert T.categories(e) == ["内控审计非标"]


def test_occupy_excerpt_needs_amount():
    text = "公司存在资金占用。截至本公告日，占用资金余额为56,694.12万元。"
    assert T.occupy_excerpt(text) == "截至本公告日，占用资金余额为56,694.12万元。"


def test_restructure_stage():
    f = T.restructure_stage
    assert f([("2", "甲:关于签署《重整投资协议》的公告"), ("1", "甲:关于法院受理预重整的公告")]) == "已签投资协议"
    assert f([("1", "甲:关于控股股东重整进展的公告")]) is None
    assert f([("2", "甲:关于终止预重整的公告"), ("1", "甲:关于招募重整投资人的公告")]) == "已终止/撤回"
