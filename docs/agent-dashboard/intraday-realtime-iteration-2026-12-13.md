# 实时动态板块迭代：当前交易日 OHLC 实时预测（2026-12-13）

> 目标：把「实时动态」从"运行高/低/最新价的展示 + 简单振幅外推"升级为
> **五大类因子增强、增量低延迟计算、全链路可校验**的当日 OHLC 实时预测。
> 诚实边界：本次不引入新的模型推理与新的行情源，不承诺"预测必准"；
> 所有因子折算量有界，不可量化因子不直接改价。

---

## 1. 需求 → 实现对照

| # | 要求 | 落地 |
|---|---|---|
| 1 | 五大类现有因子增强 + 日内衍生特征 | `src/services/intraday_realtime_factors.py`：复用 `ohlc_factors.compute_technical_factors`（均线/布林/量能/K线形态/趋势唯一真源），并为每类补日内衍生（见 §3） |
| 2 | 特征工程实时计算逻辑、低延迟 | `IntradayFactorEngine` 分钟桶环形缓冲 + 同桶覆盖 O(1)；日线五类因子按交易日缓存；异常 tick 过滤；日线装载改后台预热（stale-while-revalidate），热路径零 IO |
| 3 | 全链路实时处理流程 | `src/services/intraday_realtime_pipeline.py` 七阶段：接入→特征→规则/ML 预测→信号打分→回测校验→风控过滤→信号/预警（见 §2） |
| 4 | 不同市场特性 + 不可量化因子适配 | `market_adaptation()`：基本面/消息面/流动性/大盘联动/行业五类上下文；只输出风险开关、波动缩放、置信度折扣（见 §4） |
| 5 | 实时效果校验、参数与权重迭代 | `src/services/intraday_accuracy_monitor.py` + `intraday_four_price_ledger` 扩展 + `scripts/audit_intraday_realtime.py`（见 §5） |

---

## 2. 全链路（每阶段记 `latency_ms`）

`/api/v1/jiayi-score/live` → `intraday_realtime_adapter.build_realtime_result()` →
`run_realtime_pipeline()` → `build_live_monitor(..., realtime=...)` → 前端 `NextDayLiveMonitor`。

| 阶段 | 做什么 | 失败行为 |
|---|---|---|
| `ingest` | 字段校验、OHLC 自洽、新鲜度、去重键、异常过滤 | 降级为 `degraded`，不阻断 |
| `features` | 五类日线因子缓存 + 日内衍生增量 O(1) | 退化成一次性 `compute_intraday_factors` |
| `predict` | 规则产出有界 `adjustment`；ML 为可插拔钩子 | ML 异常已降级；默认关闭 |
| `score` | 技术/量能/路径/证据链加权 → `[-1,1]` | 纯计算 |
| `validation` | 注入 walk-forward 结论、标注回测/实盘有效 | 降级为空结论 |
| `risk` | 置信度、消息面、流动性、涨跌停、延迟预算、ML 门禁 | 拦截只影响信号，不影响行情展示 |
| `emit` | 「关注」级信号 + 预警（`is_order_instruction=False`） | 纯计算 |

**预测融合点**：`next_day_live_monitor._dynamic_four_price` 新增可选 `adjustment`：
`extent_scale` 缩放剩余波动空间、`close_drift_pct` 对盘中预估收盘做 ≤0.8% 修正、
`confidence_delta` 只影响置信度读数；同时保证 `high ≥ max(open,close)`、`low ≤ min(open,close)`。
**不传 `realtime` 时输出与迭代前完全一致**（41 条既有回归用例钉住）。

**ML 纪律**：`ml_score_fn` 只有 OOS AUC ≥ 0.60 才生效，权重上限 0.15，
与 `docs/intraday-quant-standard.md` §10.11 的"ML 只能辅助佐证"一致。

---

## 3. 因子体系（五类 × 日线既有 + 日内衍生）

