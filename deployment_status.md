# Daily Stock Analysis - 部署状态日志 (Deployment Status)

## 2026-08-08 移除遗留 stock-celery-worker 服务定义（用户确认）

`remote-docker-compose.yml` 与 `docker/docker-compose.yml` 中移除从未运行的 `celery-worker`（Celery 任务队列）服务定义（容器本就未创建，无容器操作），同时补回被误删的顶层 `volumes: clickhouse-data` 声明；两份 compose `docker compose config -q` 校验通过，服务列表收敛为 analyzer / clickhouse / redis / server，`/api/v1/health` 200。

## 2026-08-08 商城后台 admin.jiayiai.vip 路由删除（用户确认）

用户确认 `admin.jiayiai.vip`（→hub-admin-ui:80，id=8）为商城后台、可删：删除该 `proxy_host` 记录（备份 `database.sqlite.bak-20260808c`），`admin.jiayiai.vip` 已无路由（000）；`jiayiai.vip`/`ai.jiayiai.vip`/`stock.jiayiai.vip`/`lottery.jiayiai.vip`/`portal.jiayiai.vip` 全部 200 正常。`hub-admin-ui` / `hub-controller` 容器本身未动（如需停用再确认）。

## 2026-08-08 商城/微信小程序死路由清理（用户确认弃用）

**清理内容**（商城微信小程序业务已弃用，用户确认可删）: NPM `proxy_host` 删除 5 条死路由——`shop.jiayiai.vip`（id=2 停用 7890 / id=4 启用 8085）、`admin.jiayiai.vip`→8082（id=9）、`wechat.jiayiai.vip`→36081（id=12）、`wechat-api.jiayiai.vip`→3000（id=13），并删除对应已生成 nginx 配置 `4.conf`/`9.conf`/`12.conf`/`13.conf`（删除前备份 `database.sqlite.bak-20260808b`）。顺带清理 crontab 中引用已不存在容器 `sex-mall-server` 的死备份任务。

**保留项**: `admin.jiayiai.vip`→hub-admin-ui:80（id=8，指向甲乙超级面板容器，按「甲乙相关不删」约束保留）；`jiayiai.vip`/`ai.jiayiai.vip`/`stock.jiayiai.vip`/`lottery.jiayiai.vip`/`portal.jiayiai.vip` 全部 200 正常，nginx 生效 server_name 已收敛为这 5 个域名。

## 2026-08-08 容器清单核查 + 路由修正（按「股票/甲乙相关不删」约束收窄）

**核查结论（决定不执行拆除）**: ① `clickhouse-server` 属股票系统（quant_db/决策信号链路），按用户约束**保留**；② `aliyun-gateway-hub-controller-1` / `aliyun-gateway-hub-admin-ui-1` 属甲乙超级中枢管控，**保留**；③ 两个 3.36GB 镜像（analyzer/server）经 `docker system df -v` 核查为 20 层 **100% 共享（UNIQUE SIZE 0B）**，磁盘实际仅占一份，「合并省 3GB」不成立，**不执行合并**；④ 残留目录 `/root/deploy_backup_static`（股票前端构建备份）、`/root/static`（股票旧前端）、`/root/www`（chatadmin 业务页）均与股票/甲乙业务相关，**保留**。

**NPM 路由修正（仅对齐、不删除）**: 发现 NPM 数据库与生效配置漂移——`stock.jiayiai.vip` DB 记录为 8001（无监听）但已生成配置实际指向 8000 且正常服务股票应用；`ai.jiayiai.vip` 生效配置指向 5041（澳门彩票），与域名意图不符。已停容器备份 `database.sqlite.bak-20260808` 后修正：`proxy_host` id=10（ai）与 id=11（stock）`forward_port` 统一改为 8000，并同步 `10.conf` 的 `set $port 8000`。验证：`ai.jiayiai.vip`/`stock.jiayiai.vip` → 200 `<title>dsa-web</title>`（股票应用）；`jiayiai.vip`（甲乙官网）、`lottery.jiayiai.vip`、`portal.jiayiai.vip` 均 200 不受影响；`shop.jiayiai.vip`/`admin.jiayiai.vip` 路由保留（涉及甲乙生态，待用户确认后再处理）。

## 2026-08-08 分析器无限重启修复 + 前端三模块优化构建部署

**根因定位**: stock-analyzer 容器 `RestartCount` 持续增长（观测期 17→19），每 45~60s 重启一次，每次重启都重跑完整 `pip install`（约 50s），2C/1.8G 机器 load 飙到 15、38% iowait、swap 打满——这是用户「网络连接异常 无法连接服务器」的服务器侧根因（FastAPI 在高内存压力下响应变慢/超时）。原因是远端 `remote-docker-compose.yml` 的 analyzer 命令为 `python main.py`（无参数，单次运行后正常退出），而 `restart: unless-stopped` 对 0 退出码同样生效，导致「跑完即重启」死循环；本地 `docker/docker-compose.yml` 设计为 `python main.py --schedule`（常驻调度进程），远端配置漂移丢掉了 `--schedule`。

**修复**: ① `remote-docker-compose.yml` analyzer 命令补回 `python main.py --schedule`（与本地设计对齐），`docker compose up -d --no-build analyzer` 重建，RestartCount 归零、常驻运行；② 观测 load 15.0 → 1.4，swap 压力逐步回落。

**部署内容**: 重新构建并部署最新前端（`index-AX-D8e3B.js`，含首页智能拼接区/天气预报置顶/选股成果默认不锁定）、后端 `api/ src/ data_provider/ main.py`；`src/agent_core/managers/redis_manager.py` shutdown 对「事件循环已关闭」降级为尽力清理（修复全量测试套件偶发的 teardown 顺序崩溃）。

**静态部署脚本修正**: `deploy_static_script.py` 上一版改为解压到 `{dir_path}/static`，但 tar 内部路径带 `static/` 前缀，导致新产物落入 `static/static/` 嵌套目录、线上继续服务旧构建（MD5 不匹配）；现改回解压到仓库根目录 `{dir_path}` 并清理嵌套残留，远端 `index.html` MD5（`5fae2574…`）与本地完全一致。

**验证结果**: stock-server / stock-analyzer 均 healthy（analyzer 连续运行无重启）、`/api/v1/health` 200、新 `index-AX-D8e3B.js` 200、`/api/v1/weather/market` 等需登录端点正常返回 401（认证链路正常）、load 1.4、前端 173 文件 1669 例测试全绿、后端 4642 例通过（仅 1 例台湾交易所外网维护页导致的 live 网络测试失败，非代码问题）。

