"""Aggregate the public youzi/seat dataset with local system signals."""

from __future__ import annotations

import ast
import json
import logging
import os
import re
import threading
import time
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, Optional

import httpx

logger = logging.getLogger(__name__)

# 阿里云站点（jiayiai.vip）已停用：默认只读本地快照 data/youzi/，不再发起远程请求。
# 如需接入新的远程数据源，显式配置 YOUZI_DATA_URL / YOUZI_SIMU_HOLDINGS_URL（两者需同时配置）。
DEFAULT_CACHE_SECONDS = 1800

_CACHE_LOCK = threading.Lock()
_CACHE: Dict[str, Any] = {"fetched_at": 0.0, "payload": None}
_ROOT = Path(__file__).resolve().parents[2]


def _cache_seconds() -> int:
    try:
        value = int(os.getenv("YOUZI_DATA_CACHE_SECONDS", str(DEFAULT_CACHE_SECONDS)))
    except (TypeError, ValueError):
        value = DEFAULT_CACHE_SECONDS
    return max(60, min(value, 24 * 3600))


def parse_youzi_data(text: str) -> Dict[str, Any]:
    """Parse ``const YOUZI_DATA = {...};``."""
    start = text.find("{")
    end = text.find("};", start)
    if end < 0:
        end = text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("Invalid youzi data payload")
    payload = json.loads(text[start : end + 1])
    return payload if isinstance(payload, dict) else {}


def parse_simu_holdings(text: str) -> Dict[str, Any]:
    """Parse the JSON-like ``const SIMU_HOLDINGS = {...};`` payload."""
    start = text.find("{")
    end = text.find("};", start)
    if end < 0:
        end = text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("Invalid simu holdings payload")
    body = text[start : end + 1]
    body = re.sub(
        r"([{,]\s*)([A-Za-z_][A-Za-z0-9_]*)(\s*:)",
        r'\1"\2"\3',
        body,
    )
    payload = ast.literal_eval(body)
    return payload if isinstance(payload, dict) else {}


def _fallback_path(name: str) -> Path:
    return _ROOT / "data" / "youzi" / name


def _fetch_text(url: str, fallback_name: str) -> str:
    headers = {
        "User-Agent": "Mozilla/5.0 (compatible; JiaYiStock/1.0)",
        "Accept": "application/javascript,text/javascript,*/*;q=0.8",
    }
    last_error: Optional[Exception] = None
    path = _fallback_path(fallback_name)
    has_fallback = path.is_file()
    attempts = 1 if has_fallback else 3
    timeout_seconds = 15.0 if has_fallback else 30.0
    for attempt in range(attempts):
        try:
            with httpx.Client(timeout=timeout_seconds, follow_redirects=True, headers=headers) as client:
                response = client.get(url)
                response.raise_for_status()
                text = response.text
            if text.strip():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding="utf-8")
                return text
        except Exception as exc:  # noqa: BLE001 - retry then use last snapshot
            last_error = exc
            if attempt < attempts - 1:
                time.sleep(0.8 * (attempt + 1))

    if has_fallback:
        logger.warning("[Youzi] Remote fetch failed, using cached %s: %s", fallback_name, last_error)
        return path.read_text(encoding="utf-8")
    raise RuntimeError(f"Unable to fetch {url}: {last_error}")


def _load_local_text(fallback_name: str) -> Optional[str]:
    path = _fallback_path(fallback_name)
    if not path.is_file():
        return None
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        logger.warning("[Youzi] Failed to read local snapshot %s: %s", fallback_name, exc)
        return None


