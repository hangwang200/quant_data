CREATE TABLE IF NOT EXISTS stock_basic (
    code        VARCHAR PRIMARY KEY,   -- sh.600519
    name        VARCHAR,
    industry    VARCHAR,
    ipo_date    DATE,
    out_date    DATE,
    status      INTEGER,               -- 1 上市 0 退市
    in_universe BOOLEAN DEFAULT FALSE,
    universe_src VARCHAR               -- hs300 / zz500
);

CREATE TABLE IF NOT EXISTS daily_bar (
    code        VARCHAR,
    date        DATE,
    open        DOUBLE,  high DOUBLE,  low DOUBLE,  close DOUBLE,   -- 不复权
    volume      DOUBLE,
    amount      DOUBLE,
    turnover    DOUBLE,  -- %
    pct_chg     DOUBLE,  -- % (新浪源为空，因子层用复权价计算)
    float_share DOUBLE,  -- 流通股本
    trade_status INTEGER, -- 1 正常（停牌日无数据行）
    PRIMARY KEY (code, date)
);

CREATE TABLE IF NOT EXISTS adj_factor (
    code        VARCHAR,
    date        DATE,       -- 除权除息日
    back_factor DOUBLE,     -- 后复权因子: 后复权价 = 不复权价 * back_factor
    PRIMARY KEY (code, date)
);

CREATE TABLE IF NOT EXISTS index_daily (
    code   VARCHAR,
    date   DATE,
    open DOUBLE, high DOUBLE, low DOUBLE, close DOUBLE,
    amount DOUBLE,
    pct_chg DOUBLE,
    PRIMARY KEY (code, date)
);

CREATE TABLE IF NOT EXISTS financial_report (
    code          VARCHAR,
    report_date   DATE,       -- 报告期
    name          VARCHAR,
    announce_date DATE,       -- 数据源给出的(最新)公告日
    effective_date DATE,      -- 回测可用日 = min(公告日, 法定披露截止日)
    revenue       DOUBLE,     -- 营业总收入
    revenue_yoy   DOUBLE,     -- %
    net_profit    DOUBLE,
    net_profit_yoy DOUBLE,    -- %
    op_profit     DOUBLE,     -- 营业利润
    total_profit  DOUBLE,     -- 利润总额
    total_expense DOUBLE,     -- 营业总支出
    op_cost       DOUBLE,     -- 营业支出
    sell_exp      DOUBLE,
    admin_exp     DOUBLE,
    fin_exp       DOUBLE,
    eps           DOUBLE,
    bps           DOUBLE,
    roe           DOUBLE,     -- 报告期累计 ROE %
    roe_ann       DOUBLE,     -- 年化 ROE %
    gross_margin  DOUBLE,     -- %
    ocf_ps        DOUBLE,     -- 每股经营现金流
    industry_em   VARCHAR,
    PRIMARY KEY (code, report_date)
);

-- 旧版的股票池，已改存 data/user.db（见 backend/user_store.py）；保留表结构只为首次导入旧数据
CREATE TABLE IF NOT EXISTS stock_pool (
    pool_id    VARCHAR PRIMARY KEY,
    name       VARCHAR,
    rules      JSON,
    created_at TIMESTAMP DEFAULT current_timestamp
);

CREATE TABLE IF NOT EXISTS backtest_run (
    run_id     VARCHAR PRIMARY KEY,
    name       VARCHAR,
    params     JSON,
    metrics    JSON,
    result     JSON,
    created_at TIMESTAMP DEFAULT current_timestamp
);

CREATE TABLE IF NOT EXISTS etl_log (
    task       VARCHAR PRIMARY KEY,
    status     VARCHAR,
    message    VARCHAR,
    updated_at TIMESTAMP DEFAULT current_timestamp
);

-- 各表最近一次写入时间（upsert_df 维护），看板据此判断缓存是否过期
CREATE TABLE IF NOT EXISTS table_version (
    name       VARCHAR PRIMARY KEY,
    updated_at TIMESTAMP
);

-- Phase 2：历史成分股快照（每月末），回测按信号日取最近一次快照
CREATE TABLE IF NOT EXISTS index_member (
    index_code VARCHAR,   -- hs300 / zz500
    date       DATE,      -- 快照日（月末）
    code       VARCHAR,
    PRIMARY KEY (index_code, date, code)
);

-- Phase 2：历史 ST 状态（仅存 ST 日），来自 baostock isST
CREATE TABLE IF NOT EXISTS st_daily (
    code VARCHAR,
    date DATE,
    PRIMARY KEY (code, date)
);

