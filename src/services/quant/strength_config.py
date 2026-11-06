# -*- coding: utf-8 -*-
"""「区间 + 概率 + 相对强弱」的运行时参数（唯一配置入口，fail-open）。

为什么单独一层
--------------
区间覆盖目标、σ 放大系数、行业中性开关、强弱档位、报告窗口这些参数，如果散落在
分析脚本、报告脚本、前端里，很容易出现「报告写 80%、实际跑 90%」的口径漂移。
因此统一收敛到 ``data/range_prob_strength_config.json``，并在读取时做范围校验：

- 缺失 / 损坏 / 非法值：逐项回退默认值，**不会阻断**预测与报告；
- 文件按 mtime 缓存，改完 JSON 直接重跑即可生效，不需要重启服务；
- 环境变量 ``RANGE_PROB_STRENGTH_CONFIG_FILE`` 可指向另一份配置（做 A/B 对比）。

注意：L3 区间的正式运行时口径仍由 ``data/next_day_calibration.json`` 决定
（见 ``src/services/kronos/range_probability.py``）。本配置文件里的 ``range``
只用于**报告重算与参数扫描**，报告会显式回显实际生效值，避免两套口径混淆。
"""

from __future__ import annotations

import json
import math
import os
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

DEFAULT_LEVEL = 0.80
DEFAULT_SIGMA_SCALE = 1.8
DEFAULT_BANDS: List[Tuple[float, str]] = [
    (90.0, "强势领涨"),
    (70.0, "偏强"),
    (30.0, "中性"),
    (10.0, "偏弱"),
    (0.0, "弱势领跌"),
]

DEFAULTS: Dict[str, Any] = {
    "version": "default",
    "range": {"level": DEFAULT_LEVEL, "sigma_scale": DEFAULT_SIGMA_SCALE},
    "probability": {"calibration_enabled": True},
    "strength": {
        "mode": "industry",
        "min_samples": 20,
        "min_industry_size": 5,
        "bands": [[floor, label] for floor, label in DEFAULT_BANDS],
    },
    "report": {"top_n": 12, "chart_days": 60, "ledger_days": 90},
}

STRENGTH_MODES = ("industry", "global")

_CACHE: Dict[str, Any] = {"key": None, "payload": None}
_LOCK = threading.Lock()


def config_path() -> Path:
    """配置文件路径（``RANGE_PROB_STRENGTH_CONFIG_FILE`` 可覆盖）。"""
    raw = (os.getenv("RANGE_PROB_STRENGTH_CONFIG_FILE") or "").strip()
    if raw:
        path = Path(raw).expanduser()
        return path if path.is_absolute() else Path(__file__).resolve().parents[3] / path
    return Path(__file__).resolve().parents[3] / "data" / "range_prob_strength_config.json"


def _clamp(value: Any, default: float, *, minimum: float, maximum: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(number):
        return default
    return max(minimum, min(maximum, number))


def _clamp_int(value: Any, default: int, *, minimum: int, maximum: int) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, number))


def _normalize_bands(raw: Any) -> List[Tuple[float, str]]:
    """校验档位表：必须是「下限降序 + 最后一档为 0」，否则整表回退默认。"""
    if not isinstance(raw, (list, tuple)) or len(raw) < 2:
        return list(DEFAULT_BANDS)
    bands: List[Tuple[float, str]] = []
    for entry in raw:
        if not isinstance(entry, (list, tuple)) or len(entry) != 2:
            return list(DEFAULT_BANDS)
        floor, label = entry
        try:
            floor_value = float(floor)
        except (TypeError, ValueError):
            return list(DEFAULT_BANDS)
        label_text = str(label or "").strip()
        if not label_text or not math.isfinite(floor_value):
            return list(DEFAULT_BANDS)
        bands.append((floor_value, label_text))
    floors = [floor for floor, _ in bands]
    if any(floors[idx] <= floors[idx + 1] for idx in range(len(floors) - 1)):
        return list(DEFAULT_BANDS)
    if floors[-1] != 0.0:
        return list(DEFAULT_BANDS)
    return bands


