# 系统深度优化审计与分阶段实施路线图（2026-12-19）

> 范围：`api/`、`src/`、`data_provider/`、`bot/`、`apps/dsa-web/`、`scripts/` 与测试/CI。
> 方法：静态扫描（AST / 正则）+ 定向基准 + 现有测试回归；所有结论均给出可复核的文件与行号。
> 说明：本仓库已历经多轮性能与架构治理（见 `docs/CHANGELOG.md`），本报告只记录**当前仍然成立**的问题，不复述已完成项。

---

## 0. 执行摘要

| 项目 | 结果 |
| --- | --- |
| 本轮修复 | 14 个异步端点中的同步阻塞调用（PBKDF2 口令校验、同步 httpx 授权校验、同步 SQLite 读写）全部移出 uvicorn 事件循环 |
| 新增守卫 | `tests/test_event_loop_nonblocking.py`（运行时并发断言 + AST 静态门禁，3 例） |
| 新增基准 | `scripts/bench_event_loop_blocking.py`（事件循环卡顿与探针吞吐可重复测量） |
| 回归验证 | 受影响测试集 147 passed（auth / platform / health / 新增守卫），ruff + py_compile 全绿 |
| 关键量化 | 5 并发 × 0.3s 阻塞：事件循环最大卡顿 **1506.8ms → 32.6ms（约 44~46×）**；慢请求总耗时 **1.507s → 0.326s（4.6×）**；阻塞期间健康探测 **0~1 次 → 12 次** |
| 后续 P1 最大机会 | SQLite 文件库固定 `NullPool`：每 session 新建连接（首次查询初始化 pager），实测单 session **2.838ms → 0.231ms（QueuePool，12.3×）** |
| Phase 1 已落地 | SQLite 连接池（默认开，`SQLITE_POOL_ENABLED=false` 回滚）+ 首批 5 个模块 21 个零 await 端点移出事件循环 |
| Phase 2 已落地 | 剩余 94 个零 await 端点全部迁移（85 个改 `def` + 8 个 `run_in_threadpool`，仅 `health_check` 白名单保留）；适配器 24 处 `iterrows` → `to_dict("records")`（5000 行 143ms→20ms）；前端新增 hex 漂移棘轮门禁 |
| Phase 3 已落地（一~三批） | 前端色值迁移到 `--palette-*` / `--ifx-*` 令牌：硬编码 hex **564 处/58 文件 → 82 处/11 文件（-85.5%，非测试口径 73 处/5 文件）**；任意值 Tailwind 类 **547 处/133 文件 → 446 处/130 文件**，按规范拆分为视觉令牌类 **44 处**（非测试 42）与布局尺寸类 **402 处**（非测试 373，白名单观测）；新增 `src/theme/tokens.ts`、测试环境色板注入、`--ifx-*` 面板主题段、任意值类拆分审计与双棘轮；前端 `tsc` / `eslint` 清零 |
| P2 已落地 | P2-3 基准入 CI 非阻断 job + `web-gate` 补 `tsc`；P2-2 独立 SQLite 连接收敛（12 处 → 统一 `connect_sqlite`，AST 门禁 + 8 例行为契约测试）；P2-1 第一批超大文件拆分（`config_registry` 5640→207、`storage` 6185→4234、`analyzer` 5451→3914、`data_provider/base` 5551→5122 行，仅移动 + re-export，6 例身份守卫测试） |
| UI 统一化现状 | 令牌体系（`index.css` DESIGN TOKEN FOUNDATION + `ui-unified.css` + `tailwind.config.js` + `ui_governance.test.ts`）已存在；剩余漂移：硬编码 hex **82 处/11 文件**（数据型分类色 70 + 测试断言 9 + 注释/Issue 号误匹配 3）、视觉令牌类任意值 **44 处/25 文件**、布局尺寸类任意值 402 处/116 文件（规范内白名单） |

关于「整体效能百倍级提升」：全系统一刀切百倍不现实，也不可验证。本报告改为**按路径给出可验证的倍率目标**（见 §6），其中全市场扫描 290.3s→15.4s（约 18.8×）已由前序工作达成并留有等价性测试，本轮事件循环修复在阻塞场景下带来 46× 的尾延迟改善。后续任何「倍率」都必须附带同机、同数据集的前后基准与回归测试。

---

## 1. 系统画像（2026-12-19 实测）

| 层 | 文件数 | 行数 |
| --- | --- | --- |
| `src/` | 688 | 277,280 |
| `api/` | 116 | 30,146 |
| `data_provider/` | 32 | 21,736 |
| `bot/` | 18 | 4,238 |
| `tests/` | 563 | 176,482 |
| `scripts/` | 109 | 29,879 |
| `apps/dsa-web/src/`（ts/tsx/css） | 792 | 230,472 |

- 路由装饰器：432 个（`api/v1/endpoints/`）。
- 异步路由处理器：221 个；其中 **无任何 `await` 的 115 个**，显式使用 `run_in_threadpool`/`to_thread`/`run_in_executor` 的 68 个。
- 热点大文件：`src/storage.py` 261KB、`data_provider/base.py` 254KB、`src/analyzer.py` 241KB、`src/services/system_config_service.py` 227KB、`src/core/config_registry.py` 206KB、`src/core/pipeline.py` 197KB、`api/app.py` 79KB。（P2-1 第一批拆分后：`storage.py` 175KB / `orm_models.py` 86KB、`base.py` 233KB / `base_helpers.py` 17KB、`analyzer.py` 177KB / `analyzer_helpers.py` 62KB、`config_registry.py` 6KB / `config_registry_data.py` 201KB）
- 数据文件：`data/sim_trading.db` 458MB、`data/prediction_deviation_guard.db` 266MB、`data/kronos_next_day_ledger.db` 157MB。

架构总体清晰（`api → services → repositories/storage`，有分层守护测试），主要技术债集中在：**异步边界、SQLite 连接策略、行式 pandas 循环、前端令牌漂移**。

---

## 2. 问题清单与优先级

### P0 — 已修复（事件循环阻塞）

单进程 uvicorn 只有一个事件循环；`async def` 端点里任何同步阻塞都会冻结所有并发请求（历史事故见 `docs/504-排查指南.md` 与 `docs/CHANGELOG.md`）。

| # | 位置 | 阻塞源 | 最坏影响 | 状态 |
| --- | --- | --- | --- | --- |
| P0-1 | `api/v1/endpoints/auth.py::auth_login`（L375） | `hashlib.pbkdf2_hmac` 100,000 次迭代（`src/auth.py:28`） | 每次登录/首次设密冻结事件循环约 50~100ms；暴力尝试下持续卡顿 | ✅ 已移入线程池 |
| P0-2 | `auth.py::auth_change_password`（L444）、`auth_update_settings`（L217） | 同上 + 写 `.env` 并重载配置（`_apply_auth_enabled`）、`rotate_session_secret` 落盘 | 单次 100ms~数百 ms | ✅ |
| P0-3 | `api/v1/endpoints/platform_auth.py::platform_auth_status`（L336） | `_current_user` → `PlatformLicenseGuard.resolve_entitlement` → `LicenseActivationService.status` → **同步 `httpx.Client(timeout=4.0)`**（`src/stock_platform/license_activation.py:191`），最多 2 候选 × 2 次请求（app code + legacy 回退） | 冷缓存/授权中心抖动时单请求冻结事件循环 **4~16s**；该端点被前端轮询 | ✅ 已整体移入线程池（`_platform_auth_status_sync`） |
| P0-4 | `platform_auth.py::platform_authorization_detail`（L768） | `refresh=true` 时 `_current_user(force_guard=True)` 强制走上述同步网络 | 同上 | ✅（`_platform_authorization_detail_sync`） |
| P0-5 | `platform_auth.py::platform_rebind_current_device`（L911） | `force_guard=True` + `resolve_entitlement(force=True)` + `bind_machine` 同步网络 | 数秒级冻结 | ✅（`_platform_rebind_current_device_sync`，内部 `await asyncio.to_thread` 同步收敛为直接调用） |
| P0-6 | `platform_auth.py::platform_login`（L1240） | PBKDF2 + 读库 + `PlatformLicenseGuard.verify(force=True)` 同步网络 + 设备绑定/会话写库 | 登录高峰期整站排队 | ✅（`_platform_login_sync`） |
| P0-7 | `platform_auth.py::platform_change_password`（L1330）、`platform_logout`（L1312）、`platform_membership_notice`（L737）、`platform_authorization_notice`（L754） | `_current_user` 同步读库/授权校验；logout 还同步写库吊销会话（notice 的远程拉取此前已 offload，但会话解析仍在循环内） | 轮询端点周期性冻结 | ✅ |
| P0-8 | `api/v1/endpoints/platform_settings.py::get_user_settings` / `update_user_settings` | 同步 SQLite 读写 | 每请求 ~14ms 连接开销（见 P1-1）+ 写锁等待 | ✅ 已 `run_in_threadpool` |
| P0-9 | `api/v1/endpoints/health.py::health_dependencies` | `_shared_pool_diagnostics()` 同步 SQLite `COUNT`、`_kronos_calibration_diagnostics()` 读盘 | 依赖探针自身卡事件循环 | ✅ 已 `run_in_threadpool` |

