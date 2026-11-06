# 分钟级动态预测与执行系统 · 量化标准

> 版本：v1.10（2026-08-15）
> 模块：`src/services/quant/stock_history_pattern_engine.py`（历史K线画像引擎，主预测源）+ `src/services/quant/intraday_quant_engine.py`（规则引擎，基线/兜底）+ `src/services/intraday_execution_service.py`（执行服务）+ `src/services/intraday_verification_service.py`（台账回放验证）
> 定位：解决「操盘执行与实时盯盘动态」短板——**以个股自身历史K线数据为预测主依据**（当前K线技术状态 → 匹配该股历史上相似形态 → 统计其后真实走势），规则评分作基线、台账回放作兜底验证，把「何时下手、何时离场」的分钟级动态预测与执行纪律标准化。

## 一、目标与边界（诚实口径）

| 项 | 说明 |
|---|---|
| 预测粒度 | 当前数据层为 1m/5m K线 + 实时行情轮询，执行粒度默认 **1m 轮询 60s，预测未来 5 根K线（≈5 分钟）方向** |
| 秒级（1~30s） | 需要 tick 级行情推送（Pytdx Level-1 / 券商 API / L2 快照）。系统已把「K线粒度」与「轮询间隔」参数化（`INTRADAY_KLINE_INTERVAL` / `INTRADAY_POLL_INTERVAL_SECONDS`），换数据源即可收紧到秒级，无需改引擎 |
| 预测性质 | 历史经验统计（KNN 相似形态）+ 确定性规则融合。`probability_up` 为模型置信度映射，**非实测胜率**；须由盘中台账回放（见 §七）持续校准 |
| 适用市场 | A 股为主（T+1：入场信号仅提示，卖出纪律对持仓/T仓生效）；不依赖市场涨跌停制度，可扩展至港股/美股 |

## 二、历史K线画像引擎（主预测源）

`stock_history_pattern_engine.py`：**不预设大盘观点，只用个股自身历史K线**。把当前K线技术状态与「该股历史上相似状态」匹配，统计相似状态之后的真实走势（未来 N 根K线），得到经验概率 / 期望收益 / 收益分布。

- **尺度不变特征（15 维）**：动量（mom1/3/5/10）、均线偏离（bias_ma5/10/20）、量比（vol_ratio）、RSI6、ATR% 波动率、20 周期区间位置 pos_20、K线实体/上下影线比例——全部为比值/位置类，跨个股、跨价位可比；
- **相似形态匹配**：最后一根K线特征向量 → 在该股历史库中找 top-K（默认 20）最相似时刻 → 聚合其后 horizon 根K线收益（上涨概率 prob_up / 平均收益 / 中位 / P25/P75 / 最差最好）；
- **防未来函数**：样本的未来窗口必须完全落在查询时刻之前（t+horizon ≤ T），绝不用查询时刻之后的数据充当样本未来；查询点附近最近 N=10 根不参与匹配（避免自相关偏置）；
- **样本门槛**：预热 30 根、最少 8 个样本；单边趋势/横盘等特征趋同序列仍可匹配（RSI 等特征已做除零兜底）；
- **兜底路径**：样本不足 / 查询特征缺失 / 证据方向弱（|prob−0.5|<6%）→ `fallback=True`，交规则基线接盘（台账持续验证）。

**融合口径（`blend`）**：规则分始终作基线；历史证据强时做**有界调整 ±10 分**（按样本量 ramp 缩放），并重映射动作/特征归因、`probability_up` 取「规则置信度 × 0.5 + 历史经验概率 × 0.5」；证据弱时 `applied=False` 原样保留规则分。

## 三、规则引擎 · 多维特征与量化标准

输入：1m/5m OHLCV（`date/open/high/low/close/volume`，可选 `turnover`），每根K线实时计算（规则分作为基线，权重经台账校准）：

| 维度 | 特征 | 量化标准 |
|---|---|---|
| K线形态 | 大阳/大阴线、锤头线、射击之星、十字星、看涨/看跌吞没、三连阳/三连阴 | 大K线实体 ≥ `INTRADAY_BIG_BAR_PCT`（默认 0.3%）；影线长于实体 2 倍判锤头/射击；吞没按双K实体覆盖判定 |
| 技术指标 | EMA5/10/20、RSI(6,Wilder)、MACD(12,26,9)、布林 %B、ATR(14) | 站上/跌破 EMA20 ±8；MACD 柱方向 ±6、金叉/死叉 ±5；**5m 柱加速反转**：加速 −3（动能耗尽）、减速 +3（收敛反弹，`INTRADAY_MACD_ACCEL_REVERSED`）；RSI ≤30 且反弹 +8、RSI ≥70 −8，**50-60 档叠加超买则压至 48**（`INTRADAY_RSI_SUPPRESS_OVB`）；ATR 用于止损/目标锚定 |
| 量能 | 量比（当根/前5根均量）、量能趋势、放量滞涨 | 放量上攻 ≥1.8 倍 +10；放量下跌 ≥1.8 倍 −10；缩量回调 ≤0.7 倍 +5；放量滞涨（量比≥1.8 且 |涨跌|<0.05%）−6 |
| 换手率 | 当根换手率 Z-score（20 根窗口） | 换手骤增(>1.5σ)配合下跌 −4；配合上涨 +3；**换手×量比交叉（四条铁律）**见 §10.30 |
| VWAP | 当日 VWAP、偏离率 | 价格位于 VWAP 上方 +5 / 下方 −5；向上偏离 >1.5% −6（防追高）；深度偏离下方 +4（观察承接） |
| 动量 | 1/3/5 根K线涨跌幅 | 三档同向 +6/−6（动量一致性） |
| 情绪高潮 | 3 根急涨、RSI 超买、VWAP 高偏离、%B>0.95 | ≥2 旗标且强买分 → 强买降级观望（封顶 62 分）；≥3 旗标 −10 转防御（防追高核心） |

## 四、评分与动作映射

```
score ∈ [0,100]，50 为中性，规则加减分全量写入 features（可解释归因）
≥80 strong_buy | 66-79 buy | 52-65 hold(偏多) | 48-51 hold(中性)
35-47 watch(偏空) | 25-34 sell | <25 strong_sell
```

硬门槛（优先级高于分数）：
- 入场类（strong_buy/buy）要求 `RR ≥ INTRADAY_RR_THRESHOLD`（默认 1.5），不足降级 hold；
- 入场类额外要求 `score ≥ INTRADAY_ENTRY_MIN_SCORE`（默认 70，阶段二归因：60-70 档 5m 实际 37.7% 弱看多负期望），不足不产出入场信号；
- 空头类（sell/strong_sell）同样要求 RR≥1.5，不足降级 watch；
- 情绪高潮旗标 ≥2 时强买分封顶 62（不再触发 strong_buy）；
- 止损位 = `max(close − 1.5×ATR, 近10根最低价 − 0.3×ATR)`；目标位 = `close + 2.5×ATR`。

## 五、执行纪律（操盘执行标准化）

| 信号 | 触发条件 | 默认参数 |
|---|---|---|
| `entry_buy` | 引擎 strong_buy/buy + RR≥1.5 + 未持仓 + 时间 ≤ 入场截止 | 买入区间 `[现价, 现价×(1+0.3%)]`；止损 −1.5%；目标 +1.5% |
| `exit_take_profit` | 持仓且现价 ≥ 目标位（成本×(1+止盈%)，或引擎结构目标更优） | `INTRADAY_TAKE_PROFIT_PCT=1.5` |
| `exit_stop` | 持仓且现价 ≤ 止损位（成本×(1−止损%)，结构止损更近则用结构止损） | `INTRADAY_STOP_PCT=1.5` |
| `exit_signal` | 持仓且引擎转空（sell/strong_sell） | — |
| `reduce` | 持仓且引擎偏空（watch） | — |

时段纪律（A 股）：
- 盘中窗口：09:30-11:30 / 13:00-15:00（`INTRADAY_MONITOR_DEADLINE=14:59` 前止损/止盈仍触发）；
- 新开仓截止 14:50（尾盘纪律，`INTRADAY_ENTRY_DEADLINE`）；
- 同日同标的同类型信号落库去重（唯一键 `code+signal_type+trade_date`），进程内冷却默认 300s，单日单标的信号上限 8 条；
- 推送路由 `route_type=intraday`，文本含现价/引擎分/置信度/买卖区间/止损/目标/形态归因 + 「分钟画像 / 日线画像」历史证据摘要，并附"不构成投资建议"声明。

## 六、风险控制

1. **盈亏比门槛优先**：RR<1.5 一律不出入场信号；
2. **防追高三重拦截**：VWAP 偏离>1.5% 扣分、情绪高潮旗标降级、急涨(3根>1.2%)+超买不触发强买；
3. **止损硬纪律**：触及即触发离场信号，不依赖人工判断；结构止损（近10根低点/ATR）优于固定比例时自动采用；
4. **历史证据有界融合**：规则分调整封顶 ±10 分，样本不足/证据弱自动兜底，避免单条历史相似形态过度外推；
5. **盯盘池收敛**：默认仅锁仓 + 显式 `INTRADAY_WATCH_CODES`，避免全市场高频轮询被数据源限流；
6. **降级路径**：分钟数据/实时行情单标的失败仅跳过该标的；历史画像失败仅回落规则分；交易日历失败按交易日 fail-open。

## 七、命中验证口径（台账兜底，持续校准）

`intraday_verification_service.py` 按 1m/5m 粒度 walk-forward 回放，**回放预测与盯盘生产路径同口径**（规则分 + 历史画像融合，`_predict()` 与执行服务 `_apply_history_evidence()` 共用 `StockHistoryPatternEngine`）：

- **样本定义**：`(code, signal_type, trade_date, 触发时间)`；方向命中 = 未来 `horizon_bars` 根K线真实收盘方向与 `bias` 一致，幅度按 `expected_move_pct` 判定；
- **分桶校准**：按评分档（80+ / 66-79 / 52-65 / 35-47 / <35）统计实际上涨概率与平均收益，检验「高分更准」单调性；
- **阈值再校准**：台账建议（如 RSI/量比/climax/历史画像参数）机器可读输出后，经 `--apply` 原子写入状态文件回滚（复用 `weight_calibration_service` 口径）；
- **达标基线**：方向命中率目标 ≥60%（分钟级），未达标前 `probability_up` 仅作展示，不进入仓位计算。

台账落地明细：
- **回放口径**：对盯盘池（锁仓 + `INTRADAY_EVAL_CODES`）最近 `INTRADAY_EVAL_LOOKBACK_DAYS`（默认10）天分钟K线做 walk-forward 回放——每个评估点只用 t 时刻及之前数据预测，对照 t+1..t+horizon 真实收益，无未来函数；预热 30 根、每只股票采样上限 500 点（等距抽样控制耗时）。
- **台账**：`intraday_eval_records` 表，`(code, record_date, horizon_bars, kline_interval)` 唯一键，记录方向命中率 / 平均收益 / 胜率 / 评分分桶校准（strong_buy 80+ … strong_sell <25）/ 动作类统计。
- **调度**：交易日收盘后窗口（默认 15:05-23:59）自动生成，`INTRADAY_EVAL_ENABLED=true` 启用（`api/app.py` 已接入，同日去重）。
- **汇总与再校准**：`--weekly` 按自然周池化输出；`recalibration_advice()` 检测「80+ 档上涨概率低于 66-79 档」的过度自信并给出机器可读建议（落地走人工/后续自动路径）。
- **CLI**：`python -m src.services.intraday_verification_service 600519 000001` / `--weekly`。

## 七之二、开盘后预测偏差校验与二次推演（09:55）

实现：`src/services/prediction_deviation_guard.py`，落库 `data/prediction_deviation_guard.db`。

**为什么单列这一层**：`next_day_ledger` 的固定四价是收盘后生成、当日不再变化的；`prediction_verification_service` / `prediction_drift_alert_service` 都在**收盘后**才验证，无法阻止当天继续用一组已经失真的价位交易。本层在**开盘 25 分钟（09:55）**做一次盘中硬校验，并对失真的标的重算当日剩余时段四价。

