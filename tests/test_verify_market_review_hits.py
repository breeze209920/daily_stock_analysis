# -*- coding: utf-8 -*-
"""大盘复盘历史报告命中回测脚本单元测试。"""

from __future__ import annotations

import importlib.util
import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "verify_market_review_hits.py"
_SPEC = importlib.util.spec_from_file_location("verify_market_review_hits", _SCRIPT)
assert _SPEC and _SPEC.loader is not None
_MOD = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_MOD)


_SAMPLE_MD = """# 🎯 大盘复盘

## 2026-07-23 大盘复盘

> 今日A股市场整体呈现**小幅上涨**态势。

### 一、盘面总览
- **盘面信号**：43/100（震荡，需观察）
- **信号依据**：上涨家数占比 28%，亏钱效应较强。
- **操作建议**：信号分化，控制仓位并等待量价确认。

| 指标 | 数值 | 观察 |
|------|------|------|
| 上涨/下跌/平盘 | 1530 / 3876 / 122 | 上涨占比(不含平盘) 28.3% |
| 涨停/跌停 | 47 / 9 | 涨跌停差 +38 |
| 两市成交额 | 26686 亿 | 高活跃度 |

### 二、指数结构
| 指数 | 最新 | 涨跌幅 | 开盘 | 最高 | 最低 | 振幅 | 成交额(亿) |
|------|------|--------|------|------|------|------|-----------|
| 上证指数 | 3867.03 | 🟢 +0.07% | 3839.67 | 3884.44 | 3839.67 | N/A | 12581 |

### 三、板块主线
#### 行业板块领涨 Top 5
| 排名 | 行业板块 | 涨跌幅 |
|------|------|--------|
| 1 | 计算机、通信和其他电子设备制造业 | +3.07% |
| 2 | 综合 | +2.07% |
"""

# 修复后（§10.29 落地）对齐版报告样例：带「统计口径：日线仓库对齐」标注、
# 数据核验行与完整指数结构段，模拟 2026-08-17 起的报告形态。
_ALIGNED_SAMPLE_MD = """# 🎯 大盘复盘

## 2026-08-17 大盘复盘

> 今日A股市场整体呈现**偏暖**态势。

### 一、盘面总览
- **盘面信号**：60/100（偏暖，可进攻）
- **信号依据**：上涨家数占比 46%，量能健康。
- **操作建议**：关注主线延续与仓位纪律。
- **统计口径**：日线仓库对齐
- **数据核验**：宽度 Δ -1.3pp（同源校验通过）

| 指标 | 数值 | 观察 |
|------|------|------|
| 上涨/下跌/平盘 | 2212 / 2593 / 149 | 上涨占比(不含平盘) 46.0% |
| 涨停/跌停 | 62 / 15 | 涨跌停差 +47 |
| 两市成交额 | 20913 亿 | 高活跃度 |

### 二、指数结构
| 指数 | 最新 | 涨跌幅 | 开盘 | 最高 | 最低 | 振幅 | 成交额(亿) |
|------|------|--------|------|------|------|------|-----------|
| 上证指数 | 3890.12 | 🟢 +0.60% | 3875.00 | 3910.44 | 3866.10 | 1.14% | 12581 |
| 深证成指 | 10450.33 | 🟢 +0.80% | 10400.20 | 10520.00 | 10390.00 | 1.24% | 8322 |
| 创业板指 | 2210.45 | 🟡 +0.35% | 2200.00 | 2225.60 | 2190.00 | 1.61% | 3210 |
"""


