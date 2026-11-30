# -*- coding: utf-8 -*-
"""Unified, traceable decision context for A-share stock analysis.

The service does not fetch data or duplicate domain calculations. It consumes
the existing pre-market, call-auction, sector, fundamental-flow, Youzi and
technical outputs, normalizes them into one contract, and produces an
explainable cross-dimension score for the stock report.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping, Sequence
from datetime import date, datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple

from src.report_language import localize_confidence_level, normalize_report_language
from src.services.sector_standardization_service import normalize_sector_name

logger = logging.getLogger(__name__)  # 审计 H3 第五批：降级留痕

CONTEXT_VERSION = "1.0"

DIMENSION_WEIGHTS: Dict[str, float] = {
    "technical": 0.22,
    "domestic_market": 0.16,
    "pre_market": 0.14,
    "global_transmission": 0.12,
    "industry": 0.18,
    "institutional_capital": 0.18,
}

_STATUS_AVAILABLE = "available"
_STATUS_PARTIAL = "partial"
_STATUS_STALE = "stale"
_STATUS_UNAVAILABLE = "unavailable"
_ACTIVE_EVENT_HORIZON_DAYS = 30

_POSITIVE_EVENT_PATTERNS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("policy_support", ("支持", "鼓励", "试点", "补贴", "减税", "规划", "指导意见", "政策受益")),
    ("order_growth", ("中标", "签约", "订单", "扩产", "提价", "业绩预增", "扭亏")),
    ("capital_support", ("增持", "回购", "举牌", "战略投资", "股权激励")),
    ("technology_progress", ("突破", "获批", "量产", "商业化", "国产替代", "技术领先")),
)

_NEGATIVE_EVENT_PATTERNS: Tuple[Tuple[str, Tuple[str, ...]], ...] = (
    ("policy_restriction", ("限制", "处罚", "收紧", "停产", "调查", "整改", "禁止")),
    ("demand_weakness", ("下调", "预亏", "亏损", "订单下降", "需求疲软", "降价")),
    ("capital_pressure", ("减持", "质押", "解禁", "退市风险", "债务违约")),
    ("operational_risk", ("事故", "召回", "诉讼", "立案", "重大风险", "安全事故")),
)

_POLICY_POSITIVE = _POSITIVE_EVENT_PATTERNS[0][1]
_POLICY_NEGATIVE = _NEGATIVE_EVENT_PATTERNS[0][1]

_ACTION_LABELS: Dict[str, Dict[str, str]] = {
    "buy": {"zh": "买入", "en": "Buy", "ko": "매수"},
    "add": {"zh": "逢低加仓", "en": "Add on pullback", "ko": "조정 시 비중 확대"},
    "hold": {"zh": "持有", "en": "Hold", "ko": "보유"},
    "reduce": {"zh": "减仓", "en": "Reduce", "ko": "비중 축소"},
    "sell": {"zh": "卖出", "en": "Sell", "ko": "매도"},
    "watch": {"zh": "观望", "en": "Watch", "ko": "관망"},
    "avoid": {"zh": "回避", "en": "Avoid", "ko": "회피"},
    "alert": {"zh": "风险预警", "en": "Risk alert", "ko": "위험 경고"},
}

_DIRECTION_LABELS: Dict[str, Dict[str, str]] = {
    "bullish": {"zh": "偏多", "en": "Bullish", "ko": "강세"},
    "bearish": {"zh": "偏空", "en": "Bearish", "ko": "약세"},
    "neutral": {"zh": "中性", "en": "Neutral", "ko": "중립"},
    "unknown": {"zh": "未知", "en": "Unknown", "ko": "미상"},
}


def _mapping(value: Any) -> Dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    to_dict = getattr(value, "to_dict", None)
    if callable(to_dict):
        try:
            payload = to_dict()
            return dict(payload) if isinstance(payload, Mapping) else {}
        except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            return {}
    return {}


def _safe_float(value: Any, default: Optional[float] = None) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return default
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if number != number or number in (float("inf"), float("-inf")):
        return default
    return number


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, value))


def _rounded(value: Optional[float], digits: int = 1) -> Optional[float]:
    return round(float(value), digits) if value is not None else None


def _block(context: Optional[Mapping[str, Any]], key: str) -> Dict[str, Any]:
    if not isinstance(context, Mapping):
        return {}
    raw = context.get(key)
    if isinstance(raw, Mapping):
        return dict(raw)
    return {}


def _block_data(context: Optional[Mapping[str, Any]], key: str) -> Dict[str, Any]:
    block = _block(context, key)
    data = block.get("data")
    if isinstance(data, Mapping):
        return dict(data)
    return block


def _block_status(block: Mapping[str, Any]) -> str:
    raw = str(block.get("status") or "").strip().lower()
    if raw in {"ok", "available", "success"}:
        return _STATUS_AVAILABLE
    if raw in {"partial", "degraded"}:
        return _STATUS_PARTIAL
    if raw in {"stale"}:
        return _STATUS_STALE
    if raw in {"not_supported", "failed", "fetch_failed", "unavailable"}:
        return _STATUS_UNAVAILABLE
    return _STATUS_UNAVAILABLE


def _unique_strings(values: Iterable[Any], *, limit: int = 12) -> List[str]:
    result: List[str] = []
    for value in values:
        text = str(value or "").strip()
        if text and text not in result:
            result.append(text)
        if len(result) >= limit:
            break
    return result


def _direction(score: Optional[float], *, up: float = 60.0, down: float = 40.0) -> str:
    if score is None:
        return "unknown"
    if score >= up:
        return "bullish"
    if score <= down:
        return "bearish"
    return "neutral"


def _direction_label(direction: str, language: str) -> str:
    return _DIRECTION_LABELS.get(direction, _DIRECTION_LABELS["unknown"]).get(
        normalize_report_language(language),
        direction,
    )


def _dimension(
    *,
    key: str,
    label: str,
    score: Optional[float],
    status: str,
    summary: str,
    sources: Sequence[Any] = (),
    evidence: Sequence[Any] = (),
    warnings: Sequence[Any] = (),
    raw: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    clean_score = _clamp(float(score)) if score is not None else None
    return {
        "key": key,
        "label": label,
        "score": _rounded(clean_score),
        "direction": _direction(clean_score),
        "status": status,
        "summary": summary,
        "sources": _unique_strings(sources),
        "evidence": _unique_strings(evidence, limit=8),
        "warnings": _unique_strings(warnings, limit=6),
        "raw": raw or {},
    }


def _quote_dict(quote: Any) -> Dict[str, Any]:
    payload = _mapping(quote)
    if payload:
        source = payload.get("source")
        if hasattr(source, "value"):
            payload["source"] = source.value
    return payload


def _extract_event_impacts(
    news_context: Optional[str],
    *,
    sector_names: Sequence[str] = (),
) -> Dict[str, Any]:
    text = str(news_context or "")
    if not text.strip():
        return {
            "status": _STATUS_UNAVAILABLE,
            "score": None,
            "positive": [],
            "negative": [],
            "policy": {"status": _STATUS_UNAVAILABLE, "score": None, "events": []},
        }

    compact = re.sub(r"\s+", " ", text)
    positive: List[Dict[str, str]] = []
    negative: List[Dict[str, str]] = []

    for category, patterns in _POSITIVE_EVENT_PATTERNS:
        for pattern in patterns:
            if pattern in compact:
                positive.append({"category": category, "text": pattern})
                break
    for category, patterns in _NEGATIVE_EVENT_PATTERNS:
        for pattern in patterns:
            if pattern in compact:
                negative.append({"category": category, "text": pattern})
                break

    policy_events: List[Dict[str, str]] = []
    for pattern in _POLICY_POSITIVE:
        if pattern in compact:
            policy_events.append({"polarity": "positive", "text": pattern})
            break
    for pattern in _POLICY_NEGATIVE:
        if pattern in compact:
            policy_events.append({"polarity": "negative", "text": pattern})
            break

    sector_hits = [
        name for name in sector_names
        if name and name in compact
    ]
    score = _clamp(50.0 + len(positive) * 6.0 - len(negative) * 7.0)
    policy_score = (
        _clamp(50.0 + sum(8.0 if item["polarity"] == "positive" else -8.0 for item in policy_events))
        if policy_events
        else None
    )
    return {
        "status": _STATUS_AVAILABLE,
        "score": _rounded(score),
        "positive": positive[:6],
        "negative": negative[:6],
        "sector_mentions": sector_hits[:6],
        "policy": {
            "status": _STATUS_AVAILABLE if policy_events else _STATUS_UNAVAILABLE,
            "score": _rounded(policy_score),
            "events": policy_events,
        },
    }


def _build_technical(
    *,
    trend_result: Any,
    quant_score_result: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    quant = dict(quant_score_result or {})
    trend = _mapping(trend_result)
    score = _safe_float(quant.get("score"))
    source = "quant_score_engine" if score is not None else "trend_analyzer"
    if score is None:
        score = _safe_float(trend.get("signal_score"))
    if score is None:
        return _dimension(
            key="technical",
            label="技术趋势",
            score=None,
            status=_STATUS_UNAVAILABLE,
            summary="技术面和量化评分均不可用。",
        )
    trend_status = trend.get("trend_status") or trend.get("trend")
    evidence = [
        f"技术评分 {score:.1f}/100",
        f"决策基准 {quant.get('decision')}" if quant.get("decision") else "",
        f"历史胜率估算 {quant.get('win_rate')}" if quant.get("win_rate") is not None else "",
        f"趋势状态 {trend_status}" if trend_status else "",
    ]
    warnings = list(quant.get("warnings") or []) if isinstance(quant.get("warnings"), list) else []
    return _dimension(
        key="technical",
        label="技术趋势",
        score=score,
        status=_STATUS_AVAILABLE,
        summary=f"技术趋势偏{_direction(score)}，综合评分 {score:.1f}。",
        sources=[source],
        evidence=evidence,
        warnings=warnings,
        raw={
            "decision": quant.get("decision"),
            "win_rate": quant.get("win_rate"),
            "trend_status": trend.get("trend_status") or trend.get("trend"),
        },
    )


def _build_domestic_market(
    *,
    market_review_analysis: Optional[Mapping[str, Any]],
    market_phase_context: Optional[Mapping[str, Any]],
) -> Dict[str, Any]:
    review = _mapping(market_review_analysis)
    report = _mapping(review.get("report"))
    assessment = _mapping(report.get("market_assessment"))
    sentiment = _mapping(assessment.get("sentiment"))
    stats = _mapping(sentiment.get("market_stats"))
    index_review = _mapping(report.get("index_review"))
    indices = index_review.get("indices") if isinstance(index_review.get("indices"), list) else []

    parts: List[Tuple[float, float]] = []
    evidence: List[str] = []
    warnings: List[str] = []
    sources: List[str] = []

    up = _safe_float(stats.get("up_count"), 0.0) or 0.0
    down = _safe_float(stats.get("down_count"), 0.0) or 0.0
    if up + down > 0:
        breadth = _clamp(up / (up + down) * 100.0)
        parts.append((0.45, breadth))
        evidence.append(f"市场宽度 上涨 {int(up)} / 下跌 {int(down)}")
        sources.append("market_review.breadth")

    limit_up = _safe_float(stats.get("limit_up_count"), 0.0) or 0.0
    limit_down = _safe_float(stats.get("limit_down_count"), 0.0) or 0.0
    if limit_up or limit_down:
        limit_score = _clamp(50.0 + (limit_up - limit_down) * 1.5)
        parts.append((0.20, limit_score))
        evidence.append(f"涨停 {int(limit_up)} / 跌停 {int(limit_down)}")
        sources.append("market_review.limits")

    valid_index_scores = [
        score
        for item in indices
        if isinstance(item, Mapping)
        for score in [_safe_float(item.get("signal_score"))]
        if score is not None
    ]
    if valid_index_scores:
        index_score = sum(valid_index_scores) / len(valid_index_scores)
        parts.append((0.35, _clamp(index_score)))
        evidence.append(f"主要指数技术均分 {index_score:.1f}")
        sources.append("market_review.index_review")

    phase = str((market_phase_context or {}).get("phase") or "")
    if phase:
        evidence.append(f"当前市场阶段 {phase}")
        if (market_phase_context or {}).get("is_partial_bar"):
            warnings.append("当前指数或个股仍处于未完成盘中K线阶段")

    if not parts:
        return _dimension(
            key="domestic_market",
            label="国内盘面",
            score=None,
            status=_STATUS_UNAVAILABLE,
            summary="暂无可用的大盘宽度、涨跌停或指数技术数据。",
            sources=sources,
            warnings=warnings,
        )

    total_weight = sum(weight for weight, _ in parts)
    score = sum(weight * value for weight, value in parts) / total_weight
    status = _STATUS_AVAILABLE if total_weight >= 0.95 else _STATUS_PARTIAL
    return _dimension(
        key="domestic_market",
        label="国内盘面",
        score=score,
        status=status,
        summary=f"国内盘面综合 {score:.1f} 分，{_direction(score)}。",
        sources=sources,
        evidence=evidence,
        warnings=warnings,
        raw={
            "market_stats": stats,
            "index_scores": {
                str(item.get("code") or ""): _safe_float(item.get("signal_score"))
                for item in indices
                if isinstance(item, Mapping)
            },
        },
    )


def _posture_score(value: Any) -> Optional[float]:
    normalized = str(value or "").strip().lower()
    return {"risk_on": 70.0, "neutral": 50.0, "risk_off": 30.0}.get(normalized)


def _build_pre_market(
    *,
    pre_market_analysis: Optional[Mapping[str, Any]],
    call_auction_evaluation: Optional[Mapping[str, Any]],
    event_impacts: Mapping[str, Any],
    target_date: Optional[date],
) -> Dict[str, Any]:
    pre_market = _mapping(pre_market_analysis)
    auction = _mapping(call_auction_evaluation)
    parts: List[Tuple[float, float]] = []
    evidence: List[str] = []
    warnings: List[str] = []
    sources: List[str] = []

    posture_score = _posture_score(pre_market.get("risk_posture"))
    if posture_score is not None:
        parts.append((0.30, posture_score))
        evidence.append(
            f"盘前风险姿态 {pre_market.get('posture_label') or pre_market.get('risk_posture')}"
        )
        sources.append("pre_market.risk_posture")

    forecast = _mapping(pre_market.get("open_forecast"))
    expected_open = _safe_float(forecast.get("expected_open_pct"))
    if expected_open is not None:
        parts.append((0.20, _clamp(50.0 + expected_open * 15.0)))
        evidence.append(f"A股开盘预期 {expected_open:+.2f}%")
        sources.append("pre_market.open_forecast")

    auction_score = _safe_float(auction.get("auction_score"))
    if auction_score is not None:
        parts.append((0.30, _clamp(50.0 + auction_score * 0.9)))
        evidence.append(
            f"集合竞价形态 {auction.get('pattern_name') or auction.get('pattern_code')} "
            f"({auction_score:+.1f})"
        )
        sources.append(str(auction.get("data_source") or "call_auction"))
        if auction.get("is_fallback") or auction.get("is_live_auction") is False:
            warnings.append("集合竞价结论为行情推算代理，不等同于真实逐笔竞价委托")

    event_score = _safe_float(event_impacts.get("score"))
    if event_score is not None:
        parts.append((0.20, event_score))
        evidence.append(f"新闻事件影响分 {event_score:.1f}")
        sources.append("news_event_rules")

    record_date = str(pre_market.get("record_date") or "")
    if record_date and target_date is not None and record_date != target_date.isoformat():
        warnings.append(f"盘前分析日期为 {record_date}，与当前目标交易日不一致")

    if not parts:
        return _dimension(
            key="pre_market",
            label="开盘前预警",
            score=None,
            status=_STATUS_UNAVAILABLE,
            summary="暂无盘前姿态、开盘预期、竞价形态或重大事件数据。",
        )

    total_weight = sum(weight for weight, _ in parts)
    score = sum(weight * value for weight, value in parts) / total_weight
    status = _STATUS_STALE if any("日期" in item for item in warnings) else (
        _STATUS_AVAILABLE if total_weight >= 0.75 else _STATUS_PARTIAL
    )
    return _dimension(
        key="pre_market",
        label="开盘前预警",
        score=score,
        status=status,
        summary=f"盘前综合 {score:.1f} 分，{_direction(score)}。",
        sources=sources,
        evidence=evidence,
        warnings=warnings,
        raw={
            "pre_market": {
                "record_date": record_date,
                "risk_posture": pre_market.get("risk_posture"),
                "open_forecast": forecast,
            },
            "call_auction": {
                "pattern_code": auction.get("pattern_code"),
                "pattern_name": auction.get("pattern_name"),
                "auction_score": auction.get("auction_score"),
                "data_source": auction.get("data_source"),
                "is_live_auction": auction.get("is_live_auction"),
            },
            "event_summary": {
                "positive": event_impacts.get("positive"),
                "negative": event_impacts.get("negative"),
            },
        },
    )


def _build_global_transmission(
    *,
    pre_market_analysis: Optional[Mapping[str, Any]],
    board_names: Sequence[str],
) -> Dict[str, Any]:
    pre_market = _mapping(pre_market_analysis)
    channels = pre_market.get("transmission_channels")
    if not isinstance(channels, list):
        channels = []
    valid_channels = [dict(item) for item in channels if isinstance(item, Mapping)]
    global_score = _safe_float(pre_market.get("global_score"))
    forecast = _mapping(pre_market.get("open_forecast"))
    expected_open = _safe_float(forecast.get("expected_open_pct"))

    if not valid_channels and global_score is None:
        return _dimension(
            key="global_transmission",
            label="外围传导",
            score=None,
            status=_STATUS_UNAVAILABLE,
            summary="暂无全球指数或传导通道数据。",
        )

    scores = [_safe_float(item.get("score"), 0.0) or 0.0 for item in valid_channels]
    channel_score = sum(scores) / len(scores) if scores else 0.0
    score = 50.0 + channel_score * 18.0
    if global_score is not None:
        score = 0.65 * score + 0.35 * _clamp(50.0 + global_score * 12.0)
    score = _clamp(score)

    normalized_boards = {normalize_sector_name(name) for name in board_names if name}
    matched: List[Dict[str, Any]] = []
    for channel in valid_channels:
        targets = channel.get("ashare_targets")
        if not isinstance(targets, list):
            continue
        matched_targets = [
            str(target)
            for target in targets
            if normalize_sector_name(str(target)) in normalized_boards
        ]
        if matched_targets:
            matched.append({
                "channel_id": channel.get("channel_id"),
                "name": channel.get("name"),
                "score": _safe_float(channel.get("score"), 0.0),
                "direction": channel.get("direction"),
                "matched_targets": matched_targets,
            })

    evidence = []
    if global_score is not None:
        evidence.append(f"全球综合评分 {global_score:+.2f}")
    if expected_open is not None:
        evidence.append(f"A股开盘预期 {expected_open:+.2f}%")
    if matched:
        evidence.append(
            "个股关联传导通道：" + "、".join(
                str(item.get("name") or item.get("channel_id")) for item in matched
            )
        )
    else:
        evidence.append("个股所属板块未命中专属传导通道，按全市场外围评分处理")

    return _dimension(
        key="global_transmission",
        label="外围传导",
        score=score,
        status=_STATUS_AVAILABLE if valid_channels else _STATUS_PARTIAL,
        summary=f"外围向A股传导综合 {score:.1f} 分，{_direction(score)}。",
        sources=["pre_market.transmission_channels"],
        evidence=evidence,
        raw={
            "global_score": global_score,
            "expected_open_pct": expected_open,
            "matched_channels": matched,
        },
    )


def _extract_board_names(fundamental_context: Optional[Mapping[str, Any]]) -> List[str]:
    context = fundamental_context if isinstance(fundamental_context, Mapping) else {}
    result: List[str] = []
    boards = context.get("belong_boards")
    if isinstance(boards, list):
        for board in boards:
            if isinstance(board, Mapping):
                name = str(board.get("name") or board.get("board_name") or "").strip()
            else:
                name = str(board or "").strip()
            if name and name not in result:
                result.append(name)
    return result


def _match_pre_market_board(
    board_names: Sequence[str],
    pre_market_analysis: Optional[Mapping[str, Any]],
) -> Tuple[Optional[Dict[str, Any]], List[str]]:
    pre_market = _mapping(pre_market_analysis)
    groups = pre_market.get("sector_groups")
    if not isinstance(groups, list):
        return None, []

    normalized_boards = {normalize_sector_name(name): name for name in board_names if name}
    matches: List[Dict[str, Any]] = []
    for group in groups:
        if not isinstance(group, Mapping):
            continue
        for bucket in ("top", "bottom"):
            rows = group.get(bucket)
            if not isinstance(rows, list):
                continue
            for row in rows:
                if not isinstance(row, Mapping):
                    continue
                raw_name = str(row.get("name") or "").strip()
                std_name = normalize_sector_name(str(row.get("standard_name") or raw_name))
                if std_name not in normalized_boards:
                    continue
                matches.append({
                    **dict(row),
                    "group_key": group.get("key"),
                    "group_label": group.get("label"),
                    "rank_bucket": bucket,
                    "matched_board": normalized_boards[std_name],
                })

    if not matches:
        return None, []
    matches.sort(
        key=lambda item: abs(_safe_float(item.get("resonance_score"), 0.0) or 0.0),
        reverse=True,
    )
    selected = matches[0]
    return selected, [str(item.get("standard_name") or item.get("name") or "") for item in matches]


def _board_history_score(
    historical_pre_market: Sequence[Mapping[str, Any]],
    *,
    standard_name: str,
    current_score: Optional[float],
) -> Tuple[Optional[float], Optional[float]]:
    if not standard_name:
        return None, None
    previous: List[float] = []
    for record in historical_pre_market[1:6]:
        payload = _mapping(record)
        groups = payload.get("sector_groups")
        if not isinstance(groups, list):
            continue
        for group in groups:
            if not isinstance(group, Mapping):
                continue
            for bucket in ("top", "bottom"):
                for row in group.get(bucket) or []:
                    if not isinstance(row, Mapping):
                        continue
                    row_name = normalize_sector_name(
                        str(row.get("standard_name") or row.get("name") or "")
                    )
                    if row_name != standard_name:
                        continue
                    value = _safe_float(row.get("expected_score"))
                    if value is not None:
                        previous.append(value)
    if not previous or current_score is None:
        return None, None
    average = sum(previous) / len(previous)
    change = current_score - average
    return _clamp(50.0 + change * 18.0), change


def _build_industry(
    *,
    fundamental_context: Optional[Mapping[str, Any]],
    pre_market_analysis: Optional[Mapping[str, Any]],
    pre_market_history: Optional[Sequence[Mapping[str, Any]]],
    event_impacts: Mapping[str, Any],
) -> Dict[str, Any]:
    board_names = _extract_board_names(fundamental_context)
    matched, matched_names = _match_pre_market_board(board_names, pre_market_analysis)
    capital_flow = _block_data(fundamental_context, "capital_flow")
    sector_rankings = _mapping(capital_flow.get("sector_rankings"))
    flow_matches: List[Dict[str, Any]] = []
    normalized_names = {normalize_sector_name(name) for name in board_names if name}
    for bucket in ("top", "bottom"):
        for row in sector_rankings.get(bucket) or []:
            if not isinstance(row, Mapping):
                continue
            name = normalize_sector_name(str(row.get("name") or ""))
            if name in normalized_names:
                flow_matches.append({
                    "bucket": bucket,
                    "name": row.get("name"),
                    "net_inflow": _safe_float(row.get("net_inflow")),
                })

    policy = _mapping(event_impacts.get("policy"))
    if not matched and not board_names:
        return _dimension(
            key="industry",
            label="行业板块",
            score=None,
            status=_STATUS_UNAVAILABLE,
            summary="未获取到个股行业/概念归属，无法完成板块对齐。",
            warnings=["行业归属缺失会限制板块景气、轮动和政策影响判断"],
        )

    parts: List[Tuple[float, float]] = []
    evidence: List[str] = []
    warnings: List[str] = []
    sources: List[str] = []
    standard_name = ""
    expected_score = None
    rotation_change = None
    if matched:
        standard_name = normalize_sector_name(
            str(matched.get("standard_name") or matched.get("name") or "")
        )
        bullish = _safe_float(matched.get("bullish_composite_index"))
        bearish = _safe_float(matched.get("bearish_composite_index"))
        expected_score = _safe_float(matched.get("expected_score"))
        if bullish is not None and bearish is not None:
            parts.append((0.50, _clamp(50.0 + (bullish - bearish) * 0.5)))
            evidence.append(
                f"{standard_name} 上涨指标 {bullish:.1f} / 下跌指标 {bearish:.1f}"
            )
        elif expected_score is not None:
            parts.append((0.50, _clamp(50.0 + expected_score * 15.0)))
            evidence.append(f"{standard_name} 盘前预期分 {expected_score:+.2f}")
        sources.append("pre_market.sector_groups")

        history = list(pre_market_history or [])
        rotation_score, rotation_change = _board_history_score(
            history,
            standard_name=standard_name,
            current_score=expected_score,
        )
        if rotation_score is not None:
            parts.append((0.20, rotation_score))
            evidence.append(
                f"板块轮动较近5期均值 {rotation_change:+.2f}" if rotation_change is not None
                else "板块轮动历史可用"
            )
            sources.append("pre_market.history")
        else:
            warnings.append("板块历史样本不足，轮动方向按中性处理")
    else:
        evidence.append(f"已识别行业归属：{'、'.join(board_names[:4])}")

    policy_score = _safe_float(policy.get("score"))
    if policy_score is not None:
        parts.append((0.20, policy_score))
        evidence.append(f"政策影响分 {policy_score:.1f}")
        sources.append("news_policy_rules")

    if flow_matches:
        positive_flow = sum(
            1 for item in flow_matches
            if item["bucket"] == "top"
            or (_safe_float(item.get("net_inflow"), 0.0) or 0.0) > 0
        )
        negative_flow = sum(
            1 for item in flow_matches
            if item["bucket"] == "bottom"
            or (_safe_float(item.get("net_inflow"), 0.0) or 0.0) < 0
        )
        flow_score = _clamp(50.0 + (positive_flow - negative_flow) * 12.0)
        parts.append((0.10, flow_score))
        evidence.append(
            f"关联板块资金流：流入 {positive_flow} / 流出 {negative_flow}"
        )
        sources.append("fundamental.capital_flow.sector_rankings")

    if not parts:
        return _dimension(
            key="industry",
            label="行业板块",
            score=None,
            status=_STATUS_PARTIAL,
            summary="已识别行业归属，但缺少景气、轮动、资金流或政策评分。",
            sources=sources,
            evidence=evidence,
            warnings=warnings + ["板块评分缺少可量化输入，未强行给出方向"],
            raw={"board_names": board_names, "matched_boards": matched_names},
        )

    total_weight = sum(weight for weight, _ in parts)
    score = sum(weight * value for weight, value in parts) / total_weight
    status = _STATUS_AVAILABLE if matched and total_weight >= 0.65 else _STATUS_PARTIAL
    return _dimension(
        key="industry",
        label="行业板块",
        score=score,
        status=status,
        summary=(
            f"{standard_name or (board_names[0] if board_names else '所属板块')} "
            f"综合景气 {score:.1f} 分，{_direction(score)}。"
        ),
        sources=sources,
        evidence=evidence,
        warnings=warnings,
        raw={
            "board_names": board_names,
            "matched": (
                {
                    "name": matched.get("name"),
                    "standard_name": matched.get("standard_name"),
                    "expected_score": matched.get("expected_score"),
                    "bullish_composite_index": matched.get("bullish_composite_index"),
                    "bearish_composite_index": matched.get("bearish_composite_index"),
                }
                if matched
                else None
            ),
            "matched_boards": matched_names,
            "flow_matches": flow_matches,
            "policy": {
                "status": policy.get("status"),
                "score": policy.get("score"),
                "events": policy.get("events"),
            },
        },
    )


def _build_institutional_capital(
    *,
    fundamental_context: Optional[Mapping[str, Any]],
    youzi_item: Optional[Mapping[str, Any]],
) -> Dict[str, Any]:
    institution = _block_data(fundamental_context, "institution")
    capital_flow = _block_data(fundamental_context, "capital_flow")
    dragon_tiger = _block_data(fundamental_context, "dragon_tiger")
    stock_flow = _mapping(capital_flow.get("stock_flow"))
    youzi = _mapping(youzi_item)

    parts: List[Tuple[float, float]] = []
    evidence: List[str] = []
    warnings: List[str] = []
    sources: List[str] = []

    inst_change = _safe_float(institution.get("institution_holding_change"))
    holder_change = _safe_float(institution.get("top10_holder_change"))
    holder_values = [value for value in (inst_change, holder_change) if value is not None]
    if holder_values:
        positive = sum(1 for value in holder_values if value > 0)
        negative = sum(1 for value in holder_values if value < 0)
        parts.append((0.25, _clamp(50.0 + (positive - negative) * 14.0)))
        evidence.append(
            f"机构持仓变化：增加 {positive} 项 / 减少 {negative} 项"
        )
        sources.append("fundamental.institution")

    net_inflow = _safe_float(stock_flow.get("main_net_inflow"))
    inflow_5d = _safe_float(stock_flow.get("inflow_5d"))
    inflow_10d = _safe_float(stock_flow.get("inflow_10d"))
    flow_values = [value for value in (net_inflow, inflow_5d, inflow_10d) if value is not None]
    if flow_values:
        positive = sum(1 for value in flow_values if value > 0)
        negative = sum(1 for value in flow_values if value < 0)
        parts.append((0.35, _clamp(50.0 + (positive - negative) * 11.0)))
        evidence.append(
            f"主力资金口径：净流入为正 {positive} 项 / 为负 {negative} 项"
        )
        sources.append("fundamental.capital_flow")

    on_list = bool(dragon_tiger.get("is_on_list") or dragon_tiger.get("on_list"))
    net_buy = _safe_float(dragon_tiger.get("net_buy"))
    if on_list or net_buy is not None:
        if net_buy is not None and net_buy != 0:
            dt_score = 62.0 if net_buy > 0 else 38.0
        else:
            dt_score = 52.0 if on_list else 50.0
        parts.append((0.15, dt_score))
        evidence.append(
            "龙虎榜上榜，净买额方向偏多" if net_buy is not None and net_buy > 0
            else "龙虎榜上榜，净买额方向偏空" if net_buy is not None and net_buy < 0
            else "近期有龙虎榜记录"
        )
        sources.append("fundamental.dragon_tiger")

    if youzi:
        youzi_score = _safe_float(youzi.get("score"))
        if youzi_score is not None:
            parts.append((0.25, _clamp(youzi_score)))
            evidence.append(
                f"游资/私募线索评分 {youzi_score:.1f}，方向 {youzi.get('direction') or '中性'}"
            )
            if youzi.get("consensus"):
                evidence.append("公开席位与系统信号形成共识")
            if youzi.get("divergence"):
                warnings.append("公开席位与系统信号存在分歧")
            sources.append("youzi_public_dataset")
            if youzi.get("holdings"):
                warnings.append("牛散/私募持仓来自公开披露，存在报告期滞后")

    if not parts:
        return _dimension(
            key="institutional_capital",
            label="机构资金",
            score=None,
            status=_STATUS_UNAVAILABLE,
            summary="机构持仓、主力资金、龙虎榜和游资线索均不可用。",
        )

    total_weight = sum(weight for weight, _ in parts)
    score = sum(weight * value for weight, value in parts) / total_weight
    status = _STATUS_AVAILABLE if total_weight >= 0.70 else _STATUS_PARTIAL
    return _dimension(
        key="institutional_capital",
        label="机构资金",
        score=score,
        status=status,
        summary=f"机构与资金综合 {score:.1f} 分，{_direction(score)}。",
        sources=sources,
        evidence=evidence,
        warnings=warnings,
        raw={
            "institution": {
                "institution_holding_change": institution.get("institution_holding_change"),
                "top10_holder_change": institution.get("top10_holder_change"),
            },
            "stock_flow": stock_flow,
            "dragon_tiger": {
                "is_on_list": dragon_tiger.get("is_on_list") or dragon_tiger.get("on_list"),
                "net_buy": dragon_tiger.get("net_buy"),
                "reason": dragon_tiger.get("reason"),
            },
            "youzi": {
                "score": youzi.get("score"),
                "direction": youzi.get("direction"),
                "consensus": youzi.get("consensus"),
                "divergence": youzi.get("divergence"),
                "holding_count": len(youzi.get("holdings") or []),
            },
        },
    )


def _build_recommendation(
    *,
    dimensions: Mapping[str, Mapping[str, Any]],
    overall_score: Optional[float],
    confidence: str,
    vetoes: Sequence[str],
    report_language: str,
) -> Dict[str, Any]:
    language = normalize_report_language(report_language)
    action = "watch"
    if vetoes:
        action = "avoid"
    elif overall_score is not None:
        if overall_score >= 72:
            action = "add"
        elif overall_score >= 62:
            action = "buy"
        elif overall_score >= 50:
            action = "hold"
        elif overall_score >= 40:
            action = "watch"
        else:
            action = "avoid"

    industry = dimensions.get("industry") or {}
    institutional = dimensions.get("institutional_capital") or {}
    technical = dimensions.get("technical") or {}
    if (
        action in {"buy", "add"}
        and any(
            item.get("direction") == "bearish"
            for item in (industry, institutional, technical)
        )
    ):
        action = "watch"

    if language == "en":
        position = {
            "buy": "20%-35%, staged entry",
            "add": "35%-50%, add on confirmation",
            "hold": "Keep existing position, avoid chasing",
            "watch": "0%-20%, wait for confirmation",
            "avoid": "0%, risk control first",
        }.get(action, "0%-20%")
        thesis = (
            "Cross-dimension evidence is constructive; use staged entries and strict stops."
            if action in {"buy", "add"}
            else "Signals are mixed or risk is elevated; wait for price and volume confirmation."
        )
        entry = "Enter only after volume/price confirmation; do not chase a gap-up."
        exit_rule = "Exit if the key support breaks or the original catalyst is invalidated."
    elif language == "ko":
        position = {
            "buy": "20%-35%, 분할 진입",
            "add": "35%-50%, 확인 후 비중 확대",
            "hold": "기존 비중 유지, 추격 금지",
            "watch": "0%-20%, 확인 대기",
            "avoid": "0%, 리스크 관리 우선",
        }.get(action, "0%-20%")
        thesis = (
            "다차원 근거가 우호적이므로 분할 진입과 엄격한 손절이 필요합니다."
            if action in {"buy", "add"}
            else "신호가 혼재하거나 위험이 높아 가격과 거래량 확인이 필요합니다."
        )
        entry = "거래량과 가격 확인 후 진입하고 갭 상승 추격은 피하세요."
        exit_rule = "핵심 지지선 이탈 또는 촉매 훼손 시 이탈하세요."
    else:
        position = {
            "buy": "20%-35%，分批试仓",
            "add": "35%-50%，确认后加仓",
            "hold": "维持现有合理仓位，不追高",
            "watch": "0%-20%，等待确认",
            "avoid": "0%，以风险控制优先",
        }.get(action, "0%-20%")
        thesis = (
            "多维证据偏积极，但仍应按计划分批，不采用一次性重仓。"
            if action in {"buy", "add"}
            else "信号分歧或风险偏高，应等待价格与量能确认后再行动。"
        )
        entry = "仅在量价确认后介入，避免追逐高开或盘中脉冲。"
        exit_rule = "跌破关键支撑或原始催化失效时离场。"

    if vetoes:
        thesis = "存在硬性风险信号，优先回避；只有风险解除并重新确认后才恢复评估。"

    return {
        "action": action,
        "label": _ACTION_LABELS[action][language],
        "score": _rounded(overall_score),
        "confidence": confidence,
        "confidence_label": localize_confidence_level(confidence, language),
        "position": position,
        "thesis": thesis,
        "entry_strategy": entry,
        "exit_strategy": exit_rule,
        "hard_vetoes": list(vetoes),
    }


def build_comprehensive_analysis(
    *,
    stock_code: str,
    stock_name: str = "",
    market: str = "cn",
    realtime_quote: Any = None,
    trend_result: Any = None,
    quant_score_result: Optional[Dict[str, Any]] = None,
    fundamental_context: Optional[Mapping[str, Any]] = None,
    market_phase_context: Optional[Mapping[str, Any]] = None,
    pre_market_analysis: Optional[Mapping[str, Any]] = None,
    pre_market_history: Optional[Sequence[Mapping[str, Any]]] = None,
    market_review_analysis: Optional[Mapping[str, Any]] = None,
    call_auction_evaluation: Optional[Mapping[str, Any]] = None,
    youzi_item: Optional[Mapping[str, Any]] = None,
    news_context: Optional[str] = None,
    target_date: Optional[date] = None,
    report_language: str = "zh",
) -> Dict[str, Any]:
    """Build one aligned cross-dimension decision context for a stock."""
    quote = _quote_dict(realtime_quote)
    board_names = _extract_board_names(fundamental_context)
    event_impacts = _extract_event_impacts(news_context, sector_names=board_names)

    dimensions = {
        "technical": _build_technical(
            trend_result=trend_result,
            quant_score_result=quant_score_result,
        ),
        "domestic_market": _build_domestic_market(
            market_review_analysis=market_review_analysis,
            market_phase_context=market_phase_context,
        ),
        "pre_market": _build_pre_market(
            pre_market_analysis=pre_market_analysis,
            call_auction_evaluation=call_auction_evaluation,
            event_impacts=event_impacts,
            target_date=target_date,
        ),
        "global_transmission": _build_global_transmission(
            pre_market_analysis=pre_market_analysis,
            board_names=board_names,
        ),
        "industry": _build_industry(
            fundamental_context=fundamental_context,
            pre_market_analysis=pre_market_analysis,
            pre_market_history=pre_market_history,
            event_impacts=event_impacts,
        ),
        "institutional_capital": _build_institutional_capital(
            fundamental_context=fundamental_context,
            youzi_item=youzi_item,
        ),
    }
    for item in dimensions.values():
        item["direction_label"] = _direction_label(
            str(item.get("direction") or "unknown"),
            report_language,
        )

    weighted_parts = [
        (DIMENSION_WEIGHTS[key], float(item["score"]))
        for key, item in dimensions.items()
        if item.get("score") is not None
    ]
    active_weight = sum(weight for weight, _ in weighted_parts)
    overall_score = (
        sum(weight * score for weight, score in weighted_parts) / active_weight
        if active_weight > 0
        else None
    )
    coverage = active_weight / sum(DIMENSION_WEIGHTS.values())

    vetoes: List[str] = []
    auction = _mapping(call_auction_evaluation)
    if auction.get("is_risk_alert") or auction.get("pattern_type") == "bearish":
        vetoes.append("集合竞价存在抛压或诱多风险")
    if auction.get("is_fallback") is True and auction.get("pattern_type") == "bearish":
        vetoes.append("竞价风险信号来自推算数据，需开盘复核")
    if (
        dimensions["global_transmission"].get("score") is not None
        and dimensions["global_transmission"]["score"] < 35
        and dimensions["industry"].get("direction") == "bearish"
    ):
        vetoes.append("外围风险与行业弱势共振")
    if (
        dimensions["institutional_capital"].get("direction") == "bearish"
        and dimensions["technical"].get("direction") == "bearish"
        and dimensions["industry"].get("direction") == "bearish"
    ):
        vetoes.append("机构资金、技术面与行业方向同时偏空")

    core_statuses = {
        dimensions["technical"].get("status"),
        dimensions["domestic_market"].get("status"),
    }
    available_dimensions = sum(
        1 for item in dimensions.values() if item.get("score") is not None
    )
    all_dimensions_complete = all(
        item.get("status") == _STATUS_AVAILABLE for item in dimensions.values()
    )
    if _STATUS_UNAVAILABLE in core_statuses or coverage < 0.45:
        confidence = "low"
    elif (
        coverage < 0.85
        or available_dimensions < len(dimensions)
        or not all_dimensions_complete
        or vetoes
    ):
        confidence = "medium"
    else:
        confidence = "high"

    available_count = available_dimensions
    overall_direction = _direction(overall_score)
    overall_direction_label = _direction_label(overall_direction, report_language)
    recommendation = _build_recommendation(
        dimensions=dimensions,
        overall_score=overall_score,
        confidence=confidence,
        vetoes=vetoes,
        report_language=report_language,
    )

    warnings = _unique_strings(
        warning
        for item in dimensions.values()
        for warning in item.get("warnings", [])
    )
    sources = _unique_strings(
        (
            source
            for item in dimensions.values()
            for source in item.get("sources", [])
        ),
        limit=30,
    )
    if coverage < 0.75:
        warnings.append("综合维度数据覆盖不足，最终结论置信度已下调")

    quote_source = str(quote.get("source") or "")
    if quote:
        sources.append(f"realtime_quote:{quote_source or 'unknown'}")

    return {
        "version": CONTEXT_VERSION,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "stock": {
            "code": str(stock_code or "").strip(),
            "name": str(stock_name or "").strip(),
            "market": str(market or "").strip().lower() or None,
        },
        "target_date": target_date.isoformat() if target_date else None,
        "overall": {
            "score": _rounded(overall_score),
            "direction": overall_direction,
            "direction_label": overall_direction_label,
            "confidence": confidence,
            "confidence_label": localize_confidence_level(
                confidence,
                report_language,
            ),
            "coverage": round(coverage, 4),
            "available_dimensions": available_count,
            "total_dimensions": len(dimensions),
            "summary": (
                f"多维综合评分 {overall_score:.1f}，方向 {overall_direction_label}。"
                if overall_score is not None
                else "多维综合评分不可用。"
            ),
        },
        "dimensions": dimensions,
        "recommendation": recommendation,
        "data_alignment": {
            "status": (
                _STATUS_AVAILABLE if coverage >= 0.75 and not warnings
                else _STATUS_PARTIAL if coverage > 0 else _STATUS_UNAVAILABLE
            ),
            "sources": sources,
            "warnings": warnings,
            "missing_dimensions": [
                key for key, item in dimensions.items() if item.get("score") is None
            ],
            "as_of": {
                "quote": quote.get("provider_timestamp") or quote.get("fetched_at"),
                "pre_market": (pre_market_analysis or {}).get("record_date"),
                "market_review": (market_review_analysis or {}).get("record_date"),
            },
        },
        "events": event_impacts,
        "quote": {
            "price": _safe_float(quote.get("price")),
            "change_pct": _safe_float(quote.get("change_pct")),
            "volume_ratio": _safe_float(quote.get("volume_ratio")),
            "turnover_rate": _safe_float(quote.get("turnover_rate")),
            "source": quote_source or None,
            "is_stale": quote.get("is_stale"),
        },
    }


def format_comprehensive_analysis_prompt_section(
    context: Optional[Mapping[str, Any]],
    *,
    report_language: str = "zh",
) -> str:
    """Render a concise, low-sensitivity prompt section."""
    payload = _mapping(context)
    dimensions = payload.get("dimensions")
    overall = _mapping(payload.get("overall"))
    recommendation = _mapping(payload.get("recommendation"))
    if not isinstance(dimensions, Mapping) or overall.get("score") is None:
        return ""

    language = normalize_report_language(report_language)
    is_zh = language == "zh"
    title = "## 多维综合研判（系统统一口径）" if is_zh else "## Cross-Dimension Assessment"
    lines = ["", title]
    lines.append(
        (
            f"- 综合评分：{overall.get('score')}/100；方向：{overall.get('direction_label') or overall.get('direction')}；"
            f"置信度：{overall.get('confidence_label') or overall.get('confidence')}；"
            f"数据覆盖：{float(overall.get('coverage') or 0) * 100:.0f}%"
        )
        if is_zh else (
            f"- Overall: {overall.get('score')}/100; direction={overall.get('direction')}; "
            f"confidence={overall.get('confidence')}; coverage="
            f"{float(overall.get('coverage') or 0) * 100:.0f}%"
        )
    )
    for key in DIMENSION_WEIGHTS:
        item = dimensions.get(key)
        if not isinstance(item, Mapping) or item.get("score") is None:
            continue
        label = item.get("label") or key
        line = (
                f"- {label}：{item.get('score')}/100，{item.get('direction_label') or item.get('direction')}，"
            f"状态={item.get('status')}；{item.get('summary')}"
            if is_zh else (
                f"- {key}: {item.get('score')}/100, {item.get('direction')}, "
                f"status={item.get('status')}; {item.get('summary')}"
            )
        )
        lines.append(line)

    if recommendation:
        lines.append(
            (
                f"- 系统操作基准：{recommendation.get('label')}；建议仓位："
                f"{recommendation.get('position')}；{recommendation.get('thesis')}"
            )
            if is_zh else (
                f"- Deterministic action baseline: {recommendation.get('action')}; "
                f"position={recommendation.get('position')}; {recommendation.get('thesis')}"
            )
        )
        if recommendation.get("hard_vetoes"):
            veto_text = "；".join(str(item) for item in recommendation["hard_vetoes"])
            lines.append(
                f"- 硬性风险：{veto_text}" if is_zh else f"- Hard risk flags: {veto_text}"
            )

    warnings = _mapping(payload.get("data_alignment")).get("warnings")
    if isinstance(warnings, list) and warnings:
        lines.append(
            f"- 数据限制：{'；'.join(str(item) for item in warnings[:5])}"
            if is_zh else f"- Data limitations: {'; '.join(str(item) for item in warnings[:5])}"
        )
    lines.append(
        "- 约束：最终报告必须优先遵守硬性风险与数据限制；不得把缺失数据解释为利好或利空，"
        "也不得在未确认量价时给出激进追高建议。"
        if is_zh else
        "- Constraint: respect hard risk flags and data limitations; do not treat missing "
        "data as bullish/bearish or recommend aggressive chasing without price-volume confirmation."
    )
    return "\n".join(lines) + "\n"


def apply_comprehensive_analysis_guardrail(
    result: Any,
    *,
    comprehensive_analysis: Optional[Mapping[str, Any]],
    report_language: str = "zh",
) -> List[str]:
    """Soften buy advice when the unified contract contains hard risk flags."""
    payload = _mapping(comprehensive_analysis)
    recommendation = _mapping(payload.get("recommendation"))
    if result is None or recommendation.get("action") != "avoid":
        return []

    language = normalize_report_language(report_language or getattr(result, "report_language", "zh"))
    advice = str(getattr(result, "operation_advice", "") or "")
    decision_type = str(getattr(result, "decision_type", "") or "").lower()
    buy_markers = ("买入", "加仓", "建仓", "布局", "buy", "add", "accumulate")
    if decision_type != "buy" and not any(marker.lower() in advice.lower() for marker in buy_markers):
        return []

    adjustments: List[str] = []
    result.decision_type = "hold"
    result.operation_advice = (
        "等待风险解除并出现量价确认后再评估，当前不追高。"
        if language == "zh"
        else "Wait for risk to clear and price-volume confirmation; do not chase now."
    )
    if language == "ko":
        result.operation_advice = "위험이 완화되고 가격·거래량 확인이 나올 때까지 추격하지 마세요."
    current_score = _safe_float(getattr(result, "sentiment_score", 45), 45.0)
    result.sentiment_score = min(45, max(0, int(current_score if current_score is not None else 45)))
    if str(getattr(result, "confidence_level", "")).lower() in {"高", "high", "높음"}:
        result.confidence_level = localize_confidence_level("medium", language)
        adjustments.append("confidence_capped_comprehensive_risk")

    dashboard = getattr(result, "dashboard", None)
    if not isinstance(dashboard, dict):
        dashboard = {}
        result.dashboard = dashboard
    dashboard["operation_advice"] = result.operation_advice
    dashboard["decision_type"] = "hold"
    core = dashboard.get("core_conclusion")
    if not isinstance(core, dict):
        core = {}
        dashboard["core_conclusion"] = core
    core["one_sentence"] = result.operation_advice
    phase_decision = dashboard.get("phase_decision")
    if not isinstance(phase_decision, dict):
        phase_decision = {}
        dashboard["phase_decision"] = phase_decision
    limitations = phase_decision.get("data_limitations")
    if not isinstance(limitations, list):
        limitations = []
    limitation = (
        "多维综合研判存在硬性风险，已压制激进买入建议。"
        if language == "zh"
        else "Cross-dimension hard risk flags softened aggressive buy advice."
    )
    if limitation not in limitations:
        limitations.append(limitation)
    phase_decision["data_limitations"] = limitations
    adjustments.append("comprehensive_hard_risk_buy_softened")
    return adjustments
