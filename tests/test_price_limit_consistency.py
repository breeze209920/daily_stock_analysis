# -*- coding: utf-8 -*-
"""涨跌停过滤口径回归：板块感知 + 上市初期无涨跌幅窗口（含「第 6 天转正」边界）。

覆盖本次修复的两个缺陷：
- ``backtest_engine.evaluate_single`` 原来固定用「昨收 × 1.098」判一字涨停：创业板/科创板
  （±20%）与北交所（±30%）只要 T+1 开盘涨过 9.8% 就被误判成「一字涨停买不进」；
- ``backtester._generate_signals`` 原来依赖从未被产出的 ``up_limit`` / ``down_limit`` 列，
  涨跌停检查条件恒为 False → 静默失效（等价于无限涨跌）。

两者现统一走 ``src/core/price_limit.py``：板块上限复用 ``resolve_price_limit_rate``，
窗口判定复用新股系统的板块规则 + 权威上市日。
"""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pandas as pd
import pytest

import src.core.price_limit as price_limit


def _elapsed(monkeypatch, n: int) -> None:
    """固定「上市以来第几个交易日」，让真实的窗口判定逻辑跑起来（不碰仓库）。"""
    monkeypatch.setattr(price_limit, "listing_elapsed_days", lambda code, as_of=None: n)


def _entry_price(
    monkeypatch,
    code: str,
    open_pct: float,
    *,
    elapsed: int | None = None,
    stock_name: str | None = None,
):
    """跑真实的 evaluate_single，返回 T+1 模拟入场价（None = 判定为一字涨停买不进）。"""
    from src.core.backtest_engine import BacktestEngine, EvaluationConfig

    if elapsed is None:
        monkeypatch.setattr(price_limit, "in_no_limit_window", lambda c, as_of=None: False)
    else:
        _elapsed(monkeypatch, elapsed)

    open_price = 100.0 * (1 + open_pct / 100.0)
    bar = SimpleNamespace(open=open_price, high=open_price, low=open_price, close=open_price)
    result = BacktestEngine.evaluate_single(
        operation_advice="买入",
        analysis_date=date(2026, 9, 24),
        start_price=100.0,
        forward_bars=[bar],
        stop_loss=None,
        take_profit=None,
        config=EvaluationConfig(eval_window_days=1),
        stock_code=code,
        stock_name=stock_name,
    )
    return result.get("simulated_entry_price")


# ----------------------------------------------------------------------
# 一、板块无涨跌幅窗口：主板/北交所仅首日，创业板/科创板前 5 个交易日
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    "code,window",
    [("600519", 1), ("920748", 1), ("430047", 1), ("300750", 5), ("688001", 5)],
)
def test_no_limit_window_days_per_board(code: str, window: int) -> None:
    assert price_limit.no_limit_window_days(code)[1] == window


def test_gem_day5_unlimited_then_day6_switches_to_20pct(monkeypatch) -> None:
    """创业板：第 5 个交易日仍在无涨跌幅期（不做限制），第 6 个交易日转真实 ±20%。"""
    _elapsed(monkeypatch, 5)
    assert price_limit.in_no_limit_window("300750") is True
    assert price_limit.limit_prices("300750", 100.0) == (None, None)

    _elapsed(monkeypatch, 6)
    assert price_limit.in_no_limit_window("300750") is False
    assert price_limit.limit_prices("300750", 100.0) == (120.0, 80.0)


def test_main_and_bse_unlimited_only_on_first_day(monkeypatch) -> None:
    """主板/北交所仅上市首日无涨跌幅，第 2 个交易日起按 ±10% / ±30%。"""
    for code, rate in (("600519", 0.10), ("920748", 0.30), ("430047", 0.30)):
        _elapsed(monkeypatch, 1)
        assert price_limit.limit_prices(code, 100.0) == (None, None), code
        _elapsed(monkeypatch, 2)
        assert price_limit.limit_prices(code, 100.0) == (
            round(100.0 * (1 + rate), 4),
            round(100.0 * (1 - rate), 4),
        ), code


def test_listing_date_unknown_is_treated_as_regular(monkeypatch) -> None:
    """上市日不可得时按常规涨跌幅处理（不豁免），避免把老股当无限制。"""
    _elapsed(monkeypatch, None)
    assert price_limit.in_no_limit_window("300750") is False
    assert price_limit.limit_prices("300750", 100.0) == (120.0, 80.0)


