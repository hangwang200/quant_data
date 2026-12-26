-- 港股专用表（仅建在 hk.duckdb）。通用表见 schema.sql。
-- 复权信息，含义同美股 us_adj：当前股本口径价格 = 不复权价 * split_f；div_adj 相邻两行之差即除息日的每股分红（港元）
CREATE TABLE IF NOT EXISTS hk_adj (
    code VARCHAR, date DATE, split_f DOUBLE, div_adj DOUBLE,
    PRIMARY KEY (code, date)
);

-- 东方财富主要指标原始值。金额一律为人民币（数据源的 CURRENCY 字段不准）；bps 按"现在的总股本"折算，
-- 当时的实际股本 = op_income / per_oi。kind: 001 年报 / 002 中报 / 003 一季报 / 004 三季报（按公司财年）
CREATE TABLE IF NOT EXISTS hk_fin (
    code VARCHAR, report_date DATE, kind VARCHAR, op_income DOUBLE, per_oi DOUBLE, net_profit DOUBLE, eps DOUBLE,
    bps DOUBLE, gross_margin DOUBLE, revenue_yoy DOUBLE, net_profit_yoy DOUBLE, roe DOUBLE, roe_ann DOUBLE, ocf_ps DOUBLE,
    PRIMARY KEY (code, report_date)
);

-- 由 hk_fin 推算、供因子使用的港元口径（build_tables 重建）
CREATE TABLE IF NOT EXISTS hk_val (
    code VARCHAR, report_date DATE, effective_date DATE, shares DOUBLE, np_ttm DOUBLE, equity DOUBLE,
    PRIMARY KEY (code, report_date)
);

ALTER TABLE financial_report ADD COLUMN IF NOT EXISTS is_annual BOOLEAN;  -- 港股财年不都在 12 月结束
