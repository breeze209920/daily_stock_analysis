# OHLC 四价「9:25 盘面重判」与实时动态增强方案

- 日期：2026-12-29
- 状态：P0/P1/P2/P3 已实施（见第 9 节实施记录，含第二轮：盘口/资金流/量能证据、最近 MAPE 接线、盘中临时日线吸筹、无未来函数 walk-forward 回放与分桶校准机制）；真实竞价快照与五档盘口数据源尚未接入，分桶校准经回放验证无净收益、参数文件未启用
- 适用对象：甲乙 K 线分析预测卡、「四价动态预测」块、「实时动态」行、次日四价台账与精度统计
- 关联代码：`src/services/next_day_live_monitor.py`、`src/services/intraday_realtime_pipeline.py`、`src/services/intraday_realtime_factors.py`、`src/services/call_auction_service.py`、`src/services/capital_accumulation/`、`src/services/accumulation_monitor/`、`src/services/intraday_four_price_ledger.py`、`src/services/intraday_rolling_refiner.py`、`apps/dsa-web/src/components/common/NextDayLiveMonitor.tsx`、`apps/dsa-web/src/components/common/KronosNextDayProjection.tsx`

---

## 0. 一页结论

本方案的核心判断是：**固定四价预测失准的主要矛盾是「锚点过时」，而不是模型参数不够多**。固定预测在 T-1 盘后生成，它无法包含隔夜消息、9:15–9:25 集合竞价与 T 日开盘缺口；一旦开盘价偏离预测开盘，最高、最低、收盘会整体平移。因此优化方向应当是：**把「预测当天四价」改为「分时段、以已实现信息为锚的条件重估」**，让固定预测退居为盘前先验，9:25 开盘价被行情确认后立即由「盘面重判」接管当日 H/L/C，并把主力吸筹、竞价结构、盘口与市场状态纳入判断依据。

方案包含三件事：

1. **9:25 盘面重判（Open-anchored Rejudge）**：9:25 后开盘价 O 一旦由实时行情确认（`trade_date=当日` 且 `open>0`），O 即标为「已实现」，不再作为预测项；H/L/C 以 O 为硬锚，结合竞价强度、缺口、波动率状态、主力吸筹区间、板块/大盘与历史条件分布重新计算，输出点估计、置信区间、证据贡献与置信度。
2. **先验失准门控（Prior Gate）**：用「开盘相对预测开盘的偏差」与「最近 N 期收盘 MAPE」给固定预测打分；门控不通过时，固定预测权重归零，只保留为对照展示，当日四价完全由盘面重判给出；门控通过时，固定预测仅以有界权重参与 H/L 中枢。
3. **实时动态三段式增强**：把「实时动态」从现在的「运行高/低/最新 + 动态四价」扩展为「事实层（已实现）/ 推演层（重判与区间）/ 证据层（竞价、吸筹、盘口、资金、板块）」三段，每个数字标注口径、时间戳与证据等级，并遵守「无数据不填数、代理值不冒充真实值」的呈现纪律。

---

## 1. 现状与问题诊断

### 1.1 现状链路（可验证事实，来自仓库代码）

- **固定预测**：由 Kronos 面板或确定性引擎在 T-1 盘后生成，目标日为下一交易日，当日不再变化；台账与面板口径见 `api/v1/endpoints/kronos_ledger.py` 与 `src/services/kronos/service.py`。
- **实时动态**：`build_live_monitor`（`src/services/next_day_live_monitor.py`）把固定预测与实时行情组装成结构化数据；其中 `_dynamic_four_price` 的口径是：开盘取实时行情 `open`（9:25 后确定）；最高/最低用「已实现振幅 / √进度」外推全天振幅，再按 `(1-进度)^EXP` 收缩剩余空间，从现价向两侧铺开并与已实现极值取包络；收盘用「VWAP 为锚、随进度线性切到最新价」的预估，再叠加不超过 ±0.8% 的因子漂移。
- **实时因子链路**：`intraday_realtime_pipeline.run_realtime_pipeline` 负责「接入 → 特征 → 预测 → 打分 → 回测校验 → 风控 → 信号」七阶段，产出有界的 `adjustment`（`extent_scale` 夹在 0.70–1.60，`close_drift_pct` 夹在 ±0.8%），由 `build_live_monitor` 消费。因子来源以五类日线因子与日内衍生特征为主（`intraday_realtime_factors.py`），不含竞价结构、盘口委托与吸筹区间。
- **主力吸筹**：`capital_accumulation.detect` 是基于日线量价的吸筹区间识别（输出区间、评分、weak/medium/strong 分级、早期信号等），`capital_accumulation/data.py` 会在盘中把实时行情并入最后一根日线以感知当日；`accumulation_monitor/engine.py` 根据现价相对活跃区间的位置给出触碰/上破/下破/结构失效等动作信号。当前吸筹信息只在前端「四价动态预测」块内做了一句「动态收盘 vs 吸筹区间」的位置对照（`NextDayLiveMonitor.tsx` 的 `accumulationContext`），并未进入四价数值模型。
- **集合竞价**：`call_auction_service.CallAuctionService.evaluate_auction` 支持接收 `auction_data`（已匹配量、未匹配买卖量、9:20–9:25 量占比、竞价涨跌幅、换手率）并识别五种竞价形态；但 `evaluate_stock` 目前只取实时行情做推算，输出中 `is_fallback` 为真，属于代理估算。
- **评估与校准**：`intraday_four_price_ledger.py` 记录动态预测留痕，`intraday_rolling_refiner.py` 按交易日做无未来函数的在线参数迭代，`intraday_accuracy_monitor.py` 与 `/api/v1/dashboard/ohlc-accuracy` 输出分字段 MAPE、命中率、区间覆盖与定级统计。

### 1.2 用户截图暴露的问题（可验证事实，来自截图）

