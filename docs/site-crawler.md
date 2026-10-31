# 全站智能爬虫

`src/services/site_crawler/` 是仓库内的通用全站抓取模块：从起始 URL 自动发现并遍历同站页面，
处理分页、动态加载与嵌套路由，可选接入项目现有 LLM 配置做页面理解与结构化清洗，最终输出原始
内容 + 结构化数据集。它独立于股票分析主流程，不影响 `main.py` / API / Web / Desktop 的既有行为。

## 快速开始

```bash
# 纯 HTTP 抓取（默认）
python -m src.services.site_crawler https://example.com

# 限制规模并放慢速度
python -m src.services.site_crawler https://example.com --max-pages 100 --max-depth 3 --delay 1.0

# 浏览器模式：渲染、滚动、点击「加载更多」（需 Playwright + Chromium）
python -m src.services.site_crawler https://example.com --navigation browser

# 关闭 LLM 增强；或指定模型
python -m src.services.site_crawler https://example.com --llm off
python -m src.services.site_crawler https://example.com --llm auto --llm-model deepseek-chat

# 只抓文章页，排除标签页
python -m src.services.site_crawler https://example.com \
  --include '/article/' --exclude '/tag/' --max-pagination 10
```

编程调用：

```python
from src.services.site_crawler import CrawlConfig, SiteCrawler

config = CrawlConfig.from_env(
    "https://example.com",
    max_pages=50,
    max_depth=2,
    llm_mode="off",
    navigation_mode="http",
)
summary = SiteCrawler(config).crawl()
print(summary["runDir"], summary["stats"]["pages_crawled"])
```

## Web 入口

登录后从「系统 → 全站爬虫」进入（路由 `/site-crawler`），页面提供与接口一致的配置项：

1. 填写起始 URL、页数与深度，选择 `http` / `browser` 导航模式与 LLM 模式；
2. 可调整请求间隔、分页序列上限、robots / sitemap / 同站开关，以及 URL 白名单 / 黑名单；
3. 点击「开始抓取」后任务在后台运行，页面每 2 秒轮询状态与实时统计；
4. 任务成功后点「下载结果 zip」即可获取 `pages.jsonl` / `structured.jsonl` / `pages.csv` / `links.csv` / `manifest.json`；
5. 成功任务下方自动展示「结果分析」：页面总数、有内容页数、平均 / 最长字数、页面类型分布，以及页面清单（标题、类型、字数、深度，标题可直接打开原页）；
6. 首页与各内容页右侧常驻「全站爬虫」悬浮入口（`apps/dsa-web/src/components/robot/SiteCrawlFab.tsx`，桌面与移动端均显示）：空闲时显示为「全站爬虫」胶囊按钮，有任务运行时展开为「全页自动采集中 · N/M 页」，点击进入本页；移动端上移到 8rem 避开底部浮标横排，桌面端位于既有蜘蛛 / 助手浮标上方；
7. 下方「最近任务」列出当前进程内的历史任务，点击可查看统计、重新下载或查看结果分析。

## HTTP 接口

服务端启动后（`python main.py --serve` 或 `uvicorn server:app`）可通过 `/api/v1/site-crawler` 发起异步任务。
接口复用平台登录鉴权（`require_platform_user`），未登录返回 401；任务在后台线程执行，同一时刻只跑
`DSA_SITE_CRAWLER_API_CONCURRENCY`（默认 1）个任务，已有任务在跑时返回 409。

| 方法与路径 | 说明 |
| --- | --- |
| `POST /api/v1/site-crawler/jobs` | 创建任务，返回 `jobId`、`status`、规范化后的 `request` |
| `GET /api/v1/site-crawler/jobs` | 列出最近 50 条任务（新的在前） |
| `GET /api/v1/site-crawler/jobs/{job_id}` | 查询状态、实时统计（`running` 时也可读） |
| `GET /api/v1/site-crawler/jobs/{job_id}/analysis?limit=20` | 分析结果：页面清单（标题 / 类型 / 字数 / 深度 / 摘要）与确定性洞察（总页数、平均字数、类型分布） |
| `GET /api/v1/site-crawler/jobs/{job_id}/download` | 下载结果 zip（仅 `succeeded` 可下载，否则 409） |

请求体字段与 CLI 对应（`max_pages` 上限 200、`max_depth` 上限 5）：

