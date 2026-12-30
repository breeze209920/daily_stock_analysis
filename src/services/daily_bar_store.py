# -*- coding: utf-8 -*-
"""本地 ``stock_daily`` 日线的共享读取层。

K 线接口（``api/v1/endpoints/kline.py``）与主力吸筹数据层
（``src/services/capital_accumulation/data.py``）都需要「读本地日线 + 判断本地是否
停更 + 合并上游近端日线」。这两处此前各自写了一份 SQLite 查询、3 天停更阈值和合并
逻辑，字段口径与阈值容易漂移；这里收口为单一份实现。

边界：
- 只读本地库，不写业务库；
- 返回原始行（dict），由调用方决定转 DataFrame 还是留在 dict；
- 不负责实时行情合并，见 ``src/services/stock_market_data_service.py``。
"""

from __future__ import annotations

import logging
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from src.db.sqlite_connect import connect_sqlite

logger = logging.getLogger(__name__)

DB_PATH = Path(__file__).resolve().parents[2] / "data" / "stock_analysis.db"

#: 本地日线落后于「今天」超过该天数时视为停更（覆盖周末与长假前后的短间隔）。
LOCAL_STALE_DAYS = 3

#: ``stock_daily`` 与上游日线共有的基础列；合并时只保留这些列，避免上游指标列混入。
BASE_DAILY_COLUMNS = ("date", "open", "high", "low", "close", "volume", "amount", "pct_chg")


def load_local_daily_rows(stock_code: str, limit: int) -> Optional[List[Dict[str, Any]]]:
    """按日期倒序读取本地日线，最多 ``limit`` 行；无数据或库不可用时返回 ``None``。"""
    if not DB_PATH.is_file():
        return None
    try:
        connection = connect_sqlite(DB_PATH, timeout=1.0)
        try:
            rows = connection.execute(
                """
                SELECT date, open, high, low, close, volume, amount, pct_chg
                FROM stock_daily
                WHERE code = ?
                ORDER BY date DESC
                LIMIT ?
                """,
                (stock_code, max(1, int(limit))),
            ).fetchall()
        finally:
            connection.close()
    except Exception as exc:  # noqa: BLE001 - 本地缓存不可用不应阻断主流程
        logger.debug("[DailyBarStore] 本地日线读取失败 %s: %s", stock_code, exc)
        return None
    if not rows:
        return None
    return [dict(zip(BASE_DAILY_COLUMNS, row, strict=False)) for row in rows]


def parse_daily_date(value: Any) -> Optional[date]:
    """把 ``date`` / ``datetime`` / ``YYYY-MM-DD`` 字符串统一成 ``date``；无法解析返回 ``None``。"""
    if isinstance(value, datetime):
        # NaT 等 NaN 语义的时间值按无法解析处理
        return None if value != value else value.date()
    if isinstance(value, date):
        return value
    try:
        return datetime.strptime(str(value or "")[:10], "%Y-%m-%d").date()
    except ValueError:
        return None


def is_daily_stale(last_date: Any, *, today: Optional[date] = None) -> bool:
    """最后一根日线是否已停更超过 ``LOCAL_STALE_DAYS``；日期缺失或非法视为停更。"""
    parsed = parse_daily_date(last_date)
    if parsed is None:
        return True
    return parsed < (today or datetime.now().date()) - timedelta(days=LOCAL_STALE_DAYS)


def merge_daily_rows(
    local_rows: Sequence[Dict[str, Any]],
    fresh_rows: Sequence[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """按日期合并两组日线，返回升序去重结果（同日以 ``fresh_rows`` 为准）。"""
    merged: Dict[str, Dict[str, Any]] = {}
    for row in (*local_rows, *fresh_rows):
        item = {column: row.get(column) for column in BASE_DAILY_COLUMNS if column in row}
        key = str(item.get("date") or "")[:10]
        if not key:
            continue
        merged[key] = item
    return [merged[key] for key in sorted(merged)]
