# -*- coding: utf-8 -*-
"""市场统计数据源健康台账（持久化 + 健康页渲染）单元测试。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from src.services.market_stats_health import (
    collect_stats_health_records,
    load_stats_health,
    record_stats_health,
    render_pre_check_summary_markdown,
    render_signal_stats_summary_markdown,
    render_stats_health_page,
    render_stats_health_summary_markdown,
    render_verify_summary_markdown,
)


def _payload(breadth: dict, region: str = "cn", markets: dict | None = None) -> dict:
    if markets is not None:
        return {"markets": markets}
    return {"region": region, "breadth": breadth}


def _warehouse_breadth(gap_pp: float = 4.0, live_diff: int = 116, wh_diff: int = 149) -> dict:
    return {
        "up_count": 2212,
        "down_count": 2593,
        "limit_up_count": 62,
        "limit_down_count": 15,
        "stats_source": "warehouse",
        "stats_consistency": "aligned",
        "stats_cross_check": {
            "date": "2026-08-14",
            "n": 2761,
            "live_up_ratio": 0.514,
            "warehouse_up_ratio": 0.46,
            "breadth_gap_pp": gap_pp,
            "live_limit_diff": live_diff,
            "warehouse_limit_diff": wh_diff,
        },
    }


class CollectHealthRecordsTestCase(unittest.TestCase):
    def test_aligned_record(self) -> None:
        records = collect_stats_health_records(_payload(_warehouse_breadth()))
        self.assertEqual(len(records), 1)
        rec = records[0]
        self.assertEqual(rec["date"], "2026-08-14")
        self.assertEqual(rec["region"], "cn")
        self.assertEqual(rec["verdict"], "aligned")
        self.assertEqual(rec["stats_source"], "warehouse")
        self.assertAlmostEqual(rec["breadth_gap_pp"], 4.0)

    def test_conflict_by_gap(self) -> None:
        records = collect_stats_health_records(_payload(_warehouse_breadth(gap_pp=18.3)))
        self.assertEqual(records[0]["verdict"], "conflict")

    def test_conflict_by_limit_sign(self) -> None:
        records = collect_stats_health_records(
            _payload(_warehouse_breadth(gap_pp=2.0, live_diff=-20, wh_diff=30))
        )
        self.assertEqual(records[0]["verdict"], "conflict")

    def test_off_session_when_not_comparable(self) -> None:
        breadth = _warehouse_breadth(gap_pp=48.7)
        breadth["stats_cross_check"]["comparable"] = False
        records = collect_stats_health_records(_payload(breadth))
        self.assertEqual(records[0]["verdict"], "off_session")

    def test_comparable_conflict_still_detected(self) -> None:
        breadth = _warehouse_breadth(gap_pp=48.7)
        breadth["stats_cross_check"]["comparable"] = True
        records = collect_stats_health_records(_payload(breadth))
        self.assertEqual(records[0]["verdict"], "conflict")

    def test_live_only_when_trading(self) -> None:
        breadth = {
            "up_count": 1,
            "down_count": 2,
            "stats_source": "live",
            "stats_consistency": "trading",
        }
        records = collect_stats_health_records(_payload(breadth))
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["verdict"], "live_only")
        self.assertIsNone(records[0].get("breadth_gap_pp"))

    def test_multi_market_payload(self) -> None:
        markets = {
            "cn": {"breadth": _warehouse_breadth()},
            "us": {"breadth": _warehouse_breadth(gap_pp=22.0)},
        }
        records = collect_stats_health_records(_payload(None, markets=markets))
        by_region = {r["region"]: r for r in records}
        self.assertEqual(set(by_region), {"cn", "us"})
        self.assertEqual(by_region["cn"]["verdict"], "aligned")
        self.assertEqual(by_region["us"]["verdict"], "conflict")

    def test_missing_breadth_ignored(self) -> None:
        self.assertEqual(collect_stats_health_records({"region": "cn"}), [])


class HealthLedgerTestCase(unittest.TestCase):
    def test_record_dedupes_by_date_region(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "history.json"
            record_stats_health(
                collect_stats_health_records(_payload(_warehouse_breadth())), path=path
            )
            rec2 = _warehouse_breadth(gap_pp=1.0)
            record_stats_health(
                collect_stats_health_records(_payload(rec2)), path=path
            )
            history = load_stats_health(path)
            self.assertEqual(len(history), 1)
            self.assertAlmostEqual(history[0]["breadth_gap_pp"], 1.0)

    def test_history_capped(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "history.json"
            records = []
            for day in range(1, 6):
                breadth = _warehouse_breadth()
                breadth["stats_cross_check"]["date"] = f"2026-08-{day:02d}"
                records.append(collect_stats_health_records(_payload(breadth))[0])
            record_stats_health(records, path=path, max_entries=3)
            history = load_stats_health(path)
            self.assertEqual(len(history), 3)
            self.assertEqual(history[0]["date"], "2026-08-05")

    def test_corrupt_history_returns_empty(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "history.json"
            path.write_text("{not json", encoding="utf-8")
            self.assertEqual(load_stats_health(path), [])


class RenderHealthPageTestCase(unittest.TestCase):
    def test_render_page_contains_rows_and_summary(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            history_path = Path(td) / "history.json"
            page_path = Path(td) / "health.md"
            aligned = _warehouse_breadth()
            aligned["stats_cross_check"]["date"] = "2026-08-12"
            conflict = _warehouse_breadth(gap_pp=20.0)
            conflict["stats_cross_check"]["date"] = "2026-08-13"
            record_stats_health(
                [
                    collect_stats_health_records(_payload(aligned))[0],
                    collect_stats_health_records(_payload(conflict))[0],
                    collect_stats_health_records(
                        _payload({"stats_source": "live", "stats_consistency": "trading"})
                    )[0],
                ],
                path=history_path,
            )
            page = render_stats_health_page(path=page_path, history_path=history_path)
            self.assertTrue(page_path.is_file())
            self.assertIn("✅ aligned", page)
            self.assertIn("⚠️ conflict", page)
            self.assertIn("➖ live_only", page)
            self.assertIn("2026-08-13", page)
            self.assertIn("共 3 条记录", page)

    def test_render_empty_page(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            page = render_stats_health_page(
                path=Path(td) / "health.md",
                history_path=Path(td) / "history.json",
            )
            self.assertIn("暂无记录", page)


class RenderSummaryMarkdownTestCase(unittest.TestCase):
    def test_summary_empty_without_history(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            summary = render_stats_health_summary_markdown(
                history_path=Path(td) / "history.json"
            )
        self.assertEqual(summary, "")

    def test_summary_lines_with_history(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            history_path = Path(td) / "history.json"
            record_stats_health(
                collect_stats_health_records(_payload(_warehouse_breadth())),
                path=history_path,
            )
            summary = render_stats_health_summary_markdown(history_path=history_path)
        self.assertIn("🩺 数据源健康台账", summary)
        self.assertIn("共 1 条", summary)
        self.assertIn("2026-08-14", summary)


    # --- 开盘前预检摘要/页小节 ---
    def _pre_check_file(self, td: str, *, warn: int = 0, fail: int = 0,
                        ok: int = 7) -> Path:
        pre = Path(td) / "pre_market_check_latest.json"
        pre.write_text(json.dumps({
            "generated_at": "2026-08-17T09:00:00",
            "counts": {"ok": ok, "warn": warn, "fail": fail},
            "need_alert": warn > 0 or fail > 0,
            "checks": [{"name": "日线仓库", "status": "ok", "detail": "ok"},
                       {"name": "盯盘池", "status": "warn" if warn else "ok",
                        "detail": "detail"}],
        }), encoding="utf-8")
        return pre

    def test_pre_check_summary_all_green(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pre = self._pre_check_file(td)
            summary = render_pre_check_summary_markdown(pre)
        self.assertIn("🌅 开盘前预检", summary)
        self.assertIn("全绿", summary)
        self.assertIn("2026-08-17", summary)

    def test_pre_check_summary_with_fail(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pre = self._pre_check_file(td, fail=1, ok=6)
            summary = render_pre_check_summary_markdown(pre)
        self.assertIn("1 项阻断", summary)

    def test_pre_check_summary_missing_returns_empty(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(
                render_pre_check_summary_markdown(Path(td) / "nope.json"), "")

    def test_pre_check_summary_corrupt_returns_empty(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            bad = Path(td) / "pre.json"
            bad.write_text("{broken", encoding="utf-8")
            self.assertEqual(render_pre_check_summary_markdown(bad), "")

    def test_render_page_includes_pre_check_section(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pre = self._pre_check_file(td, warn=1)
            page_path = Path(td) / "health.md"
            render_stats_health_page(
                path=page_path,
                history_path=Path(td) / "history.json",
                pre_check_path=pre,
            )
            body = page_path.read_text(encoding="utf-8")
        self.assertIn("## 开盘前预检", body)
        self.assertIn("⚠️ 1 项警告", body)
        self.assertIn("日线仓库", body)

    def test_render_page_without_pre_check_skips_section(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            page_path = Path(td) / "health.md"
            render_stats_health_page(
                path=page_path,
                history_path=Path(td) / "history.json",
                pre_check_path=Path(td) / "nope.json",
            )
            body = page_path.read_text(encoding="utf-8")
        self.assertNotIn("开盘前预检", body)


    # --- 命中回测摘要/页小节 ---
    def _verify_file(self, td: str, *, acceptance: bool = True) -> Path:
        vp = Path(td) / "market_review_hits_verify.json"
        vp.write_text(json.dumps({
            "generated_at": "2026-08-15T20:00:00",
            "summary": {
                "report_count": 4, "verified_count": 2,
                "data_consistent": 0, "data_conflicted": 4,
                "aligned_consistent": 3, "aligned_conflicted": 1,
                "aligned_acceptance": acceptance,
                "aligned_acceptance_text": "修复后一致性 3/4（目标 ≥3/4） → ✅ 达标",
                "verdict_5d": {"命中": 1, "部分命中": 1, "偏离": 0},
                "verdict_1d": {"命中": 1, "部分命中": 1, "偏离": 0},
            },
            "items": [
                {"date": "2026-07-28", "direction": "看多", "actual_5d": "看多",
                 "verdict_5d": "命中", "aligned_metric": "derived"},
                {"date": "2026-08-11", "direction": "看多", "actual_5d": "-",
                 "verdict_5d": "待验证", "aligned_metric": "derived"},
            ],
        }), encoding="utf-8")
        return vp

    def test_verify_summary_present(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            vp = self._verify_file(td)
            summary = render_verify_summary_markdown(vp)
        self.assertIn("🎯 大盘复盘命中回测", summary)
        self.assertIn("报告 4 份", summary)
        self.assertIn("✅ 达标", summary)

    def test_verify_summary_acceptance_fail(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            vp = self._verify_file(td, acceptance=False)
            summary = render_verify_summary_markdown(vp)
        self.assertIn("❌ 未达标", summary)

    def test_verify_summary_missing_or_corrupt_returns_empty(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(
                render_verify_summary_markdown(Path(td) / "nope.json"), "")
            bad = Path(td) / "bad.json"
            bad.write_text("{broken", encoding="utf-8")
            self.assertEqual(render_verify_summary_markdown(bad), "")

    def test_render_page_includes_verify_section(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            vp = self._verify_file(td)
            page_path = Path(td) / "health.md"
            render_stats_health_page(
                path=page_path,
                history_path=Path(td) / "history.json",
                pre_check_path=Path(td) / "nope.json",
                verify_path=vp,
            )
            body = page_path.read_text(encoding="utf-8")
        self.assertIn("## 大盘复盘命中回测", body)
        self.assertIn("| 2026-07-28 | 看多 | 看多 | 命中 | derived |", body)
        self.assertIn("| 2026-08-11 | 看多 | - | 待验证 | derived |", body)

    def test_render_page_without_verify_skips_section(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            page_path = Path(td) / "health.md"
            render_stats_health_page(
                path=page_path,
                history_path=Path(td) / "history.json",
                pre_check_path=Path(td) / "nope.json",
                verify_path=Path(td) / "nope.json",
            )
            body = page_path.read_text(encoding="utf-8")
        self.assertNotIn("大盘复盘命中回测", body)


    # --- 信号统计与调参跟踪摘要/页小节 ---
    def _signal_stats_file(self, td: str) -> Path:
        sp = Path(td) / "intraday_signal_stats.json"
        sp.write_text(json.dumps({
            "generated_at": "2026-08-15T14:13:00",
            "window": {"days": 10, "day_from": "2026-07-26", "day_to": "2026-08-15"},
            "signals_total": 12, "evaluated": 10,
            "totals": {"5": {"n": 12, "hits": 7, "directional": 10, "hit_rate": 0.7}},
            "tuning_track": {
                "baseline": {"entry_h5_rate": 0.5, "exit_h5_rate": 0.6},
                "comparisons": [
                    {"side": "entry", "before": 0.5, "now": 0.7, "delta_pp": 20.0,
                     "verdict": "改善", "applied_at": "2026-08-14T20:00:00"},
                    {"side": "exit", "before": 0.6, "now": 0.58, "delta_pp": -2.0,
                     "verdict": "恶化", "applied_at": "2026-08-14T20:00:00"},
                ],
            },
        }), encoding="utf-8")
        return sp

    def test_signal_stats_summary_present(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sp = self._signal_stats_file(td)
            summary = render_signal_stats_summary_markdown(sp)
        self.assertIn("📊 信号统计与调参跟踪", summary)
        self.assertIn("信号 12 条", summary)
        self.assertIn("h5 方向样本 10 命中率 70.0%", summary)
        self.assertIn("entry 改善 +20.0pp", summary)

    def test_signal_stats_summary_missing_or_corrupt_returns_empty(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(
                render_signal_stats_summary_markdown(Path(td) / "nope.json"), "")
            bad = Path(td) / "bad.json"
            bad.write_text("{broken", encoding="utf-8")
            self.assertEqual(render_signal_stats_summary_markdown(bad), "")

    def test_signal_stats_summary_no_tuning_track(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sp = Path(td) / "stats.json"
            sp.write_text(json.dumps({
                "generated_at": "2026-08-15T14:13:00",
                "window": {"day_from": "2026-07-26", "day_to": "2026-08-15"},
                "signals_total": 0, "evaluated": 0,
                "totals": {"5": {"n": 0, "hits": 0, "directional": 0, "hit_rate": None}},
                "tuning_track": {"baseline": None, "comparisons": []},
            }), encoding="utf-8")
            summary = render_signal_stats_summary_markdown(sp)
        self.assertIn("命中率 -", summary)
        self.assertNotIn("；调参", summary)

    def test_render_page_includes_signal_stats_section(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            sp = self._signal_stats_file(td)
            page_path = Path(td) / "health.md"
            render_stats_health_page(
                path=page_path,
                history_path=Path(td) / "history.json",
                pre_check_path=Path(td) / "nope.json",
                verify_path=Path(td) / "nope.json",
                signal_stats_path=sp,
            )
            body = page_path.read_text(encoding="utf-8")
        self.assertIn("## 信号统计与调参跟踪", body)
        self.assertIn("| entry | 50.0% | 70.0% | +20.0pp | 改善 |", body)
        self.assertIn("| exit | 60.0% | 58.0% | -2.0pp | 恶化 |", body)

    def test_render_page_without_signal_stats_skips_section(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            page_path = Path(td) / "health.md"
            render_stats_health_page(
                path=page_path,
                history_path=Path(td) / "history.json",
                pre_check_path=Path(td) / "nope.json",
                verify_path=Path(td) / "nope.json",
                signal_stats_path=Path(td) / "nope.json",
            )
            body = page_path.read_text(encoding="utf-8")
        self.assertNotIn("信号统计与调参跟踪", body)


    # --- 四合一页渲染快照（防结构回归漂移） ---
    def test_render_full_page_snapshot(self) -> None:
        """固定四类产物 → 断言四节顺序、关键行与页结构稳定。"""
        with tempfile.TemporaryDirectory() as td:
            history_path = Path(td) / "history.json"
            record_stats_health(
                collect_stats_health_records(_payload(_warehouse_breadth())),
                path=history_path,
            )
            pre = self._pre_check_file(td, warn=1)
            vp = self._verify_file(td)
            sp = self._signal_stats_file(td)
            page_path = Path(td) / "health.md"
            render_stats_health_page(
                path=page_path,
                history_path=history_path,
                pre_check_path=pre,
                verify_path=vp,
                signal_stats_path=sp,
            )
            body = page_path.read_text(encoding="utf-8")
        lines = body.splitlines()
        # 结构：标题行 → 四个小节标题按固定顺序
        self.assertEqual(lines[0], "# 🩺 市场统计数据源健康台账")
        sections = ["## 大盘复盘命中回测", "## 开盘前预检", "## 信号统计与调参跟踪"]
        positions = [body.index(s) for s in sections]
        self.assertEqual(positions, sorted(positions), "小节顺序漂移")
        # 关键行
        self.assertIn("> 🎯 大盘复盘命中回测：2026-08-15 报告 4 份", body)
        self.assertIn("> 🌅 开盘前预检：2026-08-17 8 项检查 ⚠️ 1 项警告", body)
        self.assertIn("> 📊 信号统计与调参跟踪：2026-08-15 14:13", body)
        self.assertIn("| 2026-07-28 | 看多 | 看多 | 命中 | derived |", body)
        self.assertIn("| entry | 50.0% | 70.0% | +20.0pp | 改善 |", body)
        # 行数稳定性（四节 + 台账表 + 明细表 + 空行）
        self.assertGreaterEqual(len(lines), 30)


if __name__ == "__main__":
    unittest.main()