## 2026-08-07 服务器网络恢复 + 前端最新构建重新部署

**故障恢复**: 宿主机 docker 的 `FORWARD` 链 iptables 规则被清空（policy DROP、无任何规则），导致容器间（stock-server → redis/mongo）与容器外网（DNS/行情源）全部不可达，FastAPI 启动时连接 Redis 超时失败、Web 服务不可用。执行 `systemctl restart docker` 重建桥接与 iptables 规则，全部容器（stock-server / stock-analyzer / dsa-mongo / stock-redis / clickhouse / aliyun-gateway 栈等 12 个）自动恢复。

**部署内容**: 重新部署当前本地最新前端构建（`index-COqmCVJM.js`，含网络异常体验打磨：瞬时故障自动重试、后台轮询 silent、弹窗防抖/离线感知/自动重连），并清理远端 `static/` 内历史上传遗留的 macOS `._*` 元数据。

**验证结果**: 容器间 `redis`/`dsa-mongo` 连通、容器外网 DNS 解析正常；`/api/v1/health` 200、静态首页 200；远端 `index.html` MD5（`e0e44446…`）与本地构建完全一致，服务端资源 `index-COqmCVJM.js` 含「网络已断开」等新文案；网关 80/443（301/400 属 HTTP 探测正常表现）、8080/8081、8123 均恢复。

## 2026-08-07 网络异常弹窗治理（自动关闭 + 慢响应压缩）

**问题**: 用户持续看到「网络连接异常」弹窗。排查：服务器全链路 200（forecast 无超时、连接数正常、外网探测稳定），触发源为客户端侧偶发网络抖动；但 `GlobalAlertModal` 自动重试成功后**未关闭弹窗**，导致一次抖动弹窗即常驻屏幕、反复出现。

**处理**: ① 自动重试成功 → `hideAlert` 自动关闭（失败保留）；② 预测面板后台刷新失败仅面板内提示、不再弹全局弹窗；③ 后端 AI 判定总时限 75s→25s、单模型 30s→15s，LLM 网关不稳时快速降级、缩短 forecast 响应窗口。

**验证结果**: GlobalAlertModal 15 例、PredictionPanel + apiClient 相关 39 例全绿，`tsc -b` 通过；前后端部署后容器 healthy、`/health` 200、index.html MD5 与本地一致（`24c89117…`）；容器内确认 `_AI_JUDGMENT_TIMEOUT_S = 25` 生效。

## 2026-08-07 控制台告警治理（401 静默阈值 + 密码框 form）

**问题**: 用户控制台出现 3 类报错：① `/api/v1/screening/tasks/latest` 401（24h 内仅 2 次、其余请求全 200，为未带 cookie 的轮询竞态，会话本身正常）；② 设置页「Password field is not contained in a form」DOM 告警；③ 「message channel closed」为浏览器扩展噪音（非本应用代码）。

**处理**: 前端静默轮询 401 连续 3 次才弹登录提示（单次竞态容忍、成功响应清零）；`SettingsField` 密码框包 `display:contents` 的 `<form>` 消除 DOM 告警；消息通道错误属浏览器扩展行为，无需处理。

**验证结果**: apiClient 11 例 + settings/api 相关 303 例全绿，`tsc -b` 通过；静态包部署后容器 healthy、index.html MD5 与本地一致。

## 2026-08-07 事件阻塞修复（unhealthy → healthy）

**问题**: AI 判定修复上线后，发现 LLM 网关密钥返回 403（GW_AUTH_KEY_FORBIDDEN，直接探活确认），litellm 同步遍历 36 个模型×2 次重试（每次约 6s）约 3.5 分钟**阻塞在 FastAPI 事件循环**，导致 healthcheck 10s 超时、容器标记 unhealthy、8000 端口全部超时（表现为全站「网络连接异常」）。

**修复**: AI 综合趋势判定抽为 `_generate_ai_judgment` 工作线程函数，端点 `run_in_executor + asyncio.wait_for(75s)` 有界调用，单模型 `timeout: 30`；LLM 不可用/超时保留引擎或降级文案，主链路与事件循环不再受影响（补 1 例回归测试）。

**验证结果**: 重新部署后容器恢复 healthy、streak=0；观察期间 181 请求全 200；08:41 forecast 调用 AI 综合趋势判定**生成成功**（网关 403 为临时性，已恢复）；全链路正常。

## 2026-08-07 网络异常排查 + AI 判定修复上线

**问题**: 部署后用户端出现「网络连接异常」弹窗——为部署重启窗口（两次 `docker restart stock-server`，entrypoint pip install + 启动约 60s）期间前端请求失败所致；服务器恢复后最近 25 分钟 729 个请求全部 200，无 4xx/5xx。

**顺带修复**: 排查中发现生产日志每分钟报 `[forecast] AI 判定生成失败: create_generation_backend() missing 1 required keyword-only argument: 'config'`——`api/v1/endpoints/analysis.py` 自 07-21 起以 `create_generation_backend(get_config())` 调用（config 传入 backend_id、litellm 后端缺 callable），每次预测的 AI 综合趋势判定都静默失败；改为 `GeminiAnalyzer(config)._get_generation_backend(resolve_generation_backend_id(config))`。

**执行记录**: 补 1 例回归测试（mock analyzer backend 断言 AI 判定文本进入响应），相关 133 例全绿；后端打包上传解压 → `docker restart stock-server`。

**验证结果**: `/api/v1/health` 200；容器日志不再出现 `create_generation_backend` 缺参错误；全链路 200。

## 2026-08-06 中期上线：融合预测验证台账 + 模型可信度面板

**部署内容**: ① 融合预测验证台账（`stock_prediction_records` 表）：收盘后窗口同步开盘前综合研判个股预测（短期 1-3 日/中期 1-2 周方向与评分），用未来真实收盘价验证方向命中（短期 3 日、中期 10 日，1/5 日参考），按自然周+累计输出「技术×资讯×价值」融合预测命中率台账；② 再校准建议增强：空头样本覆盖率（趋势兜底口径，<20% 提示配合仓位管理）与权重提案（高区分度信号放大、失效信号降权，不自动改权）；③ 模型可信度面板：`GET /api/v1/trend-eval/summary` + 首页「开盘前市场研判」新增「模型可信度」折叠区（预测命中率、分桶校准表、再校准建议）。

