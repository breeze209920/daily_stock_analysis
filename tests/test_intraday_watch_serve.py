# -*- coding: utf-8 -*-
"""盯盘面板一站式服务脚本单元测试。"""

from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "intraday_watch_serve.py"
_SPEC = importlib.util.spec_from_file_location("intraday_watch_serve", _SCRIPT)
assert _SPEC and _SPEC.loader is not None
_SERVE = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_SERVE)


def _snapshot() -> dict:
    return {
        "generated_at": "2026-08-14T10:30:00.000000",
        "market": {"regime": {"regime": "range", "label": "震荡整理", "score": 0.0,
                              "confidence": 0.4},
                   "sentiment": {"level": "neutral", "label": "中性",
                                 "advance_ratio": 0.5, "block": False}},
        "stocks": [
            {"code": "600519", "name": "贵州茅台", "price": 1500.0, "score": 94.0,
             "bias": "看涨", "action": "strong_buy", "probability_up": 0.8952,
             "vol_ratio": 3.0,
             "entry": {"env_floor": 70.0, "vol_floor": 1.2, "eligible": True,
                       "position_pct": 70.0, "notes": []}},
        ],
    }


class _FakeService:
    def __init__(self, snapshot):
        self._snapshot = snapshot

    def watch_snapshot(self, codes=None):
        return self._snapshot


class IntradayWatchServeTestCase(unittest.TestCase):
    def test_generate_artifacts_writes_both_files(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            result = _SERVE.generate_artifacts(out_dir, _snapshot(), refresh_seconds=10)
            latest = json.loads(Path(result["latest"]).read_text(encoding="utf-8"))
            panel = Path(result["panel"]).read_text(encoding="utf-8")
            self.assertEqual(latest["stocks"][0]["code"], "600519")
            self.assertIn("盯盘面板", panel)
            self.assertIn("const REFRESH_SECONDS = 10;", panel)

    def test_refresh_once_includes_signals(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            fake = _FakeService(_snapshot())
            original = _SERVE._PANEL.load_today_signals
            _SERVE._PANEL.load_today_signals = lambda limit: [
                {"code": "600519", "name": "贵州茅台", "signal_type": "entry_buy",
                 "label": "买入", "score": 80.0, "current_price": 1500.0,
                 "stop_loss": 1477.5, "target_price": 1522.5, "vol_ratio": 3.0,
                 "position_pct": 50.0, "sentiment_level": "neutral",
                 "created_at": "2026-08-14T10:30:00", "reason": "引擎strong_buy"}]
            try:
                result = _SERVE._refresh_once(fake, out_dir, None, refresh_seconds=0,
                                              signals_limit=10)
                panel = Path(result["panel"]).read_text(encoding="utf-8")
                latest = json.loads(Path(result["latest"]).read_text(encoding="utf-8"))
            finally:
                _SERVE._PANEL.load_today_signals = original
            self.assertIn("当日信号", panel)
            self.assertIn("买入", panel)
            self.assertEqual(latest["signals"][0]["signal_type"], "entry_buy")
            self.assertEqual(latest["signals"][0]["name"], "贵州茅台")

    def test_main_once_writes_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            code = _SERVE.main(["--once", "--out-dir", str(out_dir), "600519"],
                               service=_FakeService(_snapshot()))
            self.assertEqual(code, 0)
            self.assertTrue((out_dir / "latest.json").is_file())
            self.assertTrue((out_dir / "panel.html").is_file())
            self.assertTrue((out_dir / "latest.json").read_text(encoding="utf-8").find("600519") >= 0)

    def test_refresh_once_with_review_includes_review_block(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            fake = _FakeService(_snapshot())
            original_signals = _SERVE._PANEL.load_today_signals
            original_review = _SERVE._PANEL.load_review
            _SERVE._PANEL.load_today_signals = lambda limit: [
                {"code": "600519", "signal_type": "entry_buy", "action": "buy"}]
            _SERVE._PANEL.load_review = lambda signals, df_provider=None: {
                "signals_total": 1, "evaluated": 1,
                "by_type": {"entry_buy|buy": {
                    "signal_type": "entry_buy", "count": 1,
                    "horizons": {"1": {"n": 1, "hits": 1, "directional": 1}}}},
                "totals": {"1": {"n": 1, "hits": 1, "directional": 1}},
            }
            try:
                result = _SERVE._refresh_once(fake, out_dir, None, refresh_seconds=0,
                                              signals_limit=10, with_review=True)
                panel = Path(result["panel"]).read_text(encoding="utf-8")
                latest = json.loads(Path(result["latest"]).read_text(encoding="utf-8"))
            finally:
                _SERVE._PANEL.load_today_signals = original_signals
                _SERVE._PANEL.load_review = original_review
            self.assertIn("信号复盘", panel)
            self.assertIn("INITIAL_REVIEW", panel)
            self.assertEqual(latest["review"]["signals_total"], 1)
            self.assertEqual(latest["review"]["totals"]["1"]["n"], 1)

    def test_refresh_once_auto_loads_stats_and_no_stats_disables(self) -> None:
        """自动带出台账；--no-stats 关闭。"""
        stats = {
            "signals_total": 1, "evaluated": 1,
            "by_type": {
                "entry_buy|buy": {
                    "signal_type": "entry_buy", "action": "buy", "count": 1,
                    "horizons": {"1": {"n": 1, "hits": 1, "directional": 1}},
                },
            },
            "by_date": {}, "totals": {}, "advisory": {"notes": []},
        }
        with tempfile.TemporaryDirectory() as td:
            out_dir = Path(td)
            stats_path = out_dir / "stats.json"
            stats_path.write_text(json.dumps(stats, ensure_ascii=False), encoding="utf-8")
            with_stats_dir = out_dir / "with_stats"
            without_stats_dir = out_dir / "without_stats"
            original = _SERVE._PANEL.DEFAULT_STATS_PATH
            _SERVE._PANEL.DEFAULT_STATS_PATH = stats_path
            try:
                with_stats = _SERVE._refresh_once(
                    _FakeService(_snapshot()), with_stats_dir, None,
                    refresh_seconds=0, signals_limit=0, no_stats=False)
                without_stats = _SERVE._refresh_once(
                    _FakeService(_snapshot()), without_stats_dir, None,
                    refresh_seconds=0, signals_limit=0, no_stats=True)
            finally:
                _SERVE._PANEL.DEFAULT_STATS_PATH = original
            self.assertIn("信号复盘", Path(with_stats["panel"]).read_text(encoding="utf-8"))
            self.assertNotIn("信号复盘", Path(without_stats["panel"]).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
