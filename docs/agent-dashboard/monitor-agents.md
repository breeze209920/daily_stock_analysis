# 模块化盯盘 Agent

首页「智能体盯盘大屏」背后的处理链路。10 个 Agent 单元各自独立取数、计算与输出特征，统一汇入共识 → OHLC 优化 → 校验质量门，最终产出次日四价预测。

## 1. 定位与选型

- 目标：把原先耦合在单个面板里的盯盘逻辑拆成「单职责、可独立启停、可单独调试」的单元，并让所有单元的输出共同服务于一个明确的终点——**OHLC 预测的精度与稳定性**。
- 选型：仓库已有 GitHub 开源调研结论（[open-source-evaluation.md](./open-source-evaluation.md)）。结论是**不引入新的重型运行时依赖**，按 Qlib 的分层特征 / OpenBB 的 provider 适配 / TradingAgents 的多角色协作思路自建轻量编排，四价核心复用仓库既有 `src/services/ohlc_forecast.py`，精度反馈复用 Kronos 次日台账。故本模块属于「二次开发 + 自主实现」，不新增 pip 依赖。
- 精度口径：[ohlc-accuracy-report.md](./ohlc-accuracy-report.md)。

## 2. 10 个单元

| key | 名称 | 职责 | 方向性 | 权重 |
| --- | --- | --- | --- | --- |
| `market` | 大盘 | 指数趋势、外围与大盘锚 | 是 | 0.14 |
| `capital` | 资金 | 量比、OBV 斜率、量价配合 | 是 | 0.13 |
| `sentiment` | 情绪 | 连板 / 热度、波动放大 | 是 | 0.12 |
| `breadth` | 盘面 | 区间位置、影线、跳空 | 是 | 0.11 |
| `factor` | 因子 | 动量、均线偏离、多周期一致性 | 是 | 0.14 |
| `scenario` | 情景 | 乐观 / 中性 / 悲观三价与概率 | 是 | 0.12 |
| `kline` | K线 | 均线结构、周线趋势、形态 | 是 | 0.14 |
| `consensus` | 共识 | 加权投票、分歧度、方向裁决 | 否（裁决） | 0 |
| `ohlc` | OHLC | 共识注入 → 四价预测 → 一致性校验 | 否（产出） | 0 |
| `validator` | 校验 | 质量门：物理自洽、置信度、异常拦截 | 否（质量门） | 0 |

只有 7 个方向性单元参与投票；`consensus` / `ohlc` / `validator` 权重为 0，不参与方向裁决，避免自我引用。

## 3. 依赖链与分层调度

```
layer 0  market | capital | sentiment | breadth | factor | scenario | kline   （并行）
              \______|_________|__________|_________|________|_______/
layer 1                          consensus
layer 2                            ohlc
layer 3                          validator
```

- 依赖只在 `AGENT_PREREQUISITES` 声明直接上游，`build_layers()` 用拓扑排序推导分层；`AGENT_RUN_ORDER` 仍是展示与兜底顺序。
- 同层单元并行执行，并发上限由 `DSA_MONITOR_AGENTS_MAX_WORKERS` 控制；单层共享一个等待窗口（`DSA_MONITOR_AGENTS_TIMEOUT_MS`），超时单元标记 `timeout`。
- 单元返回 `error` 时按策略重试；连续失败达到阈值后熔断，冷却期标记 `tripped`。
- 单单元调试按 `AGENT_PREREQUISITES` 自动补齐上游，例如调试 `ohlc` 会先跑 7 个特征单元与 `consensus`。
- 任意单元异常 / 超时 / 熔断 / 停用 / 数据不足都不阻断下游：下游按「可用票权」自动重归一化，不会把缺失当作看空。
- 完整方案与压测数据见 [monitor-agents-optimization.md](./monitor-agents-optimization.md)。

## 4. 统一输出契约

每个单元都返回同一个 `AgentOutput`（`src/services/monitor_agents/base.py`）：

| 字段 | 说明 |
| --- | --- |
| `key` / `label` / `dimension` | 单元标识 |
| `status` | `ok` / `insufficient` / `skipped` / `error` / `timeout` / `tripped` |
| `score` | 0~100 的方向分（50 为中性） |
| `bias` | `bullish` / `bearish` / `neutral` |
| `confidence` | 0~1 |
| `weight` | 有效权重（动态权重开启时可能低于声明权重） |
| `features` | 扁平特征，直接给前端展示 |
| `payload` | 结构化结果（OHLC 四价等嵌套数据放这里） |
| `notes` / `error` / `elapsed_ms` | 供调试控制台展示 |
| `queue_ms` / `attempts` | 调度观测：排队等待时长、执行次数（含重试） |

