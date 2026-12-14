# -*- coding: utf-8 -*-
"""P1 数据接入 / 动态线状态 / 信号桥接与复盘的单元测试。"""

import unittest

from src.services.quant.global_strategy import (
    ExitDecision,
    MonitorSignal,
    PipelineResult,
    SelectionConfig,
    SelectionResult,
    ValidationIssue,
    evaluate_dynamic_exit,
    run_pipeline,
    select_pool,
)
from src.services.quant.global_strategy_adapters import (
    adapt_four_price_rows,
    adapt_positions,
    adaptive_fill_prob_floor,
    high_precision_selection_config,
)
from src.services.quant.global_strategy_bridge import (
    SignalDeduplicator,
    build_iteration_review,
    decision_to_rule_payload,
    signal_to_rule_payload,
)
from src.services.quant.global_strategy_state import (
    InMemoryStateStore,
    JsonFileStateStore,
    PeakState,
    advance_peaks,
    sync_position_with_state,
)


def _rank_row(code="600001", **overrides):
    row = {
        "stock_code": code,
        "stock_name": "测试股",
        "target_date": "2026-12-14",
        "anchor_close": 10.0,
        "expected_pct": 5.0,
        "high": 10.8,
        "low": 9.7,
        "composite_score": 88.0,
        "prob_up": 68.8,
        "fill_prob": 49.0,
        "amplitude_pct": 8.0,
        "recent_verified": 3,
        "recent_accurate_pct": 66.67,
        "recent_precise_pct": 50.0,
        "engine_tier": "kronos",
    }
    row.update(overrides)
    return row


class TestAdapters(unittest.TestCase):
    def test_four_price_field_mapping_flat_precision(self):
        out = adapt_four_price_rows([_rank_row()])
        c = out[0]
        self.assertEqual(c["predicted_high"], 10.8)
        self.assertEqual(c["predicted_low"], 9.7)
        self.assertEqual(c["recent_accurate_pct"], 66.67)  # 平铺字段
        self.assertEqual(c["prob_up"], 68.8)  # 百分数原样透传，内核负责归一化
        self.assertIn("_source_row", c)

    def test_four_price_nested_precision_fallback(self):
        row = _rank_row()
        for k in ("recent_verified", "recent_accurate_pct", "recent_precise_pct"):
            row.pop(k, None)
        row["recent_accuracy"] = {"verified": 4, "accurate_pct": 75.0, "precise_pct": 60.0}
        c = adapt_four_price_rows([row])[0]
        self.assertEqual(c["recent_verified"], 4)
        self.assertEqual(c["recent_accurate_pct"], 75.0)

    def test_four_price_missing_code_kept_for_explicit_reject(self):
        row = _rank_row(stock_code=None, symbol="")
        c = adapt_four_price_rows([row])[0]
        self.assertFalse(str(c.get("stock_code") or "").strip())

    def test_adapt_positions_merges_quotes_and_feature(self):
        positions = [{"symbol": "600001", "avg_cost": 9.5, "last_price": 9.9, "updated_at": "T1"}]
        quotes = {"600001": {"price": 10.1, "high": 10.3, "low": 9.9, "pct_change": 2.5}}
        feature = {"600001": {"vol_ratio": 3.2, "pred_high": 10.8, "pred_low": 9.7}}
        p = adapt_positions(positions, quotes=quotes, feature=feature)[0]
        self.assertEqual(p["stock_code"], "600001")
        self.assertEqual(p["last_price"], 10.1)
        self.assertEqual(p["change_pct"], 2.5)
        self.assertEqual(p["volume_ratio"], 3.2)
        self.assertEqual(p["predicted_high"], 10.8)
        self.assertEqual(p["data_timestamp"], "T1")

    def test_high_precision_config_relaxes_fill_prob(self):
        cfg = high_precision_selection_config()
        self.assertLess(cfg.min_fill_prob, SelectionConfig().min_fill_prob)
        self.assertEqual(cfg.max_symbols, 8)
        overridden = high_precision_selection_config(min_fill_prob=0.2)
        self.assertEqual(overridden.min_fill_prob, 0.2)

    def test_adaptive_fill_prob_floor_bounded(self):
        rows = [_rank_row(fill_prob=v) for v in [0.0, 0.1, 0.2, 0.9, 1.0]]
        floor = adaptive_fill_prob_floor(rows, percentile=25)
        self.assertGreaterEqual(floor, 0.05)
        self.assertLessEqual(floor, 0.30)
        self.assertEqual(adaptive_fill_prob_floor([]), 0.05)


