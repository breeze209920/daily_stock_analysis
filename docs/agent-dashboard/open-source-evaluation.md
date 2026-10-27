# 智能体盯盘大屏迭代 · 开源项目技术调研与选型报告

> **报告日期：2026-10-26**
> 调研对象：量化交易、金融数据、因子分析、自动化推理与爬虫调度方向的开源项目
> 服务范围：OHLC 四价预测校准、个股周报、多数据源、多因子、自动化推理、亮色主题、天气配置开关、爬虫统一调度
> 结论性质：架构选型与复用边界建议，不构成投资建议，也不替代实盘验证

## 0. 技术选型结论摘要

本迭代的核心判断是：**以仓库内现有能力收敛为主，开源项目主要用于架构借鉴，只有在已经接入且验证过的链路上才继续保留外部运行时依赖。**

| 能力域 | 选型结论 | 引入方式 | 关键理由 |
| --- | --- | --- | --- |
| OHLC 四价预测校准 | 复用 Kronos + 四价台账闭环；借鉴 Qlib 的“数据/模型/评估”分层思想 | 仓库内改造 | 现有台账、KPI、锚定与确定性引擎已成型，外部框架无法直接校准本仓库的四价口径 |
| 周报全链路 | 复用现有报告、LLM、通知链路；参考 TradingAgents 的角色化报告结构 | 仓库内新增编排 | 周报主要是编排、聚合与降级问题，不是模型替换问题 |
| 多源数据接入 | 沿用 DataFetcherManager 与 AkShare、yfinance 等已接入源；参考 OpenBB 的 provider 抽象 | 仓库内增强 | 已有 10+ 源与 fallback，真正缺口是统一元数据、健康度与来源追踪 |
| 爬虫调度 / Agent 推理 | 沿用 Crawl4AI 隔离 worker 与 AlphaSift LLM 重排；参考 Crawl4AI 异步调度模式 | 仓库内调度层 | Crawl4AI 与主服务存在依赖冲突，不能直接并入主进程；推理应服务于研究而非自动下单 |

**一句话结论：**

- **采纳并保留**：AkShare、yfinance、Kronos、Crawl4AI（均已在仓库中以受控方式接入）。
- **重点参考**：Qlib（因子与评估分层）、OpenBB（数据源抽象）、TradingAgents（多角色推理编排）、ai-hedge-fund（报告结构）、vnpy / NautilusTrader（事件驱动与确定性回放）。
- **不采纳**：FinRL、freqtrade、Hummingbot、vectorbt、FinGPT 作为运行时依赖；主要原因是定位不匹配、许可证约束或维护状态。
- **不新增外部框架依赖**：本次四个能力域均可在现有 Python / FastAPI / React 技术栈内完成。

## 1. 调研方法与不确定性声明

### 1.1 调研方法

1. 使用 WebSearch 检索候选项目的 GitHub 页面、官方文档、PyPI 元数据与第三方仓库统计站点。
2. 对同一项目至少做两类来源交叉核对：官方仓库 / 官方文档优先，第三方统计仅用于量级判断。
3. 同时阅读本仓库现有实现与文档，确认“已有能力”和“真实缺口”，避免把已接入能力误判为新增需求。
4. 本轮未执行 clone、构建、基准测试或实盘验证；所有性能与收益结论均不引用未复现的 benchmark 数字。

### 1.2 不确定性声明

| 不确定项 | 说明 | 本报告处理方式 |
| --- | --- | --- |
| Star 数量 | GitHub Star 随时变化，第三方站点快照时间不同，个别项目来源差异很大 | 只给“量级区间”，并标注置信度与观察时间，不把精确值当作事实 |
| 许可证 | 部分项目存在版本变更或多来源冲突 | 以官方仓库 LICENSE / 官方文档为准；冲突项明确标注“需复核” |
| 生产验证 | 多数开源项目没有公开的独立实盘审计 | 用维护活跃度、机构背景、论文、下载量作为旁证，不外推为“已验证盈利” |
| 性能与收益 | 未复现任何项目 benchmark | 不引用具体收益率、夏普比率、延迟数字 |
| 活跃度 | 以最近提交月份为观察点 | 标注“截至 2026-10 前后”，不承诺未来维护状态 |

## 2. 仓库现状基线

本节只做现状核对，不修改仓库其他文件。路径均相对于仓库根目录。

