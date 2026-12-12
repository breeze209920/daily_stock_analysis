# 交易数据监控与智能提示（LC × OHLC）

交易时段内持续对比「当日实时行情」与「当日预测四价」，在 LC 达到阈值或预测偏差变化时给出分级提醒。

## 口径

- **LC（低→收 / 低→高）**：两者都以当日低点为分母
  - `low_to_close = (现价 − 最低) / 最低 × 100`
  - `low_to_high  = (最高 − 最低) / 最低 × 100`
  - 预测侧用预测四价按同口径计算，随提醒一起留痕，便于对照「预测的低→收」与「实际走出的低→收」。
- **OHLC 偏差率**：逐字段 `(实际 − 预测) / 预测 × 100`，只对双方都有效的字段计算。
- **匹配度**：`100 − 各字段绝对偏差的均值`，裁剪到 0~100；匹配度低表示这份预测当天已被行情否定。

## 三级提醒

| 等级 | 触发条件 | 视觉样式 | 通知优先级 |
| --- | --- | --- | --- |
| 普通偏差预警 `deviation_warn` | OHLC 平均偏差 ≥ `DEV_WARN_PCT`，或低→收 ≥ `LC_WARN_PCT` | 琥珀色 | 低（仅面板 + 日志） |
| 关键点位确认 `key_confirm` | 低→收 ≥ `LC_CONFIRM_PCT` 且匹配度 ≥ `MATCH_CONFIRM_MIN` | 天蓝色 | 中（仅面板 + 日志） |
| 强交易信号 `strong_signal` | 低→收 ≥ `LC_STRONG_PCT` 且匹配度 ≥ `MATCH_STRONG_MIN` | 红色 | 高（面板 + 日志 + 现有通知渠道） |

策略动作叠加在等级之上：

- **入场提示**：低→收 ≥ `ENTRY_LC_PCT` 且匹配度达标；
- **抛售提示**：现价跌破预测低点 `EXIT_BREAK_PCT`。

## 数据来源

- **预测四价**：`data/next_day_four_price_all.json`（与全量四价、四价强弱榜同源，只读）；目标日优先取今天，缺失时回退到文件内最大目标日并在接口标记 `prediction_stale=true`。
- **实时行情**：腾讯多标的批量接口（`qt.gtimg.cn/q`），按分片并发拉取全市场，单分片失败不阻断其余分片；字段映射复用 `data_provider/akshare_fetcher.py` 的既有解析函数。

## 实时性与 `data_age_ms`

需求目标是「数据更新延迟 ≤1 秒」。进程内评测节奏由 `DSA_TRADING_MONITOR_INTERVAL_MS` 控制（默认 1000ms），但**最终新鲜度取决于上游快照本身的刷新与耗时**。接口与面板同时返回 `data_age_ms`（快照取到 → 本次评测的真实间隔），不做「固定显示 0ms」之类的伪装；若上游不可用，末尾有效快照会被保留并标记错误，而不是把全市场误判为无信号。

## 提醒留痕

- 默认路径：`data/trading_monitor_alerts.jsonl`（`DSA_TRADING_MONITOR_ALERT_LOG_PATH` 可覆盖）。
- 每条记录字段：`triggered_at`、`stock_code`、`stock_name`、`level`、`level_label`、`action`、`action_label`、`lc_actual_low_to_close_pct`、`lc_actual_low_to_high_pct`、`lc_pred_low_to_close_pct`、`lc_pred_low_to_high_pct`、`actual_ohlc`、`predicted_ohlc`、`dev_pct`、`dev_avg_abs_pct`、`match_score`、`target_date`、`prev_close`、`data_age_ms`、`snapshot_at`、`reasons`。
- 同标的同等级在 `DSA_TRADING_MONITOR_COOLDOWN_SECONDS` 内不重复写；等级升高时立即写。

## API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/v1/trading-monitor/snapshot` | 最新一轮评测（计数、匹配度/LC 统计、信号列表、`data_age_ms`） |
| GET | `/api/v1/trading-monitor/alerts?limit=50&source=journal` | 提醒记录（`journal` 读 JSONL；`memory` 读本进程最近触发） |
| GET | `/api/v1/trading-monitor/config` | 当前阈值、间隔、日志路径与开关 |

## 启用

默认关闭。设置 `DSA_TRADING_MONITOR_ENABLED=true` 后重启服务，交易时段自动运行；前端中控台「交易监控」页签读取同一份状态。全部配置项见 `.env.example` 的 `DSA_TRADING_MONITOR_*` 段。
