# 多用户与多进程股票交易平台

本模块把 QuantDinger 的股票交易能力拆入目标系统的独立有界上下文：

- Python 包：`src/stock_platform/`
- FastAPI 路由：`/api/v1/platform/`
- 独立 worker：`python -m src.stock_platform.worker`
- 数据库表前缀：`sp_`

现有分析、筛选、报告和组合账本不依赖该模块。只有访问 `/api/v1/platform/` 或显式启动交易 worker 时才会初始化 `sp_*` 表。

## 1. 架构边界

| 数据 | 所属系统 | 说明 |
| --- | --- | --- |
| 分析历史、报告、筛选、预测 | 目标系统原生表 | 不迁入 `sp_*` |
| 普通投资组合账本 | `portfolio_*` | 仍是用户组合事实源 |
| 多用户身份、策略、实盘订单 | `sp_*` | 独立交易域 |
| 日线行情 | ClickHouse `stock_daily` | 沿用现有行情存储 |
| 多进程任务与租约 | `sp_strategy_commands`、`sp_*_leases` | 数据库事实源 |

## 2. 启用配置

开发或单机环境可继续使用 SQLite：

```dotenv
STOCK_PLATFORM_ENABLED=true
STOCK_PLATFORM_DATABASE_URL=
STOCK_PLATFORM_PROCESS_ROLE=api
STOCK_PLATFORM_SESSION_SECRET=replace-with-a-random-secret
STOCK_PLATFORM_CREDENTIAL_KEY=replace-with-an-independent-random-secret
STOCK_PLATFORM_LIVE_TRADING_ENABLED=false
# 可选：每个用户独立 SQLite 数据目录
STOCK_PLATFORM_USER_DATA_DIR=
# 个人账户留存快照目录；留空时使用用户数据目录下的 backups
STOCK_PLATFORM_USER_DB_BACKUP_DIR=
# 留存快照间隔与保留份数
STOCK_PLATFORM_USER_DB_BACKUP_INTERVAL_SECONDS=21600
STOCK_PLATFORM_USER_DB_BACKUP_KEEP=7
# 可选：PostgreSQL 每用户独立数据库模板
STOCK_PLATFORM_USER_DATABASE_URL_TEMPLATE=
# 原甲乙分析授权中心
STOCK_PLATFORM_LICENSE_API_URL=http://your-license-api:5041
# 授权中心应用隔离代码（股票系统固定为 STOCK）
STOCK_PLATFORM_LICENSE_APP_CODE=STOCK
# 任务面板空态会员信息文件
STOCK_PLATFORM_MEMBERSHIP_INFO_FILE=/var/www/jiayiai/download/stock.json
STOCK_PLATFORM_MEMBERSHIP_INFO_URL=https://jiayiai.vip/download/stock.json
# 授权详情底部发布信息文件
STOCK_PLATFORM_AUTHORIZATION_NOTICE_FILE=/var/www/jiayiai/download/stock1.json
STOCK_PLATFORM_AUTHORIZATION_NOTICE_URL=https://jiayiai.vip/download/stock1.json
```

生产多进程环境必须使用 PostgreSQL：

```dotenv
STOCK_PLATFORM_DATABASE_URL=postgresql://stock_platform:password@platform-postgres:5432/stock_platform
STOCK_PLATFORM_PROCESS_ROLE=api
STOCK_PLATFORM_LIVE_TRADING_ENABLED=false
```

API 服务和交易 worker 必须使用同一个 `STOCK_PLATFORM_DATABASE_URL`。

平台用户的个人设置和业务数据存储在独立用户数据库中，不写入全局 `.env`，
也不写入共享业务库：

