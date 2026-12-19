# -*- coding: utf-8 -*-
"""盯盘 Agent 的行情取数适配层。

沿用既有 K 线日线通道（含缓存 / 多源 fallback / 指数通道），不新增数据源。
取数失败返回空列表与 ``unavailable`` 来源标记，由 Agent 自行降级，不抛错。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

DEFAULT_DAILY_DAYS = 180


def frame_to_rows(frame: Any) -> List[Dict[str, Any]]:
    """DataFrame → 标准 OHLCV 行（date/open/high/low/close/volume）。"""
    if frame is None or getattr(frame, "empty", True):
        return []
    columns = getattr(frame, "columns", None)
    if columns is None or "date" not in columns:
        return []
    import pandas as pd

    work = frame.copy()
    work["date"] = pd.to_datetime(work["date"], errors="coerce")
    work = work.dropna(subset=["date"]).sort_values("date")
    rows: List[Dict[str, Any]] = []
    for record in work.to_dict("records"):
        day = record.get("date")
        rows.append({
            "date": day.strftime("%Y-%m-%d") if hasattr(day, "strftime") else str(day)[:10],
            "open": record.get("open"),
            "high": record.get("high"),
            "low": record.get("low"),
            "close": record.get("close"),
            "volume": record.get("volume"),
        })
    return rows


def load_daily_rows(code: str, days: int = DEFAULT_DAILY_DAYS) -> Tuple[List[Dict[str, Any]], str]:
    """按代码加载日线：返回 (rows, source)；失败时 rows 为空、source=unavailable。"""
    try:
        from src.services.daily_bar_fetch import fetch_daily_bars

        frame, source = fetch_daily_bars(code, days)
        rows = frame_to_rows(frame)
        if not rows:
            return [], "unavailable"
        return rows, str(source or "unknown")
    except Exception as exc:  # noqa: BLE001 - 取数失败由各 Agent 自行降级
        logger.warning("[monitor-agents] %s 日线取数失败: %s", code, exc)
        return [], "unavailable"


def resolve_market_code(code: str) -> str:
    """A 股个股统一用上证指数作为大盘锚；指数自身 / 港美股返回空串。"""
    key = (code or "").strip().upper()
    if not key or key.startswith(("HK", "US", "KS")):
        return ""
    from src.services.daily_bar_fetch import cn_index_symbol

    if cn_index_symbol(key):
        return ""
    digits = key[2:] if key[:2] in {"SH", "SZ", "BJ"} else key
    return "SH000001" if digits.isdigit() and len(digits) == 6 else ""


def load_market_rows(code: str) -> Tuple[List[Dict[str, Any]], str]:
    market_code = resolve_market_code(code)
    if not market_code:
        return [], ""
    rows, source = load_daily_rows(market_code, DEFAULT_DAILY_DAYS)
    return (rows, market_code) if rows else ([], market_code)


def optional_kronos_reference(code: str) -> Optional[Dict[str, Any]]:
    """读取 Kronos 最新可用台账四价，作为 OHLC 集成的「模型参考通道」。

    只读台账、不触发模型推理；无留存或读取失败返回 None，由 OhlcAgent 自行降级。
    时效性（目标日必须晚于最新 K 线）与锚点一致性在 OhlcAgent 侧校验。
    """
    try:
        from src.services.kronos.next_day_ledger import latest_forecast_full

        payload = latest_forecast_full(code)
    except Exception as exc:  # noqa: BLE001 - 模型参考是增强项，失败不影响集成
        logger.debug("[monitor-agents] Kronos 台账参考读取失败: %s", exc)
        return None
    return dict(payload) if isinstance(payload, dict) else None


def optional_ledger_calibration(code: str) -> Optional[Dict[str, Any]]:
    """读取 Kronos 台账偏差，折算推理倾向阻尼；无样本或读取失败返回 None。"""
    try:
        from src.services.kronos.next_day_ledger import stats

        payload = stats(days=30, code=code)
    except Exception as exc:  # noqa: BLE001 - 台账是增强项，失败不影响预测
        logger.debug("[monitor-agents] 台账读取失败，跳过阻尼: %s", exc)
        return None
    verified = payload.get("verified") if isinstance(payload, dict) else None
    mape = payload.get("mape_mean_pct") if isinstance(payload, dict) else None
    if not isinstance(verified, int) or verified < 10 or not isinstance(mape, (int, float)):
        return None
    # 历史 MAPE 超过 1% 开始收敛倾向，最多收敛到 60%；样本越多收敛越稳定。
    damping = max(0.6, min(1.0, 1.0 - (float(mape) - 1.0) * 0.08))
    return {
        "damping": round(damping, 4),
        "mape_mean_pct": round(float(mape), 3),
        "verified": verified,
        "window_days": 30,
    }
