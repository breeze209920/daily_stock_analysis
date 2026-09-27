# 模块职责矩阵（Module Registry）

> 目的：防重复新增——每个服务/工具的单点职责与引用方边界在此登记；新增功能前先查本表，职责已存在则复用，不另起平行实现。
> 维护规则：新增/合并模块时同步更新本表；与代码扫描不一致时以代码为准并修正本表。
> 更新日期：2026-09-20（新增个股多维综合研判统一投影；上一条为 2026-09-16 平台与基础设施单点职责）

---

## 1. 后端服务域（src/services，84 文件 → 核心职责一览）

| 域 | 单点职责模块 | 边界约定 |
|---|---|---|
| 选股/筛选 | `screening_service`（主）、`quant_screening_service`（量化）、`sparrow_service`（麻雀战法确定性筛选）、`market_scan_service`（盘前扫描） | 4 个筛选入口按触发源分工，打分/门禁规则集中在 `quant/` 子包；新增筛选方向不得复制主流程 |
| 分析编排 | `analysis_service`、`stock_analyzer`（个股分析）、`intraday_execution_service`（盘中盯盘） | 盯盘唯一入口 = `intraday_execution_service`（`monitor_service` 已删） |
| 决策信号 | `decision_signal_service`（信号生成）、`decision_signal_outcome_service`（命中回验）、`decision_signal_extractor`/`_data_quality`/`_summary`/`_reassess`（数据链路） | 预测命中率唯一口径 = `prediction_verification_service`（旧函数式实现已删） |
| T0 引擎 | `t0_engine`（算法内核）、`t0_signal_engine`（锁仓编排）、`engine_signal_service`、`intraday_verification_service` | `t0_engine` 为唯一算法内核，阈值常量内聚于内核；`tao_t_fusion` 只做数据组装 |
| 量化指标 | `quant/` 子包（`quant_data_engine`、`intraday_quant_engine`、`quant_scoring_aggregator`、`turnover_volume_rules`） | 换手率×量比铁律唯一真源 = `turnover_volume_rules.py` |
| 风险控制 | `risk_control_service`、`portfolio_risk_service`、`risk_history_service`、`position_advisory_service`、`market_light_alerts` | 风险评估边界见各服务 docstring；`risk_evaluation_service` 等孤儿已删 |
| 持仓 | `portfolio_service`（主）、`portfolio_import_service`、`portfolio_exposure_service`、`locked_stock_service` | `portfolio_manager_service` 孤儿已删 |
| 市场复盘 | `market_review_service`（盘后）、`pre_market_service`（盘前）、`daily_market_context`（上下文） | 覆盖阶段不同，非重复 |
| 综合研判 | `comprehensive_analysis_service`（统一投影） | 只消费既有技术、盘面、盘前、外围、行业、机构资金结果并做口径对齐和评分；不得自行抓取数据或重算底层指标。个股 Prompt、报告 API 与 Web 展示必须消费这一合同 |
| 价值评估 | `stock_value_service`（评分/评级/日报） | 与 `alphasift_service` 评分边界：评估周期在 `stock_value_service` |
| 通知 | `alert_service` + `alert_indicators` + `portfolio_alerts` + `market_light_alerts` | 单一入口 + 子评估器 |
| 配置/系统 | `system_config_service`（配置校验/热更新）、`system_cache_service`、`runtime_scheduler` | — |
| 数据对齐 | `market_stats_alignment`、`market_stats_health`、`stock_index_remote_service` | — |
| 新股识别 | `src/services/new_stock_service.py` + `src/repositories/new_stock_repo.py` | 新股上市日多源校验（日线仓库首日 / baostock 上市日 / 本地股票索引）与交易日窗口提醒的唯一入口；四张 `new_stock_*` 表只由本服务写入，窗口天数由 `DSA_NEW_STOCK_WINDOW_DAYS` 单一控制，交易日计数口径统一走 `src/core/trading_calendar.py` |

### 1.1 平台与基础设施单点职责（防重复新增）