| 环节 | 口径 |
|---|---|
| 校验时间 | 交易日 09:55-14:50；09:55 为主触发（`--schedule` 与 Web/API 模式均注册 `prediction_deviation_guard_fixed`，时间取 `trigger_time_label()`），进程重启可在窗口内由 60s 轮询补跑，当日只跑一次（`guard_meta.last_run_date`）；两条触发通道共用 `run_if_due()` 的进程内非阻塞锁，后到的一轮返回 `already_running`，不会重复推送 |
| 校验标的 | `PREDICTION_DEVIATION_GUARD_CODES`（显式覆盖）> **登录用户：各自「T+0 实时监控矩阵」（Web 端 `t0Watchlist`，API 端 `GET /api/v1/platform/watchlist` 持久化记录，仅 `level=watch`）** > 锁仓(active) + `INTRADAY_WATCH_CODES` > 今日有可用固定预测的标的；单轮上限 `PREDICTION_DEVIATION_GUARD_MAX_CODES`（默认 100） |
| 用户隔离 | 后台调度遍历活跃平台用户（上限 `MAX_SCHEDULE_USERS=200`），逐户 `bind_user_data_scope` 执行，告警按 `user_id` 隔离；单用户失败只记 `user_scope_error`，不影响其他用户；无用户上下文（CLI/单用户部署）退回全局盯盘池 |
| 对照字段 | 实际开/高/低/现价 vs 固定预测开/高/低/收；`prev_close` 优先取行情，缺失回退预测锚点 |
| 触发阈值 | 开盘 `OPEN_PCT=1.0%`、现价 vs 预测收盘 `CLOSE_PCT=1.5%`、高低点突破 `RANGE_PCT=0.0%`、方向反向 `REVERSAL_PCT=0.8%` |
| 严重级别 | `warn`：任一字段超阈值；`critical`：最大偏差 ≥ `CLOSE_PCT × CRITICAL_MULT`、方向反向且收盘偏差 ≥ `CLOSE_PCT`、高低点与收盘同时失效、**实际触及跌停但预测收盘高于跌停价 1%**、或前序交易日已连续跌停且当日再次跌停 |
| 二次推演维度 | 已实现振幅/√进度外推（主）+ 量比热度修正（放量 ×1.15 / 缩量 ×0.85）+ 主力净流入占比偏移（`ratio × 0.05`，夹 ±0.5%）+ 分钟K VWAP 兜底 |
| 输出 | 当日四价（open=真实开盘）+ 至 15:00 的剩余检查点序列 `remaining[{time,open,high,low,close}]`；全部受当日涨跌停物理边界钳制 |
| 交易联动 | `active_alert_for(code)` 供 `IntradayExecutionService` 读取：`critical` → 当日禁止新开仓；`warn` → 入场理由附注「预测偏差预警」 |
| 通知 | `route_type=alert`；落库幂等（`UNIQUE(trade_date, stock_code, user_id)`），严重级别升级时重置 `notified` 并再次推送 |
| 接口 | `GET /api/v1/intraday/deviation-guard/state`、`GET .../alerts?codes=`（缺省=当前用户全部告警，空 `codes` 返回空）、`POST .../run?codes=&notify=&force=`（缺省=当前用户 T+0 监控矩阵） |
| 面板 | 中控台 TAB「分钟预测」，`IntradayWatchPanel` 下方 `PredictionDeviationGuardPanel.tsx`：固定任务 `HH:MM` 与今日「已执行/待执行」、核检范围（「我的 T+0 监控 N 只」/「默认盯盘池」）、校验开关与窗口、严重与预警计数、固定预测 vs 实际盘口四价、偏差 chips、触发原因、二次推演剩余时段 OHLC 表、「立即校验」；时间取自 `status().trigger_time`，不可见时不请求 |
| CLI | `python -m src.services.prediction_deviation_guard --run` / `--alerts`；真实盘口联调 `python scripts/e2e_prediction_deviation_guard.py [--codes ...] [--secondary-all] [--run-guard]`（退出码 0/1/2） |

**诚实边界**：二次推演只对触发告警的标的额外拉取分钟K与资金流（避免全池高频取数）；资金流不可用时偏移记 0 并在 `capital_flow.status` 标注，不做臆造；非交易日、无当日固定预测、行情日期不一致均直接跳过并记 `skipped_items`。T+0 监控矩阵仅取平台已持久化的 `level=watch` 记录：未登录/未同步的本地列表不会进入后台自动核检，可在面板「立即校验」时按当前本地矩阵即时补跑。

## 八、环境变量速查

见 `.env.example`「分钟级动态预测执行系统」区块；关键项：`INTRADAY_EXECUTION_ENABLED`、`INTRADAY_POLL_INTERVAL_SECONDS`、`INTRADAY_KLINE_INTERVAL`、`INTRADAY_HORIZON_BARS`、`INTRADAY_WATCH_CODES`、`INTRADAY_STOP_PCT`、`INTRADAY_TAKE_PROFIT_PCT`、`INTRADAY_SIGNAL_COOLDOWN_SECONDS`、`INTRADAY_MAX_SIGNALS_PER_DAY`、`INTRADAY_ENTRY_DEADLINE`、`INTRADAY_MONITOR_DEADLINE`、`INTRADAY_ENTRY_MIN_SCORE=70`、`INTRADAY_RSI_SUPPRESS_OVB`、`INTRADAY_MACD_ACCEL_REVERSED`、`INTRADAY_VOL_UP_SCORE=5`（放量上攻加分，原 10，归因下调可回退）及全部引擎阈值。

历史画像引擎（`HISTORY_PATTERN_*`，全部可选、有默认值）：`HISTORY_PATTERN_TOP_K=20`（相似样本数）、`HISTORY_PATTERN_MIN_SAMPLES=8`（最少样本）、`HISTORY_PATTERN_WARMUP=30`（特征预热）、`HISTORY_PATTERN_EXCLUDE_RECENT=10`（查询点附近排除数）、`HISTORY_PATTERN_WEAK_GAP=0.06`（证据方向弱阈值）、`HISTORY_PATTERN_MAX_SCORE_DELTA=10`（规则分最大调整幅度）。

## 九、调度接入

- 定时任务模式（`main.py`）：`INTRADAY_EXECUTION_ENABLED=true` 时注册 `intraday_execution_monitor` 后台任务；
- 服务模式（`api/app.py`）：`IntradayExecutionService.is_enabled()` 时启动 `start_background_scheduler()` 守护线程；
- 偏差校验（独立于执行开关）：`PREDICTION_DEVIATION_GUARD_ENABLED`（默认 true）时，`main.py --schedule` 同时注册两个入口——① `additional_daily_tasks` 固定每日任务 `prediction_deviation_guard_fixed`，时间由 `PREDICTION_DEVIATION_GUARD_TIME`（默认 `09:55`）决定；② 60s 轮询 `prediction_deviation_guard`，只在固定任务被错过（进程重启、正好不在线）时补跑；两条入口进同一 runner，进程内锁 + `guard_meta.last_run_date` 保证当日只推一次。`api/app.py` 在服务模式下启动守护线程（60s 轮询）；`POST /api/v1/intraday/deviation-guard/run?force=true` 可手动补跑；
- 手动执行：`python -c "from src.services.intraday_execution_service import run_intraday_execution_once; print(run_intraday_execution_once())"`。

## 九之二、产品接线（面板与接口）

- **数据源要求（上线前必查）**：本引擎吃 1m/5m K线，而能取分钟K的三个源
  （Efinance / Pytdx / Baostock）在本机房被结构性禁用，因此**分钟K来自 `AkshareFetcher`**
  新增的东财 `klt` 路径（见 `data_provider/akshare_fetcher.py` 的 `EASTMONEY_MINUTE_ENDPOINT`）。
  **东财被机房结构性拒绝时自动走新浪兜底**（`SINA_MINUTE_ENDPOINT`，具名 JSON 字段、
  `AKSHARE_MINUTE_PRIMARY_COOLDOWN_SECONDS` 默认 300s 内不再重试主源）——线上实测东财
  `push2his` 0.2s 内即 `RemoteDisconnected`，只有东财一条路时分钟级预测会长时间停在「数据不足」。
  分钟级取数健康度与日线熔断器**隔离**（`_minute_source_health`），日线失败不会连带跳过分钟源，反之亦然。
  自检：`python -c "from data_provider.base import DataFetcherManager; print(DataFetcherManager().get_minute_data('600519',1,'1m')[1])"`
  应打印 `AkshareFetcher` 且行数 > 0；为 0 就说明这条线没有输入（引擎只会给“数据不足”）。
  另注：「该源不支持分钟」必须原样抛 `NotImplementedError`（`BaseFetcher.get_minute_data` 已修），
  否则分钟轮询会持续给日线源熔断器喂失败。

- **接口**：`GET /api/v1/intraday/watch`（盯盘快照 + 运行状态 + 今日信号，只读）、
  `GET /api/v1/intraday/signals?days=&limit=`（信号台账）。实现见 `api/v1/endpoints/intraday.py`；
- **面板**：中控台 TAB「分钟预测」（`IntradayWatchPanel.tsx`）——市场环境/情绪、个股分钟级预测、
  入场门槛与建议仓位、今日执行信号、运行状态（轮次/用时/异常）；
- **偏差校验面板**：同一 TAB 下半部分（`PredictionDeviationGuardPanel.tsx`）——校验开关与 09:55-14:50 窗口、
  当日严重/预警计数、固定预测四价 vs 实际盘口四价与偏差 chips、触发原因与跌停/反向/前序跌停标签、
  二次推演剩余时段 OHLC 表；「立即校验」走 `POST .../run?force=true`（默认 `notify=false`，不重复推送），
  60s 自动刷新，`visible=false` 时不发请求；
- **省数（为什么可以放心轮询）**：
  ① 只读快照带 TTL 缓存（盘中 `INTRADAY_SNAPSHOT_TTL_SECONDS=15`，非交易时段 `..._CLOSED_SECONDS=300`）
     并按 codes 单飞，并发请求只算一次；
  ② 个股行优先复用引擎圈（`run_once`）刚写下的观测（`INTRADAY_OBSERVATION_TTL_SECONDS=180`），
     **面板展示与信号依据同源**，且不为展示重复抓分钟K/行情；观测过期才回落实时计算；
  ③ 接口不产生信号、不落库、不推送；通知只由盘中调度线程发出；
  ④ 跨休市段自动比对：非交易时段把当前快照（或上一段收盘的引擎观测）记成基线，交易时段逐行比对——
     评分变动 ≥20 分（`PRE_OPEN_FLIP_SCORE`）或买入/卖出方向桶反转时，在个股「说明」列提示
     「⚠ 较盘前/午间快照（11:29）翻转：评分 86→19（强烈买入→强烈卖出），请勿按旧快照执行」，
     并附 `entry.pre_open_flip`（`from_score`/`to_score`/`from_action`/`to_action`/`captured_at`）；
     基线超过 6 小时（隔夜）自动弃用，避免拿陈旧数据对比；
- **可观测**：`status` 返回累计轮次 / 最近一轮时间与用时（ms）/ 覆盖只数 / 信号数 / 最近异常，
  面板与运维据此确认「这条线到底有没有在跑」（此前失效方式是静默不启用）。
  调度线程与 `/api/v1/intraday/watch` 端点必须共用 `get_shared_service()` 单例，否则面板读到的
  `cycles` 永远是 0、观测也永远为空（调度算完的行看不见），表现为「引擎已完成 0 轮」。

## 十、数据层与选股门禁（v1.2 修订）

### 10.1 换手率口径统一（Baostock 官方口径）

