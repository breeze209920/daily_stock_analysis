# -*- coding: utf-8 -*-
"""Unit tests for the global quant strategy layer.

覆盖：多因子选股（门槛/打分/数量/仓位/风险收益比）、盯盘四类信号、
动态止盈止损各分支（含复用 exit_policy、手动调参）、闭环编排校验与迭代度量。
全部为纯逻辑测试，不碰 DB/网络/时钟。
"""

import unittest
from dataclasses import replace

from src.services.quant.global_strategy import (
    ExitConfig,
    MonitorConfig,
    SelectionConfig,
    evaluate_dynamic_exit,
    evaluate_monitor_signals,
    run_pipeline,
    select_pool,
    validate_inputs,
)


def _candidate(code, **overrides):
    """构造一个默认可通过全部门槛的候选，便于逐项否定测试。"""
    row = {
        "stock_code": code,
        "stock_name": f"股票{code}",
        "target_date": "2026-12-14",
        "anchor_close": 10.0,
        "expected_close": 10.5,
        "expected_pct": 5.0,
        "predicted_high": 10.8,
        "predicted_low": 9.8,
        "composite_score": 70.0,
        "prob_up": 0.7,
        "fill_prob": 0.8,
        "amplitude_pct": 3.0,
        "recent_verified": 4,
        "recent_accurate_pct": 75.0,
        "recent_precise_pct": 60.0,
        "engine_tier": "kronos",
        "degraded": False,
    }
    row.update(overrides)
    return row


class SelectPoolTestCase(unittest.TestCase):
    def test_selects_quality_candidates(self):
        result = select_pool([_candidate("000001"), _candidate("000002")])
        self.assertEqual(result.status, "ok")
        self.assertEqual(len(result.pool), 2)
        for verdict in result.pool:
            self.assertEqual(verdict.status, "selected")
            self.assertGreater(verdict.total_score, 0)
            self.assertIn("strength", verdict.factors)
            self.assertTrue(verdict.reasons)

    def test_rejects_low_expected_pct(self):
        result = select_pool([_candidate("000001", expected_pct=0.5)])
        self.assertEqual(result.status, "no_candidates")
        self.assertGreater(result.rejected_by_gate.get("expected_pct", 0), 0)

    def test_rejects_low_prob_up(self):
        result = select_pool([_candidate("000001", prob_up=0.4)])
        self.assertEqual(result.rejected_by_gate.get("prob_up", 0), 1)

    def test_rejects_low_fill_prob(self):
        result = select_pool([_candidate("000001", fill_prob=0.3)])
        self.assertEqual(result.rejected_by_gate.get("fill_prob", 0), 1)

    def test_rejects_low_accuracy(self):
        result = select_pool([_candidate("000001", recent_accurate_pct=50.0, recent_precise_pct=40.0)])
        self.assertEqual(result.rejected_by_gate.get("accuracy", 0), 1)

    def test_accuracy_accepts_decimal_scale(self):
        result = select_pool([_candidate("000001", recent_accurate_pct=0.75, recent_precise_pct=0.6)])
        self.assertEqual(result.status, "ok")

    def test_excludes_degraded_when_configured(self):
        result = select_pool([_candidate("000001", degraded=True)])
        self.assertEqual(result.status, "no_candidates")
        self.assertGreater(result.rejected_by_gate.get("degraded_tier", 0), 0)

    def test_degraded_allowed_when_disabled(self):
        cfg = replace(SelectionConfig(), exclude_degraded=False)
        result = select_pool([_candidate("000001", degraded=True)], cfg)
        self.assertEqual(result.status, "ok")

    def test_rejects_incomplete_ohlc(self):
        result = select_pool([_candidate("000001", predicted_low=None)])
        self.assertGreater(result.rejected_by_gate.get("incomplete_ohlc", 0), 0)

    def test_rejects_low_risk_reward(self):
        # 预期涨幅 1.1%，下行空间 9%（anchor 10 / low 9.1），rr≈0.12
        result = select_pool([_candidate("000001", expected_pct=1.1, predicted_low=9.1)])
        self.assertGreater(result.rejected_by_gate.get("rr_ratio", 0), 0)

    def test_max_symbols_control(self):
        cfg = replace(SelectionConfig(), max_symbols=2)
        rows = [_candidate(f"00000{i}") for i in range(5)]
        result = select_pool(rows, cfg)
        self.assertEqual(len(result.pool), 2)

    def test_weight_caps(self):
        cfg = replace(SelectionConfig(), max_symbols=2, max_weight_per_symbol=0.15, max_weight_total=0.8)
        rows = [_candidate(f"00000{i}") for i in range(5)]
        result = select_pool(rows, cfg)
        for verdict in result.pool:
            self.assertLessEqual(verdict.weight, 0.15)

    def test_strength_ordering_higher_score_first(self):
        rows = [
            _candidate("000001", composite_score=40.0),
            _candidate("000002", composite_score=90.0),
        ]
        result = select_pool(rows)
        self.assertEqual(result.pool[0].stock_code, "000002")

    def test_empty_and_invalid_input(self):
        self.assertEqual(select_pool([]).status, "no_candidates")
        self.assertEqual(select_pool([{"stock_code": ""}]).status, "invalid_input")

    def test_to_dict_is_serializable(self):
        result = select_pool([_candidate("000001")])
        d = result.to_dict()
        self.assertIsInstance(d["pool"], list)
        self.assertIn("factors", d["pool"][0])


