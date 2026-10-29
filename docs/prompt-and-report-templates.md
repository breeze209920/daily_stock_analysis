# LLM Prompt 与报告模板配置

本文说明 LLM 系统提示词与报告模板的可配置化机制：默认真源、覆盖存储、校验规则、生效方式、异常回退、版本历史与接口清单。

Prompt / 报告模板属于功能契约（影响分析输出结构与质量），因此**不进入**界面文案表（`ui_text_overrides` / `ui-text` 接口），而是使用独立的 `prompt_overrides` / `prompt_versions` 表与管理员专属的 `/api/v1/prompts` 接口。

## 默认真源

默认内容永远来自代码常量或模板文件，注册表（`src/services/prompt_registry.py::PROMPT_DEFINITIONS`）只保存元数据与 `default_loader`，**不复制文本**，避免两份真源漂移。

| id | 类型 | 默认真源 | 使用点 |
| --- | --- | --- | --- |
| `prompt.agent.system` | prompt | `src/agent/executor.py::AGENT_SYSTEM_PROMPT` | `AgentExecutor.execute()`（legacy 变体仍走 `LEGACY_DEFAULT_AGENT_SYSTEM_PROMPT`） |
| `prompt.chat.system` | prompt | `src/agent/executor.py::CHAT_SYSTEM_PROMPT` | `AgentExecutor.chat()`（legacy 变体同上） |
| `prompt.chat.summary` | prompt | `src/agent/chat_context.py::SUMMARY_SYSTEM_PROMPT` | `build_summary_messages()` |
| `prompt.image.extract` | prompt | `src/services/image_stock_extractor.py::EXTRACT_PROMPT` | `call_vision_prompt()`（未显式传入 prompt 时） |
| `prompt.news.ocr` | prompt | `src/stock_platform/news_capture.py::OCR_PROMPT` | `_ocr_with_vision()` |
| `prompt.market.phase` | prompt | `src/market_phase_prompt.py::format_market_phase_prompt_section`（代码按语言 / 阶段动态生成） | `format_market_phase_prompt_section()` |
| `template.report.markdown` | template | `templates/report_markdown.j2` | `src/services/report_renderer.py::render("markdown")` |
| `template.report.brief` | template | `templates/report_brief.j2` | `src/services/report_renderer.py::render("brief")` |
| `template.report.wechat` | template | `templates/report_wechat.j2` | `src/services/report_renderer.py::render("wechat")` |

补充说明：