- **问题**：efinance/腾讯日线换手率口径不可靠——茅台实测被放大 ~3.5 倍，且最新交易日 bar 偶发 ×100 毛刺（81.9% vs 官方 0.24%），会污染换手率阈值过滤。
- **修复**：`daily_bars` 新增 `turnover_rate` 列；efinance/akshare/tushare 日线标准化透传 `换手率→turnover_rate`；写入后统一用 **Baostock `turn` 字段（交易所口径）覆盖**（`scripts/build_daily_warehouse.py` 的 `_overlay_turnover`，客户端非线程安全、全局串行化，会话掉线自动重登）。
- **回填**：`python scripts/build_daily_warehouse.py --backfill-turnover`（全市场断点续传，已完成标的自动跳过；实测约 0.15s/只）。
- **验证**：茅台 2026-08-13/14 回填值 0.2588/0.2388 与 Baostock 官方一致（此前 efinance 0.923/81.9）。

### 10.2 精选门禁：K线引擎空头旗标一票否决

- **问题**：全市场扫描（vectorized）曾产出 4/5 只妖股精选同时携带「⚠️ K线引擎提示减仓/观望」旗标（ML 看涨 +15 与引擎减仓 -15 抵消后仍过 70 分门槛），核心预测引擎与推荐标签自相矛盾。
- **修复**：`market_scan_service._has_kline_bearish_flag()` 识别「K线引擎提示减仓/观望 / 空头确认 / 强空信号」旗标，`_yaogu_filter` 与 `_steady_filter` 均一票否决——**历史画像/规则引擎的空头结论优先级高于 ML 看涨**，冲突时精选让路。
- 测试：`tests/test_quant_scan_gate_and_mlguard.py`（旗标识别 + yaogu/steady 门禁 + ML 数值守卫）。

### 10.3 ML 资金流拟合数值守卫

- **问题**：`np.polyfit` 在资金流信号退化（全同值，Vandermonde 秩亏）时 SVD 不收敛，产出 NaN 系数污染下游判断（LAPACK `DLASCL illegal value` 报错）。
- **修复**：拟合前检查 `ptp<1e-9`/非有限值 → 直接返回中性；拟合后校验系数有限性；`predicted_return` NaN → 0。`local_ml_engine.py` 与 `enhanced_ml_engine.py` 同步修复。

### 10.4 概率校准（阶段二 · 已上线首版）

- **逐样本台账**：`intraday_eval_samples` 表（`code, record_date, horizon_bars, kline_interval, ts` 唯一），记录每个回放评估点的 `score / probability_up / bias / action / future_return / hit`，由 `intraday_verification_service` 随回放生成（先删后插，幂等）；
- **校准脚本**：`python scripts/calibrate_intraday_probs.py --horizon 5`，时间序切分（旧70%训练/新30%测试）拟合 isotonic + Platt，按测试 Brier 择优，输出分桶单调性诊断，原子写入 `data/intraday_prob_calibration.json`（旧表备份 `.json.bak`）；样本不足时只诊断不改表（fail-safe）；
- **应用链路**：`prob_calibration.calibrate_probability()` 单调映射（isotonic 分段线性 / Platt logit），引擎 `predict()` 与回放台账共用同一口径；无校准表/解析失败一律恒等（不影响行为）；
- **首版实测（2026-08-14，4 只×10 日 5m 回放，1588 个方向样本）**：
  - 原始概率分桶**单调性不通过**：0-50 档实际上涨率 47.3% > 50-60 档 38.1%（模型在弱看多区间过度自信）；
  - isotonic 校准 Brier 0.2763 → 0.2538（-8.1%），校准后置信度整体收缩、更接近实测（各档实测 38-47%）；
  - 校准仅影响 `probability_up` 展示口径，不改变分数驱动的信号阈值；随台账滚动重跑即可刷新。

### 10.5 数据仓盘后增量刷新（调度接入）

- **入口**：`scripts/build_daily_warehouse.py --incremental`（短窗口 15 自然日，仅拉过期标的 + 换手率覆盖，断点续传语义与全量一致）；
- **调度**：`.env` 设 `WAREHOUSE_REFRESH_ENABLED=true`、`WAREHOUSE_REFRESH_TIME=16:20`、`WAREHOUSE_REFRESH_WORKERS=8` 后，运行时调度器每个交易日盘后自动刷新（`RuntimeSchedulerService._run_warehouse_refresh_once`，非交易日跳过，后台线程执行）；
- **新鲜度与补跑**：以 80% 全市场覆盖率为“最新完整交易日”判定，服务重启后若落后 `get_effective_trading_date("cn")`，自动补跑一次；失败股票默认按 `WAREHOUSE_REFRESH_RETRY_ATTEMPTS=2` 和 `WAREHOUSE_REFRESH_RETRY_BASE_DELAY=2.0` 做有界指数退避重试；网络抓取并发执行，DuckDB 按 100 只批量单写，历史截止日不会注入当前实时报价；
- **独立 systemd timer（不启用全局调度时推荐）**：安装 `docker/systemd/dsa-warehouse-refresh.{service,timer}` 到 `/etc/systemd/system/` 后执行 `systemctl daemon-reload && systemctl enable --now dsa-warehouse-refresh.timer`。Timer 在工作日 `16:20` 触发，独立于 `SCHEDULE_ENABLED`，不会启动分析、推荐或通知任务；
- **执行验证**：`IntradayExecutionService.is_enabled()==True`；盘后 `run_once()` 返回 `skipped: outside_session`（服务链路正常）；全市场扫描 vectorized 模式 4955 只 / 106.7s / 通过 484 / 产 5 只妖股。

### 10.6 特征归因与引擎迭代（阶段二 · v1.4）

**归因数据链**：`intraday_eval_samples` 新增 `features` 列（逐样本记录评分时的全部加减分归因），由 `intraday_verification_service` 采集（SQLite ALTER 迁移自动补列，重跑回放即带归因）；`python scripts/analyze_intraday_features.py --horizon 5` 输出分桶内特征增益（`data/intraday_feature_attribution.json`，负增益 = 过度自信来源）。

**最新闭环口径（2888 样本 = 5m × 10 日 × 4 只，按 score 分桶）**：

| score 档 | n | 后5根实际上涨率 | 结论 |
|---|---|---|---|
| 0-50 | 1726 | 46.1% | 中性偏弱，基准参照 |
| 50-60 | 253 | 38.3% | 弱看多**负期望**（低于中性档） |
| 60-70 | 377 | 37.7% | 弱看多负期望（同源问题） |
| 70-80 | 362 | 43.6% | 看多基本有效 |
| 80-100 | 170 | 50.0% | 强看多有效（单调性恢复的终点） |

分桶单调性仍不通过（50-70 档低于 0-50 档），故以 70 分为入场硬门槛；Brier 原始 0.2789 → isotonic 0.2523（-9.5%）。

**归因定位（过度自信来源）**：
- 50-60 档「RSI超买」样本后5根上涨率仅 14.9%（增益约 -13%）→ 弱动量 + 超买 = 冲高回落，属无效加分；
- 50-60 档「短中动量一致向上」30.0%（-8.3%）、「MACD柱加速」32.4% → 5m 粒度下"加速"多现于短线冲顶；
- 60-70 档「RSI超买」27.3%（-10.3%）；
- 70-80 档「MACD柱为负」32.1%（加分项失效）；
- 80-100 档「RSI超买」+16.7%（动量强时超买 = 惯性延续，**故仅压制低分段，高分段不压制**）。

**引擎微调（均带 env 开关，默认开启可回退）**：
- `INTRADAY_MACD_ACCEL_REVERSED=true`：5m 粒度 MACD 柱加速 → −3（动能耗尽回落）、减速 → +3（收敛反弹），替换原"加速加分"；
- `INTRADAY_RSI_SUPPRESS_OVB=true`：`50<=score<60 且 RSI≥超买` → score 压至 48（中性偏空）并写入归因特征「⚠️ 归因压制:RSI超买」；
- `INTRADAY_ENTRY_MIN_SCORE=70`（执行服务 `DEFAULT_ENTRY_MIN_SCORE`）：入场信号需 `score≥70`，从执行层挡住 50-70 档负期望区间；60-70 区间 RSI 压制曾试 [50,65) 后回退（65 上限无独立证据、样本噪声大）。

**验证方法**：`python3 -m pytest tests/test_prob_calibration.py tests/test_analyze_intraday_features.py tests/test_intraday_verification_service.py`；校准/归因均基于 walk-forward 回放台账（无未来函数），任何权重/阈值调整后需重跑回放 + 校准，观察分桶单调性与各档 Brier 变化。

**下一轮迭代线索**：0-50 档「RSI超买」「价格站上EMA20」仍为最大负增益（-20.8%/-16.2%）；80-100 档「MACD金叉」-16.7%（强看多档内失效）——待更多样本后继续收敛。

### 10.7 台账口径修复（v1.5 · 影响校准与 A/B 可信度）

- **历史融合后 bias 不同步**：验证/执行服务在历史画像调整 score 后只更新 `action`，`bias` 停留在规则分语义（如 52 分融合拉至 62 仍记「中性」）→ 台账方向样本错计/漏计。修复：引擎新增 `IntradayQuantEngine.bias_for_score()` 统一阈值（≥55 看涨 / ≤45 看跌），两处融合后同步更新。
- **概率双重校准**：引擎 `predict()` 已应用校准，验证服务对历史路径又二次应用（isotonic 非线性映射叠加压缩）→ 台账与执行口径不一致、Brier 虚高（0.2789）。修复：移除验证服务二次校准，台账与执行共用引擎单次校准。
- **执行服务融合静默失效**：`_apply_history_evidence` 用 `np.clip` 但模块未导入 numpy → 融合一旦触发即 NameError，被 except 吞掉后静默兜底规则分（生产路径从未真正融合）。修复：补 `import numpy as np`。
- **Platt 负斜率守卫**：校准择优曾选中 `coef=-1.67` 的递减 Platt（测试 Brier 0.2515 略低于 isotonic 0.2523，但完全反转概率语义：下跌信号概率 0.91 > 上涨信号 0.02）。修复双层：`fit_calibration` 拒绝非单调 Platt（回退 isotonic 并告警）；`prob_calibration._platt_apply` 对 `coef<=0` 直接恒等兜底（旧坏表立即失效，fail-safe）。
- **修复后口径**：台账原始 Brier 0.2789 → 0.2523（双重校准消除），校准表回退 isotonic 0.2523；回归测试 `tests/test_intraday_verification_service.py` 新增「融合后 bias/action 同口径 + 单一校准」用例，`tests/test_prob_calibration.py` 新增负斜率 Platt 拒绝用例。

### 10.8 历史画像 vs 规则 A/B 验证（阶段二门槛 · v1.5 结论）

**方法**（`python3 scripts/ab_history_vs_rules.py`）：与台账相同的 walk-forward 评估点，双 arm 对比——arm R（纯规则）vs arm B（规则+历史融合），输出整体/配对方向命中、方向翻转、边界激活，并在同一份数据上离线搜索融合参数变体（证据强度门槛 / 最大调整幅度 / 符号一致性），产出 `data/ab_history_vs_rules.json`。

**实测（2026-08-15，4 只 × 10 日 × horizon 1/3/5/10，~4900 方向样本）**：

| 口径 | 配对命中 | Δ | 结论 |
|---|---|---|---|
| 当前融合（±10） | rules 45.82% / blended 45.82% | **+0.00pp** | 方向判断完全不变（±10 跨不过 45/55 阈值） |
| 激活点（中性→方向，n=100） | blended 命中 50.0% | — | 抛硬币，无边际 |
| 方向翻转 | n=0 | — | 5m 历史证据从未翻转规则方向 |
| max_delta=20 | 翻转 n=22 | **−0.08pp** | 强化融合反而轻微损害方向准确率 |
| gap 0.12 / 0.20 / 符号一致性 | 激活减至 80/53/90 | +0.00pp | 更严证据门槛不产生方向提升 |