```json
{
  "url": "https://example.com",
  "max_pages": 20,
  "max_depth": 2,
  "navigation_mode": "http",
  "llm_mode": "off",
  "respect_robots": true,
  "follow_sitemaps": true,
  "same_site_only": true,
  "max_pagination_pages": 10,
  "request_interval": 0.5,
  "include_patterns": [],
  "exclude_patterns": [],
  "inline_html": false
}
```

```bash
# 创建任务
curl -X POST http://127.0.0.1:8000/api/v1/site-crawler/jobs \
  -H 'Content-Type: application/json' \
  -b 'session=...' \
  -d '{"url":"https://quotes.toscrape.com","max_pages":10,"max_depth":1}'

# 查询状态
curl http://127.0.0.1:8000/api/v1/site-crawler/jobs/<jobId> -b 'session=...'

# 下载 zip
curl -OJ http://127.0.0.1:8000/api/v1/site-crawler/jobs/<jobId>/download -b 'session=...'
```

安全与生命周期说明：

- 起始 URL 仅接受 http(s)，并拒绝 `localhost` / `127.` / `10.` / `192.168.` / `169.254.` 等本机与内网地址（防 SSRF）。
- 任务记录保存在进程内存，重启后历史任务查询会返回 404，但已导出的 `data/crawler_runs/<run>/` 目录仍在。
- 并发数、页数与深度上限均为保护线上小机器的硬约束；提高并发前请评估 Chromium 内存占用。

## CLI 参数

| 参数 | 默认 | 说明 |
| --- | --- | --- |
| `URL` / `--url` | 必填 | 起始 URL，仅支持 http(s) |
| `--max-pages` | 200 | 最多成功抓取的 HTML 页面数 |
| `--max-depth` | 4 | 链接跳转深度上限（种子页为 0） |
| `--delay` | 1.0 | 同 host 请求间隔（秒） |
| `--jitter` | 0.3 | 间隔随机抖动（秒） |
| `--timeout` | 20 | 单请求超时（秒） |
| `--retries` | 3 | 网络/5xx/429 重试次数 |
| `--max-pagination` | 20 | 单个分页序列最多跟进页数 |
| `--navigation` | `http` | `http` 或 `browser`（Playwright） |
| `--scroll-steps` | 3 | 浏览器模式滚动步数 |
| `--browser-clicks` | 5 | 浏览器模式最多点击「加载更多」次数 |
| `--include` / `--exclude` | 空 | URL 正则白名单 / 黑名单，可重复传入 |
| `--no-robots` | 关闭 | 跳过 robots.txt（谨慎使用） |
| `--no-sitemaps` | 关闭 | 跳过 sitemap 发现 |
| `--allow-external` | 关闭 | 允许跨站抓取（默认仅同站） |
| `--no-subdomains` | 关闭 | 同站判断不包含子域名 |
| `--no-inline-html` | 关闭 | `pages.jsonl` 不内联原始 HTML |
| `--llm` | `auto` | `off` / `auto` / `full` |
| `--llm-max-pages` | 30 | 最多对多少页调用 LLM |
| `--llm-model` | 项目默认 | 覆盖 `LITELLM_MODEL` |
| `--out` | `data/crawler_runs` | 输出根目录 |
| `--print-json` | 关闭 | 以 JSON 打印完整运行摘要 |

`--llm full` 与 `auto` 当前都受 `--llm-max-pages` 上限约束，区别只体现在摘要的语义标记上；
避免「full 模式无限调用」带来的成本与反爬风险。

## 环境变量

