# -*- coding: utf-8 -*-
"""Shared live/daily market-data fallback for stock analysis and market review."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, time
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

import pandas as pd

from src.services.daily_bar_store import BASE_DAILY_COLUMNS, parse_daily_date

logger = logging.getLogger(__name__)


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    return number if pd.notna(number) else default


def _infer_market(code: str) -> str:
    normalized = (code or "").strip().upper()
    if normalized.endswith(".HK") or normalized.startswith("HK"):
        return "hk"
    if normalized.endswith((".US", ".NASDAQ", ".NYSE")):
        return "us"
    if normalized.isalpha():
        return "us"
    return "cn"


def _is_live_session(market: str, now: Optional[datetime] = None) -> bool:
    if market not in {"cn", "hk"}:
        return False
    zone = ZoneInfo("Asia/Shanghai")
    current = now or datetime.now(zone)
    if current.tzinfo is None:
        current = current.replace(tzinfo=zone)
    else:
        current = current.astimezone(zone)
    try:
        from src.core.trading_calendar import is_market_open

        if not is_market_open(market, current.date()):
            return False
    except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        logger.debug("交易日判定失败（按 False 处理）")
        if current.weekday() >= 5:
            return False
    close_time = time(16, 10) if market == "hk" else time(15, 5)
    return time(9, 30) <= current.time() <= close_time


def _quote_value(quote: Any, name: str, default: Any = None) -> Any:
    if quote is None:
        return default
    if isinstance(quote, dict):
        return quote.get(name, default)
    return getattr(quote, name, default)


def realtime_bar_from_quote(quote: Any, *, now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """Convert a realtime quote into one daily-bar shaped record, without session gating.

    ``quote_to_realtime_bar`` 会按交易时段门控（收盘后 / 非交易日直接返回 ``None``）；
    K 线与主力吸筹只需要「行情有效即覆盖当日」，因此把构造逻辑拆出来共用。
    字段兼容 ``open``/``open_price`` 与 ``prev_close``/``pre_close`` 两套命名。
    """
    price = _safe_float(_quote_value(quote, "price"))
    if price <= 0:
        return None

    trade_day = parse_daily_date(_quote_value(quote, "trade_date"))
    if trade_day is None:
        trade_day = (now or datetime.now(ZoneInfo("Asia/Shanghai"))).date()

    pre_close = _quote_value(quote, "pre_close")
    if pre_close is None:
        pre_close = _quote_value(quote, "prev_close")
    pre_close = _safe_float(pre_close)
    raw_change_pct = _quote_value(quote, "change_pct")
    if raw_change_pct is None and pre_close > 0:
        raw_change_pct = (price / pre_close - 1) * 100
    # NaN 与缺失统一按「涨跌幅未知」处理，避免把缺失写成 0%
    pct_chg: Optional[float] = None
    if raw_change_pct is not None and raw_change_pct == raw_change_pct:
        pct_chg = _safe_float(raw_change_pct)

    open_price = _quote_value(quote, "open")
    if open_price is None:
        open_price = _quote_value(quote, "open_price")
    open_price = _safe_float(open_price, price) or price
    high = _safe_float(_quote_value(quote, "high"), price) or price
    low = _safe_float(_quote_value(quote, "low"), price) or price
    volume = _safe_float(_quote_value(quote, "volume"))

    return {
        "date": trade_day,
        "trade_date": trade_day.strftime("%Y%m%d"),
        "open": open_price,
        "high": high,
        "low": low,
        "close": price,
        "volume": volume,
        "vol": volume,
        "amount": _safe_float(_quote_value(quote, "amount")),
        "pct_chg": pct_chg,
        "turnover_rate": _quote_value(quote, "turnover_rate"),
        "volume_ratio": _quote_value(quote, "volume_ratio"),
        "data_origin": "realtime",
    }


def quote_to_realtime_bar(
    quote: Any,
    *,
    market: str,
    now: Optional[datetime] = None,
) -> Optional[Dict[str, Any]]:
    """Convert a valid realtime quote into one daily-bar shaped record."""
    if quote is None or not _is_live_session(market, now=now):
        return None
    current = now or datetime.now(ZoneInfo("Asia/Shanghai"))
    bar = realtime_bar_from_quote(quote, now=current)
    if bar is None:
        return None
    # 交易时段内的行情固定落在当前交易日，不采用行情自带的 trade_date
    bar["date"] = current.date()
    bar["trade_date"] = bar["date"].strftime("%Y%m%d")
    bar["pct_chg"] = _safe_float(bar["pct_chg"])
    return bar


def realtime_bar_patch(
    bar: Dict[str, Any],
    *,
    previous_high: Any = None,
    previous_low: Any = None,
) -> Dict[str, Any]:
    """返回用实时行情覆盖当日那根日线时应写入的字段。

    只改收盘 / 最高 / 最低 / 量额 / 涨跌幅，不动开盘价与历史；
    高低取当日极值，避免盘中行情只覆盖部分时段时把高点改低。
    """
    patch: Dict[str, Any] = {"close": bar["close"]}
    high = bar.get("high")
    if high is not None:
        previous = _safe_float(previous_high, high) or high
        patch["high"] = max(previous, high)
    low = bar.get("low")
    if low is not None:
        previous = _safe_float(previous_low, low) or low
        patch["low"] = min(previous, low)
    for field in ("volume", "amount"):
        if bar.get(field):
            patch[field] = bar[field]
    if bar.get("pct_chg") is not None:
        patch["pct_chg"] = bar["pct_chg"]
    return patch


def merge_realtime_bar(
    bars: List[Dict[str, Any]],
    bar: Dict[str, Any],
    *,
    append_missing: bool = True,
) -> bool:
    """把一根实时行情日线并入按日期升序的日线列表（就地修改），返回是否命中。

    同一交易日只覆盖收盘 / 高低极值 / 量额 / 涨跌幅；``append_missing`` 为 True 时，
    行情交易日比最后一根更晚则追加一根新日线，否则保持原样。
    """
    if not bars:
        return False
    last = bars[-1]
    last_day = parse_daily_date(last.get("date"))
    bar_day = parse_daily_date(bar.get("date"))
    if last_day is None or bar_day is None or bar_day < last_day:
        return False
    if bar_day == last_day:
        last.update(
            realtime_bar_patch(bar, previous_high=last.get("high"), previous_low=last.get("low"))
        )
        return True
    if not append_missing:
        return False
    appended = {column: bar.get(column) for column in BASE_DAILY_COLUMNS}
    appended["date"] = bar_day.strftime("%Y-%m-%d")
    bars.append(appended)
    return True


def merge_realtime_quote_into_frame(
    df: pd.DataFrame,
    quote: Any,
    *,
    code: str,
    now: Optional[datetime] = None,
) -> tuple[pd.DataFrame, bool]:
    """Append or replace today's bar with a live quote during the trading session."""
    market = _infer_market(code)
    bar = quote_to_realtime_bar(quote, market=market, now=now)
    if bar is None:
        return df, False
    if df is None or df.empty:
        return pd.DataFrame([bar]), True

    frame = df.copy()
    date_column: Optional[str] = None
    for candidate in ("date", "trade_date", "timestamps"):
        if candidate in frame.columns:
            date_column = candidate
            break
    if date_column is None:
        frame = frame.reset_index()
        for candidate in ("date", "index", "timestamps"):
            if candidate in frame.columns:
                date_column = candidate
                break
    if date_column is None:
        return frame, False

    parsed_dates = pd.to_datetime(frame[date_column], errors="coerce").dt.date
    frame[date_column] = parsed_dates.astype(object)
    same_day = parsed_dates == bar["date"]
    if same_day.any():
        frame.loc[same_day, list(bar.keys())] = list(bar.values())
    else:
        frame = pd.concat([frame, pd.DataFrame([bar])], ignore_index=True)
        parsed_dates = pd.to_datetime(frame[date_column], errors="coerce").dt.date
    frame = frame.assign(__sort_date=parsed_dates).sort_values("__sort_date").drop(
        columns="__sort_date"
    )
    return frame.reset_index(drop=True), True


