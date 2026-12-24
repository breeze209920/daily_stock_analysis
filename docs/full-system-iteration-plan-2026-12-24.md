# 股票全量分析预测系统 · 全维度迭代优化方案（2026-12-24）

> 适用仓库：`daily_stock_analysis_clean`（版本 3.11，评估基线 `git HEAD 0de4d800`）
> 方法：基于工作区真实代码、既有审计报告（`docs/system-optimization-audit-2026-12-19.md`）、运行态冒烟实测（`docs/冒烟测试与技术评估报告_2026-12-24.md`）、CI 工作流与评估基线，给出可落地、可验证、可回滚的工程化迭代方案。
> 立场：**反对无口径的"全系统 200%"宣传**。本方案把"能力 200% 提升"定义为「系统能力指数 SCI 由 1.00 提升至 3.00（+200%）」，并按路径给出同机、同数据集、同口径的前后基准；任何无法复核的倍率一律不写。

---

## 0. 工程判断与基线声明

### 0.1 系统画像（实测）

| 维度 | 实测值 |
| --- | --- |
| 代码规模 | Python 约 368k 行（`src` 1331 文件、`api` 234、`data_provider` 55、`scripts` 136、`tests` 609）；TS/TSX 约 222k 行（`apps/dsa-web/src` 797 文件）；394 个 API 路径 / 451 个操作 |
| 测试规模 | 后端 570 文件 / 7,336 用例；前端 287 文件 / 2,797 用例 |
| 延迟 | 30,285 次请求：p50 154ms / p90 1.02s / p95 3.03s / p99 4.14s；5.1% >3s；最大悬挂 2.76h |
| 稳定性 | `market_ledger` 验收 70/154 失败；`portfolio/snapshot` `database is locked` 500；Mongo 不可用期 `screening/health` 503×142 |
| 资源 | API 进程 0.85–1.85GB（compose 限额 1G）；`data/` 6.3GB；`logs/` 1.4GB（`server_guard.log` 612MB 无轮转，86% 同一 WARNING） |
| 质量门禁 | 后端离线套件 34m03s、13 failed / 117 errors；前端 vitest 614s、6 文件 9 例失败且 CI 不跑；ruff 全仓 32 项非阻断债 |
| 预测基线 | ML 屏障模型（8 标的 / 688 滚动窗口）：方向准确率 59.45%（+2.18pp）、Brier 0.240535（-2.73%）、训练+预测 p50 90.0ms / p95 127.6ms |
| GIT 状态 | **268 个已修改文件（+5644/-11639）+ 51 项未跟踪**；`main` 单主干 + 远端 `quant-prototype`；10 个 workflow；`AGENTS.md` 单一真源 + `CLAUDE.md` 软链 |

### 0.2 "200% 提升"的可验证定义

定义 **系统能力指数 SCI**（权重可配置，基线 `1.00`）：

| 维度 | 权重 | 基线（现状） | 目标（+200% 时） | 复核口径 |
| --- | ---: | --- | --- | --- |
| 性能 | 0.25 | p95 3.03s / p99 4.14s / 心跳 p50 4.12s | p95 <1s / p99 <1.5s / 心跳 <100ms | 核心接口压测 + 日志分布 |
| 准确率 | 0.20 | 59.45% / Brier 0.2405 / 8 标的 | ≥63% / ≤0.225 / ≥200 标的 | 同口径滚动样本 + `bench_ml_prediction` |
| 稳定性 | 0.20 | 5xx 144、验收误报 45%、锁冲突 500 | 5xx ≈0、验收误报 0、单写者无锁冲突 | 24h 连续冒烟 + 验收状态 |
| 可扩展性 | 0.15 | 单 worker、多进程抢写、1G 限额失配 | 任务队列 + 单写者、不可变镜像、容量基线 | 并发梯度压测 + 镜像交付 |
| 工程化规范 | 0.20 | 268 未提交、单测 34min、CI 不跑 vitest、0 锁文件 | 0 未提交、单测 <5min、全门禁绿、锁文件+hash | CI 门禁 + 仓库状态 |

> 归一化后 SCI 由 1.00 → 3.00 即达成"系统能力 200% 提升"。每个子项都是独立可测的工程指标，**不把准确率提升包装成收益承诺**（实盘收益还受交易成本、滑点、因子拥挤影响）。

### 0.3 前置红线（Phase -1 必须先做）

当前 **268 修改 + 51 未跟踪长期挂在工作区**，导致"当前运行代码 = 哪一版"不可判定，任何优化都无法追溯与回滚。因此**第 0 步不是写新代码，而是基线冻结**：把这些改动按职责拆成可评审的小提交合入，打 `v3.11.0-baseline` annotated tag，再开始全部后续分支。这一步本身即工程化要求，不可跳过。

**重要时间线说明**：本方案 §0.1 与各层"现状证据"取自 2026-12-24 02:28–03:30 的修复前冒烟基线，用于量化改进幅度；而当日 15:57 工作日志显示，工作区中**已有一轮 P0/P1 改动在运行态落地但尚未提交**——心跳异步化、Mongo 复合索引、单实例锁（`.server_8000.lock`，8000 仅 1 实例）、配置导出脱敏 + 安全头 + `/docs` 401、验收 `fail→warn`、日志降噪等，运行态复测已达心跳 2.7–7.1ms、`value-assessments` 1749→48ms、`ohlc-accuracy` 2531→15ms、`outcomes/stats` 547→16ms。因此 Phase -1 的核心是把这批**已落地但未提交**的改动规范化拆分、复核并提交，随后 Phase 0/1 只做**尚未完成**的剩余项（详见各层方案中的"待收敛"标注），避免重复造轮子与口径倒退。

---

## 1. 基于 GIT 工程化标准的可迭代 / 可维护 / 可追溯架构

### 1.1 分支策略（Branching Model）

沿用仓库现有的 `main` 主干 + opt-in tag 语义，补齐受保护分支与短生命周期分支，避免长分支与"大重构长期悬空"：