所有配置均为可选，不配置即可运行。完整模板见 `.env.example` 的 `Site Crawler` 段。

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `DSA_SITE_CRAWLER_MAX_PAGES` | 200 | 页面上限 |
| `DSA_SITE_CRAWLER_MAX_DEPTH` | 4 | 深度上限 |
| `DSA_SITE_CRAWLER_REQUEST_INTERVAL` | 1.0 | 同 host 基础间隔 |
| `DSA_SITE_CRAWLER_REQUEST_JITTER` | 0.3 | 间隔抖动 |
| `DSA_SITE_CRAWLER_TIMEOUT` | 20.0 | 请求超时 |
| `DSA_SITE_CRAWLER_MAX_RETRIES` | 3 | 重试次数 |
| `DSA_SITE_CRAWLER_RETRY_BACKOFF` | 0.8 | 指数退避基数（秒） |
| `DSA_SITE_CRAWLER_RESPECT_ROBOTS` | true | 是否遵守 robots.txt |
| `DSA_SITE_CRAWLER_FOLLOW_SITEMAPS` | true | 是否读取 sitemap |
| `DSA_SITE_CRAWLER_SAME_SITE_ONLY` | true | 仅抓同站 |
| `DSA_SITE_CRAWLER_ALLOW_SUBDOMAINS` | true | 同站包含子域名 |
| `DSA_SITE_CRAWLER_NAVIGATION_MODE` | http | `http` / `browser` |
| `DSA_SITE_CRAWLER_BROWSER_SCROLL_STEPS` | 3 | 浏览器滚动步数 |
| `DSA_SITE_CRAWLER_BROWSER_MAX_CLICKS` | 5 | 最多点击加载更多次数 |
| `DSA_SITE_CRAWLER_MAX_PAGINATION_PAGES` | 20 | 分页序列页数上限 |
| `DSA_SITE_CRAWLER_INCLUDE_PATTERNS` | 空 | 逗号分隔 URL 正则白名单 |
| `DSA_SITE_CRAWLER_EXCLUDE_PATTERNS` | 空 | 逗号分隔 URL 正则黑名单 |
| `DSA_SITE_CRAWLER_USER_AGENT` | 内置 UA | 自定义 User-Agent |
| `DSA_SITE_CRAWLER_LLM_MODE` | auto | `off` / `auto` / `full` |
| `DSA_SITE_CRAWLER_LLM_MAX_PAGES` | 30 | LLM 处理页数上限 |
| `DSA_SITE_CRAWLER_LLM_MODEL` | 空 | 留空取 `LITELLM_MODEL` |
| `DSA_SITE_CRAWLER_LLM_TIMEOUT` | 60.0 | LLM 调用超时 |
| `DSA_SITE_CRAWLER_INLINE_HTML` | true | 是否内联原始 HTML |
| `DSA_SITE_CRAWLER_MAX_HTML_BYTES` | 5000000 | 单页响应截断上限 |
| `DSA_SITE_CRAWLER_OUTPUT_DIR` | `data/crawler_runs` | 输出根目录 |

CLI 显式参数优先于环境变量，环境变量优先于代码默认值。

## 抓取流程

1. 校验并规范化起始 URL，按需读取 `robots.txt`（含 `crawl-delay`，若大于基础间隔则作为实际间隔）。
2. 种子页入队，随后发现 sitemap（`sitemap.xml` / `sitemap_index.xml` / robots 中声明），
   sitemap 页面按深度 1 入队，与 BFS 共用页数与深度上限。
3. BFS 逐页处理：抓取 → HTML 判定 → 解析 → LLM 处理 → 规则抽取 → 增量落盘 → 链接扩展。
4. 链接扩展按类型处理：
   - `internal`：深度 +1 入队；
   - `pagination`：同深度入队，按「分页组」计数，受 `max_pagination_pages` 限制；
   - `click` / `dynamic`：`data-url` 等点击目标与脚本中的异步接口提示入队；
   - `external`：仅在关闭同站限制时入队；
   - `asset`：不入队。
5. 页面没有可点击「下一页」但 URL 带分页参数时，按 `?page=N` 推导下一页作为兜底。
6. 队列清空、达到页数上限或反爬建议 `stop` 时结束，写入 `manifest.json`。

`stopReason` 取值：`done`（自然结束）、`max-pages`、`anti-crawl: <原因>`、`exception`。

## LLM 增强

- 复用项目现有 `LITELLM_MODEL`、API Key 与 `extra_litellm_params` 配置，无需为新模块单独配置密钥。
- 每页可返回：页面类型、内容优先级、主内容选择器、CSS 抽取规则、结构化内容（摘要 / 要点 / 分节 / 实体 / 关键词）、
  分页与动态加载判断、反爬风险与建议。
- 抽取规则受白名单约束（只允许 `text` / `html` / `attr` / `list` / `href` / `src` 与合法的 name+selector），
  由 `apply_rules` 在原始 HTML 上执行，结果写入 `structured.fields`。
- 反爬建议只接受 `slow_down` / `rotate_user_agent` / `use_browser` / `stop` / `continue`；
  `slow_down` 会放大限速并追加延时，`rotate_user_agent` 轮换 UA，`use_browser` 切换为浏览器模式。
- 以下情况自动退回确定性规则，不中断任务：未配置模型、调用异常、返回非 JSON、超过 `llm_max_pages`。
  降级来源在每页 `llm.source` 中标记为 `disabled` / `unavailable` / `limit` / `llm-error`。

## 浏览器模式

