# -*- coding: utf-8 -*-
"""行业中性相对强弱 / 配置 / 报告组装的回归测试（不依赖网络与仓库）。"""

from __future__ import annotations

import json

import pytest

from scripts import build_strength_report as report
from src.services.quant import industry_map, strength_config
from src.services.quant import relative_strength as rs


@pytest.fixture(autouse=True)
def _clear_caches():
    industry_map.clear_cache()
    strength_config.clear_cache()
    yield
    industry_map.clear_cache()
    strength_config.clear_cache()


# ── 行业映射 ────────────────────────────────────────────────────────────────
def _write_hierarchy(path, levels):
    path.write_text(json.dumps({"levels": levels}, ensure_ascii=False), encoding="utf-8")


def test_industry_map_reads_sw1_and_sw2(tmp_path, monkeypatch):
    path = tmp_path / "industry.json"
    _write_hierarchy(
        path,
        [
            {
                "name": "电子",
                "children": [
                    {"name": "半导体", "members": ["600519.SH", "000001"]},
                    {"name": "消费电子", "members": ["300750"]},
                ],
            },
            {"name": "医药生物", "children": [{"name": "化学制药", "members": ["600000"]}]},
        ],
    )
    monkeypatch.setenv("DSA_INDUSTRY_HIERARCHY_PATH", str(path))

    sw1 = industry_map.load_industry_map("sw1")
    assert sw1 == {"600519": "电子", "000001": "电子", "300750": "电子", "600000": "医药生物"}
    assert industry_map.industry_of("sh600519") == "电子"
    assert industry_map.industry_of("600519.SH", "sw2") == "半导体"
    assert industry_map.industry_of("999999") is None
    assert industry_map.describe()["codes"] == 4


def test_industry_map_missing_file_is_fail_open(tmp_path, monkeypatch):
    monkeypatch.setenv("DSA_INDUSTRY_HIERARCHY_PATH", str(tmp_path / "absent.json"))
    assert industry_map.load_industry_map() == {}
    assert industry_map.industry_of("600519") is None


# ── 行业中性分位 ────────────────────────────────────────────────────────────
def _stock(code: str, change: float, industry: str) -> dict:
    prev = 10.0
    close = prev * (1 + change / 100.0)
    return {
        "code": code,
        "name": code,
        "prev_close": prev,
        "close": round(close, 4),
        "open": prev,
        "high": round(max(prev, close) * 1.01, 4),
        "low": round(min(prev, close) * 0.99, 4),
        "target_date": "2026-11-04",
        "as_of_date": "2026-11-03",
        "change_pct": change,
        "_industry": industry,
    }


def _setup_sectors():
    hot = [_stock(f"60000{idx}", 5.0 - idx, "热门板块") for idx in range(5)]
    cold = [_stock(f"00000{idx}", -1.0 - idx, "冷门板块") for idx in range(5)]
    mapping = {row["code"]: row["_industry"] for row in hot + cold}
    items = {row["code"]: row for row in hot + cold}
    return items, mapping


def test_industry_neutral_removes_sector_beta():
    items, mapping = _setup_sectors()
    meta = rs.attach_relative_strength(
        items, industry_of=lambda code: mapping.get(code), min_industry_size=2, min_samples=5
    )

    assert meta["industry"]["applied"] is True
    assert meta["industry"]["applied_groups"] == 2
    # 热门板块第 3 名：全市场仍偏强，但组内只排中游 → 被降档。
    third = items["600002"]
    assert third["rel_strength_band"] in {"强势领涨", "偏强"}
    assert third["rel_strength_industry_band"] == "中性"
    assert third["rel_strength_industry_name"] == "热门板块"
    # 冷门板块第 1 名：全市场中性，但组内最强 → 行业中性识别出个股 alpha。
    best_cold = items["000000"]
    assert best_cold["rel_strength_band"] == "中性"
    assert best_cold["rel_strength_industry_band"] == "强势领涨"