兼容性：所有端点保持 `async def` 签名、响应模型、状态码与异常语义不变（`HTTPException` 经线程池原样传播）；现有以 `asyncio.run(handler(...))` 直接调用协程的测试无需修改。

### P1 — 高优先级（下一阶段，尚未改动）

| # | 问题 | 证据 | 建议方案（文件/函数级） |
| --- | --- | --- | --- |
| P1-1 | SQLite 文件库固定 `NullPool`，每 session 新建连接；SQLite 新建连接首次查询需初始化 pager（复测确认成本来自首次查询而非 PRAGMA 本身：裸连接+SELECT 15.9ms ≈ 含 PRAGMA 14.9ms），复用连接单次查询 0.004ms | `src/storage.py:2161`（修复前）`NullPool`；SQLAlchemy 2.x 文件库默认本为 `QueuePool`，仅主库被显式覆盖 | ✅ 已修复：`_initialize_database` 文件库改用 `QueuePool(pool_size=SQLITE_POOL_SIZE, max_overflow=同值)` + `check_same_thread=False`；新增 `SQLITE_POOL_ENABLED`（默认 true，false 回退 `NullPool`）与 `SQLITE_POOL_SIZE`（默认 8），已登记 `config_registry`、`.env.example`；`tests/test_sqlite_pool.py` 5 例覆盖默认池/内存 StaticPool/回滚开关/池大小/6 线程并发读写；基准 `scripts/bench_sqlite_pool.py`：**2.838ms → 0.231ms（12.29×）** |
| P1-2 | 115 个 `async def` 路由处理器无任何 `await`，其中大量直接做同步 SQLite/Mongo/文件 IO | 扫描脚本见 §5.2 | ✅ 全部迁移完成：Phase 1 修复 21 个（`run_in_threadpool` 包裹）；Phase 2 修复剩余 94 个——其中 85 个同步处理器直接改为 `def`（FastAPI 自动进 anyio 线程池，`sim.py` 41 个、`platform_activity/favorites/users/watchlist` 16 个、`platform_auth` 5 个、`candidate_pool`/`internal_stock_members`/`screening`/`value_assessment`/`sim_execution`/`trend_eval`/`recommendation` 等），`agent.py` 6 个与 `auth.py` 的 `auth_status`/`auth_logout` 因测试直接 `asyncio.run` 保留协程签名并改 `run_in_threadpool`；仅纯内存 `health_check` 白名单保留 async。`test_no_new_zero_await_async_route_handlers` 棘轮门禁防止新增 |
| P1-3 | 行式 pandas 循环仍分布在数据适配层 | `grep iterrows` 共 96 处：`data_provider/akshare_fetcher.py` 13、`src/agent_core/adapters/tushare_adapter.py` 12、`akshare_adapter.py` 12、`src/services/market_quant_service.py` 11、`alphasift_service.py` 6 等 | 部分完成：`tushare_adapter.py` 12 处 + `akshare_adapter.py` 12 处整表记录转换改为 `df.to_dict("records")`（5000 行基准 143ms→20ms，约 7×），新增 `tests/test_adapter_record_conversion.py` 逐字段等价测试（NaN/None/空串/中文列/缺列）。剩余 `iterrows` 多为 `head(n)`/小表（板块排行、top N），收益有限，按热点再评估 |
| P1-4 | 服务层仍有同步网络调用与固定 `time.sleep` | `src/services` + `api` 中 `requests.get/post`/`httpx.Client(` 10 处；`src/services` 中 `time.sleep(` 25 处（含重试退避，部分为 `random_sleep`） | 统一走 `httpx.AsyncClient` 或在同步路径显式标注；`time.sleep` 逐处确认是否在异步上下文中被调用（AST 守卫可扩展 `_BLOCKING_CALLS` 到 `time.sleep`） |
| P1-5 | 前端设计令牌漂移 | 见 §7：82 处硬编码 hex（11 文件）、446 处任意值类（其中视觉令牌类 44、布局尺寸类 402） | 进行中：Phase 3 一~三批已落地（hex 棘轮 564 → 73 非测试口径；任意值类棘轮 415；视觉令牌类独立棘轮 42）；剩余：数据型分类色保持 hex（API/DB 契约）、布局尺寸类白名单观测、44 处视觉类按设计评审逐批收敛 |

### P2 — 中期治理

| # | 问题 | 证据 | 建议 |
| --- | --- | --- | --- |
| P2-1 | 超大单文件维护成本 | §1 热点大文件（`storage.py` 262KB、`data_provider/base.py` 254KB、`analyzer.py` 241KB、`config_registry.py` 206KB 等） | 进行中（第一批已完成）：仅按职责拆分 + 原模块 re-export，不改行为。①`config_registry.py` 5640→207 行：声明式数据表（分类/字段定义/帮助元数据/文档片段）移至 `src/core/config_registry_data.py`（5462 行）；②`storage.py` 6185→4234 行：ORM 基类/模型类/UTC 与 `pool_code_key` 工具/LLM 用量遥测列常量移至 `src/db/orm_models.py`（2045 行），表结构 57 表逐列对比 0 差异、`DatabaseManager` 112 个方法一致；③`analyzer.py` 5451→3914 行：内容完整性校验、趋势清洗、筹码结构、决策稳定化、股票名称解析等 70 个纯函数移至 `src/analyzer_helpers.py`（1646 行），`AnalysisResult` 45 字段与 `GeminiAnalyzer` 57 方法一致；④`data_provider/base.py` 5551→5122 行：代码规整/市场判定/筹码估算/异常类型 25 个符号移至 `data_provider/base_helpers.py`（468 行），交易时段判定 `_cn_is_trading_session` 因测试直接打桩留在 base；新增 `tests/test_module_split_reexports.py`（6 例：re-export 对象身份、子模块不得反向导入、历史 import 路径冒烟）。剩余：`system_config_service.py`（5307 行）、`core/pipeline.py`（4283 行）均为单一大类且被测试大量打桩模块级名称，需先设计 mixin/模块边界再拆，留待下一批 |
| P2-2 | 14 处 ad-hoc `sqlite3.connect`（另有 2 处备份复制）绕过 `DatabaseManager`，timeout / `row_factory` / WAL 口径散落 | `src/` 扫描计数（修复前 14 处连接 + 2 处备份） | ✅ 已完成：新增 `src/db/sqlite_connect.py::connect_sqlite(path, timeout=, readonly=, row_factory=, pragmas=, ignore_pragma_errors=, ensure_parent=)`（只读走 `mode=ro` URI，绝对路径用 `Path.as_uri()` 正确转义）；12 个服务模块的 12 处连接全部迁移（`acceptance/checks`、`acceptance/repair`、`daily_bar_store`、`intraday_four_price_ledger`、`kronos/next_day_ledger`、`ledger_base`、`ledger_four_price_rank`、`market_forecast_ledger`、`pool_reanalysis`、`prediction_deviation_guard`、`stock_pool`、`weather_pool`）；`user_data.py` 的 2 处为 `backup()` 成对打开源库/临时库，白名单保留；新增 `tests/test_sqlite_connect_convergence.py`（8 例：AST 门禁禁止白名单外裸 `sqlite3.connect` + 只读不建文件/拒写/`row_factory`/PRAGMA 顺序与容错/含空格路径/父目录创建）；定向回归 **282 passed / 2 skipped** |
| P2-3 | 性能基准未纳入门禁 | 现有 `scripts/benchmark_local_engine.py`、`scripts/bench_monitor_agents.py` 为独立脚本 | ✅ 已完成：新增 `scripts/check_event_loop_bench.py`（断言 offloaded `probe_gap_max_ms < 150ms` 且 `probes_during_slow ≥ 5`，退出码 0/1）；`.github/workflows/ci.yml` 新增 `perf-benchmark (non-blocking)` job（`continue-on-error: true`）；`web-gate` 补 `npx tsc -p tsconfig.app.json --noEmit` |
| P2-4 | 前端构建/校验依赖完整 `node_modules` | 本轮环境 `tsc` 可用；全量 `vite build`/`vitest` 未在本次执行 | 后续前端改动按仓库门禁执行 `npm run lint && npm run build`，并在交付说明记录 |

