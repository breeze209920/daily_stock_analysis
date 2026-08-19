# -*- coding: utf-8 -*-
"""概率校准应用模块与分桶单调性检验测试（阶段二）。"""

from __future__ import annotations

import json
import math
import os
import tempfile
import unittest
from pathlib import Path

from src.services.quant.prob_calibration import calibrate_probability, clear_cache


class ProbCalibrationApplyTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.cal_file = Path(self.temp_dir.name) / "intraday_prob_calibration.json"
        self.old_env = os.environ.get("INTRADAY_PROB_CALIBRATION_FILE")
        os.environ["INTRADAY_PROB_CALIBRATION_FILE"] = str(self.cal_file)
        clear_cache()

    def tearDown(self) -> None:
        if self.old_env is None:
            os.environ.pop("INTRADAY_PROB_CALIBRATION_FILE", None)
        else:
            os.environ["INTRADAY_PROB_CALIBRATION_FILE"] = self.old_env
        clear_cache()
        self.temp_dir.cleanup()

    def _write(self, payload: dict) -> None:
        self.cal_file.write_text(json.dumps(payload), encoding="utf-8")

    def test_identity_without_calibration_file(self) -> None:
        self.assertFalse(self.cal_file.exists())
        self.assertEqual(calibrate_probability(0.7), 0.7)

    def test_fail_open_on_corrupt_file(self) -> None:
        self.cal_file.write_text("{not json", encoding="utf-8")
        self.assertEqual(calibrate_probability(0.7), 0.7)

    def test_isotonic_map_monotone(self) -> None:
        self._write({
            "enabled": True, "method": "isotonic",
            "map": [[0.05, 0.10], [0.40, 0.30], [0.55, 0.55], [0.95, 0.90]],
        })
        results = [calibrate_probability(p) for p in (0.1, 0.3, 0.5, 0.7, 0.9)]
        self.assertTrue(all(results[i] <= results[i + 1] + 1e-9 for i in range(len(results) - 1)))
        # 端点截断
        self.assertGreaterEqual(calibrate_probability(0.95), 0.90 - 1e-9)
        self.assertLessEqual(calibrate_probability(0.05), 0.10 + 1e-9)

    def test_platt_apply_monotone(self) -> None:
        self._write({"enabled": True, "method": "platt", "coef": 2.0, "intercept": -0.5})
        results = [calibrate_probability(p) for p in (0.1, 0.3, 0.5, 0.7, 0.9)]
        self.assertTrue(all(results[i] <= results[i + 1] + 1e-9 for i in range(len(results) - 1)))
        self.assertTrue(all(0.0 < r < 1.0 for r in results))

    def test_disabled_payload_ignored(self) -> None:
        self._write({"enabled": False, "method": "isotonic", "map": [[0.05, 0.99], [0.95, 0.99]]})
        self.assertEqual(calibrate_probability(0.7), 0.7)

    def test_platt_negative_coef_falls_back_to_identity(self) -> None:
        """负斜率 Platt（会反转概率语义）一律拒绝应用，恒等兜底。"""
        self._write({"enabled": True, "method": "platt", "coef": -1.5, "intercept": 0.0})
        for p in (0.2, 0.5, 0.8):
            self.assertEqual(calibrate_probability(p), p)

    def test_band_apply_by_score_and_fallback_without_score(self) -> None:
        self._write({"enabled": True, "method": "band",
                     "bands": {"0-50": 0.42, "50-60": 0.40, "60-70": 0.38,
                               "70-80": 0.45, "80-100": 0.50}})
        self.assertAlmostEqual(calibrate_probability(0.7, score=85), 0.50)
        self.assertAlmostEqual(calibrate_probability(0.7, score=55), 0.40)
        self.assertAlmostEqual(calibrate_probability(0.7, score=10), 0.42)
        # 未提供 score 时 band 方法恒等兜底（调用方无分档信息）
        self.assertEqual(calibrate_probability(0.7), 0.7)

    def test_layered_selects_layer_by_regime_score(self) -> None:
        """layered 校准表：按 regime+regime_score 选层，无匹配回退 fallback。"""
        self._write({
            "enabled": True, "version": 2, "method": "layered",
            "layers": {
                "range_neutral": {"method": "platt", "coef": 2.0, "intercept": -1.0, "n": 100},
                "range_weak": {"method": "isotonic",
                               "map": [[0.0, 0.10], [0.5, 0.30], [1.0, 0.50]], "n": 100},
                "trend_down": {"method": "platt", "coef": 0.5, "intercept": 0.0, "n": 50},
                "fallback": {"method": "platt", "coef": 0.2, "intercept": 0.0, "n": 500},
            },
        })
        # range 中性（score 0）→ range_neutral 层：coef 2.0 强映射
        p_neutral = calibrate_probability(0.7, score=80, regime="range", regime_score=0.0)
        expected = 1.0 / (1.0 + math.exp(-(2.0 * math.log(0.7 / 0.3) - 1.0)))
        self.assertAlmostEqual(p_neutral, expected, places=4)
        # range 偏弱（score -20）→ range_weak 层 isotonic：0.7 → 0.30~0.50 区间插值
        p_weak = calibrate_probability(0.7, score=80, regime="range", regime_score=-20.0)
        expected_weak = 0.30 + (0.50 - 0.30) * (0.7 - 0.5) / (1.0 - 0.5)
        self.assertAlmostEqual(p_weak, expected_weak, places=4)
        # trend_down 独立层：coef 0.5 正映射，0.7 → >0.5
        self.assertGreater(calibrate_probability(0.7, regime="trend_down", regime_score=-40.0), 0.5)
        # 无 regime/regime_score → fallback 层（coef 0.2 正映射）
        p_fb = calibrate_probability(0.7)
        self.assertGreater(p_fb, 0.5)
        # 未知 regime → fallback 层
        self.assertEqual(calibrate_probability(0.7, regime="unknown_regime"), p_fb)


