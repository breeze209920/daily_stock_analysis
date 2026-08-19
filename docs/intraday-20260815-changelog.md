# 2026-08-15 离线准备交接记录（周一 08-17 实盘前）

目标：周一（2026-08-17）盘中实测前，完成全链路离线预演与缺陷修复，
所有结论供当日复盘对照核查。执行手册见 `docs/intraday-live-runbook.md`。

## 1. 代码修复清单

| # | 模块 | 修复 | 影响 |
|---|:---|:---|:---|
| 1 | `src/storage.py` | 新增幂等迁移 `_ensure_intraday_execution_signal_columns`，旧库自动 `ALTER TABLE` 补 `intraday_execution_signals.turnover_cross` 列 | 修复 `--review` 信号回看 SQL 报错（`no such column`）；重启服务即生效 |
| 2 | `data_provider/base.py` | `get_market_stats` 实时源全挂时也调用仓库对齐；仅当产出真实涨跌统计才采用，否则保持空 `{}` | 周末/全源失败时 `stats_source=warehouse`（§10.28/10.29 意图）；避免 screening/复盘误报 0 家上涨 |
| 3 | `data_provider/base.py` | 新增 `_is_valid_index_row`（须含 name 且 current 可解析），指数快照写入/读取/返回三处过滤退化行 | 消除 code-only 退化行污染快照与 `MarketIndex` KeyError（08-14 指数段缺失根因） |
| 4 | `src/market_analyzer.py` | `_get_main_indices` 字段级 `get` + 跳过无效行 | 单行退化不再让整个指数段崩溃，有效行仍展示 |
| 5 | `scripts/verify_market_review_hits.py` | ① `warehouse_day=None` 时 `or {}` 兜底（报告日期在仓库外不再崩溃）；② 真实验收口径：08-17 起带对齐标注报告按 `data_consistent` 计入（`aligned_metric=real`，须含指数行），历史报告保持推演（derived） | 命中回测当天跑安全；验收闭环与 runbook 预期一致（4/5） |
| 6 | `scripts/intraday_watch_serve.py` | `latest.json` 自包含当日 `signals`/`review` 摘要字段 | 外部消费者无需读库即可取当日信号与命中率 |

## 2. 测试新增/调整

- `tests/test_market_stats_cache.py`：+2（实时源全挂→仓库兜底；仓库无数据→保持空 `{}`）；fixture 对齐真实 `current` 字段。
- `tests/test_index_snapshot_fallback.py`：+4（live 混入退化行不落快照、全退化快照拒绝、混合快照过滤、`_get_main_indices` 容错）。
- `tests/test_tickflow_market_review_fallback.py`：快照路径隔离到临时目录（根因：旧测试曾把 code-only 行写入生产快照）+ fixture 升级完整行。
- `tests/test_verify_market_review_hits.py`：+4（对齐版 marker/指数解析、对齐版与仓库一致、仓库外日期不崩溃、指数缺失→真实验收不达标）。
- `tests/test_intraday_watch_serve.py`：+2 断言（latest.json 含 `signals`/`review`）。

## 3. 离线预演结论

- 盯盘 `--once` 预演：快照 + 面板刷新正常；`--review` 信号回看不报错；周末分钟K线全源断连由熔断器兜底、不阻断。
- 市场统计仓库兜底：`stats_source=warehouse`、`stats_consistency=aligned`、08-14 数据（涨 2212/跌 2593/平 149，涨停 62/跌停 15，20913.5 亿）；情绪 `advance_ratio=0.4604` 中性。
- 指数链路：实测 akshare 返回 6 指数完整行并重写生产快照；快照防污染生效（读取时退化行被过滤）。
- 命中回测：历史 4 份 `3/4` 推演达标 ✅；离线 dry-run 5 份（含 08-17 对齐版模拟）`4/5` 达标 ✅，08-17 按 real 口径计入。
- 台账/调参：0 信号空台账正常；daemon 周末判定非盘后窗口、周一 15:05-23:59 生效；`--notify` 0 信号不发提醒；低命中率（买入 h5 <50% 且 ≥8 样本）输出草案 `INTRADAY_ENTRY_MIN_SCORE` 70→80、`INTRADAY_TAKE_PROFIT_PCT` 1.5→1.8 并触发提醒。