- `GET /api/v1/platform/settings` 只读取当前登录用户自己的设置。
- `PUT /api/v1/platform/settings` 只更新当前登录用户自己的设置。
- 默认在 `STOCK_PLATFORM_USER_DATA_DIR` 下为每位用户创建独立 SQLite 文件。
- 个人账户数据库会按 `STOCK_PLATFORM_USER_DB_BACKUP_INTERVAL_SECONDS` 低频生成
  SQLite 在线快照，使用 SQLite backup API 包含 WAL 内容并原子替换；按
  `STOCK_PLATFORM_USER_DB_BACKUP_KEEP` 轮换保留最近份数。登录和受保护请求会触发
  到期检查，但每个进程 60 秒内最多检查一次，不影响正常请求延迟。
- 会话策略支持最多 10 个并发席位。多个席位仍解析到同一账号的同一个人数据仓，
  使用记录、持仓、自选和设置相互同步，并随个人数据库留存快照共同保留。
- 每个 API 进程通过 `STOCK_PLATFORM_USER_DB_CACHE_SIZE` 限制已打开的用户数据库
  引擎数量，超出后释放最久未使用的空闲连接。
- 使用 PostgreSQL 时，可通过 `STOCK_PLATFORM_USER_DATABASE_URL_TEMPLATE`
  配置 `{user_id}` 或 `{storage_key}` 占位符，并由部署系统预先创建对应数据库。
- 个人 LLM、搜索和通知密钥保存在用户自己的设置库中；接口读取时只返回掩码。
- 平台会话访问分析历史、Agent 聊天与记忆、自选、组合、提醒和其他业务表时，
  服务端会按账号自动切换到该用户的同一数据库；账号之间不会因为设备码或浏览器
  不同而复用数据。
- 新账号首次产生请求时自动建库并写入产品默认数据，不会复制其他账号或全局
  业务库中的个人记录。
- 同一账号在 App、桌面端和浏览器登录后都会解析到同一个用户数据库，因此保存的
  个股与记忆可以跨设备继续使用。
- 首次进入工作台使用“机器码 + 注册码”激活，本机从未使用过时可点击“试用一天”。
- Web 端的机器码由浏览器首次访问时生成并存储在本地，激活会话与授权心跳绑定该设备码；不再使用线上服务器主机名作为所有访问设备的公共机器码。旧客户端未携带设备码时才回退到服务器机器码。
- 纯浏览器环境会识别为 Web 运行环境，首次访问显示账号授权说明：首次使用注册码激活并创建账号，其他浏览器直接使用同一账号登录；桌面端和移动端原生 App 不显示该提醒。
- 首次注册码激活时需要设置登录账号和密码；之后可以在其他浏览器选择“账号登录”。服务端会校验该账号的主设备许可证，并把当前浏览器自动登记到同一账号的设备组，不需要短信验证，也不需要重复获取注册码。
- 授权主体是账号/许可证，浏览器机器码只是设备组中的一个登录入口；授权吊销、过期或续期会统一作用于该账号当前绑定的全部浏览器设备。
- Web 提醒参数在 `apps/dsa-web/.env.example` 中维护：`VITE_WEB_DEVICE_NOTICE_ENABLED` 控制开关，`VITE_WEB_DEVICE_NOTICE_REMIND_DAYS` 控制用户确认后的再次提示间隔。
- 每台机器只能领取一次一天试用，试用到期后平台会话和业务 API 会拒绝访问。
- 授权协议统一携带 `AppCode`：甲乙分析为 `JYAI`，股票系统为 `STOCK`。
- 注册机可选择应用，新授权应选择 `STOCK`，股票授权码使用 `STOCK-` 前缀；授权中心按应用隔离查询，旧版 `JYAI` 记录仅作同机兼容回退。
- 股票系统正常会话每 5 秒复核机器码状态；授权记录更新宽限期内也不会断开。明确吊销会立即拒绝受保护请求，前端随后锁回登录页。
- 浏览器存在平台会话 Cookie 时，受保护模块不会再回退到主号单密码会话或全局配置；单个模块收到会话 401 后会先静默刷新平台状态并重试，只有刷新后仍未登录才进入登录流程。
- 远端吊销或到期只拒绝当前及后续受保护请求，不永久锁定本机身份；注册机恢复授权后，任务面板会自动重新核验并恢复访问。
- 管理员账号同样受机器授权约束；授权中心吊销或过期后，管理员会话和登录都会被拒绝并退回机器码注册/激活页，不能绕过授权进入业务系统。
- 历史机器若只登记在旧版 `JYAI` 应用、但机器码属于 `STOCK-`，股票端在 `STOCK` 无记录时会只读回退到同一机器的 `JYAI` 状态，保证续期、吊销和恢复继续生效；一旦存在 `STOCK` 记录则始终以 `STOCK` 为准，明确吊销不会回退到旧应用。
- 首次命中旧版 `JYAI` 记录且 `STOCK` 无记录时，股票端会尝试按原到期时间和授权类型补建 `STOCK` 记录；迁移失败会在 10 分钟后重试，不会延长授权或改变吊销状态。
- 注册机的续期与恢复是两个独立操作：恢复只清除吊销标记，不会自动延长到期时间。
- 注册机启动页的本地管理密码只解锁注册机界面，不会自动取得授权中心管理员 JWT。备注留存、吊销、恢复、续期和管理列表需要先在注册机“系统管理”页完成服务端管理员登录；登录成功后中控 JWT 会保存在设备安全存储中，用于后续管理 API。
- 股票系统正常会话每 5 秒向注册机管理端上报 `StockWeb` 心跳；失去授权后降为每 15 秒探测一次，以便远端解除吊销后自动恢复。
- `stock.json` 与 `stock1.json` 都支持 `title`、`content/message`、`badge`、`updated_at`、`link_text`、`link_url` 和 `items` 字段；接口优先读取服务器文件，文件不存在时读取配置的公网 URL，发布后无需重启服务。

