from __future__ import annotations

import concurrent.futures
import hashlib
from datetime import date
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
from scripts.migrate_quantdinger_strategy_history import (
    _migrate_payloads,
    map_broker,
    map_market,
)
from scripts.migrate_quantdinger_users import map_role, map_status
from src.stock_platform import orders as orders_module
from src.stock_platform.backtest import StockBacktestService
from src.stock_platform.broker_accounts import BrokerAccountService
from src.stock_platform.brokers.alpaca import AlpacaEquityBrokerAdapter
from src.stock_platform.brokers.base import (
    BrokerAccount,
    BrokerOrderRequest,
    BrokerOrderResult,
    BrokerPosition,
)
from src.stock_platform.commands import StrategyCommandService
from src.stock_platform.credentials import BrokerCredentialService
from src.stock_platform.database import StockPlatformDatabase
from src.stock_platform.fundamentals import FundamentalService
from src.stock_platform.instruments import (
    InstrumentService,
    resolve_instrument,
)
from src.stock_platform.models import (
    OrderFillRecord,
    OrderIntentRecord,
    QuoteSnapshotRecord,
    StockPlatformBase,
    StrategyPositionRecord,
    StrategyRecord,
    StrategyVersionRecord,
)
from src.stock_platform.orders import OrderService
from src.stock_platform.security import (
    create_session_token,
    is_legacy_password_hash,
    verify_password,
    verify_session_token,
)
from src.stock_platform.sessions import PlatformSessionService
from src.stock_platform.universes import UniverseService
from src.stock_platform.users import PlatformUserError, PlatformUserService
from src.stock_platform.worker import StockTradingWorker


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


def test_broker_position_market_infers_cn_for_numeric_symbols() -> None:
    """缺币种时 6 位数字代码判 cn：北交所持仓不再被兜底成美股。"""
    from src.stock_platform.broker_accounts import _market_for_broker_position

    assert _market_for_broker_position(broker_id="ibkr", symbol="920748", raw={}) == "cn"
    assert _market_for_broker_position(broker_id="ibkr", symbol="600519", raw={}) == "cn"
    assert _market_for_broker_position(
        broker_id="ibkr", symbol="700", raw={"currency": "HKD"}
    ) == "hk"
    assert _market_for_broker_position(broker_id="ibkr", symbol="AAPL", raw={}) == "us"
    assert _market_for_broker_position(broker_id="alpaca", symbol="920748", raw={}) == "us"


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


def test_command_and_order_pipeline_is_idempotent(
    platform_db: StockPlatformDatabase,
) -> None:
    users = PlatformUserService(platform_db)
    actor = users.bootstrap(username="trader", password="password123")
    instruments = InstrumentService(platform_db)
    instruments.ensure_instrument(market="us", symbol="AAPL", name="Apple")

    commands = StrategyCommandService(platform_db)
    strategy = commands.create_strategy(
        owner_id=int(actor.id),
        name="AAPL paper trend",
        market="us",
        symbol="AAPL",
    )
    commands.create_version(
        owner_id=int(actor.id),
        strategy_id=int(strategy.id),
        code="def evaluate(context):\n    return {'action': 'hold'}",
    )
    command = commands.enqueue_command(
        actor=actor,
        strategy_id=int(strategy.id),
        command_type="start",
        idempotency_key="start-command-0001",
    )
    duplicate_command = commands.enqueue_command(
        actor=actor,
        strategy_id=int(strategy.id),
        command_type="start",
        idempotency_key="start-command-0002",
    )
    assert duplicate_command.id == command.id

    orders = OrderService(platform_db)
    order = orders.create_intent(
        actor=actor,
        market="us",
        symbol="AAPL",
        side="buy",
        quantity=2,
        idempotency_key="buy-order-0001",
        strategy_id=int(strategy.id),
        reference_price=100,
    )
    duplicate_order = orders.create_intent(
        actor=actor,
        market="us",
        symbol="AAPL",
        side="buy",
        quantity=2,
        idempotency_key="buy-order-0001",
        strategy_id=int(strategy.id),
        reference_price=100,
    )
    assert duplicate_order.id == order.id

    first = StockTradingWorker(worker_id="worker-a", database=platform_db).run_once()
    second = StockTradingWorker(worker_id="worker-b", database=platform_db).run_once()
    assert first["commands"] == 1
    assert first["orders"] == 1
    assert second["commands"] == 0
    assert second["orders"] == 0

    refreshed_order = orders.get_order(actor=actor, order_id=int(order.id))
    assert refreshed_order is not None
    assert refreshed_order.status == "filled"
    assert refreshed_order.quantity_filled == 2


