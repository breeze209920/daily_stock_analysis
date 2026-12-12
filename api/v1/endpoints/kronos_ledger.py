# -*- coding: utf-8 -*-
"""「下一交易日预测」历史留存台账 API。

- ``GET /kronos/next-day-history``      近 N 天「预测 vs 实际」对照（含偏离、定级）+ 汇总统计
- ``GET /kronos/next-day-history.csv``  导出 CSV（utf-8-sig，Excel 可直接打开）

台账本身由 ``src/services/kronos/next_day_ledger.py`` 维护：不可修改、滚动保留一月，
目标交易日收盘后由后台自动回测回填真实 OHLC 与偏离。
"""

import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Query, Response
from starlette.concurrency import run_in_threadpool

from src.services.kronos.next_day_ledger import list_recent, render_csv
from src.services.kronos.next_day_ledger import stats as ledger_stats

router = APIRouter()

# 台账只读、由后台滚动回填，60s 内的重复读取没必要再查一遍库；
# 首屏会并发打这个接口，缓存 + 线程池能直接砍掉排队。
_NEXT_DAY_TTL = 60.0
_next_day_cache: dict[tuple, tuple[float, dict]] = {}
_next_day_lock = threading.Lock()


def _build_next_day_payload(days: int, code: str, limit: int) -> dict:
    items = list_recent(code=code or None, days=days, limit=limit)
    return {
        "success": True,
        "data": {
            "days": days,
            "count": len(items),
            "items": items,
            "stats": ledger_stats(days=days, code=code or None),
        },
    }


def _cached_next_day_payload(days: int, code: str, limit: int) -> dict:
    key = (days, code, limit)
    now = time.monotonic()
    with _next_day_lock:
        hit = _next_day_cache.get(key)
        if hit is not None and now - hit[0] < _NEXT_DAY_TTL:
            return hit[1]
    payload = _build_next_day_payload(days, code, limit)
    with _next_day_lock:
        _next_day_cache[key] = (now, payload)
        if len(_next_day_cache) > 64:
            for stale_key in list(_next_day_cache.keys())[:16]:
                _next_day_cache.pop(stale_key, None)
    return payload


@router.get("/next-day-history", summary="下一交易日预测 vs 实际（近一月偏离对照）")
async def get_next_day_history(
    days: int = Query(30, ge=1, le=30, description="回看天数（台账最多保留一月）"),
    code: str = Query("", description="可选：按标的过滤"),
    limit: int = Query(200, ge=1, le=1000, description="返回条数上限"),
):
    """返回留存记录 + 精度汇总。

    每条记录含：预测 OHLC（收缩后）与模型原始 OHLC、区间上下界、置信度、
    实际 OHLC（未收盘前为 null）、逐字段偏离%、偏离最大字段、以及**定级**
    （精准 / 标准 / 偏离 / 错误）。

    对比基准为「面板四价优先」：同一 (标的, 目标日) 有评分快照的面板档时，``base_*``
    （以及偏离 / 定级 / 统计）取面板四价，``base_source`` 标记为 panel；没有面板档的
    标的退回本行留存口径（``base_source`` = kronos / engine / fallback）。原始留存列
    （``pred_*`` / ``model_raw_*``）仍完整返回，供逐层归因与按来源分组。
    """
    # 台账查询是同步 DB 读，放线程池 + 60s 缓存，避免阻塞事件循环
    return await run_in_threadpool(_cached_next_day_payload, days, code, limit)


