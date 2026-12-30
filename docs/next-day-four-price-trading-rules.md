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

- **系统设置「次日预测口径」`FORECAST_ENGINE_MODE`（2026-11-24 起）**：三选一，默认严格单选，
  作用于详情页预测、全量四价、次日台账与夜间全盘留存：
  - `kronos`：Tier 1 Kronos 大模型时序外推（`src/services/kronos/service.py`，需 torch），默认值；
  - `engine`：Tier 2 本地确定性引擎（`deterministic.py` `engine_forecast`，`engine-v3`）；
  - `random`：EWMA 波动率随机游走基线（`fallback_forecast`，`fallback-v1`），仅作基线，不是隐式降级目标。
- **严格单选默认行为**：未开启动态路由时，选中口径不可用就返回失败/缺失，不静默换用其他口径；
  旧行为中的「面板失败自动降级 engine」「引擎失败自动落 listing-prior」只保留给
  显式传入档位的脚本与测试，生产链路统一走 `tier="auto"`。
- **动态路由例外（`FORECAST_AUTO_ROUTE`，默认关闭）**：仅详情页 `/forecast` opt-in；开启后按行情、
  用户层级与负载选路，`random` 可作为明确标记的基线候选。响应的 `routing.selected_mode` / `engine_tier`
  标识实际口径；全量四价、夜间留存及其他 `FORECAST_ENGINE_MODE` 路径仍保持原单选契约。
- **旧开关兼容**：未配置 `FORECAST_ENGINE_MODE` 时，`KRONOS_NEXT_DAY_FOURPRICE_TIER=engine`
  仍可作为回滚开关；一旦配置新键，新键优先。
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

## 13. 缺口前收口径与质量标记（2026-12-29）

- **基准前收解析顺序**（`src/services/ohlc_gap.py::detect_gaps`）：`pre_close`（交易所除权除息后的参考前收）→ `ref_prev_close` → `prev_close` → 上一根日线 `close`；解析结果写入 `prev_close` 与 `prev_close_source`，上一根日线收盘原值另存 `prev_bar_close`，用于识别除权导致的参考价跳变。
- **质量标记 `quality_flags`**（只打标不丢弃，由消费方决定是否剔除）：
  - `ex_rights`：`is_ex_dividend` / `ex_rights` 为真，或参考前收与上一根收盘相对差 > 0.2%，或 `adj_factor` 前后变化；
  - `limit_open_up` / `limit_open_down`：开盘价等于 `limit_up` / `limit_down`（±0.005 元容差）；
  - `suspended`：`suspended` / `is_suspended` 为真、`tradable=False` 或 `volume <= 0`；
  - `new_listing`：`is_new_listing` 为真或 `listing_days <= 5`；
  - `gap_outlier`：`|gap_pct| > 30%`。
- **默认剔除口径**：`latest_gap()` 默认跳过 `ex_rights` 与 `suspended` 样本（`exclude_unusable=False` 可关闭）；`evaluate_gap_rule()` 同样剔除这两类并在返回 `excluded_flagged` 中计数。其他标记保留在样本内、供分层统计。
- **9:25 开盘确认收紧**（`ohlc_rejudge.py::confirm_open`）：给出 `expected_trade_date` 而行情缺少 `trade_date`/`date` 时判 `trade_date_match` 不通过；未提供期望交易日时保持跳过比对。

## 14. 涨跌停补算与开盘确认接入重判（2026-12-29）

