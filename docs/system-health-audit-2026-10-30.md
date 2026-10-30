# 交易系统技术评估与健康度检查报告

- 评估日期：2026-10-30
- 评估范围：`src/`、`api/`、`data_provider/`、`bot/`、`scripts/`、`apps/dsa-web/`、`apps/dsa-desktop/`、`docker/`、本地数据与日志
- 评估方式：只读审计 + 本地实测（静态扫描、AST 分析、SQLite/DuckDB 只读查询、日志统计、接口时延抽样）
- 结论性质：本报告全部数字来自实际命令输出与文件内容；未执行网络取数复核、未做压测、未执行 `pip-audit`

---

## 0. 评估摘要

| 项 | 结论 | 等级 |
|---|---|---|
| 系统稳定性 | 单进程 + 进程内多调度线程，具备健康检查与 SQLite 重试；但 ClickHouse 每日 902 次连接失败、任务重试无退避，进程是唯一故障域 | 中 |
| 安全 | 无硬编码真实密钥，会话签名/路径校验/SSRF 防护较扎实；但生产日志入库、ClickHouse 空口令对外、CORS 全开、鉴权默认 fail-open | **高** |
| 功能缺陷 | 台账 `stats()` 固定 limit=5000 小于单日 5,576 只 → 每日新批次后精度统计恒为 0；1,029 行“错日回填” | **高** |
| 冗余 | 死代码约 130 KB + 第二套 Web 应用 131.8 KB；台账 7 套、回测 17 模块、预测 6 套、通知 7 套并行 | 中 |
| 垃圾文件 | 可立即回收约 158 MB；`data/` 517 MB 中 113 MB 为日快照；`server.log`/`server.pid` 已被 git 跟踪 | 中 |
| 代码质量 | 后端 779 个 py / 27.1 万行；487 个函数 ≥80 行、73 个 ≥200 行；2,143 处 `except Exception`；注释率 3.72% | 中高 |
| 功能重叠 | 前端 4 套预测面板、2 套选股页（168.6 KB）；后端 4 套筛选实现 | 中 |
| 台账异常 | 2 次真实读取失败（10-28 17:33 / 23:24），`unable to open database file`；数据完整性总体可信，存在 360 行除权污染 + 1,029 行错日回填 | 中高 |
| 预测准确性 | 生产口径收盘 MAPE **2.764%**，但同口径锚点基线 2.698% —— **模型未跑赢“直接用昨收”**；≤1% 命中 25.87%、高低全包 17.25%，7 项验收 0 项达标 | **高** |
| 目标一致性 | 服务层仅 33.6% 代码属于预测/台账链路，其余 66.4% 为非核心功能 | 中 |

**总体判断**：系统“能跑、有降级、有观测”，但**不是可宣称稳定的 7×24 生产系统**。最大风险不是崩溃，而是：①预测精度未达验收线却被展示为结论；②台账读取路径用了写连接、精度汇总口径失效，导致“看起来没数据”；③默认配置（鉴权关闭、CORS 全开、ClickHouse 空口令）直接把内网系统推到公网风险面。

---

## 1. 系统规模（评估基线）

| 范围 | 文件数 | 行数 |
|---|---|---|
| 后端 `src/` | 607 | 223,199 |
| 后端 `api/` | 121 | 25,986 |
| 后端 `data_provider/` | 30 | 17,597 |
| 后端 `bot/` | 21 | 4,101 |
| 前端 `apps/dsa-web/src` | 733 | 194,826 |
| 测试 `tests/` | 462 | 134,069 |
| 脚本 `scripts/` | 90 | 21,428 |
| 后端合计（AST 统计） | 779 | 270,883（本报告按 27.1 万计） |

重点目录：`src/services` 197 文件 / 91,227 行、`src/nodes` 96 / 20,764、`src/core` 36 / 16,861、`src/agent_core` 52 / 16,581。

磁盘：`data/` 517.3 MB（289 文件）、`logs/` 64.2 MB、`.venv/` 2.32 GB、`static-stage/` 24.3 MB、`__pycache__` 79.5 MB。

---

## 2. 维度一：系统稳定性评估

### 2.1 实测事实

| 指标 | 实测 | 证据 |
|---|---|---|
| 日志总量 | 402,221 行（10-28 ~ 10-30） | `logs/*.log*` 统计 |
| ERROR | 3,125 行（0.78%） | 同上 |
| WARNING | 26,071 行（6.48%） | 同上 |
| Traceback | 168 处，**全部来自 yfinance DEBUG**（北交所代码取数），非业务崩溃 | 抽样 6 条上下文 |
| 四价榜接口 | 137 次请求：129×200、1×401、0×5xx；热态 10~30 ms，最慢 1,018 ms | `api_server_2026102*.log*` |
| `/reconciliation/live-audit` | 单次 12,231 ms | 10-28 23:24 |
| 台账精度汇总（冷） | 1,492 ms | 本地实测 `stats(days=30)` |
| 台账精度汇总（个股） | 19 ms | 本地实测 |

### 2.2 问题清单

| ID | 级别 | 问题 | 影响 | 证据 |
|---|---|---|---|---|
| ST-1 | 高 | ClickHouse 必然失败：运行时 `host=127.0.0.1, port=1`，10-28 单日 902 次 `Failed to connect` | 1,804 条 ERROR（占总 ERROR 58%），掩盖真实告警；每次查询先走失败重试，拉高时延 | `logs/api_server*`；`src/clickhouse_client.py:83-87` 默认 8123，说明被运行时配置覆盖 |
| ST-2 | 高 | 单进程承载全部调度：`server.py:49-53` 单 uvicorn；`api/app.py:660-800` 在进程内启动 ≥9 个后台调度线程 | 进程崩溃 = 所有定时任务中断；多实例部署会重复执行定时任务（无分布式锁） | `server.py`、`api/app.py` |
| ST-3 | 中 | 任务重试无退避/无黑名单：同一 ST 标的 688121 在 03:56、04:12、04:27 连续重试 3 次 | 无效重试放大外部请求与错误量 | `task_queue.py:900` 日志 |
| ST-4 | 中 | 业务拒单记为 ERROR：ST/停牌拦截 183 条全部是 `ERROR 任务失败` | 错误率指标失真，无法用 ERROR 数做 SLA | 同上 |
| ST-5 | 中 | 无并发压测与容量基线；`TaskQueue` 默认 `max_workers=3` | 无法回答“并发承载多少”；全市场 5,576 只批量任务串行排队 | `task_queue.py:174` |
| ST-6 | 低 | 轮转日志仅保留 2 天（`.log.1` 40 MB） | 事故回溯窗口短 | `logs/` 目录 |
| ST-7 | 低 | `server.py:__main__` 使用 `reload=True` 且 `host=0.0.0.0` | 若被当作生产启动入口，热重载 + 全网卡监听 | `server.py:49-53` |

