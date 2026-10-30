from __future__ import annotations

from pathlib import Path

import pytest

from src.services.kronos import engine_policy


@pytest.fixture()
def isolated_policy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("FORECAST_ENGINE_STATE_PATH", str(tmp_path / "state.json"))
    monkeypatch.setenv("FORECAST_ENGINE_ALERT_LOG", str(tmp_path / "alerts.log"))
    monkeypatch.setenv("FORECAST_FORCE_KRONOS", "1")
    monkeypatch.setenv("FORECAST_AUTO_FALLBACK", "0")
    engine_policy.reset_for_tests()
    yield tmp_path
    engine_policy.reset_for_tests()


def test_force_primary_ignores_direct_engine_request(isolated_policy) -> None:
    decision = engine_policy.resolve_engine("test", requested="engine")
    assert decision["active_engine"] == "kronos"
    assert decision["fallback_active"] is False
    assert decision["reason"] == "forced_primary"


def test_strict_failure_does_not_auto_fallback(isolated_policy) -> None:
    policy = engine_policy.record_failure(
        code="timeout",
        message="inference timed out",
        task="test",
        model_type="kronos-mini",
    )
    assert policy["active_engine"] == "kronos"
    assert policy["fallback_active"] is False
    assert policy["status"] == "degraded"
    assert policy["last_failure"]["code"] == "timeout"


def test_auto_fallback_requires_explicit_config(
    isolated_policy,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("FORECAST_AUTO_FALLBACK", "1")
    policy = engine_policy.record_failure(
        code="dependency_missing",
        message="No module named torch",
        task="test",
        model_type="kronos-mini",
    )
    assert policy["active_engine"] == "engine"
    assert policy["fallback_active"] is True
    assert policy["status"] == "fallback_active"
    assert policy["override_actor"] == "system"


def test_operator_can_switch_and_restore(isolated_policy) -> None:
    fallback = engine_policy.switch_engine(
        target_engine="engine",
        reason="operator emergency fallback",
        actor="root",
    )
    assert fallback["active_engine"] == "engine"
    assert fallback["fallback_active"] is True

    restored = engine_policy.switch_engine(
        target_engine="kronos",
        reason="primary recovered",
        actor="root",
    )
    assert restored["active_engine"] == "kronos"
    assert restored["fallback_active"] is False
    assert restored["override_reason"] is None


def test_fallback_tier_is_not_selectable(isolated_policy) -> None:
    """Tier3（fallback）已移除：本地引擎是唯一兜底档，不能再切到 fallback。"""
    assert engine_policy.ALLOWED_ENGINES == ("kronos", "engine")
    with pytest.raises(ValueError):
        engine_policy.switch_engine(target_engine="fallback", reason="legacy tier")
    assert engine_policy._static_config()["fallback_engine"] == "engine"


def test_legacy_fallback_state_maps_to_engine(isolated_policy) -> None:
    """旧状态文件里的 fallback 档按本地引擎继续，避免升级后无引擎可用。"""
    import json

    path = Path(engine_policy._state_path())
    path.write_text(
        json.dumps({"active_engine": "fallback", "override_reason": "legacy tier3"}),
        encoding="utf-8",
    )
    policy = engine_policy.policy_metadata()
    assert policy["active_engine"] == "engine"
    assert policy["fallback_active"] is True


@pytest.mark.parametrize(
    ("error", "message", "expected"),
    [
        (MemoryError("out of memory"), "", "resource_exhausted"),
        (TimeoutError("timed out"), "", "timeout"),
        (ImportError("No module named torch"), "", "dependency_missing"),
        (ConnectionError("huggingface connection reset"), "", "connection_error"),
        (FileNotFoundError("model.safetensors not found"), "", "model_unavailable"),
        (RuntimeError("unknown model type"), "", "incompatible_model"),
        (TypeError("unexpected keyword argument"), "", "incompatible_interface"),
        (None, "无法获取历史数据", "data_unavailable"),
    ],
)
def test_failure_classification(error, message, expected) -> None:
    assert engine_policy.classify_failure(error, message) == expected


def test_result_validation_rejects_invalid_ohlc() -> None:
    result = {
        "success": True,
        "historical_data": [{"open": 10, "high": 11, "low": 9, "close": 10}],
        "predicted_data": [{"open": 10, "high": 9, "low": 8, "close": 10}],
        "summary": {"last_close": 10},
    }
    code, message = engine_policy.validate_result(result)
    assert code == "inference_output_invalid"
    assert "physically consistent" in message


def test_critical_failure_is_written_to_dedicated_alert_log(isolated_policy) -> None:
    engine_policy.record_failure(
        code="connection_error",
        message="huggingface connection reset",
        task="test",
        model_type="kronos-mini",
    )
    log_path = isolated_policy / "alerts.log"
    assert log_path.is_file()
    text = log_path.read_text(encoding="utf-8")
    assert "connection_error" in text
    assert "fallback_active" in text or "active" in text
