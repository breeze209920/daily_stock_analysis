# -*- coding: utf-8 -*-
"""精选门禁（K线引擎空头旗标一票否决）与 ML 资金流拟合数值守卫测试。"""

from __future__ import annotations

import unittest
from datetime import date, timedelta

import numpy as np
import pandas as pd

from src.services.market_scan_service import (
    _has_kline_bearish_flag,
    _steady_filter,
    _yaogu_filter,
)
from src.services.quant.local_ml_engine import LocalMLEngine


def _candidate(**overrides) -> dict:
    """构造通过 yaogu/steady 各项数值门槛的候选（门禁测试只关注旗标拦截）。"""
    base = {
        "code": "600000",
        "name": "测试股",
        "score": 80.0,
        "momentum5": 20.0,
        "momentum20": 25.0,
        "vol_ratio": 3.0,
        "rsi14": 65.0,
        "turnover_avg5": 10.0,
        "turnover_latest": 12.0,
        "limit_up_count": 1,
        "volatility30": 0.12,
        "golden_crosses": 4,
        "ma5": 11.0,
        "ma10": 10.0,
        "ma20": 9.0,
        "ma60": 8.0,
        "max_drawdown_20": 8.0,
        "consecutive_up": 2,
        "consecutive_above_ma5": 4,
        "reason": "量化综合评分优异",
        "features": [],
    }
    base.update(overrides)
    return base


class KlineBearishFlagTestCase(unittest.TestCase):
    def test_flag_detected_in_features(self) -> None:
        c = _candidate(features=["🔥 K线形态强共振买点", "⚠️ K线引擎提示减仓/观望", "🤖 ML看涨(胜率69.9%)"])
        self.assertTrue(_has_kline_bearish_flag(c))

    def test_flag_detected_in_reason(self) -> None:
        c = _candidate(reason="K线引擎空头确认(RR=1.2x)，规避", features=[])
        self.assertTrue(_has_kline_bearish_flag(c))

    def test_no_flag_for_bullish(self) -> None:
        c = _candidate(features=["🔥 K线形态强共振买点(RR=2.1x)", "🤖 ML看涨(胜率69.9%)"])
        self.assertFalse(_has_kline_bearish_flag(c))

    def test_no_flag_for_plain(self) -> None:
        c = _candidate(features=["有效突破20日新高"])
        self.assertFalse(_has_kline_bearish_flag(c))


class YaoguGateTestCase(unittest.TestCase):
    def test_kline_reduce_flag_excluded(self) -> None:
        """K线引擎减仓/观望 + ML 看涨的候选不得进入妖股精选（核心引擎优先）。"""
        candidates = [
            _candidate(
                code="603887",
                features=["⚠️ K线引擎提示减仓/观望", "🤖 ML看涨(胜率69.9%)"],
                reason="⚠️ K线引擎提示减仓/观望、🤖 ML看涨(胜率69.9%)",
            ),
            _candidate(code="600001"),  # 无旗标，应通过
        ]
        yaogu = _yaogu_filter(candidates)
        self.assertEqual([c["code"] for c in yaogu], ["600001"])

    def test_kline_sell_flag_excluded(self) -> None:
        candidates = [_candidate(features=["K线引擎空头确认(RR=1.2x)，规避"])]
        self.assertEqual(_yaogu_filter(candidates), [])

    def test_steady_gate_also_blocks(self) -> None:
        candidates = [_candidate(features=["⚠️ K线引擎提示减仓/观望"], code="600002")]
        self.assertEqual(_steady_filter(candidates), [])


class CrossVetoGateTestCase(unittest.TestCase):
    def test_yaogu_excludes_retreat_cross(self) -> None:
        """铁律四（高换手低量比，资金撤退）→ 妖股精选一票否决。"""
        candidates = [
            _candidate(code="600100", turnover_cross="高换手低量比（资金撤退）"),
            _candidate(code="600001"),
        ]
        yaogu = _yaogu_filter(candidates)
        self.assertEqual([c["code"] for c in yaogu], ["600001"])

    def test_yaogu_excludes_distribution_cross(self) -> None:
        """铁律三高位（高换手大放量，出货风险）→ 妖股精选一票否决。"""
        candidates = [_candidate(turnover_cross="高位高换手大放量（出货风险）")]
        self.assertEqual(_yaogu_filter(candidates), [])

    def test_steady_gate_also_blocks_cross(self) -> None:
        """稳涨精选同样拦截资金撤退交叉信号。"""
        candidates = [_candidate(code="600002", turnover_cross="高换手低量比（资金撤退）")]
        self.assertEqual(_steady_filter(candidates), [])

    def test_bullish_cross_label_included(self) -> None:
        """追涨型交叉（标准启动）通过门禁并进入标签。"""
        candidates = [_candidate(turnover_cross="换手量比齐升（标准启动）")]
        yaogu = _yaogu_filter(candidates)
        self.assertEqual(len(yaogu), 1)
        self.assertTrue(any("标准启动" in x for x in yaogu[0]["pick_labels"]))


class LocalMlFlowGuardTestCase(unittest.TestCase):
    def test_degenerate_flow_returns_neutral(self) -> None:
        """资金流信号全同值（ptp<1e-9）时 polyfit 不再抛 SVD 异常，返回中性。"""
        closes = [10.0 + i * 0.01 for i in range(70)]
        rows = []
        prev = closes[0]
        for i, c in enumerate(closes):
            rows.append({
                "date": date(2026, 1, 1) + timedelta(days=i),
                "open": prev, "high": c * 1.001, "low": c * 0.999,
                "close": c, "volume": 1_000_000.0,  # 恒定量 → vol_ratio≈1 → flow_signal 全 0
            })
            prev = c
        df = pd.DataFrame(rows)
        engine = LocalMLEngine()
        engine.train_on_history(df)
        details = engine.online_fit_fund_flow(df)
        self.assertEqual(details["inst_dominance"], 0.5)
        self.assertEqual(details["smart_money_flow"], 0.0)

    def test_nan_polyval_fallback(self) -> None:
        """polyfit 产出 NaN 系数时按中性处理，不污染 downstream 判断。"""
        engine = LocalMLEngine()
        engine.flow_coef = np.array([np.nan, 1.0])
        closes = [10.0 + i * 0.01 for i in range(30)]
        df = pd.DataFrame({
            "date": [date(2026, 1, 1) + timedelta(days=i) for i in range(30)],
            "close": closes,
            "volume": [1_000_000.0] * 30,
        })
        # 走一次预测路径：不抛异常即通过
        try:
            engine.predict_future_trend(df)
        except Exception as exc:  # noqa: BLE001
            self.fail(f"predict_future_trend 不应抛异常: {exc}")


if __name__ == "__main__":
    unittest.main()