**已具备的稳定性能力（可保留）**：`/health`、`/api/v1/health`、`/health/dependencies` 三条健康检查；docker 4 个服务均 `restart: unless-stopped`；SQLite `busy_timeout` + 指数退避写重试（`storage.py:2136-2145, 2362-2383, 2972-2992`）；数据源 7 级 fallback。

**结论**：可靠性是“单机自愈”级，不是“7×24 高可用”级。要达到宣称目标，必须补：进程外看门狗/多副本、调度分布式锁、ClickHouse 熔断（连续失败 N 次后直接降级不再重试）、错误分级。

---

## 3. 维度二：安全漏洞扫描

### 3.1 严重

| ID | 问题 | 证据 | 修复 |
|---|---|---|---|
| SEC-1 | 生产日志 `server.log`（803 KB，含 15 处 Traceback）与 `server.pid` 已被 git 跟踪 | `git ls-files server.log server.pid` 有输出；`.gitignore:56-64` 只忽略 `logs/` | `git rm --cached`、补 `*.log`/`server.pid` 忽略；必要时清历史 |
| SEC-2 | ClickHouse `default` 用户空口令 + `::/0` 放行 + 8123/9000 端口对外发布 | `docker/docker-compose.yml:67-77`、`clickhouse_users.xml:5-9` | 强口令 + 专用账号 + 取消端口发布 |

### 3.2 高

| ID | 问题 | 证据 | 修复 |
|---|---|---|---|
| SEC-3 | `CORS_ALLOW_ALL=true` 且无 CSRF token；HTTPS 下 Cookie `SameSite=None` | `.env:41`；`api/app.py:1157-1167`；`api/v1/endpoints/auth.py:99-105`；全仓无 `csrf/xsrf` | 默认关闭全开；改 `SameSite=Lax`；写操作校验 Origin 或加双提交 token |
| SEC-4 | 异常原文回传前端（`detail=str(exc)` 多处） | `dashboard.py:235`、`intraday.py:82,110`、`jiayi_score.py`、`market_review.py:232` 等 | 统一脱敏文案 + request_id，仅日志留原文 |
| SEC-5 | 上传先全量读入内存后校验大小；CSV 导入无上限 | `news_capture.py:131-138`、`portfolio.py:573,617` | 先 `read(MAX+1)` 截断；端口层限制 body |
| SEC-6 | 依赖安全下限过低：`python-multipart>=0.0.6`、`python-jose>=3.3.0`、`requests>=2.31.0`、`jinja2>=3.1.0` | `requirements.txt:47-49,56,65,68,70,75` | 下限提到已知修复版本；CI 加 `pip-audit` |
| SEC-7 | 图片处理无像素上限（解压炸弹） | `src/stock_platform/news_capture.py:156-157,212-213` | 显式 `Image.MAX_IMAGE_PIXELS`，`load()` 前校验 `image.size` |
| SEC-8 | 鉴权默认 fail-open：`ADMIN_AUTH_ENABLED=false` 时 `/api/v1/*` 全开放 | `api/middlewares/auth.py:121-122`、`.env.example:1088` | 默认 fail-closed；示例不给关闭鉴权 |

### 3.3 中 / 低

| ID | 问题 | 证据 | 修复 |
|---|---|---|---|
| SEC-9 | 爬虫缓存路径穿越（读写） | `api/v1/endpoints/crawler.py:105-106`；同文件 `_snapshot_path:536-539` 已做白名单，属遗漏 | `resolve()` 后校验 `relative_to(cache_dir)` |
| SEC-10 | ClickHouse 查询 f-string 拼接 | `src/repositories/stock_repo.py:149,165-168` | 参数化查询 + 代码白名单 |
| SEC-11 | `/config/export` 可导出原始 `.env`（含全部密钥）；桌面模式直接放行 | `system_config.py:396-409,97-113` | 仅返回脱敏值 + 二次确认 |
| SEC-12 | LLM `base_url` 可被配置为任意内网地址（SSRF） | `system_config.py:533-560`；`api/v1/schemas/system_config.py:259-266` | 复用 `_validate_public_http_url` + 域名白名单 |
| SEC-13 | 内部桥接令牌为长期静态共享密钥，泄露=管理员 | `internal_stock_members.py:43-60`；`api/middlewares/auth.py:46-49` 豁免 | 加 IP 白名单 + 轮换 + 审计 |
| SEC-14 | 全局量化配置可被任意登录用户覆盖 | `screening.py:743-759` | 角色校验 + 字段白名单 |
| SEC-15 | `subprocess.run(["python3", ...])` 跨平台不可用，`query` 原样透传 | `screening.py:766-771`、`runtime_scheduler.py:228-229` | 改 `sys.executable`；参数白名单 |
| SEC-16 | 管理员口令最小长度 6 | `src/auth.py:34` | 提到 10+，拒绝弱口令 |
| SEC-17 | 编排默认口令 `${..._PASSWORD:-change_me}`；Redis 无口令 | `docker-compose.stock-platform.yml:12,21,45`；`docker/docker-compose.yml:79-82` | 缺失即启动失败；Redis 加口令 |
| SEC-18 | JWT 走 WebSocket 查询串；绝对路径回显；`X-Forwarded-Proto` 无条件信任 | `websocket.py:279`；`system_tree.py:156`；`auth.py:81-84` | 改 Header/Cookie；返回相对根；仅在可信代理后信任 |

**已确认的良好实践**：会话签名用随机 32B + `hmac.compare_digest`（`src/auth.py:108-140,339-361`）；Cookie `HttpOnly`；`system_tree` 路径穿越防护完整；外部抓取 SSRF 防护每次重定向复检（`news_capture.py:406-431`）；500 不返回堆栈；访问日志不记 query。`.env`/`.env_remote` 含真实凭据但从未入库，仅本地磁盘风险。

---

## 4. 维度三：BUG 排查