class TestPeakState(unittest.TestCase):
    def test_peak_only_moves_up(self):
        store = InMemoryStateStore()
        s1 = advance_peaks("600001", 10.5, 9.8, 10.4, store=store,
                           prev_stop=9.5, prev_target=10.8, now_ms=1000)
        self.assertEqual(s1.peak_price, 10.5)
        s2 = advance_peaks("600001", 10.2, 9.9, 10.1, store=store,
                           prev_stop=9.0, prev_target=10.9, now_ms=2000)
        self.assertEqual(s2.peak_price, 10.5)  # 未创新高，保持
        self.assertEqual(s2.dynamic_stop, 9.5)  # 止损线不后退
        self.assertEqual(s2.dynamic_target, 10.9)  # 目标位随批次刷新
        self.assertEqual(s2.peak_ts, 1000)

    def test_peak_updates_on_new_high(self):
        store = InMemoryStateStore()
        advance_peaks("600001", 10.5, 9.8, 10.4, store=store, now_ms=1000)
        s2 = advance_peaks("600001", 11.0, 10.2, 10.9, store=store, now_ms=2000)
        self.assertEqual(s2.peak_price, 11.0)
        self.assertEqual(s2.peak_ts, 2000)

    def test_sync_position_never_lowers_peak(self):
        state = PeakState("600001", peak_price=10.5, dynamic_stop=9.5)
        p = sync_position_with_state({"stock_code": "600001", "peak_price": 9.0}, state)
        self.assertEqual(p["peak_price"], 10.5)
        p2 = sync_position_with_state({"stock_code": "600001", "peak_price": 11.0}, state)
        self.assertEqual(p2["peak_price"], 11.0)

    def test_json_store_round_trip_and_atomic(self):
        import os
        import tempfile

        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "sub", "peaks.json")
            store = JsonFileStateStore(path)
            self.assertTrue(os.path.isdir(os.path.dirname(path)))
            advance_peaks("600001", 10.5, None, None, store=store, prev_stop=9.5)
            got = store.get("600001")
            self.assertEqual(got.peak_price, 10.5)
            self.assertEqual(got.dynamic_stop, 9.5)
            self.assertEqual(len(store), 1)
            store.delete("600001")
            self.assertIsNone(store.get("600001"))

    def test_persisted_peak_feeds_dynamic_exit(self):
        store = InMemoryStateStore()
        advance_peaks("600001", 12.0, None, None, store=store, prev_stop=11.0)
        pos = {
            "stock_code": "600001", "avg_cost": 9.0, "last_price": 11.2,
            "high": 11.2, "low": 11.0,
        }
        synced = sync_position_with_state(pos, store.get("600001"))
        d = evaluate_dynamic_exit(synced)
        self.assertEqual(d.peak_price, 12.0)
        self.assertGreaterEqual(d.dynamic_stop, 11.0)


