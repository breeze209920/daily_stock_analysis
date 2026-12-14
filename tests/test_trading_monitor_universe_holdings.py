# -*- coding: utf-8 -*-
"""关注池持仓来源：portfolio 非零持仓 ∪ lockedStocks 标记买入（active 且 volume>0）。

新增持仓与个股「标记已买入」统一走 lockedStocks.lockStock，盯盘信号池必须
认这份数据；否则刚标记买入的票进不了 LC/偏差/做T 评测。
"""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from src.services.trading_monitor.config import MonitorConfig
from src.services.trading_monitor.universe import (
    _holding_codes,
    build_universe,
)


def _config(**overrides) -> MonitorConfig:
    base = dict(enabled=True, universe_mode="focused", include_holdings=True)
    base.update(overrides)
    return MonitorConfig(**base)


def _locked(code: str, volume: float, status: str = "active"):
    return SimpleNamespace(code=code, volume=volume, status=status)


class HoldingCodesTest(unittest.TestCase):
    def test_locked_active_codes_are_included(self):
        with patch(
            "src.repositories.portfolio_repo.PortfolioRepository.list_cached_position_identities",
            return_value=[("cn", "600519.SH")],
        ), patch(
            "src.repositories.locked_stock_repo.LockedStockRepository.list_locked_stocks",
            return_value=[_locked("688112", 100), _locked("sz000001", 300)],
        ):
            codes, error = _holding_codes()
        self.assertEqual(codes, {"600519", "688112", "000001"})
        self.assertIsNone(error)

    def test_zero_volume_and_non_a_share_locked_are_skipped(self):
        with patch(
            "src.repositories.portfolio_repo.PortfolioRepository.list_cached_position_identities",
            return_value=[],
        ), patch(
            "src.repositories.locked_stock_repo.LockedStockRepository.list_locked_stocks",
            return_value=[
                _locked("688112", 0),      # 已清仓
                _locked("HK00700", 100),   # 非 A 股（7 位数字）
                _locked("600519", 200),    # 有效
            ],
        ):
            codes, _ = _holding_codes()
        self.assertEqual(codes, {"600519"})

    def test_locked_repo_failure_does_not_drop_portfolio_codes(self):
        with patch(
            "src.repositories.portfolio_repo.PortfolioRepository.list_cached_position_identities",
            return_value=[("cn", "600519")],
        ), patch(
            "src.repositories.locked_stock_repo.LockedStockRepository.list_locked_stocks",
            side_effect=RuntimeError("db down"),
        ):
            codes, error = _holding_codes()
        self.assertEqual(codes, {"600519"})
        self.assertIsNotNone(error)
        self.assertIn("locked_holdings", error)

    def test_portfolio_repo_failure_does_not_drop_locked_codes(self):
        with patch(
            "src.repositories.portfolio_repo.PortfolioRepository.list_cached_position_identities",
            side_effect=RuntimeError("db down"),
        ), patch(
            "src.repositories.locked_stock_repo.LockedStockRepository.list_locked_stocks",
            return_value=[_locked("688112", 100)],
        ):
            codes, error = _holding_codes()
        self.assertEqual(codes, {"688112"})
        self.assertIsNotNone(error)
        self.assertIn("holdings", error)

    def test_dedup_when_both_sources_have_same_code(self):
        with patch(
            "src.repositories.portfolio_repo.PortfolioRepository.list_cached_position_identities",
            return_value=[("cn", "600519")],
        ), patch(
            "src.repositories.locked_stock_repo.LockedStockRepository.list_locked_stocks",
            return_value=[_locked("600519", 100)],
        ):
            codes, _ = _holding_codes()
        self.assertEqual(codes, {"600519"})


class UniverseIntegrationTest(unittest.TestCase):
    def test_build_universe_marks_locked_only_code_as_holding(self):
        # 无 portfolio 持仓、无四价榜、无自选；仅 lockedStocks 标记买入一只票
        with patch(
            "src.repositories.portfolio_repo.PortfolioRepository.list_cached_position_identities",
            return_value=[],
        ), patch(
            "src.repositories.locked_stock_repo.LockedStockRepository.list_locked_stocks",
            return_value=[_locked("688112", 100)],
        ), patch(
            "src.services.ledger_four_price_rank.rank",
            return_value={"gainers": [], "losers": []},
        ):
            universe = build_universe(_config(include_picks=False))

        self.assertIn("688112", universe.codes)
        self.assertEqual(universe.sources.get("688112"), "holding")
        self.assertEqual(universe.counts.get("holding"), 1)


if __name__ == "__main__":
    unittest.main()