- 截图 4（精度统计，标的 688112 鼎阳科技，Kronos 口径，20 期）显示：开盘 MAPE 1.84%、最高 3.09%、最低 2.72%、收盘 3.83%；收盘偏离 ≤1% 的占比 15.0%；「高低全包」10.0%；预测带宽/实际带宽 1.11x；定级为精准 3、标准 4、偏离 1、错误 12、待核对 1。
- 截图 4 的明细行显示：12-23 预测收盘 57.18、实际 52.34，收盘偏离 +9.25%（错误）；12-25 预测收盘 51.16、实际 49.25，偏离 +3.88%（偏离）；12-28 预测收盘 48.83、实际 49.35，偏离 −1.05%（错误）。
- 截图 2 显示：12-29 的固定预测为开 48.35、高 50.29、低 47.96、收 49.28，而当日实际为开 50.15、高 52.30、低 49.15、收 50.41。开盘偏差约 +3.72%，全天价格运行在固定预测区间上方；同一张卡片上，动态四价在收盘后收敛到实际值 50.15/52.30/49.15/50.41，而固定预测仍以「仅对照」并列展示。
- 截图 2 同时显示：「主力吸筹 36.34–41.10 强度中」已明显低于现价 50.41，卡片只能给出「已上破吸筹区·不追高·仅参考」的事后位置描述；这说明吸筹信息当前只是展示性对照，没有参与当日 H/L/C 的数值判断。

### 1.3 误差根因（分析判断，属于本方案的设计假设）

- **R1 锚点过时**：固定预测在 T-1 盘后生成，无法吸收隔夜信息与竞价缺口；开盘价本身的 MAPE 已有 1.84%，开盘一旦偏移，H/L/C 会系统性整体偏移。
- **R2 信息缺失**：现有动态四价只使用价格、成交量、振幅等派生量；竞价结构、盘口委托、吸筹区间与强度、板块与大盘状态均未进入数值模型。
- **R3 形态错配**：最高/最低使用对称随机游走与固定指数收缩，无法表达「高开冲高回落」「低开反包」「单边趋势」等日内路径形态；收盘用 VWAP 到最新价的线性加权，在早盘几乎锚在均价上，对趋势日存在系统性滞后。
- **R4 精度门控缺失**：固定预测无论准不准，都以同样权重参与展示与对照，没有「先验失准即退出数值、只留对照」的机制。
- **R5 呈现口径混杂**：实时动态把已实现值、估算值、预测值放在同一视觉层级，且缺少置信区间、数据质量与新鲜度标签，读者难以区分哪些是事实、哪些是推断。

---

## 2. 总体思路

### 2.1 一句话概括

**把「预测当天四价」拆成「盘前先验 + 9:25 盘面重判 + 盘中滚动收敛」三段：开盘价一旦被行情确认即为事实；H/L/C 以开盘价为硬锚，由竞价、吸筹、盘口、市场与波动率状态共同重估；固定预测只在门控通过时作为有界先验，否则降级为对照。**

### 2.2 五条设计原则

- **P1 已实现优先**：开盘价在 9:25 后由行情确认即为事实；盘中运行最高/最低用包络并入已实现极值，模型只负责「尚未走出来的部分」。
- **P2 先验门控**：固定预测参与数值的前提是门控通过；失准时权重归零，绝不让过期先验继续污染当日数值。
- **P3 证据分层**：每个输入标注为「真实 / 代理 / 估算」；代理值（例如由行情推算的竞价形态、由有符号成交额代理的资金方向）不得冒充真实数据，权重按证据等级与新鲜度衰减。
- **P4 有界可解释**：每个因子对 H/L/C 的修正都有上下界与贡献明细，整体可回测、可回滚、可逐项关闭。
- **P5 无未来函数与走步校准**：9:25 重判只使用当时可得的输入；规则系数与条件分位表只由历史台账做 walk-forward 校准，绝不用当日结果反推当日参数。

### 2.3 T 日五段式时序

| 阶段 | 时间窗口（北京时间） | 系统动作 | 对外输出 |
| --- | --- | --- | --- |
| S0 盘前先验 | T-1 15:00 至 T 9:15 | 生成/读取固定预测；准备先验区间与方向 | 固定预测（先验身份） |
| S1 竞价采集 | 9:15–9:25 | 采集竞价快照与形态，只积累证据，不发布当日终值 | 竞价证据（标注真实/代理） |
| S2 开盘定格与重判 | 9:25:00–9:30:30（等待 open 可验证） | 确认 O；执行先验门控；输出盘面重判 v1 | O 为事实；H/L/C 为估计 + 区间 + 置信度 |
| S3 盘中滚动 | 9:30–14:57 | 按检查点或事件更新 H/L/C；同步盘中吸筹与量能 | 重判 vN，随行情收敛 |
| S4 收盘定型 | 14:57–15:00 及盘后 | 以实际值定型，写入双轨台账 | 重判误差 vs 固定预测误差，供校准 |

---

## 3. 所需数据与信息