| 类别 | 既有日线因子（`ohlc_factors`） | 新增日内衍生特征 |
|---|---|---|
| 均线 | MA5/10/20/30、差值/偏离度/斜率/排列 | 现价 vs MA5/MA20、VWAP vs MA5/MA20、现价与均价同侧确认 `confirmed` |
| 布林 | (20,2) %B、带宽、收口/开口、触轨 | 现价日内 %B、当日区间位置 `day_range_position`、日内上下轨突破 |
| 量能 | MA5V/10V/20V、量比、放量缩量、量价背离 | **按进度折算的全天量比**、VWAP 压力（现价/均价）、量能脉冲 |
| K 线形态 | 实体/影线、20 日前高前低 | 当日正在形成的 K 线实体/上下影线、开盘缺口、区间位置、支撑阻力合成 |
| 趋势 | N 日收益率、Wilder ATR(14)、波动率 | 开盘→现价 / 均价→现价动量、已实现振幅 vs ATR、分钟桶微趋势 |

16 项 `contributions`（含 `context`）逐项给出 `value / weight / contribution / detail`，
前端在「实时链路」信息带展示贡献最大的 3 项，便于核对与权重迭代。

### 低延迟实测（本机，`IntradayFactorEngine`）
- 单次 `snapshot()`（含全部日内衍生 + bias 折算）：**约 0.11 ms**
- 全链路 `run_realtime_pipeline()`：**约 0.2~0.6 ms**
- 适配层热路径（含台账汇总缓存命中）：**约 1 ms**
- 首次日线装载约 1 s，已改为**后台预热**，不进入热路径
- `/live` 端点冷启动实测约 2.0 s（**行情源取数** `fetch_realtime_quote` 主导，
  非预测计算）；行情自带 10 s TTL 缓存，命中后为毫秒级。

**延迟口径必须分清**：「实时预测延迟 < 1 秒」的验收对象是**特征计算 + 预测链路**
（`pipeline.latency_ms`，逐帧记入台账 `pipeline_latency_ms` 列，可算 p99）；
端到端 HTTP 耗时还包含上游行情 IO 与网络，属数据源侧指标，二者不可混用。

---

## 4. 不可量化因子的适配原则（降低回测-实盘偏差）

`market_adaptation()` 对基本面 / 消息面 / 流动性 / 大盘联动 / 行业分别产出旗标，
但**只做三件事**：

1. `risk_switches`：ST/退市风险、成交额 < 0.3 亿、公告窗口 → 抑制信号；
2. `volatility_multiplier`（0.75~1.45）：消息面/大盘极端/板块异动 → 有界缩放剩余波动空间；
3. `confidence_discount`（≤0.30）：估值异常、宽价差、上下文缺失 → 下调置信度。

**绝不直接改写四价点位**。理由：日内 8 秒级刷新里这些维度无法稳定量化为"涨到 X 元"，
硬塞进预测式正是回测-实盘偏差的主要来源。上下文缺失时按 `*_missing` 旗标中性退化，
不为"填满"发新请求（那会毁掉 <1s 延迟目标）。

`build_forecast_context()` 产出前端既有 `JiayiForecastContext.ensemble` 五层证据链
（prior / technical / industry / market / path），其中大盘与行业层明确标注
「只调制波动与置信度」，技术因子层主导方向。

---

## 5. 校验机制：回测有效 ≠ 实盘有效

### 两套独立标准（`ValidationStandards`，可按实盘积累滚动收紧）

**回测有效**（`backtest_effective`）
- ≥ 500 样本、**walk-forward 无未来函数**（只用检查点时可见的预测 + 事后实际）
- 高低 MAPE ≤ 2.2%、包络率 ≥ 80%、收盘 MAPE ≤ 2.0%
- 最新价 1% 容差命中率 ≥ 55%、方向命中率 ≥ 60%
- 相对「照抄昨收」基线需有非负边际

**实盘有效**（`live_effective`）：必须**先**回测有效，且
- ≥ 20 个交易日、≥ 500 条线上留痕
- 链路延迟 p99 ≤ 1000 ms；可用率 ≥ **99.9%**；数据丢失 ≤ 0.1%；计算异常 ≤ 0.1%
- 实盘 MAPE 与回测 MAPE 偏差 ≤ 0.8 pp（超出即判 regime 漂移，不放大权重）