```json
{
  "enabled": true,
  "title": "会员服务通知",
  "content": "本周会员服务正常，续期后自动恢复。",
  "badge": "会员",
  "updated_at": "2026-09-26",
  "link_text": "联系客服",
  "link_url": "https://example.com/service",
  "items": [
    { "title": "服务时间", "content": "工作日 09:00-18:00", "date": "2026-09-26" }
  ]
}
```

## 3. 首次初始化

1. 启动 API。
2. 调用 `GET /api/v1/platform/auth/status`，确认为 `bootstrap_required=true`。
3. 调用 `POST /api/v1/platform/auth/bootstrap` 创建首个管理员。
4. 管理员通过 `POST /api/v1/platform/users` 创建其他用户。

角色：

| 角色 | 权限 |
| --- | --- |
| `admin` | 用户管理、策略、订单、凭证、运行时 |
| `manager` | 查看用户，业务能力按接口扩展 |
| `trader` | 策略、订单和凭证 |
| `viewer` | 只读能力 |

平台会话使用独立 Cookie `sp_session`，不会复用管理员单密码会话。

### 导入 QuantDinger 股票主数据

先 dry-run：

```bash
python scripts/import_quantdinger_market_symbols.py \
  --source /path/to/QuantDinger/backend_api_python/migrations/market_symbols_master.sql \
  --dry-run
```

正式导入：

```bash
python scripts/import_quantdinger_market_symbols.py \
  --source /path/to/QuantDinger/backend_api_python/migrations/market_symbols_master.sql \
  --markets CNStock,HKStock,USStock \
  --chunk-size 1000
```

导入器只在目标 `sp_instruments` 和 provider 映射表内写入，不触碰现有 `stock_daily`、自选和分析历史。

### 迁移 QuantDinger 历史用户

```bash
python scripts/migrate_quantdinger_users.py \
  --source-database-url postgresql://user:password@host:5432/quantdinger \
  --dry-run
```

确认数量后去掉 `--dry-run`。迁移器保留 bcrypt/SHA256 密码哈希、角色、状态和
`legacy_id`，不会输出密码明文。