## 4. 测试与回归状态

- 最终全量回归：34 个模块 `445 passed`（约 96s）。
- 已知：全量 `pytest tests/` 存在 ~59 项既有失败（config/通知/网络域，与本次无关，勿修）。

## 5. 周一（08-17）实盘对照核查表

| 时点 | 动作 | 预期 |
|:---|:---|:---|
| 09:15-09:25 | `python3 scripts/intraday_watch_serve.py --interval 30 --signals 20 --review --port 8000 --out-dir data/watch 600519 300750 002594 002229` | 启动即刷新产物；浏览器开 `http://localhost:8000/panel.html` |
| 盘中 | 面板个股行/当日信号表/市场情绪标注/复盘表/报告指数段 | 实时刷新；无信号属正常（首日基线）；`--review` 分钟K线失败自动跳过 |
| 15:05 后 | `update_signal_stats --daemon`（或手动 `--days 10`） | 台账生成；有低命中率信号出收紧草案 + 提醒，0 信号不发提醒 |
| 15:35 后 | 大盘复盘（既有入口） | 报告含「统计口径：日线仓库对齐」行 + 指数行 + 「数据核验」行；`reports/data_source_health.md` 出现 08-17 行 |
| 收盘后 | `verify_market_review_hits.py` 刷新 | 08-17 报告按 real 口径计入（`aligned_metric=real`）、验收升 4/5；08-14 需 08-18 数据转「已验证」 |
| 收盘后 | `intraday_signal_review.py --days 1` | 有信号则出 h1/h5 命中率，无信号出空复盘 |

## 6. 已知限制与后续

- 08-14 历史报告为修复前产物，指数段缺失不回溯补造（大盘复盘为当日实时报告，无历史回放能力）。
- 历史命中回测验收为「推演口径」，08-17 起转「真实核验口径」，验收基准随新报告逐步替代推演。
- 若周一盘中 efinance 分钟接口仍断，按 runbook 故障预案人工确认实时源可用性。

## 7. 后续打磨（2026-08-15 深夜 · 运维页打通）

- `scripts/verify_market_review_hits.py`：输出报告顶部新增「## 运维联动（数据源健康）」小节，自动读取 `data/market_stats_alignment_history.json`（`--health-history` 可指定）并入健康台账摘要——收盘后一页看完「数据源健康 + 命中回测」，无需分头开两个文件；无台账记录时输出引导提示。
- `tests/test_verify_market_review_hits.py`：+3（运维联动渲染、空台账提示、main 参数传递），10 → 13 项。
- 文档同步：`docs/intraday-quant-standard.md` §10.28/§10.33（13 项、总基线 262 项）、`docs/intraday-live-runbook.md` 收盘检查清单（命中回测刷新栏补运维联动说明）。
- 补充回归：`test_verify_market_review_hits` 13 passed；本轮相关合集 281 passed（23 文件）。

## 8. 开盘前预检脚本（2026-08-15 · 打磨）

- 新增 `scripts/pre_market_check.py`（开盘前一键预检）：覆盖日线仓库/台账/盯盘池/指数快照/端口/信号表/复盘报告 7 项（`--review` 可选空跑信号复盘），自动加载 `.env`（修正此前 shell 未加载导致盯盘池误报为空的核查盲区），`--json` 输出结构化结果；退出码 0=可开盘、1=有阻断项。已用真实环境验证：7 项全绿、盯盘池正确识别 `.env` 的 4 只 codes。
- `tests/test_pre_market_check.py`：+23 项（仓库就绪/缺失/损坏、台账容错、盯盘池 env/锁仓/空、快照有效/缺失/超龄/退化行/损坏、端口 mock、信号表齐备/缺列/缺表、报告、渲染计数、main 退出码与 json）。
- 文档同步：`docs/intraday-live-runbook.md` 第 0 节加入一键预检入口；`docs/intraday-quant-standard.md` §10.33 基线表加入该测试文件（23 项，总基线 262 → 285）。

