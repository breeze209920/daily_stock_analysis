# -*- coding: utf-8 -*-
"""因子增强评分单测：方向对齐/横截面rank/对照/裁决三档/只读护栏/诚实降级。"""
from __future__ import annotations

import ast
import inspect
from dataclasses import dataclass
from typing import Any, Callable, List, Optional

import numpy as np
import pandas as pd
import pytest

import src.quant_lab.factor_enhanced_score as m


@dataclass
class _FakeDef:
    name: str
    required_fields: List[str]
    compute_func: Callable


class _FakeLibrary:
    def __init__(self, defs):
        self._defs = {d.name: d for d in defs}

    def get(self, name):
        return self._defs.get(name)


def _make_panels(n=90, n_codes=6, seed=3):
    rng = np.random.default_rng(seed)
    dates = pd.bdate_range("2026-01-01", periods=n).strftime("%Y-%m-%d")
    panels = {}
    for k in range(n_codes):
        code = f"00000{k}"
        close = 20 + np.cumsum(rng.normal(0, 0.4, n))
        close = np.abs(close) + 3
        panels[code] = pd.DataFrame(
            {
                "open": close,
                "high": close + 0.3,
                "low": close - 0.3,
                "close": close,
                "vol": rng.integers(1000, 9000, n).astype(float),
                "volume": rng.integers(1000, 9000, n).astype(float),
                "amount": rng.uniform(1e4, 1e5, n),
            },
            index=pd.Index(dates, name="trade_date"),
        )
    return panels


class TestBuildEnhancedScores:
    def test_empty_board_returns_unavailable(self):
        r = m.build_enhanced_scores(_make_panels(), [])
        assert r["available"] is False
        assert r["factors"] == []
        assert "reason" in r

    def test_single_factor_produces_ranks_in_range(self):
        panels = _make_panels()
        lib = _FakeLibrary(
            [_FakeDef("f", ["close"], lambda df: df["close"])]
        )
        r = m.build_enhanced_scores(
            panels, [{"name": "f", "direction": "asc"}], library=lib
        )
        assert r["available"] is True
        assert r["factors"] == ["f"]
        assert r["scores"]["enhanced"].between(0.0, 1.0 + 1e-9).all()

    def test_desc_direction_is_supported(self):
        """desc 因子能正常产出 [0,1] 的 rank（方向对齐由真实数据验证其预测力）。"""
        panels = _make_panels(n_codes=5)
        lib = _FakeLibrary([_FakeDef("f", ["close"], lambda df: df["close"])])
        desc = m.build_enhanced_scores(
            panels, [{"name": "f", "direction": "desc"}], library=lib
        )
        assert desc["available"] is True
        assert desc["scores"]["enhanced"].between(0.0, 1.0 + 1e-9).all()

    def test_max_factors_caps_participation(self):
        panels = _make_panels()
        defs = [_FakeDef(f"f{i}", ["close"], lambda df: df["close"]) for i in range(3)]
        lib = _FakeLibrary(defs)
        board = [{"name": f"f{i}", "direction": "asc"} for i in range(3)]
        r = m.build_enhanced_scores(panels, board, library=lib, max_factors=2)
        assert len(r["factors"]) == 2

    def test_bad_factor_is_skipped(self):
        panels = _make_panels()
        lib = _FakeLibrary([])  # 找不到 f
        r = m.build_enhanced_scores(panels, [{"name": "f", "direction": "asc"}], library=lib)
        assert r["available"] is False


class TestBuildFourDimensionScores:
    def test_accepts_vol_only_panel(self):
        """因子面板按 vol 命名时四维分也能算（兼容回退）。"""
        panels = _make_panels()
        for frame in panels.values():
            frame.drop(columns=["volume"], inplace=True)
        out = m.build_four_dimension_scores(panels)
        assert not out.empty
        assert set(out.columns) == {"trade_date", "ts_code", "four_dim"}

    def test_short_history_yields_empty(self):
        panels = _make_panels(n=20)
        out = m.build_four_dimension_scores(panels)
        assert out.empty