def test_industry_group_too_small_falls_back_to_global():
    items = {
        "600000": _stock("600000", 3.0, "小组"),
        "600001": _stock("600001", 2.0, "小组"),
        "000001": _stock("000001", 1.0, "大组"),
        "000002": _stock("000002", 0.5, "大组"),
        "000003": _stock("000003", 0.2, "大组"),
    }
    mapping = {code: row["_industry"] for code, row in items.items()}
    meta = rs.attach_relative_strength(
        items, industry_of=lambda code: mapping.get(code), min_industry_size=3, min_samples=3
    )

    assert meta["industry"]["skipped_small_groups"] == 1
    assert "rel_strength_industry_band" not in items["600000"]
    assert items["000001"]["rel_strength_industry_rank"] == 1
    assert items["000001"]["rel_strength_industry_band"] == "偏强"


def test_anchor_mode_falls_back_to_model_raw_close():
    """``CLOSE_MODE=anchor`` 时展示收盘恒等锚点，必须退回模型原始收盘排序。"""
    items = {}
    for idx in range(6):
        row = _stock(f"60010{idx}", 0.0, "同一行业")
        row["model_raw_close"] = 10.0 * (1 + (idx - 2.5) * 0.01)
        items[row["code"]] = row

    meta = rs.attach_relative_strength(items, min_samples=5)
    assert meta["return_basis"] == "model_raw_close"
    assert meta["return_basis_diagnostics"]["degenerate"] is False
    assert items["600105"]["rel_strength_return_basis"] == "model_raw_close"
    assert items["600105"]["rel_strength_band"] == "强势领涨"


def test_all_flat_returns_do_not_fabricate_rank():
    items = {f"60010{idx}": _stock(f"60010{idx}", 0.0, "同一行业") for idx in range(6)}
    meta = rs.attach_relative_strength(items, min_samples=5)
    assert meta["applied"] is False
    assert meta["reason"] == "degenerate_returns"
    assert "rel_strength_pct" not in items["600100"]


def test_industry_unmapped_is_counted():
    items, _ = _setup_sectors()
    meta = rs.attach_relative_strength(
        items, industry_of=lambda code: None, min_industry_size=2, min_samples=5
    )
    assert meta["industry"]["applied"] is False
    assert meta["industry"]["unmapped"] == 10
    assert meta["industry"]["reason"] == "industry_unavailable"


# ── 配置 ────────────────────────────────────────────────────────────────────
def test_config_invalid_values_fall_back(tmp_path, monkeypatch):
    path = tmp_path / "cfg.json"
    path.write_text(
        json.dumps(
            {
                "range": {"level": 2.0, "sigma_scale": -1},
                "probability": {"calibration_enabled": False},
                "strength": {
                    "mode": "unknown",
                    "min_samples": 0,
                    "min_industry_size": 1,
                    "bands": [[10, "低"], [90, "高"]],
                },
                "report": {"top_n": 0, "chart_days": 1, "ledger_days": 0},
            }
        ),
        encoding="utf-8",
    )
    monkeypatch.setenv("RANGE_PROB_STRENGTH_CONFIG_FILE", str(path))

    cfg = strength_config.load_config()
    assert cfg["range"]["level"] == 0.999
    assert cfg["range"]["sigma_scale"] == 0.1
    assert cfg["probability"]["calibration_enabled"] is False
    assert cfg["strength"]["mode"] == "industry"
    assert cfg["strength"]["min_samples"] == 2
    assert cfg["strength"]["min_industry_size"] == 2
    assert cfg["strength"]["bands"] == [(90.0, "强势领涨"), (70.0, "偏强"), (30.0, "中性"), (10.0, "偏弱"), (0.0, "弱势领跌")]
    assert cfg["report"] == {"top_n": 1, "chart_days": 10, "ledger_days": 1}


def test_config_overrides_keep_source(tmp_path, monkeypatch):
    path = tmp_path / "cfg.json"
    path.write_text(json.dumps({"range": {"level": 0.8}}), encoding="utf-8")
    monkeypatch.setenv("RANGE_PROB_STRENGTH_CONFIG_FILE", str(path))

    cfg = strength_config.with_overrides(
        strength_config.load_config(), level=0.9, strength_mode="global", top_n=5
    )
    assert cfg["range"]["level"] == 0.9
    assert cfg["strength"]["mode"] == "global"
    assert cfg["report"]["top_n"] == 5
    assert strength_config.describe(cfg)["found"] is True


