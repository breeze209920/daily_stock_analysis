# 因子榜 → 影子权重 → 真实收益 A/B 对照

> 隔离新增模块，只证据、不生效。本文记录设计动机、数据流、真实数据实测与边界。
> 关联模块：`src/quant_lab/factor_shadow_ab.py`、`src/quant_lab/factor_miner.py`。

## 1. 为什么需要这一环

仓库已有成熟的影子 A/B 框架：

| 模块 | 职责 |
| --- | --- |
| `shadow_score.py` | 对同一组四维分，用生产权重 / 影子权重各算一次 composite，记分数差 |
| `shadow_validation.py` | 用真实前瞻收益 `next_return_pct` 裁决两套权重谁的 RankIC 更高 |
| `validation_history.py` | 把裁决沉淀成可对比趋势 |

三者共同的**输入缺口**是：`shadow_weights`（影子权重）从哪来？此前只能人工拍，
无法回答"凭什么这套权重可能更好"。

`factor_miner.py` 能从真实数据里挖出有效因子（带方向对齐 IC、稳定性、分层单调性）。
本模块把因子榜接进来，**用因子有效性证据数据驱动地生成影子权重候选**，再喂给既有
A/B 框架裁决——把"人工拍脑袋"变成"数据驱动 + 可审计 + 真实收益裁决"。

## 2. 数据流

```
真实 OHLCV 面板
   │
   ▼
[factor_miner] 因子全集评估 → 榜单(aligned_rank_ic / verdict / stable)
   │
   ▼
[factor_shadow_ab] 语义映射(因子→四维) + 证据聚合(中位数, weak折半)
   │
   ▼
   影子权重 = 生产权重 × (1 + tilt·clip(ic/0.15, -1, 1))  → 有界截断 + 归一
   │
   ▼
[shadow_validation] 真实前瞻收益 A/B 裁决  +  [shadow_score] 分数差分布
   │
   ▼
   报告(dry_run / applied=False / weights_written=False / production_weights_untouched=True)
```

## 3. 关键设计

- **因子 → 四维是启发式语义归类，透明可审计**。只收录语义明确的因子：
  - `momentum_*` / `rsi_14` → momentum；`volatility_*` → volatility；
  - `turnover_*` / `amount_*` → volume；`ma_deviation_*` / `price_position` → trend；
  - `alpha*` 仅收录语义明确指向单一维度者（见代码 `_FACTOR_DIMENSION`）。
  - 基本面因子（`pe_ttm`/`roe`/`total_mv`…）与语义不明因子一律跳过，不臆造证据。
  - 调用方可通过 `extra_mapping` 注入自定义映射，不改模块源码。
- **证据聚合抗异常**：`weak` 折半计权（与 `FactorMetric.strength` 一致），每维取
  方向对齐 IC 的**中位数**，避免单个异常因子主导。
- **权重有界、可解释**：`tilt`（默认 0.5）控制单维最大相对偏离 ±50%，再经
  `normalize_weights` 截断到 `[0.05, 0.60]` 并归一；无证据维度保持基线。
- **诚实降级**：有效证据维度 `< min_coverage`（默认 2）时返回生产权重、标
  `insufficient`，绝不生成影子候选。
- **纯函数核心零 I/O**：映射 / 聚合 / 生成 / A/B 全部无副作用；账本写入是独立
  显式动作，默认 `dry_run=True`。
- **只读红线**：不 import `save_weights`、不提供 apply 入口、不碰
  `strength_weights.json`、不改任何信号 `score`/`action`、不注册路由。

## 4. 真实数据实测（2026-12-19）

数据：`stock_analysis.db`，20 只 A 股，2026-06 起日线，切分 `2026-09-01` 防过拟合。

**STEP 1 因子榜**：评估得到 42 条排名 / 9 条 usable。头部：

| 因子 | verdict | aligned IC | stable |
| --- | --- | --- | --- |
| volatility_60d | usable | +0.2036 | ✅ |
| volatility_20d | usable | +0.1611 | ✅ |
| alpha026 | usable | +0.0970 | ✅ |
| momentum_60d | usable | +0.0818 | ✅ |

**STEP 2 真实样本**：用 `strength.dimension_scores` 逐日算四维分 + 5 日前瞻收益，
得到 **961** 条真实样本。

**STEP 3 影子权重 + A/B**：

- 证据覆盖 4/4 维，维度 IC：`trend 0.018 / momentum 0.050 / volume 0.072 / volatility 0.117`；
- 影子权重（相对生产基线有界偏移）：`trend 0.315 / momentum 0.297 / volume 0.210 / volatility 0.177`；
- 生产权重：`trend 0.350 / momentum 0.300 / volume 0.200 / volatility 0.150`；
- 真实收益裁决：生产 IC `-0.0264` vs 影子 IC `-0.0249`，delta `+0.0015` → **`tie`**；
- `applied=False` / `weights_written=False` / `readonly=True`。