- **统一涨跌停口径补算**：`ohlc_gap.detect_gaps` / `latest_gap` 新增 `code`、`name` 入参；当 bar 未自带 `limit_up` / `limit_down` 时，按 `src/core/price_limit.py::board_limit_rate` 补算（主板 ±10%、主板 ST ±5%、创业板与科创板 ±20%、北交所 ±30%），用于判定 `limit_open_up` / `limit_open_down`。补算不改变 `gap_pct` 的计算口径。
- **上市无涨跌幅窗口**：`price_limit.in_no_limit_window(code, as_of)` 为真时打 `new_listing` 标记，且不补算涨跌停（窗口内无涨跌幅限制）。为避免对老股逐根做日历换算，仅当今日上市交易日数与序列长度相比可能落入窗口时才逐根查询。
- **下游透出**：`predictive_selection.score_candidate` 把 `code` 传入 `latest_gap`，返回的 `gap` 字典新增 `prev_close_source` 与 `quality_flags`；`ohlc_forecast.build_ohlc_forecast` 的缺口门控（`OHLC_GAP_AWARE`）同样传入 `code`。
- **重判入口先做开盘确认**：`next_day_live_monitor.build_live_monitor` 的 9:25 重判分支先调用 `ohlc_rejudge.confirm_open`，校验开盘价为正、行情 `trade_date` 等于固定预测目标日（`prediction.target_date`）、开盘价在当日涨跌停区间内、行情年龄 ≤ 60 秒；任一项不通过时**不输出重判**（`rejudge` 保持 `None`），`dynamic_forecast` 保持原口径，并在 `warnings` 追加 `open_unconfirmed` 提示。
- **已知局限**：`score_candidate` 没有股票名称入参，主板 ST 的 ±5% 需调用方显式传入 `name`（或由 bar 自带 `limit_up` / `limit_down`）；分红送转、配股、并股等公司行为仍未事件化，除权识别继续依赖参考前收与复权因子差异。

## 15. 隔夜外盘快照的新鲜度与交易日一致性（P1-3，2026-12-30）

- **逐指数记录来源与日期**：`src/services/pre_market_service.py::_yf_snapshot` 与 `data_provider/yfinance_fetcher.py::_fetch_yf_ticker_data` 在返回行里新增 `as_of`（最后一根日线的交易日期）与 `source="yfinance"`；`PreMarketAnalysisService._collect_indices` 为每条指数行补 `source`（缺省 `live`，数据层旧快照回退保留 `snapshot`）与 `fetched_at`；`_build_data_status` 的分组增加 `as_of`（组内最旧日期）与 `sources`。
- **评估层保留元数据**：`category_impact_assessment._load_pre_market_snapshot` 新增 `collected_at`（取 `data_status.collected_at`）与 `index_details`（每个指数的 `change_pct` / `as_of` / `source` / `fetched_at` / `region`；宏观代理项按 `us` 交易日判定）；原有 `indices` 字段保留。
- **强制新鲜度校验** `snapshot_freshness(pre_market, now)`：
  - 记录日 `record_date` 必须等于今天（含）之前最近的 A 股交易日，否则 `snapshot_session_mismatch`；缺失 `record_date` 为 `snapshot_record_date_missing`；
  - `collected_at` 或 `generated_at` 缺失判 `snapshot_timestamp_missing`，超过 `NEXT_DAY_CATEGORY_ASSESSMENT_MAX_AGE_HOURS`（默认 24 小时）判 `snapshot_expired`，晚于当前时间 15 分钟以上判 `snapshot_timestamp_future`；
  - 以上阻断项命中时 `status="rejected"`，`build_assessment` 返回 `status="degraded"` 并带 `degraded_reason`（第一个命中原因），`categories={}`；`ensure_assessment` 据此返回 `(None, degraded_reason)`，闸门不再静默采用旧快照。
  - 指数日期状态分为 `current`（与对应市场最近已收盘交易日一致）、`closed_no_update`（落后不超过 4 个自然日，更可能是休市未更新）、`stale`（落后更久）、`unknown`（数据源未给 `as_of`）；`data_status` 中 `unavailable` 的分组记入 `missing_groups`。这些作为非阻断 `warnings`（`index_groups_unavailable` / `index_data_stale` / `index_closed_no_update` / `index_as_of_unknown`），保留在评估载荷的 `freshness` 字段里供排查。
- **向后兼容**：无 `as_of` 的旧版快照或非 yfinance 数据源不会被阻断，但会带 `index_as_of_unknown` / 空 `index_states`；仅在快照日期错配、时间戳缺失或过期时阻断。

## 16. 隔夜信息分层与显式特征（P1-2，2026-12-30）