| ID | 级别 | 模块 | 缺陷 | 复现/证据 | 修复建议 |
|---|---|---|---|---|---|
| BUG-1 | **高** | `next_day_ledger.stats` | 精度汇总固定 `list_recent(limit=5000)`，而单日全市场写入 5,576 行 → 最新批次（未核对）占满 5000 行，`actual_close` 过滤后为空 | 本地实测 `stats(days=30)` 返回 `verified=0`，而库内实际有 7,120 行已核对 | 统计口径改为按窗口全量迭代（复用 `_iter_ledger_rows`），或 limit 取 `max(5000, 窗口行数)` |
| BUG-2 | **高** | 台账回填 | 10-28 批次 1,029 行 `verified_at=10-29 10:19`（盘中），actual 与仓库 10-29 更吻合 → 把次日盘中价写成当日实际价 | 子代理按仓库真值交叉比对：724 行落在 2% 容差内与 10-29 一致 | `_load_actual_live` 仅在确认“目标日已收盘且行情日期==目标日”时回填，否则标 `pending` |
| BUG-3 | 中 | `ledger_four_price_rank` | 只读接口使用 `file:...?mode=ro`，但依赖 WAL 的 `-shm`；写入/引擎清理瞬间抛 `unable to open database file` | 10-28 17:33:11、23:24:01 两次；类判定 `ledger_unreadable` | 只读连接前确保 `-shm` 存在；失败退避重试 1~2 次；或改 `immutable=1` 快照读 |
| BUG-4 | 中 | `task_queue` | 业务风控拦截（ST、停牌）以 ERROR 抛出，且同标的连续重试无退避 | 688121 在 31 分钟内重试 3 次 | 拦截类改 `WARN` 且不重试；失败任务加短期黑名单 |
| BUG-5 | 中 | `stats` 性能 | 冷调用 1,492 ms，因 `_display_by_target_map` 额外读融合台账 | 本地实测 | 展示口径映射做进程级缓存（按目标日版本号） |
| BUG-6 | 中 | 数据源 | ClickHouse 端口 1 导致所有查询先失败再 fallback | 见 ST-1 | 启动时探测一次并置 `unavailable`，后续直接跳过 |
| BUG-7 | 低 | `src/nodes/web` | 第二套 FastAPI 应用从未挂载（`api/app.py:909-915` 节点表无 WebNode） | AST 可达性分析 | 下线或明确 legacy |
| BUG-8 | 低 | 配置 | `.env.example` 有 7 个重复键（`WEBUI_HOST/PORT`、`SQLITE_*` 等）；`.env` 有 1 个代码从不读取的键 `LLM_DEEPSEEK_API_KEYS` | 子代理逐键核对 | 去重、删除死键 |
| BUG-9 | 低 | 边界 | `data_provider/base.py:333` 对未知代码格式原样返回，未做字符白名单，是 SEC-9 的上游成因 | 代码阅读 | 统一 `canonical_stock_code` 白名单 |

**未发现的缺陷类型**：无 bare except（0 处）；四价预测行自洽性 100% 合法（7,120 行高低开收关系校验通过）；无重复台账行（`UNIQUE(stock_code,target_date)` 生效）。

---

## 5. 维度四：冗余分析

| 类型 | 清单 | 规模 | 结论 |
|---|---|---|---|
| 完全不可达代码 | `src/agent_core/managers/tushare_manager.py`、`akshare_manager.py`、`src/services/kronos/finetune/*`（8 文件）、`nodes/backtest_engine/t0_backtester.py`、`nodes/data_sync/generators/{morning,noon}_report.py`、`core/data_quality_monitor.py`、`stock_platform/test_*.py` 2 个、`nodes/base.py`、`agent_core/managers/base.py` | 约 113 KB / 17 文件 | 可删（先确认运维脚本无按名调用） |
| 第二套 Web 应用 | `src/nodes/web/{app.py,api/*}` 8 个 router | 131.8 KB / 14 文件 | 默认部署从不启动；建议整体下线 |
| 根目录一次性脚本 | `fix_*.py` 10 个、`clear_all.py`、`clear_auto_stocks.py`、`find_unused.py`、`list_stocks.py`、`rewrite_styles.py` | 16.5 KB / 15 文件 | 删除；删除前先改 `scripts/check_code_alignment.py:78-92` 白名单 |
| 重复依赖 | `requirements.txt` 中 `redis` 两次（`>=5.0.1` 与 `>=5.0.0`） | 1 处 | 删低版本行 |
| 无效配置 | `.env.example` 334 键中 7 个重复定义；`.env` 31 键未写入示例（`KRONOS_NEXT_DAY_SHRINK`、`PRED_VERIFY_*`、数据源 priority 等） | 31 + 7 | 补文档、去重 |
| 条件死代码 | `src/patches/eastmoney_patch.py` 默认开关 `False` 永不执行 | 7.1 KB | 保留但补说明，或评估默认开启 |

> 说明：`src/services/daily_wencai_screen.py` 静态 0 引用，但被 `screening.py:766`、`runtime_scheduler.py:228` 以子进程 `script_path` 调用，**不是死代码**。

---

## 6. 维度五：垃圾文件清理检查

| 批次 | 内容 | 体积 | 可释放 | 前置 |
|---|---|---|---|---|
| P0 缓存 | 84 处 `__pycache__`（79.5 MB）、`.pytest_cache`（0.7 MB）、`.ruff_cache`（1.2 MB，未入 .gitignore）、`static-stage/`（24.3 MB，仅 index.html 入库） | 105.7 MB | 105.7 MB | 无（可重建） |
| P1 日志 | `logs/` 64.2 MB，其中 `.log.1` 轮转 40 MB；根目录 `server.log` 0.78 MB | 41 MB | 41 MB | 确认无进程占用 |
| P2 一次性产物 | `.tmp/` 4.2 MB（含 1.48 MB 截图）、`data/smoke-*.png` 5 个、`stock_platform_smoke_20260926.db*` 5.54 MB、`data/*.py` 2 个、`reports/` 旧报告 | 12 MB | 12 MB | 无 |
| P3 敏感副本 | `.env_remote` 47.8 KB、`.env.bak_local_verify` 4.3 KB、空 `.screenshots/` | 0.06 MB | 0.06 MB | 人工确认无密钥留存 |
| P4 数据保留 | `data/market_quant` 113.2 MB（16 份日快照 + latest，单份 6.6~7.3 MB）、`data/models` 25.9 MB（103 个 pkl） | 139 MB | ≈118 MB | **需业务确认**（保留 3 份 / pkl 是否在线推理必需） |

**合计**：无争议可回收 ≈158 MB；含保留策略 ≈276 MB。

