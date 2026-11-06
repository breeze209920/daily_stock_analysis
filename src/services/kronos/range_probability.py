# -*- coding: utf-8 -*-
"""次日「区间 + 概率」的校准口径（L3 / L4 唯一真源）。

为什么单独一层
--------------
``_build_next_day_forecast`` 里的四价是**点估计**（L2），只考核 MAPE / bias；
它不能同时承担「区间覆盖率」和「概率校准」两个 KPI，否则调一个必然伤另一个。
本模块把这两层独立出来，所有调用方（面板 / 引擎 / 全量产物 / 台账）都从这里取数：

- L3 区间：以**锚点收盘**为中枢、以单日相对 σ 为量纲的 80% 收盘区间
  ``anchor × (1 ± z(level) × σ_rel × scale)``。
  只考核「真实收盘落在区间内」的覆盖率与带宽比，不改动四价展示。
- L4 概率：把模型原始「次日收涨概率」按台账拟合的 isotonic 映射再校准。
  只考核 Brier / 分箱单调性，不改动方向标签（动作语义仍用原始概率）。

配置（可选，缺失即 fail-open 用默认值）
--------------------------------------
``data/next_day_calibration.json``（路径可用 ``KRONOS_NEXT_DAY_CALIBRATION_FILE`` 覆盖）::

    {
      "enabled": true,
      "version": "v1-2026-11-06",
      "sample_n": 1200,
      "range": {"level": 0.80, "sigma_scale": 1.62},
      "prob": {"method": "isotonic", "map": [[0.0, 0.05], [0.55, 0.48], [1.0, 0.72]]}
    }

文件由 ``scripts/fit_next_day_range_prob.py`` 从预测台账实测结果拟合生成。
**没有文件时不会改变任何现有行为**：区间按默认 1.8σ 缩放、概率原样透出。
"""

from __future__ import annotations

import json
import math
import os
import threading
from pathlib import Path
from statistics import NormalDist
from typing import Any, Dict, List, Optional, Tuple

#: 区间覆盖目标：80% 是「够宽但仍可用于交易决策」的折中，可按配置覆盖。
DEFAULT_LEVEL = 0.80
#: σ 保守放大系数默认值：与 ``service._PROB_SIGMA_SCALE`` 同口径（台账实测理论 σ 偏小约 1.84 倍）。
DEFAULT_SIGMA_SCALE = 1.8
#: 低于该样本量不信任拟合结果，回退默认值。
MIN_FIT_SAMPLES = 20

_CACHE: Dict[str, Any] = {"key": None, "mtime": None, "payload": None}
_LOCK = threading.Lock()


def _env_float(name: str, default: float, *, minimum: float, maximum: float) -> float:
    try:
        value = float(os.getenv(name, str(default)) or default)
    except (TypeError, ValueError):
        return default
    if value != value:  # NaN
        return default
    return max(minimum, min(maximum, value))


def _root_dir() -> Path:
    # 本文件位于 src/services/kronos/，上溯 3 级到仓库根。
    return Path(__file__).resolve().parents[3]


def calibration_path() -> Path:
    raw = os.getenv("KRONOS_NEXT_DAY_CALIBRATION_FILE", "").strip()
    path = Path(raw) if raw else _root_dir() / "data" / "next_day_calibration.json"
    return path if path.is_absolute() else _root_dir() / path