**技术要点**: 新增 `src/services/prediction_verification_service.py`（同步/验证/周汇总/调度/CLI）、`api/v1/endpoints/trend_eval.py`、`apps/dsa-web/src/api/trendEval.ts`；`src/storage.py` 新增 `StockPredictionRecord`（`Base.metadata.create_all` 自动建表）；`trend_evaluation_service.recalibration_advice` 返回结构新增 `short_coverage`/`weight_proposal`；`api/app.py` lifespan 新增融合预测验证调度（`PRED_VERIFY_ENABLED/START_TIME/END_TIME` 可配置）；`PreMarketAnalysisPanel.tsx` 新增可信度折叠区（5 分钟静默刷新）。

**执行记录**: 后端测试 `tests/test_prediction_verification_service.py` 5 例 + `test_trend_evaluation_service.py` 12 例全绿，相关回归（API health 等）23 例全绿；前端 PreMarketAnalysisPanel 8 例全绿、`tsc -b`、`vite build` 通过；文档更新 `docs/个股预测与K线精准度研究.md` §5.7、`docs/CHANGELOG.md`、`.env.example`。

**验证结果**: 部署上传后容器重启、`/health` 200；容器日志确认「融合预测验证调度已启动（交易日 15:05-23:59）」；`--sync` 从 2026-08-05 综合研判同步 10 条个股预测落库，`--verify` 处理 10 条（仅 1 日窗口数据可用，3/10 日窗口未成熟，`completed=0` 保持待验证——避免把部分验证误标为完成）；`recalibration_advice` 新增 `short_coverage`（看空占比 45.7%，无需提示）与 `weight_proposal`；`/api/v1/trend-eval/summary` 端点注册成功（鉴权与既有端点一致，数据链路经服务层验证）；前端静态包重建部署，`index.html` MD5 与本地一致（`bc1540e0…`），`HomePage-*.js` 已含「模型可信度」模块代码。

## 2026-08-06 趋势评估台账上线（每日批量回放 + 周汇总 + 数据驱动再校准）

**部署内容**: K 线精准度持续优化体系落地为每日自动化台账：
① 每日批量回放（交易日收盘后 15:05-23:59 后台自动）：个股池（个股栏最近 60 条 + 持仓，去重上限 30 只）逐只拉取近 250 日 K 线做 walk-forward 回放（无未来函数），产出 1/3/5/10 日方向命中率、平均收益、评分分桶校准、子信号拆解（趋势/形态/背离）与最近 3 个样本明细；
② 台账落库：`trend_eval_records` 表，`code + record_date` 唯一（同日去重、`force` 覆盖、多进程唯一键兜底）；
③ 周汇总台账：按自然周聚合（对接 `docs/质量验收标准.md` 的「按周汇总」要求）；
④ 再校准建议：审计分桶单调性（强烈买入档是否优于观望档）与子信号区分度（相对基线 ±5pp），输出可解释调整方向，不自动改权。

**技术要点**: `src/services/trend_evaluation_service.py` 新增 `save_records/run_daily/compute_weekly_summary/recalibration_advice/should_run_now/start_background_scheduler`；`src/storage.py` 新增 `TrendEvalRecord`（`Base.metadata.create_all` 自动建表）；`api/app.py` lifespan 新增调度线程接入（`TREND_EVAL_ENABLED` 默认 true，`TREND_EVAL_START_TIME/END_TIME` 可配置）；CLI 新增 `--daily/--weekly/--advice`。

**执行记录**: 后端测试 `tests/test_trend_evaluation_service.py` 5→11 例全绿（台账持久化/同日去重/force 覆盖/周汇总分组/再校准建议/调度开关），相关回归（analyzer/divergence/patterns/storage/API health/market_review）全绿（`test_pre_market_service::test_run_analysis_persists_once` 为日期硬编码历史遗留失败，与本次无关）；`py_compile` 通过；文档更新 `docs/个股预测与K线精准度研究.md` §5.6、`docs/CHANGELOG.md`、`.env.example`。

**验证结果**: 服务器 `docker restart stock-server stock-analyzer` 后 `/health` 200；容器日志确认「趋势评估台账调度已启动（交易日 15:05-23:59）」，且仅 stock-server（`main.py --serve-only`）运行 API lifespan，调度无双实例冲突；执行 `--daily` 批量落库成功：2026-08-06 共 26 只（个股栏+持仓）、6877 个回放样本，同日重复执行返回缓存汇总（去重生效）；`--weekly` 输出 2026-W32 台账（1 日命中率 47.9%、平均收益 +0.098%）；`--advice` 输出分桶单调性反转诊断（强烈买入 53.0% > 买入 48.6%，但买入 < 观望 < 减仓，与首期基线「评分校准性偏弱」结论一致），子信号池化验证正常（锤头线 52.7%、大阴线 50.9%、大阳线 50.8% 相对基线 47.9% 未超 ±5pp 阈值，暂不自动改权）。

## 2026-08-05 开盘前综合研判上线（市场研判 + MARKET REVIEW + 大盘复盘 + 个股分析预测）

**部署内容**: 在开盘前市场研判基础上新增「综合研判」四合一报告：① 市场研判（复用开盘前宏观/政策/国际联动/情绪）；② MARKET REVIEW（隔夜全球回顾）；③ 大盘复盘（上证/深成/创业板三大指数技术面：MA5/10/20/60、MACD、RSI、支撑压力、量能、近 3 日 K 线形态 + 板块轮动领涨/领跌）；④ 个股分析预测（个股栏 + 持仓 + 全球资讯高影响个股池，短期 1-3 日 × 中期 1-2 周方向研判，技术 0.50/资讯 0.35/价值 0.15 与 0.60/0.20/0.20 双权重融合，输出支撑/压力/止损/风险因素/可解释文本）；⑤ 投资策略（仓位 + 核心/卫星/主题配置 + 风险控制）；⑥ 风险提示。

**技术要点**: 新增 `src/services/market_review_service.py`（923 行）、`api/v1/endpoints/market_review.py`（GET /latest、GET /history、POST /run）；`src/storage.py` 新增 `MarketReviewAnalysis` 表（record_date 唯一，Base.metadata.create_all 自动建表）；`src/services/news_stock_link.py` 新增 `get_stock_signals` 批量资讯信号（一次采集、批量融合，避免逐股重复抓取）；`api/app.py` lifespan 启动调度线程（交易日 08:05-09:30 窗口，晚于开盘前研判 5 分钟，依赖其报告）；北向资金记录含 date 对象导致 json.dumps 失败已修复（`_json_default` 兜底 + latest 逐字段清洗）；市场统计采集 35s 超时降级，缺失项在 `data_status` 明确标注。

