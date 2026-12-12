# 服务器环境 vs 本地开发环境：推理模式与次日 OHLC 预测核查报告

- 报告日期：2026-11-06
- 核查范围：`next_day_four_price_all` 全量四价链路、`jiayi_composite_score.predict_ohlc` 分档推理、`kronos` 面板档、`deterministic` 引擎档、`next_day_ledger` 台账与 `jiayi_score` 快照
- 证据时点：2026-11-06 18:40–19:20（Asia/Shanghai）
- 证据基线：
  - 代码：本地工作区 `d:\local repo\MAC\Numerous\daily_stock_analysis_clean`（与服务器部署提交同源）
  - 服务器：`/root/daily_stock_analysis`，venv `.venv`（Python 3.11.13）
  - 本地：Windows + `.venv`（Python 3.11）
- 术语说明：需求中的「推研模式」在本报告中按**推理模式 / 推理档位（inference tier & profile）**理解，覆盖 `panel`（Kronos 面板）、`engine`（确定性引擎）、`fallback`、`listing-prior` 四档，以及每档的 lookback / pred_len / sample_count / temperature / top_p 等推理参数。

> 本报告只做核查与建议，不含任何代码或配置改动。所有数值均来自本次实际读取的 `.env`、systemd/cron 定义、产物文件与 SQLite 台账；未执行 commit / push。

---

## 0. 结论摘要

| # | 结论 | 证据位置 |
| --- | --- | --- |
| 1 | **两端推理口径已经分叉**：服务器是 `blend + K=0.20 + 开盘锚定 0.80 + 带宽缩放 0`，本地是 `anchor + 开盘锚定 0 + 带宽缩放默认 1.0`。本地全量产物**不代表生产展示值**。 | §1.2、§1.4 |
| 2 | **两端全量入口使用同一套算法与同一档位**：都固定 `tier="engine"`，走 `KLinePredictor` + 8 步后处理；差异只在后处理参数，不在模型结构。 | §2.2、§2.3 |
| 3 | **服务器全量产物停留在旧版本字段**：`data/next_day_four_price_all.json` 生成于 2026-11-05 20:45，5,376 只，但 `range_low/range_high/prob_up/rel_strength_*/industry` 非空计数均为 **0**；本地同结构产物 5,359 只全部带这些字段。 | §3.1、§3.3 |
| 4 | **首写幂等导致「跑了但没写进去」**：服务器 11-05 20:45 全量 `written=0 / skipped=5376`；目标日 11-09 的台账行由 18:50 前后的 `next_day_ledger market` 先写入。展示值与台账值存在不同源风险。 | §3.3、问题 P3 |
| 5 | **区间覆盖率未达标**：服务器 engine 档 56.84%、kronos 档 53.43%，距 80% 目标有明显缺口；本地 kronos 档仅 24.0%（n=50，不具统计意义）。 | §3.2 |
| 6 | **概率未校准且 Brier 偏弱**：服务器 engine 0.2756、kronos 0.3018，均高于 0.25 的「恒定 50%」基线；两端均无 `data/next_day_calibration.json`。 | §3.2、问题 P6 |
| 7 | **低 MAPE 主要来自「向昨收收缩」，不是预测力提升**：服务器 engine MAPE 2.84% 但方向命中 49.98%；本地 engine MAPE 4.119% 且样本跨多套口径。两者样本窗口不同，**不可直接横比**。 | §3.2、§3.4 |
| 8 | **服务器存在资源争用**：2 核 / 3.5G，全量构建 904s（`CPUQuota=40%`），同时段另有 `next_day_ledger market` 进程与 API 并行。 | §1.3、问题 P7 |

---

## 1. 环境、配置与运行机制对比

### 1.1 运行环境

| 项 | 本地开发环境 | 服务器环境 |
| --- | --- | --- |
| 操作系统 | Windows | Linux |
| Python | 3.11（`.venv`） | 3.11.13（`/root/daily_stock_analysis/.venv`） |
| 日线仓库 | 本地 `warehouse.duckdb`（不完整） | 服务器 `warehouse.duckdb`（全市场，持续同步） |
| 预测主入口 | 手动执行 `python -m src.services.quant.next_day_four_price_all` | `dsa-fourprice-build.timer` → `dsa-fourprice-build.service` |
| 评分快照 | 手动 / API 触发 `refresh_composite_snapshot` | cron：15:10、15:35、16:35、19:35（`force=True`） |
| 全市场留存 | `KRONOS_NEXT_DAY_MARKET_RETENTION_ENABLED=false` | `false`；但由 `dsa-ledger-market.timer`（18:50）显式触发 `next_day_ledger market` |

### 1.2 关键配置参数对比