| 能力域 | 现有实现 | 已具备 | 主要缺口 |
| --- | --- | --- | --- |
| OHLC 四价预测 | `src/services/kronos/service.py`、`src/services/kronos/next_day_ledger.py`、`src/services/kronos/anchor_guard.py`、`src/services/quant/next_day_four_price_all.py`、`src/services/ohlc_forecast.py` | Kronos 懒加载与单例复用、A 股涨跌停裁剪、次日四价台账、MAPE/命中率/包住率 KPI、确定性引擎兜底；四价融合与偏差校验的纯计算雏形 | 最高价包住率偏低；台账样本量小；校准参数版本化、线上开关与台账回放仍需收敛 |
| 周报全链路 | `src/reports/`、LLM 渠道、通知链路、`src/nodes/data_sync/collector/strategy_stats.py`、`src/services/weekly_report.py` | 单股/日报级报告生成、LLM 多模型回退、通知推送、周度策略统计；日线→周线标准化、指标计算与本地快照雏形 | 组合视角、风险段落、LLM 叙事、幂等投递与降级链路仍需补齐 |
| 多数据源 | `data_provider/base.py` 中的 `DataFetcherManager`；`docs/data-source-stability.md` | A 股、港股、美股多源优先级；熔断、缓存、last-good、字段标准化 | 源元数据分散；健康度与配额缺少统一注册表；来源追踪未贯穿到报告 |
| 爬虫 / Agent 推理 | `scripts/crawl4ai_worker.py`、`docs/crawl4ai-spider.md`、`docs/alphasift-integration.md` | Crawl4AI 独立 worker、JS 渲染、OHLC 包络合并、WebSocket 推送；AlphaSift 因子初筛 + LLM 重排 | 缺少统一任务队列、优先级、去重、限速与失败隔离指标 |
| 亮色主题 | `apps/dsa-web/src/components/theme/ThemeToggle.tsx` | 已支持 light / dark / system 三态 | 亮色下的图表对比度、K 线配色与语义色需要专项验收 |
| 天气配置开关 | `src/services/dashboard_features.py`、`api/v1/endpoints/weather.py`、`MarketWeatherWidget.tsx`、`MarketWeatherRadar.tsx` | 已有大盘天气展示与 `DSA_WEATHER_ENABLED` 服务端开关雏形；前端已改为按 `GET /dashboard/capabilities` 门控（停用即不订阅 WS、不做 HTTP 兜底） | 设置页仍没有可视化开关，停用需改环境变量并重启 |

> 注：本报告编写时，`src/services/weekly_report.py`、`src/services/ohlc_forecast.py`、`src/services/dashboard_features.py`、`api/v1/endpoints/dashboard.py` 已随本迭代落地（尚未提交）。本报告只把它们视为基线现状，接口契约与验证结论以 `docs/agent-dashboard/ohlc-accuracy-report.md` 和实际代码为准。

**基线判断：** 本迭代不是“从零引入量化框架”，而是把已有能力组织成可配置、可观测、可回滚的产品链路。因此外部项目的价值主要在“设计参考”，而不是“替换现有实现”。

## 3. 候选项目评估

### 3.1 筛选口径

- **成熟度**：是否有持续维护、清晰文档、可追溯的发布记录。
- **匹配度**：是否覆盖本迭代四个能力域中的至少一个，而不是泛化的“AI 炒股”。
- **复用成本**：是否需要引入重型运行时、额外数据密钥、训练资源或冲突依赖。
- **许可证**：是否能安全进入主仓库依赖；copyleft 与 source-available 项目默认不进入核心链路。
- **可验证性**：是否能以最小改动完成 PoC，并纳入现有测试与 CI。

### 3.2 表 3-1：任务指定核心候选

