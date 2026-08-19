# -*- coding: utf-8 -*-
"""特征归因脚本单元测试：特征模板归一化 + score 分桶边界（阶段二）。"""

from __future__ import annotations

import unittest


class NormalizeFeatureTestCase(unittest.TestCase):
    def test_strips_parameter_and_score_parens(self) -> None:
        from scripts.analyze_intraday_features import normalize_feature

        self.assertEqual(normalize_feature("放量上攻(量比2.1)(+10)"), "放量上攻")
        self.assertEqual(normalize_feature("RSI超卖反弹(30)(+8)"), "RSI超卖反弹")
        self.assertEqual(normalize_feature("RSI超买(>70)(-5)"), "RSI超买")
        self.assertEqual(normalize_feature("放量上攻"), "放量上攻")

    def test_keeps_bracket_style_pattern(self) -> None:
        from scripts.analyze_intraday_features import normalize_feature

        self.assertEqual(normalize_feature("形态[早晨之星](+6)"), "形态[早晨之星]")
        self.assertEqual(normalize_feature("跌破前低(-3)"), "跌破前低")

    def test_negative_and_decimal_parameter_parens(self) -> None:
        from scripts.analyze_intraday_features import normalize_feature

        self.assertEqual(normalize_feature("回踩(2.1σ)(-3)"), "回踩")
        self.assertEqual(normalize_feature("放量(量比1.5)(+10)"), "放量")

    def test_empty_input(self) -> None:
        from scripts.analyze_intraday_features import normalize_feature

        self.assertEqual(normalize_feature(""), "")
        self.assertEqual(normalize_feature("   "), "")


class BucketForScoreTestCase(unittest.TestCase):
    def test_band_boundaries(self) -> None:
        from scripts.analyze_intraday_features import _bucket_for_score

        self.assertEqual(_bucket_for_score(0.0), "0-50")
        self.assertEqual(_bucket_for_score(49.99), "0-50")
        self.assertEqual(_bucket_for_score(50.0), "50-60")
        self.assertEqual(_bucket_for_score(59.99), "50-60")
        self.assertEqual(_bucket_for_score(60.0), "60-70")
        self.assertEqual(_bucket_for_score(69.99), "60-70")
        self.assertEqual(_bucket_for_score(70.0), "70-80")
        self.assertEqual(_bucket_for_score(79.99), "70-80")
        self.assertEqual(_bucket_for_score(80.0), "80-100")
        self.assertEqual(_bucket_for_score(100.0), "80-100")

    def test_out_of_range(self) -> None:
        from scripts.analyze_intraday_features import _bucket_for_score

        self.assertEqual(_bucket_for_score(-1.0), "0-50")
        self.assertEqual(_bucket_for_score(120.0), "80-100")


if __name__ == "__main__":
    unittest.main()
