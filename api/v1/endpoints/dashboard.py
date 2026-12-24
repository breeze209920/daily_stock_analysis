# -*- coding: utf-8 -*-
"""智能体盯盘大屏聚合接口。

- ``GET /dashboard/capabilities``        能力开关（天气 / 爬虫 / 周报 / 四价预测）
- ``GET /dashboard/weekly/{code}``       个股周报（标准化周线 OHLC + 指标，支持 refresh）
- ``GET /dashboard/ohlc-forecast/{code}`` 推理研判 → OHLC 四价预测 + 偏差校验
- ``GET /dashboard/ohlc-accuracy``       预测 vs 实际精度汇总（复用 Kronos 台账）

设计约束：
- 取数沿用既有 K 线通道（``kline._fetch_daily_bars``），不新增数据源；
- 周报走本地标准化快照（TTL 15 分钟），``refresh=true`` 强制重算；
- 四价预测是纯计算 + 既有台账，不额外触发模型推理，接口保持低延迟。
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Any, Dict, Optional

import pandas as pd
from fastapi import APIRouter, HTTPException, Query
from starlette.concurrency import run_in_threadpool

from src.services import dashboard_features
from src.services.batch_singleflight import BatchSingleFlight
from src.services.ohlc_forecast import build_ohlc_forecast, price_limit_pct_for
from src.services.weekly_report import (
    DEFAULT_TTL_SECONDS,
    build_weekly_report,
    load_weekly_report,
    save_weekly_report,
)

logger = logging.getLogger(__name__)
router = APIRouter()

# 四价预测短缓存：同一标的 30s 内重复打开大屏不重复算信号
_FORECAST_TTL_SECONDS = 30.0
_forecast_cache: Dict[str, tuple] = {}
_forecast_lock = threading.Lock()
# 缓存冷启动/过期瞬间的并发请求合并：同一标的只有一次真正重算。
# 复用项目已有的 BatchSingleFlight（失败时等待者自行执行、超时退化为独立计算），
# 避免多请求同时穿透到多次日线取数 + 大盘锚取数（cache stampede）。
_forecast_flight = BatchSingleFlight("dashboard-ohlc-forecast", max_entries=128)

# 精度汇总缓存：stats(days=30) 对 16 万行级台账现算（实测串行 >20s），
# 精度口径按天更新，60s 内复用同一结果 + 并发合并，避免单接口拖垮健康探针。
_ACCURACY_TTL_SECONDS = 60.0
_accuracy_cache: Dict[tuple, tuple] = {}
_accuracy_lock = threading.Lock()
_accuracy_flight = BatchSingleFlight("dashboard-ohlc-accuracy", max_entries=64)


def _fetch_daily(code: str, days: int):
    """复用 K 线接口的日线通道（含缓存 / fallback / 指数通道）。"""
    from api.v1.endpoints.kline import _fetch_daily_bars

    return _fetch_daily_bars(code, days)


def _stock_name(code: str) -> Optional[str]:
    try:
        from api.v1.endpoints.kline import _get_stock_name

        return _get_stock_name(code)
    except Exception:  # noqa: BLE001 - 名称是展示增强，失败回退代码
        return None


def _market_index_code(code: str) -> str:
    """个股四价预测的大盘锚标的：A 股个股统一用上证指数。

    指数自身不再二次锚定；港股 / 美股没有对应的指数日线通道，返回空串按个股口径计算。
    """
    key = (code or "").strip().upper()
    if not key or key.startswith(("HK", "US", "KS")):
        return ""
    from api.v1.endpoints.kline import _cn_index_symbol

    if _cn_index_symbol(key):
        return ""
    digits = key[2:] if key[:2] in {"SH", "SZ", "BJ"} else key
    return "SH000001" if digits.isdigit() and len(digits) == 6 else ""


def _df_to_rows(frame: Optional[pd.DataFrame]) -> list:
    """DataFrame → 标准 OHLC 行（date/open/high/low/close/volume）。"""
    if frame is None or frame.empty or "date" not in frame.columns:
        return []
    work = frame.copy()
    work["date"] = pd.to_datetime(work["date"], errors="coerce")
    work = work.dropna(subset=["date"]).sort_values("date")
    rows = []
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


def _build_weekly(code: str, *, refresh: bool) -> Dict[str, Any]:
    if not refresh:
        cached = load_weekly_report(code, max_age_seconds=DEFAULT_TTL_SECONDS)
        if cached is not None:
            cached["cache_hit"] = True
            return cached

    frame, source = _fetch_daily(code, 520)
    rows = _df_to_rows(frame)
    if not rows:
        raise HTTPException(status_code=503, detail=f"{code} 日线数据暂不可用，无法生成周报")
    report = build_weekly_report(rows, code=code, name=_stock_name(code), source=source)
    report["cache_hit"] = False
    if report.get("available"):
        save_weekly_report(report)
    return report


def _reasoning_from_signal(frame: pd.DataFrame) -> Dict[str, Any]:
    """用既有 KLinePredictor 多周期共振结果作为「智能体研判」输入。"""
    work = frame.copy()
    work = work.rename(columns={"date": "timestamps"})
    work["timestamps"] = pd.to_datetime(work["timestamps"], errors="coerce")
    work = work.dropna(subset=["timestamps"]).sort_values("timestamps").reset_index(drop=True)
    try:
        from src.core.kline_predictor import KLinePredictor

        signal = KLinePredictor(rr_threshold=1.5).evaluate_signal(work)
    except Exception as exc:  # noqa: BLE001 - 信号失败时四价退回中性
        logger.warning("[dashboard] %s 推理信号计算失败: %s", "ohlc", exc)
        return {"available": False, "score": 50.0, "weekly_trend": "flat", "error": str(exc)[:200]}
    weekly = signal.get("weekly") or {}
    return {
        "available": True,
        "score": signal.get("score"),
        "action": signal.get("action"),
        "weekly_trend": weekly.get("trend", "flat"),
        "weekly_macd_bullish": bool(weekly.get("macd_bullish")),
        "metrics": signal.get("metrics") or {},
        "signal_detail": (signal.get("signal_detail") or [])[:6],
    }


def _ledger_context(code: str, days: int = 30) -> Dict[str, Any]:
    """既有台账的偏差校验上下文（预测 vs 实际真实 OHLC）。"""
    try:
        from src.services.kronos.next_day_ledger import list_recent, stats

        return {
            "available": True,
            "stats": stats(days=days, code=code),
            "recent": list_recent(code=code, days=days, limit=8),
        }
    except Exception as exc:  # noqa: BLE001 - 台账是校验增强，读取失败不阻断预测
        logger.warning("[dashboard] %s 台账读取失败: %s", code, exc)
        return {"available": False, "stats": None, "recent": [], "error": str(exc)[:200]}


def _build_forecast(code: str) -> Dict[str, Any]:
    frame, source = _fetch_daily(code, 160)
    rows = _df_to_rows(frame)
    if len(rows) < 2:
        raise HTTPException(status_code=503, detail=f"{code} 日线数据不足，无法生成四价预测")
    reasoning = _reasoning_from_signal(frame)
    # 大盘指数 OHLC 是个股四价的波动 / 动量锚：取数失败只降级为个股口径，不阻断预测。
    market_code = _market_index_code(code)
    market_rows = []
    if market_code:
        try:
            market_frame, _ = _fetch_daily(market_code, 60)
            market_rows = _df_to_rows(market_frame)
        except Exception as exc:  # noqa: BLE001 - 大盘锚是增强项，失败不阻断
            logger.warning("[dashboard] %s 大盘锚 %s 取数失败，按个股口径预测: %s", code, market_code, exc)
    forecast = build_ohlc_forecast(
        rows,
        reasoning,
        code=code,
        price_limit_pct=price_limit_pct_for(code),
        market_bars=market_rows,
        market_code=market_code,
    )
    forecast["source"] = source
    forecast["reasoning_detail"] = reasoning
    forecast["deviation"] = _ledger_context(code)
    return forecast


@router.get("/capabilities", summary="盯盘大屏能力开关")
def get_capabilities() -> Dict[str, Any]:
    return {"success": True, "data": dashboard_features.capabilities()}


@router.get("/weekly/{code}", summary="个股周报（标准化周线 OHLC）")
async def get_weekly_report(
    code: str,
    refresh: bool = Query(False, description="强制重算，忽略本地快照"),
) -> Dict[str, Any]:
    if not dashboard_features.weekly_report_enabled():
        raise HTTPException(status_code=404, detail="个股周报已按配置停用（DSA_WEEKLY_REPORT_ENABLED=false）")
    report = await run_in_threadpool(_build_weekly, code, refresh=refresh)
    return {"success": True, "data": report}


@router.get("/ohlc-forecast/{code}", summary="推理研判 → OHLC 四价预测")
async def get_ohlc_forecast(
    code: str,
    refresh: bool = Query(False, description="忽略 30s 短缓存，强制重算"),
) -> Dict[str, Any]:
    if not dashboard_features.ohlc_forecast_enabled():
        raise HTTPException(status_code=404, detail="OHLC 四价预测已按配置停用（DSA_OHLC_FORECAST_ENABLED=false）")
    key = code.strip().upper()
    now = time.monotonic()
    if not refresh:
        with _forecast_lock:
            hit = _forecast_cache.get(key)
            if hit is not None and now - hit[0] < _FORECAST_TTL_SECONDS:
                return {"success": True, "data": hit[1]}

    def _recompute() -> Dict[str, Any]:
        # 同 key 的并发冷请求共享一次重算；首次请求之外不重复取数。
        payload = _build_forecast(code)
        with _forecast_lock:
            _forecast_cache[key] = (time.monotonic(), payload)
        return payload

    data = await run_in_threadpool(_forecast_flight.run, key, _recompute)
    return {"success": True, "data": data}


@router.get("/ohlc-accuracy", summary="预测 vs 实际精度汇总")
async def get_ohlc_accuracy(
    days: int = Query(30, ge=1, le=30),
    code: str = Query("", description="可选：按标的过滤"),
) -> Dict[str, Any]:
    """复用 Kronos 台账的定级 / MAPE / 命中率 / 区间覆盖率，作为四价精度验收口径。"""

    def _load() -> Dict[str, Any]:
        from src.services.kronos.next_day_ledger import stats

        key = (days, code or "")
        now = time.monotonic()
        with _accuracy_lock:
            hit = _accuracy_cache.get(key)
            if hit is not None and now - hit[0] < _ACCURACY_TTL_SECONDS:
                return hit[1]

        def _compute() -> Dict[str, Any]:
            result = stats(days=days, code=code or None)
            with _accuracy_lock:
                _accuracy_cache[key] = (time.monotonic(), result)
                if len(_accuracy_cache) > 128:
                    _accuracy_cache.clear()
            return result

        return _accuracy_flight.run(key, _compute)

    try:
        payload = await run_in_threadpool(_load)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=503, detail=f"台账读取失败：{str(exc)[:200]}") from exc
    return {
        "success": True,
        "data": {
            "schema_version": 1,
            "source": "kronos-next-day-ledger",
            "days": days,
            "code": code or None,
            "metrics": payload,
        },
    }