| 项目 | 定位 | 数据源能力 | 因子或推理能力 | 成熟度与生产验证 | 许可证 | 可复用点 | 结论 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| microsoft/qlib | AI 导向的量化投研平台 | 提供数据层与数据集抽象；Alpha158 / Alpha360 覆盖美股与 A 股；示例数据来自 Yahoo Finance，稳定性有限 | 监督学习、市场动态建模、强化学习；因子表达式与模型工作流 | 微软研究院背景，2020 年起持续维护，2026-10 仍有提交；偏研究与生产衔接，不是现成交易系统 | MIT | 因子表达式、数据集分层、研究到生产的流程划分 | 参考 |
| AI4Finance-Foundation/FinRL | 金融强化学习框架 | 以交易环境为主，数据接入不是核心卖点 | 深度强化学习交易智能体 | 学术与教学影响大；维护方将生产/实盘指向 FinRL-Trading 等独立仓库 | MIT（品牌与商标另有约束） | RL 环境抽象、训练/回测分层思路 | 不采纳 |
| ranaroussi/yfinance | Yahoo Finance 数据下载库 | 全球股票、ETF、外汇、加密货币等；单一上游，非官方 API | 无因子/推理能力 | 下载量很高，社区广泛使用；但上游接口非官方，稳定性不可承诺 | Apache-2.0 | 港美股兜底源、字段归一化参考 | 采纳（沿用现有兜底） |
| akfamily/akshare | 中文金融数据接口库 | 股票、期货、期权、基金、债券、指数等；以公开网页接口聚合为主 | 无因子/推理能力 | 中文量化社区广泛使用，2026-10 仍活跃；免费源易受上游变更影响 | MIT | A 股主数据源、字段映射与失败降级 | 采纳（沿用现有主源之一） |
| wangzhe3224/awesome-systematic-trading | 系统化交易资源索引 | 不提供运行时数据 | 不提供运行时因子/推理 | 策展型仓库，GitHub 关注度约数千量级；适合选型索引 | 未核实（检索结果未展示 LICENSE） | 项目发现、技术栈对照 | 参考 |
| shiyu-coder/Kronos | 金融 K 线基础模型 | 不提供数据源；以 OHLCV 序列为输入 | 将 K 线离散为 token，自回归预测；据第三方报道已被 AAAI 2026 收录 | 有论文与公开权重；本仓库已接入并形成四价台账；外部实盘验证未核实 | MIT | 现有 K 线预测主模型、多周期与采样能力 | 采纳（沿用） |
| vnpy/vnpy | 事件驱动量化交易平台 | 通过 gateway 接入期货、证券等交易与行情接口 | 策略引擎、事件引擎；不含通用因子库 | 2015 年起持续维护，README 声称有境内外机构用户；偏交易执行 | MIT | 事件驱动架构、网关抽象、交易生命周期建模 | 参考 |
| hummingbot/hummingbot | 加密货币做市与交易框架 | 50+ 加密交易所连接器 | 做市、套利、Agent 策略；无股票因子体系 | 基金会维护，加密做市社区活跃；与 A 股/港股/美股场景不匹配 | Apache-2.0 | 连接器健康检查、限速与订单状态机 | 不采纳 |
| freqtrade/freqtrade | 加密货币交易机器人 | 加密交易所 OHLCV 与交易接口 | 回测、参数优化、机器学习策略优化 | 社区规模大、发布频繁；仅覆盖加密市场 | GPL-3.0 | 自适应机器学习的特征/重训练边界、回测防过拟合思路 | 不采纳（仅参考） |
| OpenBB-finance/OpenBB | 开放金融数据平台 / 终端 | 多 provider 接入（FMP、Intrinio、SEC、YFinance、Nasdaq 等），统一数据模型与扩展机制 | 因子暴露、研究分析、Copilot / Workspace 生态 | 公司化运营，产品套件完整；据第三方报道 v5 起改为 Apache-2.0（此前 AGPL-3.0） | Apache-2.0（v5 起；历史版本需复核） | provider 注册表、标准化字段、扩展点设计 | 参考 |
| nautechsystems/nautilus_trader | 高性能事件驱动交易引擎 | 多交易场所适配器；Rust 核心 + Python 绑定 | 回测/实盘一致的事件驱动内核；无通用因子库 | 公司化维护，官方声称 25,000+ Stars；强调 research-to-live parity | LGPL-3.0 | 确定性事件回放、时间序列一致性、状态机设计 | 不采纳（仅参考） |

### 3.3 表 3-2：补充候选（推理、爬虫与回测）

| 项目 | 定位 | 数据源能力 | 因子或推理能力 | 成熟度与生产验证 | 许可证 | 可复用点 | 结论 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| TauricResearch/TradingAgents | 多智能体 LLM 金融研究框架 | 可配置数据与新闻输入；具体 provider 清单需按版本核对 | 分析师、策略师、风控多角色协作与辩论 | 有论文与大量社区关注；Star 量级来源冲突较大；未见公开实盘审计 | 检索结果冲突：MIT 与 Apache-2.0 均有出现，需以仓库 LICENSE 为准 | 角色分工、证据链、看多/看空辩论、风险段落 | 参考（仅研究编排） |
| virattt/ai-hedge-fund | LLM 投资研究模拟器 | 依赖外部行情/基本面数据，具体源需按版本核对 | 投资人风格 Agent、组合决策；明确为教育用途 | 社区关注度高，2026-10 仍活跃；官方声明不进行真实交易 | MIT | 报告章节结构、persona 提示词组织、可解释结论 | 参考 |
| unclecode/crawl4ai | 面向 LLM 的异步爬虫 | 网页抓取、JS 渲染、Markdown 输出、网络与 console 捕获 | 不提供金融因子/推理；为上游数据采集器 | 下载量与社区使用度高，2026 年仍活跃；生产抓取常用 | Apache-2.0 | 异步批处理、渲染等待、内容清洗、抓取钩子 | 采纳（沿用隔离 worker） |
| AI4Finance-Foundation/FinGPT | 金融大语言模型与数据 | 不提供行情源 | 金融文本情感、NER、摘要等任务；LoRA 微调 | 学术研究项目，模型与数据公开；未见生产级金融业务验证 | MIT（品牌与商标另有约束） | 金融语料任务设计、情感标签体系 | 不采纳 |
| polakowo/vectorbt | 向量化回测库 | 不提供数据源，接收 pandas/numpy 数据 | 向量化参数扫描与回测 | 社区使用较广；据第三方报道已进入维护模式，PRO 为闭源后继 | Apache-2.0 + Commons Clause | 向量化评估、参数网格组织 | 不采纳（许可证与维护状态） |

