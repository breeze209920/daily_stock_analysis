# -*- coding: utf-8 -*-
"""
Shared data parsing and normalization helpers.
"""

import json
import math
import os
from collections.abc import Mapping
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple

_MODEL_PLACEHOLDER_VALUES = {"unknown", "error", "none", "null", "n/a"}
SIGNAL_ATTRIBUTION_WEIGHT_KEYS: Tuple[str, ...] = (
    "technical_indicators",
    "news_sentiment",
    "fundamentals",
    "market_conditions",
)
SIGNAL_ATTRIBUTION_SIGNAL_KEYS: Tuple[str, ...] = (
    "strongest_bullish_signal",
    "strongest_bearish_signal",
)


def assign_columns(df: Any, new_cols: Dict[str, Any]) -> Any:
    """一次性写入多列并返回新的 DataFrame（不改动入参）。

    背景：``df[col] = series`` 每写一列都会重建一次 BlockManager。实测在 120 行 × 10 列
    的 K 线帧上，逐列赋值 5.03ms，改为一次 ``pd.concat`` 后 0.73ms（**6.9×**）；
    K 线指标计算单次就要写十几列，是本地量化引擎的主要热点之一。

    安全回退：新列长度与 ``df`` 不一致、或 ``df.index`` 含重复标签时，退回逐列赋值
    （concat 按标签对齐会在重复标签下把行数放大）。

    重名列：``df`` 中已存在与 ``new_cols`` 同名的列时，先剔除旧列再 concat。
    否则会产生重复列，下游用 ``last.get("ma20")`` 取列会得到 Series 而非标量，
    在真值判断处抛 ``ValueError: truth value of a Series is ambiguous``。
    """
    if not new_cols:
        return df

    import numpy as np
    import pandas as pd

    length = len(df)
    arrays: Dict[str, Any] = {}
    for key, value in new_cols.items():
        arr = np.asarray(value)
        if arr.ndim != 1 or len(arr) != length:
            return _assign_columns_sequential(df, new_cols)
        arrays[key] = arr

    if df.index.has_duplicates:
        return _assign_columns_sequential(df, new_cols)

    block = pd.DataFrame(arrays, index=df.index)
    # 新列语义上应覆盖 df 中的同名旧列：先剔除旧列，避免 concat 产生重复列。
    # （修复前此处直接 concat，遇到 df 已有 ma5/ma10/ma20 时会产出重复列，
    #   使 project_paths 内 last.get("ma20") 返回 Series 并抛 ValueError，
    #   最终导致 K线预测/周期标定 全线静默失败。）
    overlap = [col for col in arrays if col in df.columns]
    base = df.drop(columns=overlap) if overlap else df
    return pd.concat([base, block], axis=1)


def _assign_columns_sequential(df: Any, new_cols: Dict[str, Any]) -> Any:
    out = df.copy()
    for key, value in new_cols.items():
        out[key] = value
    return out