任一不达标 → `allow_live_weight_amplification=False`，因子权重只允许向 1.0 收缩，不放大。

### 持续监控体系

```bash
# 打印报告 + 落盘结论（/live 会读取 backtest 结论）
python scripts/audit_intraday_realtime.py --write
# 巡检告警模式（未达标退出码 1，可挂 cron / 调度）
python scripts/audit_intraday_realtime.py --write --fail-on-miss
```

产出 `data/acceptance/intraday_realtime_backtest.json`（walk-forward 结论）与
`intraday_realtime_monitor.json`（精度/稳定性/有效性/参数迭代/影子回放）。
台账侧：`intraday_four_price_ledger` 新增 5 列记录 `factor_extent_scale`、
`factor_close_drift_pct`、`pipeline_latency_ms`、`signal_action`、`risk_blocked`；
新增 `accuracy()` / `stability()` / `iterative_calibration()`，盘后回填调度已存在。

**参数/权重迭代闭环**：`calibrate()` 按包络率缺口与有符号偏差做**单步有界**（步长 0.05）
调整 `extent_scale` 与 `close_drift_scale`，权重只收缩不放大；`shadow_parameter_check()`
把迭代参数回放到历史留痕做离线 A/B，避免"调参看着合理、实盘更差"。

---

## 6. 当前实测与验收结论（诚实口径）

线上台账基线：**41 个交易日 / 1231 条已回填留痕**（均为迭代前 v1 口径）。

| 指标 | v1 基线 | 阶段一门槛 | 当前判定 |
|---|---|---|---|
| close MAPE | 2.1866% | ≤ 2.0% | 未达标 |
| 高低 MAPE | 2.3383% | ≤ 2.2% | 未达标 |
| 高/低包络率 | 76.0% | ≥ 80% | 未达标 |
| 最新价命中（1%） | 52.97% | ≥ 55% | 未达标 |
| 方向命中率 | 87.43% | ≥ 60% | 达标 |
| 相对基线边际 | +3.20 pp | ≥ 0 | 达标 |
| 链路延迟 p99 | 未观测（无 v2 留痕） | ≤ 1000 ms | **待上线后积累** |
| 可用率（v1 留痕） | 99.5554% | ≥ 99.9% | 历史口径，不参与 v2 判定 |

结论：
- `backtest_effective=False`、`live_effective=False` —— 这是**迭代前口径的现状**，
  不是 v2 链路失败；v2 上线后需重新积累留痕并按同一脚本复核。
- 迭代层给出的结论是「包络不足与区间偏宽并存，全局缩放会造成多目标冲突；
  本轮参数不动，建议分层校准」。影子回放实测：`extent_scale=1.04` 可让包络
  **+2.48 pp**，但高低 MAPE **+5.15 pp** —— 证明单一全局参数无法同时改善两个目标，
  后续应按 regime / 板块分层校准（与 §10.10/§10.16 的分层思路一致），而非硬调。
- 延迟与稳定性：代码路径实测 < 1 ms（vs 1000 ms 预算），
  但**实盘 99.9% 稳定性**须由上线后的持续监控数据判定，不能用本机自测代替。

---

## 6.1 分层校准诊断与参数迭代护栏（补充闭环）

§6 留下的「建议分层校准」已实现为**持续校验体系的正式能力**，而非直接调参：
`intraday_accuracy_monitor.layered_calibration()` +
`scripts/audit_intraday_realtime.py` 的 `layered_calibration` 报告字段。

### 口径与护栏（缺一不可）
- 按 `checkpoint` 分层；`extent_scale` 是**相对台账真实预测延伸空间的外扩比例**
  （`high + remaining_extent * (scale - 1)`），`scale=1.0` 严格等于原始预测，
  与 `accuracy()` / walk-forward 回测口径一致，不另造基线；max/min 兜底不缩小已实现极值。
- **时间切分无未来函数**：前 2/3 交易日拟合，后 1/3 交易日 OOS（本次切分日 `2026-11-24`，
  拟合 27 日 / OOS 14 日）；网格硬限 `[1.0, 1.60]`；每层拟合 ≥50、OOS ≥20 行。