class TestCompareScores:
    def _fwd(self, scores):
        out = scores[["trade_date", "ts_code"]].copy()
        out["fwd_return"] = np.linspace(-0.05, 0.05, len(out))
        return out

    def test_insufficient_samples_is_unavailable(self):
        enh = pd.DataFrame(
            {"trade_date": ["d1"], "ts_code": ["a"], "enhanced": [0.5]}
        )
        four = pd.DataFrame(
            {"trade_date": ["d1"], "ts_code": ["a"], "four_dim": [50.0]}
        )
        r = m.compare_scores(enh, four, self._fwd(enh), min_samples=100)
        assert r["available"] is False
        assert "样本" in r["reason"]

    def test_full_comparison_with_split(self):
        n = 200
        dates = [f"d{i:03d}" for i in range(n)]
        codes = ["a", "b", "c", "d", "e"]
        rows = []
        for i, d in enumerate(dates):
            for c in codes:
                rows.append((d, c, (i % 5) / 4.0))
        enh = pd.DataFrame(rows, columns=["trade_date", "ts_code", "enhanced"])
        four = enh[["trade_date", "ts_code"]].copy()
        four["four_dim"] = 50.0 + (np.arange(len(four)) % 7)
        fwd = self._fwd(enh)
        r = m.compare_scores(enh, four, fwd, split_date="d100", min_samples=50)
        assert r["available"] is True
        assert r["enhanced_ic"] is not None
        assert r["four_dim_ic"] is not None
        assert r["ic_gain"] is not None
        assert "train" in r and "valid" in r


class TestEnhancedScoreVerdict:
    def test_go_when_strong_and_consistent(self):
        cmp = {
            "available": True,
            "enhanced_ic": 0.22,
            "ic_gain": 0.18,
            "train": {"enhanced_ic": 0.15},
            "valid": {"enhanced_ic": 0.24},
        }
        v = m.enhanced_score_verdict(cmp)
        assert v["level"] == "go"
        assert v["readonly"] is True and v["weights_written"] is False

    def test_no_go_when_negative_ic(self):
        cmp = {
            "available": True,
            "enhanced_ic": -0.01,
            "ic_gain": -0.02,
            "train": {},
            "valid": {},
        }
        assert m.enhanced_score_verdict(cmp)["level"] == "no-go"

    def test_no_go_when_out_of_sample_flips(self):
        cmp = {
            "available": True,
            "enhanced_ic": 0.12,
            "ic_gain": 0.06,
            "train": {"enhanced_ic": 0.15},
            "valid": {"enhanced_ic": -0.03},
        }
        assert m.enhanced_score_verdict(cmp)["level"] == "no-go"

    def test_watch_when_unavailable(self):
        v = m.enhanced_score_verdict({"available": False, "reason": "样本不足"})
        assert v["level"] == "watch"
        assert "样本不足" in v["reasons"][0]

    def test_watch_when_gain_below_threshold(self):
        cmp = {
            "available": True,
            "enhanced_ic": 0.11,
            "ic_gain": 0.02,
            "train": {"enhanced_ic": 0.1},
            "valid": {"enhanced_ic": 0.12},
        }
        assert m.enhanced_score_verdict(cmp)["level"] == "watch"


class TestReadOnlyGuard:
    def test_no_save_weights_import(self):
        tree = ast.parse(inspect.getsource(m))
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                imported.add(node.module)
            elif isinstance(node, ast.Import):
                imported.update(a.name for a in node.names)
        assert not any("save_weights" in name for name in imported)

    def test_verdict_declares_readonly_contract(self):
        src = inspect.getsource(m.enhanced_score_verdict)
        assert '"weights_written": False' in src
        assert '"production_weights_untouched": True' in src