def normalize_model_used(value: Any) -> Optional[str]:
    """Normalize placeholder/empty model values to None."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text.lower() in _MODEL_PLACEHOLDER_VALUES:
        return None
    return text


def parse_json_field(value: Any) -> Any:
    """Best-effort JSON parse for string values; passthrough for others."""
    if value is None:
        return None
    if isinstance(value, str):
        try:
            return json.loads(value)
        except (json.JSONDecodeError, TypeError, ValueError):
            return value
    return value


def safe_json_loads(value: Any, default: Any = None) -> Any:
    """Parse JSON text, returning ``default`` on blank/invalid input.

    统一散落的 ``try/except json.loads`` 容错样板：None/空串/解析失败一律回退
    ``default``（默认 None），调用方按业务语义传入 ``{}`` / ``[]`` 等兜底值。
    """
    if value is None:
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default


def json_default(obj: Any) -> Any:
    """JSON 序列化兜底：日期/数值/布尔类型转可序列化对象（供 ``json.dumps(default=...)`` 使用）。"""
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    try:
        import numpy as np

        if isinstance(obj, np.integer):
            return int(obj)
        if isinstance(obj, np.floating):
            return float(obj)
        if isinstance(obj, np.bool_):
            return bool(obj)
    except ImportError:  # pragma: no cover
        pass
    return str(obj)


def safe_float(value: Any, default: float = 0.0) -> float:
    """Convert to a finite float, returning ``default`` on None/invalid/non-finite input."""
    try:
        v = float(value) if value is not None else default
    except (TypeError, ValueError):
        return default
    return v if math.isfinite(v) else default


def split_csv(value: str) -> List[str]:
    """Split a CSV string into stripped, non-empty items."""
    return [item.strip() for item in (value or "").split(",") if item.strip()]


def env_float(name: str, default: float) -> float:
    """Parse a finite float env var; return default on missing/invalid/non-finite values."""
    try:
        v = float(os.environ.get(name, ""))
    except (TypeError, ValueError):
        return default
    return v if math.isfinite(v) else default


def env_int(name: str, default: int) -> int:
    """Parse an int env var; return default on missing/invalid values."""
    try:
        return int(os.environ.get(name, ""))
    except (TypeError, ValueError):
        return default


def first_non_empty(*values: Any) -> Optional[str]:
    """Return the first value whose stripped text is non-empty; else None."""
    for value in values:
        text = str(value or "").strip()
        if text:
            return text
    return None


def as_mapping(value: Any) -> Dict[str, Any]:
    """Coerce a Mapping into a plain dict; non-mapping values become {}."""
    return dict(value) if isinstance(value, Mapping) else {}


def as_list(value: Any) -> List[Any]:
    """Return ``value`` when it is a list; otherwise return []."""
    return value if isinstance(value, list) else []


def parse_json_mapping(value: str) -> Optional[Dict[str, Any]]:
    """Parse a JSON object string into a mapping; return None for invalid/non-object input."""
    parsed = safe_json_loads(value, None)
    return parsed if isinstance(parsed, Mapping) else None


def _non_empty_dict(value: Any) -> Optional[Dict[str, Any]]:
    if not isinstance(value, dict):
        return None
    return value if value else None


def _normalize_belong_boards(value: Any) -> List[Dict[str, Any]]:
    if not isinstance(value, list):
        return []

    normalized: List[Dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        if name is None:
            continue
        name_text = str(name).strip()
        if not name_text:
            continue
        board = {"name": name_text}
        if item.get("code") is not None:
            code_text = str(item.get("code")).strip()
            if code_text:
                board["code"] = code_text
        if item.get("type") is not None:
            type_text = str(item.get("type")).strip()
            if type_text:
                board["type"] = type_text
        normalized.append(board)
    return normalized


def _safe_float(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return None
            if text.endswith("%"):
                text = text[:-1].strip()
            return float(text)
        return float(value)
    except (TypeError, ValueError):
        return None


def _normalize_sector_ranking_items(value: Any) -> List[Dict[str, Any]]:
    if not isinstance(value, list):
        return []

    normalized: List[Dict[str, Any]] = []
    for item in value:
        if not isinstance(item, dict):
            continue
        name = item.get("name")
        if name is None:
            continue
        name_text = str(name).strip()
        if not name_text:
            continue
        ranking_item: Dict[str, Any] = {"name": name_text}
        for optional_field in ("code", "source", "updated_at"):
            if item.get(optional_field) is not None:
                optional_text = str(item.get(optional_field)).strip()
                if optional_text:
                    ranking_item[optional_field] = optional_text
        change_pct = _safe_float(item.get("change_pct"))
        if change_pct is not None:
            ranking_item["change_pct"] = change_pct
        normalized.append(ranking_item)
    return normalized


def _normalize_sector_rankings(value: Any) -> Optional[Dict[str, List[Dict[str, Any]]]]:
    if not isinstance(value, dict):
        return None

    return {
        "top": _normalize_sector_ranking_items(value.get("top")),
        "bottom": _normalize_sector_ranking_items(value.get("bottom")),
    }


def _extract_ranking_payload_from_block(value: Any) -> Any:
    if not isinstance(value, dict):
        return None
    if "top" in value or "bottom" in value:
        return value

    status = value.get("status")
    if status not in {"ok", "partial", None}:
        return None
    data = value.get("data")
    if isinstance(data, dict):
        return data
    return None


def _is_empty_value(value: Any) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _deep_merge_dicts(*values: Any) -> Optional[Dict[str, Any]]:
    merged: Dict[str, Any] = {}
    has_value = False
    for value in values:
        obj = parse_json_field(value)
        if not isinstance(obj, dict):
            continue
        has_value = True
        for key, item in obj.items():
            if _is_empty_value(item):
                continue
            existing = merged.get(key)
            if isinstance(existing, dict) and isinstance(item, dict):
                nested = _deep_merge_dicts(existing, item)
                if nested:
                    merged[key] = nested
            else:
                merged[key] = item
    return merged if has_value else None


def flatten_fundamental_context(context: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """把 ``get_fundamental_context`` 的**嵌套分块**结构展平成扁平键。

    背景（本仓一个真实存在的静默失效点）：``QuantScoringAggregator``（打分）与
    ``RiskControlService``（风控）读的都是顶层扁平键（``pe_ttm`` / ``roe`` /
    ``dividend_yield`` / ``market_cap``），而 ``pipeline`` 传进来的是

        {"valuation": {"data": {...}}, "growth": {"data": {...}}, "earnings": {"data": {...}}}

    这样的分块结构 —— 两边层级对不上，取到的永远是 ``None``，于是
    **基本面加减分从未生效**（``fund_score`` 恒为默认 50，市值过滤恒不触发）。
    本函数是唯一权威的展平映射，两个调用方都应先过这里。

    入参**已是扁平结构时原样返回**（不做二次展平），因此对两类调用方都安全。

    字段口径（如实标注，不张冠李戴）：
      · ``pe``：实时行情的「市盈率-动态」；该结构里**没有** PE(TTM)，故不伪造 ``pe_ttm``。
      · ``dividend_yield``：TTM 股息率（TTM 每股股利 ÷ 最新价）。
      · ``market_cap``：由 ``total_mv`` 换算为**亿元**。实测 ``total_mv`` 单位为元
        （样例：3461000000.0 → 34.61 亿），故除以 1e8。
    """
    if not isinstance(context, Mapping):
        return {}
    blocks = ("valuation", "growth", "earnings", "market", "institution")
    if not any(
        isinstance(context.get(b), Mapping) and "data" in context[b]  # type: ignore[operator]
        for b in blocks
    ):
        return dict(context)

    def _block(name: str) -> Dict[str, Any]:
        blk = context.get(name)
        if not isinstance(blk, Mapping):
            return {}
        data = blk.get("data")
        return dict(data) if isinstance(data, Mapping) else {}

    valuation, growth, earnings = _block("valuation"), _block("growth"), _block("earnings")
    dividend = earnings.get("dividend") if isinstance(earnings.get("dividend"), Mapping) else {}
    financial = earnings.get("financial_report") if isinstance(earnings.get("financial_report"), Mapping) else {}

    total_mv = valuation.get("total_mv")
    flat: Dict[str, Any] = {}
    for key, value in (
        ("pe", valuation.get("pe_ratio")),
        ("pb", valuation.get("pb_ratio")),
        ("total_mv", total_mv),
        ("circ_mv", valuation.get("circ_mv")),
        ("market_cap", (total_mv / 1e8) if isinstance(total_mv, (int, float)) and total_mv else None),
        ("roe", growth.get("roe") or financial.get("roe")),
        ("revenue_yoy", growth.get("revenue_yoy")),
        ("net_profit_yoy", growth.get("net_profit_yoy")),
        ("gross_margin", growth.get("gross_margin")),
        ("dividend_yield", (dividend or {}).get("ttm_dividend_yield_pct")),
    ):
        if value is not None:
            flat[key] = value
    return flat


def extract_fundamental_context(
    context_snapshot: Any,
    fallback_fundamental_payload: Any = None,
) -> Optional[Dict[str, Any]]:
    """
    Resolve fundamental_context from context snapshot, with optional fallback payload.
    """
    fallback_obj = parse_json_field(fallback_fundamental_payload)
    top_level_fundamental = None
    enhanced_fundamental = None
    snapshot_obj = parse_json_field(context_snapshot)
    if isinstance(snapshot_obj, dict):
        enhanced = snapshot_obj.get("enhanced_context")
        if isinstance(enhanced, dict):
            fundamental = enhanced.get("fundamental_context")
            if isinstance(fundamental, dict):
                enhanced_fundamental = fundamental
        raw_top_level = snapshot_obj.get("fundamental_context")
        if isinstance(raw_top_level, dict):
            top_level_fundamental = raw_top_level

    return _deep_merge_dicts(
        fallback_obj,
        top_level_fundamental,
        enhanced_fundamental,
    )


def extract_realtime_detail_fields(context_snapshot: Any) -> Dict[str, Any]:
    """
    Extract stable realtime price/change fields from persisted context snapshots.

    Supports both the standard `enhanced_context.realtime` layout and the
    agent-mode top-level `realtime_quote` compatibility shape.
    """
    snapshot_obj = parse_json_field(context_snapshot)
    if not isinstance(snapshot_obj, dict):
        return {"current_price": None, "change_pct": None}

    current_price = None
    change_pct = None

    enhanced = snapshot_obj.get("enhanced_context")
    if isinstance(enhanced, dict):
        realtime = enhanced.get("realtime")
        if isinstance(realtime, dict):
            current_price = realtime.get("price")
            change_pct = realtime.get("change_pct")

    for field in ("realtime_quote_raw", "realtime_quote"):
        realtime_payload = snapshot_obj.get(field)
        if not isinstance(realtime_payload, dict):
            continue
        if current_price is None:
            current_price = realtime_payload.get("price")
        if change_pct is None:
            change_pct = realtime_payload.get("change_pct")
        if change_pct is None:
            change_pct = realtime_payload.get("pct_chg")

    return {
        "current_price": current_price,
        "change_pct": change_pct,
    }


def extract_fundamental_detail_fields(
    context_snapshot: Any,
    fallback_fundamental_payload: Any = None,
) -> Dict[str, Optional[Dict[str, Any]]]:
    """
    Extract stable API-facing financial and dividend blocks from fundamental_context.
    """
    fundamental_ctx = extract_fundamental_context(
        context_snapshot=context_snapshot,
        fallback_fundamental_payload=fallback_fundamental_payload,
    )
    if not isinstance(fundamental_ctx, dict):
        return {"financial_report": None, "dividend_metrics": None}

    earnings_block = fundamental_ctx.get("earnings")
    earnings_data = earnings_block.get("data") if isinstance(earnings_block, dict) else None
    if not isinstance(earnings_data, dict):
        return {"financial_report": None, "dividend_metrics": None}

    financial_report = _non_empty_dict(earnings_data.get("financial_report"))
    dividend_metrics = _non_empty_dict(earnings_data.get("dividend"))
    return {
        "financial_report": financial_report,
        "dividend_metrics": dividend_metrics,
    }


def extract_board_detail_fields(
    context_snapshot: Any,
    fallback_fundamental_payload: Any = None,
) -> Dict[str, Any]:
    """
    Extract stable board detail fields from fundamental_context.
    """
    fundamental_ctx = extract_fundamental_context(
        context_snapshot=context_snapshot,
        fallback_fundamental_payload=fallback_fundamental_payload,
    )
    if not isinstance(fundamental_ctx, dict):
        return {"belong_boards": [], "sector_rankings": None, "concept_rankings": None}

    boards_block = fundamental_ctx.get("boards")
    sector_rankings = _extract_ranking_payload_from_block(boards_block)
    concept_rankings = (
        _extract_ranking_payload_from_block(fundamental_ctx.get("concept_boards"))
        or _extract_ranking_payload_from_block(fundamental_ctx.get("concepts"))
        or _extract_ranking_payload_from_block(fundamental_ctx.get("concept_rankings"))
    )
    if concept_rankings is None and isinstance(sector_rankings, dict):
        concept_rankings = _extract_ranking_payload_from_block(sector_rankings.get("concepts"))
    return {
        "belong_boards": _normalize_belong_boards(fundamental_ctx.get("belong_boards")),
        "sector_rankings": _normalize_sector_rankings(sector_rankings),
        "concept_rankings": _normalize_sector_rankings(concept_rankings),
    }


def normalize_signal_attribution_values(signal_attr: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """
    Normalize signal_attribution values in-place.

    - Convert string percentages like "70%" to int 70
    - Convert "N/A", "N/A%", "" to None
    - Clamp negative numbers to 0
    - Normalize four non-zero contributions to sum = 100 (only if all four are valid numbers)
    - Preserve all-zero as "no effective signal"; do not fake 25/25/25/25
    """
    if not isinstance(signal_attr, dict):
        return None

    def _parse_contribution(raw: Any) -> Optional[float]:
        """
        Parse a single contribution value.

        Returns:
            - float in [0, 100] if valid
            - None if unparsable / N/A / empty
        """
        if raw is None:
            return None
        if isinstance(raw, (int, float)):
            val = float(raw)
            if not math.isfinite(val):
                return None
            # Clamp to [0, 100] — values outside this range are invalid
            return max(0.0, min(100.0, val))
        if isinstance(raw, str):
            text = raw.strip()
            if not text or text in ("N/A", "N/A%"):
                return None
            text = text.rstrip("%").strip()
            try:
                val = float(text)
                if not math.isfinite(val):
                    return None
                # Clamp to [0, 100]
                return max(0.0, min(100.0, val))
            except ValueError:
                return None
        return None

    parsed: Dict[str, Optional[float]] = {}
    for k in SIGNAL_ATTRIBUTION_WEIGHT_KEYS:
        parsed[k] = _parse_contribution(signal_attr.get(k))

    valid_values = [v for v in parsed.values() if v is not None]
    if len(valid_values) == 4:
        total = sum(valid_values)
        if total > 0:
            normalized = [(v / total) * 100.0 for v in valid_values]
            int_values = [round(v) for v in normalized]
            diff = 100 - sum(int_values)
            if diff != 0:
                max_idx = int_values.index(max(int_values))
                int_values[max_idx] += diff
            for i, k in enumerate(SIGNAL_ATTRIBUTION_WEIGHT_KEYS):
                parsed[k] = int_values[i]
        # else: total == 0 → all contributions are 0
        #   Keep as 0 (truthful "no contribution"), do NOT fake 25/25/25/25
        #   If LLM returned None for some fields, they stay None (meaning "unable to judge")

    for k in SIGNAL_ATTRIBUTION_WEIGHT_KEYS:
        signal_attr[k] = parsed[k]

    for k in SIGNAL_ATTRIBUTION_SIGNAL_KEYS:
        v = signal_attr.get(k)
        if v is not None and isinstance(v, str) and v.strip() == "":
            signal_attr[k] = None

    return signal_attr


def normalize_dashboard_signal_attribution(dashboard: Optional[Dict[str, Any]]) -> None:
    """Normalize signal_attribution in dashboard dict (in-place)."""
    if not isinstance(dashboard, dict):
        return
    signal_attr = dashboard.get("signal_attribution")
    if signal_attr is not None:
        if not isinstance(signal_attr, dict):
            dashboard.pop("signal_attribution", None)
            return
        normalize_signal_attribution_values(signal_attr)


def normalize_report_signal_attribution(payload: Optional[Dict[str, Any]]) -> None:
    """Normalize signal attribution in either a dashboard dict or full report dict."""
    if not isinstance(payload, dict):
        return
    normalize_dashboard_signal_attribution(payload)
    dashboard = payload.get("dashboard")
    if isinstance(dashboard, dict):
        normalize_dashboard_signal_attribution(dashboard)


def signal_attribution_weight_items(signal_attr: Any) -> List[Tuple[str, int]]:
    """Return displayable attribution weights as (key, integer percent) pairs."""
    if not isinstance(signal_attr, dict):
        return []
    items: List[Tuple[str, int]] = []
    for key in SIGNAL_ATTRIBUTION_WEIGHT_KEYS:
        value = signal_attr.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, (int, float)):
            number = float(value)
            if math.isfinite(number):
                items.append((key, int(round(number))))
    return items


def signal_attribution_has_content(signal_attr: Any) -> bool:
    """Whether a signal_attribution payload has anything meaningful to render."""
    if not isinstance(signal_attr, dict):
        return False
    if any(value != 0 for _, value in signal_attribution_weight_items(signal_attr)):
        return True
    return any(bool(signal_attr.get(key)) for key in SIGNAL_ATTRIBUTION_SIGNAL_KEYS)


def extract_guardrail_reason(raw_result: Any) -> Optional[str]:
    """从分析结果里取「护栏 / 降级原因」文案（取不到返回 None）。

    兼容三种历史键名（顶层 ``guardrail_reason`` / ``downgrade_reason`` /
    ``decision_score_guardrail_reason``）以及嵌套在 ``metadata`` 里的同名字段。

    为什么单独抽出来：这段逻辑此前在 ``api/v1/endpoints/analysis.py`` 与
    ``api/v1/endpoints/history.py`` 里**逐字各写了一份**（2026-10-15 中控台质量扫描
    判定为逐字重复实现），改一处必漏另一处；现与 ``extract_realtime_detail_fields``
    放在同一层，由两个端点共用。
    """
    if not isinstance(raw_result, dict):
        return None
    for reason in (
        raw_result.get("guardrail_reason"),
        raw_result.get("downgrade_reason"),
        raw_result.get("decision_score_guardrail_reason"),
    ):
        if reason is not None:
            text = str(reason).strip()
            if text:
                return text
    metadata = raw_result.get("metadata")
    if isinstance(metadata, dict):
        metadata_reason = metadata.get("guardrail_reason") or metadata.get("downgrade_reason")
        if metadata_reason is not None:
            text = str(metadata_reason).strip()
            if text:
                return text
    return None
