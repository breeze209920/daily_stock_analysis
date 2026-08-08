# -*- coding: utf-8 -*-
"""THS 自动交易服务端风控单元测试。"""

from __future__ import annotations

import pytest

from src.services.broker.ths_risk_controller import RiskControlError, ThsRiskController


def _ctrl(tmp_path, **kwargs) -> ThsRiskController:
    return ThsRiskController(state_file=str(tmp_path / "risk_state.json"), **kwargs)


class TestRiskLimits:
    def test_single_order_amount_cap(self, tmp_path):
        ctrl = _ctrl(tmp_path, max_amount_per_order=500)
        with pytest.raises(RiskControlError, match="超过上限"):
            ctrl.check_auto_trade("600519", 10, 100, "buy")
        # 等于上限可通过
        ctrl.check_auto_trade("600519", 5, 100, "buy")

    def test_daily_order_limit(self, tmp_path):
        ctrl = _ctrl(
            tmp_path, daily_order_limit=1, max_amount_per_order=50000, daily_amount_limit=100000
        )
        with ctrl.auto_trade_guard("600519", 10, 100, "buy"):
            pass
        with pytest.raises(RiskControlError, match="次数已达上限"):
            with ctrl.auto_trade_guard("600519", 10, 100, "buy"):
                pass

    def test_daily_amount_limit(self, tmp_path):
        ctrl = _ctrl(
            tmp_path, daily_amount_limit=1500, max_amount_per_order=2000, daily_order_limit=10
        )
        with ctrl.auto_trade_guard("600519", 10, 100, "buy"):
            pass  # 1000 元
        with pytest.raises(RiskControlError, match="金额将超过上限"):
            with ctrl.auto_trade_guard("600519", 10, 100, "buy"):
                pass

    def test_same_direction_cooldown(self, tmp_path):
        ctrl = _ctrl(tmp_path, cooldown_sec=3600)
        with ctrl.auto_trade_guard("600519", 10, 100, "buy"):
            pass
        with pytest.raises(RiskControlError, match="冷却中"):
            with ctrl.auto_trade_guard("600519", 10, 100, "buy"):
                pass
        # 反向不冷却
        ctrl.check_auto_trade("600519", 10, 100, "sell")

    def test_whitelist(self, tmp_path):
        ctrl = _ctrl(tmp_path, allowed_stocks=["600519"])
        with pytest.raises(RiskControlError, match="白名单未包含"):
            ctrl.check_auto_trade("000001", 10, 100, "buy")
        ctrl.check_auto_trade("600519", 10, 100, "buy")


class TestGuardSemantics:
    def test_failure_does_not_commit(self, tmp_path):
        ctrl = _ctrl(tmp_path, daily_order_limit=10)
        with pytest.raises(RuntimeError, match="node down"):
            with ctrl.auto_trade_guard("600519", 10, 100, "buy"):
                raise RuntimeError("node down")
        st = ctrl.status()
        assert st["order_count"] == 0
        assert st["total_amount"] == 0

    def test_success_commits_and_persists(self, tmp_path):
        state_file = tmp_path / "risk_state.json"
        ctrl = _ctrl(tmp_path, daily_order_limit=10)
        with ctrl.auto_trade_guard("600519", 10, 100, "buy"):
            pass
        st = ctrl.status()
        assert st["order_count"] == 1
        assert st["total_amount"] == 1000.0
        # 新实例从文件恢复计数
        ctrl2 = ThsRiskController(state_file=str(state_file))
        assert ctrl2.status()["order_count"] == 1

    def test_date_rollover_resets_counters(self, tmp_path):
        import json

        state_file = tmp_path / "risk_state.json"
        state_file.write_text(
            json.dumps(
                {"date": "2000-01-01", "order_count": 99, "total_amount": 99999.0, "last_trades": {}}
            ),
            encoding="utf-8",
        )
        ctrl = ThsRiskController(state_file=str(state_file), daily_order_limit=5)
        st = ctrl.status()
        assert st["order_count"] == 0
        assert st["total_amount"] == 0.0

    def test_status_shape(self, tmp_path):
        ctrl = _ctrl(tmp_path, allowed_stocks=["600519"], cooldown_sec=300)
        st = ctrl.status()
        assert st["daily_order_limit"] >= 1
        assert st["daily_amount_limit"] >= 1
        assert st["max_amount_per_order"] >= 1
        assert st["cooldown_sec"] == 300
        assert st["allowed_stocks"] == ["600519"]
