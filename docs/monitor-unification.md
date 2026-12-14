# 盯盘三模块打通对齐（选股 → 持仓 → 盯盘 → 交易监控）

> 2026-12-13。把原本各自为政的「四价强弱榜选股」「持仓 HLC 盯盘」「交易监控 LC×OHLC」
> 打通成一条链路：统一关注池、统一提醒出口、统一口径。全部默认关闭，配置即开，不改原行为。

## 一、做了什么

| 需求 | 落地 | 关键开关 |
| --- | --- | --- |
| 选股（四价强弱榜） | 榜单综合强度前 N 自动进入关注池 | `..._INCLUDE_PICKS=true` + `..._PICKS_LIMIT=30` |
| 我的持仓盯盘 | 非零持仓代码自动进入关注池；持仓行 HLC 触价/决策已存在 | `..._INCLUDE_HOLDINGS=true` |
| 吸筹秒级提醒 | 后端守护线程 1s 评测「现价 vs 吸筹区间」动作，JSONL 留痕 + 强动作通知；前端 1s 刷新展示 | `DSA_ACCUM_MONITOR_ENABLED=true` |
| 交易监控 | 从全市场收窄到关注池 ∩ 当日预测，信号带来源标签 | `DSA_TRADING_MONITOR_UNIVERSE_MODE=focused` |
| 统一提醒渠道 | 三路信号共用 `monitor_alert_bus`（冷却去重 + 通知出口） | 代码层统一，无需配置 |
| HLC / LC 口径对齐 | 前端 `utils/monitorCaliber.ts` 给出唯一权威定义，两处展示共用 | 代码层统一 |

## 二、关注池（watch universe）

唯一数据源：`src/services/trading_monitor/universe.py`。

- **组成**：持仓（portfolio 非零 A 股）∪ 四价强弱榜前 N（综合强度口径，与前端同源）∪ 自选代码。
- **只做交集**：关注池最终与「当日预测四价」取交集，没有预测的票不评测（LC/偏差无从算），不引场外标的。
- **来源可追溯**：每只票带 `source`（holding/pick/watch），随信号和提醒留痕，前端展示「为什么在这」。
- **缓存**：慢变量按 `UNIVERSE_CACHE_S`（默认 30s）缓存，秒级评测不每轮读库/台账。
- **静默降级**：任一来源失败只丢该来源，全部为空时明确报 `focus_universe_empty`，不误判为「无信号」。

## 三、吸筹秒级监控

模块：`src/services/accumulation_monitor/`（config / engine / service / journal）。

- **评测对象**：不是 LC 幅度，而是「现价 vs 活跃吸筹区间」的动作。
- **动作分级**（engine.py，口径与前端 `monitorAccumulation.ts` 完全一致）：
  | 动作 | 条件 | 级别 |
  | --- | --- | --- |
  | 结构失效 `zone_break` | 现价跌破活跃区间下沿（含容差） | critical（通知） |
  | 强吸筹到位 `zone_touch`(strong) | 现价落在强强度活跃区间 | warning（通知） |
  | 上破 `zone_breakout` | 现价高于区间上沿，不追高 | info（仅面板） |
  | 普通回踩 `zone_touch`(medium) | 现价落在中等强度区间 | info（仅面板） |
- **只认活跃区间**（status=active），闭合区间只展示不提醒；weak 强度只在面板显示。
- **复用**：吸筹分析走 `CapitalAccumulationService`（日线慢变量，30s 缓存）；实时快照走交易监控的腾讯 provider；关注池与交易监控共用。
- **线程模型**：与交易监控一致（API 进程内单实例守护线程，交易时段 09:15–15:05 跑，异常自愈）。
- **降噪**：同标的同动作冷却 `COOLDOWN_SECONDS`（默认 60s），结构失效不受低等级冷却压制。

## 四、统一提醒总线

`src/services/monitor_alert_bus.py`：交易监控强信号、吸筹强动作共用一套 `emit()`（冷却去重 + 分级路由 + 通知渠道）。JSONL 仍各写各的（保留字段口径）：

- 交易监控：`data/trading_monitor_alerts.jsonl`
- 吸筹监控：`data/accumulation_monitor_alerts.jsonl`

测试注入的自定义 notifier 仍直接调用，保持原有测试语义。

## 五、口径对齐（HLC vs LC）

`apps/dsa-web/src/utils/monitorCaliber.ts` 是对齐层，权威实现**不重复造同名词**：

- **LC 低→收** 的权威实现是 `utils/predictionOhlc.ts` 的 `lowToClosePct(low, close)`
  （参数顺序：**低在前、收在后**）；`monitorCaliber.ts` 只做 re-export，`lowToHighPct(low, high)` 复用同一算法，
  与后端 `engine._lc` 同口径。注意不要再写参数顺序相反的同名副本，否则会静默算错。