class MonitorSignalsTestCase(unittest.TestCase):
    def test_price_move_severity(self):
        signals = evaluate_monitor_signals([
            {"stock_code": "000001", "change_pct": -6.0, "data_timestamp": "t1"},
            {"stock_code": "000002", "change_pct": 9.0, "data_timestamp": "t1"},
        ])
        by_code = {s.stock_code: s for s in signals}
        self.assertEqual(by_code["000001"].severity, "warning")
        self.assertEqual(by_code["000002"].severity, "critical")
        self.assertEqual(by_code["000001"].scenario, "price_move")

    def test_volume_spike(self):
        signals = evaluate_monitor_signals([
            {"stock_code": "000001", "volume_ratio": 4.0},
        ])
        self.assertEqual(len(signals), 1)
        self.assertEqual(signals[0].scenario, "volume_spike")
        self.assertEqual(signals[0].severity, "critical")

    def test_trend_pivot_up_and_down(self):
        signals = evaluate_monitor_signals([
            {"stock_code": "000001", "ma_fast": 11, "ma_slow": 10, "prev_ma_fast": 9, "prev_ma_slow": 10},
            {"stock_code": "000002", "ma_fast": 9, "ma_slow": 10, "prev_ma_fast": 11, "prev_ma_slow": 10},
        ])
        self.assertEqual(len(signals), 2)
        self.assertEqual(signals[0].direction, "up")
        self.assertEqual(signals[1].direction, "down")

    def test_band_break(self):
        signals = evaluate_monitor_signals([
            {"stock_code": "000001", "last_price": 10.9, "predicted_high": 10.8, "predicted_low": 9.8},
            {"stock_code": "000002", "last_price": 9.7, "predicted_high": 10.8, "predicted_low": 9.8},
        ])
        self.assertEqual(len(signals), 2)
        self.assertTrue(all(s.scenario == "band_break" for s in signals))

    def test_missing_fields_no_signal(self):
        signals = evaluate_monitor_signals([{"stock_code": "000001"}])
        self.assertEqual(signals, [])

    def test_custom_config(self):
        cfg = replace(MonitorConfig(), price_move_warn_pct=2.0)
        signals = evaluate_monitor_signals([{"stock_code": "000001", "change_pct": -3.0}], cfg)
        self.assertEqual(signals[0].severity, "warning")