- `templates/_macros.j2` 不开放编辑。覆盖后的模板仍可通过 `{% from '_macros.j2' import ... %}` 使用磁盘上的共享宏。
- `prompt.market.phase` 的默认段落由代码按 `report_language` 与阶段动态生成，目录里的 `default_content` 是该生成器的示例输出；一旦保存覆盖值，运行时**整段替换**为覆盖文本，不再拼接动态字段。因此该条目有独立的[时效性校验](#时效性校验promptmarketphase)。
- `prompt.agent.system` / `prompt.chat.system` 使用 `str.format` 注入 `market_role`、`market_guidelines`、`default_skill_policy_section`、`skills_section`、`language_section`；覆盖内容中的字面花括号需要写成 `{{ }}`，否则保存时会因格式化失败被拒绝。

## 覆盖存储

新增两张表（`src/storage.py`）：

- `prompt_overrides`：每个 `prompt_id` 一行，保存 `content`、`content_hash`、`updated_at`、`updated_by`。没有覆盖行时代表使用默认内容。
- `prompt_versions`：每次写操作（save / reset / restore）追加一条快照，保存当时的 `content` / `content_hash` / `action` / `operator` / `summary`。**每个 `prompt_id` 独立保留最近 50 条**，超出部分自动清理。

## 校验规则

`validate_content(definition, content) -> (ok, errors, warnings)`：

- 内容非空，长度 ≤ 40000 字符。
- `kind='template'`：`jinja2.Environment().parse(content)` 必须通过；`variables` 中的变量名必须全部出现在内容中。
- `kind='prompt'`：`variables` 中的变量名必须全部出现在内容中；含变量的 prompt 还会做一次样例 `str.format`，花括号不成对会被拒绝。
- warning：内容与默认文本哈希一致时提示「无需覆盖」，不阻断保存。

模板必需的变量清单随模板而定，例如 `report_brief.j2` 必须出现 `report_date` / `results` / `enriched` / `labels` / `buy_count` / `sell_count` / `hold_count`。

## 时效性校验（prompt.market.phase）

市场阶段段落描述的是「此刻市场处于什么阶段」，默认由代码按时段动态生成。覆盖值是静态文本，一旦内嵌具体日期，日期就会随时间失效，继续注入会让模型把过期时段当成当前时段。因此该条目单独配置了时效性策略（`src/services/prompt_registry.py` 的 `FRESHNESS_POLICIES`）：

- **策略**：`max_age_days = 7`。以内容中**最新的绝对日期**为基准，超过 7 天后判为过期。
- **日期识别**：识别年份在前的写法 `YYYY-MM-DD`、`YYYY/M/D`、`YYYY.M.D`、`YYYY年M月D日`、`YYYY年M月D号`、`YYYYMMDD`（8 位纯数字必须自身是合法日期且不与其它数字相邻，成交量 / 随机编号等非法日期按普通数字忽略）、月份级 `YYYY.M`（按该月**最后一天**判断时效，避免月初写入就立刻过期；只接受点号写法，且不接受 `1`–`12` 之外的月份，避免把价格 / 版本号误判）；`29/10/2026` 这类日 / 月在前的写法只标记为「含日期但无法判断时效」并提示改用年份在前写法，不参与过期计算；不含年份的 `M月D日` 不识别，避免把普通数字误判成日期。
- **保存校验**（`validate_content`）：
  - 内容含日期且未过期 → 保存成功，返回 warning「最多保留 7 天，超期后运行时自动回退默认动态段落（{expires_at}）」。
  - 内容含日期但已超过 7 天 → **拒绝保存**（422），错误项说明最新日期与超期天数，要求改用不含日期的通用表述或填入当前最新数据。
  - 不含任何绝对日期 → 视为通用表述（例如「聚焦盘中状态，不描述已发生的今日走势」），长期有效，不产生时效性提示。
  - 含日期但写法无法解析（如 `29/10/2026`）→ 保存成功但返回 warning，提示改用年份在前的写法；该值不会被判定为过期。
- **运行期兜底**：`get_override_content('prompt.market.phase')` 命中过期时返回 `None`，`format_market_phase_prompt_section()` 随即回退到按语言 / 阶段动态生成的默认段落，并记录一条 warning 日志。历史遗留的过期覆盖值因此不会污染分析提示词，但仍保留在库中可查看、可删除。
- **目录暴露**：catalog 的每个条目都带 `freshness` 字段（`policy` / `max_age_days` / `time_bound` / `date_tokens` / `latest_date` / `expires_at` / `is_stale`），设置页据此显示「时效性」说明与「已过期」标记。
- **边界**：策略只挂在 `prompt.market.phase`，其它 prompt 与报告模板的 `freshness.policy` 恒为 `false`，行为与之前完全一致。

## 热生效

- 覆盖值在进程内按 `prompt_id` 缓存，**最多每 5 秒探测一次数据库**；保存 / 重置 / 回滚会立刻清空缓存并立即生效。
- 数据库尚未初始化时（例如 import 期、离线单测）不会为了读覆盖值而新建数据库，直接使用默认内容；数据库初始化后的下一个 5 秒窗口内开始生效。
- 读库异常、覆盖行为空、内容为空串一律回退默认内容，提示词 / 模板层故障不影响分析、报告或通知主流程。

## 异常回退

- `resolve_prompt(id)`：DB override → 默认内容；仅未知 id 抛 `KeyError`。
- 报告渲染：覆盖模板优先加载；读不到或渲染抛异常时回退磁盘上的默认模板文件，仍失败才返回 `None`（调用方沿用既有 fallback）。
- 视觉 / OCR / 会话摘要 / agent prompt：覆盖值读取或格式化异常时不阻断主流程，使用代码常量继续执行。

## 版本历史与回滚

- `GET /api/v1/prompts/{prompt_id}/versions` 返回 `{items:[{id, created_at, operator, summary, action, changed}]}`，`action` 取值 `save` / `reset` / `restore`，`changed` 表示该快照内容是否与默认文本不同。
- 回滚到某版本会写入新的快照并立即生效；若目标快照内容与默认文本一致（例如 `reset` 快照），则直接删除覆盖行，回到默认内容。

## 接口清单（全部需要管理员权限）

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/v1/prompts/catalog` | `{items:[{id, kind, group, title, description, source_path, variables, default_content, override_content, updated_at, updated_by, freshness}]}` |
| GET | `/api/v1/prompts/{prompt_id}` | 单条，结构同上 |
| PUT | `/api/v1/prompts/{prompt_id}` | body `{content}`，校验失败返回 422 且 `detail.errors` 带完整错误；成功返回 `{version, warnings}`；`content` 为空串表示重置 |
| POST | `/api/v1/prompts/{prompt_id}/reset` | `{version}` |
| POST | `/api/v1/prompts/{prompt_id}/preview` | body `{content}`，返回 `{rendered, errors, warnings}`；模板用内置样例上下文渲染，渲染异常转成 `errors` 不抛 500 |
| GET | `/api/v1/prompts/{prompt_id}/versions` | `{items:[...]}` |
| POST | `/api/v1/prompts/{prompt_id}/versions/{version_id}/restore` | `{version}` |

与 `/api/v1/ui-text/*` 的差异：`ui-text` 的 bundle / catalog 免鉴权，因为前端需要在首屏拉取默认文案；prompt / 模板属于服务端敏感内容，**所有路由都挂 `require_admin`**。

## 注意：提示词变更会使 provider prompt cache 失效

多数 LLM provider（Gemini / Anthropic / OpenAI 等）会按前缀命中 prompt cache。修改系统提示词或报告模板后，下一次请求的 prompt 前缀发生变化，供应商侧的缓存会整体失效，表现为首轮 `cached_tokens` 归零、耗时与成本短期上升。建议：

- 在业务低峰期批量调整，避免盘中反复微调；
- 变更后观察用量统计里的缓存命中率是否恢复；
- 若需要回滚，优先用版本回滚而不是再次手写旧文本。

## 未纳入范围

- `templates/_macros.j2`：报告共享宏，不开放编辑。
- 报告 / 通知正文中的自由文本（LLM 生成内容、`AnalysisResult` 字段拼接、决策信号摘要等）：不属于 prompt 或模板，仍按上游生成结果输出。
- UI 文案：仍走 `ui_text_overrides` 与「设置 → 文案配置」。
- 其余未登记的 prompt（`src/agent_core/prompts/**/*.yaml` 等）：本批不接入，后续按需扩展 `PROMPT_DEFINITIONS`。
