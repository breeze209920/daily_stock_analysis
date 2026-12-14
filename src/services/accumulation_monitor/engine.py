# -*- coding: utf-8 -*-
"""吸筹动作纯计算引擎：现价 vs 吸筹区间 → 分级动作信号。

无副作用、无 IO，方便单测。动作口径与前端 ``utils/monitorAccumulation.ts`` 完全一致：

- 区间含边界：price > high 上破 / price < low 下破 / 其余区间内；
- 结构失效（zone_break）：现价跌破活跃吸筹区间下沿，critical；
- 强吸筹启动（accum_strong）：活跃区间且强度 strong，warning→可升级为强通知；
- 回踩到位（zone_touch）：现价落入区间容差带内，info。

只有活跃区间（status=active）才产生动作；早期信号（尚未形成区间）与闭合区间只做展示，
避免用不确定的结构误导当下操作。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

LEVEL_NONE = "none"
LEVEL_INFO = "info"
LEVEL_WARNING = "warning"
LEVEL_CRITICAL = "critical"

LEVEL_RANK = {LEVEL_NONE: 0, LEVEL_INFO: 1, LEVEL_WARNING: 2, LEVEL_CRITICAL: 3}

_GRADE_RANK = {"weak": 1, "medium": 2, "strong": 3}


def _num(value: Any) -> Optional[float]:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def _pick_active_zone(analysis: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """优先取后端 active_zone，其次从 zones 里找 status=active 的最后一个。"""
    active = analysis.get("active_zone")
    if isinstance(active, dict) and str(active.get("status") or "") == "active":
        return active
    zones = analysis.get("zones")
    if not isinstance(zones, (list, tuple)):  # 脏数据不打断整轮评测
        zones = []
    for zone in reversed(zones):
        if isinstance(zone, dict) and str(zone.get("status") or "") == "active":
            return zone
    return None


def grade_ok(grade: Optional[str], min_grade: str) -> bool:
    return _GRADE_RANK.get(str(grade or "").lower(), 0) >= _GRADE_RANK.get(min_grade, 2)


def evaluate_action(
    analysis: Dict[str, Any],
    price: Any,
    config: Any,
) -> Optional[Dict[str, Any]]:
    """对单只标的评测吸筹动作；无有效区间/现价/未达强度时返回 None。"""
    value = _num(price)
    if value is None or value <= 0 or not analysis:
        return None

    zone = _pick_active_zone(analysis)
    grade = str((zone or {}).get("grade") or "").lower()
    if zone is None or not grade_ok(grade, getattr(config, "min_grade", "medium")):
        return None

    low = _num(zone.get("price_low"))
    high = _num(zone.get("price_high"))
    if low is None or high is None or low <= 0 or high < low:
        return None

    tol = max(0.0, float(getattr(config, "zone_touch_pct", 0.3)))
    reasons: List[str] = []
    action = "zone_watch"
    level = LEVEL_NONE

    if value < low * (1.0 - tol / 100.0):
        action = "zone_break"
        level = LEVEL_CRITICAL
        reasons.append(
            f"现价 {value:.3f} 跌破活跃吸筹区间下沿 {low:.3f}（-{tol:g}% 容差），结构失效"
        )
    elif value > high:
        action = "zone_breakout"
        level = LEVEL_INFO
        reasons.append(
            f"现价 {value:.3f} 上破吸筹区间上沿 {high:.3f}，不追高，等回踩确认"
        )
    else:
        action = "zone_touch"
        level = LEVEL_INFO if grade != "strong" else LEVEL_WARNING
        reasons.append(
            f"现价 {value:.3f} 落在活跃吸筹区间 {low:.3f}–{high:.3f}（强度{grade}），可留意准备买入"
        )

    return {
        "stock_code": str(analysis.get("stock_code") or "").strip(),
        "stock_name": "",
        "action": action,
        "level": level,
        "level_rank": LEVEL_RANK[level],
        "grade": grade,
        "price": round(value, 3),
        "zone_low": round(low, 3),
        "zone_high": round(high, 3),
        "duration_days": zone.get("duration_days"),
        "reasons": reasons,
    }
