"""Optional AkShare provider for CN/HK minute and weekly fallback."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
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


class AkShareEquityProvider(EquityProvider):
    name = "akshare"
    markets = frozenset({"cn", "hk"})

    def get_quote(self, *, market: str, symbol: str) -> EquityQuote:
        raise EquityDataError(
            "akshare_quote_unsupported",
            "AkShare quote fallback is not enabled",
            provider=self.name,
            retryable=False,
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
        resolved = resolve_instrument(market, symbol)
        try:
            import akshare as ak
        except ImportError as exc:
            raise EquityDataError(
                "akshare_missing",
                "AkShare is not installed",
                provider=self.name,
                retryable=False,
            ) from exc

        end = (
            datetime.fromtimestamp(int(before_time), tz=ZoneInfo(resolved.timezone))
            if before_time
            else datetime.now(ZoneInfo(resolved.timezone))
        )
        start = end - timedelta(days=_lookback_days(normalized, limit))
        try:
            if normalized in {"1m", "5m", "15m", "30m", "1H"}:
                period = {"1m": "1", "5m": "5", "15m": "15", "30m": "30", "1H": "60"}[normalized]
                raw = (
                    ak.stock_hk_hist_min_em(
                        symbol=resolved.symbol.replace("HK", "").lstrip("0") or "0",
                        period=period,
                        adjust="qfq",
                        start_date=start.strftime("%Y-%m-%d %H:%M:%S"),
                        end_date=end.strftime("%Y-%m-%d %H:%M:%S"),
                    )
                    if resolved.market == "hk"
                    else ak.stock_zh_a_hist_min_em(
                        symbol=resolved.symbol,
                        period=period,
                        adjust="qfq",
                        start_date=start.strftime("%Y-%m-%d %H:%M:%S"),
                        end_date=end.strftime("%Y-%m-%d %H:%M:%S"),
                    )
                )
            elif normalized in {"1D", "1W"}:
                period = "daily" if normalized == "1D" else "weekly"
                raw = (
                    ak.stock_hk_hist(
                        symbol=resolved.symbol.replace("HK", "").lstrip("0") or "0",
                        period=period,
                        start_date=start.strftime("%Y%m%d"),
                        end_date=end.strftime("%Y%m%d"),
                        adjust="qfq",
                    )
                    if resolved.market == "hk"
                    else ak.stock_zh_a_hist(
                        symbol=resolved.symbol,
                        period=period,
                        start_date=start.strftime("%Y%m%d"),
                        end_date=end.strftime("%Y%m%d"),
                        adjust="qfq",
                    )
                )
            else:
                raise EquityDataError(
                    "akshare_timeframe_unsupported",
                    f"AkShare does not support timeframe {timeframe}",
                    provider=self.name,
                    retryable=False,
                )
        except EquityDataError:
            raise
        except Exception as exc:
            raise EquityDataError(
                "akshare_kline_failed",
                f"AkShare K-line failed: {exc}",
                provider=self.name,
            ) from exc
        bars = _bars_from_frame(raw, market=resolved.market)
        return normalize_bars(
            bars,
            limit=limit,
            before_time=before_time,
            after_time=after_time,
            source=self.name,
        )


def _bars_from_frame(frame: Any, *, market: str) -> list[EquityBar]:
    if frame is None or getattr(frame, "empty", True):
        return []
    columns = {str(column): column for column in frame.columns}

    def pick(*names: str) -> str:
        for name in names:
            if name in columns:
                return columns[name]
        raise KeyError(names[0])

    time_column = pick("时间", "日期", "date", "datetime")
    open_column = pick("开盘", "open")
    close_column = pick("收盘", "close")
    high_column = pick("最高", "high")
    low_column = pick("最低", "low")
    volume_column = pick("成交量", "volume")
    amount_column = next(
        (columns[name] for name in ("成交额", "amount") if name in columns),
        None,
    )
    timezone_info = ZoneInfo("Asia/Shanghai" if market == "cn" else "Asia/Hong_Kong")
    output: list[EquityBar] = []
    for _, row in frame.iterrows():
        try:
            raw_time = row[time_column]
            if hasattr(raw_time, "to_pydatetime"):
                parsed_time = raw_time.to_pydatetime()
            elif isinstance(raw_time, datetime):
                parsed_time = raw_time
            else:
                parsed_time = datetime.fromisoformat(str(raw_time))
            if parsed_time.tzinfo is None:
                parsed_time = parsed_time.replace(tzinfo=timezone_info)
            volume = float(row[volume_column]) * (100 if market == "cn" else 1)
            amount = (
                float(row[amount_column])
                if amount_column is not None and row[amount_column] not in (None, "")
                else None
            )
            output.append(
                EquityBar(
                    timestamp_utc=int(parsed_time.timestamp()),
                    open=float(row[open_column]),
                    high=float(row[high_column]),
                    low=float(row[low_column]),
                    close=float(row[close_column]),
                    volume=volume,
                    amount=amount,
                    source=AkShareEquityProvider.name,
                )
            )
        except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第四批）
            logger.debug("AkShare 拉取失败（尝试下一 provider）")
            continue
    return output


def _lookback_days(timeframe: str, limit: int) -> int:
    if timeframe in {"1m", "5m", "15m", "30m", "1H"}:
        return 30
    if timeframe == "1W":
        return min(3650, max(30, int(limit) * 7 + 30))
    return min(3650, max(30, int(limit) + 30))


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