---

## 3. 对标业界成熟实践

| 问题域 | 业界做法 | 本仓库落点 |
| --- | --- | --- |
| FastAPI 同步阻塞 | 官方文档明确：`def` 端点由 Starlette 放入线程池；`async def` 内不得直接执行阻塞 IO/CPU 密集（bcrypt/PBKDF2、同步 HTTP、同步 DB），应使用 `run_in_threadpool` / `anyio.to_thread.run_sync` | 本轮 P0 全部改为 `run_in_threadpool`；中间件层已有先例（`api/middlewares/auth.py::_has_platform_session`） |
| 授权/限流远程校验 | 缓存 + single-flight + 超时降级（类似 Envoy 熔断、golang.org/x/sync/singleflight） | `PlatformLicenseGuard` 已有 TTL 缓存与 grace window；本轮补齐事件循环隔离 |
| SQLite 并发 | WAL 持久化设置一次；连接复用（SQLAlchemy `QueuePool`）；写事务串行 + `busy_timeout`；读多写少时避免每请求新建连接 | 见 P1-1（待实施） |
| 重计算缓存 | TTL + stale-while-revalidate + 内容寻址缓存（如 `functools.lru_cache` / `cachetools` / `joblib.Memory` 思路） | 已有 `TTLCache`、`BatchSingleFlight`、`market_sentiment_cache`、`frame_content_hash` 训练缓存；P1-3 延续向量化 |
| 回归与性能门禁 | 每次提交跑全量单测 + 关键路径基准（pytest-benchmark / 自建脚本），静态 AST 守卫防回潮（如 import-linter、ruff 规则） | 新增 `tests/test_event_loop_nonblocking.py`（静态 + 运行时），可并入 `scripts/ci_gate.sh` 的 `offline_test_suite` |
| 前端设计系统 | 单一令牌源（shadcn/ui、Radix Themes、TradingView 图表变量化）：语义色/字号/间距全部走 CSS 变量，组件只消费语义类 | 已建 `index.css` 令牌基础 + `ui-unified.css` + `tailwind.config.js` 别名 + `ui_governance.test.ts`；剩余为存量迁移 |

---

## 4. 本轮代码改造明细

### 4.1 `api/v1/endpoints/auth.py`
- 新增 `from starlette.concurrency import run_in_threadpool`。
- `auth_login`：`set_initial_password`、`verify_password` 改为 `await run_in_threadpool(...)`。
- `auth_change_password`：`change_password` 同上。
- `auth_update_settings`：`set_initial_password`、`verify_stored_password`、`_apply_auth_enabled`、`rotate_session_secret` 全部移入线程池（含回滚路径）。

### 4.2 `api/v1/endpoints/platform_auth.py`
- 新增 `run_in_threadpool` 导入。
- 将整段同步逻辑下沉为同步函数、异步壳统一投递：
  - `platform_auth_status` → `_platform_auth_status_sync`（L336/L341）
  - `platform_authorization_detail` → `_platform_authorization_detail_sync`（L768/L776）
  - `platform_rebind_current_device` → `_platform_rebind_current_device_sync`（L911/L917），内部原 `await asyncio.to_thread(bind_machine, ...)` 改为直接调用（已在工作线程内）
  - `platform_login` → `_platform_login_sync`（L1240/L1248）
  - `platform_change_password` → `_platform_change_password_sync`（L1330/L1337）
- `platform_membership_notice` / `platform_authorization_notice`：`_current_user` 改 `run_in_threadpool`。
- `platform_logout`：`_current_user` 与 `PlatformSessionService().revoke` 改 `run_in_threadpool`。

### 4.3 其他
- `api/v1/endpoints/platform_settings.py`：`get_settings` / `update_settings` 改 `run_in_threadpool`。
- `api/v1/endpoints/health.py`：`_shared_pool_diagnostics`、`_kronos_calibration_diagnostics` 改 `run_in_threadpool`。

### 4.4 验证结果
```
pytest tests/test_auth_api.py tests/test_auth_status_setup_state.py \
       tests/test_platform_user_data.py tests/test_system_tree.py \
       tests/test_api_health.py            -> 100 passed
pytest tests/test_auth.py tests/test_stock_platform_foundation.py \
       tests/test_platform_sync_performance.py \
       tests/test_event_loop_nonblocking.py -> 47 passed
ruff check（4 个改动文件）                  -> All checks passed
py_compile（4 个改动文件）                  -> OK
```

基准（`scripts/bench_event_loop_blocking.py`，slow=0.3s × 5 并发）：
```
[blocked  ] slow_wall=1.507s probes_during_slow=0  probe_gap max=1506.8ms
[offloaded] slow_wall=0.326s probes_during_slow=12 probe_gap max=32.6ms
事件循环最大卡顿: 1506.8ms -> 32.6ms (46.3x)
```

### 4.5 Phase 1 追加改造（同日）
- `src/storage.py::_initialize_database`：文件 SQLite 由 `NullPool` 改为 `QueuePool`（`pool_size=max_overflow=SQLITE_POOL_SIZE` 默认 8，`connect_args["check_same_thread"]=False`），内存库仍 `StaticPool`；`SQLITE_POOL_ENABLED=false` 时回退 `NullPool`。
- `src/config.py`：新增 `sqlite_pool_enabled`（默认 True）、`sqlite_pool_size`（默认 8，minimum 1）。
- `src/core/config_registry.py`：`WEB_SETTINGS_HIDDEN_FROM_UI` 登记 `SQLITE_POOL_ENABLED`、`SQLITE_POOL_SIZE`。
- `.env.example`：补充两个开关的说明与回滚语义。
- `api/v1/endpoints/notepad.py`（6 个处理器）、`temp_holdings.py`（7 个）、`market_review.py`（`get_latest_market_review`/`get_market_review_history`/`refresh_market_force_map`）、`pre_market.py`（2 个）、`jiayi_score.py`（`get_meta`/`get_snapshot`/`post_refresh`）：同步 body 下沉 `_xxx_sync`，异步壳 `run_in_threadpool` 投递。
- 新增 `tests/test_sqlite_pool.py`（5 例）、`scripts/bench_sqlite_pool.py`、`tests/test_event_loop_nonblocking.py::test_batch_one_db_handlers_offload_to_threadpool`。
- 验证：`tests/test_notepad.py`、`test_temp_holdings.py`、`test_market_review*.py`、`test_pre_market_service.py`、`test_jiayi_*`、`test_sqlite_pool.py`、`test_event_loop_nonblocking.py` 合计 118 passed；`tests/test_storage.py` + `tests/test_config_registry.py` 74 passed；ruff/py_compile 全绿。


---

## 5. 自动化回归与性能验证机制

### 5.1 已加入仓库
- `tests/test_event_loop_nonblocking.py`
  1. `test_blocking_password_check_does_not_stall_health`：真实 `auth_login` + 0.5s 同步 `verify_password`，断言并发 `/health` < 0.25s 返回。
  2. `test_no_async_endpoint_calls_blocking_io_directly`：AST 扫描全部 `api/v1/endpoints/*.py` 的异步路由处理器，禁止未 `await`/未投递线程池的直接阻塞调用（PBKDF2、同步 httpx/requests、同步 sqlite、subprocess、`time.sleep`）。
  3. `test_platform_license_handlers_offload_to_threadpool`：锁定平台授权 8 个端点必须显式 offload。