def test_concurrent_workers_claim_order_once(
    platform_db: StockPlatformDatabase,
) -> None:
    actor = PlatformUserService(platform_db).bootstrap(
        username="trader",
        password="password123",
    )
    OrderService(platform_db).create_intent(
        actor=actor,
        market="us",
        symbol="MSFT",
        side="buy",
        quantity=1,
        idempotency_key="worker-race-0001",
        reference_price=250,
    )

    def claim(worker_id: str):
        return OrderService(platform_db).claim_next(worker_id=worker_id)

    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
        claims = list(executor.map(claim, ("worker-a", "worker-b")))
    claimed = [row for row in claims if row is not None]
    assert len(claimed) == 1
    assert claimed[0].claimed_by in {"worker-a", "worker-b"}


def test_broker_credentials_are_encrypted(platform_db: StockPlatformDatabase) -> None:
    actor = PlatformUserService(platform_db).bootstrap(
        username="trader",
        password="password123",
    )
    service = BrokerCredentialService(platform_db)
    row = service.create_credential(
        user_id=int(actor.id),
        name="Alpaca paper",
        broker_id="alpaca",
        environment="paper",
        config={"api_key": "PKTEST1234567890", "secret_key": "top-secret"},
    )
    assert "top-secret" not in row.encrypted_config
    decrypted = service.decrypt_config(
        user_id=int(actor.id),
        credential_id=int(row.id),
    )
    assert decrypted["api_key"] == "PKTEST1234567890"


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


def test_universe_members_are_point_in_time(
    platform_db: StockPlatformDatabase,
) -> None:
    actor = PlatformUserService(platform_db).bootstrap(
        username="trader",
        password="password123",
    )
    service = UniverseService(platform_db)
    universe = service.create_universe(
        owner_id=int(actor.id),
        name="US leaders",
        market="us",
        members=[
            {"symbol": "AAPL", "rank": 1},
            {"symbol": "MSFT", "rank": 2},
        ],
        valid_from=date(2026, 1, 1),
    )
    _, initial_members = service.get_universe(
        owner_id=int(actor.id),
        universe_id=int(universe.id),
        as_of=date(2026, 2, 1),
    )
    assert [member["symbol"] for member in initial_members] == ["AAPL", "MSFT"]

    service.replace_members(
        owner_id=int(actor.id),
        universe_id=int(universe.id),
        members=[{"symbol": "NVDA", "rank": 1}],
        as_of=date(2026, 3, 1),
    )
    _, historical = service.get_universe(
        owner_id=int(actor.id),
        universe_id=int(universe.id),
        as_of=date(2026, 2, 1),
    )
    _, current = service.get_universe(
        owner_id=int(actor.id),
        universe_id=int(universe.id),
        as_of=date(2026, 3, 2),
    )
    assert [member["symbol"] for member in historical] == ["AAPL", "MSFT"]
    assert [member["symbol"] for member in current] == ["NVDA"]

    snapshot = service.create_snapshot(
        owner_id=int(actor.id),
        universe_id=int(universe.id),
        as_of=date(2026, 3, 2),
    )
    assert snapshot.member_count == 1
    assert len(snapshot.content_hash) == 64


def test_fundamental_snapshots_are_point_in_time(
    platform_db: StockPlatformDatabase,
) -> None:
    service = FundamentalService(platform_db)
    service.upsert_snapshot(
        market="us",
        symbol="AAPL",
        period_end=date(2026, 3, 31),
        available_at=date(2026, 5, 1),
        frequency="quarterly",
        currency="USD",
        source="test",
        metrics={"revenue": 100.0, "net_income": 20.0},
    )
    before = service.list_latest_as_of(
        market="us",
        symbol="AAPL",
        as_of=date(2026, 4, 30),
    )
    after = service.list_latest_as_of(
        market="us",
        symbol="AAPL",
        as_of=date(2026, 5, 1),
    )
    assert before == []
    assert len(after) == 1
    assert after[0].revenue == 100.0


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
    assert map_market("USStock") == "us"
    assert map_broker({"exchange_id": "alpaca"}, "us") == "alpaca"
    assert map_broker({"exchange_id": "binance"}, "cn") == "paper"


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


