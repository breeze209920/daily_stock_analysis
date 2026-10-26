# 周一（2026-08-17）盘中实测执行手册

目标：验证「盯盘面板 → 信号 → 台账 → 大盘复盘数据源对齐」全链路，重点观察
§10.25-§10.29 新增能力在真实行情下的表现。

> 实盘前离线准备与修复记录见 `docs/intraday-20260815-changelog.md`（含周一核查表）。

## 0. 前置检查（开盘前完成）

> **一键预检**：`python3 scripts/pre_market_check.py`（自动加载 `.env`，覆盖仓库/台账/盯盘池/指数快照/端口/信号表/报告 7 项；
> `--review` 额外空跑信号复盘；`--json out.json` 输出结构化结果；退出码 0 = 可开盘，1 = 存在阻断项）。
> **本地手动预检落盘**：`--json data/cache/pre_market_check_latest.json` 会写规范产物（含 counts/need_alert/text），
> 让 `reports/data_source_health.md`「开盘前预检」小节与大盘复盘推送的 `🌅 开盘前预检` 摘要正确统计（2026-08-17 对齐契约）。
> **自动预检（已接入调度）**：RuntimeScheduler 在交易日开盘前窗口（08:45-09:20）自动跑预检，仅存在警告/阻断项时推送
> （`route_type=pre_market_check`，渠道可用 `NOTIFICATION_PRE_MARKET_CHECK_CHANNELS` 配置，未配置回落全部渠道），
> 全绿静默并落盘 `data/cache/pre_market_check_latest.json`；自动顺带空跑信号复盘（`PRE_MARKET_CHECK_REVIEW=false` 可关，
> 校验 `intraday_signal_review` 链路）；开关 `PRE_MARKET_CHECK_ENABLED=false` 可整体关闭。
> 注意：自动预检只在 `python main.py --schedule`（生产容器）进程内轮询，本地手动跑预检时需自行落盘（见上一条）。

| 检查项 | 命令/方法 | 期望 |
|:---|:---|:---|
| 仓库数据就绪 | `python3 - <<'PY'`…`SELECT max(trade_date) FROM daily_bars` | 最新交易日存在（工作日 16:20 自动增量刷新、18:30 重试一轮，`warehouse_refresh_enabled=true` 时） |
| 台账文件存在 | `ls -la data/intraday_signal_stats.json data/intraday_tuning_history.json` | `signal_stats.json` 存在；`tuning_history.json` 首次调参时自动创建（缺失已容错，不阻断） |
| 盯盘池非空 | `python3 -c "from src.storage import DatabaseManager; ...list_locked_stocks(status='active')"` 或设置环境变量 | **锁仓 active 为空 → 必须传 codes 或设 `INTRADAY_WATCH_CODES`**；显式 codes 以传入顺序为准且自动补全名称（池外标的不再被过滤） |
| 端口占用 | `lsof -nP -iTCP:8000 -sTCP:LISTEN` | 若已有 http.server 占用，先停旧进程或 serve 换 `--port 8001` |
| 信号表就绪 | `python3 scripts/intraday_signal_review.py --days 1` | 无信号时输出空复盘（正常，首日无历史）；旧库缺 `turnover_cross` 列时启动自动迁移补列（2026-08-15 修复，幂等，重启即生效） |
| 指数快照就绪 | `ls -la data/cache/main_indices_snapshot.json` | 存在（live 全源失败时兜底，72h 内有效） |

盯盘池示例（环境变量，含名称）：
```bash
export INTRADAY_WATCH_CODES="600519:贵州茅台,300750:宁德时代,002594:比亚迪,002229:鸿博股份"
```

### 0.1 外部推送渠道补配（可选 · 2026-08-15 终检唯一缺口）

**现状**：`python3 main.py --check-notify` 只读诊断显示仅「前端 Web UI」1 个渠道——盯盘告警/预检告警/信号提醒在周一只能通过面板看到。
**若周一需要手机或 IM 告警**，开盘前补配至少一个外部渠道（仅 webhook 的渠道最省事，填 `.env` 后重启即生效）：

| 渠道 | 必填环境变量（`.env`） | 说明 |
|:---|:---|:---|
| 企业微信群机器人 | `WECHAT_WEBHOOK_URL=https://qyapi.weixin.qq.com/cgi-bin/webhook/send?key=…` | 仅 URL |
| 钉钉群机器人 | `DINGTALK_WEBHOOK_URL=https://oapi.dingtalk.com/robot/send?access_token=…`（可选 `DINGTALK_SECRET` 加签） | 仅 URL |
| 飞书群机器人 | `FEISHU_WEBHOOK_URL=https://open.feishu.cn/open-apis/bot/v2/hook/…`（可选 `FEISHU_WEBHOOK_SECRET`/`FEISHU_WEBHOOK_KEYWORD`） | 仅 URL |
| ntfy | `NTFY_URL=https://ntfy.sh/<your-topic>` | 仅 URL，须含 topic path |
| Telegram | `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID` | 两者必须同时配置 |
| 邮件 | `EMAIL_SENDER`/`EMAIL_PASSWORD`/`EMAIL_RECEIVERS`（+SMTP 配置） | 需 SMTP 账号 |
| 自定义 Webhook | `CUSTOM_WEBHOOK_URLS=url1,url2`（可选 `CUSTOM_WEBHOOK_BODY_TEMPLATE`） | 仅 URL |

