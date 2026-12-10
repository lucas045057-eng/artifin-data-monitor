# Artifin Data Monitor

面向 `data.artifin.ai` 的金融数据状态监控看板、自动化拨测引擎与飞书异常告警服务，提供移动端优先的 H5 页面与单命令 CLI。

## 在线演示（H5）

- **公网 H5 看板**：[https://artifin-data-monitor.vercel.app](https://artifin-data-monitor.vercel.app)（Vercel 全栈部署，接入实时 `data.artifin.ai` 接口、腾讯财经基准比对与飞书中文卡片告警）
- **健康检查接口**：[https://artifin-data-monitor.vercel.app/healthz](https://artifin-data-monitor.vercel.app/healthz)

## 监控能力

- 行情接口监控（`GET /internal/market/quote/{symbol}`、`/internal/market/realtime/cn/quote/{symbol}`、`/v1/datasets/cn_stock_call_auction/rows`）。
  - 稳定性与可用率统计（HTTP 状态码、P95 延迟、`CURRENT_PRICE_UNAVAILABLE` 错误检测）。
  - 防静默降级检测（交易时段回退到 `quote_type=delayed` 或 `eod`、非空 `fallback_reason` 或时间戳 `as_of` 停滞时标记降级）。
  - 盘前集合竞价与开盘价准确性校验（核对 `cn_stock_call_auction.indicative_price`、正式 `open` 价与外部公开行情基准源腾讯财经 `qt.gtimg.cn` 的相对偏差）。
  - 多时间点分窗巡检（覆盖 A 股集合竞价、开盘定格、盘中连续、收盘核对，以及港股与美股盘前盘中盘后时段）。
- 日线行情监控（`GET /internal/market/daily-bars/{symbol}`、`/v1/{cn|hk|us}/stock/{symbol}/daily`、`/internal/market/trade-calendar`）。
  - 近一个月交易日完整性审计（动态拉取官方交易日历，核对缺失交易日、`open` / `close` / `pe` / `pe_ttm` 完整率，区分停牌股与亏损股/ETF/指数的合理边界，并检查历史日期是否卡在 `finality=provisional`）。
  - 收盘后更新实时性测速（记录 T1 临时日线可见耗时与 T2 正式 `final` 日线落库耗时，对照市场 SLA 触发超时告警）。
- 平台状态聚合（`/healthz` 公开存活探针，配置 Key 后同步拉取 `/data-status` 与 `/internal/market/data-quality`）。
- 飞书机器人告警（状态机去重、冷却防刷屏、P1/P2 分级与恢复通知、全中文告警卡片与北京时间 `UTC+8` 标注、可选 HMAC-SHA256 签名，并在 H5 页面支持交互式卡片可视化预览与测试发送）。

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

### 5. Render 云端 H5 部署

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
