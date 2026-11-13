from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.schema import CreateTable

from data_provider.equity.base import (
    EquityBar,
    EquityDataError,
    EquityProvider,
    EquityQuote,
)
from data_provider.equity.service import EquityMarketDataService
from scripts.import_quantdinger_market_symbols import (
    iter_stock_rows,
    parse_sql_tuple,
)
from scripts.migrate_quantdinger_users import map_role, map_status
from src.stock_platform.database import StockPlatformDatabase
from src.stock_platform.instruments import (
    InstrumentService,
    resolve_instrument,
)
from src.stock_platform.models import (
    QuoteSnapshotRecord,
    StockPlatformBase,
)
from src.stock_platform.security import (
    create_session_token,
    is_legacy_password_hash,
    verify_password,
    verify_session_token,
)
from src.stock_platform.sessions import PlatformSessionService
from src.stock_platform.users import PlatformUserError, PlatformUserService


@pytest.fixture()
def platform_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> StockPlatformDatabase:
    database_path = tmp_path / "stock_platform.db"
    monkeypatch.setenv("STOCK_PLATFORM_DATABASE_URL", f"sqlite:///{database_path.as_posix()}")
    monkeypatch.setenv(
        "STOCK_PLATFORM_SESSION_SECRET",
        "test-session-secret-0123456789abcdef",
    )
    monkeypatch.setenv(
        "STOCK_PLATFORM_CREDENTIAL_KEY",
        "test-credential-secret-0123456789abcdef",
    )
    StockPlatformDatabase.reset_instance()
    database = StockPlatformDatabase.get_instance()
    try:
        yield database
    finally:
        StockPlatformDatabase.reset_instance()


def test_instrument_resolution_is_canonical() -> None:
    cn = resolve_instrument("CNStock", "600519.SH")
    assert cn.market == "cn"
    assert cn.exchange == "SSE"
    assert cn.symbol == "600519"
    assert cn.provider_symbols["tencent"] == "sh600519"

    hk = resolve_instrument("HKStock", "700.HK")
    assert hk.symbol == "HK00700"
    assert hk.provider_symbols["yfinance"] == "00700.HK"

    us = resolve_instrument("USStock", "BRK-B")
    assert us.symbol == "BRK-B"
    assert us.provider_symbols["yfinance"] == "BRK-B"

    preferred = resolve_instrument("USStock", "ABR$D")
    assert preferred.symbol == "ABR$D"
    assert preferred.provider_symbols["yfinance"] == "ABR-PD"


def test_bse_instrument_resolution_uses_authoritative_prefixes() -> None:
    """北交所判定走权威 is_bse_code：BSE/BJ 别名可解析，400xxx 与 900xxx 不得误判成北交所。"""
    bse = resolve_instrument("CNStock", "920748.BJ")
    assert bse.market == "cn"
    assert bse.exchange == "BSE"
    assert bse.symbol == "920748"
    assert bse.provider_symbols["tencent"] == "bj920748"
    assert bse.provider_symbols["yfinance"] == "920748.BJ"

    # 上游直接透传索引里的 market="BSE" 时不再抛 Unsupported instrument market
    for market in ("BSE", "BJ", "北交所"):
        aliased = resolve_instrument(market, "430047")
        assert (aliased.market, aliased.exchange) == ("cn", "BSE"), market

    assert resolve_instrument("CNStock", "870204").exchange == "BSE"
    assert resolve_instrument("CNStock", "900901").exchange == "SSE"  # 沪 B 不是北交所
    # 400xxx（老三板）不在权威北交所号段内，此前被 startswith(("4", "8", "92")) 吞成 BSE
    assert resolve_instrument("CNStock", "400123").exchange != "BSE"