**路由分配（可选）**：不配则回落全部已配渠道；按需指定 `NOTIFICATION_REPORT_CHANNELS` / `NOTIFICATION_ALERT_CHANNELS` /
`NOTIFICATION_PRE_MARKET_CHECK_CHANNELS` / `NOTIFICATION_MARKET_STATS_CHANNELS`（逗号分隔渠道名，如 `wechat,dingtalk`）。

**自测闭环**：改完 `.env` 后
1. `python3 main.py --check-notify` —— 诊断口径为**外部渠道**（webui 面板兜底恒开、不计入）：Errors 为空（无 `no_channels_configured`）、渠道列表 ≥1 项、退出码 0；
2. `python3 scripts/check_env.py --notify` —— 手机/IM 收到「系统测试消息」；
3. 收不到时日志搜 `src.notification` 发送失败原因（webhook URL/密钥/加签参数排查）。


## 1. 开盘前启动（周一 09:15-09:25）

```bash
python3 scripts/intraday_watch_serve.py --interval 30 --signals 20 --review \
  --port 8000 --out-dir data/watch 600519 300750 002594 002229
```

- 启动即先刷新一次产物（非交易时段也执行）：`data/watch/latest.json` + `data/watch/panel.html`；
- `latest.json` 自包含当日信号与复盘摘要（`signals`/`review` 字段，2026-08-15 起），外部消费者无需读库即可取当日信号与命中率；
- 浏览器开 `http://localhost:8000/panel.html`，每 15 秒自动刷新；
- 终端进入盘中轮询：`盘中轮询开始（每 30s 刷新）`；开盘前显示 `非交易时段（outside_session），等待盘中…`。

## 2. 盘中观察点（09:30-15:00）

| 观察点 | 期望表现 | 异常处理 |
|:---|:---|:---|
| 面板个股行 | 现价/分数/方向/动作/涨概率/量比/门槛/量能/可入场/仓位 实时变化 | 单标的 error 行 = 数据源失败，不阻断其余标的 |
| 当日信号表 | 买入/减仓/止损/止盈 信号按触发时间出现（读库只读） | 无信号属正常（首日无历史信号基线） |
| 市场情绪标注 | 盘中无「统计：仓库对齐」（实时口径，`stats_source=live`）；非交易时段对齐最近交易日（`stats_source=warehouse`，含周末回退） | 若盘中显示仓库对齐说明 `_cn_is_trading_session` 判定异常，记日志 |
| 复盘表 | `--review` 拉分钟K线算 h1/h5 命中率；样本不足显示「暂无复盘样本」 | 分钟K线拉取失败自动跳过，不阻断面板 |
| 报告指数结构段 | 收盘后报告应含指数行；实时源全失败时显示「本地快照」标注（不出现「暂无指数数据」） | 若仍显示「暂无指数数据」→ 检查快照文件与 72h 时效 |

盘中若触发信号，台账口径会在收盘后由 `update_signal_stats --daemon`（或手动）生成；调参草案链路已离线预演验证（2026-08-15）——低命中率（买入 h5 <50% 且 ≥8 方向样本）会输出 `INTRADAY_ENTRY_MIN_SCORE`/`INTRADAY_TAKE_PROFIT_PCT` 收紧草案并触发提醒，0 信号/样本不足时不发提醒；`--apply --yes` 写入 .env 并记回滚点，`--rollback` 可回退。

## 3. 收盘后验证（15:05-23:59）

```bash
# 1) 刷新一次产物，观察对齐标注与台账（此时非交易时段 + 仓库已含当日 → 对齐生效）
python3 scripts/intraday_watch_serve.py --once --interval 30 --signals 20 --review --out-dir data/watch 600519 300750 002594 002229

# 2) 大盘复盘（自动并入调参跟踪 + 数据源对齐）
python3 scripts/intraday_watch_serve.py --help >/dev/null  # 确保依赖正常
# 大盘复盘入口按项目既有方式触发（CLI/定时任务），完成后检查：
#    reports/market_review_20260817.md
```

收盘后检查清单：

