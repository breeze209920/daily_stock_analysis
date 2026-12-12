# -*- coding: utf-8 -*-
"""读取「当日预测四价」，作为偏差率对比的基准。

数据来源与全量四价完全同源（``src/services/quant/next_day_four_price_all.py``），
不另建一份预测文件、也不在监控进程里重新跑预测：
    - 文件由离线任务预生成，API 侧只读；
    - 只收裸 6 位 A 股代码，避免把指数/港股混进全市场样本；
    - 目标日优先取「今天」，今天不存在时回退到文件里的最大目标日，并标记 ``stale``，
      让面板明确显示「用的是哪一天的预测」，而不是默默拿旧值当今日预测。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple

_CN_TZ = timezone(timedelta(hours=8))


def today_cn() -> str:
    return datetime.now(_CN_TZ).strftime("%Y-%m-%d")


def _num(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:  # NaN
        return None
    return number


def _normalize_item(code: str, raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    prev_close = _num(raw.get("prev_close"))
    pred_close = _num(raw.get("close"))
    pred_open = _num(raw.get("open"))
    pred_high = _num(raw.get("high"))
    pred_low = _num(raw.get("low"))
    if prev_close is None or prev_close <= 0:
        return None
    if pred_close is None or pred_close <= 0:
        return None
    if pred_low is None or pred_low <= 0:
        # 低点是 LC 的分母，缺失时无法给出有效的低→收/低→高口径，宁可跳过
        return None
    return {
        "stock_code": code,
        "stock_name": str(raw.get("name") or ""),
        "prev_close": prev_close,
        "open": pred_open,
        "high": pred_high,
        "low": pred_low,
        "close": pred_close,
        "target_date": str(raw.get("target_date") or "")[:10],
        "engine_tier": str(raw.get("source") or raw.get("engine_tier") or ""),
    }


def load_predictions(
    target_date: Optional[str] = None,
) -> Tuple[str, Dict[str, Dict[str, Any]], bool, str]:
    """返回 ``(target_date, predictions, stale, generated_at)``。

    ``predictions`` 以裸 6 位代码为键；``stale`` 表示目标日不是今天（用了回退批次）。
    """
    from src.services.quant.next_day_four_price_all import load_payload

    payload = load_payload() or {}
    items = payload.get("items")
    if not isinstance(items, dict) or not items:
        return "", {}, False, str(payload.get("generated_at") or "")

    today = target_date or today_cn()
    dated: Dict[str, Dict[str, Any]] = {}
    available_dates = set()
    for code, raw in items.items():
        if not isinstance(raw, dict):
            continue
        text = str(code).strip()
        if len(text) != 6 or not text.isdigit():
            continue
        item_date = str(raw.get("target_date") or "")[:10]
        if not item_date:
            continue
        available_dates.add(item_date)
        if item_date != today:
            continue
        normalized = _normalize_item(text, raw)
        if normalized is not None:
            dated[text] = normalized

    stale = False
    if not dated and available_dates:
        fallback = max(available_dates)
        for code, raw in items.items():
            if not isinstance(raw, dict):
                continue
            text = str(code).strip()
            if len(text) != 6 or not text.isdigit():
                continue
            if str(raw.get("target_date") or "")[:10] != fallback:
                continue
            normalized = _normalize_item(text, raw)
            if normalized is not None:
                dated[text] = normalized
        stale = True
        today = fallback

    return today, dated, stale, str(payload.get("generated_at") or "")