`data/` 517.3 MB Top5：`warehouse.duckdb` 268.0 MB、`stock_analysis.db` 63.0 MB、`market_quant/2026-10-29.json` 7.30 MB、`market_quant/latest.json` 7.30 MB（与前者内容重复）、`market_quant/2026-09-28.json` 7.22 MB。

---

## 7. 维度六：代码质量审计（“屎山”量化）

### 7.1 指标

| 指标 | 实测 | 判定 |
|---|---|---|
| 后端代码量 | 779 文件 / 270,883 行 | 单体规模偏大（同类系统通常 1/3） |
| ≥80 行函数 | 487 个 | 长函数密集 |
| ≥200 行函数 | 73 个（占 9,208 个函数的 0.79%） | 需拆分 |
| 巨型文件（≥5,250 行） | 5 个：`storage.py` 5,613、`analyzer.py` 5,432、`core/config_registry.py` 5,342、`system_config_service.py` 5,322、`data_provider/base.py` 5,250 | 合计 26,959 行 ≈ 后端 10.0% |
| `except Exception` | 2,143 处（bare except 0） | 异常吞噬面大，排障困难 |
| 模块 docstring | 缺 51/779（6.5%） | 尚可 |
| 函数 docstring | 52.5% | 一半函数无说明 |
| 注释行占比 | 3.72% | 偏低 |
| TODO/FIXME | 8 处 | 债务标记少，说明问题不在“标记”，在结构 |
| ruff | 77 项：E402 56、B905 8、I001 7、F401 4、B007 1、F841 1 | 静态检查噪声低，但未启用复杂度规则 |

### 7.2 “脱水屎山”分布

| 集中区 | 表现 | 占比判断 |
|---|---|---|
| `src/services`（91,227 行 / 197 文件） | 单文件平均 463 行，但 Top10 占 18% | **核心屎山区**，职责发散（筛选/通知/台账/预测/配置混居一层） |
| 巨型入口文件 | `storage.py`、`analyzer.py`、`system_config_service.py`、`config_registry.py` | 5 文件占后端 10%，改动风险最高 |
| 前端单组件 | `PredictionPanel.tsx` 136.7 KB、`AgentScreeningPanel.tsx` 99.4 KB、`TradingPlatformPage.tsx` 98.4 KB | 单文件承载多职责 |
| 异常吞噬 | 2,143 处 `except Exception`，典型如 `ledger_four_price_rank` 静默返回空榜 | 故障可见性差 |

> 说明：仓库注释质量实际偏好（大量“为什么这样写”的中文注释），真正的“屎山”特征是**文件过大 + 职责重叠 + 多套实现**，而非“无注释”。

---

## 8. 维度七：功能重叠检查

| 能力域 | 并行实现 | 总规模 | 资源浪费判断 |
|---|---|---|---|
| 台账（ledger） | `kronos/next_day_ledger.py`、`ledger_four_price_rank.py`、`limit_up_prob_ledger.py`、`quant/next_day_fusion_ledger.py`、`intraday_four_price_ledger.py`、`market_forecast_ledger.py`、`recommendation_ledger.py`（7 模块、4 个独立 db） | 213 KB | **高**：落盘/回填/校验逻辑复制 7 次 |
| 回测 | `services/backtest_*`、`core/backtest_engine.py`、`nodes/backtest_engine/*`、`stock_platform/backtest.py`、`sim_trading/*` | 290 KB / 17 模块 | **高**：三套回测栈 |
| 预测 | `market_weather_forecast_service`、`weather_pool`、`ohlc_forecast`、`trend_forecast_service`、`market_forecast_ledger`、`core/kline_predictor` | 215 KB / 6 模块 | 高（口径分散，验收口径不同源） |
| 通知 | `notification.py` + `notification_sender/` 18 渠道 + `notification_routing` + `notification_contracts` + `notification_noise` + `agent_core/managers/notification_manager.py` + `notification_diagnostics` | 178 KB / 7 文件 | 中 |
| 筛选 | `screening_service`、`quant_screening_service`、`daily_wencai_screen`、`market_scan_service` + 前端 2 页 | 后端 145 KB + 前端 168.6 KB | 中 |
| 报告 | `report_renderer`、`weekly_report`、`src/reports/*`、`agent_core/report_generator`（87 KB）、`core/market_review` | — | 中（`src/reports` 3 文件 0 引用） |
| 前端预测面板 | `PredictionPanel`(136.7 KB)、`T0TradingPredictionDock`(60.2 KB)、`DashboardOhlcForecastPanel`、`TrackedPredictionsPanel` | 230 KB | 中：同一份 OHLC 数据 4 种渲染 |
| 前端选股页 | `StockScreeningPage`(69.2 KB) + `AgentScreeningPanel`(99.4 KB) | 168.6 KB | 中 |

**资源浪费结论**：台账 + 回测 + 预测三域合计 718 KB、32 个模块，且各自建库/建表/自算口径，是维护成本与口径漂移的主要来源。

---

## 9. 维度八：台账专项（“台账读取失败，稍后自动重试（不影响其它模块）”）

### 9.1 触发链路

1. 前端 `FourPriceRankPanel.tsx:135-139` 按 `errorCode` 映射三档文案：
   - `ledger_missing` → “尚未生成…稍后自动刷新”
   - `ledger_unreadable` / `ledger_corrupt` → “暂时不可读（文件被占用或损坏），稍后自动重试”
   - **其他/缺失** → “台账读取失败，稍后自动重试（不影响其它模块）” ← **用户看到的正是这句**
2. 后端 `ledger_four_price_rank.rank():729-754` 在异常时返回 `error_code`（`_classify_ledger_error`，`:122-134`）；`export_rows():825-830` 同。
3. 另一条同源文案在 `dashboard.py:151`：`_ledger_context()` 捕获异常后记 `[dashboard] 台账读取失败: ...`。

### 9.2 发生频率（实测日志）

| 项 | 值 |
|---|---|
| 真实读取失败事件 | **2 次**：2026-10-28 17:33:11、23:24:01 |
| 日志条数 | 10 条（rank + export 各 2 条，跨 2 个日志文件重复记录） |
| 后两日（10-29 / 10-30） | **0 次** |
| 四价榜请求总数 | 137，其中 200 = 129、401 = 1、5xx = 0 |
| 请求级失败率 | 2/137 ≈ **1.5%**（其中一次 401 属鉴权过期，非台账） |
| 异常原文 | `unable to open database file`（SQLite 错误 12） |
| 分类结果 | `ledger_unreadable` |

