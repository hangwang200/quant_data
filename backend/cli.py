"""命令行入口。

python -m backend.cli etl                 # 全流程：股票列表 → 指数 → 行情 → 财报 → 因子
python -m backend.cli etl --limit 20      # 只拉 20 只股票做快速验证
python -m backend.cli prices              # 仅增量更新行情
python -m backend.cli financials --date 2024-12-31   # 下载指定报告期财报
python -m backend.cli factors             # 仅重建因子表
python -m backend.cli vix                 # 只更新恐慌指数（VIX / QVIX）并重算两个市场的情绪指数
python -m backend.cli focus               # 更新创业板50、科创50 当前名单
python -m backend.cli etl --scope zz500,cyb50,kc50,watch   # 只更新这些股票的行情
python -m backend.cli hk                  # 港股：成分 + 行情 + 财报 + 因子（data/hk.duckdb），并重算 AH 溢价率
python -m backend.cli ah                  # 只更新 A+H 公司的 H 股行情和 AH 溢价率
python -m backend.cli st                  # 历史 ST 状态（baostock，较慢，建议每月一次）
python -m backend.cli stinfo              # ST 看板：当前 ST 股的扣非、审计意见、公告标题
python -m backend.cli dividends           # 分红送配（全部历史报告期）
python -m backend.cli members             # 沪深300/中证500 历史成分股（每月末快照）
python -m backend.cli us                  # 美股标普500+纳斯达克100：成分股 + 行情 + 财报 + 因子（写入 data/us.duckdb）
"""
import argparse
import datetime as dt
import logging
import sys


def refresh_vix():
    """只更新两个市场的恐慌指数并重算情绪指数，不动行情。"""
    from backend.etl.vix import sync_vix
    from backend.factors.build import build_sentiment
    from backend.factors.us_build import build_us_sentiment
    from backend.market import use_market
    sync_vix()
    build_sentiment()
    with use_market("us"):
        sync_vix()
        build_us_sentiment()


def main(argv=None):
    sys.stdout.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    p = argparse.ArgumentParser(prog="quant")
    sub = p.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("etl")
    e.add_argument("--limit", type=int)
    e.add_argument("--skip-financials", action="store_true")
    e.add_argument("--refresh-stocks", action="store_true", help="强制刷新股票列表/成分股")
    scope_help = "只更新部分股票的行情，可用逗号组合：all core hs300 zz500 cyb50 kc50 ah watch"
    e.add_argument("--scope", default="all", help=scope_help)
    e.add_argument("--with-st", action="store_true", help="同时更新历史 ST 与成分股（较慢）")
    sub.add_parser("stocks")
    sub.add_parser("index")
    pr = sub.add_parser("prices")
    pr.add_argument("--limit", type=int)
    pr.add_argument("--scope", default="all", help=scope_help)
    st = sub.add_parser("st")
    st.add_argument("--full", action="store_true")
    sub.add_parser("members")
    sub.add_parser("shares")
    sub.add_parser("dividends")
    f = sub.add_parser("financials")
    f.add_argument("--date", action="append", help="报告期 YYYY-MM-DD，可多次指定；不指定则补齐全部历史")
    fx = sub.add_parser("finextra")
    fx.add_argument("--date", action="append", help="报告期 YYYY-MM-DD，可多次指定；不指定则补齐全部历史")
    sub.add_parser("saleexp")
    sub.add_parser("cb")
    fa = sub.add_parser("factors")
    fa.add_argument("--all", action="store_true", help="同时重建美股、港股的因子表（更新代码后新增了因子时用）")
    sub.add_parser("vix")
    sub.add_parser("staff")
    sub.add_parser("focus")
    hk = sub.add_parser("hk")
    hk.add_argument("--skip-financials", action="store_true")
    sub.add_parser("ah")
    sub.add_parser("stinfo")
    us = sub.add_parser("us")
    us.add_argument("--skip-financials", action="store_true")
    us.add_argument("--codes", help="只重新请求这些代码，逗号分隔")
    us.add_argument("--full", action="store_true", help="全部重新请求，不跳过已取过的公司")
    a = p.parse_args(argv)

    from backend.etl import pipeline
    from backend.factors.build import build_all

    if a.cmd == "etl":
        pipeline.run_all(limit=a.limit, skip_financials=a.skip_financials, refresh_stocks=a.refresh_stocks,
                         scope=a.scope, with_st=a.with_st)
    elif a.cmd == "stocks":
        pipeline.sync_stock_list()
    elif a.cmd == "index":
        pipeline.sync_index()
    elif a.cmd == "prices":
        pipeline.sync_prices(limit=a.limit, scope=a.scope)
    elif a.cmd == "st":
        pipeline.sync_st(full=a.full)
    elif a.cmd == "dividends":
        pipeline.sync_dividends()
    elif a.cmd == "shares":
        pipeline.sync_st(shares_only=True)
    elif a.cmd == "members":
        pipeline.sync_index_members()
    elif a.cmd == "financials":
        periods = [dt.date.fromisoformat(d) for d in a.date] if a.date else None
        pipeline.sync_financials(periods)
    elif a.cmd == "cb":
        from backend.etl import cb
        cb.sync_cb()
    elif a.cmd == "saleexp":
        from backend.etl import fin_extra
        fin_extra.sync_sale_expense()
    elif a.cmd == "finextra":
        from backend.etl import fin_extra
        fin_extra.sync_fin_extra([dt.date.fromisoformat(d) for d in a.date] if a.date else None)
    elif a.cmd == "us":
        from backend.etl.us import sync_us
        sync_us(skip_financials=a.skip_financials, full=a.full,
                only=a.codes.split(",") if a.codes else None)
    elif a.cmd == "stinfo":
        from backend.etl.st_info import sync_st_info
        sync_st_info()
    elif a.cmd == "factors":
        build_all()
        if a.all:
            from backend.config import HK_DB_PATH, US_DB_PATH
            from backend.factors.hk_build import build_hk
            from backend.factors.us_build import build_us
            from backend.market import use_market
            for name, path, build in (("us", US_DB_PATH, build_us), ("hk", HK_DB_PATH, build_hk)):
                if path.exists():
                    with use_market(name):
                        build()
    elif a.cmd == "focus":
        pipeline.sync_focus_members()
    elif a.cmd in ("hk", "ah"):
        from backend.etl.hk import sync_hk
        sync_hk(ah_only=a.cmd == "ah", skip_financials=getattr(a, "skip_financials", False))
    elif a.cmd == "vix":
        refresh_vix()
    elif a.cmd == "staff":
        from backend.etl import staff
        staff.sync_all()


if __name__ == "__main__":
    main()
