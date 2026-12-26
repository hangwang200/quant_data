"""港股因子宽表。价格、技术类因子与美股算法相同（同样是"当前股本口径价格 + 每股分红"），这里只替换财务部分和数据表名。

PE = 总市值 ÷ TTM 净利润，PB = 总市值 ÷ 净资产，市值 = H 股价 × 总股本（A+H 公司含 A 股股本）。
金额为港元；财报按上市规则的最迟披露日起才可用。
"""
from __future__ import annotations

from backend.db.conn import connect, log_etl
from backend.factors.build import market_sentiment, narrow_factors
from backend.factors.us_build import US_FACTOR_SQL

_FIN = """fin AS (                -- 每个可用日保留当时已知的最新报告期
    SELECT * FROM (
        SELECT v.code, v.effective_date, v.report_date, v.np_ttm / v.shares AS eps_ttm, v.shares, v.equity,
               f.roe_ann, f.gross_margin, f.revenue_yoy, f.net_profit_yoy,
               f.roe_ann - p.roe_ann AS roe_delta,
               CASE WHEN f.net_profit > 0 THEN x.op_cash_net / f.net_profit END AS ocf_to_eps,
               max(v.report_date) OVER (PARTITION BY v.code ORDER BY v.effective_date, v.report_date
                                        ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS max_rd
        FROM hk_val v JOIN financial_report f USING (code, report_date) LEFT JOIN fin_extra x USING (code, report_date)
        LEFT JOIN financial_report p ON p.code = v.code AND p.report_date = last_day(v.report_date - INTERVAL 1 YEAR)
        WHERE v.shares > 0
    )
    WHERE report_date = max_rd
    QUALIFY row_number() OVER (PARTITION BY code, effective_date ORDER BY report_date DESC) = 1
),
"""


def _between(sql: str, start: str, end: str, new: str) -> str:
    assert sql.count(start) == 1 and sql.count(end) == 1, (start, end)
    a, b = sql.index(start), sql.index(end)
    return sql[:a] + new + sql[b:]


def hk_factor_sql() -> str:
    s = _between(US_FACTOR_SQL, "q AS (  ", "mkt AS (", _FIN)
    s = _between(s, "LEFT JOIN (SELECT f.code, f.report_date, x.op_cash_net", "ASOF LEFT JOIN adj c0", "")
    for old, new in (("us_adj", "hk_adj"), ("'us.SPX'", "'hk.HSI'"),
                     ("o.op_cash_net / nullif(greatest(o.net_profit, 0), 0) AS ocf_to_eps", "t.ocf_to_eps"),
                     ("f.gross_margin, f.revenue_yoy, f.net_profit_yoy\n", "f.gross_margin, f.revenue_yoy, f.net_profit_yoy, f.ocf_to_eps\n")):
        assert old in s, old
        s = s.replace(old, new)
    return s


def build_hk():
    """须在 use_market("hk") 内调用。"""
    with connect(read_only=False) as con:
        con.execute(narrow_factors(hk_factor_sql()))
        n = con.execute("SELECT count(*) FROM factor_daily").fetchone()[0]
    build_hk_sentiment()
    log_etl("factors", "ok", f"{n} rows")


def build_hk_sentiment():
    # 成分股没有历史快照，市场广度用库内全部股票
    market_sentiment("hk.HSI", {"hsi": "hk.HSI", "hscei": "hk.HSCEI", "hkc100": "hk.HKC100"}, "hk.VHSI")
