"""Yahoo Finance provider for CN/HK/US equities."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from zoneinfo import ZoneInfo

from data_provider.equity.base import (
    EquityBar,
    EquityDataError,
    EquityProvider,
    EquityQuote,
    normalize_bars,
)
from src.stock_platform.instruments import resolve_instrument

logger = logging.getLogger(__name__)  # 审计 H3 第四批：降级留痕


class YFinanceEquityProvider(EquityProvider):
    name = "yfinance"
    markets = frozenset({"cn", "hk", "us"})

    _INTERVALS = {
        "1m": "1m",
        "5m": "5m",
        "15m": "15m",
        "30m": "30m",
        "1H": "1h",
        "1D": "1d",
        "1W": "1wk",
    }

    def get_quote(self, *, market: str, symbol: str) -> EquityQuote:
        yf = self._yfinance()
        resolved = resolve_instrument(market, symbol)
        ticker = yf.Ticker(resolved.provider_symbols["yfinance"])
        try:
            fast = ticker.fast_info
            price = _first_number(
                _mapping_value(fast, "last_price"),
                _mapping_value(fast, "lastPrice"),
            )
            previous_close = _first_number(
                _mapping_value(fast, "previous_close"),
                _mapping_value(fast, "previousClose"),
            )
            if price is None:
                history = ticker.history(period="5d", interval="1d", auto_adjust=False)
                if history is None or history.empty:
                    raise EquityDataError(
                        "yfinance_quote_empty",
                        "Yahoo Finance returned no quote",
                        provider=self.name,
                    )
                price = float(history["Close"].dropna().iloc[-1])
                if previous_close is None and len(history) > 1:
                    previous_close = float(history["Close"].dropna().iloc[-2])
            change = (
                price - previous_close
                if price is not None and previous_close not in (None, 0)
                else None
            )
            change_pct = (
                change / previous_close * 100
                if change is not None and previous_close not in (None, 0)
                else None
            )
            return EquityQuote(
                market=resolved.market,
                symbol=resolved.symbol,
                source=self.name,
                price=price,
                open=_optional_number(_mapping_value(fast, "open")),
                high=_optional_number(_mapping_value(fast, "day_high")),
                low=_optional_number(_mapping_value(fast, "day_low")),
                previous_close=previous_close,
                change=change,
                change_percent=change_pct,
                volume=_optional_number(_mapping_value(fast, "last_volume")),
                currency=str(_mapping_value(fast, "currency") or resolved.currency),
            )
        except EquityDataError:
            raise
        except Exception as exc:
            raise EquityDataError(
                "yfinance_quote_failed",
                f"Yahoo Finance quote failed: {exc}",
                provider=self.name,
            ) from exc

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
                "yfinance_timeframe_unsupported",
                f"Yahoo Finance does not support timeframe {timeframe}",
                provider=self.name,
            )
        resolved = resolve_instrument(market, symbol)
        yf = self._yfinance()
        end = (
            datetime.fromtimestamp(int(before_time), tz=timezone.utc)
            if before_time
            else datetime.now(timezone.utc)
        )
        days = _estimate_days(interval=interval, limit=limit)
        start = end - timedelta(days=days)
        try:
            frame = yf.Ticker(resolved.provider_symbols["yfinance"]).history(
                start=start.strftime("%Y-%m-%d"),
                end=(end + timedelta(days=1)).strftime("%Y-%m-%d"),
                interval=interval,
                auto_adjust=False,
            )
        except Exception as exc:
            raise EquityDataError(
                "yfinance_kline_failed",
                f"Yahoo Finance K-line failed: {exc}",
                provider=self.name,
            ) from exc
        if frame is None or frame.empty:
            raise EquityDataError(
                "yfinance_kline_empty",
                "Yahoo Finance returned no K-line rows",
                provider=self.name,
            )
        bars: list[EquityBar] = []
        timezone_info = ZoneInfo(resolved.timezone)
        for index, row in frame.iterrows():
            try:
                timestamp = _index_timestamp(index, timezone_info)
                bars.append(
                    EquityBar(
                        timestamp_utc=timestamp,
                        open=float(row["Open"]),
                        high=float(row["High"]),
                        low=float(row["Low"]),
                        close=float(row["Close"]),
                        volume=float(row.get("Volume") or 0.0),
                        source=self.name,
                    )
                )
            except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
                logger.debug("YFinance 拉取失败（跳过该符号）")
                continue
        return normalize_bars(
            bars,
            limit=limit,
            before_time=before_time,
            after_time=after_time,
            source=self.name,
        )

    @staticmethod
    def _yfinance():
        try:
            import yfinance as yf
        except ImportError as exc:
            raise EquityDataError(
                "yfinance_missing",
                "yfinance is not installed",
                provider=YFinanceEquityProvider.name,
                retryable=False,
            ) from exc
        return yf


def _mapping_value(value: Any, key: str) -> Any:
    try:
        return value[key]
    except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
        logger.debug("属性提取失败（按 None 处理）")
        return getattr(value, key, None)


def _optional_number(value: Any) -> Optional[float]:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    return result if result == result else None


def _first_number(*values: Any) -> Optional[float]:
    for value in values:
        result = _optional_number(value)
        if result is not None:
            return result
    return None


def _index_timestamp(value: Any, market_timezone: ZoneInfo) -> int:
    if hasattr(value, "to_pydatetime"):
        value = value.to_pydatetime()
    if not isinstance(value, datetime):
        raise TypeError("Unsupported yfinance index")
    if value.tzinfo is None:
        value = value.replace(tzinfo=market_timezone)
    return int(value.astimezone(timezone.utc).timestamp())


def _estimate_days(*, interval: str, limit: int) -> int:
    count = max(1, int(limit))
    if interval == "1m":
        return min(7, max(2, count // 390 + 2))
    if interval in {"5m", "15m", "30m"}:
        return min(60, max(3, count // 50 + 3))
    if interval == "1h":
        return min(730, max(8, count // 7 + 8))
    if interval == "1wk":
        return min(3650, count * 7 + 30)
    return min(3650, count + 10)


def _normalize_timeframe(value: str) -> str:
    aliases = {
        "1d": "1D",
        "d": "1D",
        "day": "1D",
        "1w": "1W",
        "w": "1W",
        "week": "1W",
        "1h": "1H",
        "60m": "1H",
    }
    raw = (value or "1D").strip()
    return aliases.get(raw.lower(), raw)

