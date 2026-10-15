# -*- coding: utf-8 -*-
"""人工执行 vs 自动执行：委托/成交全链路留痕的分析对比体系。

为什么单独成模块（而不塞进 ``performance.py``）：
    ``SimPerformanceService`` 看的是**账户收益**（权益曲线、盈亏、干预次数）；
    本模块看的是**执行质量**——同一批委托，人工点单与自动操盘在
    「成交效率 / 滑点 / 成功率 / 费用」上谁更优，以及差在哪里（方向、委托类型、时段、标的）。
    两者口径不同，混在一起会让"收益好"掩盖"执行差"。

留痕字段（全部来自既有 ``sim_orders`` / ``sim_trades``，无需新增表）：
    ``source``(manual|auto)、``side``、``order_type``、``quantity``/``quantity_filled``、
    ``limit_price``、``reference_price``(下单时快照价)、``avg_fill_price``、``fee``、
    ``realized_pnl``、``status``、``reason``、``error_message``、``strategy_id``、
    ``created_at``/``filled_at``。

口径与不臆造原则：
    - **滑点**：``(avg_fill_price - reference_price) / reference_price × 10000``，
      买入取正=买贵了、卖出取负号后取正=卖便宜了，即**正数=不利**。缺 ``reference_price``
      的委托计入 ``slippage_missing`` 并从滑点统计中剔除，绝不用"0"顶替。
    - **成交效率**：``filled_at - created_at``（秒）。缺任一时间的委托剔除并计数。
    - **成功率**：``filled / total``（``partially_filled`` 计入未完成）；撤单率、拒单率单列。
    - 每个指标都带 ``n``（样本数），样本不足时结论降级为"样本不足"。
"""

from __future__ import annotations

import logging
import statistics
from collections import Counter
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from sqlalchemy import select

from src.utils.data_processing import safe_float

logger = logging.getLogger(__name__)

SOURCES: Tuple[str, str] = ("manual", "auto")
SOURCE_LABELS = {"manual": "人工执行", "auto": "自动执行"}
#: 样本数低于该值时不下"谁更优"的结论（避免小样本噪声当成结论）
MIN_SAMPLE_FOR_VERDICT = 5


# ----------------------------------------------------------------------
# 纯函数：把留痕行折算成指标（可单测、无 IO）
# ----------------------------------------------------------------------


def _as_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if parsed != parsed:  # NaN
        return None
    return parsed


def _percentile(values: Sequence[float], q: float) -> Optional[float]:
    if not values:
        return None
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round(q * (len(ordered) - 1)))))
    return ordered[idx]


def _latency_seconds(row: Mapping[str, Any]) -> Optional[float]:
    created, filled = row.get("created_at"), row.get("filled_at")
    if created is None or filled is None:
        return None
    try:
        delta = (filled - created).total_seconds()
    except AttributeError:
        return None
    return delta if delta >= 0 else None


def signed_slippage_bp(row: Mapping[str, Any]) -> Optional[float]:
    """成交价相对下单参考价的不利滑点（bp，正数=不利）。"""
    reference = _as_float(row.get("reference_price"))
    fill = _as_float(row.get("avg_fill_price"))
    if not reference or not fill or reference <= 0:
        return None
    raw = (fill - reference) / reference * 10000.0
    if str(row.get("side") or "").lower() == "sell":
        raw = -raw
    return raw