def test_quantdinger_symbol_sql_parser_handles_escaped_quotes(
    tmp_path: Path,
) -> None:
    parsed = parse_sql_tuple(
        "('USStock', 'BRK.B', 'Berkshire''s B', 'NASDAQ', 'USD', 1, 1, 90),"
    )
    assert parsed[1] == "BRK.B"
    assert parsed[2] == "Berkshire's B"

    source = tmp_path / "symbols.sql"
    source.write_text(
        "\n".join(
            [
                "('USStock', 'AAPL', 'Apple', 'NASDAQ', 'USD', 1, 1, 100),",
                "('HKStock', '00700', 'Tencent', 'HKEX', 'HKD', 1, 1, 90),",
                "('Crypto', 'BTC/USDT', 'Bitcoin', 'Binance', 'USDT', 1, 1, 0),",
            ]
        ),
        encoding="utf-8",
    )
    rows = list(iter_stock_rows(source, markets=["USStock", "HKStock"]))
    assert [row["symbol"] for row in rows] == ["AAPL", "00700"]


def test_bootstrap_login_and_password_rotation(platform_db: StockPlatformDatabase) -> None:
    service = PlatformUserService(platform_db)
    assert service.bootstrap_required() is True
    user = service.bootstrap(
        username="Admin",
        password="password123",
        display_name="Platform Admin",
    )
    assert user.username == "admin"
    assert user.role == "admin"
    assert service.bootstrap_required() is False

    with pytest.raises(PlatformUserError) as exc_info:
        service.bootstrap(username="another", password="password123")
    assert exc_info.value.status_code == 409

    authenticated = service.authenticate(
        username="admin",
        password="password123",
        client_ip="127.0.0.1",
    )
    assert authenticated.id == user.id

    previous_version = authenticated.token_version
    service.change_password(
        user_id=int(user.id),
        current_password="password123",
        new_password="new-password-456",
    )
    refreshed = service.get_user(int(user.id))
    assert refreshed is not None
    assert refreshed.token_version == previous_version + 1


def test_session_limit_revokes_the_oldest_active_session(
    platform_db: StockPlatformDatabase,
) -> None:
    service = PlatformUserService(platform_db)
    user = service.bootstrap(username="session_user", password="password123")
    sessions = PlatformSessionService(platform_db)

    first_session_id = sessions.start_session(
        user_id=int(user.id),
        token_version=int(user.token_version or 1),
        max_sessions=1,
    )
    first_token = create_session_token(
        user_id=int(user.id),
        role=user.role,
        token_version=int(user.token_version or 1),
        session_id=first_session_id,
    )
    first_payload = verify_session_token(first_token)
    assert first_payload is not None

    second_session_id = sessions.start_session(
        user_id=int(user.id),
        token_version=int(user.token_version or 1),
        max_sessions=1,
    )
    second_token = create_session_token(
        user_id=int(user.id),
        role=user.role,
        token_version=int(user.token_version or 1),
        session_id=second_session_id,
    )
    second_payload = verify_session_token(second_token)

    assert second_payload is not None
    assert sessions.validate(
        session_id=first_session_id,
        user_id=int(user.id),
        token_version=int(user.token_version or 1),
    ) is False
    assert sessions.validate(
        session_id=second_session_id,
        user_id=int(user.id),
        token_version=int(user.token_version or 1),
    ) is True


def test_session_limit_allows_configured_number_of_devices(
    platform_db: StockPlatformDatabase,
) -> None:
    service = PlatformUserService(platform_db)
    user = service.bootstrap(username="multi_session", password="password123")
    sessions = PlatformSessionService(platform_db)
    token_version = int(user.token_version or 1)

    session_ids = [
        sessions.start_session(
            user_id=int(user.id),
            token_version=token_version,
            max_sessions=3,
        )
        for _ in range(4)
    ]

    statuses = [
        sessions.validate(
            session_id=session_id,
            user_id=int(user.id),
            token_version=token_version,
        )
        for session_id in session_ids
    ]
    assert statuses == [False, True, True, True]