def _normalize_code(value: Any) -> str:
    # 审计 M10：委托数据源层宽松剥离原语（与 market_quant_service._normalize_code
    # 同语义同输入域，A 股域内等价已实证，见对比基线测试）。
    from data_provider.base import normalize_stock_code as _strip_exchange

    return _strip_exchange(str(value or "").strip().upper())


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _quant_by_code(snapshot: Optional[Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    if not snapshot or not snapshot.get("success"):
        return {}
    result: Dict[str, Dict[str, Any]] = {}
    rankings = snapshot.get("rankings") or {}
    preferred_order = (
        "strict_opportunity",
        "overnight_value",
        "next_day_probability",
        "pct_change",
    )
    for ranking in preferred_order:
        for row in rankings.get(ranking) or []:
            if not isinstance(row, dict):
                continue
            code = _normalize_code(row.get("code"))
            if code and code not in result:
                result[code] = row
    return result


def _system_signal(row: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not row:
        return {
            "available": False,
            "direction": "待核验",
            "score": None,
            "probability": None,
            "valueScore": None,
            "action": "",
            "reason": "",
        }
    probability = _safe_float(
        row.get("next_day_probability_pct"),
        _safe_float(row.get("nextDayProbabilityPct")),
    )
    value_score = _safe_float(
        row.get("next_day_value_score"),
        _safe_float(row.get("nextDayValueScore")),
    )
    expected_return = _safe_float(
        row.get("expected_return_pct"),
        _safe_float(row.get("expectedReturnPct")),
    )
    action = str(row.get("action") or "").strip()
    if probability >= 58 or expected_return >= 0.3:
        direction = "偏多"
    elif probability > 0 and probability < 45:
        direction = "偏空"
    else:
        direction = "中性"
    score = max(0.0, min(100.0, value_score * 0.55 + probability * 0.45))
    reasons = row.get("reasons")
    reason = " · ".join(str(item) for item in reasons[:2]) if isinstance(reasons, list) else ""
    return {
        "available": True,
        "direction": direction,
        "score": round(score, 2),
        "probability": round(probability, 2),
        "valueScore": round(value_score, 2),
        "action": action,
        "reason": reason,
    }


def build_youzi_overview(
    youzi_data: Dict[str, Any],
    simu_holdings: Dict[str, Any],
    *,
    quant_snapshot: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Merge website common holdings with local model direction and rank them."""
    quant_map = _quant_by_code(quant_snapshot)
    common_rows = youzi_data.get("common_stocks")
    if not isinstance(common_rows, list):
        common_rows = []
    youzi_summary = youzi_data.get("youzi_summary")
    if not isinstance(youzi_summary, dict):
        youzi_summary = {}

    holdings_by_code: Dict[str, list[Dict[str, Any]]] = defaultdict(list)
    if isinstance(simu_holdings, dict):
        for investor, detail in simu_holdings.items():
            if not isinstance(detail, dict):
                continue
            for stock in detail.get("stocks") or []:
                if not isinstance(stock, dict):
                    continue
                code = _normalize_code(stock.get("c") or stock.get("code"))
                if not code:
                    continue
                holdings_by_code[code].append(
                    {
                        "investor": str(investor),
                        "period": str(detail.get("period") or ""),
                        "style": str(detail.get("style") or ""),
                        "change": str(stock.get("ch") or ""),
                        "sharesTenThousand": _safe_float(stock.get("s")),
                        "name": str(stock.get("n") or code),
                    }
                )

    merged: Dict[str, Dict[str, Any]] = {}

    def ensure_row(code: str, name: str = "") -> Dict[str, Any]:
        row = merged.get(code)
        if row is None:
            row = {
                "code": code,
                "name": name or code,
                "youzis": [],
                "youziCount": 0,
                "latestDate": "",
                "firstDate": "",
                "changeRate": None,
                "holdings": [],
                "categories": set(),
            }
            merged[code] = row
        elif name and (not row["name"] or row["name"] == code):
            row["name"] = name
        return row

    for common in common_rows:
        if not isinstance(common, dict):
            continue
        code = _normalize_code(common.get("code"))
        if not code:
            continue
        row = ensure_row(code, str(common.get("name") or code))
        row["youzis"] = sorted(
            {str(item).strip() for item in common.get("youzis") or [] if str(item).strip()}
        )
        row["youziCount"] = len(row["youzis"])
        row["latestDate"] = str(common.get("latest_date") or "")
        row["firstDate"] = str(common.get("first_date") or "")
        change_rate = common.get("change_rate")
        if change_rate is not None:
            row["changeRate"] = _safe_float(change_rate)

    for code, holdings in holdings_by_code.items():
        row = ensure_row(code, holdings[0]["name"] if holdings else code)
        row["holdings"] = sorted(
            holdings,
            key=lambda item: abs(_safe_float(item.get("sharesTenThousand"))),
            reverse=True,
        )

    for row in merged.values():
        groups = list(row["youzis"])
        holdings = row["holdings"]
        categories = set()
        if groups:
            categories.add("hot_money")
        if any(
            any(token in group for token in ("帮", "系", "T王", "粉葛", "刺客"))
            for group in groups
        ):
            categories.add("market_force")
        if any("牛散" in group for group in groups):
            categories.add("veteran")
        if holdings:
            categories.add("private_fund")
        row["categories"] = sorted(categories)
        row["system"] = _system_signal(quant_map.get(row["code"]))
        system_score = row["system"]["score"] or 0.0
        system_direction = row["system"]["direction"]
        positive_holdings = sum(
            1 for item in holdings if str(item.get("change") or "") in {"增", "新"}
        )
        negative_holdings = sum(
            1 for item in holdings if str(item.get("change") or "") == "减"
        )
        if not holdings:
            row["capitalDirection"] = "席位活跃" if groups else "暂无披露"
        elif positive_holdings > negative_holdings:
            row["capitalDirection"] = "资金偏多"
        elif negative_holdings > positive_holdings:
            row["capitalDirection"] = "资金偏空"
        elif positive_holdings == 0 and negative_holdings == 0:
            row["capitalDirection"] = "持仓稳定"
        else:
            row["capitalDirection"] = "资金分歧"
        row["consensus"] = bool(
            system_direction == "偏多"
            and (len(groups) >= 2 or positive_holdings >= 2)
            and negative_holdings == 0
        )
        row["divergence"] = bool(
            (len(groups) >= 2 or len(holdings) >= 2)
            and (system_direction == "偏空" or negative_holdings > positive_holdings)
        )
        if row["consensus"]:
            row["categories"].append("consensus")
        if row["divergence"]:
            row["categories"].append("divergence")
        row["categories"] = sorted(set(row["categories"]))
        score = (
            len(groups) * 8.0
            + min(len(holdings), 6) * 2.5
            + system_score * 0.45
            + (4.0 if system_direction == "偏多" else -3.0 if system_direction == "偏空" else 0.0)
        )
        if row["consensus"]:
            score += 6.0
        if row["divergence"]:
            score -= 8.0
        row["score"] = round(max(0.0, min(100.0, score)), 1)
        row["direction"] = system_direction
        reason_parts = []
        if groups:
            reason_parts.append(f"游资/席位共同参与 {len(groups)} 家")
        if holdings:
            reason_parts.append(f"牛散/私募披露 {len(holdings)} 条")
        if row["system"]["available"]:
            reason_parts.append(
                f"系统次日概率 {row['system']['probability']:.1f}% · {system_direction}"
            )
        if row["consensus"]:
            reason_parts.append("资金与系统形成共识")
        if row["divergence"]:
            reason_parts.append("资金与系统存在分歧")
        row["reason"] = " · ".join(reason_parts) or "公开席位参与线索"
        row["tags"] = list(groups[:4]) + [
            f"{item['investor']} {item['change']}".strip()
            for item in holdings[:2]
        ]

    all_items = sorted(
        merged.values(),
        key=lambda item: (item["score"], item["youziCount"], len(item["holdings"])),
        reverse=True,
    )
    categories = {
        "all": all_items,
        "hot_money": [item for item in all_items if "hot_money" in item["categories"]],
        "market_force": [item for item in all_items if "market_force" in item["categories"]],
        "veteran": [item for item in all_items if "veteran" in item["categories"]],
        "private_fund": [item for item in all_items if "private_fund" in item["categories"]],
        "consensus": [item for item in all_items if item["consensus"]],
        "divergence": [item for item in all_items if item["divergence"]],
    }
    for rows in categories.values():
        for item in rows:
            item["categories"] = sorted(item["categories"])
            item["tags"] = list(item["tags"])
    groups = []
    for name, detail in youzi_summary.items():
        if not isinstance(detail, dict):
            continue
        groups.append(
            {
                "name": str(name),
                "active": bool(detail.get("active")),
                "latestDate": str(detail.get("latest_date") or ""),
                "totalCount": int(_safe_float(detail.get("total_count"))),
                "stockCount": int(_safe_float(detail.get("stock_count"))),
                "recentStocks": detail.get("recent_stocks") or [],
            }
        )
    groups.sort(key=lambda item: (item["active"], item["stockCount"]), reverse=True)

    simu_investors = []
    for name, detail in (simu_holdings or {}).items():
        if not isinstance(detail, dict):
            continue
        simu_investors.append(
            {
                "name": str(name),
                "period": str(detail.get("period") or ""),
                "count": int(_safe_float(detail.get("count"))),
                "style": str(detail.get("style") or ""),
                "note": str(detail.get("note") or ""),
                "stocks": detail.get("stocks") or [],
            }
        )
    simu_investors.sort(key=lambda item: item["count"], reverse=True)

    return {
        "success": True,
        "update_date": str(youzi_data.get("update_date") or ""),
        "update_time": str(youzi_data.get("update_time") or ""),
        "data_range": str(youzi_data.get("data_range") or ""),
        "total_lhb_stocks": int(_safe_float(youzi_data.get("total_lhb_stocks"))),
        "active_youzi_count": int(_safe_float(youzi_data.get("active_youzi_count"))),
        "counts": {key: len(rows) for key, rows in categories.items()},
        "items": categories,
        "groups": groups,
        "simu_investors": simu_investors,
    }


def get_youzi_stock(code: str, *, allow_fetch: bool = True) -> Dict[str, Any]:
    """Return youzi/seat/holder context for one stock."""
    normalized = _normalize_code(code)
    if not normalized:
        return {"success": False, "error": "invalid stock code"}
    overview = get_youzi_overview(allow_fetch=allow_fetch)
    for item in overview.get("items", {}).get("all", []):
        if _normalize_code(item.get("code")) == normalized:
            return {"success": True, "code": normalized, "item": item}
    return {
        "success": False,
        "code": normalized,
        "error": "No youzi or holder disclosure found for this stock",
    }


def _load_payload(force: bool = False, *, allow_fetch: bool = True) -> Dict[str, Any]:
    now = time.time()
    with _CACHE_LOCK:
        cached = _CACHE.get("payload")
        if (
            not force
            and isinstance(cached, dict)
            and now - float(_CACHE.get("fetched_at") or 0) < _cache_seconds()
        ):
            return cached

    try:
        youzi_url = (os.getenv("YOUZI_DATA_URL") or "").strip()
        simu_url = (os.getenv("YOUZI_SIMU_HOLDINGS_URL") or "").strip()
        if allow_fetch and youzi_url and simu_url:
            youzi_text = _fetch_text(youzi_url, "youzi_data.js")
            simu_text = _fetch_text(simu_url, "simu_holdings.js")
        else:
            # 默认路径：仅本地快照，不访问任何远程站点
            youzi_text = _load_local_text("youzi_data.js")
            simu_text = _load_local_text("simu_holdings.js")
            if not youzi_text or not simu_text:
                raise RuntimeError("local Youzi snapshot is unavailable")
        youzi_data = parse_youzi_data(youzi_text)
        simu_holdings = parse_simu_holdings(simu_text)
    except Exception:
        with _CACHE_LOCK:
            if isinstance(cached, dict):
                return cached
        raise

    quant_snapshot = None
    try:
        from src.services.market_quant_service import get_market_quant_snapshot

        quant_snapshot = get_market_quant_snapshot()
    except Exception as exc:  # noqa: BLE001 - source data must remain usable
        logger.warning("[Youzi] Local quant signal unavailable: %s", exc)

    payload = build_youzi_overview(
        youzi_data,
        simu_holdings,
        quant_snapshot=quant_snapshot,
    )
    payload["fetched_at"] = now
    with _CACHE_LOCK:
        _CACHE["fetched_at"] = now
        _CACHE["payload"] = payload
    return payload


def get_youzi_overview(
    *,
    force: bool = False,
    allow_fetch: bool = True,
) -> Dict[str, Any]:
    try:
        return _load_payload(force=force, allow_fetch=allow_fetch)
    except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        logger.warning("[Youzi] Failed to load public dataset: %s", exc)
        with _CACHE_LOCK:
            cached = _CACHE.get("payload")
        if isinstance(cached, dict):
            return cached
        return {
            "success": False,
            "error": str(exc),
            "counts": {"all": 0, "hot_money": 0, "market_force": 0, "veteran": 0, "private_fund": 0},
            "items": {"all": [], "hot_money": [], "market_force": [], "veteran": [], "private_fund": []},
            "groups": [],
            "simu_investors": [],
        }