### 3.4 表 3-3：Star 量级与活跃度核验

> 说明：以下均为 2026-10-26 检索到的第三方或官方页面观测值，仅用于量级判断；GitHub 实时值会继续变化。

| 项目 | Star 量级 | 活跃度观察 | 置信度 | 备注 |
| --- | --- | --- | --- | --- |
| microsoft/qlib | 约 4.5–5 万 | 2026-10 仍有提交 | 高 | 多个统计站点接近 |
| AI4Finance-Foundation/FinRL | 约 1.5–1.7 万 | 研究/教学向持续更新 | 中高 | 与 FinRL-Trading 仓库需区分 |
| ranaroussi/yfinance | 约 2.5 万 | 2026-10 仍有提交 | 高 | 下载量远高于 Star 量级 |
| akfamily/akshare | 约 2.2–2.3 万 | 2026-10 仍有提交 | 高 | 中文金融数据常用库 |
| wangzhe3224/awesome-systematic-trading | 约 0.4 万 | 策展型更新 | 中 | 不同站点 3.7k–4.4k |
| shiyu-coder/Kronos | 约 2–3 万 | 论文与权重公开 | 低 | 来源冲突：0.8 万、2.4 万、3.0 万均有出现 |
| vnpy/vnpy | 约 4.5–4.6 万 | 2026-10 仍有提交 | 高 | 多个统计站点一致 |
| hummingbot/hummingbot | 约 1.8–2 万 | 基金会与社区活跃 | 中 | 官网页面给出 1.9 万量级 |
| freqtrade/freqtrade | 约 5.2–5.4 万 | 2026-09 前后仍有提交 | 高 | PyPI 与第三方站点一致 |
| OpenBB-finance/OpenBB | 约 7–7.5 万 | 近期仍有提交 | 中高 | 单一第三方站点观测 |
| nautechsystems/nautilus_trader | 2.5 万以上 | 2026 年持续发版 | 中 | 官方站点口径 |
| TauricResearch/TradingAgents | 约 4–10 万 | 2026 年持续活跃 | 低 | 官方 4.4 万、第三方 6.5 万/10.2 万，差异大 |
| virattt/ai-hedge-fund | 约 6.2–6.4 万 | 2026-10 仍有提交 | 高 | 多个来源接近 |
| unclecode/crawl4ai | 约 6–8 万 | 2026 年持续发版 | 低中 | 3 月约 6.2 万、8 月约 8 万 |
| AI4Finance-Foundation/FinGPT | 约 1.4–2.1 万 | 研究项目 | 低中 | 来源差异较大 |
| polakowo/vectorbt | 约 0.7–0.9 万 | 维护模式 | 中 | 第三方评测与仓库说明一致 |

### 3.5 许可证与采用边界

- **GPL-3.0（freqtrade）**：不进入主仓库依赖，避免 copyleft 传染到分发链路。
- **LGPL-3.0（NautilusTrader）**：动态链接边界与桌面端分发复杂，不作为运行时依赖。
- **Apache-2.0 + Commons Clause（vectorbt）**：允许使用但限制“以该软件为主销售产品”，且项目处于维护模式，不引入。
- **OpenBB 许可证变更**：第三方报道称 v5（2026-09-29）起改为 Apache-2.0，此前为 AGPL-3.0；若未来复用其代码，必须按具体版本复核 LICENSE，不能只看最新版。
- **FinRL / FinGPT 商标约束**：代码为 MIT，但名称、Logo 等品牌资产另有商标声明，不得用于暗示官方背书。
- **TradingAgents 许可证冲突**：检索结果同时出现 MIT 与 Apache-2.0，任何代码级复用前必须以仓库 LICENSE 与具体 commit 为准。
- **awesome 列表许可证未核实**：仅作为阅读索引，不复制其内容进产品代码。

## 4. 分领域技术选型结论

### 4.1 OHLC 四价预测校准

**结论：仓库内闭环 + Qlib 方法论参考，不引入新的预测框架。**

- **复用现有实现**
  - `src/services/kronos/next_day_ledger.py`：预测与实际四价的留存、核对与不可改写约束。
  - `src/services/kronos/anchor_guard.py`：方向与价格锚定，防止预测漂移。
  - `src/services/quant/next_day_four_price_all.py`：全量兜底与独立进程预生成。
  - `src/services/ohlc_forecast.py`（工作区进行中）：四价融合、硬约束校验与偏差汇总的纯计算层。
  - `src/core/kline_predictor.py`：多周期共振、climax 阈值、动作漂移映射。
  - `docs/next-day-four-price-trading-rules.md`：规则唯一真源，先改文档再改代码。
