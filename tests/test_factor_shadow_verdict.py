# -*- coding: utf-8 -*-
"""多时段决定性裁决脚本的单测：切窗/排序/治理三档/账本幂等/只读护栏。"""
from __future__ import annotations

import ast
import inspect
import json

import pytest

import scripts.run_factor_shadow_verdict as v


def _dated(dates):
    return [
        {
            "date": d,
            "scores": {"trend": 50.0, "momentum": 50.0, "volume": 50.0, "volatility": 50.0},
            "next_return_pct": 1.0,
        }
        for d in dates
    ]


class TestSplitWindows:
    def test_three_contiguous_nonoverlapping_windows(self):
        dated = _dated([f"2026-01-{i:02d}" for i in range(1, 13)])
        wins = v._split_windows(dated, 3)
        assert len(wins) == 3
        flat = [s["date"] for w in wins for s in w]
        assert flat == [s["date"] for s in dated]  # 不重不漏
        assert [len(w) for w in wins] == [4, 4, 4]

    def test_uneven_window_sizes_are_balanced(self):
        dated = _dated([f"d{i}" for i in range(10)])
        wins = v._split_windows(dated, 3)
        assert [len(w) for w in wins] == [4, 3, 3]
        assert sum(len(w) for w in wins) == 10

    def test_windows_capped_by_sample_count(self):
        dated = _dated(["a", "b"])
        wins = v._split_windows(dated, 5)
        assert len(wins) == 2  # k 被样本数夹住

    def test_samples_sorted_by_date_before_split(self):
        """_build_dated_samples 按日期排序，切窗才是真时间窗。"""
        src = inspect.getsource(v._build_dated_samples)
        assert "sort" in src and '"date"' in src


class TestGovernanceVerdict:
    @pytest.mark.parametrize(
        "level,expected",
        [
            ("escalate_ready", "go"),
            ("tie", "no-go"),
            ("favor_production", "no-go"),
            ("insufficient", "watch"),
            ("favor_shadow", "watch"),
            ("", "watch"),
            (None, "watch"),
        ],
    )
    def test_level_to_governance(self, level, expected):
        assert v._governance_verdict({"level": level}) == expected


class TestLedger:
    def test_append_is_idempotent(self, tmp_path):
        led = tmp_path / "verdict.jsonl"
        result = {
            "governance_verdict": "no-go",
            "data": {"samples": 100},
            "evidence_gate": {"level": "tie", "metrics": {"consistency": 0.0}},
            "windows": [],
            "weights_written": False,
            "production_weights_untouched": True,
        }
        assert v._append_ledger(led, result) is True
        assert v._append_ledger(led, result) is False  # 同 identity 跳过
        assert len(led.read_text(encoding="utf-8").splitlines()) == 1

    def test_ledger_never_writes_weights(self, tmp_path):
        led = tmp_path / "verdict.jsonl"
        v._append_ledger(
            led,
            {
                "governance_verdict": "go",
                "data": {"samples": 1},
                "evidence_gate": {"level": "escalate_ready", "metrics": {}},
                "windows": [],
            },
        )
        row = json.loads(led.read_text(encoding="utf-8").strip())
        assert row["weights_written"] is False
        assert row["production_weights_untouched"] is True


class TestReadOnlyGuard:
    def test_no_save_weights_import(self):
        src = inspect.getsource(v)
        tree = ast.parse(src)
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    imported.add(alias.name)
        assert not any("save_weights" in name for name in imported)

    def test_default_ledger_under_data_dir(self):
        assert "data" in str(v.DEFAULT_LEDGER).lower()

    def test_run_verdict_declares_readonly_contract(self):
        src = inspect.getsource(v.run_verdict)
        assert '"readonly": True' in src
        assert '"weights_written": False' in src
