# -*- coding: utf-8 -*-
"""Kronos-first execution policy and failure observability.

The policy is deliberately independent from torch and from ``service.py``.
It is safe to import from the API process, batch workers, and tests.
"""

from __future__ import annotations

import contextlib
import importlib.util
import json
import logging
import os
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, Optional

logger = logging.getLogger("KronosEnginePolicy")

PRIMARY_ENGINE = "kronos"
ENGINE_ENGINE = "engine"
#: 历史持久化状态里可能残留的 Tier3 档位名（已从业务链路移除）。
#: 读到该值时按本地引擎（``ENGINE_ENGINE``）继续，保证升级后无引擎可用的空窗。
_LEGACY_FALLBACK_ENGINE = "fallback"
#: 可选引擎档位：Kronos（主链路）+ 本地引擎（系统默认兜底）。
ALLOWED_ENGINES = (PRIMARY_ENGINE, ENGINE_ENGINE)

FAILURE_CODES = (
    "dependency_missing",
    "model_unavailable",
    "connection_error",
    "resource_exhausted",
    "timeout",
    "incompatible_model",
    "incompatible_interface",
    "data_unavailable",
    "inference_output_invalid",
    "inference_failed",
    "operator_switch",
)

_STATE_LOCK = threading.RLock()
_HEALTH_LOCK = threading.RLock()
_HEALTH_CACHE: Dict[str, Any] = {"checked_at": 0.0, "payload": {}}


def _env_flag(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "on"}


def _env_float(name: str, default: float, *, minimum: float, maximum: float) -> float:
    try:
        value = float(os.getenv(name, str(default)) or default)
    except (TypeError, ValueError):
        return default
    if value != value:
        return default
    return max(minimum, min(maximum, value))


def _env_int(name: str, default: int, *, minimum: int, maximum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)) or default)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, value))


def _root_dir() -> Path:
    return Path(__file__).resolve().parents[3]


def _state_path() -> Path:
    raw = os.getenv("FORECAST_ENGINE_STATE_PATH", "").strip()
    if raw:
        return Path(raw)
    if os.getenv("PYTEST_CURRENT_TEST"):
        return Path(tempfile.gettempdir()) / f"kronos_engine_policy_test_{os.getpid()}.json"
    return _root_dir() / "data" / "kronos" / "engine_policy_state.json"


def _alert_log_path() -> Path:
    raw = os.getenv("FORECAST_ENGINE_ALERT_LOG", "").strip()
    if raw:
        return Path(raw)
    if os.getenv("PYTEST_CURRENT_TEST"):
        return Path(tempfile.gettempdir()) / f"kronos_engine_alerts_test_{os.getpid()}.jsonl"
    return _root_dir() / "logs" / "kronos_engine_alerts.log"


def _now_iso() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def _static_config() -> Dict[str, Any]:
    configured_primary = (
        os.getenv("FORECAST_PRIMARY_ENGINE", PRIMARY_ENGINE).strip().lower()
        or PRIMARY_ENGINE
    )
    force_primary = _env_flag("FORECAST_FORCE_KRONOS", True)
    if force_primary:
        configured_primary = PRIMARY_ENGINE
    elif configured_primary not in ALLOWED_ENGINES:
        configured_primary = PRIMARY_ENGINE
    # 兜底引擎固定为本地引擎：Tier3（fallback）已移除，不再读取 FORECAST_FALLBACK_ENGINE。
    fallback_engine = ENGINE_ENGINE
    return {
        "configured_primary_engine": configured_primary,
        "primary_engine": PRIMARY_ENGINE,
        "force_primary": force_primary,
        "auto_fallback": _env_flag("FORECAST_AUTO_FALLBACK", False),
        "fallback_engine": fallback_engine,
        "allow_direct_engine": _env_flag("FORECAST_ALLOW_DIRECT_ENGINE", False),
        "alert_cooldown_seconds": _env_float(
            "FORECAST_ENGINE_ALERT_COOLDOWN_SECONDS",
            300.0,
            minimum=10.0,
            maximum=86400.0,
        ),
        "health_cache_seconds": _env_float(
            "FORECAST_ENGINE_HEALTH_CACHE_SECONDS",
            30.0,
            minimum=1.0,
            maximum=3600.0,
        ),
        "min_available_memory_mb": _env_int(
            "FORECAST_ENGINE_MIN_AVAILABLE_MB",
            256,
            minimum=0,
            maximum=65536,
        ),
    }


