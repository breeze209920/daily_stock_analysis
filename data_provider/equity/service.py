"""Market-aware equity quote and K-line service with provider fallback."""

from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timezone
from typing import Iterable, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import select

from data_provider.base import DataFetcherManager, summarize_exception
from data_provider.equity.akshare_provider import AkShareEquityProvider
from data_provider.equity.base import (
    EquityBar,
    EquityDataError,
    EquityProvider,
    EquityQuote,
)
from data_provider.equity.nasdaq import NasdaqEquityProvider
from data_provider.equity.tencent import TencentEquityProvider
from data_provider.equity.twelve_data import TwelveDataEquityProvider
from data_provider.equity.yfinance_provider import YFinanceEquityProvider
from src.stock_platform.database import StockPlatformDatabase
from src.stock_platform.instruments import InstrumentService, resolve_instrument
from src.stock_platform.models import (
    MarketBarRecord,
    QuoteSnapshotRecord,
    utcnow_naive,
)

logger = logging.getLogger(__name__)

DEFAULT_CACHE_TTL = {
    "1m": 3.0,
    "5m": 5.0,
    "15m": 10.0,
    "30m": 15.0,
    "1H": 30.0,
    "1D": 60.0,
    "1W": 300.0,
}

# 实时报价缓存时长：只用于吸收同一标的的连续打开/重复请求，
# 不足以影响盘中决策（3 秒内多次读取返回同一快照）。
DEFAULT_QUOTE_TTL = 3.0