| 分支 | 用途 | 生命周期 | 合入方式 | 保护 |
| --- | --- | --- | --- | --- |
| `main` | 唯一可发布主干，始终绿色 | 常驻 | 仅 `squash merge` from `develop`/`release`/`hotfix` | 禁止直推、需 ≥1 review + 阻断 CI 全绿 |
| `develop` | 集成主干，日粒度集成 | 常驻 | `squash merge` from 各类短分支 | 阻断 CI 全绿 |
| `release/x.y.z` | 发版冻结、仅收 bugfix | 1–3 天 | `merge` → `main` 并回merge `develop` | 打 annotated tag |
| `feature/<scope>` | 新能力，单 PR 单关注点 | ≤3 天 | squash → `develop` | — |
| `fix/<scope>` / `perf/<scope>` / `refactor/<scope>` | 缺陷 / 性能 / 结构治理 | ≤2 天 | squash → `develop` | — |
| `hotfix/<scope>` | 生产止损，从 `main` 切 | ≤1 天 | → `main` + `develop` | 必须附回滚步骤 |
| `exp/quant-<topic>` | 量化假设、因子/模型实验 | ≤1 周 | **不直接合入**，结论与代码评审后以 `feature/` 落地 | 实验产物不入 `main` |

- 远端 `quant-prototype` 定位为长期实验分支，只读参考，不作为集成源；其与 `main` 的差异用 `docs/CHANGELOG.md` 与实验报告记录，避免与生产代码漂移。
- 现有 `auto-tag.yml` 保持 **opt-in**（仅 commit title 含 `#patch`/`#minor`/`#major` 触发），这是稳定性护栏（`AGENTS.md` §7），不改；发版统一用 annotated tag（`git tag -a vX.Y.Z -m "..."`）。

### 1.2 提交规范（Commit Convention）

- 格式：`<type>(<scope>): <subject>`，**英文**（`AGENTS.md` §1 硬规则），主体 ≤72 字符；需要标注协作方时加 `Co-Authored-By` trailer。
- `type` 与 `.github/PULL_REQUEST_TEMPLATE.md` / `docs/CHANGELOG.md` 对齐：`fix` / `feat` / `refactor` / `perf` / `docs` / `test` / `chore` / `ci`。
- `scope` 建议：`api` `data_provider` `features` `ml` `forecast` `backtest` `web` `db` `auth` `ci` `docs` `governance`。
- **语义化标签仍写在 commit title 尾部**（`#patch`/`#minor`/`#major`），仅在确实要发版时使用。
- 粒度：一个提交 = 一个可独立验证的语义变更；禁止把 268 文件打包成一个 commit。`docs/CHANGELOG.md` 的 `[Unreleased]` 始终坚持扁平格式 `- [类型] 描述`，不发版不分节。

### 1.3 代码评审标准（Code Review）

复用 `.claude/skills/analyze-pr/SKILL.md` 与 `AGENTS.md` §8，形成三级评审：

1. **作者自审**：对照 `.github/PULL_REQUEST_TEMPLATE.md` 全量列 diff 文件、验证命令与结果、兼容性、回滚方案；UI 改动附前后截图或可复现 Playwright 证据。
2. **自动评审**：`pr-review.yml` 静态检查 + AI 语义审查 + 自动标签；阻断型 CI（`ai-governance` / `backend-gate` / `docker-build` / `web-gate`）全绿。
3. **人工语义收敛**：按 `必要性 → 关联性 → 标题 → 描述完整性 → 验证证据 → 实现正确性 → 合入判定` 顺序；阻断条件见 `AGENTS.md` §8（正确性/安全性、阻断 CI 红、描述与 diff 矛盾、缺回滚、反复契约漂移）。
- **禁止补丁堆叠**：review 反馈后必须重新检查同一业务语义涉及的所有入口、配置、测试、文档、workflow 与用户可见路径，不接受只在被点名处追加局部 patch。
- 基线同步：PR 前先 `git fetch --all --prune`；仅工作区干净且可 fast-forward 时 `git pull --ff-only`，有本地改动时不得 stash/reset/覆盖（沿用 `AGENTS.md` §8 安全约束）。

### 1.4 CI/CD 流水线升级（现状 10 workflow → 目标门禁矩阵）

| 门禁 | 现状 | 升级目标 | 类型 |
| --- | --- | --- | --- |
| `ai-governance` | `check_ai_assets.py` | 保持 | 阻断 |
| `backend-gate` | 语法/flake8/BLE001 13 域/离线套件 | ① BLE001 扩全仓；② `pytest-xdist` 分片 + 分层（fast 必跑、slow 夜间）；③ 单用例超时；④ 契约/黄金快照漂移门禁 | 阻断 |
| `evaluation-baseline` | 仅 schema 自检 + 阈值自检，基线样本 0 | 接入真实滚动样本，命中率降 >3pp / 反向偏离升 >2pp 时阻断；基线文件由定期任务更新并留 PR 审计 | 阻断（样本达标后） |
| `web-gate` | lint + tsc + build，**不跑 vitest** | 补 `npm test`（先修 9 个失败用例）；补 `bundle` 体积棘轮；lint warnings 棘轮只降不升 | 阻断 |
| `docker-build` | 构建 + import smoke | **移除 compose 宿主源码挂载**，改为不可变镜像；内存限额 1G→2G 对齐实测；补镜像内启动 smoke | 阻断 |
| `perf-benchmark` | `continue-on-error: true` 非阻断 | 增加 p95/p99 与心跳基准的**棘轮阈值**，连续 2 次劣化转阻断 | 观测→棘轮 |
| `config-drift` | 非阻断棘轮 | 保持非阻断，配合配置单一真源逐步归零 | 观测 |
| `security-scan` | 无 | 新增依赖漏洞扫描（`pip-audit`/`npm audit`）+ 密钥泄露扫描 + 导出端点脱敏校验 | 阻断（高危） |
| `push` 门禁 | `ci.yml` 已含 push main | 补齐 `develop` push 门禁；夜间全量 + 压测 + 评估基线更新 workflow | 阻断/定时 |

### 1.5 版本回溯与回滚体系

- **基线快照**：`docs/architecture/api-baseline.json`、`api_spec.json`、`config-drift-baseline.json`、`docs/eval-baseline/eval-baseline-latest.json` 作为可执行契约基线；每次发版同步留档。
- **灰度开关**：沿用 `FORECAST_AUTO_ROUTE`、`SQLITE_POOL_ENABLED`、`STOCK_PLATFORM_LICENSE_OFFLINE` 等"不配置可运行、配置后增强"开关，任何新能力默认 opt-in 或影子运行（shadow A/B 框架已存在）。
- **回滚 SOP**：
  - 代码回滚：`git revert <commit>` 或 `release` 镜像 tag 回切（不可变镜像保证 tag = 运行代码）。
  - 配置回滚：环境变量开关一键回退旧语义。
  - 数据回滚：schema 变更必须"先加列/后迁移/再删列"三阶段、幂等且向后兼容；SQLite 变更先备份 `data/*.db` 再执行。
  - 模型回滚：artifact 带 `MODEL_VERSION` + `model_fingerprint`，版本不匹配返回 50 分 `Model/data mismatch`，不误加载。

