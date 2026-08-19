# -*- coding: utf-8 -*-
"""盯盘快照面板（终端/HTML 渲染）单元测试。"""

from __future__ import annotations

import importlib.util
import json
import os
import tempfile
import unittest
from datetime import datetime, time, timedelta
from pathlib import Path

import pandas as pd

from src.config import Config
from src.services.intraday_execution_service import _cn_now
from src.storage import DatabaseManager, IntradayExecutionSignalRecord

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "intraday_watch_panel.py"
_SPEC = importlib.util.spec_from_file_location("intraday_watch_panel", _SCRIPT)
assert _SPEC and _SPEC.loader is not None
_PANEL = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_PANEL)


def _snapshot() -> dict:
    return {
        "generated_at": "2026-08-14T10:30:00.000000",
        "market": {
            "regime": {"regime": "range", "label": "震荡整理", "score": 0.0, "confidence": 0.4},
            "sentiment": {"level": "neutral", "label": "中性", "advance_ratio": 0.5, "block": False},
        },
        "stocks": [
            {
                "code": "600519", "name": "贵州茅台", "price": 1500.0, "score": 94.0,
                "bias": "看涨", "action": "strong_buy", "probability_up": 0.8952,
                "vol_ratio": 3.0,
                "entry": {"env_floor": 70.0, "vol_floor": 1.2, "eligible": True,
                          "position_pct": 70.0, "notes": []},
            },
            {
                "code": "300750", "name": "宁德时代", "price": 200.5, "score": None,
                "bias": None, "action": None, "probability_up": None, "vol_ratio": None,
                "entry": {"env_floor": 70.0, "vol_floor": 1.2, "eligible": False,
                          "position_pct": None, "notes": ["测试备注"]},
            },
        ],
    }