## 9. 预检自动调度（2026-08-15 · 打磨）

- 新增 `src/services/pre_market_check_runner.py`：把开盘前预检接入 RuntimeScheduler 后台任务——交易日 08:45-09:20 窗口内轮询（300s），复用 `scripts/pre_market_check.py` 检查逻辑；仅存在警告/阻断项时推送（`route_type=pre_market_check`），全绿静默并落盘 `data/cache/pre_market_check_latest.json`；当日去重；开关 `PRE_MARKET_CHECK_ENABLED`（默认 true，异常才推送故无噪音）。
- `src/services/runtime_scheduler.py`：`_current_background_tasks` 默认分支聚合 `pre_market_check`（与 agent_event_monitor 并列）；`tests/test_runtime_scheduler_service.py` 断言 1→2 并校验任务名。
- `src/notification_routing.py`：注册 `pre_market_check` 路由（`NOTIFICATION_PRE_MARKET_CHECK_CHANNELS`，未配置回落全部渠道）。
- `tests/test_pre_market_check_runner.py`：+12 项（窗口边界、开关、定时跳过非窗口/非交易日、warn 推送、全绿静默、当日去重、次日重跑、真实路径集成、推送 route 参数）。
- 文档同步：`docs/intraday-live-runbook.md` 第 0 节补自动预检说明；`docs/intraday-quant-standard.md` §10.33 基线表加入该测试文件（12 项，总基线 285 → 297）。

## 10. 三合一运维总页（2026-08-15 · 打磨）

- 三合一运维总页：`reports/data_source_health.md` 新增「开盘前预检」小节（读 `data/cache/pre_market_check_latest.json`，缺失/损坏跳过）；大盘复盘推送尾部（单市场与合并推送）在健康台账摘要之后追加 `🌅 开盘前预检：…` 摘要行——一页/一条推送看完「数据源健康 + 命中回测 + 开盘预检」。
- `src/services/market_stats_health.py`：新增 `render_pre_check_summary_markdown` 与 `DEFAULT_PRE_CHECK_PATH`；`render_stats_health_page` 增加 `pre_check_path` 参数与预检小节渲染。
- `src/core/market_review.py`：单市场推送（`report_content`）与合并推送（`merge_markdown_report`）两处均追加预检摘要，路径可经 `runtime_config.pre_market_check_latest_path` 注入（缺省用默认产物路径）。
- 测试：`tests/test_market_stats_health.py` +6（摘要全绿/阻断/缺失/损坏、页小节含/不含）15 → 21；`tests/test_market_review.py` +1（单市场推送尾部含预检摘要且在健康摘要之后）35 → 36。
- 文档同步：`docs/intraday-live-runbook.md` 收盘检查清单；`docs/intraday-quant-standard.md` §10.33 基线表（21/36，总基线 297 → 304）。

## 11. 三合一运维页闭环（2026-08-15 · 打磨）

- 三合一运维页闭环：`reports/data_source_health.md` 新增「大盘复盘命中回测」小节（读 `data/market_review_hits_verify.json`，含汇总行 + 报告×方向×后验×判定×口径明细表）；`scripts/verify_market_review_hits.py` 写 json 产物后自动刷新运维页（`--health-page` 可指定路径，失败不阻断）——现在一页完整展示「数据源健康 + 命中回测 + 开盘预检」。
- `src/services/market_stats_health.py`：新增 `render_verify_summary_markdown` 与 `DEFAULT_VERIFY_PATH`；`render_stats_health_page` 增加 `verify_path` 参数与命中回测小节渲染。
- 测试：`tests/test_market_stats_health.py` +5（摘要含/达标失败/缺失损坏、页小节含/不含明细）21 → 26；`tests/test_verify_market_review_hits.py` +1（main 写 json 后刷新运维页并透传 verify_path）13 → 14。
- 文档同步：`docs/intraday-live-runbook.md` 收盘检查清单；`docs/intraday-quant-standard.md` §10.33 基线表（26/14，总基线 304 → 310）。