| 类别 | 具体字段 | 用途 | 现有来源与缺口 | 时效要求与缺失降级 |
| --- | --- | --- | --- | --- |
| 固定预测先验 | 开/高/低/收、目标日、生成时间、模型档位（Kronos/engine/random） | 门控评分；通过时作为 H/L 中枢的有界先验；始终保留对照 | 现有 `kronos_ledger` / `forecast_router` / `ohlc_forecast` | 盘前加载；缺失则跳过先验，直接由盘面重判给出 |
| 实时行情快照 | 最新价、开、高、低、昨收、成交量、成交额、量比、换手率、振幅、`provider_timestamp`、`stale_seconds`、`data_quality` | 确认开盘价、已实现极值、VWAP、进度 | `UnifiedRealtimeQuote`（`data_provider/realtime_types.py`）已含大部分字段 | 新鲜度阈值 60 秒；过期或 `data_quality≠ok` 时降低置信度并提示滞后 |
| 集合竞价结构 | 9:15–9:25 各时点虚拟开盘价、已匹配量、未匹配买卖量、9:20 后不可撤单段量占比、竞价成交额/换手、竞价涨跌幅 | 判断开盘承接强弱、竞价形态，进入重判修正 | `call_auction_service` 已定义 `auction_data` 结构，但当前 `evaluate_stock` 由实时行情推算（`is_fallback=True`）；需接入真实竞价快照源 | 9:20 后数据权重最高；无真实源时降级为「代理」，权重减半且置信度封顶 |
| 盘口五档 | 买一至买五、卖一至卖五价与量、委比、买卖价差 | 仅作短周期（≤5 分钟）的买卖压力证据，不直接决定全天 H/L | `pytdx_fetcher.get_realtime_quote` 返回 `bid_prices/ask_prices`，但 `UnifiedRealtimeQuote` 未纳入，需要扩展适配层 | 无五档时该证据整体缺席，不估算补位 |
| 分时/分钟 K | 分钟 OHLCV、分时路径、VWAP | 已实现振幅、量能折算、路径形态、斜率 | `IntradayFactorEngine` 逐笔摄入；分时接口与 `intraday_verification_service` 已有 | 每次检查点增量更新 |
| 主力吸筹 | 活跃区间 `low/high`、分级 weak/medium/strong、评分、持续天数、早期信号、状态（active/closed）、`zone_break` | 作为支撑/压力候选与路径形态修正；上破/下破改变 H/L 非对称性 | `capital_accumulation.detect` 与 `accumulation_monitor`；当前为日线级，盘中把实时行情并入最后一根日线，需显式输出 `as_of` 与「盘中临时日线」标识 | 吸筹判定每 5 分钟或触及区间时重算；`as_of` 过旧或为临时日线时标注「吸筹判定更新中」并降权 |
| 资金流 | 个股主力净流入/超大单、行业与概念板块资金流 | 作为背景证据解释量价与吸筹，不当作实时触发信号 | `agent_core/adapters/akshare_adapter.py` 的板块资金流、`agent/tools/data_tools.py` 的 `main_net_inflow`；吸筹引擎自身用「有符号成交额」代理资金方向 | 资金流更新频率低，只做背景；代理值必须标注「代理」，缺失不臆造 |
| 市场与板块 | 大盘指数实时涨跌、所属行业/概念涨跌、隔夜外围市场、市场情绪 | 系统性折价/溢价；相对强弱 | `market_context`、`MarketAnalyzer`、`pre_market_service`（隔夜美股/亚太/欧洲与板块预期分）、板块排行 | 竞价阶段与开盘后各取一次；缺失时市场修正系数取 0 |
| 规则与边界 | 涨跌停价、停牌、新股无涨跌幅窗口、除权除息、交易时段 | 硬约束，H/L 不得越界；停牌日不重判 | `src/core/price_limit.py`、`anchor_guard`、交易日历 | 规则不可得时 fail-open 不钳制但标注风险 |
| 校准底账 | 历史「重判 vs 实际」留痕、分桶条件残差、walk-forward 参数版本 | 条件分位表与规则系数的唯一来源 | `intraday_four_price_ledger`、`intraday_rolling_refiner`、`/api/v1/dashboard/ohlc-accuracy` | 每桶最小样本门槛（如 30）未达时使用冷启动先验并标注 |

**开盘价确认的数据质量门槛**（S2 必须先通过）：`trade_date` 等于当日、`open>0`、`open` 落在当日涨跌停区间内、与 `pre_close` 的比值符合板块涨跌幅规则、`provider_timestamp` 与当前时间差在阈值内、与竞价末值相差不超过 1 个最小价位。任一不满足时系统保持「开盘价待确认」，不输出重判 v1。

---

## 4. 具体判断流程

### 4.1 步骤 0：交易日与时段预检

系统先判定当日是否为交易日、标的是否停牌、是否处于无涨跌幅限制的新股窗口。停牌或无有效行情时，系统不执行重判，卡片显示「停牌/无行情，不重判」。该步骤复用现有交易日历与 `price_limit` 规则，不新增判定口径。

### 4.2 步骤 1：确认开盘价（O 定格）

系统从实时行情读取 `open`，逐项校验 3 节列出的质量门槛；校验通过后把 O 写入重判上下文的 `open_realized=true`，并记录 `open_source` 与 `open_confirmed_at`。从此刻起，O 在当日不再变化，任何后续输出都不得改写 O；若行情源稍后修正 O（例如源端回补），系统记录修正事件并重跑重判 v1，同时把修正幅度写入审计日志。

### 4.3 步骤 2：先验失准门控

系统用两个可观测指标给固定预测打分：

- 开盘偏差：`gap_err = |O − P_open| / P_open × 100%`，其中 `P_open` 为固定预测开盘；
- 近期误差：`mape_recent` 取同标的、同模型档位最近 N=5 期已核对台账的收盘 MAPE；样本不足时取全市场同档位中位数，并标注「样本不足，用全市场中位数」。

系统按下式计算先验权重：

```
λ = λ_base × exp(−gap_err / τ1) × exp(−max(0, mape_recent − m0) / τ2)
λ_base = 0.5, τ1 = 1.5%, m0 = 1.5%, τ2 = 1.5%
若 gap_err ≥ 2.0% 或 mape_recent ≥ 2.5%：λ = 0（先验失准，只留对照）
否则 λ 离散化为 {0, 0.25, 0.5} 三档
```

当 `λ=0` 时，当日 H/L/C 完全由 4.4 的盘面重判给出，固定预测只在卡片底部以「仅对照」展示；当 `λ>0` 时，先验仅用于把重判的初始中枢向 `P_high/P_low` 做有界收缩（收缩幅度不超过先验带宽的 25%），不参与 O，也不直接决定收盘。以上阈值均为初始值，需由历史台账 walk-forward 校准，不能视为已验证结论。

### 4.4 步骤 3：盘面重判 v1（9:25 后）

**输入特征向量**（均为 9:25 时点可得）：

1. 缺口：`gap% = (O − prev_close) / prev_close × 100%`，分档为 ≤−3%、−3%~−1%、−1%~+1%、+1%~+3%、>+3%；
2. 竞价强度：竞价涨跌幅、竞价量/昨日全天量、竞价额/昨日成交额、9:20 后量占比、买盘压力比、竞价形态（`call_auction_service` 五形态，附真实/代理标记）；
3. 先验结构：O 相对 `[P_low, P_high]` 的位置（区间内/上破/下破）、先验带宽相对 ATR 的比值；
4. 波动率状态：ATR20%、昨日振幅、近 5 日振幅中位数、布林带宽；
5. 主力吸筹：活跃区间相对 O 的位置（区内/上破/下破）、分级、评分、是否早期信号、`as_of` 是否新鲜；
6. 市场与板块：大盘竞价/开盘涨跌、所属行业涨跌、隔夜外围（`pre_market_service` 的全球综合分与板块预期分）、相对强弱；
7. 规则边界：涨跌停价、停牌、新股窗口。

