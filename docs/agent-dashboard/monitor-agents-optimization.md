# 模块化盯盘 Agent 分工架构优化方案

针对首页「智能体盯盘大屏」的 10 单元分工链路，从任务拆分、调度时序、资源分配、结果聚合、可观测五个维度做优化，并给出压测数据与回滚方式。

- 设计基线：[monitor-agents.md](./monitor-agents.md)
- 代码入口：`src/services/monitor_agents/`
- 压测脚本：`scripts/bench_monitor_agents.py`

## 1. 结论摘要

| 项 | 优化前 | 优化后 |
| --- | --- | --- |
| 执行结构 | 固定顺序单线程串行 | 按依赖分层，同层并行 |
| 单单元超时 | 无，慢单元拖垮整链 | 分层等待窗口，超时隔离 |
| 异常重试 | 无 | `error` 状态按策略重试 |
| 熔断 | 无 | 连续失败熔断 + 冷却后半开探测 |
| 投票权重 | 声明权重写死 | 按近期成功率动态收缩 |
| 结果校验 | 仅四价物理自洽 | 跨单元一致性 + 冲突消解 + 标准化 `final` |
| 可观测 | 单元 `elapsed_ms` | 耗时 P50/P95、成功率、排队、阶段耗时、熔断、告警 |
| 取数 | 日线 / 大盘 / 台账串行 | 三者并行 |

压测结论（Windows / Py3.11 / 16 核，详见第 9 节）：

- 取数阶段 P50 从 121.18ms 降到 41.50ms，降幅 65.8%；
- 注入 400ms 慢单元时，整链平均耗时从 402.39ms 降到 65.73ms，降幅 83.7%，四价可用率保持 100%；
- 纯 CPU 微任务（无 I/O）下 DAG 调度固定开销约 1.2ms，优化前后共识分与四价完全一致。

## 2. 现有架构瓶颈

### 2.1 任务拆分粒度

- 现状：10 个单元粒度固定，`min_bars` 统一由各单元声明；「特征层」「裁决层」「产出层」「质量门」混在一条链里，没有层级概念。
- 问题：无法表达「哪些单元可以同时跑、哪些必须等上游」；单单元调试只能靠 `AGENT_PREREQUISITES` 手工补依赖，粒度一改就要同步两处。
- 影响：新增单元只能追加到 `AGENT_RUN_ORDER` 尾部，调度结构不可复用。

### 2.2 子任务调度时序

- 现状：`pipeline.run` 用一个 `for key in plan` 串行调用。
- 问题：7 个特征单元彼此完全独立，却按 1→7 顺序执行；`build_context` 里日线、大盘、台账三次取数也是串行。
- 影响：任一慢单元都会线性拉长整链；取数阶段延迟直接叠加。

### 2.3 资源分配均衡度

- 现状：权重是类常量；无并发上限、无超时、无重试、无熔断。
- 问题：
  - 不稳定单元与稳定单元拿同样的票权；
  - 单个挂死单元没有止损点，只能等它返回；
  - 失败单元不重试，瞬时抖动直接变成降级。
- 影响：整链可靠性取决于最差单元，且不可自愈。

### 2.4 结果聚合一致性

- 现状：共识按 `weight × confidence` 加权平均，`validator` 只校验四价物理约束。
- 问题：
  - 单元 `score` 与 `bias` 可能不自洽（例如 78 分却报 `bearish`）；
  - 单个极端分会直接放大到共识，没有离群处理；
  - 方向分歧只体现在 `agreement` 数字上，没有统一的冲突清单；
  - 共识方向与四价涨跌方向相反时没有跨单元校验。
- 影响：前端拿到的是「多个片段」而不是「一个结论」，质量门只覆盖了最后一环。

### 2.5 可观测体系

- 现状：只有 `AgentOutput.elapsed_ms` 与 `summary` 计数。
- 问题：没有成功率、没有 P95、没有排队等待、没有阶段耗时、没有告警规则。
- 影响：链路变慢或某单元持续失败时，只能靠逐次手点调试台排查。

## 3. 分层任务拆解机制

### 3.1 复杂度分层

| 层级 | 适用范围 | 拆解规则 | 执行方式 |
| --- | --- | --- | --- |
| L0 单单元 | 调试某一个 Agent | 只取目标单元 + `AGENT_PREREQUISITES` 闭包 | 单层执行，用于定位 |
| L1 特征批 | 7 个方向性特征单元 | 无相互依赖，同层并行 | 受 `max_workers` 限制 |
| L2 裁决链 | `consensus` → `ohlc` → `validator` | 强依赖，逐层串行 | 每层一个单元 |
| L3 全链路 | 大屏默认请求 | L1 + L2 全量 | 4 层 DAG |