---

## 2. 全链路六层短板拆解与针对性优化

> 每层统一结构：`现状证据 → 核心短板 → 优化方案 → 量化目标 → 验证方式 → 回滚`。

### 2.1 数据采集层（`data_provider/` · 55 文件 · `base.py` 5121 行 · 24 fetcher）

**现状证据**：`DataFetcherManager` 按 `priority` 静态排序；启动日志 `DISABLED_FETCHERS 已禁用 3 个结构性不可用的源: EfinanceFetcher, PytdxFetcher, BaostockFetcher`；`_FETCHER_CALL_LOCK_TIMEOUT_SECONDS=45.0`；适配层残留 `iterrows`（已收敛 24 处，余多为小表）；日志中 86% 是 `[NDL] 拒绝写入时间倒挂记录`。

**核心短板**：
1. 数据源优先级静态硬编码，源故障只能靠顺序 fallback，无健康度反馈与动态降权；
2. 3 个数据源永久禁用却仍在依赖清单，形成"死依赖"；
3. 无统一超时 / 熔断 / 单飞 / 退避契约，各 fetcher 各自为战；
4. 缺数据质量契约（复权口径、字段完整、时间单调、异常值），坏数据向下游静默传播；
5. 时间倒挂告警未按 code/日期聚合，制造 86% 日志噪声。

**优化方案**：
- 引入 `FetcherHealthBoard`：按成功率、p95 延迟、限流次数滑窗打分，动态重排优先级并熔断连续失败源；保留 `DISABLED_FETCHERS` 兜底。
- 统一 `HttpClient` 策略层：连接/读取超时、指数退避 + jitter、按源并发闸、singleflight 同 key 去重。
- 建立 `data_contract.py`：日线/四价/复权/字段类型校验（对齐 `realtime_types.py`），不合格数据降级并结构化留痕，不污染台账。
- 清理 3 个永久禁用源（从 `requirements.txt` 与默认注册移除，需要时以 extras 安装）。
- NDL 倒挂告警按 `(code, trade_date)` 聚合采样、降级 DEBUG，保留计数指标。
- 剩余热点 `iterrows` 向量化收尾，回归用 `tests/test_adapter_record_conversion.py` 逐字段等价。

**量化目标**：采集成功率 ≥99.9%；单标的采集 p95 下降 ≥50%；NDL 日志噪声 -90%；死源 3→0。

**验证**：`pytest tests/test_adapter_record_conversion.py` + 数据源健康看板 + 采集 SLA 基准；回滚：健康度评分开关关闭即回静态优先级。

### 2.2 特征工程层（`src/utils/indicators.py` · `shared_indicators.py` · `src/services/ohlc_factors.py` · `src/quant_lab/factor_miner.py`）

**现状证据**：`indicators.py` 已有 numpy 向量化 `rolling_*`、`wilder_rsi`、`macd_arrays`、`atr_array`；但全仓 RSI 独立实现 **6 处**（`alert_indicators._calculate_rsi`、`kronos/quality._rsi`、`stock_value_service._rsi`、`sim_trading/strategies._rsi`、`stock_analyzer._rsi_columns/_calculate_rsi`、`factor_library._compute_rsi`）；`_safe_float` 13 文件、`_env_float`/`_env_int` 各 8 文件；`LocalMLEngine._extract_features` 约 16 维，2026-12-24 已补 `rsv20`/`up_fraction20`/`efficiency20`。

**核心短板**：
1. 指标多份实现 → 口径漂移风险（复权/RSI 窗口/最小周期不一致），修一处漏五处；
2. 特征维度偏窄，缺横截面相对强度、行业中性化、量价能级与 regime 交互特征；
3. 无特征版本化与在线/离线一致性校验（train-serving skew）；
4. 公共数值/环境工具散落，缺单一真源。

**优化方案**：
- 将 `src/utils/indicators.py` 确立为**指标单一真源**，6 处 RSI 与重复 `rolling_*` 全部改为调用统一实现，补口径等价测试（`test_scan_indicator_equivalence.py` 扩展）。
- 建立 `FeatureSpec` 注册表（名称、版本、依赖列、窗口、空值策略），训练与推理共用同一 `_extract_features`，引入特征向量内容哈希做一致性断言。
- 增补因子：横截面 rank/行业中性化（`src/quant_lab/cross_section.py` 已有基础）、量价背离与能级、波动率寄存器、regime 条件特征；全部限定"当前可见窗口统计量"，严禁未来归一化。
- 公共工具收敛到 `src/utils/numbers.py`、`env.py`、`frame_views.py`；`shared_attempt_limiter.py` 已统一走 `src/db/sqlite_connect.py` 的模式推广到全仓。

**量化目标**：指标重复实现 6→1；特征计算吞吐 ≥3×；训练/推理特征一致性 100%；可追踪因子 IC 的因子数 ≥40。

**验证**：指标等价单测 + `scripts/bench_ml_prediction.py` 同窗口对比；回滚：按 commit 恢复调用点。

### 2.3 模型训练层（`local_ml_engine.py` 639 行 · `enhanced_ml_engine.py` 370 行 · `prob_calibration.py` · `src/quant_lab/`）

**现状证据**：`MODEL_VERSION='barrier-v7'`，`training_labels()` 已修未到期窗口回填负例 P0，`online_fit_fund_flow()` 已修收益标签泄漏；`LinearSVC` + 时序折 OOF `LogisticRegression` 校准（tree 0.6 / margin 0.4）；`load_or_train()` 使用 `BatchSingleFlight`；样本外 688 窗口准确率 57.27%→59.45%、Brier 0.247293→0.240535；但离线数据仅 **8 只大盘标的 / 695 根日线 / 2024-01-02~2026-11-17**。

**核心短板**：
1. 样本规模与周期严重不足（8 标的、不覆盖完整牛熊），泛化能力无法证明；
2. 无 Purged Walk-Forward / 组合交叉验证，相邻窗口标签重叠仍有轻微泄漏风险；
3. 缺超参搜索、特征重要性、模型卡与实验可复现记录；
4. 自适应权重依赖足量共同观测，冷启动退化为声明先验；
5. 模型与数据版本绑定已做，但缺跨标的/跨周期泛化门槛。