- **三层归位**：盘前层（08:00–09:25 外盘指数与宏观代理）由新增 `src/services/overnight_context.py::build_overnight_context` 整理；9:15–09:25 竞价层仍由 `call_auction_service` + `rejudge_v1(auction=...)` 提供；9:25 后开盘价为已实现事实（`rejudge_v1` 的 `open_price`）。本模块只负责盘前层，不搬运竞价与开盘价。
- **只读缓存校验**：`category_impact_assessment.load_fresh_assessment(now=None)` 只读已持久化评估，不触发重建、不落盘；报告缺失、状态非 `ready`、新鲜度校验为 `rejected` 或生成时间超过 `NEXT_DAY_CATEGORY_ASSESSMENT_MAX_AGE_HOURS` 时返回 `(None, reason)`（`assessment_missing` / `snapshot_*` / `assessment_expired`）。
- **显式特征**：`index_returns`（逐指数 `change_pct`）、`macro_returns`（VIX / 美债 / 美元 / 原油 / 黄金，按 `MACRO_SYMBOLS` 识别，不混入区域均值）、`region_pct`（`us` / `hk` / `jp` / `kr` / `eu` 分组均值）、`category_code`、`category_bias_pct`（有效偏置，受 `bias_enabled()` 与 `bias_max_pct()` 约束）、`category_bias_raw_pct`、`warnings`（评估新鲜度告警）与扁平 `features`（含 `overnight_score`、`score_basis`、`us_index_pct` 等）。
- **统一打分**：`overnight_score ∈ [-1, 1]`。有类目映射时 `score = clamp(bias_pct / bias_max_pct(), -1, 1)`，`score_basis="category_bias"`；无类目映射时退回区域外盘加权均值（权重对齐 `pre_market_service.INDEX_GROUPS.weight`：us 0.40 / kr 0.20 / hk 0.15 / jp 0.15 / eu 0.10，仅对存在区域重新归一），按 `_REGION_FALLBACK_SCALE_PCT = 2.0` 归一，`score_basis="region_index_mean"`。两者均为冷启动先验，待台账校准。
- **接入 9:25 重判**：`intraday_realtime_adapter.build_rejudge_inputs` 在 `market` 上合并 `apply_overnight_market(...)` 生成的 `overnight_score` 与 `overnight` 明细，并在 `data_quality.overnight_available` 与返回的 `overnight` 字段留痕；`ohlc_rejudge._market_summary` 只在实时大盘（`index_change_pct`）与实时板块（`change_pct`）都缺失时用隔夜分（权重减半，`basis="overnight"`），任一实时存在时只作背景证据（`overnight_used=False`）。
- **证据与质量标记**：重判 `evidence` 新增 `overnight`（「隔夜外盘」）：区域均值后备、带新鲜度告警或作为实时市场后备参与时标「代理」，其余标「真实」，无特征标「缺失」；`market` 证据在隔夜后备参与时 `level` 降为「代理」并给出依据文本；`data_quality.overnight ∈ {real, proxy, missing}`；输出新增顶层 `overnight: {available, score, used, market_basis, level, detail}`。前端 `NextDayLiveMonitor` 证据列表上限由 8 条提到 9 条。


## 17. 缺口与隔夜评估台账及 A/B 对照（P2-1，2026-12-30）

- **台账缺口 KPI**（`src/services/kronos/next_day_ledger.py::stats` 新增顶层 `gap`）：
  - 口径：`pred_gap = (基准开盘 / anchor_close − 1) × 100`、`actual_gap = (actual_open / anchor_close − 1) × 100`；`gap_err_pct = |actual_open − pred_open| / pred_open × 100`（与 `ohlc_rejudge.prior_gate` 同名同义）；`gap_err_pp = |pred_gap − actual_gap|`；`open_mape_pct = |pred_open − actual_open| / actual_open × 100`。
  - 分档：按实际缺口绝对值 `flat` (<0.5%) / `small` (0.5–2%) / `medium` (2–5%) / `large` (≥5%)，每档给出 `n`、开盘 MAPE、零缺口基线 MAPE、`beat_zero_gap_baseline_pct`、方向命中（实际|缺口| ≥0.2% 且预测|缺口| ≥0.05% 才计）。
  - 样本门槛：`sufficient = 样本覆盖的目标日数 ≥ 20`（`min_target_days` 可调）；不足时 `verdict` 明确标注「仅作参考」。
  - A/B 对照 `variants`：同一批样本上并列 `final`（台账最终口径，面板 `base_open` 优先）、`zero_gap_baseline`（零缺口基线 = 用 `anchor_close` 当开盘）、`raw_model`（`model_raw_open`，含 `calibration_beat_raw_pct`）。
  - 质量标记 `quality_flags`：`ex_rights` 取台账已剔除的除权/行情错位行数，`limit_open_up` / `limit_open_down` 用 `src.core.price_limit.board_limit_rate`（主板 ±10%、主板 ST ±5%、创业板/科创板 ±20%、北交所 ±30%）对实际开盘价判定（±0.0051 元容差），`gap_outlier` 为 |实际缺口| > 30%。`prev_close_source` 记录 `anchor_source` 分布（fresh / stale / unknown）；台账未保存交易所 `pre_close`，这是前收来源的替代口径。
  - 已知局限：台账没有上市日与竞价字段，新股无涨跌幅窗口内的开盘不会被标成涨跌停（会以 `gap_outlier` 体现），`auction_level` 不在本台账内。
