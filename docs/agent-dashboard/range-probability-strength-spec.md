# 次日预测「区间 + 概率 + 相对强弱」落地规范（L3/L4）

> 适用范围：次日四价预测链路（面板档 / 引擎档 / 全量产物 / 预测台账 / 详情展示）。
> 状态：2026-11-06 已接入，校准表按需生成；未生成校准表时行为与接入前一致。

## 1. 为什么改口径

调参已到顶：11-05 全量 n=75,245，收盘 MAPE 2.75%，昨收基线 2.73%；方向平衡准确率 48.6%。
继续在模型侧去偏收益极低，且会破坏「四价展示」这一既有契约。

真正可验证的提升来自**把三个问题拆成三层、每层只考核一个 KPI**：

| 层 | 回答的问题 | 字段 | 唯一 KPI | 失败时的表现 |
| --- | --- | --- | --- | --- |
| L2 点估计 | 明天大概什么价 | `next_day_open/high/low/close` | MAPE / MedAPE / bias | 用户看到的四价 |
| L3 区间 | 真实收盘会不会落在区间里 | `next_day_range_low/high` | 覆盖率、带宽比 | 区间太窄/太宽 |
| L4 概率 | 收涨的概率准不准 | `next_day_prob_up` | Brier、分箱单调性 | 概率虚高/集中在 50% |
| L4 相对强弱 | 在当日全部预测里排第几 | `rel_strength_*` | 分层收益、秩相关 | 排名无区分度 |

> 说明：面板此前曾下线「上涨概率 / 胜率」展示（依据是 1 日回测 r≈-0.02）。
> 本次重新引入的**不是旧口径概率**，而是带校准表、带 Brier 验收、且明确标注
> 「原始值 / 校准口径」的 L4 概率；若校准表未生成，展示值与旧口径一致，
> 只是多了一条可追溯标签。若业务仍不希望展示，删掉脚注那一行即可，不影响接口。

硬约束：

- 一个字段只承担一个 KPI，禁止用 `pred_high` 同时当点估计和区间上沿。
- L3/L4 只**追加字段**，不改四价字段名、不改四价展示结构。
- 所有 L3/L4 系数必须可回滚：删掉校准表即回到默认口径。

## 2. 模块划分

| 模块 | 职责 |
| --- | --- |
| `src/services/kronos/range_probability.py` | L3/L4 数值口径唯一真源：读校准表、生成收盘区间、对概率做保序映射 |
| `src/services/quant/relative_strength.py` | 横截面相对强弱：分位、排名、档位；样本 < 20 不计算 |
| `src/services/kronos/service.py` | `_build_next_day_forecast` 在产出四价后追加 L3/L4 字段（面板档与引擎档共用同一入口） |
| `src/services/quant/jiayi_composite_score.py` | 单票预测透出 `range_*` / `prob_raw` / `prob_calibration`，并从全量产物复用 `rel_strength_*`；落台账时带上区间 |
| `src/services/quant/next_day_four_price_all.py` | 全量产物落 L3/L4 字段，并在整批组装后统一计算横截面强弱 |
| `src/services/ledger_four_price_rank.py` | 四价强弱榜追加区间/概率/强弱透出，不改排序基准（仍按开→收） |
| `api/v1/schemas/analysis.py` | `/forecast` 响应追加可选字段，旧字段与语义不变 |
| `scripts/fit_next_day_range_prob.py` | 从台账实际值拟合 σ 系数与 isotonic 概率映射，产出校准表 |
| `apps/dsa-web/src/components/common/KronosNextDayProjection.tsx` | 脚注追加「收盘区间 / 收涨概率 / 截面强弱」三个读数 |

## 3. 数据流转

```text
历史日线 ──► _build_next_day_forecast
                   │
                   ├─ L2 四价（开/高/低/收）──► 既有展示与台账 pred_*（不变）
                   │
                   ├─ L3: canonical_close_range(锚点收盘, σ_rel)
                   │       low/high = 锚点 × (1 ∓ z(level) × σ_rel × sigma_scale)
                   │       再按涨跌停裁剪、对齐最小价位
                   │
                   └─ L4: calibrate_next_day_prob(原始概率)
                           → isotonic 分段线性映射（无表则恒等）
                   │
                   ▼
        全量产物 next_day_four_price_all.json
                   │
                   ├─ attach_relative_strength(items)
                   │       预测收益 = (预测收盘 / 锚点收盘 − 1)
                   │       分位 = (严格更少 + 半数并列) / N × 100
                   │
                   ├─► 台账 next_day_forecasts（range_low/high、prob_up、prob_sigma_pct）
                   └─► API / 详情面板 / 四价强弱榜
```