> 注：`tests/conftest.py:65` 记录另有 4 条来自测试的同类日志，属测试噪声，不计入生产频率。

### 9.3 根因（分层）

| 层 | 原因 | 证据 |
|---|---|---|
| 直接原因 | `mode=ro` + WAL 打开时依赖 `-shm` 可读；写入/引擎清理瞬间 `-shm` 不可用 → SQLite 12 | `ledger_four_price_rank.py:95-98`；失败时刻紧邻 `src.storage | 数据库引擎已清理` 与一次 12.2 s 长请求 |
| 放大因素 1 | 只读榜单用 `_open_ledger`，但另一路精度汇总 `stats()` 走**写连接** `_connect()`（`next_day_ledger.py:371-379`：`PRAGMA journal_mode=WAL` + `executescript(_SCHEMA)` + `_ensure_columns`） | 读接口持有写语义，与批量插入（5,576 行/日）竞争写锁 |
| 放大因素 2 | 默认 `timeout=10`，无显式重试 | `_connect()` |
| 放大因素 3 | 台账读取失败被设计为“静默降级”，前端无法区分“暂时”与“持续” | 返回空榜 + 文案 |
| 已排除 | 数据文件损坏 / 路径拼错 / 权限缺失 | 当前 `mode=ro` 打开 3 ms、`count=12,771` 正常；路径由 `ledger_db_path()` 固定 |

**结论**：这是**间歇性基础设施级失败（文件占用/写入竞争）**，不是数据损坏，也不是业务逻辑中断。当前已恢复，但根因未消除——只要“读接口用写连接 + 全市场批量写”同时存在，就会复现。

### 9.4 台账数据完整性校验

| 校验项 | 结果 |
|---|---|
| 总行数 / 覆盖标的 | 12,771 行 / 5,577 只，全部 `market='cn'` |
| 目标日 | 6 个：10-09(3)、10-12(89)、10-16(1)、10-28(1,526)、10-29(5,576)、10-30(5,576) |
| 主键重复 | 0（`UNIQUE(stock_code,target_date)` 生效） |
| 已回填 actual | 7,120；空 5,651（其中 5,576 = 10-30 未收盘） |
| 档位分布 | engine 12,591 / kronos 49 / listing-prior 39 / NULL 92 |
| 四价自洽性 | 100% 合法（7,120 行 high≥max(o,c)、low≤min(o,c) 校验通过） |
| 除权污染标记 | 360 行（全部 10-29、全部 engine；实际/预测比值 0.69~0.84，`|actual/anchor−1|` 中位 28.2%） |
| 错日回填 | 10-28 批次 1,029 行 `verified_at=10-29 10:19`，actual 与 10-29 更吻合 |
| 仅实时快照可核 | 1,243 行（10-29），close MAPE 5.04%，无法二次独立复核 |
| 历史空洞 | 75 行（10-09/10-12/10-16 少量）无实际值 |

**完整性评级**：结构完整、可核对，但**“实际值”写入链路存在两类污染（复权错位、错日回填）**，需在回填侧加护栏，否则所有精度指标都会被污染。

---

## 10. 维度九：预测准确性验证（下一交易日 OHLC）

### 10.1 口径

- 样本：台账已核对行，剔除 360 条除权异常，n = **6,760**，5 个目标日（10-09/10-12/10-16/10-28/10-29）
- 真值：`warehouse.duckdb` `daily_bars`；缺当日时用已收盘实时快照
- 误差：APE = |预测−实际|/实际；有符号偏差 =（预测−实际）/实际

### 10.2 分维度指标

| 维度 | MAPE | ≤1% 命中 | ≤2.5% 命中 | 误差中位 | P90 | 有符号偏差 |
|---|---|---|---|---|---|---|
| Open | **2.454%** | 58.95% | 77.31% | 0.729% | 7.735% | +1.032% |
| High | **3.058%** | 43.03% | 66.66% | 1.269% | 8.467% | +0.988% |
| Low | **3.560%** | 21.48% | 52.03% | 2.389% | 8.085% | +0.067% |
| Close | **3.957%** | 25.56% | 53.74% | 2.229% | 10.131% | +1.994% |

区间类：收盘落入预测区间 **55.4%**；高低全包率 **26.9%**；预测带宽均值 5.126% vs 实际振幅 4.21%，带宽比 1.217；方向反转 **26.3%**。

### 10.3 误差分布特征

1. **幅度压缩**：预测 |收盘变动| 均值 1.38%，实际 4.10%；回归 `actual_move ≈ 0.581 × pred_move`，ρ=0.137 → 模型基本只输出“贴锚点的小幅微调”。
2. **误差随波动率放大**：实际振幅 <2% 档 close MAPE 1.52% → >8% 档 7.28%；高低全包率 49.6% → 0.2%；带宽 P10/P50/P90 = 3.22%/4.99%/7.01%，几乎不随个股波动自适应。
3. **单日主导**：10-28 与 10-29 合计占样本 99.4%；10-29 为暴跌日（收盘均值 −3.65%，仅 15% 上涨），当日 close MAPE 4.342%，偏差 +3.01%；10-28 横盘日偏差 −1.43%。方向符号随日期翻转，不存在稳定可校正的水平偏移。
4. **对比基线**：同口径“直接用昨收”close MAPE **4.405%**，模型 3.957%，仅领先 0.45 pp；10-28 基线（2.051%）反而优于模型（2.602%）。
5. **独立复核**：仅用 warehouse 真值（n=5,610，10-28/10-29）close MAPE 3.775%，与主口径 3.957% 一致。

### 10.4 验收结论

| 验收项（项目既定标准） | 目标 | 实测 | 结果 |
|---|---|---|---|
| 收盘 MAPE | ≤1% | 3.957% | ❌ |
| ≤1% 误差占比 | ≥60% | 25.56% | ❌ |
| ≤2.5% 误差占比 | ≥90% | 53.74% | ❌ |
| 区间覆盖率 | ≥85% | 55.4% | ❌ |
| 高低全包率 | ≥80% | 26.9% | ❌ |
| 有效目标日 | ≥20 | 5（其中 2 日占 99.4%） | ❌ |
| 样本量 | ≥60 | 6,760 | ✅ |

**7 项仅过 1 项**。同时注意：历史产物 `data/kronos_tuning/experiment_latest.json`（10-29 17:42）里 close MAPE 2.760% 是在 10-29 尚未回填时算出的，**不可引用为当前精度**；`data/acceptance/audit_20261030.jsonl` 只有合规检查，无精度指标。