**计算顺序**：

- **第一步，估计全天振幅**：`A_hat = ATR20% × k0 × f_gap × f_vol × f_auction × f_market`。其中 `k0` 为冷启动系数（初值 1.0），各 `f` 为有界乘子（建议单因子夹在 0.85–1.15，合成后夹在 0.70–1.35），并受涨跌停空间约束。
- **第二步，判定路径形态**：系统按规则把当日归入六类形态之一，并给出上沿占比 `up_frac`、下沿占比 `dn_frac`、漂移占比 `drift_frac`（三者之和体现非对称性）：

| 形态 | 触发条件（示例，阈值待校准） | up_frac | dn_frac | drift_frac |
| --- | --- | --- | --- | --- |
| 高开走强 | gap>+1%，竞价买盘比≥0.6 且 9:20 后量占比≥0.7 | 0.55 | 0.35 | +0.15 |
| 高开冲高回落 | gap>+1%，竞价出现卖压形态或买盘比≤0.35 | 0.55 | 0.55 | −0.15 |
| 低开反包/洗盘 | gap<−1%，竞价缩量（竞价量/昨量≤基准 0.6 倍）且未现卖压形态 | 0.55 | 0.45 | +0.05 |
| 低开续跌 | gap<−1%，竞价放量且卖压形态成立 | 0.40 | 0.60 | −0.20 |
| 平开震荡 | `abs(gap)≤0.5%` 且无强竞价信号 | 0.50 | 0.50 | 0.00 |
| 趋势上破/下破 | O 在固定预测区间之外且竞价量能确认 | 0.60/0.40 | 0.40/0.60 | +0.20/−0.20 |

- **第三步，叠加主力吸筹修正**：系统把活跃吸筹区间当作候选支撑/压力，并按位置施加有界修正：
  - O 位于活跃区间内且分级为 medium 及以上：下沿 `dn_frac` 乘以不超过 0.85 的系数（区间下沿附近视为支撑），收盘漂移向区间中枢回归，修正幅度不超过 ±0.10；
  - O 上破区间上沿：系统不再把区间上沿当压力，上沿占比允许上调不超过 10%，同时收盘漂移向 0 收敛（防止追高式外推）；
  - O 跌破区间下沿：系统标记 `zone_break`，下沿占比上调不超过 15%，收盘漂移转负；
  - 仅有早期信号、或 `as_of` 超过 15 分钟、或基于「盘中临时日线」时，吸筹修正权重减半并标注「吸筹判定更新中」。
- **第四步，合成四价**：

```
H = O + up_frac × A_hat × (1 + adj_up)      adj_up ∈ [−0.15, +0.15]
L = O − dn_frac × A_hat × (1 + adj_dn)      adj_dn ∈ [−0.15, +0.15]
C = O + drift_frac × A_hat × (1 + adj_drift) 且 |C − O| ≤ 0.6 × A_hat
```

  随后执行硬约束：`H ≥ max(O, C)`、`L ≤ min(O, C)`、`L ≤ O ≤ H`、全部价格落在涨跌停内并按最小价位对齐；不满足时系统钳制并记录违规项。
- **第五步，给出区间与置信度**：冷启动阶段系统用 `σ = 0.25 × A_hat` 生成 50% 区间（±0.674σ）与 80% 区间（±1.28σ）；台账分桶样本达到门槛后，改用同桶历史残差的经验分位数。置信度由数据质量（真实竞价/五档加分，代理或缺失不加分）、证据一致性（各因子方向是否同向）、门控结果与时段进度合成，9:25 时点封顶 0.85；使用代理竞价数据时封顶 0.60。
- **第六步，输出贡献明细**：系统为每个因子记录「因子名、作用方向、作用幅度、证据等级、数据时间」，供前端证据层展示与后续归因。

### 4.5 步骤 4：盘中滚动更新（9:30–14:57）

系统在检查点（9:45、10:30、11:30、13:30、14:30、14:57）以及事件触发时重算：价格自检查点变动超过 ±1%、量比超过 2、触及或打开涨跌停、现价触及吸筹区间、板块急拉急跌、行情时间戳跳变。更新规则如下：

- **已实现包络**：`H_t = max(realized_high, O + up_rem)`，`L_t = min(realized_low, O − dn_rem)`；`up_rem/dn_rem` 由剩余半振幅按非对称占比拆分，已实现极值一侧绝不收缩。
- **剩余半振幅**：`remaining = (A_hat / 2) × (1 − progress)^0.5 × s_vol`，其中 `s_vol` 由当日已实现波动相对 ATR 的比值给出并夹在 0.8–1.4；进度接近收盘时 `remaining` 自然趋近 0，重判值收敛到实际高低。
- **非对称倾斜**：系统根据开盘至今斜率、现价相对 VWAP 的位置、盘口与吸筹位置给出倾斜系数 `skew ∈ [−0.3, +0.3]`，令 `up_rem = remaining × (1 + skew)`、`dn_rem = remaining × (1 − skew)`；倾斜系数与幅度均记录贡献。
- **收盘预估**：`C_hat = last + α(VWAP − last) + β·trend_rem + γ·zone_pull + δ·market_rs`，其中趋势项由开盘至今斜率与板块相对强弱构成，吸筹项与市场项均有界；`α、β、γ、δ` 由 walk-forward 校准并随进度变化（尾盘 30 分钟向「最新价」收敛）。现有 `close_drift_pct` 的 ±0.8% 修正被并入该公式，不再与重判叠加，避免二次修正。
- **量能确认**：系统用 `projected_ratio_5d` 折算全天量比，区分「放量突破」「缩量反抽」「放量下跌」，并把它作为置信度与路径倾斜的输入，而不是单独产生方向。
- **吸筹盘中重算**：系统每 5 分钟或触及区间时，用「临时日线」重算活跃区间与触碰/破位状态；只有分级 medium 及以上且 `as_of` 新鲜的判定才参与倾斜与支撑/压力约束，其余仅展示。

### 4.6 步骤 5：收盘定型、双轨留痕与校准回路

