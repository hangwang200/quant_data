"""美股因子宽表：列名与 A 股 factor_daily 一致，回测引擎和公式因子直接复用。"""
from __future__ import annotations

from backend.db.conn import connect, log_etl
from backend.market import VIX_CODE
from backend.factors.build import BREADTH_SQL, CONCENTRATION_SQL, MARKET_FIELDS, compute_sentiment, narrow_factors

US_FACTOR_SQL = """
CREATE OR REPLACE TABLE factor_daily AS
WITH bar AS (
    SELECT b.*, coalesce(a.split_f, 1.0) AS sf, coalesce(a.div_adj, 0.0) AS da
    FROM daily_bar b ASOF LEFT JOIN us_adj a ON b.code = a.code AND b.date >= a.date
),
s AS (                  -- s = 当前股本口径价格；div = 当日除息的每股分红
    SELECT *, close * sf AS s,
           greatest(coalesce(da - lag(da) OVER (PARTITION BY code ORDER BY date), 0), 0) AS div
    FROM bar
),
r AS (
    SELECT *, (s + div) / lag(s) OVER w - 1 AS ret, first_value(s) OVER w AS s0 FROM s
    WINDOW w AS (PARTITION BY code ORDER BY date)
),
adj AS (                -- 后复权价 = 首日价格按含分红日收益累乘
    SELECT *, s0 * exp(sum(ln(1 + coalesce(ret, 0))) OVER (PARTITION BY code ORDER BY date)) AS close_hfq,
           sum(div) OVER (PARTITION BY code ORDER BY date) AS cum_div
    FROM r
),
q AS (                  -- 单季财报；eps_cur、equity 为报告币种，*_usd 为折算后的美元值
    SELECT f.*, c.eps_cur, c.eps_cur * c.avg_rate AS eps_usd, f.equity * c.end_rate AS equity_usd
    FROM us_fin f JOIN us_conv c USING (code, report_date)
),
t4 AS (
    SELECT *,
           sum(eps_usd) OVER w4 AS eps_sum, count(eps_usd) OVER w4 AS n_eps,
           sum(net_profit) OVER w4 AS np_sum, count(net_profit) OVER w4 AS n_np,
           date_diff('day', min(report_date) OVER w4, report_date) AS span,
           median(CASE WHEN abs(eps_cur) > 0 AND net_profit / eps_cur > 0 AND abs(eps) >= 0.05
                       THEN net_profit / eps_cur END) OVER w4 AS shares,
           lag(revenue, 4) OVER o AS rev_1y, lag(net_profit, 4) OVER o AS np_1y
    FROM q
    WINDOW o AS (PARTITION BY code ORDER BY report_date),
           w4 AS (PARTITION BY code ORDER BY report_date ROWS BETWEEN 3 PRECEDING AND CURRENT ROW)
),
t AS (
    SELECT *,
           CASE WHEN n_eps = 4 AND span <= 300 THEN eps_sum END AS eps_ttm,
           CASE WHEN n_np = 4 AND span <= 300 AND equity > 0 THEN np_sum / equity * 100 END AS roe_ann
    FROM t4
),
fin AS (                -- 每个可用日保留当时已知的最新报告期
    SELECT * FROM (
        SELECT code, effective_date, report_date, eps_ttm, shares, equity_usd AS equity, roe_ann,
               gross_margin,
               roe_ann - lag(roe_ann, 4) OVER (PARTITION BY code ORDER BY report_date) AS roe_delta,
               CASE WHEN rev_1y > 0 THEN (revenue / rev_1y - 1) * 100 END AS revenue_yoy,
               CASE WHEN np_1y <> 0 THEN (net_profit - np_1y) / abs(np_1y) * 100 END AS net_profit_yoy,
               max(report_date) OVER (PARTITION BY code ORDER BY effective_date, report_date
                                      ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS max_rd
        FROM t
    )
    WHERE report_date = max_rd
    QUALIFY row_number() OVER (PARTITION BY code, effective_date ORDER BY report_date DESC) = 1
),
mkt AS (
    SELECT date, close / lag(close) OVER (ORDER BY date) - 1 AS mret FROM index_daily WHERE code = 'us.SPX'
),
px AS (
    SELECT adj.*, m.mret, adj.volume / sf AS vol_cur, open * sf * close_hfq / adj.s AS open_hfq,
           f.report_date AS fin_report_date, f.eps_ttm, f.shares, f.equity, f.roe_ann, f.roe_delta,
           f.gross_margin, f.revenue_yoy, f.net_profit_yoy
    FROM adj LEFT JOIN mkt m USING (date)
    ASOF LEFT JOIN fin f ON adj.code = f.code AND adj.date >= f.effective_date
),
tech AS (
    SELECT *,
        close_hfq / lag(close_hfq, 5)   OVER w - 1 AS mom_5,
        close_hfq / lag(close_hfq, 20)  OVER w - 1 AS mom_20,
        close_hfq / lag(close_hfq, 60)  OVER w - 1 AS mom_60,
        close_hfq / lag(close_hfq, 120) OVER w - 1 AS mom_120,
        lag(close_hfq, 20) OVER w / lag(close_hfq, 240) OVER w - 1 AS mom_12_1,
        max(ret) OVER w20 AS max_ret_20,
        regr_slope(ret, mret) OVER w60 AS beta_60,
        stddev_samp(ret) OVER w20 * sqrt(252) AS vol_20,
        stddev_samp(ret) OVER w60 * sqrt(252) AS vol_60,
        avg(vol_cur / shares * 100) OVER w20 AS turnover_20,
        avg(abs(ret) / nullif(amount, 0)) OVER w20 * 1e8 AS amihud_20,
        avg(amount) OVER w20 / 1e8 AS amount_20,
        avg(close_hfq) OVER w20 AS ma20_hfq,
        max(close_hfq) OVER w60 AS hi60_hfq,
        min(close_hfq) OVER w60 AS lo60_hfq,
        count(*) OVER (w ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS n_bars,
        date - INTERVAL 365 DAY AS date_1y
    FROM px
    WINDOW w AS (PARTITION BY code ORDER BY date),
           w20 AS (PARTITION BY code ORDER BY date ROWS BETWEEN 19 PRECEDING AND CURRENT ROW),
           w60 AS (PARTITION BY code ORDER BY date ROWS BETWEEN 59 PRECEDING AND CURRENT ROW)
)
SELECT t.code, t.date, b.name, b.industry,
       t.open, t.high, t.low, t.close, t.ret * 100 AS pct_chg, t.vol_cur AS volume, t.amount,   -- 成交量按当前股本口径
       t.vol_cur / t.shares * 100 AS turnover,
       t.s * t.shares / 1e8 AS float_mv,         -- 亿美元；总市值（股数 = 净利润 / 摊薄 EPS）
       CASE WHEN t.eps_ttm > 0 THEN t.s / t.eps_ttm END AS pe_ttm,
       CASE WHEN t.equity > 0 THEN t.s * t.shares / t.equity END AS pb,
       t.eps_ttm / t.s * 100 AS ep,
       t.equity / (t.s * t.shares) * 100 AS bp,
       0 AS is_st, 1 AS trade_status, t.close_hfq, t.open_hfq, t.ret,
       false AS one_price,                       -- 美股无涨跌停限制
       date_diff('day', b.ipo_date, t.date) AS listed_days,
       t.mom_5 * 100 AS mom_5, t.mom_20 * 100 AS mom_20, t.mom_60 * 100 AS mom_60, t.mom_120 * 100 AS mom_120,
       t.mom_12_1 * 100 AS mom_12_1,
       CASE WHEN t.n_bars >= 20 THEN t.vol_20 * 100 END AS vol_20,
       CASE WHEN t.n_bars >= 60 THEN t.vol_60 * 100 END AS vol_60,
       CASE WHEN t.n_bars >= 20 THEN t.max_ret_20 * 100 END AS max_ret_20,
       CASE WHEN t.n_bars >= 60 THEN t.beta_60 END AS beta_60,
       t.turnover_20, t.amount_20, t.amihud_20, t.ma20_hfq, t.hi60_hfq, t.lo60_hfq,
       t.fin_report_date, t.roe_ann, t.roe_delta, t.gross_margin, o.op_cash_net / nullif(greatest(o.net_profit, 0), 0) AS ocf_to_eps,
       t.revenue_yoy, t.net_profit_yoy,
       (t.cum_div - coalesce(c0.cum_div, 0)) / t.s * 100 AS dividend_yield,
       CASE WHEN t.eps_ttm > 0 THEN (t.cum_div - coalesce(c0.cum_div, 0)) / t.eps_ttm * 100 END AS payout_ratio
FROM tech t
JOIN stock_basic b USING (code)
LEFT JOIN (SELECT f.code, f.report_date, x.op_cash_net, f.net_profit
           FROM financial_report f JOIN fin_extra x USING (code, report_date)) o
       ON o.code = t.code AND o.report_date = last_day(date_trunc('quarter', t.fin_report_date + INTERVAL 45 DAY)
                                                       - INTERVAL 1 DAY)
ASOF LEFT JOIN adj c0 ON t.code = c0.code AND t.date_1y >= c0.date
"""