- **借鉴开源思路**
  - Qlib 的“数据层 / 模型层 / 评估层”分离：把校准参数、评估窗口、上线阈值拆成独立配置，避免写死在推理服务。
  - Qlib 的滚动评估习惯：按时间切分训练/验证窗口，禁止用未来数据回头调参。
  - 四价分别建模：开盘、最高、最低、收盘的误差结构不同，不能共用一套缩放系数。
- **不引入**
  - FinRL、vectorbt、NautilusTrader：不解决四价口径与台账闭环问题，且带来许可证或运行时成本。
- **落地要点**
  1. 以字段为单位输出 MAPE、≤1%、≤2.5%、包住率、方向命中率，并按市场分层。
  2. 最高价包住率是当前最关键短板，优先做“上包络扩张”而不是整体放大区间。
  3. 校准参数进入版本化配置，保留最近 N 次校准记录与回滚开关。
  4. 样本量不足时只展示诊断，不自动改线上参数。
  5. 所有校准结论必须能回放到台账，禁止用面板之外的临时数据证明有效。
- **验收标准**
  - 同一评估窗口下，四价 KPI 不劣于基线；最高价包住率有可解释提升。
  - 校准前后可用同一台账重算，结果可复现。
  - 关闭校准开关后，系统回到当前基线行为。

### 4.2 个股周报全链路

**结论：仓库内新增编排单元，参考多角色报告结构，不引入外部 Agent 运行时。**

- **复用现有实现**
  - `src/reports/`：报告渲染与章节组织。
  - LLM 渠道与回退：`LITELLM_MODEL`、`LITELLM_FALLBACK_MODELS`、`LLM_CHANNELS` 等既有配置。
  - 通知链路：现有推送渠道与失败隔离。
  - 四价台账、AlphaSift 因子结果、大盘天气组件：作为周报输入而不是重复计算。
  - `src/services/weekly_report.py`（工作区进行中）：周线标准化、指标计算与本地快照。
- **借鉴开源思路**
  - TradingAgents：分析师 → 研究/辩论 → 风控 → 结论的角色拆分，用于组织周报章节与证据链。
  - ai-hedge-fund：按“结论 + 理由 + 风险 + 反方观点”组织可读段落。
  - OpenBB：统一字段与来源标注，避免同一指标在不同章节口径不一致。
- **不引入**
  - TradingAgents / ai-hedge-fund 的运行时与依赖：其定位是研究模拟，不承担本仓库的调度、缓存、通知与权限边界。
  - FinGPT 微调：本迭代使用现有 LLM 通道即可，训练与部署成本不成比例。
- **落地要点**
  1. 固定周度数据冻结时点，周报只读冻结快照，避免盘中数据漂移导致同一周报前后不一致。
  2. 幂等键使用“市场 + 周起始日 + 版本”，重复触发不重复推送。
  3. 章节建议：市场天气 → 组合/自选表现 → 因子与四价校准摘要 → 个股卡片 → 风险与下周关注。
  4. LLM 失败时降级为模板化摘要，并保留数据段落。
  5. 每个结论附来源与口径，禁止把模型生成内容伪装成数据事实。
- **验收标准**
  - 同一周重复生成结果一致（除时间戳）。
  - 单一 LLM 渠道失败不阻断整份周报。
  - 周报中的数字能追溯到具体数据源与计算时间。

### 4.3 多源数据接入

**结论：沿用现有 DataFetcherManager，参考 OpenBB 的 provider 注册与标准化，不引入 OpenBB 运行时。**

- **复用现有实现**
  - `data_provider/base.py` 的 `DataFetcherManager`：优先级、fallback、熔断、缓存。
  - `docs/data-source-stability.md` 已列出的 A 股、港股、美股源矩阵。
  - 已接入的 AkShare、yfinance、Tushare、Efinance、Baostock、Longbridge 等。
- **借鉴开源思路**
  - OpenBB：provider 作为可注册扩展，统一输入输出模型；每个 provider 明确能力边界与鉴权方式。
  - Qlib：数据集与特征层解耦，避免业务代码直接依赖某个上游字段名。
  - AkShare / yfinance：字段命名与失败模式作为适配层参考，不直接在主流程散落调用。
- **不引入**
  - OpenBB 作为运行时依赖：体量大、provider 密钥体系独立、历史许可证复杂。
  - vnpy gateway：面向交易执行，不是本仓库的数据采集抽象。
- **落地要点**
  1. 建立源注册表：市场、资产类型、能力（日线/实时/基本面/新闻）、鉴权、配额、超时、优先级。
  2. 健康度统一为可计算分数：成功率、延迟、最近错误、冷却时间。
  3. 每次取数记录来源、耗时、是否 fallback、是否 last-good。
  4. 跨源一致性校验：价格、日期、复权口径不一致时拒绝合并，而不是静默取一个。
  5. 单源失败只影响该能力，不拖垮整次分析。
