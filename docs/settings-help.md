# 设置页配置帮助维护说明

设置页配置帮助用于把配置项的关键说明放到 WebUI 内部，减少用户在设置页和文档之间反复切换。页面上仍保留短描述，详细说明通过配置项标题旁的 help icon 打开。

本文只说明帮助系统的维护规则，不替代完整配置文档。配置语义、默认值、运行时优先级和排障细节仍以 `.env.example`、`docs/full-guide.md` 及对应专题文档为事实源。

## 数据结构

后端配置注册表在 `src/core/config_registry.py` 中为字段追加帮助元数据：

- `help_key`：前端多语言帮助文案的稳定 key。
- `examples`：可直接展示的配置样例。敏感字段只能使用占位符，例如 `sk-xxxx`、`your_token`。
- `docs`：相关文档链接，优先指向仓库内已有专题文档或完整指南。
- `warning_codes`：面向前端或后续校验扩展的稳定提示 code。

前端长文案维护在 `apps/dsa-web/src/locales/settingsHelp.ts`：

- 默认展示中文文案。
- 英文文案保留同样结构，便于后续扩展语言切换。
- 文案应解释用途、取值说明、影响范围、注意事项和相关文档，不应复制完整专题文档。

## WebUI 语言说明（非配置项）

本项目新增独立的 WebUI 界面语言能力（`zh` / `en`），用于静态页面文案、导航与通用控件文案。该状态与 `REPORT_LANGUAGE` 解耦，不改写报告语言语义。

- 状态键：`dsa.uiLanguage`（`localStorage`，浏览器端持久化）。
- 初始化优先级：`localStorage` 有效值优先，其次识别浏览器语言（`zh-*` / `en-*`），最后回退 `zh`。
- 该语言开关不属于 `.env` 配置字段，不在 `system/config` 的可配置字段清单中体现。
- 界面切换会同步 `document.documentElement.lang`（`zh-CN` 或 `en`）以利于可访问性与无障碍语义。

## 界面文案配置（设置 → 文案配置）

Web 界面所有展示文案都已收口到统一文案表，可在「设置 → 文案配置」页免编译、免重启地在线改写。

- **默认文案**（唯一事实源）：`apps/dsa-web/src/i18n/uiText.ts` 存放语义键（`common.*`、`settings.*`、`dashboard.*` 等，含 `zh` / `en` 两份）；`apps/dsa-web/src/i18n/uiTextAuto.ts` 存放历史硬编码文案按原文去重后的键（`auto.<目录>.<序号>`），由脚本生成，不手工排序。
- **覆盖值**（后台可改）：只存改写过的那部分，落在 SQLite 的 `ui_text_overrides` 表；`ui_text_versions` 每次写入追加一份全量快照，保留最近 200 条，可在页面上查看历史并一键回滚。
- **接口**：`GET /api/v1/ui-text/bundle`（免鉴权，返回 `version` / `updated_at` / 按语言分组的覆盖值）、`GET /api/v1/ui-text/versions`、`GET /api/v1/ui-text/versions/{id}`、`POST /api/v1/ui-text/entries`、`POST /api/v1/ui-text/reset`、`POST /api/v1/ui-text/versions/{id}/restore`；写接口与系统配置一致，需要管理员权限。
- **fallback 链**：当前语言覆盖值 → 当前语言默认文案 → 中文覆盖值 → 中文默认文案 → 键名，任何一层丢失都不会渲染空白。
- **热生效**：页面启动拉取一次 `bundle`，之后每分钟与页面重新可见时按 `version` 对齐；保存成功后立即刷新，`UiLanguageProvider` 上下文更新驱动路由子树重渲染（保留页面内部状态），无需刷新或重启。
- **重新生成 auto 文案**：改动前端源码里的硬编码文案后，在 `apps/dsa-web` 下执行 `node scripts/extract-ui-text.mjs --apply`。脚本只处理 JSX 文本、展示型属性（`aria-label` / `placeholder` / `label` / `content` 等）与展示位置的字符串字面量，跳过 `src/i18n`、测试文件、比较/分支等逻辑位置，并按原文去重复用已有键。
- **桌面端壳层文案**（Electron 原生部分）：对话框、托盘菜单、系统通知和启动加载页由 `apps/dsa-desktop/copy.js` 的 `desktop.*` 默认文案表提供，覆盖值放在 `<userData>/desktop-copy.json`（可用环境变量 `DSA_DESKTOP_COPY_FILE` 指向其他路径），按文件 mtime 每次调用重新读取，改完文件下一次弹窗即生效；读不到或 JSON 非法时回退默认文案。这部分不经过 Web「文案配置」页，也不写 `ui_text_overrides`。
- **不纳入文案表**：`.env` 配置项、报告正文与通知长正文（后端模板渲染出的结果，不是模板本身）、日志与异常堆栈（随 `REPORT_LANGUAGE` 或原样输出）；通知与机器人回复里的固定短文案改由下节的「后端通知 / 机器人文案」机制维护，LLM prompt 与报告模板改由「Prompt 与报告模板」页维护（见 `docs/prompt-and-report-templates.md`）。

### 后端通知 / 机器人文案

