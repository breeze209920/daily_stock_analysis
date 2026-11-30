# 次日四价预测 · 严格交易决策规则体系（v1，2026-10-14）

> 依据：600623 华谊集团「预测四价 vs 实际四价」台账（`data/kronos_next_day_ledger.db`）。
> 台账实现：[src/services/kronos/next_day_ledger.py](../src/services/kronos/next_day_ledger.py)；
> 接口：[api/v1/endpoints/kronos_ledger.py](../api/v1/endpoints/kronos_ledger.py)。
> 本文档是这套交易决策规则的**唯一真源**；改规则必须先改这里，再改代码。

---

## 0. 唯一依据（规则 R1）

- 适用范围：模拟盘自动操盘与一键跟随中「以次日四价预测为输入」的全部决策。
- **唯一依据** = 留存台账里「预测四价 vs 实际 OHLC」的对比数据，及由其派生的 KPI（MAPE / 命中率 / 包住率 / 覆盖率 / 定级）。
- **不得**引入主观判断、盘感、未入台账的临时信号或事后解释。
- 台账本体**只读**：首次盘后留存 → `UNIQUE(stock_code, target_date)` + `INSERT OR IGNORE`；二次核对仅在 `actual_close IS NULL` 时写一次，**已核对历史永不改写**；`as_of_date` 早于 30 天自动清理。

## 1. 已验证的当前预测规则（v1，冻结）

600623 留存明细（口径 = 面板四价优先 `base_*`）：

| 目标日 | 前收 | 预测 开/高/低/收 | 实际 开/高/低/收 | 偏离最大字段 | 定级 |
| --- | --- | --- | --- | --- | --- |
| 2026-10-12 | 8.72 | 8.71 / 8.89 / 8.65 / 8.80 | 8.70 / 9.12 / 8.70 / 8.81 | 最高 −2.52% | 精准 |
| 2026-10-13 | 8.81 | 8.85 / 8.95 / 8.73 / 8.81 | 8.81 / 9.18 / 8.76 / 8.94 | 最高 −2.51% | 错误（方向反转） |
| 2026-10-14 | 8.94 | 9.02 / 9.11 / 8.84 / 8.92 | 8.91 / 9.19 / 8.86 / 8.90 | 开盘 +1.24% | 精准 |
| 2026-10-15 | 8.90 | 8.94 / 9.04 / 8.80 / 8.88 | 待核对 | — | 待核对 |

KPI（n=3，§8 有样本量声明）：

| 维度 | n | MAPE | ≤1% | ≤2.5% | 包住 |
| --- | --- | --- | --- | --- | --- |
| 开盘 | 3 | 0.60% | 66.7% | 100% | — |
| 最高 | 3 | **1.97%** | 33.3% | 33.3% | **0.0%** |
| 最低 | 3 | 0.38% | 100% | 100% | **100.0%** |
| 收盘 | 3 | 0.60% | 66.7% | 100% | — |
| 区间 | 3 | 带宽比 **0.62x** | — | — | 高低全包 **0.0%** |

汇总：收盘 MAPE 0.597%、≤1% 66.7%、区间覆盖率 100%、方向命中 66.7%；定级 精准 2 / 错误 1。

**三条由此确立的硬事实**

1. **预测最低系统性偏低**（包住 100%）：实际最低 3/3 都高于预测最低 → 买价压在预测最低上**永远买不到**。
2. **预测最高系统性偏低**（包住 0%，MAPE 1.97%）：实际最高 3/3 都高于预测最高 → 卖价压在预测最高上**卖不出**。
3. **预测区间偏窄**（带宽比 0.62x，高低全包 0%）→ 四价不可当「边界」用，只能当**参考中枢**。

## 2. 执行缓冲规则（规则 R3：不得打满四价阈值）