def frame_to_daily_records(df: pd.DataFrame, limit: int = 120) -> List[Dict[str, Any]]:
    """Normalize a provider frame into the record shape consumed by the graph."""
    if df is None or df.empty:
        return []
    frame = df.copy()
    if "date" not in frame.columns and "trade_date" not in frame.columns:
        frame = frame.reset_index()
    date_column = next(
        (column for column in ("date", "trade_date", "timestamps", "index") if column in frame.columns),
        None,
    )
    if date_column is None:
        return []

    records: List[Dict[str, Any]] = []
    for _, row in frame.tail(max(1, int(limit))).iterrows():
        parsed = pd.to_datetime(row.get(date_column), errors="coerce")
        if pd.isna(parsed):
            continue
        trade_day = parsed.date()
        close = _safe_float(row.get("close"))
        if close <= 0:
            continue
        volume = _safe_float(row.get("volume", row.get("vol")))
        records.append({
            "trade_date": trade_day.strftime("%Y%m%d"),
            "date": trade_day.isoformat(),
            "open": _safe_float(row.get("open"), close),
            "high": _safe_float(row.get("high"), close),
            "low": _safe_float(row.get("low"), close),
            "close": close,
            "volume": volume,
            "vol": volume,
            "amount": _safe_float(row.get("amount")),
            "pct_chg": _safe_float(row.get("pct_chg")),
            "turnover_rate": row.get("turnover_rate"),
            "volume_ratio": row.get("volume_ratio"),
            "data_origin": row.get("data_origin", "daily"),
        })
    records.sort(key=lambda item: item["trade_date"], reverse=True)
    return records


