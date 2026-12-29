# Factor Lab · A 股因子实验室

本地运行的 A 股量化因子系统：数据 ETL → 财报/分红提取 → 可视化/选股池 → 因子分析（IC/IR、分层）→ 因子回测。
覆盖全 A 股（含 2014 年以来退市股票），按历史成分股与历史 ST 状态回测，消除幸存者偏差。

## 快速开始

```bash
# 1. 后端依赖
uv venv                                # 首次：创建 .venv（已有则跳过）
uv pip install -r requirements.txt

# 2. 拉取数据（首次全 A 股约 1–1.5 小时；之后每日增量约 5–6 分钟：行情用全市场快照约 1 分钟 + 因子重建约 3 分钟）
python -m backend.cli etl --with-st     # 首次：含历史 ST、退市股股本、历史成分股
python -m backend.cli etl               # 日常：指数 + 行情增量 + 最近几期财报/分红 + 因子

# 3. 启动后端
python -m uvicorn backend.api.main:app --port 8000

# 4. 启动前端（开发模式）
cd frontend && npm install && npm run dev      # 打开 http://localhost:5173
#    或构建后由后端直接托管：npm run build，然后访问 http://localhost:8000
```

## 常用命令

| 命令 | 作用 |
|---|---|
| `python -m backend.cli etl` | 全流程：股票列表(首次) → 指数 → 行情(增量) → 财报/分红(补齐) → 因子 |
| `python -m backend.cli etl --with-st` | 同上，并更新历史 ST、退市股股本、历史成分股（较慢，建议每月一次） |
| `python -m backend.cli etl --refresh-stocks` | 同上，并强制刷新股票列表 / 当前成分股 |
| `python -m backend.cli etl --scope zz500,cyb50,kc50,watch` | 只更新部分股票的行情，可组合：`hs300` `zz500` `cyb50` `kc50` `core` `ah` `watch`（关注看板） |
| `python -m backend.cli focus` | 更新创业板50、科创50 当前名单（首次用 `cyb50`/`kc50` 前运行） |
| `python -m backend.cli hk` / `ah` | 港股全部数据（约 10 分钟）/ 只更新 A+H 公司的 H 股行情；都会重算 AH 溢价率 |
| `python -m backend.cli prices` | 仅增量更新行情（全 A 股，已退市且已有数据的跳过） |
| `python -m backend.cli finextra` | 补拉资产负债表/现金流量表字段（存货、应收、其他应付、经营现金流等，约 35 分钟），供财报页「指标分层」使用 |
| `python -m backend.cli staff` | 全 A 股员工人数（东方财富 F10，约 20 秒），供个股看板「经营水平（人均）」和选股器（A 股字段 `revenue_pc` / `op_profit_pc` / `net_profit_pc`，万元/人，及 `emp_num`；年报可用日起生效，也可用于公式和回测）；数据源只有最新一期，按最新年报年度存，建议每年年报季后跑一次 |
| `python -m backend.cli st` / `shares` / `members` / `dividends` | 历史 ST / 退市股流通股本 / 历史成分股 / 分红送配 |
| `python -m backend.cli financials --date 2024-12-31` | 下载指定报告期财报（可多次 `--date`） |
| `python -m backend.cli factors [--all]` | 仅重建因子表和情绪指数；`--all` 同时重建美股、港股（拉取新代码后若新增了因子，需运行一次） |
| `python -m backend.cli us` | 美股（标普500 + 纳斯达克100）：历史成分股、行情、财报、因子，写入 `data/us.duckdb`（首次约 25 分钟；`--codes V,MA` 只重取指定代码，`--full` 全部重取） |
| `python -m pytest tests` | 运行测试（使用临时数据库，不影响本地数据） |

## 数据源

| 数据 | 来源 | 说明 |
|---|---|---|
| 股票列表、证监会行业、沪深300/中证500 成分股 | Baostock | 免费，无需 token |
| 日线（不复权）、后复权因子、指数 | 新浪（经 AkShare） | 约 3 秒/只；停牌日无数据行 |
| 财报（营收/利润/费用/ROE/EPS/BPS…） | 东方财富（经 AkShare） | 按报告期一次拉全市场 |
| 分红送配（每股派息、预案/除息日） | 东方财富（经 AkShare） | 按报告期一次拉全市场 |
| 历史成分股（每月末快照）、历史 ST、退市股换手率 | Baostock | 较慢，按月更新即可 |