def _default_state() -> Dict[str, Any]:
    config = _static_config()
    return {
        "schema_version": 1,
        "active_engine": config["configured_primary_engine"],
        "override_reason": None,
        "override_actor": None,
        "override_at": None,
        "last_failure": None,
        "last_failure_at": None,
        "last_success_at": None,
        "consecutive_failures": 0,
        "recent_failures": [],
        "last_alert_at": None,
        "updated_at": _now_iso(),
    }


@contextlib.contextmanager
def _state_guard():
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_suffix(path.suffix + ".lock")
    with _STATE_LOCK:
        with lock_path.open("a+", encoding="utf-8") as lock_file:
            try:
                import fcntl  # type: ignore

                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                logger.debug("策略读取失败（跳过）")
                pass
            try:
                yield
            finally:
                try:
                    import fcntl  # type: ignore

                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
                except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                    logger.debug("策略读取失败（跳过）")
                    pass


def _read_state_unlocked() -> Dict[str, Any]:
    state = _default_state()
    path = _state_path()
    if path.is_file():
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(payload, dict):
                state.update(payload)
        except Exception as exc:  # noqa: BLE001
            logger.error("[KronosEnginePolicy] State file is invalid: %s", exc)

    config = _static_config()
    active = str(state.get("active_engine") or "").strip().lower()
    if active == _LEGACY_FALLBACK_ENGINE:
        # 旧状态文件可能记录着 Tier3 档位；该档已移除，按本地引擎继续而不是回主链路。
        logger.warning(
            "[KronosEnginePolicy] 状态文件仍记录已移除的 fallback 档，按本地引擎继续"
        )
        active = ENGINE_ENGINE
    if active not in ALLOWED_ENGINES:
        active = config["configured_primary_engine"]
    if config["force_primary"] and active != PRIMARY_ENGINE and not state.get("override_reason"):
        active = PRIMARY_ENGINE
    if not config["force_primary"] and not state.get("override_reason"):
        active = config["configured_primary_engine"]
    state["active_engine"] = active
    state.update(config)
    state["fallback_active"] = active != PRIMARY_ENGINE
    return state


def _read_state() -> Dict[str, Any]:
    with _state_guard():
        return _read_state_unlocked()


def _write_state_unlocked(state: Dict[str, Any]) -> None:
    state["updated_at"] = _now_iso()
    path = _state_path()
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def _is_degraded(state: Dict[str, Any]) -> bool:
    if int(state.get("consecutive_failures") or 0) > 0:
        return True
    failure_at = str(state.get("last_failure_at") or "")
    success_at = str(state.get("last_success_at") or "")
    return bool(failure_at and failure_at > success_at)