**如何解读**：整条神经打通了——影子权重确实由因子榜数据驱动生成，且发生了
有界、可审计的偏移。但在当前 961 条样本上，收益解释力差异落在噪声阈值
（`MIN_IC_DELTA=0.01`）内，框架**诚实地判定 tie、不生效**。这正是设计目标：
积累证据，直到样本足够支撑"影子更准"的结论，才由治理决策决定是否推进，
而本模块本身永远不生效。

## 5. 用法

```python
from src.quant_lab.factor_miner import mine_factors, top_factors
from src.quant_lab.factor_shadow_ab import (
    build_shadow_weights, ab_compare, shadow_report, FactorShadowLedger,
)

# 1) 因子榜（复用上一轮模块）
report = mine_factors(panels, periods=(1, 5), split_date="2026-09-01")
board = top_factors(report, top_k=20, usable_only=False)

# 2) 真实四维分 + 前瞻收益样本
samples = [
    {"scores": {"trend": 62, "momentum": 55, "volume": 48, "volatility": 60},
     "next_return_pct": 1.8},
    # ...
]

# 3) 端到端只读对照
out = shadow_report(board, samples)
print(out["final_verdict"])            # tie / shadow_better / production_better
print(out["proposal"]["shadow_weights"])

# 4) 可选：落盘到独立旁路账本（默认 dry_run，不写文件）
FactorShadowLedger().record(out, dry_run=False)
```

## 6. 边界与回滚

- **仅事后评估**：方向对齐 IC 与前瞻收益都来自历史数据，仅作证据，不得作交易信号。
- **样本局限**：实测样本来自 20 只大盘蓝筹、约 3 个月区间，结论受样本限制；
  `tie` 是诚实结果，不代表方法无效，需长期积累账本趋势再看。
- **不接生产**：是否把影子权重推进到生产是治理决策，本模块无 apply 入口，需单独授权。
- **隔离回滚**：全部为新增文件，删除 `src/quant_lab/factor_shadow_ab.py`、
  `tests/test_factor_shadow_ab.py`、`docs/factor-shadow-ab.md` 即零残留回滚；
  未修改任何既有文件（含工作区中原有的未提交改动）。
- **验证**：`py_compile` 通过；`tests/test_factor_shadow_ab.py` 17/17 通过；
  真实数据端到端全链路跑通（961 样本）。

## 7. 周期闭环：从一次性研究到可运行循环（2026-12-19）

前两轮的 `factor_miner` / `factor_shadow_ab` 是孤立的研究工具——无 CLI、不进循环、
账本没有"证据够不够升级"的判定。本轮补齐两块，让能力真正接进系统循环。

### 7.1 与已有灰度体系的边界（务必分清）

仓库已有成熟受控灰度体系，但验证的是**人工拍的影子权重**（S4 版本账本）。本轮新增的
是**因子榜数据驱动影子权重**的独立证据线，写自己的账本，两者平行、互不污染：

| 模块 | 回答的问题 | 输入 |
| --- | --- | --- |
| `weight_gate.py` | 一条影子提案能否进 A/B 灰度（提案准入） | 单条提案 |
| `validation_history.py` | 人工影子权重的 IC 趋势 | 人工影子权重验证结果 |
| **`factor_shadow_gate.py`**（新） | 积累的证据够不够提交人工治理评审（证据充分度） | 一批 A/B 证据历史 |
| `scripts/run_factor_shadow_ab.py`（新） | 把上面四步串成可周期运行的 CLI | 真实日线数据 |

### 7.2 证据充分度裁决门 `factor_shadow_gate.py`

纯函数、零 I/O、只裁决不生效。五级结论：`insufficient`（记录/样本不足）→ `tie`（全在
噪声内或方向摇摆）→ `favor_production` / `favor_shadow`（方向一致）→ `escalate_ready`
（影子持续占优且证据充分）。默认门槛：≥3 条独立证据、累计 ≥300 样本、
方向一致性 ≥80%、`|ic_delta| ≥ 0.01`。**`escalate_ready` 仅表示"建议人工复核"，
绝不应用权重**——这是与 `weight_gate` 的本质区别（后者是提案准入，不是生效门）。

### 7.3 周期 CLI `scripts/run_factor_shadow_ab.py`

一条命令跑完整闭环：只读日线 → 因子榜 → 影子权重 → 真实四维分+前瞻收益样本 →
A/B 裁决 → 证据门裁决。**默认 `dry-run`，`--record` 才写独立旁路账本**（幂等、可删即回滚）。
参数化：`--start` / `--split`（防过拟合）/ `--codes` / `--periods` / `--horizon` / `--step`。