def _side_and_type_breakdown(rows: Sequence[Mapping[str, Any]]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    for side in ("buy", "sell"):
        for order_type in ("market", "limit"):
            subset = [
                r
                for r in rows
                if str(r.get("side") or "").lower() == side
                and str(r.get("order_type") or "market").lower() == order_type
            ]
            if not subset:
                continue
            # 注意：不能再往下展开 by_side_type，否则 _metric_block ↔ 本函数相互递归。
            block = _metric_block(subset, include_breakdown=False)
            out[f"{side}:{order_type}"] = {
                "orders": len(subset),
                "fill_rate": block["status"]["fill_rate"],
                "median_latency_seconds": block["latency"]["median_seconds"],
                "median_abs_slippage_bp": block["slippage"]["median_abs_bp"],
            }
    return out


def _metric_block(rows: Sequence[Mapping[str, Any]], *, include_breakdown: bool = True) -> Dict[str, Any]:
    """单组（同一 source）的执行质量指标。"""
    total = len(rows)
    status_counts: Counter = Counter(str(r.get("status") or "unknown") for r in rows)
    filled_rows = [r for r in rows if str(r.get("status")) == "filled"]

    latencies: List[float] = []
    latency_missing = 0
    for row in filled_rows:
        seconds = _latency_seconds(row)
        if seconds is None:
            latency_missing += 1
        else:
            latencies.append(seconds)

    slippages: List[float] = []
    slippage_missing = 0
    for row in filled_rows:
        bp = signed_slippage_bp(row)
        if bp is None:
            slippage_missing += 1
        else:
            slippages.append(bp)

    notional = 0.0
    fee = 0.0
    realized = 0.0
    win = loss = 0
    for row in filled_rows:
        qty = _as_float(row.get("quantity_filled")) or 0.0
        price = _as_float(row.get("avg_fill_price")) or 0.0
        notional += qty * price
        fee += _as_float(row.get("fee")) or 0.0
        pnl = _as_float(row.get("realized_pnl")) or 0.0
        realized += pnl
        if pnl > 0:
            win += 1
        elif pnl < 0:
            loss += 1

    abs_slippages = [abs(v) for v in slippages]
    return {
        "orders": total,
        "status": {
            "counts": dict(status_counts),
            "filled": status_counts.get("filled", 0),
            "cancelled": status_counts.get("cancelled", 0),
            "rejected": status_counts.get("rejected", 0),
            "pending": status_counts.get("pending", 0) + status_counts.get("partially_filled", 0),
            "fill_rate": round(status_counts.get("filled", 0) / total, 4) if total else None,
            "cancel_rate": round(status_counts.get("cancelled", 0) / total, 4) if total else None,
            "reject_rate": round(status_counts.get("rejected", 0) / total, 4) if total else None,
        },
        "latency": {
            "n": len(latencies),
            "missing": latency_missing,
            "mean_seconds": round(statistics.fmean(latencies), 2) if latencies else None,
            "median_seconds": round(statistics.median(latencies), 2) if latencies else None,
            "p90_seconds": _percentile(latencies, 0.90),
        },
        "slippage": {
            "n": len(slippages),
            "missing": slippage_missing,
            "mean_bp": round(statistics.fmean(slippages), 2) if slippages else None,
            "median_bp": round(statistics.median(slippages), 2) if slippages else None,
            "mean_abs_bp": round(statistics.fmean(abs_slippages), 2) if abs_slippages else None,
            "median_abs_bp": round(statistics.median(abs_slippages), 2) if abs_slippages else None,
            "p90_abs_bp": _percentile(abs_slippages, 0.90),
        },
        "cost": {
            "notional": round(notional, 2),
            "fee": round(fee, 2),
            "fee_bp": round(fee / notional * 10000.0, 3) if notional > 0 else None,
            "realized_pnl": round(realized, 2),
            "win": win,
            "loss": loss,
        },
        "by_side_type": _side_and_type_breakdown(rows) if include_breakdown else {},
    }


def _top_rejections(rows: Sequence[Mapping[str, Any]], limit: int = 5) -> List[Dict[str, Any]]:
    counter: Counter = Counter()
    for row in rows:
        if str(row.get("status")) not in {"rejected", "cancelled"}:
            continue
        text = str(row.get("error_message") or "").strip() or str(row.get("reason") or "").strip()
        if text:
            counter[text] += 1
    return [{"message": message, "count": count} for message, count in counter.most_common(limit)]


def _trend_key(row: Mapping[str, Any]) -> str:
    created = row.get("created_at")
    return created.strftime("%Y-%m-%d") if hasattr(created, "strftime") else "unknown"


def _daily_series(rows: Sequence[Mapping[str, Any]]) -> List[Dict[str, Any]]:
    buckets: Dict[str, List[Mapping[str, Any]]] = {}
    for row in rows:
        buckets.setdefault(_trend_key(row), []).append(row)
    series: List[Dict[str, Any]] = []
    for day in sorted(buckets):
        block = _metric_block(buckets[day])
        series.append(
            {
                "date": day,
                "orders": block["orders"],
                "fill_rate": block["status"]["fill_rate"],
                "median_abs_slippage_bp": block["slippage"]["median_abs_bp"],
                "median_latency_seconds": block["latency"]["median_seconds"],
            }
        )
    return series


def _shared_symbols(by_source: Mapping[str, Sequence[Mapping[str, Any]]]) -> List[Dict[str, Any]]:
    """只对"人工与自动都交易过"的标的做同标对比，避免拿不同标的比滑点。"""
    manual_counts: Counter = Counter(str(r.get("symbol")) for r in by_source.get("manual", []))
    auto_counts: Counter = Counter(str(r.get("symbol")) for r in by_source.get("auto", []))
    shared = sorted(set(manual_counts) & set(auto_counts))
    out: List[Dict[str, Any]] = []
    for symbol in shared:
        manual_rows = [r for r in by_source["manual"] if str(r.get("symbol")) == symbol]
        auto_rows = [r for r in by_source["auto"] if str(r.get("symbol")) == symbol]
        manual_block = _metric_block(manual_rows)
        auto_block = _metric_block(auto_rows)
        out.append(
            {
                "symbol": symbol,
                "name": str((manual_rows or auto_rows)[0].get("name") or ""),
                "manual_orders": manual_block["orders"],
                "auto_orders": auto_block["orders"],
                "manual_median_abs_bp": manual_block["slippage"]["median_abs_bp"],
                "auto_median_abs_bp": auto_block["slippage"]["median_abs_bp"],
                "manual_fill_rate": manual_block["status"]["fill_rate"],
                "auto_fill_rate": auto_block["status"]["fill_rate"],
            }
        )
    out.sort(key=lambda item: item["manual_orders"] + item["auto_orders"], reverse=True)
    return out[:20]


def _verdict(manual: Mapping[str, Any], auto: Mapping[str, Any]) -> Dict[str, Any]:
    """给出"谁更优"的可解释结论；样本不足时明确拒绝下结论。"""
    notes: List[str] = []
    wins = {"manual": 0, "auto": 0, "tie": 0}

    def compare(label: str, m_val: Optional[float], a_val: Optional[float], *, lower_is_better: bool) -> None:
        if m_val is None or a_val is None:
            return
        if abs(float(m_val) - float(a_val)) < 1e-9:
            wins["tie"] += 1
            return
        manual_better = (float(m_val) < float(a_val)) if lower_is_better else (float(m_val) > float(a_val))
        wins["manual" if manual_better else "auto"] += 1
        better_value, worse_value = (m_val, a_val) if manual_better else (a_val, m_val)
        notes.append(
            f"{label}：{'人工' if manual_better else '自动'}更优"
            f"（{better_value} vs {worse_value}）"
        )

    enough = manual["orders"] >= MIN_SAMPLE_FOR_VERDICT and auto["orders"] >= MIN_SAMPLE_FOR_VERDICT
    if enough:
        compare("成交效率(中位秒)", manual["latency"]["median_seconds"], auto["latency"]["median_seconds"],
                lower_is_better=True)
        compare("滑点(中位bp)", manual["slippage"]["median_abs_bp"], auto["slippage"]["median_abs_bp"],
                lower_is_better=True)
        compare("成功率", manual["status"]["fill_rate"], auto["status"]["fill_rate"], lower_is_better=False)
        compare("拒单率", manual["status"]["reject_rate"], auto["status"]["reject_rate"], lower_is_better=True)
        compare("费用率(bp)", manual["cost"]["fee_bp"], auto["cost"]["fee_bp"], lower_is_better=True)
    else:
        notes.append(
            f"样本不足（人工 {manual['orders']} 单 / 自动 {auto['orders']} 单，"
            f"少于 {MIN_SAMPLE_FOR_VERDICT} 单不下结论）"
        )
    if wins["manual"] > wins["auto"]:
        overall = "manual"
    elif wins["auto"] > wins["manual"]:
        overall = "auto"
    else:
        overall = "tie"
    return {
        "overall": overall,
        "overall_label": SOURCE_LABELS.get(overall, "持平/样本不足"),
        "score": {"manual": wins["manual"], "auto": wins["auto"], "tie": wins["tie"]},
        "notes": notes,
    }


def summarize_execution(orders: Iterable[Mapping[str, Any]]) -> Dict[str, Any]:
    """把委托留痕行汇总成"人工 vs 自动"的执行质量对比（纯函数）。"""
    rows = [dict(row) for row in (orders or [])]
    by_source: Dict[str, List[Dict[str, Any]]] = {source: [] for source in SOURCES}
    for row in rows:
        source = str(row.get("source") or "").lower()
        if source in by_source:
            by_source[source].append(row)

    blocks = {source: _metric_block(by_source[source]) for source in SOURCES}
    trail_integrity = {
        "missing_source": sum(1 for r in rows if str(r.get("source") or "").lower() not in SOURCES),
        "missing_reason": sum(1 for r in rows if not str(r.get("reason") or "").strip()),
        "missing_reference_price": sum(
            1 for r in rows if str(r.get("status")) == "filled" and not _as_float(r.get("reference_price"))
        ),
        "missing_fill_time": sum(
            1 for r in rows if str(r.get("status")) == "filled" and r.get("filled_at") is None
        ),
    }
    return {
        "total_orders": len(rows),
        "sources": {source: blocks[source] for source in SOURCES},
        "rejections": {source: _top_rejections(by_source[source]) for source in SOURCES},
        "daily": {source: _daily_series(by_source[source]) for source in SOURCES},
        "shared_symbols": _shared_symbols(by_source),
        "trail_integrity": trail_integrity,
        "verdict": _verdict(blocks["manual"], blocks["auto"]),
        "method": (
            "滑点=成交均价相对下单参考价的不利偏离(bp，正=不利)；成交效率=成交时刻-委托时刻(秒)；"
            "成功率=成交委托/委托总数；缺参考价或成交时刻的委托计入缺失并剔除，不用 0 顶替。"
        ),
    }


# ----------------------------------------------------------------------
# 服务层：查库 + 汇总
# ----------------------------------------------------------------------


class SimExecutionAnalyticsService:
    """读取 ``sim_orders`` / ``sim_trades``，输出人工 vs 自动的执行质量对比。"""

    def __init__(self, database=None) -> None:
        if database is None:
            from src.sim_trading.database import get_sim_database

            database = get_sim_database()
        self.db = database

    def comparison(
        self,
        *,
        account_id: int,
        user_id: int,
        days: int = 0,
        limit: int = 5000,
    ) -> Dict[str, Any]:
        from datetime import timedelta

        from src.sim_trading.models import SimOrder, SimTrade

        rows: List[Dict[str, Any]] = []
        trades_by_source: Dict[str, Dict[str, Any]] = {}
        with self.db.session() as session:
            stmt = (
                select(SimOrder)
                .where(SimOrder.account_id == int(account_id), SimOrder.user_id == int(user_id))
                .order_by(SimOrder.created_at.desc())
                .limit(max(1, int(limit)))
            )
            orders = list(session.execute(stmt).scalars().all())
            if days and days > 0 and orders:
                newest = max((o.created_at for o in orders if o.created_at), default=None)
                if newest is not None:
                    cutoff = newest - timedelta(days=int(days))
                    orders = [o for o in orders if o.created_at and o.created_at >= cutoff]
            for order in orders:
                rows.append(
                    {
                        "id": int(order.id),
                        "symbol": order.symbol,
                        "name": order.name,
                        "side": order.side,
                        "order_type": order.order_type,
                        "quantity": safe_float(order.quantity),
                        "quantity_filled": safe_float(order.quantity_filled),
                        "reference_price": safe_float(order.reference_price),
                        "avg_fill_price": safe_float(order.avg_fill_price),
                        "limit_price": safe_float(order.limit_price),
                        "fee": safe_float(order.fee),
                        "realized_pnl": safe_float(order.realized_pnl),
                        "status": order.status,
                        "source": order.source,
                        "reason": order.reason,
                        "error_message": order.error_message,
                        "strategy_id": order.strategy_id,
                        "created_at": order.created_at,
                        "filled_at": order.filled_at,
                    }
                )
            trade_rows = session.execute(
                select(SimTrade.source, SimTrade.quantity, SimTrade.price, SimTrade.fee).where(
                    SimTrade.account_id == int(account_id)
                )
            ).all()

        for source, quantity, price, fee in trade_rows:
            key = str(source or "").lower()
            if key not in SOURCES:
                continue
            bucket = trades_by_source.setdefault(key, {"trades": 0, "notional": 0.0, "fee": 0.0})
            bucket["trades"] += 1
            bucket["notional"] += (safe_float(quantity) or 0.0) * (safe_float(price) or 0.0)
            bucket["fee"] += safe_float(fee) or 0.0
        for bucket in trades_by_source.values():
            bucket["notional"] = round(bucket["notional"], 2)
            bucket["fee"] = round(bucket["fee"], 2)

        payload = summarize_execution(rows)
        payload["trades"] = trades_by_source
        payload["account_id"] = int(account_id)
        payload["window_days"] = int(days or 0)
        payload["sampled_orders"] = len(rows)
        return payload


def get_execution_analytics_service() -> SimExecutionAnalyticsService:
    return SimExecutionAnalyticsService()