- **缺口样本质量汇总**（`src/services/ohlc_gap.py::gap_quality_summary`，并挂在 `evaluate_gap_rule` 返回的 `sample_quality`）：
  - 假缺口率 `false_gap_rate_pct` = 带 `ex_rights` / `suspended` 标记的记录占比；`usable` / `unusable`、`flag_counts`、`prev_close_source` 分布同步给出。
  - 回补率：可用样本上的 `fill_prev_close_rate_pct` / `fill_prev_range_rate_pct`，并按 `up` / `down` 方向给出数量、回补率与 `close_return_mean_pct`。
  - 竞价相关：`detect_gaps` 透传 bar 的 `auction_volume_ratio`（兼容 `auction_ratio`）与 `auction_level`；`auction_level` 输出等级分布，`auction_ratio_relation` 按竞价量比中位数分高 / 低两组比较回补率与收盘收益，无量比字段时为 `None`。
- **实测（本地台账，2026-12-30，`stats(days=30)`）**：样本 113,277 行、21 个目标日；最终开盘 MAPE 1.340%，零缺口基线 0.802%，`beat_zero_gap_baseline_pct` 27.43%，方向命中 51.05%（79,219 个有效方向样本），`gap_err_pct` 均值 1.332%；`raw_model` 开盘 MAPE 1.604%，校准后优于原始模型占 60.20%，但最终口径仍弱于零缺口基线。分档开盘 MAPE：平开 0.900% vs 基线 0.196%、小缺口 1.417% vs 1.010%、中缺口 3.085% vs 2.872%、大缺口 7.916% vs 7.822%。标记：`limit_open_up` 127、`limit_open_down` 120、`gap_outlier` 0、`ex_rights` 13。

## 18. 实时开盘缺口异常检查（P2-2，2026-12-30）

- **纯函数**（`src/services/ohlc_gap.py::assess_live_gap(open_price, prev_close, *, code, name, trade_date, limit_up, limit_down, anchor_prev_close, max_abs_gap_pct=30, large_gap_pct=5)`）：只针对「当日开盘价 + 实时前收」这一根样本，判断该缺口能否按常规缺口解读；不取数、不落库、不阻断下游。
  - 输出：`available`、`open`、`prev_close`、`anchor_prev_close`、`anchor_diff_pct`、`gap_pct`（4 位小数）、`direction`（`up` / `down` / `flat`）、`flags`、`severity`（`none` / `info` / `warn`）、`limit_up` / `limit_down`、`new_listing_window`、`note`。
  - 标记口径：`ex_rights` = 实时前收与 `anchor_prev_close`（固定预测的基准前收）相差超过 0.2%，疑似除权除息或参考价调整（`anchor_diff_pct = |实时前收 / 预测锚点 − 1| × 100`）；`limit_open_up` / `limit_open_down` = 开盘价距涨跌停价 ≤ 0.0051 元（优先用传入的涨跌停价，否则同 `detect_gaps` 按 `code` / `name` 用板块规则补算，上市无涨跌幅窗口内不补算，涨跌停价基于实时前收）；`gap_outlier` = |缺口| > 30%；`large_gap` = |缺口| ≥ 5%；`new_listing` = 上市初期无涨跌幅窗口；`prev_close_missing` / `open_missing` = 关键价格缺失。
  - 严重度：存在 `ex_rights` / 涨跌停开盘 / `gap_outlier` 为 `warn`；仅缺前收或仅 `large_gap` 为 `info`；其余为 `none`。
- **接入实时监控**（`src/services/next_day_live_monitor.py::build_live_monitor`）：有实时开盘价时计算 `gap_check` 并挂到返回顶层（无开盘价时为 `None`）；按标记追加提示，不改变 `rejudge` / `dynamic_forecast` 的任何数值：
  - `gap_ex_rights`（`warn`）：提示实时前收与预测基准前收及其差异，说明固定预测价位与实时价不在同一尺度、缺口与重判按实时前收计算；
  - `gap_limit_open`（`warn`）：提示开盘价、涨停价或跌停价与缺口幅度，说明价格与回补判断受涨跌停限制；
  - `gap_outlier`（`warn`）：提示开盘缺口超过异常阈值，疑似行情错误或特殊情形；
  - `gap_unverified`（`info`）：实时行情缺少前收价，无法校验缺口幅度。