后端通知渠道展示名、大盘休市提示和机器人命令回复使用同一套覆盖表，键名、默认值与解析器都在后端代码里。

- **键命名**：`backend.notify.<名字>` 用于通知相关文案（如 `backend.notify.channel.wechat`、`backend.notify.marketClosed`）；`backend.bot.<命令>.<名字>` 用于机器人回复（如 `backend.bot.help.title`、`backend.bot.ask.analysisFailed`）。
- **默认文案**：`src/services/backend_copy.py` 的 `BACKEND_COPY_DEFAULTS`，值与迁移前代码里的中文原文逐字一致；设置页「默认」列展示的就是这里的内容。
- **解析优先级**：当前 `REPORT_LANGUAGE` 语言的覆盖值 → 中文覆盖值 → 默认文案 → 键名；缺参数时保留 `{name}` 占位符，不抛异常。
- **生效时间**：进程内按 `UITextStore.get_bundle()` 的 `version` 缓存，最多每 5 秒探测一次；在「设置 → 文案配置」保存后最迟 5 秒内对通知发送与机器人回复生效，无需重启。
- **目录接口**：`GET /api/v1/ui-text/catalog`（免鉴权）返回 `{items: [{key, group, default_text, override: {zh, en}}]}`，`group` 由键前缀推导（`backend.notify.*` → `notify`，`backend.bot.*` → `bot`），按 `key` 排序；设置页据此把后端键并入文案列表，本地没有该键时用 `default_text` 作为默认值与 placeholder。
- **异常回退**：数据库不可用、覆盖值读取失败或语言识别异常都会被吞掉并退回默认文案 / 键名，文案层故障不影响通知发送与机器人回复；解析器 import 期不读数据库。
- **不进文案表的部分**：报告正文与通知长正文（渲染结果）、日志、异常堆栈、docstring / 注释；LLM prompt 与报告模板不在此表，已在下节「LLM Prompt / 报告模板配置」中提供独立的覆盖与版本机制。

### LLM Prompt / 报告模板配置

LLM 系统提示词与报告模板属于功能契约，不进入界面文案表，使用独立的 `prompt_overrides` / `prompt_versions` 表与管理员专属接口维护。

- 默认真源仍是代码常量与 `templates/*.j2`，注册表只保存元数据，不复制文本。
- 覆盖值保存后最多 5 秒内生效；读库或渲染异常一律回退默认内容。
- 接口 `/api/v1/prompts/*` 全部需要管理员权限，提供目录、单条读取、保存、重置、预渲染、版本列表与回滚。
- 修改提示词会使 provider prompt cache 失效，建议低峰期调整。
- 完整说明见 [`docs/prompt-and-report-templates.md`](prompt-and-report-templates.md)。

## 覆盖范围

PR1 覆盖基础设施与首批代表性配置项：

- `STOCK_LIST`
- `LITELLM_MODEL`
- `LLM_CHANNELS`
- `FEISHU_WEBHOOK_URL`
- `WEBUI_HOST`

PR2 继续覆盖高频、易填错配置项：

- AI 模型运行时：Agent 主模型、fallback 模型、高级 YAML 路由、temperature、provider API Key、OpenAI-compatible Base URL。
- LLM Channels 编辑器内部字段：渠道名、协议、Base URL、API Key、模型列表、运行时能力检测、主模型、Agent 主模型、fallback、Vision 和 temperature。
- 数据源与搜索：Tushare、股票索引远程更新开关、实时行情优先级、实时技术指标、搜索 API Key、SearXNG、筹码分布、新闻窗口。
- 通知：Webhook、Telegram、邮件、Discord/Slack 等聊天平台、报告输出、Webhook SSL 校验。
- WebUI / auth / schedule / proxy：Host、Port、登录保护、可信反向代理、定时任务、交易日检查、网络代理。

PR3 registered-field slice / 阶段性补齐：聚焦 Web 设置页中实际展示/可配置字段的 Help 补齐，包括通用配置卡片当前可见字段和 AI legacy 条件可见字段：

- Agent 配置（21 字段）：Agent 模式、最大推理步数、策略列表、策略目录、自然语言路由、架构、编排器模式、超时、风险否决、Deep Research 预算/超时、记忆、策略自动权重、策略路由、问股可见对话上下文压缩、事件监控开关/间隔、告警规则 JSON。
- 回测配置（5 字段）：回测开关、评估窗口、最小记录年龄、引擎版本、中性回报带。
- 报告配置（9 字段）：仅推送摘要、显示模型名、模板目录、渲染引擎、完整性校验/重试、历史信号对比、逐股推送、合并邮件。
- 通知路由配置（9 字段）：报告/告警/系统错误渠道路由、去重/冷却、静默时段/时区、最低等级、每日摘要（预留）。
- 系统运行时（7 字段）：日志级别、调试模式、最大并发、分析间隔、大盘分析开关/市场/配色。
- AI legacy 与 Anspire 配置：provider 专用多 Key、模型名、温度、Vision 模型、max tokens 与 Anspire LLM 网关字段。
- 数据源与搜索：TickFlow、SerpAPI、Brave、Bocha、MiniMax、SearXNG 公共实例、BIAS 阈值和 Pytdx 服务器字段。
- 通知高级字段：飞书高级安全/应用字段、Telegram topic、Discord/Slack 高级字段、Pushover、ntfy、Gotify、PushPlus、ServerChan3、AstrBot 和自定义 Webhook 高级模板/鉴权字段。