def policy_metadata(state: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    state = state or _read_state()
    fallback_active = bool(state.get("fallback_active"))
    degraded = _is_degraded(state)
    status = "fallback_active" if fallback_active else "degraded" if degraded else "healthy"
    last_failure = state.get("last_failure") if isinstance(state.get("last_failure"), dict) else None
    return {
        "status": status,
        "healthy": status == "healthy",
        "primary_engine": state.get("primary_engine") or PRIMARY_ENGINE,
        "configured_primary_engine": state.get("configured_primary_engine") or PRIMARY_ENGINE,
        "active_engine": state.get("active_engine") or PRIMARY_ENGINE,
        "fallback_active": fallback_active,
        "fallback_engine": state.get("fallback_engine") or ENGINE_ENGINE,
        "force_primary": bool(state.get("force_primary")),
        "auto_fallback": bool(state.get("auto_fallback")),
        "override_reason": state.get("override_reason"),
        "override_actor": state.get("override_actor"),
        "override_at": state.get("override_at"),
        "last_failure": last_failure,
        "last_failure_at": state.get("last_failure_at"),
        "last_success_at": state.get("last_success_at"),
        "consecutive_failures": int(state.get("consecutive_failures") or 0),
        "recent_failures": list(state.get("recent_failures") or [])[-12:],
        "can_fallback": True,
    }


def resolve_engine(task: str, requested: Optional[str] = None) -> Dict[str, Any]:
    """Return the effective engine after the mandatory Kronos-first policy."""
    state = _read_state()
    active = str(state.get("active_engine") or PRIMARY_ENGINE)
    if active != PRIMARY_ENGINE:
        return {
            "task": task,
            "active_engine": active,
            "requested_engine": requested,
            "fallback_active": True,
            "reason": state.get("override_reason") or "explicit_fallback",
            "policy": policy_metadata(state),
        }
    if (
        not state.get("force_primary")
        and requested in ALLOWED_ENGINES
        and (
            requested == PRIMARY_ENGINE
            or state.get("configured_primary_engine") == requested
            or state.get("allow_direct_engine")
        )
    ):
        return {
            "task": task,
            "active_engine": requested,
            "requested_engine": requested,
            "fallback_active": requested != PRIMARY_ENGINE,
            "reason": "configured_default",
            "policy": policy_metadata(state),
        }
    return {
        "task": task,
        "active_engine": PRIMARY_ENGINE,
        "requested_engine": requested,
        "fallback_active": False,
        "reason": "forced_primary",
        "policy": policy_metadata(state),
    }


def classify_failure(error: Optional[BaseException] = None, message: str = "") -> str:
    text = f"{type(error).__name__ if error else ''} {message or ''} {error or ''}".lower()
    if any(token in text for token in ("out of memory", "memoryerror", "cannot allocate memory")):
        return "resource_exhausted"
    if any(token in text for token in ("timeout", "timed out", "task timeout")):
        return "timeout"
    if any(
        token in text
        for token in (
            "modulenotfounderror",
            "no module named",
            "requirements-ml",
            "依赖未满足",
            "kronos 服务未安装",
        )
    ):
        return "dependency_missing"
    if any(
        token in text
        for token in (
            "connectionerror",
            "connection error",
            "connection reset",
            "failed to connect",
            "name resolution",
            "huggingface",
            "download",
            "ssl",
            "proxy",
        )
    ):
        return "connection_error"
    if any(
        token in text
        for token in (
            "no such file",
            "not found",
            "missing model",
            "model file",
            "safetensors",
            "unable to locate",
        )
    ):
        return "model_unavailable"
    if any(
        token in text
        for token in (
            "unknown model",
            "未知模型",
            "unsupported model",
            "tokenizer",
            "size mismatch",
            "shape mismatch",
        )
    ):
        return "incompatible_model"
    if any(
        token in text
        for token in (
            "unexpected keyword",
            "takes",
            "positional argument",
            "predictor",
            "interface",
        )
    ):
        return "incompatible_interface"
    if any(
        token in text
        for token in (
            "无法获取",
            "历史数据",
            "insufficient history",
            "数据不足",
            "data unavailable",
        )
    ):
        return "data_unavailable"
    return "inference_failed"


def failure_from_result(result: Optional[Dict[str, Any]]) -> tuple[Optional[str], str]:
    if not result or result.get("success"):
        return None, ""
    explicit = str(result.get("failure_code") or "").strip()
    message = str(result.get("error") or "Kronos prediction failed")
    return (explicit if explicit in FAILURE_CODES else classify_failure(message=message), message)


def validate_result(result: Optional[Dict[str, Any]]) -> tuple[Optional[str], str]:
    code, message = failure_from_result(result)
    if code:
        return code, message
    assert result is not None
    historical = result.get("historical_data")
    predicted = result.get("predicted_data")
    summary = result.get("summary")
    if not isinstance(historical, list) or not historical:
        return "inference_output_invalid", "Kronos returned no historical_data"
    if not isinstance(predicted, list) or not predicted:
        return "inference_output_invalid", "Kronos returned no predicted_data"
    if not isinstance(summary, dict) or not summary:
        return "inference_output_invalid", "Kronos returned no summary"
    for bar in predicted[: max(1, min(len(predicted), 3))]:
        if not isinstance(bar, dict):
            return "inference_output_invalid", "Kronos predicted bar is not an object"
        try:
            open_px = float(bar.get("open"))
            high_px = float(bar.get("high"))
            low_px = float(bar.get("low"))
            close_px = float(bar.get("close"))
        except (TypeError, ValueError):
            return "inference_output_invalid", "Kronos predicted OHLC is not numeric"
        if min(open_px, high_px, low_px, close_px) <= 0:
            return "inference_output_invalid", "Kronos predicted non-positive OHLC"
        if not (low_px <= min(open_px, close_px) <= max(open_px, close_px) <= high_px):
            return "inference_output_invalid", "Kronos predicted OHLC is not physically consistent"
    return None, ""


def _append_alert(payload: Dict[str, Any]) -> None:
    path = _alert_log_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False) + "\n")
    except Exception as exc:  # noqa: BLE001
        logger.error("[KronosEnginePolicy] Unable to write alert log: %s", exc)