| 侧 | 规则 | v1 默认 | 依据 |
| --- | --- | --- | --- |
| 买入限价 | `预测最低 × (1 + buy_tol)` | **+0.5%** | 最低包住 100% → 必须向上让开 |
| 卖出限价 | `预测最高 × (1 − sell_tol)` | **−2.0%** | 最高包住 0% / MAPE 1.97% → 必须向下让开 |
| 止损位 | `入场价 × (1 − stop_loss_pct)` | 4%（策略行） | 长窗口回放（见复盘报告 §9） |
| 止盈位 | `入场价 × (1 + take_profit_pct)` | 10%（建议值），且 **≥ 止损** | 同上；3% 止盈会把期望拖到 ≈0 |

- 配置入口：`SIM_PRED_BUY_TOL_PCT` / `SIM_PRED_SELL_TOL_PCT`（见 `.env.example`）；止损止盈在策略行（`sim_strategies.stop_loss_pct / take_profit_pct`）。
- 代码入口：[prediction_levels.aligned_limit](../src/sim_trading/prediction_levels.py)（自动操盘）与 [follow_plans](../src/sim_trading/follow_plans.py)（一键跟随），两侧同源。
- **禁止**任何路径直接用 `pred_low` / `pred_high` 原值下单（等价 buffer=0）。
- 回放结论（同口径、267 个交易日）：买侧小幅缓冲即可成交；卖侧缓冲过小会长期挂不到 → 与台账证据一致。

## 3. 准入闸门（基于 KPI 的可量化阈值）

开新仓前，该标的台账须同时满足（**样本 n ≥ 20 才启用**；n < 20 视为「样本不足」，只允许按 §2 的保守缓冲执行、不得放大仓位）：

| 指标 | 门槛 |
| --- | --- |
| 收盘 MAPE | ≤ 1.5% |
| 收盘 ≤1% 占比 | ≥ 50% |
| 区间覆盖率 | ≥ 90% |
| 最低包住率 | ≥ 80%（否则买侧缓冲再 +0.5pp） |
| 最高包住率 | ≥ 40%（低于则卖侧只能用分段落袋，不得挂单死等 `pred_high`） |

> 当前 n=3，闸门**不启用**；先作为规则登记，达到样本量后落代码。

## 4. 不得临时变更（规则 R2）

- 规则冻结：任何阈值或缓冲的改动 = **升版本号**（v1 → v2）＋ 在台账上做**同窗口前后对比** ＋ 更新本文档。
- 单次交易内不得改判；即使预测明显错误（如 10-13 判「错误」），也必须**按既定规则执行**（该止损就止损），不得事后放宽标准。
- 反向约束同样成立：不得因为「预测看起来很准」就临时放大仓位或取消缓冲。

## 5. 迭代方向（规则 R4：只聚焦四价精准率）

- v1 → v2 只做一件事：**提升开 / 高 / 低 / 收四个价格的 MAPE 与包住率**，重点是「最高」（包住 0%、MAPE 1.97%）。
- **不允许**用「放宽执行规则 / 放大仓位 / 延长持有」来掩盖预测误差。
- 每轮迭代必须给出同窗口前后对比：四价 MAPE、≤1% 占比、包住率、带宽比，并标注样本 n。

## 6. 持续监控指标（可量化追溯）

- **全局**：收盘 MAPE、≤1% 占比、区间覆盖率、方向命中率、四档定级分布（精准 / 标准 / 偏离 / 错误）。
- **逐字段**（开 / 高 / 低 / 收）：n、MAPE（均值 / 中位）、≤1%、≤2.5%、方向命中率、包住率（高 / 低）。
- **区间**：预测带宽 / 实际带宽、高低全包率。
- 取数：`GET /api/v1/kronos/next-day-history`（含 `stats`）、`GET /api/v1/kronos/next-day-history.csv`；
  CLI：`python -m src.services.kronos.next_day_ledger stats|list|export|backtest|market|validate`。
  - `backtest` 在回填真实四价后会自动跑一次批量偏离校验（结果在返回值的 `validation` 字段）；
    `validate` 可单独补跑，按 `id` 升序**扫完窗口内全部留存行**（不受界面条数上限约束），
    除重算并回写 `validation_status` 外，还会给出四价收缩系数建议值（仅建议，不自动改写配置）。