### 迁移 QuantDinger 策略与历史台账

```bash
python scripts/migrate_quantdinger_strategy_history.py \
  --source-database-url postgresql://user:password@host:5432/quantdinger \
  --dry-run
```

正式迁移会导入：

- `qd_script_sources` 中被策略引用的 Strategy V2 源码；
- `qd_strategies_trading` 策略元数据和 broker 绑定；
- `qd_strategy_positions` 末态持仓；
- `qd_strategy_trades` 成交与手续费；
- `qd_strategy_equity_snapshots` 权益曲线。

策略统一以 `stopped` 状态导入。成交使用 `quantdinger:<source_id>` 作为幂等键，
重复执行不会重复记账。

## 4. 启动交易 worker

```bash
python -m src.stock_platform.worker --worker-id stock-trading-1
```

单次诊断：

```bash
python -m src.stock_platform.worker --once
```

当前 worker 已实现：

- worker 心跳；
- 策略启动、停止、重启和 reconcile 命令；
- 过期命令和订单租约回收；
- 订单 claim-before-send；
- paper broker 成交；
- 策略持仓和成交账本。

Alpaca 和 IBKR 已接入标准化 broker 接口和 worker 订单链路。真实提交仍由
`STOCK_PLATFORM_LIVE_TRADING_ENABLED` 控制，默认关闭。

真实券商依赖：

```bash
pip install -r requirements-broker.txt
```

Alpaca 使用原生 REST，无需额外 SDK；IBKR 需要 `ib_insync`，并要求 API 进程或
worker 能访问本机 TWS/IB Gateway。

## 5. Docker Compose

基础服务不变，使用独立 overlay 启动 PostgreSQL 和交易 worker：

```bash
docker compose \
  -f remote-docker-compose.yml \
  -f docker-compose.stock-platform.yml \
  up -d
```

需要在 `.env` 中设置：

```dotenv
STOCK_PLATFORM_DATABASE_URL=postgresql://stock_platform:change_me@platform-postgres:5432/stock_platform
STOCK_PLATFORM_POSTGRES_PASSWORD=change_me
STOCK_PLATFORM_SESSION_SECRET=...
STOCK_PLATFORM_CREDENTIAL_KEY=...
```

## 6. API 入口

| 能力 | 接口 |
| --- | --- |
| 平台登录 | `/api/v1/platform/auth/*` |
| 授权详情 | `/api/v1/platform/auth/authorization` |
| 任务面板会员信息 | `/api/v1/platform/auth/membership` |
| 授权详情底部信息 | `/api/v1/platform/auth/authorization-notice` |
| 用户管理 | `/api/v1/platform/users` |
| 用户个人设置 | `/api/v1/platform/settings` |
| 标的搜索 | `/api/v1/platform/instruments/search` |
| 实时行情 | `/api/v1/platform/market-data/quote` |
| 多周期 K 线 | `/api/v1/platform/market-data/kline` |
| 策略回测 | `/api/v1/platform/backtests` |
| 时点股票池 | `/api/v1/platform/universes` |
| PIT 基本面 | `/api/v1/platform/fundamentals` |
| 券商凭证 | `/api/v1/platform/broker-credentials` |
| 券商账户同步 | `/api/v1/platform/brokers/{credential_id}/sync` |
| 券商持仓 | `/api/v1/platform/brokers/{credential_id}/positions` |
| 持仓对账 | `/api/v1/platform/brokers/{credential_id}/reconciliation` |
| 策略生命周期 | `/api/v1/platform/strategies` |
| 订单意图 | `/api/v1/platform/orders` |
| worker 健康 | `/api/v1/platform/runtime/health` |

行情 provider 链：

