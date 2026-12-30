# 修复条目不变量清单（2026-12-28）

数据源：`docs/CHANGELOG.md` 中全部 `- [修复]` 条目，共 371 条；由 `scripts/build_invariant_inventory.py` 生成。

分类是按关键词的初稿，用于把修复分桶到可执行的测试类型，不替代逐条判定。

## 分类统计

| 类别 | 条数 | 对应验证手段 |
| --- | --- | --- |
| UI/示例回归 | 137 | 组件测试 / 截图回归 |
| 并发/状态不变量 | 63 | 并发交错测试 + 状态机属性 |
| 契约/配置守卫 | 58 | AST/静态守卫 + 契约测试 |
| 数据源/容错不变量 | 51 | fail-open/降级属性测试 |
| 纯函数/属性测试候选 | 28 | Hypothesis 属性测试 / 有限域穷举 |
| 待人工判定 | 27 | 人工阅读后归类 |
| 工程/CI 守卫 | 7 | 静态脚本守卫 |

## 全量条目

| # | 类别 | 标题 | 涉及文件/标识 |
| --- | --- | --- | --- |
| 1 | UI/示例回归 | 左栏实时推理中枢状态圆点及调色板背景透明 | `index.css`, `bg-amber-500/10`, `tests/ui_governance.test.ts` |
| 2 | UI/示例回归 | 左侧导航「回到顶部」去重并移至退出上方 | — |
| 3 | 并发/状态不变量 | 12-24 次日预测缺口批量回溯补录与回测收尾 | `scripts/backfill_next_day_forecast_batch.py` |
| 4 | 并发/状态不变量 | 全数据仓中间交易日缺口定向补全 | `scripts/backfill_warehouse_missing_dates.py` |
| 5 | 并发/状态不变量 | 动态预测路由熔断冷却与半开探测 | — |
| 6 | 契约/配置守卫 | 旧版多节点 WebNode 调试 CORS 限制为本地来源 | — |
| 7 | UI/示例回归 | 首页 Agent 预测 OHLC 统一校验与实际绘制 | — |
| 8 | UI/示例回归 | 多周期 K 线图与首页行情场景边界收敛 | — |
| 9 | 契约/配置守卫 | OHLC walk-forward 快照比较不再对缺失指标静默放行 | — |
| 10 | 契约/配置守卫 | 组合回测统一涨跌停撮合并收紧 walk-forward 日期契约 | — |
| 11 | UI/示例回归 | 首页 Agent 场景明确行情类型与时效 | — |
| 12 | 纯函数/属性测试候选 | 预测 OHLC 按统一核心规则处理市场、ST 与上市窗口 | — |
| 13 | UI/示例回归 | 首页页眉宽屏汉堡按钮误显与日志显隐开关失效 | `ui-unified.css` |
| 14 | 契约/配置守卫 | 脚本直跑 sys.path 引导收敛 | `scripts/test_minute_data.py`, `bench_ml_prediction.py`, `eval_baseline.py`, `tests/test_python_env_resolution.py`, `scripts/*.py` |
| 15 | 契约/配置守卫 | 本地/CI Python 解释器解析收敛（Phase 1 工程化可靠性） | `scripts/_python_env.sh`, `scripts/test.sh`, `scripts/ci_gate.sh`, `./scripts/ci_gate.sh deterministic`, `tests/test_python_env_resolution.py` |
| 16 | 并发/状态不变量 | 全量回归复跑收敛本会话 P0/P1 引入的 9 个回归 + 2 个隔离缺陷 | `single_instance.py::acquire()`, `test_main_schedule_mode.py`, `config_registry_data.py`, `config-drift-baseline.json`, `test_docker_entrypoint.py`, `shared_attempt_limiter.py` |
| 17 | UI/示例回归 | UI 布局合理性深度核查全量修复（滚动容器统一 / z-index 分层 / 移动底栏避让 / 工具页内嵌 / 44px 热区与宽表滚动） | `apps/dsa-web/src/utils/scrollRoot.ts`, `index.css`, `top-[50px]/md:top-[52px]`, `tests/ui_governance.test.ts`, `grid-rows 0fr/1fr`, `tsc -p tsconfig.app.json --noEmit` |
| 18 | UI/示例回归 | 交易监控全量强信号在非交易时段误用旧收盘价 | `tradingMonitor.ts`, `TradingMonitorPanel.tsx`, `tests/test_trading_monitor.py`, `tsc -p tsconfig.app.json --noEmit`, `docs/system-optimization-audit-2026-12-19.md` |
| 19 | UI/示例回归 | 预测四价口径与休市现价冲突 | `tests/test_temp_holdings.py` |
| 20 | 契约/配置守卫 | 配置注册表 Schema 类型对齐 | `/api/v1/system/config` |
| 21 | 并发/状态不变量 | 修复深优化批次遗留缺陷并清理重复装饰器 | `src/services/quant/local_ml_engine.py::fit_temporal_svm`, `src/agent/skills/router.py::_detect_regime`, `tests/test_multi_agent.py::test_detect_regime_volatile_on_neutral_heavy_volume`, `data_provider/base.py`, `src/agent/skills/router.py`, `src/services/decision_signal_service.py` |
| 22 | 并发/状态不变量 | forecast 附加自评估缓存漏传 top_p，导致非默认 top_p 请求永远读不到刚写入的评估 | `src/services/kronos/evaluation.py::_cache_key`, `api/v1/endpoints/analysis.py::forecast_klines`, `tests/test_forecast_evaluation_top_p_contract.py`, `test_kronos_evaluation.py` |
| 23 | UI/示例回归 | 重复 serve-only 实例拖垮事件循环导致前端「网络连接异常 / 连接上游服务超时」 | `/api/v1/health`, `main.py`, `tests/test_main_schedule_mode.py`, `test_main_schedule_mode.py` |
| 24 | UI/示例回归 | 交易日历越界降级把元旦误判为交易日 | `tests/test_trading_calendar_oob.py`, `/health`, `/docs`, `/openapi.json` |
| 25 | UI/示例回归 | 全链路对齐评估 P0 打磨：修复评估自证漏洞 + 固化收盘口径守卫 | `live-market-reconciliation-2026-12-12.json`, `scripts/guard_four_price_caliber.py` |
| 26 | 纯函数/属性测试候选 | 甲乙评分卡「四价口径对照」同源冗余 | — |
| 27 | UI/示例回归 | 网络异常弹窗文案自相矛盾 | `/api/v1/auth/status` |
| 28 | 数据源/容错不变量 | 榜单 HL 触价提醒跨日错配 BUG | — |
| 29 | UI/示例回归 | 持仓 OHLC 预测条只占左侧一小块、右侧大片空白 | — |
| 30 | UI/示例回归 | 持仓决策区在真实数据下恒不显示的 bug | — |
| 31 | 并发/状态不变量 | 回测结果表每次数据库初始化都被无谓重建 | — |
| 32 | UI/示例回归 | 预测台账 K 线日期停滞 | — |
| 33 | UI/示例回归 | 次日四价「全市场分布」涨跌家数口径不可见 | `stats.up/down/flat` |
| 34 | 并发/状态不变量 | DataCleaner 时间断层误报与日志刷屏 | `tests/test_data_preprocessing.py` |
| 35 | 数据源/容错不变量 | DataSourceManager 可用性检查异常不再中断降级链 | — |
| 36 | 待人工判定 | 中控台水印长名称显示不完整 | `maxWidth: 100%/密度` |
| 37 | UI/示例回归 | 预测台账内联 K 线图长时间空白 | — |
| 38 | UI/示例回归 | K 线图/抽屉被后台批量 K 线请求堵住（2026-12-02 日志定位） | `/api/v1/kline` |
| 39 | UI/示例回归 | Kronos 预测图表日K默认视窗过密 | — |
| 40 | 数据源/容错不变量 | Tushare fallback 加固（上游修复移植 2026-12-01 B4，#2625） | `data_provider/tushare_fetcher.py` |
| 41 | 并发/状态不变量 | 调度器关机唤醒与实例隔离（上游修复移植 2026-12-01 D5，#2630） | `src/scheduler.py`, `close()/__del__` |
| 42 | 并发/状态不变量 | 上游修复移植批次一（2026-12-01，D1-D4，源自 ZhuLinsen/daily_stock_analysis #2626/#2606/#2587/#2636/#2627/#2658） | — |
| 43 | 契约/配置守卫 | 全系统完整性核查（2026-12-01）：全量测试 6900 项失败/错误全部归因清零（78 个失败位） | `main.py --generate-daily-review`, `repair_verified/list_recent/prune/load_samples`, `.claude/reviews/system-integrity-review-2026-12-01.md` |
| 44 | 契约/配置守卫 | M15：`server.py` 直跑不再默认 watch 模式（审计项关闭） | `python server.py`, `main.py` |
| 45 | 并发/状态不变量 | M11 收口：通知渠道传输层重试策略统一（审计项关闭） | — |
| 46 | 工程/CI 守卫 | 测试顺序污染：runtime scheduler handoff 残留跨套件泄漏 | — |
| 47 | 并发/状态不变量 | M19b：配置热重载后 agent_core 子系统读旧值（实质缺陷） | `src/agent_core/settings.py`, `core/config_manager.py`, `agent_core/settings.py` |
| 48 | 待人工判定 | 两个存量测试失败 | — |
| 49 | 数据源/容错不变量 | 测试假绿风险（审计 M23） | `tests/test_stock_code_bse.py`, `try/except ImportError`, `pytest tests/test_stock_code_bse.py` |
| 50 | 契约/配置守卫 | 移除后端 `DSA_DESKTOP_MODE` 鉴权豁免残留 | `api/v1/endpoints/system_config.py`, `src/services/alphasift_service.py`, `src/services/system_config_service.py`, `src/stock_platform/user_system_config.py`, `401/403` |
| 51 | UI/示例回归 | 活动埋点 `visibilitychange` 监听器泄漏 | `apps/dsa-web/src/hooks/useActivityTracker.ts` |
| 52 | UI/示例回归 | 首页「推理中枢」在开发环境恒显示「离线」 | `apps/dsa-web/src/utils/wsClient.ts`, `apps/dsa-web/vite.config.ts`, `window.location.host/ws`, `/ws` |
| 53 | UI/示例回归 | 首页「盯盘工作台」HUD 与「推理中枢」胶囊重叠 | `apps/dsa-web/src/components/home/AgentTradingScene.tsx` |
| 54 | 并发/状态不变量 | 日线仓库增量刷新改为分批「先取数、后落库」，避免整轮刷新被 DuckDB 连接冲突打断 | `scripts/build_daily_warehouse.py` |
| 55 | UI/示例回归 | 后端访问日志脱敏过滤器导致事件循环卡死 | `api/app.py`, `/api/v1/health` |
| 56 | 纯函数/属性测试候选 | 四价强弱榜 `_resolve_target_date` 最新日阈值放宽 | `src/services/ledger_four_price_rank.py` |
| 57 | UI/示例回归 | 「我的持仓」个股行点击跳转中控台 | `apps/dsa-web/src/components/holdings/HoldingsSummaryBar.tsx`, `apps/dsa-web/src/components/dashboard/FourPriceRankPanel.tsx`, `apps/dsa-web/src/components/dashboard/T0WatchlistPanel.tsx` |
| 58 | 契约/配置守卫 | 平台会话解析不再阻塞 API 事件循环 | `api/middlewares/auth.py` |
| 59 | UI/示例回归 | 治理 py_mini_racer(V8) 导致的 API 进程原生崩溃 | `data_provider/akshare_fetcher.py` |
| 60 | UI/示例回归 | 前端请求超时从 90s 收紧到 30s，超时不再自动重试 | `apps/dsa-web/src/api/index.ts` |
| 61 | 契约/配置守卫 | 修复部分 SQLAlchemy 版本下 API 启动时 `CreateTable` 导入失败 | `src/storage.py`, `tests/test_storage_fk_migration.py` |
| 62 | 并发/状态不变量 | `cleanup_old_data` 清理 `analysis_history` 时外键约束失败、整个表被跳过 | `src/storage.py` |
| 63 | 待人工判定 | 全库 9 条 NO ACTION 外键扫描 | `src/` |
| 64 | 并发/状态不变量 | 修复池分析进程并发取筹码分布导致的 SIGSEGV | `py_mini_racer.py:__init__`, `akshare/stock_feature/stock_cyq_em.py`, `data_provider/akshare_fetcher.py::_fetch_cyq`, `data_provider/akshare_fetcher.py` |
| 65 | 并发/状态不变量 | 全量周期进程 SIGSEGV 崩溃遗留孤儿锁，把后续 7 次触发全部挡住 3.5 小时 | `src/services/pool_reanalysis.py`, `tests/test_pool_reanalysis.py`, `code=killed, status=11/SEGV`, `data/pool_reanalysis_state.db.lock` |
| 66 | 数据源/容错不变量 | akshare 1.20.44 起指数日线接口更名，大盘研判与指数 K 线取数整体失败 | `data_provider/akshare_fetcher.py`, `src/services/market_review_service.py`, `api/v1/endpoints/kline.py`, `src/services/quant/market_regime.py` |
| 67 | 并发/状态不变量 | akshare 1.20.x 移除 `stock_individual_info_em` 的 `timeout` 形参，行业归属兜底抛 `TypeError` | `data_provider/akshare_fetcher.py` |
| 68 | 契约/配置守卫 | 配置注册表补齐 `.env.example` 中 5 个未注册键 | `src/core/config_registry.py`, `tests/test_config_registry.py` |
| 69 | UI/示例回归 | API lifespan 启动的 acceptance / pool 预热调度线程未在 shutdown 停止，跨用例遗留后在临时目录建库锁库（WinError 32） | `api/app.py`, `src/services/acceptance/runner.py`, `src/services/acceptance/__init__.py`, `src/services/pool_analysis_cache.py`, `src/core/kline_predictor.py`, `src/services/stock_value_service.py` |
| 70 | 并发/状态不变量 | 看守线程被遗弃后仍占着 per-fetcher 实例锁，调用方主线程无限等锁导致全市场台账卡死 | `data_provider/base.py`, `data_provider/yfinance_fetcher.py` |
| 71 | 契约/配置守卫 | 四价台账「写入时序」误杀跨零点与盘中重算批次 | `src/services/ledger_four_price_rank.py`, `tests/test_ledger_four_price_rank.py` |
| 72 | UI/示例回归 | 修复接口缺字段导致整页白屏 | `apps/dsa-web/src/components/common/PredictionPanel.tsx`, `apps/dsa-web/src/components/sim/SimExecutionPanel.tsx`, `apps/dsa-web/src/components/sim/SimPerformancePanel.tsx` |
| 73 | UI/示例回归 | 个股栏 `limit=500` 因历史非法 JSON 整页报错 | `src/storage.py`, `tests/test_analysis_history.py` |
| 74 | 并发/状态不变量 | 综合评分批量端点阻塞事件循环导致整站无响应 | `api/v1/endpoints/jiayi_score.py`, `src/services/quant/jiayi_composite_score.py`, `src/services/stock_pool.py`, `/api/v1/jiayi-score/stocks` |
| 75 | UI/示例回归 | 中控台水印瓦片互相叠字，且字号滑杆被格子钳死 | `apps/dsa-web/src/utils/watermarkLayout.ts`, `pages/home/SelectedReportWorkspace.tsx`, `components/settings/ConsoleWatermarkCard.tsx` |
| 76 | 数据源/容错不变量 | `dsa-ledger-market` 每天超时被杀，全市场台账留存不完整 | `docker/systemd/dsa-ledger-market.{service,timer}`, `MemoryHigh=1200M/MemoryMax=1600M` |
| 77 | 契约/配置守卫 | T+0 固定预测四价停在旧目标日（下一交易日已生成却仍显示前一日） | `src/services/quant/jiayi_composite_score.py`, `src/services/kronos/next_day_ledger.py` |
| 78 | 契约/配置守卫 | `KRONOS_NEXT_DAY_BAND_SCALE` 会把 v4 校准静默关掉，且线上长期处于"未加宽"状态 | `src/services/quant/jiayi_composite_score.py`, `legacy/v2/v3` |
| 79 | 契约/配置守卫 | 补齐 `.env.example` 中 6 个未注册 key | `src/core/config_registry.py` |
| 80 | UI/示例回归 | 个股栏预LC排序与卡片展示口径不一致，脏数据会参与排名 | `apps/dsa-web/src/components/history/StockBar.tsx`, `apps/dsa-web/src/components/history/__tests__/StockBar.test.tsx` |
| 81 | UI/示例回归 | 个股栏与中控台「下一交易日」四价统一为入库台账口径，与四强榜同源 | `src/services/quant/jiayi_composite_score.py`, `src/services/kronos/next_day_ledger.py`, `api/v1/endpoints/jiayi_score.py`, `apps/dsa-web/src/api/jiayiScore.ts`, `apps/dsa-web/src/components/common/PredictionPanel.tsx`, `tests/test_jiayi_display_fallback.py` |
| 82 | 契约/配置守卫 | 盘前类目影响评估读错索引分组键，导致次日四价闸门长期误判「外盘快照缺失」 | `src/services/quant/category_impact_assessment.py`, `tests/test_category_impact_assessment.py` |
| 83 | 数据源/容错不变量 | 日线仓量纲互校在放量日误丢合法行，补跑后仍留单日缺口 | `scripts/build_daily_warehouse.py`, `tests/test_daily_warehouse_pool.py`, `amount / volume ≈ close` |
| 84 | UI/示例回归 | 个股页眉 PE(TTM) 使用原生 `title` 触发 Web UI 治理校验失败 | `apps/dsa-web/src/components/dashboard/MarketForceContextHeader.tsx`, `tests/ui_governance.test.ts` |
| 85 | UI/示例回归 | 中控台 PE(TTM) 误用静态市盈率字段导致盈利股显示亏损 | `src/services/stock_valuation_service.py` |
| 86 | 并发/状态不变量 | 预测 OHLC 数据链路加固：分片失败不丢数据、单票异常不拖垮整批、非有限值出库清洗 | `apps/dsa-web/src/api/jiayiScore.ts`, `api/v1/endpoints/jiayi_score.py`, `src/services/next_day_live_monitor.py`, `src/services/quant/jiayi_composite_score.py` |
| 87 | 并发/状态不变量 | 「分钟级动态预测」引擎永远显示「已完成 0 轮」且个股恒为「--持有/50%/无止损目标」 | `src/services/intraday_execution_service.py`, `api/v1/endpoints/intraday.py`, `api/app.py`, `tests/test_intraday_execution_service.py`, `/api/v1/intraday/watch` |
| 88 | 并发/状态不变量 | 机房内分钟K线只有东财一条路，被判死导致预测长期「数据不足」 | `data_provider/akshare_fetcher.py`, `data_provider/base.py`, `docs/intraday-quant-standard.md`, `tests/test_akshare_minute.py` |
| 89 | 数据源/容错不变量 | 偏差校验读实时行情字段口径不一致，导致三项判定在真实链路失效 | `src/services/prediction_deviation_guard.py`, `tests/test_prediction_deviation_guard.py` |
| 90 | UI/示例回归 | 偏差校验面板把「状态读取失败」显示成「已停用」 | `apps/dsa-web/src/components/dashboard/PredictionDeviationGuardPanel.tsx`, `apps/dsa-web/src/components/dashboard/__tests__/PredictionDeviationGuardPanel.test.tsx`, `enabled/disabled/unknown` |
| 91 | 工程/CI 守卫 | PR 静态检查对删除文件报 E902 导致必失败 | `.github/workflows/pr-review.yml` |
| 92 | UI/示例回归 | 四价强弱榜「全市场覆盖」分母小于合并样本导致覆盖率超过 100% | `src/services/ledger_four_price_rank.py`, `tests/test_ledger_four_price_rank.py`, `5279/5375` |
| 93 | UI/示例回归 | 个股栏代码写法不统一导致行情/预测/游资/目标价提醒查不到 | `apps/dsa-web/src/utils/stockCode.ts`, `components/history/StockBar.tsx`, `hooks/usePriceAlert.ts` |
| 94 | UI/示例回归 | 资讯信号头部「刷新」按钮在 320px 窄栏被竖排成两行 | `apps/dsa-web/src/components/history/NewsSignalList.tsx` |
| 95 | 契约/配置守卫 | 个股栏池条目只增不删导致列表长期膨胀 | `apps/dsa-web/src/stores/stockPoolStore.ts`, `stores/__tests__/stockPoolStore.poolBar.test.ts` |
| 96 | UI/示例回归 | 一键评估状态轮询连续失败后无限重试 | `apps/dsa-web/src/components/history/StockBar.tsx` |
| 97 | UI/示例回归 | 重新分析回调传入未清洗的股票名 | `apps/dsa-web/src/components/history/StockBarItem.tsx` |
| 98 | UI/示例回归 | 个股栏「触及止损 / 做T机会」摘要与卡面口径分裂 | `apps/dsa-web/src/utils/stockBarSignals.ts`, `components/history/StockBar.tsx`, `StockBarItem.tsx` |
| 99 | UI/示例回归 | 集合竞价徽标在非竞价时段与推断档伪造量能 | `apps/dsa-web/src/components/history/StockBarItem.tsx`, `components/auction/CallAuctionBadge.tsx` |
| 100 | UI/示例回归 | 降级预测仍展示预测四价、置顶不持久、目标价提醒误判 | `apps/dsa-web/src/components/history/StockBarItem.tsx`, `StockBar.tsx`, `components/history/__tests__/*` |
| 101 | 待人工判定 | 引擎台账补「高低振幅地板」 | `src/services/kronos/next_day_ledger.py` |
| 102 | 工程/CI 守卫 | 调优脚本 `--ledger` 参数无效 | `scripts/experiment_next_day_tuning.py`, `tests/test_experiment_next_day_tuning.py` |
| 103 | UI/示例回归 | T+0 监控矩阵预测 H/L 提醒文案回退成键名 | `apps/dsa-web/src/i18n/uiTextAuto.ts` |
| 104 | UI/示例回归 | 个股栏切换/刷新时卡片列表抖动 | `apps/dsa-web/src/components/history/StockBar.tsx` |
| 105 | UI/示例回归 | 个股栏卡片悬停操作条遮挡「监」按钮与名称/代码 | `apps/dsa-web/src/components/history/StockBarItem.tsx` |
| 106 | UI/示例回归 | 个股栏卡片股票名称被状态标签挤截断 | `apps/dsa-web/src/components/history/StockBarItem.tsx` |
| 107 | UI/示例回归 | 页面快照分片覆盖导致采集数据丢失 | `api/v1/endpoints/crawler.py` |
| 108 | UI/示例回归 | 资金画像非方向性指标被误标涨跌色 | `apps/dsa-web/src/components/dashboard/MarketForceContextHeader.tsx` |
| 109 | 纯函数/属性测试候选 | 四价强弱榜自检「写入跨度」误报 | `src/services/ledger_four_price_rank.py`, `MIN/MAX(predicted_at)` |
| 110 | 契约/配置守卫 | 日志文件跨日堆叠导致 400M+ 占用 | `src/logging_config.py`, `logs/*.log` |
| 111 | 契约/配置守卫 | 引擎档台账补齐收盘口径，`KRONOS_NEXT_DAY_CLOSE_MODE` 在夜间全市场写入路径真正生效 | `src/services/kronos/next_day_ledger.py`, `model 2.711% / anchor 2.649% / blend 2.586%` |
| 112 | UI/示例回归 | 移动端滚动区底部留白收回到底栏高度 | `apps/dsa-web/src/components/layout/Shell.tsx` |
| 113 | 数据源/容错不变量 | 次日预测台账 `stats` 恒为 `verified=0` | `src/services/kronos/next_day_ledger.py` |
| 114 | 数据源/容错不变量 | 错日回填：盘中行情快照被写成前一目标日的实际值 | `src/services/kronos/next_day_ledger.py` |
| 115 | UI/示例回归 | 除权/行情错位行污染榜单、导出与统计 | `src/services/ledger_four_price_rank.py`, `src/services/kronos/next_day_ledger.py`, `actual_quality_reason IS NULL/''` |
| 116 | 数据源/容错不变量 | 预测台账不再写入无基准价条目 | `src/services/prediction_verification_service.py`, `close<=0 / 缺失` |
| 117 | 契约/配置守卫 | 3 日复核门禁区分「不可结算」 | `scripts/recheck_3d.py` |
| 118 | UI/示例回归 | 移动端浮标关闭后横排右侧留空 | `apps/dsa-web/src/hooks/useMobileDockRightClass.ts`, `RobotFloatingWidget.tsx`, `WeightTrendLogFloatingWidget.tsx`, `TodayRecommendWidget.tsx`, `T0QuickNavDock.tsx` |
| 119 | UI/示例回归 | 移动端右下角浮标遮挡首屏内容 | `SpiderQuickWidget.css`, `RobotFloatingWidget.tsx`, `WeightTrendLogFloatingWidget.tsx`, `TodayRecommendWidget.tsx`, `T0QuickNavDock.tsx`, `Shell.tsx` |
| 120 | UI/示例回归 | 验收控制台改用统一 Tooltip，并修复 3 个过期单测 | `apps/dsa-web/src/components/home/AcceptanceConsole.tsx`, `apps/dsa-web/src/api/__tests__/analysis.test.ts`, `apps/dsa-web/src/pages/__tests__/AgentScreeningPanel.test.tsx`, `analysis.test.ts`, `AgentScreeningPanel.test.tsx`, `deepseek/deepseek-v4-flash` |
| 121 | 数据源/容错不变量 | 次日预测台账：别名重复写入护栏、`pred_direction` 恒空、除权污染未标记 | `src/services/kronos/next_day_ledger.py`, `up/down/flat` |
| 122 | UI/示例回归 | 四价强弱榜区分「台账尚未生成」与「读取失败」，测试日志不再混写线上日志 | `src/services/ledger_four_price_rank.py`, `apps/dsa-web/src/api/jiayiScore.ts`, `apps/dsa-web/src/components/dashboard/FourPriceRankPanel.tsx`, `tests/conftest.py`, `tests/test_ledger_four_price_rank.py`, `logs/api_server_<date>.log` |
| 123 | UI/示例回归 | 操盘作战指引接口补全 `/api/v1` 前缀 | `apps/dsa-web/src/api/playbook.ts`, `apps/dsa-web/src/api/__tests__/playbook.test.ts`, `/playbook/today`, `/playbook/history`, `text/html`, `/playbook` |
| 124 | UI/示例回归 | 从未分析过的个股打开即显示本交易日预测 OHLC | `api/v1/endpoints/analysis.py`, `api/v1/schemas/analysis.py`, `apps/dsa-web/src/components/common/PredictionPanel.tsx`, `/analysis/forecast` |
| 125 | UI/示例回归 | 修复盯盘大屏 canvas 在窄屏下的上下留白 | `apps/dsa-web/src/components/home/AgentTradingScene.tsx`, `aspect-[1280/560]` |
| 126 | UI/示例回归 | 大屏亮色主题泛白 | `apps/dsa-web/src/components/home/AgentTradingScene.tsx` |
| 127 | 数据源/容错不变量 | `requirements-ml.txt` 补齐 `safetensors` 依赖 | — |
| 128 | UI/示例回归 | 首屏鉴权引导不再因一次超时停在骨架屏 | `apps/dsa-web/src/contexts/AuthContext.tsx`, `/api/v1/platform/auth/status` |
| 129 | UI/示例回归 | `/api/v1/analysis/forecast` 真正支持 `fast_only` | `api/v1/schemas/analysis.py`, `api/v1/endpoints/analysis.py` |
| 130 | UI/示例回归 | 大盘复盘不再抢占个股中控台、可自由切换 | `apps/dsa-web/src/pages/home/useHomeConsoleNavigation.ts`, `apps/dsa-web/src/pages/HomePage.tsx` |
| 131 | UI/示例回归 | 高级用户账号名在大屏上「不显示」 | `apps/dsa-web/src/components/home/AgentTradingScene.tsx`, `apps/dsa-web/src/pages/HomePage.tsx` |
| 132 | 契约/配置守卫 | 部署保新核对把换行差异误判成「服务器有新版」 | `scripts/deploy_workspace.py`, `src/deploy_info.json` |
| 133 | 数据源/容错不变量 | 次日预测台账新增入库前锚点校验，拦截「吃进过期日线」的脏预测 | `src/services/kronos/anchor_guard.py`, `src/services/kronos/next_day_ledger.py` |
| 134 | 并发/状态不变量 | 后端 CI 基线单测回绿 | `src/sim_trading/follow_plans.py`, `scripts/build_daily_warehouse.py`, `tests/`, `deploy_info.json`, `reports/`, `src/reports/` |
| 135 | 数据源/容错不变量 | Listener 涨跌停价遇脏数据整批丢弃 | `src/nodes/listener/node.py` |
| 136 | UI/示例回归 | T+0 卡片把「数据基准日」误标成「目标交易日」 | `apps/dsa-web/src/components/dashboard/T0WatchlistPanel.tsx` |
| 137 | 契约/配置守卫 | 爬虫自动采集把整页拖卡 | `api/v1/endpoints/crawler.py`, `src/nodes/web/websocket.py`, `src/services/crawler/renderer.py`, `/health`, `/kline` |
| 138 | 待人工判定 | LLM 返回数组时事件指纹被静默丢弃 | `src/nodes/data_sync/collector/event_cluster.py` |
| 139 | 纯函数/属性测试候选 | 势力图快照永远落后一个交易日 | `build_market_force_map.py`, `*/30 9-15` |
| 140 | UI/示例回归 | 行业势力图标签重影 | `MarketForceMapPanelTemplate.tsx`, `utils/svgLabelLayout.ts` |
| 141 | UI/示例回归 | 中控台三处窄屏布局被静默裁切 | `FourPriceRankPanel.tsx`, `T0WatchlistPanel.tsx`, `IndustryHeatmapPanel.tsx` |
| 142 | UI/示例回归 | K 线标记 primitive 反复累积导致 `Object is disposed` | `MultiPeriodKLineChart.tsx` |
| 143 | UI/示例回归 | 蜘蛛悬浮按钮不再被助手浮窗遮住 | `SpiderQuickWidget.tsx/.css`, `RobotFloatingWidget.tsx`, `robotStore.ts` |
| 144 | UI/示例回归 | 成交量图与主图的时间轴联动订阅未取消 | `MultiPeriodKLineChart.tsx` |
| 145 | UI/示例回归 | K 线抽屉的「未来预测 · 做T计划」折叠头不再被图表遮住 | `StockKLineDrawer.tsx` |
| 146 | UI/示例回归 | 盯盘卡片「暂无可用 K 线」 | `api/v1/endpoints/kline.py`, `MultiStockMonitorPanel.tsx` |
| 147 | UI/示例回归 | 极窄屏幕下首页顶栏不再裁切或挤压 | `HomeHeader.tsx`, `index.css` |
| 148 | UI/示例回归 | K 线时间归一化不再被带毫秒的 ISO 字符串击穿 | `klineNormalize.ts` |
| 149 | UI/示例回归 | 暗色主题下盯盘 K 线坐标轴文字不可见 | `CompactKronosChart.tsx` |
| 150 | UI/示例回归 | 股票分类零命中不再伪装成「科技」 | `src/services/stock_category_service.py`, `src/components/category/StockCategoryTag.tsx`, `src/utils/stockCategoryHelper.ts` |
| 151 | 纯函数/属性测试候选 | 模拟盘预测 OHLC 与真实撮合窗口对齐 | `src/sim_trading/pricing.py`, `orders.py`, `prediction_levels.py`, `auto_trader.py`, `follow_plans.py`, `universe.py` |
| 152 | UI/示例回归 | 前端部署后不再停留在旧入口或无样式页面 | `vite.config.ts`, `index.css` |
| 153 | UI/示例回归 | 报告上下文 chip 上提到页眉，并修掉预测按钮卡在加载态 | `ReportMetaChips.tsx`, `HomePage.tsx`, `ReportOverview.tsx`, `PredictionPanel.tsx` |
| 154 | UI/示例回归 | 「统一决策合同 · 多维综合研判」固定在明细下、资讯上 | `ReportSummary.tsx` |
| 155 | 纯函数/属性测试候选 | 「四价强弱榜」不再把指数当候选 | `src/services/ledger_four_price_rank.py`, `src/services/pool_analysis_cache.py` |
| 156 | 契约/配置守卫 | 预热补池不再重复补同一只票 | `src/storage.py::pool_analysis_stale_codes` |
| 157 | 纯函数/属性测试候选 | 公共池代码后缀归一：`000333.SZ` 这类历史回填代码不再"写着打不开" | `src/storage.py`, `.SZ/.SH/.BJ` |
| 158 | UI/示例回归 | 公共池覆盖率不再虚高：分子改成"与台账样本对得上"的只数 | `src/services/pool_analysis_cache.py` |
| 159 | UI/示例回归 | 首页「进入中控台」的对齐会话不再把自己重启 | `apps/dsa-web/src/pages/HomePage.tsx` |
| 160 | 契约/配置守卫 | 旧版 Web 节点的 JWT 密钥不再内置默认值 | `src/agent_core/settings.py`, `src/agent_core/jwt_secret.py`, `/ws`, `/api/v1/backtest/*` |
| 161 | 契约/配置守卫 | 授权校验只认本机机器码 | `src/stock_platform/machine_identity.py`, `src/stock_platform/license_guard.py`, `api/v1/endpoints/platform_auth.py` |
| 162 | 契约/配置守卫 | 导入账号的单轮 SHA-256 口令记录在首次登录时升级为 bcrypt | `src/stock_platform/users.py` |
| 163 | 并发/状态不变量 | 任务队列闭包竞态 | `src/services/task_queue.py` |
| 164 | 待人工判定 | 两处未定义名与一处遮蔽 | `src/services/stock_pool.py`, `src/services/quant/next_day_four_price_all.py`, `src/services/grid_strategy.py` |
| 165 | UI/示例回归 | 个股栏「当前查看」改成顶部固定卡：个股栏不再自滚 | `StockBar.tsx` |
| 166 | 数据源/容错不变量 | 上游刚取到的价不再被池里的旧价盖掉 | `src/services/kline_service.py`, `/stocks/{code}/quote`, `price=1010.0 / data_source=tencent`, `tests/test_view_stock_pool_chain.py` |
| 167 | UI/示例回归 | 个股栏「当前查看」的卡片：点下去就吸顶，不再等报告回来 | `StockBar.tsx`, `HomePage.tsx` |
| 168 | UI/示例回归 | 「用户查看个股 = 读公共池 + 刷新分析」全链路盘查与对齐 | `stock_pool.py`, `kline_service.py`, `api/v1/endpoints/stocks.py`, `api/v1/endpoints/analysis.py`, `stock_pool_refresher.py`, `jiayi_composite_score.py` |
| 169 | 数据源/容错不变量 | 公共池「按代码查下一交易日四价」一直是空的 | `src/services/stock_pool.py`, `src/services/kronos/next_day_ledger.py`, `data/kronos_next_day_ledger.db`, `pred_open/pred_close`, `test_stock_pool.py` |
| 170 | UI/示例回归 | 午间休市不再被当成「已收盘」，四价预测里的收盘不再说谎 | `src/services/kline_service.py`, `next_day_live_monitor.py`, `test_next_day_live_monitor.py` |
| 171 | 并发/状态不变量 | 分钟级动态预测的输入断了：本机房没有可用的分钟K线源 | `data_provider/akshare_fetcher.py`, `data_provider/base.py`, `base.py`, `klt=1/5/15/30/60` |
| 172 | UI/示例回归 | 实时动态行的部署窗口护栏 | `NextDayLiveMonitor.tsx` |
| 173 | UI/示例回归 | 实时动态行与卡片「同源」：对照值改用卡片正在显示的那组固定预测 | `NextDayLiveMonitor.tsx`, `KronosNextDayProjection.tsx`, `api/v1/endpoints/jiayi_score.py`, `/jiayi-score/live` |
| 174 | UI/示例回归 | 实时动态行「动态开盘」不再显示凭空多出来的偏差 | `NextDayLiveMonitor.tsx`, `src/services/next_day_live_monitor.py` |
| 175 | 纯函数/属性测试候选 | 四价幅度校准按来源分层（面板档不再被误收缩） | — |
| 176 | UI/示例回归 | 大盘方向概率的过度自信（温度缩放） | `p' ∝ p^(1/T)` |
| 177 | 数据源/容错不变量 | 日线取数：覆盖度判定下移到「实时行情对齐」之后 | `data_provider/base.py`, `record_provider_run(success=False, error_type="insufficient_rows" / "stale_cutoff", record_count=…)`, `tests/test_fetcher_source_optimization.py` |
| 178 | 并发/状态不变量 | 第二条取数链并入主链的节流 / 熔断 / WAF 冷却 | `data_provider/equity/service.py`, `data_provider/base.py`, `tests/test_fetcher_source_optimization.py` |
| 179 | 并发/状态不变量 | 配置单例加锁（单飞构造 + 与运行期重载互斥） | `src/config.py`, `tests/test_config_singleton_lock.py` |
| 180 | 纯函数/属性测试候选 | 新闻搜索：单引擎泄漏异常不再中断整条级联 | `src/search_service.py`, `tests/test_search_news_freshness.py` |
| 181 | 并发/状态不变量 | 美股专用路由补上单源硬超时 | `data_provider/base.py`, `tests/test_fetch_time_bounds.py` |
| 182 | 待人工判定 | 历史数据清理改为逐表独立事务 | `src/storage.py`, `tests/test_storage_cleanup.py`, `tests/` |
| 183 | 契约/配置守卫 | 历史清理的 90 天阈值改用本地时间域 | `src/storage.py`, `tests/test_storage_cleanup.py` |
| 184 | 待人工判定 | 批量分析改为逐只隔离 | `src/analyzer.py`, `try/except`, `src/`, `scripts/`, `tests/test_analyzer_batch_isolation.py` |
| 185 | UI/示例回归 | 配置保存：重载失败不再与「未要求重载」混淆 | `src/services/system_config_service.py`, `api/v1/schemas/system_config.py`, `tests/test_system_config_service.py` |
| 186 | 契约/配置守卫 | 次日「收涨概率」口径修复（低层恒 50% → 真实概率） | `p = Φ(预测涨跌幅 / 单日相对σ)` |
| 187 | 待人工判定 | 概率落库与可审计 | `scripts/audit_next_day_probability.py` |
| 188 | 纯函数/属性测试候选 | 全量个股「次日四价」精度修正：不再输出不可交易价格 | — |
| 189 | 纯函数/属性测试候选 | tick 吸附改为交易所口径（半值向上） | — |
| 190 | 数据源/容错不变量 | 直连缺 API key 不再发出空 `Authorization` | `src/analyzer.py` |
| 191 | 契约/配置守卫 | 北向资金把南向当北向用（口径错误） | `market_review_service.py` |
| 192 | 契约/配置守卫 | 两融数据陈旧 5 个交易日且只覆盖上交所 | `/1e8`, `market_review_service.py` |
| 193 | 数据源/容错不变量 | 次日台账：停牌股长期占着「待核对」且每次核对都白跑一遍 | `unavailable_reason='停牌/无数据'`, `next_day_ledger.py` |
| 194 | UI/示例回归 | 公共池「LLM 档」分析成功也从不落库 | `scripts/analyze_one.py`, `scripts/pool_analyze_batch.py`, `stock_pool.py` |
| 195 | UI/示例回归 | 清偿前端全部 91 条存量 `tsc` 类型错误 | `tsconfig.app.json`, `category/charts/common/lockedStocks/dashboard/history/pages/contexts/api/types`, `'up'/'down'` |
| 196 | UI/示例回归 | 「T0 盯盘」卡片「功能设置 → 换手率预警」点击即抛 `ReferenceError` | `T0WatchlistPanel.tsx` |
| 197 | UI/示例回归 | 「全A好庄」牛散条目的方向恒显示「中性」 | `direction === 'down' / 'up'`, `api/preMarket.ts`, `'看空' / '看多'`, `AllGoodZhuangPanel.tsx` |
| 198 | 待人工判定 | `模拟分析` 面板使用了未导入的 `Tag` | `import { Tag } from '../common/Tag'` |
| 199 | UI/示例回归 | `price_level` 告警类型缺文案 | `locales/featureText.ts`, `featureText.ts` |
| 200 | UI/示例回归 | `StockBar` 读取的 `query` 字段未在类型中声明 | `daily_wencai_screen.py`, `screening.py`, `StockBar.tsx` |
| 201 | 纯函数/属性测试候选 | 次日预测台账新增「时间倒挂」准入校验 | `target=2026-10-09 / predicted_at=2026-10-11`, `next_day_ledger.py` |
| 202 | 数据源/容错不变量 | 次日预测台账的待核对回填会「饿死」最早的行 | `next_day_ledger.py` |
| 203 | 并发/状态不变量 | 盘后回测在仓库当日日线未刷新时不再硬跑 | — |
| 204 | UI/示例回归 | 中控台「快速恢复条」吸顶时压住 TAB 条 6px | `apps/dsa-web/src/pages/HomePage.tsx` |
| 205 | 待人工判定 | 模拟盘自动操盘：单票仓位上限改为「成交时」复核 | `src/sim_trading/orders.py` |
| 206 | 纯函数/属性测试候选 | 模拟盘自动买单不跨日 | `orders.py` |
| 207 | 待人工判定 | 模拟盘止损新增「盘中穿透」判定 | `auto_trader.py` |
| 208 | 工程/CI 守卫 | 「目标位止盈」不得在亏损区卖出 | `exit_policy.py` |
| 209 | UI/示例回归 | 「本交易日」预测面板补标预测日，并收紧判定 | `KronosNextDayProjection.tsx`, `PredictionPanel.tsx` |
| 210 | 纯函数/属性测试候选 | `短线复盘` 服务的 `Sequence` 未导入 | — |
| 211 | 契约/配置守卫 | 模拟盘库地址解析顺序依赖，可能把单例绑到主库 | `src/sim_trading/database.py`, `scripts/smoke_next_day_sim.py`, `tests/test_sim_database_url.py`, `database.py` |
| 212 | UI/示例回归 | 收盘前拦截次日预测时，不再把「本交易日预测四价」一起丢掉 | `KronosNextDayProjection.tsx`, `PredictionPanel.tsx` |
| 213 | UI/示例回归 | 收盘前不再出现「下一交易日预测」 | `horizon_intelligence.py`, `KronosNextDayProjection.tsx`, `PredictionPanel.tsx`, `types/analysis.ts` |
| 214 | 并发/状态不变量 | 大盘复盘的新浪全市场行情回退并发执行，拖垮整机导致 API 全线超时 | `data/sina_spot_circuit_breaker.json`, `data_provider/akshare_fetcher.py`, `data_provider/realtime_types.py` |
| 215 | 契约/配置守卫 | 甲乙综合评分快照落盘路径 off-by-one：快照被写进 `src/data/jiayi_score` 而非 `data/jiayi_score` | `src/services/quant/jiayi_composite_score.py::_root_dir()`, `src/services/quant/`, `src/`, `src/data/jiayi_score`, `data/jiayi_score`, `data/market_quant` |
| 216 | 并发/状态不变量 | 停止/重启服务时优雅关闭从未生效、每次固定 30 秒后被 SIGKILL | `uvicorn_server.should_exit=True`, `main.py` |
| 217 | 并发/状态不变量 | 股票交易域 / 模拟盘 `database is locked` 拖垮交易 worker 与在线接口 | `data/stock_analysis.db`, `src/storage.py`, `src/utils/sqlite_retry.py::begin_immediate_with_retry`, `database.py`, `worker.py` |
| 218 | UI/示例回归 | 任务流 SSE「连上即断」退化成固定 3 秒重复重连 | `/api/v1/analysis/tasks/stream`, `useTaskStream.ts`, `analysis.py` |
| 219 | UI/示例回归 | 线上「一直跳请求超时」的整站排队 | `api/app.py` |
| 220 | 并发/状态不变量 | 告警规则建得出来、却从来没有人评测 | `main.py --schedule`, `main.py --serve-only`, `src/services/alert_worker.py::start_alert_worker`, `api/app.py` |
| 221 | 并发/状态不变量 | 下一交易日台账的「真实四价」补不齐 | `data/warehouse.duckdb` |
| 222 | 待人工判定 | 市场恐慌时严格机会与自动开仓失去统一约束 | — |
| 223 | 纯函数/属性测试候选 | 盘前预检盘中错误要求当日完整日线 | — |
| 224 | UI/示例回归 | 前端部署脚本在 Windows GBK 控制台中断 | — |
| 225 | 并发/状态不变量 | 授权中心网络抖动拖垮平台 API | — |
| 226 | 并发/状态不变量 | 自动操盘被实时情绪接口无限阻塞 | — |
| 227 | UI/示例回归 | 狙击点位四价空值 | — |
| 228 | 纯函数/属性测试候选 | 新股预测区间越过涨跌停边界 | — |
| 229 | 契约/配置守卫 | 授权恢复后会话策略仍显示单会话 | — |
| 230 | UI/示例回归 | 会员信息更新被旧本地文件遮蔽 | — |
| 231 | 数据源/容错不变量 | 模拟交易平台的四档池子口径疑点 | `src/stock_platform/instruments.py::_resolve_cn`, `cn/hk/us`, `bse/bj/北交所`, `stocks.index.json`, `market="cn"/exchange="BSE"`, `runtime.py` |
| 232 | UI/示例回归 | Kronos Tier3 兜底硬编码 ±10% 日涨跌幅，且 `apply_price_limit` 是死参数 | `POST /api/v1/analysis/forecast`, `api/v1/schemas/analysis.py`, `api/v1/endpoints/analysis.py`, `src/services/kronos/service.py`, `bot/dispatcher.py`, `generate_stock_index.py` |
| 233 | UI/示例回归 | 第六轮池子适配复核：前端 14 处北交所代码归一化 + 复盘成交额口径 | `apps/dsa-web`, `utils/stockCode.ts::normalizeStockCode`, `SH/SZ/HK`, `hooks/useSyncManager.ts`, `stores/t0Store.ts`, `components/dashboard/T0WatchlistPanel.tsx` |
| 234 | 数据源/容错不变量 | 第五轮池子适配复核（续）：补齐 4 处潜伏的北交所口径 | `data_provider/pytdx_fetcher.py::_get_market_code`, `60/68 → 沪市、其余 → 深市`, `src/services/name_to_code_resolver.py`, `.SH/.SZ/.SS`, `portfolio_backtest.py`, `.SH/.SZ` |
| 235 | 数据源/容错不变量 | 第五轮池子适配复核：agent_core / nodes 两个包补北交所分支 | `src/services`, `src/agent`, `src/core`, `scripts/`, `src/agent_core/`, `src/nodes/` |
| 236 | 纯函数/属性测试候选 | K 线预测的每日涨跌幅上限单位不一致（A 股被压成 ±0.1%，非 A 股等于不限制） | `close = prev_close * (1 + ret_pct / 100)` |
| 237 | 纯函数/属性测试候选 | 上市第 6 个交易日仍被判为「无限涨跌」（无涨跌幅窗口按未来日期查询时不向前计数） | — |
| 238 | UI/示例回归 | 暗盘（T+0 影子交易）绩效不再使用硬编码假值 | — |
| 239 | 待人工判定 | 买入订单进入终态后资金冻结永不释放 | — |
| 240 | 待人工判定 | 冻结释放早于成交结算导致资金流水语义错乱 | `freeze -205.26 / unfreeze +205.26 / buy -200.02`, `freeze -205.26 / buy +5.24` |
| 241 | 并发/状态不变量 | 第三轮池子适配复核：涨跌幅判定统一剥离交易所后缀、板块优先于 ST、补齐科创板 689 | `factor_data.ts_code` |
| 242 | 纯函数/属性测试候选 | 系统个股涨跌停过滤改用板块真实上限，并套用新股无涨跌幅窗口 | `src/nodes/backtest_engine/backtester.py`, `factors.py`, `src/core/price_limit.py` |
| 243 | 纯函数/属性测试候选 | 系统个股统一套用「上市日」权威判断，不再用仓库 K 线根数近似 | — |
| 244 | 数据源/容错不变量 | 第二轮池子口径复核：量化/推荐链路与文本抽码适配北交所 | — |
| 245 | 数据源/容错不变量 | 今日推荐单只取数失败不再拖垮整单 | `/api/v1/recommendation/daily` |
| 246 | 并发/状态不变量 | 股票池扩到沪深京后各脚本口径对齐北交所 | `generate_index_from_csv.py --source akshare`, `backtest_turnover_volume_rules.py`, `market_scan_service.py`, `refactor_market_scan.py` |
| 247 | 数据源/容错不变量 | 换手率回填覆盖北交所，且不再对该源空跑 | — |
| 248 | 数据源/容错不变量 | 收盘快速快照严格机会误清零 | — |
| 249 | 契约/配置守卫 | 平台数据库在用户数据作用域内递归初始化 | — |
| 250 | UI/示例回归 | Agent 深度工作流启动即报错 | — |
| 251 | 契约/配置守卫 | Supervisor 提示词缺少可选因子配置时报错 | — |
| 252 | 数据源/容错不变量 | 个股工作流不再在空 Mongo 快照上生成伪结论 | — |
| 253 | 待人工判定 | 综合研判高置信度口径过宽 | — |
| 254 | 数据源/容错不变量 | 机构资金链路调用参数缺失 | — |
| 255 | 数据源/容错不变量 | 慢财务包挤占资金流预算 | — |
| 256 | 数据源/容错不变量 | 集合竞价接口不再使用默认模拟量能 | `GET /api/v1/call-auction/{stock_code}` |
| 257 | 纯函数/属性测试候选 | 点击股票分类无法进入类目个股 | — |
| 258 | 并发/状态不变量 | 清系统缓存会轮换机器码 | — |
| 259 | 待人工判定 | 同一账号跨浏览器仍生成不同机器码 | — |
| 260 | UI/示例回归 | 折叠侧边导航悬停文字被滚动容器裁掉 | — |
| 261 | 契约/配置守卫 | 机器码不一致导致强改授权未生效 | — |
| 262 | 纯函数/属性测试候选 | 授权时效与状态核验补齐 | — |
| 263 | 并发/状态不变量 | 平台账号切换模块误弹登录过期 | — |
| 264 | 数据源/容错不变量 | 授权中心短时抖动导致会话失效 | — |
| 265 | UI/示例回归 | 授权吊销与恢复实时对齐 | — |
| 266 | 契约/配置守卫 | 旧版 JYAI 授权兼容回退 | — |
| 267 | 契约/配置守卫 | 授权中心管理登录与双端时效核验打通 | — |
| 268 | 契约/配置守卫 | 授权刷新状态回退为永久有效 | — |
| 269 | 契约/配置守卫 | 注册机在线状态显示旧应用为未注册 | — |
| 270 | UI/示例回归 | 吊销后管理员仍可进入系统 | — |
| 271 | 契约/配置守卫 | 重新授权后登录/退出闪跳 | — |
| 272 | 待人工判定 | 不同设备共用同一机器码 | — |
| 273 | UI/示例回归 | 移除未登录信息重复弹窗 | — |
| 274 | 并发/状态不变量 | 后台刷新打断登录输入 | — |
| 275 | UI/示例回归 | 移动端导航无法确认退出 | — |
| 276 | 契约/配置守卫 | 注册机备注无法删除 | `PUT /api/admin/customers/remark` |
| 277 | 数据源/容错不变量 | 全市场仓库日线字段口径 | — |
| 278 | UI/示例回归 | 页面资源更新与推荐接口阻塞 | — |
| 279 | UI/示例回归 | K 线分钟周期冷缓存加载失败 | `1min/5min/15min/60min` |
| 280 | 并发/状态不变量 | 全市场仓库盘后刷新恢复新鲜度门禁 | — |
| 281 | UI/示例回归 | 公测线程池饱和导致市场量化接口无响应 | — |
| 282 | 纯函数/属性测试候选 | 全仓排序审计：修复 10 处「排序键不唯一 + 截取」导致取错数据的缺陷 | — |
| 283 | 并发/状态不变量 | ClickHouse `stock_daily` 读值查询补 `FINAL` | `stock_repo.get_latest / get_range / get_start_daily / get_daily_on_date / get_forward_bars`, `core/backtest/engine.fetch_data` |
| 284 | 并发/状态不变量 | `tests/conftest.py` 的 `_shutdown_default_executor_inline` 死锁 | `loop.shutdown_default_executor`, `executor.shutdown(wait=True)`, `test_storage.py`, `test_strategy_params_repo.py`, `test_factor_registry.py`, `120 failed / 5078 passed / 5 skipped` |
| 285 | 纯函数/属性测试候选 | `DatabaseManager.get_chat_sessions` 的**会话列表排序**在 `last_activ | — |
| 286 | 契约/配置守卫 | `DatabaseManager.get_chat_sessions` 的会话标题查询（取该会话第一条 user 消息） | — |
| 287 | UI/示例回归 | 会话消息排序不稳定 | — |
| 288 | 待人工判定 | 财务因子披露滞后未建模 | — |
| 289 | 待人工判定 | 财务因子前视偏差 | — |
| 290 | 纯函数/属性测试候选 | `factor_rotation` 声明的默认因子集此前**只用于注册期校验、运行期不生效** | — |
| 291 | 并发/状态不变量 | 既有库升级缺列迁移 | — |
| 292 | 契约/配置守卫 | 每日量化选股候选清单恒为空 | — |
| 293 | 纯函数/属性测试候选 | ML 资金流口径分叉导致预测收益被静默丢弃 | — |
| 294 | 契约/配置守卫 | 因子声明式元数据由「已声明未执行」变为生效 | — |
| 295 | 数据源/容错不变量 | 全系统全链路深度健康自检与异常容灾加固 | — |
| 296 | UI/示例回归 | 开盘前全球主要指数修复与金融市场板块类目系统性数据融合标准化 | — |
| 297 | 并发/状态不变量 | `scripts/build_daily_warehouse.py` Baostock 换手率覆盖真实死锁根因（实测暴露 | `scripts/build_daily_warehouse.py` |
| 298 | 契约/配置守卫 | 共享数值解析助手对 NaN/Inf 输入的回退加固（重复实现收敛·九） | `src/utils/data_processing.py` |
| 299 | 契约/配置守卫 | pytdx 连接失败路径 socket 泄漏（ResourceWarning） | — |
| 300 | 数据源/容错不变量 | 盯盘面板分钟数据源全挂时个股行留白 | — |
| 301 | 数据源/容错不变量 | `EfinanceFetcher._set_random_user_agent` 空操作 | — |
| 302 | UI/示例回归 | 个股分析 409 冲突体验 | — |
| 303 | 数据源/容错不变量 | 分时 K 线接口 500（GET /api/v1/kline/{code}?periods=1min） | — |
| 304 | UI/示例回归 | T0 实时监控矩阵卡片首行布局打磨 | — |
| 305 | UI/示例回归 | `IntradayMiniChart` 重构 | — |
| 306 | 待人工判定 | `tests/test_pre_market_check.py` 测试辅助 `_make_signal_table` 的 | `tests/test_pre_market_check.py` |
| 307 | 并发/状态不变量 | LLM 网关空响应加固（`src/analyzer.py`） | `src/analyzer.py` |
| 308 | UI/示例回归 | 浅色主题可读性（对比度）优化 | `text-amber-400/500` |
| 309 | UI/示例回归 | 个股栏止损/止盈/异动/目标价等提醒全部切换到统一浮窗封装，避免行情高频推送下的弹窗堆积与信息过载。 | — |
| 310 | 待人工判定 | `screening` 方向标签测试补充 `sparrow | — |
| 311 | 契约/配置守卫 | 资讯信号列表股票名称补全 | `stocks.index.json` |
| 312 | 待人工判定 | 全局筛选任务监听 `GlobalTaskWatcher` 改为登录后挂载，未登录时不再每 5s 轮询 `/screeni | `/screening/tasks/latest` |
| 313 | UI/示例回归 | 网络异常自动重试覆盖 `ERR_NETWORK_CHANGED`（移动网络/Wi-Fi 切换中止请求），配合既有弹窗冷却 | — |
| 314 | 工程/CI 守卫 | `src/agent/skills/base.py` skill 加载跳过隐藏/点开头文件（如 macOS tar 带入 | `src/agent/skills/base.py`, `scripts/auto_deploy_fix.sh` |
| 315 | 契约/配置守卫 | `QuantScreeningService` 构造 `QuantEngineService` 漏传 `config_p | — |
| 316 | UI/示例回归 | 本地前端「回到 N 天前旧版本」根因定位与恢复 | `api/app.py` |
| 317 | 数据源/容错不变量 | 本地 SSE 重连循环根因（`apps/dsa-web/vite.config.ts`） | `apps/dsa-web/vite.config.ts`, `startsWith('/api/v1/analysis/tasks')`, `GET /api/v1/analysis/tasks/stream`, `application/json {"tasks":[]}`, `/api/v1/analysis/tasks/stream`, `text/event-stream` |
| 318 | 并发/状态不变量 | 服务器回退本地不同步排查与对齐（以本地最新为准） | `api/app.py`, `storage.py`, `main.py`, `GET /assets/HomePage-D35BTqUk.js 404`, `/root/backup/backup_dsa_code_*.tar.gz`, `api/ src/ main.py requirements.txt bot agent_config` |
| 319 | 数据源/容错不变量 | Web 持仓页首屏快照改用 `include_realtime=false` 快速估值，跳过逐票实时行情预取后先展示持仓 | — |
| 320 | 契约/配置守卫 | 修复任务状态接口重建报告动作字段时把合法情绪分 `0` 当成空值的问题，确保低分报告能按评分口径纠正为卖出建议。 | — |
| 321 | 待人工判定 | 修复 Agent 流式回复在未收到完成事件就断开时被显示为“（无内容）”的问题，改为提示流式响应中断并保留用户消息，避免 | — |
| 322 | 待人工判定 | 修复桌面端 `WEBUI_HOST=*` / `WEBUI_HOST=[ | — |
| 323 | 数据源/容错不变量 | 桌面端（Electron）注入 `proxy-bypass-list` 与 `no-proxy-server` 开关，强 | — |
| 324 | 工程/CI 守卫 | SSE 任务流心跳间隔从 30s 缩短至 15s，缓解 PyTorch 推理占用 GIL 导致 asyncio 循环短暂 | — |
| 325 | UI/示例回归 | 前端 Kronos 预测请求超时从 180s 提升至 260s，与后端 240s 硬上限对齐并留出 20s 缓冲，避免正 | — |
| 326 | 契约/配置守卫 | `docker-compose.yml` 运行时 pip install 列表补充 `email-validator`， | `docker-compose.yml` |
| 327 | UI/示例回归 | 补全 `api/v1/endpoints/agent.py` 的 `TOOL_DISPLAY_NAMES` 三个缺失展示 | `api/v1/endpoints/agent.py`, `tests/test_agent_registry.py` |
| 328 | 待人工判定 | 两处 `StrategyParamsRepo` 导入缺陷导致生产模块不可用（本轮本地试跑发现） | — |
| 329 | 契约/配置守卫 | 删除 `SparrowService.screen_candidates` | `scripts/audit_full_system_chain.py` |
| 330 | 工程/CI 守卫 | 6 处「导入不存在的符号」（幻影导入） | — |
| 331 | 数据源/容错不变量 | 分红服务的实时行情取值 | `data_provider/realtime_types.py` |
| 332 | UI/示例回归 | 线上整站首页不可用（应急 A+B） | `https://stock.jiayiai.vip/`, `/`, `/index.html`, `/assets/`, `/docs`, `api/app.py` |
| 333 | UI/示例回归 | 静态服务改为专用线程池 + 自实现 ETag/304 | `api/app.py`, `/`, `/index.html`, `/assets/{path}`, `/stocks.index.json` |
| 334 | 待人工判定 | `_frontend_index_response` 显式传 `media_type="text/html"` | `media_type="text/html"`, `tests/test_static_assets_consistency.py` |
| 335 | 并发/状态不变量 | Baostock 取数加限时（单只 246 秒 → 0.5~3.5 秒） | — |
| 336 | 并发/状态不变量 | 日线取数加整请求预算 | — |
| 337 | 并发/状态不变量 | AkshareFetcher 去掉 3 次重试 | — |
| 338 | 并发/状态不变量 | 日线取数的单次尝试硬超时（方案 1） | — |
| 339 | 数据源/容错不变量 | akshare 限时子进程改用 fork（Linux），新浪渠道恢复可用 | — |
| 340 | 数据源/容错不变量 | 取数成功后的「实时行情对齐」纳入限时 | — |
| 341 | UI/示例回归 | 预测四价展示口径与实现不一致、且缺涨跌停兜底 | — |
| 342 | 契约/配置守卫 | 「近一周预测 vs 实际」的历史四价与卡片不一致 | `display_open/high/low/close`, `data/backups/kronos_next_day_{ledger,fusion}.db.bak-20261011-182925` |
| 343 | UI/示例回归 | 打板概率被 90 硬封顶、且 ⚠ 因此自证 | `p' = o'/(1+o')` |
| 344 | 数据源/容错不变量 | 打板概率基准改用纯历史先验（当日观测是噪声） | — |
| 345 | UI/示例回归 | 资讯速记「关联个股」提示改用统一 Tooltip | `tests/ui_governance.test.ts` |
| 346 | 并发/状态不变量 | 全市场统计取数变慢导致自动操盘整段不开仓 | — |
| 347 | 数据源/容错不变量 | 盘中快照仍会被写进留存台账 | — |
| 348 | 数据源/容错不变量 | 全盘留存同样要挡住「锚点未收盘」的盘中快照 | `target=10-13 / 锚点=10-12 盘中` |
| 349 | 数据源/容错不变量 | 大盘复盘的市场统计（沪深京涨跌家数/涨跌停/成交额）改以本地日线仓库取数，盘前不再每天写一条缺失噪声 | `src/services/market_review_service.py` |
| 350 | 并发/状态不变量 | 事件聚类在 LLM 欠费时把 API 事件循环卡死数十秒 | `*/30`, `/health` |
| 351 | 并发/状态不变量 | LLM 欠费/鉴权错误不再重试整条 fallback 链 | — |
| 352 | 并发/状态不变量 | API 进程内的 Agent 节点从不注册心跳 | `50052/50053/50054/50056`, `api/app.py`, `tests/test_agent_node_lifecycle.py` |
| 353 | 并发/状态不变量 | 队列消费的空转超时不再当错误刷屏 | — |
| 354 | UI/示例回归 | 部署对齐检查改为比对真实构建产物 | `scripts/check_code_alignment.py`, `static/index.html`, `static-stage/`, `vite.config.ts`, `deploy_frontend.py`, `src/deploy_info.json` |
| 355 | UI/示例回归 | 选股链路把 Kronos 模型名当 LLM 路由用 | `src/core/market_review.py`, `deepseek/deepseek-v4-flash`, `deepseek/deepseek-v4-pro` |
| 356 | 数据源/容错不变量 | 用户策略沙箱可逃逸为任意命令执行 | `src/stock_platform/strategy_engine.py`, `tests/test_strategy_engine_sandbox.py` |
| 357 | 并发/状态不变量 | 涨跌停监听全天失效 | `src/nodes/listener/node.py`, `tests/test_listener_limit_prices.py` |
| 358 | 纯函数/属性测试候选 | 全市场台账四价补齐分档加宽，`band_mode` 不再全空 | `src/services/kronos/next_day_ledger.py` |
| 359 | 并发/状态不变量 | `.env.example` 重复键收敛 | — |
| 360 | 数据源/容错不变量 | 补齐 21 个未登记配置键 | — |
| 361 | 并发/状态不变量 | 批量实时行情把 100 只票各建一套数据源并无限期等待，导致 60~90s+ 超时 | `src/services/kline_service.py`, `tests/test_kline_service.py`, `POST /api/v1/realtime/quotes` |
| 362 | UI/示例回归 | 「我的跟随」记录无法删除/清除 | `src/sim_trading/follow_plans.py`, `api/v1/endpoints/sim.py`, `apps/dsa-web/src/components/sim/SimFollowPanel.tsx`, `DELETE /api/v1/sim/accounts/{id}/follow-plans/{plan_id}`, `DELETE /api/v1/sim/accounts/{id}/follow-plans` |
| 363 | 并发/状态不变量 | API 服务单实例保护 | `src/utils/single_instance.py`, `server.py`, `main.py`, `data/.server_<port>.lock` |
| 364 | 数据源/容错不变量 | 平台心跳离线跳过与异步化 | `src/stock_platform/license_activation.py`, `api/v1/endpoints/platform_auth.py`, `POST /platform/heartbeat` |
| 365 | 并发/状态不变量 | 验收增加 running/grace 态 | `src/services/acceptance/checks.py`, `repair.py`, `src/services/quant/next_day_four_price_all.py`, `data/.next_day_four_price_all.lock`, `state=running/grace` |
| 366 | 契约/配置守卫 | 配置导出默认脱敏与安全加固 | `api/v1/endpoints/system_config.py`, `src/services/system_config_service.py`, `api/middlewares/security_headers.py`, `api/middlewares/auth.py`, `api/app.py`, `GET /system/config/export` |
| 367 | UI/示例回归 | GET 副作用端点改 POST | `api/v1/endpoints/monitor_agents.py`, `apps/dsa-web/src/api/monitorAgents.ts`, `/monitor-agents/run/{code}`, `/monitor-agents/agents/{key}/run/{code}` |
| 368 | 并发/状态不变量 | Docker 编排去宿主源码挂载并按实测调高内存限额 | `docker/docker-compose.yml`, `src/ api/ bot/ data_provider/ main.py requirements*.txt static` |
| 369 | 契约/配置守卫 | 静态 API 规格契约漂移 | `docs/architecture/api_spec.json` |
| 370 | 契约/配置守卫 | 黄金快照测试隔离盘上标定 | `tests/test_forecast_klines_snapshot.py`, `data/kronos_horizon_calibration.json` |
| 371 | 契约/配置守卫 | GitHub Actions 每日分析工作流读取 SearXNG 自建实例地址时支持 Variables 优先、Secr | — |