def test_prediction_interval_uses_regular_board_limits_after_new_stock_window() -> None:
    """601091 after its first five sessions must keep intervals inside the regular ±10% band."""
    low, high = price_limit.clip_interval_to_price_limits(
        1.52,
        55.12,
        prev_close=27.0,
        days_ahead=1,
        limit_rate=0.10,
        ewma_vol=0.18,
    )

    assert low == pytest.approx(24.30)
    assert high == pytest.approx(29.70)


def test_prediction_interval_compounds_multiday_limit() -> None:
    low, high = price_limit.clip_interval_to_price_limits(
        1.0,
        100.0,
        prev_close=10.0,
        days_ahead=3,
        limit_rate=0.10,
    )

    assert low == pytest.approx(10.0 * 0.9 ** 3)
    assert high == pytest.approx(10.0 * 1.1 ** 3)


def test_prediction_interval_disjoint_from_limit_collapses_to_legal_edge() -> None:
    below = price_limit.clip_interval_to_price_limits(
        1.0, 20.0, prev_close=100.0, days_ahead=1, limit_rate=0.10
    )
    above = price_limit.clip_interval_to_price_limits(
        130.0, 150.0, prev_close=100.0, days_ahead=1, limit_rate=0.10
    )

    assert below == pytest.approx((90.0, 90.0))
    assert above == pytest.approx((110.0, 110.0))


# ----------------------------------------------------------------------
# 二、T+1 入场过滤：按板块真实涨停价，不再固定 9.8%
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    "code,open_pct,expected",
    [
        ("600519", 9.0, 109.0),      # 主板未涨停 → 可买
        ("600519", 10.0, None),      # 主板到涨停 → 一字板买不进
        ("300750", 10.5, 110.5),     # 修复前误判点：创业板 +10.5% 远未涨停
        ("300750", 12.0, 112.0),
        ("300750", 15.0, 115.0),
        ("688001", 15.0, 115.0),
        ("920748", 15.0, 115.0),     # 北交所 ±30%
        ("920748", 29.5, 129.5),
        ("300750", 20.0, None),      # 到真实涨停 120 → 一字板买不进
        ("920748", 30.0, None),
    ],
)
def test_entry_uses_board_limit(monkeypatch, code: str, open_pct: float, expected) -> None:
    got = _entry_price(monkeypatch, code, open_pct)
    if expected is None:
        assert got is None
    else:
        assert got == pytest.approx(expected)


def test_entry_uses_analysis_stock_name_for_main_board_st_limit(monkeypatch) -> None:
    assert _entry_price(monkeypatch, "600519", 5.0) == pytest.approx(105.0)
    assert _entry_price(monkeypatch, "600519", 5.0, stock_name="ST贵州茅台") is None


def test_entry_day6_in_window_does_not_filter(monkeypatch) -> None:
    """第 6 个交易日转常规后按 ±20%；而仍处窗口内（第 5 天）时不做涨停过滤。"""
    assert _entry_price(monkeypatch, "300750", 15.0, elapsed=6) == pytest.approx(115.0)  # 第 6 天：±20% 内可买
    assert _entry_price(monkeypatch, "300750", 20.0, elapsed=6) is None                 # 第 6 天：到涨停 → 不可买
    assert _entry_price(monkeypatch, "300750", 20.0, elapsed=5) == pytest.approx(120.0)  # 第 5 天：窗口内无限制


# ----------------------------------------------------------------------
# 三、向量化回测：涨跌停检查不再因缺 up_limit 列而失效
# ----------------------------------------------------------------------
def _signals(
    symbol: str,
    bars: list[dict],
    *,
    stock_name: str = "",
    index=None,
) -> pd.DataFrame:
    from src.nodes.backtest_engine.backtester import BacktestConfig, VectorizedBacktester

    if index is None:
        index = pd.to_datetime([f"2026-09-{i + 1:02d}" for i in range(len(bars))])
    price = pd.DataFrame(bars, index=index)
    score = pd.Series([0.9] * len(bars), index=index)
    return VectorizedBacktester(BacktestConfig())._generate_signals(
        score, price, symbol=symbol, stock_name=stock_name
    )