def _critical_banner(title: str, detail: str, state: Dict[str, Any]) -> str:
    meta = policy_metadata(state)
    return (
        "\n"
        "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!\n"
        f"!! [KRONOS CRITICAL] {title}\n"
        f"!! {detail}\n"
        f"!! primary={meta['primary_engine']} active={meta['active_engine']} "
        f"auto_fallback={'YES' if meta['auto_fallback'] else 'NO'}\n"
        "!! Fallback entry: POST /api/v1/analysis/forecast/engine/select\n"
        "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!\n"
    )


def _record_failure_unlocked(
    state: Dict[str, Any],
    *,
    code: str,
    message: str,
    task: str,
    model_type: Optional[str],
    phase: str,
) -> Dict[str, Any]:
    now = _now_iso()
    last = state.get("last_failure") if isinstance(state.get("last_failure"), dict) else {}
    duplicate = (
        last.get("code") == code
        and str(last.get("message") or "")[:200] == str(message or "")[:200]
        and time.time() - float(state.get("_last_failure_epoch") or 0.0) < 3.0
    )
    if duplicate:
        return state

    failure = {
        "code": code,
        "message": str(message or "Kronos prediction failed")[:2000],
        "task": task,
        "model_type": model_type,
        "phase": phase,
        "at": now,
    }
    state["last_failure"] = failure
    state["last_failure_at"] = now
    state["consecutive_failures"] = int(state.get("consecutive_failures") or 0) + 1
    recent = list(state.get("recent_failures") or [])
    recent.append(failure)
    state["recent_failures"] = recent[-50:]
    state["_last_failure_epoch"] = time.time()

    auto_switched = False
    if state.get("auto_fallback") and str(state.get("active_engine")) == PRIMARY_ENGINE:
        state["active_engine"] = state.get("fallback_engine") or ENGINE_ENGINE
        state["override_reason"] = f"automatic fallback after {code}"
        state["override_actor"] = "system"
        state["override_at"] = now
        state["fallback_active"] = True
        auto_switched = True

    cooldown = float(state.get("alert_cooldown_seconds") or 300.0)
    last_alert_epoch = float(state.get("_last_alert_epoch") or 0.0)
    should_alert = auto_switched or (time.time() - last_alert_epoch >= cooldown)
    if should_alert:
        state["last_alert_at"] = now
        state["_last_alert_epoch"] = time.time()
        banner = _critical_banner(
            "ENGINE_UNAVAILABLE" if not auto_switched else "AUTO_FALLBACK_ACTIVATED",
            f"code={code} task={task} model={model_type or 'unknown'} message={failure['message'][:500]}",
            state,
        )
        logger.critical(banner)
        _append_alert({"at": now, "severity": "critical", "failure": failure, "policy": policy_metadata(state)})
    return state