15:00 后系统以实际 O/H/L/C 定型，并在台账中同时写入：固定预测四价、9:25 重判 v1、各检查点重判值、最终值、各因子贡献、门控 λ 与数据质量标记。评估端按「固定预测 vs 9:25 重判 vs 盘中检查点」三轨统计分字段 MAPE、≤1% 命中率、高低包络率与 80% 区间覆盖率。校准端按「缺口分档 × 波动率分档 × 竞价形态 × 吸筹状态」分桶，用 walk-forward 更新 `k0`、形态占比与收盘系数；每桶样本不足 30 时系统保持冷启动先验，参数版本化并支持一键回滚。整个校准过程只使用 T 日之前已闭合的样本，严禁使用当日结果反推当日参数。

### 4.7 流程伪代码

```
on_quote(quote):                      # 每次行情推送（去重后）
    if not is_trading_day() or is_suspended(): return "no_rejudge"
    if not open_confirmed(quote):     # trade_date=今日、open>0、在涨跌停内、新鲜
        emit("开盘价待确认"); return
    O = quote.open                    # 已实现，不再变化
    if first_time_today:
        gate = prior_gate(O, fixed_pred, ledger_recent(5))
        state = rejudge_v1(O, auction_evidence(), accumulation(), market(), atr(), gate)
        publish(state)                # O 为事实；H/L/C 为估计 + 区间 + 置信度 + 贡献
    elif checkpoint_due() or event_triggered(quote):
        state = roll_update(state, quote, realized_extremes(quote),
                            remaining_amplitude(state, progress), skew_inputs())
        publish(state)
    if session_closed(quote):
        finalize_and_write_ledger(state, actual_ohlc=quote)
```

---

## 5. 实时动态增强设计（当前交易日）

### 5.1 信息分层

实时动态区块按「事实层 / 推演层 / 证据层」三段组织，替代当前「运行高/低/最新 + 四价 + 一句吸筹对照」的平铺结构：

- **A 事实层（已发生，硬数据）**：开盘价（9:25 后）、最新价、运行最高、运行最低、涨跌幅、振幅、成交量/成交额、量比、换手率、VWAP、行情时间与数据源。每项带「已实现」标识与更新时间。
- **B 推演层（模型估计）**：9:25 重判四价（O 已实现，H/L/C 为估计）、50%/80% 置信区间、收盘预估路径、上涨概率、剩余波动、检查点版本与口径标签。
- **C 证据层（判断依据）**：竞价快照与形态、盘口委比（仅当有真实五档）、主力吸筹区间/分级/位置判定、资金流（带时间与「代理」标记）、板块与大盘相对强弱、量价关系、异动与风险提示。

### 5.2 新增与增强的展示项

| 项目 | 展示内容 | 计算口径 | 数据来源 | 缺失时 |
| --- | --- | --- | --- | --- |
| 竞价快照行 | 竞价涨幅、竞价量/昨量、9:20 后量占比、买盘压力比、竞价形态 | `call_auction_service` 形态识别；真实数据与代理数据分标 | 竞价快照源；无源时为行情推算 | 显示「竞价数据不可用」，不显示估算形态 |
| 开盘定格行 | 开盘价、相对昨收缺口、相对固定预测开盘偏差、门控结论 | `O`、`gap%`、`gap_err`、`λ` | 实时行情 + 固定预测 + 台账 | 开盘未确认时显示「待确认」 |
| 重判结论行 | 重判 H/L/C、置信区间、置信度、口径标签「9:25 盘面重判 v1」、检查点 | 4.4/4.5 公式 | 重判服务 | 无数据时整行隐藏 |
| 主力吸筹行 | 活跃区间、分级、现价位置（区内/上破/下破/破位）、`as_of`、是否临时日线 | `capital_accumulation.detect` + `accumulation_monitor` | 吸筹服务 | 无活跃区间时显示「无活跃吸筹区间」 |
| 盘口行 | 委比、买一/卖一、五档买卖失衡 | 五档量价 | `pytdx_fetcher` 等有盘口的数据源 | 显示「无盘口数据」 |
| 资金与板块行 | 主力净流入（含时间）、行业涨跌、相对大盘强弱、隔夜外围综合分 | 资金流接口；板块行情；`pre_market_service` | 资金流/板块/盘前服务 | 缺失显示「—」并标注来源不可用 |
| 路径行 | 开盘至今涨跌、现价相对 VWAP 偏离、最高回撤、当日振幅/ATR | 实时行情与分时 | 实时行情 | 缺成交额时 VWAP 显示不可用 |
| 异动与风险行 | 突破/跌破固定区间、触及吸筹区、放量异动、触及涨跌停、行情滞后 | 规则触发 | 重判服务 + 行情质量 | 无事件时不占位 |

### 5.3 精准判断与呈现规则

1. **口径三标签**：所有数值必须属于「已实现 / 模型估计 / 代理推算」之一，并在 UI 上可见；系统不得用估算值或代理值冒充实时事实。
2. **时间戳与新鲜度**：每个动态项显示数据时间；超过新鲜度阈值的数值置灰并提示「滞后 N 秒」；行情源切换时标注来源变化。
3. **单一真源**：前端不再自行拼算判断（例如「动态收盘 vs 吸筹区间」的判定下沉到后端），同一卡片只使用后端同一份口径，避免多处数字互相矛盾。
4. **置信度与证据等级挂钩**：使用代理竞价数据时置信度封顶 0.60；无真实五档时盘口项不参与置信度；吸筹基于临时日线时标注「更新中」并降权。
5. **变化驱动提示**：只在关键状态变化时高亮（重判 v1 生成、门控切换、突破/跌破、吸筹触碰、量比跃升、涨跌停），不做无意义数字跳动。
6. **缺失即缺失**：无数据时显示「—/不可用」，不填 0、不显示默认值、不生成占位数字。
7. **涨跌配色**：沿用 A 股惯例，涨红跌绿，与现有界面一致。
8. **布局与折叠**：默认展示事实层与重判结论；证据层按优先级折叠（竞价、吸筹在前，盘口、资金、板块在后），紧凑模式只保留事实层与重判四价。

### 5.4 前后端落点