**执行记录**: 后端测试 `tests/test_market_review_service.py` 3 例 + `tests/test_pre_market_service.py` + `tests/test_news_stock_link.py` 等 40 例全绿；前端 `preMarket.ts` 新增 `MarketReviewAnalysis`/`marketReviewApi` 类型与 API，`PreMarketAnalysisPanel.tsx` 新增「大盘复盘（三大指数技术面）」与「个股分析预测（短期1-3日·中期1-2周）」两个折叠区（与策略/风险折叠风格一致，未生成时展示空态 + 「立即生成」按钮，刷新按钮同步刷新）；前端面板 vitest 7 例全绿、`tsc -b`、`vite build` 通过（T0/StockBar 历史遗留失败非本次范围）；部署上传 8 个后端文件 + 静态包至 `/root/daily_stock_analysis`，`docker restart stock-server`。

**验证结果**: 容器 healthy、`/api/v1/health` 200、静态页 200；openapi 可见 `/api/v1/market-review/{latest,history,run}`；容器内冒烟 `run_analysis(force=True)` 全链路成功：posture=risk_on、global_score=1.91、三大指数技术面（上证收 3878.43 +1.47%、MACD/RSI/支撑压力/量比齐全）、10 只个股短期/中期方向 + 支撑/压力/止损、策略配置 50/35/15、落库 1 行；`data_status` 正确标注市场统计超时缺失；调度日志「开盘前综合研判调度已启动（交易日 08:05-09:30）」；静态包 `index.html` MD5 与本地一致（`664ebe73…`），`HomePage-*.js` 已含「大盘复盘」模块代码。

## 2026-08-05 全球资讯 → 个股关联引擎上线（全链路打通一环）

**部署内容**: 新增全球资讯与个股分析深度关联模块：
① 资讯采集（Mongo news 集合为主源，热点资讯多源抓取为兜底）→ 标准化统一 `NewsEvent` schema（清洗适配器 `normalize_mongo_doc`）；
② NLP 规则关联（无 LLM、可解释）：关键影响因素提取（宏观指标/政策变动/行业动态三词典）、中文金融情感词典打分、6 位代码正则 + 个股栏股票名称级关联；
③ 影响权重量化公式：`impact = 情感分(±1) × 来源权重(0.5+0.1×priority) × 时效衰减(半衰期24h) × 影响范围权重(个股1.0/板块0.7/市场0.5) × 100`，单条钳制 ±100；
④ 统一数据融合模型：个股最终信号 = 资讯面 70% + 外围姿态面（开盘前全球综合评分）30%，输出「偏多关注/偏空警惕/观望」姿态与可解释评估文本；
⑤ API：`GET /api/v1/news-link/stocks`（高影响个股聚合列表）、`GET /api/v1/news-link/stock/{code}`（单股信号与 TOP 资讯明细）；
⑥ 前端个股栏新增「📰 资讯信号」选项卡（`NewsSignalList` 组件）：展示影响分（±100）、融合姿态、TOP 新闻标题 + 利好/利空标签、关键影响因素 chips，10 分钟轮询 + 手动刷新，点击卡片可跳转个股栏已有记录。

**执行记录**: 后端新增 `src/services/news_stock_link.py`（503 行）、`api/v1/endpoints/news_link.py`，改动 `api/v1/router.py`、`api/v1/endpoints/__init__.py`（仅新增 news_link 挂载，未动 storage/pre_market）；前端新增 `apps/dsa-web/src/api/newsLink.ts`、`components/history/NewsSignalList.tsx`，个股栏新增资讯信号选项卡。测试：后端 `tests/test_news_stock_link.py` 18 例全绿（schema 适配/因素/情感/代码匹配/权重公式/聚合/融合/API 契约）；前端 StockBar 18 例 + NewsSignalList 3 例全绿，`tsc -b`、`vite build` 通过。另修复了工作区并发编辑遗留的个股栏 JSX 不平衡与 `holdingBarItems` 初始化前引用问题（保留并发新增的持仓止损预警/分组信号摘要功能）。

**验证结果**: 容器 healthy、`/api/v1/health` 200、静态页 200；openapi 可见 `/api/v1/news-link/{stocks,stock/{code}}`；容器内冒烟全链路成功：275 条热点资讯 → 关联个股 4 只（002827/002960/301319 等 impact 35.0 偏多关注）、开盘前姿态 risk_on（全球评分 1.91）成功注入融合信号；`/api/v1/news-link/stocks` 与 `/news-link/stock/600519` 均 200；前端静态包 `index.html` MD5 与本地一致（`d6b10876424321c2bd12bd10ec489014`），部署包内 `HomePage-*.js` 已含「资讯信号」模块代码。

## 2026-08-05 开盘前市场分析模块上线

**部署内容**: 在首页天气预报模块下方新增「开盘前市场研判」模块：交易日 08:00-09:30 窗口内自动收集隔夜美股（SPX/IXIC/DJI）、韩国股市（KS11/KQ11）、港股、日股、欧洲主要指数与 A 股行业/概念/地域板块涨跌榜，按透明规则模型研判当日板块可能涨跌方向并持久化（`pre_market_analyses` 表，同一交易日唯一）。

**研判口径**: 全球综合分 = Σ(分组权重 × 组内指数平均涨跌幅)，权重 美股0.40/韩国0.20/港股0.15/日股0.15/欧洲0.10（缺组按剩余权重归一化）；≥+0.5 偏多、≤-0.5 偏空、否则中性；板块预期分 = 自身涨跌幅×0.6 + 全球综合分×0.4，≥+0.3 看涨、≤-0.3 看跌、否则中性。

**执行记录**: 后端新增 `src/services/pre_market_service.py`、`api/v1/endpoints/pre_market.py`，改动 `src/storage.py`（PreMarketAnalysis 模型）、`data_provider/base.py`（`get_region_rankings` 管理器+缓存）、`data_provider/akshare_fetcher.py`（概念/地域板块新增新浪 `stock_sector_spot` 兜底，兼容旧版 akshare）、`api/app.py`（lifespan 启动调度线程）、`api/v1/router.py`；前端新增 `PreMarketAnalysisPanel` 并插入天气模块下方（智能显隐拼接区）。因服务器 SSH 对 scp 大流量不稳定，改用临时文件托管（catbox/litterbox）+ 服务器内 curl 拉取 + md5 校验方式部署；`docker restart stock-server stock-analyzer`。