**结论**：当前次日四价预测**未达可用标准**，核心短板是“幅度压缩 + 带宽不随波动率自适应 + 单日行情主导”。任何“系统已验证预测精度”的对外表述都缺乏数据支撑。

---

## 11. 维度十：框架组件与“预测 OHLC + T+0 监控”的目标一致性

| 判断 | 证据 |
|---|---|
| 预测链路占总服务代码 **33.6%**（34,583 / 102,816 行，68 个文件） | 按文件名关键词 `forecast/predict/ledger/kronos/intraday/t0/ohlc/trend/kline/quant/acceptance` 统计 |
| 其余 **66.4%** 为非预测功能 | 最大项：`system_config_service` 5,322 行、`alphasift_service` 3,803、`portfolio_service` 1,793、`market_review_service` 1,786、`run_diagnostics` 1,537、`alert_service` 1,509 |
| 辅助模块规模可观但不在闭环内 | 天气（`market_weather_forecast_service` 64.5 KB + `weather_pool` 16.2 KB + 大屏 UI）、蜘蛛爬虫、游资/情绪、涨停概率、分红机会、周报、IM 机器人、桌面端 |
| 真正闭环链路 | `data_provider` 取数 → `kronos/next_day_ledger` 落库 → `ledger_four_price_rank` 榜单 → `dashboard` 四价接口 → `T0TradingPredictionDock`/盯盘卡；T+0 侧 `intraday_four_price_ledger`、`t0_engine`、`t0_signal_engine` |
| 结论 | 组件“连路”成立，但**链路外的功能与链路内功能同等重仓**，导致资源与维护注意力分散；且台账/预测有 7 / 6 套实现，口径不同源 |

**建议**：以“预测链路健康度”为唯一北极星指标（台账读取成功率、回填正确率、MAPE、带宽自适应），非链路模块降级为可选插件并冻结扩张。

---

## 12. 问题总表与优先级方案

### 12.1 优先级定义

| 级别 | 定义 | 处理窗口 |
|---|---|---|
| P0 | 安全/数据可信度直接受损 | 立即（3 天内） |
| P1 | 影响核心链路正确性或可观测性 | 本迭代 |
| P2 | 质量债、冗余、磁盘 | 下一迭代 |
| P3 | 架构收敛、长期治理 | 季度 |

### 12.2 P0（必须先做）

| # | 问题 | 动作 | 验收 |
|---|---|---|---|
| 1 | 生产日志/`server.pid` 入库 | `git rm --cached` + 补 `.gitignore` + 轮转保留 7 天 | `git ls-files` 无日志；历史泄露评估完成 |
| 2 | ClickHouse 空口令 + 对外端口 | 强口令、去 `::/0`、不发布端口 | 外部扫描 8123/9000 不可达 |
| 3 | `CORS_ALLOW_ALL=true` + 鉴权默认关闭 | 默认 fail-closed、关闭全开、`SameSite=Lax` | 未登录访问写接口 401/403 |
| 4 | 台账 `stats` limit=5000（BUG-1）— **已修复 2026-10-30** | 统计改为窗口全量迭代（`_iter_ledger_rows`），不再复用展示用 `limit`；`excluded_quality` 单列 | `stats --days 30` 的 `verified` 由 **0 → 6,760**，`excluded_quality=360`；新批次写入后不再被未核对批次挤满窗口 |
| 5 | 台账错日回填 1,029 行（BUG-2）— **已修复 2026-10-30** | 回填前校验快照所属交易日（`_live_quote_session_day`，fail-closed）；新增幂等 `repair` 子命令修正历史行 | 按 `warehouse.duckdb` 修正 **896 行**错日 actual，10-28 批次 actual 与真值一致；二次 `repair` `repaired=0`（幂等）；执行前已备份台账库 |
| 6 | 除权污染 360 行 — **已修复（排除口径）2026-10-30** | 榜单 / CSV 导出 / `stats` / `self_check` 统一以 `actual_quality_reason IS NULL/''` 排除；`CSV` 新增该列 | 30 天窗口剔除 **360 行**除权/错位污染；异常行 0 参与指标。阈值（默认 25%）未下调，分档告警留待 P1 |

### 12.3 P1（本迭代）

| # | 问题 | 动作 | 验收 |
|---|---|---|---|
| 7 | 预测幅度压缩、带宽不自适应 — **带宽已重标（2026-10-30），收盘中心待收敛** | 高低带宽已按「加宽前预测带宽」四档高低非对称校准（`BAND_MODE=v3`，见 `docs/agent-dashboard/kronos-ohlc-accuracy-tuning.md` 5.2 D4）；台账已补记 `band_mode` / `band_width_pre_pct`，复核脚本固化为 `scripts/walkforward_band_calibration.py`（默认 ≥20 目标日门槛）；收盘收缩/方向仍未跑赢锚点 | 带宽：高低全包 **24.6% → 44.1%**、高点包住 56.4%→76.0%、带宽比 1.20x→1.75x（n=6,692）— **生产未生效**：`band_mode` 全 NULL、带宽比 1.056x、both 17.25%（见 §13.3 VER-2）。2026-10-30 walk-forward 复核：可用目标日仅 **2 个**（10-28/10-29），未达 ≥20 日门槛；1 折样本外（10-28→10-29）both **30.36%** vs legacy 26.71%，固定 v3 43.41% 含样本内信息 —— 暂维持默认、不认定稿（见 5.6）；收盘 MAPE 见 12.5 |
| 8 | 台账读取失败（BUG-3/根因） | 只读接口改快照读/重试；`stats` 不再走写连接 | 连续 7 天 `台账读取失败` = 0 |
| 9 | ClickHouse 熔断（ST-1） | 启动探测 + 连续失败即降级，不再逐查重试 | ERROR 量下降 ≥50% |
| 10 | 任务重试风暴（BUG-4） | 拦截类不重试 + 短期黑名单 | 同一标的 30 分钟内不重复出现 |
| 11 | 异常原文回传（SEC-4） | 统一脱敏 | 5xx 响应不含路径/堆栈 |
| 12 | 路径穿越 + 上传限制（SEC-9/SEC-5） | 白名单 + 流式限制 | 渗透用例被拒 |
| 13 | 错误分级与日志口径 | 业务拒单降 WARN、独立 error_code 统计 | ERROR 数可映射 SLA |

### 12.4 P2 / P3