-- Phase 2：分红送配（东方财富，按报告期），dps = 每股现金分红(元，税前)
CREATE TABLE IF NOT EXISTS dividend (
    code        VARCHAR,
    report_date DATE,
    name        VARCHAR,
    dps         DOUBLE,
    bonus_per10 DOUBLE,     -- 每 10 股送转
    plan_date   DATE,       -- 预案公告日
    record_date DATE,
    ex_date     DATE,       -- 除权除息日（已实施）
    progress    VARCHAR,
    total_share DOUBLE,
    PRIMARY KEY (code, report_date)
);

-- Phase 2：公式因子（因子之间的算术/逻辑组合）
CREATE TABLE IF NOT EXISTS custom_factor (
    name       VARCHAR PRIMARY KEY,   -- 标识符，如 my_value
    label      VARCHAR,
    expr       VARCHAR,
    better     VARCHAR,               -- high / low
    created_at TIMESTAMP DEFAULT current_timestamp
);

-- 融合市场指标（市场指标的时间序列公式组合）
CREATE TABLE IF NOT EXISTS market_formula (
    name       VARCHAR PRIMARY KEY,
    label      VARCHAR,
    expr       VARCHAR,
    created_at TIMESTAMP DEFAULT current_timestamp
);

-- 个股资产负债表（按需拉取缓存；data 为东方财富原始科目 JSON）
CREATE TABLE IF NOT EXISTS balance_sheet (
    code        VARCHAR,
    report_date DATE,
    data        JSON,
    fetched_at  TIMESTAMP,
    PRIMARY KEY (code, report_date)
);

-- 员工人数（东方财富 F10 公司概况 EMP_NUM，只有最新一期）。每次同步按"当时最新年报年度"存一行，历史逐年积累
CREATE TABLE IF NOT EXISTS staff_count (
    code        VARCHAR,
    report_year INTEGER,     -- 视为该年年报披露的员工数（数据源不给年份，按拉取时已公告的最新年报推断）
    emp_num     BIGINT,
    fetched_at  TIMESTAMP,
    PRIMARY KEY (code, report_year)
);

-- 资产负债表 / 现金流量表补充字段（东方财富 RPT_F10_FINANCE_GBALANCE / GCASHFLOW，现金流为年内累计值）
CREATE TABLE IF NOT EXISTS fin_extra (
    code           VARCHAR,
    report_date    DATE,
    notice_date    DATE,      -- 公告日
    effective_date DATE,      -- 回测可用日 = min(公告日, 法定披露截止日)
    inventory      DOUBLE,    -- 存货
    receivable     DOUBLE,    -- 应收账款
    other_payable  DOUBLE,    -- 其他应付款（合计项，含应付利息/股利）
    tax_payable    DOUBLE,    -- 应交税费
    other_cur_liab DOUBLE,    -- 其他流动负债
    op_cash_out    DOUBLE,    -- 经营活动现金流出小计（累计）
    op_cash_net    DOUBLE,    -- 经营活动现金流量净额（累计）
    sales_cash     DOUBLE,    -- 销售商品、提供劳务收到的现金（累计）
    PRIMARY KEY (code, report_date)
);

-- 流动性看板字段（一年内到期债务 vs 账上现金），存量表用 ADD COLUMN 迁移
ALTER TABLE fin_extra ADD COLUMN IF NOT EXISTS cash          DOUBLE;  -- 货币资金
ALTER TABLE fin_extra ADD COLUMN IF NOT EXISTS trade_fin     DOUBLE;  -- 交易性金融资产
ALTER TABLE fin_extra ADD COLUMN IF NOT EXISTS short_loan    DOUBLE;  -- 短期借款
ALTER TABLE fin_extra ADD COLUMN IF NOT EXISTS due_1y        DOUBLE;  -- 一年内到期的非流动负债（含一年内到期的租赁负债）
ALTER TABLE fin_extra ADD COLUMN IF NOT EXISTS short_bond    DOUBLE;  -- 应付短期债券
ALTER TABLE fin_extra ADD COLUMN IF NOT EXISTS note_payable  DOUBLE;  -- 应付票据
ALTER TABLE fin_extra ADD COLUMN IF NOT EXISTS total_cur_liab DOUBLE; -- 流动负债合计
ALTER TABLE fin_extra ADD COLUMN IF NOT EXISTS sale_expense   DOUBLE; -- 销售费用（利润表，累计）

