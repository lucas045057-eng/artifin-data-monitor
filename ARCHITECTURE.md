# Arti_demo 目录说明与系统架构图

本文档说明 `E:\Arti_demo` 的整体架构、巡检与飞书告警流程以及仓库内各目录和文件的职责，方便快速上手、维护和面试讲解。

## 系统整体架构流程图

```mermaid
flowchart TD
    subgraph Trigger["1. 触发入口 (三种方式都能跑)"]
        Cron["定时调度器 scheduler.py (按 A/港/美交易时段自动跑)"]
        Manual["手机 H5 点 立即复测 (POST /api/probes/run)"]
        CLI["命令行 cli.py (手动巡检或 GitHub Actions 定时跑)"]
    end

    subgraph Orchestrator["2. 总控中心"]
        Service["MonitorService service.py (加锁防重入 / 判断真 Key 或 Demo 模式)"]
        Registry["探针注册表 probes/base.py (按配置调度 5 类探针)"]
    end

    subgraph Fetch["3. 外部数据采集 (clients/)"]
        ArtiClient["ArtifinClient (查 data.artifin.ai 行情/竞价/日线/日历/状态)"]
        RefClient["TencentRefClient (查腾讯财经 CN/HK/US 公开股价做对照)"]
    end

    subgraph Judge["4. 纯规则判定 (evaluators/, 无网络依赖)"]
        QuoteEval["quote.py (稳不稳 / 静默延时降级 / 竞价和开盘价偏差)"]
        DailyEval["daily.py (近 30 天缺不缺交易日 / PE 和 OHLC 完整率 / 收盘 T1 和 T2 耗时)"]
    end

    subgraph Output["5. 落库、告警与 H5 展示"]
        DB["SQLite WAL 数据库 sqlite_store.py (存巡检历史 / 告警状态 / T1 和 T2 首次时间)"]
        SM["告警状态机 state_machine.py (状态变化才报 / 冷却防刷屏 / 修好发恢复)"]
        Feishu["飞书推送器 feishu.py (拼红橙绿交互卡片 + 可选签名)"]
        API["FastAPI 接口 api.py (/api/dashboard 等 + 直接托管前端静态页)"]
        H5["手机 H5 看板 frontend/ (ARTi 原站风格界面)"]
    end

    Cron --> Service
    Manual --> Service
    CLI --> Service
    Service --> Registry
    Registry --> ArtiClient
    Registry --> RefClient
    ArtiClient --> QuoteEval
    RefClient --> QuoteEval
    ArtiClient --> DailyEval
    QuoteEval --> DB
    DailyEval --> DB
    QuoteEval --> SM
    DailyEval --> SM
    SM --> Feishu
    DB --> API
    API --> H5
```

## 一次巡检与飞书告警的执行时序

```mermaid
sequenceDiagram
    participant U as 定时任务 / 手机 H5
    participant S as MonitorService (总控)
    participant A as data.artifin.ai 接口
    participant T as 腾讯财经公开源
    participant E as Evaluators (纯判定规则)
    participant D as SQLite 本地库
    participant F as 飞书状态机与机器人

    U->>S: 触发巡检 (市场范围 + 探针类型)
    S->>A: 并发拉取 /quote, /call_auction, /daily-bars, /trade-calendar
    S->>T: 批量拉取同标的外部参考股价
    A-->>S: 返回原始行情与响应耗时
    T-->>S: 返回外部对照价与时间戳
    S->>E: 传入双方数据与 monitors.yaml 阈值
    E-->>S: 输出结构化结果 (ok / degraded / failed + 具体问题原因)
    S->>D: 写入本次巡检记录并更新 T1/T2 首次达标时间
    S->>F: 交给 AlertStateMachine 判断是否状态变化或超冷却期
    alt 新异常 / 等级升级 / 已恢复
        F->>F: 组装飞书红橙绿交互卡片并签名
        F-->>D: 记录告警流水与卡片负载
    else 冷却期内重复告警
        F-->>S: 静默跳过不刷屏
    end
    S-->>U: 汇总 DashboardSnapshot 刷新 H5 页面
```

## 目录与文件说明

### 根目录与配置