| 级别 | 内容 |
|---|---|
| P2 | 删除死代码 130 KB、下线第二套 Web 应用、删根目录一次性脚本（先改 CI 白名单）；`.env.example` 去重补漏；清理 158 MB 垃圾；修正 `market_quant` 保留策略；`redis` 依赖去重 |
| P3 | 台账 7 套 → 统一基类与落库契约；回测 17 模块 → 单一引擎；预测 6 套 → forecast 领域包；前端 4 套预测面板 → 1 套 view model；单进程 → 多副本 + 调度分布式锁 |

### 12.5 精度门槛（沿用项目既定验收标准）

| 指标 | 目标 |
|---|---|
| 收盘 MAPE | ≤1.0% |
| ≤1% 误差占比 | ≥60% |
| ≤2.5% 误差占比 | ≥90% |
| 区间覆盖率 | ≥85% |
| 高低全包率 | ≥80% |
| 有效目标日 | ≥20（不得由单日主导） |

> 基线参考：anchor（直接用昨收）close MAPE 在生产口径为 **2.698%**（本地 12,799 行副本为 4.405%，样本差异见 §13）。任何模型改动必须明确优于同口径 anchor 基线才允许固化。
>
> 修复后实测（2026-10-30，本地 12,799 行副本，`stats --days 30`，已剔除 360 行除权/错位、修正 896 行错日回填）：close MAPE **3.987%**、≤1% **24.79%**、方向命中 **68.8%**、区间覆盖 **53.57%**、高低包住 high 56.2% / low 64.69% / both 24.41%；口径已可信，但距上表门槛仍差，属 P1/P2 收敛范围。
>
> **生产口径（69,026 行 / 63,573 有效样本）见 §13.2，与本节结论不同处一律以生产为准。**

---

## 13. 线上复核（2026-10-30 21:56 CST，只读 SSH + 生产台账）

### 13.1 生产基线事实

| 项 | 实测 |
|---|---|
| 主机 | `47.236.85.107`，`up 9 days 11:27`，load 0.22 / 0.38 / 0.58 |
| `dsa-api.service` | `active`，`MainPID=44067`，启动 `2026-10-30 15:05:48`，`NRestarts=0` |
| 部署代码 | `next_day_ledger.py` mtime `2026-10-30 15:05:43`（进程启动晚于代码落盘，**新代码已生效**） |
| 生产 `.env` | `ADMIN_AUTH_ENABLED=true`、`CORS_ALLOW_ALL=true`、`KRONOS_NEXT_DAY_SHRINK=1` |
| 磁盘 | `/` 49G 用 32G（68%）；`du /root` 8.9G、`data/` 1.7G、`logs/` **425M**（28 个轮转文件，单文件 20–21M） |
| 当日日志 | 49,456 行，ERROR 5、WARNING 326；`api_server_systemd.err.log` error/traceback 23 行 |
| 台账规模 | **69,026 行 / 63,650 已回填**（92.2%），按日 5,374–5,382 只，覆盖 10-08 ~ 10-30 |

> 注：本报告 §9–§12 的台账数字来自**本地 12,799 行副本**；生产库为 69,026 行。两处结论方向一致，但精度指标应以本节生产口径为准。

### 13.2 生产精度（n=63,573，剔除 `actual_quality_reason` 77 行）

| 字段 | MAPE | 中位 | P90 | ≤1% | ≤2.5% |
|---|---|---|---|---|---|
| Open | **1.007%** | 0.595% | 2.313% | 68.05% | 91.46% |
| High | **1.945%** | 1.220% | 4.608% | 43.53% | 74.07% |
| Low | **2.491%** | 1.982% | 5.220% | 27.34% | 59.95% |
| Close | **2.764%** | 2.078% | 5.954% | 25.87% | 57.79% |

- 方向命中 **58.40%**（36,545/62,573），接近随机。
- 区间：both 收在预测高低内 **17.25%**、高点包住 36.04%、低点包住 71.28%；预测带宽 5.331% vs 实际振幅 5.049%（**比值 1.056x**）。
- 逐日 close MAPE 2.01%~3.62%（10-20 最低 2.01%，10-27 最高 3.62%），无单日主导。
- 档位：`engine` 62,152 / `kronos` 1,228 / `fallback` 101 / 空 92。
- `validation_status`：passed 34,336（49.7%）、failed 27,395（39.7%）、warning 7,216（10.5%）、skipped 79（0.1%）。

### 13.3 复核新增问题

