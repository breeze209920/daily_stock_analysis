# -*- coding: utf-8 -*-
"""开盘价格缺口识别与稳健性评估（纯计算，不取数、不落库）。

设计参考 GitHub 开源研究 `manivamshit/nse-gap-recovery-backtesting` 的方法论：
高胜率缺口规则可能被少数集中交易日支配，因此不能只看逐笔胜率，必须同时给出

* 逐笔统计；
* 按信号日聚合后的日均收益；
* 时间顺序切分的训练 / 验证结果；
* 剔除最强若干信号日后的敏感性结果。

本模块只提供可复用的纯函数，不自动接入交易信号；``evaluate_gap_rule``
输出的 ``robust`` 仅表示规则通过了预先设定的样本与时间检验，
不代表未来收益保证。
"""

from __future__ import annotations

import math
from collections import defaultdict
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence

_ATR_MIN_PCT = 0.1


def _num(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _price(bar: Any, key: str) -> Optional[float]:
    value = _num(bar.get(key) if isinstance(bar, Mapping) else getattr(bar, key, None))
    return value if value is not None and value > 0 else None


def _date_key(bar: Any) -> str:
    raw = bar.get("date") or bar.get("trade_date") if isinstance(bar, Mapping) else getattr(bar, "date", "")
    return str(raw or "")


def _normalize(bars: Optional[Iterable[Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for bar in bars or []:
        open_ = _price(bar, "open")
        high = _price(bar, "high")
        low = _price(bar, "low")
        close = _price(bar, "close")
        if None in (open_, high, low, close):
            continue
        out.append({
            "date": _date_key(bar),
            "open": float(open_),
            "high": float(high),
            "low": float(low),
            "close": float(close),
        })
    return out


def _prev_atr_pct(bars: Sequence[Dict[str, Any]], index: int, window: int = 14) -> float:
    """只用当前 K 线之前的数据计算 ATR%，避免把未来波动泄漏进缺口特征。"""
    sample = bars[max(0, index - window):index]
    if not sample:
        return _ATR_MIN_PCT
    ranges: List[float] = []
    for pos, bar in enumerate(sample):
        prev_close = sample[pos - 1]["close"] if pos > 0 else bar["close"]
        ranges.append(max(
            bar["high"] - bar["low"],
            abs(bar["high"] - prev_close),
            abs(bar["low"] - prev_close),
        ))
    base = sample[-1]["close"]
    if base <= 0:
        return _ATR_MIN_PCT
    return max(_ATR_MIN_PCT, sum(ranges) / len(ranges) / base * 100.0)


def _true_ranges(rows: Sequence[Dict[str, Any]]) -> List[float]:
    """逐根真实波幅；首根按当日高低计算，与前视口径无关。"""
    values: List[float] = []
    for index, bar in enumerate(rows):
        base = rows[index - 1]["close"] if index > 0 else bar["close"]
        values.append(max(
            bar["high"] - bar["low"],
            abs(bar["high"] - base),
            abs(bar["low"] - base),
        ))
    return values


def _rolling_atr_pcts(
    rows: Sequence[Dict[str, Any]],
    true_ranges: Sequence[float],
    window: int = 14,
) -> List[float]:
    """用滚动和把 ATR 计算摊到 O(n)，语义与逐根调用 ``_prev_atr_pct`` 一致。"""
    width = max(1, int(window))
    running = 0.0
    output: List[float] = []
    for index, value in enumerate(true_ranges):
        running += float(value)
        if index >= width:
            running -= float(true_ranges[index - width])
        count = min(index + 1, width)
        base = rows[index]["close"]
        atr = running / count / base * 100.0 if base > 0 else _ATR_MIN_PCT
        output.append(max(_ATR_MIN_PCT, atr))
    return output


def detect_gaps(bars: Optional[Iterable[Any]], *, min_gap_pct: float = 0.0) -> List[Dict[str, Any]]:
    """逐根识别相对前收 / 前一日价格区间的开盘缺口。

    返回字段说明：
    - ``gap_pct``：（开盘 / 前收 - 1）×100，正为向上跳空；
    - ``gap_atr``：缺口幅度除以缺口发生前的 ATR%，用于跨股票可比；
    - ``kind``：``breakout_up`` / ``breakout_down`` / ``common_up`` /
      ``common_down``，突破型表示开盘越过前一日整个价格区间；
    - ``filled_prev_close``：当日价格是否回补前收；
    - ``filled_prev_range``：当日价格是否回到前一日价格区间内；
    - ``close_return_pct``：以开盘买入、当日收盘卖出的毛收益率（%）。
    """
    rows = _normalize(bars)
    atr_pcts = _rolling_atr_pcts(rows, _true_ranges(rows))
    records: List[Dict[str, Any]] = []
    for index in range(1, len(rows)):
        prev, bar = rows[index - 1], rows[index]
        gap_pct = (bar["open"] / prev["close"] - 1.0) * 100.0
        if abs(gap_pct) + 1e-12 < abs(float(min_gap_pct)):
            continue
        direction = "up" if gap_pct > 0 else "down" if gap_pct < 0 else "none"
        if direction == "none":
            continue
        atr_pct = atr_pcts[index - 1]
        breakout = bar["open"] > prev["high"] if direction == "up" else bar["open"] < prev["low"]
        kind = f"breakout_{direction}" if breakout else f"common_{direction}"
        filled_prev_close = bar["low"] <= prev["close"] if direction == "up" else bar["high"] >= prev["close"]
        filled_prev_range = bar["low"] <= prev["high"] if direction == "up" else bar["high"] >= prev["low"]
        records.append({
            "date": bar["date"],
            "prev_date": prev["date"],
            "direction": direction,
            "kind": kind,
            "gap_pct": round(gap_pct, 4),
            "gap_atr": round(abs(gap_pct) / atr_pct, 4),
            "prev_close": prev["close"],
            "prev_high": prev["high"],
            "prev_low": prev["low"],
            "open": bar["open"],
            "high": bar["high"],
            "low": bar["low"],
            "close": bar["close"],
            "filled_prev_close": bool(filled_prev_close),
            "filled_prev_range": bool(filled_prev_range),
            "close_return_pct": round((bar["close"] / bar["open"] - 1.0) * 100.0, 4),
        })
    return records


def latest_gap(bars: Optional[Iterable[Any]], *, min_gap_pct: float = 0.0) -> Optional[Dict[str, Any]]:
    """返回最近一个缺口；没有缺口时返回 ``None``。"""
    records = detect_gaps(bars, min_gap_pct=min_gap_pct)
    return records[-1] if records else None


def _stats(values: Sequence[float]) -> Dict[str, Optional[float]]:
    if not values:
        return {"count": 0, "win_rate": None, "mean": None, "worst": None}
    wins = sum(1 for value in values if value > 0)
    return {
        "count": len(values),
        "win_rate": round(wins / len(values) * 100.0, 2),
        "mean": round(sum(values) / len(values), 4),
        "worst": round(min(values), 4),
    }


def _daily_returns(records: Sequence[Mapping[str, Any]]) -> Dict[str, List[float]]:
    by_day: Dict[str, List[float]] = defaultdict(list)
    for record in records:
        day = str(record.get("date") or "")
        by_day[day].append(float(record.get("close_return_pct") or 0.0))
    return {day: values for day, values in by_day.items() if values}


def evaluate_gap_rule(
    records: Sequence[Mapping[str, Any]],
    *,
    direction: str = "down",
    min_gap_pct: Optional[float] = None,
    max_gap_pct: Optional[float] = None,
    breakout_only: bool = False,
    split_date: str = "",
    cost_pct: float = 0.2,
    min_train_trades: int = 40,
    min_train_days: int = 15,
    min_valid_trades: int = 15,
    min_valid_days: int = 8,
    sensitivity_drop_days: int = 1,
    required_win_rate: float = 70.0,
) -> Dict[str, Any]:
    """按开源缺口研究的检验框架评估一个缺口规则。

    做多缺口恢复时用 ``direction="down"``，做空延续时用 ``"up"``；
    成本 ``cost_pct`` 以百分点扣除。返回结果同时包含逐笔、按日、时间切分
    和剔除最强日敏感性统计，``robust`` 只有全部门槛同时满足才为 True。
    """
    selected: List[Dict[str, Any]] = []
    for record in records:
        if str(record.get("direction") or "") != direction:
            continue
        gap = abs(float(record.get("gap_pct") or 0.0))
        if min_gap_pct is not None and gap < float(min_gap_pct):
            continue
        if max_gap_pct is not None and gap >= float(max_gap_pct):
            continue
        if breakout_only and not str(record.get("kind") or "").startswith("breakout_"):
            continue
        item = dict(record)
        gross = float(record.get("close_return_pct") or 0.0)
        signed = gross if direction == "down" else -gross
        item["net_return_pct"] = signed - float(cost_pct)
        selected.append(item)

    net_records = [
        {"date": item.get("date", ""), "close_return_pct": item["net_return_pct"]}
        for item in selected
    ]
    daily = _daily_returns(net_records)
    day_means = {day: sum(values) / len(values) for day, values in daily.items()}

    train = [item for item in selected if not split_date or str(item.get("date") or "") < str(split_date)]
    valid = [item for item in selected if split_date and str(item.get("date") or "") >= str(split_date)]
    train_days = _daily_returns(
        [{"date": item.get("date", ""), "close_return_pct": item["net_return_pct"]} for item in train]
    )
    valid_days = _daily_returns(
        [{"date": item.get("date", ""), "close_return_pct": item["net_return_pct"]} for item in valid]
    )

    # 敏感性检验：按信号日的平均净收益排序，去掉最强的 N 天。
    drop_count = max(0, int(sensitivity_drop_days))
    ranked_days = sorted(day_means, key=day_means.get, reverse=True)
    sensitive_values = [
        value
        for day, values in daily.items()
        if day not in set(ranked_days[:drop_count])
        for value in values
    ]

    def _block(items: Sequence[Mapping[str, Any]], days: Mapping[str, List[float]]) -> Dict[str, Any]:
        values = [float(item["net_return_pct"]) for item in items]
        result = _stats(values)
        result["signal_days"] = len(days)
        result["daily_mean"] = round(sum(sum(v) / len(v) for v in days.values()) / len(days), 4) if days else None
        return result

    all_block = _block(selected, daily)
    train_block = _block(train, train_days)
    valid_block = _block(valid, valid_days)
    sensitive = _stats(sensitive_values)

    robust = bool(
        train_block["count"] >= min_train_trades
        and train_block["signal_days"] >= min_train_days
        and valid_block["count"] >= min_valid_trades
        and valid_block["signal_days"] >= min_valid_days
        and (train_block["win_rate"] or 0.0) >= required_win_rate
        and (valid_block["win_rate"] or 0.0) >= required_win_rate
        and (sensitive["win_rate"] or 0.0) >= required_win_rate
    )

    return {
        "robust": robust,
        "rule": {
            "direction": direction,
            "min_gap_pct": min_gap_pct,
            "max_gap_pct": max_gap_pct,
            "breakout_only": bool(breakout_only),
            "cost_pct": float(cost_pct),
            "split_date": str(split_date or ""),
        },
        "all": all_block,
        "train": train_block,
        "validation": valid_block,
        "sensitivity_drop_top_days": {
            "dropped_days": drop_count,
            **sensitive,
        },
        "sample_limitations": [
            "逐笔收益按开盘成交假设，日线数据无法验证真实成交价",
            "成本为固定百分点，未建模滑点、税费与涨跌停约束",
            "按信号日聚合用于识别集中交易日效应，不等于组合收益",
        ],
    }
