# Quant Lab：独立 OHLC 预测与强度权重迭代

`src/quant_lab` 是一条**不依赖 LLM、数据源和数据库**的离线量化分析链路：只吃本地日线，完成
「四价预测 → 真实行情校验 → 偏差归因 → 标的强度权重迭代 → 滚动前推验证」的闭环，结果输出 JSON 快照与自包含 HTML 报告。

它不复制仓库既有能力，而是把以下实现编排起来：

| 环节 | 复用实现 | 说明 |
| --- | --- | --- |
| 技术指标 | [`src/utils/indicators.py`](../src/utils/indicators.py) | 均线、MACD、RSI、ATR、布林标准差等唯一公式实现点 |
| 信号扫描 | [`src/core/kline_predictor.py`](../src/core/kline_predictor.py) `evaluate_signal` | 均线结构、MACD/KDJ/布林、量能、形态、周线共振与权重校准 |
| 四价重构 | [`src/services/ohlc_forecast.py`](../src/services/ohlc_forecast.py) `build_ohlc_forecast` | ATR 波幅、开盘缺口、影线、涨跌停约束与四价自洽 |
| 偏差校验 | [`src/services/ohlc_forecast.py`](../src/services/ohlc_forecast.py) `verify_forecast` / `summarize_deviation` | 字段偏差、定级、方向命中 |
| 强度打分 | [`src/quant_lab/strength.py`](../src/quant_lab/strength.py) | 趋势 / 动量 / 量能 / 波动四维加权（本工具链新增） |
| 反馈校准 | [`src/quant_lab/feedback.py`](../src/quant_lab/feedback.py) | 方向命中 + 秩相关 IC → 有界权重步进（本工具链新增） |

## 快速开始

准备本地日线（CSV 或 JSON）：

```csv
date,open,high,low,close,volume
2026-09-01,10.20,10.55,10.10,10.48,1823400
2026-09-02,10.50,10.72,10.36,10.61,2011500
```

也兼容 `日期/开盘/最高/最低/收盘/成交量` 等中文表头。默认按 `<state-dir>/bars/<code>.csv` 查找：

```bash
python -m src.quant_lab --input data/quant_lab/bars/600519.csv --code 600519
python -m src.quant_lab --code 600519 --apply-weights
python -m src.quant_lab --input data/quant_lab/bars/600519.csv --forecast-only
python -m src.quant_lab --input bars.csv --max-steps 120 --no-report
```

常用参数：

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `--min-history` | 60 | 每次预测至少需要的历史日线（最低 30） |
| `--max-steps` | 全部 | 只验证最近 N 个交易日 |
| `--learning-rate` | 0.35 | 权重步进学习率（0~1） |
| `--apply-weights` | 关闭 | 把本轮提案写入权重状态文件；默认只打印提案 |
| `--forecast-only` | 关闭 | 只输出下一交易日预测 |
| `--state-dir` | `data/quant_lab` | 日线与权重状态目录，可用 `QUANT_LAB_STATE_DIR` 覆盖 |
| `--out-dir` | `reports` | JSON / HTML 输出目录 |

## 强度打分模型

四维均为 0~100 分，冷启动权重为趋势 0.35、动量 0.30、量能 0.20、波动质量 0.15：

- **趋势**：收盘价相对 MA20、MA5/MA10/MA20 排列、MA20 三日内斜率、MACD 柱与 DIF/DEA 位置；
- **动量**：RSI(14) 偏离 50 的程度、近 5 日收益、MACD 柱变化；
- **量能**：当日量 / 前 5 日均量、是否站上 20 日均量；无成交量数据时恒为中性 50，不伪造；
- **波动质量**：ATR% 相对 2.5% 基准的偏离、布林带过宽/过窄的惩罚。

总分 = Σ(维度分 × 权重)，档位为强势 ≥80、偏强 ≥65、中性 ≥45、偏弱 ≥30、其余弱势。

## 反馈校准规则

滚动前推中，每日只用当时可见数据预测，次日真实行情用于校验。每个维度计算：

