# -*- coding: utf-8 -*-
"""Industry-level enrichment for the force graph.

The base flow graph uses ``amount * change_pct`` as a market-momentum proxy.
This module adds the real data already produced by the local pipelines:

- stock main-capital snapshots (Sina moneyflow)
- next-day price forecasts and quant rankings
- fundamental/composite scores for the focused stock set
- limit-up sector structure from the short-term review

Unavailable providers are reported explicitly instead of being filled with
placeholder values.  The caller decides how to render coverage.
"""

from __future__ import annotations

import json
import logging
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent.parent
DATA_DIR = ROOT / "data"
_CACHE_TTL_SECONDS = 60.0
_source_cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}


def _number(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        logger.warning("[行业增强] 读取 %s 失败：%s", path, exc)
        return None


def _latest_sentiment(trade_date: str) -> Tuple[Optional[Path], Optional[Dict[str, Any]]]:
    directory = DATA_DIR / "short_term_review"
    if not directory.is_dir():
        return None, None
    compact = str(trade_date or "").replace("-", "")
    candidates: List[Path] = []
    if compact:
        candidate = directory / f"sentiment_{compact}.json"
        if candidate.is_file():
            candidates.append(candidate)
    if not candidates:
        candidates = sorted(directory.glob("sentiment_*.json"), reverse=True)
    for path in candidates:
        payload = _read_json(path)
        if isinstance(payload, dict):
            return path, payload
    return None, None


def _load_sources(trade_date: str) -> Dict[str, Any]:
    cache_key = str(trade_date or "")
    now = time.monotonic()
    hit = _source_cache.get(cache_key)
    if hit and now - hit[0] < _CACHE_TTL_SECONDS:
        return hit[1]

    market_quant = _read_json(DATA_DIR / "market_quant" / "latest.json")
    capital_flow = _read_json(DATA_DIR / "capital_flow_snapshot.json")
    scores = _read_json(DATA_DIR / "jiayi_score" / "latest.json")
    four_price = _read_json(DATA_DIR / "next_day_four_price_all.json")
    sentiment_path, sentiment = _latest_sentiment(trade_date)
    sources = {
        "market_quant": market_quant if isinstance(market_quant, dict) else {},
        "capital_flow": capital_flow if isinstance(capital_flow, dict) else {},
        "scores": scores if isinstance(scores, dict) else {},
        "four_price": four_price if isinstance(four_price, dict) else {},
        "sentiment": sentiment if isinstance(sentiment, dict) else {},
        "sentiment_path": str(sentiment_path) if sentiment_path else "",
    }
    _source_cache[cache_key] = (now, sources)
    return sources


def _stock_maps(sources: Dict[str, Any]) -> Dict[str, Dict[str, Dict[str, Any]]]:
    market_by_code: Dict[str, Dict[str, Any]] = {}
    universe = (sources.get("market_quant") or {}).get("universe")
    if isinstance(universe, list):
        for row in universe:
            if isinstance(row, dict) and row.get("code"):
                market_by_code[str(row["code"])] = row

    capital_by_code: Dict[str, Dict[str, Any]] = {}
    flow_items = (sources.get("capital_flow") or {}).get("items")
    if isinstance(flow_items, dict):
        for code, payload in flow_items.items():
            if not isinstance(payload, dict):
                continue
            flow = ((payload.get("capital_flow") or {}).get("data") or {}).get(
                "stock_flow"
            )
            if isinstance(flow, dict):
                capital_by_code[str(code)] = flow

    score_by_code: Dict[str, Dict[str, Any]] = {}
    score_items = (sources.get("scores") or {}).get("items")
    if isinstance(score_items, dict):
        for code, payload in score_items.items():
            if isinstance(payload, dict):
                score_by_code[str(code)] = payload

    four_by_code: Dict[str, Dict[str, Any]] = {}
    four_items = (sources.get("four_price") or {}).get("items")
    if isinstance(four_items, dict):
        for code, payload in four_items.items():
            if isinstance(payload, dict):
                four_by_code[str(code)] = payload

    return {
        "market": market_by_code,
        "capital": capital_by_code,
        "score": score_by_code,
        "four": four_by_code,
    }


def _normalize_sector_name(value: Any) -> str:
    text = str(value or "").strip()
    for suffix in ("Ⅱ", "Ⅲ", "Ⅰ", "II", "III", "I"):
        if text.endswith(suffix):
            text = text[: -len(suffix)].strip()
    return text.replace(" ", "")


def _limit_up_by_level2(
    sentiment: Dict[str, Any],
    level2_names: Dict[str, str],
) -> Dict[str, Dict[str, Any]]:
    result: Dict[str, Dict[str, Any]] = {}
    step3 = sentiment.get("step3_sector_structure") or {}
    hot_sectors = step3.get("hot_sectors") if isinstance(step3, dict) else []
    if not isinstance(hot_sectors, list):
        return result

    for item in hot_sectors:
        if not isinstance(item, dict):
            continue
        raw_name = _normalize_sector_name(item.get("sector"))
        if not raw_name:
            continue
        matched = ""
        for code, name in level2_names.items():
            normalized = _normalize_sector_name(name)
            if not normalized:
                continue
            if raw_name == normalized or normalized.startswith(raw_name) or raw_name.startswith(normalized):
                matched = code
                break
        if not matched:
            continue
        result[matched] = {
            "limit_up_count": max(0, int(_number(item.get("limit_up_count")) or 0)),
            "leader": item.get("leader") if isinstance(item.get("leader"), dict) else None,
            "stocks": item.get("stocks") if isinstance(item.get("stocks"), list) else [],
        }
    return result


def _members_by_code(
    levels: Iterable[Dict[str, Any]],
) -> Tuple[Dict[str, Set[str]], Dict[str, Set[str]], Dict[str, str]]:
    level1_members: Dict[str, Set[str]] = {}
    level2_members: Dict[str, Set[str]] = {}
    level2_names: Dict[str, str] = {}
    for level1 in levels:
        code1 = str(level1.get("code") or "")
        members1: Set[str] = set()
        for level2 in level1.get("children") or []:
            code2 = str(level2.get("code") or "")
            members = {str(code) for code in (level2.get("members") or []) if str(code)}
            level2_members[code2] = members
            level2_names[code2] = str(level2.get("name") or "")
            members1.update(members)
        if code1:
            level1_members[code1] = members1
    return level1_members, level2_members, level2_names


def _mean(values: Iterable[Optional[float]]) -> Optional[float]:
    clean = [value for value in values if value is not None]
    return sum(clean) / len(clean) if clean else None


def _sum(values: Iterable[Optional[float]]) -> Optional[float]:
    clean = [value for value in values if value is not None]
    return sum(clean) if clean else None


def _round(value: Optional[float], digits: int = 3) -> Optional[float]:
    return round(value, digits) if value is not None else None


def _node_metrics(
    members: Set[str],
    maps: Dict[str, Dict[str, Dict[str, Any]]],
    limit_up: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    market = maps["market"]
    capital = maps["capital"]
    scores = maps["score"]
    four = maps["four"]

    main_inflows: List[float] = []
    main_ratios: List[float] = []
    super_large: List[float] = []
    inflow_5d: List[float] = []
    inflow_10d: List[float] = []
    expected_returns: List[float] = []
    probabilities: List[float] = []
    value_scores: List[float] = []
    fundamental_scores: List[float] = []
    composite_scores: List[float] = []
    pred_gaps: List[float] = []
    pred_changes: List[float] = []
    changes: List[float] = []
    breadths: List[float] = []
    hot_count = 0
    cold_count = 0
    strict_count = 0

    for code in members:
        row = market.get(code)
        if row:
            change = _number(row.get("change_pct"))
            if change is not None:
                changes.append(change)
                if change >= 5.0:
                    hot_count += 1
                elif change <= -5.0:
                    cold_count += 1
            probability = _number(row.get("next_day_probability_pct"))
            if probability is not None:
                probabilities.append(probability)
                breadths.append(probability / 100.0)
            expected = _number(row.get("expected_return_pct"))
            if expected is not None:
                expected_returns.append(expected)
            value_score = _number(row.get("next_day_value_score"))
            if value_score is not None:
                value_scores.append(value_score)
            if bool(row.get("strict_opportunity")):
                strict_count += 1

        flow = capital.get(code)
        if flow:
            main = _number(flow.get("main_net_inflow"))
            if main is not None:
                main_inflows.append(main / 1e8)
            ratio = _number(flow.get("main_net_inflow_ratio"))
            if ratio is not None:
                main_ratios.append(ratio * 100.0 if abs(ratio) <= 1.0 else ratio)
            super_value = _number(flow.get("super_large_inflow"))
            if super_value is not None:
                super_large.append(super_value / 1e8)
            value_5d = _number(flow.get("inflow_5d"))
            if value_5d is not None:
                inflow_5d.append(value_5d / 1e8)
            value_10d = _number(flow.get("inflow_10d"))
            if value_10d is not None:
                inflow_10d.append(value_10d / 1e8)

        score = scores.get(code)
        if score:
            dims = score.get("dimensions") or {}
            fundamental = dims.get("fundamental") if isinstance(dims, dict) else None
            fundamental_score = (
                _number(fundamental.get("score")) if isinstance(fundamental, dict) else None
            )
            if fundamental_score is None:
                fundamental_score = _number(score.get("composite_score"))
            if fundamental_score is not None:
                fundamental_scores.append(fundamental_score)
            composite = _number(score.get("composite_score"))
            if composite is not None:
                composite_scores.append(composite)

        forecast = four.get(code)
        if forecast:
            prev_close = _number(forecast.get("prev_close"))
            open_price = _number(forecast.get("open"))
            close_price = _number(forecast.get("close"))
            if prev_close and prev_close > 0 and open_price is not None:
                pred_gaps.append((open_price - prev_close) / prev_close * 100.0)
            if prev_close and prev_close > 0 and close_price is not None:
                pred_changes.append((close_price - prev_close) / prev_close * 100.0)

    member_count = len(members)
    capital_covered = len(main_inflows)
    next_day_covered = len(probabilities)
    fundamental_covered = len(fundamental_scores)
    change_mean = _mean(changes)
    probability_mean = _mean(probabilities)
    capital_ratio_mean = _mean(main_ratios)
    limit_up_count = int((limit_up or {}).get("limit_up_count") or 0)

    hot_score = 50.0
    if change_mean is not None:
        hot_score += max(-5.0, min(5.0, change_mean)) * 4.0
    if probability_mean is not None:
        hot_score += (probability_mean - 50.0) * 0.4
    if capital_ratio_mean is not None:
        hot_score += max(-5.0, min(5.0, capital_ratio_mean)) * 2.0
    hot_score += min(limit_up_count, 5) * 3.0
    hot_score = round(max(0.0, min(100.0, hot_score)), 2)

    return {
        "member_count": member_count,
        "capital_covered": capital_covered,
        "capital_coverage": round(capital_covered / member_count, 4) if member_count else 0.0,
        "main_net_inflow_yi": _round(_sum(main_inflows), 3),
        "main_net_inflow_ratio_pct": _round(_mean(main_ratios), 3),
        "super_large_inflow_yi": _round(_sum(super_large), 3),
        "inflow_5d_yi": _round(_sum(inflow_5d), 3),
        "inflow_10d_yi": _round(_sum(inflow_10d), 3),
        "next_day_covered": next_day_covered,
        "next_day_coverage": round(next_day_covered / member_count, 4) if member_count else 0.0,
        "next_day_expected_return_pct": _round(_mean(expected_returns), 3),
        "next_day_probability_pct": _round(probability_mean, 2),
        "next_day_value_score": _round(_mean(value_scores), 2),
        "pred_open_gap_pct": _round(_mean(pred_gaps), 3),
        "pred_change_pct": _round(_mean(pred_changes), 3),
        "fundamental_covered": fundamental_covered,
        "fundamental_coverage": round(fundamental_covered / member_count, 4) if member_count else 0.0,
        "fundamental_score": _round(_mean(fundamental_scores), 2),
        "composite_score": _round(_mean(composite_scores), 2),
        "limit_up_count": limit_up_count,
        "limit_up_leader": (limit_up or {}).get("leader"),
        "hot_count": hot_count,
        "cold_count": cold_count,
        "strict_opportunity_count": strict_count,
        "hot_score": hot_score,
        "cold_score": round(100.0 - hot_score, 2),
    }


def _sources_status(sources: Dict[str, Any]) -> Dict[str, Any]:
    market = sources.get("market_quant") or {}
    universe = market.get("universe") if isinstance(market, dict) else None
    capital = sources.get("capital_flow") or {}
    flow_items = capital.get("items") if isinstance(capital, dict) else None
    scores = sources.get("scores") or {}
    score_items = scores.get("items") if isinstance(scores, dict) else None
    four = sources.get("four_price") or {}
    four_items = four.get("items") if isinstance(four, dict) else None
    sentiment = sources.get("sentiment") or {}
    step3 = sentiment.get("step3_sector_structure") if isinstance(sentiment, dict) else None
    hot_sectors = (step3 or {}).get("hot_sectors") if isinstance(step3, dict) else None

    dragon_ok = 0
    if isinstance(flow_items, dict):
        for payload in flow_items.values():
            if isinstance(payload, dict):
                dragon = payload.get("dragon_tiger") or {}
                if isinstance(dragon, dict) and dragon.get("status") == "ok":
                    dragon_ok += 1

    def status(available: bool, coverage: int, note: str) -> Dict[str, Any]:
        return {
            "available": bool(available),
            "coverage": int(coverage),
            "note": note,
        }

    return {
        "market_quant": status(
            bool(universe),
            len(universe) if isinstance(universe, list) else 0,
            "全市场横截面量化排名",
        ),
        "stock_main_capital": status(
            bool(flow_items),
            len(flow_items) if isinstance(flow_items, dict) else 0,
            "重点股主力资金快照（Sina），非全市场逐笔",
        ),
        "next_day_four_price": status(
            bool(four_items),
            len(four_items) if isinstance(four_items, dict) else 0,
            "次日四价预测覆盖",
        ),
        "fundamentals": status(
            bool(score_items),
            len(score_items) if isinstance(score_items, dict) else 0,
            "重点股基本面/综合评分",
        ),
        "limit_up_structure": status(
            bool(hot_sectors),
            len(hot_sectors) if isinstance(hot_sectors, list) else 0,
            "短线复盘涨停板块结构",
        ),
        "dragon_tiger": status(
            dragon_ok > 0,
            dragon_ok,
            "龙虎榜/游资；当前多数请求超时" if dragon_ok == 0 else "龙虎榜/游资",
        ),
        "margin_financing": status(False, 0, "融资融券数据源未配置"),
        "block_trade": status(False, 0, "大宗交易数据源未配置"),
        "executive_trades": status(False, 0, "高管/股东增减持数据源未配置"),
        "fund_holdings": status(False, 0, "公募/私募持仓数据源未配置"),
        "northbound": status(False, 0, "北向资金数据源未配置"),
    }


def enrich_industry_nodes(
    industries: List[Dict[str, Any]],
    levels: Iterable[Dict[str, Any]],
    trade_date: str,
) -> Dict[str, Any]:
    """Attach ``enrichment`` to level-1 and level-2 nodes."""
    sources = _load_sources(trade_date)
    maps = _stock_maps(sources)
    level1_members, level2_members, level2_names = _members_by_code(levels)
    limit_up = _limit_up_by_level2(sources.get("sentiment") or {}, level2_names)

    for level1 in industries:
        code1 = str(level1.get("code") or "")
        level1_limit_up = {"limit_up_count": 0, "leader": None}
        for child in level1.get("children") or []:
            code2 = str(child.get("code") or "")
            child_limit = limit_up.get(code2)
            child["enrichment"] = _node_metrics(
                level2_members.get(code2, set()),
                maps,
                child_limit,
            )
            if child_limit:
                level1_limit_up["limit_up_count"] += int(
                    child_limit.get("limit_up_count") or 0
                )
                if level1_limit_up["leader"] is None:
                    level1_limit_up["leader"] = child_limit.get("leader")
        level1["enrichment"] = _node_metrics(
            level1_members.get(code1, set()),
            maps,
            level1_limit_up,
        )

    return {
        "as_of": str(trade_date or ""),
        "period_note": "增强指标为当日快照；5日/20日视图的行情部分是区间聚合。",
        "sources": _sources_status(sources),
    }