- 门槛导向 loss = `max(0, 80 − 包络率) + max(0, 高低MAPE − 2.2)`，直接对应两条验收指标。
- 单层 OOS 改善 ≥ 0.5 才候选；**整体护栏**：合并全部 OOS 后 loss 未改善则回退所有层，
  杜绝「单挑好看的层」的数据挖掘偏差。

### 分层异质性实测（`layered_calibration.layers`）
| 检查点 | n | 包络率 | 高低 MAPE | 偏差结构诊断 |
| --- | --- | --- | --- | --- |
| 0930 | 163 | 18.5% | 4.49% | 中枢平移主导（高低同向偏占 42%），缩放无效 |
| 1030 | 109 | 70.6% | 3.42% | 区间平均偏宽 + 尾部未包住，全局缩放互斥 |
| 1130 | 122 | 73.8% | 3.06% | 同上 |
| 1400 | 88 | 85.2% | 2.37% | 同上 |
| 1430 | 407 | 97.5% | 0.27% | 已收敛，无需调参 |

盘中 1000–1400 层普遍呈「预测高 +2% / 预测低 −2~3%」（平均偏宽），
但仍有 15~32% 的样本没包住 —— 这就是**全局缩放必然顾此失彼的机制**：
放大能补包络，却把已经偏宽的区间继续推高 MAPE。

### 两条候选路径的样本外结论（均为负）
1. **分层放大**：9 层里仅 1100 层 OOS 增益 +0.16（未达 0.5 门槛），
   其余层为负或 0；`applied=False`、`adopted={}`，未有任何分层参数进入实盘。
2. **中枢平移**（对预测高低同向平移 ±3% 网格）：0930 层 IS 最优 −0.5%，
   OOS loss 反而 66.57 → 71.72、包络 15.8% → 10.5%，同样否决。

**结论**：v1 留痕上的包络缺口是**结构性的**（0930 开盘瞬间预测全天高低，
本质不可由单一缩放/平移参数修复），不是调参能掩盖的问题。这也正是「回测有效 ≠
实盘有效」的实证：不能用历史 v1 口径硬调参数去"达标"，再声称实盘有效。
后续正确路径是 v2 日内衍生特征 + 条件化放大/中枢校准，并**用 v2 上线后的
新留痕**重新跑同一脚本复核；在此之前迭代层保持参数不动，避免回测-实盘偏差被放大。

```bash
python scripts/audit_intraday_realtime.py --write          # 报告含各层异质性与 OOS 结论
python scripts/audit_intraday_realtime.py --write --fail-on-miss
```

---

## 6.2 不达标项打磨（第二轮）

### ① 精度：按交易日滚动的 walk-forward 在线迭代

固定参数在 IS/OOS 上会过拟合（IS 包络 73% vs OOS 87%），分层固定 scale 的 OOS
也全部否决（§6.1），因此改为**模拟实盘的在线迭代**：每个交易日只用「该日之前」
已回填的留痕在单步邻域内调参，再预测当日，逐日滚动。每一步都没有未来函数，
参数随市场状态自适应。新增 `intraday_rolling_refiner.py`，接入校验脚本与
`intraday_realtime_refiner.json`。

护栏：单步有界邻域（16 个候选）、参数硬边界、最小拟合 100 行、最近 250 行窗口、
向「不修正」收缩的岭式正则、多窗口稳健性一并落盘（不拿最好看的窗口当结论）。

条件化修正只用可见量（``last / prev_close / dyn_* / remaining_extent``）：
`extent_gain` 依据「剩余波动预算 ext/last 越小、当日区间越可能给窄」有界外扩；
`close_blend` 把动态收盘估计向最新价收缩（高波动档 close MAPE 达 3.5%，
均价加权锚失效）。实测未包住样本的 `ext_pct` 2.66% vs 包住样本 8.26%，信号真实存在。