def normalize(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """把任意 JSON 归一成完整配置（逐项校验，非法值回退默认）。"""
    data = raw if isinstance(raw, dict) else {}
    range_cfg = data.get("range") if isinstance(data.get("range"), dict) else {}
    prob_cfg = data.get("probability") if isinstance(data.get("probability"), dict) else {}
    strength_cfg = data.get("strength") if isinstance(data.get("strength"), dict) else {}
    report_cfg = data.get("report") if isinstance(data.get("report"), dict) else {}

    mode = str(strength_cfg.get("mode") or DEFAULTS["strength"]["mode"]).strip().lower()
    if mode not in STRENGTH_MODES:
        mode = DEFAULTS["strength"]["mode"]

    return {
        "version": str(data.get("version") or "custom"),
        "range": {
            "level": _clamp(range_cfg.get("level"), DEFAULT_LEVEL, minimum=0.5, maximum=0.999),
            "sigma_scale": _clamp(
                range_cfg.get("sigma_scale"), DEFAULT_SIGMA_SCALE, minimum=0.1, maximum=10.0
            ),
        },
        "probability": {
            "calibration_enabled": bool(
                prob_cfg.get("calibration_enabled", DEFAULTS["probability"]["calibration_enabled"])
            )
        },
        "strength": {
            "mode": mode,
            "min_samples": _clamp_int(
                strength_cfg.get("min_samples"), 20, minimum=2, maximum=5000
            ),
            "min_industry_size": _clamp_int(
                strength_cfg.get("min_industry_size"), 5, minimum=2, maximum=500
            ),
            "bands": _normalize_bands(strength_cfg.get("bands")),
        },
        "report": {
            "top_n": _clamp_int(report_cfg.get("top_n"), 12, minimum=1, maximum=100),
            "chart_days": _clamp_int(report_cfg.get("chart_days"), 60, minimum=10, maximum=250),
            "ledger_days": _clamp_int(report_cfg.get("ledger_days"), 90, minimum=1, maximum=3650),
        },
    }


def load_config(path: Optional[Path] = None) -> Dict[str, Any]:
    """读取并归一配置（按 mtime 缓存）；文件缺失/损坏返回默认值。"""
    target = Path(path) if path is not None else config_path()
    try:
        mtime = target.stat().st_mtime_ns
    except OSError:
        payload = normalize({})
        payload["_source"] = {"path": str(target), "found": False}
        return payload
    key = f"{target}|{mtime}"
    with _LOCK:
        if _CACHE.get("key") == key and isinstance(_CACHE.get("payload"), dict):
            return _CACHE["payload"]
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - 配置坏了按默认跑，不能让报告/预测直接失败
        raw = {}
    payload = normalize(raw)
    payload["_source"] = {"path": str(target), "found": True}
    with _LOCK:
        _CACHE.update({"key": key, "payload": payload})
    return payload


def clear_cache() -> None:
    with _LOCK:
        _CACHE.update({"key": None, "payload": None})


def with_overrides(
    config: Dict[str, Any],
    *,
    level: Optional[float] = None,
    sigma_scale: Optional[float] = None,
    strength_mode: Optional[str] = None,
    min_industry_size: Optional[int] = None,
    top_n: Optional[int] = None,
    chart_days: Optional[int] = None,
    ledger_days: Optional[int] = None,
) -> Dict[str, Any]:
    """把 CLI 覆盖项并进配置（``None`` 表示不覆盖），并重新归一。"""
    merged = {
        "version": config.get("version", "custom"),
        "range": dict(config.get("range") or {}),
        "probability": dict(config.get("probability") or {}),
        "strength": dict(config.get("strength") or {}),
        "report": dict(config.get("report") or {}),
    }
    if level is not None:
        merged["range"]["level"] = level
    if sigma_scale is not None:
        merged["range"]["sigma_scale"] = sigma_scale
    if strength_mode is not None:
        merged["strength"]["mode"] = strength_mode
    if min_industry_size is not None:
        merged["strength"]["min_industry_size"] = min_industry_size
    if top_n is not None:
        merged["report"]["top_n"] = top_n
    if chart_days is not None:
        merged["report"]["chart_days"] = chart_days
    if ledger_days is not None:
        merged["report"]["ledger_days"] = ledger_days
    normalized = normalize(merged)
    normalized["_source"] = dict(config.get("_source") or {})
    return normalized


def bands_of(config: Dict[str, Any]) -> List[Tuple[float, str]]:
    """取配置里的档位表（已归一，直接可用于强弱打标）。"""
    strength = config.get("strength") or {}
    return _normalize_bands(strength.get("bands"))


def describe(config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """报告回显用的扁平描述。"""
    cfg = config or load_config()
    return {
        "version": cfg.get("version"),
        "path": (cfg.get("_source") or {}).get("path") or str(config_path()),
        "found": bool((cfg.get("_source") or {}).get("found")),
        "level": cfg["range"]["level"],
        "sigma_scale": cfg["range"]["sigma_scale"],
        "calibration_enabled": cfg["probability"]["calibration_enabled"],
        "strength_mode": cfg["strength"]["mode"],
        "min_samples": cfg["strength"]["min_samples"],
        "min_industry_size": cfg["strength"]["min_industry_size"],
        "top_n": cfg["report"]["top_n"],
        "chart_days": cfg["report"]["chart_days"],
        "ledger_days": cfg["report"]["ledger_days"],
    }


def default_payload() -> Dict[str, Any]:
    """可写入磁盘的默认配置（``--write-default-config`` 用）。"""
    payload = normalize({})
    payload["version"] = "v1-2026-11-06"
    return payload