| 市场 | 顺序 |
| --- | --- |
| A 股 | Twelve Data（可选） -> Tencent -> Yahoo Finance -> AkShare |
| 港股 | Twelve Data（可选） -> Tencent -> Yahoo Finance -> AkShare |
| 美股 | Twelve Data（可选） -> Yahoo Finance -> Nasdaq |

行情数据写入 `sp_market_bars` 和 `sp_quote_snapshots`，不覆盖现有分析日线。

前端入口：

- 路由：`/trading-platform`
- 左侧导航：`首页 / 问股 / 选股 / 关注与持仓 / 模拟量化交易 / 工具 / 交易平台 / 设置`
- 页签：概览、策略与回测、订单、券商账户、个人设置、用户与权限

前端页面使用平台独立会话。首次进入时初始化管理员；已有平台会话时直接进入工作台。
该模块只负责多账号权限、策略运行、订单成交、券商同步和执行回测；资产结构、风险归因与战术盯盘统一放在
`/portfolio`。

其余分散页面统一收进 `/tools` 工具台，按“研究决策 / 盘中工具 / 系统”分组；模拟量化交易使用独立
`/sim` 页面和 `/api/v1/sim` 接口，提供资金、人工交易、自动操盘、台账绩效、量化分析和策略回测闭环。
旧路由继续保留，历史书签和深链不受影响。

## 7. 安全约束

- 密码使用 bcrypt 哈希。
- 平台会话使用 HMAC 签名并绑定 `token_version`。
- 用户角色或状态变化会立即使旧会话失效。
- WebSocket、业务 API 和前端路由统一要求有效的机器授权会话，不能通过绕过前端直接进入。
- 平台会话 Cookie 使用 `HttpOnly`、HTTPS 下 `Secure` 和 `SameSite=Lax`。
- 激活和试用接口按客户端 IP 限流，试用每台机器只能领取一次。
- 券商凭证使用 `STOCK_PLATFORM_CREDENTIAL_KEY` 独立加密。
- 日志和响应不得包含 API Key、Secret 或其他凭证明文。
- `STOCK_PLATFORM_LIVE_TRADING_ENABLED` 默认关闭。
- 真实订单启用前必须先完成账户快照、持仓归属和对账。
- 账户同步和持仓对账只读；检测到策略仓位与券商仓位漂移时返回 `drift`，不会自动修复。

## 8. 数据一致性

- 业务请求先写订单意图，再返回 `202` 语义的结果。
- worker 先原子 claim，再调用 broker。
- `client_order_id`、`idempotency_key` 和成交唯一键防止重复记账。
- PostgreSQL 使用 `FOR UPDATE SKIP LOCKED`；SQLite 使用 `BEGIN IMMEDIATE`。
- SQLite 仅适合单进程研究或 paper 测试，不适合多 worker 实盘。

## 9. 策略执行边界

- 策略代码必须是 `evaluate(context)` 形式，返回 `buy`、`sell` 或 `hold`。
- 同时兼容 QuantDinger Strategy V2 的 `initialize(context)` 与
  `handle_data(context, data)`，并支持 `context`、`g`、`get_history`、
  `order_target_percent` 等核心 API。
- 策略在独立 Python 子进程中执行，单次调用有超时限制，超时会终止进程。
- 子进程只暴露最小 builtins，不允许直接 `import`。
- 策略代码在编译前先做 AST 校验：禁止 `import` / `from ... import ...`、`global` / `nonlocal`、下划线开头或 dunder 属性、`eval` / `exec` / `compile` / `open` / `globals` / `locals` / `setattr` 等调用，以及含 `__` 的字符串常量；`getattr` 仅允许读取公开属性。非法代码在拉起子进程前即被拒绝。
- 上述限制是进程隔离的补充，不是完整沙箱；需要执行不可信策略时应另放入独立低权限容器。
- 回测使用独立台账：`sp_backtest_runs`、`sp_backtest_trades`、`sp_backtest_equity`。
- 回测会记录手续费、滑点、最大回撤、Sharpe 和胜率。