class FitCalibrationMonotonicityTestCase(unittest.TestCase):
    def setUp(self) -> None:
        os.environ["INTRADAY_PROB_CALIBRATION_FILE"] = str(Path(tempfile.mkdtemp()) / "cal.json")

    def tearDown(self) -> None:
        os.environ.pop("INTRADAY_PROB_CALIBRATION_FILE", None)

    def test_fit_falls_back_to_isotonic_when_platt_is_non_monotonic(self) -> None:
        """prob 与 label 负相关的数据会产生负斜率 Platt——必须回退 isotonic。"""
        from scripts.calibrate_intraday_probs import fit_calibration

        samples = []
        # 训练段 70：prob 高 → label 0；prob 低 → label 1（负相关）
        for i in range(70):
            prob = 0.9 if i < 35 else 0.2
            label = 0 if i < 35 else 1
            samples.append({"prob": prob, "score": 60.0 if prob > 0.5 else 40.0, "label": label})
        # 测试段 30：同样的负相关模式
        for i in range(30):
            prob = 0.9 if i < 15 else 0.2
            label = 0 if i < 15 else 1
            samples.append({"prob": prob, "score": 60.0 if prob > 0.5 else 40.0, "label": label})
        payload = fit_calibration(samples, "auto")
        self.assertIsNotNone(payload)
        self.assertEqual(payload["method"], "isotonic")
        self.assertIn("map", payload)

    def test_fit_selects_band_when_test_dev_meets_gate(self) -> None:
        """高分档实际上涨率高、且训练/测试同分布时，分档校准应通过 ≤5pp 判据并被选中。"""
        from scripts.calibrate_intraday_probs import fit_calibration

        samples = []
        # 训练 490（分两档各 245）+ 测试 210（分两档各 105）
        for i in range(700):
            high = i % 2 == 0
            score = 90.0 if high else 10.0
            prob = 0.7 if high else 0.3
            label = 1 if high else 0
            samples.append({"prob": prob, "score": score, "label": label})
        payload = fit_calibration(samples, "auto")
        self.assertIsNotNone(payload)
        self.assertEqual(payload["method"], "band")
        self.assertTrue(payload["band_validation"]["gate_passed"])
        bands = payload["bands"]
        self.assertLess(bands["0-50"], bands["80-100"])  # 单调
        self.assertIn("band", payload["brier"])

    def test_fit_falls_back_when_band_gate_fails_on_regime_shift(self) -> None:
        """测试期出现 regime 翻转（高分档反而下跌）时，band 偏差超限应回退。"""
        from scripts.calibrate_intraday_probs import fit_calibration

        samples = []
        for i in range(700):
            high = i % 2 == 0
            test_phase = i >= 490
            score = 90.0 if high else 10.0
            prob = 0.7 if high else 0.3
            label = (1 if high else 0) if not test_phase else (0 if high else 1)
            samples.append({"prob": prob, "score": score, "label": label})
        payload = fit_calibration(samples, "auto")
        self.assertIsNotNone(payload)
        self.assertNotEqual(payload["method"], "band")

    def test_fit_layered_output_structure(self) -> None:
        """layered 拟合：各层独立择优，产出 fallback 层。"""
        from scripts.calibrate_intraday_probs import fit_layered_calibration

        samples = []
        for i in range(560):
            high = i % 2 == 0
            samples.append({
                "prob": 0.7 if high else 0.3,
                "score": 90.0 if high else 10.0,
                "label": 1 if high else 0,
                "regime": "range", "regime_score": 0.0,
            })
        for i in range(280):
            high = i % 2 == 0
            samples.append({
                "prob": 0.7 if high else 0.3,
                "score": 90.0 if high else 10.0,
                "label": 1 if high else 0,
                "regime": "range", "regime_score": -20.0,
            })
        payload = fit_layered_calibration(samples)
        self.assertIsNotNone(payload)
        self.assertEqual(payload["method"], "layered")
        self.assertIn("range_neutral", payload["layers"])
        self.assertIn("range_weak", payload["layers"])
        self.assertIn("fallback", payload["layers"])
        self.assertIn(payload["layers"]["range_neutral"]["method"], {"isotonic", "platt", "band"})