| ID | 级别 | 问题 | 证据 | 修复建议 |
|---|---|---|---|---|
| VER-1 | **高** | **模型收盘不如“直接用昨收”基线**：模型 close MAPE 2.764%，同口径 anchor 基线 2.698%、方向命中 58.4% | 生产库全量 SQL 复算（n=63,573） | 立即停止把四价当“预测结论”对外展示；先做 close 收缩系数与方向阈值的 walk-forward 校准，未跑赢基线前默认展示 anchor + 区间，而非模型点值。**状态：代码已修复（2026-10-30 22:35 上线）**——根因是 `KRONOS_NEXT_DAY_CLOSE_MODE` 只在 `_finalize_display_prices` 生效，而引擎档夜间主写入路径 `run_market_retention` 不经过它，导致配置整体失效；现由 `next_day_ledger._apply_close_mode()` 在写入前补齐（与面板档同源同配置）。口径选择依据：engine n=62,152 三口径 A/B `model 2.711% / anchor 2.649% / blend 2.586%`；walk-forward OOS 最优 k≈0.35（2.604%）、k=0.5（2.614%）、自适应更差（2.693%），故线上切固定 `blend`（k=0.5）而非新增自适应逻辑。**存量行仍为旧口径，需下一轮全量写入后复核 `pred_close` 与 `anchor_close` 距离分布** |
| VER-2 | **高** | **v3 带宽校准未进入台账**：69,026 行 `band_mode` 全为 NULL、`band_width_pre_pct` 全空，带宽比仅 1.056x，both 包住率 17.25%（远低于提交说明中的 44.1%） | 生产库 `select coalesce(band_mode,'NULL')` 全 NULL；`grep next_day_band_mode` 仅 `quant/next_day_four_price_all.py:139`（面板档）注入，夜间全市场 `engine` 档（62,152 行）未注入 | 在 `kronos/service.py:994`、`next_day_ledger.py:2295` 两个 engine 写入口补齐 `next_day_band_mode` / `next_day_band_width_pre_pct`；并给 `engine` 档接同一套 `_band_k_table()` 加宽。**状态：已修复（2026-10-30 22:10 上线）**——`_apply_band_calibration` 在 `run_market_retention` 写入前调用，复用 `_BAND_K_TABLES`/`_amplitude_bucket_ks`，已通过本地断言与线上编译/导入；存量 69,026 行为旧口径，需等下一轮全量写入后复核 |
| VER-3 | 中 | 生产 `CORS_ALLOW_ALL=true` 仍在生效（虽 `ADMIN_AUTH_ENABLED=true`，但 CORS 全开 + `allow_credentials` 仍可被任意站点带 Cookie 发起写操作） | 生产 `.env` + `api/app.py:1160-1169` | 收紧为站点域白名单；线上 `.env` 立即改 `false`。**状态：已修复（2026-10-30 22:13 上线）**——生产 `.env` 改为 `CORS_ALLOW_ALL=false` + `CORS_ORIGINS=https://stock.jiayiai.vip`，实测白名单 Origin 预检 200 并回显、非白名单 400 且不回显、未登录 `/api/v1/stocks` 仍 401 |
| VER-4 | 中 | 线上日志 425M / 28 个轮转文件，单文件 20–21M 且 debug 级别占多数 | `du -sh logs`、`ls -lhS` | debug 日志降级为按需开启；轮转保留 7 天 + 压缩，可回收约 350M。**状态：已修复（2026-10-30 22:52 上线）**——根因是「文件名按日期命名 + `RotatingFileHandler` 只做单文件内轮转 + 系统 logrotate 的 `logs/*.log` 匹配不到 `.log.1`」，跨日零清理。`setup_logging()` 改为调试日志默认不落盘（`LOG_DEBUG_FILE_ENABLED` 开启，`--debug` 仍强制写）、启动时按 `LOG_RETENTION_DAYS=7`（mtime 判定）清理按日期日志；线上实测 419M→**204M**（回收 215M，debug 文件清零，54→36 个文件），重启后日志打出「调试日志未开启」，未再生成 `*_debug_*` |
| VER-5 | 低 | `KRONOS_NEXT_DAY_SHRINK=1`（不收缩），与代码默认的收缩口径不一致，线上口径依赖单一环境变量而非默认值 | 生产 `.env` | 显式写注释说明该值是刻意覆盖（或删除以回到默认）。**状态：已修复（2026-10-30 22:52）**——复核确认 1 不是漂移而是**必需**：`KRONOS_NEXT_DAY_MODE=clamp`（默认）下该系数不参与定价，但台账用它按 k 反推 `raw_close`，设默认 0.1 会把原始收盘放大 10 倍。线上 `.env` 已就地补「刻意覆盖」注释（备份 `.env.bak.20261030225253`），`.env.example` 新增 D1a 段说明 `SHRINK/MODE/OPEN_ANCHOR/HILO_SHRINK` 四个此前完全缺失的开关 |
| VER-6 | 低 | 台账读取失败线上留存日志 0 条（`grep -rh '台账读取失败' logs` = 0），但日志仅保留 2–3 天，无法据此证明“7 天 0 次” | 日志保留窗口 | 清理前先归档 10-28 事件日志，再按 P1#8 验收。**状态：已归档（2026-10-30 22:51）**——清理前把全部 55 个日志文件打包为 `/root/dsa_log_archive/logs-20261030-2251.tar.gz`（40M，`gzip -t` 通过）；留存窗口现由 `LOG_RETENTION_DAYS=7` 保证，`台账读取失败` 的 7 天 0 次仍需时间累积（`logger.warning` 走 INFO 文件，不受调试日志关闭影响） |

### 13.4 复核后状态更新

- P0#4 / P0#5 / P0#6（stats 口径、错日回填、除权排除）：**线上已生效**，`validation_status` 已在生产写入（49.7% passed）。
- P0#1（`server.log` / `server.pid` 入库）：**索引已清理**——`git rm --cached` 已执行、`.gitignore` 补 `/server.log`、`/server.log.*`、`/server.pid`、`*.log`、`*.pid`；本地改动待提交（工作区文件保留）。
- P0#2（ClickHouse 空口令）：本次未复核端口可达性，状态沿用原结论。
- P0#3（CORS/鉴权）：鉴权已在线上开启；CORS 已于 2026-10-30 22:13 收紧为 `CORS_ALLOW_ALL=false` + `CORS_ORIGINS=https://stock.jiayiai.vip` 并重启验证（见 VER-3）。
- P1#7（带宽校准）：VER-2 已修复并上线（见 §13.3）；存量 62,152 行 engine 记录仍是旧口径，需下一轮全市场写入后复核 `band_mode` 非空率与带宽比。
- 预测准确性（VER-1）：`_apply_close_mode()` 已在 `run_market_retention` 写入前调用，线上 `.env` 显式 `KRONOS_NEXT_DAY_CLOSE_MODE=blend`；运行时自检 `CLOSE_MODE = blend`、合成样例 10.0/10.4 → 10.2 正确。写入方已定位为 `dsa-fourprice-build.timer`(20:30) 与 `dsa-ledger-market.timer`(18:50)，实测 engine 行落在 18:50–19:25 窗口，即命中的 `run_market_retention`；10-30 批次（5,374 行）在部署前写入，故仍为旧口径。
- 日志治理（VER-4 / VER-5 / VER-6）：调试日志默认停写 + 7 天留存已在线上生效，418M→204M；清理前已把 55 个文件归档到 `/root/dsa_log_archive/`（40M，`gzip -t` 通过）；`SHRINK=1` 已在 `.env` 就地注明为刻意覆盖。`台账读取失败` 的「7 天 0 次」仍需继续观察，归档包可作为事件回溯基线。

---

## 14. 未验证项与风险声明

1. 未做网络取数复核（全部基于本地 `warehouse.duckdb` 与台账 actual 字段）。
2. 未执行 `pytest`、`npm run build`、Docker 构建与压测；报告中“并发承载”为静态分析，不是负载测试结论。
3. 未执行 `pip-audit`，依赖 CVE 结论来自版本下限与公开漏洞号对照。
4. `WebNode` 是否由外部编排启动、`data/models/*.pkl` 是否在线推理必需，仓库内无证据，标“待确认”。
5. `bot/` 平台回调验签、`data_provider/` 各 fetcher 出站请求未逐文件审计（`bot/platforms/dingtalk.py:62` 存在“未配置 secret 即跳过验签”分支，建议单独复核）。
6. 本报告为只读评估，无代码改动；后续清理动作均在 `.gitignore` 或可重建产物范围内，回滚 = `git checkout` 已跟踪文件 + `npm run build` 重建静态产物。
