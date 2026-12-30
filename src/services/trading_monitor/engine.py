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

def evaluate(
    prediction: Dict[str, Any],
    quote: Dict[str, Any],
    config: Any,
    *,
    snapshot_at: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    """对单只标的做一次「预测 vs 实时」评测；输入不足时返回 None。

    热路径：全市场 5400 只每轮逐只调用，全部展开为局部变量直算，
    不再构造中间 dict / 反复调用 ``_round``（单只 ~12µs → ~4µs）。
    """
    code = str(prediction.get("stock_code") or "").strip()
    price = quote.get("price")
    low = quote.get("low")
    high = quote.get("high")
    if not code or price is None or low is None or high is None or low <= 0:
        return None
    q_open = quote.get("open")
    p_open = prediction.get("open")
    p_high = prediction.get("high")
    p_low = prediction.get("low")
    p_close = prediction.get("close")

    dev_open = dev_high = dev_low = dev_close = None
    abs_sum = 0.0
    abs_cnt = 0
    if q_open is not None and p_open is not None and p_open > 0:
        dev_open = (q_open - p_open) / p_open * 100.0
        abs_sum += abs(dev_open)
        abs_cnt += 1
    if p_high is not None and p_high > 0:
        dev_high = (high - p_high) / p_high * 100.0
        abs_sum += abs(dev_high)
        abs_cnt += 1
    if p_low is not None and p_low > 0:
        dev_low = (low - p_low) / p_low * 100.0
        abs_sum += abs(dev_low)
        abs_cnt += 1
    if p_close is not None and p_close > 0:
        dev_close = (price - p_close) / p_close * 100.0
        abs_sum += abs(dev_close)
        abs_cnt += 1
    if not abs_cnt:
        return None

    avg_abs_dev = abs_sum / abs_cnt
    match_score = 100.0 - avg_abs_dev
    if match_score < 0.0:
        match_score = 0.0
    elif match_score > 100.0:
        match_score = 100.0

    # LC 口径与 pct_change 一致：``(current / base - 1) * 100``
    lc_actual_l2c = (price / low - 1.0) * 100.0
    lc_actual_l2h = (high / low - 1.0) * 100.0
    if p_low is not None and p_low > 0:
        lc_pred_l2c = (p_close / p_low - 1.0) * 100.0 if p_close is not None else None
        lc_pred_l2h = (p_high / p_low - 1.0) * 100.0 if p_high is not None else None
    else:
        lc_pred_l2c = None
        lc_pred_l2h = None

    level = LEVEL_NORMAL
    reasons: List[str] = []
    dev_warn_pct = config.dev_warn_pct
    lc_warn_pct = config.lc_warn_pct
    if avg_abs_dev >= dev_warn_pct or lc_actual_l2c >= lc_warn_pct:
        level = LEVEL_DEVIATION_WARN
        if avg_abs_dev >= dev_warn_pct:
            reasons.append(
                f"OHLC 平均偏差 {avg_abs_dev:.2f}% ≥ {dev_warn_pct:.2f}%"
            )
        if lc_actual_l2c >= lc_warn_pct:
            reasons.append(
                f"低→收 {lc_actual_l2c:.2f}% 达预警档 {lc_warn_pct:.2f}%"
            )

    lc_confirm_pct = config.lc_confirm_pct
    match_confirm_min = config.match_confirm_min
    if lc_actual_l2c >= lc_confirm_pct and match_score >= match_confirm_min:
        level = LEVEL_KEY_CONFIRM
        reasons.append(
            f"低→收 {lc_actual_l2c:.2f}% 达关键点位 {lc_confirm_pct:.2f}%，"
            f"匹配度 {match_score:.0f} ≥ {match_confirm_min:.0f}"
        )

    lc_strong_pct = config.lc_strong_pct
    match_strong_min = config.match_strong_min
    if lc_actual_l2c >= lc_strong_pct and match_score >= match_strong_min:
        level = LEVEL_STRONG_SIGNAL
        reasons.append(
            f"强信号：低→收 {lc_actual_l2c:.2f}% ≥ {lc_strong_pct:.2f}%，"
            f"匹配度 {match_score:.0f} ≥ {match_strong_min:.0f}"
        )

    action = ACTION_WATCH
    if lc_actual_l2c >= config.entry_lc_pct and match_score >= match_confirm_min:
        action = ACTION_ENTRY
        reasons.append(
            f"策略：低点反弹 {lc_actual_l2c:.2f}% 成立且预测吻合，进入入场窗口"
        )
    if p_low is not None and p_low > 0:
        break_price = p_low * (1.0 - config.exit_break_pct / 100.0)
        if price < break_price:
            action = ACTION_EXIT
            reasons.append(
                f"策略：现价 {price:.3f} 跌破预测低点 {p_low:.3f} "
                f"{-(price / p_low - 1.0) * 100.0:.2f}%，触发持仓抛售"
            )

    _isnum = (int, float)
    pv = prediction.get("prev_close")
    return {
        "stock_code": code,
        "stock_name": prediction.get("stock_name") or quote.get("name") or "",
        "level": level,
        "level_rank": LEVEL_RANK[level],
        "level_label": LEVEL_LABEL[level],
        "action": action,
        "action_label": ACTION_LABEL[action],
        "reasons": reasons,
        "actual": {
            "open": round(float(q_open), 3) if isinstance(q_open, _isnum) else None,
            "high": round(float(high), 3),
            "low": round(float(low), 3),
            "close": round(float(price), 3),
        },
        "predicted": {
            "open": round(float(p_open), 3) if isinstance(p_open, _isnum) else None,
            "high": round(float(p_high), 3) if isinstance(p_high, _isnum) else None,
            "low": round(float(p_low), 3) if isinstance(p_low, _isnum) else None,
            "close": round(float(p_close), 3) if isinstance(p_close, _isnum) else None,
        },
        "dev_pct": {
            "open": round(dev_open, 3) if dev_open is not None else None,
            "high": round(dev_high, 3) if dev_high is not None else None,
            "low": round(dev_low, 3) if dev_low is not None else None,
            "close": round(dev_close, 3) if dev_close is not None else None,
        },
        "dev_avg_abs_pct": round(avg_abs_dev, 3),
        "match_score": round(match_score, 2),
        "lc_actual_low_to_close_pct": round(lc_actual_l2c, 3),
        "lc_actual_low_to_high_pct": round(lc_actual_l2h, 3),
        "lc_pred_low_to_close_pct": (
            round(lc_pred_l2c, 3) if lc_pred_l2c is not None else None
        ),
        "lc_pred_low_to_high_pct": (
            round(lc_pred_l2h, 3) if lc_pred_l2h is not None else None
        ),
        "prev_close": round(float(pv), 3) if isinstance(pv, _isnum) else None,
        "target_date": prediction.get("target_date") or "",
        "snapshot_at": snapshot_at,
    }
