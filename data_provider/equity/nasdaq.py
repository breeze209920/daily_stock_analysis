"""Nasdaq public quote and history fallback for US equities."""

from __future__ import annotations

import logging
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


class NasdaqEquityProvider(EquityProvider):
    name = "nasdaq"
    markets = frozenset({"us"})

    _HEADERS = {
        "User-Agent": "Mozilla/5.0",
        "Accept": "application/json, text/plain, */*",
        "Origin": "https://www.nasdaq.com",
        "Referer": "https://www.nasdaq.com/market-activity/stocks",
    }

    def get_quote(self, *, market: str, symbol: str) -> EquityQuote:
        resolved = resolve_instrument(market, symbol)
        nasdaq_symbol = resolved.provider_symbols["nasdaq"]
        try:
            response = requests.get(
                f"https://api.nasdaq.com/api/quote/{nasdaq_symbol}/info",
                params={"assetclass": "stocks"},
                headers=self._HEADERS,
                timeout=10,
            )
            response.raise_for_status()
            payload = response.json()
        except Exception as exc:
            raise EquityDataError(
                "nasdaq_quote_failed",
                f"Nasdaq quote failed: {exc}",
                provider=self.name,
            ) from exc
        primary = (((payload.get("data") or {}).get("primaryData")) or {})
        price = _number(primary.get("lastSalePrice"))
        if price is None:
            raise EquityDataError(
                "nasdaq_quote_empty",
                "Nasdaq returned no quote",
                provider=self.name,
            )
        change = _number(primary.get("netChange"))
        previous_close = price - change if change is not None else None
        return EquityQuote(
            market="us",
            symbol=resolved.symbol,
            source=self.name,
            price=price,
            previous_close=previous_close,
            change=change,
            change_percent=_number(primary.get("percentageChange")),
            currency="USD",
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
        normalized = _normalize_timeframe(timeframe)
        if normalized not in {"1D", "1W"}:
            raise EquityDataError(
                "nasdaq_timeframe_unsupported",
                "Nasdaq historical fallback supports daily and weekly only",
                provider=self.name,
                retryable=False,
            )
        resolved = resolve_instrument(market, symbol)
        end = (
            datetime.fromtimestamp(int(before_time), tz=timezone.utc)
            if before_time
            else datetime.now(timezone.utc)
        )
        start = end.replace(year=max(1970, end.year - 10))
        try:
            response = requests.get(
                f"https://api.nasdaq.com/api/quote/{resolved.provider_symbols['nasdaq']}/historical",
                params={
                    "assetclass": "stocks",
                    "fromdate": start.strftime("%Y-%m-%d"),
                    "todate": end.strftime("%Y-%m-%d"),
                    "limit": max(100, int(limit)),
                },
                headers=self._HEADERS,
                timeout=12,
            )
            response.raise_for_status()
            payload = response.json()
        except Exception as exc:
            raise EquityDataError(
                "nasdaq_kline_failed",
                f"Nasdaq K-line failed: {exc}",
                provider=self.name,
            ) from exc
        rows = ((((payload.get("data") or {}).get("tradesTable")) or {}).get("rows")) or []
        bars: list[EquityBar] = []
        for row in rows:
            try:
                parsed_date = datetime.strptime(str(row["date"]), "%m/%d/%Y")
                bars.append(
                    EquityBar(
                        timestamp_utc=int(parsed_date.replace(tzinfo=timezone.utc).timestamp()),
                        open=float(_number(row["open"])),
                        high=float(_number(row["high"])),
                        low=float(_number(row["low"])),
                        close=float(_number(row["close"])),
                        volume=float(_number(row.get("volume")) or 0.0),
                        source=self.name,
                    )
                )
            except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
                logger.debug("NASDAQ 拉取失败（跳过该符号）")
                continue
        bars = normalize_bars(
            bars,
            limit=5000 if normalized == "1W" else limit,
            after_time=after_time,
            source=self.name,
        )
        if normalized == "1W":
            bars = _merge_weekly(bars)
        bars = normalize_bars(
            bars,
            limit=limit,
            before_time=before_time,
            after_time=after_time,
            source=self.name,
        )
        if not bars:
            raise EquityDataError(
                "nasdaq_kline_empty",
                "Nasdaq returned no K-line rows",
                provider=self.name,
            )
        return bars


def _merge_weekly(bars: list[EquityBar]) -> list[EquityBar]:
    grouped: dict[tuple[int, int], list[EquityBar]] = {}
    for bar in bars:
        value = datetime.fromtimestamp(bar.timestamp_utc, tz=timezone.utc)
        grouped.setdefault(value.isocalendar()[:2], []).append(bar)
    output = []
    for key in sorted(grouped):
        chunk = sorted(grouped[key], key=lambda item: item.timestamp_utc)
        output.append(
            EquityBar(
                timestamp_utc=chunk[0].timestamp_utc,
                open=chunk[0].open,
                high=max(item.high for item in chunk),
                low=min(item.low for item in chunk),
                close=chunk[-1].close,
                volume=sum(item.volume for item in chunk),
                source=NasdaqEquityProvider.name,
            )
        )
    return output


def _number(value: Any) -> Optional[float]:
    if value is None:
        return None
    text = str(value).strip().replace("$", "").replace(",", "").replace("%", "").replace("+", "")
    if not text or text in {"--", "N/A"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _normalize_timeframe(value: str) -> str:
    aliases = {
        "1d": "1D",
        "day": "1D",
        "1w": "1W",
        "week": "1W",
    }
    raw = (value or "1D").strip()
    return aliases.get(raw.lower(), raw)