- 节奏：每交易日盘后自动回测（`run_daily_backtest`，18:40 后；回填按 `id` 升序**扫完**全部待核对行）+ 每日 CSV 快照；每周看一次定级分布与包住率趋势。
  - 若仓库「最近一个已收盘交易日」的日线尚未刷新（行数 < `KRONOS_NEXT_DAY_BACKTEST_MIN_BARS`，默认 1000），回测本轮**自动延后重试**（不标记当日已跑），避免逐只打行情快照兜底。

## 7. 落地状态

| 要求 | 状态 |
| --- | --- |
| 唯一依据 / 首次留存不可修改 / 30 天滚动保留 | 已实现（`next_day_ledger.py`） |
| CSV 全量字段导出（62 列，含偏离、定级与校验状态） | 已实现；本次已导出 600623 与全盘（见下） |
| 逐字段 KPI（n / MAPE / 达标率 / 包住率） | 已实现（`_field_stats`） |
| 执行缓冲（不得打满，买卖非对称） | **本次新增**：默认 +0.5% / −2.0%，可用 env 覆盖；自动操盘与一键跟随同源 |
| 准入闸门（§3） | **未实现**（样本 n=3；先登记规则） |
| 版本冻结与对比流程 | 以本文档为唯一真源 |
| 入库校验状态（`validation_status`） | **本次新增**：写入即标注 passed/failed，盘后回测与 `validate` 按偏离定级刷新为 passed/warning/failed/pending/skipped |

导出产物（本次）：

- `data/kronos_next_day_csv/next_day_ledger_600623_30d.csv`（4 行：10-12 / 10-13 / 10-14 / 待核对 10-15）
- `data/kronos_next_day_csv/next_day_ledger_all_30d.csv`（全盘 5000 行）

## 8. 局限（勿据此放大仓位）

- **n=3**：所有百分比都是小样本，§2 的缓冲与 §3 的闸门均为**暂定值**；正式冻结需 n ≥ 20（约一个月）。
- 600623 单只样本不代表全市场；全市场口径请看全盘 CSV。
- 台账按设计保留「首次留存」：若当日盘中先落了引擎行、收盘后才有面板行，基准口径按面板四价对齐（`base_*`），但 `pred_*` / `model_raw_*` 原始列一字不改。
- 规则只约束「用四价做决策」的路径；不覆盖选股端（`universe.select_candidates`）的过滤与排序规则（另见复盘报告 §3 R5/R6）。

## 9. 全量覆盖与「四价强弱榜」口径（2026-10-28）

- **全量四价产物**：`python -m src.services.quant.next_day_four_price_all`（工作日 20:30）写
  `data/next_day_four_price_all.json`，并为每只 A 股补一行台账（`engine` 档，目标日=下一交易日）。
  payload 的 `coverage` 是唯一验收口径：`universe` / `requested` / `succeeded` / `fresh` /
  `degraded` / `degraded_codes` / `failed` / `coverage_pct` / `target_dates` / `failed_codes`，
  以及锚点审计 `as_of_dates` / `expected_target_date` / `stale_anchor`。只看到 `count` 不能证明跑完了全量。
  `fresh` 是引擎/面板正常档，`degraded` 是上市 1~19 个交易日的新股统计先验（见 §10），
  `failed` 才是真正算不出来（n=0 或取数彻底失败）——三者不可混写成同一个数字。
- **「跑了」≠「数据是新的」**：`stale_anchor` 统计「目标日早于最新锚点对应目标日」的只数——
  它们的预测逻辑正常执行、四价齐全，但用的是更早交易日的日线（仓库缺最近几天的 bar）。
  这批票**不能**与最新目标日混排，`failed_codes` 只记录真正算不出来的票，两者不可混用。
  `failed_codes[].reason` 带**具体原因**（取到几根日线 / 引擎 30 根门槛 / 数据源异常），
  不再是统一的 `prediction_unavailable`；新股次新股典型报错形如
  「已取到 5 个交易日的日线数据，量化引擎预测至少需要 30 个交易日」。
