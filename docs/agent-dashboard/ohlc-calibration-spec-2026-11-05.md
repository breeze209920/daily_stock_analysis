# 次日四价预测（OHLC）口径规范 v2026-11-05

- 版本：`2026-11-05`
- 状态：**已于 2026-11-05 19:06 上线**（用户确认后执行代码上传 + `.env` 调整 + 重启 API + 全量重生成），新口径实盘样本待回填确认
- 依据：[ohlc-prediction-accuracy-evaluation-2026-11-05.md](./ohlc-prediction-accuracy-evaluation-2026-11-05.md)（对比分析报告）
- 验证：[ohlc-calibration-validation-2026-11-05.md](./ohlc-calibration-validation-2026-11-05.md)（离线重放与二次验证）
- 适用范围：`next_day_forecasts` 台账中 `engine` / `kronos` / `fallback` 三档的 `pred_open/pred_high/pred_low/pred_close`，以及 Web/桌面对应展示

---

## 1. 目标与边界

**目标**：在"静态参数"能力范围内，把四价预测的系统性误差压到可接受区间，并把验收口径从"看起来准"改为"可复算、可分层、不可刷分"。

**本轮做什么**：

1. 调整 5 个已存在的口径参数（收盘混合权重、开盘锚定、带宽缩放、高低地板）；
2. 新增 1 个配置项（`KRONOS_NEXT_DAY_CLOSE_BLEND_K`），把此前硬编码的 0.5 显式化；
3. 冻结验收指标体系与验证协议（§5、§6）。

**本轮不做什么**：

- 不改 `kline_predictor.py` 的引擎信号结构（`_ACTION_DRIFT_PCT` / 单边市场闸门 / 均值回复）。该层属于模型逻辑，改动面大、缺少可比的样本外证据，列入 §9 后续项。
- 不改台账 `INSERT OR IGNORE` 首写优先契约。它与口径是两条独立问题，见 §9.2。
- 不引入"点估计口径 / 区间口径"双字段。方向正确但需要 schema 变更与前端联动，列入 §9.1。

**边界声明**：本规范只对"已产生的模型输出"做后处理，不承诺提升方向判断能力。全量复核已确认当前模型的方向平衡准确率 48.6%（低于 50% 随机基线），静态参数无法修复该缺陷，验收也不以方向准确率为阻断项。

---

## 2. 口径链路与执行顺序

出库前四价必须依次过以下 8 步，顺序不可交换（越靠后的步骤会覆盖越靠前的值）。
面板档（Kronos/融合档）与引擎档（`engine`）走**同一实现**，禁止各写一份：