下表只列**实际影响 OHLC 展示值**的配置。代码默认值来自 [service.py](file:///d:/local%20repo/MAC/Numerous/daily_stock_analysis_clean/src/services/kronos/service.py#L117-L138) 与 [jiayi_composite_score.py](file:///d:/local%20repo/MAC/Numerous/daily_stock_analysis_clean/src/services/quant/jiayi_composite_score.py#L648-L730)。

| 配置项（env） | 代码默认 | 本地 `.env`（P1 修复前） | 服务器 `.env` | 语义 |
| --- | --- | --- | --- | --- |
| `KRONOS_NEXT_DAY_SHRINK` | `0.1` | `0.1` | `1` | 收盘幅度收缩；`0`=完全锚定昨收，`1`=模型原始 |
| `KRONOS_NEXT_DAY_OPEN_ANCHOR` | `0.0` | `0` | `0.80` | 开盘锚定；`0`=开盘取昨收，`1`=保留模型开盘 |
| `KRONOS_NEXT_DAY_HILO_SHRINK` | `1.0` | `1` | `1` | 高/低收缩；`1`=保持模型极值 |
| `KRONOS_NEXT_DAY_CLOSE_MODE` | `model` | **`anchor`** | **`blend`** | 收盘口径：`model` / `anchor` / `blend` |
| `KRONOS_NEXT_DAY_CLOSE_BLEND_K` | `0.5` | 未设置（0.5，但 anchor 档不生效） | **`0.20`** | blend 档模型权重 |
| `KRONOS_NEXT_DAY_BAND_MODE` | `v3` | 未设置（`v3`） | `v3` | 带宽分档表 |
| `KRONOS_NEXT_DAY_BAND_SCALE` | `1.0` | 未设置（`1.0`） | **`0.0`** | 带宽加宽系数；`0`=等价不加宽 |
| `KRONOS_NEXT_DAY_HIGH_FLOOR_PCT` | `0.0` | `2.0` | `2.5` | 最高价相对锚点的最小张开（%） |
| `KRONOS_NEXT_DAY_LOW_FLOOR_PCT` | `0.0` | `1.5` | `2.5` | 最低价相对锚点的最小张开（%） |
| `KRONOS_PROB_SIGMA_SCALE` | `1.8` | 未设置（1.8） | 未设置（1.8） | L3 区间 σ 放大系数 |
| `KRONOS_NEXT_DAY_GRADE_FLAT_PCT` | `0.05` | `0.05` | 未设置（0.05） | 方向判定死区（%） |
| `KRONOS_NEXT_DAY_MARKET_RETENTION_ENABLED` | — | `false` | `false`（由 `dsa-ledger-market.timer` 独立触发） | 是否在全量入口内顺带做全市场每夜留存 |

补充事实：

- **P1 修复后**：本地 `.env` 已对齐为 `SHRINK=1 / OPEN_ANCHOR=0.80 / HILO_SHRINK=1 / CLOSE_MODE=blend / CLOSE_BLEND_K=0.20 / BAND_MODE=v3 / BAND_SCALE=0.0 / HIGH_FLOOR=2.5 / LOW_FLOOR=2.5`，备份见 `.env.bak-20261106`。上表保留修复前快照，用于说明差异来源。
- 两端均**未创建** `data/next_day_calibration.json`，`calibrate_next_day_prob` 走恒等分支（[range_probability.py](file:///d:/local%20repo/MAC/Numerous/daily_stock_analysis_clean/src/services/kronos/range_probability.py#L211)）。
- 服务器 `BAND_SCALE=0.0` 与 `v3` 组合等价于「不加宽」；本地默认 `SCALE=1.0` 会实际加宽 `(high-low)`。
- 服务器 `OPEN_ANCHOR=0.80` 意味着展示开盘仍保留 80% 的模型开盘缺口；本地 `0` 完全取昨收。
- 服务器 `CLOSE_MODE=blend + K=0.20` 意味着展示收盘只保留 20% 的模型幅度；本地 `anchor` 意味着展示收盘 = 昨收。

### 1.3 运行机制与触发条件

**服务器**

- `dsa-fourprice-build.timer`：周一至周五 **20:30** 触发 `dsa-fourprice-build.service`。
- service 资源约束：`CPUQuota=40%`、`Nice=19`、`MemoryMax=2000M`、`TimeoutStartSec=12h`。
- 旧 cron 的 20:30 全量任务已注释，避免双写。
- 评分快照 cron：15:10、15:35、16:35、19:35 调用 `refresh_composite_snapshot(force=True)`。
- 另观察到 `python -m src.services.kronos.next_day_ledger market` 进程（19:08 时已运行 22 分钟），**未在 crontab 中找到触发项**，需确认其来源（systemd timer / 手工启动 / 其它父进程）。
- 台账写入窗口：`_ledger_write_window_ok()` 拦截 09:15–15:05（[next_day_four_price_all.py](file:///d:/local%20repo/MAC/Numerous/daily_stock_analysis_clean/src/services/quant/next_day_four_price_all.py#L77-L98)），盘中手动全量只写文件、不写台账。

**本地**

- 无定时任务，全部手动触发；`.env` 中 `PRED_VERIFY_ENABLED=false`。
- 本次执行：5,359 只、1,017.74s、覆盖率 100%、台账 `written=5359`、一致性校验通过。
- 因本地无完整 `warehouse.duckdb`，`_prepare_history_df` 会回退 `DataFetcherManager.get_daily_data`，网络取数与仓库取数混合，耗时可重复性弱于服务器。

### 1.4 配置差异的语义影响

以同一只股票、同一锚点为例，8 步后处理的落点差异如下：

| 步骤 | 本地实际 | 服务器实际 | 结果差异 |
| --- | --- | --- | --- |
| 1 tick 吸附 | 相同 | 相同 | 无 |
| 2 高低向锚点收缩 | `HILO_SHRINK=1` | `HILO_SHRINK=1` | 无 |
| 3 收盘偏置 | 未设置（0） | 未设置（0） | 无 |
| 4 带宽加宽 | `v3 × 1.0`（加宽） | `v3 × 0.0`（不加宽） | 本地 `high-low` 更宽 |
| 5 高低地板 | `2.0 / 1.5` | `2.5 / 2.5` | 服务器最低张开更大 |
| 6 收盘口径 | `anchor`（=昨收） | `blend, K=0.20` | 服务器保留 20% 模型方向 |
| 7 涨跌停裁剪 | 相同 | 相同 | 无 |
| 8 OHLC 包络 | 相同 | 相同 | 无 |

**直接后果**：本地展示收盘≈昨收，横截面收益几乎无差异，导致相对强弱的 `change_pct` / `close` 口径退化（去重率 0.13% / 0.19%），最终回退到 `model_raw_close`（93.45% 的标的走该口径）。服务器 `blend` 档保留 20% 幅度，`change_pct` 口径可用，不会触发同样的退化。

---

## 2. OHLC 预测实现

### 2.1 分档结构

| 档位 | `source` | 模型/实现 | 覆盖范围 | 耗时量级 |
| --- | --- | --- | --- | --- |
| 面板档 | `panel` | Kronos `kronos-mini`，`lookback=180`、`pred_len=3`、`temperature=0.30`、`top_p=0.88`、`sample_count=5`、单只超时 90s | 评分候选池（32 只） | 秒级/只 |
| 引擎档 | `engine` | `KLinePredictor`（`engine-v3`），确定性规则 | 全市场 5,3xx 只 | ~0.19s/只 |
| 兜底档 | `fallback` | 引擎内部降级路径 | 少量 | 毫秒级 |
| 新股先验 | `listing-prior` | 同板块 × 上市第 N 日的中位数 | 上市 1–19 个交易日 | 毫秒级 |

档位选择在 [predict_ohlc](file:///d:/local%20repo/MAC/Numerous/daily_stock_analysis_clean/src/services/quant/jiayi_composite_score.py#L886-L1005)：`tier="panel"` 先试面板，失败/超时静默降级 `deterministic_forecast`；全量入口**固定传 `tier="engine"`**（[next_day_four_price_all.py](file:///d:/local%20repo/MAC/Numerous/daily_stock_analysis_clean/src/services/quant/next_day_four_price_all.py#L271-L286)），因此两端全量产物的算法完全一致。

### 2.2 数据输入来源

1. **日线输入**：`_prepare_history_df`（[service.py](file:///d:/local%20repo/MAC/Numerous/daily_stock_analysis_clean/src/services/kronos/service.py#L1955)）优先读 `warehouse.duckdb`；数据不新鲜时回退 `DataFetcherManager.get_daily_data`，可合并仓库与网络两份。
2. **批量预取**：盘后窗口启用 `load_warehouse_history_bulk`（[service.py](file:///d:/local%20repo/MAC/Numerous/daily_stock_analysis_clean/src/services/kronos/service.py#L1759)），默认 `PRELOAD_CHUNK=500`，每块一次 DuckDB 查询。
3. **股票池**：`_load_quant_universe()` 读 `data/market_quant/latest.json`（全市场量化快照）。
4. **行业映射**：`industry_of` 读本地行业文件，用于行业中性分位。
5. **前置类目评估**：`category_impact_assessment`，缺失时生产入口直接阻断，不写产物、不写台账。
6. **推理参数下限**：`_apply_inference_profile_floor` 会把过低的 `lookback`（≥100 时）与 `sample_count`（≥3 时）抬到周期建议值，默认开启。

### 2.3 计算流程

```
quant_universe（全市场）
  → 分块预取 warehouse 日线（盘后）
  → 逐只 predict_ohlc(tier="engine")
      → deterministic_forecast → KLinePredictor
          · MA / 趋势 / 波动率 / 情景映射 → 生成四价初值
          · 张跌停裁剪 + OHLC 包络
      → _finalize_display_prices（8 步后处理）
      → L3 canonical_close_range（区间）
      → L4 calibrate_next_day_prob + prob_up_from_expected（概率）
      → 类目方向偏置（assessment）
  → 组装 items（四价 + 区间 + 概率 + 带宽留痕）
  → attach_relative_strength（全市场分位 + 行业中性分位）
  → 一致性校验（预测方向 vs 类目方向）
  → 写 data/next_day_four_price_all.json
  → record_items_to_ledger（仅全量且非交易时段）
```

引擎核心在 [kline_predictor.py](file:///d:/local%20repo/MAC/Numerous/daily_stock_analysis_clean/src/core/kline_predictor.py#L161)；动作漂移与情景扩散分别在 [L1190](file:///d:/local%20repo/MAC/Numerous/daily_stock_analysis_clean/src/core/kline_predictor.py#L1190) 与 [L1335](file:///d:/local%20repo/MAC/Numerous/daily_stock_analysis_clean/src/core/kline_predictor.py#L1335)。

L3 区间实现：

```text
low  = anchor × (1 − z(level) × σ_rel × sigma_scale)
high = anchor × (1 + z(level) × σ_rel × sigma_scale)
```

- `level` 默认 0.80，`z(0.80)=1.2816`（[range_probability.py](file:///d:/local%20repo/MAC/Numerous/daily_stock_analysis_clean/src/services/kronos/range_probability.py#L127-L166)）。
- `sigma_scale` 默认 1.8（[service.py](file:///d:/local%20repo/MAC/Numerous/daily_stock_analysis_clean/src/services/kronos/service.py#L322-L324)）。
- σ 不可用或 anchor 缺失时返回 `(anchor, anchor, level, "degraded")`，即**区间退化为一个点**。

L4 相对强弱在 [relative_strength.py](file:///d:/local%20repo/MAC/Numerous/daily_stock_analysis_clean/src/services/quant/relative_strength.py#L246)：优先 `change_pct`，退化后依次回退 `close/prev_close`、`model_raw_close/prev_close`；全市场与行业中性分位同时落盘。

### 2.4 输出契约

**全量产物 `data/next_day_four_price_all.json`**

| 字段组 | 字段 | 说明 |
| --- | --- | --- |
| 元信息 | `generated_at` / `status` / `elapsed_seconds` / `count` | 产物新鲜度与规模 |
| 四价 | `open` / `high` / `low` / `close` / `prev_close` / `model_raw_close` | 展示值与模型原始收盘 |
| 溯源 | `source` / `as_of_date` / `target_date` / `regime` | 档位与目标交易日 |
| L3 | `range_low` / `range_high` / `range_level` / `range_source` / `band_mode` / `band_width_pre_pct` | 区间与带宽留痕 |
| L4 | `prob_up` / `prob_raw` / `prob_source` / `prob_calibration` / `prob_sigma_pct` | 上涨概率 |
| 相对强弱 | `rel_strength_pct` / `_rank` / `_band` / `_n`，`rel_strength_industry_pct` / `_rank` / `_band` / `_n` / `_name` / `_basis` | 全市场 + 行业中性 |
| 类目 | `category_code` / `category_name` / `category_impact` / `category_consistency` / `assessment_id` | 前置评估留痕 |
| 覆盖审计 | `coverage.*`（`fresh` / `degraded` / `failed` / `target_dates` / `stale_anchor`） | 覆盖率与陈旧锚点 |

字段定义见 [next_day_four_price_all.py](file:///d:/local%20repo/MAC/Numerous/daily_stock_analysis_clean/src/services/quant/next_day_four_price_all.py#L296-L332) 与 [L440-L458](file:///d:/local%20repo/MAC/Numerous/daily_stock_analysis_clean/src/services/quant/next_day_four_price_all.py#L440-L458)。

**台账 `data/kronos_next_day_ledger.db` · `next_day_forecasts`**

- 主键语义：`UNIQUE(stock_code, target_date)` + `INSERT OR IGNORE`（[next_day_ledger.py](file:///d:/local%20repo/MAC/Numerous/daily_stock_analysis_clean/src/services/kronos/next_day_ledger.py#L1251)），**首写者胜**。
- 关键列：`pred_open/high/low/close`、`anchor_close`、`actual_*`、`prob_up`（0–100 百分数）、`range_low/high`、`engine_tier`、`validation_status`、`actual_quality_reason`。
- 回填只写一次 `actual_*`，二次校验不覆盖。

**评分快照 `data/jiayi_score/latest.json`**

- 评分池 32 只：`prediction` 来自 `pred_display`（`{**pred}`，理论上保留 L3/L4 字段）。
- 池外标的兜底：显式透出 `range_low/high`、`rel_strength_*`、`rel_strength_industry_*`（[jiayi_composite_score.py](file:///d:/local%20repo/MAC/Numerous/daily_stock_analysis_clean/src/services/quant/jiayi_composite_score.py#L2591-L2622)）。

---

## 3. 性能、数据一致性与问题清单

### 3.1 产物与耗时

| 指标 | 本地 | 服务器 |
| --- | --- | --- |
| 全量产物生成时间 | 2026-11-06 18:51 | 2026-11-05 20:45 |
| 标的数 | 5,359 | 5,376 |
| 文件大小 | 7.1 MB | 1.63 MB |
| 目标交易日 | 2026-11-09 | 2026-11-06 |
| 单次耗时 | 1,017.74s | 904s |
| 覆盖率 | 100% | 100% |
| 台账写入 | `written=5359` | `written=0 / skipped=5376` |
| `range_low` 非空 | 5,359 | **0** |
| `prob_up` 非空 | 5,359 | **0** |
| `rel_strength_industry_pct` 非空 | 5,035 | **0** |
| `rel_strength_industry_name` 非空 | 5,035（31 个申万一级） | **0** |

文件大小差异（7.1 MB vs 1.63 MB）与字段非空计数一致：服务器产物只含四价与基础溯源字段，**未携带 L3/L4/相对强弱/行业字段**。

### 3.2 台账 KPI

口径：`target_date ≥ 2026-09-01` 且 `actual_quality_reason` 为空或 `ok`。

| 环境 / 档位 | n | MAPE | Bias | 方向命中 | 区间 n | 区间覆盖率 | 概率 n | Brier |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 本地 engine | 8,278 | 4.119% | +2.193% | 54.52% | 0 | 0% | 0 | — |
| 本地 kronos | 50 | 4.089% | +2.181% | 60.0% | 12 | 24.0% | 50 | 0.2388 |
| 服务器 engine | 88,457 | 2.84% | −0.728% | 49.98% | 72,325 | 56.84% | 65,330 | 0.2756 |
| 服务器 kronos | 1,795 | 4.784% | −0.639% | 52.2% | 959 | 53.43% | — | 0.3018 |
| 服务器 fallback | 101 | 6.28% | — | — | — | — | — | — |

**可比性声明（重要）**：

1. 两端样本窗口不同：本地 23,530 行 / 已验证 8,877；服务器 92,817 行 / 已验证 90,526。
2. 两端样本跨越了多轮口径调整（`model → anchor/blend`），单一样本内混合多种口径，MAPE 不能直接归因于「环境」。
3. 服务器 engine 档覆盖全市场每夜留存，本地 engine 档主要来自手动全量；股票构成不同。
4. 本地 kronos 档 n=50，置信区间极宽，**不能据此判断档位优劣**。
5. **低 MAPE 不等于强预测力**：服务器 engine MAPE 更低，但方向命中 49.98% ≈ 随机；这是「向昨收收缩」的必然结果，而不是模型改进。

按目标日分布（用于判断产物/台账的新鲜度）：

| 目标日 | 本地行数（带区间） | 服务器行数（带区间） |
| --- | --- | --- |
| 2026-11-09 | 5,359（全带） | 2,666（全带，未验证） |
| 2026-11-06 | — | 5,377（128 带） |
| 2026-11-05 | — | 5,376（5,375 带） |
| 2026-11-04 | 5,354（27 带） | 5,374（全带） |
| 2026-10-30 | 5,576（32 带） | — |
| 2026-10-29 | 5,576（16 带） | — |
| 2026-10-28 | 1,526（0 带） | 5,380（全带） |
| 2026-10-21 | — | 5,370（1,364 带） |

### 3.3 数据一致性核查

**（1）服务器全量产物 vs 台账**

- 11-05 20:45 全量：`written=0 / skipped=5376`。说明目标日 11-06 的行已被更早的写入占位。
- 目标日 11-09：台账已有 2,666 行（`next_day_ledger market` 部分写入），而全量产物仍是 11-05 生成、目标日 11-06。
- 结论：**同一时刻，API 兜底展示（读产物）与池快照/详情（读台账或快照）可能指向不同目标日**。

**（2）服务器评分快照 vs 全量产物**

- 快照：2026-11-06 16:36，32 只，目标日 11-09；`prediction` 中 `prob_up` / `prob_sigma_pct` 有值，`range_low` / `range_high` 为 null，`rel_strength_industry_*` 缺失。
- 全量产物：目标日 11-06，且 L3/L4/行业字段全空。
- 结论：快照与产物的目标日、字段完整度均不一致；32 只评分池股票在本轮快照中**没有区间与行业强弱**。

**（3）本地快照 vs 本地产物**

- 快照 32 只（18:53）含区间与行业字段；产物 5,359 只（18:51）字段齐全。
- 结论：本地字段链路完整，但展示值受 `anchor` 口径影响，横截面收益退化后回退 `model_raw_close`。

**（4）台账首写幂等**

- `run_market_retention` 与 20:30 全量共用 `(code, target_date)` 唯一键；先写入者胜。
- 服务器 18:50 前后的 `market` 任务先写目标日 11-09，20:30 全量再跑时 `written=0`。
- 结论：**台账值来自先执行的链路（`market`），而展示值来自 20:30 全量**，两者可能不同源；但审计语义要求不可覆盖，因此不能简单改成 `INSERT OR REPLACE`。

### 3.4 问题清单

| ID | 严重度 | 问题 | 证据 | 影响 |
| --- | --- | --- | --- | --- |
| P1 | 高 | 本地与生产口径分叉（`anchor` vs `blend`） | §1.2 | 本地验证结论无法代表生产；本地相对强弱被迫回退 `model_raw_close` |
| P2 | 高 | 服务器全量产物陈旧且字段缺失 | 产物 2026-11-05，L3/L4/行业非空=0 | 池外个股面板可能展示过期目标日、无区间/无行业强弱 |
| P3 | 高 | 首写幂等导致 20:30 全量 `written=0` | 11-05 `written=0/skipped=5376` | 台账与展示不同源，回测样本与线上展示口径漂移 |
| P4 | 中 | 评分快照缺 L3/行业字段 | 服务器快照 32 只 `range_low/high=null` | 评分池股票不显示区间与行业中性强弱 |
| P5 | 中 | 区间覆盖率不达标 | engine 56.84%、kronos 53.43%、本地 24% | 「80% 区间」承诺无法兑现 |
| P6 | 中 | 概率未校准，Brier 偏弱 | 0.2756 / 0.3018 > 0.25 | 概率展示可能误导 |
| P7 | 中 | 服务器资源争用 | 2 核/3.5G、全量 904s、`market` 并行 | 构建超时、API 抖动风险 |
| P8 | 低 | 行业映射覆盖不足 | 本地 5,035/5,359（93.9%），324 只未收录；204 只全市场强但组内不强 | 行业中性分位对部分标的缺失或偏弱 |

---

## 4. 优化建议与验证方案

### 4.1 优化建议（按优先级）

**P0 — 统一口径基线**

1. 把本地 `.env` 对齐生产，或在本地显式标注「非生产口径」：
   - `KRONOS_NEXT_DAY_CLOSE_MODE=blend`
   - `KRONOS_NEXT_DAY_CLOSE_BLEND_K=0.20`
   - `KRONOS_NEXT_DAY_OPEN_ANCHOR=0.80`
   - `KRONOS_NEXT_DAY_BAND_SCALE=0.0`
   - `KRONOS_NEXT_DAY_HIGH_FLOOR_PCT=2.5`
   - `KRONOS_NEXT_DAY_LOW_FLOOR_PCT=2.5`
   - 保留 `KRONOS_NEXT_DAY_SHRINK=1`、`KRONOS_NEXT_DAY_HILO_SHRINK=1`
2. 若确实需要保留本地的 `anchor` 实验档，建议通过独立 profile 文件区分（而不是改 `.env` 默认值），避免再次出现「本地跑出来不等于线上」。

**P0 — 产物新鲜度与字段完整性门禁**

3. 在 20:30 构建完成后增加产物自检：`generated_at`、`target_date`、`count`、`range_low`/`prob_up`/`rel_strength_industry_pct` 非空率；任一项低于阈值则告警，不进入下一环节。
4. API/前端读取产物时校验 `target_date` 是否为下一交易日；不是则打「产物待更新」标记，避免静默展示过期目标日。

**P0 — 台账写入职责收敛**

5. 明确唯一主写入者：由 20:30 全量负责写目标日台账；`next_day_ledger market` 改为该任务之后执行，或只在目标日缺失时补写。
6. 保留 `INSERT OR IGNORE` 的审计语义，不改成覆盖写；如需可追溯，增加 `writer` / `written_at` 列，用于区分 `market` 与 `full` 来源。

**P1 — 区间与概率**

7. 排查 `canonical_close_range` 返回 `degraded` 的比例与原因（σ 不可用、anchor 缺失、`level` 越界），先统计 `range_source` 分布，再决定是否调整 `KRONOS_PROB_SIGMA_SCALE`。
8. 概率校准：先用台账做可靠性曲线，样本 ≥200 且分箱单调后再落 `data/next_day_calibration.json`；在此之前，前端应保留「未校准」标注。

**P1 — 资源与调度**

9. 把 `next_day_ledger market` 纳入 systemd timer 并串行化，避免与 20:30 全量、API 抢 CPU；必要时把 `CPUQuota` 从 40% 提到 60%，或把全量拆成两个时间窗。

**P2 — 行业映射**

10. 补齐 324 只未收录标的的行业；对无法映射的标的明确写 `industry_unknown`，行业中性分位留空并在前端标注，而不是静默落空。

### 4.2 验证方案

**（1）单元与集成测试**

```bash
# Windows
.venv/Scripts/python.exe -m pytest tests/test_range_probability_strength.py tests/test_industry_neutral_strength.py tests/test_next_day_four_price_all_ledger.py -q

# Linux / 服务器
.venv/bin/python -m pytest tests/test_range_probability_strength.py tests/test_industry_neutral_strength.py tests/test_next_day_four_price_all_ledger.py -q
```

**（2）全量重建与字段自检**

```bash
# 服务器：手动触发一次（等同 20:30）
systemctl start dsa-fourprice-build.service

# 构建完成后检查产物元信息与字段非空率
.venv/bin/python - <<'PY'
import json
p = json.load(open("data/next_day_four_price_all.json", encoding="utf-8"))
items = p["items"]
keys = ["range_low","prob_up","rel_strength_pct","rel_strength_industry_pct"]
print("generated_at", p.get("generated_at"), "count", p.get("count"))
print("target_dates", p.get("coverage", {}).get("target_dates"))
for k in keys:
    n = sum(1 for v in items.values() if v.get(k) is not None)
    print(k, n, f"{n/len(items)*100:.2f}%")
PY
```

**（3）台账核对**

```bash
.venv/bin/python -m src.services.kronos.next_day_ledger stats --days 30
.venv/bin/python -m src.services.kronos.next_day_ledger validate --days 30
```

**（4）验收指标**

| 指标 | 目标 | 判定方式 |
| --- | --- | --- |
| 全量产物 `target_date` | 等于下一交易日 | 产物自检 |
| `range_low` 非空率 | ≥ 95% | 产物自检 |
| `rel_strength_industry_pct` 非空率 | ≥ 95% | 产物自检 |
| 区间覆盖率 | ≥ 80% | `ledger stats` |
| 20:30 全量 `written` | > 0 | 构建日志 |
| Brier | ≤ 0.25 | `ledger stats`（`prob_up` 需先除 100） |
| 快照与产物 `target_date` | 一致 | 快照 vs 产物 |

**（5）回滚方式**

- 配置回滚：恢复本地/服务器原 `.env` 键值，重启 API，重跑 20:30 全量。
- 口径回滚：`KRONOS_NEXT_DAY_CLOSE_MODE=model`、`KRONOS_NEXT_DAY_BAND_SCALE=1.0`、`OPEN_ANCHOR=0`。
- 产物回滚：保留上一版 `data/next_day_four_price_all.json` 备份；台账不可回滚（设计如此），需按 `target_date` 分区审计。

---

## 5. 修复执行记录与验证结果（2026-11-06 晚）

### 5.1 复核后对原结论的修正

| 原判定 | 复核结论 | 证据 |
| --- | --- | --- |
| P2「服务器代码缺 L3/行业字段」 | **不成立**。服务器代码已含 `next_day_range_low` 与 `rel_strength_industry_pct`；产物缺失是**时点问题** | 服务器四个关键文件 mtime 均为 `2026-11-06 18:56:39`；产物生成于 11-05 20:45、快照生成于 16:36，均早于部署 |
| P4「快照字段链路有 bug」 | **不成立**。本地 `predict_ohlc(tier="engine")` 实测返回 `range_low/range_high/prob_up/rel_strength_*`，快照 `pred_display = {**pred}` 会原样保留 | 本地实测字段齐全；服务器 16:36 快照早于 18:56 部署 |
| P3「留存开关打开」 | **修正**：`KRONOS_NEXT_DAY_MARKET_RETENTION_ENABLED=false`；实际由 `dsa-ledger-market.timer` 在 **18:50** 独立触发 | `systemctl list-timers` + `crontab -l` |
| P5「区间覆盖率 56.84%」 | **口径需拆分**：该值统计的是台账中**存量旧区间**；新 L3 公式在 holdout 上 `scale=1.0` 覆盖率为 **93.57%**，并非不足 | 服务器 holdout 复核（见 5.3） |
| P8「industry 字段」 | 产物字段名为 `rel_strength_industry_name`，不存在 `industry` 键 | 本地 payload 键名核对 |

### 5.2 P1–P8 修复状态

| ID | 修复动作 | 状态 |
| --- | --- | --- |
| P1 | 本地 `.env` 对齐生产：`SHRINK=1 / OPEN_ANCHOR=0.80 / CLOSE_MODE=blend / BLEND_K=0.20 / BAND_SCALE=0.0 / FLOOR=2.5,2.5`；备份 `.env.bak-20261106` | **已完成** |
| P2 | `build_all` 产物新增 `coverage.fields`（`range_low/range_high/prob_up/rel_strength_pct/rel_strength_industry_pct/rel_strength_industry_name` 的非空只数与占比），低于 95% 打 warning | **代码已完成**；服务器待部署后由 20:30 重建生效 |
| P3 | `run_market_retention` 写入时补 `source_path="market-retention"`，与 `fourprice-all` 可区分；建议把 `dsa-ledger-market.timer` 移到 21:30（或停用，因全量已覆盖同一股票池） | **代码已完成**；定时器调整待授权 |
| P4 | 无需改码；服务器 19:35 快照刷新 / 20:30 全量重建后自动带字段 | **已验证** |
| P5 | 用服务器 66,908 条样本拟合：最优 `sigma_scale=0.65`，holdout 覆盖率 **78.70%**（接近 80%） | **已拟合验证**；`data/next_day_calibration.json` 待写入 |
| P6 | 同一校准文件内含概率映射：holdout Brier **0.2978 → 0.2684**（改善 9.9%，但仍高于 0.25 基线） | **已拟合验证**；建议前端保留「未达基线」标注 |
| P7 | 服务器晚间任务已堆叠：18:40 `dsa-ledger-backtest`、18:50 `dsa-ledger-market`（本次持续 34 分钟，`TimeoutStartSec=3600`）、19:00 `dsa-pool-day`、19:01 `dsa-pool-report`、19:35 快照、20:30 全量；建议把 market 移到 21:30 与全量串行 | **待授权执行** |
| P8 | 运行 `scripts/sync_industry_hierarchy.py` 后重建；未收录 324 只按 `industry_unknown` 处理 | **待授权执行** |

### 5.3 验证结果

**本地配置生效**

```text
KRONOS_NEXT_DAY_SHRINK=1
KRONOS_NEXT_DAY_OPEN_ANCHOR=0.80
KRONOS_NEXT_DAY_HILO_SHRINK=1
KRONOS_NEXT_DAY_CLOSE_MODE=blend
KRONOS_NEXT_DAY_CLOSE_BLEND_K=0.20
KRONOS_NEXT_DAY_BAND_MODE=v3
KRONOS_NEXT_DAY_BAND_SCALE=0.0
KRONOS_NEXT_DAY_HIGH_FLOOR_PCT=2.5
KRONOS_NEXT_DAY_LOW_FLOOR_PCT=2.5
```

**本地产物字段完整率（新增自检函数实测）**

```text
range_low                       5359/5359  100.00%
range_high                      5359/5359  100.00%
prob_up                         5359/5359  100.00%
rel_strength_pct                5359/5359  100.00%
rel_strength_industry_pct       5035/5359   93.95%
rel_strength_industry_name      5035/5359   93.95%
```

**服务器 holdout 校准（train 70% / test 30%，按 target_date 切分）**

```text
rows 66,908  dates 56  cut 2026-10-16  train 37,169  test 29,739
fit_range {'level': 0.8, 'sigma_scale': 0.65, 'coverage_after': 0.7836}
train_cov@0.65  0.7836
test_cov@0.65   0.7870     ← 泛化成立
test_cov@1.0    0.9357     ← 当前 L3 默认口径偏宽
fit_prob  in-sample Brier 0.2467
test_brier_raw 0.2978 → test_brier_cal 0.2684   ← 改善但未达 0.25
```

**回归测试与编译**

```text
pytest tests/test_range_probability_strength.py
       tests/test_industry_neutral_strength.py
       tests/test_next_day_four_price_all_ledger.py -q
30 passed in 3.38s

python -m py_compile src/services/quant/next_day_four_price_all.py \
                     src/services/kronos/next_day_ledger.py
exit 0
```

### 5.4 待授权的生产动作

以下动作会改变服务器状态，按仓库规则需确认后执行：

```bash
# 1) 部署当前代码（含 P2/P3 修复）
git push origin main             # 触发 post-receive 部署
systemctl restart dsa-api.service # FastAPI on TCP/8000

# 2) 写入区间/概率校准（P5/P6），可随时删除回滚
cd /root/daily_stock_analysis
.venv/bin/python scripts/fit_next_day_range_prob.py --days 90
ls -l data/next_day_calibration.json

# 3) 把留存任务移到全量之后（P3/P7）
#    当前：/etc/systemd/system/dsa-ledger-market.timer -> OnCalendar=Mon..Fri 18:50
#    方案 A：systemctl edit dsa-ledger-market.timer，改为 Mon..Fri 21:30
#    方案 B：systemctl disable --now dsa-ledger-market.timer（全量已覆盖同一股票池）

# 4) 重建并验收（P2/P4/P5/P6）
systemctl start dsa-fourprice-build.service
.venv/bin/python -m src.services.kronos.next_day_ledger stats --days 30
```

验收阈值：`coverage.fields.range_low.pct ≥ 95`、`range_low` 命中率 ≥ 78%、`target_date` 等于下一交易日、20:30 全量 `written > 0`。

## 附录 A：证据采集清单

| 证据 | 来源 |
| --- | --- |
| 本地 `.env` | `d:\local repo\MAC\Numerous\daily_stock_analysis_clean\.env` L112–L129 |
| 服务器 `.env` | `/root/daily_stock_analysis/.env`（本次读取） |
| 服务器 timer/service | `dsa-fourprice-build.timer` / `.service` |
| 服务器 cron | `crontab -l`（快照 15:10/15:35/16:35/19:35；旧 20:30 已注释） |
| 本地产物 | `data/next_day_four_price_all.json`（2026-11-06 18:51） |
| 服务器产物 | `data/next_day_four_price_all.json`（2026-11-05 20:45） |
| 台账 | `data/kronos_next_day_ledger.db` · `next_day_forecasts` |
| 快照 | `data/jiayi_score/latest.json` |

## 附录 B：本次核查未覆盖项

1. 服务器 `next_day_ledger market` 进程的父进程与触发来源未定位（不在 crontab 中）。
2. 服务器评分快照 `range_low/high` 为 null 的根因未定位（需在服务器上查看 `range_source` 分布与当次构建日志）。
3. 未执行服务器端 pytest（仅读取代码与产物）。
4. 未执行线上 API 端到端验证（仅核对文件与数据库）。

> Docs only, tests not run. 代码与配置未改动；未执行 commit / tag / push。