| 域 | 单点职责模块 | 边界约定 |
|---|---|---|
| 交易成本 | `src/core/trading_costs.py` | A 股佣金/印花税/最低佣金/滑点/往返合计费率的唯一真源；回测与模拟执行一律引用，不得再写字面量；只能配置单一费率的引擎用 `ROUND_TRIP_FEE_RATE` |
| 请求上下文 | `api/middlewares/request_context.py` | `X-Request-ID` 生成/透传/回写与访问日志的唯一入口；**必须保持纯 ASGI 实现**，改为 `BaseHTTPMiddleware` 会包裹响应体并影响 SSE 流式接口 |
| 日志格式 | `src/logging_config.py` | `RequestIdFilter` 与日志行 `rid=` 字段的唯一实现；`LOG_FORMAT` 变更只在此处，新增 handler 必须挂该过滤器 |
| 因子载荷合并 | `src/core/factors/base.merge_factor_payloads` | 多 Provider 因子字典合并的唯一入口（显式处理 `available=False` 与同名键冲突），禁止再用 `{**a, **b}` 平铺 |
| 资金流拟合 | `src/services/quant/local_ml_engine.online_fit_fund_flow` | 机构资金流 OLS 的唯一实现，输出键统一为 `predicted_3d_return_pct`；`EnhancedMLEngine.fit_institutional_flow` 只做委托，不得再写第二份拟合 |
| 依赖健康检查 | `api/v1/endpoints/health.py` | `/health`（进程存活，恒定 200）与 `/health/dependencies`（依赖真实状态，200 + `status=degraded`）职责分离，勿把依赖探测并入存活探针 |
| 因子/指标注册表 | `src/core/factors/registry.py` | 特征型（`src/core/factors`）与横截面型（`FactorLibrary`）两套因子目录的**唯一统一索引**；只做投影不做第二次定义，禁止在别处再建「因子名 → 实现」映射表；因子元数据（required_fields/lookback_days）在此被消费 |
| 策略注册表 | `src/core/strategy/` | 量化执行级策略的唯一契约（`StrategySpec` + `IStrategyEvaluator` 强制校验）；与 `src/agent/strategies/`（Prompt 级问股策略）职责不重叠，两者勿混用 |
| 包级惰性导出 | `src/nodes/__init__.py`、`src/nodes/backtest_engine/__init__.py`、`src/nodes/backtest_engine/factor_selection/__init__.py`、`src/services/quant/__init__.py`、`src/core/strategy/__init__.py` | 约定：**包的 `__init__` 不得急切 re-export 会拉起重依赖（Redis/Mongo/Milvus/LLM）的子模块**，改用 PEP 562 `__getattr__` 惰性导出。新增节点/服务包时遵循同一约定，避免「只想用包内一个轻量模块却被迫加载整条运行栈」 |
| 回测实验台账 | `src/services/backtest_experiment_service.py` + `src/repositories/backtest_experiment_repo.py` | 参数扫描的唯一编排入口。**扫描只写 `backtest_experiments` / `backtest_experiment_runs` 两张表，禁止写 `backtest_results`**（后者是「单条分析建议历史对错」的生产台账，被扫描覆写会污染汇总报表） |
| 扫描执行器 | `src/services/backtest_experiment_runners.py` | 「参数 → 既有引擎 → 指标」的唯一适配层，不得新增回测数学。新增扫描目标时：在 `_RUNNER_FACTORIES` 注册执行器 + 在 `StrategyRegistry` 声明该策略的参数面，两处分别负责「怎么跑」与「能调什么」 |
| 策略级绩效回传 | `BacktestService.get_skill_summary` → `BacktestExperimentService.get_learning_summary` | 只回传实验台账中真实存在的指标；该策略不存在的字段（方向命中率、单笔平均收益）必须留空由下游取中性值，不得用等价指标顶替 |
| 实验工具面（只读） | `src/agent/tools/experiment_tools.py` + `src/nodes/mcp/tools/experiment.py` | 参数扫描台账对外暴露的**唯一**只读投影。两侧只共享 `BacktestExperimentService` 的能力、不共享响应形状（Agent 侧裁剪字段省上下文，MCP 侧直出 `to_dict()` 记录），禁止在工具层复算指标或编造缺失字段；创建/执行/删除实验只能走 `/backtest-experiments` REST，工具面不得触发扫描。`src/nodes` 不反向依赖 `src.agent`，新增 MCP 侧工具时保持该方向 |
| 指标数学 | `src/utils/indicators.py` | **口径已统一**的指标在此保留唯一实现（当前收录 `wilder_rsi`、`macd`、`annualized_volatility`、`atr`、`sharpe_ratio`）。只做纯数学：不取数、不读配置、不做业务判定。**凡依赖指标绝对幅度的阈值必须写成 `基准值 * 缩放因子`**（如 MACD 背离阈值取 `0.02 * MACD_HIST_SCALE`），这样调整缩放因子时判定结果会一并保持，不会悄悄改变触发率。**当某指标的口径发生变更（如 RSI 由 rolling SMA 统一到 Wilder）时，按旧口径调出的阈值必须一并迁移**——两者通常不存在线性换算，此时用**分位数等值映射**（取新口径下越界比例相同的值）保持触发率，并把映射表与实测依据写进测试文件（`tests/test_metric_convergence.py` 的 `RSI14_SMA_TO_WILDER` 即此约定的样板）。仅当某指标在全仓收敛为单一口径后才可收录——此前审计出的 5 组「同名却算出不同数」的分叉（RSI / MACD 柱 / ATR / 年化波动率 / 夏普）已全部收敛，7 处内联 MACD 与 3 处内联 ATR 也已清理；有意不动的只有 `alert_indicators` 的 DIF−DEA 差值（非柱）与 `core/backtest/engine.py` 的 vectorbt 第三方口径。**除本行声明的口径外，禁止在别处新起第二种口径**，以免造成「看起来已统一」的假象 |
| 多用户股票交易平台 | `src/stock_platform/` | 多用户身份、标的目录、时点股票池、PIT 基本面、策略命令、租约、订单意图、broker 凭证和 paper 成交的唯一边界；使用 `sp_*` 独立表。订单必须先持久化再 claim，禁止在 route 中直接下单；SQLite 只允许单进程或 paper 场景，多 worker 实盘必须使用 PostgreSQL |
| 股票行情 Provider | `data_provider/equity/` | CN/HK/US 实时报价和多周期 K 线的唯一新 provider 链；provider 只返回标准化 `EquityQuote`/`EquityBar`，fallback、缓存和落库由 `EquityMarketDataService` 统一处理，禁止在 API 层直接调用第三方数据源 |
| 平台策略执行 | `src/stock_platform/strategy_engine.py` + `src/stock_platform/backtest.py` | QuantDinger Strategy V2（`initialize` + `handle_data`）及 `evaluate(context)` 的隔离执行和单标的回测唯一入口；策略必须在子进程运行，回测只写 `sp_backtest_*`，不得把用户代码塞进 API 进程直接执行 |
| 真实券商账户 | `src/stock_platform/brokers/` + `src/stock_platform/broker_accounts.py` | Alpaca/IBKR 订单、账户、持仓和撤单适配的唯一入口；账户同步和策略持仓漂移只读，不自动修正券商或策略仓位；实盘提交必须经过订单意图、租约和 `STOCK_PLATFORM_LIVE_TRADING_ENABLED` |
| 交易平台前端 | `apps/dsa-web/src/pages/TradingPlatformPage.tsx` + `api/platform.ts` | 多用户交易管理唯一页面入口；平台认证和分析系统管理员认证相互独立，页面只通过 `/api/v1/platform/*` 访问交易域，不直接访问数据库或第三方券商 |