@router.get("/next-day-history.csv", summary="导出下一交易日预测台账 CSV")
async def export_next_day_history_csv(
    days: int = Query(30, ge=1, le=30, description="回看天数"),
    code: str = Query("", description="可选：按标的过滤"),
):
    """导出 CSV 文本（带 BOM），可直接用 Excel/脚本打开做本地分析。"""
    text = "\ufeff" + render_csv(days=days, code=code or None)
    filename = f"kronos_next_day_ledger_{days}d.csv"
    return Response(
        content=text,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ────────────────────────────────────────────────────────────────────────────
# 入库后实时风控：固定预测区间 × 当日运行高/低/最新
# ────────────────────────────────────────────────────────────────────────────
#
# 定位：台账写入之后（不是写入之前），盯盘面板用它把「上一交易日收盘生成的固定
# 预测」与「当前交易日实时行情」放在同一行，实时判断市场是否已走出预测区间。
#
# 与 ``jiayi-score/live`` 的分工：
#   · 后者服务个股卡片，只覆盖调用方传进来的 1~20 只、可带调用方的参考四价；
#   · 本接口服务台账面板，按目标交易日批量取「当天有预测留存」的标的，
#     预测值一律以台账基准口径为准（与上面的历史表同源），不做第二套口径。
#
# 收盘口径：目标日收盘后 ``build_live_monitor`` 会把 ``is_trading`` 置 False、
# session 归一为 postmarket/non_trading，本接口据此把该行标记为 ``final=True``，
# 前端停止轮询并展示「已收盘 · 当日最终值（不再刷新）」；最终偏差优先用台账
# ``actual_*``（盘后回填），未回填时才退回最后一笔实时行情并显式标注来源。

_LIVE_TTL = 3.0
_live_cache: Dict[tuple, tuple] = {}
_live_lock = threading.Lock()


def _num(value: Any) -> Optional[float]:
    """取「真的有值」的正数：None/空串/NaN/非正价一律视为缺失。"""
    if isinstance(value, bool) or value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if out != out or out <= 0:
        return None
    return out


def _first_num(*values: Any) -> Optional[float]:
    for value in values:
        num = _num(value)
        if num is not None:
            return num
    return None


def _ledger_dev(actual: Optional[float], pred: Optional[float]) -> Optional[float]:
    """台账口径偏离（%）：(预测 − 实际) / 实际 × 100，与 next_day_ledger 保持一致。"""
    if actual is None or pred is None or actual == 0:
        return None
    return round((pred - actual) / actual * 100.0, 2)


def _live_prediction(row: Dict[str, Any]) -> Dict[str, Any]:
    """把台账行整理成 ``build_live_monitor`` 需要的固定预测形状（面板口径优先）。"""
    return {
        "open": _first_num(row.get("display_open"), row.get("base_open"), row.get("pred_open")),
        "high": _first_num(row.get("display_high"), row.get("base_high"), row.get("pred_high")),
        "low": _first_num(row.get("display_low"), row.get("base_low"), row.get("pred_low")),
        "close": _first_num(row.get("display_close"), row.get("base_close"), row.get("pred_close")),
        "prev_close": _num(row.get("anchor_close")),
        "target_date": str(row.get("target_date") or "")[:10] or None,
    }


def _quote_dict(quote: Any) -> Dict[str, Any]:
    if quote is None:
        return {}
    if isinstance(quote, dict):
        return quote
    dump = getattr(quote, "model_dump", None)
    if callable(dump):
        try:
            return dump()
        except Exception:  # noqa: BLE001 - 行情对象异常按缺失处理
            return {}
    return {}


def _phase_of(monitor: Dict[str, Any]) -> str:
    session = str(monitor.get("session") or "unknown")
    if monitor.get("is_trading"):
        return "trading"
    if session in ("postmarket", "non_trading"):
        return "closed"
    if session == "premarket":
        return "premarket"
    return "unknown"


def _risk_level(monitor: Dict[str, Any], phase: str, comparable: bool) -> str:
    if phase == "closed":
        return "closed"
    if phase == "premarket" or not monitor.get("live_available"):
        return "pending"
    if not comparable:
        return "pending"
    compare = monitor.get("compare") or {}
    if compare.get("breached") == "below":
        return "danger"
    if any(w.get("level") == "danger" for w in monitor.get("warnings") or []):
        return "danger"
    if compare.get("breached") == "above":
        return "warn"
    if any(w.get("level") == "warn" for w in monitor.get("warnings") or []):
        return "warn"
    return "normal"


def _final_deviation(row: Dict[str, Any], monitor: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """收盘后的最终偏差：优先台账 ``actual_*``（盘后回填），否则退回实时行情。"""
    if not all(row.get(key) for key in ("actual_open", "actual_high", "actual_low", "actual_close")):
        dynamic = monitor.get("dynamic") or {}
        actual = {
            "open": _num(dynamic.get("open")),
            "high": _num(dynamic.get("high")),
            "low": _num(dynamic.get("low")),
            "close": _num(dynamic.get("last")),
        }
        source = "live"
    else:
        actual = {
            "open": _num(row.get("actual_open")), "high": _num(row.get("actual_high")),
            "low": _num(row.get("actual_low")), "close": _num(row.get("actual_close")),
        }
        source = "actual"
    if actual["close"] is None:
        return None
    prediction = _live_prediction(row)
    return {
        "source": source,
        "actual": actual,
        "open_pct": _ledger_dev(actual["open"], prediction["open"]),
        "high_pct": _ledger_dev(actual["high"], prediction["high"]),
        "low_pct": _ledger_dev(actual["low"], prediction["low"]),
        "close_pct": _ledger_dev(actual["close"], prediction["close"]),
    }


def _build_live_item(
    row: Dict[str, Any], quote: Any, *, band_warn_pct: float,
) -> Dict[str, Any]:
    from src.services.next_day_live_monitor import build_live_monitor

    prediction = _live_prediction(row)
    monitor = build_live_monitor(prediction, _quote_dict(quote), band_warn_pct=band_warn_pct)
    compare = monitor.get("compare") or {}
    dynamic = monitor.get("dynamic") or {}
    phase = _phase_of(monitor)
    comparable = bool(compare.get("comparable"))
    risk_level = _risk_level(monitor, phase, comparable)
    final = phase == "closed"
    return {
        "stock_code": str(row.get("stock_code") or "").strip().upper(),
        "stock_name": row.get("stock_name"),
        "target_date": prediction["target_date"],
        "phase": phase,
        "final": final,
        "risk_level": risk_level,
        "alerts": monitor.get("warnings") or [],
        "prediction": prediction,
        "track": {
            "open": _num(dynamic.get("open")),
            "high": _num(dynamic.get("high")),
            "low": _num(dynamic.get("low")),
            "last": _num(dynamic.get("last")),
            "prev_close": _num(dynamic.get("prev_close")),
            "change_pct": dynamic.get("change_pct"),
            "trade_date": dynamic.get("trade_date"),
            "updated_at": dynamic.get("updated_at"),
            "stale_seconds": dynamic.get("stale_seconds"),
            "data_source": dynamic.get("data_source"),
        },
        "breach": {
            "position": compare.get("breached"),
            "high_pct": compare.get("high_pct"),
            "low_pct": compare.get("low_pct"),
            "last_pct": compare.get("last_pct"),
            "range_position_pct": compare.get("range_position_pct"),
            "band_covered": compare.get("band_covered"),
        },
        "final_deviation": _final_deviation(row, monitor) if final else None,
    }


def _resolve_target_day(rows: List[Dict[str, Any]], requested: str) -> str:
    if requested:
        return requested[:10]
    days = sorted(
        {str(r.get("target_date") or "")[:10] for r in rows if r.get("target_date")}, reverse=True)
    today = date.today().isoformat()
    if today in days:
        return today
    return days[0] if days else today


def _quote_many(codes: List[str]) -> Dict[str, Any]:
    """批量取实时行情：小并发 + 单只失败不拖垮整批（行情源本就有 TTL 缓存）。"""
    from src.services.kline_service import fetch_realtime_quote

    if not codes:
        return {}

    def _one(code: str) -> tuple:
        try:
            return code, fetch_realtime_quote(code)
        except Exception:  # noqa: BLE001 - 单只不可用按缺失展示
            return code, None

    with ThreadPoolExecutor(max_workers=min(8, len(codes))) as pool:
        return dict(pool.map(_one, codes))


def _build_live_payload(
    target_date: str, code: str, limit: int, band_warn_pct: float,
) -> Dict[str, Any]:
    started = time.monotonic()
    rows = list_recent(code=code or None, days=7, limit=2000)
    day = _resolve_target_day(rows, target_date)
    rows = [
        r for r in rows
        if str(r.get("target_date") or "")[:10] == day
    ]
    # 同一标的同一目标日只保留最新一条（与四价强弱榜口径一致）
    seen: set = set()
    picked: List[Dict[str, Any]] = []
    for row in rows:
        stock = str(row.get("stock_code") or "").strip().upper().split(".")[0]
        if not stock or stock in seen:
            continue
        seen.add(stock)
        picked.append(row)
        if len(picked) >= limit:
            break

    codes = [str(r.get("stock_code") or "").strip().upper().split(".")[0] for r in picked]
    quotes = _quote_many(codes)
    items = [
        _build_live_item(row, quotes.get(code), band_warn_pct=band_warn_pct)
        for row, code in zip(picked, codes, strict=True)
    ]

    summary = {
        "monitored": len(items),
        "trading": sum(1 for it in items if it["phase"] == "trading"),
        "closed": sum(1 for it in items if it["phase"] == "closed"),
        "breached_high": sum(1 for it in items if (it["breach"] or {}).get("position") == "above"),
        "breached_low": sum(1 for it in items if (it["breach"] or {}).get("position") == "below"),
        "alerting": sum(1 for it in items if it["risk_level"] in ("danger", "warn")),
        "pending": sum(1 for it in items if it["risk_level"] == "pending"),
    }
    first_phase = items[0]["phase"] if items else "unknown"
    return {
        "target_date": day,
        "session": first_phase,
        "is_trading": first_phase == "trading",
        "updated_at": max(
            (str((it.get("track") or {}).get("updated_at") or "") for it in items), default=""
        ) or None,
        "latency_ms": round((time.monotonic() - started) * 1000.0, 1),
        "summary": summary,
        "items": items,
    }


def _cached_live_payload(
    target_date: str, code: str, limit: int, band_warn_pct: float,
) -> Dict[str, Any]:
    key = (target_date, code, limit, round(float(band_warn_pct), 3))
    now = time.monotonic()
    with _live_lock:
        hit = _live_cache.get(key)
        if hit is not None and now - hit[0] < _LIVE_TTL:
            return hit[1]
    payload = _build_live_payload(target_date, code, limit, band_warn_pct)
    with _live_lock:
        _live_cache[key] = (now, payload)
        if len(_live_cache) > 64:
            for stale_key in list(_live_cache.keys())[:16]:
                _live_cache.pop(stale_key, None)
    return payload


@router.get("/next-day-live", summary="入库后实时风控：预测区间 × 当日运行高/低/最新")
async def get_next_day_live(
    target_date: str = Query("", description="目标交易日；缺省取今天（无今日台账则取最新目标日）"),
    code: str = Query("", description="可选：只看该标的"),
    limit: int = Query(40, ge=1, le=80, description="最多监控多少只（按台账倒序）"),
    band_warn_pct: float = Query(
        default=0.3, ge=0.0, le=5.0,
        description="实时价距预测区间上下沿不足该比例（%）时给「接近」提示"),
):
    """把「台账固定预测」与「当前交易日实时行情」拼成实时风控视图。

    每只标的返回：当前交易日运行高 / 低 / 最新、涨跌幅、行情时间；预测四价与
    区间；突破状态（``above`` / ``below`` / ``inside``）；风险级别
    （``danger`` / ``warn`` / ``normal`` / ``pending`` / ``closed``）与可读提醒。

    收盘后（``phase=closed``）该行 ``final=True``，``final_deviation`` 给出最终
    四价偏差（优先台账 ``actual_*``，未回填时才退回实时行情并标 ``source=live``）；
    前端据此停止轮询，历史记录仍留在 ``next-day-history`` 表中。
    """
    limit = min(int(limit), 80)
    return await run_in_threadpool(
        lambda: {
            "success": True,
            "data": _cached_live_payload(target_date, code.strip().upper(), limit, band_warn_pct),
        }
    )
