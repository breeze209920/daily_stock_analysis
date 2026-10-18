from src.nodes.web.market_ticker import select_push_interval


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