def merge_realtime_quote_into_records(
    records: List[Dict[str, Any]],
    quote: Any,
    *,
    code: str,
    now: Optional[datetime] = None,
) -> tuple[List[Dict[str, Any]], bool]:
    """Merge a live bar into Mongo/provider records sorted newest first."""
    market = _infer_market(code)
    bar = quote_to_realtime_bar(quote, market=market, now=now)
    if bar is None:
        return records, False
    normalized = list(records or [])
    for index, item in enumerate(normalized):
        raw_date = str(item.get("trade_date") or item.get("date") or "")
        if raw_date.replace("-", "")[:8] == bar["trade_date"]:
            normalized[index] = {**item, **bar}
            break
    else:
        normalized.append(bar)
    normalized.sort(
        key=lambda item: str(item.get("trade_date") or item.get("date") or ""),
        reverse=True,
    )
    return normalized, True


@dataclass
class StockMarketSnapshot:
    code: str
    daily_source: str
    daily_frame: pd.DataFrame
    quote: Any = None
    realtime_injected: bool = False

    @property
    def stock_basic(self) -> Dict[str, Any]:
        quote = self.quote
        if quote is None:
            return {}
        name = _quote_value(quote, "name", "")
        return {
            "ts_code": self.code,
            "name": name or self.code,
            "pe": _quote_value(quote, "pe_ratio"),
            "pb": _quote_value(quote, "pb_ratio"),
            "total_mv": _quote_value(quote, "total_mv"),
            "circ_mv": _quote_value(quote, "circ_mv"),
            "turnover_rate": _quote_value(quote, "turnover_rate"),
            "volume_ratio": _quote_value(quote, "volume_ratio"),
        }


class StockMarketDataService:
    """Fetch provider data without depending on the optional Mongo snapshot store."""

    def fetch_snapshot(
        self,
        code: str,
        *,
        days: int = 120,
        include_realtime: bool = True,
        now: Optional[datetime] = None,
    ) -> StockMarketSnapshot:
        from data_provider.base import DataFetcherManager

        manager = DataFetcherManager()
        try:
            frame, source = manager.get_daily_data(code, days=days)
        except Exception as first_error:  # noqa: BLE001 - bulk breaker retry below
            try:
                frame, source = manager.get_daily_data(
                    code,
                    days=max(int(days), 90),
                    bulk_mode=True,
                )
                logger.warning(
                    "[StockMarketData] %s 常规日线链路失败，批量熔断通道恢复成功",
                    code,
                )
            except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                raise first_error
        quote = None
        injected = False
        if include_realtime:
            try:
                quote = manager.get_realtime_quote(
                    code,
                    force_refresh=True,
                    return_on_first=True,
                )
                frame, injected = merge_realtime_quote_into_frame(
                    frame,
                    quote,
                    code=code,
                    now=now,
                )
            except Exception as exc:  # noqa: BLE001 - daily data remains usable
                logger.warning("[StockMarketData] %s 实时行情补充失败: %s", code, exc)
        return StockMarketSnapshot(
            code=code,
            daily_source=source,
            daily_frame=frame,
            quote=quote,
            realtime_injected=injected,
        )

    def fetch_realtime_quote(self, code: str) -> Any:
        from data_provider.base import DataFetcherManager

        return DataFetcherManager().get_realtime_quote(
            code,
            force_refresh=True,
            return_on_first=True,
        )
