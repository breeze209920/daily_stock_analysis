# 模块职责矩阵（Module Registry）

> 目的：防重复新增——每个服务/工具的单点职责与引用方边界在此登记；新增功能前先查本表，职责已存在则复用，不另起平行实现。
> 维护规则：新增/合并模块时同步更新本表；与代码扫描不一致时以代码为准并修正本表。
> 更新日期：2026-08-16（P1-5 decisionSignal 族梳理 + P1-2 agent_src 退役后）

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
| 价值评估 | `stock_value_service`（评分/评级/日报） | 与 `alphasift_service` 评分边界：评估周期在 `stock_value_service` |
| 通知 | `alert_service` + `alert_indicators` + `portfolio_alerts` + `market_light_alerts` | 单一入口 + 子评估器 |
| 配置/系统 | `system_config_service`（配置校验/热更新）、`system_cache_service`、`runtime_scheduler` | — |
| 数据对齐 | `market_stats_alignment`、`market_stats_health`、`stock_index_remote_service` | — |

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