Issue #1512 收口后，Web 设置页只展示后端配置注册表中的正式字段。未注册的 `.env` key 不再作为普通可编辑设置项展示，避免 raw key、`Auto-inferred field metadata.` 和无 help 按钮的配置项进入中文界面；这些 key 仍可通过 `.env` 文件或导入/导出能力保留和维护。

例外：`LLM_CHANNELS` 声明的动态渠道详情键（如 `LLM_DEEPSEEK_API_KEY`、`LLM_MY_PROXY_MODELS`）会保留在配置接口返回中，供“AI 模型接入”编辑器读取和保存；它们不作为普通配置卡片展示，也不复用 `WEB_SETTINGS_HIDDEN_FROM_UI` 的运维隐藏语义。

暂不纳入 Web 设置页展示的低频/运维类 `.env` 变量包括 `DATABASE_PATH`、`SQLITE_*`、`USE_PROXY`、`PROXY_HOST`、`PROXY_PORT` 等。若后续需要在 Web 中编辑这些字段，应先在 `src/core/config_registry.py` 中正式注册并补齐 help 元数据，而不是依赖自动推断。

### 覆盖边界

- `settingsHelp.ts` 中的 `settings.llm_channel.*` 系列为 LLM 渠道编辑器内部字段说明，仅用于前端渲染，不对应 `.env` 的单独配置项；这是 PR2 中刻意的“内置扩展”设计，用于提升编辑器可用性。
- 其余 help 文案均应能从 `src/core/config_registry.py` 中某个字段的 `help_key` 映射到后端注册元数据，便于与文档源、`warning_codes` 一起统一维护。

## 事实源优先级

新增或修改帮助文案时，优先从以下位置核对：

1. `.env.example`：配置键名、默认值、样例格式和敏感占位符。
2. `docs/full-guide.md`：主要配置说明、运行入口和部署上下文。
3. `docs/LLM_CONFIG_GUIDE.md`、`docs/llm-providers.md`：LLM 优先级、Channels、provider/model、兼容边界和排障说明。
4. 专题文档：例如 `docs/bot/feishu-bot-config.md`、`docs/deploy-webui-cloud.md`、`docs/desktop-package.md`。
5. 代码实现和测试：当文档与代码不一致时，先以可执行实现为准，并同步修正文档。

## 维护边界

- 帮助文案不能改变配置保存、校验、运行时优先级、`.env` 写回或环境变量覆盖语义。
- 不展示真实密钥、账号、token、Webhook 完整值或本机绝对路径。
- LLM 相关示例如果写入具体 provider 前缀、模型名或 Base URL，必须能追溯到当前仓库文档或官方来源；否则应使用占位符或链接到事实源。
- 对第三方模型/API 的可用性、LiteLLM 兼容窗口或 provider fallback 规则，不在设置帮助中单独承诺；需要变更时必须同步更新专题文档和 PR 兼容性说明。
- 中英双语文案应保持同一语义范围。若只更新一种语言，需要在交付说明中写明原因。
- 首屏短描述保持简洁，详细说明放在 help dialog 中，避免 hover tooltip 与常驻短描述重复。

## 重启语义

设置页保存通常只写入 `.env` 并触发可运行时重载的配置刷新。帮助文案和 `warning_codes` 必须显式区分以下情况：

- `WEBUI_HOST`、`WEBUI_PORT`：监听地址和端口只在进程启动时绑定，保存后必须重启当前进程、Docker 容器或服务管理器才会生效。
- `RUN_IMMEDIATELY`：非 schedule 模式启动期单次运行配置，保存后不会让已运行的 WebUI/API 进程立即触发分析。
- Web 设置页不直接暴露 `SCHEDULE_TIME` / `SCHEDULE_TIMES` / `SCHEDULE_RUN_IMMEDIATELY` 等内部键；用户通过“定时任务”卡片维护启用状态、多个执行时间和立即执行一次。
- `SCHEDULE_ENABLED`：WebUI/API/Desktop 长运行进程（包括 `python main.py --serve --schedule`）会在保存后按新值启动或停止 runtime scheduler；纯 CLI schedule 模式（`python main.py --schedule`）仍按启动时参数和配置运行。
- `SCHEDULE_TIME`、`SCHEDULE_TIMES`：不是重启必需项。`SCHEDULE_TIMES` 为空时使用 `SCHEDULE_TIME`；已运行的 scheduler 会按新时间重建 daily jobs。
- `SCHEDULE_RUN_IMMEDIATELY`：schedule 模式启动行为，保存后不会让当前进程立即执行一次分析；手动执行请使用 runtime scheduler 的 run-now API。
- runtime scheduler 的 run-now API 只会在没有分析任务运行时接受请求；如果已有分析在执行，会返回忙碌状态，Web 设置页会提示稍后重试。