class BucketMonotonicityTestCase(unittest.TestCase):
    def test_monotonic_detection(self) -> None:
        from scripts.calibrate_intraday_probs import bucket_monotonicity

        samples = []
        for prob, score, label in [(0.4, 40, 1), (0.4, 40, 0), (0.4, 40, 0),     # 0-50: 33%
                                   (0.55, 55, 1), (0.55, 55, 1), (0.55, 55, 0),   # 50-60: 67%
                                   (0.65, 65, 1), (0.65, 65, 1), (0.65, 65, 1),   # 60-70: 100%
                                   (0.75, 75, 1), (0.75, 75, 1), (0.75, 75, 1),   # 70-80: 100%
                                   (0.85, 85, 1), (0.85, 85, 1), (0.85, 85, 1)]:  # 80-100: 100%
            samples.append({"prob": prob, "score": score, "label": label})
        res = bucket_monotonicity(samples)
        self.assertTrue(res["monotonic"])
        rates = {b["band"]: b["up_rate"] for b in res["buckets"]}
        self.assertAlmostEqual(rates["50-60"], 0.6667, places=3)

    def test_non_monotonic_detection(self) -> None:
        from scripts.calibrate_intraday_probs import bucket_monotonicity

        samples = []
        for prob, score, label in [(0.4, 40, 1), (0.4, 40, 1), (0.4, 40, 1),   # 0-50: 100%
                                   (0.55, 55, 0), (0.55, 55, 0), (0.55, 55, 0),  # 50-60: 0%
                                   (0.65, 65, 1), (0.65, 65, 1), (0.65, 65, 1)]:  # 60-70: 100%
            samples.append({"prob": prob, "score": score, "label": label})
        res = bucket_monotonicity(samples)
        self.assertFalse(res["monotonic"])