- `scripts/bench_event_loop_blocking.py`：可重复基线（`--json` 供 CI 解析），指标为事件循环最大卡顿（探针间隔）与阻塞期间健康探测次数。
- `scripts/audit_ui_tokens.py`：前端令牌漂移只读扫描（`--json`），用于 UI 改造前后对比。

### 5.2 路由阻塞扫描（可复用于 P1-2 分批）
AST 规则：`tree.body` 中带 `@router.get/post/put/patch/delete` 装饰器的 `AsyncFunctionDef`，若函数体内不存在 `ast.Await/AsyncFor/AsyncWith`，即「零 await 异步端点」；当前共 115 个。结合 `_BLOCKING_CALLS` 名单即可得到优先级排序。

### 5.3 提交门禁建议
- 每次 PR：`scripts/ci_gate.sh`（已含 `pytest -m "not network"`，新增测试自动纳入）。
- 涉及异步端点/认证/授权/数据库的 PR：额外执行 `pytest tests/test_event_loop_nonblocking.py` 与 `python scripts/bench_event_loop_blocking.py`，对比基线数字写入 PR 描述。
- 涉及前端样式：`npm run lint && npm run build` + `python scripts/audit_ui_tokens.py` 漂移数字不增长。

---

## 6. 分阶段路线图与验收标准

### Phase 0（本轮，已完成）
- 目标：消除认证/授权链路的事件循环阻塞，建立守卫与基准。
- 验收：上述 147 passed；基准 `probe_gap_max_ms < 150ms`、`probes_during_slow ≥ 5`；ruff/compile 全绿。

### Phase 1（已完成）
- 范围：P1-1 SQLite 连接池 + P1-2 首批零 await 端点（`market_review.py`、`pre_market.py`、`notepad.py`、`temp_holdings.py`、`jiayi_score.py`）。
- 已完成：
  - `src/storage.py::_initialize_database`：文件 SQLite 改 `QueuePool`（`SQLITE_POOL_SIZE` 默认 8，`check_same_thread=False`，`SQLITE_POOL_ENABLED=false` 回退 `NullPool`）；`src/config.py`、`src/core/config_registry.py`、`.env.example` 同步登记。
  - 上述 5 个模块 21 个处理器统一 `run_in_threadpool` 包裹（保留 async 签名与异常/状态码语义）。
- 验收结果：
  - `scripts/bench_sqlite_pool.py`：单 session **2.838ms → 0.231ms（12.29×）**（3 轮中位数，60 次/轮）。
  - `tests/test_sqlite_pool.py` 5 例：默认 QueuePool / 内存 StaticPool / 回退 NullPool / 池大小 / 6 线程×15 轮并发读写无错误且计数一致。
  - 定向回归 118 passed（notepad/temp_holdings/market_review/pre_market/jiayi/sqlite_pool/event_loop）；storage + config_registry 74 passed。
  - 未执行真实 100 并发 HTTP 压测（本机进程内基准 + 单测替代）。

### Phase 2（已完成）
- 范围：P1-2 剩余零 await 端点 + P1-3 适配器 `iterrows` 向量化 + P1-5 前端漂移门禁。
- 已完成：
  - 85 个零 await 处理器改为 `def`（`sim.py` 41、`platform_activity.py` 4、`platform_favorites.py` 4、`platform_users.py` 4、`platform_watchlist.py` 4、`platform_auth.py` 5、`candidate_pool.py` 2、`internal_stock_members.py` 3、`screening.py` 2、`value_assessment.py` 3、`sim_execution.py` 2、`trend_eval.py` 2、`recommendation.py` 2，以及 `analysis.py`/`global_strategy.py`/`kronos_ledger.py`/`playbook.py`/`robot.py`/`system_version.py`/`platform_sync.py` 各 1）；`agent.py` 6 个与 `auth.py` `auth_status`/`auth_logout` 用 `run_in_threadpool` 包裹。
  - `tushare_adapter.py`、`akshare_adapter.py` 共 24 处 `iterrows` → `to_dict("records")`，新增 `tests/test_adapter_record_conversion.py`（3 例，含 NaN/None/中文列/昨收为 0 语义）。
  - `apps/dsa-web/tests/ui_governance.test.ts` 新增硬编码 hex 棘轮门禁。
- 验收结果：
  - `tests/test_event_loop_nonblocking.py` 5 例全绿（含 `test_no_new_zero_await_async_route_handlers`：仅 `health_check` 在白名单）。
  - 定向回归 132 passed（event_loop/adapter/agent_models/auth/platform_sync/screening/recommendation/candidate_pool/internal_stock_members 等）；前端 `vitest run tests/ui_governance.test.ts` 3 passed、`tsc --noEmit` 0 错误。
  - `api.app` import smoke 通过。

### Phase 3（进行中）
- 范围：P1-5 前端令牌迁移（先图表 palette，再业务色）、P2-1 超大文件按职责拆分（仅移动 + re-export）、P2-3 基准纳入非阻断 CI job。
- 第一批（已完成，2026-12-19）：
  - 新增 `apps/dsa-web/src/theme/tokens.ts`：`palette('red-09')` 从 `:root` 的 `--palette-*` 令牌运行时解析并缓存（返回 hex，可用于 canvas / lightweight-charts / SVG 属性 / 内联 style / alpha 拼接）；`resolveToken()` 供随主题变化的语义令牌使用。
  - `index.css` 色板段补齐 19 个半透明变体令牌（命名 `基色 + a + alpha`，如 `--palette-red-09a22: #ef444422`），替换 `${color}22/33/44` 拼接。
  - `src/setupTests.ts` 通过 `./index.css?raw` 提取 `--palette-*` 声明注入 jsdom `:root`，让测试里 `palette()` 解析出真实色值（唯一真源仍是 `index.css`，不复制 hex）。
  - 迁移 426 处 hex：`MultiPeriodKLineChart.tsx` 126、`ConflictSignalAdvisory.tsx` 74、`agentSceneRenderer.ts` 38、`multiPeriodKLineChartModel.ts` 25，以及 T0WatchlistPanel / DebugConsole / ScoreGauge / MarketReviewDashboard / IndustryForceGalaxyPanel / PortfolioPage / klineChartShared / compositeSignal / quantCalculations / StockBarItem / StockCategoryTag / StockCategoryFilter 等 30 个文件。
  - 验收：`python scripts/audit_ui_tokens.py` 硬编码 hex **564 → 138**（-75.5%）、文件 **58 → 16**；`ui_governance.test.ts` 基线 138；`tsc -p tsconfig.app.json --noEmit` 仅剩 3 个既有未改文件报错；`eslint src` 仅剩既有 `SidebarNav.tsx` 3 处未使用参数；`vite build` 成功；定向 vitest 107 passed。
  - 保留为数据/主题定义（不计入本次迁移）：`stockCategoryHelper.ts`(56) 与 `StockCategoryManager.tsx`(14) 的分类色随 API/DB 持久化并被 `${color}40` 拼接；`industryForceTemplate*.css`(46) 为面板局部主题变量，值未登记到全局色板。
- 第二批（已完成，2026-12-19）：
  - 面板局部主题收口：`industryForceTemplate.css` / `industryForceTemplateOverrides.css` 的 46 处原始色值（暗/亮两套 `.ifx-template` 主题变量 + 6 处规则内强调色）全部迁入 `index.css` 的 `INDUSTRY FORCE TEMPLATE PANEL THEME` 段（`--ifx-base-*` 16、`--ifx-dark-*` 4、`--ifx-light-*` 16、强调色 7；与全局色板相同的 5 个值直接别名到 `--palette-*`），两个 CSS 文件只保留 `var()` 引用。
  - 任意值类颜色收敛：`text-[hsl(var(--muted-foreground))]`(31)、`text-[hsl(var(--primary))]`(19)、`text-[hsl(var(--foreground))]`(8)、`text-[hsl(var(--secondary-foreground))]`(6)、`text-[hsl(var(--primary-foreground))]`(2) 改为 `text-muted-foreground` / `text-primary` / `text-foreground` 等语义类；`text-[hsl(var(--color-danger-alert-text))]`(6) 改 `text-danger-alert`（`tailwind.config.js` 新增 `danger.alert`）；`text-[var(--login-*)]`(28) 改 `text-login-*`（新增 `login` 颜色别名 12 个）。共 100 处。
  - 任意值 Tailwind 类中的 hex：`RobotDashboardPage`(4)、`DecisionSignalTimeline`(3)、`PredictionGuidePanel`(3) 改 `bg-[var(--palette-*)]`。
  - 验收：`audit_ui_tokens.py` 硬编码 hex **138 → 82**（11 文件）、任意值类 **547 → 447**（130 文件）；`ui_governance.test.ts` 新增任意值类棘轮（非测试口径 418），hex 基线降至 73；`tsc -p tsconfig.app.json --noEmit` 无新增错误；`eslint src --quiet` 无新增错误；`vite build` 成功且产物 CSS 已生成 `text-danger-alert` / `text-login-text-primary`；定向 vitest 38 passed（LoginPage / TradingPlaybookPage / Input / Button / DecisionSignalTimeline / ui_governance）。
