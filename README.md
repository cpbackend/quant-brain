# quant-brain · 黄金 + 加密货币 量化研究大脑

一套**零绑卡、零成本**跑起来的量化研究自动化系统：每天自动拉取**现货黄金（GC=F 期货代理）+ 12 个加密货币 USDT 现货**的日线（+4 小时辅助）数据 → 计算多因子（动量/趋势/反转/波动/流动性/资金费率）→ RankIC / 分层 / 多空回测 + 轮动与黄金趋势策略回测 → 写入**共享记忆库**（SQLite / 云端 D1）→ 用大模型或规则模板生成**每日简报**（Markdown + 自包含 HTML + 图表）→ 可选推送到 Telegram / 飞书。

> 运行环境完全免费：**GitHub Actions** 负责定时跑脚本（公开仓库不限分钟数、无需绑卡），**Cloudflare Workers + D1**（可选，免费 10 万请求/天、无需绑卡）负责把记忆库和日报放到公网给任意设备查询。本机 Windows 也可以直接跑。
> 本系统**只做研究**（因子分析、回测、信号），不接实盘交易。

---

## 1. 它每天产出什么

- `reports/daily/YYYY-MM-DD.md` / `.html`：**每日量化日报**（HTML 自包含图片，双击即可看）。
  - 一、今日综述（LLM 或规则模板）：市场概况、因子表现、策略与信号、风险提示
  - 二、市场快照（13 个标的的最新价、日涨跌、20 期涨跌、年化波动）
  - 三、加密货币日线多因子（13 个因子：RankIC / ICIR / IC 胜率 / t 值 / 多空年化、夏普、回撤、换手）
  - 四、加密货币策略回测（动量轮动 Top3、最优因子轮动、多空组合、BTC 买入持有、等权基准）
  - 五、4 小时周期辅助验证（ICIR 绝对值前 6）
  - 六、黄金时序因子 + 经典趋势策略（收盘>MA20、MA20>MA60 且收盘>MA20、20 期动量>0）+ 买入持有基准
  - 七、最新信号（20 期动量最强 Top3 + 全部币种因子值）
  - 八、共享记忆库写入记录
  - 九、数据来源与口径说明
- `reports/latest.md` / `latest.html`：最新一期副本。
- `memory/quant_brain.sqlite`：**共享记忆库**（每次运行的因子统计、回测、数据集、文字结论、日报全文）。
- `exports/d1_ingest.json`：给 Cloudflare Worker 推送的载荷。

## 2. 目录结构

```
quant-brain/
├── qbrain/
│   ├── config.py      # 配置：标的池、起点、费用、分组数、路径
│   ├── data.py        # 数据层：Binance(主)/binance.vision/Bybit 兜底 K 线；资金费率(币安/Bybit)；Yahoo GC=F / PAXG 兜底；CSV 缓存 6h
│   ├── factors.py     # 13 个因子（含方向说明）
│   ├── analysis.py    # RankIC、IC 统计、分层、多空、单资产时序评价、轮动/趋势权重
│   ├── backtest.py    # 向量化回测、换手手续费、绩效指标
│   ├── memory.py      # SQLite 共享记忆库（与 D1 同结构）
│   ├── llm.py         # 可插拔大模型叙事（OpenAI 兼容 /chat/completions）
│   ├── report.py      # 图表 + Markdown/HTML 渲染 + 规则模板叙事
│   ├── notify.py      # Telegram / 飞书 webhook 推送（可选）
│   ├── pipeline.py    # 每日主流程编排
│   └── __main__.py    # CLI：python -m qbrain run / memory …
├── scripts/
│   ├── run_daily.py   # 本地/服务器运行入口
│   └── export_d1.py   # 导出记忆库到 Worker/D1（可 --push）
├── worker/            # Cloudflare Worker + D1（读取 API + 令牌写入入口）
│   ├── src/index.js   ├── schema.sql   ├── wrangler.toml   └── package.json
├── .github/workflows/daily.yml   # GitHub Actions 每日定时任务
├── reports/           # 日报（daily/ + latest.* + daily/assets/*.png）
├── memory/            # quant_brain.sqlite
├── exports/           # d1_ingest.json
├── data/cache/        # 本地缓存（已 gitignore）
├── requirements.txt   ├── run_daily.cmd   ├── .gitignore   └── README.md
```