class RegimeLayeredDiagnosticsTestCase(unittest.TestCase):
    def test_layers_and_drift_report(self) -> None:
        """分层诊断：各 regime 层独立时间切分，报告 80-100 档 train→test 漂移。"""
        from scripts.calibrate_intraday_probs import regime_layered_diagnostics

        samples = []
        # range 层 560：测试期高分档翻转（模拟 regime 漂移场景）
        for i in range(560):
            high = i % 2 == 0
            test_phase = i >= 392
            samples.append({
                "prob": 0.7 if high else 0.3,
                "score": 90.0 if high else 10.0,
                "label": (1 if high else 0) if not test_phase else (0 if high else 1),
                "regime": "range", "regime_score": 0.0,
            })
        # trend_up 层 280：训练/测试同分布（无漂移）
        for i in range(280):
            high = i % 2 == 0
            samples.append({
                "prob": 0.7 if high else 0.3,
                "score": 90.0 if high else 10.0,
                "label": 1 if high else 0,
                "regime": "trend_up",
            })
        res = regime_layered_diagnostics(samples)
        self.assertIn("all", res["layers"])
        self.assertIn("range_neutral", res["layers"])
        self.assertIn("trend_up", res["layers"])
        self.assertEqual(res["layers"]["all"]["n"], 840)
        self.assertEqual(res["layers"]["range_neutral"]["n"], 560)
        self.assertEqual(res["layers"]["trend_up"]["n"], 280)
        # range 层高分档有明显漂移；trend_up 层无漂移
        drift_range = res["layers"]["range_neutral"]["drift"]["80-100"]
        self.assertIsNotNone(drift_range["delta_pp"])
        self.assertGreater(abs(drift_range["delta_pp"]), 0)
        drift_up = res["layers"]["trend_up"]["drift"]["80-100"]
        self.assertEqual(drift_up["delta_pp"], 0.0)
        # 全部层 regimes_seen 覆盖两种 regime
        self.assertEqual(set(res["regimes_seen"]), {"range", "trend_up"})

    def test_insufficient_layer_reported(self) -> None:
        from scripts.calibrate_intraday_probs import regime_layered_diagnostics

        samples = [
            {"prob": 0.6, "score": 80.0, "label": 1, "regime": "trend_down"},
            {"prob": 0.4, "score": 20.0, "label": 0, "regime": "trend_down"},
        ]
        res = regime_layered_diagnostics(samples)
        self.assertTrue(res["layers"]["trend_down"]["insufficient"])

    def test_range_split_by_regime_score_sub_bucket(self) -> None:
        """range 内部按 regime_score 细分为偏弱/中性/偏强子桶（阶段三第三步）。"""
        from scripts.calibrate_intraday_probs import _layer_key, regime_layered_diagnostics

        # 子桶键映射
        self.assertEqual(_layer_key({"regime": "range", "regime_score": -25.0}), "range_weak")
        self.assertEqual(_layer_key({"regime": "range", "regime_score": 0.0}), "range_neutral")
        self.assertEqual(_layer_key({"regime": "range", "regime_score": 15.0}), "range_strong")
        self.assertEqual(_layer_key({"regime": "trend_up"}), "trend_up")
        self.assertEqual(_layer_key({"regime": "range", "regime_score": None}), "unknown")

        samples = []
        for i in range(280):  # 偏弱子桶：测试期翻转（漂移）
            high = i % 2 == 0
            test_phase = i >= 196
            samples.append({
                "prob": 0.7 if high else 0.3,
                "score": 90.0 if high else 10.0,
                "label": (1 if high else 0) if not test_phase else (0 if high else 1),
                "regime": "range", "regime_score": -20.0,
            })
        for i in range(280):  # 中性子桶：无漂移
            high = i % 2 == 0
            samples.append({
                "prob": 0.7 if high else 0.3,
                "score": 90.0 if high else 10.0,
                "label": 1 if high else 0,
                "regime": "range", "regime_score": 0.0,
            })
        res = regime_layered_diagnostics(samples)
        self.assertIn("range_weak", res["layers"])
        self.assertIn("range_neutral", res["layers"])
        self.assertEqual(res["layers"]["range_weak"]["n"], 280)
        self.assertEqual(res["layers"]["range_neutral"]["n"], 280)
        weak_delta = res["layers"]["range_weak"]["drift"]["80-100"]["delta_pp"]
        neutral_delta = res["layers"]["range_neutral"]["drift"]["80-100"]["delta_pp"]
        self.assertGreater(abs(weak_delta), 0)
        self.assertEqual(neutral_delta, 0.0)


if __name__ == "__main__":
    unittest.main()