- 方向命中率：维度分 > 50 看多、< 50 看空（与 50 的距离小于 5 视为无观点），与次日收益方向比对；
- 秩相关 IC：维度分与次日收益的 Spearman 相关，衡量排序单调性。

权重更新固定为「先由证据确定目标，再指数逼近」：

```text
edge     = 2 × (命中率 - 0.5)
evidence = 0.7 × edge + 0.3 × IC
gain     = clip(evidence × 0.6, -0.6, +0.6)
target   = normalize(DEFAULT_WEIGHTS × (1 + gain))
w_next   = normalize((1 - learning_rate) × w_now + learning_rate × target)
```

目标权重只由证据与先验决定，不依赖当前权重，因此重复迭代等价于
`w_{n+1} = (1-lr)w_n + lr·target`，必然几何收敛；学习率只控制单轮步长，不改变长期落点。
约束：单维权重限制在 `[0.05, 0.60]`，四维归一为 1；单维方向样本少于 20 条时该维 `gain = 0`；
所有维度都不足时不提案，`before == after`。权重写入 `data/quant_lab/strength_weights.json`，
保留最近 20 次变更历史，文件损坏或缺失时逐项回退默认值，不阻断运行。

## 输出

- JSON：完整预测记录、偏差明细、汇总指标、权重提案与下一交易日预测；
- HTML：汇总卡片（MAPE、收盘 1% 命中、方向命中、定级分布、朴素基线对比）、权重迭代表、
  最近 20 条验证明细。

朴素基线为「次日 OHLC = 当日 OHLC」。**若预测 MAPE 不优于朴素基线，说明该标的当前不具备可预测性，
不应据此放大仓位**——这是工具链的策略验证意义，而不是需要隐藏的结果。

## 真实数据收敛性验证

```bash
python scripts/run_quant_lab_convergence.py --max-steps 300 --rounds 15 --folds 4
python scripts/run_quant_lab_convergence.py --refresh --codes 600519,300750
```

脚本用仓库既有数据源抓取真实日线并缓存到 `data/quant_lab/bars/`，然后：

1. 对每只标的跑滚动前推，产出「维度分 → 次日收益」样本；
2. 在同一批样本上分别以 0.15 / 0.35 / 0.7 学习率反复更新，检查三者是否收敛到同一目标权重、
   需要多少轮达到 `max|Δw| < tolerance`；
3. 按时间切 4 折，只用较早的折训练权重，在紧邻的折上比较「默认权重 vs 训练权重」的强度 IC、
   头尾 20% 收益差与方向命中率。

输出 JSON 与 HTML 到 `reports/quant_lab_convergence/`，最终权重写到该目录下的 `state/`，
**不会覆盖线上** `data/quant_lab/strength_weights.json`。

需要注意：收敛性验证的是「更新规则是否稳定」，不是「模型是否有效」。若分维度命中率接近 50%、
IC 接近 0，样本外训练权重与默认权重几乎没有差异，正确结论是**当前四维信号没有稳定增量**，
而不是继续调参。

## 边界与风险

- 仅使用历史 OHLCV 与技术指标，不含公告、资金流、基本面与新闻，不能替代完整分析链路；
- 涨跌停口径来自 `build_ohlc_forecast` 的 `price_limit_pct`，默认由标的代码推断；ST、科创板、北交所
  等特殊规则仍以该函数既有逻辑为准；
- 权重迭代采用「证据定目标 + 指数逼近」，数学上保证收敛，但收敛的是**目标权重**，不代表目标权重
  在样本外一定有效；必须结合滚动前推与朴素基线判断，不要用单日结果下结论；
- 报告与权重文件默认写入运行目录，不自动上传、不进入 git 跟踪范围。

## 回滚

删除 `src/quant_lab/`、`tests/test_quant_lab.py`、本文档及 CHANGELOG 对应条目即可；
若已写入权重状态，删除 `data/quant_lab/strength_weights.json` 会回落到默认权重。