## 3. 本机快速开始（Windows / macOS / Linux 通用）

```powershell
cd quant-brain
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 本机在中国大陆通常需要代理（Clash 默认 7877 端口）；境外直连可不设
$env:HTTP_PROXY='http://127.0.0.1:7877'; $env:HTTPS_PROXY='http://127.0.0.1:7877'
$env:PYTHONIOENCODING='utf-8'

# 第一次会全量拉数据（约 2~4 分钟），之后 6 小时内走缓存（几秒钟）
.\.venv\Scripts\python.exe -m qbrain run
```

Windows 也可以直接双击 `run_daily.cmd`（先 `set QBRAIN_PROXY=http://127.0.0.1:7877` 再运行）。

常用命令：

| 命令 | 作用 |
|---|---|
| `python -m qbrain run` | 跑每日流程（缓存 6 小时内有效） |
| `python -m qbrain run --refresh` | 强制刷新数据后运行 |
| `python -m qbrain run --no-4h` | 跳过 4 小时分析（更快） |
| `python -m qbrain run --no-llm` | 不调用大模型，强制规则模板 |
| `python -m qbrain memory list [--kind daily_summary] [--limit 20]` | 列出最近记忆 |
| `python -m qbrain memory search 以太坊` | 关键词搜索记忆（标题/正文/标签） |
| `python -m qbrain memory show 12` | 查看某条记忆全文 |
| `python -m qbrain memory stats` | 记忆库各表行数 + 最近运行 |
| `python -m qbrain memory latest [--full]` | 最新报告摘要（--full 带全文） |
| `python scripts/export_d1.py [--push URL --token TOKEN]` | 导出 / 推送记忆库到 Worker |

## 4. 配置（`qbrain/config.py`）

| 配置项 | 默认值 | 说明 |
|---|---|---|
| `crypto_symbols` | 12 个：BTC ETH SOL XRP BNB DOGE ADA AVAX LINK LTC DOT TRX（USDT 现货） | 加密货币标的池 |
| `crypto_daily_start` | `2019-01-01` | 日线起点 |
| `crypto_4h_start` | `2024-01-01` | 4 小时线起点 |
| `funding_start` | `2022-01-01` | 永续资金费率起点 |
| `gold_symbol` | `GC=F` | Yahoo 黄金期货（现货 XAU/USD 的公开代理） |
| `gold_spot_proxy_symbol` | `PAXGUSDT` | 黄金数据兜底（币安现货黄金代币） |
| `fee_bps` | `10` | 单边手续费 0.1%（策略回测用）；因子多空为不计费口径 |
| `n_long` | `3` | 轮动策略持有币数 |
| `n_groups` | `5` | 分层组数 |
| `cache_ttl_hours` | `6` | 数据缓存有效期 |

**13 个因子**（`factors.py`，方向已按 `direction` 调整为“数值越大越看多”）：
`mom_5 / mom_20 / mom_60`（动量）、`mom_sharpe_20`（风险调整动量）、`breakout_20`、`ma_gap_20`（趋势）、`reversal_1`、`rsi_14`（反转，-1）、`vol_20`（-1）、`vol_ratio_20_60`（-1）、`hl_range_20`（-1）、`liq_trend`（流动性）、`funding_7d`（资金费率情绪，-1）。

**口径要点**：所有信号“t 期收盘产生 → t+1 期生效”；策略回测成本 = `Σ|Δw| × fee_bps`；因子多空为**不计费的纯因子检验**（日再平衡、算术年化 = 日均 × 期数，只统计有效币种 ≥10 的交易日）；黄金按每年 252 个交易日年化，加密货币按 365（4h 按 365×6）。未收盘的当期 K 线会被自动截掉。

## 5. GitHub Actions 免费定时任务部署

