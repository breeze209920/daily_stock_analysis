# -*- coding: utf-8 -*-
from __future__ import annotations

from src.utils.sniper_points import (
    derive_sniper_points,
    resolve_sniper_point_values,
)


def test_derive_sniper_points_uses_support_resistance_and_atr() -> None:
    values = derive_sniper_points(
        current_price=100,
        atr=2,
        ma20=95,
        support_levels=["94-95元", 98],
        resistance_levels=[105, "108-110元"],
    )

    assert values == {
        "ideal_buy": 98.0,
        "secondary_buy": 95.0,
        "stop_loss": 95.0,
        "take_profit": 105.0,
    }


def test_derive_sniper_points_keeps_legacy_levels_without_current_price() -> None:
    values = derive_sniper_points(support_levels=[112.3])

    assert values["ideal_buy"] == 112.3
    assert values["stop_loss"] == 112.3
    assert values["secondary_buy"] is None
    assert values["take_profit"] is None


def test_resolve_sniper_point_values_preserves_model_text_and_fills_missing_fields() -> None:
    values = resolve_sniper_point_values(
        {
            "ideal_buy": "98-99元附近",
            "secondary_buy": None,
            "stop_loss": "",
            "take_profit": None,
        },
        fallback_sources=[
            {
                "current_price": 100,
                "dashboard": {
                    "trend_data": {"atr": 2, "ma20": 95},
                    "battle_plan": {
                        "sniper_points": {
                            "stop_loss": None,
                            "take_profit": None,
                        }
                    },
                },
                "support_levels": [95, 98],
                "resistance_levels": [105, 110],
            }
        ],
    )

    assert values == {
        "ideal_buy": "98-99元附近",
        "secondary_buy": "95.0",
        "stop_loss": "95.0",
        "take_profit": "105.0",
    }
