# -*- coding: utf-8 -*-
"""Quant Lab：可独立运行的 A 股量化分析与策略验证工具链。

定位
----
本子包不接入 LLM、不依赖数据源与数据库，只吃**本地 OHLCV 日线**，把四件事串成闭环：

1. ``predictor``：用仓库既有的 ``KLinePredictor`` 信号与 ``ohlc_forecast`` 四价口径，
   产出下一交易日的开/高/低/收预测（纯技术面，可离线复现）；
2. ``feedback``：把预测四价与真实四价的偏差、以及各维度方向命中率，折算成
   **有界、可解释**的强度权重步进；
3. ``strength``：标的强度打分模型（趋势 / 动量 / 量能 / 波动四维加权），
   权重状态落盘后可被后续运行持续迭代；
4. ``walkforward``：滚动前推验证，给出 MAPE、四价命中率、方向命中率与定级分布。

设计约束
--------
- 指标公式一律委托 ``src.utils.indicators``（全仓唯一实现点），不另写一套；
- 四价预测委托 ``src.services.ohlc_forecast.build_ohlc_forecast``，不复制涨跌停/包络逻辑；
- 偏差校验委托 ``src.services.ohlc_forecast.verify_forecast``；
- 权重更新只做有界步进（单维 ±0.04，区间 [0.05, 0.60] 且归一），默认不自动落盘。

用法
----
    python -m src.quant_lab --input data/quant_lab/bars/600519.csv
    python -m src.quant_lab --code 600519 --apply-weights
"""

from __future__ import annotations

from .cross_section import Candidate, CrossSectionConfig, rank_candidates, score_candidate
from .data import load_bars, normalize_frame
from .portfolio_backtest import run_portfolio_backtest
from .predictor import forecast_next, signal_snapshot
from .risk_gate import RiskConfig, evaluate_entry, evaluate_exit
from .strength import (
    DEFAULT_WEIGHTS,
    DIMENSIONS,
    composite,
    dimension_scores,
    load_weights,
    save_weights,
)
from .symbol_baselines import estimate_baseline, per_symbol_thresholds
from .walkforward import run_walkforward

__all__ = [
    "Candidate",
    "CrossSectionConfig",
    "DIMENSIONS",
    "DEFAULT_WEIGHTS",
    "RiskConfig",
    "composite",
    "dimension_scores",
    "estimate_baseline",
    "evaluate_entry",
    "evaluate_exit",
    "forecast_next",
    "load_bars",
    "load_weights",
    "normalize_frame",
    "per_symbol_thresholds",
    "rank_candidates",
    "run_portfolio_backtest",
    "score_candidate",
    "run_walkforward",
    "save_weights",
    "signal_snapshot",
]