- **榜单样本**（`src/services/ledger_four_price_rank.py`）= 台账可用票（每票最新一次写入）
  \+ 全量四价文件里 `target_date` **完全一致**的行，按代码去重、**台账优先**（台账带校准值与写入时间）。
  台账某次只写了零头时，榜单仍基于全市场样本排名，响应用 `cohort_source` / `file_cohort_size` 标明来源。
- **聚合统计与名次同源（2026-11-11）**：`rank()` 新增 `stats`——涨/跌/平家数、当前口径的
  中位/均值/p10/p90、低→收中位、可成交概率中位、预测振幅中位、档位构成（engine/kronos/fallback），
  以及 TOP N 涨/跌榜的中位与均值、涨榜相对全市场中位的超额（pp）与倍数。
  分布与名次共用同一批 `rankable` 行和同一个 `sort_key`，切口径时不会出现「名次按 A 排、
  分布按 B 算」的错位；`top_n` 只统计实际回传的前 N 行。前端在样本/口径说明下新增一行紧凑汇总
  （悬停看完整明细），旧后端不返回 `stats` 时整行不渲染。
- **跨口径可比较名次与「综合强度」（2026-11-24）**：三条原始口径（前收→收 / 开→收 / 低→收）
  各自先在全量样本内归一成百分位（`(升序平均名次 − 0.5) / N × 100`，同值取平均名次），
  再等权平均得到 `composite_score`（0~100）与 `composite_rank`；`basis=composite` 时按综合分排序。
  `rank()` 与 CSV 导出的每一行都带 `pct_prev_close` / `pct_open_to_close` / `pct_low_to_close`，
  响应新增 `basis_sizes`（各口径有效样本量）。这样「开→收第 1」与「低→收第 1」不再是两个不相干的
  数字：单口径榜行内也能读到同一把尺子下的综合分与综合名次，跨口径可直接对照。
  前端默认展示「综合 全口径」，单口径榜行内保留综合分徽标；三口径有效样本量可能不同
  （缺预测开盘/最低价的票会少算），比较的是名次位置而不是原始涨幅。
  综合榜行内**并列展示「低→收」原始涨幅**（`low_to_close_pct`，窄屏 `<640px` 隐藏），
  只随行展示、不参与综合排序——综合分是 0~100 的百分位均值，看不出买点路径的原始幅度，
  补这一条便于与 T+0 预LC 直接对照；综合名次仍只由 `composite_score` 决定。
- **行内「最近 3 期」精度摘要（2026-11-24）**：`rank()` 返回的 `gainers` / `losers` 每行新增
  `recent_accuracy`——以榜单 `target_date` 为锚点向前取**全市场最近 3 个目标日**（不会把更新的
  盘中监控小批次算进来），按 `grade_row` 定级后统计 `periods` / `verified` / `pending` /
  `unavailable` / `excluded_quality` / `grades`（精准/标准/偏离/错误）/ `mape_close_pct` /
  `hit_1pct` / `range_coverage_pct`。每票同一目标日仍只认最新一次写入；除权/行情错位行
  不计入精度统计。前端只在行内放「3期 + 非零档位计数」（如 `3期 准1 错1`，零值档位省略，
  不新增行高，窄屏 `<640px` 隐藏），MAPE、≤1%、区间覆盖、完整四档计数与目标日区间收进悬停；
  台账无记录时该行不渲染摘要。
  精度读取失败 fail-open，不影响排名与导出。
- **「只看高精度」过滤（2026-11-24）**：面板新增开关，开启后 `rank(accuracy='high')` 只在
  近 3 期「已核对 ≥ 2 期 + 准确率（精准+标准）/已核对 ≥ 2/3 + 精准率（精准）/已核对 ≥ 1/2」
  的标的里排名（门槛常量 `HIGH_ACCURACY_*`，文案由响应 `accuracy_rule` 下发，前端不另写一套）。
  判定在**全量样本**上完成再截 TOP N，不是只筛榜单前几行——精度高的票与涨幅最高的票几乎不重合，
  只筛前 N 常会只剩 0~1 行。`ranked_size` / `stats` / `composite_rank` 仍按未过滤全量样本，
  响应另给 `accuracy_excluded`（剔除只数）与 `accuracy_filtered_size`（可排名只数）。
  CSV 导出同样支持 `accuracy=high`，并新增 `recent_verified` / `recent_precise_pct` /
  `recent_accurate_pct` 三列便于离线复核。全市场精度摘要按「台账签名 + 目标日」缓存
  （约 1s，rank / 导出共用），代码查询按 400 只分块，避开老版本 SQLite 的 999 个绑定变量上限。
