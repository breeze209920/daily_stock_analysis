# -*- coding: utf-8 -*-
"""麻雀战法确定性筛选引擎单元测试。"""

from __future__ import annotations

import unittest
from pathlib import Path

from src.agent.tools.registry import ToolRegistry
from src.services.sparrow_service import (
    SCORE_BULL_PULLBACK,
    SCORE_LOW_POSITION,
    SCORE_MILD_VOLUME,
    SCORE_REGIME_STRONG,
    SCORE_THEME_GAIN,
    SPARROW_SCORE_MAX,
    build_sparrow_final_stocks,
    classify_market_regime,
    evaluate_stock,
    rank_candidates,
)


def _history(closes: list[float]) -> list[dict]:
    return [{"date": f"2026-01-{i + 1:02d}", "close": c, "volume": 1_000_000, "pct_chg": 0.0} for i, c in enumerate(closes)]


def _quote(price: float, change_pct: float = 1.5, volume_ratio: float = 1.8,
           turnover_rate: float = 5.0, amplitude: float = 3.0) -> dict:
    return {
        "price": price,
        "change_pct": change_pct,
        "volume_ratio": volume_ratio,
        "turnover_rate": turnover_rate,
        "amplitude": amplitude,
    }


def _bull_pullback_closes() -> list[float]:
    """56 天稳步上行 + 4 天小幅回踩，现价贴住 MA10 且处于 60 日区间 92.5% 分位。"""
    closes = [8.0 + i * 0.06 for i in range(56)]
    recent_high = closes[-1]
    low = closes[0]
    target = low + (recent_high - low) * 0.925
    closes += [recent_high - 0.06, recent_high - 0.1, recent_high - 0.13, target]
    return closes


class ClassifyMarketRegimeTestCase(unittest.TestCase):
    def test_strong_regime(self) -> None:
        indices = [
            {"name": "上证指数", "change_pct": 1.2},
            {"name": "深证成指", "change_pct": 0.9},
            {"name": "创业板指", "change_pct": 0.6},
        ]
        result = classify_market_regime(indices)
        self.assertEqual(result["regime"], "strong")
        self.assertEqual(result["position"], "可小幅加仓")
        self.assertEqual(result["take_profit_pct"], 3.0)

    def test_weak_regime(self) -> None:
        indices = [{"name": "上证指数", "change_pct": 0.3}, {"name": "深证成指", "change_pct": -0.2}]
        result = classify_market_regime(indices)
        self.assertEqual(result["regime"], "weak")
        self.assertEqual(result["position"], "轻仓操作")
        self.assertEqual(result["take_profit_pct"], 2.0)

    def test_bad_regime(self) -> None:
        indices = [{"name": "上证指数", "change_pct": -1.5}, {"name": "深证成指", "change_pct": -1.2}]
        result = classify_market_regime(indices)
        self.assertEqual(result["regime"], "bad")
        self.assertEqual(result["position"], "空仓观望")

    def test_missing_indices_falls_back_to_weak(self) -> None:
        result = classify_market_regime(None)
        self.assertEqual(result["regime"], "weak")
        self.assertTrue("缺失" in result["basis"])

    def test_chinese_field_names_supported(self) -> None:
        indices = [{"涨跌幅": 1.0}, {"涨跌幅": 0.9}]
        result = classify_market_regime(indices)
        self.assertEqual(result["regime"], "strong")


class EvaluateStockTestCase(unittest.TestCase):
    def test_strong_regime_ideal_candidate_is_buy(self) -> None:
        closes = _bull_pullback_closes()
        price = closes[-1]
        result = evaluate_stock(
            "600000",
            quote=_quote(price),
            history=_history(closes),
            regime="strong",
            stock_name="测试股",
        )
        self.assertEqual(result["signal"], "buy")
        self.assertGreaterEqual(result["score"], SCORE_BULL_PULLBACK + SCORE_LOW_POSITION + SCORE_MILD_VOLUME + SCORE_THEME_GAIN + SCORE_REGIME_STRONG)
        self.assertEqual(result["vetoes"], [])
        self.assertIsNotNone(result["trade_card"])

    def test_weak_regime_ideal_candidate_is_buy_with_strict_tp(self) -> None:
        closes = _bull_pullback_closes()
        price = closes[-1]
        result = evaluate_stock("600000", quote=_quote(price), history=_history(closes), regime="weak")
        self.assertEqual(result["signal"], "buy")
        self.assertEqual(result["trade_card"]["take_profit_pct"], 2.0)
        self.assertEqual(result["trade_card"]["stop_loss_price"], round(price, 2))

    def test_strong_regime_relaxes_take_profit(self) -> None:
        closes = _bull_pullback_closes()
        price = closes[-1]
        result = evaluate_stock("600000", quote=_quote(price), history=_history(closes), regime="strong")
        self.assertEqual(result["trade_card"]["take_profit_pct"], 3.0)

    def test_near_limit_up_is_vetoed(self) -> None:
        closes = _bull_pullback_closes()
        price = closes[-1]
        result = evaluate_stock("600000", quote=_quote(price, change_pct=9.7), history=_history(closes), regime="weak")
        self.assertEqual(result["signal"], "hold")
        self.assertTrue(any(v["rule"] == "near_limit_up" for v in result["vetoes"]))

    def test_huge_turnover_is_vetoed(self) -> None:
        closes = _bull_pullback_closes()
        price = closes[-1]
        result = evaluate_stock("600000", quote=_quote(price, turnover_rate=30.0), history=_history(closes), regime="weak")
        self.assertEqual(result["signal"], "hold")
        self.assertTrue(any(v["rule"] == "huge_turnover" for v in result["vetoes"]))

    def test_wild_amplitude_is_vetoed(self) -> None:
        closes = _bull_pullback_closes()
        price = closes[-1]
        result = evaluate_stock("600000", quote=_quote(price, amplitude=11.0), history=_history(closes), regime="weak")
        self.assertEqual(result["signal"], "hold")
        self.assertTrue(any(v["rule"] == "wild_amplitude" for v in result["vetoes"]))

    def test_bad_regime_always_hold(self) -> None:
        closes = _bull_pullback_closes()
        price = closes[-1]
        result = evaluate_stock("600000", quote=_quote(price), history=_history(closes), regime="bad")
        self.assertEqual(result["signal"], "hold")
        self.assertTrue(any(v["rule"] == "regime_bad" for v in result["vetoes"]))

    def test_bear_alignment_is_vetoed(self) -> None:
        closes = [20.0 - i * 0.1 for i in range(40)]
        price = closes[-1]
        result = evaluate_stock("600000", quote=_quote(price), history=_history(closes), regime="weak")
        self.assertEqual(result["signal"], "hold")
        self.assertTrue(any(v["rule"] == "bull_alignment" for v in result["vetoes"]))

    def test_missing_quote_returns_hold_without_data(self) -> None:
        result = evaluate_stock("600000", quote=None, history=_history(_bull_pullback_closes()), regime="weak")
        self.assertEqual(result["signal"], "hold")
        self.assertTrue(any(v["rule"] == "no_quote" for v in result["vetoes"]))

    def test_missing_history_returns_hold_without_data(self) -> None:
        result = evaluate_stock("600000", quote=_quote(10.0), history=None, regime="weak")
        self.assertEqual(result["signal"], "hold")
        self.assertTrue(any(v["rule"] == "no_history" for v in result["vetoes"]))