所有数据写入 `data/quant.duckdb`（DuckDB 单文件，约 4 GB）。该文件**不进 Git**（已在 `.gitignore` 中排除），
数据库快照存放在 Hugging Face **公开** Dataset 仓库 `zsm2245/quant_data`（教学演示用，任何人可下载）：

```bash
# 首次登录（需 Write 权限的 token：https://huggingface.co/settings/tokens）
python -c "from huggingface_hub import login; login()"

python scripts/hf_data.py download   # 从 HF 拉取数据库到 data/quant.duckdb（换机器时用，免去 1–1.5 小时的首次 ETL）
python scripts/hf_data.py upload     # 把本地数据库快照上传到 HF
```

上传前需关闭所有连接该数据库的程序（后端 uvicorn、Jupyter、VS Code 的 DuckDB 插件等），
Windows 下 DuckDB 打开文件时会加独占锁，否则上传会报 `Permission denied`。
也可以不下载快照，直接按「快速开始」运行 ETL 重建。

## 关键设计

- **防未来函数**：财报按 `effective_date = min(公告日, 法定披露截止日)` 对齐。东方财富给的是"最新公告日"，
  报告被更正时会晚于原始披露，因此用截止日兜底。
- **PE/PB 由财报自行计算**：`PE = 后复权价 / (TTM EPS × 财报可用日的复权因子)`，送转股前后不会跳变。
- **回测**：信号日收盘打分 → 次日开盘调仓；停牌不可交易、一字跌停不可卖、一字涨停不可买；
  佣金万 2.5 + 滑点 + 印花税（2023-08-28 起 0.05%）。股票池规则在每个信号日按当时数据动态筛选。
- **股票池**：全 A 股 / 沪深300 / 中证500 / 300+500 均按**信号日当时**的成分股（每月末快照）；ST 按历史逐日状态；
  退市股在最后交易日后按最后价格卖出。
- **分红因子**：股息率(TTM) = 过去 365 天已除息的每股现金分红（后复权口径）/ 后复权价；
  年度现金分红率 = 当年各期每股现金分红合计 / 年报 EPS，年报与分红预案都公告后才可用。
- **公式因子**：在「公式因子」页用表达式组合因子，如 `rank(ep) + rank(roe_ann)`、
  `(dividend_yield > 3) and (roe_ann > 10)`；支持四则运算、比较、and/or/not、where、rank/zscore/行业内排名等。
  表达式经 AST 白名单校验，不执行任意代码。
- **因子看板**：默认每期等权买分数最高的 20 只（可改 10/30，日均成交额 ≥0.5 亿），按扣成本年化排序；按收盘价估算，选定后用回测确认。
- **单因子页**：「分组股票」列出任一调仓日 G1–GN 的股票、因子值和下期收益（G1 最差，GN 最好）；「修改因子」可按权重组合或写公式，先试算，
  保存后成为公式因子，内置因子不会被改动。
- **只要前 N 只**：公式里用 `top(dividend_yield, 10)`、`bottom(ah_premium, 5)`（选中为 1，否则为 0），作选股器或回测的过滤公式；
  回测也可直接把持仓数量设为 5 或 10；单因子页另给出“只买前 5 / 10 / 20 只”的历史表现和名单。
- **因子分析**：Rank IC / ICIR / t 值、N 分组分层回测（多空、单调性、换手）、IC 衰减、因子相关性矩阵，可行业/市值中性化。
- **市场指标与融合指标**：总览页可查看情绪各分项、成交额、换手中位数、大涨/大跌家数，以及
  **近一周成交额前 5% 个股占总成交额比例**（每只股票近 5 个交易日成交额合计，全市场排名前 5% 的占比，衡量资金集中/拥挤）。
  可用时间序列公式融合，如 `ts_rank(amt_top5, 250) * 0.5 + ts_rank(turnover_med, 250) * 0.5`
  （函数：ma / ema / ts_rank / ts_zscore / ts_max / ts_min / ts_std / diff / lag / pct_change / where）。
  市场字段也以 `mkt_` 前缀注入个股截面，可在选股/回测公式中择时，如 `where(mkt_amt_top5 < 40, rank(ep), 1 / 0)`。