- **触价 gap** 的权威实现是 `monitorCaliber.ts` 的 `touchGapPct(price, target, side)`；`ohlcTouch.ts`
  已改为复用它，不再手写公式：距高 = (高−现价)/高、距低 = (现价−低)/低。
- 两者是**不同指标**：LC 衡量自低点反弹幅度，触价 gap 衡量距目标位还差多少。
  交易监控面板 header 提供「口径说明」tooltip，两处措辞统一。

## 六、启用步骤

1. 复制 `.env.example` 的新配置段到实际 `.env`：

   ```ini
   # 交易监控聚焦持仓+选股
   DSA_TRADING_MONITOR_ENABLED=true
   DSA_TRADING_MONITOR_UNIVERSE_MODE=focused
   DSA_TRADING_MONITOR_INCLUDE_HOLDINGS=true
   DSA_TRADING_MONITOR_INCLUDE_PICKS=true
   DSA_TRADING_MONITOR_PICKS_LIMIT=30
   # DSA_TRADING_MONITOR_WATCH_CODES=600519,000001

   # 吸筹秒级监控
   DSA_ACCUM_MONITOR_ENABLED=true
   DSA_ACCUM_MONITOR_UNIVERSE_MODE=focused
   DSA_ACCUM_MONITOR_MIN_GRADE=medium
   ```

2. 重启 API 服务（`start_trading_monitor` / `start_accumulation_monitor` 在 `api/app.py` 启动钩子）。
3. 中控台「交易监控」页签同时看到两块面板（LC×OHLC + 吸筹秒级）。

> 注意：截图里提示的变量名 `DSAL_TRADING_MONITOR_ENABLED` 是笔误，实际是 `DSA_TRADING_MONITOR_ENABLED`。

## 七、API

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/v1/trading-monitor/universe` | 关注池代码/来源/计数（`?refresh=true` 跳过缓存） |
| GET | `/api/v1/trading-monitor/snapshot` | 增加 `watch_universe` / `universe_total`，信号带 `watch_source` |
| GET | `/api/v1/trading-monitor/config` | 增加关注池配置字段 |
| GET | `/api/v1/accumulation-monitor/snapshot` | 吸筹动作最新快照 |
| GET | `/api/v1/accumulation-monitor/alerts` | 吸筹动作提醒（`?source=journal\|memory`） |
| GET | `/api/v1/accumulation-monitor/config` | 吸筹监控配置 |

## 八、验证

```bash
# 后端单测（新增 + 原有）
.venv/Scripts/python.exe -m pytest tests/test_accumulation_monitor.py tests/test_trading_monitor.py -q
# 前端生产构建
cd apps/dsa-web && npm run build
```

## 九、打磨记录（2026-12-13 第二轮）

以「审查 → 修复 → 回归」方式收口，修正以下隐患（均为增量修改，不触碰既有未提交改动）：

| 问题 | 影响 | 修复 |
| --- | --- | --- |
| `monitorCaliber.ts` 是死代码，且自带 `lowToClosePct(price, low)` 与项目已有 `predictionOhlc.lowToClosePct(low, close)` **同名反参** | 未来误用会静默算错 LC | 改为 re-export 同源实现；`ohlcTouch.ts` 复用 `touchGapPct`；面板 header 接入口径 tooltip |
| `DSA_ACCUM_MONITOR_ANALYSIS_CACHE_S` 是死配置 | 用户以为可调，实际无效 | 从 config / `.env.example` 移除，说明缓存由 `capital_accumulation` 自管 |
| `/trading-monitor/universe` 用 service 构造时的旧 config 构建，返回值却用当前 config | focused 开关在运行期变化时，返回自相矛盾 | 端点先把 service 与 provider 对齐到当前 config |
| `start_*_monitor` 只替换 `service.config`，provider 仍持有旧 config | 关注池模式 / 缓存 TTL 不生效 | 启动时同步重建 `UniverseProvider` |
| `run_once` 原地改 `predictions_loader` 返回的 dict | 调用方复用缓存时被跨轮污染 | 浅拷贝后注入 `watch_source` |
| `AccumMonitorPanel` 在页签隐藏后仍 1s 轮询 | 无效请求常驻 | 新增 `active` prop，SWR `isPaused` 暂停隐藏面板刷新 |
| 面板标签固定写「全市场 / 有报价」 | focused 模式下与上方关注池摘要矛盾 | 按 `watchUniverse.mode` 动态显示「关注池 / 有报价」 |
| `engine.py` docstring 承诺 `early_confirm` 但代码未实现；`TradingMonitorAlert` 漏 `watchSource` 类型 | 文档/类型与实现不一致 | 修正 docstring，补齐 TS 字段 |
```