- **验收标准**
  - 任意单源故障时，核心分析仍可完成并标注降级来源。
  - 报告与 API 响应中能看到数据来源与新鲜度。
  - 新增一个源只需改注册表与适配器，不改主流程。

### 4.4 爬虫调度 / Agent 推理

**结论：沿用 Crawl4AI 隔离 worker 与 AlphaSift LLM 重排，新增统一调度层；Agent 只做研究与解释，不直接下单。**

- **复用现有实现**
  - `scripts/crawl4ai_worker.py`：独立运行时，避免 Crawl4AI 固定依赖与主服务冲突。
  - `docs/crawl4ai-spider.md`：JS 渲染、networkidle、滚动、iframe/shadow DOM、XHR/console 捕获。
  - WebSocket `crawler_ohlc`：实时推送与前端中控台联动。
  - AlphaSift 适配层：因子初筛 + LLM 重排，保持外部契约固定 commit。
- **借鉴开源思路**
  - Crawl4AI：异步批处理、抓取钩子、Markdown 清洗、浏览器上下文复用。
  - TradingAgents：角色分工与证据链组织，用于“研究结论如何被质疑与复核”。
  - Agent Skills：把“检索、分析、实现、验证”固化为可复用流程，而不是每次靠临时提示词。
- **不引入**
  - Hummingbot / freqtrade：加密做市/交易机器人，与股票研究与盯盘场景不匹配。
- **落地要点**
  1. 统一任务模型：行情、新闻、公告、热点、财报等任务类型，带优先级与截止时间。
  2. 按域名限速、按任务去重（内容 SHA-256）、失败退避与熔断。
  3. 抓取产物落盘并带 TTL，避免重复抓取与内存膨胀。
  4. 调度层只负责“何时抓、抓什么、失败怎么办”，解析与业务判断留在服务层。
  5. Agent 推理设置工具预算、证据引用与超时；结论必须能回到原始抓取内容。
- **验收标准**
  - 队列积压、成功率、去重率、平均耗时可见。
  - 单站点故障不影响其他站点任务。
  - 任一 Agent 结论能定位到证据条目与抓取时间。

## 5. 多因子能力的补充判断

- **复用**：AlphaSift 已承担策略列表、全市场快照、初筛、因子评分与 LLM 重排；DSA 只负责开关、API 壳、数据 provider、展示与错误提示。这一边界应继续保持。
- **参考**：Qlib 的 Alpha158 / Alpha360 提供了“因子集合 + 数据集 + 评估”的组织方式，可借鉴其分类与命名，但不应把 Qlib 的示例数据或模型直接搬入主流程。
- **不引入**：独立因子计算框架、额外回测引擎。当前迭代更需要“因子注册表 + 版本 + 来源 + 评估记录”，而不是再增加一套计算引擎。
- **建议**：为每个因子记录名称、口径、数据依赖、更新频率、历史 IC/分层表现与失效条件；没有评估记录的因子不进入周报主结论。

## 6. 结合 GitHub Agent Skills 完成调研与落地的流程

### 6.1 Agent Skills 的机制

- Agent Skills 是围绕 `SKILL.md` 的开放标准：一个技能是一个目录，至少包含带 YAML frontmatter（`name`、`description`）的 `SKILL.md`，并可附带脚本与参考资料。
- 据公开资料，该标准由 Anthropic 推动并开放，后被多家 Agent 平台采用；Anthropic 已宣布将其捐赠给 Agentic AI Foundation。具体采用范围与时间以各平台文档为准。
- 在本仓库中，`.claude/skills/` 是协作技能的存放位置，`AGENTS.md` 是规则唯一真源；技能不能覆盖 `AGENTS.md` 的硬规则。

### 6.2 本次调研的 skill 化编排（建议流程）

| 阶段 | 建议技能 | 输入 | 关键动作 | 产物与门禁 |
| --- | --- | --- | --- | --- |
| 技能化检索 | `open-source-scout` | 能力域清单、候选项目 | 检索官方仓库/文档/PyPI/统计站点；记录检索日期与来源 | 候选表；必须标注置信度，禁止精确 Star 断言 |
| 仓库分析 | `repo-baseline-audit` | 相关目录与文档 | 阅读现有实现、测试、配置，标出复用点与缺口 | 基线表；每条结论附文件路径 |
| 选型决策 | `tech-selection` | 候选表 + 基线表 | 按匹配度、许可证、复用成本打分 | 决策记录；明确采纳/参考/不采纳 |
| 实现落地 | `feature-slice` | 决策记录 | 最小改动、先测试后实现、保持契约 | PR；禁止顺手重构与扩大 diff |
| 实现验证 | `verify-gate` | 变更 diff | 后端 CI、前端 lint/build、桌面端构建、文档核对 | 验证证据；失败项必须解释 |
| 交付 | `delivery-check` | diff + 证据 | 对照 PR 模板、CHANGELOG 扁平格式、UI 截图要求 | 可评审的交付说明 |