**门槛判定**：阶段二「历史画像 vs 规则 A/B 方向命中提升 ≥ +3pp」**未达标（Δ=+0.00pp）**。证据表明：5m 粒度下个股自相似形态经验概率围绕 0.5 波动（|prob_up−0.5|≥0.06 且方向明确的样本本就稀少），融合只做分数微调、不具备方向决策能力，放大调整幅度（max_delta=20）会被验证为负贡献。**结论：保留融合为「分数微调 + 证据展示」，不得放大其决策权重**；方向判断以规则分为准（与现状一致），后续方向性提升应转向更高信噪比的粒度（日线级 A/B）或市场 regime 分层（阶段三）。

**附带发现**：A/B 显示规则方向整体命中 45.9%（avg_return 仍微正 +0.044%），低于 50%——10 日窗口内看跌调用在上涨段大量落空，属市场 regime 偏置（阶段三「市场 regime 单一输出」待解决），不建议据此单点调参。

### 10.9 日线粒度 A/B 与粒度结论（v1.6）

**方法**：同一 A/B 脚本 `--granularity daily`（日线数据优先读本地 DuckDB 仓，回放 horizon=3 交易日，与生产日线画像口径一致），产出 `data/ab_daily_history_vs_rules.json`。

**实测（2026-08-15，4 只 × 130 交易日 × horizon 3，322 配对方向样本）**：

| 口径 | 结果 | 结论 |
|---|---|---|
| 日线规则整体方向命中 | **56.2%**（n=322） | 日线粒度有真实方向信号（远高于 5m 的 45.9%，接近阶段四日级 ≥55% 门槛） |
| 日线历史融合配对 Δ | **+0.00pp** | 融合仍不改变方向判断（翻转 n=0，激活 14 点命中 50%） |
| 融合参数变体 | gap 0.12/0.20、max_delta=20、符号一致性均 Δ=0 | 日线证据虽具强度（24 点 \|prob_up−0.5\|≥0.30），但调整幅度仍不足以跨过方向阈值 |

**跨粒度结论（阶段二门槛 #2 终判）**：历史画像融合在 **5m 与日线两个粒度上均无法把方向命中提升 ≥+3pp**（Δ=+0.00pp，参数强化无效/负贡献）——融合的方向中性是结构性事实（±调整跨不过 45/55 阈值，且证据方向与规则方向同源性强）。**阶段二「历史画像 vs 规则 A/B ≥+3pp」判定未达标，历史画像正式定位为「分数微调 + 证据展示」，不作为方向决策器。**

**粒度指引（重要附带结论）**：日线规则方向命中 56.2% 显著优于 5m 的 45.9%——方向判断/入场决策的重心应**从 5m 上移到日线粒度**（T+1 约束下日线决策也更可执行）；5m 引擎继续承担「执行时点/离场纪律」的微操角色。这直接指向阶段三/四的「日线为主、分钟为辅」架构收敛。

### 10.10 校准门槛 #1 核验与 regime 漂移定位（v1.7）

- **判据现状**：isotonic 校准 Brier=0.2523（目标 ≤0.25，差 0.0023）；分桶偏差 0-50 档 −3.9pp / 60-70 档 +5.8pp / **80-100 档 −6.6pp**（目标 ≤±5pp）→ **门槛 #1 未达标**。
- **尝试：分档校准（band）**：新增按 score 档直接校准展示概率（收缩向全局基率 + PAV 保序），`calibrate_probability(prob, score=...)` 支持（引擎 `predict()` 传入 score），自动选择仅在**测试集分桶偏差 ≤5pp** 时采用——实测训练/测试切分下最大偏差 15.1pp（80-100 档），**自动回退 isotonic**（诚实判据，未强行通过）。
- **根因定位（重要）**：时间切分测试期（最近 3 天）各分档实际上涨率全面上移（0-50 档 44.8%→49.2%、60-70 档 33.8%→46.2%、80-100 档 45.2%→60.0%）——**门槛未达标源于市场 regime 上移，而非校准方法缺陷**。校准基于历史样本必然滞后于 regime 切换；这是阶段三「市场 regime 单一输出 + 按 regime 分桶校准」的直接实证依据。
- 处置：校准表保持 isotonic（0.2523）；band 方法保留为诊断选项（`--method band`），有单测锁定门控逻辑。

### 10.11 ML OOS 报告（阶段二门槛 #3 · 初版产出）

**方法**（`python3 scripts/ml_oos_report.py`）：对 `LocalMLEngine` 集成（RF 60% + SVM 40%，标签=未来 3 日最高收益>2%）做**扩展窗口 walk-forward**——每个评估日只用截至当日的窗口重训并预测，无未来函数，产出 `data/ml_oos_report.json`。

**实测（2026-08-15，4 只 × 130 日，268 个 OOS 样本）**：

| 指标 | ML OOS | 无信息基线 | 判定 |
|---|---|---|---|
| 方向命中 | 57.8% | 53.4%（永远押基率） | +4.4pp，弱正 |
| Brier | 0.2601 | 0.2489 | **差于基线**（概率过度自信/失准） |
| AUC | 0.5876 | 0.5 | 弱正，个股极不稳定（600519 反向 0.34 / 002594 0.42 / 300750 0.57 / 002229 0.54） |
| 概率分离 | +0.055 | 0 | 弱 |

**结论**：ML 集成方向性弱正但**概率口径不可用**（Brier 差于无信息基线、个股反向案例），与阶段二已上线的「ML 数值守卫 + K线引擎空头旗标一票否决」互相印证——ML 信号只能作辅助佐证，不得直接驱动仓位/概率展示。阶段二门槛 #3 以「初版诊断报告」口径产出，标记为观察项：样本扩大（≥500/code）且 AUC 稳定 ≥0.6 前不进入实盘权重。

### 10.12 阶段二收尾判定（v1.7 终版）

| 门槛 | 判据 | 状态 | 说明 |
|---|---|---|---|
| #1 概率校准 | Brier≤0.25 或分桶偏差≤±5pp | ❌ 未达标 | Brier 0.2523；偏差 80-100 档 −6.6pp；根因=regime 漂移（band 校准测试集 15pp） |
| #2 历史画像 vs 规则 | 方向命中提升≥+3pp | ❌ 未达标（结构性） | 5m Δ=0.00pp、日线 Δ=0.00pp；参数强化负贡献；历史画像定位=分数微调+证据展示 |
| #3 ML OOS 报告 | 报告产出 | ✅ 已产出（初版诊断） | AUC 0.59、命中 +4.4pp、Brier 差于基线；观察项 |

**阶段二结论**：#1/#2 未达标均有可复现的台账证据，根因分别指向 **regime 漂移**（校准滞后）与 **5m/日线历史证据无方向边际**（结构性）。按阶段门槛纪律，**不进入「实盘信号放大」**；但两条实证结论直接定义了阶段三的优先级：① 市场 regime 单一输出 + 按 regime 分桶校准（解决 #1）；② 日线为主的方向决策链路（日线规则 56.2% 已具真实信号，解决 #2 的方向来源）；5m 引擎保持执行/离场纪律定位。

### 10.13 市场 regime 单一输出（阶段三第一步 · v1.8）

**背景**：阶段二门槛 #1 根因定位为 **regime 漂移**（测试期各分档实际上涨率全面上移，80-100 档 −6.6pp）。校准基于历史样本必然滞后于 regime 切换，因此阶段三第一步先把「当前市场处于什么状态」收敛为单一可信来源，供盯盘执行、回放台账与后续按 regime 分桶校准共用。

**架构**（`src/services/quant/market_regime.py`）：
- 数据：上证指数日线（akshare `ak.stock_zh_index_daily(symbol="sh000001")`，与 `market_review_service` 同路径），默认回看 120 根，**1 小时模块级缓存**避免回放逐样本重复拉取；
- 分类：**可解释规则评分**（非黑盒），`score = pos_ma20*2 + align*2 + slope20*3 + ret20*1.5`，clip ±100；`score≥30 → trend_up`、`score≤−30 → trend_down`、其余 `range`；置信度 `min(1, |score|/60)`；
- 接口：`get_regime(date=None)` 支持**历史日期截断**（只用该日之前的数据分类，无未来函数），供回放/回测按交易日标注；失败 fail-open 返回 fallback，不阻断调用方。

**真实结果（2026-08-14，上证收 3927.18）**：`range`（score=4.49，置信 0.07）。特征：`pos_ma20_pct=+1.47`（收于 MA20 上方）、`ma20_ma60_align_pct=−2.90`（MA20 仍在 MA60 下方，前期下跌未修复）、`ma20_slope5_pct=+0.28`、`ret20_pct=+4.33`（近 20 日反弹）——「指数站上短均线但中期结构未修复」判定为震荡整理，语义合理。

**阈值语义（含单测锁定）**：±30 阈值下，约 0.2%/日的轻微漂移（score≈±21）判 `range`、1%/日强趋势（score≈±100）判 `trend_up/down`——防止 regime 对噪声过度敏感；`tests/test_market_regime.py` 8 例覆盖强趋势/横盘震荡/下行/轻微漂移/数据不足/历史截断/网络失败（2026-08-15 校准）。

**集成**：
- 台账（`IntradayEvalSample` 新增 `bar_date` + `regime` 可空列，`_ensure_sample_columns` 自动 ALTER 迁移）：walk-forward 每个评估点标注其交易日的 regime，作为后续按 regime 分桶校准的分桶键；
- 执行服务：`_process_stock` 取当日 regime，信号 dict 与通知文案附 `regime/regime_label/regime_score`（新增「市场环境：震荡整理（regime=range，评分4.49）」行），供人工盯盘核对市场背景；
- 落库实测：重跑 `run_daily` 后 11560 行台账中 **5588 个新样本全部标注 `bar_date`+`regime=range`**（与真实 regime 一致）；5972 行为列新增前的历史旧记录（保持 NULL，不伪造）。

**下一步（阶段三第二步）**：按 regime 分层校准诊断（见 §10.14，已实施）。

### 10.14 按 regime 分层校准诊断（阶段三第二步 · v1.8 结论）

**实现**：
- `scripts/backfill_sample_regime.py`：把列新增前生成的历史批次（record_date=2026-08-14，5972 行）按 `code+horizon_bars+ts` 从已标注批次映射回填 `bar_date/regime`——回填 5588 行，剩余 384 行（评估点超出新批窗口）保持 NULL 不伪造；全量台账 11560 行中 **11176 行标注 regime=range**；
- `scripts/calibrate_intraday_probs.py` 新增 `--regime` 过滤参数 + `regime_layered_diagnostics()`：对「全部/各 regime 层」独立做 70/30 时间切分，输出 raw/iso Brier、各分档 **train→test 上涨率漂移（Δpp）**，直接回答「80-100 档偏差在单一 regime 内是否收敛」。

**真实诊断（2026-08-15，4 只 × 10 日 × horizon 1/3/5/10，range 层 n≈2752-2824）**：

| horizon | 全部层 80-100 Δpp | range 层 80-100 Δpp | range 层最大漂移档 |
|---|---|---|---|
| 1 | +6.1 | +4.4（收敛到 ≤5pp） | 0-50 档 +8.6 |
| 3 | +5.2 | +5.9 | 60-70 档 +7.8 |
| 5 | +14.8 | +14.5 | 60-70 档 +13.5 |
| 10 | +8.1 | +7.6 | 60-70 档 +11.0 |

**关键结论（诚实口径）**：
1. **range 层与全样本几乎无差别**（11176/11560 样本均为 range）——三分类 regime 在 10 日窗口内不具区分度，regime 类别分层**无法**消除分档漂移；
2. **60-70 档漂移最稳定显著**（各 horizon Δ+7~+14pp），80-100 档在 h1 收敛到 +4.4pp、h5 仍 +14.5pp——漂移并非仅集中在高分档，而是测试期（最近 3 天）整体实际上涨率上移的普遍现象；
3. 诊断证明：**regime 漂移假设部分成立**（测试期整体上移已复现），但**三分类粒度不足以捕获**——当前 10 日窗口内上证全程 range（score 4.49±），需要更长的跨 regime 历史或 regime 强度连续化。