## 2. 前端工具族矩阵（apps/dsa-web/src/utils，43 文件）

### 2.1 格式化族（utils/format.ts 为唯一真源）
| 函数 | 唯一实现位置 | 有意保留的变体 |
|---|---|---|
| `formatNumber`（保留小数位） | `format.ts` | — |
| `formatNumberTrim`（去尾零） | `format.ts` | — |
| `formatPercent` / `formatConfidence` | `format.ts` | — |
| `formatMoney`/`formatPct`（`--` 占位 + locale） | `portfolioFormat.ts` | 语义不同（占位符），有意保留 |
| 日期格式化 | 各组件本地实现 | 未收敛项，登记待 P1-1 续批 |

### 2.2 decisionSignal 族（P1-5 梳理结论：职责分化清晰，无重复实现）
| 模块 | 行数 | 单点职责 | 主要引用方 |
|---|---|---|---|
| `decisionAction.ts` | 259 | 动作标签/语气/i18n + legacy 文本动作推断 | DecisionSignalsPage、PortfolioPage、Timeline、Display、StockBarItem 等 9 处 |
| `decisionSignalLabels.ts` | 99 | 市场/阶段/周期/质量/来源标签映射 | DecisionSignalsPage、Display、Timeline |
| `decisionSignalProfile.ts` | 13 | 决策画像提取（conservative/balanced/aggressive） | Timeline |
| `decisionSignalTime.ts` | 15 | UTC-naive ISO 时间解析（+8h 偏移防护） | Display、Timeline、PortfolioPage |
| `decisionSignalTimeline.ts` | 130 | 时间线点样式 + ACTION_RANK（唯一定义处） | Timeline |
| `compositeSignal.ts` | 318 | T0 复合信号引擎（技术面+AI 综合） | MultiPeriodKLineChart、StockBar（**与决策信号为不同领域，非重复**） |
| `api/decisionSignals.ts` | — | 决策信号 API 客户端 | DecisionSignalsPage |

### 2.3 T0 族（P1 收敛后口径统一）
| 模块 | 职责 |
|---|---|
| `t0Shared.ts` | 唯一常量真源（格子=昨收 0.5%、尾盘 14:40） |
| `intradayT0Signals.ts` | 网格口诀引擎（含原 `t0Strategy` 并入） |
| `t0WatchlistSignal.ts` | 矩阵卡片信号（薄壳，引用共享常量） |
| `taoTSignals.ts`、`t0Review.ts` | 做T信号/复盘辅助（保留待接线确认） |

## 3. 已知边界与防重复约束
- **K 线渲染**：`klineChartShared.ts` 为单一事实源（MA5 样式/分时 241 槽/VWAP/成交量格式化）；两个渲染壳（`KLineChart`/`MultiPeriodKLineChart`）逻辑已统一，组件级合并待 P1 后续。
- **股票代码**：`stockCode.ts` 为规范实现（`normalizeQuery.ts` 重复实现已删）。
- **agent 栈**：`src/agent`（主）、`src/agent_core`（管理器）、`src/agent_src`（在用闭包 56 文件；`analysis/knowledge/memory/orchestrator/tools-analysis/tools-search` 33 文件已退役 2026-08-16）。
- **新增约束**：新增格式化函数 → 并入 `format.ts`；新增 T0 阈值 → 改 `t0Shared.ts` / `t0_engine.py` 常量；新增标签映射 → 并入对应 `*Labels.ts`。
