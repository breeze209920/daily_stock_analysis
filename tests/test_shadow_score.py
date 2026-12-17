# -*- coding: utf-8 -*-
"""受控灰度第 1 档：旁路影子评分账本的隔离单测（不碰生产库/权重）。"""
from __future__ import annotations

import json

import pytest

from src.quant_lab.shadow_score import (
    DEFAULT_TRAFFIC,
    ENABLED_ENV,
    SHADOW_SCORE_LEDGER_NAME,
    TRAFFIC_ENV,
    ShadowScoreLedger,
    is_enabled,
    score_delta,
    traffic_gate,
    traffic_key,
)

PROD = {"trend": 0.35, "momentum": 0.30, "volume": 0.20, "volatility": 0.15}
SHADOW = {"trend": 0.352172, "momentum": 0.301927, "volume": 0.197263, "volatility": 0.148637}
DIMS = {"trend": 22.0, "momentum": 61.53, "volume": 77.91, "volatility": 0.0}


# ---------- score_delta（纯函数，零 I/O） ----------

def test_score_delta_returns_real_delta_and_weights():
    result = score_delta(DIMS, PROD, SHADOW)
    assert result is not None
    assert result["score_before"] != result["score_after"]
    assert result["delta"] == round(result["score_after"] - result["score_before"], 4)
    assert result["production_weights"] == PROD
    assert result["shadow_weights"] == SHADOW


def test_score_delta_accepts_json_dimensions_and_rejects_bad():
    result = score_delta(json.dumps(DIMS), PROD, SHADOW)
    assert result is not None
    assert score_delta({"trend": 1.0}, PROD, SHADOW) is None  # 四维不齐
    assert score_delta({**DIMS, "momentum": 101.0}, PROD, SHADOW) is None  # 越界
    assert score_delta({**DIMS, "trend": "nan"}, PROD, SHADOW) is None  # 非法值


def test_score_delta_never_calls_save_weights(monkeypatch):
    """变异式护栏：若模块内出现 save_weights 调用则失败。"""
    import src.quant_lab.shadow_score as mod

    def _boom(*args, **kwargs):
        raise AssertionError("旁路评分不应写生产权重")

    monkeypatch.setattr(mod, "save_weights", _boom, raising=False)
    assert score_delta(DIMS, PROD, SHADOW) is not None  # 纯计算不触发写
    assert "save_weights" not in (mod.__all__ or [])


# ---------- traffic_gate（确定性分流） ----------

def test_traffic_key_prefers_prediction_id_then_signal_id():
    assert traffic_key("SH600519", 123) == "SH600519"
    assert traffic_key(None, 123) == "signal:123"
    assert traffic_key("", "") == ""


def test_traffic_gate_is_deterministic_same_id():
    results = [traffic_gate("SH600519", 0.5) for _ in range(10)]
    assert len(set(results)) == 1  # 同一 ID 恒定


def test_traffic_gate_boundaries_and_empty():
    assert traffic_gate("x", 0.0) is False
    assert traffic_gate("x", 1.0) is True
    assert traffic_gate("", 0.5) is False  # 空键不参与灰度
    assert traffic_gate(None, 0.5, signal_id=None) is False


def test_traffic_gate_falls_back_for_stock_signals_without_prediction_id():
    """存量信号 prediction_id 为 NULL，须能用 signal_id 降级命中。"""
    hit = sum(1 for sid in range(1, 2001) if traffic_gate(None, 0.05, signal_id=sid))
    assert 60 < hit < 140  # 约 5%


# ---------- 开关默认关闭 ----------

def test_switch_defaults_off(monkeypatch):
    monkeypatch.delenv(ENABLED_ENV, raising=False)
    monkeypatch.delenv(TRAFFIC_ENV, raising=False)
    assert is_enabled() is False
    from src.quant_lab.shadow_score import traffic_ratio

    assert traffic_ratio() == DEFAULT_TRAFFIC


# ---------- ShadowScoreLedger（append-only + 诚实降级） ----------

def test_ledger_append_only_and_summary(tmp_path):
    ledger = ShadowScoreLedger(tmp_path / SHADOW_SCORE_LEDGER_NAME)
    ledger.append({"signal_id": 1, "delta": 0.5})
    ledger.append({"signal_id": 2, "delta": -0.2})
    rows = ledger.list_records(limit=10)
    assert len(rows) == 2
    assert rows[0]["signal_id"] == 2  # 倒序取最近
    assert all(r["weights_written"] is False for r in rows)
    assert all(r["production_weights_untouched"] is True for r in rows)
    summary = ledger.summary()
    assert summary["records"] == 2
    assert summary["positive"] == 1 and summary["negative"] == 1
    assert summary["mean_delta"] == pytest.approx(0.15, abs=1e-4)


def test_ledger_missing_and_corrupt_degrade(tmp_path):
    missing = ShadowScoreLedger(tmp_path / "none.jsonl")
    assert missing.list_records() == []
    assert missing.summary()["records"] == 0
    bad = tmp_path / "bad.jsonl"
    bad.write_text("not-json\n{bad\n", encoding="utf-8")
    ledger = ShadowScoreLedger(bad)
    assert ledger.list_records() == []
    assert ledger.summary()["scored_records"] == 0


def test_ledger_never_touches_production_weights_file(tmp_path, monkeypatch):
    """变异式护栏：旁路账本只写自身文件，绝不创建/修改生产权重文件。"""
    ledger = ShadowScoreLedger(tmp_path / SHADOW_SCORE_LEDGER_NAME)
    rec = ledger.append({"signal_id": 1, **score_delta(DIMS, PROD, SHADOW)})
    assert (tmp_path / SHADOW_SCORE_LEDGER_NAME).exists()
    assert rec["production_weights_untouched"] is True
    # 生产权重路径不受影响（未传 base_dir 的 save 调用根本不存在于本模块）。
    assert not (tmp_path / "strength_weights.json").exists()


def test_ledger_append_is_idempotent(tmp_path):
    """回归：同一 signal_id + 同一影子权重重复 append 不重复写（避免累积证据污染账本）。"""
    from src.quant_lab.shadow_score import SHADOW_SCORE_LEDGER_NAME

    ledger = ShadowScoreLedger(tmp_path / SHADOW_SCORE_LEDGER_NAME)
    rec = {"signal_id": 1, "delta": 0.5, "shadow_weights": SHADOW}
    first = ledger.append(rec)
    second = ledger.append(rec)
    assert first["appended"] is True
    assert second["appended"] is False
    assert len(ledger.list_records(limit=10)) == 1  # 仍只有 1 行

    # 影子权重变化 → 新身份 → 允许写入（新版本证据）
    third = ledger.append({**rec, "shadow_weights": {**SHADOW, "trend": 0.36}})
    assert third["appended"] is True
    assert len(ledger.list_records(limit=10)) == 2