def load_calibration() -> Dict[str, Any]:
    """读取校准文件（按 mtime 缓存）；缺失/损坏/关闭一律返回空字典。"""
    path = calibration_path()
    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        return {}
    with _LOCK:
        if _CACHE.get("key") == str(path) and _CACHE.get("mtime") == mtime:
            return _CACHE.get("payload") or {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - 损坏时按未配置处理
        payload = {}
    if not isinstance(payload, dict) or not payload.get("enabled", True):
        payload = {}
    with _LOCK:
        _CACHE.update({"key": str(path), "mtime": mtime, "payload": payload})
    return payload


def clear_cache() -> None:
    """测试 / 热更新用。"""
    with _LOCK:
        _CACHE.update({"key": None, "mtime": None, "payload": None})


def _config_version(payload: Dict[str, Any]) -> str:
    return str(payload.get("version") or "default")


def range_level(payload: Optional[Dict[str, Any]] = None) -> float:
    payload = load_calibration() if payload is None else payload
    raw = (payload.get("range") or {}).get("level")
    if isinstance(raw, (int, float)) and 0.5 < float(raw) < 0.999:
        return float(raw)
    return _env_float("KRONOS_NEXT_DAY_RANGE_LEVEL", DEFAULT_LEVEL, minimum=0.5, maximum=0.999)


def sigma_scale(payload: Optional[Dict[str, Any]] = None) -> float:
    payload = load_calibration() if payload is None else payload
    raw = (payload.get("range") or {}).get("sigma_scale")
    if (
        isinstance(raw, (int, float))
        and math.isfinite(float(raw))
        and int(payload.get("sample_n") or 0) >= MIN_FIT_SAMPLES
    ):
        return max(0.1, min(10.0, float(raw)))
    return _env_float(
        "KRONOS_NEXT_DAY_RANGE_SIGMA_SCALE", DEFAULT_SIGMA_SCALE, minimum=0.1, maximum=10.0
    )


def level_z(level: float) -> float:
    """双侧正态分位：level=0.80 → 1.2816。"""
    try:
        return NormalDist().inv_cdf(0.5 + float(level) / 2.0)
    except Exception:  # noqa: BLE001 - 极端 level 时退回 80% 口径
        return 1.2815515655446004


def canonical_close_range(
    anchor_close: float,
    sigma_rel: float,
    *,
    level: Optional[float] = None,
    sigma_scale_override: Optional[float] = None,
) -> Tuple[float, float, float, str]:
    """L3：次日收盘区间（严格只考核覆盖率，不参与四价展示）。

    ``sigma_scale_override`` 仅供报告/参数扫描临时改写 σ 放大系数；正式运行时
    不传该参数，仍以校准文件为准。``source`` 会带 ``override`` 标记，避免把
    扫描结果误认成生产口径。

    Returns ``(low, high, level, source)``；输入不可用时返回 ``(anchor, anchor, level, "degraded")``。
    """
    payload = load_calibration()
    level_value = range_level(payload) if level is None else float(level)
    anchor = float(anchor_close or 0.0)
    sigma = float(sigma_rel or 0.0)
    if not (math.isfinite(anchor) and anchor > 0 and math.isfinite(sigma) and sigma > 0):
        return anchor, anchor, level_value, "degraded"
    scale = (
        sigma_scale(payload)
        if sigma_scale_override is None
        else max(0.1, min(10.0, float(sigma_scale_override)))
    )
    half = level_z(level_value) * sigma * scale
    low = max(anchor * (1.0 - half), 0.01)
    high = anchor * (1.0 + half)
    suffix = "override" if sigma_scale_override is not None else ""
    source = f"sigma-quantile:{_config_version(payload)}{':' + suffix if suffix else ''}"
    return low, high, level_value, source


def prob_up_from_expected(
    change_pct: Optional[float], sigma_pct: Optional[float]
) -> Optional[float]:
    """按「预测收益 / 单日 σ」的正态分位给出收涨概率（%）。

    这是模型自身区间口径的等价式（与 ``kronos.service`` 的 model-band 同源），
    只在该行没有模型概率时用于报告补位；调用方必须标注来源为 report 计算，
    不得冒充模型输出。输入不可用时返回 ``None``。
    """
    try:
        mu = float(change_pct)
        sigma = float(sigma_pct)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(mu) and math.isfinite(sigma)) or sigma <= 0:
        return None
    try:
        z = mu / sigma
        prob = NormalDist().cdf(z)
    except Exception:  # noqa: BLE001 - fail-open
        return None
    return min(99.0, max(1.0, prob * 100.0))


def _piecewise_linear(breaks: List[List[float]], prob: float) -> float:
    xs = [float(pair[0]) for pair in breaks]
    ys = [float(pair[1]) for pair in breaks]
    if len(xs) < 2:
        return prob
    if prob <= xs[0]:
        return ys[0]
    if prob >= xs[-1]:
        return ys[-1]
    for idx in range(len(xs) - 1):
        x0, x1, y0, y1 = xs[idx], xs[idx + 1], ys[idx], ys[idx + 1]
        if prob <= x1:
            if x1 == x0:
                return y1
            return y0 + (y1 - y0) * (prob - x0) / (x1 - x0)
    return prob


def calibrate_next_day_prob(prob_pct: Optional[float]) -> Tuple[Optional[float], str]:
    """L4：把原始「次日收涨概率（%）」映射为校准概率，返回 ``(pct, source)``。

    未配置 / 关闭 / 样本不足时原样返回，``source="identity"``，保证可回滚。
    """
    if prob_pct is None or not math.isfinite(float(prob_pct)):
        return prob_pct, "identity"
    payload = load_calibration()
    prob_cfg = payload.get("prob") or {}
    breaks = prob_cfg.get("map")
    if (
        str(prob_cfg.get("method") or "") != "isotonic"
        or not isinstance(breaks, list)
        or len(breaks) < 2
        or int(payload.get("sample_n") or 0) < MIN_FIT_SAMPLES
    ):
        return float(prob_pct), "identity"
    try:
        raw = min(0.999, max(0.001, float(prob_pct) / 100.0))
        mapped = _piecewise_linear(breaks, raw) * 100.0
    except Exception:  # noqa: BLE001 - fail-open
        return float(prob_pct), "identity"
    if not math.isfinite(mapped):
        return float(prob_pct), "identity"
    return min(99.0, max(1.0, mapped)), f"isotonic:{_config_version(payload)}"


def describe() -> Dict[str, Any]:
    """当前生效口径（供状态接口 / 验收脚本 / 测试断言）。"""
    payload = load_calibration()
    return {
        "enabled": bool(payload),
        "version": _config_version(payload) if payload else "default",
        "sample_n": int(payload.get("sample_n") or 0),
        "range_level": range_level(payload),
        "sigma_scale": sigma_scale(payload),
        "prob_calibrated": str((payload.get("prob") or {}).get("method") or "identity") == "isotonic",
        "path": str(calibration_path()),
    }
