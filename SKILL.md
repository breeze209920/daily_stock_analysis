---
name: "stock_analyzer"
description: "分析股票和市场。当用户想要分析单个或多个股票，或进行市场复盘时调用。"
---

# 股票分析器

本技能描述当前代码库中股票分析能力的真实入口。协作规则与仓库边界以 [`AGENTS.md`](AGENTS.md) 为准。

> 注意：历史上的 `src/services/analyzer_service.py`（模块级 `analyze_stock` / `analyze_stocks` / `perform_market_review`）已不存在，请勿引用。

## 核心入口

### 1. 分析单只股票

**实现:** [`AnalysisService.analyze_stock`](src/services/analysis_service.py)（`src/services/analysis_service.py:51`）

```python
from src.services.analysis_service import AnalysisService

service = AnalysisService()
result = service.analyze_stock(
    "600519",
    report_type="detailed",   # simple / detailed
    send_notification=False,  # API 触发默认 True
)
if result:
    print(f"股票: {result['stock_name']} ({result['stock_code']})")
    print(result["report"])
```

**输出:** `Optional[Dict[str, Any]]`，包含 `stock_code` / `stock_name` / `report` 等字段；失败返回 `None`（错误信息在 `service.last_error`）。

常用参数：`report_type`（simple/detailed）、`force_refresh`、`send_notification`、`analysis_phase`（auto/premarket/intraday/postmarket）、`query_source`、`report_language`。

### 2. 执行大盘复盘

**实现:** [`run_market_review`](src/core/market_review.py)（`src/core/market_review.py:308`）

```python
from src.core.market_review import run_market_review

report = run_market_review(notifier, send_notification=True)
if report:
    print(report)
```

**输出:** `Optional[str]`（`return_structured=True` 时返回 `MarketReviewRunResult`）。服务层实现在 [`MarketReviewService`](src/services/market_review_service.py)。

### 3. 完整分析编排（个股 + 复盘 + 通知合并）

**实现:** [`run_full_analysis`](main.py)（`main.py:502`）——定时任务与 CLI 调用的主入口，内含交易日过滤、批量执行、个股与大盘通知合并。请勿绕过该入口自行拼装批量流程（保持"批量分析"单一语义）。

## 配置（`Config`）

所有入口均可通过 `config` 参数注入配置；未提供时自动使用从 `.env` 加载的全局单例。

**参考:** `src/config.py` 的 `get_config()`

## 输出结构参考

报告构建层的富结构定义在 [`src/analyzer.py`](src/analyzer.py) 的 `AnalysisResult`（`dashboard` 属性含 `core_conclusion` / `data_perspective` / `intelligence` / `battle_plan` 四部分）。`AnalysisService.analyze_stock` 返回的字典承载其序列化结果。