def _members_only(sql: str) -> str:
    """市场指标只统计当月的指数成分股（标普500 与纳斯达克100 的并集）。"""
    return sql.replace("FROM factor_daily", "FROM member_daily")


def build_us():
    """须在 use_market("us") 内调用。"""
    with connect(read_only=False) as con:
        con.execute(narrow_factors(US_FACTOR_SQL))
        n = con.execute("SELECT count(*) FROM factor_daily").fetchone()[0]
    build_us_sentiment()
    log_etl("factors", "ok", f"{n} rows")


def build_us_sentiment():
    """重算市场情绪指数（依赖已建好的 factor_daily）。须在 use_market("us") 内调用。"""
    with connect(read_only=False) as con:
        con.execute("""CREATE OR REPLACE TEMP TABLE member_daily AS
            SELECT f.* FROM factor_daily f
            JOIN (SELECT DISTINCT code, date_trunc('month', date) AS mon FROM index_member) m
            ON m.code = f.code AND m.mon = date_trunc('month', f.date)""")
        breadth = con.execute(_members_only(BREADTH_SQL)).df()
        conc = con.execute(_members_only(CONCENTRATION_SQL)).df()
        index, ndx, vix = (con.execute("SELECT date, close FROM index_daily WHERE code = ? ORDER BY date", [c]).df()
                      for c in ("us.SPX", "us.NDX", VIX_CODE["us"]))
        if len(breadth):
            sent = compute_sentiment(breadth.merge(conc, on="date", how="left"), index, vix)
            for name, x in (("spx", index), ("ndx", ndx)):
                sent = sent.merge(x.rename(columns={"close": name}), on="date", how="left")
        else:  # 尚无成分股记录
            con.execute("CREATE OR REPLACE TABLE market_sentiment (date DATE, score DOUBLE, amt_top5 DOUBLE, "
                        "above_ma20 DOUBLE, breadth DOUBLE, amount_yi DOUBLE)")
            sent = None
        if sent is not None:
            con.register("_sent", sent)
            con.execute("CREATE OR REPLACE TABLE market_sentiment AS SELECT * FROM _sent")
            con.unregister("_sent")
        mf = ", ".join(f"m.{col} AS {name}" for name, col in MARKET_FIELDS.items())
        con.execute(f"CREATE OR REPLACE VIEW factor_view AS SELECT f.*, {mf} "
                    "FROM factor_daily f LEFT JOIN market_sentiment m USING (date)")