- **默认目标日必须全市场口径（2026-10-31）**：候选日 = 台账目标日 ∪ 全量文件目标日，按日期倒序取第一个
  「台账可用代码 ∪ 文件代码」达到 `universe × 90%` 的日期；全都不达标才退回台账最新日。
  这样盘中 T+0 监控为少量标的（如 28 只）写入的下一目标日，不会再把 5000+ 只的榜单缩成监控池小样本。
  响应新增 `universe_size` / `coverage_pct` / `latest_ledger_target_date` / `target_date_fallback`，
  以及回退时用于量化原因的 `latest_ledger_cohort_size`（最新日当前可用样本数）、
  `latest_ledger_threshold`（全市场门槛，`universe × 90%`，universe 未知时取绝对下限）与
  `latest_ledger_progress_pct`（最新日批次完成进度 = 样本数 ÷ 门槛，封顶 100）。
  前端据此说明「最新日只有 N 只、需 ≥ M 只、当前进度约 P%」，把原因指向「次日全市场批次未跑满或当天行情未入库」，
  不再只给一句笼统的「样本不足」；元信息行同时常驻一条批次完成度进度条（`N/M · 完成度 P%`，
  低于 90% 转琥珀色），回退时展示最新日进度，未回退时展示当前目标日的样本/全市场完成度。
  自检新增「全市场覆盖」项（合并样本 / universe，≥98% 为 ok、≥90% 为 warn、否则 fail）。
  显式传 `target_date` 时仍严格按该日排名，不做回退。
- **覆盖率分母与合并样本/公共池同源（2026-11-01）**：`universe_size` 不再直接取全量文件的
  `coverage.universe`，而是 `max(文件 universe, 台账可用代码 ∪ 文件同目标日代码)`。线上实测
  文件 universe 5373、合并样本 5375 时，旧口径显示「覆盖 5375 只（100.04%）」——覆盖率超过
  全市场，且与公共池 `5279/5375` 的分母不一致。对齐后榜单与导出的 `coverage_pct` 为
  100.00%，与 `resolve_universe` 返回的 `universe_size`、公共池覆盖率分母同源；涨幅/跌幅
  前 5 仍在同一份合并样本上聚合。文件缺失或未声明 `universe` 时仍返回 0（按未知处理），
  自检退回绝对下限。