### 6.3 本仓库 `.claude/skills/` 的复用边界

| 现有 skill | 适用场景 | 不适用场景 | 约束 |
| --- | --- | --- | --- |
| `.claude/skills/analyze-issue/SKILL.md` | GitHub Issue 分析与归因 | 开源项目横向调研、架构选型 | 需先同步远端基线；产物写入 `.claude/reviews/`；不得强行 stash/reset |
| `.claude/skills/analyze-pr/SKILL.md` | PR 必要性、描述、验证证据与风险审查 | 技术选型、方案设计 | 只读审查；合入判定需人工确认；遵循 PR 模板 |
| `.claude/skills/fix-issue/SKILL.md` | 有明确 Issue 的修复闭环 | 无 Issue 的功能迭代、纯调研 | 必须补回归测试；禁止只修被点名行 |

**边界说明：**

- 现有三个 skill 都是 **Issue / PR 协作型**，不覆盖“外部开源项目评估”。本次不应硬套 `analyze-pr` 或 `fix-issue`。
- 若后续需要长期复用调研流程，建议新增 `.claude/skills/open-source-eval/SKILL.md`，但必须先获得确认，并执行 `python scripts/check_ai_assets.py`，避免出现第二套规则真源。
- 本报告为 docs-only 交付，因此没有触发上述 skill，也没有运行代码测试。

### 6.4 落地验证闭环

| 改动面 | 验证命令 | 通过标准 | 证据位置 |
| --- | --- | --- | --- |
| Python 后端 | `./scripts/ci_gate.sh`；`python -m pytest -m "not network"`；`python -m py_compile <changed_python_files>` | 阻断项全绿；新增路径有测试 | PR 描述 / CI |
| Web 前端 | `cd apps/dsa-web && npm ci && npm run lint && npm run build` | lint 与 build 通过 | PR 描述 / CI |
| 桌面端 | 先构建 Web，再构建 Electron | 产物可启动；更新保留必要缓存 | PR 描述 |
| 文档 | 核对命令、路径、配置项、工作流名称 | 与实际仓库一致 | PR 描述 |
| AI 协作资产 | `python scripts/check_ai_assets.py` | 校验通过 | CI `ai-governance` |
| UI / 报告 | 截图或前后对比 | 变化可见、口径一致 | PR 描述，不入库 |

## 7. 实施路线与风险控制

### 7.1 分阶段建议

| 阶段 | 范围 | 交付物 | 风险控制 |
| --- | --- | --- | --- |
| P0 | 基线收敛 | 源注册表草案、天气开关、亮色主题对比度清单、四价校准诊断 | 全部可开关；默认行为不变 |
| P1 | 周报与调度 | 周报编排、幂等投递、爬虫任务队列与去重 | 单渠道/单站点失败隔离 |
| P2 | 因子与推理增强 | 因子注册表、评估记录、Agent 证据链 | 工具预算、超时、人工复核 |

### 7.2 风险与回滚

| 风险 | 触发信号 | 缓解措施 | 回滚方式 |
| --- | --- | --- | --- |
| 许可证污染 | 引入 GPL/LGPL/Commons Clause 代码 | 依赖审计；只参考不复制 | 移除依赖并恢复 lock 文件 |
| 依赖冲突 | Crawl4AI 与主服务 LLM 依赖冲突 | 保持独立 worker 与隔离运行时 | 关闭 `CRAWL4AI_ENABLED` |
| 数据源限流 | 单源错误率上升、延迟升高 | 限速、熔断、last-good、来源降级 | 调整优先级或禁用该源 |
| 校准过拟合 | 小样本上指标异常变好 | 时间切分、样本量门槛、保留基线对照 | 关闭校准开关，回到基线参数 |
| LLM 成本/超时 | 周报生成时长与费用上升 | 分段生成、缓存、模板降级 | 关闭 LLM 段落，保留数据版 |
| 亮色主题回归 | 图表对比度不足、语义色失真 | 主题 token 化、视觉回归清单 | 强制 dark 主题或回退主题样式 |
| 天气开关语义不一致 | 前后端默认值不同 | 单一配置源、启动校验 | 关闭开关，恢复默认展示 |

## 8. 数据来源与核验记录

> 检索时间：2026-10-26。以下链接用于支撑正文事实；Star 数与活跃度为当日页面观测，不代表未来状态。

