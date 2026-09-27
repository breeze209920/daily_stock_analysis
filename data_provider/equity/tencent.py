"""Tencent quote and daily K-line provider for CN/HK equities."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Optional
from zoneinfo import ZoneInfo

import requests

from data_provider.equity.base import (
    EquityBar,
    EquityDataError,
    EquityProvider,
    EquityQuote,
    normalize_bars,
)
from src.stock_platform.instruments import resolve_instrument


class TencentEquityProvider(EquityProvider):
    name = "tencent"
    markets = frozenset({"cn", "hk"})

    def get_quote(self, *, market: str, symbol: str) -> EquityQuote:
        resolved = resolve_instrument(market, symbol)
        provider_symbol = resolved.provider_symbols["tencent"]
        try:
            response = requests.get(
                "https://qt.gtimg.cn/q=" + provider_symbol.lower(),
                headers={
                    "User-Agent": "Mozilla/5.0",
                    "Referer": "https://qt.gtimg.cn/",
                },
                timeout=8,
            )
            response.raise_for_status()
            response.encoding = "gbk"
            text = response.text
        except Exception as exc:
            raise EquityDataError(
                "tencent_quote_failed",
                f"Tencent quote failed: {exc}",
                provider=self.name,
            ) from exc
        parts = _parse_tencent_payload(text)
        if not parts:
            raise EquityDataError(
                "tencent_quote_empty",
                "Tencent quote returned no data",
                provider=self.name,
            )
        return _quote_from_parts(resolved.market, resolved.symbol, parts)

    def get_klines(
        self,
        *,
        market: str,
        symbol: str,
        timeframe: str,
        limit: int,
        before_time: Optional[int] = None,
        after_time: Optional[int] = None,
    ) -> list[EquityBar]:
        normalized_timeframe = _normalize_timeframe(timeframe)
        if normalized_timeframe not in {"1D", "1W"}:
            raise EquityDataError(
                "tencent_timeframe_unsupported",
                f"Tencent does not support timeframe {timeframe}",
                provider=self.name,
            )
        resolved = resolve_instrument(market, symbol)
        period = "day" if normalized_timeframe == "1D" else "week"
        provider_symbol = resolved.provider_symbols["tencent"]
        try:
            response = requests.get(
                "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
                params={
                    "param": f"{provider_symbol.lower()},{period},,,{max(1, int(limit))},qfq"
                },
                headers={
                    "User-Agent": "Mozilla/5.0",
                    "Referer": "https://gu.qq.com/",
                },
                timeout=10,
            )
            response.raise_for_status()
            payload = response.json()
        except Exception as exc:
            raise EquityDataError(
                "tencent_kline_failed",
                f"Tencent K-line failed: {exc}",
                provider=self.name,
            ) from exc
        rows = _extract_kline_rows(payload, provider_symbol.lower())
        bars = [
            _bar_from_tencent_row(row, market=resolved.market)
            for row in rows
            if isinstance(row, (list, tuple)) and len(row) >= 6
        ]
        return normalize_bars(
            bars,
            limit=limit,
            before_time=before_time,
            after_time=after_time,
            source=self.name,
        )


def _parse_tencent_payload(text: str) -> list[str]:
    if not text or "~" not in text:
        return []
    try:
        start = text.index('="') + 2
        end = text.rindex('"')
    except ValueError:
        return []
    parts = text[start:end].split("~")
    return parts if len(parts) > 5 else []


def _quote_from_parts(market: str, symbol: str, parts: list[str]) -> EquityQuote:
    def number(index: int, default: Optional[float] = None) -> Optional[float]:
        try:
            return float(parts[index])
        except (IndexError, TypeError, ValueError):
            return default

    price = number(3)
    previous_close = number(4)
    change = (
        round(price - previous_close, 6)
        if price is not None and previous_close not in (None, 0)
        else None
    )
    change_pct = (
        round(change / previous_close * 100, 4)
        if change is not None and previous_close not in (None, 0)
        else None
    )
    return EquityQuote(
        market=market,
        symbol=symbol,
        source=TencentEquityProvider.name,
        price=price,
        open=number(5),
        high=number(33, price),
        low=number(34, price),
        previous_close=previous_close,
        change=change,
        change_percent=change_pct,
        raw={"name": parts[1] if len(parts) > 1 else "", "parts": parts},
    )


def _extract_kline_rows(payload: dict[str, Any], provider_symbol: str) -> list[Any]:
    data = payload.get("data") if isinstance(payload, dict) else None
    root = data.get(provider_symbol) if isinstance(data, dict) else None
    if not isinstance(root, dict):
        return []
    for key in ("qfqday", "qfqweek", "day", "week"):
        rows = root.get(key)
        if isinstance(rows, list):
            return rows
    return []


def _bar_from_tencent_row(row: list[Any], *, market: str) -> EquityBar:
    timestamp = _parse_timestamp(str(row[0]), market=market)
    volume = float(row[5])
    if market == "cn":
        volume *= 100
    amount: Optional[float]
    try:
        amount = float(row[6]) if len(row) > 6 and row[6] not in (None, "") else None
    except (TypeError, ValueError):
        amount = None
    return EquityBar(
        timestamp_utc=timestamp,
        open=float(row[1]),
        high=float(row[3]),
        low=float(row[4]),
        close=float(row[2]),
        volume=volume,
        amount=amount,
        source=TencentEquityProvider.name,
    )


def _parse_timestamp(value: str, *, market: str) -> int:
    timezone = ZoneInfo("Asia/Shanghai" if market == "cn" else "Asia/Hong_Kong")
    parsed = datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=timezone)
    return int(parsed.timestamp())


def _normalize_timeframe(value: str) -> str:
    normalized = (value or "1D").strip()
    aliases = {
        "d": "1D",
        "day": "1D",
        "1d": "1D",
        "w": "1W",
        "week": "1W",
        "1w": "1W",
    }
    return aliases.get(normalized.lower(), normalized)