- 第三批（已完成，2026-12-19）：
  - 任意值类口径拆分：`scripts/audit_ui_tokens.py` 与 `tests/ui_governance.test.ts` 把任意值类分为**视觉令牌类**（`text-[..]` / `rounded-[..]` / `tracking-[..]` / `leading-[..]`，属设计规范范畴，应迁移）与**布局尺寸类**（宽高/定位/间距，组件级布局常量，规范内白名单、单列观测）；新增视觉类独立棘轮（非测试口径 42 处 / 23 文件），总量棘轮 415 处 / 119 文件。
  - 可精确映射项收敛：`rounded-[1.25rem]`（20px）→ `rounded-3xl`（配置 `3xl: 20px`，等价）；其余 44 处视觉类为一次性设计值（`tracking-[0.16~0.3em]`、`rounded-[1.1~1.5rem]`、`text-[9px]/[11px]` 低于统一最小档 12px），保留原值并列入设计评审，不做视觉变更。
  - 清理既有门禁阻塞：`SidebarNav.tsx` 未使用解构参数（eslint 3 错）、`StockBar.tsx` 3 处 `held?.avgCost` 空值收窄（tsc 6 错）、`TempHoldingsPanel.cost.test.tsx` mock 参数类型（tsc 2 错）；前端 `tsc -p tsconfig.app.json --noEmit` 与 `eslint . --quiet` 均 0 错误。
  - P2-3：新增 `scripts/check_event_loop_bench.py`（跑基准并断言 offloaded `probe_gap_max_ms < 150ms` 且 `probes_during_slow >= 5`，退出码 0/1）；`.github/workflows/ci.yml` 新增 `perf-benchmark (non-blocking)` job（`continue-on-error: true`）；`web-gate` 增加 `npx tsc -p tsconfig.app.json --noEmit` 类型检查步骤。
  - 验收：`audit_ui_tokens.py` 硬编码 hex 82/11、任意值类 446/130（视觉 44、布局 402）；`ui_governance.test.ts` 5 passed；`tsc` / `eslint .` 0 错误；`check_event_loop_bench.py` 本地实测 1505.5ms → 34.4ms（43.7×）、探测 1 → 12 次，达标；`vite build` 成功；定向 vitest 通过。
- 后续批次：
  - 44 处视觉令牌类（`tracking-[..]` 14、`rounded-[..]` 14、`text-[..]` 13、`leading-[..]` 2）待设计评审后决定：注册为令牌（如 tracking 档位 / 设置页圆角族）或收敛到最近档位（需附明暗主题截图）。
  - 布局尺寸类 402 处保留白名单观测；重复度高的值（`max-w-[260px]`×10、`h-[18px]`×9、`min-w-[860px]`×7）可在组件重构时提取为组件级常量。
  - P2-2 已完成（见下表「P2-2 收敛批次」）；P2-1 第一批已完成（见「P2-1 拆分批次」）；剩余 `system_config_service.py` / `core/pipeline.py` 两个单一大类待下一批。

### Phase 3 附加批次（已完成，2026-12-19）
- 范围：P2-1 超大文件按职责拆分（第一批）+ P2-2 ad-hoc SQLite 连接收敛 + 第三批 `vite build` 复验。
- P2-1 第一批（仅移动 + re-export，不改行为）：
  - `src/core/config_registry.py` 5640→207 行：`SCHEMA_VERSION` / `_CATEGORY_DEFINITIONS` / `WEB_SETTINGS_HIDDEN_FROM_UI` / `_FIELD_DEFINITIONS` / `_DOC_*` / `_FIELD_HELP_METADATA` 移至 `src/core/config_registry_data.py`；查询/推导逻辑留原模块，数据表名全部 re-export；`build_schema_response()` 等输出与拆分前逐字段一致（8 分类 / 188 字段）。
  - `src/storage.py` 6185→4234 行：`Base` / `DatabaseSchemaMigration` / 57 个 ORM 模型 / `utc_naive_now` / `to_utc_naive_datetime` / `pool_code_key` / `INTELLIGENCE_ITEM_NULL_SCOPE_VALUE` / `_LLM_USAGE_*` 遥测常量移至 `src/db/orm_models.py`；原模块 re-export 全部 68 个名称，`Base.metadata.tables` 57 表逐列（名称/类型/可空/主键）对比 0 差异，`DatabaseManager` 112 个方法一致，`get_db`/`persist_llm_usage` 保持。
  - `src/analyzer.py` 5451→3914 行：`_MANAGED_KEY_ENV_NAMES`、占位符填充、内容完整性校验、趋势清洗、筹码结构可用性、决策稳定化、`get_stock_name_multi_source` 等 70 个纯函数移至 `src/analyzer_helpers.py`；`AnalysisResult` 45 字段与 `GeminiAnalyzer` 57 方法一致；原模块顶层导入的 `detect_market`/`get_placeholder_text`/`is_chip_placeholder_value`/`localize_chip_health`/`score_band_metadata` 保留为兼容 re-export；helpers 对 `AnalysisResult` 仅字符串注解，用 `if TYPE_CHECKING` 导入避免循环依赖。
  - `data_provider/base.py` 5551→5122 行：`_normalize_turnover`、`_prepare_local_daily_rows`、`estimate_cyq_distribution`、`unwrap_exception`/`summarize_exception`、`normalize_stock_code`、各市场判定、`_market_tag`、`is_bse_code`/`is_st_stock`/`is_kc_cy_stock`/`canonical_stock_code`、`STANDARD_COLUMNS`、`ETF_PREFIXES`、`DataFetchError`/`RateLimitError`/`DataSourceUnavailableError` 共 25 个符号移至 `data_provider/base_helpers.py`；`_cn_is_trading_session`/`cn_is_trading_session` 因测试直接打桩（8 处）保留在 `data_provider.base`；`BaseFetcher` 20 方法 / `DataFetcherManager` 129 方法一致。
  - 新增 `tests/test_module_split_reexports.py`（6 例）：解析原模块 `from <子模块> import (...)` 块逐个断言 `hasattr` 且对象身份一致、子模块不得在运行时反向导入自己的原模块（`TYPE_CHECKING` 注解例外）、历史 import 路径冒烟。
- 已完成：
  - 新增 `src/db/sqlite_connect.py`（`connect_sqlite`），`src/db/__init__.py` 导出；迁移 12 个服务模块的 12 处连接，行为参数逐处对齐（timeout 1/5/10/30、`row_factory`、WAL/`synchronous=NORMAL`/`busy_timeout`、WAL 失败的 `except sqlite3.Error` 兜底、建父目录），只读 URI 统一由 `Path.as_uri()` 生成（顺带修复含空格/`?`/`#` 路径的转义）。
  - `src/stock_platform/user_data.py` 2 处 `backup()` 成对连接列入白名单（非台账读写路径）。
  - 新增 `tests/test_sqlite_connect_convergence.py`（8 例）：AST 门禁禁止白名单外裸 `sqlite3.connect`；覆盖只读不建文件、只读拒写、`sqlite3.Row`、PRAGMA 生效与容错开关、含空格路径、`ensure_parent`。
  - 第三批 `vite build` 复验：首次因工作沙箱 safe-delete 守卫拦截 `static-stage/assets` 清理（155 个文件，阈值 50）失败，改用临时输出目录 `vite build --outDir <tmp> --emptyOutDir false` 验证成功（exit 0，built in 1m20s），`static-stage/` 未被污染；结论为第三批前端改动可正常打包。