-- ST 看板：当前 ST 股票的扣非净利润、审计意见等（东方财富利润表 + 资产负债表）
CREATE TABLE IF NOT EXISTS st_fin (
    code VARCHAR, report_date DATE, revenue DOUBLE, total_profit DOUBLE, deduct_profit DOUBLE,
    parent_equity DOUBLE, opinion VARCHAR,
    PRIMARY KEY (code, report_date)
);

-- ST 看板：近期公告标题
CREATE TABLE IF NOT EXISTS st_notice (
    code VARCHAR, notice_date DATE, title VARCHAR, art_code VARCHAR,
    PRIMARY KEY (code, art_code)
);

-- ST 看板：退市股的历史财报（financial_report 不含退市股；单独存放，不影响回测），用于摘帽概率的历史样本
CREATE TABLE IF NOT EXISTS st_hist_fin (
    code VARCHAR, report_date DATE, effective_date DATE, revenue DOUBLE, net_profit DOUBLE, net_profit_yoy DOUBLE,
    total_profit DOUBLE, bps DOUBLE, roe DOUBLE, ocf_ps DOUBLE,
    PRIMARY KEY (code, report_date)
);

-- ST 看板：业绩预告（东方财富结构化数据）
CREATE TABLE IF NOT EXISTS st_forecast (
    code VARCHAR, report_date DATE, item VARCHAR, notice_date DATE, lower DOUBLE, upper DOUBLE,
    PRIMARY KEY (code, report_date, item)
);

-- ST 看板：股权质押比例（中登，全部股东合计占总股本 %；没有质押的股票记 0）
CREATE TABLE IF NOT EXISTS st_pledge (
    code VARCHAR PRIMARY KEY, trade_date DATE, ratio DOUBLE
);

-- ST 看板：公告正文摘录（kind: reason 戴帽原因 / occupy 资金占用 / investor 重整投资人）
CREATE TABLE IF NOT EXISTS st_text (
    code VARCHAR, kind VARCHAR, art_code VARCHAR, notice_date DATE, title VARCHAR, excerpt VARCHAR,
    PRIMARY KEY (code, kind)
);

-- 可转债：基本信息（同花顺发行列表 + 东方财富 F10）
CREATE TABLE IF NOT EXISTS cb_basic (
    code VARCHAR PRIMARY KEY, name VARCHAR, stock_code VARCHAR, stock_name VARCHAR,
    listing_date DATE, delist_date DATE, maturity_date DATE, rating VARCHAR,
    issue_size DOUBLE,          -- 发行规模（亿元）
    coupon_text VARCHAR         -- 票面利率说明原文
);

-- 可转债：日频（东方财富价值分析）。收盘价、纯债价值、转股价值，溢价率为 %
CREATE TABLE IF NOT EXISTS cb_daily (
    code VARCHAR, date DATE, close DOUBLE, pure_value DOUBLE, conv_value DOUBLE,
    premium DOUBLE, pure_premium DOUBLE,
    PRIMARY KEY (code, date)
);

-- 可转债：当前快照（集思录强赎表，每次同步整表覆盖）
CREATE TABLE IF NOT EXISTS cb_live (
    code VARCHAR PRIMARY KEY, name VARCHAR, price DOUBLE, stock_code VARCHAR, stock_name VARCHAR,
    issue_size DOUBLE, size_left DOUBLE,      -- 亿元
    conv_start DATE, last_trade DATE, maturity_date DATE,
    conv_price DOUBLE, trigger_ratio DOUBLE, trigger_price DOUBLE, stock_price DOUBLE,
    redeem_price DOUBLE, count_text VARCHAR, redeem_status VARCHAR, redeem_clause VARCHAR
);

-- A+H 公司：A 股代码与 H 股代码（仅 A 股库使用）
CREATE TABLE IF NOT EXISTS ah_pair (
    code VARCHAR PRIMARY KEY, h_code VARCHAR, name VARCHAR
);

-- AH 溢价率因子用：同一公司在另一市场的不复权收盘价（A 股库存 H 股港元价，港股库存 A 股人民币价）
CREATE TABLE IF NOT EXISTS ah_price (
    code VARCHAR, date DATE, other_close DOUBLE,
    PRIMARY KEY (code, date)
);

-- 1 港元 = x 人民币（外管局中间价）
CREATE TABLE IF NOT EXISTS hkd_rate (
    date DATE PRIMARY KEY, hkdcny DOUBLE
);