**下一步（阶段三第三步，二选一）**：
- ① 拉长台账历史（回放窗口 10 日 → ≥60 日，可跨 regime），使 range/trend 样本都进入分层，验证「同 regime 内校准偏差收敛」；
- ② regime score 连续分桶（如按 `|score|` 分 0-10/10-30/30-60/60-100 四档）替代三分类，对 range 内部的上行/下行子阶段做更细分离。

无论选哪条，**均不得**按当前单 regime 数据维护独立校准表（会退化为全样本表、无增量信息）。

### 10.15 regime score 连续分桶诊断（阶段三第三步 · v1.9 结论）

**决策依据（探测）**：上证近 120 个交易日（2026-02-13 → 08-14）**几乎全程 range**（唯一 trend_down 点为 2026-07-20，score −31.26），拉长历史到 60 日也产不出有意义的 trend 分层；但 **regime score 波动有实质区分**（+6.55 → −8.46 → −24.07 → +4.49）。因此选择「score 连续分桶」而非「拉长历史」作为阶段三第三步。

**实现**：
- `IntradayEvalSample` 新增 `regime_score`（Float 可空），`_ensure_sample_columns` 自动 ALTER 迁移；验证服务 `_regime_for_date` 改为同时返回 regime+score 并落库；
- `scripts/backfill_sample_regime.py` 升级：对全量已标注行按 `bar_date` 调 `MarketRegimeService.get_regime()`（截断至该交易日，无未来函数）回填 score——**11176 行 × 8 个交易日全部补齐，剩余 NULL=0**；
- `scripts/calibrate_intraday_probs.py`：range 层内按 `regime_score` 细分 **震荡偏弱 `[-100,-10)` / 震荡中性 `[-10,10)` / 震荡偏强 `[10,100)`** 子桶，`--regime` 过滤与分层诊断同步支持。

**真实诊断（2026-08-15，4 只 × 10 日，时间切分 70/30）**：

| horizon | 全部 raw Brier | 震荡中性 raw Brier | **震荡偏弱 raw Brier** | 偏弱层 80-100 档 Δpp |
|---|---|---|---|---|
| 1 | 0.2526 | 0.2532 | 0.2501 | +14.3（max） |
| 3 | 0.2510 | 0.2546 | **0.2350 ✅<0.25** | +10.0（max） |
| 5 | 0.2523 | 0.2543 | 0.2452 ✅<0.25 | +36.7（max，n 小） |
| 10 | 0.2507 | 0.2526 | 0.2402 ✅<0.25 | +38.9（max，n 小） |

**结论（诚实口径）**：
1. **score 子桶有真实增量信息且可复现**：震荡偏弱层 Brier 在 4 个 horizon 中系统性优于全样本（3/4 达标 <0.25，h3 差 0.016），震荡中性层系统性更差——市场环境偏弱时概率口径更准；
2. **但子桶内时间漂移仍主导**：偏弱层 80-100 档 h5/h10 Δ+37~39pp（该档仅数十样本，噪声大），中性层 60-70 档 Δ+13~18pp——测试段（最近 3 天）整体上行的漂移无法被子桶消除；
3. 判定：**暂不维护按子桶的独立校准表**（band 门控 ≤5pp 不通过，且子桶内漂移未收敛）；score 子桶定位为「分层诊断口径 + 未来分层校准的骨架」，待台账历史拉长（跨 regime、子桶样本量扩大）后再验证。

**下一步（阶段四候选）**：把回放窗口从 10 日拉长到 ≥60 日（分钟级 K 线由数据源深度决定，Baostock 5m 可支持），使震荡偏弱/中性样本量扩大 3-5 倍，重跑本诊断验证「子桶内漂移收敛 → 按子桶维护校准表」。（已完成，见 §10.16）

### 10.16 60 日窗口重跑与分层校准表落地（阶段四 · v1.10 结论）

**窗口拉长（`IntradayVerificationService` CLI 新增 `--lookback-days` / `--max-eval-points`）**：Baostock 5m 实测可拉 60 个交易日（2064 根，2026-06-16 → 08-14）；`--lookback-days 60 --max-eval-points 1500` 重跑台账（4 只 × 4 horizon，评估点 1500/record，约 35 分钟），样本 24000+，**跨入多市场环境**：regime 分布 range 22464 + **trend_down 1536**（07-20 下跌段）、score 桶偏弱 10656 / 中性 13344。

**跨 regime 分层诊断（horizon=5）**：

| 层 | n | raw Brier | 要点 |
|---|---|---|---|
| 全部 | 7492 | 0.2557 | 80-100 档 Δ+9.5pp |
| 震荡中性 | 4468 | **0.2476 ✅<0.25** | 0-50/50-60/60-70 档漂移 ≤2.4pp，仅 80-100 档 +12.2pp |
| 震荡偏弱 | 2544 | 0.2602 | 80-100 档收敛到 +3.1pp，但 0-50 档 +11.3pp |
| 下行趋势 | 384 | 0.2757 | 测试段为下跌后反弹，各档上涨率 50-75%，失准 |

**逐层独立拟合（`--method layered`）**：range_neutral 层 **4/4 horizon 达标**（h1 0.2491 / h3 0.2472 / h5 0.2475 / h10 0.2454，均 <0.25）——阶段二门槛 #1（Brier≤0.25）在「市场环境分层」口径下**达成**（全样本口径 0.2523 不达标，根因确认是 regime 混合）。

**落地（生产生效）**：
- `prob_calibration.calibrate_probability(prob, score, regime, regime_score)` 支持 `method="layered"`：按 regime_score 选层（trend_up/trend_down 独立、range 内偏弱/中性/偏强子桶），无匹配层回退 fallback；
- 引擎 `predict` 增加 `regime/regime_score` 透传，验证服务逐评估点与执行服务 `_process_stock` 均传入（台账与盯盘共用同一校准口径）；
- 生产校准表 `data/intraday_prob_calibration.json` 已升级 v2 layered：range_neutral（platt 0.2475）、range_weak（platt 0.2518）、trend_down（isotonic 0.2651）、unknown（platt 0.2369）、fallback（platt 0.2538）；
- 实测分层效果：中性环境 0.7→0.746（上调）、偏弱 0.7→0.485（下调）、下行 0.7→0.455（下调）——环境感知的方向性修正生效。

**诚实边界**：trend_down 层 Brier 0.2651 仍不达标（反弹段伪影 + 样本仅 384），该层概率仅作参考不放大；震荡偏弱层 0.2518 略超门槛；range_strong 无样本未建层。后续随窗口滚动、样本积累逐层复核，达标层才进入实盘权重。

### 10.17 执行层市场环境约束与台账口径同步（v1.10 收尾）

- **台账口径同步 60 日**：`.env` `INTRADAY_EVAL_LOOKBACK_DAYS=10 → 60`——日常收盘后自动回放与分层校准表 v2（60 日窗口生成）口径一致，持续积累跨 regime 样本；
- **执行服务环境入场门槛（`_entry_env_floor`）**：
  - `trend_down`：**禁止新开仓**（分数门槛 +∞，对应概率层 Brier 0.2651 不达标）；
  - `range_weak`（regime_score < -10）：门槛 **+5 分**（70→75，对应偏弱层 0.2518 略超）；
  - 中性/偏强/未标注：保持 `INTRADAY_ENTRY_MIN_SCORE=70`；
  - 拦截与「分数不足」同口径静默，reason 附注环境说明（如「震荡偏弱环境门槛+5（70→75）」）；
- 测试 +2（trend_down 拦截入场、range_weak 门槛 +5/中性不变/下行无穷），执行服务 11 项全绿。

### 10.18 执行层量能验证规则（v1.10 补充 · 追涨/看空量能纪律）

**背景**：引擎已计算 `vol_ratio`（末根量/前5根均量）特征但执行决策未消费——追涨缺少量能确认、下跌缺少量能警报。本轮把量能接入入场/离场两处执行决策。

- **入场量能门槛**（`INTRADAY_ENTRY_VOL_RATIO=1.2`，`_entry_vol_floor` 按环境联动）：
  - `trend_up` / `range_strong`：**1.0**（趋势延续允许缩量回踩追涨）；
  - `range_neutral` / 未标注：**1.2**（突破/追涨需放量确认）；
  - `range_weak`：**1.5**（弱市只做显著放量强票）；
  - 量比不足 → 与分数门槛同口径静默拦截；无 volume 数据时放行（容错）。
- **放量下跌离场警报**（`INTRADAY_EXIT_VOL_RATIO=2.0`）：持仓时当前 bar 收跌且量比 ≥2 → 独立于引擎方向追加 `reduce` 减仓信号（reason「放量下跌（量比x.x）减仓控制风险」）。
- 信号 dict 新增 `vol_ratio` 字段；入场 reason 附注「量比x.x≥门槛」。
- 测试 +3（量比计算与环境分桶、缩量拦截入场、持仓放量下跌触发 reduce），执行服务 14 项全绿。

### 10.19 market_review 报告嵌入市场 regime（v1.10 补充）

**背景**：用户主线要求「用 market_review 历史报告验证推荐命中」——历史报告（仅 2 条：08-06/08-11）缺市场环境标注，且报告与盯盘系统此前没有共享市场状态口径。本轮把 regime 单一输出嵌入报告生成，并为历史报告回填。

- `MarketReviewService._market_regime_for(record_date)`：调用 `MarketRegimeService.get_regime()`（截断至该日、无未来函数、1h 缓存），写入 `payload.report.market_regime`；失败 fail-open 不阻断报告主体；
- `scripts/backfill_market_review_regime.py`：对历史报告按 record_date 回填标注——实测 **08-06 range（score −13.49）/ 08-11 range（score −5.24）**；
- **初步一致性观察**：两条历史报告 `risk_posture=risk_off`（全球得分 −0.66），对应 regime 均为弱/中性环境（score ≤ −5）——报告风险偏好与 regime 弱环境方向相容，支持「regime 单一输出」作为报告与盯盘的共享市场状态口径；
- 测试 +1 断言（报告含 market_regime 且非 fallback），market_review 测试 5 项全绿。

**说明**：历史报告仅 2 条，无法做推荐命中的统计回测；后续报告自动携带 regime 标注，积累后可分析「不同市场环境下报告推荐（看多/看空）的命中率差异」，与台账 regime 分层校准形成闭环。

### 10.20 信号落库与通知结构化（v1.10 收尾）

- `IntradayExecutionSignalRecord` 新增 `regime / regime_score / vol_ratio` 列（可空，`_ensure_signal_columns` 自动 ALTER 迁移），`_record_signal` 落库——信号台账与 regime/量能口径打通，后续可按市场环境回看信号质量；
- 通知文本新增「量比：x.x（末根量/前5根均量）」行，与既有「市场环境」行并列，人工盯盘可一次看到环境+量能+分数三要素；
- 测试：落库断言（regime/regime_score/vol_ratio 入库）+ 通知文本断言，执行服务 15 项全绿。

### 10.21 市场情绪分析与执行层联动（v1.10 补充）

**背景**：用户最初诉求明确要求「市场情绪分析方法」——把全市场涨跌统计收敛为可执行的情绪纪律。新增 `src/services/quant/market_sentiment.py`：

- 数据：`DataFetcherManager.get_market_stats()`（多源自动切换 + 按日 TTL 缓存，盘中短 TTL 保新鲜）；服务级 300s 缓存，失败 fail-open 返回中性（不干预执行）；
- 指标：`advance_ratio = 上涨家数 / (上涨+下跌)`、`limit_up_ratio = 涨停占比`；
- 分桶与执行联动（`_process_stock` 内联叠加到环境门槛）：
  - **panic**（涨跌比 <30%）：**禁止新开仓**（block=True，与 trend_down regime 同语义——94 分 strong_buy 也会被拦截）；
  - **cautious**（30-42%）：入场门槛 **+5**（可与 range_weak +5 叠加）；
  - **neutral / optimistic**：不干预（乐观不降门槛，防追高情绪过热）；
  - 情绪说明附注入场 reason 与通知「市场情绪」行，信号落库新增 `sentiment_level` 列；