- 验收：
  - `tests/test_sqlite_connect_convergence.py` 8 passed；受影响模块定向回归 **282 passed / 2 skipped**；`flake8`（E9,F63,F7,F82,F401,F841）0 错、`ruff check --select BLE001 src/services/` 全绿；14 个改动模块 import 冒烟通过。
- 验收（持续）：
  - `audit_ui_tokens.py`：硬编码 hex 稳定在 82（仅剩数据型分类色 70 + 测试断言 9 + 误匹配 3）；视觉令牌类 ≤ 42（非测试口径）只降不升；任意值类总量 ≤ 415 只降不升。
  - `tsc -p tsconfig.app.json --noEmit`、`eslint .`、`vite build` 全绿；`vitest` 定向通过；页面明暗主题截图对比无回归。
  - 拆分后所有既有 import 路径与测试保持不变。

---

## 7. UI 设计统一性规范落地评估

现状（已有基础，不需要推倒重来）：
- 令牌单一来源：`apps/dsa-web/src/index.css` 的 `DESIGN TOKEN FOUNDATION`（字号 9 档 12~22px、字重、行高、字距、颜色/间距/圆角/阴影/动效变量）。
- Tailwind 语义别名：`apps/dsa-web/tailwind.config.js` 将 `text-caption`、`rounded-panel` 等绑定到 CSS 变量。
- 统一覆盖层：`apps/dsa-web/src/ui-unified.css`（卡片表面、页眉、标签、等宽数字、焦点环），在 `main.tsx` 于 `index.css` 之后加载。
- 治理测试：`apps/dsa-web/tests/ui_governance.test.ts`（原生 `title` 改用 `data-tooltip`、hex 棘轮、任意值类棘轮）。

剩余缺口（`python scripts/audit_ui_tokens.py` 实测）：
1. 硬编码 hex：82 处 / 11 文件（Phase 3 已从 564 处/58 文件迁移 491 处）。剩余构成：数据型分类色 70（`utils/stockCategoryHelper.ts` 56、`components/category/StockCategoryManager.tsx` 14）、测试断言 9、注释/Issue 号误匹配 3（`#234` / `#528` / `#1596`）。
   - 处理原则：TS/TSX 统一用 `src/theme/tokens.ts` 的 `palette('key')`（运行时解析 `--palette-*` 返回 hex，可用于 canvas/图表库/SVG/内联样式/alpha 拼接），纯 CSS 用 `var(--palette-*)`；新增色值先登记到 `index.css` 色板段；面板域主题集中在 `--ifx-*` 段；分类色（`stockCategoryHelper` / `StockCategoryManager`）因随 API/DB 持久化，保持 hex 数据语义。
2. 任意值 Tailwind 类：446 处 / 130 文件（非测试口径 415 处 / 119 文件），已拆分为两类并各设棘轮：
   - 视觉令牌类 44 处 / 25 文件（非测试 42 / 23）：`tracking-[..]` 14、`rounded-[..]` 14、`text-[..]` 13、`leading-[..]` 2；颜色类已全部收敛为 `text-muted-foreground` / `text-primary` / `text-login-*` / `text-danger-alert` 等语义类，`rounded-[1.25rem]` 已映射 `rounded-3xl`。
   - 布局尺寸类 402 处 / 116 文件：宽高（`max-w-[260px]`、`min-w-[860px]`、`h-[18px]` 等）、定位（`bottom-[calc(4.5rem+env(safe-area-inset-bottom))]` 等）、安全区与 `calc()/min()/dvh`，按规范保留白名单、单列观测。
3. 落地节奏：Phase 3 按「图表 → 业务色 → 任意值类」三批，每批只做等价替换，跑 `tsc -p tsconfig.app.json --noEmit`、`eslint`、定向 `vitest` 与 `vite build`，并在 PR 附明暗主题截图。

---

## 8. 兼容性、风险与回滚

| 改动 | 兼容性 | 风险 | 回滚 |
| --- | --- | --- | --- |
| 认证/授权端点移入线程池 | HTTP 契约、响应模型、状态码、异常语义完全不变；协程签名保留 | 线程池槽位占用略增（24 槽下限已由 `_tune_concurrency_limits` 保证）；`request` 只读访问跨线程安全 | `git revert` 对应 4 个文件即可 |
| 新增测试/脚本 | 纯新增，无运行时影响 | 无 | 删除文件 |
| 后续 SQLite 连接池（未实施） | 需保证事务边界与写重试语义 | 跨线程连接复用、长事务占用连接 | 保留 `NullPool` 开关（环境变量）一键回退 |

未验证项：
- 未在真实高并发生产流量下压测本轮改动（本机仅做 ASGI 进程内并发与基准脚本验证）。
- 未执行前端全量 `vite build` / `vitest`（本轮未改前端代码；`tsc` 可用）。
- 未修改工作区中其他会话正在进行的 OHLC/扫描/ML 缓存相关未提交改动，二者互不冲突。

---

## 9. 附：关键命令

```bash
# 本轮回归
.venv/Scripts/python.exe -m pytest tests/test_event_loop_nonblocking.py -q
.venv/Scripts/python.exe -m pytest tests/test_auth_api.py tests/test_auth_status_setup_state.py \
  tests/test_platform_user_data.py tests/test_system_tree.py tests/test_api_health.py -q

# 基准
.venv/Scripts/python.exe scripts/bench_event_loop_blocking.py
.venv/Scripts/python.exe scripts/bench_event_loop_blocking.py --json

# SQLite 连接池基准 + 回归
.venv/Scripts/python.exe scripts/bench_sqlite_pool.py
.venv/Scripts/python.exe -m pytest tests/test_sqlite_pool.py tests/test_storage.py tests/test_config_registry.py -q

# UI 令牌漂移
.venv/Scripts/python.exe scripts/audit_ui_tokens.py
```

---

## 10. 预测核心与动态路由专项（同日追加）

### 10.1 评估范围与结论

本轮沿 `QuantScoringAggregator → EnhancedMLEngine → LocalMLEngine`、`/analysis/forecast → ForecastService` 两条实际调用链做静态审计与离线滚动复测，基准数据为 `data/quant_lab/bars/*.csv`（8 只大盘标的、每只 695 根日线）。结论是：预测链路的主要问题不是"模型不够复杂"，而是**标签定义、样本泄漏、概率校准、模型/数据版本绑定、路由语义与可观测性**；补齐这些基础项后，简单模型的样本外表现和无缓存耗时同时改善。没有引入新的训练依赖。

### 10.2 问题清单与优先级