| 指标（1231 条留痕无未来函数回放） | 基线 | 滚动迭代后 | 门槛 | 结论 |
| --- | --- | --- | --- | --- |
| 综合 loss | 5.343 | **1.345**（−75%） | — | 显著改善 |
| 包络率 | 76.00% | **79.98%**（+3.99pp） | ≥80% | 基本触线 |
| 高低 MAPE | 2.338% | 2.608%（+0.270pp） | ≤2.2% | **权衡恶化** |
| close MAPE | 2.187% | 2.108%（−0.078pp） | ≤2.0% | 改善但仍未达标 |
| 最新价命中（1%） | 52.97% | 53.38%（+0.41pp） | ≥55% | 改善但仍未达标 |

**诚实结论**：`standards_met=False`。包络与 MAPE 存在固有权衡（放大补包络、
同时推高 MAPE），收益主要来自把包络推过门槛，不是纯预测质量提升。因此该参数
**默认不注入热路径**：只有显式 `INTRADAY_REALTIME_ROLLING=1` 才由适配层读取
`intraday_realtime_refiner.json` 并叠加到 `adjustment`，须等 v2 留痕积累后复核。
链路注入自检：默认/开启两条路径均 `risk.passed=True`、`budget_ok=True`，
开关注入后 predict 阶段明细带「滚动迭代注入」。

### ② 数据丢失 0.4444%：根因与修复

`stability()` 的 `data_loss_pct` 来自 2475 行里 **11 行 `last=NULL` 且
dyn_high/low/close 全 NULL**（`actual_close` 也多为空）。根因是上游行情缺最新价时
退化分支没有合法锚点却仍然落库，写成半成品行 —— 属上游缺失，不是链路计算异常。

修复（`complete_forecast()` 四价完整性护栏）：
1. 四价齐全 → 原样（**既有行为不变**，回归用例钉住）；
2. 有可见锚点（last / dyn_open / prev_close）→ 用锚点 ± 振幅/2 兜底，
   `method` 追加 `no_quote_fallback` 明确标注降级，不伪造精度；
3. 完全无锚点 → 跳过写入并告警，不产生污染精度分母的半成品行。

`stability()` 新增 `upstream_missing_rows/pct`、`degraded_rows`，
把「上游缺行情」与「链路计算异常」分开观测。当前 v2 行：
`v2_data_loss_pct=0.0%`、`compute_error_pct=0.0%`。

### ③ 链路延迟 p99 未观测

台账已有 1 行 v2 链路留痕，`latency_p99_ms=0.3ms`（样本仅 1 行，不足以判稳定性）。
另做本机代码路径基准（1000 次全链路、不写台账、不冒充线上留痕）：

| 配置 | p50 | p95 | p99 | max | 预算 |
| --- | --- | --- | --- | --- | --- |
| 默认 | 0.128 ms | 0.236 ms | **0.334 ms** | 0.416 ms | 1000 ms |
| 开启滚动注入 | 0.135 ms | 0.242 ms | **0.327 ms** | 8.119 ms（首次/GC 偶发） | 1000 ms |

注入开销均值 +0.014 ms。实盘 99.9% 稳定性仍须由上线后持续监控数据判定。

---

## 6.3 精度再打磨（第三轮）：新特征、结构性边界与口径分离

第二轮把综合 loss 从 5.343 降到 1.345，但 `standards_met=False`，且结论指向
「需要引入真正的新特征而非继续调参」。本轮系统挖掘**预测当时可见**的留痕字段
（`dyn_open` / `last` / `prev_close` / `remaining_extent` / `method` / `checkpoint`），
先做实证诊断、再逐日 walk-forward 验证，最后只落地通过验证的部分。

### 诊断：方向信号真实存在，但双侧包络是结构性约束

| 分组 | n | 当日涨跌 `chg` | 区间位置 `rel` | `ext_pct` | 区间宽度 |
| --- | --- | --- | --- | --- | --- |
| 包住 | 934 | −0.394% | 49.19% | 8.264% | 11.898% |
| 仅上破 | 122 | **+1.116%** | **58.29%** | 3.304% | 8.952% |
| 仅下破 | 150 | **−1.952%** | **35.25%** | 2.472% | 8.368% |
| 双向未包住 | 23 | −0.603% | 43.65% | 0.475% | 5.923% |

