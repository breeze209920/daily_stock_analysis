# 麻雀战法（Sparrow Playbook）能力说明

> 小利润滚出大复利：尾盘低吸、次日固定小利止盈、破成本止损、行情分仓适配。

## 一句话定位

把 `strategies/sparrow_playbook.yaml` 的纪律从「提示词规则」升级为「可执行的确定性筛选」：
大盘定仓 + 个股打分 + 操盘卡输出，供 Agent 工具、筛选流水线、脚本三方复用。

## 当前接入程度

| 能力 | 状态 |
| --- | --- |
| 策略技能 YAML（19 个内置策略之一） | ✅ 已接入，可在聊天/分析页选择 |
| `/api/v1/agent/skills` 技能列表 | ✅ 自动出现（`user_invocable`） |
| 分析请求 `skills: ["sparrow_playbook"]` | ✅ 触发 Agent 模式并注入提示词 |
| 确定性筛选服务 `src/services/sparrow_service.py` | ✅ 新增（本版） |
| Agent 工具 `run_sparrow_screen` | ✅ 新增（本版），已注册进工具注册表 |
| 默认激活/路由回退 | ❌ 默认关闭（`default_active=false`），需显式选择 |
| 技能级回测聚合 | ⚠️ 暂不伪造：`get_skill_backtest_summary` 返回"暂未提供"，等真实打标数据积累 |

## 规则映射（代码 ↔ 战法）

| 战法纪律 | 实现位置 |
| --- | --- |
| 大盘强势普涨 → 可加仓，止盈 2.5%~3% | `classify_market_regime`（指数均值 ≥ +0.8%） |
| 大盘震荡偏弱 → 轻仓，严格 2% 止盈 | `classify_market_regime`（-1.0% ~ +0.8%） |
| 大盘极差普跌 → 空仓观望 | `classify_market_regime`（≤ -1.0%，一票否决） |
| 多头排列 + 回踩支撑未破（+18） | `_bull_pullback_metrics` |
| 相对低位（+12） | `_position_metrics`（60 日区间分位 ≤ 95%） |
| 温和放量量比 1.0~2.5（+10） | `_quote_metrics` + `_score_candidate` |
| 题材跟风但涨幅 0%~+4%（+10） | `_quote_metrics` 当日涨幅区间 |
| 高位暴涨 / 巨量换手 / 涨停附近 / 振幅过大 | `_detect_vetoes`（一票否决） |
| 空头排列坚决不碰 | `evaluate_stock` 追加 `bull_alignment` 否决 |
| 尾盘低吸买入价区间 / 次日止盈 / 破成本止损 | `_build_trade_card` |

## 筛选流水线接入（今日推荐）

在「选股」页点击「🐦 麻雀战法」快捷方向（或 API 提交 `direction: "sparrow"`），
后端走确定性路径（无需激活提示词、不消耗 LLM 额度）：

1. 候选池：AlphaSift 量化池优先（120s 超时），行情源活跃股兜底；
2. 大盘定仓：`fetch_market_regime` → 强势/震荡偏弱/极差普跌（极差普跌直接「空仓观望」完成任务）；
3. 逐票打分：并发 8 路拉取实时行情 + 60 日 K 线，`evaluate_stock` 输出信号/得分/否决项；
4. 输出：`final_stocks` 写入任务文档，个股栏「今日推荐」直接展示，卡片含
   买入区间 / 止盈 / 止损徽章与策略标签。

```bash
curl -X POST https://stock.jiayiai.vip/api/v1/screening/execute \
  -H 'Content-Type: application/json' \
  -d '{"direction": "sparrow", "price_min": 5, "price_max": 50}'
```

## 每日尾盘自动跑池（定时任务）

开启后每个交易日 `14:45`（A 股尾盘最后 15 分钟）自动执行一次麻雀筛选：

```env
SPARROW_AUTO_SCREEN_ENABLED=true
SPARROW_AUTO_SCREEN_TIME=14:45
SPARROW_AUTO_SCREEN_NOTIFY=true
```

行为：
- 非交易日自动跳过（exchange-calendars 优先，降级为周末判断）；
- 跑池结果写入筛选任务文档 → 个股栏「今日推荐」直接展示；
- 完成后自动推送多渠道通知（飞书/企微/Telegram 等，按日期去重）；
- 极差普跌时按纪律输出「空仓观望」，不强行交易。

手动触发一次：`python -m src.services.sparrow_schedule`

## 使用方式

### 1. Agent 工具（推荐）

```json
{
  "name": "run_sparrow_screen",
  "arguments": { "codes": "600519,000858,300750", "top_n": 10 }
}
```

返回结构：

```json
{
  "strategy": "sparrow_playbook",
  "market_regime": { "regime": "weak", "label": "震荡偏弱", "position": "轻仓操作", "take_profit_pct": 2.0 },
  "candidates": [
    {
      "code": "600519", "signal": "buy", "score": 55,
      "vetoes": [],
      "trade_card": {
        "buy_price_low": 1500.2, "buy_price_high": 1507.4,
        "take_profit_price": 1530.0, "take_profit_pct": 2.0,
        "stop_loss_price": 1503.8
      }
    }
  ]
}
```

- `signal=buy`：尾盘低吸买入（score ≥ 48）
- `signal=watch`：观望等待（30 ≤ score < 48）
- `signal=hold`：不参与（触发否决 / 大盘极差 / 数据不足）

### 2. 代码直接调用

```python
from src.services.sparrow_service import classify_market_regime, evaluate_stock

regime = classify_market_regime(indices)          # 大盘定仓
result = evaluate_stock(
    "600519",
    quote=quote_dict,                              # get_realtime_quote 输出结构
    history=history_records,                       # get_daily_history 输出结构
    regime=regime["regime"],
    stock_name="贵州茅台",
)
```

### 3. 批量跑候选池

```python
from src.services.sparrow_service import fetch_market_regime, fetch_stock_evaluation, rank_candidates
from data_provider import DataFetcherManager

fetcher = DataFetcherManager()
regime = fetch_market_regime(fetcher)
evals = [fetch_stock_evaluation(fetcher, c, regime=regime["regime"]) for c in ["600519", "000858"]]
ranked = rank_candidates(evals, top_n=10)
```

## 设计约束

- 核心函数全部为纯函数（只吃 `dict` / `list`），不依赖网络与数据库，便于单测与数据源替换。
- 任何字段缺失安全降级为「信息不足」并输出 `hold`，绝不臆造数据。
- 信号线 48 分基于理论满分（强势普涨 58 分）设计，避免「满分也无法买入」的死区。

## 测试

```bash
python -m pytest tests/test_sparrow_service.py -q
```

覆盖：大盘三档定仓、理想标的买入、四类否决（涨停附近/巨量换手/振幅过大/大盘极差）、空头排列排除、
止盈档位（弱 2% / 强 3%）、止损位=成本价、排序与工具注册、YAML 契约。
