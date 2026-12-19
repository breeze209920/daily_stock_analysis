# -*- coding: utf-8 -*-
"""模拟交易用的「预测高低点」取数与限价换算（与预测面板「下一交易日」卡片同口径）。

背景
    自动操盘原先一律用市价单成交，成交价随行就市，与个股预测无关；预测高低点只进了
    「买点时机评分 / 止盈参考」，没参与真实成交。本模块把两者打通：所有自动买卖都
    换算成**以预测高低点为准的限价单**，只有价格走到预测值附近才成交。

数据来源
    ``forecast_service.forecast_klines``（与前端面板完全相同的链路与缓存），因此这里取到的
    ``next_day_high`` / ``next_day_low`` 就是用户在面板上看到的「最高 / 最低」。
    取不到（推理失败、数据不足）返回 ``None``——调用方据此**不开新仓**。

价位口径（关键）
    用户要求「不能直接打在预测值上，否则等不到成交」，因此限价要向可成交侧内缩一段容差::

        买入限价 = 预测最低 × (1 + tol)     # 略高于预测最低 → 价格靠近低点即可成交
        卖出限价 = 预测最高 × (1 − tol)     # 略低于预测最高 → 价格靠近高点即可成交

    ``tol`` 由 ``SIM_PRED_TOL_PCT`` 控制（默认 0.3，即 0.3%）；取整到 0.01 元报价网格。
"""

from __future__ import annotations

import logging
import os
import threading
import time
from datetime import date, datetime, timedelta
from typing import Any, Optional
from zoneinfo import ZoneInfo

logger = logging.getLogger(__name__)

# 容差（百分比）：向「可成交」方向内缩，避免限价正好压在预测值上永远不成交
DEFAULT_TOL_PCT = float(os.getenv("SIM_PRED_TOL_PCT", "0.3") or 0.3)
# ── 非对称缓冲（2026-10-14 台账证据）────────────────────────────────────────
# 600623 华谊集团近一月留存：**最高包住率 0% / 最高 MAPE 1.97%**，**最低包住率 100% / 最低 MAPE 0.38%**
# —— 即「预测最高几乎必然低于实际最高」「预测最低几乎必然低于实际最低」。于是：
#   · 卖侧按预测最高挂单 → 永远够不到（卖不出）；
#   · 买侧按预测最低挂单 → 永远等不到那么低（买不进）。
# 故买卖两侧改用**各自的、更大的**缓冲：买 = 预测最低 ×(1+buy)，卖 = 预测最高 ×(1−sell)。
# 两者可用环境变量覆盖；显式传 tol_pct 时仍按传入值（保持调用方语义）。
DEFAULT_BUY_TOL_PCT = float(os.getenv("SIM_PRED_BUY_TOL_PCT", "0.5") or 0.5)
DEFAULT_SELL_TOL_PCT = float(os.getenv("SIM_PRED_SELL_TOL_PCT", "2.0") or 2.0)
# 进程内缓存 TTL：forecast_service 自身有 5 分钟结果缓存，这里再挡一层重复调用
_CACHE_TTL_SECONDS = float(os.getenv("SIM_PRED_CACHE_TTL_SECONDS", "120") or 120)
_CACHE_MAX = 256

_cache: dict[str, tuple[float, Optional[dict[str, Any]]]] = {}
_lock = threading.Lock()


def _round_tick(value: float) -> float:
    """A 股报价网格：0.01 元。"""
    return round(float(value) + 1e-9, 2)


def _cache_session_token() -> str:
    """盘中/盘后会话边界（Asia/Shanghai 15:00），与 Kronos 预测缓存口径一致。

    同一交易日的盘中预测与收盘后预测可能给出不同的次日高低点；缓存键只按代码
    区分会让收盘后自动操盘继续用盘中的限价，故把会话并入缓存键。
    """
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    session = "postclose" if now.hour >= 15 else "preclose"
    return f"{now.date().isoformat()}:{session}"


def _positive(value: Any) -> Optional[float]:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if result != result or result <= 0:  # NaN / 非正
        return None
    return result


