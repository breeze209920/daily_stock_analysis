"""Canonical instrument identity and provider symbol resolution."""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from typing import Any, Optional

from sqlalchemy import or_, select

from src.stock_platform.constants import SUPPORTED_MARKETS
from src.stock_platform.database import StockPlatformDatabase
from src.stock_platform.models import (
    InstrumentAlias,
    InstrumentProviderSymbol,
    InstrumentRecord,
)

logger = logging.getLogger(__name__)

_US_TICKER_RE = re.compile(r"^[A-Z][A-Z0-9.$-]{0,24}$")


@dataclass(frozen=True)
class ResolvedInstrument:
    market: str
    exchange: str
    symbol: str
    provider_symbols: dict[str, str]
    currency: str
    timezone: str


class InstrumentResolverError(ValueError):
    pass


def normalize_market(market: str) -> str:
    raw = (market or "").strip().lower().replace("stock", "")
    aliases = {
        "a": "cn",
        "ashare": "cn",
        "a_share": "cn",
        "cn": "cn",
        "china": "cn",
        "在岸": "cn",
        "hk": "hk",
        "hshare": "hk",
        "h_share": "hk",
        "hongkong": "hk",
        "港股": "hk",
        "us": "us",
        "usa": "us",
        "美股": "us",
        # 北交所不是独立 market：平台口径把三市统一归入 cn，交易所维度由 exchange="BSE"
        # 承载（见 _resolve_cn）。接受 BSE/BJ 别名，避免上游直接透传索引里的 market="BSE"
        # 时抛 Unsupported instrument market 被静默丢弃。
        "bse": "cn",
        "bj": "cn",
        "北交所": "cn",
    }
    normalized = aliases.get(raw, raw)
    if normalized not in SUPPORTED_MARKETS:
        raise InstrumentResolverError(f"Unsupported instrument market: {market}")
    return normalized


def resolve_instrument(market: str, symbol: str) -> ResolvedInstrument:
    market_key = normalize_market(market)
    raw = (symbol or "").strip().upper()
    if not raw:
        raise InstrumentResolverError("Instrument symbol is required")

    if market_key == "cn":
        return _resolve_cn(raw)
    if market_key == "hk":
        return _resolve_hk(raw)
    return _resolve_us(raw)


def _resolve_cn(raw: str) -> ResolvedInstrument:
    value = raw
    if "." in value:
        prefix, suffix = value.rsplit(".", 1)
        if suffix in {"SH", "SSE"}:
            value = prefix
        elif suffix in {"SZ", "SZSE"}:
            value = prefix
        elif suffix == "BJ":
            value = prefix
    for prefix in ("SH.", "SZ.", "SS.", "BJ."):
        if value.startswith(prefix):
            value = value[len(prefix):]
    if value.startswith(("SH", "SZ", "SS", "BJ")) and value[2:].isdigit():
        value = value[2:]
    if not (value.isdigit() and len(value) == 6):
        raise InstrumentResolverError("A-share symbol must be a 6-digit code")

    # 北交所判定复用权威 is_bse_code（函数内导入，避免平台域的模块导入期副作用）：
    # 自造的 startswith(("4", "8", "92")) 会把 400xxx（老三板）与 80/84/85/86/89 等
    # 非北交所号段一并吞成 BSE；权威口径是 43/81/82/83/87/88/92，且 900xxx 必须为 False。
    from data_provider.base import is_bse_code

    if is_bse_code(value):
        exchange = "BSE"
        provider_symbols = {"tencent": f"bj{value}", "yfinance": f"{value}.BJ"}
    elif value.startswith(("0", "1", "2", "3")):
        exchange = "SZSE"
        provider_symbols = {"tencent": f"sz{value}", "yfinance": f"{value}.SZ"}
    else:
        exchange = "SSE"
        provider_symbols = {"tencent": f"sh{value}", "yfinance": f"{value}.SS"}
    return ResolvedInstrument(
        market="cn",
        exchange=exchange,
        symbol=value,
        provider_symbols=provider_symbols,
        currency="CNY",
        timezone="Asia/Shanghai",
    )


def _resolve_hk(raw: str) -> ResolvedInstrument:
    value = raw.replace(".HK", "")
    if value.startswith("HK"):
        value = value[2:]
    if not value.isdigit() or not (1 <= len(value) <= 5):
        raise InstrumentResolverError("Hong Kong symbol must contain 1 to 5 digits")
    padded = value.zfill(5)
    unpadded = str(int(padded))
    return ResolvedInstrument(
        market="hk",
        exchange="HKEX",
        symbol=f"HK{padded}",
        provider_symbols={
            "tencent": f"hk{padded}",
            "yfinance": f"{padded}.HK",
            "twelvedata": unpadded,
        },
        currency="HKD",
        timezone="Asia/Hong_Kong",
    )