class DynamicExitTestCase(unittest.TestCase):
    def _position(self, **overrides):
        row = {
            "stock_code": "000001",
            "avg_cost": 10.0,
            "last_price": 10.2,
            "high": 10.3,
            "low": 10.0,
            "predicted_high": 10.8,
            "predicted_low": 9.8,
            "peak_price": 10.3,
        }
        row.update(overrides)
        return row

    def test_hold_when_no_trigger(self):
        d = evaluate_dynamic_exit(self._position())
        self.assertEqual(d.action, "hold")
        self.assertIsNotNone(d.dynamic_stop)
        self.assertIsNotNone(d.dynamic_target)

    def test_break_low_stop(self):
        d = evaluate_dynamic_exit(self._position(last_price=9.7))
        self.assertEqual(d.action, "exit")
        self.assertEqual(d.condition, "break_low")

    def test_break_high_triggers_target_take_profit_and_locks_stop(self):
        # 复用现有语义：触及预测高位=目标位止盈（reduce），同时止损线锁本到成本上方
        d = evaluate_dynamic_exit(self._position(last_price=10.9))
        self.assertEqual(d.action, "reduce")
        self.assertEqual(d.condition, "pred_target_take_profit")
        self.assertGreaterEqual(d.dynamic_stop, 10.0)  # 止损上移到成本上方

    def test_break_high_hold_when_target_disabled(self):
        # 关闭目标位止盈后，突破高位只锁本不卖出（调用方显式关闭的语义）
        cfg = replace(ExitConfig(), pred_target_enabled=False)
        d = evaluate_dynamic_exit(self._position(last_price=10.9), cfg)
        self.assertEqual(d.action, "hold")
        self.assertGreaterEqual(d.dynamic_stop, 10.0)

    def test_chandelier_stop(self):
        d = evaluate_dynamic_exit(self._position(last_price=9.4, peak_price=10.3, predicted_low=8.0))
        self.assertEqual(d.action, "exit")
        self.assertEqual(d.condition, "chandelier")

    def test_fixed_stop_loss(self):
        cfg = replace(ExitConfig(), chandelier_stop_pct=0.5, break_low_stop=False)
        d = evaluate_dynamic_exit(self._position(last_price=9.4, peak_price=9.5), cfg)
        self.assertEqual(d.condition, "stop_loss")

    def test_take_profit_via_reused_exit_policy(self):
        cfg = replace(ExitConfig(), take_profit_pct=0.10)
        d = evaluate_dynamic_exit(self._position(last_price=11.2, high=11.2, peak_price=11.2), cfg)
        self.assertEqual(d.action, "reduce")
        self.assertIn(d.condition, {"take_profit", "pred_target_take_profit"})

    def test_manual_override(self):
        d = evaluate_dynamic_exit(self._position(params={"stop_loss_pct": 0.01}))
        self.assertTrue(d.manual_override)
        self.assertAlmostEqual(d.dynamic_stop, 9.9, places=2)

    def test_manual_break_low_disabled(self):
        d = evaluate_dynamic_exit(self._position(last_price=9.7, params={"break_low_stop": False}))
        self.assertNotEqual(d.condition, "break_low")

    def test_invalid_input(self):
        d = evaluate_dynamic_exit({"stock_code": "000001", "avg_cost": 0, "last_price": 10.0})
        self.assertEqual(d.condition, "invalid_input")

    def test_dynamic_stop_only_moves_up(self):
        # peak 越高，吊灯线越高；绝不低于固定止损
        low_peak = evaluate_dynamic_exit(self._position(peak_price=10.3, last_price=10.3))
        high_peak = evaluate_dynamic_exit(self._position(peak_price=11.5, last_price=10.3))
        self.assertGreater(high_peak.dynamic_stop, low_peak.dynamic_stop)


class PipelineTestCase(unittest.TestCase):
    def test_full_pipeline_ok(self):
        rows = [_candidate("000001"), _candidate("000002")]
        positions = [{"stock_code": "000001", "avg_cost": 10.0, "last_price": 10.2,
                      "change_pct": 6.0, "data_timestamp": "t1"}]
        result = run_pipeline(rows, positions)
        self.assertEqual(result.status, "ok")
        self.assertEqual(len(result.selection.pool), 2)
        self.assertEqual(len(result.monitor_signals), 1)
        self.assertEqual(len(result.exit_decisions), 1)

    def test_validation_detects_mixed_dates(self):
        rows = [_candidate("000001"), _candidate("000002", target_date="2026-12-13")]
        result = run_pipeline(rows, [])
        codes = [v.code for v in result.validation]
        self.assertIn("mixed_target_date", codes)
        self.assertEqual(result.status, "invalid")

    def test_validation_detects_duplicates(self):
        rows = [_candidate("000001"), _candidate("000001")]
        result = run_pipeline(rows, [])
        self.assertIn("duplicate_candidate", [v.code for v in result.validation])

    def test_iteration_metrics(self):
        rows = [_candidate(f"00000{i}") for i in range(6)]
        result = run_pipeline(rows, [])
        self.assertEqual(result.iteration["candidate_count"], 6)
        self.assertEqual(result.iteration["selected_count"], 6)
        self.assertAlmostEqual(result.iteration["coverage_pct"], 100.0)
        self.assertIn("signal_by_severity", result.iteration)
        self.assertIn("explainability", result.iteration)

    def test_to_dict_serializable(self):
        result = run_pipeline([_candidate("000001")], [])
        d = result.to_dict()
        self.assertIn("selection", d)
        self.assertIn("iteration", d)

    def test_validate_inputs_empty(self):
        self.assertEqual(validate_inputs([], []), [])


if __name__ == "__main__":
    unittest.main()