- **已知边界**：`anchor_prev_close` 来自固定预测的 `prev_close`；预测缺该字段时不做除权判定（不臆测）。实时前收本身若来自非交易所参考价口径，`ex_rights` 可能误报，提示文案只陈述「疑似」并给出两侧数值供核对。`gap_check` 不参与先验门控 `prior_gate`，也尚未写入评估台账。


## 19. 公司行为日历（除权事件化，2026-12-30）

- **模块**（`src/services/corporate_action_calendar.py`）：把「某只股票在某交易日除权除息」落成显式事件，补足仅靠价格反推 `ex_rights` 的两个盲区（小额分红造成的前收变化低于 0.2% 容差；数据源直接把前收改写成复权价时价格上看不出除权）。
  - 存储：默认 `data/corporate_actions_calendar.json`，可用环境变量 `CORPORATE_ACTION_CALENDAR_PATH` 覆盖；结构 `{"version": 1, "updated_at": ..., "events": [{code, ex_date, action_type, cash_dividend_per_share, split_ratio, source, note}]}`。文件缺失、损坏或字段非法均按空日历处理；解析结果按文件 mtime / 大小在进程内缓存，外部改动下次读取自动重载。
  - 查询：`lookup_ex_rights(code, trade_date)` 做**精确日期匹配**并返回主事件（同日多种行为按 `split_adjustment` > `rights_issue` > `cash_dividend` > `ex_rights` 取主事件，`events` 字段附带同日全部命中）；`is_ex_rights_day`、`list_events(code, start, end)` 提供布尔判定与区间筛选；代码经 `stock_code_utils.normalize_code` 归一（`sh600519` / `600519.SH` → `600519`）。
  - 写入：`upsert_events(events, path, updated_at, source)` 以 `(code, ex_date, action_type)` 为唯一键合并，新事件非空字段覆盖旧值、空值不抹掉旧值，临时文件 + `os.replace` 原子落盘，返回 `added` / `updated` / `skipped` / `total` / `path`。`events_from_dividend_events(code, events)` 把分红明细转成事件：只收带明确 `ex_dividend_date` 的行（缺除权日的行不臆造、直接跳过），未来除权日一并保留。
- **接入缺口识别**（`src/services/ohlc_gap.py`）：
  - `detect_gaps` 传入 `code` 时逐根查日历，命中即打 `ex_rights`（即使 `pre_close` 与上一根收盘一致、无复权因子变化），记录新增 `corporate_action` 字段（未命中为 `None`）；`latest_gap` 与 `evaluate_gap_rule` 因此自动剔除事件化除权样本，`gap_quality_summary` 的假缺口率同步计入。
  - `assess_live_gap` 新增 `corporate_action` 入参（不传时按 `code` + `trade_date` 自动查询）；日历命中或 `anchor_diff_pct` 超 0.2% 任一成立即打 `ex_rights`，`anchor_diff_pct` 只在锚点失配时给出；日历单独命中时 `note` 为「公司行为日历记录今日除权除息，缺口为除权参考价造成」。
- **接入实时监控**（`src/services/next_day_live_monitor.py`）：`gap_ex_rights` 提示文本按来源拼接——日历命中写「公司行为日历记录今日除权事件（action_type）」，锚点失配写两侧前收与差异，两者同时命中同时列出；`gap_check.corporate_action` 透传事件明细。
- **已知边界**：日历本身不自动拉取数据，需由 `upsert_events` 或 `events_from_dividend_events` 写入；现有 `data_provider/fundamental_adapter.py::_build_dividend_payload` 只保留 `event_date <= 今天` 的历史事件，不能直接提供未来除权日；事件仅按 `ex_date` 精确匹配，不处理除权日休市顺延。


## 20. 重判结果与竞价等级进入预测台账（2026-12-30）