- 后端：`build_live_monitor` 追加 `rejudge`（重判结果、区间、贡献、门控、检查点）、`evidence`（竞价、吸筹、盘口、资金、板块、质量）与 `realtime_feed`（事实层扩展字段）三组新键；不传重判结果时输出与现有行为完全一致，保持向后兼容。
- 前端：`NextDayLiveMonitor.tsx` 的四价动态预测块接入重判口径与三段式结构；`KronosNextDayProjection.tsx` 的实时动态带展示竞价、吸筹、板块与门控结论；`PredictionPanel.tsx` 的决策辅助消费同一份重判结果；`DashboardOhlcForecastPanel.tsx` 的精度统计增加「9:25 重判」对照列。

---

## 6. 预期效果（验收目标，非收益承诺）

| 指标 | 当前基线（截图 4，688112，20 期，Kronos） | 目标（待 walk-forward 与影子运行验证） | 验证方式 |
| --- | --- | --- | --- |
| 开盘价误差 | MAPE 1.84% | 9:25 后误差为 0（O 为已实现事实，不再是预测项） | 口径定义即可验证 |
| 最高/最低 MAPE | 3.09% / 2.72% | 目标 ≤2.2% / ≤2.0% | 台账双轨统计 |
| 高低全包率 | 10.0% | 目标 ≥50%，且 80% 区间覆盖率落在 75%–85% | 分桶回测 |
| 收盘 MAPE | 3.83% | 9:25 时点目标 ≤2.5%；10:30 后 ≤1.8%；14:30 后 ≤0.8% | 检查点回放 |
| 收盘偏离 ≤1% 占比 | 15.0% | 目标提升（具体阈值由首轮回测确定） | 台账统计 |
| 带宽合理性 | 预测带宽/实际带宽 1.11x | 保持 0.9–1.3x，避免用「放宽带宽」换覆盖率 | 带宽比统计 |
| 时效 | 现有链路预算 <1 秒 | 9:25 后 30 秒内出重判 v1；盘中检查点更新 ≤5 秒 | 链路 `latency_ms` 与前端时间戳 |
| 可解释性 | 动态四价仅有口径一句话 | 每个 H/L/C 给出不少于 3 条证据与贡献明细，全部带时间与证据等级 | 前端验收 |

**必要说明**：上述基线来自用户提供的单标的、20 期截图，样本量小，不能代表全市场或全部模型档位；目标值属于验收目标而非承诺，能否达成取决于竞价/盘口真实数据的可得性、吸筹盘中重算的稳定性以及 walk-forward 校准结果。若竞价只有代理数据、无五档与资金流，重判的提升幅度将明显受限，此时系统应如实标注「代理口径」而不是给出虚高置信度。

---

## 7. 实施路径、改动清单与风险控制

### 7.1 分阶段实施

- **P0 数据与门控**：扩展盘口字段适配（`UnifiedRealtimeQuote` 或独立适配器）；确认竞价快照真实源；实现开盘价确认器与先验门控纯函数（建议新增 `src/services/ohlc_rejudge.py`，纯计算、依赖注入、无 I/O）；补齐属性测试（OHLC 不变量、门控边界、代理数据置信度封顶）。
- **P1 9:25 重判 v1**：实现 `rejudge_v1` 与 `roll_update`；`build_live_monitor` 以可选参数接入（不传时行为不变）；API 追加 `rejudge` 字段；台账写入双轨；扩展 `scripts/audit_intraday_realtime.py` 与 `scripts/bench_ohlc_walkforward.py` 做回放评估。
- **P2 盘中滚动与吸筹融合**：改造 `_dynamic_four_price` 的振幅与收盘模型（把现有 `close_drift_pct` 并入重判公式，避免二次修正）；吸筹服务输出 `as_of` 与临时日线标识；接入盘中吸筹重算；walk-forward 参数版本化与回滚。
- **P3 前端实时动态增强**：`NextDayLiveMonitor.tsx`、`KronosNextDayProjection.tsx`、`PredictionPanel.tsx` 按三段式改造；新增口径标签与证据贡献组件；补齐 vitest 与截图验收；按 `docs/CHANGELOG.md` 的扁平格式追加条目。

### 7.2 验证矩阵

- 后端：`python -m pytest -m "not network"` 定向测试 + 新增属性测试；`python -m py_compile` 与 `./scripts/ci_gate.sh`。
- 前端：`cd apps/dsa-web && npm run lint && npm run build`，以及相关 vitest。
- 回放：用历史台账跑「固定预测 vs 9:25 重判 vs 检查点」三轨对比，确认无未来函数、分桶样本量与覆盖率变化。
- 影子模式：先以开关（例如 `OHLC_OPEN_REJUDGE=1`，默认关闭）只记录不展示，积累样本并验证指标后再切为展示。

### 7.3 风险与回滚

- **数据可得性风险**：竞价真实快照、五档、资金流在不同部署环境可能不可得；系统必须降级为「代理/缺失」并如实展示，不得用估算值填补。
- **过拟合风险**：分桶校准需设最小样本门槛与收缩系数，参数版本化，任何参数变更都需通过 walk-forward 复核。
- **吸筹误读风险**：日线级吸筹判定在盘中重算时可能随行情变化，必须标注「盘中临时日线/更新中」，且只在分级 medium 以上参与修正。
- **兼容性风险**：新增字段一律追加、不删除旧字段；`build_live_monitor` 不传重判参数时保持现有输出与测试不变。
- **回滚方式**：关闭功能开关即恢复现有 `_dynamic_four_price` 口径；台账新增列不影响旧查询；前端新增区块在字段缺失时自动隐藏。

---

## 8. 事实、判断与未知的区分

### 8.1 可验证事实（来自仓库代码与用户截图）