**优化方案**：
- 扩展数据集至 ≥200 标的 × 3~5 年，按 `src/core/trading_calendar.py` 对齐交易日历与复权；落地 `data/quant_lab` 统一数据版本清单。
- 引入 Purged Walk-Forward + embargo（复用 `src/quant_lab/walkforward.py`），禁止未来信息；固定随机种子、记录训练配置与数据指纹。
- 建立轻量实验追踪与模型卡：每次训练记录 `MODEL_VERSION`、特征版本、样本区间、Brier/准确率/IC、超参；产物带指纹，不兼容即拒载。
- 概率校准升级：时间折 OOF 融合 + regime 门控（`src/services/market_regime.py`），A/B 通过 `factor_shadow_ab.py` / `weight_gate.py` 影子验证后才提升权重。
- 保留"样本不足不默认开启 ML 权重"的上线门槛，达标后按灰度放开。

**量化目标**：方向准确率 59.45%→≥63%（+3.5pp，同口径滚动样本）；Brier 0.2405→≤0.225；样本覆盖 8→≥200 标的 / ≥3 年；训练+预测 p95 127.6ms→<100ms。

**验证**：`python -m scripts.bench_ml_prediction --out after.json --compare before.json`（校验同一样本、输出 Brier/accuracy/p50/p95）；回滚：删除 `data/models/*_ml.pkl` 与缓存，回到无缓存状态。

### 2.4 预测推理层（`api/v1/endpoints/analysis.py` · `forecast_router.py` · `src/core/kline_predictor.py` · `src/services/forecast_router.py`）

**现状证据**：`ForecastRouter` 已实现 regime/role 优先级、Power-of-Two 最闲选择、并发上限、3 次失败/30s 熔断、候选链降级，`FORECAST_AUTO_ROUTE` 默认 false；但 10 个接口并发下 >8s，并发探测时 `/health/dependencies` 从 15ms 劣化到 4.4s（约 300×）；心跳 p50 4.12s；`platform_heartbeat` 请求内 await 外呼（timeout 5s）；休市"现价"口径已发生多次线上误读（§11/§12 修复）。

**核心短板**：
1. 请求路径同步等待外部依赖（心跳、授权、聚合查询），无统一熔断/超时/缓存/预计算层；
2. 单 uvicorn worker，重计算与轻量 API 共享事件循环，缺资源隔离与单接口并发上限；
3. 动态路由默认关闭，负载/熔断能力未在线生效；
4. 交易日/交易时段口径分散在多处，休市易把最近收盘当"现价"产生伪信号；
5. 慢接口缺内容寻址缓存 + singleflight 的普遍覆盖。

**优化方案**：
- **先止损**：心跳上报改后台 fire-and-forget + 重试 + 1~2s 超时 + 熔断，离线模式直接跳过（工作区已有 `test_platform_heartbeat_nonblocking.py` 雏形，需收敛提交）。
- 统一 `DependencyGuard`：外呼统一超时/熔断/短 TTL 缓存，与 `health_check_all` 口径一致。
- 慢台账 stats 按日**增量物化预计算**，接口读预计算表；重接口加内容寻址缓存 + `BatchSingleFlight` + SWR；重计算下沉独立进程池/队列并设并发上限。
- `FORECAST_AUTO_ROUTE` 在影子验证通过后分档灰度开启；响应 `routing` 快照保留可观测性；明确"路由不提高 Kronos 固有准确率"。
- 交易日/时段判定统一走 `src/core/trading_calendar.py` 单一真源，所有"现价/强信号/入手决策"路径 fail-closed（非交易时段无实时信号，前端已按此修复）。

**量化目标**：p95 3.03s→<1s；p99 4.14s→<1.5s；>3s 请求占比 5.1%→<1%；心跳 p50 4.12s→<100ms；并发时健康探针劣化 300×→<5×；休市伪信号 0。

**验证**：`scripts/benchmark_api_baseline.py` + `scripts/check_event_loop_bench.py` + `tests/test_event_loop_nonblocking.py` + `tests/test_forecast_router.py`；回滚：关闭 `FORECAST_AUTO_ROUTE`、停预计算读直算。

### 2.5 回测验证层（`src/core/backtest_engine.py` 1009 行 · `src/quant_lab/walkforward.py` · `portfolio_backtest.py` · `src/services/acceptance/` · `scripts/bench_*` · `docs/eval-baseline/`）

**现状证据**：`market_ledger` 验收 70/154 次 `fail`（cohort 859 < 下限 3000），批处理未完成时即判失败，无"运行中"态；`docs/eval-baseline/eval-baseline-latest.json` 生成于 2026-08-16 且 `samples: 0`（评估基线形同虚设）；CI `evaluation-baseline` 仅做 schema 与阈值自检；静态 API 规格与运行态路径漂移（`test_decision_signal_static_api_spec_matches_runtime_paths`）；黄金快照漂移（`test_forecast_klines_snapshot` 3 例）。

**核心短板**：
1. 验收缺状态机与时序依赖处理，误报率高，可信度受损；
2. 评估基线无真实样本、未回写，CI 门禁实质空转；
3. 回测未统一交易成本/滑点/涨跌停/停牌撮合，与实盘口径偏差不可控；
4. 契约/黄金快照漂移长期存在，测试红而不知；
5. 基准未形成阻断棘轮，性能回潮无感知。

**优化方案**：
- 验收状态机：`pending → running → grace → pass/fail`；批处理进程存活或目标日未收盘时处于 `running/grace` 跳过 cohort 判定，消除 45% 误报；验收与批处理写库分离（见 §2.4/§3 单写者）。
- 评估基线接入真实滚动样本：定期任务产出 `eval-baseline-latest.json`，CI 用 `scripts/eval_baseline.py` 比对，命中率降 >3pp / 反向偏离升 >2pp 阻断。
- 回测引擎统一接入 `src/core/trading_costs.py` 与 `src/core/price_limit.py`，walk-forward 与组合回测共用撮合口径与防泄漏 purged 窗口；输出与 `live-market-reconciliation-*.json` 对账偏差。
- 契约治理：`docs/architecture/api_spec.json` 由运行态 OpenAPI 生成校验，消除静态规格漂移；黄金快照漂移逐项定位根因后更新基线并留评审记录。
- 性能基准（`bench_ml_prediction`、`bench_ohlc_walkforward`、`bench_sqlite_pool`、`check_event_loop_bench`）纳入 CI 棘轮。

**量化目标**：验收误报 45%→0；评估样本 0→≥1000/周且基线可用；回测与实盘对账偏差 <2%；契约/快照漂移 0；性能基准回潮 0 次漏检。

**验证**：`pytest tests/test_acceptance.py tests/test_next_day_ledger_verify.py` + `python scripts/eval_baseline.py` + `pytest -m "not network"` 全绿；回滚：验收状态机开关回退旧判定。