- **增量列**（`src/services/kronos/next_day_ledger.py`）：`next_day_forecasts` 通过 `_MIGRATION_COLUMNS` 为老库补齐 12 列，新库由 `_SCHEMA` 直接声明：`auction_level`（`real` / `proxy` / `missing`）、`auction_source`、`rejudge_method`、`rejudge_checkpoint`（`9:25` / `closed`）、`rejudge_open` / `rejudge_high` / `rejudge_low` / `rejudge_close`、`rejudge_confidence`、`rejudge_gap_pct`、`rejudge_overnight`、`rejudge_at`。
- **留痕函数** `record_rejudge(stock_code, target_date, rejudge, auction=None, now=None)`：只更新 `(stock_code, target_date)` 已存在的固定预测行，绝不新建预测行，也不改动 `pred_*` / `actual_*` / `dev_*`；同值重复调用不写库（幂等，避免轮询高频写）；`closed` 检查点不被盘中 `9:25` 结果覆盖，较早的 `rejudge_at` 不覆盖较晚留痕；`KRONOS_NEXT_DAY_LEDGER_DISABLE_WRITE=1` 时跳过。`auction_level` 优先取 `rejudge.data_quality.auction`，缺失时按 `auction.data_source` 与 `is_fallback` 回推（仅 `auction_data` 且非 fallback 为 `real`）。
- **接口接入**（`api/v1/endpoints/jiayi_score.py::get_live_monitor`）：`build_live_monitor` 产出 `rejudge` 时即调用 `record_rejudge`，传入当前展示的固定预测 `target_date`、重判结果与 `rejudge_inputs.auction`；留痕失败静默降级，不影响行情返回。
- **统计分层**（`next_day_ledger._gap_stats`）：顶层新增 `auction_level`（等级样本数）、`by_auction_level`（各等级固定预测开盘误差、零缺口基线胜率与方向命中）、`rejudge`（留痕覆盖率 `n` / `coverage_pct`、检查点分布、重判开盘/收盘 MAPE 与同批次固定预测对照 `rejudge_beat_fixed_pct`、按竞价等级分层对照）。历史行无留痕时记为 `unknown`、`rejudge.n = 0`，不臆造数据。
- **已知边界**：留痕自本轮上线起累积，历史 113,277 行不含 `auction_level` 与重判四价，因此按竞价等级与重判对照的统计需等待新样本积累；`kronos_ledger` 的实时接口未传 `rejudge_inputs`，不产生重判留痕。


## 21. 实时快照归属日、时段状态机与日线断档守卫（2026-12-30 事故复盘）

- **事故与归因**：2026-12-30 00:00–02:47 的 4 条 `0930` 盘中台账把 12-29 实际 OHLC 当成 12-30 终值（`method=closed`）。首次出现在「数据回读」阶段，属于**原始数据**失真：`_build_quote` 无条件把 `trade_date=_get_trade_date()`、`updated_at=datetime.now()`，上游隔夜旧快照（12-29 `last/OHLC`、12-28 `pre_close`）被盖成 12-30 的 `postmarket` 实时行情；OHLC 自洽检查（`high<low`、`last` 越界）无法识别「整行错日」，因为旧价完美落在旧 high/low 内。同期日线仓库 12-29 增量刷新因 DuckDB 文件被占用中断（2198/5411 行），造成 `12-28 → 12-30` 断档并被决策辅助沿用。
- **阶段 1 · 归属日与时段状态机**（`src/services/kline_service.py`、`src/schemas/realtime_quote.py`）：
  - `RealtimeQuote` 新增 `provider_timestamp` 与 `quote_date_source`；`trade_date` 语义明确为**快照实际所属交易日**而非当前时钟日期。
  - `_snapshot_date_and_stamp(unified_quote, market_phase)` 优先级：① 上游 `provider_timestamp` 可解析 → 换算上海时区，日期与时间均取上游；② 盘中阶段（`intraday` / `lunch_break` / `closing_auction`）→ 快照时刻当日（`intraday_clock`）；③ 盘前 / 盘后 / 非交易日 → 按**快照时刻**调用 `src.core.trading_calendar.get_effective_trading_date("cn")` 取最近已收盘交易日（`effective_trading_date`），异常回退自然日（`clock`）。`updated_at` 同步改用上游真实时间或 `fetched_at`，不再写 `now`。
  - `_get_market_phase` 将 00:00–09:00 的缓存 `postmarket` 纠偏为 `premarket`，fallback 在 00:00–09:00 直接返回 `premarket`；盘前不可能产生当日收盘价。
