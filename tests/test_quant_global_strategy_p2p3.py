# -*- coding: utf-8 -*-
"""P2 信号落地调度器 / P3 影子运行与复盘的单元测试。"""

import unittest

from src.services.quant.global_strategy import ExitDecision, MonitorSignal
from src.services.quant.global_strategy_dispatch import (
    StrategyAlertDispatcher,
    _identity,
)
from src.services.quant.global_strategy_shadow import (
    ShadowRecord,
    record_shadow,
    replay_and_review,
    settle_outcome,
)


class _FakeAlertService:
    """模拟 AlertService：保留真实归一化入口，create_rule 记录调用。"""

    def __init__(self, fail=False):
        from src.services.alert_service import AlertService

        self._real = AlertService.__new__(AlertService)
        self.created = []
        self.fail = fail

    def _normalize_rule_payload(self, payload, source="api"):
        return self._real._normalize_rule_payload(payload, source=source)

    def create_rule(self, payload):
        if self.fail:
            raise RuntimeError("db down")
        self.created.append(payload)
        return {"id": 100 + len(self.created), "name": payload.get("name")}


class TestShadow(unittest.TestCase):
    def test_record_has_no_future_outcome(self):
        sig = MonitorSignal("600001", "price_move", "warning", 6.0, 5.0, "up", "")
        rec = record_shadow(
            "600001",
            signals=[sig, MonitorSignal("600002", "volume_spike", "info", 3, 2, "up", "")],
            predicted={"high": 10.8, "low": 9.7, "close": 10.2},
            prev_close=10.0,
            target_date="2026-12-14",
        )
        self.assertIsNone(rec.outcome)  # 无未来函数
        self.assertEqual(len(rec.signals), 1)  # 只保留本标的信号
        self.assertEqual(rec.stock_code, "600001")

    def test_settle_is_non_destructive_and_stamps_time(self):
        rec = record_shadow("600001", predicted={"high": 10.8, "low": 9.7})
        settled = settle_outcome(
            rec,
            actual={"high": 10.9, "low": 9.8, "close": 10.4},
            hit_signals=[],
            settled_at=1234567890000,
        )
        self.assertIsNone(rec.outcome)  # 原记录未被修改
        self.assertIsNotNone(settled.outcome)
        self.assertEqual(settled.settled_at, 1234567890000)

    def test_review_hit_false_alarm_missed(self):
        sig_hit = MonitorSignal("600001", "price_move", "warning", 6.0, 5.0, "up", "")
        sig_miss = MonitorSignal("600001", "volume_spike", "warning", 3.0, 2.0, "up", "")
        r1 = record_shadow("600001", signals=[sig_hit, sig_miss])
        ident_hit = "600001|price_move|up|warning"
        settled = settle_outcome(
            r1,
            actual={"high": 10.9, "low": 9.8, "close": 10.4},
            hit_signals=[ident_hit],
            missed_signals=["trend_pivot"],
            settled_at=1000,
        )
        review = replay_and_review([r1, settled])
        self.assertEqual(review["records"]["settled"], 1)
        self.assertEqual(review["records"]["pending"], 1)
        self.assertEqual(review["signals"]["triggered"], 2)
        self.assertEqual(review["signals"]["hit"], 1)
        self.assertEqual(review["signals"]["false_alarm"], 1)
        self.assertEqual(review["signals"]["missed"], 1)
        self.assertEqual(review["signals"]["hit_rate"], 0.5)
        self.assertIn("price_move", review["signals"]["by_scenario"])

    def test_review_ohlc_accuracy_and_suggestions(self):
        rec = record_shadow(
            "600001",
            predicted={"high": 10.5, "low": 9.9, "close": 10.2, "open": 10.0},
            prev_close=10.0,
        )
        settled = settle_outcome(
            rec,
            actual={"high": 10.9, "low": 9.8, "close": 10.4, "open": 10.1},
            hit_signals=[],
            settled_at=2000,
        )
        review = replay_and_review([settled])
        self.assertIsNotNone(review["ohlc_accuracy"])  # 复用了 walk_forward_check
        self.assertIn("calibration_suggestions", review)

    def test_review_no_signals_safe(self):
        review = replay_and_review([])
        self.assertIsNone(review["signals"]["hit_rate"])
        self.assertTrue(review["calibration_suggestions"])

    def test_shadow_record_round_trip(self):
        d = ShadowRecord("600001").to_dict()
        self.assertEqual(ShadowRecord.from_dict(d).stock_code, "600001")