1. 在 GitHub 新建仓库（建议 **Public**，Actions 分钟数不限；Private 每月 2000 分钟，本流程约 2~3 分钟/天也够）。
2. 把本目录推到仓库（`.venv`、`data/cache` 已被 `.gitignore` 忽略）。
3. 仓库 **Settings → Actions → General → Workflow permissions** 选 **Read and write permissions**（工作流要把日报和记忆库提交回仓库）。
4. 在 **Settings → Secrets and variables → Actions** 按需配置（都可留空）：

| 类型 | 名称 | 用途 |
|---|---|---|
| Variable | `LLM_BASE_URL` | OpenAI 兼容网关地址（如 `https://api.openai.com/v1`），不配则用规则模板 |
| Variable | `LLM_MODEL` | 模型名，如 `gpt-4o-mini` |
| Secret | `LLM_API_KEY` | 对应密钥 |
| Secret | `TELEGRAM_BOT_TOKEN` / `TELEGRAM_CHAT_ID` | 每日推送到 Telegram |
| Secret | `FEISHU_WEBHOOK` | 每日推送到飞书群机器人 |
| Variable | `QBRAIN_WORKER_URL` | 你的 Worker 地址（`https://quant-brain.xxx.workers.dev`），不配则跳过推送 |
| Secret | `QBRAIN_INGEST_TOKEN` | Worker 的写入令牌（与 `wrangler secret put INGEST_TOKEN` 一致） |

5. 工作流 `.github/workflows/daily.yml` 每天 **UTC 23:40（北京时间 07:40）** 运行，也可在 Actions 页面 `workflow_dispatch` 手动触发。它会：装 Noto 中文字体 → `pip install` → `python -m qbrain run --refresh` → `export_d1.py` → 把 `reports/ memory/ exports/` 提交回仓库 → （若配置了 Worker）推送记忆库到 D1。
6. 手机/浏览器看报告：直接打开仓库里的 `reports/daily/YYYY-MM-DD.html`（或用 Worker `/api/latest`）。

> 免费模型备选（想用大模型点评但不想花钱时）：Cloudflare Workers AI（每天 10,000 Neurons 免费，不绑卡）、Google AI Studio Gemini 免费额度、OpenRouter 免费模型。把对应网关的 `LLM_*` 填进 Secrets 即可；第三方共享中转 key 不要用于生产。

## 6. Cloudflare Worker + D1 部署（可选，把记忆库搬上云）

免费版每天 10 万次请求、D1 免费额度 5GB 存储 + 每日 10 万行读 / 10 万行写，个人使用绰绰有余，且**不需要绑定信用卡**。

> **✅ 部署状态（2026-12-29 已完成）**
> - Worker 地址：`https://quant-brain.cpbackend.workers.dev`（`/api/latest`、`/api/memories`、`/api/factors`、`/api/signals` 等接口已实测可用；无令牌写入返回 401）
> - D1 数据库：`quant-brain`，ID `e12be926-e415-4188-92c5-54452cfd0d39`，区域 EEUR（已写入 `worker/wrangler.toml`，5 张表已建好）
> - 写入令牌 `INGEST_TOKEN` 已通过 `wrangler secret put` 写入 Worker；本地副本在 `worker/.dev.vars`（已 gitignore，勿提交）
> - 首次推送已完成：run `20261228T153529Z`（memories 2 / factor_stats 38 / backtests 10，共 52 条语句）
> - 以后本机重新推送：`.\.venv\Scripts\python.exe scripts\export_d1.py --push https://quant-brain.cpbackend.workers.dev --token <INGEST_TOKEN>`
> - 重新部署 Worker（需先在 `worker/` 目录 `npx wrangler login` 或设 `CLOUDFLARE_API_TOKEN`）：`npx wrangler deploy`