1. Qlib 仓库与统计：[gstars: microsoft/qlib](https://www.gstars.dev/repo/microsoft/qlib)、[ghtrends: microsoft/qlib](https://ghtrends.dev/microsoft/qlib/)、[Qlib 数据层文档](https://qlib.readthedocs.io/en/stable/component/data.html)
2. FinRL 许可与定位：[AI4Finance 概览 PDF](https://ai4finance.org/AI4Finance-Foundation-Executive-Overview.pdf)、[FinRL 第三方评测](https://www.clawstreet.io/ai-stock-trading-agents)、[Pinggy 评测](https://pinggy.io/amp/blog/best_ai_trading_agents/)
3. yfinance：[gstars: ranaroussi/yfinance](https://www.gstars.dev/repo/ranaroussi/yfinance)、[Awesome Python 金融数据](https://awesome-python.com/categories/data-ingestion-etl/financial-data/)、[yfinance 许可证说明](https://patch-diff.githubusercontent.com/ranaroussi/yfinance)
4. AKShare：[SkillFed: akshare](https://skillfed.io/packages/akshare)、[Awesome Python 金融数据](https://awesome-python.com/categories/data-ingestion-etl/financial-data/)、[PyPI: akshare](https://pypi.org/project/akshare/)
5. awesome-systematic-trading：[Gitstar Ranking](https://gitstar-ranking.com/wangzhe3224)、[SellYourBots 索引](https://www.sellyourbots.com/ai-tools.php)
6. Kronos：[掘金项目介绍](https://juejin.cn/post/7651799134606360612)、[arXiv 论文](https://arxiv.org/pdf/2508.02739)、[explainx 解读](https://www.explainx.ai/blog/kronos-foundation-model-financial-candlesticks-aaai-2026)
7. vn.py：[RepositoryStats](https://repositorystats.com/vnpy/vnpy)、[LibHunt](https://www.libhunt.com/r/vnpy)、[VeighNa 官网](https://www.vnpy.com/)
8. Hummingbot：[交易所连接器页面](https://hummingbot.org/exchanges/)、[白皮书](https://hummingbot.org/about/whitepaper/)
9. freqtrade：[PyPI 元数据](https://pypi.org/project/freqtrade/2026.6/)、[第三方仓库概览](https://tesign.com/en/repo/freqtrade/freqtrade/)
10. OpenBB：[第三方仓库概览](https://hysenlabs.com/projects/openbb-finance-openbb)、[许可证变更评述](https://wealthypot.com/stock-analysis-tools/openbb/)、[PyPI: openbb](https://pypi.org/project/openbb/)
11. NautilusTrader：[官网](https://nautilustrader.io/)、[PyPI](https://pypi.org/project/nautilus_trader/)
12. TradingAgents：[官网](https://tradingagents.co/)、[第三方仓库概览](https://www.shriramitventures.com/repositories/TauricResearch/TradingAgents)、[arXiv 论文](https://arxiv.org/pdf/2412.20138)
13. ai-hedge-fund：[ghtrends](https://ghtrends.dev/virattt/ai-hedge-fund/)、[第三方评测](https://www.mrtechking.com/ai-hedge-fund-github/)
14. Crawl4AI：[gstars](https://www.gstars.dev/repo/unclecode/crawl4ai)、[Agents-OSS](https://agents-oss.com/projects/crawl4ai/)、[官方文档](https://docs.crawl4ai.com/)
15. FinGPT：[官网](https://fingpt.io/)、[第三方仓库概览](https://olud.ai/project/ai4finance-foundation-fingpt.html)
16. vectorbt：[许可证说明](https://patch-diff.githubusercontent.com/polakowo/vectorbt)、[BacktestScore 评测](https://www.backtestscore.com/tools/vectorbt)
17. Agent Skills：[SkillMD 指南](https://skillmd.com/blog/ai-agent-skills-complete-guide)、[Claude 平台文档](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/overview)、[Anthropic 捐赠公告](https://www.anthropic.com/news/donating-agent-skills-to-the-agentic-ai-foundation)
18. 仓库内部基线：[数据源稳定性](../data-source-stability.md)、[Crawl4AI 蜘蛛](../crawl4ai-spider.md)、[AlphaSift 集成](../alphasift-integration.md)、[次日四价规则](../next-day-four-price-trading-rules.md)

## 9. 结论复核清单

- [ ] 四个能力域均明确“复用 / 参考 / 不引入”，没有新增未审计的运行时依赖。
- [ ] 所有许可证结论均指向具体来源；冲突项已在正文标注需复核。
- [ ] 所有 Star 数字仅为量级，未作为技术选型的唯一依据。
- [ ] 周报、校准、多源、调度的验收标准均可落到现有测试或 CI。
- [ ] 新增 skill 前先确认单一真源，并执行 `python scripts/check_ai_assets.py`。
- [ ] 涉及 UI 的改动在 PR 中附截图；一次性证据不进入仓库文件。
