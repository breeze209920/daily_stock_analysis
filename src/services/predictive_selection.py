# -*- coding: utf-8 -*-
"""预判性选股评分与稳健性评估（纯计算，不取数、不落库）。

方法论来源：
* PatchTST（ICLR 2023）的 patch 思路——不等价引入 PyTorch，只借用
  「把连续若干日切成 patch，再用 patch 内收益/波动/一致性表达状态」的特征思想；
* ``manivamshit/nse-gap-recovery-backtesting`` 的检验框架——不允许用
  逐笔高胜率冒充可靠性，必须给时间切分、按日聚合、剔除最强日敏感性。

本模块默认不接入生产选股流程，只提供可单测、可回放的评分与评估函数。
"""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence


def _finite(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _closes(bars: Optional[Iterable[Any]]) -> List[float]:
    out: List[float] = []
    for bar in bars or []:
        value = _finite(bar.get("close") if isinstance(bar, Mapping) else getattr(bar, "close", None))
        if value is not None and value > 0:
            out.append(value)
    return out


def _tanh_score(value: float, scale: float) -> float:
    """把有界实数映射到 0-100，避免极端收益直接支配综合分。"""
    try:
        return 50.0 + 50.0 * math.tanh(float(value) / float(scale))
    except (TypeError, ValueError, ZeroDivisionError):
        return 50.0


def patch_features(bars: Optional[Iterable[Any]], patches: Sequence[int] = (3, 5, 10)) -> Dict[str, Any]:
    """计算 PatchTST 风格的轻量 patch 特征，只用截至最后一根 K 线的数据。"""
    closes = _closes(bars)
    result: Dict[str, Any] = {"patches": {}, "samples": len(closes)}
    for raw_days in patches:
        days = max(2, int(raw_days))
        if len(closes) <= days:
            result["patches"][str(days)] = None
            continue
        window = closes[-(days + 1):]
        returns = [window[i] / window[i - 1] - 1.0 for i in range(1, len(window))]
        mean = sum(returns) / len(returns)
        variance = sum((item - mean) ** 2 for item in returns) / len(returns)
        result["patches"][str(days)] = {
            "return_pct": round((window[-1] / window[0] - 1.0) * 100.0, 4),
            "daily_vol_pct": round(math.sqrt(variance) * 100.0, 4),
            "positive_share": round(sum(1 for item in returns if item > 0) / len(returns), 4),
        }
    return result


def score_candidate(
    bars: Optional[Iterable[Any]],
    *,
    code: str = "",
    weights: Optional[Mapping[str, float]] = None,
) -> Dict[str, Any]:
    """给单只股票的历史日线打「预判性」分数（0-100，越高越偏强）。

    评分只消费当前可见的历史 bars；未来收益必须交给评估层单独提供。
    """
    from src.services.ohlc_gap import latest_gap
    from src.services.ohlc_regime import drift_gate

    base_weights = {
        "patch_momentum": 0.45,
        "patch_consistency": 0.25,
        "gap_behavior": 0.20,
        "low_volatility": 0.10,
    }
    if weights:
        for key, value in weights.items():
            if key in base_weights:
                base_weights[key] = max(0.0, float(value))
    total_weight = sum(base_weights.values()) or 1.0

    features = patch_features(bars)
    mid = features["patches"].get("5") or features["patches"].get("3") or features["patches"].get("10")
    if not mid:
        return {
            "code": code,
            "score": 50.0,
            "samples": features["samples"],
            "features": features,
            "gap": None,
            "regime": {"available": False, "weight": 1.0, "state": "insufficient"},
            "reason": "insufficient_history",
        }

    rows = list(bars or [])
    gate = drift_gate(rows)
    momentum = _tanh_score(float(mid["return_pct"]), 5.0)
    momentum = 50.0 + (momentum - 50.0) * float(gate["weight"])
    consistency = max(0.0, min(100.0, float(mid["positive_share"]) * 100.0))
    vol_penalty = _tanh_score(-float(mid["daily_vol_pct"]), 2.0)

    gap = latest_gap(rows, code=code)
    if gap is None:
        gap_score = 50.0
    else:
        follow_through = float(gap["close_return_pct"])
        gap_score = 50.0 + 25.0 * math.tanh(follow_through / 2.0)
        gap_score += 25.0 * math.tanh(abs(float(gap["gap_pct"])) / 4.0)
        if float(gap["gap_pct"]) > 0 and follow_through < 0:
            gap_score -= 15.0
        gap_score = max(0.0, min(100.0, gap_score))

    raw = (
        base_weights["patch_momentum"] * momentum
        + base_weights["patch_consistency"] * consistency
        + base_weights["gap_behavior"] * gap_score
        + base_weights["low_volatility"] * vol_penalty
    ) / total_weight

    return {
        "code": code,
        "score": round(max(0.0, min(100.0, raw)), 4),
        "samples": features["samples"],
        "features": features,
        "gap": {
            "kind": gap["kind"],
            "gap_pct": gap["gap_pct"],
            "gap_atr": gap["gap_atr"],
            "filled_prev_close": gap["filled_prev_close"],
            "close_return_pct": gap["close_return_pct"],
            "prev_close_source": gap.get("prev_close_source"),
            "quality_flags": list(gap.get("quality_flags") or []),
        } if gap else None,
        "regime": gate,
        "reason": "scored",
    }


def _stats(values: Sequence[float]) -> Dict[str, Any]:
    if not values:
        return {"count": 0, "win_rate": None, "mean": None, "worst": None}
    wins = sum(1 for value in values if value > 0)
    return {
        "count": len(values),
        "win_rate": round(wins / len(values) * 100.0, 2),
        "mean": round(sum(values) / len(values), 4),
        "worst": round(min(values), 4),
    }


def _group_by_day(records: Iterable[Mapping[str, Any]]) -> Dict[str, List[Mapping[str, Any]]]:
    grouped: Dict[str, List[Mapping[str, Any]]] = defaultdict(list)
    for record in records:
        grouped[str(record.get("date") or "")].append(record)
    return dict(grouped)


def _daily_net_values(records: Iterable[Mapping[str, Any]], key: str) -> List[float]:
    values: List[float] = []
    for day_records in _group_by_day(records).values():
        values.append(sum(float(item.get(key) or 0.0) for item in day_records) / len(day_records))
    return values


def evaluate_selection(
    records: Sequence[Mapping[str, Any]],
    *,
    top_k: int = 5,
    cost_pct: float = 0.2,
    split_date: str = "",
    min_valid_trades: int = 15,
    min_valid_days: int = 8,
    sensitivity_drop_days: int = 1,
    required_win_rate: float = 50.0,
    min_excess_day_rate: float = 0.0,
) -> Dict[str, Any]:
    """评估「每日按 score 选前 top_k」的稳健性。

    每条 record 至少包含 ``date`` / ``code`` / ``score`` / ``forward_return_pct``。
    同时给出全样本、训练段、验证段、剔除最强信号日后的统计，以及与当日
    全候选等权基准的日均超额收益。这是评估口径，不产生交易信号。
    """
    prepared: List[Dict[str, Any]] = []
    for record in records:
        score = _finite(record.get("score"))
        forward = _finite(record.get("forward_return_pct"))
        if score is None or forward is None:
            continue
        item = dict(record)
        item["net_return_pct"] = forward - float(cost_pct)
        prepared.append(item)

    selected: List[Dict[str, Any]] = []
    baseline: List[Dict[str, Any]] = []
    for _day, day_records in sorted(_group_by_day(prepared).items()):
        baseline.extend(day_records)
        ranked = sorted(day_records, key=lambda item: float(item.get("score") or -math.inf), reverse=True)
        selected.extend(ranked[:max(1, int(top_k))])

    def _block(items: Sequence[Mapping[str, Any]], baseline_items: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
        trade = _stats([float(item["net_return_pct"]) for item in items])
        daily = _daily_net_values(items, "net_return_pct")
        base_daily = _daily_net_values(baseline_items, "net_return_pct")
        trade["signal_days"] = len(daily)
        trade["daily_mean"] = round(sum(daily) / len(daily), 4) if daily else None
        trade["baseline_daily_mean"] = round(sum(base_daily) / len(base_daily), 4) if base_daily else None
        trade["excess_daily_mean"] = (
            round(trade["daily_mean"] - trade["baseline_daily_mean"], 4)
            if trade["daily_mean"] is not None and trade["baseline_daily_mean"] is not None else None
        )
        # 逐日超额稳定性：绝对胜率会被普涨/普跌行情抬高，单看「跑赢基准的天数占比」
        # 才能识别「靠少数极端日拉高均值、多数日其实跑输」的伪 alpha。
        # 逐日日均与基准按各自当日候选数取均值，天数对齐后逐日相减。
        per_day_excess: List[float] = []
        selected_days = _group_by_day(items)
        baseline_days = _group_by_day(baseline_items)
        for day, day_items in selected_days.items():
            base_items = baseline_days.get(day) or []
            if not base_items:
                continue
            sel_mean = sum(float(it["net_return_pct"]) for it in day_items) / len(day_items)
            base_mean = sum(float(it["net_return_pct"]) for it in base_items) / len(base_items)
            per_day_excess.append(sel_mean - base_mean)
        trade["excess_positive_day_rate"] = (
            round(sum(1 for value in per_day_excess if value > 0) / len(per_day_excess), 4)
            if per_day_excess else None
        )
        trade["excess_days"] = len(per_day_excess)
        return trade

    all_block = _block(selected, baseline)
    train = [item for item in selected if not split_date or str(item.get("date") or "") < str(split_date)]
    valid = [item for item in selected if split_date and str(item.get("date") or "") >= str(split_date)]
    train_base = [item for item in baseline if not split_date or str(item.get("date") or "") < str(split_date)]
    valid_base = [item for item in baseline if split_date and str(item.get("date") or "") >= str(split_date)]
    train_block = _block(train, train_base) if train else _stats([])
    valid_block = _block(valid, valid_base) if valid else _stats([])
    if valid:
        valid_block.setdefault("signal_days", len(_daily_net_values(valid, "net_return_pct")))

    drop_count = max(0, int(sensitivity_drop_days))
    per_day = _group_by_day(selected)
    day_means = {day: sum(float(item["net_return_pct"]) for item in items) / len(items)
                 for day, items in per_day.items()}
    strongest = set(sorted(day_means, key=day_means.get, reverse=True)[:drop_count])
    sensitive_values = [
        float(item["net_return_pct"])
        for day, items in per_day.items() if day not in strongest
        for item in items
    ]

    robust = bool(
        valid_block.get("count", 0) >= min_valid_trades
        and valid_block.get("signal_days", 0) >= min_valid_days
        and (valid_block.get("win_rate") or 0.0) >= required_win_rate
        and (valid_block.get("excess_daily_mean") or 0.0) > 0.0
        and (_stats(sensitive_values).get("win_rate") or 0.0) >= required_win_rate
        # 默认 min_excess_day_rate=0 保持向后兼容；显式提高后，只有多数交易日
        # 真正跑赢基准的策略才能通过，挡住靠少数极端日拉高均值的伪 alpha。
        and (valid_block.get("excess_positive_day_rate") or 0.0) >= float(min_excess_day_rate)
    )

    return {
        "robust": robust,
        "config": {
            "top_k": int(top_k),
            "cost_pct": float(cost_pct),
            "split_date": str(split_date or ""),
            "sensitivity_drop_days": drop_count,
            "min_excess_day_rate": float(min_excess_day_rate),
        },
        "all": all_block,
        "train": train_block,
        "validation": valid_block,
        "sensitivity": _stats(sensitive_values),
        "limitations": [
            "评分只使用历史可见数据；forward_return_pct 必须由回放层提供",
            "固定成本未建模滑点、税费、涨跌停与成交概率",
            "等权逐日均值不是组合收益，不构成收益承诺",
        ],
    }
