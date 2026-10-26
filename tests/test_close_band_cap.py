from src.services.kronos.service import _cap_close_band


def test_close_band_is_capped_by_wick_range_and_max_width():
    """600418: 20% close band around a 7.3% wick range must be trimmed."""
    upper, lower, upper_95, lower_95 = _cap_close_band(
        22.15,
        24.28,
        19.86,
        24.50,
        19.50,
        wick_high=22.50,
        wick_low=20.89,
    )

    width_pct = (upper - lower) / 22.15 * 100.0
    assert width_pct <= 12.01
    assert upper >= 22.15 >= lower
    assert upper_95 >= upper
    assert lower_95 <= lower


def test_close_band_without_wick_input_is_left_unchanged():
    assert _cap_close_band(10.0, 12.0, 8.0, 12.5, 7.5) == (12.0, 8.0, 12.5, 7.5)