- **时间窗口**：总览、回测、策略对比、因子分析的图表都支持 3 月～全部及自定义区间；净值类曲线按窗口起点重新归一。
- **市场情绪指数**：上涨家数占比、站上 20 日均线比例、60 日新高/新低比、成交活跃度分位、指数偏离 125 日均线的分位、
  恐慌指数偏离 50 日均线的分位（反向），六项等权合成 0–100。恐慌指数美股用 VIX（CBOE），A 股用 50ETF 期权 QVIX（optbbs）；
  QVIX 缺失的日期改用沪深300 实际波动率（指数加权，半衰期 10 日）。只更新这部分：`python -m backend.cli vix`。

## 已知限制

- 2014 年以前退市的股票不在范围内；北交所股票未纳入。
- 历史 ST 来自 baostock，最近一次 `st` 任务之后的日期退回按当前名称判断。
- 分红数据按报告期归属年度；个别"一年多次分红 + 送转"的情况每股口径可能有偏差。
- 东方财富利润表不含研发费用；ROE 为报告期累计值按季度年化。

## 美股（标普500 + 纳斯达克100）

侧栏切换「A 股 / 美股」，各页面共用。前端用请求头 `X-Market: us` 让后端改读 `data/us.duckdb`。

- 成分股变动来自 [fja05680/sp500](https://github.com/fja05680/sp500) 和 [jmccarrell/n100tickers](https://github.com/jmccarrell/n100tickers)，行情来自新浪，财报与行业来自东方财富。
- 股票池可选两个指数合并、标普500、纳斯达克100 或当前成分；基准可选标普500、纳斯达克100。Beta 和市场情绪以标普500 为准。
- 公司改代码前后的行情按改名日期拼接（如 FB → META）；少数旧代码在新浪已取不到，这些公司只有改名后的行情（如 BKNG、RTX、SPGI）。
- 银行、保险没有毛利率；东方财富把部分地产、资管公司归在保险类报表里，同样没有毛利率。
- 财季归到最近的自然季末，流量科目按自然年累计；EPS 为当前股本口径。
- 部分退市公司取不到行情或财报（标普500：2015 年成分股约 89% 有行情、68% 有 PB，2020 年 98% / 81%，当前 100% / 93%），存在幸存者偏差。
- 市值 = 股价 × (净利润 / 摊薄 EPS)，为估算值；非美元报告的公司（人民币、欧元、卢布）按外管局中间价折成美元：流量科目用期间均值，时点科目用期末值；同比、ROE 等比率按报告币种计算。PDD、JD、NTES、BIDU、TCOM 的每股数据按 ADS 比例换算。
- 指标分层只有「利润收入增速差」可算，其余四项缺其他应付款、应交税费等科目。
- 分拆（如 eBay 分拆 PayPal）未做复权；数据源漏记的拆股在 `backend/etl/us.py` 中手工修正。
- 基准为价格指数（不含股息）。

## 港股与 AH 溢价率

- **范围**：中证港股通综合（930930）成分 + 全部 A+H 公司，写入 `data/hk.duckdb`；其中标出中证港股通中国100（930957）。
  恒生综合指数（HSCI）的完整名单是收费数据，官网只公开前 10 大，故用前者代替。
- **来源**：成分与港股通中国100 指数为中证官网，行情和恒生指数为新浪，财报、行业、A/H 代码对应为东方财富，汇率为外管局中间价。
- **AH 溢价率** `ah_premium` = A 股价 ÷（H 股价 × 汇率）− 1（%，不复权价）。A 股、港股的选股、因子分析、回测和公式都能用；
  默认方向在 A 股为越低越好，在港股为越高越好。A 股库中的名单也可作股票池「A+H 公司」。
- **估值口径**：市值 = H 股价 × 总股本（含 A 股），PE、PB 用 TTM 净利润和净资产总额计算，不用数据源的 EPS（拆股口径混用）。
- **局限**：只有当前名单，没有历史成分和已退市公司，历史回测和因子分析有幸存者偏差；数据源没有公告日，年报按报告期后 92 天、
  其余按 62 天可用；没有资产负债表和费用明细。

## 关注看板与公司笔记

A 股、美股各自显示，数据都存在 `data/user.db`（SQLite，不进 Git）。它与行情库分开，重建或下载行情库不会影响它；
**`hf_data.py` 不会上传这个文件，换机器时需自行复制。**

- **关注**：在个股看板、选股器或关注看板里添加，可自定义标签。
- **四象限**：横轴估值（便宜 / 贵），纵轴生意模式（坏 / 好），以 50 分为界。两个分数先自动计算，可手动覆盖；口径见 `backend/watch_board.py` 顶部说明。
- **笔记**：自动记录创建和修改时间；「公司笔记」页按关键字（正文、公司名、代码、标签）和日期查找。

## 性能与分工

| 工具 | 用在哪里 |
|---|---|
| DuckDB | 存储、筛选取数、关联，以及用一条 SQL 生成因子宽表 |
| Polars | 数据取到内存后的大表计算（几十万行以上），目前用于指标分层的逐月取最新财报 |
| pandas / numpy | 小表、回归、回测逐日模拟、对接 AkShare |

- **数据库连接**：读查询共用一个只读连接，空闲 5 秒自动释放；写入时单独打开。命令行更新可以和网站同时运行。
  其他程序（Jupyter、VS Code 插件）打开数据库仍会占用文件，更新前请关闭。取数统一用 `query_df` / `connect`，不要自己 `duckdb.connect`。
- **小数精度**：因子列存 32 位（约 7 位有效数字），价格、收益率、成交额为 64 位；`query_df` 会转回 64 位再返回。
- **缓存**：ST、可转债、指标分层按所用的表是否更新来判断（`data_version`），无关写入不会触发重算。
- **分析结果**：因子看板、单因子、相关性、诊断、归因和指标分层的结果存 `data/cache.db`，重启后直接显示；数据更新后先显示上次结果，
  同时后台重算。删掉该文件只会导致重新计算。修改计算代码后旧结果自动作废。
- **数据库瘦身**：反复重建表会留下空闲空间，可用 `COPY FROM DATABASE` 写入新文件来回收。

## 目录

```
backend/
  etl/          数据源适配（baostock_src / sina_src / akshare_src）与编排 pipeline
  factors/      因子宽表 factor_daily + 市场情绪 market_sentiment
  backtest/     回测引擎 engine + 股票池/中性化/价格面板 universe + 绩效指标 metrics
  analysis.py   因子分析（IC/IR、分层、相关性、看板）
  formula.py    公式因子（安全表达式解析与截面求值）
  screener.py   选股规则
  user_store.py 关注列表与笔记的存取（data/user.db）；watch_board.py 四象限打分与笔记检索
  api/main.py   FastAPI；api/user.py 关注与笔记接口
  cli.py        命令行
scripts/
  hf_data.py    数据库快照与 Hugging Face 同步（upload / download）
data/           quant.duckdb、us.duckdb、hk.duckdb、user.db（均不进 Git）
frontend/       React + Vite + Tailwind + ECharts
tests/          合成数据测试
```

## ST 看板（仅 A 股）

```bash
python -m backend.cli stinfo   # 当前 ST 股的扣非、审计意见、公告标题 + 退市股历史财报，约 8 分钟
```

先更新行情再运行。页面口径与局限见 `backend/st_board.py` 顶部说明。

公告原文摘录来自东方财富公告正文接口，请求过快会被限流；`stinfo` 中途停下时稍后重跑即可，已摘录的会跳过。关注股提醒只在打开 ST 看板页时检查。

## 可转债看板（仅 A 股）

`python -m backend.cli cb` 抓取可转债数据：发行列表和基本信息、2017 年以来每只转债（含已退市）的日频价格与估值、当前强赎状态。
首次约一小时（逐只请求，已退市的只抓一次）；之后只刷新在市转债，几分钟。连续失败会停下，稍后重跑续抓。
页面「可转债」给出双低、低价、低溢价进攻、债底保护四种选券规则的当前入选名单，以及同一规则 2017 年以来的月度回测（只含价格涨跌）。

可转债研究数据，集思录：https://www.jisilu.cn/web/data/cb/list