def record_failure(
    *,
    code: str,
    message: str,
    task: str,
    model_type: Optional[str] = None,
    phase: str = "runtime",
) -> Dict[str, Any]:
    if code not in FAILURE_CODES:
        code = classify_failure(message=message)
    with _state_guard():
        state = _read_state_unlocked()
        _record_failure_unlocked(
            state,
            code=code,
            message=message,
            task=task,
            model_type=model_type,
            phase=phase,
        )
        _write_state_unlocked(state)
        return policy_metadata(state)


def record_success(
    *,
    task: str,
    model_type: Optional[str] = None,
    duration_ms: Optional[float] = None,
) -> Dict[str, Any]:
    with _state_guard():
        state = _read_state_unlocked()
        state["last_success_at"] = _now_iso()
        state["consecutive_failures"] = 0
        last_failure = state.get("last_failure")
        if isinstance(last_failure, dict) and not last_failure.get("resolved_at"):
            last_failure["resolved_at"] = state["last_success_at"]
        state["last_success"] = {
            "task": task,
            "model_type": model_type,
            "duration_ms": round(float(duration_ms), 3) if duration_ms is not None else None,
            "at": state["last_success_at"],
        }
        _write_state_unlocked(state)
        return policy_metadata(state)


def switch_engine(
    *,
    target_engine: str,
    reason: str,
    actor: str = "operator",
) -> Dict[str, Any]:
    target = str(target_engine or "").strip().lower()
    if target not in ALLOWED_ENGINES:
        raise ValueError(f"target_engine must be one of {ALLOWED_ENGINES}")
    reason = str(reason or "").strip()
    if target != PRIMARY_ENGINE and len(reason) < 4:
        raise ValueError("A non-Kronos engine requires an explicit reason")
    with _state_guard():
        state = _read_state_unlocked()
        previous = state.get("active_engine")
        state["active_engine"] = target
        if target == PRIMARY_ENGINE:
            state["override_reason"] = None
            state["override_actor"] = None
            state["override_at"] = None
            state["fallback_active"] = False
        else:
            state["override_reason"] = reason
            state["override_actor"] = actor
            state["override_at"] = _now_iso()
            state["fallback_active"] = True
        _write_state_unlocked(state)
        banner = _critical_banner(
            "OPERATOR_ENGINE_SWITCH",
            f"from={previous} to={target} actor={actor} reason={reason or 'restore primary'}",
            state,
        )
        logger.critical(banner)
        _append_alert(
            {
                "at": _now_iso(),
                "severity": "critical" if target != PRIMARY_ENGINE else "notice",
                "event": "operator_switch",
                "from": previous,
                "to": target,
                "actor": actor,
                "reason": reason,
            }
        )
        return policy_metadata(state)


def _available_memory_mb() -> Optional[float]:
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemAvailable:"):
                return round(float(line.split()[1]) / 1024.0, 1)
    except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        logger.debug("策略读取失败（按 None 处理）")
        pass
    return None


def _local_model_weights() -> tuple[bool, list[str]]:
    root = Path(os.getenv("KRONOS_MODEL_DIR", "").strip() or (_root_dir() / "models" / "kronos"))
    candidates = [
        root / "Kronos-Tokenizer-2k" / "model.safetensors",
        root / "Kronos-mini" / "model.safetensors",
    ]
    missing = [str(path) for path in candidates if not path.is_file()]
    return not missing, missing