- **公共池（深度报告）与榜单共用同一条全市场口径（2026-10-31）**：
  `pool_analysis_cache._ledger_universe_codes` 复用 `ledger_four_price_rank.resolve_universe`
  （台账可用代码 ∪ 全量四价文件同目标日代码，剔除 `listing-prior`），不再取台账
  `MAX(target_date)` 的全部代码。否则盘中 T+0 监控只写几十只时，公共池覆盖率的分母会跟着
  缩成几十只（覆盖率虚高「已铺满」），预热候选也只剩监控池。
  - 一次性全市场回填：`python scripts/pool_report_warmup.py --gaps-only --limit 0 --workers N`
    只补「池里完全没有」的标的、不限条数；之后由常规定时任务（每跳小批量、用户分析优先）
    滚动刷新过期报告。
  - 脚本每轮开始 / 结束都会打印 `池内 X/Y（Z%）`，分母即上面这条全市场口径，可直接验收。
  - **风控旁路（2026-11-04）**：池内缺口并非取数失败，而是被前置风控 `REJECT`——
    线上 89 只缺口里 66 只「市值 < 10 亿」、6 只「无成交量（疑似停牌）」、13 只 ST/退市，
    默认链路会在 LLM 之前直接放弃，缺口永远补不上。预热脚本新增 `--risk-bypass`：
    风控 `REJECT` 时不再短路，照常生成报告并在结果上写 `risk_blocked=true` /
    `risk_blocked_reason`（API 响应的 `report.meta` 同步带这两个字段），`risk_warning`
    追加「【风控旁路】…不作为交易依据」。**该开关只由预热脚本打开**，用户从 API 触发的
    分析仍保持「风控命中即终止」的契约；ST/退市仍在候选阶段被跳过（名称含 `ST` / `退`
    的票依旧不生成报告），因此真覆盖上限是 `(universe − ST/退市) / universe ≈ 99.7%`。
  - 吞吐现实：单只深度分析实测 147~418s，5000+ 只在 `--workers 1` 下需要数十小时；
    `--workers` 放大并行是唯一有效的加速手段（LLM 调用量同比例增加）。
    回填完成后报告会按 `POOL_ANALYSIS_MAX_AGE_HOURS`（默认 12h）过期，池表行数不会减少
    （覆盖率不回退，只是逐份报告变「已过期」）；若要全市场报告都保持新鲜，
    需要把该窗口放宽到 72~168h，否则 12h 一轮的刷新总量远超机器吞吐。
    线上部署已按 72h 配置（见 `.env` 的 `POOL_ANALYSIS_MAX_AGE_HOURS`）。
  - **全量分段重分析 + 每日增量（2026-11-11）**：常规定时任务只按优先级滚动刷新，
    需要「按最旧报告顺序把全市场重跑一遍」时走 `--mode full`：
    `python scripts/pool_report_warmup.py --mode full --budget-seconds 1800 --limit 12 --workers 2 --sleep 2 --risk-bypass`。
    队列快照与逐只状态落在 `data/pool_reanalysis_state.db`（可用 `POOL_REANALYSIS_STATE_PATH` 覆盖），
    按池内报告时间从旧到新排序、池内缺口最前；每段跑完再跑下一段，进程重启不会丢队列，
    已完成的代码不会重复入队。每日增量走 `--mode incremental`，只把新进入全市场、且不在
    当前周期队列里的标的插到队首（最新报告优先），与全量段共用队列和单实例锁。
    单只失败先回待处理队列，按 `POOL_REANALYSIS_MAX_ATTEMPTS`（默认 3）重试；周期无待处理项
    自动收口，下一次 `--mode full` 开启新一轮。systemd 模板已归档到
    `archive/aliyun-legacy/docker/systemd/dsa-pool-full-cycle.*`（每 30 分钟续跑一段）与
    `archive/aliyun-legacy/docker/systemd/dsa-pool-incremental.*`（每日 07:30），统一按中等速度
    `workers=2` / 间隔 2s / `CPUQuota=60%` / `Nice=10` 限流。
- **未分析个股的本交易日四价**：`GET /analysis/forecast` 的 `today_prediction` 依次取全量四价文件、
  次日预测台账，且只在 `target_date == 今天` 时采用；取不到就继续按 `anchorUnfinishedToday`
  显示「今日尚未收盘」提示，**不做外推**。
- **持仓叠加层不参与排名**：强弱榜的 `gainers` / `losers` 仍由后端在 `rankable` 全量样本上按
  `basis` 排序，前端只是把 `SimPosition`（经 `useHoldingsOverview` join 行情）叠加成行内持仓标识、
  阈值状态与「只看持仓」展示过滤。因此「只看持仓」不会改变名次、`stats` 分布或 TOP N 聚合口径，
  也不会因为持仓变动让榜单顺序抖动；持仓信息只读四价结果，不反向影响预测。

## 10. 新股统计先验（listing-prior-v1，2026-10-28）

**定位**：这是「日线不足 30 根、本地引擎算不出来」时的**降级展示层**，不是预测模型。
它让全量四价的覆盖审计可以区分「降级」与「失败」，但**严禁**作为任何交易决策输入（见下方隔离清单）。