`status` 的语义边界：`ok` / `insufficient` / `skipped` 由单元或注册表决定，`timeout` / `tripped` 由调度层决定；`tripped` 表示熔断器跳过，不等同于单元自身失败。

`AgentContext` 负责一次性装填日线、大盘日线、来源标记与可选台账标定，单元之间不互相取数，保证「取数一次、计算多次」。

## 5. 共识 → OHLC 优化链路

0. **投票前消解**：`merge.resolve_vote_conflicts` 先修正 `score` 与 `bias` 不自洽的票（以分数为准）；
   仅当离群点不超过总票数 1/4 时把偏离加权中位数 25 分以上的单点回拉 50%；
   若离群点本身是大面积分歧，则不改写，交由一致性校验如实呈现。
1. **共识**：仅在 `status=ok` 的方向性单元间投票，票权为 `weight × confidence` 并归一化；
   输出 `score`、`bias`、`agreement`、`participation`、逐票 `contribution` 与 `risk_flags`；
   `tilt_pct` 上限 `CONSENSUS_MAX_TILT_PCT=2.4`，与四价预测的推理倾向上限对齐。
2. **OHLC**：把共识折算成 `build_ohlc_forecast` 的 reasoning（`score` / `action` / `weekly_trend`），
   走既有链路（ATR 振幅 → 大盘锚 → 适用时按核心规则裁剪涨跌幅 → 四价物理自洽 → 置信度定级）。
   市场类型、板块、可用的股票名称及目标交易日共同决定限制：非 A 股和上市初期豁免窗口不生成虚假的涨跌停区间；主板 ST 只有在名称信息可用时才按 ±5% 识别，不能仅凭代码猜测。
3. **精度阻尼**：读取 Kronos 次日台账近 30 天 MAE / MAPE 统计（至少 10 条已验证样本），
   按 `damping = max(0.6, min(1.0, 1 - (mape_mean_pct - 1) * 0.08))` 收缩相对 50 的偏移：
   `score' = 50 + (score - 50) × damping`。历史偏差越大，倾向越向中性收敛，避免连续同向误判放大抖动。
4. **Kronos 模型参考混合**：读取该标的最新可用台账四价（只读、不触发模型推理），
   仅当「目标日晚于最新 K 线」且「锚点收盘与最新收盘偏差 ≤ 0.5%」时，把模型收盘涨跌幅按
   25% 权重与集成漂移混合：`drift = 0.75 × (0.35 × 动量 + 0.65 × 倾向) + 0.25 × 模型涨跌幅`。
   过期预测、锚点不一致、无留存一律跳过，回退纯集成口径；回执见
   `ohlc.optimizer.kronos_reference` 与 `ohlc.model_reference`。
   至此 Kronos 与多单元集成形成双向校准：**模型预测值 + 模型历史精度**都参与集成四价。
5. **逐单元贡献透明化**：`ohlc.optimizer.contributions` 按「票权占比 → 评分倾向 → 0.65 漂移通道」
   折算每个方向单元对收盘漂移的贡献（%），控制台单元卡片直接展示；
   动作 / 周线倾斜与 35% 动量通道不归属单一方向单元，不作拆分。
6. **校验**：`pass` / `warn` / `reject` 三档。`reject` 时整体状态为 `blocked`，`warn` 不等同于降级；
   只有 `error` / `timeout` / `tripped` 才计入 `degraded`。校验的告警阈值：单边振幅 > 1.5%、置信度 < 0.35、四价顺序不自洽等。
7. **一致性合并**：`merge.check_consistency` 跨单元检查多空票权对立、契约违例、共识与四价背离、
   一致度过低与质量门拦截，结果写入 `payload.consistency`（含 `conflict_ratio` / `conflicts` / `resolved_conflicts`）；
   `merge.finalize` 再产出统一消费面 `payload.final`（状态 / 方向 / 分数 / 四价 / 质量 / 一致性摘要），
   原有顶层字段全部保留，`schema_version` 升为 2。

> 台账不可用、样本不足或读取异常时直接跳过阻尼（`damping=1.0`），预测链路照常输出。

## 6. 独立启停与调试

### API（`/api/v1/monitor-agents`）

| 方法 | 路径 | 用途 |
| --- | --- | --- |
| GET | `/agents` | 10 个单元清单、权重、执行顺序、启停状态 |
| POST | `/agents/{key}/toggle` | 独立启停（Body `{"enabled": true/false}`），内存态 |
| POST | `/run/{code}?refresh=` | 执行完整链路 |
| POST | `/agents/{key}/run/{code}?refresh=` | 只跑目标单元及其上游，返回执行轨迹 |
| GET | `/metrics` | 单元耗时 P50/P95、成功率、排队、阶段耗时、熔断状态与告警 |