- **阶段 2 · OHLC 校验守卫**：
  - `validate_snapshot_alignment(live, prediction, *, now, stale_after_seconds=120, anchor_tolerance_pct=0.5)` 输出 `aligned`、`date_mismatch`、`anchor_mismatch`（实时前收与固定预测基准前收相对差 >0.5%）、`premarket_closed_claim`、`stale`、`flags`、`reasons`。`aligned` 用于「当日已收盘 / 9:25 重判 / 台账留痕 / 区间可比」门禁；`stale` 只作告警与置信度折扣，不否决盘后正常收盘快照。
  - `build_live_monitor` 传 `day_aligned` 给 `_dynamic_four_price` 与 `day_closed_for_rejudge`，`compare.comparable` 同步要求 `day_aligned`，`dynamic` 增加 `session` / `quote_aligned` / `alignment_flags` / `quote_date_source`；错日仍复用 `different_session`（升级为 `warn`），前收失配或盘前宣称收盘追加 `quote_anchor_mismatch` / `quote_not_closed`。
  - `intraday_realtime_pipeline._ingest` 增加 `expected_trade_date` 错日拦截（直接 `degraded` 并抑制信号），并按真实 `updated_at` 与 `quote_age_ms` 的较大值复核 `quote_stale`。
- **阶段 3 · 台账与回填**：
  - `record_snapshot` 拒绝盘前 / 未对齐 / 错日快照（盘后预测已滚动至下一交易日且仅 `date_mismatch` 时，调用方可显式 `allow_closed_after_rollover` 保留 1430 收盘留痕）；检查点按行情 `updated_at` 而非 `datetime.now()` 分槽；`session` 支持顶层回退，修复此前读错层级导致全空。
  - `verify_day` 改为双源幂等回填：从 `next_day_forecasts` 取 `actual_close IS NOT NULL OR actual_open IS NOT NULL` 的已核验行，再用只读 `daily_bars` 兜底补齐未核验标的；用 `COALESCE` 更新，不覆盖已有非空值，返回新增回填行数。
- **阶段 4 · 日线断档守卫**：`trading_decision_assist.assess_daily_bar_gaps(bars, expected_latest_date)` 检测末根滞后（`missing_latest`）与最近 5 个相邻 K 线间的跳日（`internal_gaps`，交易日按 `src.core.trading_calendar.is_market_open("cn")` 判定）；`/api/v1/jiayi-score/decision-assist` 传入 `get_effective_trading_date("cn")`，任一缺口即 `available=False` / `actionable=False` / `feasibility=insufficient`，并在 `data_gaps` 列出缺失交易日。不传 `expected_latest_date` 时行为完全不变（回测兼容）。
- **已知边界**：本轮修复阻断后续错日样本进入台账与决策辅助，但**不会自动修复已落库的历史污染行**（12-30 的 4 条 0930 行仍有错误四价，需人工核对后清理）；日线仓库 12-29 的 2198/5411 行缺口需独占 DuckDB 后执行 `python scripts/build_daily_warehouse.py --incremental` 补齐；停牌造成的相邻 K 线跳日也会被记为 `internal_gaps` 并保守降级。


## 22. 全系统二次核查问题闭环（C-01～C-11，2026-12-30）