- 测试：`tests/test_market_sentiment.py` 6 项（分桶/block/fallback）+ 执行服务 3 项（panic 拦截、情绪×环境组合、通知文本），共 23 项相关全绿。

### 10.22 仓位建议规则（v1.10 补充 · 用户诉求「仓位调整规则」落地）

- `_position_pct(score, regime, sentiment)`：**建议建仓比例 = 分数档 × 环境/情绪修正**（仅附注，不强制）：
  - 基础档：70-80 分 30%、80-90 分 50%、90+ 分 70%；
  - `range_weak` 环境 ×0.7、`cautious` 情绪 ×0.7（可叠加，向下取整到 5% 倍数：70×0.7×0.7→35%）；
- 信号语义：`entry_buy` 附建议建仓比例；`reduce` 附「降至 50%」（减半控制风险）；
- 通知新增「建议仓位」行；信号落库新增 `position_pct` 列（自动迁移）；
- 测试：分数档/环境/情绪修正计算 + entry 落库 70% + reduce 50% + 通知文本，执行服务 18 项全绿。

### 10.23 盯盘状态快照只读接口（v1.10 收尾 · 实时盯盘可视化）

**背景**：盯盘过程需要「只看不动」的状态视图——随时检查各标的当前预测分数、环境/量能门槛、是否具备入场资格与建议仓位，且**不产生信号、不落库**，供盘中监控/人工复核使用。新增：

- 服务方法：`IntradayExecutionService.watch_snapshot(codes=None)`（只读）：
  - `codes=None`：盯盘池全部（锁仓 active + 环境变量扩展）；`codes=["600519", ...]`：仅指定代码；
  - 输出结构：`generated_at` + `market.regime`（regime/label/score/confidence）+ `market.sentiment`（level/label/advance_ratio/block）+ `stocks[]`；
  - 每只个股：`price / score / bias / action / probability_up / pattern / vol_ratio` + `entry{env_floor, vol_floor, eligible, position_pct, notes}`；
  - `env_floor`：恐慌情绪或 trend_down 时置 `null`（禁止开仓语义，避免出现 inf 泄漏到展示层）；`eligible=True` 表示预测分/量比同时越过环境与量能门槛；
- 脚本入口：`scripts/intraday_watch_snapshot.py`（`python3 scripts/intraday_watch_snapshot.py [codes...]`），打印 JSON 快照，适合定时轮询/手动复核；
- 定时落盘：脚本支持 `--out-dir DIR`（写 `latest.json` 滚动 + `snapshots/<时间戳>.json`）与 `--interval N`（盘中每 N 秒轮询落盘、非交易时段自动等待、Ctrl-C 退出）；服务方法 `save_watch_snapshot(out_dir, codes=None)` 供程序化调用；
- 设计约束：只读不落库——与 `run_once` 信号链路完全隔离，单标的异常只在该标的记录 `error` 字段，不阻断整轮快照；
- 测试：执行服务新增 6 项（结构完整性 / 强势多头 eligible + 70% 仓位 / 恐慌情绪拦截 / 只读不落库 / 落盘双文件 / 脚本 out-dir 模式），执行服务 24 项全绿。

### 10.24 locked_stocks 盈亏/费用列回填（v1.10 收尾 · 锁仓池修复）

**背景**：真实开发库 `locked_stocks` 缺 `total_realized_pnl`、`total_fee` 两列（模型已定义、迁移未覆盖），导致 `_resolve_watch_codes` 读取锁仓池时 `sqlite3.OperationalError` 兜底为空——盯盘池退化为仅环境变量扩展、锁仓不复盯。

- 修复：`DatabaseManager._ensure_locked_stock_extra_columns()` 补加两列（`FLOAT NOT NULL DEFAULT 0.0`，幂等，PRAGMA 探测后逐列 ALTER，`duplicate column` 静默跳过）；
- 效果：开发库初始化后自动补齐，锁仓池恢复完整读取；既有行默认 0.0，与新开仓口径一致；
- 验证：`tests/test_storage.py` 新增 1 项（旧库建表→初始化→断言两列存在且存量行默认 0.0）；storage + 执行服务 43 项全绿。

### 10.25 盯盘面板展示层（v1.10 收尾 · 数据→落盘→展示闭环）

**背景**：快照落盘（§10.23）产出 `latest.json` 后，需要只读展示入口——人工盯盘看表格、大屏看 HTML，均不触碰行情与执行服务。新增 `scripts/intraday_watch_panel.py`：

- 终端模式（默认）：`python3 scripts/intraday_watch_panel.py [latest.json]`，输出市场环境/情绪横幅 + 个股表格（代码/名称/现价/分数/方向/动作/涨概率/量比/门槛/量能/可入场/仓位/备注）；
- HTML 模式：`--html panel.html [--refresh N]` 输出自包含深色面板（初始数据内嵌 JS 常量，离线 file:// 可开；`--refresh` 开启定时 fetch 同目录 `latest.json` 客户端重渲染；特殊字符转义防注入）。实时大屏：`python3 -m http.server 8000 -d data/watch` 后开 `http://localhost:8000/panel.html`，面板每 N 秒自动刷新；
- 当日信号回看：`--signals N` 追加展示 `intraday_execution_signals` 当日已触发信号（买入/减仓/止损/止盈/趋势离场，含分数/止损/目标/量比/建议仓位/情绪/原因），只读读库、失败自动降级为空列表；终端与 HTML 均渲染独立信号表（`INITIAL_SIGNALS` 内嵌，信号为页面加载时刻快照，个股表继续实时刷新）；
- 信号复盘并入面板：`--review`（可与 `--signals N` 组合）复用 §10.26 口径，把当日信号 × 1m/5m 后验命中率渲染为面板「信号复盘」表（`INITIAL_REVIEW` 内嵌、JS 客户端渲染，空样本显示「暂无复盘样本」）；分钟K线按 code 缓存、失败自动跳过不阻断面板；一站式服务 `intraday_watch_serve.py --review` 同参数透传；
- 盘后台账自动带出：面板与一站式服务默认自动加载 `data/intraday_signal_stats.json`（§10.27 台账，含多日命中率与调参草案），盘后大屏无需额外参数即呈现；`--stats PATH` 指定路径、`--no-stats` 关闭自动带出；
- 调参跟踪视觉化：台账含 `tuning_track.comparisons`（最近应用前后 h5 命中率对比）时，终端追加「调参跟踪（最近应用后对比）」行（▲改善/▼恶化/―持平，含 Δpp 与应用时间），HTML 追加 `tuning_track_table` 表（`INITIAL_REVIEW` 内嵌、JS `renderTuningTrack` 渲染，无样本自动隐藏）；
- 一站式服务：`scripts/intraday_watch_serve.py [--port 8000] [--interval 60] [--signals 20]`——起静态 HTTP 服务并盘中每 N 秒刷新 `latest.json` + `panel.html`，浏览器开 `http://localhost:8000/panel.html` 即实时大屏；`--once` 单次刷新（供测试/定时任务）；默认产物目录 `data/watch`；
- 只读约束：纯 JSON 渲染，不引用执行服务、不联网、不落库；
- 联动链路：`intraday_watch_snapshot.py --interval 60 --out-dir data/watch`（盘中轮询落盘）→ `intraday_watch_panel.py data/watch/latest.json`（随时查看/出图）；
- 测试：`tests/test_intraday_watch_panel.py` 13 项（+ 台账显式/自动带出 + 调参跟踪有/无区块）+ `tests/test_intraday_watch_serve.py` 5 项（+ 自动带出与 --no-stats）+ `tests/test_intraday_signal_review.py` 5 项；内嵌 JS 经 node 语法校验与最小 DOM 桩渲染验证。

### 10.26 执行信号复盘（v1.10 收尾 · 信号×后验命中率闭环）

**背景**：盯盘与信号已结构化（§10.20/10.23），需把「当日/近期已触发信号」与分钟后验对齐，量化执行质量。新增 `scripts/intraday_signal_review.py`（只读）：

- 口径：触发bar = 信号时间（created_at）前最后一根K线；收益 = 触发bar收盘 → 触发bar+h 收盘（%）；h=1/5（1m/5m 后验）；
- 命中语义：`entry_buy/buy` 看信号后上涨（fwd_ret>0）；`exit_stop/exit_signal/exit_take_profit/reduce/sell/strong_sell` 看信号后继续下跌（fwd_ret<0）；`hold/watch` 不计方向；
- 聚合：按 信号类型×action 统计条数与 h1/h5 方向样本命中率，另有合计命中率（方向样本口径）；
- 按日走势：`build_review` 同时输出 `by_date`（交易日 × h1/h5 方向样本/命中率），终端渲染「命中率走势（按日）」表，面板 HTML 同步展示走势区块（`INITIAL_REVIEW` 内嵌、JS 渲染，无数据自动隐藏）；
- 数据：`DataFetcherManager` 分钟K线按 code 缓存（近8天窗口），单标的拉取失败不阻断；
- 用法：`python3 scripts/intraday_signal_review.py [--days N] [--codes ...] [--limit N] [--json out.json]`；
- 依赖迁移：读取前自动触发 `_ensure_signal_columns()`（幂等补齐 regime/regime_score/sentiment_level/vol_ratio/position_pct）；
- 测试：`tests/test_intraday_signal_review.py` 5 项（买入/离场命中、中性无方向、聚合命中率、跨日 by_date 走势、main 写 JSON）。

### 10.27 信号统计台账（v1.10 收尾 · 闭环到校准层）

**背景**：复盘（§10.26）可看单日/多日命中率，但缺持久化台账供门槛调优参考。新增 `scripts/update_signal_stats.py`（只读）：

- 复用 §10.26 口径：近 N 个交易日信号 × 1m/5m 后验，按 信号类型×action×horizon 聚合，落盘 `data/intraday_signal_stats.json`；
- 台账结构：`window`（交易日窗口）/ `signals_total` / `evaluated` / `by_type`（含 `hit_rate`）/ `by_date`（按日走势）/ `totals` / `advisory`；
- 建议标注（advisory）：买入侧（entry_buy/buy）与离场侧（exit_*/reduce/sell）分别计算 h5 加权命中率，对照阈值（默认 50%，`--threshold` 可调）：≥阈值+5% 达标 / ≥阈值 观察 / <阈值 建议收紧；
- 调参草案（tuning）：命中率低于阈值且方向样本 ≥5 时自动生成可执行参数建议（仅供人工审核、不自动应用）——买入侧建议 `INTRADAY_ENTRY_MIN_SCORE` 上调（每 10pp 缺口 +5，上限 +15）；离场侧建议 `INTRADAY_TAKE_PROFIT_PCT` +0.3（离场偏早确认）；草案随台账写入 `tuning` 段，面板「台账建议」行同步展示；
- 草案落地（apply/rollback）：`--apply --yes` 把草案写入 `.env`（python-dotenv `set_key` 保留注释/格式，重启服务生效），每次应用记录回滚点到 `data/intraday_tuning_history.json`；`--rollback` 恢复最近一次 before 值并弹出历史；无建议或无 `--yes` 时绝不写 `.env`（二次确认安全闸）；
- 调参生效跟踪（tuning_track）：`--apply` 时把「应用前」分侧 h5 命中率/样本数/窗口作为基线快照写入历史记录；后续每次台账生成自动对比当前命中率 vs 最近基线（Δpp 与 改善/恶化/持平 判定），写入台账 `tuning_track` 段并在 `advisory.notes` 追加「调参跟踪」行（面板自动展示），形成多日 A/B 验证；
- 盘后提醒（notify/daemon）：`--notify` 在台账出现「建议收紧/调参草案」时通过通知渠道（`NotificationService`，route_type=intraday）发送调参提醒（含草案与 `--apply --yes`/`--rollback` 指引）；`--daemon` 守护进程在交易日 15:05-23:59 窗口每日自动生成台账+提醒（`data/intraday_stats_last_run.txt` 去重，`--interval` 默认 300s）；
- 调度器接入：`src/services/signal_stats_service.py`（SignalStatsService）把盘后台账注册进 `api/app.py` 启动调度——交易日 15:05-23:59 每日一次（`data/intraday_stats_last_run.txt` 去重），开关 `INTRADAY_SIGNAL_STATS_ENABLED=true`（默认关，避免静默启动网络任务）；`is_enabled/should_run_now/run_daily/start_background_scheduler` 与既有 IntradayEval/IntradayExec 调度同构；
- 面板联动：`intraday_watch_panel.py --stats`（缺省读 `data/intraday_signal_stats.json`）把台账作为复盘区块渲染（终端含「台账建议」行），无需重新拉取分钟K线；
- 大盘复盘联动：`run_market_review`（`src/core/market_review.py`）自动读取台账 `tuning_track`，有对比时在报告末尾追加「📊 信号调参跟踪（intraday 台账）」表（方向/基线命中率/当前命中率/Δpp/判定/应用时间）——单市场结构化 payload 同步追加 section（文件/推送渲染走 sections），多市场与返回值走 `markdown_report`；台账缺失/损坏自动跳过不阻断报告；配置可用 `intraday_signal_stats_path` 覆盖台账路径；
- 用法：`python3 scripts/update_signal_stats.py [--days 10] [--threshold 0.50] [--out data/intraday_signal_stats.json]`；
- 测试：`tests/test_update_signal_stats.py` 16 项（+ 基线快照记录、调参跟踪改善/恶化判定、台账携带 tuning_track）+ `tests/test_signal_stats_service.py` 4 项（开关、窗口+去重、run_daily 落盘+标记、调度线程）+ 面板 `--stats` 1 项 + `tests/test_market_review.py` 3 项（渲染行/缺文件防御/报告并入全链路）。