## 12. 四合一运维页收尾（2026-08-15 · 打磨）

- 四合一运维页收尾：`reports/data_source_health.md` 新增「信号统计与调参跟踪」小节（读 `data/intraday_signal_stats.json`，含信号数/已评估/h5 方向样本命中率 + 调参比较明细表：方向×基线×当前×Δpp×判定×应用时间）——运维页一页完整展示「数据源健康 + 命中回测 + 开盘预检 + 信号调参」。
- `src/services/market_stats_health.py`：新增 `render_signal_stats_summary_markdown` 与 `DEFAULT_SIGNAL_STATS_PATH`；`render_stats_health_page` 增加 `signal_stats_path` 参数与第四小节渲染。
- 测试：`tests/test_market_stats_health.py` +5（摘要含/缺失损坏/无调参跟踪、页小节含明细/不含）26 → 31。
- 文档同步：`docs/intraday-live-runbook.md` 收盘检查清单（四合一说明）；`docs/intraday-quant-standard.md` §10.33 基线表（31，总基线 310 → 315）。

## 13. 指数数据源覆盖排查结论（2026-08-15 · 打磨）

**背景**：08-14 报告「指数段缺失」历史遗留（§10.29 防污染修复前产物）。本轮对指数拉取链路做全面覆盖排查。

**排查结果（实测 + 代码核查）**：
- 多源故障切换实测健康：`DataFetcherManager.get_main_indices(region="cn", force_refresh=True)` 真实拉取成功——efinance（push2.eastmoney.com 断连）失败后由 akshare 兜底，返回 6 指数完整行（上证/深成/创业板/科创50/上证50/沪深300，`source=live`）；
- 快照防污染（写/读/返回三处 `_is_valid_index_row` 过滤）已生效，08-14 根因（code-only 退化行污染生产快照 → `MarketIndex` KeyError）不再复发；
- 兜底链完整：live 全源失败 → 72h 内快照（行带 `source=snapshot` 标注）→ 超龄/损坏/全退化 → 空列表 → 报告「暂无指数数据」降级文案；
- 测试污染隔离彻底：`test_index_snapshot_fallback`/`test_market_stats_cache`/`test_tickflow_market_review_fallback` 均把 `_main_indices_snapshot_path` 隔离到临时目录；其余测试调用的是 fetcher 子类 `get_main_indices`（不触快照写入）；
- 端到端锁定：`tests/test_index_snapshot_fallback.py` 10 项覆盖「全源失败+快照兜底/超龄拒绝/全退化拒绝/混合过滤/write-through/TTL」+ 报告快照标注 + 退化行不崩溃。

**结论**：08-14 指数段缺失的覆盖问题已闭环，无需进一步代码改动；周一实盘指数链路以本次实测为准（若盘中 efinance 仍断，akshare 兜底路径已验证可用）。

## 14. 预检 review 接入 + 快照测试（2026-08-15 · 打磨）

- 自动预检顺带空跑信号复盘：`src/services/pre_market_check_runner.py` 的 `run_pre_market_check_once`/`_run_scheduled_check` 增加 `with_review` 参数（默认 true，`PRE_MARKET_CHECK_REVIEW=false` 可关），开盘前窗口自动校验 `intraday_signal_review` 链路；review 失败只记 warn 不阻断预检。
- 四合一页小节顺序固定为「数据源健康 → 大盘复盘命中回测 → 开盘前预检 → 信号统计与调参跟踪」（与文档声明一致，此前预检/命中回测顺序倒置已修正）。
- 新增四合一页渲染快照测试：固定四类产物断言小节顺序、关键行与页结构稳定（防回归漂移）。
- 测试：`tests/test_pre_market_check_runner.py` +3（with_review 真实 8 项、定时任务透传、build 默认开启 review）12 → 15；`tests/test_market_stats_health.py` +1（全页快照）31 → 32。
- 文档同步：`docs/intraday-live-runbook.md` 自动预检说明；`docs/intraday-quant-standard.md` §10.33 基线表（15/32，总基线 315 → 319）。

