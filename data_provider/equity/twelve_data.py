"""Optional Twelve Data provider for CN/HK/US equities."""

from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from typing import Any, Optional

import requests

from data_provider.equity.base import (
    EquityBar,
    EquityDataError,
    EquityProvider,
    EquityQuote,
    normalize_bars,
)
from src.stock_platform.instruments import resolve_instrument

logger = logging.getLogger(__name__)  # 审计 H3 第四批：降级留痕


class TwelveDataEquityProvider(EquityProvider):
    name = "twelvedata"
    markets = frozenset({"cn", "hk", "us"})

    _INTERVALS = {
        "1m": "1min",
        "5m": "5min",
        "15m": "15min",
        "30m": "30min",
        "1H": "1h",
        "1D": "1day",
        "1W": "1week",
    }

    @property
    def enabled(self) -> bool:
        return bool((os.getenv("TWELVE_DATA_API_KEY") or "").strip())

    def get_quote(self, *, market: str, symbol: str) -> EquityQuote:
        payload = self._request(
            "quote",
            market=market,
            symbol=symbol,
            params={},
        )
        resolved = resolve_instrument(market, symbol)
        return EquityQuote(
            market=resolved.market,
            symbol=resolved.symbol,
            source=self.name,
            price=_number(payload.get("close")),
            open=_number(payload.get("open")),
            high=_number(payload.get("high")),
            low=_number(payload.get("low")),
            previous_close=_number(payload.get("previous_close")),
            change=_number(payload.get("change")),
            change_percent=_number(payload.get("percent_change")),
            volume=_number(payload.get("volume")),
            currency=str(payload.get("currency") or resolved.currency),
            provider_timestamp=_parse_datetime(payload.get("datetime")),
            raw=payload,
        )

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
        interval = self._INTERVALS.get(_normalize_timeframe(timeframe))
        if interval is None:
            raise EquityDataError(
                "twelvedata_timeframe_unsupported",
                f"Twelve Data does not support timeframe {timeframe}",
                provider=self.name,
            )
        params: dict[str, Any] = {
            "interval": interval,
            "outputsize": min(max(1, int(limit)), 5000),
            "order": "ASC",
        }
        if before_time:
            params["end_date"] = datetime.fromtimestamp(
                int(before_time),
                tz=timezone.utc,
            ).strftime("%Y-%m-%d %H:%M:%S")
        payload = self._request(
            "time_series",
            market=market,
            symbol=symbol,
            params=params,
        )
        rows = payload.get("values")
        if not isinstance(rows, list):
            raise EquityDataError(
                "twelvedata_kline_empty",
                "Twelve Data returned no K-line rows",
                provider=self.name,
            )
        bars: list[EquityBar] = []
        for row in rows:
            try:
                bars.append(
                    EquityBar(
                        timestamp_utc=_parse_timestamp(row["datetime"]),
                        open=float(row["open"]),
                        high=float(row["high"]),
                        low=float(row["low"]),
                        close=float(row["close"]),
                        volume=float(row.get("volume") or 0.0),
                        source=self.name,
                    )
                )
            except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
                logger.debug("TwelveData 拉取失败（跳过该符号）")
                continue
        return normalize_bars(
            bars,
            limit=limit,
            before_time=before_time,
            after_time=after_time,
            source=self.name,
        )

    def _request(
        self,
        endpoint: str,
        *,
        market: str,
        symbol: str,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        api_key = (os.getenv("TWELVE_DATA_API_KEY") or "").strip()
        if not api_key:
            raise EquityDataError(
                "twelvedata_not_configured",
                "TWELVE_DATA_API_KEY is not configured",
                provider=self.name,
                retryable=False,
            )
        resolved = resolve_instrument(market, symbol)
        query = dict(params)
        query.update(_twelve_symbol(resolved))
        query["apikey"] = api_key
        try:
            response = requests.get(
                f"https://api.twelvedata.com/{endpoint}",
                params=query,
                timeout=15,
            )
            response.raise_for_status()
            payload = response.json()
        except Exception as exc:
            raise EquityDataError(
                "twelvedata_request_failed",
                f"Twelve Data request failed: {exc}",
                provider=self.name,
            ) from exc
        if not isinstance(payload, dict) or str(payload.get("status")) == "error":
            raise EquityDataError(
                "twelvedata_error",
                str(payload.get("message") or payload),
                provider=self.name,
            )
        return payload


# Twelve Data 支持的 A 股交易所代码：沪 SSE / 深 SZSE / 北交所 BSE
_TWELVE_CN_EXCHANGES = frozenset({"SSE", "SZSE", "BSE"})


def _twelve_symbol(resolved) -> dict[str, str]:
    if resolved.market == "hk":
        return {
            "symbol": resolved.provider_symbols["twelvedata"],
            "exchange": "HKEX",
        }
    if resolved.market == "cn":
        # 交易所按解析结果原样传递：此前只区分「是否 SSE」，北交所（exchange="BSE"）
        # 会被标成 SZSE，等于向数据源询问了错误的交易所，也会掩盖真实失败原因。
        exchange = str(resolved.exchange or "").upper()
        return {
            "symbol": resolved.symbol,
            "exchange": exchange if exchange in _TWELVE_CN_EXCHANGES else "SZSE",
        }
    return {"symbol": resolved.symbol}


def _parse_timestamp(value: str) -> int:
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return int(datetime.strptime(value, fmt).replace(tzinfo=timezone.utc).timestamp())
        except ValueError:
            continue
    raise ValueError("Invalid Twelve Data datetime")


def _parse_datetime(value: Any) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.strptime(str(value), "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _number(value: Any) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _normalize_timeframe(value: str) -> str:
    aliases = {
        "1d": "1D",
        "day": "1D",
        "1w": "1W",
        "week": "1W",
        "1h": "1H",
        "60m": "1H",
    }
    raw = (value or "1D").strip()
    return aliases.get(raw.lower(), raw)