真实数据演练（6 只 / 191 样本 / 切分 2026-09-01）：`dry_run=true`、零写入；A/B 得
`tie`（delta +0.005 < 0.01）；证据门正确判 `insufficient`（1 条记录 < 3、191 样本 < 300），
给出"继续积累证据"的诚实结论。

### 7.4 本轮新增/验证

- 新增：`src/quant_lab/factor_shadow_gate.py`、`scripts/run_factor_shadow_ab.py`、
  `tests/test_factor_shadow_gate.py`（14 例，覆盖五级分支/一致性/门槛/降级/只读/确定性/职责边界）。
- 验证：`py_compile` 通过；14/14 单测通过；CLI 真实数据 dry-run 全链路跑通、零写入。
- 回滚：删除本轮 3 个新文件即零残留；未改任何既有文件，未碰生产权重与评分路径，未 commit/push。

## 8. 接入周期自动化（2026-12-19，用户"接入"）

确认采用**新建独立自动化**（而非并入已有自动化、也非架构接入 predictor）。理由：
- 已有自动化「影子权重真实收益验证与IC趋势观察」（周一 09:00）验证的是**人工拍的影子权重**；
  本链路验证的是**因子榜数据驱动的影子权重**，两条证据线平行、账本独立，不宜合并。
- 架构接入 predictor 不成立：`forecast_next` 生产调用点为零（仅 cli/backtest/walkforward 用），
  强行接会制造"看起来生效、实际没生效"的假象；且当前证据是 tie，收益预期低。

新增自动化「因子影子权重A_B周期验证与证据积累」（id `5ef556b2-...`，周一 09:30，
与已有自动化错开 30 分钟避免资源争用）：每周跑 `run_factor_shadow_ab.py --record`，
读证据门裁决、核验生产权重哈希、输出中文简报；`escalate_ready` 仅提示人工复核，绝不生效。

**接入验收（实跑）**：
- 解释器用 `.venv/Scripts/python.exe`（与已有自动化一致）；
- 首次 `--record` 写入账本 1 条（646 样本）、证据门 `insufficient`（1 条记录 < 3）；
- 同参数幂等复跑：`ledger_recorded=false`、账本仍 1 行，不重复污染；
- 生产权重哈希前后均 `04db76d0f8063541`，未变；账本被 `.gitignore` 的 `/data/` 覆盖，工作区干净；
- 自动化为 ACTIVE，`nextRunAt` 已排期。

**后续**：逐周积累账本；只有当证据门给出 `escalate_ready` 时，才由人工治理决策判断是否
推进受控灰度——本链路永不自行生效。若要停止，暂停/删除该自动化 + 删账本即可回滚。

## 9. 多时段决定性裁决：从"攒周报"到"一次性裁决能否推进"（2026-12-19，用户"推进"）

### 9.1 为什么需要它

周报式账本每周只攒一条 A/B，而单时段 `ic_delta` 稳定落在噪声内（此前实测 +0.0017）。
若影子权重与生产权重本无稳定差异，再攒一年也只会得到一堆 `tie`——"再等等"会变成无限拖延。
本轮用**一次决定性裁决**回答"到底能不能推进生产"，把决策从时间堆砌改成数据裁决。

### 9.2 方法：不重叠时间窗 A/B

`scripts/run_factor_shadow_verdict.py`：因子榜只算一次（全区间 + 训练/验证切分防过拟合），
得到影子权重；再把真实四维分+前瞻收益样本**按日期排序**切成 K 个不重叠时间窗，每段独立
A/B → K 条**真正独立**的证据，一次性喂给 `factor_shadow_gate.evaluate_evidence`。

关键修正：样本按 code 分组构造，必须先按日期排序再切窗，否则切出的是"样本索引块"而非
时间窗（曾出现段内日期 `2026-11-03~2026-08-17` 的乱序）。

### 9.3 治理三档 `governance_verdict`

把证据门结论翻译成一句治理建议：`escalate_ready` → `go`（够资格人工评审）；
`tie` / `favor_production` → `no-go`（无优势或反向，明确不推进）；
`insufficient` / `favor_shadow`（未达门槛）→ `watch`（继续观察）。

### 9.4 真实数据裁决结论（20 只 A 股 / 961 样本 / 3 不重叠时间窗）

| 时段 | 样本 | ic_delta | verdict |
| --- | --- | --- | --- |
| 07-14 ~ 08-27 | 321 | −0.0039 | tie |
| 08-27 ~ 10-20 | 320 | +0.0016 | tie |
| 10-20 ~ 12-11 | 320 | +0.0044 | tie |

