# -*- coding: utf-8 -*-
"""Helpers for parsing report sniper-point price values."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any, Dict, List, Optional

SNIPER_KEYS = ("ideal_buy", "secondary_buy", "stop_loss", "take_profit")
_NESTED_REPORT_KEYS = (
    "dashboard",
    "battle_plan",
    "sniper_points",
    "raw_result",
    "details",
    "trend_data",
    "price_position",
)


def parse_sniper_value(value: Any) -> Optional[float]:
    """Parse a sniper point value from report text into a positive price."""

    if value is None:
        return None
    if isinstance(value, (int, float)):
        parsed = float(value)
        return parsed if parsed > 0 else None

    text = str(value).replace(",", "").replace("，", "").strip()
    if not text or text in {"-", "—", "N/A"}:
        return None

    try:
        parsed = float(text)
        return parsed if parsed > 0 else None
    except ValueError:
        pass

    colon_pos = max(text.rfind("："), text.rfind(":"))
    yuan_pos = text.find("元", colon_pos + 1 if colon_pos != -1 else 0)
    if yuan_pos != -1:
        segment_start = colon_pos + 1 if colon_pos != -1 else 0
        segment = text[segment_start:yuan_pos]
        valid_numbers = []
        for match in re.finditer(r"-?\d+(?:\.\d+)?", segment):
            start_idx = match.start()
            if start_idx >= 2 and segment[start_idx - 2:start_idx].upper() == "MA":
                continue
            valid_numbers.append(match.group())
        if valid_numbers:
            try:
                parsed = abs(float(valid_numbers[-1]))
                return parsed if parsed > 0 else None
            except ValueError:
                pass

    paren_pos = len(text)
    for paren_char in ("(", "（"):
        pos = text.find(paren_char)
        if pos != -1:
            paren_pos = min(paren_pos, pos)
    search_text = text[:paren_pos].strip() or text

    valid_numbers = []
    for match in re.finditer(r"\d+(?:\.\d+)?", search_text):
        start_idx = match.start()
        if start_idx >= 2 and search_text[start_idx - 2:start_idx].upper() == "MA":
            continue
        valid_numbers.append(match.group())
    if valid_numbers:
        try:
            parsed = float(valid_numbers[-1])
            return parsed if parsed > 0 else None
        except ValueError:
            pass
    return None


def extract_sniper_points(result: Any) -> Dict[str, Optional[float]]:
    """Extract normalized sniper-point prices from a completed analysis result."""

    raw_points: Mapping[str, Any] = {}

    if hasattr(result, "get_sniper_points"):
        candidate = result.get_sniper_points() or {}
        if isinstance(candidate, Mapping):
            raw_points = candidate

    if not _has_any_sniper_value(raw_points):
        dashboard = getattr(result, "dashboard", None)
        if isinstance(dashboard, Mapping):
            raw_points = find_sniper_points(dashboard) or raw_points

    if not _has_any_sniper_value(raw_points):
        raw_response = getattr(result, "raw_response", None)
        if isinstance(raw_response, Mapping):
            raw_points = find_sniper_points(raw_response) or raw_points

    return {key: parse_sniper_value(raw_points.get(key)) for key in SNIPER_KEYS}


def _has_any_sniper_value(points: Mapping[str, Any]) -> bool:
    return any(points.get(key) not in (None, "") for key in SNIPER_KEYS)


def find_sniper_points(data: Mapping[str, Any]) -> Optional[Mapping[str, Any]]:
    if not isinstance(data, Mapping):
        return None

    if any(key in data for key in SNIPER_KEYS):
        return data

    sniper_points = data.get("sniper_points")
    if isinstance(sniper_points, Mapping) and sniper_points:
        return sniper_points

    battle_plan = data.get("battle_plan")
    if isinstance(battle_plan, Mapping):
        sniper_points = battle_plan.get("sniper_points")
        if isinstance(sniper_points, Mapping) and sniper_points:
            return sniper_points

    inner_dashboard = data.get("dashboard")
    if isinstance(inner_dashboard, Mapping):
        found = find_sniper_points(inner_dashboard)
        if found:
            return found

    return None


def derive_sniper_points(
    *,
    current_price: Any = None,
    atr: Any = None,
    ma20: Any = None,
    support_levels: Any = None,
    resistance_levels: Any = None,
) -> Dict[str, Optional[float]]:
    """Derive executable sniper points from price, ATR and support/resistance."""
    price = parse_sniper_value(current_price)
    supports = _positive_levels(support_levels)
    resistances = _positive_levels(resistance_levels)
    atr_value = parse_sniper_value(atr)
    ma20_value = parse_sniper_value(ma20)

    ideal_buy: Optional[float] = None
    secondary_buy: Optional[float] = None
    stop_loss: Optional[float] = None
    take_profit: Optional[float] = None

    if price is not None and price > 0:
        atr_value = atr_value if atr_value is not None and atr_value > 0 else price * 0.02
        below = [level for level in supports if level < price]
        above = [level for level in resistances if level > price]

        ideal_buy = max(below) if below else price - max(atr_value * 0.6, price * 0.01)
        secondary_buy = (
            below[-2]
            if len(below) >= 2
            else ideal_buy - max(atr_value, price * 0.01)
        )
        stop_loss = (
            below[0]
            if below
            else (
                max(ma20_value, price - atr_value * 2.0)
                if ma20_value is not None and ma20_value > 0
                else price - atr_value * 2.0
            )
        )
        stop_loss = min(stop_loss, price - max(atr_value * 0.3, price * 0.003))
        take_profit = min(above) if above else price + max(atr_value * 2.5, price * 0.03)
    else:
        # 兼容旧报告：没有现价时仍可使用已保存的支撑/压力位。
        ideal_buy = supports[-1] if supports else None
        secondary_buy = supports[-2] if len(supports) >= 2 else None
        stop_loss = supports[0] if supports else None
        take_profit = min(resistances) if resistances else None

    return {
        "ideal_buy": _rounded_positive(ideal_buy),
        "secondary_buy": _rounded_positive(secondary_buy),
        "stop_loss": _rounded_positive(stop_loss),
        "take_profit": _rounded_positive(take_profit),
    }


def resolve_sniper_point_values(
    strategy_data: Optional[Mapping[str, Any]] = None,
    *,
    fallback_sources: Optional[Iterable[Any]] = None,
    current_price: Any = None,
) -> Dict[str, Optional[str]]:
    """Resolve display values while preserving valid model text and deriving only missing fields."""
    sources = [
        source
        for source in [strategy_data, *(fallback_sources or [])]
        if isinstance(source, Mapping)
    ]
    derived = derive_sniper_points(
        current_price=_first_nested_value(
            sources,
            "current_price",
            aliases=("price",),
            explicit=current_price,
        ),
        atr=_first_nested_value(sources, "atr14", aliases=("atr",)),
        ma20=_first_nested_value(sources, "ma20"),
        support_levels=_first_nested_value(
            sources,
            "support_levels",
            aliases=("support_level", "supports"),
        ),
        resistance_levels=_first_nested_value(
            sources,
            "resistance_levels",
            aliases=("resistance_level", "resistances"),
        ),
    )

    resolved: Dict[str, Optional[str]] = {}
    for key in SNIPER_KEYS:
        raw_value = _first_sniper_value(sources, key)
        if raw_value is not None:
            resolved[key] = str(raw_value).strip()
            continue
        value = derived.get(key)
        resolved[key] = str(round(value, 2)) if value is not None and value > 0 else None
    return resolved


def _positive_levels(values: Any) -> List[float]:
    if values is None or isinstance(values, Mapping):
        return []
    if isinstance(values, (str, bytes)):
        candidates = [values]
    elif isinstance(values, Iterable):
        candidates = list(values)
    else:
        candidates = [values]

    parsed_levels = []
    for value in candidates:
        parsed = parse_sniper_value(value)
        if parsed is not None and parsed > 0:
            parsed_levels.append(parsed)
    return sorted(parsed_levels)


def _rounded_positive(value: Optional[float]) -> Optional[float]:
    if value is None or value <= 0:
        return None
    return round(float(value), 2)


def _first_sniper_value(
    sources: Iterable[Mapping[str, Any]],
    key: str,
) -> Any:
    for source in sources:
        value = source.get(key)
        if parse_sniper_value(value) is not None:
            return value
        nested = _find_nested_value(source, key)
        if parse_sniper_value(nested) is not None:
            return nested
    return None


def _first_nested_value(
    sources: Iterable[Mapping[str, Any]],
    key: str,
    *,
    aliases: Iterable[str] = (),
    explicit: Any = None,
) -> Any:
    if parse_sniper_value(explicit) is not None:
        return explicit
    for source in sources:
        for candidate_key in (key, *aliases):
            value = _find_nested_value(source, candidate_key)
            if value not in (None, "", [], {}):
                return value
    return None


def _find_nested_value(
    data: Any,
    key: str,
    *,
    depth: int = 4,
) -> Any:
    if depth < 0 or not isinstance(data, Mapping):
        return None
    value = data.get(key)
    if value not in (None, "", [], {}):
        return value
    for nested_key in _NESTED_REPORT_KEYS:
        nested = data.get(nested_key)
        found = _find_nested_value(nested, key, depth=depth - 1)
        if found not in (None, "", [], {}):
            return found
    return None
