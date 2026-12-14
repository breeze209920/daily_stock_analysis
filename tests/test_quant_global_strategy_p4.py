# -*- coding: utf-8 -*-
"""P4 接入层测试：运行时编排器 + FastAPI 端点。

覆盖四条红线：
1. 默认 dry-run，双授权门缺一不可；
2. 无未来函数：预览阶段影子记录 outcome 必为空；
3. 峰值/动态线只上移且跨实例持久化；
4. 决策—执行分离：全程不引用下单模块。
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient

import api.v1.endpoints.global_strategy as endpoint
from src.services.quant.global_strategy_dispatch import StrategyAlertDispatcher
from src.services.quant.global_strategy_runtime import (
    StrategyRuntime,
    dispatch_enabled_from_env,
)

PREFIX = "/api/v1/global-strategy"


class _FakeAlertService:
    """模拟 AlertService 的两个被调用契约，不碰真实 DB。"""

    def __init__(self) -> None:
        self.created: list[dict[str, Any]] = []

    def _normalize_rule_payload(self, payload: dict[str, Any], *, source: str = "api") -> dict[str, Any]:
        return dict(payload)

    def create_rule(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.created.append(dict(payload))
        return {"id": len(self.created)}


def _make_runtime(data_dir: str | Path, *, dispatch_enabled: bool = True) -> tuple[StrategyRuntime, _FakeAlertService]:
    svc = _FakeAlertService()

    def factory(authorized: bool, target_date: str | None) -> StrategyAlertDispatcher:
        return StrategyAlertDispatcher(
            lambda: svc,
            authorized=authorized,
            target_date=target_date,
        )

    rt = StrategyRuntime(
        data_dir=data_dir,
        dispatcher_factory=factory,
        dispatch_enabled=dispatch_enabled,
        clock=lambda: 1000.0,
    )
    return rt, svc


def _rows() -> list[dict[str, Any]]:
    return [{
        "stock_code": "600000",
        "high": 11.0,
        "low": 10.0,
        "close": 10.5,
        "prob_up": 70.0,
        "fill_prob": 0.5,
        "expected_pct": 2.5,
        "rr_ratio": 2.0,
        "recent_accurate_pct": 80.0,
        "recent_verified": 10,
        "target_date": "2026-12-14",
    }]


def _positions() -> list[dict[str, Any]]:
    return [{
        "stock_code": "600000",
        "avg_cost": 10.0,
        "last_price": 10.5,
        "high": 10.8,
        "low": 10.2,
        "quantity": 1000,
        "data_timestamp": 1000,
    }]


def _predicted() -> dict[str, dict[str, float]]:
    return {"600000": {"open": 10.2, "high": 11.0, "low": 10.0, "close": 10.6}}


class RuntimeTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.rt, self.svc = _make_runtime(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _cycle(self, **kwargs: Any) -> Any:
        return self.rt.run_cycle(
            four_price_rows=_rows(),
            positions=_positions(),
            predicted_by_code=_predicted(),
            target_date="2026-12-14",
            **kwargs,
        )

    def test_default_cycle_is_dry_run_and_has_no_outcome(self) -> None:
        result = self._cycle()
        self.assertFalse(result.dispatch_requested)
        self.assertFalse(result.dispatch_executed)
        self.assertFalse(self.svc.created)

        wrappers = self.rt._shadow_wrappers()
        self.assertEqual(len(wrappers), 1)
        self.assertIsNone(wrappers[0]["record"]["outcome"])
        self.assertIsNone(wrappers[0]["record"]["settled_at"])

    def test_double_gate_blocks_creation_when_server_gate_off(self) -> None:
        rt, svc = _make_runtime(tempfile.mkdtemp(), dispatch_enabled=False)
        result = rt.run_cycle(
            four_price_rows=_rows(),
            positions=_positions(),
            authorized=True,
            dry_run=False,
        )
        self.assertTrue(result.dispatch_requested)
        self.assertFalse(result.dispatch_executed)
        self.assertFalse(svc.created)
        modes = [d["mode"] for d in result.dispatch]
        self.assertNotIn("created", modes)

    def test_authorized_cycle_can_create_rules(self) -> None:
        # 构造可触发信号的持仓（跌破预测低位）
        positions = [{
            "stock_code": "600000", "avg_cost": 12.0, "last_price": 9.5,
            "high": 9.8, "low": 9.2, "quantity": 1000, "data_timestamp": 1000,
        }]
        features = {"600000": {"predicted_low": 10.0, "predicted_high": 11.0}}
        result = self.rt.run_cycle(
            four_price_rows=_rows(),
            positions=positions,
            features=features,
            authorized=True,
            dry_run=False,
        )
        self.assertTrue(result.dispatch_executed)
        self.assertGreater(len(self.svc.created), 0)
        for p in self.svc.created:
            self.assertEqual(p.get("source"), "global_strategy")

    def test_settle_is_non_destructive_and_keeps_missing_pending(self) -> None:
        result = self._cycle()
        before = self.rt._shadow_wrappers()[0]["record"]
        out = self.rt.settle_cycle(
            result.cycle_id,
            {"600000": {"open": 10.2, "high": 10.9, "low": 10.1, "close": 10.55}},
        )
        self.assertEqual(out["settled"], 1)
        after = self.rt._shadow_wrappers()[0]["record"]
        self.assertIsNone(before["outcome"])
        self.assertIsNotNone(after["outcome"])
        self.assertIsNotNone(after["settled_at"])

        miss = self.rt.settle_cycle(result.cycle_id, {})
        self.assertEqual(miss["pending"], 1)

    def test_peak_state_only_moves_up_and_persists(self) -> None:
        first = self._cycle()
        self.assertAlmostEqual(
            self.rt.state_snapshot()["600000"]["peak_price"], 10.5
        )
        # 新实例读同一目录，模拟跨进程重启
        reloaded, _ = _make_runtime(self.tmp.name)
        self.assertAlmostEqual(
            reloaded.state_snapshot()["600000"]["peak_price"], 10.5
        )
        lower = [{
            "stock_code": "600000", "avg_cost": 10.0, "last_price": 9.0,
            "high": 9.5, "low": 8.8, "quantity": 1000, "data_timestamp": 1001,
        }]
        reloaded.run_cycle(four_price_rows=_rows(), positions=lower)
        self.assertAlmostEqual(
            reloaded.state_snapshot()["600000"]["peak_price"], 10.5
        )
        self.assertEqual(len(reloaded.list_cycles()), 2)
        self.assertGreater(first.created_at_ms, 0)

    def test_dedup_suppression_reaches_review(self) -> None:
        pos = [{
            "stock_code": "600000", "avg_cost": 12.0, "last_price": 9.5,
            "high": 9.8, "low": 9.2, "quantity": 1000, "data_timestamp": 1000,
        }]
        feats = {"600000": {"predicted_low": 10.0, "predicted_high": 11.0}}
        a = self.rt.run_cycle(four_price_rows=_rows(), positions=pos, features=feats)
        b = self.rt.run_cycle(four_price_rows=_rows(), positions=pos, features=feats)
        self.assertGreater(a.review["signals"]["total"], 0)
        self.assertGreater(
            b.review["signals"]["dedup_suppressed"], 0,
            "第二次同信号应被冷却抑制，并计入复盘",
        )

    def test_env_gate_parsing(self) -> None:
        import os
        from unittest.mock import patch

        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(dispatch_enabled_from_env())
        with patch.dict(os.environ, {"GLOBAL_STRATEGY_DISPATCH_ENABLED": "TRUE"}):
            self.assertTrue(dispatch_enabled_from_env())


class ApiTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.rt, self.svc = _make_runtime(self.tmp.name)
        self.previous = endpoint._RUNTIME
        endpoint._RUNTIME = self.rt
        app = FastAPI()
        app.include_router(endpoint.router, prefix=PREFIX)
        self.client = TestClient(app)

    def tearDown(self) -> None:
        endpoint._RUNTIME = self.previous
        self.tmp.cleanup()

    def _body(self, **overrides: Any) -> dict[str, Any]:
        body: dict[str, Any] = {
            "four_price_rows": _rows(),
            "positions": _positions(),
            "predicted_by_code": _predicted(),
            "target_date": "2026-12-14",
        }
        body.update(overrides)
        return body

    def test_cycle_settle_review_audit_roundtrip(self) -> None:
        resp = self.client.post(f"{PREFIX}/cycles", json=self._body())
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data["status"], "ok")
        self.assertFalse(data["dispatch_executed"])
        cycle_id = data["cycle_id"]

        self.assertEqual(self.client.get(f"{PREFIX}/cycles").status_code, 200)
        settled = self.client.post(
            f"{PREFIX}/cycles/{cycle_id}/settle",
            json={"actual_by_code": {"600000": {"open": 10.2, "high": 10.9, "low": 10.1, "close": 10.55}}},
        )
        self.assertEqual(settled.status_code, 200)
        self.assertEqual(settled.json()["settled"], 1)

        self.assertEqual(self.client.get(f"{PREFIX}/review").status_code, 200)
        self.assertEqual(self.client.get(f"{PREFIX}/review?cycle_id={cycle_id}").status_code, 200)
        self.assertIn("600000", self.client.get(f"{PREFIX}/state").json())
        self.assertGreaterEqual(len(self.client.get(f"{PREFIX}/audit").json()), 1)
        cfg = self.client.get(f"{PREFIX}/config").json()
        self.assertIn("server_dispatch_gate", cfg)
        self.assertIn("principles", cfg)

    def test_api_does_not_accept_outcome_in_preview(self) -> None:
        body = self._body(outcome={"600000": {"close": 99.0}})
        resp = self.client.post(f"{PREFIX}/cycles", json=body)
        self.assertEqual(resp.status_code, 200)
        self.assertIsNone(self.rt._shadow_wrappers()[0]["record"]["outcome"])

    def test_settle_unknown_cycle_returns_404(self) -> None:
        resp = self.client.post(
            f"{PREFIX}/cycles/not-exist/settle", json={"actual_by_code": {}}
        )
        self.assertEqual(resp.status_code, 404)

    def test_payload_and_config_validation(self) -> None:
        rows = [{"stock_code": f"{i:06d}"} for i in range(5001)]
        too_big = self.client.post(
            f"{PREFIX}/cycles", json={"four_price_rows": rows}
        )
        self.assertEqual(too_big.status_code, 400)

        bad_cfg = self.client.post(
            f"{PREFIX}/cycles", json=self._body(selection={"not_a_field": 1})
        )
        self.assertEqual(bad_cfg.status_code, 400)

    def test_api_authorized_still_respects_server_gate(self) -> None:
        rt, svc = _make_runtime(tempfile.mkdtemp(), dispatch_enabled=False)
        endpoint._RUNTIME = rt
        resp = self.client.post(
            f"{PREFIX}/cycles", json=self._body(authorized=True, dry_run=False)
        )
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(resp.json()["dispatch_executed"])
        self.assertFalse(svc.created)


if __name__ == "__main__":  # pragma: no cover
    unittest.main()