要点：

1. **区间中枢是锚点收盘，不是预测收盘**。L2 收盘本身有偏差，若区间跟着它漂移，
   覆盖率会被点估计误差重复惩罚；锚点中枢让 L3 的 KPI 只反映波动估计是否合理。
2. **σ 与概率同源**。两处都使用 `_theoretical_sigma_rel(...) × _PROB_SIGMA_SCALE`，
   避免出现「概率按 1.8σ、区间按 1.0σ」的口径打架。
3. **相对强弱只做描述**。它衡量「预测收益」的横截面分位，不承诺方向；
   实际收益排名与 `rel_strength_pct` 的秩相关（IC）才是它的验收指标。

## 4. 展示层适配规则

四价区（开 / 高 / 低 / 收）**布局、字号、颜色语义、排序都不变**。新增读数只放在脚注一行：

| 读数 | 展示格式 | 缺失时 |
| --- | --- | --- |
| 收盘区间 | `收盘区间 10.12~10.86（目标覆盖 80%）` | 整条不渲染 |
| 收涨概率 | `次日收涨概率 57.3%`；启用校准后附 `· isotonic:v1-...` | 整条不渲染 |
| 截面强弱 | `截面强弱 第 128/5231（88分位·偏强）` | 整条不渲染 |
| 行业内强弱 | `行业内 第 3/42（72分位·偏强）· 电子` | 整条不渲染 |

规则：

- 所有新读数都是可选字段，`null` / 缺键一律不渲染，保证旧接口下布局与之前完全一致。
- 区间脚注带 tooltip，明确「只考核覆盖率，不构成交易建议」。
- 档位阈值：≥90 强势领涨、≥70 偏强、30~70 中性、10~30 偏弱、<10 弱势领跌。
- 四价强弱榜仍按「开→收」排序；相对强弱是另一列，不替换榜单排序基准。
- 行业内强弱与全市场强弱并列展示，数据源是评分快照 `prediction.rel_strength_industry_*`
  （未入评分池的个股由全量产物兜底）；投影卡同步四价时，L3/L4 读数也一并取快照，
  避免「四价来自快照、概率/区间来自实时推理」的口径混用。

## 5. 校准表与验收

### 5.1 生成校准表

```bash
# 只体检不写文件
.venv/bin/python scripts/fit_next_day_range_prob.py --days 90 --dry-run

# 样本充足后写文件（默认要求 ≥200 条）
.venv/bin/python scripts/fit_next_day_range_prob.py --days 90
```

输出 `data/next_day_calibration.json`：

```json
{
  "enabled": true,
  "version": "v1-2026-11-06",
  "sample_n": 1200,
  "prob": {"method": "isotonic", "map": [[0.0, 0.12], [0.55, 0.49], [1.0, 0.78]],
            "brier_raw": 0.2388, "brier_calibrated": 0.1969},
  "range": {"level": 0.8, "sigma_scale": 1.62,
             "coverage_before": 0.24, "coverage_after": 0.79, "bandwidth_ratio": 0.16}
}
```

- 拟合逻辑：概率按 10 个分箱做 PAVA 保序回归；区间在 `sigma_scale ∈ [0.25, 4.0]`
  上网格搜索，使实测覆盖率最接近目标，覆盖率相同取更窄区间。
- 样本不足（< `--min-samples`）直接退出码 2、不写文件。
  历史台账只有少数批次有 `prob_sigma_pct`，小样本常集中在高波动标的，
  **不得**为凑数而降低门槛。

### 5.2 验收指标

| 层 | 指标 | 目标 |
| --- | --- | --- |
| L2 | 收盘 MAPE / 偏置 | ≤2.80% / ≤0.30pp（维持既有基线） |
| L3 | 实测覆盖率 | 目标 80%，验收区间 75%~85% |
| L3 | 带宽比（中位宽度 / 锚点） | 记录并观察，不单独设阈值 |
| L4 概率 | Brier | 低于原始概率，且分箱实测频率单调 |
| L4 强弱 | 分层收益 | 强档（≥70 分位）平均收益 ≥ 弱档（<30 分位） |
| L4 强弱 | 秩相关 IC | 滚动 20 日显著为正才允许对外强调 |

