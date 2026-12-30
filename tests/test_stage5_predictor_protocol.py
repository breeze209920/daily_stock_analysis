# -*- coding: utf-8 -*-
"""阶段 5 Predictor 协议与反馈闭环契约测试。"""
from __future__ import annotations

import pytest

from src.services.predictors import (
    PredictionContext,
    PredictorRegistry,
    build_prediction_id,
    registry,
)
from src.services.predictors.adapters import DecisionAssistPredictor, register_builtin_predictors
from src.services.predictors.protocol import FeedbackLink


def test_prediction_id_is_stable_and_input_sensitive():
    bars = [
        {"date": "2026-12-15", "close": 10.0},
        {"date": "2026-12-16", "close": 10.5},
    ]
    kwargs = dict(predictor="p", code="000001", target_date="2026-12-17", bars=bars)
    a = build_prediction_id(**kwargs)
    assert a == build_prediction_id(**kwargs)
    assert a != build_prediction_id(**{**kwargs, "code": "000002"})


def test_registry_register_get_and_duplicate_guard():
    local = PredictorRegistry()
    predictor = DecisionAssistPredictor()
    local.register(predictor)
    assert local.get("decision_assist") is predictor
    assert local.names() == ["decision_assist"]
    with pytest.raises(ValueError):
        local.register(predictor)
    local.register(predictor, replace=True)
    with pytest.raises(KeyError):
        local.require("missing")


def test_decision_assist_adapter_with_insufficient_bars():
    result = DecisionAssistPredictor().predict(
        PredictionContext(code="000001", bars=[{"close": 10.0}], mode="short")
    )
    assert result.predictor == "decision_assist"
    assert result.available is False
    assert result.abstain is True
    assert result.warnings


def test_decision_assist_adapter_forwards_stock_name(monkeypatch):
    from src.services import trading_decision_assist

    stock_names = []

    def fake_build_decision_assist(bars, code, **kwargs):
        stock_names.append(kwargs.get("name"))
        return {
            "available": False,
            "reason": "stub",
            "confidence": None,
            "direction": {"abstain": True},
        }

    monkeypatch.setattr(
        trading_decision_assist,
        "build_decision_assist",
        fake_build_decision_assist,
    )
    predictor = DecisionAssistPredictor()
    bars = [{"date": "2026-12-24", "close": 10.0}]
    result = predictor.predict(
        PredictionContext(code="600000", stock_name="ST 测试股", bars=bars)
    )
    other_name_result = predictor.predict(
        PredictionContext(code="600000", stock_name="测试股", bars=bars)
    )

    assert result.available is False
    assert stock_names == ["ST 测试股", "测试股"]
    assert result.prediction_id != other_name_result.prediction_id


def test_global_registry_register_builtin():
    register_builtin_predictors(registry)
    assert "decision_assist" in registry.names()


def test_feedback_link_contract():
    link = FeedbackLink(prediction_id="abc").as_dict()
    assert link["outcome_table"] == "decision_signal_outcomes"
    assert link["feedback_table"] == "decision_signal_feedback"
    assert link["id_column"] == "prediction_id"