## 15. 周一实盘配置终检（2026-08-15 · 开盘前就绪确认）

**核查方式**：读 `.env` + `get_config()` 运行时确认 + 调度注册逻辑核对。

| 配置项 | 当前值 | 周一预期 | 状态 |
|:---|:---|:---|:---|
| `INTRADAY_EXECUTION_ENABLED` | `true` | 盯盘执行服务启用 | ✅ |
| `INTRADAY_WATCH_CODES` | 4 只（茅台/宁德/比亚迪/鸿博） | 盯盘池非空 | ✅ |
| `WAREHOUSE_REFRESH_ENABLED` / `WAREHOUSE_REFRESH_TIME` | `true` / `15:35` | 收盘后自动增量刷新仓库 | ✅ |
| `SCHEDULE_ENABLED` / `SCHEDULE_TIMES` | `true` / `18:00` | 日线任务在收盘后窗口 | ✅ |
| `PRE_MARKET_CHECK_ENABLED` / `PRE_MARKET_CHECK_REVIEW` | 未设（默认 true/true） | 开盘前自动预检 + review 空跑 | ✅ |
| `DATABASE_PATH` | `./data/stock_analysis.db` | 台账/信号库 | ✅ |
| 通知渠道 | 仅 `webui` | market_stats 告警 / 预检告警可达 | ⚠️ 外部渠道未配置 |

**结论**：核心链路开关全部就绪；**唯一缺口为外部推送渠道未配置**（wechat/feishu/telegram/email 均无），周一告警仅能在 webui/面板可见——如需手机/IM 告警，开盘前补配渠道 token 并在 `NOTIFICATION_REPORT_CHANNELS`/`NOTIFICATION_ALERT_CHANNELS`（或新 `NOTIFICATION_PRE_MARKET_CHECK_CHANNELS`）指定。

**处置（已固化）**：补配清单已写入 `docs/intraday-live-runbook.md` §0.1（7 类渠道 env 键 + 路由分配 + 自测闭环）；自测入口：`python3 main.py --check-notify`（只读诊断，Errors 空且渠道数 ≥2 即通过）、`python3 scripts/check_env.py --notify`（实发测试消息）。周一开盘前若需 IM 告警，按 §0.1 填 `.env` 后重启即可。

## 16. 通知域回归修复（2026-08-15 · 终检后全面核查）

**发现**：以 HEAD 为基线对比（临时 worktree 实测），`WEBUI` 渠道被设为「默认始终开启」（`src/notification.py` 检测逻辑强制追加），打破既有契约「无渠道 → 服务不可用」，引入 9 项回归（`tests/test_notification.py` 8 项 + `tests/test_notification_capabilities.py` 1 项；HEAD 上 94 passed 全绿，工作区 9 failed）。

**修复（对齐新契约：webui 为始终可用的兜底渠道）**：
- `src/notification_capabilities.py`：`CHANNEL_PROFILES` 补 `webui` 画像（plain_text / plain_fallback / 不支持链接）——能力画像覆盖全部 `NotificationChannel` 枚举。
- `tests/test_notification.py`：① 无渠道测试改为「webui 兜底契约」——`is_available()` True、`WEBUI ∈ get_available_channels()`、`send()` 落到 `send_to_webui`；② 飞书无上下文发送断言 `channel_results == ["feishu", "webui"]`；③ 噪声保留释放测试补 `send_to_webui` 失败（全渠道失败才释放保留，语义不变）；④ gotify/ntfy 无效配置测试保留 `assertNotIn(该渠道)` 主断言，删除过时的整服务不可用断言（webui 兜底下服务恒可用）。
- `src/config.py`：`validate()` 警告文案「未配置通知渠道，将不发送推送通知」→「未配置外部通知渠道，通知仅推送到前端面板（webui）…」——消除与 webui 兜底现实的误导（`--check-notify` 输出同步修正）。

