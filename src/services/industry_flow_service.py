# -*- coding: utf-8 -*-
"""行业资金流向（「行业势力图」动态流图的数据层）。

口径（必须如实标注，别让读者误以为是逐笔主力资金）
--------------------------------------------------
- 逐票 ``amount`` / ``pct_chg`` 来自本地日线仓库 ``daily_bars``；
- 本机拿不到权威的行业级"主力净流入"：
  东财 ``push2`` 在服务器上返回 502、腾讯 ``ff_`` 资金流接口已下线、
  本地也没有逐股资金流仓。因此这里用 **成交额 × 涨跌幅** 推导"资金动能"：

      net_flow_yi ≈ amount_yi * change_pct / 100

  方向与相对强弱可信（放量上涨=沉淀资金，放量下跌=资金撤离），
  但它衡量的是市值动能，不是交易所披露的主力净买入。
- 行业之间的"资金迁移"：把净流出行业的流出额，按各净流入行业的流入占比分摊。
  这是可视化口径（资金从弱流向强），不是跨行业转账记录。
- 周期：``1d`` 用当日 ``pct_chg``；``5d`` / ``20d`` 用区间首尾收盘价算区间涨幅、
  区间成交额求和。

读仓库走 ``asyncio.to_thread``，结果 60s 进程内缓存：这个接口会被前端每 15~20s 轮询。
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Dict, List, Optional, Tuple

from src.services.industry_flow_enrichment import enrich_industry_nodes
from src.services.industry_heatmap_service import (
    DEFAULT_WAREHOUSE_PATH,
    _load_industry_map,
)
from src.services.industry_hierarchy_service import (
    aggregate_hierarchy,
    load_hierarchy,
)
from src.utils.duckdb_read import open_duckdb_readonly

logger = logging.getLogger(__name__)

PERIOD_DAYS = {"1d": 1, "5d": 5, "20d": 20}
_RESULT_TTL_SECONDS = 60.0
_RESULT_CACHE_MAX = 24
_result_cache: Dict[Tuple[Any, ...], Tuple[float, Dict[str, Any]]] = {}
_cache_lock = asyncio.Lock()
# 最近一次真实前端访问时间，供后台保活预热判断「是否有人在看」
_last_user_access_at: Optional[float] = None


def note_user_access() -> None:
    """记录一次真实前端访问（预热任务自身不调用，避免无人看时也常驻刷新）。"""
    global _last_user_access_at
    _last_user_access_at = _now()


def user_access_age_seconds() -> Optional[float]:
    """距最近一次真实访问的秒数；从未访问返回 ``None``。"""
    at = _last_user_access_at
    return None if at is None else max(0.0, _now() - at)


# 只展示最有分量的这些条流向：31 个一级行业两两全画会糊成一团，也让粒子预算爆掉
MAX_FLOWS = 48


def _now() -> float:
    return time.monotonic()


def _utc_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _read_flow_snapshot(period_days: int, trade_date: Optional[str]) -> Dict[str, Any]:
    """返回 ``{trade_date, rows: [(code, pct_chg, amount)]}``（period 内聚合）。"""
    path = DEFAULT_WAREHOUSE_PATH
    if not path.is_file():
        raise RuntimeError(f"日线仓库不存在：{path}")

    con = open_duckdb_readonly(str(path))
    try:
        if trade_date:
            day = con.execute(
                "SELECT max(trade_date) FROM daily_bars WHERE trade_date <= ?",
                [trade_date],
            ).fetchone()
        else:
            day = con.execute("SELECT max(trade_date) FROM daily_bars").fetchone()
        last_day = day[0] if day else None
        if last_day is None:
            raise RuntimeError("日线仓库暂无可用交易日")

        if period_days <= 1:
            rows = con.execute(
                "SELECT code, pct_chg, amount FROM daily_bars WHERE trade_date = ?",
                [last_day],
            ).fetchall()
        else:
            rows = con.execute(
                """
                WITH d AS (
                    SELECT DISTINCT trade_date
                    FROM daily_bars
                    WHERE trade_date <= ?
                    ORDER BY trade_date DESC
                    LIMIT ?
                )
                SELECT code,
                       (arg_max(close, trade_date) / NULLIF(arg_min(close, trade_date), 0) - 1) * 100 AS pct_chg,
                       sum(amount) AS amount
                FROM daily_bars
                WHERE trade_date IN (SELECT trade_date FROM d)
                GROUP BY code
                """,
                [last_day, int(period_days)],
            ).fetchall()
    finally:
        con.close()

    return {"trade_date": str(last_day), "rows": rows}


def _entry_flow(amount_yi: float, change_pct: float) -> float:
    """资金动能（亿元）：成交额 × 涨跌幅。"""
    try:
        return float(amount_yi) * float(change_pct) / 100.0
    except (TypeError, ValueError):
        return 0.0


def _build_flow_links(industries: List[Dict[str, Any]]) -> Dict[str, Any]:
    """净流出行业 → 净流入行业，按流入占比分摊；返回前 MAX_FLOWS 条。"""
    sinks: List[Tuple[str, float]] = []
    sources: List[Tuple[str, float]] = []
    for item in industries:
        net = float(item.get("net_flow_yi") or 0.0)
        if net > 0:
            sinks.append((str(item.get("code") or ""), net))
        elif net < 0:
            sources.append((str(item.get("code") or ""), -net))

    total_in = sum(v for _, v in sinks)
    total_out = sum(v for _, v in sources)
    if total_in <= 0 or total_out <= 0:
        return {"flows": [], "shown_inflow_yi": 0.0, "coverage": 0.0}

    flows: List[Dict[str, Any]] = []
    for src_code, out_amount in sources:
        for dst_code, in_amount in sinks:
            amount = out_amount * (in_amount / total_in)
            if amount <= 0:
                continue
            flows.append({"source": src_code, "target": dst_code, "amount_yi": amount})

    flows.sort(key=lambda f: f["amount_yi"], reverse=True)
    kept = flows[:MAX_FLOWS]
    peak = float(kept[0]["amount_yi"]) if kept else 1.0
    for item in kept:
        item["amount_yi"] = round(float(item["amount_yi"]), 2)
        item["strength"] = round(float(item["amount_yi"]) / peak, 4) if peak > 0 else 0.0

    shown_in = sum(float(f["amount_yi"]) for f in kept)
    return {
        "flows": kept,
        "shown_inflow_yi": round(shown_in, 2),
        "coverage": round(min(1.0, shown_in / total_in), 4) if total_in > 0 else 0.0,
    }


def _attach_flow_metrics(industries: List[Dict[str, Any]]) -> Dict[str, Any]:
    """给一级行业挂上 net_flow_yi / flow_strength / breadth，并算市场汇总。"""
    net_values: List[float] = []
    for item in industries:
        net = _entry_flow(
            float(item.get("amount_yi") or 0.0),
            float(item.get("change_pct") or 0.0),
        )
        net_values.append(net)
        item["net_flow_yi"] = round(net, 2)

    peak = max((abs(v) for v in net_values), default=0.0)
    for item, net in zip(industries, net_values, strict=True):
        item["flow_strength"] = round(abs(net) / peak, 4) if peak > 0 else 0.0
        amount = float(item.get("amount_yi") or 0.0)
        item["net_flow_ratio"] = round(net / amount, 4) if amount > 0 else 0.0
        up = int(item.get("up_count") or 0)
        down = int(item.get("down_count") or 0)
        item["breadth"] = round(up / (up + down), 4) if (up + down) > 0 else 0.5

    total_in = sum(v for v in net_values if v > 0)
    total_out = -sum(v for v in net_values if v < 0)
    total_amount = sum(float(item.get("amount_yi") or 0.0) for item in industries)
    weighted = sum(
        float(item.get("change_pct") or 0.0) * float(item.get("amount_yi") or 0.0)
        for item in industries
    )
    return {
        "net_flow_yi": round(sum(net_values), 2),
        "inflow_yi": round(total_in, 2),
        "outflow_yi": round(total_out, 2),
        "total_amount_yi": round(total_amount, 2),
        "avg_change_pct": round(weighted / total_amount, 2) if total_amount > 0 else 0.0,
    }


async def build_industry_flow_graph(
    period: str = "1d",
    trade_date: Optional[str] = None,
    min_members: int = 3,
    use_cache: bool = True,
    force_refresh: bool = False,
) -> Dict[str, Any]:
    """组装「行业资金流向」响应体（``{"success": ..., "data": ...}``）。

    ``force_refresh=True`` 时跳过命中检查强制重建，但**仍然写回缓存**，
    供后台保活预热在 TTL 到期前刷新时间戳（``use_cache=False`` 不会写缓存）。
    """
    key_period = str(period or "1d").lower()
    if key_period not in PERIOD_DAYS:
        return {"success": False, "data": None, "message": "period 只支持 1d / 5d / 20d"}
    period_days = PERIOD_DAYS[key_period]
    try:
        members = max(1, min(int(min_members), 50))
    except (TypeError, ValueError):
        members = 3

    cache_key = (key_period, members, trade_date or "")
    if use_cache and not force_refresh:
        async with _cache_lock:
            hit = _result_cache.get(cache_key)
            if hit and _now() - hit[0] < _RESULT_TTL_SECONDS:
                return hit[1]

    hierarchy = load_hierarchy()
    if hierarchy is None:
        return {
            "success": False,
            "data": None,
            "message": "行业层级词典未就绪：先跑 scripts/sync_industry_hierarchy.py",
        }

    try:
        snapshot = await asyncio.to_thread(_read_flow_snapshot, period_days, trade_date)
    except Exception as exc:  # noqa: BLE001 - 仓库不可用如实返回
        logger.warning("[行业资金流] 日线仓库读取失败: %s", exc)
        return {"success": False, "data": None, "message": "日线仓库暂不可用，请稍后重试"}

    names: Dict[str, str] = {}
    try:
        industry_map = await _load_industry_map()
        names = {code: str(info.get("name") or "") for code, info in industry_map.items()}
    except Exception as exc:  # noqa: BLE001 - 名称拿不到就显示代码
        logger.warning("[行业资金流] 个股名称词典不可用：%s", exc)

    aggregated = aggregate_hierarchy(snapshot["rows"], hierarchy["levels"], members, names)
    industries = aggregated.get("industries") or []
    market = _attach_flow_metrics(industries)
    links = _build_flow_links(industries)
    enrichment = enrich_industry_nodes(
        industries,
        hierarchy["levels"],
        snapshot["trade_date"],
    )

    payload = {
        "success": True,
        "data": {
            "trade_date": snapshot["trade_date"],
            "generated_at": _utc_iso(),
            "period": key_period,
            "period_days": period_days,
            "min_members": members,
            "level_scheme": hierarchy.get("level_scheme") or "申万",
            "source": "warehouse:daily_bars",
            "method": "amount_x_change_pct",
            "method_note": "资金动能 = 成交额 × 涨跌幅（推导值，非逐笔主力资金）",
            "market": market,
            "industries": industries,
            "flows": links["flows"],
            "flow_coverage": links["coverage"],
            "shown_inflow_yi": links["shown_inflow_yi"],
            "enrichment": enrichment,
            **{k: v for k, v in aggregated.items() if k != "industries"},
        },
    }

    if use_cache:
        async with _cache_lock:
            if len(_result_cache) >= _RESULT_CACHE_MAX:
                oldest = min(_result_cache.items(), key=lambda item: item[1][0])[0]
                _result_cache.pop(oldest, None)
            _result_cache[cache_key] = (_now(), payload)
    return payload