def test_session_policy_supports_ten_concurrent_devices(
    platform_db: StockPlatformDatabase,
) -> None:
    service = PlatformUserService(platform_db)
    user = service.bootstrap(username="ten_sessions", password="password123")
    sessions = PlatformSessionService(platform_db)
    token_version = int(user.token_version or 1)

    session_ids = [
        sessions.start_session(
            user_id=int(user.id),
            token_version=token_version,
            max_sessions=10,
        )
        for _ in range(11)
    ]

    statuses = [
        sessions.validate(
            session_id=session_id,
            user_id=int(user.id),
            token_version=token_version,
        )
        for session_id in session_ids
    ]
    assert statuses == [False, *([True] * 10)]


def test_bulk_instrument_import_creates_provider_mappings(
    platform_db: StockPlatformDatabase,
) -> None:
    result = InstrumentService(platform_db).upsert_many(
        rows=[
            {
                "market": "us",
                "symbol": "AAPL",
                "name": "Apple",
                "currency": "USD",
                "is_active": True,
            },
            {
                "market": "hk",
                "symbol": "700",
                "name": "Tencent",
                "currency": "HKD",
                "is_active": True,
            },
        ]
    )
    assert result["created"] == 2
    assert len(InstrumentService(platform_db).search(query="AAPL", limit=10)) == 1


def test_bulk_instrument_import_accepts_bse_market(
    platform_db: StockPlatformDatabase,
) -> None:
    """索引里北交所 market 字段是 "BSE"：必须落到 cn/BSE，而不是被静默跳过。"""
    service = InstrumentService(platform_db)
    result = service.upsert_many(
        rows=[
            {
                "market": "BSE",
                "symbol": "920748",
                "name": "示例北交所",
                "currency": "CNY",
                "is_active": True,
            },
        ]
    )
    assert result["skipped"] == 0
    assert result["created"] == 1

    found = service.search(query="920748", limit=10)
    assert len(found) == 1
    assert found[0].market == "cn"
    assert found[0].exchange == "BSE"


def test_platform_schema_compiles_for_sqlite_and_postgres() -> None:
    for table in StockPlatformBase.metadata.sorted_tables:
        str(CreateTable(table).compile(dialect=sqlite.dialect()))
        str(CreateTable(table).compile(dialect=postgresql.dialect()))


def test_platform_session_token_round_trip(
    platform_db: StockPlatformDatabase,
) -> None:
    token = create_session_token(
        user_id=7,
        role="trader",
        token_version=3,
        ttl_seconds=300,
    )
    payload = verify_session_token(token)
    assert payload is not None
    assert payload["sub"] == 7
    assert payload["role"] == "trader"
    assert payload["ver"] == 3

    encoded, signature = token.split(".", 1)
    replacement = "A" if signature[0] != "A" else "B"
    tampered = f"{encoded}.{replacement}{signature[1:]}"
    assert verify_session_token(tampered) is None


def test_legacy_quantdinger_password_and_role_mapping() -> None:
    salt = "abc123"
    digest = hashlib.sha256(("password123" + salt).encode("utf-8")).hexdigest()
    assert verify_password("password123", f"sha256${salt}${digest}")
    assert not verify_password("wrong", f"sha256${salt}${digest}")
    assert map_role("user") == "trader"
    assert map_role("admin") == "admin"
    assert map_status("pending") == "disabled"


def test_legacy_password_hash_is_retired_on_successful_login(
    platform_db: StockPlatformDatabase,
) -> None:
    service = PlatformUserService(platform_db)
    actor = service.bootstrap(username="imported", password="password123")

    salt = "abc123"
    digest = hashlib.sha256(("password123" + salt).encode("utf-8")).hexdigest()
    legacy_hash = f"sha256${salt}${digest}"
    with platform_db.transaction(immediate=True) as session:
        user = session.get(type(actor), int(actor.id))
        user.password_hash = legacy_hash

    authenticated = service.authenticate(username="imported", password="password123")
    assert int(authenticated.id) == int(actor.id)

    with platform_db.session() as session:
        stored = session.get(type(actor), int(actor.id)).password_hash
    assert stored != legacy_hash
    assert not is_legacy_password_hash(stored)
    assert verify_password("password123", stored)