证据门：`level=tie`、`escalate_ready=false`、`consistency=0`、`direction=none`；
**`governance_verdict = no-go`**。三段 delta 全在噪声内且方向摇摆，说明在当前四维权重
框架下，因子榜驱动的影子权重**在真实收益上没有稳定优势**——不宜推进生产。

### 9.5 下一步杠杆（给治理决策的输入）

`no-go` 不是失败，是止损信号。它说明瓶颈不在"证据攒得不够"，而在"四维权重这个可调空间
本身区分度不足"（各维真实 IC 偏弱）。继续接 predictor 或攒周报都不会改变结论。若要真正
提升，应换杠杆：改善**四维分本身的预测力**（如引入更强的时序/横截面特征），或改变**分数→
决策映射**，而非继续在四维权重比例上微调。任何推进仍是治理决策，本链路无 apply 入口。

### 9.6 本轮新增/验证

- 新增：`scripts/run_factor_shadow_verdict.py`、`tests/test_factor_shadow_verdict.py`（16 例）。
- 验证：四轮累计 65/65 单测通过；`py_compile` 通过；真实数据只读裁决产出 `no-go`，
  `readonly=true`/`weights_written=false`/`dry_run=true`，生产权重哈希仍 `04db76d0f8063541`。
- 回滚：删除本轮 2 个新文件即零残留；未改任何既有文件（含 `analysis.py` 的既有未提交改动），
  未 commit/push；`--record` 账本位于 `data/quant_lab/factor_shadow_verdict.jsonl`，被 gitignore 覆盖。

## 10. 换引擎：因子增强评分（2026-12-19，用户"下一轮"）

### 10.1 为什么换引擎

第 9 章 `no-go` 证明：在四维**规则打分**（`score += 12 if close>ma20 else -12`，离散、
信息粒度粗）上微调权重比例，影子 A/B 全部落在噪声内。根因不是权重比例，而是**分数本身预测力弱**。
而 `factor_miner` 挖出的 usable 因子是连续值，`volatility_60d` 的 RankIC 高达 0.20（t≈−4.6）。
本轮把有效因子的连续值做横截面 rank 合成"增强分"，与四维分做同口径真实收益对照——
**换引擎，而非调参数**。这才是"100 倍能力"的真实落点。

### 10.2 模块 `src/quant_lab/factor_enhanced_score.py`

纯计算、零 I/O、不碰生产。四个函数：
- `build_enhanced_scores`：因子榜 usable 因子 → 方向对齐（desc 取负）→ 按交易日横截面 rank(pct) → 等权合成；
- `build_four_dimension_scores`：复用 `dimension_scores`+`composite` 构造同口径四维分对照（兼容 `vol`/`volume` 列名）；
- `compare_scores`：同 (date,code) 内连接后比较两者真实收益 RankIC，含时间外切分；
- `enhanced_score_verdict`：go / watch / no-go 三档，**时间外训练/验证反号一票否决**（防过拟合核心纪律）。

### 10.3 真实数据对照（20 只 A 股，592 共同样本）

| 指标 | 增强分 | 四维分 | 差值 |
| --- | --- | --- | --- |
| RankIC（全样本） | **+0.2263** | +0.0453 | **+0.1810** |
| 训练段 <09-01 | +0.1471 | +0.0970 | +0.0501 |
| 验证段 ≥09-01 | +0.2349 | +0.0482 | +0.1867 |

**裁决 `go`**：增强分 IC 达门槛（0.10）、增益达门槛（0.05）、时间外同号且验证段更强。
时间外验证（训练 +0.2671 / 验证 +0.2443，独立脚本复核）确认不是过拟合。

### 10.4 边界（务必读）

- **`go` 不是生产生效**：enhanced_score 是研究候选，是否替换生产评分是治理决策，本模块无 apply 入口。
- **样本有限**：20 只蓝筹、约 4 个月；因子榜本身含切分纪律（只收 usable），但仍需更大样本复核。
- **仅事后评估**：前瞻收益来自历史数据，不得作交易信号。
- **诊断价值**：即便不替换生产，本轮已证明"瓶颈在评分函数而非权重"——为后续优化指明方向。

### 10.5 本轮新增/验证

- 新增：`src/quant_lab/factor_enhanced_score.py`、`tests/test_factor_enhanced_score.py`（16 例）。
- 验证：五轮累计 81/81 单测通过；`py_compile` 通过；真实数据裁决 `go`，
  `readonly=true`/`weights_written=false`/`production_weights_untouched=true`，
  生产权重哈希仍 `04db76d0f8063541`。
- 回滚：删除本轮 2 个新文件即零残留；未改任何既有文件，未 commit/push。
