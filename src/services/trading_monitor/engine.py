# -*- coding: utf-8 -*-
"""纯计算引擎：LC 触发、OHLC 偏差/匹配度、三级提醒与策略动作。

刻意做成无副作用、无 IO 的纯函数，方便单测覆盖边界，也让调度线程只负责取数与留痕。

口径（与四价强弱榜一致）
    · LC = 低→收 与 低→高 两个幅度，分母都是**低点**：
        low_to_close = (close − low) / low × 100
        low_to_high  = (high  − low) / low × 100
    · 偏差率按字段逐项比较「实际值 vs 预测值」：``(实际 − 预测) / 预测 × 100``；
    · 匹配度 = ``100 − 各字段绝对偏差的均值``，裁剪到 0~100。

三级提醒
    1. ``deviation_warn``  普通偏差预警：OHLC 平均偏差或 LC 达到第一档；
    2. ``key_confirm``     关键点位确认：LC 达到关键档**且**预测匹配度达标；
    3. ``strong_signal``   强交易信号：LC 达到强档**且**匹配度达到强门槛。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from src.utils.numbers import pct_change

LEVEL_NORMAL = "normal"
LEVEL_DEVIATION_WARN = "deviation_warn"
LEVEL_KEY_CONFIRM = "key_confirm"
LEVEL_STRONG_SIGNAL = "strong_signal"

LEVEL_RANK = {
    LEVEL_NORMAL: 0,
    LEVEL_DEVIATION_WARN: 1,
    LEVEL_KEY_CONFIRM: 2,
    LEVEL_STRONG_SIGNAL: 3,
}

LEVEL_LABEL = {
    LEVEL_NORMAL: "正常",
    LEVEL_DEVIATION_WARN: "普通偏差预警",
    LEVEL_KEY_CONFIRM: "关键点位确认",
    LEVEL_STRONG_SIGNAL: "强交易信号",
}

ACTION_WATCH = "watch"
ACTION_ENTRY = "entry"
ACTION_EXIT = "exit"

ACTION_LABEL = {
    ACTION_WATCH: "观察",
    ACTION_ENTRY: "入场提示",
    ACTION_EXIT: "抛售提示",
}

_OHLC_FIELDS = ("open", "high", "low", "close")


def _round(value: Optional[float], digits: int = 3) -> Optional[float]:
    return round(float(value), digits) if isinstance(value, (int, float)) else None


def _pct(numerator: float, denominator: float) -> Optional[float]:
    if denominator is None or denominator <= 0:
        return None
    return pct_change(numerator, denominator)


def _abs_dev(actual: Optional[float], predicted: Optional[float]) -> Optional[float]:
    if actual is None or predicted is None or predicted <= 0:
        return None
    return abs(actual - predicted) / predicted * 100.0


def _lc(close: Optional[float], high: Optional[float], low: Optional[float]) -> tuple:
    """返回 ``(低→收, 低→高)``；低点缺失时两者都为 None。"""
    if low is None or low <= 0:
        return None, None
    return _pct(close, low), _pct(high, low)


def evaluate(
    prediction: Dict[str, Any],
    quote: Dict[str, Any],
    config: Any,
    *,
    snapshot_at: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    """对单只标的做一次「预测 vs 实时」评测；输入不足时返回 None。"""
    code = str(prediction.get("stock_code") or "").strip()
    price = quote.get("price")
    low = quote.get("low")
    high = quote.get("high")
    if not code or price is None or low is None or high is None or low <= 0:
        return None

    actual = {
        "open": quote.get("open"),
        "high": high,
        "low": low,
        "close": price,
    }
    predicted = {
        "open": prediction.get("open"),
        "high": prediction.get("high"),
        "low": prediction.get("low"),
        "close": prediction.get("close"),
    }

    dev: Dict[str, Optional[float]] = {}
    abs_devs: List[float] = []
    for name in _OHLC_FIELDS:
        if actual[name] is None or predicted[name] is None or predicted[name] <= 0:
            dev[name] = None
            continue
        signed = (actual[name] - predicted[name]) / predicted[name] * 100.0
        dev[name] = signed
        abs_devs.append(abs(signed))

    if not abs_devs:
        return None
    avg_abs_dev = sum(abs_devs) / len(abs_devs)
    match_score = max(0.0, min(100.0, 100.0 - avg_abs_dev))

    lc_actual_l2c, lc_actual_l2h = _lc(price, high, low)
    lc_pred_l2c, lc_pred_l2h = _lc(
        predicted["close"], predicted["high"], predicted["low"]
    )
    if lc_actual_l2c is None:
        return None

    level = LEVEL_NORMAL
    reasons: List[str] = []
    if avg_abs_dev >= config.dev_warn_pct or lc_actual_l2c >= config.lc_warn_pct:
        level = LEVEL_DEVIATION_WARN
        if avg_abs_dev >= config.dev_warn_pct:
            reasons.append(
                f"OHLC 平均偏差 {avg_abs_dev:.2f}% ≥ {config.dev_warn_pct:.2f}%"
            )
        if lc_actual_l2c >= config.lc_warn_pct:
            reasons.append(
                f"低→收 {lc_actual_l2c:.2f}% 达预警档 {config.lc_warn_pct:.2f}%"
            )

    if (
        lc_actual_l2c >= config.lc_confirm_pct
        and match_score >= config.match_confirm_min
    ):
        level = LEVEL_KEY_CONFIRM
        reasons.append(
            f"低→收 {lc_actual_l2c:.2f}% 达关键点位 {config.lc_confirm_pct:.2f}%，"
            f"匹配度 {match_score:.0f} ≥ {config.match_confirm_min:.0f}"
        )

    if (
        lc_actual_l2c >= config.lc_strong_pct
        and match_score >= config.match_strong_min
    ):
        level = LEVEL_STRONG_SIGNAL
        reasons.append(
            f"强信号：低→收 {lc_actual_l2c:.2f}% ≥ {config.lc_strong_pct:.2f}%，"
            f"匹配度 {match_score:.0f} ≥ {config.match_strong_min:.0f}"
        )

    action = ACTION_WATCH
    pred_low = predicted["low"]
    if (
        lc_actual_l2c >= config.entry_lc_pct
        and match_score >= config.match_confirm_min
    ):
        action = ACTION_ENTRY
        reasons.append(
            f"策略：低点反弹 {lc_actual_l2c:.2f}% 成立且预测吻合，进入入场窗口"
        )
    if pred_low is not None and pred_low > 0:
        break_price = pred_low * (1.0 - config.exit_break_pct / 100.0)
        if price < break_price:
            action = ACTION_EXIT
            reasons.append(
                f"策略：现价 {price:.3f} 跌破预测低点 {pred_low:.3f} "
                f"{-_pct(price, pred_low):.2f}%，触发持仓抛售"
            )

    return {
        "stock_code": code,
        "stock_name": prediction.get("stock_name") or quote.get("name") or "",
        "level": level,
        "level_rank": LEVEL_RANK[level],
        "level_label": LEVEL_LABEL[level],
        "action": action,
        "action_label": ACTION_LABEL[action],
        "reasons": reasons,
        "actual": {name: _round(value) for name, value in actual.items()},
        "predicted": {name: _round(value) for name, value in predicted.items()},
        "dev_pct": {name: _round(value) for name, value in dev.items()},
        "dev_avg_abs_pct": round(avg_abs_dev, 3),
        "match_score": round(match_score, 2),
        "lc_actual_low_to_close_pct": round(lc_actual_l2c, 3),
        "lc_actual_low_to_high_pct": _round(lc_actual_l2h),
        "lc_pred_low_to_close_pct": _round(lc_pred_l2c),
        "lc_pred_low_to_high_pct": _round(lc_pred_l2h),
        "prev_close": _round(prediction.get("prev_close")),
        "target_date": prediction.get("target_date") or "",
        "snapshot_at": snapshot_at,
    }
