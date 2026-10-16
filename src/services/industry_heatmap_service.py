# -*- coding: utf-8 -*-
"""全行业分类热力图：``stock_basic`` 行业归属 × ``warehouse.daily_bars`` 当日行情聚合。

数据链路（全部走本地离线数据，不依赖外网）：

1. Mongo ``stock_basic`` 提供 ``code -> (name, industry)`` 归属词典（进程级缓存 1h）；
2. DuckDB ``data/warehouse.duckdb`` 的 ``daily_bars`` 提供最新交易日逐票涨跌幅与成交额；
3. 按 ``industry`` 等权平均涨跌幅、累加成交额与涨跌家数，输出**全部**行业。

口径说明：

- 行业涨跌幅 = 成分股 ``pct_chg`` 等权平均（与东财行业板块口径一致，不做市值加权）；
- 只有 ``pct_chg`` 非空的个股计入均值和涨跌家数（停牌/缺数据的票只累加成交额）；
- 成分股数低于 ``min_members`` 的行业默认剔除，避免 1~2 只票的行业制造噪声；
- ``stock_basic`` 中 ``industry`` 为空的个股（约 16%）不计入任何行业，以 ``unmatched_count`` 明示；
- 成交额单位统一为亿元。
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.utils.duckdb_read import open_duckdb_readonly

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_WAREHOUSE_PATH = ROOT / "data" / "warehouse.duckdb"

# 行业归属词典变化极慢（每日批量同步一次），进程级缓存 1 小时
_INDUSTRY_MAP_TTL_SECONDS = 3600.0
# 结果缓存：盘后只刷新一次，2 分钟 TTL 足够挡住 TAB 来回切换造成的重复聚合
_RESULT_TTL_SECONDS = 120.0
_DEFAULT_MIN_MEMBERS = 3
_MAX_MIN_MEMBERS = 50
_RESULT_CACHE_MAX_KEYS = 32
# 仓库写锁被占（盘后刷新）时的读取重试
_READ_RETRY_ATTEMPTS = 3
_READ_RETRY_BACKOFF_SECONDS = 0.5

_industry_map_cache: Optional[Tuple[float, Dict[str, Dict[str, str]]]] = None
_result_cache: Dict[Tuple[Any, ...], Tuple[float, Dict[str, Any]]] = {}
_cache_lock = threading.Lock()


def _now() -> float:
    return time.time()


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def clamp_min_members(value: Any) -> int:
    """把外部传入的 ``min_members`` 收敛到合法区间，非法值退回默认。"""
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return _DEFAULT_MIN_MEMBERS
    return max(1, min(parsed, _MAX_MIN_MEMBERS))


async def _load_industry_map() -> Dict[str, Dict[str, str]]:
    """读取 ``stock_basic`` 的 ``code -> {name, industry}`` 词典（TTL 1h）。

    这里只用 TTL 检查、不加锁：并发首次请求最多重复拉一次全量词典（6240 条），
    结果幂等且无副作用，加锁反而要面对多事件循环下 ``asyncio.Lock`` 绑定循环的问题。
    """
    global _industry_map_cache
    cached = _industry_map_cache
    if cached is not None and _now() - cached[0] < _INDUSTRY_MAP_TTL_SECONDS:
        return cached[1]

    from src.agent_core.managers import mongo_manager

    rows = await mongo_manager.find_many(
        "stock_basic",
        {},
        {"symbol": 1, "name": 1, "industry": 1},
    )
    mapping: Dict[str, Dict[str, str]] = {}
    for row in rows or []:
        code = str(row.get("symbol") or "").strip()
        if not code:
            continue
        mapping[code] = {
            "name": str(row.get("name") or "").strip(),
            "industry": str(row.get("industry") or "").strip(),
        }
    _industry_map_cache = (_now(), mapping)
    logger.info("[行业热力图] stock_basic 词典已刷新，共 %d 只", len(mapping))
    return mapping


def _read_daily_snapshot(
    trade_date: Optional[str] = None,
    warehouse_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """从 ``daily_bars`` 读取目标交易日的逐票行情快照（只看 ``code/pct_chg/amount``）。

    ``trade_date`` 为空时取仓库最新交易日；传入时取不晚于该日期的最近一个交易日。
    仓库写锁被占（盘后刷新窗口）时短退避重试，仍失败则抛 ``RuntimeError``。
    """
    path = Path(warehouse_path) if warehouse_path is not None else DEFAULT_WAREHOUSE_PATH
    if not path.is_file():
        raise RuntimeError(f"日线仓库不存在：{path}")

    last_error: Optional[Exception] = None
    for attempt in range(_READ_RETRY_ATTEMPTS):
        try:

            con = open_duckdb_readonly(str(path))
            try:
                if trade_date:
                    resolved = con.execute(
                        "SELECT max(trade_date) FROM daily_bars WHERE trade_date <= ?",
                        [trade_date],
                    ).fetchone()
                else:
                    resolved = con.execute("SELECT max(trade_date) FROM daily_bars").fetchone()
                day = resolved[0] if resolved else None
                if day is None:
                    raise RuntimeError("日线仓库暂无可用交易日")
                rows = con.execute(
                    "SELECT code, pct_chg, amount FROM daily_bars WHERE trade_date = ?",
                    [day],
                ).fetchall()
            finally:
                con.close()
            return {"trade_date": str(day), "rows": rows}
        except Exception as exc:  # noqa: BLE001 - 锁冲突/损坏都按可重试处理
            last_error = exc
            if attempt < _READ_RETRY_ATTEMPTS - 1:
                time.sleep(_READ_RETRY_BACKOFF_SECONDS * (2**attempt))

    raise RuntimeError(f"日线仓库读取失败：{last_error}")


def _with_stock_industry(
    payload: Dict[str, Any],
    industry_map: Dict[str, Dict[str, str]],
    stock_code: str,
) -> Dict[str, Any]:
    """把「该股所属行业」注入响应体（不参与结果缓存）。

    用途：控制台「多维市场数据整合」的「行业板块」维度此前一直"数据未覆盖"——
    报告 meta 与个股行情详情都没有 industry 字段；这里用同一份 code→industry 词典顺带回传。
    """
    if not stock_code or not isinstance(payload.get("data"), dict):
        return payload
    info = industry_map.get(str(stock_code).strip()) or {}
    industry = str(info.get("industry") or "").strip()
    data = dict(payload["data"])
    data["stock_industry"] = (
        {
            "code": str(stock_code).strip(),
            "name": str(info.get("name") or "").strip(),
            "industry": industry,
        }
        if industry
        else None
    )
    return {**payload, "data": data}


def _aggregate(
    rows: List[Tuple[Any, Any, Any]],
    industry_map: Dict[str, Dict[str, str]],
    min_members: int,
) -> Dict[str, Any]:
    """按行业聚合成交额、等权涨跌幅、涨跌家数与领涨/领跌股。"""
    buckets: Dict[str, Dict[str, Any]] = {}
    unmatched = 0
    total_amount = 0.0

    for code, pct_chg, amount in rows:
        try:
            amount_value = float(amount or 0.0)
        except (TypeError, ValueError):
            amount_value = 0.0
        total_amount += amount_value

        info = industry_map.get(str(code))
        industry = (info or {}).get("industry") or ""
        if not industry:
            unmatched += 1
            continue

        try:
            pct_value = float(pct_chg) if pct_chg is not None else None
        except (TypeError, ValueError):
            pct_value = None

        bucket = buckets.setdefault(
            industry,
            {
                "sum": 0.0,
                "member_count": 0,
                "up_count": 0,
                "down_count": 0,
                "flat_count": 0,
                "amount": 0.0,
                "leader": None,
                "laggard": None,
            },
        )
        bucket["amount"] += amount_value
        if pct_value is None:
            continue

        bucket["sum"] += pct_value
        bucket["member_count"] += 1
        if pct_value > 0:
            bucket["up_count"] += 1
        elif pct_value < 0:
            bucket["down_count"] += 1
        else:
            bucket["flat_count"] += 1

        quote = {
            "code": str(code),
            "name": (info or {}).get("name") or str(code),
            "change_pct": round(pct_value, 2),
        }
        leader = bucket["leader"]
        if leader is None or pct_value > leader["change_pct"]:
            bucket["leader"] = quote
        laggard = bucket["laggard"]
        if laggard is None or pct_value < laggard["change_pct"]:
            bucket["laggard"] = quote

    industries: List[Dict[str, Any]] = []
    for name, bucket in buckets.items():
        if bucket["member_count"] < min_members:
            continue
        industries.append(
            {
                "name": name,
                "change_pct": round(bucket["sum"] / bucket["member_count"], 2),
                "member_count": bucket["member_count"],
                "up_count": bucket["up_count"],
                "down_count": bucket["down_count"],
                "flat_count": bucket["flat_count"],
                "amount_yi": round(bucket["amount"] / 1e8, 2),
                "leader": bucket["leader"],
                "laggard": bucket["laggard"],
            }
        )

    industries.sort(key=lambda item: item["change_pct"], reverse=True)

    changes = sorted(item["change_pct"] for item in industries)
    if changes:
        mid = len(changes) // 2
        median = changes[mid] if len(changes) % 2 else round((changes[mid - 1] + changes[mid]) / 2, 2)
        avg = round(sum(changes) / len(changes), 2)
    else:
        median = 0.0
        avg = 0.0

    return {
        "industries": industries,
        "matched_count": sum(bucket["member_count"] for bucket in buckets.values()),
        "unmatched_count": unmatched,
        "industry_total": len(buckets),
        "total_amount_yi": round(total_amount / 1e8, 2),
        "stats": {
            "industry_count": len(industries),
            "up_industries": sum(1 for item in industries if item["change_pct"] > 0),
            "down_industries": sum(1 for item in industries if item["change_pct"] < 0),
            "flat_industries": sum(1 for item in industries if item["change_pct"] == 0),
            "avg_change_pct": avg,
            "median_change_pct": median,
        },
    }


async def build_industry_heatmap(
    trade_date: Optional[str] = None,
    min_members: int = _DEFAULT_MIN_MEMBERS,
    warehouse_path: Optional[Path] = None,
    use_cache: bool = True,
    stock_code: str = "",
) -> Dict[str, Any]:
    """组装全行业热力图响应体（``{"success": ..., "data": ...}`` 结构）。"""
    """组装全行业热力图响应体（``{"success": ..., "data": ...}`` 结构）。

    失败时返回 ``success=False`` 而**不抛异常**：首页 TAB 是展示型模块，
    仓库被写锁占用/词典不可用时应当渲染一句可读的提示，而不是 500。
    """
    members = clamp_min_members(min_members)
    cache_key = (trade_date or "", members, str(warehouse_path or DEFAULT_WAREHOUSE_PATH))

    if use_cache:
        with _cache_lock:
            hit = _result_cache.get(cache_key)
        if hit is not None and _now() - hit[0] < _RESULT_TTL_SECONDS:
            # 命中缓存时**只有**调用方真的指定了 stock_code 才需要行业词典：
            # 首页热力图 TAB 的常规调用不带 stock_code，之前这里仍会无谓地走一遍
            # _load_industry_map()（词典虽有 1h 进程内缓存，但每次都要过一遍锁与拷贝）。
            # 2026-10-16：改为按需加载（同时对齐 test_build_结果缓存命中不重复读仓库 的口径）。
            if not stock_code:
                return hit[1]
            return _with_stock_industry(hit[1], await _load_industry_map(), stock_code)

    try:
        industry_map = await _load_industry_map()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[行业热力图] stock_basic 词典不可用: %s", exc)
        return {"success": False, "data": None, "message": "行业归属词典不可用，请稍后重试"}

    if not industry_map:
        return {"success": False, "data": None, "message": "行业归属词典为空，请先同步 stock_basic"}

    import asyncio

    try:
        snapshot = await asyncio.to_thread(_read_daily_snapshot, trade_date, warehouse_path)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[行业热力图] 日线仓库读取失败: %s", exc)
        return {"success": False, "data": None, "message": "日线仓库繁忙或被写入任务占用，请稍后重试"}

    aggregated = _aggregate(snapshot["rows"], industry_map, members)

    payload: Dict[str, Any] = {
        "success": True,
        "data": {
            "trade_date": snapshot["trade_date"],
            "generated_at": _utc_iso(),
            "min_members": members,
            "universe_size": len(snapshot["rows"]),
            "matched_count": aggregated["matched_count"],
            "unmatched_count": aggregated["unmatched_count"],
            "industry_total": aggregated["industry_total"],
            "total_amount_yi": aggregated["total_amount_yi"],
            "stats": aggregated["stats"],
            "industries": aggregated["industries"],
        },
    }

    if use_cache:
        with _cache_lock:
            if len(_result_cache) >= _RESULT_CACHE_MAX_KEYS:
                _result_cache.clear()
            _result_cache[cache_key] = (_now(), payload)
    # ⚠️ stock_industry 必须在缓存**之外**注入：它依赖请求带的 code，
    # 若一起缓存，第一次不带 code 的请求会把 null 缓存住，后续带 code 的请求全被污染。
    return _with_stock_industry(payload, industry_map, stock_code)
