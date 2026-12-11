# Artifin Data Monitor

面向 `data.artifin.ai` 的金融数据状态监控看板、自动化拨测引擎与飞书异常告警服务，提供移动端优先的 H5 页面与单命令 CLI。

## 在线演示（H5）

- **公网 H5 看板**：[https://artifin-data-monitor.vercel.app](https://artifin-data-monitor.vercel.app)（Vercel 全栈部署，接入实时 `data.artifin.ai` 接口、**腾讯财经 + 东方财富 + 新浪财经三源共识基准比对**与飞书中文卡片告警）
- **健康检查接口**：[https://artifin-data-monitor.vercel.app/healthz](https://artifin-data-monitor.vercel.app/healthz)

## 监控能力

- 行情接口监控（`GET /internal/market/quote/{symbol}`、`/internal/market/realtime/cn/quote/{symbol}`、`/v1/datasets/cn_stock_call_auction/rows`）。
  - 稳定性与可用率统计（HTTP 状态码、P95 延迟、`CURRENT_PRICE_UNAVAILABLE` 错误检测）。
  - 防静默降级检测（交易时段回退到 `quote_type=delayed` 或 `eod`、非空 `fallback_reason` 或时间戳 `as_of` 停滞时标记降级）。
  - 盘前集合竞价与开盘价准确性校验（按标的逐个精准检索 `cn_stock_call_auction`，核对 `indicative_price`、正式 `open` 价与外部三基准源——腾讯财经 `qt.gtimg.cn` + 东方财富 `push2.eastmoney.com` + 新浪财经 `hq.sinajs.cn` 的相对偏差，并检测 `source_event_time` 是否在 `09:25:00` 前提前截断）。
  - 多时间点分窗巡检（覆盖 A 股集合竞价、开盘定格、盘中连续、收盘核对，以及港股与美股盘前盘中盘后时段）。
- 日线行情监控（`GET /internal/market/daily-bars/{symbol}`、`/v1/{cn|hk|us}/stock/{symbol}/daily`、`/internal/market/trade-calendar`）。
  - 近一个月交易日完整性审计（动态拉取官方交易日历，核对缺失交易日、`open` / `close` / `pe` / `pe_ttm` 完整率，区分停牌股与亏损股/ETF/指数的合理边界，并检查历史日期是否卡在 `finality=provisional`）。
  - 收盘后更新实时性测速（记录 T1 临时日线可见耗时与 T2 正式 `final` 日线落库耗时，对照市场 SLA 触发超时告警）。
- 平台状态聚合（`/healthz` 公开存活探针，配置 Key 后同步拉取 `/data-status` 与 `/internal/market/data-quality`）。
- 飞书机器人告警（状态机去重、冷却防刷屏、P1/P2 分级与恢复通知、全中文告警卡片与北京时间 `UTC+8` 标注、可选 HMAC-SHA256 签名，并在 H5 页面支持交互式卡片可视化预览与测试发送）。

## 边界问题与稳定性防护矩阵

针对三地市场实时行情、盘前竞价、日线归档及无人值守告警的边界情况，系统内置以下防护规则，兼顾 **“零漏报真实异常”** 与 **“零误报/零告警风暴”**：

| 维度 | 处理的边界场景 | 策略与结果 |
| :--- | :--- | :--- |
| 三源共识与云端故障转移 | 腾讯财经、东方财富或新浪财经任一源抖动/海外 IP 不可达（如 Vercel 云端访问东财受限），或港股免费源固定滞后 15 分钟 | `CompositeRefClient` 并发拉取三源：单源超时秒级无感切换；基于 `as_of` 自动优选最新源（本地港股用东财实时价，云端自动转腾讯+新浪双源），且多源共识机制抑制单基准异常误报 |
| 跨源时间戳对齐 | 港股备选源固定滞后 15 分钟、美股跨日盘外价格、或 Artifin 自身行情滞后 | 某外部源比 Artifin 落后超 120s 时自动跳过该源现价交叉比价（仍核对当日不变的 `open` 开盘价）；仅当全部定时基准源都领先超 180s 时判 `DEGRADED` |
| 集合竞价全量核对 | 无筛选批量查询 `limit=1000` 遗漏 `600519.SH`/`300750.SZ`；上游在 `09:24:55` 提前截断抓取 | 改为按标的参数并发检索并自动降级批量兜底；同时校验 `source_event_time` 是否早于 `09:25:00` 撮合定格并给出根因提示 |
| 静默降级精准识别 | `data.artifin.ai` 盘中 `quote_type=delayed` 但同时标注 `freshness_status=current` 且 `delay_minutes=0`、`as_of` 秒级新鲜 | 区分“已核验的实时快照”与“真滞后/无回执降级”；若上游声明 `freshness_status=stale/expired` 或无 `current` 且回退 `eod`，立刻判 `DEGRADED` |
| 盘前未成交与休市 | `09:15-09:25` 等盘前窗口返回 `fallback_reason=NO_TRADE_YET`，或午休/节假日非开市 | 盘前 `NO_TRADE_YET` 不误报现价/延迟异常，集合竞价独立走 09:20 后竞价准确率核对；动态读取 `/internal/market/trade-calendar` 过滤节假日 |
| 个股停牌隔离 | 标的处于 `suspended/halted` 状态或两源均无开盘价且 `price == prev_close` | 日线完整率豁免停牌日不计入缺失分子，盘中行情豁免缺开盘价与 `as_of` 停滞误报 |
| 资产类别估值边界 | ETF、指数、亏损/微利股（如 `03690.HK`、`TSLA`）无正值 PE；上游透传 `quality_flag=degraded` | 仅对 `equity_profitable` 强校验正数 `pe/pe_ttm`，对 `etf`/`index`/`equity_loss_possible` 仅强校验 OHLC，并直接透传上游 `quality_flag` 原值 |
| 物理不变量与除权跳变 | `NaN/Inf`、`low > high`、现价/开盘价越界 `[low, high]`、负成交量、单日 `>50%` 未经基准确认的极端跳变 | 物理不变量违背及单边极端跳变直接标 `FAILED`；拦截单位错乱或未复权脏数据 |
| 日线脏数据与冻结 | 同日重复行、未来交易日脏行、连续 `>=3` 天零成交价格冻结（疑似停牌漏标或数据卡死） | 自动识别重复行/冻结段（`DEGRADED`）与未来交易日（`FAILED`），防止整月统计被静默污染 |
| 冷启动/回补与写库时钟 | 无服务器冷启动时终态日线缺 `ingested_at`；次日回补覆盖历史 `ingested_at`；写入早于收盘 | 严禁在终态缺 `ingested_at` 时伪造 `checked_at`/`as_of`；`T2 >= 720m` 显式标注疑似次日回补，汇总仅基于最近已完成交易日评分 |
| 告警风暴熔断与重试 | 平台 `/healthz` 全局宕机引发 A/HK/US 子探针连环报错 | 触发单轮巡检熔断：仅发 1 条根因 `platform_status` P1 告警卡，抑制下级十余张连环卡；若飞书发送失败则保留旧状态并在下次立即重试 |
| 外部依赖降级可用 | 腾讯财经与东方财富同时不可达或交易日历接口偶发不可达 | 行情自动退回单源合法性/时间戳校验，日线按工作日回退推算并在摘要显式标注降级原因 |
| 无服务器读取与告警解耦 | Vercel `/tmp` 容器冷启动清空历史状态，手机每次打开看板都误把已有异常重推一遍飞书 | `GET /api/dashboard` 冷启动初始化与 H5「立即复测」均以 `notify=false` 静默留档，不刷屏推送；仅云端定时巡检（GitHub Actions `notify=true`）与手动「测试飞书」发送真实卡片 |
| 跨时区与无服务器安全 | 美股 EST/EDT 自动切换；Vercel `/tmp` 懒初始化与状态隔离 | 全程使用 `zoneinfo` 转换本地交易时间；Live 与 Demo 数据在 SQLite 严格隔离，开启 API Key 自动清空演示状态防止虚假恢复卡片 |

## 快速启动

### 1. 本地运行（后端 + H5 看板）

```bash
cp .env.example .env
# 在 .env 中填入 ARTI_DATA_API_KEY 与 FEISHU_WEBHOOK_URL（留空时自动进入演示模式，但 /healthz 与外部腾讯行情仍为实时实测）

python -m venv .venv
# Windows PowerShell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pip install --no-deps -e .

# 构建 H5 前端到静态目录
cd frontend
npm install
npm run build
cd ..
# 复制 frontend/dist 到 src/artifin_monitor/static（PowerShell）
Copy-Item -Recurse -Force frontend/dist/* src/artifin_monitor/static/

# 启动服务（默认 http://localhost:8000）
python -m artifin_monitor serve
```

### 2. CLI 实测与诊断命令

```bash
# 运行一次全量巡检并打印摘要（加 --json 输出结构化报告，加 --strict 在存在异常时返回非 0）
python -m artifin_monitor check --market CN

# 逐一诊断 data.artifin.ai 8 个核心接口与外部基准行情可达性
python -m artifin_monitor probe-live

# 预览或发送一张测试飞书告警卡片
python -m artifin_monitor test-feishu --dry-run
```

### 3. Docker 一键部署

```bash
cp .env.example .env
docker compose up -d --build
```

多阶段 `Dockerfile` 会自动编译 `frontend/` 并将静态 H5 资源打包进 FastAPI 容器，单端口 `8000` 同时提供 H5 页面与 `/api/*` 接口。

### 4. Vercel 全栈部署（H5 + FastAPI Serverless）

仓库根目录提供 [`vercel.json`](vercel.json) 与 [`api/index.py`](api/index.py)，可直接导入 Vercel（免费 Hobby 套餐即可，无需绑卡）：

- `vercel.json` 自动构建 `frontend/` Vite H5 前端，并将 `/api/*` 与 `/healthz` 重写到 `api/index.py`（SQLite 状态落盘在容器可写目录 `/tmp`）。
- 在 Vercel Project **Settings -> Environment Variables** 中注入 `ARTI_DATA_API_KEY`、`FEISHU_WEBHOOK_URL`、`DASHBOARD_PUBLIC_URL` 即可启用完整 Live + 飞书告警模式（`ENABLE_SCHEDULER=false`）。

### 5. 云端 24 小时无人值守巡检（GitHub Actions）

[`.github/workflows/monitor.yml`](.github/workflows/monitor.yml) 已配置工作日分时段自动巡检：

- `09:26 CST`：A 股集合竞价开盘核对
- `09:00–15:30 CST`（每 30 分钟）：A 股 / 港股实时行情与平台状态
- `16:35 CST`：A 股 / 港股收盘后日线 30 天完整性与 T1/T2 实时性审计
- 美股盘中（每 30 分钟）与美股收盘后日线审计

调度任务直接调用已部署的公网 `/api/probes/run` 接口，即使浏览器与个人电脑均处于关闭状态，异常仍会自动推送至飞书群。

### 6. Render 云端 H5 部署

仓库根目录已提供 [`render.yaml`](render.yaml) Blueprint，也可通过 Render Docker Web Service 部署：

- 在 Render 控制台连接本 GitHub 仓库（Web Service / Blueprint），自动按 `Dockerfile` 构建并监听 `/healthz` 健康检查。
- `ARTI_DATA_API_KEY`、`FEISHU_WEBHOOK_URL`、`DASHBOARD_PUBLIC_URL` 均通过 Render 环境变量安全注入，绝不提交进 Git 仓库。

## 架构与扩展方式

```text
src/artifin_monitor/
  config.py            环境变量与 YAML 边界加载
  models.py            领域契约模型（与 frontend/src/types.ts 对应）
  clients/             data.artifin.ai 异步客户端与腾讯公开行情基准客户端
  evaluators/          无副作用纯函数校验逻辑（行情、竞价、日线完整率、收盘实时性）
  probes/              BaseProbe 协议与 PROBE_REGISTRY 可插拔探针注册表
  alerts/              AlertStateMachine 状态机与飞书卡片签名推送
  storage/             SQLite WAL 持久化（巡检历史、告警状态、T1/T2 首次出现追踪）
  service.py           单飞锁调度、快照聚合与告警联动
  scheduler.py         分市场交易时段定时任务
  api.py / cli.py      FastAPI 接口与 CLI 入口
frontend/              React + TypeScript + Vite 移动端优先 H5 状态看板
config/monitors.yaml   市场、标的池、交易时段与阈值配置
```

新增标的或调整阈值只需编辑 `config/monitors.yaml`。新增其他数据表（如 T2 财报或 T4 资金流）只需在 `src/artifin_monitor/probes/` 中实现 `BaseProbe` 并在 `PROBE_REGISTRY` 注册。

## 运行测试

```bash
pytest -v
cd frontend && npx tsc --noEmit && npm run build
```