**验证**：`test_notification.py` + `test_notification_capabilities.py` + `test_notification_noise.py` + `test_config_validate_structured.py` 168 passed；通知域其余（image routing / thread safety）+ 盯盘 8 模块 136 passed；`python3 main.py --check-notify` 输出 Errors/Warnings 均无。

## 17. 通知诊断层回归修复（2026-08-15 · 全量审计）

**发现**：全量回归（工作区 48 failed / 4970 passed）与 HEAD 基线对照时发现 `tests/test_notification_diagnostics.py` 5 项失败——同为 WEBUI「恒开」引入：① `CHANNEL_SPECS` 未覆盖 `webui` 枚举；② 诊断把 webui 计入 `configured_channels`，空配置不再报 `no_channels_configured`（`--check-notify` 误报“1 个渠道”而掩盖外部缺口）。

**修复（诊断口径=外部渠道，webui 为恒开兜底）**：
- `src/services/notification_diagnostics.py`：`CHANNEL_SPECS` 补 `webui` 规格（kind=fallback，无 minimal key）；`run_notification_diagnostics` 过滤 WEBUI（`configured_channels` 仅计外部渠道）并新增 `webui_panel_fallback` info 项。
- `docs/intraday-live-runbook.md` §0.1 自测口径同步：`--check-notify` Errors 空 + 外部渠道 ≥1 项 + 退出码 0。

**验证**：`tests/test_notification_diagnostics.py` 16 passed；`python3 main.py --check-notify` 现在如实输出「已配置渠道: 0 个 / 渠道列表: (无)」+ `no_channels_configured` 错误 + webui 兜底提示——与“唯一缺口=外部推送”叙事一致，退出码 1 直至配置外部渠道。

## 18. 全量回归审计与回归修复（2026-08-15 · 全面核查 II）

**方法**：工作区全量 pytest 与 HEAD 基线（临时 worktree）对照；`.env` 环境敏感项用「复制 .env 到 HEAD worktree」二次对照排除（HEAD 无 .env 时 system_config 系测试全部通过，带 .env 时同样失败 18 项 → 属环境依赖既有失败，非会话回归）。

**结果**：48 failed / 4970 passed → **22 failed / 4997 passed**。修复 9 类会话回归（26 项测试）；剩余 22 项全部为 env 依赖既有失败（`test_system_config_service` 16、`test_system_config_api` 2、`test_yfinance_fundamental_adapter` 2、`test_config_registry` 1）或全量顺序污染 flaky（`test_forecast_deterministic_api` 1，单跑/配对均通过）。

**本轮修复清单**：
1. `src/storage.py` `get_analysis_history_paginated`：会话给分页查询加了 `defer(raw_result/analysis_summary)`，但列表消费方在会话关闭后读取 → `DetachedInstanceError`（`test_analysis_history` 6 项）。移除这两列 defer，保留 `news_content` defer（列表不读）。
2. `src/analysis_context_pack_prompt.py`：会话新增「available 且无告警的块跳过」逻辑，导致摘要漏掉「日线/新闻: available」行（`test_pipeline_market_phase_context` 2 项）。恢复为始终列出各块状态。
3. `tests/test_kline_predictor_weekly.py`：新形态引擎在合成下跌样本末根识别出「低位十字星(底)」+6 分（有意反转计数），旧 ≤40 约束过时 → 对齐为 `<50` 并注明原因。
4. `tests/test_t0_engine_integration.py`（会话新增文件）：用了未安装的 `pytest-asyncio` → 改为同步测试 + `anyio.run` 驱动 + `AsyncMock`（真实 await 需要）。
5. `src/services/alphasift_service.py`：`DSA_ALPHASIFT_LLM_MAX_CANDIDATES` 12→6 未记录、破坏桥接契约（max_results=5 → 10，6 帽盖使乘数失效）→ 恢复 12；`use_llm` 默认 False 是带注释的有意变更（省 token、依赖本地量化引擎）→ 更新 `tests/test_alphasift_api.py` 3 处断言 True→False。
6. `src/core/pipeline.py` 新增前置风控 gate 的连锁问题：① MagicMock 的 `float()=1.0` 误触「市值<10亿」拦截（3 个路由测试 mock 基本面返回 `{}`）；② `risk_control_service.check_stock` 对 `turnover_rate` 直接 `>` 比较，非数值（MagicMock/解析失败）抛未捕获 TypeError 导致整次分析失败——真实缺陷，加固为安全数值转换 fail-open（`test_agent_pipeline` 3 项）。