def test_quantdinger_strategy_history_payload_migration(
    platform_db: StockPlatformDatabase,
) -> None:
    actor = PlatformUserService(platform_db).bootstrap(
        username="legacy",
        password="password123",
    )
    with platform_db.transaction(immediate=True) as session:
        user = session.get(type(actor), int(actor.id))
        user.legacy_source = "quantdinger"
        user.legacy_id = "7"

    result = _migrate_payloads(
        database=platform_db,
        strategies=[
            {
                "id": 44,
                "user_id": 7,
                "strategy_name": "Legacy V2",
                "market_category": "USStock",
                "symbol": "AAPL",
                "initial_capital": 50000,
                "trading_config": {"script_source_id": 9},
                "exchange_config": {"exchange_id": "alpaca"},
            }
        ],
        source_rows={
            9: {
                "id": 9,
                "code": (
                    "def initialize(context):\n"
                    "    context.set_universe(['USStock:AAPL'])\n"
                    "\n"
                    "def handle_data(context, data):\n"
                    "    return None\n"
                ),
                "param_schema": {},
                "created_at": date(2026, 1, 1),
            }
        },
        source_versions={9: {"metadata": {"source": "quantdinger"}}},
        positions=[
            {
                "id": 1,
                "strategy_id": 44,
                "side": "long",
                "size": 10,
                "entry_price": 100,
                "current_price": 105,
                "unrealized_pnl": 50,
            }
        ],
        trades=[
            {
                "id": 2,
                "strategy_id": 44,
                "type": "open_long",
                "price": 100,
                "amount": 10,
                "value": 1000,
                "commission": 1,
                "profit": 0,
                "created_at": date(2026, 1, 2),
            }
        ],
        equity=[
            {
                "id": 3,
                "strategy_id": 44,
                "captured_at": date(2026, 1, 2),
                "equity": 10050,
                "realized_pnl": 0,
                "unrealized_pnl": 50,
                "initial_capital": 10000,
            }
        ],
        update_existing=False,
    )
    assert result["created"] == 1
    with platform_db.session() as session:
        strategy = session.query(StrategyRecord).one()
        assert strategy.legacy_id == "44"
        assert session.query(StrategyVersionRecord).count() == 1
        assert session.query(StrategyPositionRecord).count() == 1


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


class _RisingEquityProvider(EquityProvider):
    name = "rising"
    markets = frozenset({"us"})

    def get_quote(self, *, market: str, symbol: str) -> EquityQuote:
        return EquityQuote(
            market=market,
            symbol=symbol,
            source=self.name,
            price=103.0,
            currency="USD",
        )

    def get_klines(self, **kwargs) -> list[EquityBar]:
        del kwargs
        return [
            EquityBar(
                timestamp_utc=1772236800,
                open=100.0,
                high=101.0,
                low=99.0,
                close=100.0,
                volume=1000,
                source=self.name,
            ),
            EquityBar(
                timestamp_utc=1772323200,
                open=101.0,
                high=103.0,
                low=100.0,
                close=102.0,
                volume=1000,
                source=self.name,
            ),
            EquityBar(
                timestamp_utc=1772409600,
                open=103.0,
                high=105.0,
                low=102.0,
                close=104.0,
                volume=1000,
                source=self.name,
            ),
        ]


class _LimitUpEquityProvider(EquityProvider):
    """连续两根一字涨停（100 → 130 → 169，北交所 ±30%）：两根 bar 都应买不进。"""

    name = "limit-up"
    markets = frozenset({"cn"})

    def get_quote(self, *, market: str, symbol: str) -> EquityQuote:
        return EquityQuote(
            market=market,
            symbol=symbol,
            source=self.name,
            price=169.0,
            currency="CNY",
        )

    def get_klines(self, **kwargs) -> list[EquityBar]:
        del kwargs
        prices = (100.0, 130.0, 169.0)
        return [
            EquityBar(
                timestamp_utc=1772236800 + 86400 * offset,
                open=price,
                high=price,
                low=price,
                close=price,
                volume=1000,
                source=self.name,
            )
            for offset, price in enumerate(prices)
        ]