### 10.28 大盘复盘历史报告命中回测（v1.10 收尾 · 历史推荐验证）

**背景**：`reports/market_review_*.md` 为市场级复盘（无个股推荐），需用「信号×后验」口径验证其方向判定命中情况。新增 `scripts/verify_market_review_hits.py`（只读）：

- 信号解析：正则抽取报告「盘面信号」分/标签（含加粗标记兼容）、操作建议、宽度（上涨/下跌/平盘）、涨跌停、成交额、指数结构、行业/概念板块 Top5；
- 方向判定：标签含 进攻/强势/偏暖 → 看多；防守/偏冷/转弱 → 看空；观察/整理/中性/震荡 → 中性；
- 后验口径：`data/warehouse.duckdb` 日线等权代理（`avg(pct_chg)`），报告日之后 1 / 5 个交易日累计涨跌幅，≥+0.3% 看多 / ≤-0.3% 看空 / 其余中性；命中=方向一致，部分命中=含中性未兑现，偏离=相反，无后续数据=待验证；
- 数据核验：报告宽度（上涨占比 Δ≥15pp 判矛盾）、涨跌停差符号、成交额异常（≤0 或 >10^7 亿）、指数结构缺失——识别报告数据源失真；
- 输出：`--md` 人类可读验证报告（`reports/verify_market_review_hits.md`）+ `--json` 结构化数据（`data/market_review_hits_verify.json`）；
- 验收口径：历史（修复前）报告按「对齐推演」验收（若按 §10.29 对齐机制生成应显示的宽度/涨跌停/成交额，以 daily_bars 为准，指数段缺失为边界项不判矛盾）；08-17 起命中「统计口径：日线仓库对齐」标注的报告按真实核验（`data_consistent`：宽度/涨跌停/成交额/指数四要素与仓库对比）计入，**须含指数行**——item 标记 `aligned_metric`（real/derived），验收文本标注真实报告份数（2026-08-15 升级）；
- 实测结论（2026-08-15，4 份报告）：数据一致性 0/4（全部与仓库矛盾，含符号相反与 08-14 成交额/涨跌停明显异常）；已完成后验 2 份——07-28 看多命中（5 日 +5.06%）、07-23 中性部分命中；08-11/08-14 待后续交易日数据；对齐推演验收 3/4 达标；离线 dry-run 5 份（含 08-17 对齐版模拟）验收 4/5 达标，08-17 按 real 口径计入（与 runbook 预期一致）；
- 局限与建议：报告为市场级、样本仅 4 份；修复前（§10.29 落地前）历史报告宽度/涨跌停来源与日线仓库不一致，历史盘面信号可信度受限——市场统计口径对齐（§10.29）落地后，新报告与仓库同源，可启用自动化方向命中回测；个股/信号级命中待 intraday 信号积累后由 `intraday_signal_review.py` 承接；
- 测试：`tests/test_verify_market_review_hits.py` 13 项（报告解析、判定映射、后验累计、fixture 全流程、对齐版 marker/指数解析、对齐版与仓库一致、仓库外日期不崩溃、指数缺失真实验收不达标等；2026-08-15 追加 3 项：报告顶部并入数据源健康台账摘要的运维联动渲染/空台账提示/main 参数传递）。

### 10.29 市场统计口径对齐（v1.10 收尾 · 大盘复盘数据源修复）

**背景**：§10.28 命中回测发现大盘复盘市场统计（上涨/下跌/平盘、涨跌停、两市成交额）与日线仓库多份矛盾（含符号相反与成交额单位异常），历史盘面信号可信度受限。根因：统计来自实时 provider（TickFlow/tushare daily/akshare spot/efinance），与 `warehouse.duckdb daily_bars`（多源日线）口径不一致。新增 `src/services/market_stats_alignment.py`（只读，无业务依赖）：

- 仓库统计口径：`compute_warehouse_market_stats(trade_date)` 从 `daily_bars` 计算全市场统计——宽度按 `pct_chg` 符号（>0 上涨 / <0 下跌 / 其余平盘）；涨跌停按板块阈值（主板 60/00 ±9.9%、创业板 30 与科创板 68 ±19.9%、北交所 4/8/92 ±29.9%，`limit_count_sql()` 与回测脚本共用单一来源）；成交额 `sum(amount)/1e8` 亿，仅当 amount 覆盖率 ≥99% 时输出（早期日期 amount 缺失不可用）；
- 对齐规则：`align_market_stats(live, trade_date, trading_session)`——盘中或仓库缺目标日期 → 保留 live（标注 `stats_consistency=trading/live_no_warehouse`）；仓库含目标日期 → 以仓库口径覆盖 宽度/涨跌停/成交额（同时修复 provider 成交额单位不一致，如 1.2e12 元误显示为 亿），标注 `stats_source=warehouse` + 交叉核验（宽度 Δpp、涨跌停差、样本数）；
- 接入：`DataFetcherManager.get_market_stats`（`data_provider/base.py`）在 provider 循环后、缓存前调用对齐（懒加载避免循环依赖，异常降级不阻断）；市场复盘当日报告（16:20 仓库刷新后、晚间复盘）即与日线仓库同源；
- 兜底修复（2026-08-15）：实时源全挂时原 `if data:` 守卫跳过对齐，非交易时段面板 `stats_source` 为空；改为空数据也调用对齐——仅当对齐产出真实涨跌统计（live 或仓库兜底）才采用，仓库亦无数据时保持空 `{}`（消费方按缺数据降级，避免 screening/复盘误报 0 家上涨）；
- 指数快照防污染修复（2026-08-15）：08-14 报告「指数段缺失」根因——旧测试用例用仅含 `code` 的退化行且未隔离快照路径，经 `get_main_indices` 成功分支把退化行写入生产快照 `data/cache/main_indices_snapshot.json`，报告生成 live 失败走快照兜底时 `MarketIndex` 组装 KeyError → 指数段空。修复：`_is_valid_index_row`（须含 name 且 current 可解析）在快照写入/读取/返回三处过滤退化行，`market_analyzer._get_main_indices` 字段级 `get` + 跳过无效行；测试隔离快照路径（`test_tickflow_market_review_fallback.py` 等），并补退化行过滤测试（`test_index_snapshot_fallback.py` 4 项、`test_market_stats_cache.py` fixture 对齐 `current` 字段）；
- 报告标注：`MarketOverview.stats_source` 透传，`_get_market_statistics` 记录来源；对齐生效时报告「盘面总览」追加「统计口径：日线仓库对齐」行；
- 交叉核验可视化：对齐时 `stats_cross_check`（live vs 仓库宽度 Δpp、涨跌停差、样本数）随 `MarketOverview` 与结构化 payload `breadth` 透传；报告追加「数据核验」证据行（宽度 Δ ≥15pp 标「异常已修正」，否则「同源校验通过」）；Δpp≥15 时 `_get_market_statistics` 输出结构化冲突告警日志；
- 情绪与面板联动：`MarketSentimentService.classify` 透传 `stats_source`；面板（终端/HTML）市场情绪行在仓库对齐时追加「统计：仓库对齐」标注；
- 冲突告警通知：`run_market_review` 在报告推送后检查 `breadth.stats_cross_check`（单/多市场均支持），宽度 Δ≥15pp 或涨跌停差符号相反时发送独立告警（`route_type=market_stats`，`src/notification_routing.py` 新增同名路由配置 `NOTIFICATION_MARKET_STATS_CHANNELS`，缺省回落全部已配置渠道）；正文含 live vs 仓库 宽度/涨跌停差 明细与影响说明；告警失败不阻断报告流程；
- 类型修正：仓库计数统一 int 化（`up/down/flat/limit_*`），避免 float 触发既有 `:+d` 渲染崩溃（对齐场景实测暴露）；
- 实测：真实仓库 2026-08-14 对齐验证——live(5195/286, 涨停116/跌停7, 成交额1.2e12) → 仓库口径(2212/2593/149, 62/15, 20913.5亿)，与回测口径逐项一致；
- 测试（2026-08-15 校准为实际总数）：`tests/test_market_stats_alignment.py` 8 项（板块阈值、仓库计算（完整/部分 amount 覆盖、缺日期）、对齐覆盖/盘中/缺仓库降级等）+ `tests/test_market_strategy.py` 13 项（含交叉核验透传与告警、报告证据行）+ `tests/test_market_sentiment.py` 7 项（含 stats_source 透传）+ `tests/test_intraday_watch_panel.py` 14 项（含面板仓库对齐标注）+ `tests/test_market_review.py` 35 项（含冲突收集单/多市场、告警渲染、冲突发送/一致不发送）+ `tests/test_market_stats_cache.py` 8 项（含 2026-08-15 新增：实时源全挂→仓库兜底；仓库亦无数据→保持空 {} 防误报）；既有缓存与 fallback 测试以 identity 屏蔽对齐 hook，聚焦原行为。

### 10.30 换手率×量比交叉判定标准（四条铁律 · v1.11）

**背景**：用户实战指南核心——「量比定方向、换手定力度，两者结合再出手」。单看换手率或单看量比都易被骗线：高换手可能是主力对倒出货，高量比可能是试盘假动作；交叉判定可识别主力吸筹、出货与诱多。本次将四条铁律固化为系统标准，日线分析（个股报告）与盘中执行（盯盘信号）共用同一套口径（`src/services/quant/turnover_volume_rules.py`），保证信号语义跨链路一致、台账可回放核验。

| 铁律 | 换手率 | 量比 | 场景判定 | 操作纪律 |
|---|---|---|---|---|
| 一 | >5% | 2~3 | 标准启动信号 | 看准就下手，不犹豫 |
| 二 | 5~10% | 3~5 | 资金持续加码，主升浪酝酿 | 可果断进场，严守纪律 |
| 三 | >10% | >5 | 低位（位置<0.5）大概率吸筹；高位（位置≥0.5）大概率出货 | 低位顺势跟进；高位坚决离场，不做接盘侠 |
| 四 | >5% | <2 | 无新增资金（诱多/出货末端） | 果断离场，晚一秒都要拍断大腿 |

