# -*- coding: utf-8 -*-
"""现有预测能力的薄适配器（不改变原服务调用语义）。"""
from __future__ import annotations

from typing import Any, Mapping

from src.services.predictors.protocol import (
    PredictionContext,
    PredictionEnvelope,
    build_prediction_id,
)


def _normalize_bar(row: Any) -> dict[str, Any]:
    if isinstance(row, Mapping):
        return dict(row)
    return {
        key: getattr(row, key, None)
        for key in (
            "date", "trade_date", "open", "high", "low", "close", "volume",
            "name", "stock_name",
        )
    }


class DecisionAssistPredictor:
    """把 ``build_decision_assist`` 包装成统一 Predictor。"""

    name = "decision_assist"

    def predict(self, context: PredictionContext) -> PredictionEnvelope:
        from src.services.trading_decision_assist import build_decision_assist

        bars = [_normalize_bar(row) for row in context.bars]
        extras = context.extras or {}
        stock_name = context.stock_name or extras.get("stock_name") or extras.get("name")
        raw = build_decision_assist(
            bars,
            context.code,
            mode=context.mode,
            horizon=context.horizon,
            latest_price=extras.get("latest_price"),
            name=stock_name,
        )
        prediction_id = build_prediction_id(
            predictor=self.name,
            code=context.code,
            target_date=context.target_date,
            bars=bars,
            payload={
                "mode": context.mode,
                "horizon": context.horizon,
                "stock_name": stock_name,
            },
        )
        confidence = None
        conf = raw.get("confidence") or {}
        if isinstance(conf, Mapping):
            try:
                confidence = float(conf.get("score"))
            except (TypeError, ValueError):
                confidence = None
        direction = raw.get("direction") or {}
        return PredictionEnvelope(
            prediction_id=prediction_id,
            predictor=self.name,
            code=context.code,
            target_date=context.target_date or raw.get("target_date"),
            available=bool(raw.get("available")),
            confidence=confidence,
            abstain=bool(direction.get("abstain", True)),
            direction=str(direction.get("signal") or direction.get("direction") or "") or None,
            values={
                key: raw.get(key)
                for key in ("target_price", "upside_pct", "downside_pct", "up_probability")
            },
            evidence={"method": raw.get("method"), "inputs": raw.get("inputs")},
            warnings=[raw.get("reason")] if raw.get("reason") else [],
        )


def register_builtin_predictors(registry) -> None:
    """注册零副作用的薄适配器；Kronos 预测继续走原服务，待后续版本适配。"""
    registry.register(DecisionAssistPredictor(), replace=True)