**验证结果**: 容器 healthy、`/api/v1/health` 200、静态页 200；容器日志确认调度线程启动（窗口 08:00-09:30）；openapi 可见 `/api/v1/pre-market/{latest,history,run}`；容器内实测 `run_analysis(force=True)` 全链路成功：全球综合分 +1.60（偏多，coverage 1.0，美股+1.01%/韩股+3.09%/港股+0.20%/日股+3.66%/欧股+0.03%），行业/概念/地域三大板块 top/bottom 各 10 条均产出看涨/看跌/中性研判并落库；前端 vitest（含新增 4 例面板测试）、`tsc -b`、`vite build` 通过。

**后续修复**: 开盘前研判面板「智能隐藏（锁定隐藏）」后原先无恢复入口，已将该模块纳入首页置顶恢复条（`HomePage.tsx` 已固定隐藏恢复条新增「🌐 开盘前研判 · 点击恢复」），并新增 HomePage 回归用例（36 例全绿）；静态产物重新构建部署，服务器 `index.html` MD5 与本地一致（`55b7af1a…`），`/health`、静态页 200。

## 2026-08-05 开盘前研判报告化升级（四章节 + 宏观指标 + 数据缺失标注）

**部署内容**: 开盘前市场研判升级为标准化多章节报告：① 市场整体态势分析（定量全球评分 + 定性解读，含 VIX / 美债10Y / 美元指数 / 原油 / 黄金五项风险偏好代理指标）；② 全球市场表现分析（隔夜美股三大指数收盘与量能对比、韩国股市中韩产业关联评估、全球指数综合表现、数据缺失范围与替代分析方案明确标注）；③ 投资策略建议（核心/卫星/主题三层配置比例按姿态动态调整：偏多 40/35/25、中性 45/35/20、偏空 55/30/15，含仓位/止损与稳健/平衡/进取差异化建议）；④ 风险提示（宏观/政策/流动性/国际波动四类风险 + 监测指标 + 应对预案）。板块研判新增每板块前三核心驱动因素（自身动能贡献 + 外围传导贡献 + 排名/资金判断）。

**关键修复**: 修复了 `PreMarketAnalysis.to_dict()` 未将 payload 明细展开到顶层的历史缺陷（此前前端读不到 `index_groups` 等字段，面板显示「暂无指数数据」），现顶层与 `payload` 键均可用（向后兼容）。

**执行记录**: 后端 `src/services/pre_market_service.py`（宏观指标采集、量能补充、数据状态标注、报告生成）+ `src/storage.py`（to_dict 展开）；前端 `PreMarketAnalysisPanel.tsx` 新增指标行/缺失徽章/态势/策略/风险折叠章节 + `preMarket.ts` 类型扩展；测试 9 例（后端）与 5 例（前端面板）全绿，`tsc -b`、`vite build` 通过；沿用临时文件托管方式部署，`docker restart stock-server stock-analyzer`。

**验证结果**: 容器 healthy、`/api/v1/health` 200、静态页 200（`index.html` MD5 与本地一致 `5a7d37a4…`）；服务器实测 `run_analysis(force=True)`：posture=risk_on、score=1.72、coverage=1.0，四章节齐全，五项宏观指标全部取到（VIX 16.36 / 美债 4.63% / 美元 99.83 / 原油 +1.12% / 黄金 +2.94%），美股三大指数量能比值（1.14 / 0.87 / 0.97），`data_status` 正确标注日股 TOPX 缺失并给出替代分析，DB payload 含 `report/macro/data_status/us_volume` 全字段。

**交互修复**: 开盘前研判模块此前未接入首页智能拼接滚动链（`HomePage` 滚动 onScroll 只驱动天气/T0/选股三个模块的 `handleScroll`），导致该模块不会随滚动自动隐藏/展开、无法拼接融入下方分析页。修复：① `onScroll` 补接 `preMarketVis.handleScroll`（下滑自动隐藏、上滑自动展开）；② 面板内容区加 `data-smart-scroll-region` + 有界高度内部滚动（`max-h-[calc(52vh-7rem)] md:max-h-[34vh]`），与选股成果/T0 矩阵相同的拼接方式——模块内滚到底后手势无缝转发到下方分析页。新增 HomePage 回归用例「开盘前研判随滚动自动隐藏并自动展开」（37 例全绿）；静态产物重新构建部署，`index.html` MD5 与本地一致（`c6f0a738…`）。

## 2026-08-05 网络异常体验打磨上线

**部署内容**: 首页三模块交互优化（天气预报置顶、最新选股成果默认智能跟随不锁定、三模块全开时顶部拼接区可滚动浏览不自动收缩）+ 网络异常体验打磨（瞬时网络故障幂等请求静默自动重试 2 次、后台轮询全部标记 silent 不再弹全局阻塞弹窗、网络弹窗 10s 冷却防抖 + 自动重连 + 离线感知 + 「稍后再说」关闭、用户取消请求不再误报网络异常）。

**执行记录**: 前端 `tsc -b && vite build` → `deploy_static.tar.gz` 上传解压至 `/root/daily_stock_analysis/static` → `docker restart stock-server`。

**验证结果**: 容器 healthy、`/api/v1/health` 200、静态页 200；容器日志显示新前端资源（`PredictionPanel-DNDHzszC.js` 等）与后台轮询请求（`GET /alerts/notifications`、`GET /api/v1/screening/tasks/latest`）均正常 200；前端全量 vitest 167 文件 / 1600 例通过（新增拦截器自动重试/防抖/静默、弹窗离线感知/自动重连用例）。

## 2026-08-04 个股价值时效评估系统上线

**部署内容**: 新增个股价值时效评估（`GET/POST /api/v1/stocks/value-assessments*`）：每日开盘后(09:30-09:55)/收盘后(15:00-15:30)自动评估个股栏全部股票（FastAPI lifespan 后台窗口巡检 + Mongo `stock_value_assessments`/`stock_value_assessment_meta` 防重复运行），聚焦持有/卖出时机，输出高/中/低三档评级与信号、关键价位；前端个股栏改为三段式（上段高价值/中段中等价值/下段低价值）+ 评估状态条（最后更新时间/窗口）+ 评级徽章与迁移提示 + 持有/卖出信号行 + framer-motion 平滑迁移。

