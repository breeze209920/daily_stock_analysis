from src.nodes.web.market_ticker import select_push_interval
from src.nodes.web.websocket import ConnectionManager


def test_fast_path_is_500ms_for_current_stock_subscriptions():
    assert select_push_interval(1, True) == (0.5, True)
    assert select_push_interval(3, True) == (0.5, True)


def test_medium_path_is_one_second_for_small_watchlists():
    assert select_push_interval(4, True) == (1.0, True)
    assert select_push_interval(20, True) == (1.0, True)


def test_large_watchlist_uses_cached_five_second_path():
    assert select_push_interval(21, True) == (5, False)


def test_non_trading_uses_idle_cadence():
    assert select_push_interval(1, False) == (30, False)


def test_focus_stock_tracking_keeps_one_code_per_user():
    """聚焦意图只影响推送节奏：同一用户切票只保留最新一只，清空后不再快推。"""
    manager = ConnectionManager()
    manager.set_focus_stock("u1", "600519")
    manager.set_focus_stock("u2", "hk00700")
    assert manager.get_focus_stocks() == {"600519", "hk00700"}

    manager.set_focus_stock("u1", "000001")
    assert manager.get_focus_stocks() == {"000001", "hk00700"}

    manager.set_focus_stock("u1", "")
    assert manager.get_focus_stocks() == {"hk00700"}