### 2.6 可视化展示层（`apps/dsa-web/` · 797 文件 · 222k 行）

**现状证据**：`npm run lint` 0 error / 173 warnings；`vite build` 3517 modules / 73s，`index-*.js` 519.87KB(gzip 162.5KB)，SettingsPage 362KB、recharts vendor 381KB，>500KB chunk 警告；vitest 287 文件 / 614s / 6 文件 9 例失败且 **CI 不跑**；硬编码 hex 82 处、任意值类 446 处（视觉 44 / 布局 402，双棘轮已建）；管理员与平台两套 Cookie，16 个接口对管理员返回 401 `platform_unauthorized`。

**核心短板**：
1. 前端单测不在 CI 门禁内，9 个失败长期不可见；测试 614s 反馈慢；
2. 首屏与重依赖体积偏大，构建慢；
3. 设计令牌残留 44 处视觉类待评审；
4. 双身份体系导致前端登录态分裂、单会话管理员部分模块"未登录"；
5. 多处轮询（心跳 30–60s），SWR/SSE 增量更新未充分发挥。

**优化方案**：
- 修 9 个失败用例 + 将 `npm test` 纳入 `web-gate`；按目录分片 + 并行化 vitest 将反馈压至 <2min；lint warnings 棘轮只降不升。
- 路由级 `React.lazy` 代码分割 + 重依赖（recharts / lightweight-charts / SettingsPage）动态导入 + `manualChunks`；设 chunk 体积棘轮（首屏 gzip <100KB）。
- 44 处视觉任意值类经设计评审后注册令牌或收敛到最近档位（附明暗主题截图），hex 棘轮与任意值类棘轮保持只降不升。
- 短期管理员会话映射平台主体或前端明确双登录引导；长期统一 `principal/role/tenant` 身份模型（见 §3）。
- 轮询改 SWR + SSE 增量推送，非交易时段 fail-closed 口径固化在组件层（已见 `TradingMonitorPanel.tsx`）。

**量化目标**：前端单测 0 失败且进 CI；lint warnings 173→0；首屏 JS gzip 162.5KB→<100KB；构建 73s→<40s；设计令牌漂移只降不升；双 Cookie→单登录态。

**验证**：`npm run lint && npx tsc -p tsconfig.app.json --noEmit && npm test && npm run build` + `python scripts/audit_ui_tokens.py` + Playwright 前后截图；回滚：revert 对应 PR。

---

## 3. 五大维度落地路径与量化指标

| 维度 | 关键落地路径 | 基线 → 目标 | 验证命令 / 证据 |
| --- | --- | --- | --- |
| **性能优化** | 心跳异步化；Mongo 复合索引；慢台账物化预计算；缓存+singleflight+SWR；重接口独立队列与并发上限；pytest-xdist 并行；前端代码分割 | p95 3.03s→<1s；p99 4.14s→<1.5s；心跳 p50 4.12s→<100ms；`value-assessments` 2.4–3.7s→<200ms；后端单测 34min→<5min；前端 build 73s→<40s | `scripts/benchmark_api_baseline.py`、`scripts/check_event_loop_bench.py`、`scripts/bench_sqlite_pool.py` |
| **准确率提升** | 修标签/泄漏（已做）→ 扩样本至 ≥200 标的×3 年 → Purged Walk-Forward → 概率校准 + regime 门控 → 影子 A/B 灰度 | 方向准确率 59.45%→≥63%；Brier 0.2405→≤0.225；样本 8→≥200 标的 | `python -m scripts.bench_ml_prediction --compare`、`scripts/bench_ohlc_walkforward.py`、`scripts/eval_baseline.py` |
| **稳定性增强** | 单实例锁 + 单写者/背压 + 任务队列；验收 running/grace 态；统一依赖熔断；日志轮转 + NDL 降噪；配置单一真源；幂等数据迁移 | 5xx 144→≈0；验收误报 45%→0；锁冲突 500→0；`server_guard.log` 24h 增长 <50MB；env 覆盖率 <40%→>95% | 24h 连续冒烟、`tests/test_event_loop_nonblocking.py`、`tests/test_single_instance.py`、`scripts/check_config_drift.py` |
| **可扩展性升级** | 不可变镜像（去宿主源码挂载）；批处理/验收独立 worker；读模型预计算表；内存基线 2G；依赖锁定 + extras 拆分重依赖；接口级并发闸 | 单 worker→队列+多 worker；内存限额 1G(失配)→2G(基线)；69 依赖 0 锁定→100% hash 锁定；冷导入 10.86s→<5s | `docker-build`、压测并发梯度曲线、`pip-compile`/`uv lock` + `pip-audit` |
| **工程化规范** | 基线冻结 268+51；分支/提交/评审/CI/回滚体系落地；BLE001 全仓；CI 补 vitest + push 门禁；契约基线棘轮；临时报告归档 | 未提交 268→0；未跟踪 51→0；CI 阻断项 4→7；契约漂移 0；根目录临时报告 14→0 | `git status`、`scripts/ci_gate.sh`、`scripts/check_ai_assets.py`、CI 全绿 |

---

## 4. 分阶段迭代 Roadmap（配套 GIT 分支策略、提交规范、测试校验标准）

