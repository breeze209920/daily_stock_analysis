# -*- coding: utf-8 -*-
"""次日预测口径单测：三选一解析 + 严格不降级。"""

from __future__ import annotations

from typing import Any

import pytest

from src.services.kronos import forecast_mode
from src.services.quant import jiayi_composite_score


def test_get_forecast_mode_defaults_to_kronos(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(forecast_mode.FORECAST_ENGINE_MODE_ENV, raising=False)
    assert forecast_mode.get_forecast_mode() == forecast_mode.MODE_KRONOS
    assert forecast_mode.resolve_forecast_tier() == "panel"


@pytest.mark.parametrize(
    ("raw", "mode", "tier"),
    [
        ("Kronos", "kronos", "panel"),
        (" engine ", "engine", "engine"),
        ("random", "random", "random"),
        ("bogus", "kronos", "panel"),
    ],
)
def test_get_forecast_mode_normalizes(
    monkeypatch: pytest.MonkeyPatch, raw: str, mode: str, tier: str
) -> None:
    monkeypatch.setenv(forecast_mode.FORECAST_ENGINE_MODE_ENV, raw)
    assert forecast_mode.get_forecast_mode() == mode
    assert forecast_mode.resolve_forecast_tier() == tier


def _fail_if_called(name: str):
    def _raise(*_args: Any, **_kwargs: Any) -> None:
        raise AssertionError(f"严格口径下不应调用 {name}")

    return _raise


def test_auto_random_failure_does_not_fall_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(forecast_mode.FORECAST_ENGINE_MODE_ENV, "random")
    monkeypatch.setattr(
        "src.services.kronos.deterministic.fallback_forecast",
        lambda *_a, **_k: {"success": False, "error": "random baseline failed"},
    )
    monkeypatch.setattr(
        "src.services.kronos.deterministic.deterministic_forecast",
        _fail_if_called("deterministic_forecast"),
    )
    monkeypatch.setattr(
        "src.services.kronos.new_listing_prior.prior_forecast",
        _fail_if_called("prior_forecast"),
    )
    err: dict[str, Any] = {}
    assert jiayi_composite_score.predict_ohlc("000001", tier="auto", error_out=err) is None
    assert "random baseline failed" in err.get("reason", "")


def test_auto_engine_failure_does_not_fall_back_to_prior(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(forecast_mode.FORECAST_ENGINE_MODE_ENV, "engine")
    monkeypatch.setattr(
        "src.services.kronos.deterministic.deterministic_forecast",
        lambda *_a, **_k: {"success": False, "error": "engine failed"},
    )
    monkeypatch.setattr(
        "src.services.kronos.new_listing_prior.prior_forecast",
        _fail_if_called("prior_forecast"),
    )
    err: dict[str, Any] = {}
    assert jiayi_composite_score.predict_ohlc("000001", tier="auto", error_out=err) is None
    assert "engine failed" in err.get("reason", "")


def test_auto_kronos_failure_does_not_fall_back_to_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(forecast_mode.FORECAST_ENGINE_MODE_ENV, "kronos")
    monkeypatch.setattr(
        "src.services.kronos.service.forecast_service.forecast_klines",
        lambda *_a, **_k: {"success": False, "error": "kronos failed"},
    )
    monkeypatch.setattr(
        "src.services.kronos.deterministic.deterministic_forecast",
        _fail_if_called("deterministic_forecast"),
    )
    monkeypatch.setattr(
        "src.services.kronos.new_listing_prior.prior_forecast",
        _fail_if_called("prior_forecast"),
    )
    err: dict[str, Any] = {}
    assert jiayi_composite_score.predict_ohlc("000001", tier="auto", error_out=err) is None
    assert "kronos failed" in err.get("reason", "")


def test_market_retention_skips_kronos_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    """Kronos 口径下不做全市场夜间留存，也不允许偷换成引擎口径。"""
    from src.services.kronos import next_day_ledger as ndl

    monkeypatch.setenv(forecast_mode.FORECAST_ENGINE_MODE_ENV, "kronos")
    monkeypatch.setattr(ndl, "_market_codes", lambda **_kwargs: ["600519"])
    out = ndl.run_market_retention(progress_every=0)
    assert out["skipped"] is True
    assert out["reason"] == "kronos_mode_full_market_retention_unsupported"