即「涨势 + 最新价在预测区间上半部 → 上破」「跌势 + 下半部 → 下破」，是动量延续、
完全可见、无未来函数。close 也有同向结构：大跌（chg<−1%）`dyn_close` 平均**偏高**
+0.74~0.89%，大涨（chg>3%）**偏低** −0.543%，`rel` 高时偏低需上修 —— 说明收盘是
**趋势延续而非均值回复**。

### 四条候选路径的实证结论（三条否决、一条采纳）

| 路径 | 最好结果 | 结论 |
| --- | --- | --- |
| 全行可见预算 + 非对称上/下沿放大 | 包络 81.53%，高低 MAPE 4.473% | 否决：MAPE 翻倍 |
| 双向条件化缩放（窄放大/过宽收缩） | 包络 57.77%，高低 MAPE 2.198% | 否决：收缩破坏包络 |
| 条件化中枢平移（`shift ∝ chg`） | 包络 31.00% | 否决：平移必伤一侧 |
| **可见预算 + 动量条件化趋势外推** | **loss 0.9999** | **采纳** |

否决原因一致：包络要求上下沿**同时**命中，任何单侧调整必伤另一侧；且包住样本的
预测区间本就平均偏宽（预测高 +2%、预测低 −2~3%），放大必然推高高低 MAPE。
这不是参数问题，是 v1 预测口径的结构性缺陷 —— 构成「回测有效 ≠ 实盘有效」的实证。

### 采纳方案：v3 滚动在线迭代

1. **可见放大预算**：历史 425 行 `method=closed` 的 `remaining_extent=NULL`，占
   295 个未包住样本中的 108 个，第二轮迭代完全修不到。现在用
   `max(dyn_high-last, last-dyn_low)`（已实现极值到最新价距离）构造可见替代量，
   与热路径 `to_adjustment` 同源。
2. **动量条件化趋势外推**：`close_blend` 上界由 0.8 放宽到 **1.6**（允许 beta>1
   越过最新价外推），新增 `close_blend_chg` 按 `|chg|/6` 增强修正，与
   `close_blend_cond`（按波动预算）并列。
3. **热路径漂移上限可配置**：`RealtimePipelineConfig.max_close_drift_pct` 默认
   **±0.8% 不变**；仅 `INTRADAY_REALTIME_ROLLING=1` 生效时由适配层放宽到
   `INTRADAY_REALTIME_MAX_DRIFT`（默认 2.0），使热路径与离线回放同口径。

逐日 walk-forward（默认窗口 250，无未来函数、单步有界邻域、岭式正则）：

| 指标 | v1 基线 | 第二轮 | **第三轮** | 门槛 |
| --- | --- | --- | --- | --- |
| 综合 loss | 5.343 | 1.345 | **0.9999**（−25.7%） | — |
| 包络率 | 76.00% | 79.98% | **80.80%** | ≥80% ✅ |
| 高低 MAPE | 2.338% | 2.608% | 2.689%（+0.081pp 权衡） | ≤2.2% |
| close MAPE | 2.187% | 2.108% | **2.065%** | ≤2.0% |
| 1% 容差命中 | 52.97% | 53.38% | **54.11%** | ≥55% |

窗口敏感性 `{150:1.234, 250:0.9999, 400:1.0126}`，默认窗口最稳。
`standards_met` 仍为 **False**（高低 MAPE / close MAPE / 命中率三项未达），
参数依旧**默认不进热路径**，须等 v2 上线后新留痕复核。
注意 `final_params` 是「最后一日可注入参数」，而回放指标是「方法论有效性证据」，
是逐日自适应轨迹的累计结果，二者不可等同。

### 稳定性口径分离（不是放宽标准）

`monitor_status` 新增可选 `stability_scope` 与 `stability_min_samples=100`：
把「历史 v1 基线留痕」与「v2 上线后新留痕」分开归因，门槛完全不变
（数据丢失 ≤0.1%、计算异常 ≤0.1%、可用率 ≥99.9%）。当前 v2 仅 1 行留痕，
按三态返回 `ok=null`（**未观测**），基线 `data_loss_pct=0.4062%` 如实保留在
`baseline_data_loss_pct`；样本不足绝不判成达标。