| 优先级 | 问题 | 证据 | 本轮状态 |
| --- | --- | --- | --- |
| P0 | 三交易日标签把未到期窗口回填为负例 | `local_ml_engine.py` 旧 `future_high = high.shift(-3).rolling(3).max()`：`.shift(-3)` 之后 `.rolling(3)` 会把尾部 3 根算成 NaN，旧 `.astype(int)` 把 NaN 变成 0 | ✅ `training_labels()` 只返回完整 T+1..T+3 窗口标签，尾部为 NaN，不进训练 |
| P0 | 资金流 OLS 的收益标签包含未到期收益 | 旧 `future_ret = close.pct_change(3).shift(-3).fillna(0)`，尾部 3 天被当 0 收益 | ✅ `online_fit_fund_flow()` 用 `close.shift(3)/close-1` 并切掉尾部 3 行 |
| P0 | 自动路由会破坏"严格单选"既有契约 | `/forecast` 旧实现按 `FORECAST_ENGINE_MODE` 严格单选，失败不得静默换口径 | ✅ `FORECAST_AUTO_ROUTE` 默认 false；关闭时行为逐分支保持原语义，开启时才按候选链降级 |
| P1 | 概率未校准、`SVC(probability=True)` 的内生 Platt 使用样本内分数 | 旧 `svm_model.predict_proba()` 直接进融合 | ✅ `LinearSVC` + 时序折 out-of-fold margin 训练 `LogisticRegression`，融合权重固定为 tree 0.6 / margin 0.4 |
| P1 | 模型与 scaler/校准器/训练数据无版本绑定，可能加载后对另一份数据推理 | 旧持久化只有模型与时间戳 | ✅ `barrier-v7` 版本化 artifact + `model_fingerprint`；不一致时返回 50 分与 `error=Model/data mismatch` |
| P1 | 因子体系只覆盖动量/均线偏离，缺少区间位置与效率特征 | 旧 13 维特征中无日内区间位置、上涨占比、趋势效率 | ✅ 新增 `rsv20` / `up_fraction20` / `efficiency20`，沿用 Qlib Alpha158 的"当前可见窗口统计量"思路，不做未来归一化 |
| P1 | 路由没有负载、熔断、用户层级与行情状态维度 | 旧系统仅有全局单选配置 | ✅ 新增 `src/services/forecast_router.py`：regime/role 优先级、Power-of-Two 最闲选择、每进程并发上限、3 次失败/30s 熔断、候选链故障降级，响应附 `routing` 决策快照 |
| P1 | 配置注册表字段类型与 API 响应 Schema 不一致，系统配置接口 500 | `FORECAST_AUTO_ROUTE.default_value=False` 与 `OHLC_RANGE_WIDTH.data_type="float"` 均无法被 `SystemConfigResponse` 校验 | ✅ 默认值改为字符串 `"false"`，`float` 改为 `number`；88 例定向回归通过 |
| P2 | 自适应权重在部分模型无观测标签时被次优分数改变 | `EnhancedMLEngine._update_adaptive_weights()` 旧逻辑给未提供校准样本的模型统一 0.5 分 | ✅ 所有模型都有足量共同观测时才更新权重，否则保留声明先验 |
| P2 | 全市场扫描下相同日线重复训练 | 内容寻址缓存已存在，但并发同 key 仍可能重复训练 | ✅ `LocalMLEngine.load_or_train()` 复用 `BatchSingleFlight`，同代码+同指纹并发只训练一次 |
| P2 | 样本外评估未固化、精度提升无量化口径 | 仓库有 OHLC walk-forward 基准，但没有分类屏障基准 | ✅ 新增 `scripts/bench_ml_prediction.py`：`--out/--compare` 输出 Brier / accuracy / p50 / p95 并校验同一样本 |
| P2 | 8 标的样本不能代表全市场与完整牛熊周期 | 当前离线数据仅 2024-01-02 ~ 2026-11-17 | ⚠️ 保留为上线门槛：扩大标的池与 3~5 年周期后再决定是否默认开启 ML 权重 |

### 10.3 样本外量化结果

同一 688 个滚动窗口（180 根训练、步长 6、三交易日 2% 最高价屏障；旧模型与新模型使用完全相同的输入、标签与窗口）：

| 指标 | 工作树旧模型 | 本轮新模型 | 变化 |
| --- | ---: | ---: | ---: |
| 方向准确率 | 57.27% | 59.45% | **+2.18pp** |
| Brier Score | 0.247293 | 0.240535 | **-0.006758（-2.73%）** |
| 有效预测覆盖率 | 100% | 100% | 持平 |
| 单次训练+预测 p50 | 106.9ms | 90.0ms | **-15.8%** |
| 单次训练+预测 p95 | 135.3ms | 127.6ms | **-5.7%** |

准确率提升目标是"同一滚动样本上不低于 +2pp、Brier 不劣化"，已达成；p50/p95 同时下降，说明收益来自更好的标签/校准与更小的树规模，而不是堆叠算力。该结果**只针对上述 8 标的离线样本**，不构成实盘收益承诺；实盘收益还受交易成本、滑点与因子拥挤影响。

### 10.4 动态路由契约

- `FORECAST_AUTO_ROUTE=false`（默认）：沿用 `FORECAST_ENGINE_MODE` 严格单选；选中引擎失败直接返回错误。
- `FORECAST_AUTO_ROUTE=true`：先按 `FORECAST_ENGINE_MODE` 得到配置口径，再综合：
  1. **行情**：`trend_up/bull` 允许高成本引擎优先；`trend_down/bear/crash` 优先本地引擎；`range` 优先本地引擎+随机游走基线；未知行情保持配置口径优先。
  2. **用户层级**：`viewer` 不进入 Kronos；`trader/manager/admin` 可按行情进入 Kronos。
  3. **负载**：每个引擎在途上限 Kronos 2 / engine 4 / random 8；在偏好前两名中用 Power-of-Two 选择最闲者。
  4. **熔断**：连续 3 次失败熔断 30s；冷却期内不接入被熔断引擎，冷却结束且该引擎无在途请求时仅允许一个半开探测，成功后闭合、失败后重新冷却。
  5. **降级**：目标失败后按候选链继续尝试，响应 `routing.attempts` 与 `routing.failover` 记录过程；`fast_only` 永不进入 Kronos。
- 响应新增可选字段 `ForecastResponse.routing`，仅在动态路由开启时填充，旧客户端忽略即可。
- 对标来源：vLLM Router 的 least-loaded / circuit breaker、Ray Serve 的负载失衡回退、KServe InferenceGraph 的显式 Switch/Splitter 语义；没有引入这些项目的运行时依赖。

### 10.5 验证与未覆盖项

```
pytest tests/test_forecast_router.py tests/test_ml_prediction_contract.py \
       tests/test_local_ml_cache.py tests/test_quant_scan_gate_and_mlguard.py \
       tests/test_forecast_deterministic_api.py tests/test_config_registry.py \
       tests/test_quant_scoring_aggregator.py
ruff check + flake8 critical + py_compile（本轮改动文件）
apps/dsa-web: npx tsc -p tsconfig.app.json --noEmit + eslint（两处配置文案文件）
apps/dsa-web: npm run lint（0 errors / 173 既有 warnings）+ vite build（隔离 outDir，build 成功）
python -m scripts.bench_ml_prediction --out after.json --compare before.json
```

全量离线套件（`-m "not network"`）：修复配置 Schema 前为 **7765 passed / 7 skipped / 11 failed**（耗时 1328s）；其中 6 个 `test_system_config_api` 失败由本次新增配置项的 `default_value=False` 触发，另有 `OHLC_RANGE_WIDTH.data_type="float"` 的工作树既有漂移，已一并修复并用 `test_system_config_api + test_config_registry + test_ohlc_range_width` 88 例复验通过。修复后补跑全量：**7769 passed / 7 skipped / 7 failed**（耗时 1478s），配置接口相关 6 个失败全部消失；失败数净减 4（6 个已修、3 个顺序敏感用例偶发新增、上一轮 1 个迁移用例本轮未复现），deselected/skip 口径未变。

剩余 7 个失败分两类，均非本轮改动引入：
- 稳定复现的既有漂移 4 个：`test_api_schema_pydantic` 的 `DecisionSignalCreateRequest` 静态 OpenAPI 缺 `prediction_id` / `dimensions`；`test_forecast_klines_snapshot` 三个 Kronos 快照数值漂移（例如 `interval_width_pct` 1.03 vs 1.87、`upper_bound_95` 6.61 vs 6.6）。
- 全量顺序/系统负载敏感的偶发失败 3 个：`test_akshare_history_timeout::test_akshare_call_with_timeout_returns_promptly`（0.5s 时限断言受多进程负载影响）、`test_auth_api::test_auth_settings_enable_with_existing_password_requires_current_password`（auth 全局状态/环境变量跨用例影响）、`test_tracked_prediction_tag::test_legacy_db_gets_column_migrated`（`DatabaseManager` 单例与测试库路径在全量顺序下耦合）。这 3 例在单用例隔离运行（3 passed / 5.16s）和整文件运行（37 passed / 7.26s）中均通过；上一轮全量失败的 `test_storage` 历史库迁移本轮未复现、改为另一个迁移用例偶发失败，进一步印证其顺序敏感性。

已知未覆盖：
- 未在真实生产并发流量下验证路由熔断；本轮只做进程内 12 线程 acquire 压测（通过上限 4）。
- 未改 Kronos 模型本身；动态路由只改变引擎选择，不提高 Kronos 的固有准确率。
- 前端已执行 `npm run lint`（0 errors / 173 既有 warnings）和隔离目录 `vite build` 成功；未对配置文案改动补截图（非布局/交互变更）。

### 10.6 回滚方式

1. 将 `FORECAST_AUTO_ROUTE` 设为 `false`（或不配置），预测接口恢复严格单选语义。
2. 删除 `data/models/*_ml.pkl` 与 `data/models/predict_cache/*.json` 后重跑扫描，回到无缓存状态；旧模型 artifact 因版本不匹配不会误加载。
3. 代码级回滚：本轮改动文件已逐份备份在工作树之外的临时目录，可按文件恢复；不需要数据库迁移。

