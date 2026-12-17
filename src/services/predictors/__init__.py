# -*- coding: utf-8 -*-
"""统一预测协议与注册表（阶段 5 智能化前置）。

纯增量模块：不改动 Kronos / quant / decision_assist 的现有调用路径。
新能力通过 :class:`Predictor` 协议接入 :data:`registry`，并由
``prediction_id → outcome → feedback`` 数据契约串联反馈闭环。
"""
from src.services.predictors.bridge import (
    envelope_from_signal,
    prediction_id_for_signal,
)
from src.services.predictors.protocol import (
    PredictionContext,
    PredictionEnvelope,
    Predictor,
    build_prediction_id,
)
from src.services.predictors.registry import PredictorRegistry, registry

__all__ = [
    "PredictionContext",
    "PredictionEnvelope",
    "Predictor",
    "PredictorRegistry",
    "build_prediction_id",
    "registry",
    "envelope_from_signal",
    "prediction_id_for_signal",
]