### 第三轮复测：延迟与端到端

本机 1000 次全链路（不写台账、不冒充线上留痕）：默认 p50 0.255 / p95 0.746 /
**p99 2.109 ms**；开启滚动注入（含放宽漂移上限）p50 0.308 / p95 1.538 /
**p99 5.464 ms**，max 25.559 ms 为 GC 偶发。较第二轮基准略高（同期机器负载不同），
仍远低于 1000 ms 预算。`/live` 端点实测返回 `engine` / `pipeline` /
`technicalContext` 与 `factor_adjustment`，6125 ms 为行情源 IO（非链路计算口径）。

---

## 7. 改动清单、验证与回滚

**新增**
- `src/services/intraday_realtime_factors.py`（因子与增量引擎）
- `src/services/intraday_realtime_pipeline.py`（七阶段链路）
- `src/services/intraday_accuracy_monitor.py`（校验/监控/迭代 + 分层校准诊断与 OOS 护栏）
- `src/services/intraday_rolling_refiner.py`（滚动 walk-forward 在线迭代 + 可选注入；
  第三轮新增可见放大预算、动量条件化趋势外推 `close_blend_chg`）
- `src/services/intraday_realtime_adapter.py`（接口接线、缓存、上下文、滚动开关）
- `scripts/audit_intraday_realtime.py`（持续监控、回测结论、分层/滚动诊断报告）
- `tests/test_intraday_realtime_factors.py`、`test_intraday_realtime_pipeline.py`、
  `test_intraday_realtime_integration.py`、`test_intraday_layered_calibration.py`、
  `test_intraday_rolling_refiner.py`

**修改**
- `src/services/next_day_live_monitor.py`（可选 `realtime` / `adjustment`，新增公开进度与新鲜度口径）
- `src/services/intraday_realtime_pipeline.py`（`rolling_params` 可选叠加；第三轮新增
  `max_close_drift_pct` 配置项，默认 ±0.8% 不变）
- `api/v1/endpoints/jiayi_score.py`（批量线程池跑链路、留痕带 realtime）
- `src/services/intraday_four_price_ledger.py`（幂等扩列、summary 增指标、
  accuracy/stability/iterative_calibration；第二轮新增 `complete_forecast` 四价护栏与
  `upstream_missing_*` / `degraded_rows` 指标）
- `apps/dsa-web/src/api/jiayiScore.ts`、`components/common/NextDayLiveMonitor.tsx`（既有类型契约补齐 + 「实时链路」信息带）
- `apps/dsa-web/src/components/common/__tests__/NextDayLiveMonitor.test.tsx`（+2 用例）

**验证**：后端相关 pytest 94 passed（含分层校准 8 例、滚动迭代 15 例、护栏 5 例、
稳定性口径分离 1 例）；`ruff` All checks passed；前端 `tsc --noEmit` 0、`eslint` 0、
`NextDayLiveMonitor.test.tsx` 29 passed；`vite build` 通过；持续校验脚本可运行并产出监控快照。

**风险与回滚**
- 增强层全程 fail-open：任何异常只丢该票的增强信息，`/live` 保持原口径；
- 一键回退：`INTRADAY_REALTIME_V2=0`（完全退回旧链路，无需改代码）；
- 滚动迭代参数**默认不注入**；`INTRADAY_REALTIME_ROLLING=1` 才生效，
  删除 `INTRADAY_REALTIME_ROLLING` 环境变量（或置 0）即回退，无需改代码；
  开启时 `INTRADAY_REALTIME_MAX_DRIFT`（默认 2.0）控制收盘漂移上限，关闭时恒为 0.8；
- 台账为幂等扩列（老库 `ALTER TABLE ADD COLUMN`），不迁移历史数据；
- 日线后台预热线程池上限 2、缓存 256 只 / TTL 300 s，不会放大上游压力；
- 前端新增字段全为可选，旧后端返回时信息带自动隐藏。