- 固定预测在 T-1 盘后生成、目标日为下一交易日；实时动态的当前口径由 `next_day_live_monitor.py` 的 `_dynamic_four_price` 与 `_expected_day_amplitude` 定义，开盘取实时行情 `open`，高低按「已实现振幅/√进度」外推并按剩余时间收缩，收盘按 VWAP 到最新价加权并叠加 ±0.8% 的因子漂移。
- `intraday_realtime_pipeline.py` 的因子体系以五类日线因子与日内衍生特征为主，`adjustment` 的 `extent_scale` 被夹在 0.70–1.60、`close_drift_pct` 被夹在 ±0.8%。
- `call_auction_service.py` 的 `evaluate_stock` 目前从实时行情推算竞价特征，输出 `is_fallback=True`；`capital_accumulation` 为日线级吸筹识别，盘中会把实时行情并入最后一根日线；`pytdx_fetcher` 返回五档价格但 `UnifiedRealtimeQuote` 未包含五档字段。
- 用户截图 4 显示 688112 近 20 期 Kronos 口径：开盘 MAPE 1.84%、最高 3.09%、最低 2.72%、收盘 3.83%、≤1% 占比 15.0%、高低全包 10.0%、带宽比 1.11x；截图 2 显示 12-29 固定预测 48.35/50.29/47.96/49.28 与实际 50.15/52.30/49.15/50.41 存在明显偏离。

### 8.2 分析判断（本方案的设计假设，需回测验证）

- 误差主要来自「锚点过时 + 信息缺失 + 形态错配 + 缺少门控」，这是根据现有口径与截图样本做的归因判断，尚未做全样本分解。
- 4.4 与 4.5 中的形态系数、振幅乘子、门控阈值（1.5%、2.0%、2.5% 等）、置信度封顶值均为冷启动先验，需用台账 walk-forward 校准后才有实证效力。
- 第 6 节的目标值（如 9:25 收盘 MAPE ≤2.5%、高低全包率 ≥50%）是验收目标，不是已经验证的结果。

### 8.3 当前不知道的事项（不编造）

- 目标部署环境能否稳定获得 9:15–9:25 的真实竞价快照、五档盘口与个股资金流，本方案没有实测数据，无法确认。
- 吸筹引擎在盘中每 5 分钟用临时日线重算的实际耗时与稳定性，尚未做性能测试，无法确认。
- 仅凭 688112 单标的 20 期截图，无法推断全市场、全模型档位的误差分布与改进幅度；需要全量台账回放后才能给出结论。

---

## 9. 实施记录（2026-12-29）

### 9.1 已落地改动

| 文件 | 改动 |
| --- | --- |
| `src/services/ohlc_rejudge.py`（新增） | 纯计算模块：`confirm_open`、`prior_gate`、`rejudge_v1`、`roll_update`、`auction_evidence_from_service`、`accumulation_evidence_from_analysis`、`atr_pct_from_bars`、`prev_amplitude_pct_from_bars`；第二轮补充 `order_book/fund_flow/quote_profile/params` 入参、`gap_bucket` 与 `_calibration_scale` 分桶振幅校准读取、`auction_evidence_from_service` 将 `source=realtime_quote` 判为代理 |
| `src/services/next_day_live_monitor.py` | `build_live_monitor` 新增可选参数 `rejudge_inputs`；未收盘时用重判结果接管 `dynamic_forecast`，收盘后用实际值定型；输出追加 `rejudge` 段；先验失准追加 `prior_stale_rejudge` 提示；不传参数时行为与旧版一致；第二轮透传 `order_book/fund_flow/quote_profile/params` |
| `src/services/intraday_realtime_adapter.py` | 新增 `build_rejudge_inputs`：只复用缓存日线与行情组装竞价（代理标记）、吸筹、市场与波动率证据，不产生额外 IO；第二轮补充 `rejudge_params`（读取 `data/acceptance/ohlc_rejudge_params.json` 或 `OHLC_REJUDGE_PARAMS_JSON`，按 mtime 缓存）、`recent_close_mape`（读台账近 5 期收盘 MAPE，`verified>0` 才采用）、`_order_book_from_quote`、`_fund_flow_from_sources`，并将当日实时行情并入临时日线重算吸筹（`provisional=True`，标代理且权重减半） |
| `api/v1/endpoints/jiayi_score.py` | `/live` 在线程池内为每只标的组装重判输入并传入 `build_live_monitor`，单票失败降级 |
| `apps/dsa-web/src/api/jiayiScore.ts` | 新增 `JiayiRejudge` 类型与 `rejudge` 字段 |
| `apps/dsa-web/src/components/common/NextDayLiveMonitor.tsx` | 新增「9:25 盘面重判」区块：重判四价、门控标签、置信度、收盘 80% 区间、证据行（真实/代理/缺失，最多 8 条）；`amplitudeSource=rejudge` 文案 |
| `scripts/bench_ohlc_rejudge_walkforward.py`（新增） | 无未来函数 walk-forward 回放：逐日截断日线生成固定预测，对照 9:25 重判（无竞价/盘口/市场数据时按缺失处理），输出分字段 MAPE、≤1% 命中率、高低全包率、门控分组与分缺口桶校准比例；`build_params` 输出 `gap_bucket_shrinkage`（`SHRINK_M=30`，scale 夹 0.80–1.30）参数文件 |
| `tests/test_ohlc_rejudge.py`（新增） | 31 例：开盘确认、门控边界、重判 OHLC 不变量、吸筹位置修正、先验有界收缩、盘中滚动收敛、证据映射、`build_live_monitor` 接入与收盘定型、适配层证据组装、盘口漂移与缺失、资金流仅证据、量能画像、校准振幅缩放与夹界、临时日线吸筹标代理、walk-forward 小样本运行 |
| `apps/dsa-web/src/components/common/__tests__/NextDayLiveMonitorRejudge.test.tsx`（新增） | 2 例：重判区块与证据层渲染；缺省隐藏 |

### 9.2 验证情况

- 后端：`pytest tests/test_ohlc_rejudge.py` 31 passed；`tests/test_next_day_live_monitor.py` 43 passed；`tests/test_intraday_realtime_integration.py`、`tests/test_intraday_realtime_pipeline.py`、`tests/test_intraday_rolling_refiner.py` 合计 29 passed；`tests/test_jiayi_live_reference.py`、`tests/test_event_loop_nonblocking.py` 退出码 0；`py_compile`、`flake8`（改动文件）、`ruff BLE001` 通过。
- 前端：新增测试 2 passed；`NextDayLiveMonitor.test.tsx` 通过；`tests/ui_governance.test.ts` 7 passed；定向 `eslint` 与 `tsc --noEmit` 无报错；`npm run build` 构建成功（56s，仅既有 chunk 体积警告），构建改写的 `static-stage/index.html` 已还原。
- 回放（第二轮）：`scripts/bench_ohlc_rejudge_walkforward.py` 在本地仓库日线上回放 8 只标的、5320 个交易日步，耗时约 60.1s，`skipped=0`，结果写入 `data/acceptance/ohlc_rejudge_walkforward.json`（该目录被 `.gitignore` 忽略，不入库）。历史日线不含集合竞价、五档盘口、资金流与大盘数据，这些因子在回放中按缺失处理，因此回放结论只反映「缺口 + 波动率 + 吸筹（上一完整日线） + 最近 MAPE 门控」的贡献。