**附注**：`test_runtime_scheduler_service` HEAD 5 项 lifespan 失败在会话中已被修复（工作区全绿）；`test_forecast_deterministic_api` 全量顺序污染已确认与 system_config_service 配对无复现。

## 19. Web 配置注册表对齐（2026-08-15 · 全面核查 III）

**发现**：`tests/test_config_registry.py::test_active_env_example_keys_are_registered_or_hidden_from_web_ui` 本地 63 个活跃 env 键（`.env.example` 未注释行）既未注册到 `config_registry._FIELD_DEFINITIONS`、也未列入 `WEB_SETTINGS_HIDDEN_FROM_UI`——均为本会话量化体系新增的调参键（INTRADAY/SCAN/SPARROW/VALUE_ASSESS/HISTORY_PATTERN/MARKET_REVIEW_NEWS/VITE/DEEPSEEK_MODEL），导致 Web 设置 schema 出现 63 个「uncategorized」噪音字段，测试失败。

**修复**：`src/core/config_registry.py` `WEB_SETTINGS_HIDDEN_FROM_UI` 按前缀分组补入 63 键（带注释说明「.env 调参键，不进 Web 设置页」）——语义正确：这些键由 `.env`/运行时调参管理，不面向 Web 设置页；注册元数据（类别/显示顺序/help_key）留待将来如需进 UI 再补。

**验证**：`tests/test_config_registry.py` 54 passed；Web schema `uncategorized` 字段 63 → 0、总字段 179；`test_system_config_api` 失败数不变（2 项 env 依赖既有失败，未受 schema 变更影响）。

## 20. 顺序污染排查结论（2026-08-15 · 全面核查 IV）

**目标**：`test_forecast_deterministic_api` 在全量中偶发失败、单跑/配对均通过，疑似前置测试泄漏状态。

**排查**：按字母序逐对复现（含 `test_config_env_compat`/`test_daily_analysis_workflow_llm_env`/`test_agent_litellm_route_resolution`/`test_agent_models_api`），所有配对连续多轮均通过；全量失败输出伴随 eastmoney（push2his）真实网络连接告警——判定为**网络域 flaky**（测试内 patch 了 Kronos 依赖缺失与确定性引擎，但 analyzer/数据链路仍可能发起真实网络请求，偶发超时/失败导致断言不满足），非确定性状态泄漏、非会话回归。**不修改**；周一实盘与 CI 以单跑/定向跑为准。

## 21. 盯盘池文档对齐 + 周一序列离线实测（2026-08-15 · 收尾）

- **盯盘池对齐**：runbook/changelog 示例命令此前用 `600519 300750 000001 600036`（平安/招行），与 `.env` 实际池 `600519 300750 002594 002229`（茅台/宁德/比亚迪/鸿博）不一致（预检以 `.env` 池为准）——统一为 `.env` 池（`docs/intraday-live-runbook.md` §0/§1/§3 + changelog §5）。
- **周一序列离线实测（全部通过）**：① `pre_market_check.py --review` 8/8 可开盘；② `intraday_watch_serve.py --once --interval 30 --signals 20 --review --out-dir data/watch 600519 300750 002594 002229` 正常产出去重快照 `latest.json`（含当日 `signals`/`review` 自包含摘要）与 `panel.html`，分钟K线周末全源失败由熔断器兜底不阻断；③ `verify_market_review_hits.py` 正常运行（历史 4 份推演口径）；④ `update_signal_stats.py --days 10` 台账写入正常（0 信号、无建议，符合预期）。