class _FailingEquityProvider(EquityProvider):
    name = "failing"
    markets = frozenset({"us"})

    def get_quote(self, *, market: str, symbol: str) -> EquityQuote:
        raise EquityDataError("offline", "offline", provider=self.name)

    def get_klines(self, **kwargs) -> list[EquityBar]:
        del kwargs
        raise EquityDataError("offline", "offline", provider=self.name)


class _FakeEquityProvider(EquityProvider):
    name = "fake"
    markets = frozenset({"us"})

    def get_quote(self, *, market: str, symbol: str) -> EquityQuote:
        return EquityQuote(
            market=market,
            symbol=symbol,
            source=self.name,
            price=101.5,
            previous_close=100.0,
            change=1.5,
            change_percent=1.5,
            currency="USD",
        )

    def get_klines(self, **kwargs) -> list[EquityBar]:
        return [
            EquityBar(
                timestamp_utc=1772323200,
                open=100.0,
                high=103.0,
                low=99.0,
                close=102.0,
                volume=1000,
                source=self.name,
            )
        ]


def test_equity_market_data_fallback_and_persistence(
    platform_db: StockPlatformDatabase,
) -> None:
    service = EquityMarketDataService(
        database=platform_db,
        providers=[_FailingEquityProvider(), _FakeEquityProvider()],
    )
    quote = service.get_quote(market="us", symbol="AAPL")
    assert quote.source == "fake"
    assert quote.price == 101.5

    bars = service.get_klines(
        market="us",
        symbol="AAPL",
        timeframe="1D",
        limit=10,
    )
    assert len(bars) == 1
    stored = service.get_stored_bars(
        market="us",
        symbol="AAPL",
        timeframe="1D",
        limit=10,
    )
    assert len(stored) == 1
    assert stored[0].close == 102.0

    with platform_db.session() as session:
        assert session.query(QuoteSnapshotRecord).count() == 1


def test_price_limit_guard_is_board_aware(monkeypatch: pytest.MonkeyPatch) -> None:
    """涨跌停拦截按板块取上限：主板 ±10% / 创业板 ±20% / 北交所 ±30%；港美不拦。"""
    import src.core.price_limit as price_limit_module
    from src.stock_platform.trading_rules import block_reason, resolve_limits

    monkeypatch.setattr(
        price_limit_module, "in_no_limit_window", lambda code, as_of=None: False
    )

    assert resolve_limits(market="cn", symbol="600519", prev_close=100.0) == (110.0, 90.0)
    assert resolve_limits(market="cn", symbol="300750", prev_close=100.0) == (120.0, 80.0)
    assert resolve_limits(market="cn", symbol="920748", prev_close=100.0) == (130.0, 70.0)
    assert resolve_limits(market="us", symbol="AAPL", prev_close=100.0) == (None, None)
    assert resolve_limits(market="cn", symbol="600519", prev_close=None) == (None, None)

    # 一字涨停（最低价即涨停价）买不进；一字跌停（最高价即跌停价）卖不出
    assert block_reason(
        side="buy", reference_price=130.0, up_limit=130.0, down_limit=70.0, low=130.0
    ) == "limit_up_sealed"
    assert block_reason(
        side="sell", reference_price=70.0, up_limit=130.0, down_limit=70.0, high=70.0
    ) == "limit_down_sealed"
    # 成交价越过涨跌停价
    assert block_reason(
        side="buy", reference_price=131.0, up_limit=130.0, down_limit=70.0, low=120.0
    ) == "beyond_limit_up"
    # 正常区间放行
    assert block_reason(
        side="buy", reference_price=120.0, up_limit=130.0, down_limit=70.0, low=110.0
    ) is None
    assert block_reason(side="buy", reference_price=120.0, up_limit=None, down_limit=None) is None

    # 停牌：当日无成交量（volume=0）买不进也卖不出；volume 缺失（None）视为未知、不拦
    assert block_reason(
        side="buy", reference_price=120.0, up_limit=130.0, down_limit=70.0, volume=0.0
    ) == "suspended"
    assert block_reason(
        side="sell", reference_price=120.0, up_limit=130.0, down_limit=70.0, volume=0.0
    ) == "suspended"