所有响应沿用 `{"success": true, "data": ...}` 包装。服务层对同一标的 45s 缓存；启停变化或 `refresh=true` 立即失效。
运行类端点（`/run/*`）会触发真实计算并写缓存，使用 POST 以避免被预取、爬虫或跨站 GET 误触发。

### 环境变量

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `DSA_MONITOR_AGENTS_ENABLED` | `1` | 总开关。设为 `0` 时上述接口统一返回 404，大屏回落演示序列 |
| `DSA_MONITOR_AGENTS_DISABLED` | 空 | 部署级默认停用的单元，逗号分隔 key（如 `capital,scenario`） |
| `DSA_MONITOR_AGENTS_MAX_WORKERS` | `4` | 同层并发上限（1~16） |
| `DSA_MONITOR_AGENTS_TIMEOUT_MS` | `4000` | 单层等待上限，超时单元标记 `timeout` |
| `DSA_MONITOR_AGENTS_MAX_RETRIES` | `1` | `error` 状态重试次数（0~3） |
| `DSA_MONITOR_AGENTS_BREAKER_THRESHOLD` | `3` | 连续失败熔断阈值 |
| `DSA_MONITOR_AGENTS_BREAKER_COOLDOWN_S` | `60` | 熔断冷却秒数 |
| `DSA_MONITOR_AGENTS_DYNAMIC_WEIGHT` | `1` | 按近期成功率收缩票权 |
| `DSA_MONITOR_AGENTS_PARALLEL` | `1` | DAG 并行开关，`0` 回到串行基线 |
| `DSA_MONITOR_AGENTS_PIPELINE_BUDGET_MS` | `6000` | 整链告警预算 |

其余调度参数（`RETRY_BACKOFF_MS`）与告警规则见 [monitor-agents-optimization.md](./monitor-agents-optimization.md#8-环境变量)。

运行期启停是内存态，不写回 `.env`，进程重启后回到环境变量定义的默认值。

## 7. 前端

- `apps/dsa-web/src/api/monitorAgents.ts`：统一 camelCase 解包。
- `apps/dsa-web/src/hooks/useMonitorAgents.ts`：页面可见时 60s 刷新；总开关关闭后停止轮询；启停成功后本地更新清单并重跑链路。
- `apps/dsa-web/src/components/home/AgentSkillConsole.tsx`：大屏下方折叠控制台，展示每单元状态点 / 分数 / 启停按钮，点击单元名可单跑并查看特征、payload 与执行轨迹。
- `apps/dsa-web/src/components/home/AgentTradingScene.tsx`：
  - 环形 9 节点 + 中心共识核心改为读取真实结果，无数据时才回落演示动画；
  - K 线卡片在四价齐全时追加一根虚线「预测」蜡烛；
  - 日志条与行情滚动带分别接入真实执行轨迹与共识分数；
  - 底板 / 面板 / 房间 / 桌面等**实体色**走 `DARK_SURFACE` / `LIGHT_SURFACE` 双表（`sf()`），不再对深色面板做 HSL 反相，修复亮色主题泛白；语义色（涨跌红绿、强调色、文字）仍由 `DARK_PALETTE` / `LIGHT_PALETTE` 分发。

## 8. 验证

```bash
.\.venv\Scripts\python.exe -m pytest -m "not network" tests/test_monitor_agents.py
.\.venv\Scripts\python.exe scripts/bench_monitor_agents.py --iterations 100 --fault-iterations 10
cd apps/dsa-web && npm run lint && npm run build
cd apps/dsa-web && npx vitest run src/components/home/__tests__/AgentTradingScene.test.tsx
```

后端用例覆盖：注册表 10 单元、启停可逆、未知 key、全链路四价合法、停用后参与数下降、单单元只跑依赖、空 bars 降级、故障隔离、台账阻尼、自定义 registry 不污染全局；
以及分层计划、并行/串行决策等价、超时隔离、异常重试、熔断打开与半开恢复、熔断止损、动态权重、冲突消解、一致性校验、`final` 标准化、指标与告警、取数并行。

## 9. 已知边界

- 日线取数依赖既有 `api/v1/endpoints/kline.py` 通道；取数失败时各单元返回 `insufficient`，整体状态为 `unavailable`。
- 台账阻尼需要至少 10 条已验证样本，新标的前期不生效。
- 启停状态不落库，多实例部署时各进程独立。
- 指标、熔断状态、动态权重样本均为进程内存态，重启清零；多实例不跨进程聚合。
- 超时是「放弃等待」，被放弃的单元线程仍会在后台跑完；重复占用由熔断与 `MAX_WORKERS` 抑制，不做强杀。
- 大屏环形图仍是 canvas 静态布局，节点不支持拖拽 / 缩放。