### 5.3 离线复现（本地模式）

```bash
# 1) 运行新口径单测
.venv/Scripts/python.exe -m pytest tests/test_range_probability_strength.py -q

# 2) 台账回测并拟合校准表
.venv/Scripts/python.exe scripts/fit_next_day_range_prob.py --days 90 --dry-run

# 3) 全量产物（不写台账，避免污染）
.venv/Scripts/python.exe -m src.services.quant.next_day_four_price_all --limit 200 --no-ledger

# 4) 行业中性 / 配置 / 报告组装单测
.venv/Scripts/python.exe -m pytest tests/test_industry_neutral_strength.py -q

# 5) 生成可视化报告（区间 + 概率 + 行业中性强弱 + OHLC）
.venv/Scripts/python.exe scripts/build_strength_report.py --top 12 --days 60
```

## 6. 行业中性化、可配置报告与闭环验证

### 6.1 行业中性化口径

全市场分位在板块普涨时会整体偏强：同板块个股集体占据高分位，反映的是板块 beta，
不是个股 alpha。因此强弱分两层输出，**全市场字段保持不变**，行业字段只做追加：

| 字段 | 含义 |
| --- | --- |
| `rel_strength_pct` / `_rank` / `_band` / `_n` | 原全市场分位（语义不变） |
| `rel_strength_industry_pct` | 组内分位：`(严格更低数 + 0.5 × 并列数) / 组内样本数 × 100` |
| `rel_strength_industry_rank` | 组内名次，1 为行业内最强 |
| `rel_strength_industry_band` | 组内档位，阈值与全市场一致 |
| `rel_strength_industry_n` | 该行业参与排名的样本数 |
| `rel_strength_industry_name` | 行业名（申万一级，默认） |
| `rel_strength_industry_basis` | 口径说明 |

规则：

- 行业来源为 `data/industry_hierarchy.json`（与行业势力图同一份，路径可用
  `DSA_INDUSTRY_HIERARCHY_PATH` 覆盖），默认申万一级（31 组，约 170 只/组）；
- 组内样本 `< strength.min_industry_size`（默认 5）时不打组内标签，调用方退回全市场口径，
  **不允许**用小组分位冒充行业强弱；
- 未收录行业、词典缺失、映射异常都按「无行业」处理，不阻断四价与全量产物；
- 全市场样本 `< strength.min_samples`（默认 20）时两层都不打标签。

收益口径（排序依据）按优先级自动选择，并把实际口径写进 `rel_strength_return_basis`：

1. `change_pct` / `pred_change_pct` / `expected_pct`（展示预测涨跌幅）；
2. `close / prev_close`；
3. `model_raw_close / prev_close`。

当某口径的**去重比例** `< 20%` 时视为退化，自动尝试下一条。典型场景是本地
`KRONOS_NEXT_DAY_CLOSE_MODE=anchor`：展示收盘恒等于锚点，`change_pct` 全为 0，
此时若继续输出分位，会把「无信号」伪装成「全员中性」。三条口径全部退化时，
`meta.reason="degenerate_returns"`，不写任何分位字段。
报告里的「截面收益」列会同时标注本次实际使用的口径。

### 6.2 可配置参数

配置文件：`data/range_prob_strength_config.json`（环境变量
`RANGE_PROB_STRENGTH_CONFIG_FILE` 可覆盖）。读取时逐项校验，非法值回退默认，坏文件不阻断运行。

| 键 | 默认 | 作用 |
| --- | --- | --- |
| `range.level` | `0.8` | 报告重算区间的覆盖目标 |
| `range.sigma_scale` | `1.8` | 相对**理论单日 σ** 的总放大倍数 |
| `probability.calibration_enabled` | `true` | 报告展示校准后概率；关闭则用 `prob_raw` |
| `strength.mode` | `industry` | 全量产物是否计算行业中性字段 |
| `strength.min_samples` | `20` | 全市场分位最低样本 |
| `strength.min_industry_size` | `5` | 行业组最低样本 |
| `strength.bands` | 90/70/30/10 | 档位下限与名称（必须降序且末档为 0） |
| `report.top_n` / `chart_days` / `ledger_days` | 12 / 60 / 90 | 报告 Top N、K 线窗口、台账回看天数 |