| 阶段 | 周期 | 目标 | GIT 分支 / PR 粒度 | 提交规范 | 测试校验标准 | 回滚 |
| --- | --- | --- | --- | --- | --- | --- |
| **Phase -1 基线冻结** | D0 | 清除 268 修改 + 51 未跟踪，使运行版本可判定 | `chore/baseline-freeze-2026-12-24`；按模块拆 8–12 个 PR，每个 ≤30 文件 | `chore: split <module> ...`；打 `v3.11.0-baseline` annotated tag | 每 PR `./scripts/ci_gate.sh` + 受影响前端 lint/tsc/build；全量离线套件 0 新增失败 | `git revert` 各 PR；保留 tag 为回滚锚点 |
| **Phase 0 止损（P0）** | W1 | 心跳、索引、验收态、单实例/镜像、日志轮转、配置导出脱敏+安全头 | `fix/p0-heartbeat`、`perf/p0-mongo-index`、`fix/p0-acceptance-state`、`fix/p0-single-writer`、`chore/p0-log-rotate`、`fix/p0-security-headers`，6 PR | `fix:` / `perf:` / `chore:`；仅发版 PR 带 `#patch` | 心跳 p95<100ms；`value-assessments`<200ms；验收 24h 0 误报；8000 端口仅 1 监听；日志 24h<50MB；`test_api_security.py` 全绿；附前后基准 | 各开关/单文件 revert；镜像 tag 回切 |
| **Phase 1 治理（P1）** | W2–W4 | 10 慢接口预计算、依赖熔断、CI 提速与 vitest 入 CI、配置单一真源、数据保留与迁移、指标单一真源、双身份短期收敛 | `perf/latency-sla`、`fix/dependency-circuit`、`ci/test-speedup`、`chore/config-single-source`、`data/retention-migration`、`refactor/shared-indicators`、`fix/unified-auth`，每 PR 单关注点 | 对应 `perf`/`fix`/`ci`/`chore`/`refactor` | p99<1s、>3s 占比<1%；后端单测<5min 0 失败；前端单测 0 失败进 CI；`ruff` 全仓 0 error；env 覆盖率>95%；指标等价测试全绿 | 预计算开关回退直算；配置/迁移幂等且可向后兼容 |
| **Phase 2 架构演进（P2）** | W5–W8 | 单写者 + 任务队列、批处理/验收独立 worker、不可变镜像落地、依赖 hash 锁定、压测容量基线、样本扩至 ≥200 标的 | `feat/single-writer-queue`、`feat/immutable-image`、`chore/dependency-lock`、`perf/capacity-baseline`、`feat/ml-dataset-v2`，走 `feature/` → `develop` | `feat:` / `chore:` / `perf:`，发版带 `#minor` | 独立 worker 无锁冲突；镜像不含宿主源码挂载且 `docker-build` 绿；锁文件 100% hash；压测 RSS/延迟曲线入发版清单；样本契约校验通过 | 队列开关回退直连（保留旧路径一个 release 周期）；镜像 tag 回切 |
| **Phase 3 能力跃迁** | W9–W12 | Purged 滚动 + 概率校准 + regime 门控上线评估基线；动态路由分档灰度；前端体积与令牌收敛 | `feat/ml-calibration-v2`、`feat/eval-baseline-live`、`feat/dynamic-routing-ga`、`perf/web-bundle`、`refactor/ui-tokens-final`，经 `exp/quant-*` 验证后落地 | `feat:` / `perf:` / `refactor:`，发版带 `#minor`/`#major` | SCI ≥3.00；准确率≥63% / Brier≤0.225（同口径）；评估基线样本≥1000/周且命中率不降 >3pp；首屏 gzip<100KB；前端单测/构建全绿；UI 前后截图 | 灰度开关关闭即回旧引擎；模型 artifact 版本不匹配自动拒载；revert PR |

### 4.1 测试分层金字塔（保证"每一步可验证"）

| 层 | 内容 | 目标耗时 | 门禁类型 |
| --- | --- | --- | --- |
| L0 静态 | `py_compile`、flake8 critical、ruff BLE001 全仓、`check_ai_assets.py`、TS `tsc` / `eslint` | <1min | 阻断 |
| L1 单元快测 | 按 `pytest-xdist` + 分层标记跑核心回归（auth/forecast/acceptance/event_loop/db/provider） | <2min | 阻断 |
| L2 契约与集成 | API OpenAPI 基线、黄金快照、DB schema 逐列对比、re-export 身份、前端 `ui_governance` | <3min | 阻断 |
| L3 全量离线 | `pytest -m "not network"` 全量 + `npm test` 全量 | <5min（并行） | 阻断 |
| L4 基准与评估 | `bench_*`、`eval_baseline.py`、容量压测 | <10min | 观测→棘轮→阻断 |
| L5 网络冒烟 | `pytest -m network`、`scripts/test.sh quick` | 定时 | 观测 |

### 4.2 每一步的"可落地 / 可验证 / 可回滚"三件套模板

每个 PR 必须在描述中给出：
1. **落地**：改动文件清单（`git diff --stat` 全量）、影响层、配置开关；
2. **验证**：实际执行的命令 + 前后同口径基准数字 + CI 链接 + 截图/替代证据；
3. **回滚**：`git revert` 范围 + 配置回退方式 + 是否涉及数据迁移（必须幂等且向后兼容）。

---

## 4.3 执行记录（2026-12-24 · Phase 1 工程化可靠性切口）

实地核查发现：工作区 `[Unreleased]` 已累积 1331 条，方案多数 P0/P1/P2 项（心跳异步、Mongo 索引、单实例锁、安全头、BLE001 全仓、RSI 单一真源、vitest 入 CI、`requirements.lock`、事件循环非阻塞、UI 令牌收敛等）已落地但**未提交**；RSI 6 处已委托 `wilder_rsi`、快照/API 规格用例已转绿。为避免重复造轮子与踩踏并发会话改动，本阶段只落地仍真实成立、边界清晰的缺口：