### 3.2 边界定义

- 单元边界：一个单元只消费 `AgentContext` 与自己的上游输出，禁止横向调用其他 Agent；
- 数据边界：取数只在 `build_context` 发生一次，单元内不触网；
- 状态边界：`ok` / `insufficient` / `skipped` 由单元或注册表决定，`timeout` / `tripped` 由调度层决定，二者不互相覆盖；
- 契约边界：所有单元输出 `AgentOutput`，新增字段只做追加，不改既有字段语义。

### 3.3 依赖关系映射标准

依赖只声明「直接上游」，不写间接依赖，分层由拓扑排序推导：

```python
AGENT_PREREQUISITES = {
    "consensus": ("market", "capital", "sentiment", "breadth", "factor", "scenario", "kline"),
    "ohlc": ("consensus",),
    "validator": ("ohlc",),
}
```

`build_layers()` 反复取出「所有依赖已解析」的单元作为一层，直到剩余为空；若检测到循环依赖，按原计划顺序一次性放行并记录告警，避免死循环。

### 3.4 前后架构对比

优化前：

```
market → capital → sentiment → breadth → factor → scenario → kline → consensus → ohlc → validator
（单线程，10 次串行，无超时/重试/熔断）
```

优化后：

```
layer 0  market | capital | sentiment | breadth | factor | scenario | kline   （并行）
              \______|_________|__________|_________|________|_______/
layer 1                          consensus
layer 2                            ohlc
layer 3                          validator
```

每层结束后统一回写 `ctx.upstream`，再做动态权重调整；下一层只看到完成的上游结果。

## 4. 分工调度逻辑

### 4.1 动态权重

```text
factor = clamp(0.6 + 0.4 × 成功率 − 0.25 × 超时率 − 0.2 × 异常率, 0.6, 1.0)
effective_weight = base_weight × factor
```

- 样本少于 5 次不调整，避免冷启动抖动；
- 只降不升，保证单元之间的相对排序不会被短期波动放大；
- 调整结果写入阶段观测 `weight_adjustments`，不是静默改权重；
- 关闭方式：`DSA_MONITOR_AGENTS_DYNAMIC_WEIGHT=0`。

### 4.2 超时熔断

- 单层共享一个等待窗口 `DSA_MONITOR_AGENTS_TIMEOUT_MS`（默认 4000ms）；
- 超时单元标记 `timeout`，同层其他单元结果照常回写，下游按可用票权重归一化；
- 超时不重试（线程无法安全中断，重试会重复占用预算）。

### 4.3 异常重试

- 仅在单元返回 `error` 时重试，默认 1 次、退避 20ms；
- 重试在工作线程内原地进行，次数写入 `AgentOutput.attempts`；
- 重试耗尽仍失败才计入 `summary.error`。

### 4.4 熔断

- 连续失败（`error` + `timeout`）达到 `DSA_MONITOR_AGENTS_BREAKER_THRESHOLD`（默认 3）后打开；
- 冷却 `DSA_MONITOR_AGENTS_BREAKER_COOLDOWN_S`（默认 60s）内该单元直接标记 `tripped`，不再占用线程；
- 冷却结束后进入半开：只放行一个探测请求，成功闭合，失败重新打开。

### 4.5 资源分配

- 线程池上限 `DSA_MONITOR_AGENTS_MAX_WORKERS`（默认 4），层内并发数不超过该值；
- 取数阶段单独使用最多 3 个线程（日线 / 大盘 / 台账），与计算池隔离；
- `DSA_MONITOR_AGENTS_PARALLEL=0` 时退化为单线程串行，仅用于基线对比或极端弱机。

## 5. 结果校验与合并

### 5.1 投票前消解（`merge.resolve_vote_conflicts`）

1. **分数与倾向不自洽**：以 `score` 为准重算 `bias`（中性带 ±4），并记录 `bias_score_mismatch`；
2. **单点离群**：偏离加权中位数超过 25 分且离群点不超过总票数 1/4 时，向中位数回拉 50%，记录 `outlier_score_pulled`；
3. **大面积分歧**：离群点超过 1/4 时不改写，记录 `multi_outlier_skipped`，交给共识与一致性校验如实呈现，避免多数派吞并少数派。

### 5.2 跨单元一致性校验（`merge.check_consistency`）

