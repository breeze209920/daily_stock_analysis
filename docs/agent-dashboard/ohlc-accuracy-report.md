# OHLC 四价预测准确率验证报告

> 生成时间：2026-10-26 · 数据源：`data/kronos_next_day_ledger.db`（Kronos 次日预测台账）· 统计接口：`GET /api/v1/dashboard/ohlc-accuracy`

## 1. 结论先行

| 项目 | 结果 | 说明 |
|---|---|---|
| 台账记录数 | 93 条 | `as_of_date` 覆盖 2026-10-08 ~ 2026-10-15 |
| 已完成偏差核对 | 0 条 | 目标交易日尚未收盘 / 仓库未回补真实日线，`verified=0` |
| 四价物理自洽 | 100% 通过 | 入库时 `model_raw_physical_invalid=0`、`model_raw_limit_clipped=0` |
| 收盘 MAPE / 命中率 / 方向 / 区间覆盖 | 暂无 | 无已核对样本，统计口径按设计返回空值，不做任何推算或估算填充 |

**因此本报告当前只能给出「校验机制已接通、样本尚未形成」的结论，不宣称任何准确率数字。**
待目标交易日收盘、台账完成真实 OHLC 回填（默认 18:40 后自动执行）后，用第 5 节命令重跑即可得到真实指标。

## 2. 偏差校验机制

校验实现位于 `src/services/kronos/next_day_ledger.py`，闭环如下：

1. **留存在先**：预测写入即落库，`UNIQUE(stock_code, target_date)` + `INSERT OR IGNORE`，同一标的同一目标日只保留首条，重算不覆盖历史凭证。
2. **基准统一**：核对基准优先取面板四价（`base_*` / `base_source=panel`），无面板档才退回该行自身留存口径；保证「大屏显示的四价」与「统计用的四价」同源。
3. **真实值回填**：目标日收盘后从本地仓库 `data/warehouse.duckdb` 回补 `actual_open/high/low/close`；仓库缺 bar 时，仅在「目标日 = 最近一个已收盘交易日」时启用行情快照兜底，更早日期宁可留白。
4. **逐字段偏离**：`dev_*_pct = (预测 − 实际) / 实际 × 100`，并标记偏离最大的字段。
5. **定级**：以收盘价相对偏离绝对值分四档 —— 精准 ≤ 1.0%、标准 ≤ 2.5%、偏离 ≤ 5.0%、错误 > 5.0% 或方向反转；阈值可用 `KRONOS_NEXT_DAY_GRADE_*_PCT` 调整。
6. **聚合指标**（`stats()` 输出，前端四价面板与 `/dashboard/ohlc-accuracy` 直接消费）：
   - `mape_mean_pct` / `mape_median_pct`：收盘相对偏差的均值 / 中位数
   - `hit_rate_pct`：落在 ±1% 内的样本占比
   - `direction_hit_rate_pct`：涨跌方向一致的样本占比
   - `range_coverage_pct`：真实最高/最低同时落入预测区间的样本占比
   - `anchor_mape_mean_pct`：以「锚点收盘不变」为基准的对照 MAPE
   - `grades`：精准 / 标准 / 偏离 / 错误四档计数

## 3. 本期 OHLC 预测逻辑迭代点

后端 `src/services/ohlc_forecast.py`（`GET /api/v1/dashboard/ohlc-forecast/{code}`）：

- **推理研判注入**：读取全局研判评分（0~100）、动作、周线趋势，换算为 `totalTiltPct` 叠加到基准漂移上，避免四价与研判结论各说各话。
- **振幅基准**：近 20 日 ATR% 作为日振幅锚，叠加 5 日动量与缺口/影线修正，而非固定百分比。
- **大盘指数锚**：A 股个股额外读取上证指数（`SH000001`）日线，把指数 ATR% 与 5 日动量按 `MARKET_ANCHOR_WEIGHT=0.35` 混入个股口径，避免个股噪声让区间宽度完全脱离大盘；响应新增 `market` 字段（`available/code/asOf/changePct/momentumPct/atrPct/weight`）。指数取数失败、指数自身或港股 / 美股标的时完全回退个股口径。
- **涨跌停约束**：按市场（A 股主板 / 创业板 / 科创板 / 港股 / 美股）取涨跌停幅度，四价裁剪到合法区间。
- **物理自洽校验**：`high ≥ max(open, close)`、`low ≤ min(open, close)`、`high ≥ low`、四价均 > 0；不通过时在响应里返回 `valid=false` 与具体 `issues`，由面板显式提示，不静默改写。
- **偏差反馈**：响应内附 `deviation`（近 30 天台账统计），使「预测值」与「历史兑现情况」在同一面板可见。

## 4. 验证执行建议

| 阶段 | 动作 | 期望 |
|---|---|---|
| 当日盘后 18:40 | 自动回测流水线回填目标日真实 OHLC | `actual_*` 非空，`grade` 落档 |
| 连续 30 个自然日 | 积累样本 | `verified` 达到可统计规模（建议 ≥ 200） |
| 样本达标后 | 统计 `stats --days 30` | 得到真实 MAPE / 命中率 / 区间覆盖 |
| 季度复核 | 对照 `anchor_mape_mean_pct` | 确认模型相对「锚点不变」有增益 |

## 5. 复现命令

```bash
# 近 30 天统计（JSON，含逐字段样本量与定级）
python -m src.services.kronos.next_day_ledger stats --days 30

# 查看指定标的的留存记录
python -m src.services.kronos.next_day_ledger list --code 600519

# 手动触发回测（覆盖收盘后自动窗口）
python -m src.services.kronos.next_day_ledger backtest

# 导出近 30 天台账
python -m src.services.kronos.next_day_ledger export --days 30
```

## 6. 不确定性声明

- 本报告的全部数字均来自本地台账实时查询，未做外推、未使用历史离线回测数字替代当前样本。
- 台账当前仅 93 条且 `as_of_date` 不连续（本地环境未持续运行全市场预测），不足以支撑任何精度结论。
- 预测结果受数据源可用性、停牌/涨跌停、除权除息影响；四价预测是研究辅助，不构成投资建议。