## 11. 预测四价口径与休市「现价」修复（用户截图反馈）

### 11.1 现象与根因

用户两张截图指向同一只 688182：临时待确认卡显示预测 H/L/C = 19.21 / 17.75 / 18.94、现价 17.97；个股卡显示预测 O/H/L/C = 18.22 / 18.54 / 17.87 / 17.87、行情四价 C = 17.97，且明确标注「CN · 非交易日」。两条链路各自的数据都能在台账中对上，但口径不一致：

- 临时候选的 `trade_date` 按「自然交易日」取最近交易日（当时实际为 `2026-12-18`），首次生成时写入当时的榜单目标日 `2026-12-18`；其后台账全量批次把目标日推进到 `2026-12-21` 并改写了四价，但 `ensure_today()` 只在决策字段缺失时回填，目标日已变却仍被视为幂等，卡片继续展示旧预测。实测 `effective_trade_date=2026-12-18`、`rank_target_date=2026-12-21`。
- 非交易时段行情接口返回的 `price` 是最近交易日收盘价，但两处前端统一标注为「现价」，并用它计算「贴近低点」「价位合理」等时点结论；休市时这些结论没有实时含义。

### 11.2 修复

- `src/stock_platform/temp_holdings.py`：探测当前榜单目标日；pending 候选目标日落后时，用新榜单整体刷新名次、目标日、H/L/C、预期涨幅、成交概率、精度标签。未进入新榜单的 pending 行标记为 `expired` 并退出当日候选；新进入榜单的代码补建 pending 行；已确认行保留当时的决策快照，仅允许历史库缺字段回填。
- `apps/dsa-web/src/components/holdings/TempHoldingsPanel.tsx`：只有 `quote.isTrading === true` 才把行情价传给触价信号、入手决策和价位游标；否则显示「最新收盘 + 日期」、入手徽标改为「待开盘」，结论明确写「最近收盘价，开市后再判断价位」，不展示基于旧收盘价的时点理由。HLC 块补上可核对的目标日。
- `apps/dsa-web/src/components/history/StockBarItem.tsx`：非盘中时行情四价行标签由「实」改为「近」，tooltip 写明「收=最近交易日收盘价，不是现价」；顶部价格前加可见「收」字，避免继续被读成实时现价。

### 11.3 验证与边界

- 后端：`tests/test_temp_holdings.py` 11 passed，新增用例覆盖目标日推进后的 pending 刷新、已确认行不可变、未入选行退出；`py_compile` 与 flake8 critical 全绿。
- 前端：history/holdings 两目录 181 passed，其中新增非交易时段口径断言；`tsc -p tsconfig.app.json --noEmit` 0 错；改动文件 eslint 0 error（2 处既有 warning 与本次无关）。
- 边界：只改展示与候选快照刷新语义，不改预测模型、不写数据库迁移；历史确认记录仍保留当时的预测依据。回滚直接恢复上述 3 个文件即可，旧候选会在下一次目标日推进时重新对齐。

## 12. 交易监控实时价格口径修复（用户截图反馈）

### 12.1 现象与根因

用户第三张截图指向「交易监控 · LC × OHLC」全量视图：在非交易时段仍展示强交易信号。链路核对确认 `TradingMonitorService.all_market_strong_signals()` 直接对全市场行情快照调用 `evaluate(prediction, quote, ...)`；而休市时 `quote.price` 是最近交易日收盘价（非实时现价），用它评测「下一交易日预测是否触及 LC × OHLC 屏障」会生成没有实时含义的伪强信号。这与 §11 的「未开盘没有现价」是同一口径问题在盯盘链路的延伸。

### 12.2 修复

- `src/services/trading_monitor/service.py`：构造函数新增可注入 `session_checker`（默认 `is_trading_session`，测试可强制盘中）。`all_market_strong_signals()` 在缓存判断之前先判会话；非交易时段直接早退——作废 `_all_strong_cache` / `_last_all_market_snapshot`、不调用 provider 取数、不执行 `evaluate`，返回 `session_active=false`、`quoted=0`、`evaluated=0`、`strong_total=0`、`signals=[]` 及 note「非交易时段无实时现价，已跳过强信号评测；行情价仅为上一交易日收盘」；交易时段返回的 `base` 增加 `session_active=true`。
- `apps/dsa-web/src/api/tradingMonitor.ts`：`AllStrongSignalsSnapshot` 增加可选 `sessionActive` 字段。
- `apps/dsa-web/src/components/dashboard/TradingMonitorPanel.tsx`：顶部状态徽标按 `liveSession` 显示，非交易时段为「非交易时段」；全量视图增加 `tm-non-trading-banner` / `tm-non-trading-note`，展示 note 或兜底文案；空态文案在 `!liveSession` 时为「非交易时段不生成实时强信号」，避免继续展示「全市场当前无强交易信号」造成的误读。

### 12.3 验证、边界与回滚

- 后端：`tests/test_trading_monitor.py` 19 passed，新增用例断言非交易时段 provider 未被调用、盘中缓存被作废、`session_active=false` 且 note 含「非交易时段」；既有构造点统一注入 `session_checker=lambda: True` 保持原语义。
- 前端：`TradingMonitorPanel.test.tsx` 定向 6 passed（新增非交易时段不展示旧收盘价强信号用例），`tsc -p tsconfig.app.json --noEmit` 0 错，改动文件 eslint 0 error。
- 边界：只在全市场强信号评测入口增加会话门与展示口径，不改单只盯盘/告警推送链路、不改预测模型、无数据库迁移。回滚恢复上述 3 个文件即可；`session_checker` 默认仍取 `is_trading_session`，不配置时行为即本次修复口径。

### 12.4 二次反馈：旧后端快照 + 前端兜底缺口（同日追加）

用户再次截图反馈：徽标已正确显示「非交易时段」，但全量视图仍列出 112 只强信号、显示「全量已扫描 / 已评测 5412 / 强信号 112」。证据链：

- 徽标为「非交易时段」说明 `liveSession=false` 算对了，其回退来源是 focused 快照 `data.sessionActive=false`（后台线程在非交易时段 `set_session_active(False)`）。
- banner 未出现、统计卡仍展示，说明全量快照 `allData` 里**没有** `sessionActive` 字段——原 banner 条件写死 `allData?.sessionActive === false`，字段缺失时不成立，于是落入「全量已扫描」分支把旧信号全部渲染。这是**运行中的后端进程尚未加载 §12.2 服务端改动**的典型表现（返回的是旧逻辑产物）。截图时间 2026-12-20（周日）02:20，`is_trading_session()` 返回 false，服务端判定口径本身正确，重启后即生效。

修复原则：**前端不能依赖后端一定带 `sessionActive`**，以自己算出的 `liveSession` 为唯一门控，fail-closed。`TradingMonitorPanel.tsx` 本次调整：

- `viewEnabled` / `liveSession` / `rows` 上移到统一声明处；`rows = liveSession ? (isAll ? allSignals : data.signals) : []`，非交易时段信号列表强制为空。
- banner 条件由 `allData?.sessionActive === false` 改为 `!liveSession`，note 用 `allData?.note`，字段缺失也能显示提示。
- 「全量已扫描」分支条件改为 `isAll && liveSession`。
- 全量 statsCards 在 `!liveSession` 时四项统一显示「—」；summary 的强信号数与展示数在 `!liveSession` 时置 0；限流开关加 `liveSession` 前置条件。
- focus 空态增加 `!liveSession` 分支「非交易时段不生成实时信号」。

这样即使后端仍是旧进程、返回带 signals 的脏快照，前端也不会展示任何基于旧收盘价的强信号；服务端重启后行为一致。

验证：`TradingMonitorPanel.test.tsx` 定向 **7 passed**（新增用例精确复现"全量旧快照带回 signals 且缺 sessionActive、仅 focused 标 non-trading"），`tsc --noEmit` 0 错，改动文件 eslint 0 error；盯盘核心 + 链路对齐守卫回归 45 passed。

部署说明：本次前端 fail-closed 无需后端重启即可消除错误展示；要让服务端也真正不取数/不评测（省去全市场扫描开销），需重启后端进程加载 §12.2 的早退逻辑。