| 检查项 | 期望 |
|:---|:---|
| 面板市场情绪标注 | 显示「统计：仓库对齐」（`stats_source=warehouse`） |
| 数据源健康台账 | `reports/data_source_health.md` 出现 08-17 行；状态应为 aligned 或 conflict（周末/补跑为 off_session，不算冲突）；页面含「大盘复盘命中回测」「开盘前预检」「信号统计与调参跟踪」小节（四合一运维页，收盘后跑 verify 自动刷新） |
| 报告「统计口径/数据核验」行 | 对齐生效时存在；宽度 Δ≥15pp 显示「异常已修正」 |
| 报告「📊 信号调参跟踪」段 | 台账含 `tuning_track.comparisons` 时自动并入（无历史基线则无此段） |
| market_stats 告警 | 仅可比交易日（仓库日期==当日）出现偏差 → 收到 `route_type=market_stats` 告警（宽度 Δ≥15pp 或涨跌停差符号相反）；周末/补跑不误报 |
| 推送健康摘要 | 大盘复盘推送尾部含 `🩺 数据源健康台账：…` 与 `🌅 开盘前预检：…` 两行（健康台账 + 当日早间预检，详见 `reports/data_source_health.md`——该页已含「开盘前预检」小节） | 无记录时对应摘要为空（首日运行属正常） |
| 命中回测刷新 | `python3 scripts/verify_market_review_hits.py --md reports/verify_market_review_hits.md --json data/market_review_hits_verify.json` → 08-11 转「已验证」（08-14 需 08-18 数据，周二）；报告顶部含「运维联动（数据源健康）」摘要（自动读 `data/market_stats_alignment_history.json`，一页看完数据源健康 + 命中回测）；检查「对齐验收」行：修复后一致性 ≥3/4。08-17 报告带对齐标注 + 指数行 → 按真实核验口径计入验收（`aligned_metric=real`，须含指数行）、验收升 4/5（已离线 dry-run 验证）；历史报告保持推演口径（当前 3/4 ✅）；报告日期在仓库之外（15:35 前跑/仓库未刷新）可安全运行——宽度/涨跌停判定自动跳过，仅成交额/指数核验，08-18 回跑后完整判定（2026-08-15 修复 `warehouse_day=None` 崩溃） |

## 4. 故障预案

| 现象 | 处置 |
|:---|:---|
| 面板全 error / 空标的 | 检查 `INTRADAY_WATCH_CODES` 与数据源；单标的失败不阻断，等下一轮 |
| 端口 8000 被占 | 停旧 http.server，或 serve 用 `--port 8001` 并在浏览器开对应端口 |
| 报告未含「统计口径」行 | 确认非交易时段 + 仓库含当日（`SELECT max(trade_date)`）；仓库未刷新则次日补齐后重跑 |
| market_stats 告警未收到 | 检查 `NotificationService` 渠道配置与 `NOTIFICATION_MARKET_STATS_CHANNELS`；日志搜 `action=send_market_stats_alert` |
| 信号回看报 `no such column: …turnover_cross` | 旧库未迁移；2026-08-15 已在 `src/storage.py` 增加幂等迁移 `_ensure_intraday_execution_signal_columns`，重启服务自动 `ALTER TABLE` 补列，无需手工改库 |
| 周末/实时源全挂时面板 `stats_source` 为空 | 2026-08-15 已修复：实时源全挂且非交易时段走仓库兜底（标注 `stats_source=warehouse`）；仓库也无数据时保持空 `{}` 并按缺数据降级，不误报 0 家上涨 |
| 分钟数据源全部失败（面板全是「数据不足」） | 属预期降级，不阻断面板；08-17 实测 eastmoney push2his 分钟接口间歇性 `RemoteDisconnected`（curl/http.client 可通、requests 偶发被断连，疑似按 IP 连接频率风控或代理链路抖动，非 UA 问题），pytdx/baostock 亦不可达时全部标的降级；检查代理/VPN 网络后重试，单轮失败下一轮自动重试；空 df 行已统一显示「数据不足/持有」不再留白 |
| 服务挂起/超时 | Ctrl-C 退出；单次产物可随时用 `--once` 重生成，不影响数据 |

## 5. 复盘记录

实测后记录：信号触发条数/类型、面板刷新延迟、对齐冲突是否发生（Δpp 值）、
数据源健康台账行（`reports/data_source_health.md`）、命中回测更新结果，
并按需反馈到 §10.x 文档。台账文件：`data/market_stats_alignment_history.json`。

### 2026-08-17（周一）盘中实测记录

- 预检：09:43 手动跑 `pre_market_check.py` 7/7 通过（仓库 08-14、盯盘池 4 只、端口空闲、信号表齐备、快照有效）；
  已用 `--json data/cache/pre_market_check_latest.json` 落盘，运维页「开盘前预检」小节显示 8 项检查 / 1 项警告（端口被盯盘服务占用，属预期）。