def availability_probe(*, refresh: bool = False) -> Dict[str, Any]:
    config = _static_config()
    now = time.time()
    with _HEALTH_LOCK:
        cached = _HEALTH_CACHE.get("payload")
        if (
            not refresh
            and isinstance(cached, dict)
            and now - float(_HEALTH_CACHE.get("checked_at") or 0.0)
            < float(config["health_cache_seconds"])
        ):
            return dict(cached)

    checks = []
    for module in ("torch", "einops", "safetensors", "huggingface_hub"):
        available = importlib.util.find_spec(module) is not None
        checks.append(
            {
                "name": f"dependency:{module}",
                "status": "pass" if available else "fail",
                "detail": "installed" if available else "missing",
            }
        )
    local_weights, missing_weights = _local_model_weights()
    checks.append(
        {
            "name": "model:local_weights",
            "status": "pass" if local_weights else "warn",
            "detail": "local Kronos files present" if local_weights else f"missing: {missing_weights}",
        }
    )
    memory_mb = _available_memory_mb()
    memory_ok = memory_mb is None or memory_mb >= float(config["min_available_memory_mb"])
    checks.append(
        {
            "name": "resource:available_memory",
            "status": "pass" if memory_ok else "fail",
            "detail": (
                f"{memory_mb:.1f} MB available"
                if memory_mb is not None
                else "memory probe unavailable"
            ),
        }
    )
    failed = [check for check in checks if check["status"] == "fail"]
    warned = [check for check in checks if check["status"] == "warn"]
    status = "unavailable" if failed else "warning" if warned else "healthy"
    payload = {
        "status": status,
        "checks": checks,
        "failed_checks": failed,
        "warning_checks": warned,
        "available_memory_mb": memory_mb,
        "local_weights": local_weights,
        "missing_local_weights": missing_weights,
        "checked_at": _now_iso(),
    }
    with _HEALTH_LOCK:
        _HEALTH_CACHE["checked_at"] = now
        _HEALTH_CACHE["payload"] = payload
    return dict(payload)


def status_payload(
    *,
    refresh_health: bool = False,
    service_status: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    policy = policy_metadata()
    health = availability_probe(refresh=refresh_health)
    if health.get("status") == "unavailable" and policy["status"] == "healthy":
        policy["status"] = "unavailable"
        policy["healthy"] = False
    alert = None
    if policy["fallback_active"]:
        alert = {
            "severity": "critical",
            "title": "Kronos 主引擎已停用",
            "message": f"当前由 {policy['active_engine']} 引擎运行。原因：{policy.get('override_reason') or '未提供'}",
        }
    elif policy["status"] != "healthy" or health.get("status") == "unavailable":
        failure = policy.get("last_failure") or {}
        alert = {
            "severity": "critical",
            "title": "Kronos 主引擎异常",
            "message": (
                f"{failure.get('code') or 'engine_unavailable'}: "
                f"{failure.get('message') or 'availability check failed'}"
            ),
        }
    elif health.get("status") == "warning":
        alert = {
            "severity": "warning",
            "title": "Kronos 本地权重不完整",
            "message": "模型可能尝试联网下载，请检查模型目录。",
        }
    return {
        **policy,
        "health": health,
        "service": service_status or {},
        "alert": alert,
        "actions": [
            {
                "id": "retry_kronos",
                "label": "恢复 Kronos",
                "method": "POST",
                "path": "/api/v1/analysis/forecast/engine/select",
                "payload": {"target_engine": PRIMARY_ENGINE, "reason": "manual retry"},
            },
            {
                "id": "use_engine",
                "label": "切换本地引擎",
                "method": "POST",
                "path": "/api/v1/analysis/forecast/engine/select",
                "payload": {"target_engine": ENGINE_ENGINE, "reason": "operator fallback"},
            },
        ],
    }


def reset_for_tests() -> None:
    """Reset process-level caches and state. Intended for unit tests only."""
    with _state_guard():
        path = _state_path()
        if path.exists():
            path.unlink()
    with _HEALTH_LOCK:
        _HEALTH_CACHE["checked_at"] = 0.0
        _HEALTH_CACHE["payload"] = {}