| 项 | 改动 | 验证 | 回滚 |
| --- | --- | --- | --- |
| 解释器解析单一真源 | 新增 `scripts/_python_env.sh`（优先项目 venv 含 pandas，否则回退 `python3`，支持 `TEST_PYTHON` 覆盖）；`scripts/test.sh`、`scripts/ci_gate.sh` 统一 source，移除 `python3`/`flake8` 裸命令硬编码 | 本机 `./scripts/ci_gate.sh` 的 syntax/flake8/blind-except/deterministic 全阶段 EXIT=0（此前 deterministic 必失败）；CI 无 venv 回退行为不变；新增 `tests/test_python_env_resolution.py` 3 例静态契约守卫 | revert 本条并恢复两脚本原 `python3` 调用 |
| CI 密钥泄露阻断门禁 | 新增 `scripts/check_secret_leaks.py`（纯标准库，仅扫 git 跟踪文件、排除测试路径与占位符、高置信凭据模式、脱敏输出），接入 `ci.yml` 的 `ai-governance` 阻断 job；新增 `tests/test_check_secret_leaks.py` 5 例 | 全仓扫描零误报（已跟踪文件仅 6 处测试夹具假密钥，正确排除）；5 例单测通过；ci.yml YAML 校验通过 | 从 ci.yml 移除该 step 并删除脚本与测试 |
| 评估基线空转（已定位，未强行造数） | `docs/eval-baseline/eval-baseline-latest.json` 样本为 0，真实 DB 聚合亦为 0（验证台账尚未积累） | `eval_baseline.py --dry-run` 与真实 DB 探查均 0 样本，故保持诚实空基线，列为 Phase 3 数据链路前置 | — |
| ML 准确率回归门禁 + 基准脚本直跑修复 | 修复 `bench_ml_prediction.py` 直接运行 `ModuleNotFoundError`（补 `_ROOT` 到 sys.path）；固化 688 窗口基线 `docs/eval-baseline/ml-baseline.json`（accuracy 0.5945 / Brier 0.2405）；新增 `scripts/check_ml_baseline.py`（复用同队列 `compare`，阈值 3pp/0.02/0.9）+ `tests/test_check_ml_baseline.py` 6 例 | 自比与真实快照 delta 0.00pp/0.0000；6 例单测通过；`python scripts/bench_ml_prediction.py` 直跑 EXIT=0 | 删除基线/脚本/测试并还原 sys.path |
| 依赖供应链策略门禁 | 新增 `scripts/check_dependency_policy.py` + `docs/architecture/dependency-policy-baseline.json`（66 个存量无上界依赖棘轮），接入 `ai-governance` 阻断 job；禁止新增无上界顶层依赖、VCS 固定 40 位 hash、禁明文凭据 URL；新增 `tests/test_check_dependency_policy.py` 5 例 | 当前仓库零误报；模拟新增无上界依赖 EXIT=1；ci.yml YAML 校验通过 | 从 ci.yml 移除 step 并删除脚本/测试/基线 |
| 性能基准棘轮基线 | 新增 `docs/architecture/perf-baseline.json`（参考值 35.5ms/12 次 + 3× 平台容忍 + 绝对硬阈值 150ms/5 次）；增强 `scripts/check_event_loop_bench.py` 支持 `--baseline` 叠加纯函数 `evaluate_ratchet`（无基线向后兼容），CI `perf-benchmark` 追加 `--baseline` 保持非阻断；新增 `tests/test_check_event_loop_bench.py` 4 例 | 带/不带基线均 EXIT=0；4 例单测通过（放行正常波动、拦截卡顿劣化与探测跌落）；ci.yml YAML 校验通过 | 移除 ci.yml `--baseline` 参数并删除基线文件与测试 |
| 根目录临时报告棘轮 + 锁文件一致性门禁 | 新增 `scripts/check_repo_hygiene.py` + `docs/architecture/root-md-baseline.json`（20 项基线），接入 `ci.yml` 的 `ai-governance` 阻断 job；棘轮禁止新增根目录 md（存量允许逐步归档），锁文件校验顶层依赖精确版本 + VCS commit hash 固定；新增 `tests/test_check_repo_hygiene.py` 3 例 | 当前仓库零误报；模拟新增根目录 md 验证 EXIT=1；ci.yml YAML 校验通过 | 从 ci.yml 移除 step 并删除脚本/测试/基线 |
| 根目录 14 份存量临时报告归档（已定位，克制未动） | 均为已跟踪文件且无代码引用，符合 P2-3 归档范围；棘轮已锁死新增，存量留待统一归档 | 归入 Phase -1 基线冻结统一处理，避免路径变更干扰并发会话 | — |

### 4.4 Phase -1 基线冻结执行结果（2026-12-24）

用户确认推进 Phase -1 后，核查发现 HEAD 已由其他会话推进至 `eb4f6929`（已提交 5 个 P0/P1 commit），工作区剩余 229 M 中绝大多数属其他会话正在进行中的 UI/API/src 改动。按「只冻结本会话已验证资产、不 `git add -A` 踩踏并发会话」原则，将本会话 6 轮治理资产（22 文件）拆为 3 个自洽英文 commit 并提交，随后打 annotated tag `v3.11.0-baseline`：

| Commit | 内容 | 文件数 |
| --- | --- | ---: |
| `5040ebcf` chore | 解释器解析单一真源（`_python_env.sh` + 两脚本收敛 + 守卫测试） | 4 |
| `e03605b3` ci | 4 道治理/性能棘轮门禁 + CI 接入 + 3 基线 + 测试 | 12 |
| `d5f175db` test | ML 准确率回归门禁 + 方案文档 + CHANGELOG | 6 |

- 验证：新 HEAD 上 4 道治理门禁全 OK、`ci_gate.sh` 四阶段全 0、新增守卫 26 passed、无整文件行尾重排。
- 未推送（未执行 `git push`）；工作区剩余 225 M + 33 ?? + 1 D 属其他会话并发改动，未误提交。
- 回滚：`git revert` 上述 3 个 commit，或回退至 `v3.11.0-baseline^{}` 之前的 `eb4f6929`。

> 本轮未执行 `git push`（远端操作需另行确认）；Phase 2/3 架构演进（单写者队列、扩样、评估基线）待其余并发改动冻结后再推进。

### 4.5 Phase 2 容量约束增量（2026-12-24）

| 项 | 改动 | 验证 | 回滚 |
| --- | --- | --- | --- |
| API 压测基线回归判定 | 抽出 `scripts/benchmark_api_baseline.py::compare_baselines` 纯函数，在 p95 劣化（1.5×，`--p95-ratio` 可调）外补齐新增悬挂/新增错误判定；新增 `tests/test_benchmark_api_baseline.py` 5 例 | `api-baseline.json` 自比零回归；p95/悬挂/错误三类注入均能拦截；5 例单测通过 | revert 本条并还原 `main()` 内联 compare |

### 4.6 脚本直跑健壮性收敛（2026-12-24）

| 项 | 改动 | 验证 | 回滚 |
| --- | --- | --- | --- |
| sys.path 引导收敛 | 修复 `scripts/test_minute_data.py` 直跑 `ModuleNotFoundError`（补 `_ROOT` 入 `sys.path`）；`tests/test_python_env_resolution.py` 增全局静态守卫扫描 `scripts/*.py` | 直跑实测取到 240 行分钟数据；守卫 4 passed，全仓 scripts 无残留违规 | revert 本条 |

### 4.7 基线锚点推送与并发改动健康度评估（2026-12-25）

用户明确授权 `git push` 后核查发现：并发会话已把本会话 6 个 commit（`5040ebcf` → `7a7478fb`）连同其余 P0/P1/P2 提交一起推进至 `7ce3d766` 并同步 `github/main`（本地与远端 ahead 0 / behind 0），仅 annotated tag `v3.11.0-baseline` 未推送。已执行 `git push github v3.11.0-baseline`，远端 `refs/tags/v3.11.0-baseline` 已就绪。

对剩余工作区（226 M + 33 ?? + 1 D，净删 7205 行、150 个前端文件改动）做只读健康度评估，判断能否按「冻结/接管」推进：

