"""从公告标题和正文里挑出戴帽原因、资金占用余额、重整进展。只摘录原句，不解析数字。"""
from __future__ import annotations

import re

SKIP_TITLE = r"专项(说明|审核|报告)|汇总表|往来|制度|管理办法|核查意见|法律意见|债券|转债"

# 重整阶段，从前到后递进
STAGES = [
    ("被申请重整", r"申请.{0,12}重整"),
    ("预重整", r"预重整|庭外重组"),
    ("招募投资人", r"(招募|遴选).{0,12}投资人|投资人.{0,12}(招募|遴选)"),
    ("已签投资协议", r"签署.{0,16}投资协议"),
    ("法院已受理重整", r"裁定受理(?!.{0,6}预重整).{0,16}重整|受理公司重整"),
    ("重整计划获批", r"批准.{0,16}重整计划|重整计划.{0,8}获.{0,8}批准"),
    ("重整执行完毕", r"重整计划执行完毕|终结.{0,6}重整程序"),
]

CATEGORIES = {
    "内控审计非标": r"内部控制.{0,60}(否定意见|无法表示)|(否定意见|无法表示).{0,30}内部控制",
    "资金占用": r"资金占用|占用资金",
    "违规担保": r"违规(对外)?担保|违规提供担保",
    "持续经营存疑": r"持续经营.{0,20}(不确定|疑虑)",
    "连续亏损": r"连续(三个|3个)会计年度.{0,30}(负值|亏损)",
    "营收不达标且亏损": r"营业收入低于",
    "净资产为负": r"净资产为负",
    "财报虚假记载/处罚": r"虚假记载|处罚事先告知|行政处罚决定",
    "账户冻结": r"账户.{0,6}冻结",
    "经营停顿": r"(生产经营活动|主要业务).{0,12}(严重影响|停顿)",
    "分红不达标": r"现金分红.{0,40}低于",
    "法院受理重整": r"裁定受理.{0,20}重整",
}


def reason_rank(title: str) -> int | None:
    """这条公告适不适合用来找戴帽原因；数字越小越优先，None 表示不用。"""
    if "风险警示" not in title or re.search(SKIP_TITLE + r"|可能|终止上市", title):
        return None
    if re.search(r"实施.{0,30}风险警示", title) and not re.search(r"撤销|进展|申请", title):
        return 0
    if "继续" in title:
        return 1
    if "进展" in title:
        return 2
    return None if "撤销" in title else 3


def sentences(text: str) -> list[str]:
    # 正文来自 PDF，行内换行和空格需要去掉；董事会保证声明是固定套话
    flat = re.sub(r"\s+", "", text)
    return [s for s in re.split(r"(?<=[。；])|(?=[●◆■])", flat)
            if 8 <= len(s) <= 400 and not re.search(r"虚假记载、误导性|^证券代码", s)]


def _join(found: list[str], limit: int = 420) -> str | None:
    out = ""
    for s in found:
        s = s.lstrip("●◆■")
        if s not in out and len(out) + len(s) <= limit:
            out += s
    return out or None


def reason_excerpt(text: str) -> str | None:
    hit = [s for s in sentences(text)
           if "风险警示" in s and re.search(r"因|由于|触及|鉴于|否定意见|无法表示", s)
           and not re.search(r"^[（(一二三四五六七八九十\d）)、.]*(若|如果|如公司)|可能|争取|申请撤销", s)]
    return _join(hit[:3])


def categories(excerpt: str | None) -> list[str]:
    return [k for k, pat in CATEGORIES.items() if excerpt and re.search(pat, excerpt)]


def occupy_excerpt(text: str) -> str | None:
    hit = [s for s in sentences(text)
           if "占用" in s and re.search(r"[\d,.]+[万亿]?元", s)
           and re.search(r"余额|尚未(归还|偿还|收回)|未归还|未偿还|尚有|已(全部)?(归还|偿还|清偿)", s)]
    hit.sort(key=lambda s: not s.lstrip("●◆■").startswith("截至"))
    return _join(hit[:2])


def investor_excerpt(text: str) -> str | None:
    hit = [s for s in sentences(text)
           if "投资人" in s and re.search(r"签署|确定|中选|遴选出|报名", s) and not re.search(r"风险|可能|^若", s)]
    return _join(hit[:2])


def _own_restructure(title: str) -> bool:
    """排除股东、子公司的重整。"""
    if "重整" not in title and "庭外重组" not in title:
        return False
    body = title.split(":", 1)[-1]
    if re.search(r"股东.{0,24}(重整|重组)", body) and "公司股票" not in body:
        return False
    return not ("子公司" in body and "公司及" not in body)


def restructure_stage(notices: list[tuple[str, str]]) -> str | None:
    """notices: [(日期, 标题)]，新的在前。返回近一年到达过的最靠后阶段；最新进展是终止则说明终止。"""
    own = [t for _, t in notices if _own_restructure(t)]
    if not own:
        return None
    if re.search(r"(终止|撤回|不予受理).{0,16}(重整|重组)|(重整|重组).{0,10}(终止|撤回|不予受理)(?!上市)", own[0]):
        return "已终止/撤回"
    best = -1
    for t in own:
        if re.search(r"风险提示|可能", t):
            continue
        best = max([best] + [i for i, (_, pat) in enumerate(STAGES) if re.search(pat, t)])
    return STAGES[best][0] if best >= 0 else "有重整公告"