class VerifyMarketReviewHitsTestCase(unittest.TestCase):
    def test_parse_report_extracts_signal_and_breadth(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "market_review_20260723.md"
            p.write_text(_SAMPLE_MD, encoding="utf-8")
            rep = _MOD.parse_report(p)
        self.assertTrue(rep["parse_ok"])
        self.assertEqual(rep["date"], "2026-07-23")
        self.assertEqual(rep["score"], 43)
        self.assertEqual(rep["score_label"], "震荡，需观察")
        self.assertEqual(rep["direction"], "中性")
        self.assertEqual(rep["advice"], "信号分化，控制仓位并等待量价确认。")
        self.assertEqual(rep["report_breadth"], {"up": 1530.0, "down": 3876.0, "flat": 122.0})
        self.assertAlmostEqual(rep["report_up_ratio"], 0.283, places=3)
        self.assertEqual(rep["report_limit"], {"up": 47.0, "down": 9.0, "diff": 38.0})
        self.assertEqual(rep["report_amount_yi"], 26686.0)
        self.assertEqual(rep["indexes"]["sh"]["close"], 3867.03)
        self.assertAlmostEqual(rep["indexes"]["sh"]["pct"], 0.07)
        self.assertEqual(rep["sector_top"][0]["name"], "计算机、通信和其他电子设备制造业")

    def test_verdict_mapping(self) -> None:
        self.assertEqual(_MOD._hit_verdict("看多", "看多"), "命中")
        self.assertEqual(_MOD._hit_verdict("看空", "看空"), "命中")
        self.assertEqual(_MOD._hit_verdict("看多", "看空"), "偏离")
        self.assertEqual(_MOD._hit_verdict("看空", "看多"), "偏离")
        self.assertEqual(_MOD._hit_verdict("中性", "看多"), "部分命中")
        self.assertEqual(_MOD._hit_verdict("看多", "中性"), "部分命中")
        self.assertEqual(_MOD._hit_verdict("看多", "待验证"), "待验证")
        self.assertEqual(_MOD._actual_direction(None), "待验证")
        self.assertEqual(_MOD._actual_direction(0.5), "看多")
        self.assertEqual(_MOD._actual_direction(-0.5), "看空")
        self.assertEqual(_MOD._actual_direction(0.1), "中性")

    def test_forward_cumulative(self) -> None:
        daily = {
            date(2026, 7, 20): {"avg_pct": 1.0},
            date(2026, 7, 21): {"avg_pct": -2.0},
            date(2026, 7, 22): {"avg_pct": 0.5},
            date(2026, 7, 23): {"avg_pct": 0.3},
            date(2026, 7, 24): {"avg_pct": -0.4},
            date(2026, 7, 27): {"avg_pct": 0.9},
        }
        self.assertAlmostEqual(
            _MOD._forward_cumulative(daily, date(2026, 7, 22), 2), 0.3 + (-0.4))
        self.assertAlmostEqual(
            _MOD._forward_cumulative(daily, date(2026, 7, 23), 2), -0.4 + 0.9)
        self.assertIsNone(_MOD._forward_cumulative(daily, date(2026, 7, 23), 3))
        self.assertIsNone(_MOD._forward_cumulative(daily, date(2026, 7, 23), 5))

    def test_parse_aligned_report_marker_and_indexes(self) -> None:
        # 08-17 起对齐版报告：命中 §10.29 标注、宽度/涨跌停/成交额与指数段完整解析。
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "market_review_20260817.md"
            p.write_text(_ALIGNED_SAMPLE_MD, encoding="utf-8")
            rep = _MOD.parse_report(p)
        self.assertTrue(rep["aligned_marker"])
        self.assertEqual(rep["date"], "2026-08-17")
        self.assertEqual(rep["score"], 60)
        self.assertEqual(rep["score_label"], "偏暖，可进攻")
        self.assertEqual(rep["direction"], "看多")
        self.assertEqual(rep["report_breadth"], {"up": 2212.0, "down": 2593.0, "flat": 149.0})
        self.assertEqual(rep["report_limit"], {"up": 62.0, "down": 15.0, "diff": 47.0})
        self.assertEqual(rep["report_amount_yi"], 20913.0)
        self.assertEqual(set(rep["indexes"].keys()), {"sh", "sz", "cyb"})
        self.assertAlmostEqual(rep["indexes"]["sh"]["pct"], 0.60)
        self.assertAlmostEqual(rep["indexes"]["cyb"]["pct"], 0.35)

    def test_aligned_report_consistent_with_warehouse(self) -> None:
        # 对齐版报告与仓库同源：08-18 回跑时原始一致性应转 True（runbook 验收升级前置）。
        daily = {
            date(2026, 8, 17): {"n": 4954.0, "avg_pct": 0.31, "med_pct": 0.28,
                                "up": 2212.0, "dn": 2593.0, "up_ratio": 2212.0 / 4805.0,
                                "limit_up": 62.0, "limit_dn": 15.0, "limit_diff": 47.0,
                                "amount_yi": 20913.0, "amount_coverage": 0.99},
        }
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            (td_path / "market_review_20260817.md").write_text(_ALIGNED_SAMPLE_MD, encoding="utf-8")
            with patch.object(_MOD, "load_warehouse_daily", return_value=daily):
                result = _MOD.build_verification(td_path, Path("/nonexistent/warehouse.duckdb"))
        self.assertEqual(result["summary"]["report_count"], 1)
        item = result["items"][0]
        self.assertTrue(item["aligned_marker"])
        self.assertEqual(item["aligned_metric"], "real")
        self.assertEqual(item["data_checks"].get("breadth"), "一致")
        self.assertEqual(item["data_checks"].get("limit"), "一致")
        self.assertEqual(item["data_checks"].get("amount"), "正常")
        self.assertNotIn("index", item["data_checks"])
        self.assertTrue(item["data_consistent"])
        self.assertTrue(item["aligned_consistent"])

    def test_report_date_without_warehouse_day_does_not_crash(self) -> None:
        # 报告日期在仓库最大日期之外（如 08-17 报告当天跑、仓库尚未刷新）：
        # warehouse_day=None 时不得抛异常，宽度/涨跌停判定跳过，仅成交额/指数参与。
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            (td_path / "market_review_20260817.md").write_text(_ALIGNED_SAMPLE_MD, encoding="utf-8")
            with patch.object(_MOD, "load_warehouse_daily", return_value={}):
                result = _MOD.build_verification(td_path, Path("/nonexistent/warehouse.duckdb"))
        item = result["items"][0]
        self.assertIsNone(item["warehouse_day"])
        self.assertNotIn("breadth", item["data_checks"])
        self.assertNotIn("limit", item["data_checks"])
        self.assertEqual(item["data_checks"].get("amount"), "正常")
        # 部分核验（成交额/指数）通过：按真实口径计入验收
        self.assertEqual(item["aligned_metric"], "real")
        self.assertTrue(item["aligned_consistent"])

    def test_aligned_report_missing_indexes_fails_real_acceptance(self) -> None:
        # 对齐版报告缺指数段 → 真实核验不达标（aligned_marker 不再豁免指数缺失）
        import re as _re
        md = _re.sub(
            r"### 二、指数结构\n.*?(?=\n### |\Z)",
            "### 二、指数结构\n暂无指数数据。\n",
            _ALIGNED_SAMPLE_MD,
            flags=_re.S,
        )
        daily = {
            date(2026, 8, 17): {"n": 4954.0, "avg_pct": 0.31, "med_pct": 0.28,
                                "up": 2212.0, "dn": 2593.0, "up_ratio": 2212.0 / 4805.0,
                                "limit_up": 62.0, "limit_dn": 15.0, "limit_diff": 47.0,
                                "amount_yi": 20913.0, "amount_coverage": 0.99},
        }
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            (td_path / "market_review_20260817.md").write_text(md, encoding="utf-8")
            with patch.object(_MOD, "load_warehouse_daily", return_value=daily):
                result = _MOD.build_verification(td_path, Path("/nonexistent/warehouse.duckdb"))
        item = result["items"][0]
        self.assertTrue(item["aligned_marker"])
        self.assertEqual(item["aligned_metric"], "real")
        self.assertEqual(item["data_checks"].get("index"), "缺失")
        self.assertFalse(item["data_consistent"])
        self.assertFalse(item["aligned_consistent"])

    def test_build_verification_with_fixture(self) -> None:
        daily = {
            date(2026, 7, 23): {"n": 4951.0, "avg_pct": 1.78, "med_pct": 1.77,
                                "up": 3787.0, "dn": 1111.0, "up_ratio": 0.773,
                                "limit_up": 128.0, "limit_dn": 7.0, "limit_diff": 121.0},
            date(2026, 7, 24): {"n": 4950.0, "avg_pct": -2.63, "med_pct": -2.85,
                                "up": 1000.0, "dn": 3950.0, "up_ratio": 0.202,
                                "limit_up": 5.0, "limit_dn": 60.0, "limit_diff": -55.0},
            date(2026, 7, 27): {"n": 4945.0, "avg_pct": 3.09, "med_pct": 2.80,
                                "up": 4200.0, "dn": 745.0, "up_ratio": 0.849,
                                "limit_up": 200.0, "limit_dn": 2.0, "limit_diff": 198.0},
        }
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            (td_path / "market_review_20260723.md").write_text(_SAMPLE_MD, encoding="utf-8")
            with patch.object(_MOD, "load_warehouse_daily", return_value=daily):
                result = _MOD.build_verification(td_path, Path("/nonexistent/warehouse.duckdb"))
        self.assertEqual(result["summary"]["report_count"], 1)
        item = result["items"][0]
        self.assertEqual(item["direction"], "中性")
        self.assertEqual(item["data_consistent"], False)  # 报告 28.3% vs 仓库 77.3%
        self.assertIn("矛盾", item["data_checks"]["breadth"])
        self.assertEqual(item["actual_1d"], "看空")
        self.assertEqual(item["verdict_5d"], "待验证")  # 5 个交易日后无数据
        # 对齐口径推演：宽度/涨跌停覆盖一致，成交额仓库覆盖率不足 → 覆盖不足（不算矛盾）
        self.assertTrue(item["aligned_consistent"])
        self.assertEqual(item["aligned_checks"]["breadth"], "一致")
        self.assertEqual(item["aligned_checks"]["limit"], "一致")
        self.assertEqual(item["aligned_checks"]["amount"], "覆盖不足")
        self.assertNotIn("index", item["aligned_checks"])  # 样例报告含上证指数
        self.assertTrue(result["summary"]["aligned_acceptance"])

    def test_aligned_consistent_fails_on_index_missing(self) -> None:
        """指数段缺失属对齐范围外 → 修复后一致性不达标。"""
        md = _SAMPLE_MD.replace(
            "### 二、指数结构\n| 指数 | 最新 | 涨跌幅 | 开盘 | 最高 | 最低 | 振幅 | 成交额(亿) |\n|------|------|--------|------|------|------|------|-----------|\n| 上证指数 | 3867.03 | 🟢 +0.07% | 3839.67 | 3884.44 | 3839.67 | N/A | 12581 |\n",
            "",
        )
        daily = {
            date(2026, 7, 23): {"n": 4951.0, "avg_pct": 1.78, "med_pct": 1.77,
                                "up": 3787.0, "dn": 1111.0, "up_ratio": 0.773,
                                "limit_up": 128.0, "limit_dn": 7.0, "limit_diff": 121.0},
        }
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            (td_path / "market_review_20260723.md").write_text(md, encoding="utf-8")
            with patch.object(_MOD, "load_warehouse_daily", return_value=daily):
                result = _MOD.build_verification(td_path, Path("/nonexistent/warehouse.duckdb"))
        item = result["items"][0]
        self.assertEqual(item["aligned_checks"]["index"], "缺失")
        self.assertFalse(item["aligned_consistent"])
        self.assertFalse(result["summary"]["aligned_acceptance"])
        self.assertIn("未达标", result["summary"]["aligned_acceptance_text"])

    def test_aligned_amount_checked_when_warehouse_covers(self) -> None:
        """仓库 amount 覆盖率足时，对齐成交额标记正常。"""
        daily = {
            date(2026, 7, 23): {"n": 4951.0, "avg_pct": 1.78, "med_pct": 1.77,
                                "up": 3787.0, "dn": 1111.0, "up_ratio": 0.773,
                                "limit_up": 128.0, "limit_dn": 7.0, "limit_diff": 121.0,
                                "amount_yi": 20913.5, "amount_coverage": 0.999},
        }
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            (td_path / "market_review_20260723.md").write_text(_SAMPLE_MD, encoding="utf-8")
            with patch.object(_MOD, "load_warehouse_daily", return_value=daily):
                result = _MOD.build_verification(td_path, Path("/nonexistent/warehouse.duckdb"))
        item = result["items"][0]
        self.assertEqual(item["aligned_checks"]["amount"], "正常")
        self.assertEqual(item["aligned_stats"]["amount_yi"], 20913.5)


    def test_render_markdown_includes_health_summary(self) -> None:
        """运维联动：健康台账摘要并入报告顶部（收盘后一页看完数据源健康 + 命中回测）。"""
        result = {
            "generated_at": "2026-08-15",
            "warehouse": "/tmp/w.duckdb",
            "daily_range": ["2026-07-23", "2026-08-14"],
            "summary": {
                "report_count": 4, "verified_count": 2,
                "data_consistent": 0, "data_conflicted": 4,
                "aligned_consistent": 3, "aligned_conflicted": 1,
                "aligned_acceptance": True,
                "aligned_acceptance_text": "修复后一致性 3/4（目标 ≥3/4） → ✅ 达标",
                "verdict_5d": {"命中": 1, "部分命中": 1, "偏离": 0},
                "verdict_1d": {"命中": 1, "部分命中": 1, "偏离": 0},
            },
            "items": [],
        }
        md = _MOD.render_markdown(result, "> 🩺 数据源健康台账：共 1 条，最新 2026-08-14 cn 状态 conflict")
        self.assertIn("## 运维联动（数据源健康）", md)
        self.assertIn("> 🩺 数据源健康台账：共 1 条，最新 2026-08-14 cn 状态 conflict", md)
        self.assertLess(md.index("## 运维联动"), md.index("## 汇总"))

    def test_render_markdown_health_summary_empty_note(self) -> None:
        """无健康台账记录 → 报告顶部给引导提示，不崩溃。"""
        result = {
            "generated_at": "2026-08-15",
            "warehouse": "/tmp/w.duckdb",
            "daily_range": ["2026-07-23", "2026-08-14"],
            "summary": {
                "report_count": 0, "verified_count": 0,
                "data_consistent": 0, "data_conflicted": 0,
                "aligned_consistent": 0, "aligned_conflicted": 0,
                "aligned_acceptance": False,
                "aligned_acceptance_text": "暂无报告",
                "verdict_5d": {"命中": 0, "部分命中": 0, "偏离": 0},
                "verdict_1d": {"命中": 0, "部分命中": 0, "偏离": 0},
            },
            "items": [],
        }
        md = _MOD.render_markdown(result, "")
        self.assertIn("## 运维联动（数据源健康）", md)
        self.assertIn("暂无记录", md)

    def test_main_passes_health_history_summary(self) -> None:
        """main 读取健康台账并把摘要传入 render_markdown（收盘后一键联动入口）。"""
        result = {
            "generated_at": "2026-08-15",
            "warehouse": "/tmp/w.duckdb",
            "daily_range": ["2026-07-23", "2026-08-14"],
            "summary": {
                "report_count": 0, "verified_count": 0,
                "data_consistent": 0, "data_conflicted": 0,
                "aligned_consistent": 0, "aligned_conflicted": 0,
                "aligned_acceptance": False,
                "aligned_acceptance_text": "暂无报告",
                "verdict_5d": {"命中": 0, "部分命中": 0, "偏离": 0},
                "verdict_1d": {"命中": 0, "部分命中": 0, "偏离": 0},
            },
            "items": [],
        }
        with tempfile.TemporaryDirectory() as td:
            health = Path(td) / "market_stats_alignment_history.json"
            health.write_text(json.dumps([{
                "date": "2026-08-14", "region": "cn", "verdict": "conflict",
                "stats_source": "warehouse", "run_at": "2026-08-14 23:00:00",
            }]), encoding="utf-8")
            with patch.object(_MOD, "build_verification", return_value=result) as mock_build, \
                    patch.object(_MOD, "render_markdown", return_value="md") as mock_render:
                rc = _MOD.main(["--reports-dir", td, "--md", str(Path(td) / "v.md"),
                                "--health-history", str(health)])
        self.assertEqual(rc, 0)
        mock_build.assert_called_once()
        self.assertEqual(mock_render.call_count, 1)
        self.assertIn("🩺 数据源健康台账：共 1 条", mock_render.call_args[0][1])

    def test_main_refreshes_health_page_after_json(self) -> None:
        """写 json 产物后自动刷新三合一运维页（verify_path 指向本次产物）。"""
        result = {
            "generated_at": "2026-08-15",
            "warehouse": "/tmp/w.duckdb",
            "daily_range": ["2026-07-23", "2026-08-14"],
            "summary": {
                "report_count": 1, "verified_count": 1,
                "data_consistent": 1, "data_conflicted": 0,
                "aligned_consistent": 1, "aligned_conflicted": 0,
                "aligned_acceptance": True,
                "aligned_acceptance_text": "修复后一致性 1/1 → ✅ 达标",
                "verdict_5d": {"命中": 1, "部分命中": 0, "偏离": 0},
                "verdict_1d": {"命中": 1, "部分命中": 0, "偏离": 0},
            },
            "items": [],
        }
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            with patch.object(_MOD, "build_verification", return_value=result), \
                    patch.object(_MOD, "render_markdown", return_value="md"), \
                    patch.object(_MOD, "render_stats_health_page") as mock_page:
                rc = _MOD.main(["--reports-dir", str(td_path),
                                "--md", str(td_path / "v.md"),
                                "--json", str(td_path / "hits.json"),
                                "--health-page", str(td_path / "health.md")])
        self.assertEqual(rc, 0)
        self.assertEqual(mock_page.call_count, 1)
        kwargs = mock_page.call_args.kwargs
        self.assertEqual(kwargs["verify_path"], td_path / "hits.json")
        self.assertEqual(kwargs["path"], td_path / "health.md")


if __name__ == "__main__":
    unittest.main()