class _SuspendedEquityProvider(EquityProvider):
    """三根 bar 全部零成交量（停牌）：一次都不应成交。"""

    name = "suspended"
    markets = frozenset({"cn"})

    def get_quote(self, *, market: str, symbol: str) -> EquityQuote:
        return EquityQuote(
            market=market,
            symbol=symbol,
            source=self.name,
            price=10.0,
            currency="CNY",
        )

    def get_klines(self, **kwargs) -> list[EquityBar]:
        del kwargs
        return [
            EquityBar(
                timestamp_utc=1772236800 + 86400 * offset,
                open=10.0,
                high=10.0,
                low=10.0,
                close=10.0,
                volume=0.0,
                source=self.name,
            )
            for offset in range(3)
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


def test_paper_broker_enforces_price_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """paper 撮合按板块拦截：一字涨停买不进；取不到前收时不拦截。"""
    import src.core.price_limit as price_limit_module
    from src.stock_platform.brokers.base import BrokerAdapterError
    from src.stock_platform.brokers.paper import PaperBrokerAdapter

    monkeypatch.setattr(
        price_limit_module, "in_no_limit_window", lambda code, as_of=None: False
    )
    adapter = PaperBrokerAdapter()

    def request(**metadata) -> BrokerOrderRequest:
        return BrokerOrderRequest(
            order_intent_id=1,
            client_order_id="sp-1-abc",
            market="cn",
            symbol="920748",
            side="buy",
            order_type="market",
            quantity=10.0,
            reference_price=130.0,
            metadata=metadata,
        )

    with pytest.raises(BrokerAdapterError) as blocked:
        adapter.submit_order(request(prev_close=100.0, bar_low=130.0, bar_high=130.0))
    assert blocked.value.code == "limit_up_sealed"

    assert adapter.submit_order(
        request(prev_close=100.0, bar_low=118.0, bar_high=129.0)
    ).status == "filled"

    # 停牌：当日无成交量
    with pytest.raises(BrokerAdapterError) as suspended:
        adapter.submit_order(
            request(prev_close=100.0, bar_low=118.0, bar_high=129.0, bar_volume=0.0)
        )
    assert suspended.value.code == "suspended"

    # 取不到前收 → 不拦截（与既往行为一致，避免误伤）
    assert adapter.submit_order(request()).status == "filled"


def test_backtest_blocks_limit_up_sealed_bars(
    platform_db: StockPlatformDatabase,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """一字涨停的 bar 不应成交：北交所（±30%）按 130/169 封板，全程 0 笔成交。"""
    import src.core.price_limit as price_limit_module

    monkeypatch.setattr(
        price_limit_module, "in_no_limit_window", lambda code, as_of=None: False
    )

    actor = PlatformUserService(platform_db).bootstrap(
        username="trader",
        password="password123",
    )
    commands = StrategyCommandService(platform_db)
    strategy = commands.create_strategy(
        owner_id=int(actor.id),
        name="Sealed limit-up strategy",
        market="cn",
        symbol="920748",
    )
    commands.create_version(
        owner_id=int(actor.id),
        strategy_id=int(strategy.id),
        code=(
            "def evaluate(ctx):\n"
            "    if ctx['position']['quantity'] == 0 and len(ctx['bars']) >= 2:\n"
            "        return {'action': 'buy', 'quantity': 10, 'reason': 'entry'}\n"
            "    return {'action': 'hold'}\n"
        ),
    )
    market_data = EquityMarketDataService(
        database=platform_db,
        providers=[_LimitUpEquityProvider()],
    )
    service = StockBacktestService(database=platform_db, market_data=market_data)
    run = service.run_backtest(
        actor=actor,
        strategy_id=int(strategy.id),
        timeframe="1D",
        limit=10,
        initial_capital=10000,
    )
    assert run.status == "completed"
    assert service.get_trades(run_id=int(run.id)) == []
    assert len(service.get_equity(run_id=int(run.id))) == 3


def test_strategy_backtest_produces_trades_and_metrics(
    platform_db: StockPlatformDatabase,
) -> None:
    actor = PlatformUserService(platform_db).bootstrap(
        username="trader",
        password="password123",
    )
    commands = StrategyCommandService(platform_db)
    strategy = commands.create_strategy(
        owner_id=int(actor.id),
        name="Rising strategy",
        market="us",
        symbol="AAPL",
    )
    commands.create_version(
        owner_id=int(actor.id),
        strategy_id=int(strategy.id),
        code=(
            "def evaluate(ctx):\n"
            "    if ctx['position']['quantity'] == 0 and len(ctx['bars']) >= 2:\n"
            "        return {'action': 'buy', 'quantity': 10, 'reason': 'entry'}\n"
            "    if ctx['position']['quantity'] > 0 and "
            "ctx['bars'][-1]['close'] > ctx['position']['average_entry_price'] * 1.01:\n"
            "        return {'action': 'sell', 'reason': 'target'}\n"
            "    return {'action': 'hold'}\n"
        ),
    )
    market_data = EquityMarketDataService(
        database=platform_db,
        providers=[_RisingEquityProvider()],
    )
    run = StockBacktestService(
        database=platform_db,
        market_data=market_data,
    ).run_backtest(
        actor=actor,
        strategy_id=int(strategy.id),
        timeframe="1D",
        limit=10,
        initial_capital=10000,
    )
    assert run.status == "completed"
    assert run.metrics_json
    detail_service = StockBacktestService(
        database=platform_db,
        market_data=market_data,
    )
    assert len(detail_service.get_trades(run_id=int(run.id))) == 2
    assert len(detail_service.get_equity(run_id=int(run.id))) == 3


def test_backtest_blocks_suspended_bars(
    platform_db: StockPlatformDatabase,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """停牌（当日无成交量）的 bar 不应成交。"""
    import src.core.price_limit as price_limit_module

    monkeypatch.setattr(
        price_limit_module, "in_no_limit_window", lambda code, as_of=None: False
    )

    actor = PlatformUserService(platform_db).bootstrap(
        username="trader",
        password="password123",
    )
    commands = StrategyCommandService(platform_db)
    strategy = commands.create_strategy(
        owner_id=int(actor.id),
        name="Suspended stock strategy",
        market="cn",
        symbol="600519",
    )
    commands.create_version(
        owner_id=int(actor.id),
        strategy_id=int(strategy.id),
        code=(
            "def evaluate(ctx):\n"
            "    if ctx['position']['quantity'] == 0 and len(ctx['bars']) >= 2:\n"
            "        return {'action': 'buy', 'quantity': 10, 'reason': 'entry'}\n"
            "    return {'action': 'hold'}\n"
        ),
    )
    market_data = EquityMarketDataService(
        database=platform_db,
        providers=[_SuspendedEquityProvider()],
    )
    service = StockBacktestService(database=platform_db, market_data=market_data)
    run = service.run_backtest(
        actor=actor,
        strategy_id=int(strategy.id),
        timeframe="1D",
        limit=10,
        initial_capital=10000,
    )
    assert run.status == "completed"
    assert service.get_trades(run_id=int(run.id)) == []
    assert len(service.get_equity(run_id=int(run.id))) == 3


def test_sell_is_blocked_by_a_share_t_plus_1(platform_db: StockPlatformDatabase) -> None:
    """A 股当日买入不可当日卖出（t_plus_1_locked）；同口径下美股 T+0 不受限。"""
    from src.stock_platform.models import StrategyTradeRecord, utcnow_naive
    from src.stock_platform.orders import OrderPlatformError, OrderService

    actor = PlatformUserService(platform_db).bootstrap(
        username="trader",
        password="password123",
    )
    commands = StrategyCommandService(platform_db)
    orders = OrderService(platform_db)
    instruments = InstrumentService(platform_db)

    def seed(market: str, symbol: str) -> int:
        strategy = commands.create_strategy(
            owner_id=int(actor.id),
            name=f"{market} strategy",
            market=market,
            symbol=symbol,
        )
        instrument = instruments.ensure_instrument(market=market, symbol=symbol)
        with platform_db.transaction(immediate=True) as session:
            session.add(
                StrategyPositionRecord(
                    user_id=int(actor.id),
                    strategy_id=int(strategy.id),
                    instrument_id=int(instrument.id),
                    broker_id="paper",
                    side="long",
                    quantity=100.0,
                    avg_entry_price=10.0,
                )
            )
            session.add(
                StrategyTradeRecord(
                    user_id=int(actor.id),
                    strategy_id=int(strategy.id),
                    instrument_id=int(instrument.id),
                    side="buy",
                    quantity=100.0,
                    price=10.0,
                    notional=1000.0,
                    fee=0.0,
                    realized_pnl=0.0,
                    broker_id="paper",
                    exchange_fill_id=f"seed-{market}-{symbol}",
                    created_at=utcnow_naive(),
                )
            )
        return int(strategy.id)

    cn_strategy = seed("cn", "600519")
    with pytest.raises(OrderPlatformError) as locked:
        orders.create_intent(
            actor=actor,
            market="cn",
            symbol="600519",
            side="sell",
            quantity=100.0,
            idempotency_key="t1-cn-sell-0001",
            strategy_id=cn_strategy,
            order_type="market",
            reference_price=10.0,
        )
    assert locked.value.code == "t_plus_1_locked"

    us_strategy = seed("us", "AAPL")
    t0_order = orders.create_intent(
        actor=actor,
        market="us",
        symbol="AAPL",
        side="sell",
        quantity=100.0,
        idempotency_key="t1-us-sell-0001",
        strategy_id=us_strategy,
        order_type="market",
        reference_price=10.0,
    )
    assert t0_order.side == "sell"


def test_quantdinger_strategy_v2_contract_runs(
    platform_db: StockPlatformDatabase,
) -> None:
    actor = PlatformUserService(platform_db).bootstrap(
        username="trader",
        password="password123",
    )
    commands = StrategyCommandService(platform_db)
    strategy = commands.create_strategy(
        owner_id=int(actor.id),
        name="QuantDinger contract",
        market="us",
        symbol="AAPL",
    )
    commands.create_version(
        owner_id=int(actor.id),
        strategy_id=int(strategy.id),
        code=(
            "def initialize(context):\n"
            "    context.set_universe(['USStock:AAPL'])\n"
            "    context.subscribe(frequency='1d')\n"
            "    context.set_warmup(1)\n"
            "\n"
            "def handle_data(context, data):\n"
            "    position = get_position('USStock:AAPL')\n"
            "    if position.quantity == 0 and len(data.bars) >= 2:\n"
            "        order_target_percent('USStock:AAPL', 1.0, reason='entry')\n"
            "    elif position.quantity > 0 and data.close > 102.5:\n"
            "        order_target_percent('USStock:AAPL', 0.0, reason='exit')\n"
        ),
    )
    market_data = EquityMarketDataService(
        database=platform_db,
        providers=[_RisingEquityProvider()],
    )
    run = StockBacktestService(
        database=platform_db,
        market_data=market_data,
    ).run_backtest(
        actor=actor,
        strategy_id=int(strategy.id),
        timeframe="1D",
        limit=10,
        initial_capital=10000,
    )
    assert run.status == "completed"
    trades = StockBacktestService(
        database=platform_db,
        market_data=market_data,
    ).get_trades(run_id=int(run.id))
    assert [trade.side for trade in trades] == ["buy", "sell"]


class _FakeHttpResponse:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.content = b"json"

    def json(self):
        return self._payload


def test_alpaca_adapter_normalizes_orders_and_positions() -> None:
    adapter = AlpacaEquityBrokerAdapter()
    calls = []

    def fake_request(method, url, json=None, timeout=None):
        del timeout
        calls.append((method, url, json))
        if url.endswith("/v2/account"):
            return _FakeHttpResponse({"id": "acct-1", "cash": "10000", "equity": "12000"})
        if url.endswith("/v2/orders"):
            return _FakeHttpResponse(
                {
                    "id": "order-1",
                    "status": "accepted",
                    "filled_qty": "0",
                    "filled_avg_price": None,
                }
            )
        if url.endswith("/v2/positions"):
            return _FakeHttpResponse(
                [
                    {
                        "symbol": "AAPL",
                        "qty": "3",
                        "avg_entry_price": "100",
                        "current_price": "105",
                        "unrealized_pl": "15",
                    }
                ]
            )
        raise AssertionError(url)

    adapter._session.request = fake_request
    adapter.connect({"api_key": "PKTEST", "secret_key": "secret"})
    assert adapter._base_url == "https://paper-api.alpaca.markets"
    result = adapter.submit_order(
        BrokerOrderRequest(
            order_intent_id=1,
            client_order_id="client-1",
            market="us",
            symbol="AAPL",
            side="buy",
            order_type="market",
            quantity=3,
        )
    )
    assert result.status == "submitted"
    assert result.broker_order_id == "order-1"
    assert adapter.get_positions()[0].quantity == 3


class _FakeBrokerAdapter:
    broker_id = "alpaca"

    def connect(self, config):
        assert config["api_key"] == "PKTEST"

    def submit_order(self, request: BrokerOrderRequest) -> BrokerOrderResult:
        return BrokerOrderResult(status="submitted", broker_order_id="fake")

    def cancel_order(self, broker_order_id: str) -> bool:
        return True

    def get_account(self) -> BrokerAccount:
        return BrokerAccount(
            account_id="acct-1",
            currency="USD",
            cash=9000,
            equity=10000,
            buying_power=18000,
        )

    def get_positions(self) -> list[BrokerPosition]:
        return [
            BrokerPosition(
                symbol="AAPL",
                side="long",
                quantity=10,
                average_entry_price=100,
                market_price=110,
                unrealized_pnl=100,
            )
        ]


def test_broker_account_sync_and_reconciliation(
    platform_db: StockPlatformDatabase,
) -> None:
    actor = PlatformUserService(platform_db).bootstrap(
        username="trader",
        password="password123",
    )
    credential = BrokerCredentialService(platform_db).create_credential(
        user_id=int(actor.id),
        name="Alpaca paper",
        broker_id="alpaca",
        environment="paper",
        config={"api_key": "PKTEST", "secret_key": "secret"},
    )
    service = BrokerAccountService(
        database=platform_db,
        adapter_factory=lambda broker_id: _FakeBrokerAdapter(),
    )
    result = service.sync_account(
        user_id=int(actor.id),
        credential_id=int(credential.id),
    )
    assert result["snapshot"]["equity"] == 10000
    positions = service.list_positions(
        user_id=int(actor.id),
        credential_id=int(credential.id),
    )
    assert len(positions) == 1
    assert positions[0].quantity == 10

    strategy = StrategyCommandService(platform_db).create_strategy(
        owner_id=int(actor.id),
        name="Broker sync strategy",
        market="us",
        symbol="AAPL",
        broker_id="alpaca",
    )
    with platform_db.transaction(immediate=True) as session:
        session.add(
            StrategyPositionRecord(
                user_id=int(actor.id),
                strategy_id=int(strategy.id),
                instrument_id=int(positions[0].instrument_id),
                broker_id="alpaca",
                side="long",
                quantity=8,
                avg_entry_price=100,
                current_price=110,
            )
        )
    reconciliation = service.reconcile_strategy_positions(
        user_id=int(actor.id),
        credential_id=int(credential.id),
    )
    assert reconciliation["status"] == "drift"
    assert reconciliation["items"][0]["drift"] == -2


class _FilledBrokerAdapter(_FakeBrokerAdapter):
    def get_order(self, broker_order_id: str) -> BrokerOrderResult:
        return BrokerOrderResult(
            status="filled",
            broker_order_id=broker_order_id,
            filled_quantity=5,
            average_fill_price=102,
            fill_id=f"{broker_order_id}:5",
        )


def test_open_order_sync_applies_broker_fill(
    platform_db: StockPlatformDatabase,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    actor = PlatformUserService(platform_db).bootstrap(
        username="trader",
        password="password123",
    )
    credential = BrokerCredentialService(platform_db).create_credential(
        user_id=int(actor.id),
        name="Alpaca paper",
        broker_id="alpaca",
        environment="paper",
        config={"api_key": "PKTEST", "secret_key": "secret"},
    )
    instrument = InstrumentService(platform_db).ensure_instrument(
        market="us",
        symbol="AAPL",
    )
    with platform_db.transaction(immediate=True) as session:
        order = OrderIntentRecord(
            user_id=int(actor.id),
            credential_id=int(credential.id),
            instrument_id=int(instrument.id),
            broker_id="alpaca",
            side="buy",
            order_type="market",
            quantity=5,
            reference_price=100,
            status="submitted",
            idempotency_key="sync-order-0001",
            client_order_id="client-sync-1",
            broker_order_id="broker-order-1",
        )
        session.add(order)
        session.flush()
        order_id = int(order.id)

    monkeypatch.setattr(
        orders_module,
        "get_broker_adapter",
        lambda broker_id: _FilledBrokerAdapter(),
    )
    assert OrderService(platform_db).sync_open_orders() == 1
    with platform_db.session() as session:
        refreshed = session.get(OrderIntentRecord, order_id)
        assert refreshed is not None
        assert refreshed.status == "filled"
        assert refreshed.quantity_filled == 5
        assert session.query(OrderFillRecord).count() == 1