- **触发条件**：标的只有 1~19 个交易日日线（本地引擎门槛 30 根不满足，且已无 Tier3 兜底可降）。
  引擎返回失败后由 `predict_ohlc` 自动落到本层；也可显式 `tier="listing-prior"`。
- **统计口径**（`scripts/build_new_listing_cohort_stats.py` → `data/new_listing_cohort_stats.json`，
  可用 `NEXT_DAY_NEW_LISTING_STATS_PATH` 指向离线快照）：
  读 `data/warehouse.duckdb` 的 `daily_bars`，只取「首根 bar 晚于仓库最早交易日」的真新股，
  按 `板块(BJ / KC_CY / MAIN) × 上市第 N 个交易日(1..19)` 分组，记录锚点次日相对锚点收盘的
  `close_ret` / 开盘跳空 `gap` / 最高超额 `high_excess` / 最低超额 `low_excess` / 振幅。
  单格样本 < 30 时依次合并到年龄段（1-2 / 3-5 / 6-10 / 11-19）、再退化到板块级；
  生成某只票的先验时**排除自身 code**（留一法）。当前仓库产物：57 格、9861 条样本、543 只新股。
- **四价构造**：`close = 锚点收盘 × (1+close_ret 中位数)`；`open = 锚点 × (1+gap 中位数)`；
  `high = max(open, close) × (1+high_excess 中位数)`；`low = min(open, close) × (1-low_excess 中位数)`；
  随后仍走 `_finalize_display_prices` 的 tick 吸附与 OHLC 物理一致检查，但**跳过幅度收缩**
  （先验本身就是样本中位数，再收缩等于凭空捏造）与**上市初期涨跌停裁剪**
  （`price_limit_for_new_listing`：创业板/科创板前 5 日、北交所/主板首日不设涨跌幅）。
- **标注与置信度**：`source="listing-prior"`、`degraded=true`、`prior_meta{board,age,sample,level}`；
  `confidence = min(35, 5 + n/10)`（0–100 标度，n 为留一法后实际样本量）。置信度封顶 35，
  是为了让它**永远低于** `_build_next_day_forecast` 里「方向升级」的 45 分门槛。
- **隔离清单（硬约束）**：
  - 台账照写，但 `engine_tier="listing-prior"`，并加入 `_ANCHOR_GUARD_SKIP_TIERS`
    （与 engine 一样由批量任务按仓库日线生成，锚点同源）。
  - `ledger_four_price_rank` 在**任何档位**都剔除 `listing-prior`：不参与「四价强弱榜」排名，
    也不计入 `excluded_fallback`，保证 `cohort_size` 与引擎覆盖口径一致。
  - 综合评分兜底只给 `composite_score=null / rating=null`，**不打分、不定级**。
  - **禁止**作为模拟盘自动操盘、一键跟随、打板候选表、涨停梯队排序或任何开仓门禁的输入：
    它的方向信息来自历史中位数，对「这一只明天会怎么走」没有个股层面的判断力。
  - 前端四价卡固定展示「新股统计先验（样本 N）」与「上市不足 30 日，仅供观察，不构成交易依据」。
- **覆盖验收**：全量产物 `coverage.fresh + coverage.degraded + coverage.failed = requested`，
  `coverage.degraded_codes` 逐只列出 `{code, board, age, sample}`。若 `degraded_codes` 出现
  20 根以上的票，说明本地引擎链路有回归，应先查引擎而不是接受先验结果。

## 11. 引擎层级与单一口径（2026-10-30，2026-11-24 更新）

- **系统设置「次日预测口径」`FORECAST_ENGINE_MODE`（2026-11-24 起）**：三选一，单选且严格，
  作用于详情页预测、全量四价、次日台账与夜间全盘留存：
  - `kronos`：Tier 1 Kronos 大模型时序外推（`src/services/kronos/service.py`，需 torch），默认值；
  - `engine`：Tier 2 本地确定性引擎（`deterministic.py` `engine_forecast`，`engine-v3`）；
  - `random`：EWMA 波动率随机游走基线（`fallback_forecast`，`fallback-v1`），仅作基线对照。
