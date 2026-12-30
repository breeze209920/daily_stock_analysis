# -*- coding: utf-8 -*-
"""模拟交易的行情取数封装：实时报价 + 日线，统一成内部结构。

数据源统一走 ``data_provider.base.DataFetcherManager``（与全站同一套多源兜底链路），
不在此重复实现取数逻辑；本模块只做「字段归一化 + 失败降级」。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Optional
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

_DAILY_COLUMNS = ("date", "open", "high", "low", "close", "volume")


def _value(source: Any, name: str, default: Any = None) -> Any:
    if source is None:
        return default
    if isinstance(source, dict):
        return source.get(name, default)
    return getattr(source, name, default)


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    if result != result:  # NaN
        return default
    return result


def _provider_market_date(value: Any, market: str) -> Optional[str]:
    """Convert provider timestamps to a market-local date when possible."""
    token = str(value or "").strip()
    if not token:
        return None
    try:
        moment = datetime.fromisoformat(token.replace("Z", "+00:00"))
    except ValueError:
        return token[:10] if len(token) >= 10 else None
    try:
        from src.core.trading_calendar import MARKET_TIMEZONE

        timezone = MARKET_TIMEZONE.get(market)
        if moment.tzinfo is not None and timezone:
            moment = moment.astimezone(ZoneInfo(timezone))
    except Exception:  # noqa: BLE001 - timestamp remains a diagnostic field
        pass
    return moment.date().isoformat()


def resolve_market(symbol: str) -> str:
    """本模块当前只覆盖 A 股；预留市场解析入口，便于后续扩展港/美。"""
    _ = symbol
    return "cn"


@dataclass(frozen=True)
class SimQuote:
    """归一化后的实时报价。"""

    symbol: str
    name: str
    price: float
    prev_close: float
    open_price: float
    high: float
    low: float
    volume: float
    pct_chg: float
    source: str = "realtime"
    fetched_at: Optional[str] = None
    provider_timestamp: Optional[str] = None
    is_stale: Optional[bool] = None

    @property
    def is_valid(self) -> bool:
        return self.price > 0 and not bool(self.is_stale)


def fetch_quote(symbol: str) -> Optional[SimQuote]:
    """取实时报价；取不到返回 ``None``（调用方需降级到日线收盘价）。"""
    code = str(symbol or "").strip()
    if not code:
        return None
    try:
        from data_provider.base import DataFetcherManager

        raw = DataFetcherManager().get_realtime_quote(
            code, force_refresh=True, return_on_first=True
        )
    except Exception as exc:  # noqa: BLE001 - 实时行情失败不应中断下单链路
        logger.warning("[sim_trading] %s 实时行情获取失败: %s", code, exc)
        return None
    if raw is None:
        return None

    price = _as_float(_value(raw, "price"))
    prev_close = _as_float(_value(raw, "pre_close"))
    if price <= 0:
        return None
    pct_chg = _value(raw, "change_pct")
    if pct_chg is None and prev_close > 0:
        pct_chg = (price / prev_close - 1) * 100
    raw_source = _value(raw, "source", "realtime")
    source = str(getattr(raw_source, "value", raw_source) or "realtime")
    return SimQuote(
        symbol=code,
        name=str(_value(raw, "name", "") or ""),
        price=price,
        prev_close=prev_close,
        open_price=_as_float(_value(raw, "open_price"), price) or price,
        high=_as_float(_value(raw, "high"), price) or price,
        low=_as_float(_value(raw, "low"), price) or price,
        volume=_as_float(_value(raw, "volume")),
        pct_chg=_as_float(pct_chg),
        source=source,
        fetched_at=_value(raw, "fetched_at"),
        provider_timestamp=_value(raw, "provider_timestamp"),
        is_stale=_value(raw, "is_stale"),
    )


def fetch_daily_frame(symbol: str, *, days: int = 120) -> pd.DataFrame:
    """取日线并归一化为 ``date/open/high/low/close/volume`` 列；失败返回空表。"""
    code = str(symbol or "").strip()
    if not code:
        return pd.DataFrame(columns=list(_DAILY_COLUMNS))
    try:
        from data_provider.base import DataFetcherManager

        frame, _source = DataFetcherManager().get_daily_data(code, days=int(days))
    except Exception as exc:  # noqa: BLE001
        logger.warning("[sim_trading] %s 日线获取失败: %s", code, exc)
        return pd.DataFrame(columns=list(_DAILY_COLUMNS))
    return normalize_daily_frame(frame)


def normalize_daily_frame(frame: Any) -> pd.DataFrame:
    """把上游 DataFrame 归一化为固定列，并按日期升序排列。

    OHLC 非法行不参与预测或历史展示。这里不做 ``high=max(...)`` 一类静默修补：
    修补后的价格已经不再是数据源真实值，会污染后续预测与回放归因。
    """
    if frame is None or not isinstance(frame, pd.DataFrame) or frame.empty:
        return pd.DataFrame(columns=list(_DAILY_COLUMNS))

    working = frame.copy()
    date_column = next(
        (c for c in ("date", "trade_date", "timestamps", "index") if c in working.columns),
        None,
    )
    if date_column is None:
        working = working.reset_index()
        date_column = next(
            (c for c in ("date", "trade_date", "timestamps", "index") if c in working.columns),
            None,
        )
    if date_column is None:
        return pd.DataFrame(columns=list(_DAILY_COLUMNS))

    volume_column = "volume" if "volume" in working.columns else "vol"
    normalized = pd.DataFrame(
        {
            "date": pd.to_datetime(working[date_column], errors="coerce"),
            "open": pd.to_numeric(working.get("open"), errors="coerce"),
            "high": pd.to_numeric(working.get("high"), errors="coerce"),
            "low": pd.to_numeric(working.get("low"), errors="coerce"),
            "close": pd.to_numeric(working.get("close"), errors="coerce"),
            "volume": pd.to_numeric(working.get(volume_column), errors="coerce"),
        }
    )
    price_columns = ["open", "high", "low", "close"]
    normalized = normalized.dropna(subset=["date", *price_columns])
    prices = normalized[price_columns]
    # 非有限值（inf）在 ``> 0`` 判断里为真，必须显式用 isfinite 拦截，否则会污染预测与回放。
    normalized = normalized[np.isfinite(prices).all(axis=1) & (prices > 0).all(axis=1)]
    normalized = normalized[
        (normalized["high"] >= normalized[["open", "close"]].max(axis=1))
        & (normalized["low"] <= normalized[["open", "close"]].min(axis=1))
        & (normalized["high"] >= normalized["low"])
    ]
    normalized["volume"] = normalized["volume"].fillna(0.0)
    normalized = normalized.sort_values("date").drop_duplicates("date", keep="last")
    return normalized.reset_index(drop=True)


def market_session_state(market: str = "cn") -> dict[str, Any]:
    """Return the market-local execution window without guessing from server UTC."""
    try:
        from src.core.trading_calendar import get_market_now, infer_market_phase

        now = get_market_now(market)
        phase = infer_market_phase(market, now)
        token = str(getattr(phase, "value", phase) or "").strip().lower()
        return {
            "trade_date": now.date().isoformat(),
            "market_phase": token or "unknown",
            "market_open": token == "intraday",
        }
    except Exception as exc:  # noqa: BLE001 - callers may explicitly choose fail-closed
        logger.warning("[sim_trading] market phase unavailable: %s", exc)
        return {
            "trade_date": "",
            "market_phase": "unknown",
            "market_open": False,
        }


def fetch_reference_bar(symbol: str) -> dict[str, Any]:
    """取「最新一根 bar」的参考字段，供涨跌停/停牌判定使用。

    优先用实时报价（当日 bar），取不到时回退到日线最后一根。
    """
    quote = fetch_quote(symbol)
    if quote is not None and quote.is_valid:
        session = market_session_state(resolve_market(symbol))
        provider_day = _provider_market_date(
            quote.provider_timestamp, resolve_market(symbol)
        )
        timestamp_stale = bool(
            provider_day
            and session.get("trade_date")
            and provider_day != session.get("trade_date")
        )
        return {
            "price": quote.price,
            "prev_close": quote.prev_close,
            "high": quote.high,
            "low": quote.low,
            "volume": quote.volume,
            "source": "realtime",
            "provider_source": quote.source,
            "bar_date": session.get("trade_date"),
            "market_phase": session.get("market_phase"),
            "market_open": session.get("market_open"),
            "is_stale": bool(quote.is_stale or timestamp_stale),
            "fetched_at": quote.fetched_at,
            "provider_timestamp": quote.provider_timestamp,
        }

    frame = fetch_daily_frame(symbol, days=10)
    if frame.empty:
        return {
            "price": 0.0,
            "prev_close": 0.0,
            "high": 0.0,
            "low": 0.0,
            "volume": 0.0,
            "source": "unavailable",
            "bar_date": "",
            "market_phase": "unknown",
            "market_open": False,
        }
    last = frame.iloc[-1]
    prev_close = float(frame.iloc[-2]["close"]) if len(frame) >= 2 else 0.0
    session = market_session_state(resolve_market(symbol))
    return {
        "price": float(last["close"]),
        "prev_close": prev_close,
        "high": float(last["high"]),
        "low": float(last["low"]),
        "volume": float(last["volume"]),
        "source": "daily",
        "provider_source": "daily",
        "bar_date": str(pd.Timestamp(last["date"]).date()),
        "market_phase": session.get("market_phase"),
        "market_open": session.get("market_open"),
        "is_stale": True,
    }


def resolve_name(symbol: str) -> str:
    """尽力取标的中文名；取不到时返回代码本身。"""
    quote = fetch_quote(symbol)
    if quote is not None and quote.name:
        return quote.name
    return str(symbol or "").strip()
