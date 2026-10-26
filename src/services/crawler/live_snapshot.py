"""多源实时快照（liveSnapshot）。

前端用 ``liveSnapshot`` 做两件事：
- ``available`` 决定「四价接入」这一步是否完成；
- ``renderedDom`` 标注这份快照是否来自浏览器渲染后的 DOM。

取数复用 ``data_provider.akshare_fetcher.AkshareFetcher`` 的新浪/腾讯直连实时接口
（单票轻量、自带熔断与 3s 超时），不另起一套行情实现。多源结果按字段取中位数，
偏差超过阈值的源记入 ``conflicts``，便于前端/排障判断数据是否打架。
"""

from __future__ import annotations

import os
import statistics
import threading
from datetime import datetime
from typing import Any, Dict, List, Optional

CONFLICT_THRESHOLD_PCT = float(os.getenv("DSA_CRAWLER_SNAPSHOT_CONFLICT_PCT", "0.5") or 0.5)
SOURCES = ("sina", "tencent")

# 前端「缓存/通道」展示用的固定端点，与 AkshareFetcher 内部常量保持一致
_ENDPOINTS = {
    "sina": "http://hq.sinajs.cn/list={symbol}",
    "tencent": "http://qt.gtimg.cn/q={symbol}",
}

_FETCHER_LOCK = threading.Lock()
_FETCHER: Any = None


def _fetcher():
    global _FETCHER
    if _FETCHER is None:
        with _FETCHER_LOCK:
            if _FETCHER is None:
                from data_provider.akshare_fetcher import AkshareFetcher

                _FETCHER = AkshareFetcher()
    return _FETCHER


def _symbol(code: str) -> str:
    bare = str(code or "").split(".")[0].strip().lower()
    if not bare:
        return ""
    if bare[0] in "659":
        return f"sh{bare}"
    if bare[0] in "48":
        return f"bj{bare}"
    return f"sz{bare}"


def quote_channel_urls(code: str) -> Dict[str, str]:
    """返回各实时源对应的完整 URL（用于 dynamicChannels 展示）。"""
    symbol = _symbol(code)
    if not symbol:
        return {}
    return {source: template.format(symbol=symbol) for source, template in _ENDPOINTS.items()}


def _num(value: Any) -> Optional[float]:
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    if numeric != numeric:
        return None
    return numeric


def _collect(code: str) -> List[Dict[str, Any]]:
    quotes: List[Dict[str, Any]] = []
    fetcher = _fetcher()
    for source in SOURCES:
        try:
            quote = fetcher.get_realtime_quote(code, source=source)
        except Exception:  # noqa: BLE001 - 单源失败不影响整体快照
            quote = None
        if quote is None:
            continue
        price = _num(getattr(quote, "price", None))
        if price is None or price <= 0:
            continue
        quotes.append(
            {
                "source": source,
                "open": _num(getattr(quote, "open_price", None)),
                "high": _num(getattr(quote, "high", None)),
                "low": _num(getattr(quote, "low", None)),
                "price": price,
                "prevClose": _num(getattr(quote, "pre_close", None)),
                "changePct": _num(getattr(quote, "change_pct", None)),
                "timestamp": getattr(quote, "provider_timestamp", None),
            }
        )
    return quotes


def _consensus(quotes: List[Dict[str, Any]], field_name: str) -> tuple[Optional[float], List[Dict[str, Any]]]:
    pairs = [(item["source"], item[field_name]) for item in quotes if item.get(field_name) is not None]
    if not pairs:
        return None, []
    value = float(statistics.median([item[1] for item in pairs]))
    conflicts: List[Dict[str, Any]] = []
    for source, raw in pairs:
        if not value:
            continue
        deviation = abs(raw - value) / abs(value) * 100.0
        if deviation > CONFLICT_THRESHOLD_PCT:
            conflicts.append(
                {
                    "field": field_name,
                    "source": source,
                    "value": round(raw, 4),
                    "consensus": round(value, 4),
                    "deviationPct": round(deviation, 3),
                }
            )
    return value, conflicts


def _trade_date(quotes: List[Dict[str, Any]]) -> Optional[str]:
    for item in quotes:
        stamp = item.get("timestamp")
        if stamp:
            return str(stamp)[:10]
    return datetime.now().strftime("%Y-%m-%d")


def build_live_snapshot(code: str, *, rendered_dom: bool = False) -> Dict[str, Any]:
    """组装前端契约里的 ``liveSnapshot``（任何失败都返回 available=False 的占位）。"""
    quotes = _collect(code)
    fetched_at = datetime.now().astimezone().isoformat(timespec="seconds")
    if not quotes:
        return {
            "available": False,
            "tradeDate": _trade_date([]),
            "fetchedAt": fetched_at,
            "sourceCount": 0,
            "open": None,
            "high": None,
            "low": None,
            "price": None,
            "close": None,
            "prevClose": None,
            "changePct": None,
            "renderedDom": bool(rendered_dom),
            "conflicts": [],
            "sources": [],
        }

    values: Dict[str, Optional[float]] = {}
    conflicts: List[Dict[str, Any]] = []
    for field_name in ("open", "high", "low", "price", "prevClose"):
        value, field_conflicts = _consensus(quotes, field_name)
        values[field_name] = value
        conflicts.extend(field_conflicts)

    price = values.get("price")
    change_pct = None
    prev_close = values.get("prevClose")
    if price is not None and prev_close:
        change_pct = round((price - prev_close) / prev_close * 100.0, 3)

    return {
        "available": price is not None,
        "tradeDate": _trade_date(quotes),
        "fetchedAt": fetched_at,
        "sourceCount": len(quotes),
        "open": values.get("open"),
        "high": values.get("high"),
        "low": values.get("low"),
        "price": price,
        # 盘中 close 即最新价，收盘后与 price 一致
        "close": price,
        "prevClose": prev_close,
        "changePct": change_pct,
        "renderedDom": bool(rendered_dom),
        "conflicts": conflicts,
        "sources": [item["source"] for item in quotes],
    }