1. 面板档入口：[`_finalize_display_prices`](../../src/services/quant/jiayi_composite_score.py#L733-L886)
2. 引擎档入口：[`_apply_close_mode`](../../src/services/kronos/next_day_ledger.py#L738) + [`_apply_band_calibration`](../../src/services/kronos/next_day_ledger.py#L784)（在 `run_market_retention` 写入前调用）

### 2.1 执行顺序

| # | 步骤 | 公式 / 语义 | 本轮取值 |
| --- | --- | --- | --- |
| 1 | tick 网格吸附 | 按标的最小价位四舍五入 | 不变 |
| 2 | 高低向锚点收缩 | `p = anchor + k × (p − anchor)`；`k=1` 为不收缩 | `HIGH_SHRINK=1` / `LOW_SHRINK=1` |
| 3 | 收盘偏置校正 | `close += bias_pct × anchor` | `CLOSE_BIAS_PCT=0`（保留开关，关闭） |
| 4 | 带宽分桶加宽 | 用**加宽前**的 `(high−low)/anchor` 定桶，取 `(k_high,k_low)`，再施加 `k' = 1 + scale×(k−1)` | `BAND_MODE=v3`、`BAND_SCALE=0`（等价不加宽） |
| 5 | 高低振幅地板 | `high ≥ ceil(anchor×(1+f_h)/tick)×tick`；`low ≤ floor(anchor×(1−f_l)/tick)×tick` | `HIGH_FLOOR=2.5`、`LOW_FLOOR=2.5` |
| 6 | 收盘口径 | `model`：不变；`anchor`：`p=anchor`；`blend`：`p = anchor + K×(p−anchor)` | `CLOSE_MODE=blend`、`BLEND_K=0.20` |
| 7 | 涨跌停裁剪 | 按板块限幅钳制四价 | 不变（新股按 `skip_price_limit` 跳过） |
| 8 | OHLC 包络 | `high ≥ max(open,close)`、`low ≤ min(open,close)` | 不变 |

**为什么收盘口径放在地板之后**：地板只约束最终 `high/low` 相对锚点的最小张开，收盘混合若在之前执行会改变 `close`，再由第 8 步反向撑开 `high/low`，使地板被"顺手满足"而掩盖真实带宽——实测这种顺序会让包住率虚高 6~8pp。

### 2.2 口径反解（离线复核用）

台账不记录 `CLOSE_MODE`，历史行只能反解。回放脚本必须按目标日分期：

- `CLOSE_MODE=model` 期（目标日 ≤ 2026-11-02）：`m = pred_close`
- `CLOSE_MODE=blend` 期（目标日 ≥ 2026-11-03）：`m = anchor + (pred_close − anchor)/K_原`
- 带宽反解：`pre = anchor + (pred − anchor)/k_eff`，其中 `k_eff = 1 + scale×(k_bucket−1)`

**禁止用反解值替代原始 `model_raw_*`**：只有约 15%~19% 的行带 `model_raw_*`，其余行的反解在多解区间（`legacy` 表 4.5%~6%）不唯一。任何"用反解值重算误差"的脚本必须在文档里标注该局限。

---

## 3. 参数基线（线上现状 → 本轮建议）

| 参数（env） | 线上现状（2026-11-05） | 本轮建议 | 变更性质 |
| --- | --- | --- | --- |
| `KRONOS_NEXT_DAY_CLOSE_MODE` | `blend` | **`blend`** | 不变 |
| `KRONOS_NEXT_DAY_CLOSE_BLEND_K` | 无该变量（代码硬编码 0.5） | **`0.20`** | 新增 + 调值 |
| `KRONOS_NEXT_DAY_OPEN_ANCHOR` | `1` | **`0.80`** | 调值 |
| `KRONOS_NEXT_DAY_BAND_MODE` | `v3` | **`v3`** | 不变（保留回滚路径） |
| `KRONOS_NEXT_DAY_BAND_SCALE` | `0.6` | **`0.0`** | 调值 |
| `KRONOS_NEXT_DAY_HIGH_FLOOR_PCT` | `2.0` | **`2.5`** | 调值 |
| `KRONOS_NEXT_DAY_LOW_FLOOR_PCT` | `1.5` | **`2.5`** | 调值 |
| `KRONOS_NEXT_DAY_SHRINK` | `1` | **`1`** | 不变（clamp 模式下 `k` 只用于反解，勿改） |
| `KRONOS_NEXT_DAY_HILO_SHRINK` | `1` | **`1`** | 不变 |
| `KRONOS_NEXT_DAY_CLOSE_BIAS_PCT` | 未设置（0） | **`0`** | 不变（保留实验入口） |
| `JIAYI_BAND_CALIBRATION_SCOPE` | `engine` | **`engine`** | 不变 |
| `KRONOS_NEXT_DAY_GRADE_FLAT_PCT` | `0.05` | **`0.05`** | 不变（只影响展示定级，见 §5.2） |

> `BAND_SCALE=0` 时 `BAND_MODE` 的分桶表乘子退化为 1（`1 + 0×(k−1) = 1`），加宽环节成为恒等变换。保留 `v3` 是为了回滚时只需改 `BAND_SCALE` 一个值，不必记忆表版本。

### 3.1 取值依据（全量实测，n=75,245）

**收盘权重 K**（目标日 10-19~11-05，engine 档）：

| K | E1 收盘 MAPE | E2 收盘 MAPE |
| --- | --- | --- |
| 0 | 2.73% | 2.76% |
| 0.1 | 2.72% | 2.81% |
| **0.2** | **2.72%** | 2.87% |
| 0.3 | 2.72% | 2.94% |
| 0.5（现状） | 2.75% | 3.09% |
| 1.0 | 2.94% | 3.56% |

取 `0.20` 而非 `0`：两者 MAPE 差 0.01pp，但 `K=0` 会让 `pred_close` 恒等于昨收，前端"预测方向"完全失去意义（且定级统计被"全平盘"刷高，见 §5.2）。`0.20` 保留符号、偏置接近 0，是误差与可解释性的折中。

**带宽与地板**（同一批样本，E1+E2，n=75,245）：

| 配置 | 高包住 | 低包住 | 高低全包 | 带宽比 | 高 MAPE | 低 MAPE |
| --- | --- | --- | --- | --- | --- | --- |
| 现状（v3 + scale 0.6 + 2.0/1.5） | 36.6% | 77.6% | 22.3% | 1.20x | 2.10% | 3.01% |
| **scale 0 + 2.5/2.5（本轮）** | **65.4%** | **80.7%** | **48.8%** | **1.39x** | **2.02%** | **2.68%** |

`v3` 的 1.8~5.0 倍乘子是 2026-10-30 在"已被 legacy 加宽过"的 6,692 行上反推的；线上 engine 行实际未加宽，同一张表作用后会过度外扩（E2 带宽比 1.75x、最低 MAPE 4.57%）。**倍率加宽按下沿换取包住率，代价是极值点估计失真**；改用"固定地板"后，宽度随锚点线性可控，极值 MAPE 同时改善。

**开盘锚定 0.80**：开盘是全样本唯一稳定维度（E1+E2 MAPE 0.952%）。将模型开盘向昨收收 20% 后 MAPE 0.952%→0.942%、偏置 −0.007→+0.055pp，E2 的 0.807%→0.798%；效果有限但方向一致，再降到 0.6 会削弱跳空信息，故取 0.80。

---

## 4. 分层执行口径（不得一张表套全部）

四价误差与"行情方向 / 波动水平 / 是否涨停"强相关。规范要求任何精度结论都必须分三层报告，缺一层即视为不完整：

| 分层 | 划分 | 必须报告 |
| --- | --- | --- |
| 行情方向 | 实际收盘涨跌 > +1% / −1%~+1% / < −1% | 各自的 MAPE、偏置、包住率、方向命中 |
| 波动水平 | 按标的 20 日 ATR 三分位 | 各自 MAPE 与偏置（偏置应随 ATR 放大） |
| 特殊群体 | 涨停/跌停股、停牌股、ST | 单独报告，不并入总体；涨停股收盘 MAPE 约为总体的 4 倍属已知现象 |

现状参考（全部已核对行）：上涨日最高包住 8.3%、下跌日 59.8%；涨停股收盘 MAPE 11.83%、最高包住 1.6%。**只报告总体值会掩盖上涨日的结构性失效**。

---

## 5. 验收指标体系（冻结）

### 5.1 主指标（阻断）

| 指标 | 定义 | 阈值 | 判定 |
| --- | --- | --- | --- |
| 收盘 MAPE | `mean(|pred_close/actual_close − 1|)` | ≤ 2.80% | 超过即不接受 |
| 收盘 MedAPE | 同上取中位 | ≤ 2.20% | 超过即不接受 |
| 收盘偏置 | `mean(pred_close/actual_close − 1)`，带符号 | \|bias\| ≤ 0.30pp | 超过即不接受 |
| 最高 MAPE | `mean(|pred_high/actual_high − 1|)` | ≤ 2.10% | 超过即不接受 |
| 最低 MAPE | `mean(|pred_low/actual_low − 1|)` | ≤ 2.70% | 超过即不接受 |
| 开盘 MAPE | `mean(|pred_open/actual_open − 1|)` | ≤ 1.10% | 超过即不接受 |
| 最坏日收盘 MAPE | 按目标日取 `max(daily MAPE)`，剔除样本有偏日（n<500） | ≤ 3.90% | 超过即不接受 |

### 5.2 副指标（监测，不阻断，但必须报告）

| 指标 | 定义 | 现状 → 本轮 |
| --- | --- | --- |
| 最高包住率 | `pred_high ≥ actual_high` 占比 | 36.6% → 65.4% |
| 最低包住率 | `pred_low ≤ actual_low` 占比 | 77.6% → 80.7% |
| 高低全包 | 两者同时成立 | 22.3% → 48.8% |
| 区间带宽比 | `mean((pred_high−pred_low)/(actual_high−actual_low))` | 1.20x → 1.39x |
| 方向命中率（平盘计未命中） | 仅取 `|actual_ret| > 1%`；`|pred_ret| < 0.05%` 计为未命中 | 49.4%（涨 9.8% / 跌 87.4%） |
| 平衡准确率 | `(涨命中率 + 跌命中率)/2` | 48.6%（E1 48.8% / E2 47.9%） |
| 精准/标准占比 | 展示定级（§5.3） | 37.9% → 32.7% |

**方向指标为何不作为阻断**：基线 48.6% 与随机猜测无显著差异；K=0.20 只缩放幅度、不改变符号，优化后方向指标逐位不变。把它设为阻断会导致"为了指标好看而把预测改成平盘"的刷分行为，因此只保留为监测项。

**精准/标准占比为何下降可以接受**：定级对"方向反转"一票否决，而旧口径的 −1.0pp 看跌偏置在下跌窗口里"碰巧"贴合实际。实测下跌日"精准+标准"从 58.6% 掉到 40.9%，上涨日基本不变（7.5%→7.6%）；收盘缩向锚点后，下跌日的预测幅度变小、偏离变大，定级从"标准"掉到"偏离"。这是把"运气"从指标里挤出去，不是精度退步。**该指标不得单独作为回滚依据**。

### 5.3 展示定级口径（保持不变，另加约束）

- 精准：`|dev_close| ≤ 1%` 且方向未反转
- 标准：`|dev_close| ≤ 2.5%` 且方向未反转
- 偏离：`|dev_close| ≤ 5%` 且方向未反转
- 错误：`|dev_close| > 5%` 或方向反转
- 死区：`|pred_close − anchor| / anchor < 0.05%` 视为"预测平盘"，不构成方向判断

**反刷分约束**：任何口径比较必须同时给出 §5.1 全部主指标与"方向命中率（平盘计未命中）"；只报"精准+标准占比"的一律视为无效结论。全平盘口径在旧指标下可把精准+标准刷到 58.9%，实际方向命中为 0。

### 5.4 统计显著性

- 相对旧口径的 MAPE 均值差，用 bootstrap 500 次给出 95% 置信区间；
- 以行为重采样单位；同日样本高度相关，故**必须同时给出逐日均值差**作为稳健性对照；
- 只有当 95% CI 完全落在负值区间，才认定"优化有效"。

---

## 6. 验证协议

### 6.1 样本（硬门槛）

1. 只取台账 `actual_*` 四价齐备的行；`validation_status ∈ {pending, skipped}` 的行剔除；
2. 目标日必须 ≥ 2026-10-19 且 ≤ 最近一个已收盘交易日；**当日未完成回填的行剔除并在文档写明行数**（11-05 收盘后已由 `dsa-ledger-backtest.timer` 完整回填 5,376 行，可整体纳入；若遇回填滞后，按实际已回填行数标注）。
3. 每个配置至少 n=20 才允许下结论（与 `KRONOS_NEXT_DAY_VALIDATION_MIN_SAMPLES` 同口径）；
4. 参数选择与确认必须分窗：在 E1 上调参、在 E2 上确认；反向（E2 调参、E1 确认）也必须一致，防止再次出现 regime 过拟合。

### 6.2 上线后监控

- 每日 `18:40` 盘后回测 + `20:30` 四价构建后，读取 `stats --days 30` 的滚动 MAPE/包住率；
- 连续 3 个交易日出现以下任一条即触发复盘：收盘 MAPE 较基线上升 > 0.5pp、偏置绝对值 > 0.6pp、最高包住率 < 45%；
- 触发复盘时先检查行情 regime（大盘 5 日收益、涨停家数），再决定是否调参；**不得当日直接改参数**。

---

## 7. 实施步骤（需运维确认后执行）

1. **代码**：本轮唯一代码变更为 [`_close_blend_k`](../../src/services/quant/jiayi_composite_score.py#L721-L730) 与其在 [`next_day_ledger._apply_close_mode`](../../src/services/kronos/next_day_ledger.py#L738) 的同源调用。默认值 0.5，**不配置即保持线上现状**，零行为变更。
2. **配置**：线上 `.env` 追加 5 行（见 §3 表格"本轮建议"列），并把 `KRONOS_NEXT_DAY_CLOSE_BLEND_K` 显式写入（不要依赖代码默认）。
3. **部署**：代码同步后重启 `dsa-api`（`systemctl restart dsa-api`）。
4. **冒烟**：`python scripts/trigger_next_day_prediction.py --codes 600519,000001`（默认只预览、不写台账），核对输出四价满足：`open` 贴近昨收、`high/low` 相对锚点张开 ≥2.5%、`close` 与昨收差不大于 `0.2×模型漂移`。
5. **全量重生成**：`systemctl start dsa-fourprice-build`（等同 20:30 定时任务），产出新的 `data/next_day_four_price_all.json`。
6. **台账注意**：当日已写入的行会被 `INSERT OR IGNORE` 保留旧值（见 §9.2）。**重生成只在次日新目标日生效**；不得为"立即看到新口径"而人工删表。
7. **二次验证**：按 §6.1 用新目标日的实际值回填后复算 §5 全指标，与 §3 的离线结果对照；偏差超过 ±0.15pp 时先排查是否混入旧口径行。

---

## 8. 回滚方案

单一参数即可回退，无需改代码、无需回滚数据（台账不可变，历史值保持原样）。

| 现象 | 动作 |
| --- | --- |
| 收盘变差 | `KRONOS_NEXT_DAY_CLOSE_BLEND_K` 由 `0.20` 改回 `0.5` |
| 区间太窄 / 包住率下降 | `HIGH_FLOOR_PCT=2.0`、`LOW_FLOOR_PCT=1.5` |
| 区间过宽 / 带宽比超 1.6x | 地板降到 `2.0/2.0`，仍超则 `1.8/1.8` |
| 想完全回到 2026-11-05 之前的口径 | `CLOSE_BLEND_K=0.5`、`BAND_SCALE=0.6`、`HIGH_FLOOR=2.0`、`LOW_FLOOR=1.5`、`OPEN_ANCHOR=1` |
| 代码级回退 | 删除 `_close_blend_k()`，恢复 `0.5` 硬编码（不推荐，会再次丢失可配置性） |

回滚生效时机同 §7 第 6 条：**只影响下一次生成的目标日**，已入库行不变。这是台账"不可修改"设计的必然结果，回滚验收必须按目标日切片，不能对同一目标日混合统计。

---

## 9. 已知限制与后续项（本轮不落地）

### 9.1 点估计与区间口径尚未分离

同一个 `pred_high` 既承担"最高价点估计"又承担"区间上沿"，在 MAE 与包住率之间必然二选一。本轮用"地板 + 关闭倍率加宽"取得折中（高包住 65.4%、高 MAPE 2.02%），但**无法同时达到"高包住 80% + 高 MAPE <1.8%"**。

后续建议：新增 `range_low/range_high` 作为独立区间字段（台账已有该字段但长期为空），点估计只求 MAE，区间只求覆盖；需同时改 API payload 与前端渲染，属单独任务。

### 9.2 台账首写优先锁死早期值

`INSERT OR IGNORE` + `UNIQUE(stock_code,target_date)` 使盘中/早批写入的行永久保留，20:53 的 canonical 产物无法覆盖（11-04 实测 `written=1 / skipped=5373`）。300903 目标 11-05 的 +13.15% 即由此产生（台账 85.38 / 产物 77.03 / 实际 75.46）。

这是契约问题而非口径问题：任何参数优化都无法修正已锁定的行，且会让"口径前后对比"混入两套值。

**2026-11-06 已修复**：台账写入改为「锚点新鲜度 + 行状态」契约——按交易日历判定锚点日是否为目标日的上一交易日，落 `anchor_source`（fresh/stale/unknown）与 `row_state`（canonical/provisional）；`stale` 行允许被 `fresh` 行覆盖，旧值原样写入 `next_day_supersedes` 审计表，已回填真实值的历史行与两条 fresh 行之间仍不可改写。开关：`KRONOS_NEXT_DAY_ALLOW_SUPERSEDE`（默认开）、`KRONOS_NEXT_DAY_REJECT_STALE_ANCHOR`（默认关）。同时 `predict_ohlc` 增加 `record_ledger`，评分快照展示的四价在锚点收盘后会带 `source_path=score-snapshot` 落库。

### 9.3 概率字段失真（不影响 OHLC）

`prob_market_prior` 全表均值 ≈13%、几乎恒定；`prob_up` 与实际方向反向（低分位组实际涨 54.4%、高分位组仅 41.9%）。它们不参与四价定价，但会污染评分与前端展示。本轮不调整（`NEXT_DAY_PROB_SCORE_WEIGHT=0`，未计分），后续单独立项。

### 9.4 静态参数的天花板

误差由"当天大盘涨还是跌"主导：旧口径下跌日收盘 MAPE 2.62%、上涨日 4.64%；本轮优化后变为 3.42% / 3.66%，**是把误差从上涨日搬到下跌日，而不是整体消除**。任何固定参数都只能改变分布，不能消除 regime 依赖。本轮把 11-02 单日 4.24%→3.09%、E2 最坏日 3.78%→3.37%，但 10-30 由 3.10% 升到 3.85%，全期最坏日 4.24%→3.85%——**换掉的是分布，不是上限**。要真正下压，必须让模型侧输出与大盘状态解耦（§9.5）。

### 9.5 引擎信号侧的不对称（后续）

[`kline_predictor.py`](../../src/core/kline_predictor.py#L1192-L1264) 的 7 处结构性问题（watch 即看跌、sell 硬锁负漂移、单边市场闸门、布林中轨均值回复、强度下限 0.75、周线闸门）叠加成"恒定看跌先验"。这是四价误差的第一性来源，但改动需要重新拟合动作桶并跑多窗口 walk-forward，风险与工作量都远超"口径调整"，本轮不动。

---

## 10. 参考

- 全量评估与根因：[ohlc-prediction-accuracy-evaluation-2026-11-05.md](./ohlc-prediction-accuracy-evaluation-2026-11-05.md)
- 离线重放与二次验证：[ohlc-calibration-validation-2026-11-05.md](./ohlc-calibration-validation-2026-11-05.md)
- 历史调优记录：[kronos-ohlc-accuracy-tuning.md](./kronos-ohlc-accuracy-tuning.md)、[ohlc-deviation-investigation-2026-11-05.md](./ohlc-deviation-investigation-2026-11-05.md)
- 代码：`src/services/quant/jiayi_composite_score.py`、`src/services/kronos/next_day_ledger.py`、`src/core/kline_predictor.py`