> **✅ GitHub Actions 自动化（2026-12-29 已上线并验证）**
> - 仓库：`https://github.com/cpbackend/quant-brain`（Public；授权登录的 GitHub 账号为 `cpbackend`）
> - 仓库 Secret `QBRAIN_INGEST_TOKEN`（= Worker `INGEST_TOKEN`）与 Variable `QBRAIN_WORKER_URL = https://quant-brain.cpbackend.workers.dev` 已配置好
> - 定时：每天 UTC 23:40（北京时间 07:40），`workflow_dispatch` 可手动触发
> - 首次手动触发验证成功（Actions run 52479823129，2026-12-29 16:16）：自动生成 2026-12-29 日报并提交 `chore: daily report 2026-12-29`，同时推送 D1（run `20261229T081601Z`）

```bash
# 1) 安装 wrangler 并登录（会打开浏览器授权你的 Cloudflare 账号）
cd worker
npm install
npx wrangler login

# 2) 创建 D1 数据库，把输出的 database_id 填进 wrangler.toml
npx wrangler d1 create quant-brain

# 3) 初始化表结构
npx wrangler d1 execute quant-brain --remote --file=schema.sql

# 4) 设置写入令牌（自己生成一串随机字符，同时填到 GitHub Secret QBRAIN_INGEST_TOKEN）
npx wrangler secret put INGEST_TOKEN

# 5) 部署，得到 https://quant-brain.<你的子域>.workers.dev
npx wrangler deploy
```

推送数据（两种方式任选）：

```bash
# 本地推送
python scripts/export_d1.py --push https://quant-brain.xxx.workers.dev --token <INGEST_TOKEN>
# 或者：在 GitHub 配好 QBRAIN_WORKER_URL / QBRAIN_INGEST_TOKEN 后由 Actions 每天自动推
```

云端接口（全部只读公开，写入仅 `/api/ingest` 需 Bearer 令牌）：

| 接口 | 说明 |
|---|---|
| `GET /api/latest?full=1` | 最新日报（full=1 带全文） |
| `GET /api/reports?limit=7` | 最近日报列表 |
| `GET /api/memories?q=以太坊&kind=daily_summary&limit=10` | 搜索记忆 |
| `GET /api/memory?id=12` | 单条记忆全文 |
| `GET /api/runs?limit=5` | 最近运行 |
| `GET /api/factors?market=crypto_daily` | 最新运行的因子统计 |
| `GET /api/backtests?market=gold_daily` | 最新运行的回测 |
| `GET /api/signals` | 最新信号（JSON） |
| `POST /api/ingest` | 写入（`Authorization: Bearer <INGEST_TOKEN>`） |

## 7. 可插拔大模型（可选）

设置三个环境变量即可，任何 OpenAI 兼容网关都行：

```
LLM_BASE_URL=https://api.openai.com/v1
LLM_API_KEY=sk-...
LLM_MODEL=gpt-4o-mini
```

`qbrain/llm.py` 调用 `{LLM_BASE_URL}/chat/completions`，把当日快照/因子/策略/信号整理成紧凑简报让它写 4 段点评；**调用失败或未配置时自动退回规则模板**，日报照常生成。

## 8. 常见问题

- **本机拉不到 Binance / Yahoo**：开代理并设 `HTTP_PROXY/HTTPS_PROXY`（Clash 默认 `http://127.0.0.1:7877`）；或者直接交给 GitHub Actions（海外 IP 直连）。
- **GitHub Actions 上 Binance 451**：工作流在美国节点，`data.py` 会依次尝试 `api.binance.com` → `data-api.binance.vision`（官方只读镜像）→ Bybit。
- **Yahoo 间歇性 429 / 无数据**：黄金自动退回 PAXG/USDT（币安现货黄金代币，价格与金价高度贴合）。
- **某天没跑成功**：Actions 会显示日志；也可手动 `workflow_dispatch` 重跑。缓存缺失时自动重新拉取全量数据。
- **回测收益是否真实可复制**：不等于。标的池是“活到 2026 年的主流币”，存在幸存者偏差；手续费未含滑点、资金费率持仓成本与容量限制。所有指标仅用于研究。

## 9. 后续可扩展（未包含）

- 实盘下单 / 交易所签名（按用户要求先不做）；
- 上金所 Au99.99、Dukascopy 现货黄金 tick 数据源；
- 宏观因子（DXY、美债实际利率）、链上数据；
- Worker 端增加定时任务 / Web UI 看板。