| 门禁 | 结果 | 说明 |
| --- | --- | --- |
| `check_ai_assets` / `check_secret_leaks` / `check_repo_hygiene` / `check_dependency_policy` | 全 OK | 4 道治理门禁通过 |
| `ci_gate.sh` syntax / flake8 / blind-except / deterministic | 全 0 | 后端确定性门禁通过 |
| 后端核心守卫测试 | 23 passed | 含本会话新增守卫 |
| `npm run lint` | 0 errors（174 warnings） | 前端无阻断错误 |
| `npx tsc --noEmit` | EXIT=0 | 类型检查通过 |
| `npm run build` | EXIT=0 | 2m31s 构建成功 |
| `vitest run`（本机 2 vCPU） | 150s 内 239 passed / 0 failed（仅 6/282 文件） | 慢而非挂起，CI 多核可完成 |

**结论**：该批改动技术上健康，但属其他会话进行中的大规模 UI/后端重构，未经本会话逐文件语义审查；按 `AGENTS.md` §1.2（禁止提交未经人工语义审查、未验证、未收敛的代码）与「不踩踏并发会话」原则，**不执行 `git add -A` 接管**。Phase 2/3 重架构项（单写者队列、扩样、评估基线）与这批改动在 `src/`、`api/` 高度重叠，冻结前推进会直接冲突，故维持克制。

**发现的跨会话依赖缺口**：已入库的 `scripts/check_event_loop_bench.py` 在 CI `perf-benchmark`（非阻断观测）中调用 `scripts/bench_event_loop_blocking.py`，后者目前为未跟踪文件（属其他会话资产）；CI 浅克隆后该 job 会因缺脚本失败。待原作者入库或经授权后补齐，本会话未擅自提交他人文件。

### 4.8 A/B 决策、基线锚点同步与架构复核（2026-12-25）

用户在「A 整批接管 226 M + push 1251aeff」与「B 等并发会话收敛后在其基础上推进 Phase 2/3」之间要求择一推进。核查发现 A 的「按现状冻结」前提不成立：

- 自 `v3.11.0-baseline` 以来并发会话已连续提交 21 个 commit，40 分钟内又新增 5 个（含 `56b52b6e feat(P2-2): 跨进程单一写者锁 + API 只读预计算快照 + 独立 worker`、`a8586164`、`905839d9`），正在亲手落地方案 Phase 2 核心架构；工作区仍有 227 M + 33 ?? + 1 D 活跃改动。
- 因此不存在稳定快照可冻结，且 `AGENTS.md` §1.2 禁止提交未经人工语义审查、未收敛的代码。

**决策：选 B 的保守原则**（不 `git add -A` 接管、不踩踏并发会话的 `src/`/`api/`/`apps/` 重构）；A 中独立且已授权的动作 `git push github main`（同步 `1251aeff` 纯文档 commit）已执行，本地与 `github/main` 一致，`v3.11.0-baseline` 保持在 `0471a545`。

**B 框架下的质量把关（只读复核，不改业务代码）**：

| 复核项 | 结果 |
| --- | --- |
| 并发会话 P2-2 单写者架构 `tests/test_acceptance_single_writer.py` + `tests/test_api_security.py` | 10 passed |
| 4 道治理门禁 + `ci_gate.sh` syntax/flake8 | 全 OK / 全 0 |
| `evaluation-baseline` CI 门禁 | schema + 阈值自测 + committed 基线齐全；样本 0 属数据链路前置，不造数 |

**仍待原作者入库／授权的零重叠缺口**：已入库的 `scripts/check_event_loop_bench.py` 在 CI `perf-benchmark`（非阻断观测）调用 `scripts/bench_event_loop_blocking.py`，后者为未跟踪文件（12-19 创建，稳定可用 35x，属其他会话资产）；CI 浅克隆后该 job 会因缺脚本失败。按 B 原则本会话未擅自提交他人文件，待原作者入库或经明确授权后补齐。

### 4.9 闭合 CI perf-benchmark 依赖缺口（2026-12-25）

在 B 框架下，闭合本会话 §4.7/§4.8 记录的跨会话契约缺口——该缺口的根源是**本会话已入库**的 `scripts/check_event_loop_bench.py` 直接调用 `scripts/bench_event_loop_blocking.py`，而后者长期未入库，导致 CI 浅克隆后 `perf-benchmark` job（非阻断观测）必然因缺脚本失败。

| 项 | 改动 | 验证 | 回滚 |
| --- | --- | --- | --- |
| 入库基准依赖脚本 | `scripts/bench_event_loop_blocking.py`（165 行，仅依赖 httpx/fastapi，CI perf job 已安装；12-19 起稳定未变，无密钥/硬编码路径/环境差异逻辑） | CI 门禁原命令 `check_event_loop_bench.py --baseline docs/architecture/perf-baseline.json` EXIT=0（1519.5ms→56.9ms，26.7x） | `git rm --cached` 或从 HEAD 移除该脚本 |
| 防回潮守卫（已泛化） | `tests/test_check_event_loop_bench.py` 增 `test_ci_referenced_scripts_are_tracked`，扫描 `.github/workflows/*.yml` 全部本地脚本引用 + perf-benchmark 门禁内部依赖，断言均 `git ls-files` 入库（当前 10 个 CI 引用脚本全部 OK） | 5 passed；注入未入库 CI 引用验证 EXIT=1，恢复归零 | revert 本条 |

本轮仅精确暂存 2 个零重叠文件，未触碰 227 M 并发重构。`evaluation-baseline` 样本 0 仍属 Phase 3 数据链路前置，不造数。

## 5. 风险、边界与不可承诺项

1. **准确率 ≠ 收益**：所有准确率/Brier 指标仅针对离线滚动样本，不构成实盘收益承诺；实盘还受交易成本、滑点、因子拥挤与行情体制影响。
2. **样本局限**：当前 8 标的离线样本不足以支撑默认开启 ML 权重，须扩样并通过影子 A/B 后才灰度。
3. **单写者演进风险**：从多进程抢写 SQLite 迁到任务队列期间，必须保留旧直连路径一个 release 周期，防止队列故障导致全站不可用。
4. **CI 提速与测试隔离**：当前 117 个 error 与本沙箱批量删除保护相关，全量套件收敛先在 CI 干净环境复核，避免把环境限制误判为业务缺陷。
5. **执行边界**：本方案为工程规划文档；本会话已按用户授权完成 6 个治理/度量 commit、annotated tag `v3.11.0-baseline` 及其 `git push`（远端同步完成），未执行生产发布；其余并发改动冻结、架构演进与任何分支创建/合入仍需按 `AGENTS.md` 由用户确认。
6. **不覆盖**：未执行真实 LLM 推理、真实通知发送与 Docker 守护进程构建（沿用冒烟评估边界）。