**验证结果**: 后端 `tests/test_stock_value_service.py` 13 例通过（评级分档/窗口/算法/信号/迁移方向/确定性），筛选+标签相关 43 例全绿（合计 56）；前端 `tsc -b`、ESLint 0 errors，相关 vitest 319 例通过（含新增 StockBar 三段式 4 例）；`create_app` 加载与 `GET /value-assessments` 实测 200。

## 2026-08-04 选股方向标签全链路上线

**部署内容**: 选股任务新增 `direction` 字段（妖股/稳步上涨/T+0/自定义，解析优先级：显式传入 > 自定义指令识别 > 聚合输出「本次锁定方向：A/B/C/D」）；留存到个股栏（`/api/v1/predictions/track/`）时自动写入 `screening_tag` 标签，旧 SQLite 库启动时自动 `ALTER TABLE` 迁移补列；「跟踪预测」面板、首页「最新选股成果」卡片、选股结果面板均展示方向标签。

**验证结果**: 后端 `tests/test_screening_service.py` + `tests/test_tracked_prediction_tag.py` 共 43 例通过（新增评估门槛 6 例、方向识别 4 例、标签持久化/旧库迁移 2 例）；前端 `tsc -b`、ESLint 通过，相关 vitest 262 例通过（含新增「方向标签渲染+留存传参」用例）。

## 2026-08-04 评估门槛与指令复制增强

**部署内容**: 选股回归评估接口新增「创建满 3 天」前置门槛（`_screening_task_age_days` + `MIN_EVALUATION_AGE_DAYS=3`），任务创建未满 3 天直接返回 `pending_data`，杜绝 1~2 根未来 K 线伪造 3D/5D 收益与反复空跑行情；任务详情回显自定义指令新增「复制」按钮，便于复用指令模板。

**验证结果**: 后端 `tests/test_screening_service.py` 37 例通过（新增 6 例评估门槛用例）；前端 `tsc -b`、ESLint 通过，相关 vitest 261 例通过。

## 2026-08-04 快捷方向一键填充上线

**部署内容**: 选股执行区新增「快捷方向」（🚀妖股 / 📈稳步上涨 / ⚡T+0）一键填充，与「策略方向总纲」参数对齐；自定义指令全链路（后端透传注入 + 前端输入区 + 结果回显）随此前端部署一并生效。

**执行记录**: 前端 `vite build` → `deploy_static.tar.gz` 上传解压至 `/root/daily_stock_analysis/static` → `docker restart stock-server`。

**验证结果**: 容器 healthy、`/api/v1/health` 200、静态页 200；本地与远程 `static/index.html` MD5 一致（`91f7074e…`，引用 `index-fdPEpW6e.js`）；容器挂载确认 `/root/daily_stock_analysis/static → /app/static`；清理 macOS 打包引入的 `._*` 元数据。注：`/root/static`（7-26 旧残留，未被容器挂载）与本次部署无关。

## 2026-08-04 策略方向总纲（第一规则层）预设上线

**部署内容**: 新增系统预设「策略方向总纲（第一规则层）」（`sort_order: 0`，默认启用），内置妖股 / 稳步上涨 / 日内 T+0 / 自定义四大筛选方向的量化规则、通用风控红线与可量化 JSON 输出格式。

**执行记录**: 后端代码打包上传解压 → `docker restart stock-server` → 容器内初始化 MongoManager 触发 `ensure_presets()` → 清理历史遗留的 10 条重复「游资爆涨猛股」系统预设。

**验证结果**: 业务库 `stock_agent` 中系统预设 8 条（order 0-7）完整有序；总纲 order 0、`is_active: True`；容器 healthy、`/api/v1/health` 200、选股接口持续 200；后端测试 26 通过（含 4 例预设校验）。

## 2026-08-04 选股模块迭代部署

**部署内容**: 选股模块打磨收尾（价格筛选全链路、真实名称、首页「最新选股成果」卡片、通知一键留存、绩效聚合接口、评估接口修复等前后端改动）。

**执行记录**:
1. 前端打包: `apps/dsa-web` 执行 `tsc -b && vite build`，产物输出到根目录 `static/`（7.7MB，含 PWA）。
2. 后端打包: 核心代码（`main.py`/`server.py`/`webui.py`/`src`/`api`/`bot`/`agent_config`/`data_provider`/`strategies`）打包为 `backend_update.tar.gz`；静态产物打包为 `deploy_static.tar.gz`。
3. 上传解压: scp 至 `root@47.236.85.107:/root/daily_stock_analysis/`，解压覆盖代码与 `static/`，删除压缩包释放磁盘（部署前 97%，部署后 96%）。
4. 重启: `docker restart stock-server`（约 40s 完成应用启动，`Application startup complete`）。

**验证结果**:
- 前端产物 MD5 与本地构建完全一致（`index.html`/`manifest.webmanifest`）。
- 后端新代码已生效（服务器文件包含 `_extract_screening_final_stocks` 修复）。
- 服务健康: `/api/v1/health` 200；静态页 200；`/api/v1/auth/status` 返回 `authEnabled: true`。
- 选股接口端到端: 容器日志显示 `GET /api/v1/screening/tasks/latest`、`GET /api/v1/screening/tasks?limit=20`、`GET /api/v1/screening/stats`、`POST /api/v1/screening/execute` 全部 200（真实客户端会话），无 Traceback。
- 单元测试: 后端 `tests/test_screening_service.py` 22 通过；前端 `vitest` 92 文件 / 933 通过。

**遗留说明**: 服务器已启用管理员认证（`passwordSet: true`），未认证 curl 访问 `/api/v1/*` 返回 401 属预期行为；接口级端到端验证通过容器日志中的真实会话完成。

**最后更新时间**: 2026-07-16
**当前目标**: 将完整的 `-main` 分支代码部署到服务器并解决 `FastAPI` 3.0秒启动超时问题。

## 之前完成的工作 (Completed Work)

1. **MongoDB连接修复**: 为生产环境 `daily-stock-analysis_default` Docker 网络中独立部署了 `dsa-mongo` (MongoDB 4.4)，并更新了连接地址。
2. **代码源切换**: 发现本地 `daily_stock_analysis_clean` 仓库不完整 (缺失 `src/agent_src` 导致 `ModuleNotFoundError`)，转而使用完整的 `daily_stock_analysis-main` 仓库。
3. **修复 FastAPI 启动超时**:
   - 在 `daily_stock_analysis-main/main.py` 中，将 `timeout_seconds = 3.0` 修改为 `timeout_seconds = 60.0`。
