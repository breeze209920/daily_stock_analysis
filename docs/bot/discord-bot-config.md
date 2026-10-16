# Discord 推送配置

本页只讲**出站推送**（把分析报告发到 Discord）。

> **入站机器人（Bot 收消息 / Slash 命令 / Interaction 回调）当前没有接入。**
> 入站适配器 `bot/platforms/discord.py` 已清理删除，`ALL_PLATFORMS` 只注册钉钉，
> 仓库也没有把 `/bot/*` 路由挂进 FastAPI。历史上实现的 Ed25519 入站验签不再可用，
> `DISCORD_INTERACTIONS_PUBLIC_KEY` 目前没有代码读取（仅保留配置键兼容旧 `.env`）。

## 两种发送方式（二选一）

| 方式 | 需要的配置 | 说明 |
| --- | --- | --- |
| Webhook | `DISCORD_WEBHOOK_URL` | 只需一个频道 Webhook，权限低；**配了就走它** |
| Bot API | `DISCORD_BOT_TOKEN` + `DISCORD_MAIN_CHANNEL_ID` | 以 Bot 身份发到指定频道；两者必须同时配置 |

据 `src/notification_sender/discord_sender.py`：未配置时静默跳过；超过 2000 字按 Discord 上限自动分片；遇到 429 限流按 `retry_after`/`Retry-After` 有限重试（最多 3 次）。

## 创建频道 Webhook

1. 在 Discord 客户端右键目标频道 → 编辑频道
2. 集成 → Webhooks → 新建 Webhook
3. 设置名称与头像
4. 复制 Webhook URL（即 `DISCORD_WEBHOOK_URL`）

## 创建 Bot（可选）

1. 打开 <https://discord.com/developers/applications> 并用 Discord 账号登录
2. New Application → 输入应用名 → Create
3. 左侧 Bot → Add Bot
4. Reset Token 并复制（即 `DISCORD_BOT_TOKEN`）
5. OAuth2 → URL Generator：Scopes 勾 `bot`；Bot Permissions 至少勾 `Send Messages`、`Embed Links`、`Attach Files`
6. 用生成的 URL 把 Bot 邀请进服务器
7. 客户端开启开发者模式（设置 → 高级 → 开发者模式），右键目标频道 → Copy ID（即 `DISCORD_MAIN_CHANNEL_ID`）

## 环境变量

```env
# 出站推送：Webhook 与 Bot 二选一，同时配置时 Webhook 优先
DISCORD_WEBHOOK_URL=https://discord.com/api/webhooks/xxx/yyy
DISCORD_BOT_TOKEN=
DISCORD_MAIN_CHANNEL_ID=

# 单条消息字符上限，默认 2000（Discord 自身限制，代码会按此上限夹取）
DISCORD_MAX_WORDS=2000

# 兼容保留：入站验签未接入，当前无代码读取
# DISCORD_INTERACTIONS_PUBLIC_KEY=
```

## 排查

- **完全收不到消息**：确认 `DISCORD_WEBHOOK_URL`，或 `DISCORD_BOT_TOKEN` 与 `DISCORD_MAIN_CHANNEL_ID` 成对配置；也可用 Web 设置页的「通知渠道测试」逐渠道验证。
- **只收到报告前半段**：先看是否被限流（日志里出现 429 与重试），再确认 `DISCORD_MAX_WORDS` 没被调小。
- **Bot 模式失败**：Bot 必须在目标频道有 `Send Messages` 权限，且频道 ID 是频道本身（不是服务器 ID）。

## 相关链接

- [Discord Developer Portal](https://discord.com/developers/applications)
- [Discord Webhook 说明](https://support.discord.com/hc/en-us/articles/228383668)
- 通知渠道总览：[docs/notifications.md](../notifications.md)
- Bot 命令与接入（Stream 模式现状）：[docs/bot-command_EN.md](../bot-command_EN.md)