- `.env.example`：环境变量模板，复制为 `.env` 后填入 `ARTI_DATA_API_KEY` 和 `FEISHU_WEBHOOK_URL`。
- `config/monitors.yaml`：监控标的池、资产类别、交易时段和阈值总配置，增删股票只需改此文件。
- `pyproject.toml` 与 `requirements.txt`：Python 依赖与包配置。
- `Dockerfile` 与 `docker-compose.yml`：多阶段打包前端和后端为单容器镜像，端口 `8000`。
- `.github/workflows/monitor.yml`：GitHub Actions 持续集成与定时巡检工作流。

### 后端核心 `src/artifin_monitor/`

- `models.py`：全项目领域数据结构定义（行情检查项、日线热力格、收盘耗时、告警记录、看板总快照）。
- `config.py`：环境变量与 YAML 配置文件加载。
- `clients/artifin.py`：异步调用 `data.artifin.ai` 的 8 个核心端点，统一测耗时并封装异常。
- `clients/reference.py`：异步拉取腾讯财经 CN/HK/US 公开行情作为外部比价基准。
- `evaluators/quote.py`：纯函数行情与集合竞价判定逻辑（可用性、静默延时降级、跨源价格偏差、竞价与开盘一致性）。
- `evaluators/daily.py`：纯函数日线完整性与收盘时效判定逻辑（交易日历核对、PE/OHLC 完整率、停牌与资产类别豁免、T1/T2 耗时）。
- `probes/`：`base.py`（`PROBE_REGISTRY` 可插拔注册表）、`quote_probe.py`、`daily_probe.py`、`platform_probe.py`。
- `alerts/`：`state_machine.py`（状态变化触发、冷却去重、恢复通知）与 `feishu.py`（飞书卡片构造、HMAC-SHA256 签名与 Dry-Run）。
- `storage/sqlite_store.py`：SQLite WAL 本地持久化，记录巡检历史、告警状态与 T1/T2 首次达标时间。
- `demo_data.py`：无 API Key 时的混合演示数据生成（保留真实 `/healthz` 和腾讯实时基准价）。
- `service.py`：单飞锁总控，编排探针执行、落库、触发告警与拼装看板快照。
- `scheduler.py`：分市场交易时段定时任务调度器。
- `api.py`：FastAPI 路由层并直接托管编译后的静态 H5 资源。
- `cli.py` 与 `__main__.py`：提供 `serve`、`check`、`probe-live`、`test-feishu` 四个命令行指令。

### 前端 H5 看板 `frontend/`

- `index.html`：H5 入口，包含防主题闪烁脚本与 ARTi 图标。
- `src/types.ts`、`src/api.ts`、`src/format.ts`：与后端对齐的 TypeScript 类型、接口请求与运行时校验、数字时间格式化。
- `src/styles.css`：对齐 `data.artifin.ai` 原站 `"ARTI ledger"` 风格（暖白纸张底色、深黑终端模块、细线边框、390px 手机端自适应与深色模式）。
- `src/App.tsx`：主页面骨架，负责顶部栏、编辑体主标题、演示提示条与各监控面板联动。
- `src/components/HeaderBar.tsx`：顶部 32px 深黑实时滚动行情条、`ARTi | DATA` 品牌导航、市场标签与 `立即复测` 按钮。
- `src/components/SummaryGrid.tsx`：4 格一体细线 KPI 总览栏。
- `src/components/QuoteMonitorCard.tsx`：交易时段健康度、行情比价明细与 A 股集合竞价核对区。
- `src/components/DailyMonitorCard.tsx`：30 天可点击完整性热力图与逐日详情条，以及深黑终端风格的 T1/T2 收盘时效趋势图。
- `src/components/PlatformStatusCard.tsx`：平台 `/healthz` 存活状态、底层数据集同步表与配置抽屉。
- `src/components/AlertHistoryCard.tsx` 与 `FeishuCardModal.tsx`：告警时间轴、测试飞书按钮与交互卡片弹窗预览。

### 测试目录 `tests/`

包含 6 个测试文件、23 项单元测试，覆盖行情与竞价规则、日线完整率与豁免边界、腾讯解析器、告警状态机、飞书签名卡片与 FastAPI 接口路由。
