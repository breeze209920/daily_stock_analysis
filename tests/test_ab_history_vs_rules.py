# -*- coding: utf-8 -*-
"""历史画像 vs 规则 A/B 汇总函数单元测试（阶段二门槛口径）。"""

from __future__ import annotations

import unittest

from scripts.ab_history_vs_rules import _direction, aggregate_ab


def _p(r_bias, b_bias, ret, r_score=55.0, b_score=55.0):
    return {
        "r_dir": _direction(r_bias),
        "b_dir": _direction(b_bias),
        "ret": ret,
        "r_score": r_score,
        "b_score": b_score,
    }


class DirectionTestCase(unittest.TestCase):
    def test_direction_mapping(self) -> None:
        self.assertEqual(_direction("看涨"), 1)
        self.assertEqual(_direction("看跌"), -1)
        self.assertEqual(_direction("中性"), 0)
        self.assertEqual(_direction(""), 0)


class AggregateAbTestCase(unittest.TestCase):
    def test_paired_delta_and_gate(self) -> None:
        # 20 个配对点：rets 前15 +1.0、后5 -1.0
        #   rules 全看涨（15/20 命中）；blended 前15 看涨 + 后5 看跌（20/20 命中）→ Δ=+25pp
        points = [
            _p("看涨", "看涨" if i < 15 else "看跌", 1.0 if i < 15 else -1.0)
            for i in range(20)
        ]
        res = aggregate_ab(points)
        self.assertEqual(res["paired"]["n"], 20)
        self.assertAlmostEqual(res["paired"]["rules_hit_rate"], 0.75)
        self.assertAlmostEqual(res["paired"]["blended_hit_rate"], 1.0)
        self.assertAlmostEqual(res["paired"]["delta_pp"], 25.0)
        self.assertTrue(res["gate"]["passed"])

    def test_gate_fails_when_below_3pp(self) -> None:
        points = [_p("看涨", "看涨", 1.0) for _ in range(20)]
        points = [dict(p, **{"ret": 1.0 if i < 11 else -1.0}) for i, p in enumerate(points)]
        # rules 命中 11/20=55%，blended 命中 11/20=55% → Δ=0 未达标
        res = aggregate_ab(points)
        self.assertAlmostEqual(res["paired"]["delta_pp"], 0.0)
        self.assertFalse(res["gate"]["passed"])

    def test_direction_switch_analysis(self) -> None:
        # 2 个翻转点：rules 看涨(错)、blended 看跌(对) + rules 看跌(对)、blended 看涨(错)
        points = [
            _p("看涨", "看跌", -1.0),
            _p("看跌", "看涨", -1.0),
            _p("看涨", "看涨", 1.0),  # 非翻转点
        ]
        res = aggregate_ab(points)
        self.assertEqual(res["switches"]["n"], 2)
        self.assertAlmostEqual(res["switches"]["rules_hit_rate"], 0.5)
        self.assertAlmostEqual(res["switches"]["blended_hit_rate"], 0.5)

    def test_neutral_excluded_from_overall_but_counted_in_boundary(self) -> None:
        points = [
            _p("中性", "看涨", 1.0),   # 融合激活：rules 不出手，blended 出手且对
            _p("看涨", "中性", -1.0),  # 融合关停：rules 出手且对
            _p("看跌", "看跌", -1.0),  # 双方一致
        ]
        res = aggregate_ab(points)
        self.assertEqual(res["overall_rules"]["n"], 2)
        self.assertEqual(res["overall_blended"]["n"], 2)
        self.assertEqual(res["boundary"]["activated_n"], 1)
        self.assertAlmostEqual(res["boundary"]["activated_blended_hit_rate"], 1.0)
        self.assertEqual(res["boundary"]["deactivated_n"], 1)
        # 配对集只含双方都有方向的点
        self.assertEqual(res["paired"]["n"], 1)


if __name__ == "__main__":
    unittest.main()