def _resolve_us(raw: str) -> ResolvedInstrument:
    value = raw.upper()
    if value.startswith("US:"):
        value = value[3:]
    value = value.replace("/", ".")
    if not _US_TICKER_RE.match(value):
        raise InstrumentResolverError("US ticker contains unsupported characters")
    if "$" in value:
        base, series = value.split("$", 1)
        yahoo = f"{base}-P{series}" if base and series else value
        nasdaq = f"{base}^{series}" if base and series else value
    else:
        yahoo = value.replace(".", "-")
        nasdaq = yahoo.replace("-", "^") if "-P" in yahoo else yahoo
    return ResolvedInstrument(
        market="us",
        exchange="US",
        symbol=value,
        provider_symbols={
            "yfinance": yahoo,
            "nasdaq": nasdaq,
        },
        currency="USD",
        timezone="America/New_York",
    )


class InstrumentService:
    def __init__(self, database: Optional[StockPlatformDatabase] = None):
        self.db = database or StockPlatformDatabase.get_instance()

    def ensure_instrument(
        self,
        *,
        market: str,
        symbol: str,
        name: str = "",
        asset_class: str = "stock",
        legacy_source: str = "",
        legacy_id: str = "",
        metadata: Optional[dict[str, Any]] = None,
    ) -> InstrumentRecord:
        resolved = resolve_instrument(market, symbol)
        with self.db.transaction(immediate=True) as session:
            existing = session.scalar(
                select(InstrumentRecord).where(
                    InstrumentRecord.market == resolved.market,
                    InstrumentRecord.exchange == resolved.exchange,
                    InstrumentRecord.symbol == resolved.symbol,
                    InstrumentRecord.asset_class == asset_class,
                )
            )
            if existing is None:
                existing = InstrumentRecord(
                    market=resolved.market,
                    exchange=resolved.exchange,
                    symbol=resolved.symbol,
                    name=(name or "").strip()[:160],
                    asset_class=asset_class,
                    currency=resolved.currency,
                    timezone=resolved.timezone,
                    metadata_json=json.dumps(metadata or {}, ensure_ascii=False, sort_keys=True),
                    legacy_source=legacy_source,
                    legacy_id=legacy_id,
                )
                session.add(existing)
                session.flush()
            elif name and not existing.name:
                existing.name = name.strip()[:160]

            for provider, provider_symbol in resolved.provider_symbols.items():
                mapping = session.scalar(
                    select(InstrumentProviderSymbol).where(
                        InstrumentProviderSymbol.instrument_id == existing.id,
                        InstrumentProviderSymbol.provider == provider,
                    )
                )
                if mapping is None:
                    session.add(
                        InstrumentProviderSymbol(
                            instrument_id=existing.id,
                            provider=provider,
                            provider_symbol=provider_symbol,
                            is_primary=provider in {"tencent", "yfinance"},
                        )
                    )
                else:
                    mapping.provider_symbol = provider_symbol
            session.flush()
            return existing

    def upsert_many(
        self,
        *,
        rows: list[dict[str, Any]],
        chunk_size: int = 1000,
        legacy_source: str = "quantdinger",
    ) -> dict[str, int]:
        """Bulk upsert resolved instruments and provider symbols."""
        created = 0
        updated = 0
        skipped = 0
        skipped_samples: list[str] = []
        bounded_chunk_size = max(1, min(int(chunk_size), 5000))
        for offset in range(0, len(rows), bounded_chunk_size):
            chunk = rows[offset:offset + bounded_chunk_size]
            with self.db.transaction(immediate=True) as session:
                for raw in chunk:
                    try:
                        resolved = resolve_instrument(
                            str(raw.get("market") or ""),
                            str(raw.get("symbol") or ""),
                        )
                    except InstrumentResolverError:
                        skipped += 1
                        if len(skipped_samples) < 10:
                            skipped_samples.append(
                                f"{raw.get('market')}/{raw.get('symbol')}"
                            )
                        continue

                    asset_class = str(raw.get("asset_class") or "stock").strip().lower()
                    if asset_class not in {"stock", "etf", "index"}:
                        asset_class = "stock"
                    existing = session.scalar(
                        select(InstrumentRecord).where(
                            InstrumentRecord.market == resolved.market,
                            InstrumentRecord.exchange == resolved.exchange,
                            InstrumentRecord.symbol == resolved.symbol,
                            InstrumentRecord.asset_class == asset_class,
                        )
                    )
                    if existing is None:
                        existing = InstrumentRecord(
                            market=resolved.market,
                            exchange=resolved.exchange,
                            symbol=resolved.symbol,
                            name=str(raw.get("name") or "").strip()[:160],
                            asset_class=asset_class,
                            currency=str(
                                raw.get("currency") or resolved.currency
                            ).strip().upper()[:16],
                            timezone=resolved.timezone,
                            is_active=bool(raw.get("is_active", True)),
                            is_hot=bool(raw.get("is_hot", False)),
                            sort_order=int(raw.get("sort_order") or 0),
                            metadata_json=json.dumps(
                                raw.get("metadata") if isinstance(raw.get("metadata"), dict) else {},
                                ensure_ascii=False,
                                sort_keys=True,
                            ),
                            legacy_source=legacy_source,
                            legacy_id=str(raw.get("legacy_id") or raw.get("symbol") or ""),
                        )
                        session.add(existing)
                        session.flush()
                        created += 1
                    else:
                        if raw.get("name"):
                            existing.name = str(raw["name"]).strip()[:160]
                        existing.currency = str(
                            raw.get("currency") or existing.currency or resolved.currency
                        ).strip().upper()[:16]
                        existing.is_active = bool(raw.get("is_active", existing.is_active))
                        existing.is_hot = bool(raw.get("is_hot", existing.is_hot))
                        existing.sort_order = int(
                            raw.get("sort_order") if raw.get("sort_order") is not None else existing.sort_order
                        )
                        existing.legacy_source = legacy_source
                        existing.legacy_id = str(
                            raw.get("legacy_id") or raw.get("symbol") or existing.legacy_id
                        )
                        updated += 1

                    for provider, provider_symbol in resolved.provider_symbols.items():
                        mapping = session.scalar(
                            select(InstrumentProviderSymbol).where(
                                InstrumentProviderSymbol.instrument_id == existing.id,
                                InstrumentProviderSymbol.provider == provider,
                            )
                        )
                        if mapping is None:
                            session.add(
                                InstrumentProviderSymbol(
                                    instrument_id=existing.id,
                                    provider=provider,
                                    provider_symbol=provider_symbol,
                                    is_primary=provider in {"tencent", "yfinance"},
                                )
                            )
                        else:
                            mapping.provider_symbol = provider_symbol
        if skipped:
            logger.warning(
                "[platform] 标的解析跳过 %d/%d 条（样本：%s）——市场或代码不在支持范围",
                skipped,
                len(rows),
                ", ".join(skipped_samples),
            )
        return {
            "created": created,
            "updated": updated,
            "skipped": skipped,
            "total": len(rows),
        }

    def get_instrument(self, instrument_id: int) -> Optional[InstrumentRecord]:
        with self.db.session() as session:
            return session.get(InstrumentRecord, int(instrument_id))

    def resolve_existing(self, market: str, symbol: str) -> Optional[InstrumentRecord]:
        resolved = resolve_instrument(market, symbol)
        with self.db.session() as session:
            return session.scalar(
                select(InstrumentRecord).where(
                    InstrumentRecord.market == resolved.market,
                    InstrumentRecord.exchange == resolved.exchange,
                    InstrumentRecord.symbol == resolved.symbol,
                    InstrumentRecord.asset_class == "stock",
                )
            )

    def search(
        self,
        *,
        query: str,
        market: str = "",
        limit: int = 20,
    ) -> list[InstrumentRecord]:
        clean_query = (query or "").strip()
        clean_market = normalize_market(market) if market else ""
        bounded_limit = max(1, min(int(limit), 100))
        with self.db.session() as session:
            statement = select(InstrumentRecord).where(InstrumentRecord.is_active.is_(True))
            if clean_market:
                statement = statement.where(InstrumentRecord.market == clean_market)
            if clean_query:
                pattern = f"%{clean_query}%"
                alias_ids = select(InstrumentAlias.instrument_id).where(
                    InstrumentAlias.alias.ilike(pattern)
                )
                statement = statement.where(
                    or_(
                        InstrumentRecord.symbol.ilike(pattern),
                        InstrumentRecord.name.ilike(pattern),
                        InstrumentRecord.id.in_(alias_ids),
                    )
                )
            statement = statement.order_by(
                InstrumentRecord.is_hot.desc(),
                InstrumentRecord.sort_order.asc(),
                InstrumentRecord.symbol.asc(),
            ).limit(bounded_limit)
            return list(session.scalars(statement).all())