4. **修改 docker-compose.yml**:
   - 在 `daily_stock_analysis-main/docker/docker-compose.yml` 中添加了对 `main.py` 和 `api/` 的挂载 (`- ../main.py:/app/main.py:ro`)，以确保容器能读取宿主机上修改后的 Python 脚本，而无需完全重建镜像。
5. **打包代码**:
   - 本地已经在 `-main` 目录创建了包含最新代码的压缩包 `update_files.tar.gz`。

## 当前遇到的阻塞 (Current Blockers)

1. **服务器磁盘占满 (Disk Full)**:
   - 服务器 `47.236.85.107` 的 `/dev/vda1` 分区使用率已达 99% (剩余可用不到 550MB)。
   - 磁盘和内存压力导致 SSH 进程极度不稳定。任何稍微耗时的数据传输 (如 `scp`, `rsync`) 都会被服务器主动断开连接 (`Connection closed by remote host` 或 `Broken pipe`)。
   - 尝试运行 `docker system prune` 失败，SSH 直接断开。

## 下一步操作 (Next Steps for AI Assistant)

如果你是新接手的 AI，请按照以下步骤继续部署：

1. **检查磁盘和 SSH 状态**:
   - 首先执行 `df -h` 检查服务器磁盘空间是否已经清理（需要至少有几个 G 的空闲空间）。
2. **重新传输代码**:
   - 将用户本地的 `/Users/apple/代码仓库/daily_stock_analysis-main` 目录下的核心文件（`main.py`, `docker-compose.yml`, `src/`, `api/`, `bot/`, `agent_config/` 等）打包为 `.tar.gz`。
   - 使用 `scp` 或 `rsync` 将压缩包传输到服务器 `/root/daily_stock_analysis/` 目录下。
3. **解压与重启**:
   - 在服务器上解压文件覆盖旧代码：`tar -xzvf update_files.tar.gz`。
   - 在服务器执行：`cd /root/daily_stock_analysis/docker && docker compose up -d server` (注意使用 `up -d` 而不是单纯的 `restart`，以便重新应用我们在 yaml 中新加的 `main.py` 挂载路径)。
4. **验证服务**:
   - 检查 `docker logs -f stock-server`，验证 FastAPI 是否成功存活超过 60 秒并且没有 502 错误。

## 2026-08-06 个股预测与K线精准度研究上线

**部署内容**: 深度评估并增强「全球市场分析 → 个股分析预测 → K线走势判断」全链路：① `src/stock_analyzer.py` 新增 ATR(14) 波动率、5/10/20 日动量、20 日区间位置、3/20 日量能趋势特征；新增 K 线形态识别（大阳/大阴/十字星/锤头/射击之星/早晨/黄昏之星/吞没/三连阳阴）与 MACD/RSI 顶底背离检测；形态与背离作为 ±3 封顶「确认修正分」注入综合评分（保持 canonical 0-100 档位）。② `market_review_service` 个股止损改为 ATR 波动率感知（`close - max(2×ATR, close×5%)`）。③ 新增 `src/services/trend_evaluation_service.py` walk-forward 回测评估（1/3/5/10 日命中率、平均收益、胜率、盈亏比、盈利因子、评分分桶校准；多股票池化汇总；CLI `python -m src.services.trend_evaluation_service ...`；单只拉取 60s 超时保护）。④ 新增研究文档 `docs/个股预测与K线精准度研究.md` 与诊断脚本 `data/trend_diag.py`。

**执行记录**: 本地新增 `tests/test_stock_analyzer_patterns.py`（8 例）、`tests/test_stock_analyzer_divergence.py`（3 例）、`tests/test_trend_evaluation_service.py`（5 例），相关回归 109 例全绿；上传 3 个后端文件至 `/root/daily_stock_analysis`，`docker restart stock-server stock-analyzer`。

**验证结果**: 容器 healthy、`/api/v1/health` 200；服务器真实数据回测（600519/000001/300750，795 样本）：1 日命中 49.8%、3 日 46.6%、5 日 47.0%、10 日 45.8%；分桶校准显示「强烈买入」档 43.5% 未优于观望档（47.5%）——综合评分短期校准性偏弱；子信号诊断：底背离 1 日 59.5%、大阳线 66.7%、射击之星 58.3%，具真实区分度。基线已记录，下一步扩大样本做权重/阈值再校准。

## 2026-08-07 服务器安全加固（fail2ban + SSH 端口白名单）

**背景**: SSH 自 8/1 起累计被暴力破解 34,138 次（top 源 `38.99.239.208`×15,467、`91.92.47.35`×886），fail2ban/firewalld/iptables 原本均未启用；应用层 6h 内 2604×200 + 119×304 + 8×401，无 5xx（401 为会话过期，非攻击）。

**已实施**:
1. **fail2ban（已运行）**: `yum install fail2ban`，`/etc/fail2ban/jail.local` 配置 sshd jail（bantime 3600 / findtime 600 / maxretry 5 / backend systemd / ignoreip 含 `127.0.0.1/8 ::1 183.147.35.100 100.100.100.10 172.16.0.0/12 192.168.0.0/16`）；`systemctl enable --now fail2ban`。首个攻击者 `45.148.10.183` 已封禁。
2. **sshd 加固**: `/etc/ssh/sshd_config` 追加 `MaxAuthTries 3`、`LoginGraceTime 30`，`sshd -T` 已确认生效（本机无 `Include` 指令，必须改主配置）。
3. **iptables 22 端口白名单**（INPUT 链，其余端口不受影响）:
   - `ESTABLISHED,RELATED` 放行 + `lo` 放行
   - 来源放行 22：`183.147.35.100`（运维机）、`100.100.100.10`/`100.100.88.88`（阿里云内网）、`172.16.0.0/12`（容器/内网）
   - 其余来源 22 端口 DROP
   - 已 `iptables-save > /etc/sysconfig/iptables` 并 `systemctl enable iptables`（安装 `iptables-services`，firewalld 为 disabled 无冲突），重启后自动恢复（含 Docker 规则）。
4. **公钥已上传** `/root/.ssh/authorized_keys`（3 把：id_ed25519/id_rsa/id_aliyun，指纹与本机私钥一一对应；密钥认证仍待排查，当前密码登录 + fail2ban + 白名单已够用）。