**分档标准**（与 `stock_analyzer.TurnoverStatus` 对齐）：`>50%` 恐慌出逃（新增 `PANIC` 档）、`>25%` 超高风险、`8-25%` 高活跃、`3-8%` 中度活跃（低位=吸筹初期）、`1-3%` 低活跃、`<1%` 死寂。`>50%` 在风控链（`risk_control_service`）与个股分析（`_analyze_turnover`）双链路输出「果断卖出，不存侥幸」。

**判定优先级**（信息量从高到低）：次新开板（上市不足约60个交易日 + 换手≥20%）> 恐慌出逃（>50%）> 量比×换手交叉（换手≥5%）> 位置实战场景链（低位吸筹 / 高位大阴线见顶 / 高位放量出货 / 高位无承接 / 底部死股）。

**高位护栏**：位置 >0.8 时不输出追涨型铁律一/二（避免高位接启动信号），交回位置场景链处理风险；铁律四（资金撤退）与铁律三高位（出货风险）不受护栏限制，任何位置均生效。

**接入链路**：
- 日线/个股分析：`pipeline` 将实时行情 `turnover_rate` + `volume_ratio` 传入 `trend_analyzer.analyze` → `_analyze_turnover` 输出 `turnover_result`（分档 + 场景 + 操作建议），随报告与 `turnover_category` 持久化；
- 盘中执行：`intraday_execution_service._process_stock` 用实时行情换手率×当日量比×盘中高低位置代理做交叉判定——铁律四/铁律三高位**一票拦截入场**（静默，同分数门槛口径）；命中交叉时信号 reason、通知文本、台账 `turnover_cross` 列与盯盘面板均带注记（`换手×量比：<场景>`）；台账旧库缺列时启动自动迁移补列（2026-08-15，`src/storage.py::_ensure_intraday_execution_signal_columns`，幂等）；
- 盯盘面板：`scripts/intraday_watch_panel.py` 当日信号行展示交叉场景标签（终端 + HTML）；
- 选股门禁：`market_scan_service` 每标的打分时计算 `price_position`（120日窗口）与 `turnover_cross`；妖股/稳涨精选对「资金撤退」「出货风险」交叉**一票否决**，追涨型交叉（启动/主升浪/吸筹）进入精选标签。

**验证**：
- `tests/test_turnover_volume_rules.py` 9 项（分档、四条铁律、高位护栏、缺数据容错）；
- `tests/test_stock_analyzer_turnover.py` 16 项（五类换手情形 + 交叉 + 大阴线见顶 + 次新开板）；
- `tests/test_intraday_execution_service.py` 28 项（新增：铁律四拦截入场、铁律一入场 reason 注记与落库 `turnover_cross`）。
- `tests/test_quant_scan_gate_and_mlguard.py` 13 项（新增：铁律四/三高位精选一票否决、追涨交叉标签）。

**待实测**：周一（2026-08-17）盘中用 `scripts/intraday_watch_serve.py --interval 30 --signals 20 --review` 验证面板交叉标签与台账联动；收盘后跑 `intraday_signal_review` 核对交叉信号的后验命中（台账口径）。

### 10.31 四条铁律历史命中回测（v1.11 · 台账验证结论）

**方法**：`scripts/backtest_turnover_volume_rules.py` 对 `warehouse.duckdb` 全市场 A 股日线（2025-04 起，1,618,384 条观测）回测——当日 `turnover_rate` × `volume_ratio`（当日量/前5日均量 shift1）× 120 日高低位置 → 交叉场景分桶，对比 T+1/T+3/T+5 平均收益与方向命中率（完整报表 `reports/turnover_volume_rules_backtest_20260815.md`）。

> **口径更新（2026-09-26）**：样本口径由「沪深 only」扩为含北交所（`A_SHARE_RE` 增加 `43|83|87|88|92`，仍排除 900xxx 沪 B 股）。下表为扩口径前的 v1.11 快照；同参数（2025-04 起）复跑：全样本 1,871,675 条，铁律四 T+5 命中 44.78%、铁律三高 35.99%、铁律一 42.32%、铁律二 40.08%、铁律三低 33.19%，相对基线（49.93%）的**方向结论不变**。

| 场景 | 样本 | T+1 命中 | T+5 命中 | T+5 均值 | 相对基线 |
|---|---|---|---|---|---|
| 全样本基线 | 1,618,384 | 48.8% | 50.6% | +0.58% | — |
| 铁律四 高换手低量比（资金撤退） | 297,406 | 46.2% | 45.8% | +0.26% | **−4.8pp（回避有效）** |
| 铁律三高 高位高换手大放量（出货风险） | 2,225 | 40.2% | 37.6% | −0.81% | **−13.0pp（卖出有效）** |
| 铁律一 换手量比齐升（标准启动） | 18,895 | 43.4% | 43.8% | −0.02% | −6.8pp（追涨负边际） |
| 铁律二 高换手持续放量（主升浪） | 8,143 | 41.4% | 41.7% | −0.32% | −8.9pp（追涨负边际） |
| 铁律三低 低位高换手大放量（主力吸筹） | 418 | 36.6% | 37.5% | −1.18% | −13.1pp（小样本同向） |

**结论（诚实口径）**：
- **回避类规则（铁律四、铁律三高）验证有效**：命中率显著低于基线，负期望稳定——支持选股门禁一票否决与盘中入场拦截的现有行为，不做回退；
- **追涨类规则（铁律一、二、三低）在日线全样本上无正期望**：高换手+高量比更接近情绪高潮而非启动，与系统「防追高」哲学（§三 情绪高潮拦截、§10.9 日线证据分层）互相印证；维持「仅观察标记、不驱动入场决策」定位，入场仍以引擎分 + 量比门槛 + 盈亏比为准；
- 追涨类规则不进入排序加分；后续若引入「5m 粒度 + 分桶校准」再评估其盘中边际（样本极小桶如铁律三低 n=418 仅作参考）。

**测试**：`tests/test_backtest_turnover_volume_rules.py`（合成仓库回放：分桶一致性、聚合口径、场景分布）。

### 10.32 5m 粒度追涨类规则验证（v1.11 · 盘中边际复核）

**方法**：`scripts/analyze_chase_rules_5m.py` 读 `intraday_eval_samples` 台账（4 只标的 2026-06-16~08-14 的 5m 回放，horizon=5 共 7,492 条），按特征归一化口径统计追涨类（放量上攻/放量滞涨、VWAP 高偏离、RSI 超买、高位十字星、大阳线、情绪高潮）与风险类（放量下跌、大阴线、射击之星、MACD 死叉、动量一致向下）的命中率相对基线（46.0%）增益。

**结论（诚实口径）**：
- **追涨类整体 −2.0pp（44.0% vs 46.0%）**：5m 粒度追涨同样无正期望，与日线回测（§10.31）方向一致但幅度弱（日线铁律一 −6.8pp）；
- **追高类特征全部显著负边际**：高位十字星 −12.7pp、RSI 超买 −4.9pp、向上偏离 VWAP 过高 −5.2pp、大阴线 −2.1pp——盘中「情绪追高」是稳定负增益，支持引擎既有的情绪高潮拦截（强买封顶 62 分 / ≥3 旗标转防御）与 VWAP 高偏离 −6 分；
- **风险类在 5m 无显著负边际（+1.0pp）**：与日线（铁律四/三高 −5~−13pp）不同——盘中放量下跌/大阴线更接近均值回归而非趋势延续，印证「日线管方向、分钟管执行」的分层定位（§10.9）；
- **执行层维持现有行为**：追涨型交叉仅作注记（不驱动入场、不参与排序加分），入场仍以引擎分 + 量比门槛 + 盈亏比 + 情绪高潮拦截为准；不因 4 标的样本追加硬风控（防过拟合），**周一实盘积累样本后按同脚本复核**。

**完整报表**：`reports/intraday_chase_rules_5m_20260815.md`。

**引擎加固（v1.11 · 保守下调）**：「放量上攻」特征分值 +10 → 默认 +5（`INTRADAY_VOL_UP_SCORE` 可回退至 10，构造器参数 `vol_up_score` 同效）；分值随特征文本输出（`(+5)`），归因模板不受影响。台账模拟（`scripts/simulate_vol_up_weight.py`，同 4 标的回放）显示：买入档（≥70）命中率 46.9% → 46.8%（1,297 → 1,284 条，移出 13 条命中 53.8%）——当前小样本下影响中性、不伤原有档位区分度；真实边际须待周一实盘积累后按同脚本复核，若移出样本命中率持续高于档内，再评估回调。

**测试**：`tests/test_analyze_chase_rules_5m.py`（合成台账回放：分组命中率、增益口径、渲染）。

### 10.33 测试基线总览（2026-08-15 全量实测）

**口径说明**：§10.x 各节「测试」行标注的项数为对应迭代**当时新增/验证快照**（后续章节追加会在各自小节另行注明）；本节为 2026-08-15 `pytest --collect-only` 全量实测的**当前基线**，后续改动以本节为准，历史快照不再逐段回改。

| 测试文件 | 实测项数 | 归属 § |
|---|---|---|
| `test_intraday_execution_service.py` | 28 | 10.19/10.30（换手×量比交叉、铁律拦截） |
| `test_market_review.py` | 36 | 10.27/10.28/10.29（报告渲染、冲突收集与告警、预检摘要并入推送） |
| `test_prob_calibration.py` | 17 | 10.9/10.10（概率校准） |
| `test_update_signal_stats.py` | 16 | 10.27（信号统计台账） |
| `test_stock_analyzer_turnover.py` | 16 | 10.30（五类换手情形 + 交叉） |
| `test_intraday_watch_panel.py` | 14 | 10.25/10.29（盯盘面板 + 仓库对齐标注） |
| `test_market_strategy.py` | 13 | 10.28/10.29（交叉核验透传与告警） |
| `test_quant_scan_gate_and_mlguard.py` | 13 | 10.30（铁律一票否决、追涨标签） |
| `test_verify_market_review_hits.py` | 14 | 10.28（命中回测后验口径 + 运维联动 + 写盘后刷新三合一运维页） |
| `test_index_snapshot_fallback.py` | 10 | 10.29（指数快照防污染） |
| `test_intraday_verification_service.py` | 10 | 10.9/10.10（评估样本与校准） |
| `test_turnover_volume_rules.py` | 9 | 10.30（分档、四条铁律、高位护栏） |
| `test_market_stats_alignment.py` | 8 | 10.29（市场统计口径对齐） |
| `test_market_stats_cache.py` | 8 | 10.29（实时源→仓库兜底） |
| `test_market_stats_health.py` | 32 | 10.28/10.29（健康台账 + 四小节渲染 + 全页快照） |
| `test_market_regime.py` | 8 | 10.13（regime 分类） |
| `test_market_sentiment.py` | 7 | 10.21/10.29（情绪分桶 + stats_source 透传） |
| `test_analyze_intraday_features.py` | 6 | 10.9（盘中特征） |
| `test_intraday_signal_review.py` | 5 | 10.26（信号×后验命中率） |
| `test_intraday_watch_serve.py` | 5 | 10.25（一站式服务） |
| `test_signal_stats_service.py` | 4 | 10.27（台账调度） |
| `test_backtest_turnover_volume_rules.py` | 4 | 10.31（铁律回测） |
| `test_analyze_chase_rules_5m.py` | 3 | 10.32（5m 追涨复核） |
| `test_pre_market_check.py` | 23 | 运维（开盘前一键预检） |
| `test_pre_market_check_runner.py` | 15 | 运维（预检自动调度 + 推送 + review 空跑） |
| `test_storage.py` | 21 | 10.23 及全库（含锁仓列迁移） |

**相关总量**：上表 26 个文件合计 **319 项**；另有 `tests/test_tickflow_market_review_fallback.py`（市场复盘 fallback 链路）等共用同一数据源防污染基线。
