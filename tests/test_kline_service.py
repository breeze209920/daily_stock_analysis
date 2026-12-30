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
def _isolated_pool_db(tmp_path, monkeypatch):
    """把公共池钉到临时库：本文件的行情桩件会被池回填补写成真行情，
    若指向真实池库就会**污染生产/本地池**（2026-10-16 盘查：池优先分支其实从未生效，
    正是修好之后才发现测试把 mock 价 1500 写进了真池）。"""
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "pool.db"))
    yield


@pytest.fixture(autouse=True)
def _isolated_manager_pool():
    """manager 复用池是模块级全局状态：每个用例前后清空，避免桩件 manager 跨用例泄漏。"""
    import queue as _queue

    def _drain() -> None:
        while True:
            try:
                kline_service._realtime_manager_pool.get_nowait()
            except _queue.Empty:
                break
        with kline_service._realtime_manager_pool_lock:
            kline_service._realtime_manager_created = 0

    _drain()
    yield
    _drain()


@pytest.fixture(autouse=True)
def _clear_cache():
    with kline_service._realtime_cache_lock:
        kline_service._realtime_cache.clear()
    with kline_service._pool_backfill_lock:
        kline_service._pool_backfill_last.clear()
    yield
    with kline_service._realtime_cache_lock:
        kline_service._realtime_cache.clear()
    with kline_service._pool_backfill_lock:
        kline_service._pool_backfill_last.clear()


def test_stock_pool_backfill_is_throttled_per_code(monkeypatch):
    """回填节流：同一只股票在窗口内只写一次股票池（WS 每 5s 一轮不该变成 5s 一次写）。"""
    import time as _time

    from src.services import stock_pool

    upserts = []
    monkeypatch.setattr(
        stock_pool,
        "upsert_stock",
        lambda code, **kwargs: upserts.append(code),
    )
    monkeypatch.setattr("data_provider.base.DataFetcherManager", lambda: _FakeManager())
    # 关掉 10s 行情缓存，确保每次都真的走到回填判断
    monkeypatch.setattr(kline_service, "_REALTIME_CACHE_TTL", 0.0)

    kline_service.fetch_realtime_quote("600519")
    deadline = _time.monotonic() + 2.0
    while not upserts and _time.monotonic() < deadline:
        _time.sleep(0.02)
    assert upserts == ["600519"]

    # 窗口内再取两次：都不该再回填
    kline_service.fetch_realtime_quote("600519")
    kline_service.fetch_realtime_quote("600519")
    _time.sleep(0.2)
    assert upserts == ["600519"]

    # 另一只股票不受影响（节流是 per-code 的）
    kline_service.fetch_realtime_quote("000001")
    deadline = _time.monotonic() + 2.0
    while len(upserts) < 2 and _time.monotonic() < deadline:
        _time.sleep(0.02)
    assert upserts == ["600519", "000001"]


def test_stock_pool_backfill_can_be_disabled(monkeypatch):
    """POOL_BACKFILL_MIN_INTERVAL_S<=0 时退回"每次都回填"（保留回滚开关）。"""
    from src.services import stock_pool

    upserts = []
    monkeypatch.setattr(stock_pool, "upsert_stock", lambda code, **kwargs: upserts.append(code))
    monkeypatch.setattr(kline_service, "_POOL_BACKFILL_MIN_INTERVAL_S", 0.0)

    assert kline_service._should_backfill_stock_pool("600519") is True
    assert kline_service._should_backfill_stock_pool("600519") is True


class _FakeManager:
    def get_realtime_quote(self, code):
        return FakeQuote(code)

    def close(self):
        pass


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
    # C-05：不可用占位不伪造今日归属日与 now 时间戳（否则下游误判为新鲜行情）
    assert quote.trade_date is None
    assert quote.updated_at == ""
    assert quote.quote_date_source == "unavailable"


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


def test_get_multi_realtime_quotes_respects_batch_deadline(monkeypatch):
    """上游卡死时整批必须按 deadline 返回（剩余代码用占位补齐），不能无限期挂住请求。"""
    import time as _time

    class SlowMgr:
        def get_realtime_quote(self, code):
            _time.sleep(1.5)
            return FakeQuote(code)

    monkeypatch.setattr(kline_service, "_acquire_realtime_manager", lambda deadline=None: SlowMgr())
    monkeypatch.setattr(kline_service, "_release_realtime_manager", lambda mgr: None)

    # 用本文件其它用例不涉及的代码：超时后仍在跑的线程会把结果写进行情缓存，
    # 不能用 600001 这类公共代码，避免污染后续用例。
    codes = ["600901", "600902", "600903"]
    started = _time.monotonic()
    result = kline_service.get_multi_realtime_quotes(codes, deadline_s=0.2)
    elapsed = _time.monotonic() - started

    assert elapsed < 1.2  # 远小于上游单次耗时，证明没有等待未完成的任务
    assert set(result.keys()) == set(codes)
    assert all(q.data_source == "unavailable" for q in result.values())