- **C-01 池分支错日复现（高）**：`kline_service._pooled_quote` 不再透传池 payload 里可能残留的昨夜 `market_phase`/`trade_date`，改为复用 `_get_market_phase` + `_snapshot_date_and_stamp` 按当前时钟与交易日历推导归属日、时段、时间戳与 `quote_date_source`；`stock_pool.pooled_quote_usable` 禁止跨自然日的收盘行沿用 12h 放宽窗口；`validate_snapshot_alignment` 增加 `quote_date_unknown`（归属日缺失即 `aligned=False`）与「盘前 00:00–09:00 宣称 postmarket」守卫，告警码分别为 `quote_date_unknown` / `quote_not_closed`（仅实时行情可用时发）。
- **C-03 接入失败未接风控门禁（中高）**：`_ingest` 失败时阶段标 `failed`、`adjustment` 退回中性、`_risk_filter` 接收 `ingest_ok` 并真正阻断信号（返回 `ingest_ok`、`suppressed_by=["quote_ingest"]`）。修正 `expected_trade_date` 语义：`run_realtime_pipeline` 显式接收当前交易日，不再拿 `prediction["target_date"]`（通常为下一交易日）误判错日；适配层传 `_get_trade_date()`。
- **C-04 / C-05 半成品与占位行情（中）**：`complete_forecast` 补齐 `open` 缺项，要求四价齐全且 `high>=low`、`open/close∈[low,high]` 才早退，否则返回 `ohlc_invalid` 拒绝入库；`_unavailable_quote` 改为 `trade_date=None`、`updated_at=""`、`quote_date_source="unavailable"`，杜绝伪造今日新鲜行情。
- **C-02 日线仓库断档与刷新自检（中高）**：`scripts/build_daily_warehouse.py` 新增 `warehouse_completion_check`（覆盖 `expected_trade_date`、最新完整交易日、覆盖率百分比与覆盖线，不达标记 `logger.error`）、`run_incremental_refresh` 包裹异常状态落盘 `data/warehouse_refresh_status.json`（running/ok/incomplete/failed + error），CLI 退出码保持断点续传语义；`_is_duck_lock_conflict` 覆盖 Windows 中文文案「另一个程序正在使用此文件」，使有界重试真正生效（此前因此立即崩溃）。
- **C-06 台账历史数据质量（中）**：`intraday_four_price_ledger.verified_rows` 默认过滤动态四价不自洽样本（历史 6 条 `dyn_open` 越界 + 2 条半产品），原始行保留供审计；`quality_summary` 与 `accuracy().quality_filtered_rows` 提供可观测计数；`iterative_calibration` 同步受益。历史 2701 行 `session` 为空属既有字段缺失，不伪造回填，新行已修复顶层回退。
- **C-07～C-11 接口/口径/安全/前端**：`error_handler` 计费正则改词边界（排除 `imbalance`/`rebalance`）；`ohlc_gap.DEFAULT_ANCHOR_TOLERANCE_PCT=0.5` 成为前收容差单一来源、`build_live_monitor` 显式透传 `stale_after_seconds` 给 `confirm_open`；`StockRepository` 拼接前白名单校验代码/日期/limit、`DataWarehouseSyncEngine` ATTACH 路径限定 `data/` 内并转义单引号；`api/app.py` 对 `CORS_ALLOW_ALL=true` + 非回环监听增加启动告警；前端 `JiayiLiveDynamic` 补 `session/quoteAligned/alignmentFlags/quoteDateSource`、`DecisionAssist` 补 `dataGaps`，实时监视卡片显示「行情未对齐」徽标。
- **验证**：25 个相关测试文件 332 例全部通过，`py_compile` 通过，前端 `tsc --noEmit` 0 错。

### 22.1 补数过程中新发现的深层根因与修复（C-02 续）

- **新发现 1 · 增量刷新只判「末根新鲜」**：首轮 12-30 补齐 5413 根后，`_compute_todo` 因 `max_date >= target_date` 把 12-29 缺 3215 根的标的判为「已达标跳过」。已新增 `_recent_internal_gap_codes(con, lookback=3)`，按交易日历（而非覆盖率阈值，否则 40% 覆盖的 12-29 会被误排除）找出近 3 个交易日有内部缺日的标的，一并纳入重拉；`_compute_todo` 增加 `internal_gap_codes` 可选参数兼容旧调用。
- **新发现 2 · 补仓库缺口被 WarehouseFetcher「自证循环」挡住**：`DataFetcherManager` 首选 `WarehouseFetcher`（直接从 `daily_bars` 读），因此补跑 3215 只时读回的仍是仓库里缺 12-29 的 22 行，累计写 70543 根后 12-29 覆盖仍停在 2198。已给 `DataFetcherManager.get_daily_data` 增加 `exclude_sources`，`_fetch_daily_frame` / `_fetch_loop` / `_fetch_with_retries` 逐层透传；仅对「内部缺口」批次传 `{"WarehouseFetcher"}`，强制走联网源（腾讯/Akshare），常规批次仍保留仓库毫秒级快速路径。单只实测：688112 排除前 22 行无 12-29，排除后 23 行含 12-29（0.30s）。
- **验证**：`tests/test_build_daily_warehouse_refresh.py` 增补内部缺口纳入 todo 与 `exclude_sources` 透传用例；`warehouse_status`、刷新状态文件与 `_is_duck_lock_conflict` 在两轮补数中均生效（Windows 中文锁冲突重试第 1/2 次后成功抢锁）。