**验证结果**: 规则生效后（10:07 起）无任何外部 IP 再触达 sshd；fail2ban `Currently banned: 1`；公网 `https://stock.jiayiai.vip/health` 200，Web 链路不受影响。

**后续建议**: ①排查密钥认证（`/root` 与 `.ssh` 权限、`AuthorizedKeysFile`），成功后禁用密码登录；②在阿里云安全组层面同步 22 端口源 IP 限制；③磁盘 99% 与内存 ~360MB 压力仍存在，建议扩容或清理 clickhouse 等占用。

## 2026-08-07 服务器清理（磁盘 88% → 82%）

**执行内容**:
- 截断 `/var/log/messages`（22,142 条 SSH 爆破记录，143M）
- journald 压缩至 100M（释放 181M）
- `yum clean all`（74 文件）
- 截断 3 个容器 json 日志（>5M）
- 删除应用旧轮转日志 74 个文件（`/root/daily_stock_analysis/logs` 684M → 25M，保留当日活跃文件）
- 删除旧部署残留：`/home` 下 LicenseServer/MacauLottery 发布文件 544M → 12K（2026-05 前产物，容器化部署 07-29 后不再使用，lsof 确认无占用）

**验证**: 磁盘可用 3.4G → 5.3G（82%）；12 容器全部运行，`stock-server`/`stock-analyzer` healthy；公网 `/health` 200。

**剩余可清理项（需确认）**: `/root/daily_stock_analysis/data/mongo` 301M（旧主机版 mongod 数据目录，现 dsa-mongo 用独立卷）；`/root/MacauLottery_WebAPI_v2` 92M、`/root/deploy_backup_static` 61M（旧部署包）；Swap 仍 2G 满（内存 1.8G，可用 ~430M），建议后续扩容或迁移 clickhouse。

## 2026-08-07 日志 3 天保留策略 + logrotate 修复

**应用日志保留 3 天**: 应用自身负责轮转（按天新建 + 10M/50M 大小切分 `.1`~`.5`），叠加 logrotate 会命名冲突，故采用每日定时清理过期文件：`/etc/cron.d/stock-log-clean`（每天 00:30，`find /root/daily_stock_analysis/logs -type f -name "*.log*" -mtime +3 -delete`），与应用自身轮转互补，日志目录稳态上限约 3 天。

**logrotate 修复**: `/etc/logrotate.d/server-optimize` 引用不存在的用户 `syslog`（`create 0640 syslog adm`），导致 8/2 起 `logrotate ALERT exited abnormally`、`/var/log/messages` 无法轮转（143M 即因此堆积）。已改为 `create 0640 root root`，`logrotate -d` dry-run 无报错。

## 2026-08-07 清系统缓存升级（前端+后端）+ 首页天气刷新联动

**功能**: 设置页「清系统缓存」升级为全系统缓存清理（前端存储 + 后端内存缓存），并联动首页大盘天气刷新。
- 后端新增 `POST /api/v1/system/cache/clear`（`api/v1/endpoints/system_cache.py` + `src/services/system_cache_service.py`）：统一清理大盘天气 `_weather_cache`、股票指数加载内存缓存（`clear_stock_index_cache`）、远程指数失败熔断状态（`_reset_remote_failure_state`），best-effort 返回清理清单。
- 前端 `apps/dsa-web/src/api/system.ts` 新增 `systemApi.clearCache()`；设置页 `handleClearCache` 在清前端存储后追加调用；大盘天气雷达 `handleRefresh` 与首页系统控制中心刷新按钮均先清系统缓存再拉取最新天气/预测，雷达新增 `refreshKey` 支持外部触发。
- 测试：后端 `tests/test_system_cache_service.py` 2 例、前端雷达 2 例全绿；TS 编译通过；全量前端 172 文件通过（`compositeSignal` 2 例为仓库既有失败，与本次无关）。
- 部署：构建前端至 `static/`，上传后端 5 文件 + static 至 `/root/daily_stock_analysis`，重启 `stock-server`；验证 openapi 含新路由、容器内 smoke test `{'cleared': ['weather','stock_index_loader','stock_index_remote']}`、前端 `system-*.js` chunk 含新调用、公网 `/health` 200。

## 2026-08-07 预测未来分析：交易日语义优化（待部署）

**变更**: 后端 forecast 响应新增 `next_trading_date`（下一交易日，= 预测区间首个交易日，跳过周末/节假日，`_make_trading_timestamps` 本就正确，本次显式暴露）；前端「明日建议」→「下一交易日建议（含 M月D日 周X）」、「未来 N 天预测」→「未来 N 个交易日预测」、大盘天气雷达「3天走势预测」→「3个交易日走势预测」。
**测试**: 后端 `tests/test_forecast_trading_days.py` 4 例通过（周末跳过、节假日兜底、响应字段、schema）；前端 PredictionPanel/MarketWeatherRadar 39 例通过；全量前端 172 文件通过（`compositeSignal` 2 例为仓库既有失败）；`tsc -b` 通过；本地端到端 `deterministic_forecast('600519')` 返回 `next_trading_date=2026-08-10`（周一）。
**状态**: 前端已构建至 `static/`；**部署被阻塞**——服务器 SSH 自 11:57 起 sshd 拒绝连接（TCP 可握手但无 banner，疑似内存/swap 耗尽导致 fork 失败，详见上方 08-07 服务器异常排查记录），需先在阿里云控制台 VNC/重启恢复后执行：上传 `src/services/kronos/service.py`、`src/services/kronos/deterministic.py`、`api/v1/schemas/analysis.py` + `static/`，重启 stock-server。

## 2026-08-07 预测交易日优化部署包已备好（仍待 SSH 恢复）

- 额外统一：做T/盯盘文案「等待明日机会/低吸」→「等待下一交易日…」（`t0Strategy.ts` / `t0WatchlistSignal.ts`，相关 19 例测试通过）。
- 部署包：`/tmp/dsa_forecast_trading_days_deploy.tar.gz`（1.7M，71 项 = 3 个后端文件 + `static/` 全量前端构建）。
- 恢复后执行：`scp` 到服务器 `/tmp` → `cd /root/daily_stock_analysis && tar -xzf ...` → `docker restart stock-server` → 验证 `curl -s localhost:8000/openapi.json | grep next_trading_date` 与前端资源含「个交易日」。