class IntradayWatchPanelTestCase(unittest.TestCase):
    def test_render_terminal_contains_key_fields(self) -> None:
        text = _PANEL.render_terminal(_snapshot())
        self.assertIn("盯盘快照 @ 2026-08-14T10:30:00", text)
        self.assertIn("震荡整理", text)
        self.assertIn("中性", text)
        self.assertIn("600519", text)
        self.assertIn("贵州茅台", text)
        self.assertIn("strong_buy", text)
        self.assertIn("70.00", text)
        self.assertIn("是", text)  # 可入场
        self.assertIn("测试备注", text)

    def test_render_terminal_error_row(self) -> None:
        snap = _snapshot()
        snap["stocks"] = [{"code": "TEST", "error": "数据源不可用"}]
        text = _PANEL.render_terminal(snap)
        self.assertIn("读取失败: 数据源不可用", text)

    def test_market_line_shows_warehouse_alignment_tag(self) -> None:
        """情绪统计来源为仓库对齐时，终端与 HTML 均标注。"""
        snap = _snapshot()
        snap["market"]["sentiment"]["stats_source"] = "warehouse"
        text = _PANEL.render_terminal(snap)
        self.assertIn("统计：仓库对齐", text)
        html = _PANEL.render_html(snap)
        self.assertIn("统计：仓库对齐", html)

    def test_render_html_self_contained(self) -> None:
        html = _PANEL.render_html(_snapshot())
        self.assertIn("<!DOCTYPE html>", html)
        self.assertIn("<table>", html)
        self.assertIn("600519", html)
        self.assertIn("贵州茅台", html)
        self.assertIn("setInterval", html)
        self.assertIn('fetch("latest.json"', html)
        # 初始数据内嵌为 JS 常量，可离线渲染
        self.assertIn("const INITIAL = {", html)
        # 自动刷新秒数写入 JS
        html15 = _PANEL.render_html(_snapshot(), refresh_seconds=5)
        self.assertIn("const REFRESH_SECONDS = 5;", html15)
        # 特殊字符转义（防止 HTML 注入）
        html2 = _PANEL.render_html({"generated_at": None, "market": {},
                                    "stocks": [{"code": "<script>", "entry": {}}]})
        self.assertIn("\\u003cscript", html2)
        self.assertEqual(html2.count("<script>"), 1)  # 仅页面自身脚本标签

    def test_main_missing_file_returns_1(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            code = _PANEL.main([str(Path(td) / "nope.json")])
        self.assertEqual(code, 1)

    def test_main_renders_and_writes_html(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            latest = td_path / "latest.json"
            latest.write_text(json.dumps(_snapshot(), ensure_ascii=False), encoding="utf-8")
            html = td_path / "panel.html"
            code = _PANEL.main([str(latest), "--html", str(html)])
            self.assertEqual(code, 0)
            self.assertTrue(html.is_file())
            self.assertIn("盯盘面板", html.read_text(encoding="utf-8"))

    def test_load_today_signals_reads_db(self) -> None:
        """当日信号回看：读库返回今日信号并带中文标签。"""
        tmp = tempfile.TemporaryDirectory()
        db_path = Path(tmp.name) / "panel.db"
        os.environ["DATABASE_PATH"] = str(db_path)
        Config.reset_instance()
        DatabaseManager.reset_instance()
        try:
            db = DatabaseManager.get_instance()
            with db.get_session() as session:
                session.add(IntradayExecutionSignalRecord(
                    code="600519", name="贵州茅台", market="cn", signal_type="entry_buy",
                    action="buy", score=80.0, current_price=1500.0, stop_loss=1477.5,
                    target_price=1522.5, vol_ratio=3.0, position_pct=50.0,
                    sentiment_level="neutral", reason="引擎strong_buy",
                    trade_date=_cn_now().date()))
                session.commit()
            signals = _PANEL.load_today_signals(limit=10)
            self.assertEqual(len(signals), 1)
            self.assertEqual(signals[0]["code"], "600519")
            self.assertEqual(signals[0]["label"], "买入")
        finally:
            DatabaseManager.reset_instance()
            Config.reset_instance()
            os.environ.pop("DATABASE_PATH", None)
            tmp.cleanup()

    def test_render_signals_terminal_and_html(self) -> None:
        """信号区块：终端含标签字段，HTML 含 INITIAL_SIGNALS 与表头。"""
        sig = [{"code": "600519", "name": "贵州茅台", "signal_type": "exit_stop",
                "label": "止损", "score": 30.0, "current_price": 1477.5,
                "stop_loss": 1477.5, "target_price": None, "vol_ratio": 2.1,
                "position_pct": None, "sentiment_level": "neutral",
                "created_at": "2026-08-14T14:30:00", "reason": "跌破止损"}]
        text = _PANEL.render_terminal(_snapshot(), signals=sig)
        self.assertIn("当日信号（1 条）", text)
        self.assertIn("止损", text)
        html = _PANEL.render_html(_snapshot(), signals=sig, refresh_seconds=0)
        self.assertIn("INITIAL_SIGNALS", html)
        self.assertIn("当日信号", html)
        self.assertIn("跌破止损", html)

    def test_main_with_signals_writes_html(self) -> None:
        """main --signals：读库并写入含信号区块的 HTML。"""
        tmp = tempfile.TemporaryDirectory()
        td_path = Path(tmp.name)
        os.environ["DATABASE_PATH"] = str(td_path / "panel.db")
        Config.reset_instance()
        DatabaseManager.reset_instance()
        try:
            db = DatabaseManager.get_instance()
            with db.get_session() as session:
                session.add(IntradayExecutionSignalRecord(
                    code="300750", name="宁德时代", market="cn", signal_type="reduce",
                    action="reduce", score=55.0, current_price=200.0, vol_ratio=2.5,
                    position_pct=50.0, sentiment_level="cautious",
                    reason="放量下跌减仓", trade_date=_cn_now().date()))
                session.commit()
            latest = td_path / "latest.json"
            latest.write_text(json.dumps(_snapshot(), ensure_ascii=False), encoding="utf-8")
            html = td_path / "panel.html"
            code = _PANEL.main([str(latest), "--html", str(html), "--signals", "10"])
            self.assertEqual(code, 0)
            content = html.read_text(encoding="utf-8")
            self.assertIn("当日信号", content)
            self.assertIn("300750", content)
        finally:
            DatabaseManager.reset_instance()
            Config.reset_instance()
            os.environ.pop("DATABASE_PATH", None)
            tmp.cleanup()

    def test_render_review_terminal_and_html(self) -> None:
        """复盘区块：终端含命中率，HTML 含 INITIAL_REVIEW 与表体。"""
        review = {
            "signals_total": 2, "evaluated": 2,
            "by_type": {
                "entry_buy|buy": {
                    "signal_type": "entry_buy", "action": "buy", "count": 2,
                    "horizons": {
                        "1": {"n": 2, "hits": 2, "directional": 2},
                        "5": {"n": 2, "hits": 2, "directional": 2},
                    },
                },
            },
            "by_date": {
                "2026-08-14": {
                    "1": {"n": 2, "hits": 2, "directional": 2},
                    "5": {"n": 2, "hits": 2, "directional": 2},
                },
            },
            "totals": {"1": {"n": 2, "hits": 2, "directional": 2},
                       "5": {"n": 2, "hits": 2, "directional": 2}},
            "tuning_track": {
                "baseline": {
                    "entry_h5_rate": 0.60, "entry_h5_n": 5,
                    "exit_h5_rate": 0.50, "exit_h5_n": 4,
                    "generated_at": "2026-08-13T16:00:00", "window": "2026-08-10..2026-08-13",
                },
                "comparisons": [
                    {"side": "entry", "before": 0.60, "now": 0.75, "delta_pp": 15.0,
                     "verdict": "改善", "applied_at": "2026-08-14T09:31:00"},
                    {"side": "exit", "before": 0.50, "now": 0.45, "delta_pp": -5.0,
                     "verdict": "恶化", "applied_at": "2026-08-14T09:31:00"},
                ],
            },
        }
        text = _PANEL.render_terminal(_snapshot(), signals=[], review=review)
        self.assertIn("信号复盘（2 条后验对齐）", text)
        self.assertIn("100.0%", text)
        self.assertIn("命中率走势（按日）", text)
        self.assertIn("2026-08-14", text)
        self.assertIn("调参跟踪（最近应用后对比）", text)
        self.assertIn("entry侧 h5：60.0% → 75.0%（+15.0pp ▲，应用时间 2026-08-14T09:31）", text)
        self.assertIn("exit侧 h5：50.0% → 45.0%（-5.0pp ▼，应用时间 2026-08-14T09:31）", text)
        html = _PANEL.render_html(_snapshot(), signals=[], review=review, refresh_seconds=0)
        self.assertIn("INITIAL_REVIEW", html)
        self.assertIn("review_rows", html)
        self.assertIn("信号复盘", html)
        self.assertIn("命中率走势", html)
        self.assertIn("review_trend_rows", html)
        self.assertIn("调参跟踪", html)
        self.assertIn("tuning_track_rows", html)
        self.assertIn("tuning_track_table", html)

    def test_render_review_without_tuning_track(self) -> None:
        """无调参跟踪时：终端与 HTML 均不出现该区块。"""
        review = {
            "signals_total": 1, "evaluated": 1,
            "by_type": {}, "by_date": {}, "totals": {},
            "advisory": {"notes": []},
        }
        text = _PANEL.render_terminal(_snapshot(), signals=[], review=review)
        self.assertNotIn("调参跟踪", text)
        html = _PANEL.render_html(_snapshot(), signals=[], review=review, refresh_seconds=0)
        self.assertNotIn("调参跟踪", html)
        self.assertNotIn("tuning_track_table", html)
        self.assertNotIn('<tbody id="tuning_track_rows">', html)

    def test_main_with_review_uses_injected_provider(self) -> None:
        """main --review：注入分钟K线提供者，输出含命中率复盘。"""
        tmp = tempfile.TemporaryDirectory()
        td_path = Path(tmp.name)
        os.environ["DATABASE_PATH"] = str(td_path / "panel.db")
        Config.reset_instance()
        DatabaseManager.reset_instance()
        try:
            db = DatabaseManager.get_instance()
            today = _cn_now().date()
            with db.get_session() as session:
                session.add(IntradayExecutionSignalRecord(
                    code="600519", name="贵州茅台", market="cn", signal_type="entry_buy",
                    action="buy", score=80.0, current_price=10.0, trade_date=today,
                    created_at=datetime.combine(today, time(10, 2))))
                session.commit()

            rows, prev = [], 10.0
            for i in range(8):
                close = 10.0 * (1.01 ** i)
                rows.append({
                    "date": datetime.combine(today, time(10, 0)) + timedelta(minutes=i),
                    "open": prev, "high": max(prev, close) * 1.0002,
                    "low": min(prev, close) * 0.9998, "close": close, "volume": 1.0,
                })
                prev = close
            rising = pd.DataFrame(rows)

            latest = td_path / "latest.json"
            latest.write_text(json.dumps(_snapshot(), ensure_ascii=False), encoding="utf-8")
            html = td_path / "panel.html"
            code = _PANEL.main([str(latest), "--html", str(html), "--signals", "10", "--review"],
                               df_provider=lambda c, d: rising)
            self.assertEqual(code, 0)
            content = html.read_text(encoding="utf-8")
            self.assertIn("信号复盘", content)
            self.assertIn("entry_buy", content)
        finally:
            DatabaseManager.reset_instance()
            Config.reset_instance()
            os.environ.pop("DATABASE_PATH", None)
            tmp.cleanup()

    def test_main_with_stats_json_renders_ledger(self) -> None:
        """main --stats：台账 JSON 作为复盘渲染进 HTML。"""
        stats = {
            "signals_total": 3, "evaluated": 3,
            "by_type": {
                "entry_buy|buy": {
                    "signal_type": "entry_buy", "action": "buy", "count": 3,
                    "horizons": {"1": {"n": 3, "hits": 2, "directional": 3}},
                },
            },
            "by_date": {}, "totals": {},
            "advisory": {"notes": ["买入侧 h5 命中率 66.7%（阈值 50%）：观察"]},
        }
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            stats_path = td_path / "stats.json"
            stats_path.write_text(json.dumps(stats, ensure_ascii=False), encoding="utf-8")
            latest = td_path / "latest.json"
            latest.write_text(json.dumps(_snapshot(), ensure_ascii=False), encoding="utf-8")
            html = td_path / "panel.html"
            code = _PANEL.main([str(latest), "--html", str(html), "--stats", str(stats_path)])
            self.assertEqual(code, 0)
            content = html.read_text(encoding="utf-8")
            self.assertIn("INITIAL_REVIEW", content)
            self.assertIn("entry_buy", content)
            self.assertIn("66.7%", content)

    def test_main_auto_loads_stats_without_flag(self) -> None:
        """默认自动带出盘后台账（无需 --stats 参数）。"""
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
            td_path = Path(td)
            stats_path = td_path / "stats.json"
            stats_path.write_text(json.dumps(stats, ensure_ascii=False), encoding="utf-8")
            latest = td_path / "latest.json"
            latest.write_text(json.dumps(_snapshot(), ensure_ascii=False), encoding="utf-8")
            html = td_path / "panel.html"
            original = _PANEL.DEFAULT_STATS_PATH
            _PANEL.DEFAULT_STATS_PATH = stats_path
            try:
                code = _PANEL.main([str(latest), "--html", str(html)])
            finally:
                _PANEL.DEFAULT_STATS_PATH = original
            self.assertEqual(code, 0)
            content = html.read_text(encoding="utf-8")
            self.assertIn("信号复盘", content)
            self.assertIn("entry_buy", content)


if __name__ == "__main__":
    unittest.main()
