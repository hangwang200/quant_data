from pathlib import Path
import os

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DATA_DIR.mkdir(exist_ok=True)
DB_PATH = Path(os.environ.get("QUANT_DB", DATA_DIR / "quant.duckdb"))

# 美股（纳斯达克100）单独一个库，不与 A 股数据混放
US_DB_PATH = Path(os.environ.get("QUANT_US_DB", DATA_DIR / "us.duckdb"))

# 港股（中证港股通综合 + 全部 A+H 公司）单独一个库
HK_DB_PATH = Path(os.environ.get("QUANT_HK_DB", DATA_DIR / "hk.duckdb"))

# 关注列表与公司笔记（SQLite）：用户录入的内容，不随行情库重建或下载而覆盖
USER_DB_PATH = Path(os.environ.get("QUANT_USER_DB", DATA_DIR / "user.db"))

# 分析结果缓存（SQLite），删掉只会导致重新计算
CACHE_DB_PATH = Path(os.environ.get("QUANT_CACHE_DB", DATA_DIR / "cache.db"))

# 行情起始日：回测从 2015 开始，多留一年用于计算 120 日动量等回看因子
PRICE_START = "2014-01-01"
FIN_START_YEAR = 2013

BENCHMARKS = {
    "sh.000300": "沪深300",
    "sh.000905": "中证500",
    "sz.399006": "创业板指",
    "sh.000688": "科创50",
    "sh.000001": "上证指数",
}

# 市场总览展示的 A 股指数：大盘、中盘、创业板、科创板各一个，不放和沪深300 大量重叠的上证指数
OVERVIEW_INDEXES = ["sh.000300", "sh.000905", "sz.399006", "sh.000688"]

ETL_WORKERS = int(os.environ.get("QUANT_ETL_WORKERS", "4"))