`--navigation browser` 使用 Playwright + 本地 Chromium（复用 `src/services/crawler/renderer.py`
的浏览器定位逻辑），支持滚动页面、点击「加载更多 / 查看更多 / load more」等按钮、收集 XHR 请求 URL。
Windows 下渲染器只扫描 Linux 风格的 Playwright 缓存路径，需用 `DSA_CRAWLER_CHROME_PATH`
显式指向本机 `chrome.exe`（本机已在 `.env` 中配置）。
未安装 Playwright 或 Chromium 时 CLI 会告警并自动退回 HTTP；单次渲染失败同样回退 HTTP
（`engine` 记为 `http-fallback`）。由于同一时间只允许一个浏览器实例，浏览器模式适合中小规模站点。

## 输出产物

每次运行创建 `data/crawler_runs/<site>_<YYYYMMDD-HHMMSS>/`：

| 文件 | 内容 |
| --- | --- |
| `pages.jsonl` | 每行一页：原始 HTML（可选）、完整解析结果、LLM 结果、结构化字段 |
| `structured.jsonl` | 每行一页的标题 / meta / 标题层级 / 页面类型 / 优先级 / 结构化数据 |
| `pages.csv` | 页面级扁平表：URL、深度、状态码、引擎、标题、页面类型、优先级、字数、链接数、LLM 来源、摘要 |
| `links.csv` | 链接表：`fromUrl`、`toUrl`、锚文本、类型、深度、来源 |
| `manifest.json` | 运行配置、统计、失败列表、robots / sitemap / 分页组 / 反爬事件、`stopReason`、产物路径 |

`pages.jsonl` 每行的主要字段：

```json
{
  "schemaVersion": 1,
  "url": "https://example.com/a",
  "finalUrl": "https://example.com/a",
  "depth": 1,
  "taskKind": "link",
  "referrer": "https://example.com/",
  "statusCode": 200,
  "contentType": "text/html; charset=utf-8",
  "engine": "http",
  "fetchedAt": "2026-10-31T12:00:00+08:00",
  "elapsedMs": 120,
  "retries": 0,
  "ok": true,
  "error": null,
  "html": "<html>...</html>",
  "extracted": {"title": "...", "main_text": "...", "links": [], "dynamic_hints": {}},
  "llm": {"source": "llm", "pageType": "detail", "priority": "high", "extractionRules": {}},
  "structured": {"summary": "...", "keyPoints": [], "sections": [], "entities": [], "keywords": [], "fields": {}}
}
```

`structured.jsonl` 每行主要字段：

```json
{
  "schemaVersion": 1,
  "url": "https://example.com/a",
  "finalUrl": "https://example.com/a",
  "depth": 1,
  "title": "...",
  "meta": {"description": "...", "canonical": "..."},
  "headings": [{"level": 1, "text": "..."}],
  "pageType": "detail",
  "priority": "high",
  "structured": {"summary": "...", "keyPoints": [], "sections": [], "entities": [], "keywords": [], "fields": {}},
  "llm": {"source": "llm"}
}
```

`extracted.dynamic_hints` 记录动态加载信号：`loadMoreButtons`、`clickTargets`、`dataUrls`、
`asyncEndpointHints`、`hasInfiniteScroll`。

结果逐页写入：任务中断或被 Ctrl+C 停止时，已完成页面仍在输出目录中，`manifest.json` 会在
`finally` 阶段生成（中断场景的统计可能不包含最后一次写入）。

## 合规与稳定性

- 默认遵守 robots.txt 与 sitemap；robots 禁止的 URL 计入 `stats.robots_blocked` 并跳过。
- 默认仅抓同站（含子域名），跨站链接只记录不跟进。
- 同 host 串行限速，429 / 403 / 验证码页会被识别为 `blocked`，按 LLM 或确定性建议加重延时、轮换 UA 或停止。
- 5xx / 429 / 超时按指数退避重试，并遵守 `Retry-After`（上限 30 秒）。
- 单页异常只计入 `failures`，不中断整站任务。
- 请只抓取你有权访问的站点，遵守目标站点服务条款与当地法律；不要在未获授权时绕过登录、
  付费墙或访问控制。

## 测试

```bash
python -m pytest tests/test_site_crawler_unit.py tests/test_site_crawler_integration.py -q
```

单元测试覆盖 URL 规范化、同站判定、分页推导、页面抽取、CSS 规则解释、LLM JSON 解析与
`off` 降级、增量导出；集成测试在本地 `ThreadingHTTPServer` 上覆盖 robots 禁止、sitemap、
深度与分页上限、跨站不抓和产物完整性，不依赖外网。
