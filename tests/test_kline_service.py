# -*- coding: utf-8 -*-
"""kline_service 实时行情服务层单测（离线，不访问外部数据源）。"""

from types import SimpleNamespace

import pytest

from src.services import kline_service


class FakeQuote:
    """模拟 UnifiedRealtimeQuote dataclass 结构。"""

    def __init__(self, code="600519"):
        self.code = code
        self.name = "贵州茅台"
        self.price = 1500.0
        self.open_price = 1490.0
        self.high = 1520.0
        self.low = 1480.0
        self.pre_close = 1495.0
        self.change_amount = 5.0
        self.change_pct = 0.33
        self.volume = 12345.0
        self.amount = 1.8e9
        self.turnover_rate = 0.1
        self.volume_ratio = 1.2
        self.source = SimpleNamespace(value="em")


@pytest.fixture(autouse=True)
def _clear_cache():
    with kline_service._realtime_cache_lock:
        kline_service._realtime_cache.clear()
    yield
    with kline_service._realtime_cache_lock:
        kline_service._realtime_cache.clear()


def test_fetch_realtime_quote_maps_unified_quote(monkeypatch):
    fake = FakeQuote()
    captured = {}

    class FakeMgr:
        def get_realtime_quote(self, code):
            captured["code"] = code
            return fake

    monkeypatch.setattr("data_provider.base.DataFetcherManager", lambda: FakeMgr())
    quote = kline_service.fetch_realtime_quote("600519")

    assert quote.stock_code == "600519"
    assert quote.stock_name == "贵州茅台"
    assert quote.price == 1500.0
    assert quote.change_pct == 0.33
    assert quote.data_source == "em"
    assert quote.is_trading is False or isinstance(quote.is_trading, bool)
    assert quote.trade_date is not None
    assert len(quote.trade_date) == 10  # YYYY-MM-DD


def test_fetch_realtime_quote_fallback_placeholder_on_failure(monkeypatch):
    class FakeMgr:
        def get_realtime_quote(self, code):
            return None

    monkeypatch.setattr("data_provider.base.DataFetcherManager", lambda: FakeMgr())
    quote = kline_service.fetch_realtime_quote("600519")

    assert quote.stock_code == "600519"
    assert quote.price is None
    assert quote.data_source == "unavailable"
    assert quote.trade_date is not None and len(quote.trade_date) == 10


def test_fetch_realtime_quote_isolates_fetcher_exception(monkeypatch):
    class FakeMgr:
        def get_realtime_quote(self, code):
            raise RuntimeError("boom")

    monkeypatch.setattr("data_provider.base.DataFetcherManager", lambda: FakeMgr())
    quote = kline_service.fetch_realtime_quote("600519")

    assert quote.stock_code == "600519"
    assert quote.data_source == "unavailable"


def test_get_multi_realtime_quotes_returns_all_and_isolates_failures(monkeypatch):
    good = {code: FakeQuote(code) for code in ["600001", "600002", "600003"]}

    class FakeMgr:
        def get_realtime_quote(self, code):
            if code == "600999":
                raise RuntimeError("single failure")
            return good[code]

    monkeypatch.setattr("data_provider.base.DataFetcherManager", lambda: FakeMgr())

    result = kline_service.get_multi_realtime_quotes(["600001", "600999", "600002", "600003"])
    # 失败个股以占位行情返回（data_source=unavailable），不阻断其他个股
    assert set(result.keys()) == {"600001", "600999", "600002", "600003"}
    assert result["600999"].data_source == "unavailable"
    assert result["600001"].data_source == "em"


def test_get_multi_realtime_quotes_empty_input():
    assert kline_service.get_multi_realtime_quotes([]) == {}


def test_fetch_realtime_quote_cache_serves_second_call(monkeypatch):
    calls = []

    class FakeMgr:
        def get_realtime_quote(self, code):
            calls.append(code)
            return FakeQuote(code)

    monkeypatch.setattr("data_provider.base.DataFetcherManager", lambda: FakeMgr())

    kline_service.fetch_realtime_quote("600001")
    kline_service.fetch_realtime_quote("600001")
    assert len(calls) == 1  # 第二次命中 TTL 缓存


def test_is_trading_time_returns_bool():
    assert isinstance(kline_service.is_trading_time(), bool)


def test_get_trade_date_returns_weekday():
    # 返回 YYYY-MM-DD 且不在周末（周六=5 / 周日=6 需回退）
    d = kline_service._get_trade_date()
    assert len(d) == 10
    assert d[4] == "-" and d[7] == "-"
    parsed = __import__("datetime").date.fromisoformat(d)
    assert parsed.weekday() < 5