class EquityMarketDataService:
    def __init__(
        self,
        *,
        database: Optional[StockPlatformDatabase] = None,
        providers: Optional[Iterable[EquityProvider]] = None,
    ):
        self.db = database or StockPlatformDatabase.get_instance()
        self.instruments = InstrumentService(self.db)
        self.providers = list(providers or default_equity_providers())
        self._cache: dict[tuple, tuple[float, object]] = {}
        self._cache_lock = threading.RLock()

    def get_quote(
        self,
        *,
        market: str,
        symbol: str,
        persist: bool = True,
    ) -> EquityQuote:
        resolved = resolve_instrument(market, symbol)
        cache_key = ("quote", resolved.market, resolved.symbol)
        cached = self._cache_get(cache_key)
        if cached is not None:
            return cached
        quote = self._fallback(
            market=resolved.market,
            symbol=resolved.symbol,
            timeframe="",
            operation="quote",
            call=lambda provider: provider.get_quote(
                market=resolved.market,
                symbol=resolved.symbol,
            ),
            persist=persist,
        )
        self._cache_set(cache_key, quote, ttl=DEFAULT_QUOTE_TTL)
        return quote

    def get_klines(
        self,
        *,
        market: str,
        symbol: str,
        timeframe: str,
        limit: int = 300,
        before_time: Optional[int] = None,
        after_time: Optional[int] = None,
        persist: bool = True,
    ) -> list[EquityBar]:
        resolved = resolve_instrument(market, symbol)
        normalized_timeframe = normalize_timeframe(timeframe)
        bounded_limit = max(1, min(int(limit), 5000))
        cache_key = (
            resolved.market,
            resolved.symbol,
            normalized_timeframe,
            bounded_limit,
            int(before_time or 0),
            int(after_time or 0),
        )
        cached = self._cache_get(cache_key)
        if cached is not None:
            return list(cached)

        bars = self._fallback(
            market=resolved.market,
            symbol=resolved.symbol,
            timeframe=normalized_timeframe,
            operation="kline",
            call=lambda provider: provider.get_klines(
                market=resolved.market,
                symbol=resolved.symbol,
                timeframe=normalized_timeframe,
                limit=bounded_limit,
                before_time=before_time,
                after_time=after_time,
            ),
            persist=persist,
        )
        self._cache_set(
            cache_key,
            bars,
            ttl=DEFAULT_CACHE_TTL.get(normalized_timeframe, 30.0),
        )
        return bars

    def get_stored_bars(
        self,
        *,
        market: str,
        symbol: str,
        timeframe: str,
        limit: int = 300,
        before_time: Optional[int] = None,
        after_time: Optional[int] = None,
    ) -> list[MarketBarRecord]:
        instrument = self.instruments.ensure_instrument(market=market, symbol=symbol)
        normalized_timeframe = normalize_timeframe(timeframe)
        bounded_limit = max(1, min(int(limit), 5000))
        with self.db.session() as session:
            statement = select(MarketBarRecord).where(
                MarketBarRecord.instrument_id == instrument.id,
                MarketBarRecord.timeframe == normalized_timeframe,
            )
            if before_time is not None:
                statement = statement.where(MarketBarRecord.timestamp_utc < int(before_time))
            if after_time is not None:
                statement = statement.where(MarketBarRecord.timestamp_utc >= int(after_time))
            statement = statement.order_by(
                MarketBarRecord.timestamp_utc.desc()
            ).limit(bounded_limit)
            rows = list(session.scalars(statement).all())
        rows.reverse()
        return rows

    def _fallback(
        self,
        *,
        market: str,
        symbol: str,
        timeframe: str,
        operation: str,
        call,
        persist: bool,
    ):
        failures: list[str] = []
        for provider in self.providers:
            if market not in provider.markets:
                continue
            if getattr(provider, "enabled", True) is False:
                continue
            # 与主取数链（DataFetcherManager）共用同一套「按源节流 / 熔断 / WAF 冷却」原语：
            # 这条链打的是同一批上游（腾讯 / 东财 / Yahoo），此前完全不受限速与熔断约束，
            # 是全站出站 QPS 翻倍、进而触发上游 WAF 的结构性来源。
            if not DataFetcherManager._is_daily_source_available(provider, market):
                failures.append(f"{provider.name}:CircuitOpen")
                continue
            try:
                DataFetcherManager._throttle_daily_source(provider, market)
                value = call(provider)
                if value is None or (isinstance(value, list) and not value):
                    raise EquityDataError(
                        f"{provider.name}_{operation}_empty",
                        f"{provider.name} returned no data",
                        provider=provider.name,
                    )
                if persist:
                    self._persist(
                        value,
                        market=market,
                        symbol=symbol,
                        timeframe=timeframe,
                    )
                DataFetcherManager._record_daily_source_success(provider, market)
                DataFetcherManager._clear_waf_cooldown(provider, market)
                return value
            except EquityDataError as exc:
                failures.append(f"{provider.name}:{exc.code}")
                self._note_provider_failure(provider, market, symbol, exc)
                logger.warning(
                    "Equity provider failed market=%s operation=%s provider=%s code=%s",
                    market,
                    operation,
                    provider.name,
                    exc.code,
                )
            except Exception as exc:  # noqa: BLE001 - 错误已聚合上报（审计 H3 第四批）
                failures.append(f"{provider.name}:{type(exc).__name__}")
                self._note_provider_failure(provider, market, symbol, exc)
                logger.warning(
                    "Equity provider failed market=%s operation=%s provider=%s: %s",
                    market,
                    operation,
                    provider.name,
                    exc,
                )
        raise EquityDataError(
            "equity_all_providers_failed",
            f"All equity providers failed: {', '.join(failures) or 'no provider'}",
            retryable=True,
        )

    @staticmethod
    def _note_provider_failure(provider, market: str, symbol: str, exc: Exception) -> None:
        """把本链的失败并入与主链同一套熔断 / WAF 冷却状态（WAF 不计熔断）。"""
        error_type, error_reason = summarize_exception(exc)
        DataFetcherManager.note_daily_source_failure(
            provider,
            market,
            symbol,
            error_type=error_type,
            error_reason=error_reason,
        )

    def _persist(
        self,
        value,
        *,
        market: str,
        symbol: str,
        timeframe: str,
    ) -> None:
        if isinstance(value, EquityQuote):
            self._persist_quote(value)
        elif isinstance(value, list):
            self._persist_bars_with_timeframe(
                market=market,
                symbol=symbol,
                timeframe=timeframe,
                bars=value,
            )

    def _persist_quote(self, quote: EquityQuote) -> None:
        instrument = self.instruments.ensure_instrument(
            market=quote.market,
            symbol=quote.symbol,
        )
        with self.db.transaction(immediate=True) as session:
            session.add(
                QuoteSnapshotRecord(
                    instrument_id=instrument.id,
                    source=quote.source,
                    price=quote.price,
                    open=quote.open,
                    high=quote.high,
                    low=quote.low,
                    previous_close=quote.previous_close,
                    change=quote.change,
                    change_percent=quote.change_percent,
                    volume=quote.volume,
                    amount=quote.amount,
                    currency=quote.currency,
                    provider_timestamp=(
                        quote.provider_timestamp.astimezone(timezone.utc).replace(tzinfo=None)
                        if quote.provider_timestamp
                        else None
                    ),
                    fetched_at=utcnow_naive(),
                    raw_json=json.dumps(quote.raw or {}, ensure_ascii=False, sort_keys=True),
                )
            )

    def _persist_bars_with_timeframe(
        self,
        *,
        market: str,
        symbol: str,
        timeframe: str,
        bars: list[EquityBar],
    ) -> None:
        if not bars:
            return
        resolved = resolve_instrument(market, symbol)
        instrument = self.instruments.ensure_instrument(
            market=resolved.market,
            symbol=resolved.symbol,
        )
        timezone_info = ZoneInfo(resolved.timezone)
        with self.db.transaction(immediate=True) as session:
            for bar in bars:
                trade_date = datetime.fromtimestamp(
                    int(bar.timestamp_utc),
                    tz=timezone.utc,
                ).astimezone(timezone_info).date()
                existing = session.scalar(
                    select(MarketBarRecord).where(
                        MarketBarRecord.instrument_id == instrument.id,
                        MarketBarRecord.timeframe == timeframe,
                        MarketBarRecord.timestamp_utc == int(bar.timestamp_utc),
                        MarketBarRecord.source == bar.source,
                    )
                )
                if existing is None:
                    session.add(
                        MarketBarRecord(
                            instrument_id=instrument.id,
                            timeframe=timeframe,
                            timestamp_utc=int(bar.timestamp_utc),
                            trade_date=trade_date,
                            open=bar.open,
                            high=bar.high,
                            low=bar.low,
                            close=bar.close,
                            volume=bar.volume,
                            amount=bar.amount,
                            source=bar.source,
                            fetched_at=utcnow_naive(),
                        )
                    )
                else:
                    existing.open = bar.open
                    existing.high = bar.high
                    existing.low = bar.low
                    existing.close = bar.close
                    existing.volume = bar.volume
                    existing.amount = bar.amount
                    existing.trade_date = trade_date
                    existing.fetched_at = utcnow_naive()

    def _cache_get(self, key: tuple):
        with self._cache_lock:
            cached = self._cache.get(key)
            if cached is None:
                return None
            expires_at, value = cached
            if expires_at <= time.monotonic():
                self._cache.pop(key, None)
                return None
            return value

    def _cache_set(self, key: tuple, value, *, ttl: float) -> None:
        with self._cache_lock:
            self._cache[key] = (time.monotonic() + max(0.1, ttl), value)


def default_equity_providers() -> list[EquityProvider]:
    return [
        TwelveDataEquityProvider(),
        TencentEquityProvider(),
        YFinanceEquityProvider(),
        NasdaqEquityProvider(),
        AkShareEquityProvider(),
    ]


def normalize_timeframe(value: str) -> str:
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


_SERVICE_LOCK = threading.Lock()
_SERVICE: Optional[EquityMarketDataService] = None


def get_equity_market_data_service() -> EquityMarketDataService:
    global _SERVICE
    if _SERVICE is None:
        with _SERVICE_LOCK:
            if _SERVICE is None:
                _SERVICE = EquityMarketDataService()
    return _SERVICE
