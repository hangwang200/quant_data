-- 美股专用表（仅建在 us.duckdb）。通用表见 schema.sql。
-- 复权信息（新浪 qfq-factor）：date 起生效。当前股本口径价格 = 不复权价 * split_f；
-- div_adj 为累计现金分红调整（当前股本口径，越早越负），相邻两行之差即该除息日的每股分红
CREATE TABLE IF NOT EXISTS us_adj (
    code    VARCHAR,
    date    DATE,
    split_f DOUBLE,
    div_adj DOUBLE,
    PRIMARY KEY (code, date)
);

-- 单季度财报（东方财富）。eps 为 notice_date 当时的股本口径，计算因子时换算到当前口径
CREATE TABLE IF NOT EXISTS us_fin (
    code           VARCHAR,
    report_date    DATE,
    notice_date    DATE,
    effective_date DATE,     -- min(公告日, 报告期 + 75 天)
    revenue        DOUBLE,
    net_profit     DOUBLE,
    eps            DOUBLE,
    gross_margin   DOUBLE,
    equity         DOUBLE,   -- 归母股东权益
    currency       VARCHAR,
    PRIMARY KEY (code, report_date)
);

-- 单季利润表 / 现金流量表与期末资产负债表原始科目（东方财富）
CREATE TABLE IF NOT EXISTS us_stmt (
    code        VARCHAR,
    kind        VARCHAR,   -- income / cashflow / balance
    report_date DATE,
    item        VARCHAR,
    amount      DOUBLE,
    PRIMARY KEY (code, kind, report_date, item)
);

-- 汇率：1 单位外币 = usd 美元（外管局人民币中间价折算）
CREATE TABLE IF NOT EXISTS fx_rate (
    currency VARCHAR,
    date     DATE,
    usd      DOUBLE,
    PRIMARY KEY (currency, date)
);

-- 每个财报期的换算口径，由 build_tables 重建：eps_cur 为每当前 ADS（股）的报告币种 EPS；
-- avg_rate 用于流量科目（期间均值），end_rate 用于时点科目（期末值）
CREATE TABLE IF NOT EXISTS us_conv (
    code        VARCHAR,
    report_date DATE,
    eps_cur     DOUBLE,
    avg_rate    DOUBLE,
    end_rate    DOUBLE,
    PRIMARY KEY (code, report_date)
);

-- 已请求过财报的公司，用于增量更新（东方财富没有数据的退市公司也记，避免每次重试）
CREATE TABLE IF NOT EXISTS us_fin_check (
    code    VARCHAR PRIMARY KEY,
    checked DATE
);

ALTER TABLE financial_report ADD COLUMN IF NOT EXISTS rd_exp DOUBLE;  -- 研发费用