| 检查项 | 类型 | 级别 | 判定 |
| --- | --- | --- | --- |
| 多空票权对立 | `direction_split` | warn | 少数方票权占比 > 35% |
| 契约违例 | `contract_violation` | error | 方向性单元 `ok` 但缺 `score` |
| 共识与四价背离 | `consensus_ohlc_divergence` | warn | 共识看多但四价跌（或反向）超过 0.05% |
| 一致度过低 | `low_agreement` | warn | 共识 `agreement` < 0.45 |
| 质量门拦截 | `validator_reject` | critical | `verdict = reject` |
| 无参与单元 | `no_participation` | critical | 没有任何可用方向性单元 |

`conflict_ratio` 同时写入指标窗口，用于告警。

### 5.3 输出标准化

新增稳定的 `final` 字段，作为前端与外部消费的唯一入口：

```json
{
  "final": {
    "algorithm_version": 2,
    "status": "ok",
    "bias": "bullish",
    "score": 74.13,
    "confidence": 0.66,
    "ohlc": {"prev_close": 1, "open": 1, "high": 1, "low": 1, "close": 1, "change_pct": 0, "valid": true},
    "quality": {"verdict": "warn", "issues": [], "warnings": []},
    "consistency": {"conflict_ratio": 0.12, "conflict_count": 1, "resolved_count": 0}
  }
}
```

原有顶层字段（`agents` / `consensus` / `ohlc` / `validation` / `summary`）全部保留，`schema_version` 升到 2，属于向后兼容的追加式变更。

## 6. 可观测体系

### 6.1 指标埋点

| 维度 | 指标 | 来源 |
| --- | --- | --- |
| 单元耗时 | avg / P50 / P95 / max、上次耗时 | `AgentMetrics` 环形窗口（默认 50 次） |
| 成功率 | `runs` / `ok` / `error` / `timeout` / `insufficient` / `success_rate` | 同上 |
| 资源竞争 | `queue_ms`（排队等待）、`attempts`（含重试） | `AgentOutput` |
| 阶段耗时 | 每层 `elapsed_ms`、`width`、`timeout`、`tripped`、`retried` | `payload.stages` |
| 整链 | 平均 / P50 / P95 / max、阶段均值、最近一次结果 | 指标快照 `pipeline` |
| 熔断 | 各单元状态、连续失败数、剩余冷却 | `CircuitBreaker.snapshot()` |

接口：`GET /api/v1/monitor-agents/metrics` 返回 `{metrics, breaker, alerts, config}`。

### 6.2 告警规则

| 规则 | 级别 | 触发条件 |
| --- | --- | --- |
| `agent_circuit_open` | critical | 任一单元处于 `open` |
| `agent_low_success_rate` | warn | 近 ≥5 次成功率 < 80% |
| `agent_latency_high` | warn | 单元 P95 > `timeout_ms × 0.8` |
| `pipeline_latency_high` | warn | 整链 P95 > `pipeline_budget_ms` |
| `consistency_conflict` | warn | 最近一次链路 `conflict_ratio` > 35% |

告警是计算结果，不负责推送；由现有监控/告警通道轮询该接口即可接入。

## 7. 测试验证用例

后端 `tests/test_monitor_agents.py` 共 30 条（原有 10 条 + 新增 20 条），新增覆盖：

- 分层计划：全链 4 层、单单元 1 层、OHLC 调试补齐上游 3 层；
- 并行/串行等价：两种模式的共识分与四价完全一致；
- 超时隔离：慢单元标记 `timeout`，参与数 6/7，四价仍可用，整体 `degraded`；
- 异常重试：首次失败第二次成功，`attempts=2`、`summary.retried=1`；
- 熔断：连续失败打开、冷却后半开、半开只放行一次、成功闭合；
- 熔断止损：第二轮直接 `tripped`，整体 `degraded`；
- 动态权重：低成功率收缩、样本不足不调整、非投票单元不动；
- 冲突消解：bias/score 自洽修正、离群回拉、大面积分歧不回拉；
- 一致性校验：多空对立、共识与四价背离、质量门 `reject`；
- 输出标准化：`final` 字段裁剪与版本号；
- 指标与告警：阶段耗时入库、低成功率告警、熔断开告警、`/metrics` 结构；
- 取数并行：串行 150ms vs 并行 ~50ms，断言并行耗时 < 串行的 75%。

压测（命令见第 9 节）覆盖吞吐、延迟、故障容错三类场景。

