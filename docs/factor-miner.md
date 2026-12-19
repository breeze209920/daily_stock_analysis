# 因子自动挖掘流水线（factor_miner）

> 性质：研究型、纯只读、零生产写入。2026-12-18 新增，独立文件，不改动任何既有模块。
> 目的：把仓库里"器官齐全但彼此孤立"的三块能力接成一条可复用流水线。

## 1. 为什么需要它

系统已具备三块高质量能力，但从未被串在一起：

| 已有能力 | 现状 | 缺口 |
|---|---|---|
| `FactorLibrary` + `alpha101_factors` | 注册 30+ 个横截面因子 | 没人系统评估它们在本系统数据上的预测力 |
| `factor_evaluation` | 成熟的 IC/RankIC/分层回测/单调性评估 | 仅被 `auto_factor` 测试调用，从未作用于因子全集 |
| `predictive_selection` 的切分纪律 | 时间切分、剔除最强日等防过拟合方法 | 只服务单一评分，未用于因子筛选 |

`factor_miner` 把三者接成一条神经：**对因子全集逐个计算 → IC/RankIC 评估 → 按预测力排序 →
训练/验证切分验证稳定性 → 诚实标注可用/不可用**，产出可审计的"因子有效性榜"。

这就是"器官齐全、神经未接通"里缺的那根神经。它不造新因子、不改评分、不碰生产权重。

## 2. 设计红线

- **纯计算、零 I/O**：只消费注入的 `panels_by_code`，不取数、不落库、不写文件、不注册路由。
- **不改生产**：不 import `save_weights`、无 apply 入口、不碰 `strength_weights.json`、
  不改决策信号 `score`/`action`；产出仅供研究与人工审阅。
- **诚实降级**：单因子计算/评估异常一律跳过并记录原因，绝不臆造 IC；空输入返回空榜。
- **防过拟合**：默认支持 `split_date` 训练/验证切分，只有方向一致且达阈值的因子判 `usable`；
  训练段与验证段 RankIC 反号的因子即使均值高也不采纳。
- **方向对齐**：`direction=asc` 因子正 RankIC 有效，`desc` 因子取负号对齐，
  统一为 `aligned_rank_ic > 0` 表示"按声明方向有效"，可跨方向同尺度比较。

## 3. 用法

```python
from src.quant_lab.factor_miner import mine_factors, top_factors

# panels_by_code: {code -> DataFrame}，index=trade_date，列含 open/high/low/close/vol/amount
report = mine_factors(
    panels_by_code,
    periods=(1, 5),             # 前瞻收益周期（交易日）
    min_ic=0.02,                # RankIC 绝对值阈值
    min_periods=20,             # 最少有效截面期数
    min_cross_section=5,        # 单截面最少股票数
    split_date="2026-09-01",    # 训练/验证切分；空字符串则不切分
)
print(report.summary())         # 只读汇总，含 readonly / production_weights_untouched 标志
board = top_factors(report, top_k=10, usable_only=True)
```

`split_date` 为空时，所有达阈值因子标 `stable=True`（无切分即无稳定性证据）；
显式切分后仅方向一致者标 `usable`，用于更严格的筛选。

## 4. 真实数据实测（20 只 A 股 / 138 交易日 / 2026-06 起）

**无切分**：21 个日线因子全部评估，42 条（21×2 周期）记录入榜。Top 因子：

| 因子 | 周期 | RankIC | t | 说明 |
|---|---|---|---|---|
| volatility_60d (desc) | 5d | -0.2036 | -4.62 | 低波动跑赢，方向对齐后有效 |
| volatility_20d (desc) | 5d | -0.1611 | -4.56 | 同上 |
| alpha026 (asc) | 5d | +0.0970 | +4.37 | 量价排名相关极值 |
| momentum_60d (asc) | 1d | +0.0771 | +2.01 | 分层单调 |

**加切分（2026-09-01）**：42 条入榜 → 仅 9 条通过训练/验证方向一致性判 `usable`；
`alpha012` p5 训练 RankIC +0.0945、验证仅 +0.0006，被切分纪律挡在门外——
证明护栏不是摆设，能过滤"看起来强但验证段失效"的伪因子。

## 5. 边界与后续

- 仅评估 `data_source=daily` 因子；`daily_basic`/`fina` 因子需注入额外字段，本模块未取数。
- 前瞻收益用 `shift(-period)` 构造，**仅事后评估**，与 `factor_evaluation` 边界声明一致，
  不得作为交易信号或回测权益曲线输入。
- 样本为 20 只大盘蓝筹、138 日，结论受样本限制；规模化为全市场需先解决取数与性能。
- 本模块是"发现有效因子"的地基，不自动改任何生产权重；是否把因子榜接入评分属治理决策，需单独授权。

## 6. 验证

- 单测 `tests/test_factor_miner.py` 18 例全过（数据契约/方向对齐/诚实降级/防过拟合/榜单/只读护栏/确定性）。
- `py_compile` 通过；未改任何既有文件，未 commit/push。
