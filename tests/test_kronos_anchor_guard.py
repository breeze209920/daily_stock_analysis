# -*- coding: utf-8 -*-
"""入库前锚点校验回归测试（2026-10-26）。

覆盖：
- ``check_anchor`` 的容差判定与 fail-open 分支；
- ``record_forecast`` 在锚点陈旧时拒写、锚点一致时正常写入；
- 取不到真实收盘（仓库未刷新/快照不可用）时放行；
- engine/fallback 批量档位不做逐只校验（避免几千只重复开库）。
"""
from __future__ import annotations

import pytest

from src.services.kronos import anchor_guard as guard
from src.services.kronos import next_day_ledger as ledger


def _use_tmp_ledger(monkeypatch, tmp_path):
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(tmp_path / "ledger.db"))


def _summary(anchor: float = 10.0, close: float = 10.1) -> dict:
    return {
        "last_close": anchor,
        "next_day_open": anchor,
        "next_day_high": round(anchor * 1.02, 3),
        "next_day_low": round(anchor * 0.98, 3),
        "next_day_close": close,
    }


# ---------------- check_anchor ----------------
def test_check_anchor_accepts_rounding_noise_and_unverifiable():
    assert guard.check_anchor(10.0, 10.01).ok
    assert guard.check_anchor(10.0, None).reason == "unverifiable"
    assert guard.check_anchor(10.0, 0).reason == "unverifiable"


def test_check_anchor_blocks_stale_anchor():
    result = guard.check_anchor(10.0, 11.0)
    assert result.ok is False
    assert result.reason == "anchor_stale"
    assert result.deviation_pct == pytest.approx(-9.091, abs=1e-3)


def test_check_anchor_ignores_cent_level_diff_on_low_price_stock():
    """低价股 0.5% 可能只有几厘：绝对差不足 2 分时不判陈旧。"""
    assert guard.check_anchor(0.10, 0.101).ok


def test_check_anchor_invalid_anchor_is_blocked():
    result = guard.check_anchor(0.0, 10.0)
    assert result.ok is False
    assert result.reason == "anchor_invalid"


def test_check_anchor_tolerance_override():
    assert guard.check_anchor(10.0, 10.2, tolerance_pct=3.0).ok
    assert guard.check_anchor(10.0, 10.2, tolerance_pct=1.0).ok is False


# ---------------- record_forecast 接线 ----------------
def test_record_forecast_rejects_stale_anchor(monkeypatch, tmp_path):
    _use_tmp_ledger(monkeypatch, tmp_path)
    monkeypatch.setenv("KRONOS_NEXT_DAY_ANCHOR_GUARD", "1")
    monkeypatch.setattr(ledger, "_anchor_actual_close", lambda code, day: 11.0)

    assert ledger.record_forecast(
        stock_code="688655", stock_name="迅捷兴",
        as_of_date="2026-10-20", target_date="2026-10-21",
        summary=_summary(), market="cn", engine_tier="kronos",
        now="2026-10-20", verify_on_record=False,
    ) is False
    assert ledger.list_recent(days=30, limit=10) == []


def test_record_forecast_writes_when_anchor_matches(monkeypatch, tmp_path):
    _use_tmp_ledger(monkeypatch, tmp_path)
    monkeypatch.setenv("KRONOS_NEXT_DAY_ANCHOR_GUARD", "1")
    monkeypatch.setattr(ledger, "_anchor_actual_close", lambda code, day: 10.005)

    assert ledger.record_forecast(
        stock_code="600623", stock_name="华谊集团",
        as_of_date="2026-10-20", target_date="2026-10-21",
        summary=_summary(), market="cn", engine_tier="kronos",
        now="2026-10-20", verify_on_record=False,
    ) is True


def test_record_forecast_fails_open_when_actual_unavailable(monkeypatch, tmp_path):
    _use_tmp_ledger(monkeypatch, tmp_path)
    monkeypatch.setenv("KRONOS_NEXT_DAY_ANCHOR_GUARD", "1")
    monkeypatch.setattr(ledger, "_anchor_actual_close", lambda code, day: None)

    assert ledger.record_forecast(
        stock_code="600623", stock_name="华谊集团",
        as_of_date="2026-10-20", target_date="2026-10-21",
        summary=_summary(), market="cn", engine_tier="kronos",
        now="2026-10-20", verify_on_record=False,
    ) is True


def test_record_forecast_skips_guard_for_batch_tiers(monkeypatch, tmp_path):
    """engine/fallback 由全市场批量任务按仓库日线生成，逐只再查等于重复开库。"""
    _use_tmp_ledger(monkeypatch, tmp_path)
    monkeypatch.setenv("KRONOS_NEXT_DAY_ANCHOR_GUARD", "1")

    def _fail_if_called(code, day):
        raise AssertionError("engine 档位不应触发逐只锚点校验")

    monkeypatch.setattr(ledger, "_anchor_actual_close", _fail_if_called)

    for index, tier in enumerate(("engine", "fallback")):
        assert ledger.record_forecast(
            stock_code=f"60062{index}", stock_name="华谊集团",
            as_of_date="2026-10-20", target_date="2026-10-21",
            summary=_summary(), market="cn", engine_tier=tier,
            now="2026-10-20", verify_on_record=False,
        ) is True