## 8. 环境变量

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `DSA_MONITOR_AGENTS_MAX_WORKERS` | `4` | 同层并发上限（1~16） |
| `DSA_MONITOR_AGENTS_TIMEOUT_MS` | `4000` | 单层等待上限 |
| `DSA_MONITOR_AGENTS_MAX_RETRIES` | `1` | `error` 重试次数（0~3） |
| `DSA_MONITOR_AGENTS_RETRY_BACKOFF_MS` | `20` | 重试退避 |
| `DSA_MONITOR_AGENTS_BREAKER_THRESHOLD` | `3` | 连续失败熔断阈值 |
| `DSA_MONITOR_AGENTS_BREAKER_COOLDOWN_S` | `60` | 熔断冷却 |
| `DSA_MONITOR_AGENTS_DYNAMIC_WEIGHT` | `1` | 动态权重开关 |
| `DSA_MONITOR_AGENTS_PARALLEL` | `1` | DAG 并行开关（0 = 串行基线） |
| `DSA_MONITOR_AGENTS_PIPELINE_BUDGET_MS` | `6000` | 整链告警预算 |

参数在进程启动时读取，修改后需重启服务；不写入 Web 设置页。

## 9. 性能预期与实测

### 9.1 压测方式

```bash
.\.venv\Scripts\python.exe scripts/bench_monitor_agents.py --iterations 100 --fault-iterations 10
```

- `pipeline-cpu`：注入 120 根合成日线，对比旧串行路径与 DAG 路径的吞吐、延迟与决策一致性；
- `context-io`：模拟日线 / 大盘 / 台账各 40ms，对比取数阶段串行与并行；
- `fault-tolerance`：注入一个 400ms 慢单元，超时阈值 200ms，对比整链耗时、可用率与止损次数。

### 9.2 实测结果（Windows 10 / Python 3.11.16 / 16 核）

| 场景 | 基线 | 优化后 | 变化 |
| --- | --- | --- | --- |
| 纯 CPU 链路平均 | 1.18ms（847 rps） | 2.38ms（420 rps） | +1.2ms 调度开销 |
| 纯 CPU 决策一致性 | — | 共识分 / 四价一致 | `decision_match=true` |
| 取数阶段 P50 / P95 | 121.18 / 121.46ms | 41.50 / 42.20ms | −65.8% / −65.3% |
| 故障链路平均 | 402.39ms | 65.73ms | −83.7% |
| 故障链路 P50 | 402.39ms | 3.15ms | 熔断后直接跳过 |
| 四价可用率 | 100% | 100% | 持平 |
| 慢单元重复调用 | 10/10 次都等满 | 3 次超时后 7 次直接 `tripped` | 止损生效 |
| 峰值线程数 | 1 | 5（主线程 + 4 worker） | 受 `MAX_WORKERS` 约束 |

### 9.3 目标达成

| 目标 | 预期 | 实测 | 结论 |
| --- | --- | --- | --- |
| 取数阶段延迟 | ≤ 基线 50% | 34.2% | 达成 |
| 故障链路平均耗时 | ≤ 基线 25% | 16.3% | 达成 |
| 四价可用率 | ≥ 95% | 100% | 达成 |
| 纯 CPU 调度固定开销 | ≤ 2ms | +1.2ms | 达成 |
| 优化前后决策 | 完全一致 | 一致 | 达成 |
| 熔断后重复慢调用 | 冷却期内 0 次 | 7/10 次直接跳过 | 达成 |

### 9.4 关于吞吐量的口径

- 生产链路真实耗时由取数（网络 / 本地缓存）+ 计算组成，取数阶段提速 65.8% 直接转化为端到端吞吐提升；
- 纯 CPU 微任务下 DAG 有约 1.2ms 固定开销，吞吐从 847 rps 降到 420 rps；大屏真实负载是 60s 轮询 + 45s 服务端缓存（约 0.02 rps/标的），该开销不构成瓶颈；
- 若部署在极弱机器或明确只需要串行行为，可设置 `DSA_MONITOR_AGENTS_PARALLEL=0` 回到基线路径，功能与契约不变。

## 10. 风险与回滚

- **线程不可中断**：超时只是「放弃等待」，被放弃的单元仍会在后台跑完。靠熔断抑制重复占用，`max_workers` 限制总并发。
- **指标为进程内存态**：多实例部署各进程独立，不跨进程聚合；重启清零。
- **动态权重依赖历史样本**：冷启动前 5 次使用声明权重，行为与优化前一致。
- **冲突消解改变输出**：仅修正自洽性错误与单点离群，大面积分歧不改写；`consistency.resolved_conflicts` 保留全部修正记录。
- **回滚**：
  - 行为回滚：`DSA_MONITOR_AGENTS_PARALLEL=0` + `DSA_MONITOR_AGENTS_DYNAMIC_WEIGHT=0`（回到串行、固定权重）；
  - 代码回滚：本次改动集中在 `src/services/monitor_agents/`（新增 policy / metrics / scheduler / merge）+ pipeline/service/API 接入，回退这四个新模块并把 `pipeline.run` 恢复为顺序循环即可。