def test_get_multi_realtime_quotes_reuses_manager_pool(monkeypatch):
    """manager 从复用池借用：N 只票不应构造 N 个 manager（线上批量超时的主要 CPU 来源）。"""
    constructed = []

    class CountingMgr:
        def __init__(self):
            constructed.append(self)

        def get_realtime_quote(self, code):
            return FakeQuote(code)

    monkeypatch.setattr("data_provider.base.DataFetcherManager", lambda: CountingMgr())

    codes = [f"600{i:03d}" for i in range(1, 21)]
    result = kline_service.get_multi_realtime_quotes(codes)

    assert len(result) == len(codes)
    assert all(q.data_source == "em" for q in result.values())
    assert len(constructed) <= kline_service._REALTIME_MANAGER_POOL_SIZE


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


def _patch_market_phase(monkeypatch, phase_holder):
    monkeypatch.setattr(
        kline_service,
        "_get_market_phase",
        lambda code: (phase_holder["phase"], phase_holder["phase"] == "intraday"),
    )


def test_fetch_realtime_quote_reuses_snapshot_after_close(monkeypatch):
    """休市快照放宽 TTL：盘后同一只票不再每 10s 重打上游（夜间实测的主要 CPU 来源）。"""
    calls = []

    class FakeMgr:
        def get_realtime_quote(self, code):
            calls.append(code)
            return FakeQuote(code)

    monkeypatch.setattr("data_provider.base.DataFetcherManager", lambda: FakeMgr())
    # 10s TTL 失效，只剩休市 TTL 生效
    monkeypatch.setattr(kline_service, "_REALTIME_CACHE_TTL", 0.0)
    monkeypatch.setattr(kline_service, "_REALTIME_IDLE_CACHE_TTL", 60.0)
    phase = {"phase": "postmarket"}
    _patch_market_phase(monkeypatch, phase)

    first = kline_service.fetch_realtime_quote("600001")
    assert first.is_trading is False
    second = kline_service.fetch_realtime_quote("600001")

    assert len(calls) == 1  # 第二次命中休市快照
    assert second is first

    # 切到盘中：放宽窗口必须立刻失效，不能拿盘后价冒充盘中价
    phase["phase"] = "intraday"
    intraday_quote = kline_service.fetch_realtime_quote("600001")
    assert len(calls) == 2
    assert intraday_quote.is_trading is True

    # 盘中产生的快照（is_trading=True）不再享受休市 TTL
    phase["phase"] = "postmarket"
    kline_service.fetch_realtime_quote("600001")
    assert len(calls) == 3


def test_fetch_realtime_quote_idle_ttl_skips_ambiguous_phases(monkeypatch):
    """盘前集合竞价 / 午间休市不延长 TTL，避免开盘瞬间拿到旧价。"""
    calls = []

    class FakeMgr:
        def get_realtime_quote(self, code):
            calls.append(code)
            return FakeQuote(code)

    monkeypatch.setattr("data_provider.base.DataFetcherManager", lambda: FakeMgr())
    monkeypatch.setattr(kline_service, "_REALTIME_CACHE_TTL", 0.0)
    monkeypatch.setattr(kline_service, "_REALTIME_IDLE_CACHE_TTL", 60.0)
    phase = {"phase": "premarket"}
    _patch_market_phase(monkeypatch, phase)

    kline_service.fetch_realtime_quote("600001")
    kline_service.fetch_realtime_quote("600001")
    assert len(calls) == 2  # premarket 不在放宽的阶段集合内

    phase["phase"] = "lunch_break"
    kline_service.fetch_realtime_quote("600001")
    assert len(calls) == 3


def test_is_trading_time_returns_bool():
    assert isinstance(kline_service.is_trading_time(), bool)


def test_get_trade_date_returns_weekday():
    # 返回 YYYY-MM-DD 且不在周末（周六=5 / 周日=6 需回退）
    d = kline_service._get_trade_date()
    assert len(d) == 10
    assert d[4] == "-" and d[7] == "-"
    parsed = __import__("datetime").date.fromisoformat(d)
    assert parsed.weekday() < 5