class TestBridge(unittest.TestCase):
    def test_signal_to_rule_payload_types_and_params(self):
        cases = [
            (MonitorSignal("600001", "price_move", "warning", 6.0, 5.0, "up", ""),
             "price_change_percent", {"direction": "up", "change_pct": 6.0}),
            (MonitorSignal("600001", "volume_spike", "critical", 4.0, 3.5, "up", ""),
             "volume_spike", {"multiplier": 4.0}),
            (MonitorSignal("600001", "trend_pivot", "warning", 0.2, 0.0, "down", ""),
             "ma_price_cross", {"direction": "below", "window": 20}),
            (MonitorSignal("600001", "band_break", "info", 10.9, 10.8, "up", ""),
             "price_cross", {"direction": "above", "price": 10.8}),
        ]
        for signal, expected_type, expected_params in cases:
            p = signal_to_rule_payload(signal)
            self.assertEqual(p["alert_type"], expected_type)
            self.assertEqual(p["target_scope"], "single_symbol")
            self.assertEqual(p["target"], "600001")
            for k, v in expected_params.items():
                self.assertEqual(p["parameters"][k], v)

    def test_payloads_accepted_by_alert_service_normalizer(self):
        """契约测试：桥接 payload 必须能被 AlertService.create_rule 的真实归一化入口接受。"""
        from src.services.alert_service import AlertService

        svc = AlertService.__new__(AlertService)  # 归一化是纯函数，不连 DB
        signals = [
            MonitorSignal("600001", "price_move", "warning", 6.0, 5.0, "up", ""),
            MonitorSignal("600001", "volume_spike", "warning", 2.6, 2.0, "up", ""),
            MonitorSignal("600001", "trend_pivot", "warning", 0.3, 0.0, "up", ""),
            MonitorSignal("600001", "band_break", "info", 10.9, 10.8, "up", ""),
        ]
        payloads = [signal_to_rule_payload(s) for s in signals]
        for p in payloads:
            normalized = svc._normalize_rule_payload(p, source="gs_test")
            self.assertEqual(normalized["target_scope"], "single_symbol")
            self.assertIn("parameters", normalized)

    def test_unknown_scenario_returns_none(self):
        self.assertIsNone(signal_to_rule_payload(MonitorSignal("600001", "unknown", "info", 1, 1, "up", "")))

    def test_decision_to_rule_payload_hold_is_none(self):
        hold = ExitDecision("600001", "hold", "none", "", None, None, None, None)
        self.assertIsNone(decision_to_rule_payload(hold))
        exit_d = ExitDecision("600001", "exit", "stop_loss", "", -5.0, 9.5, None, 10.0)
        p = decision_to_rule_payload(exit_d)
        self.assertEqual(p["alert_type"], "price_cross")
        self.assertEqual(p["parameters"]["direction"], "below")
        self.assertEqual(p["severity"], "critical")

    def test_dedup_cooldown_and_severity_escalation(self):
        clock = {"t": 100.0}
        dedup = SignalDeduplicator(300.0, clock=lambda: clock["t"])
        w = MonitorSignal("600001", "price_move", "warning", 6.0, 5.0, "up", "")
        self.assertTrue(dedup.check(w).accepted)  # 首次放行
        clock["t"] += 10
        self.assertFalse(dedup.check(w).accepted)  # 冷却内抑制
        c = MonitorSignal("600001", "price_move", "critical", 9.0, 8.0, "up", "")
        self.assertTrue(dedup.check(c).accepted)  # 升级穿透
        clock["t"] += 400
        self.assertTrue(dedup.check(w).accepted)  # 冷却过期放行

    def test_build_iteration_review(self):
        pipeline = PipelineResult(
            status="ok",
            selection=SelectionResult("2026-12-14", "ok", evaluated=100),
            monitor_signals=[
                MonitorSignal("600001", "price_move", "warning", 6, 5, "up", ""),
                MonitorSignal("600002", "volume_spike", "info", 2.5, 2, "up", ""),
            ],
            exit_decisions=[
                ExitDecision("600001", "hold", "none", "", 1, 9, 10, 10),
                ExitDecision("600002", "exit", "stop_loss", "", -5, 9, None, 10),
            ],
            validation=[ValidationIssue("missing_timestamp", "warning", "x")],
            iteration={},
        )
        review = build_iteration_review(pipeline, dedup_suppressed=3)
        self.assertEqual(review["signals"]["total"], 2)
        self.assertEqual(review["signals"]["dedup_suppressed"], 3)
        self.assertEqual(review["exits"]["by_action"]["exit"], 1)
        self.assertFalse(review["outcome_backfilled"])
        self.assertIsNone(review["outcome"]["hit_rate"])

        review2 = build_iteration_review(
            pipeline,
            outcomes={"600001": {"hit": True}, "600002": {"hit": False}},
            dedup_suppressed=3,
        )
        self.assertEqual(review2["outcome"]["hit_rate"], 0.5)
        self.assertTrue(review2["calibration_suggestions"])


class TestEndToEnd(unittest.TestCase):
    def test_adapt_select_monitor_state_bridge_pipeline(self):
        # 真实口径样本：prob_up 百分数、精度平铺、fill_prob≈49
        rows = [_rank_row(code=f"60000{i}", composite_score=80 + i, expected_pct=3 + i * 0.2)
                for i in range(1, 12)]
        candidates = adapt_four_price_rows(rows)
        result = select_pool(candidates, high_precision_selection_config())
        self.assertEqual(result.status, "ok")
        self.assertGreater(len(result.pool), 0)

        positions = adapt_positions(
            [{"symbol": "600001", "avg_cost": 9.5, "last_price": 10.6, "updated_at": "T1"}],
            quotes={"600001": {"price": 10.6, "high": 10.8, "low": 10.2, "pct_change": 6.2}},
            feature={"600001": {"vol_ratio": 4.0, "pred_high": 10.8, "pred_low": 9.7}},
        )

        store = InMemoryStateStore()
        state = advance_peaks("600001", 10.8, 10.2, 10.6, store=store, prev_stop=9.5)
        pos = sync_position_with_state(positions[0], state)
        pipeline = run_pipeline(candidates, [pos])

        self.assertEqual(pipeline.status, "ok")
        self.assertGreater(len(pipeline.monitor_signals), 0)
        accepted, suppressed = SignalDeduplicator(300).filter(pipeline.monitor_signals)
        payloads = [signal_to_rule_payload(s) for s in accepted]
        self.assertGreater(sum(1 for p in payloads if p), 0)
        review = build_iteration_review(pipeline, dedup_suppressed=len(suppressed))
        self.assertIn("calibration_suggestions", review)


if __name__ == "__main__":
    unittest.main()