def test_backtester_blocks_yizi_limit_up_buy(monkeypatch) -> None:
    """主板一字涨停（开=低=涨停价）当日不可买入。"""
    monkeypatch.setattr(price_limit, "in_no_limit_window", lambda code, as_of=None: False)
    monkeypatch.setattr(price_limit, "regular_trading_start_date", lambda code, as_of=None: None)

    signals = _signals(
        "600519",
        [
            {"open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0},
            {"open": 110.0, "high": 110.0, "low": 110.0, "close": 110.0},  # 一字涨停
        ],
    )
    assert bool(signals["can_buy"].iloc[0]) is True
    assert bool(signals["can_buy"].iloc[1]) is False


def test_backtester_allows_non_limit_up_move_on_gem(monkeypatch) -> None:
    """创业板 +12% 未到 ±20% 涨停 → 可买入（修复前该分支根本不执行）。"""
    monkeypatch.setattr(price_limit, "in_no_limit_window", lambda code, as_of=None: False)
    monkeypatch.setattr(price_limit, "regular_trading_start_date", lambda code, as_of=None: None)

    signals = _signals(
        "300750",
        [
            {"open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0},
            {"open": 112.0, "high": 112.0, "low": 112.0, "close": 112.0},
        ],
    )
    assert bool(signals["can_buy"].iloc[1]) is True


def test_backtester_blocks_sell_at_limit_down(monkeypatch) -> None:
    """跌停（收盘 <= 跌停价）当日不可卖出。"""
    monkeypatch.setattr(price_limit, "in_no_limit_window", lambda code, as_of=None: False)
    monkeypatch.setattr(price_limit, "regular_trading_start_date", lambda code, as_of=None: None)

    signals = _signals(
        "600519",
        [
            {"open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0},
            {"open": 90.0, "high": 90.0, "low": 90.0, "close": 90.0},  # 跌停
        ],
    )
    assert bool(signals["can_sell"].iloc[0]) is True
    assert bool(signals["can_sell"].iloc[1]) is False


def test_backtester_passes_stock_name_for_st_limit(monkeypatch) -> None:
    """向量化回测须把股票身份传到主板 ST 涨跌幅规则。"""
    monkeypatch.setattr(price_limit, "in_no_limit_window", lambda code, as_of=None: False)
    monkeypatch.setattr(price_limit, "regular_trading_start_date", lambda code, as_of=None: None)

    signals = _signals(
        "600519",
        [
            {"open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0},
            {"open": 105.0, "high": 105.0, "low": 105.0, "close": 105.0},
        ],
        stock_name="ST贵州茅台",
    )

    assert bool(signals["can_buy"].iloc[1]) is False


def test_backtester_uses_each_bar_name_for_historical_st_limit(monkeypatch) -> None:
    """行情含历史名称时，应按目标 bar 的 ST 身份计算主板涨跌幅。"""
    monkeypatch.setattr(price_limit, "in_no_limit_window", lambda code, as_of=None: False)
    monkeypatch.setattr(price_limit, "regular_trading_start_date", lambda code, as_of=None: None)

    signals = _signals(
        "600519",
        [
            {"open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0, "name": "贵州茅台"},
            {"open": 105.0, "high": 105.0, "low": 105.0, "close": 105.0, "name": "ST贵州茅台"},
        ],
    )

    assert bool(signals["can_buy"].iloc[1]) is False


def test_backtest_node_resolves_stock_name_from_task_or_stock_basic(monkeypatch) -> None:
    import asyncio
    import logging

    from src.nodes.backtest_engine.node import BacktestNode, mongo_manager

    calls = []

    async def find_one(collection, query, projection=None):
        calls.append((collection, query, projection))
        return {"name": "ST贵州茅台"}

    monkeypatch.setattr(mongo_manager, "find_one", find_one)
    node = SimpleNamespace(logger=logging.getLogger(__name__))

    from_task = asyncio.run(
        BacktestNode._resolve_stock_name(node, "600519.SH", {"stock_name": "ST任务名称"})
    )
    from_database = asyncio.run(BacktestNode._resolve_stock_name(node, "600519.SH", {}))

    assert from_task == "ST任务名称"
    assert from_database == "ST贵州茅台"
    assert calls == [("stock_basic", {"ts_code": "600519.SH"}, {"name": 1, "stock_name": 1})]


def test_backtest_node_passes_resolved_name_into_factor_data(monkeypatch) -> None:
    import asyncio
    import logging

    from src.nodes.backtest_engine import node as backtest_node_module

    async def update_one(*args, **kwargs):
        return None

    async def find_one(*args, **kwargs):
        return {"name": "ST贵州茅台"}

    async def fetch_price_data(*args, **kwargs):
        return pd.DataFrame(
            {
                "open": [100.0],
                "high": [100.0],
                "low": [100.0],
                "close": [100.0],
                "volume": [1_000.0],
            },
            index=pd.to_datetime(["2026-09-01"]),
        )

    monkeypatch.setattr(backtest_node_module.mongo_manager, "update_one", update_one)
    monkeypatch.setattr(backtest_node_module.mongo_manager, "find_one", find_one)
    node = object.__new__(backtest_node_module.BacktestNode)
    node.logger = logging.getLogger(__name__)
    node._fetch_price_data = fetch_price_data

    captured = {}

    class FakeBacktester:
        def __init__(self, config):
            pass

        def run(self, factor_data):
            captured["stock_name"] = factor_data.stock_name
            return SimpleNamespace(success=True, error_message=None)

    class FakeAnalyzer:
        def analyze(self, result):
            return SimpleNamespace(total_return_pct=0.0, sharpe_ratio=0.0, max_drawdown_pct=0.0)

        def generate_report(self, result, metrics):
            return {"success": True}

    monkeypatch.setattr(backtest_node_module, "VectorizedBacktester", FakeBacktester)
    monkeypatch.setattr(backtest_node_module, "PerformanceAnalyzer", FakeAnalyzer)

    report = asyncio.run(
        node._execute_backtest(
            {
                "task_id": "st-name-backtest",
                "ts_code": "600519.SH",
                "start_date": "20260901",
                "end_date": "20260901",
                "auto_technical": False,
            }
        )
    )

    assert captured["stock_name"] == "ST贵州茅台"
    assert report["success"] is True


def test_backtester_applies_ipo_exemption_by_historical_target_date(monkeypatch) -> None:
    """回测期覆盖历史 IPO 时，按回测日期计算豁免，不能用当前日期跳过上市规则。"""
    requested_dates = []

    def regular_start(code, as_of=None):
        requested_dates.append(as_of)
        return date(2024, 1, 4)

    monkeypatch.setattr(price_limit, "regular_trading_start_date", regular_start)
    dates = pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04"])
    signals = _signals(
        "600519",
        [
            {"open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0},
            {"open": 150.0, "high": 150.0, "low": 150.0, "close": 150.0},
            {"open": 165.0, "high": 165.0, "low": 165.0, "close": 165.0},
        ],
        index=dates,
    )

    assert requested_dates == [dates[0]]
    assert bool(signals["can_buy"].iloc[1]) is True  # IPO 豁免期
    assert bool(signals["can_buy"].iloc[2]) is False  # 转常规日 +10% 一字涨停


# ----------------------------------------------------------------------
# 四、带交易所后缀的入参 / 板块优先于 ST / 科创板 689
# ----------------------------------------------------------------------
@pytest.mark.parametrize(
    "code,expected",
    [
        ("600519", 0.10), ("600519.SH", 0.10), ("000001.SZ", 0.10), ("605100.SH", 0.10),
        ("300750", 0.20), ("300750.SZ", 0.20), ("301686.SZ", 0.20),
        ("688001", 0.20), ("689009", 0.20), ("689009.SH", 0.20),
        ("920748", 0.30), ("920748.BJ", 0.30), ("430047.BJ", 0.30),
        ("AAPL", None),
    ],
)
def test_limit_rate_tolerates_exchange_suffix(code: str, expected) -> None:
    """Tushare 风格带后缀代码必须与裸码同口径。

    否则 get_market_for_stock 对带后缀码返回 None，会被当成「非 A 股 = 无涨跌停」，
    回测链路（ts_code 形如 600519.SH）的涨跌停过滤会被静默关闭。
    """
    from src.services.kronos.service import resolve_price_limit_rate

    assert resolve_price_limit_rate(code) == expected


def test_price_limit_with_suffixed_code(monkeypatch) -> None:
    monkeypatch.setattr(price_limit, "in_no_limit_window", lambda code, as_of=None: False)
    assert price_limit.board_limit_rate("600519.SH") == 0.10
    assert price_limit.limit_prices("920748.BJ", 100.0) == (130.0, 70.0)
    assert price_limit.limit_prices("300750.SZ", 100.0) == (120.0, 80.0)


def test_star_689_counts_as_kc_cy() -> None:
    """科创板 689 号段（存托凭证）同为 ±20%，此前被当主板 ±10%。"""
    from data_provider.base import is_kc_cy_stock

    assert is_kc_cy_stock("689009") is True
    assert is_kc_cy_stock("689009.SH") is True
    assert is_kc_cy_stock("688001") is True
    assert is_kc_cy_stock("605100") is False


def test_board_precedes_st() -> None:
    """创业板/科创板/北交所的 ST 不因 ST 收窄，只有沪深主板 ST 为 ±5%。"""
    from src.services.kronos.service import resolve_price_limit_rate

    assert resolve_price_limit_rate("300750", "ST某某") == 0.20
    assert resolve_price_limit_rate("688001", "*ST某某") == 0.20
    assert resolve_price_limit_rate("920748", "ST某某") == 0.30
    assert resolve_price_limit_rate("600519", "ST某某") == 0.05
    assert resolve_price_limit_rate("600519") == 0.10


def test_backtester_limit_check_works_with_suffixed_symbol(monkeypatch) -> None:
    """回归：回测链路传带后缀 ts_code（600519.SH）时涨跌停检查必须仍然生效。"""
    monkeypatch.setattr(price_limit, "in_no_limit_window", lambda code, as_of=None: False)
    monkeypatch.setattr(price_limit, "regular_trading_start_date", lambda code, as_of=None: None)

    signals = _signals(
        "600519.SH",
        [
            {"open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0},
            {"open": 110.0, "high": 110.0, "low": 110.0, "close": 110.0},  # 一字涨停
        ],
    )
    assert bool(signals["can_buy"].iloc[1]) is False


def test_gem_suffixed_12pct_open_is_buyable(monkeypatch) -> None:
    """回归同类：创业板带后缀代码 +12% 开盘（未到 ±20%）应可买入。"""
    monkeypatch.setattr(price_limit, "in_no_limit_window", lambda code, as_of=None: False)
    monkeypatch.setattr(price_limit, "regular_trading_start_date", lambda code, as_of=None: None)

    signals = _signals(
        "300750.SZ",
        [
            {"open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0},
            {"open": 112.0, "high": 112.0, "low": 112.0, "close": 112.0},
        ],
    )
    assert bool(signals["can_buy"].iloc[1]) is True


def test_listing_cache_reloads_across_days(monkeypatch) -> None:
    """上市日缓存跨自然日自动重载，避免长驻进程一直用启动当天的快照。"""
    calls = {"n": 0}

    def fake_load():
        calls["n"] += 1
        return ({"600519": 100 * calls["n"]}, {})

    monkeypatch.setattr(price_limit, "_load_from_warehouse", fake_load)
    price_limit.reset_cache()
    try:
        assert price_limit.listing_elapsed_days("600519") == 100
        assert price_limit.listing_elapsed_days("600519") == 100  # 命中缓存，不重复加载
        assert calls["n"] == 1

        monkeypatch.setattr(price_limit, "_CACHE_DATE", date(2000, 1, 1))  # 模拟跨日
        assert price_limit.listing_elapsed_days("600519") == 200
        assert calls["n"] == 2
    finally:
        price_limit.reset_cache()


def test_regular_start_date_uses_historical_backtest_anchor(monkeypatch) -> None:
    """当前已是老股、历史区间却覆盖 IPO 时，锚定回测日期仍应计算豁免终点。"""
    from src.core import trading_calendar

    listing = date(2024, 1, 2)
    expected_regular_start = date(2024, 1, 10)
    calls = []
    monkeypatch.setattr(price_limit, "_ELAPSED_DAYS", {"300750": 700})
    monkeypatch.setattr(price_limit, "_LISTING_DATES", {"300750": listing})
    monkeypatch.setattr(price_limit, "_CACHE_DATE", date.today())

    def nth_trading_day(market, start, ordinal):
        calls.append((market, start, ordinal))
        return expected_regular_start

    monkeypatch.setattr(trading_calendar, "nth_trading_day", nth_trading_day)

    assert price_limit.regular_trading_start_date("300750") is None
    assert price_limit.regular_trading_start_date("300750", as_of=listing) == expected_regular_start
    assert calls == [("cn", listing, 6)]


# ----------------------------------------------------------------------
# 五、未来日期（T+1 入场日 / 预测日）：上市交易日数必须向前计数
# ----------------------------------------------------------------------
def _future_day(offset: int) -> date:
    """生效交易日起第 offset 个交易日（1 = 生效交易日当天）。"""
    from src.core.trading_calendar import get_effective_trading_date, nth_trading_day

    return nth_trading_day("cn", get_effective_trading_date("cn"), offset)


def _install_warehouse(monkeypatch, *, code: str, elapsed: int, listing: date) -> None:
    """注入假的上市日辅助表，让真实的窗口判定逻辑跑起来（不碰仓库/ duckdb）。"""
    monkeypatch.setattr(
        price_limit, "_load_from_warehouse", lambda: ({code: elapsed}, {code: listing})
    )
    price_limit.reset_cache()


def test_elapsed_days_count_forward_for_future_dates(monkeypatch) -> None:
    """``as_of`` 为未来日期时必须向前数，否则未来第 N 个交易日会沿用今天的交易日数。"""
    effective = _future_day(1)
    _install_warehouse(monkeypatch, code="301686", elapsed=3, listing=effective)
    try:
        assert price_limit.listing_elapsed_days("301686") == 3
        assert price_limit.listing_elapsed_days("301686", effective) == 3
        assert price_limit.listing_elapsed_days("301686", _future_day(2)) == 4
        assert price_limit.listing_elapsed_days("301686", _future_day(3)) == 5
        assert price_limit.listing_elapsed_days("301686", _future_day(4)) == 6
    finally:
        price_limit.reset_cache()


def test_future_sixth_trading_day_leaves_the_no_limit_window(monkeypatch) -> None:
    """第 5 个交易日豁免、第 6 个交易日恢复 ±20%，不再显示无限涨跌。"""
    effective = _future_day(1)
    _install_warehouse(monkeypatch, code="301686", elapsed=3, listing=effective)
    try:
        fifth = _future_day(3)
        sixth = _future_day(4)
        assert price_limit.listing_elapsed_days("301686", fifth) == 5
        assert price_limit.in_no_limit_window("301686", fifth) is True
        assert price_limit.limit_prices("301686", 100.0, as_of=fifth) == (None, None)

        assert price_limit.listing_elapsed_days("301686", sixth) == 6
        assert price_limit.in_no_limit_window("301686", sixth) is False
        assert price_limit.limit_prices("301686", 100.0, as_of=sixth) == (120.0, 80.0)
    finally:
        price_limit.reset_cache()


def _entry_price_on(date_value, code: str):
    from src.core.backtest_engine import BacktestEngine, EvaluationConfig
    from src.core.trading_calendar import get_effective_trading_date

    bar = SimpleNamespace(date=date_value, open=120.0, high=120.0, low=120.0, close=120.0)
    result = BacktestEngine.evaluate_single(
        operation_advice="买入",
        analysis_date=get_effective_trading_date("cn"),
        start_price=100.0,
        forward_bars=[bar],
        stop_loss=None,
        take_profit=None,
        config=EvaluationConfig(eval_window_days=1),
        stock_code=code,
    )
    return result.get("simulated_entry_price")


def test_t1_entry_on_future_sixth_day_is_blocked_by_real_limit(monkeypatch) -> None:
    """未来第 6 个交易日遇一字板（+20%）：修复后按 ±20% 拦下，修复前按无限涨跌放行。"""
    effective = _future_day(1)
    sixth = _future_day(4)
    _install_warehouse(monkeypatch, code="301686", elapsed=3, listing=effective)
    try:
        assert _entry_price_on(sixth, "301686") is None

        # 旧行为对照：未来日期一律沿用「今天」的交易日数 → 第 6 天仍被当成窗口内
        monkeypatch.setattr(price_limit, "listing_elapsed_days", lambda code, as_of=None: 3)
        assert _entry_price_on(sixth, "301686") == 120.0
    finally:
        price_limit.reset_cache()