# ── 报告组装 ────────────────────────────────────────────────────────────────
def _bars(price: float, days: int = 30):
    """带轻微趋势的日线，保证 σ > 0（全平的 K 线无法算区间）。"""
    rows = []
    previous = price
    for idx in range(days):
        close = price * (1 + ((idx % 5) - 2) * 0.01)
        rows.append(
            {
                "date": f"2026-10-{idx + 1:02d}",
                "open": previous,
                "high": max(previous, close) * 1.005,
                "low": min(previous, close) * 0.995,
                "close": close,
            }
        )
        previous = close
    return rows


def test_assemble_report_contains_charts_kpi_and_bias():
    items, mapping = _setup_sectors()
    history = {code: _bars(row["close"]) for code, row in items.items()}
    ledger = [
        {
            "anchor_close": 10.0,
            "actual_close": 11.0,
            "pred_close": 10.5,
            "prob_up": 70.0,
            "prob_raw": 60.0,
            "prob_sigma_pct": 2.0,
            "range_low": 9.4,
            "range_high": 10.6,
            "actual_quality_reason": None,
        }
    ]
    cfg = strength_config.normalize(
        {
            "range": {"level": 0.8, "sigma_scale": 1.8},
            "strength": {"mode": "industry", "min_industry_size": 2, "min_samples": 5},
            "report": {"top_n": 4, "chart_days": 30, "ledger_days": 90},
        }
    )
    data = report.assemble(
        items,
        cfg,
        history=history,
        ledger_rows=ledger,
        target_date="2026-11-04",
        industry_lookup=lambda code: mapping.get(code),
        top_n=4,
    )

    assert data["universe"] == 10
    assert len(data["cards"]) == 4
    top = data["cards"][0]
    assert top["code"] == "600000"
    assert top["industry"] == "热门板块"
    assert top["chart"]["bars"]
    assert top["chart"]["range_low"] < top["chart"]["range_high"]
    assert top["chart"]["sigma_pct"] > 0
    assert top["chart"]["prob_up"] is not None
    assert data["kpi"]["mape_pct"] == pytest.approx(4.545, rel=1e-3)
    assert data["kpi"]["direction_hit_pct"] == 100.0
    assert data["kpi"]["coverage_pct"] == 0.0
    assert data["kpi"]["brier"] == pytest.approx(0.09, abs=1e-6)
    assert data["sweep"]["n"] == 1
    assert data["bias"]["demoted_total"] >= 1
    assert "行业中性" in report.render_html(data)


def test_assemble_without_history_still_renders_table():
    items, mapping = _setup_sectors()
    cfg = strength_config.normalize(
        {"strength": {"min_samples": 2}, "report": {"top_n": 2}}
    )
    data = report.assemble(
        items, cfg, history={}, target_date="2026-11-04", industry_lookup=lambda code: mapping.get(code)
    )
    html_text = report.render_html(data)
    assert "无日线数据" in html_text
    assert "600000" in html_text


# ── 台账指标 ────────────────────────────────────────────────────────────────
def test_ledger_kpi_skips_bad_actual_rows():
    rows = [
        {
            "anchor_close": 10,
            "actual_close": 11,
            "pred_close": 10.5,
            "prob_up": 80,
            "prob_raw": None,
            "prob_sigma_pct": 3,
            "range_low": 9,
            "range_high": 11,
            "actual_quality_reason": None,
        },
        {
            "anchor_close": 10,
            "actual_close": 99,
            "pred_close": 10,
            "prob_up": 20,
            "prob_raw": None,
            "prob_sigma_pct": 3,
            "range_low": 9,
            "range_high": 11,
            "actual_quality_reason": "price_limit",
        },
    ]
    kpi = report.ledger_kpi(rows)
    assert kpi["verified"] == 1
    assert kpi["coverage_pct"] == 100.0
    assert kpi["direction_hit_pct"] == 100.0
    assert kpi["brier"] == pytest.approx(0.04)
