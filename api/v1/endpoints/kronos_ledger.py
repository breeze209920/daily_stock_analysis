# -*- coding: utf-8 -*-
"""「下一交易日预测」历史留存台账 API。

- ``GET /kronos/next-day-history``      近 N 天「预测 vs 实际」对照（含偏离、定级）+ 汇总统计
- ``GET /kronos/next-day-history.csv``  导出 CSV（utf-8-sig，Excel 可直接打开）

台账本身由 ``src/services/kronos/next_day_ledger.py`` 维护：不可修改、滚动保留一月，
目标交易日收盘后由后台自动回测回填真实 OHLC 与偏离。
"""

import threading
import time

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