- 面板链路：HTTP 8000 服务 200（panel.html / latest.json / 根路径）；实时情绪 `stats_source=live`（涨跌比约 0.50-0.53 随盘刷新）；
  4 只标的现价正常；`--once` 与常驻 `--interval 30` 均正常落盘 latest.json + panel.html。
- 信号/复盘：当日 0 信号，`intraday_signal_review.py --days 1` 空复盘正常；面板「信号复盘」0 条后验对齐。
- 分钟数据：08-17 早盘 eastmoney push2his 分钟接口持续 `RemoteDisconnected`（间歇性、按连接频率风控疑似），
  pytdx 全部服务器不可达、baostock 无 1m 数据 → 全标的降级「数据不足」；面板/情绪/现价不受影响（单标的失败不阻断设计生效）。
- 打磨修复（本日合入）：pytdx 连接失败路径 socket 泄漏（ResourceWarning，长驻进程 FD 累积）已修复；
  空 df 面板行留白（pattern/action=null）已改为统一「数据不足/持有」；`_set_random_user_agent` 空操作已改为实际写入 efinance 请求头；
  `pre_market_check.py --json` 产物补 counts/need_alert/text 对齐运维页契约。相关测试 86 passed。
- 命中回测：`verify_market_review_hits.py` 已刷新（生成时间 08-17）；验收维持 3/4（推演口径）；
  后验需仓库数据：08-11/08-14 的 5d 判定均待 08-18 数据（周二回跑）；08-17 报告收盘生成后按真实核验口径计入（验收升 4/5）。
- 收盘待办（已完成，详见下节「收盘后验证记录」）：15:35 仓库刷新 → 生成 `reports/market_review_20260817.md` →
  检查 `data_source_health.md` 出现 08-17 行 → 重跑 verify 看「对齐验收」升 4/5；08-11/08-14 的 5d 后验需 08-18 数据（周二收盘后回跑转「已验证」）。

### 2026-08-17（周一）收盘后验证记录

- 仓库刷新：15:35 手动跑 `python3 scripts/build_daily_warehouse.py --incremental`（无调度进程，手动触发）；
  首轮因 Baostock 会话 socket 无超时被「中途停发」卡死（见下方修复），修复后 16:29 完整收尾：
  补拉 413 只非新鲜标的（0 失败）、K线 1,648,285 根、`max(trade_date)=2026-08-17`；08-17 无真实换手率缺口
  （仅 5 只停牌股 vol=0，换手率 0 为正确值）。
- 大盘复盘：`main.py --market-review --force-run --no-notify` 在仓库收尾后重跑（16:31 最终版）→ `reports/market_review_20260817.md`；
  含「统计口径 | 日线仓库对齐」标注与指数行（上证 3982.65 +1.41%，站上 3927 关键位）；盘面 82/100 看多、
  live 宽度 80.3% vs 仓库 81.2%（Δ -0.9pp，同源校验通过）。
- 数据源健康台账：`reports/data_source_health.md` 已出现 08-17 行（`✅ aligned | 80.3% | 81.2% | -0.9pp | +105 | +99 | 16:31`），
  runbook 验收标准 aligned/conflict 合格。
- 命中回测：`python3 scripts/verify_market_review_hits.py --md reports/verify_market_review_hits.md --json data/market_review_hits_verify.json`
  → 对齐验收升至 **4/5 ✅**（08-17 按真实核验口径 `aligned_metric=real` 计入，须含指数行；核验宽度 81.2%、涨停 100/跌停 1、成交额 2.32 万亿）；
  报告 5 份：一致 1 / 矛盾 4（历史推演口径）；08-17 后验判定「待验证」，08-11/08-14 的 5d 后验待 08-18 数据（周二收盘后回跑转「已验证」）。
- 降级记录（预期内，不影响链路验收）：SearXNG 实例全挂 → 报告无资讯检索；MongoDB localhost:27017 拒绝连接 →
  AI 选股管线超 60s 自动跳过、报告不含 AI 选股；台账/回测/仓库链路均正常（`record_stats_health records=1`）。
- 打磨修复（本日合入）：`build_daily_warehouse.py` Baostock 换手率覆盖真实死锁根因——`socketutil.default_socket`
  路径不存在（socket 实际在 `baostock.common.context.default_socket`），超时设置从未生效，会话中途停发时 recv 永久阻塞；
  现登录后对真实 socket 设 `settimeout(20)` + 内核 `SO_RCVTIMEO/SO_SNDTIMEO`（struct timeval），自愈重试；同时
  `missing_turn` 判定收敛为共享助手并排除停牌股（vol=0，换手率 0 非缺失），不再每轮强制重拉。
- 明日待办（08-18 周二）：收盘后重跑 verify → 08-11/08-14 的 5d 后验转「已验证」，并核对 08-17 的 1d/5d 判定。