| 指标（5320 步） | 固定先验 | 9:25 重判 | 变化 |
| --- | --- | --- | --- |
| 开盘 MAPE | 0.5523% | 0.006% | 开盘价在重判中为已实现值，误差仅来自最小报价单位取整 |
| 最高 MAPE | 1.0738% | 0.8666% | −0.2072pp |
| 最低 MAPE | 0.9396% | 0.7631% | −0.1765pp |
| 收盘 MAPE | 1.3482% | 1.2164% | −0.1318pp |
| 收盘偏离 ≤1% 占比 | 52.99% | 55.55% | +2.56pp |
| 高低全包率 | 7.44% | 28.50% | +21.06pp |

- 门控分组：通过组 4739 步（89.08%）固定先验收盘 MAPE 1.1745% → 重判 1.1171%，高低全包 28.97%；未通过组 581 步（10.92%）固定先验 2.7655% → 重判 2.0265%，高低全包 24.61%。未通过组降幅更大，说明「开盘偏差 ≥2.0% 或近 5 期收盘 MAPE ≥2.5%」的门控能把先验明显失准的交易日筛出来。
- 分桶校准：回放给出各缺口桶的振幅缩放比例（`gt_3` 1.30、`le_-3` 1.2958、`m1_p1` 0.9916、`m3_m1` 0.9196、`p1_p3` 1.0644、全局 1.0238）。用该参数复跑全量回放后，重判收盘 MAPE 1.2162%（未校准 1.2164%）、最高 0.8672%（0.8666%）、最低 0.7594%（0.7631%）、高低全包 28.05%（28.50%），综合无净收益；因此删除 `data/acceptance/ohlc_rejudge_params.json`，不启用校准参数，只保留参数读取机制与回放脚本，待真实竞价/盘口数据接入后再评估。
- 全量离线套件（第二轮）：`pytest -m "not network" -n auto` 共 8063 项，首次运行 5 项失败，其中 2 项与本次改动相关并已处理——`test_check_repo_hygiene` 因设计文档放在仓库根目录触发「根目录新增临时 md」棘轮，已将文档移入 `docs/ohlc-rejudge-live-monitor-design-2026-12-29.md` 后通过；`test_tencent_baostock_properties` 命中 `safe_int("INF")` 溢出（`data_provider/realtime_types.py`），已改为非有限浮点回退默认值并补回归用例。其余 3 项与本次改动无关：`test_price_limit_consistency` 2 项因 `exchange_calendars` 的 XSHG 日历仅到 2026-12-31、测试构造 2027-01-04 未来日期越界而失败（环境日历数据限制，待日历更新）；`test_platform_sync_performance::test_favorites_crud_throughput` 并行负载下耗时阈值波动，单独复跑通过。其余 8051 项通过、7 项跳过。
- 未验证项：真实 9:15–9:25 竞价快照与五档盘口数据源尚未接入（当前竞价证据为 `call_auction_service` 由行情推算的代理值，置信度封顶 0.60，五档与资金流依赖上游行情字段是否提供）；分桶校准在无竞价/盘口数据下未体现净收益，实际线上效果待影子模式回放验证。

### 9.3 已知边界

- 阈值（2.0% / 2.5% / 形态系数）为冷启动先验，回放已验证门控方向有效，但分桶校准未获净收益，阈值尚未据此调整。
- 吸筹证据在第二轮已改用「缓存日线 + 当日实时行情」合并后的临时日线重算（`provisional=True`），标记为代理且权重减半；其盘中每 5 分钟重算的耗时与稳定性仍未做性能测试。
- 资金流与五档证据只在行情字段实际提供 `bid_volumes/ask_volumes`、`main_net_inflow` 等字段时才可用，缺失时 `fund_flow_available=False`、`bid_ask_available=False`，前端证据层如实显示缺失，不补位。
- 回放使用历史日线，无法验证竞价与盘口因子的增益；回放结论仅覆盖缺口、波动率、吸筹与门控。

---

## 参考资料（MLA）

- 用户提供截图 1：《当前查看·鼎阳科技 688112 实时卡片》，2026-12-29，Clipboard_Screenshot.png。
- 用户提供截图 2：《甲乙K线分析·预测 2026-12-29 与实时动态》，2026-12-29，Clipboard_Screenshot-1.png。
- 用户提供截图 3：《鼎阳科技 688112 核心洞察与下交易日预测 OHLC》，2026-12-29，Clipboard_Screenshot-2.png。
- 用户提供截图 4：《四价预测精度统计（688112，Kronos，20 期）》，2026-12-29，Clipboard_Screenshot-3.png。
- Daily Stock Analysis. `src/services/next_day_live_monitor.py`. 2026. Local repository, `D:/local repo/MAC/Numerous/daily_stock_analysis_clean`.
- Daily Stock Analysis. `src/services/intraday_realtime_pipeline.py`、`src/services/intraday_realtime_factors.py`、`src/services/call_auction_service.py`、`src/services/intraday_rolling_refiner.py`. 2026. Local repository.
- Daily Stock Analysis. `src/services/capital_accumulation/engine.py`、`src/services/capital_accumulation/data.py`、`src/services/accumulation_monitor/engine.py`. 2026. Local repository.
- Daily Stock Analysis. `apps/dsa-web/src/components/common/NextDayLiveMonitor.tsx`、`apps/dsa-web/src/components/common/KronosNextDayProjection.tsx`、`apps/dsa-web/src/api/jiayiScore.ts`. 2026. Local repository.
- Daily Stock Analysis. `data_provider/realtime_types.py`、`data_provider/pytdx_fetcher.py`、`src/services/pre_market_service.py`. 2026. Local repository.