class RankCandidatesTestCase(unittest.TestCase):
    def test_buy_ranks_before_watch_and_hold_is_excluded(self) -> None:
        buy = {"code": "1", "signal": "buy", "score": 55}
        watch = {"code": "2", "signal": "watch", "score": 40}
        hold = {"code": "3", "signal": "hold", "score": 99}
        ranked = rank_candidates([hold, watch, buy], top_n=10)
        self.assertEqual([r["code"] for r in ranked], ["1", "2"])


class SparrowToolRegistrationTestCase(unittest.TestCase):
    def test_run_sparrow_screen_tool_registered(self) -> None:
        from src.agent.tools.sparrow_tools import ALL_SPARROW_TOOLS

        registry = ToolRegistry()
        for tool in ALL_SPARROW_TOOLS:
            registry.register(tool)
        self.assertIsNotNone(registry.get("run_sparrow_screen"))

    def test_sparrow_yaml_contract(self) -> None:
        repo_root = Path(__file__).resolve().parent.parent
        import yaml

        data = yaml.safe_load((repo_root / "strategies" / "sparrow_playbook.yaml").read_text(encoding="utf-8"))
        self.assertEqual(data["name"], "sparrow_playbook")
        self.assertIn("run_sparrow_screen", data["required_tools"])
        self.assertIn("确定性工具", data["instructions"])

    def test_sparrow_yaml_loads_as_skill(self) -> None:
        from src.agent.skills.base import load_skill_from_yaml

        repo_root = Path(__file__).resolve().parent.parent
        skill = load_skill_from_yaml(repo_root / "strategies" / "sparrow_playbook.yaml")
        self.assertEqual(skill.name, "sparrow_playbook")
        self.assertIn("run_sparrow_screen", skill.required_tools)
        self.assertTrue(skill.instructions.startswith("**麻雀战法"))


class BuildSparrowFinalStocksTestCase(unittest.TestCase):
    def test_final_stocks_carries_trade_card_and_scaled_score(self) -> None:
        closes = _bull_pullback_closes()
        price = closes[-1]
        evaluation = evaluate_stock(
            "600000", quote=_quote(price), history=_history(closes), regime="weak", stock_name="测试股"
        )
        final = build_sparrow_final_stocks([evaluation], top_n=10)
        self.assertEqual(len(final), 1)
        item = final[0]
        self.assertEqual(item["code"], "600000")
        self.assertEqual(item["name"], "测试股")
        # 弱档满分 55 → 0-100 映射
        self.assertEqual(item["score"], int(round(evaluation["score"] * 100 / SPARROW_SCORE_MAX)))
        self.assertEqual(item["sparrow"]["signal"], "buy")
        self.assertIn("买入区间", item["reason"])
        self.assertIn("止盈", item["reason"])
        self.assertIn("止损", item["reason"])

    def test_hold_evaluations_are_excluded(self) -> None:
        evaluation = evaluate_stock("600000", quote=_quote(10.0), history=None, regime="weak")
        self.assertEqual(evaluation["signal"], "hold")
        self.assertEqual(build_sparrow_final_stocks([evaluation], top_n=10), [])


class ScreeningDirectionTestCase(unittest.TestCase):
    def test_sparrow_direction_normalization(self) -> None:
        from src.services.screening_service import normalize_screening_direction

        self.assertEqual(normalize_screening_direction("sparrow"), "sparrow")
        self.assertEqual(normalize_screening_direction("麻雀"), "sparrow")
        self.assertEqual(normalize_screening_direction("尾盘低吸"), "sparrow")
        self.assertEqual(normalize_screening_direction("妖股"), "yaogu")


if __name__ == "__main__":
    unittest.main()