def _date_token(value: Any) -> Optional[str]:
    """Normalize provider date/datetime values to an ISO trading date."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    token = str(value).strip()[:10]
    try:
        return date.fromisoformat(token).isoformat()
    except ValueError:
        return None


def next_trading_date(anchor: Any, market: str = "cn") -> Optional[str]:
    """Return the first trading day strictly after ``anchor``."""
    token = _date_token(anchor)
    if token is None:
        return None
    cursor = date.fromisoformat(token)
    try:
        from src.core.trading_calendar import is_market_open

        for _ in range(14):
            cursor += timedelta(days=1)
            if is_market_open(market, cursor):
                return cursor.isoformat()
    except Exception:  # noqa: BLE001 - calendar failure falls back to weekdays
        cursor = date.fromisoformat(token)
        for _ in range(14):
            cursor += timedelta(days=1)
            if cursor.weekday() < 5:
                return cursor.isoformat()
    return None


def _forecast_ohlc(summary: dict[str, Any]) -> Optional[dict[str, float]]:
    """Validate the complete predicted bar before any level can reach execution."""
    values = {
        field: _positive(summary.get(f"next_day_{field}"))
        for field in ("open", "high", "low", "close")
    }
    if any(value is None for value in values.values()):
        return None
    open_price = float(values["open"])
    high = float(values["high"])
    low = float(values["low"])
    close = float(values["close"])
    if (
        high < max(open_price, close)
        or low > min(open_price, close)
        or high < low
    ):
        return None
    return {
        "open": open_price,
        "high": high,
        "low": low,
        "close": close,
    }


def fetch_levels(symbol: str, *, use_cache: bool = True) -> Optional[dict[str, Any]]:
    """取该标的「下一交易日」预测的最高 / 最低。

    Returns:
        ``{"low": float, "high": float, "base_close": float|None, "target_date": str|None,
        "source": str}``；取不到或不可用时返回 ``None``。
    """
    code = str(symbol or "").strip()
    if not code:
        return None

    now = time.monotonic()
    cache_key = f"{code}|{_cache_session_token()}"
    if use_cache:
        with _lock:
            hit = _cache.get(cache_key)
        if hit is not None and now - hit[0] < _CACHE_TTL_SECONDS:
            return hit[1]

    levels = _fetch_from_forecast(code)

    with _lock:
        if len(_cache) >= _CACHE_MAX:
            oldest = sorted(_cache.items(), key=lambda item: item[1][0])[: _CACHE_MAX // 2]
            for key, _ in oldest:
                _cache.pop(key, None)
        _cache[cache_key] = (now, levels)
    return levels


def _fetch_from_forecast(code: str) -> Optional[dict[str, Any]]:
    try:
        from src.services.kronos.service import forecast_service

        result = forecast_service.forecast_klines(
            code, lookback=180, pred_len=3, model_type="kronos-mini",
            temperature=0.30, top_p=0.88, sample_count=5, apply_price_limit=True,
        )
    except Exception as exc:  # noqa: BLE001 - 预测失败不允许中断自动操盘
        logger.warning("[sim_pred] %s 预测取数失败: %s", code, exc)
        return None
    if not result or not result.get("success"):
        return None

    summary = result.get("summary") or {}
    ohlc = _forecast_ohlc(summary)
    if ohlc is None:
        return None
    as_of_date = _date_token(result.get("as_of_date") or summary.get("as_of_date"))
    target_date = _date_token(result.get("next_trading_date") or summary.get("target_date"))
    if target_date is None and as_of_date is not None:
        target_date = next_trading_date(as_of_date)
    if target_date is None:
        return None
    if as_of_date is not None and target_date <= as_of_date:
        return None
    base_close = ohlc["close"]
    freshness = summary.get("data_freshness") or {}
    return {
        "open": round(ohlc["open"], 3),
        "high": round(ohlc["high"], 3),
        "low": round(ohlc["low"], 3),
        "close": round(ohlc["close"], 3),
        "base_close": round(base_close, 3),
        "target_date": target_date,
        "as_of_date": as_of_date,
        "predicted_at": result.get("generated_at"),
        "market_phase": freshness.get("market_phase"),
        # 降级（锚点过期）时不参与成交决策：那组高低点本身就是错口径
        "degraded": bool(freshness.get("intraday_degraded")),
        "source": summary.get("data_source") or "",
    }


def aligned_limit(
    side: str,
    levels: Optional[dict[str, Any]],
    *,
    tol_pct: Optional[float] = None,
) -> Optional[float]:
    """把预测高低点换算成可成交侧的限价。

    - 买入：``预测最低 × (1 + buy_tol)``（向上让开，避免挂在永远到不了的低点）
    - 卖出：``预测最高 × (1 − sell_tol)``（向下让开，避免挂在够不着的高点）
    - 预测缺失 / 降级 → ``None``

    缓冲默认**非对称**（``SIM_PRED_BUY_TOL_PCT`` / ``SIM_PRED_SELL_TOL_PCT``；
    台账证据见文件头注释）；显式传 ``tol_pct`` 时两侧都用该值。
    """
    if not levels or levels.get("degraded"):
        return None
    clean_side = str(side or "").strip().lower()
    if tol_pct is None:
        tol = DEFAULT_BUY_TOL_PCT if clean_side == "buy" else DEFAULT_SELL_TOL_PCT
    else:
        tol = float(tol_pct)
    tol = max(0.0, tol) / 100.0
    if clean_side == "buy":
        raw = _positive(levels.get("low"))
        return _round_tick(raw * (1.0 + tol)) if raw is not None else None
    if clean_side == "sell":
        raw = _positive(levels.get("high"))
        return _round_tick(raw * (1.0 - tol)) if raw is not None else None
    return None


def clear_cache() -> None:
    """测试/排障用：清空进程内缓存。"""
    with _lock:
        _cache.clear()