注意：`range` 只用于**报告重算与参数扫描**，不改写 L3 生产口径；
生产区间仍由 `data/next_day_calibration.json` 决定。台账 `prob_sigma_pct` 落库时已乘过
`service._PROB_SIGMA_SCALE`（1.8），报告扫描会先还原成理论 σ，避免重复放大。

### 6.3 可视化报告

```bash
# 默认配置：生成 reports/strength_report_<目标日>_<时间戳>.html
.venv/Scripts/python.exe scripts/build_strength_report.py

# 临时覆盖参数做 A/B（不落盘配置）
.venv/Scripts/python.exe scripts/build_strength_report.py --level 0.9 --sigma-scale 2.2
.venv/Scripts/python.exe scripts/build_strength_report.py --strength-mode global --top 8 --days 40
```

报告为单文件自包含 HTML，包含：

1. **台账 KPI**：已核对样本、收盘 MAPE（含锚点基线）、方向命中、区间覆盖率、Brier（校准前后）；
2. **参数 → 指标扫描**：4 个覆盖目标 × 5 个 σ 放大系数，逐格给出实测覆盖率与平均带宽，
   样本不足时显式标注「仅供参考」，**不自动回写**配置；
3. **行业中性偏差**：全市场档位分布 vs 行业档位分布、降档数量、各行业全市场强/组内强对比；
4. **Top N OHLC 图**：历史 K 线 + 次日预测四价（虚线描边）+ 收盘区间带（浅蓝），
   叠加顺序与颜色语义固定，预测蜡烛与历史蜡烛可肉眼区分；无历史日线时只显示占位，不画孤立蜡烛。

### 6.4 闭环验证流程

1. 先看 KPI：覆盖率是否落在目标 ±5pp、Brier 是否低于校准前；
2. 再看扫描表：选「覆盖率接近目标且带宽最小」的格子，作为下一轮候选参数；
3. 用 `--level/--sigma-scale` 重跑报告，对比同一批历史样本的 KPI 变化；
4. 只有样本 ≥ 200 且覆盖率连续稳定时，才允许用
   `scripts/fit_next_day_range_prob.py` 写生产校准表；报告参数不会自动改生产；
5. 行业中性看「降档数」：板块普涨日降档数应显著上升，否则检查行业映射是否过期。

## 7. 回滚

- **只回滚 L3/L4 系数**：删除 `data/next_day_calibration.json`，或把 `enabled` 置 `false`。
  概率立即回到原始值，区间回到默认 1.8σ。
- **只回滚行业中性**：把 `strength.mode` 设为 `global` 或删除
  `data/range_prob_strength_config.json`，全量产物不再写 `rel_strength_industry_*`；
  全市场字段与四价不受影响，旧消费方可继续按原字段读取。
- **只回滚报告**：报告是独立脚本产物，删除 `reports/*.html` 即可；不影响运行时。
- **只回滚展示**：前端在字段缺失时整条不渲染；回滚接口字段即可恢复旧布局。
- **回滚代码**：`range_probability.py` 与 `relative_strength.py` 均为新模块，
  `service.py` 的接入点是单函数尾部追加字段，移除该段不会影响四价与台账主流程。

## 8. 未覆盖项与风险

- 校准表尚未在生产生成：当前只有 50 条带 `prob_sigma_pct` 的样本（集中在 10-29/10-30
  的 kronos 档高波动标的），代表性不足，故默认拒绝写入。
- 相对强弱依赖全量产物；盘中局部批次（< 20 只）不会打标签。
- 行业中性依赖申万成分表：词典未更新时新上市股票没有组内分位（退回全市场），
  不会报错但会少一部分覆盖；报告会显示已映射数量。
- 行业组内样本不足时仍用全市场分位，属于有意的降级，不应解读成「行业内中性」。
- Web 面板已展示全市场分位与行业中性分位；行业字段来自评分快照 / 全量产物，
  旧快照未重算前只会显示全市场分位，重新生成 `data/jiayi_score/latest.json` 后自动出现。
- 行业中性字段链路目前只覆盖次日预测面板与报告，四价强弱榜仍以开→收排序，
  未把行业分位接入榜单排序依据。
- L3 区间只覆盖「收盘」，不承诺包住盘中最高/最低；后者仍由四价高/低承担。
- 报告的参数扫描基于台账历史样本，样本集中在少数批次时只作方向性参考。