class TestDispatch(unittest.TestCase):
    def test_dry_run_never_writes(self):
        svc = _FakeAlertService()
        d = StrategyAlertDispatcher(svc, authorized=True, target_date="2026-12-14")
        sig = MonitorSignal("600001", "price_move", "warning", 6.0, 5.0, "up", "")
        results = d.dispatch_signals([sig], dry_run=True)
        self.assertEqual(results[0].mode, "dry_run")
        self.assertEqual(len(svc.created), 0)  # 未落库
        self.assertEqual(results[0].lineage["source"], "global_strategy")

    def test_unauthorized_never_writes_even_when_dry_run_false(self):
        svc = _FakeAlertService()
        d = StrategyAlertDispatcher(svc, authorized=False)  # 未授权
        sig = MonitorSignal("600001", "volume_spike", "warning", 3, 2, "up", "")
        res = d.dispatch_signals([sig], dry_run=False)[0]
        self.assertEqual(res.mode, "dry_run")  # 授权门强制只读
        self.assertEqual(len(svc.created), 0)

    def test_authorized_commit_creates_rule_with_id(self):
        svc = _FakeAlertService()
        d = StrategyAlertDispatcher(svc, authorized=True, target_date="2026-12-14")
        sig = MonitorSignal("600001", "price_move", "warning", 6.0, 5.0, "up", "")
        res = d.dispatch_signals([sig], dry_run=False)[0]
        self.assertEqual(res.mode, "created")
        self.assertEqual(res.rule_id, 101)
        self.assertEqual(len(svc.created), 1)
        self.assertEqual(svc.created[0]["source"], "global_strategy")

    def test_idempotency(self):
        svc = _FakeAlertService()
        d = StrategyAlertDispatcher(svc, authorized=True)
        sig = MonitorSignal("600001", "price_move", "warning", 6.0, 5.0, "up", "")
        r1 = d.dispatch_signals([sig], dry_run=False)[0]
        r2 = d.dispatch_signals([sig], dry_run=False)[0]
        self.assertEqual(r1.mode, "created")
        self.assertEqual(r2.mode, "duplicate")
        self.assertEqual(len(svc.created), 1)

    def test_skip_hold_and_unknown_scenario(self):
        svc = _FakeAlertService()
        d = StrategyAlertDispatcher(svc, authorized=True)
        hold = ExitDecision("600001", "hold", "none", "", 1, 9, 10, 10)
        res = d.dispatch_decisions([hold], dry_run=False)[0]
        self.assertEqual(res.mode, "skipped")
        unknown = MonitorSignal("600001", "unknown", "info", 1, 1, "up", "")
        res2 = d.dispatch_signals([unknown], dry_run=False)[0]
        self.assertEqual(res2.mode, "skipped")
        self.assertEqual(len(svc.created), 0)

    def test_error_is_recorded_not_raised(self):
        svc = _FakeAlertService(fail=True)
        d = StrategyAlertDispatcher(svc, authorized=True)
        sig = MonitorSignal("600001", "price_move", "warning", 6.0, 5.0, "up", "")
        res = d.dispatch_signals([sig], dry_run=False)[0]
        self.assertEqual(res.mode, "error")
        self.assertIn("db down", res.detail)
        self.assertEqual(len(d.audit_log()), 1)

    def test_identity_is_stable(self):
        p = {"target": "600001", "alert_type": "price_cross",
             "parameters": {"price": 10.5, "direction": "above"}}
        self.assertEqual(_identity(p), _identity(p))


if __name__ == "__main__":
    unittest.main()