- **严格不回退**：选中口径不可用时直接返回失败/缺失，不再静默改用其他口径；
  旧行为中的「面板失败自动降级 engine」「引擎失败自动落 listing-prior」只保留给
  显式传入档位的脚本与测试，生产链路统一走 `tier="auto"`。
- **旧开关兼容**：未配置 `FORECAST_ENGINE_MODE` 时，`KRONOS_NEXT_DAY_FOURPRICE_TIER=engine`
  仍可作为回滚开关；一旦配置新键，新键优先。
- **策略配置**（`engine_policy.py`）：`ALLOWED_ENGINES = ("kronos", "engine")`；
  `FORECAST_FALLBACK_ENGINE` 不再读取。
- **不是引擎档的降级层**：`listing-prior`（§10，新股统计先验）仍保留，
  仅用于全量覆盖审计的 `degraded` 区分，不参与引擎优先级与降级判定。
- **`fast_only`**：选择 `kronos` 时浏览态快速预览不再降级引擎，而是明确提示打开详情页等待完整预测。
- **夜间全市场留存**：`run_market_retention` 单选口径执行；`kronos` 因逐只全市场推理成本过高
  （约 37s/只）会明确跳过并告警，需要全盘留存请选择 `engine` 或 `random`。

## 12. 前置类目影响评估（2026-11-06）

生成下一交易日 OHLC 前必须先完成外盘 / 类目评估，评估结果是定价的必要输入，
而不是事后备注。实现见 `src/services/quant/category_impact_assessment.py`。

### 12.1 执行顺序（强制）

1. **前置评估**：读取最近一次盘前分析（`PreMarketAnalysisService`）的美股 / 亚太 /
   大宗 / 汇率快照，结合 `StockCategoryService.get_category_market_trends()` 的
   类目联动模型，计算各类目的动量、影响权重与方向偏置，落盘
   `data/category_impact_assessment.json`。
2. **闸门**：外盘整体快照缺失（`status=missing`）时，`next_day_four_price_all.build_all()`
   与个股评分快照直接返回阻断结果，**不写四价文件、不写台账**。
   单个类目缺失只降级为中性，不阻断。
3. **生成**：把评估报告透传给 `predict_ohlc(assessment=...)`，按股票所属类目的
   `bias_pct` 对展示四价做受限方向偏置（不含 `model_raw_*` / `raw_*` 对照口径，
   不作用于 `listing-prior` 新股先验）。
4. **校验**：生成后逐只比对「预测涨跌方向」与「类目评估方向」，
   中性死区沿用 `KRONOS_NEXT_DAY_GRADE_FLAT_PCT`。方向相反但幅度超过偏置上限的，
   记为 `overridden`（模型强信号覆盖受限偏置，可解释，不计入失败率）。
   一致性低于 `NEXT_DAY_CATEGORY_ASSESSMENT_CONSISTENCY_MIN`（默认 70%）时，
   **不覆盖正式产物**（候选写入 `*.rejected.json`），并跳过次日预测台账写入。

### 12.2 口径

- 类目动量：沿用 `get_category_market_trends()` 的指数权重模型。
- 影响权重：`0.5 × 类目股票占比(归一) + 0.5 × 动量强度(归一)`。
- 方向偏置：`clip(动量 × NEXT_DAY_CATEGORY_BIAS_SLOPE, ±NEXT_DAY_CATEGORY_BIAS_MAX_PCT) × 影响权重`。
- 证据字段：产物与个股预测都会带 `assessment_id`、`category_code`、`category_impact`、
  `category_consistency`，便于复盘「偏置从哪来、方向为什么没对上」。

### 12.3 回滚

- `NEXT_DAY_CATEGORY_ASSESSMENT_GATE=0`：关闭闸门（仅限离线预览 / 排障）。
- `NEXT_DAY_CATEGORY_BIAS_ENABLED=0`：保留评估与校验，但不改价格。
- 命令行预览可显式使用 `--no-assessment-gate`，生产任务不要带该参数。
