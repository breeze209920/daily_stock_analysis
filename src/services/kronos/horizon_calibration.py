# -*- coding: utf-8 -*-
"""周期预测的历史走查校正表读取与聚合模块。

离线脚本对股票池执行 3/5/7 日走查后，生成：

- 全局校正：方向准确率、MAPE、偏差、86% 覆盖率；
- 板块校正：main / growth / bse / hk / us；
- 由实测指标推导的置信度因子、区间宽度因子和偏差修正值。

线上读取失败、文件缺失或过期时全部 fail-open，返回中性校正。
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, Optional

logger = logging.getLogger(__name__)

DEFAULT_PATH = "data/kronos_horizon_calibration.json"
STALE_DAYS = 45
# confidence_factor 只允许在「可判方向的样本」足够多时才偏离 1.0。
# 样本不足时小样本的 0%/100% 方向准确率会把系数直接顶到 0.55 / 1.10 两个极端，
# 与「无证据 → 不打折」的失败开放原则一致，这里保持 1.0。
MIN_DIRECTION_SAMPLES_FOR_FACTOR = 50
# confidence_factor（置信度打折）默认关闭。
#
# 依据（2026-10-07，174 只 / 7160 条逐窗口明细，见 /root/_analyze_1d.py）：
# 方向准确率在时间维度上高度聚集 —— ICC(按窗口位置)=0.8334，而 ICC(按股票)=0.4763
# 恰好等于二项噪声底（0.2493），说明横截面差异全是抽样噪声。有效独立周期仅 12 个，
# 按周期重抽样（而非按股票）的 95%CI=[42.34, 52.73] **包含 50%**，设计效应 deff=4.88
# （等效样本量约 320，而非 1559）。即：在当前历史跨度下该指标不可辨识，
# 继续补股票数无法改善，用它推出的打折值只会把一段 5 个月行情的运气写进生产。
#
# 相比之下 coverage_86 与 bias_pct 在同样几轮运行间稳定（1d coverage 75.3/75.8/76.3，
# 3d 79.7/81.7/81.3），故 band_multiplier 与 bias_correction_pct 保留。
# 要真正恢复该指标，需要扩仓库日线跨度（现仅 366 根，扣掉 250 根上下文只剩约 105 根可走查）。
ENABLE_EMPIRICAL_CONFIDENCE_DISCOUNT = False

_cache: Dict[str, Any] = {}


def _resolve_path() -> str:
    return os.environ.get("KRONOS_HORIZON_CALIBRATION_FILE", DEFAULT_PATH)


def clear_cache() -> None:
    _cache.clear()


def market_bucket(stock_code: str) -> str:
    """把股票代码映射为稳定的校准板块。"""
    code = str(stock_code or "").strip().upper()
    bare = code.split(".")[0]
    if code.startswith("HK") or code.endswith(".HK"):
        return "hk"
    try:
        from data_provider.base import is_bse_code, is_kc_cy_stock
        from src.core.trading_calendar import get_market_for_stock

        market = get_market_for_stock(bare)
        if market != "cn":
            return "us" if market == "us" else "other"
        if is_bse_code(bare):
            return "bse"
        if is_kc_cy_stock(bare):
            return "growth"
        return "main"
    except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        logger.debug("市场识别失败（默认 us）")
        if bare.isalpha():
            return "us"
        return "main"


def _parse_time(value: Any) -> Optional[float]:
    if not isinstance(value, str) or not value.strip():
        return None
    text = value.strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(text).timestamp()
    except ValueError:
        return None


def _load() -> Dict[str, Any]:
    path = _resolve_path()
    try:
        stat = os.stat(path)
    except OSError:
        _cache.clear()
        return {}
    key = (path, stat.st_mtime_ns, stat.st_size)
    if _cache.get("key") == key:
        return dict(_cache.get("payload") or {})
    try:
        with open(path, "r", encoding="utf-8") as handle:
            payload = json.load(handle)
        if not isinstance(payload, dict):
            raise ValueError("calibration payload is not an object")
        generated_at = (payload.get("meta") or {}).get("generated_at")
        generated_ts = _parse_time(generated_at)
        if generated_ts is not None and (time.time() - generated_ts) / 86400.0 > STALE_DAYS:
            logger.warning("[HorizonCalib] calibration stale: %s", generated_at)
            payload = {}
        _cache.update({"key": key, "payload": payload})
        return dict(payload)
    except Exception as exc:  # noqa: BLE001 - fail-open
        logger.warning("[HorizonCalib] load failed: %s", exc)
        _cache.clear()
        return {}


def derive_correction(metrics: Dict[str, Any]) -> Dict[str, float]:
    """从实测指标推导线上校正参数。"""
    accuracy = float(metrics.get("direction_accuracy") or 0.0)
    coverage = float(metrics.get("coverage_86") or 0.0)
    bias = float(metrics.get("bias_pct") or 0.0)
    samples = int(metrics.get("samples") or 0)
    direction_samples = int(metrics.get("direction_samples") or 0)

    confidence_factor = 1.0
    if (
        ENABLE_EMPIRICAL_CONFIDENCE_DISCOUNT
        and samples > 0
        and accuracy > 0
        and direction_samples >= MIN_DIRECTION_SAMPLES_FOR_FACTOR
    ):
        confidence_factor = max(0.55, min(1.10, accuracy / 55.0))

    band_multiplier = 1.0
    if samples > 0 and coverage > 0:
        band_multiplier = max(0.90, min(1.50, 1.0 + (86.0 - coverage) / 100.0))

    bias_correction_pct = max(-1.5, min(1.5, -bias * 0.5))
    return {
        "confidence_factor": round(confidence_factor, 4),
        "band_multiplier": round(band_multiplier, 4),
        "bias_correction_pct": round(bias_correction_pct, 4),
        "direction_accuracy": round(accuracy, 2),
        "direction_samples": direction_samples,
        "coverage_86": round(coverage, 2),
        "bias_pct": round(bias, 4),
        "samples": samples,
    }


def _weighted_metrics(items: list[Dict[str, Any]]) -> Dict[str, Any]:
    total_samples = sum(max(0, int(item.get("samples") or 0)) for item in items)
    if total_samples <= 0:
        return {}

    def weighted(key: str, default: float = 0.0, weight_key: str = "samples") -> float:
        numerator = 0.0
        weight_sum = 0.0
        for item in items:
            samples = max(0, int(item.get(weight_key) or 0))
            value = item.get(key)
            if samples <= 0 or value is None:
                continue
            numerator += float(value) * samples
            weight_sum += samples
        return numerator / weight_sum if weight_sum > 0 else default

    metrics = {
        "samples": total_samples,
        "direction_samples": sum(
            max(0, int(item.get("direction_samples") or 0)) for item in items
        ),
        # direction_accuracy 是「可判方向样本」上的比例，须按方向样本数加权，
        # 否则同一只股票的不可判样本会稀释它的权重。
        "direction_accuracy": weighted("direction_accuracy", weight_key="direction_samples"),
        "mae": weighted("mae"),
        "mape_pct": weighted("mape_pct"),
        "bias_pct": weighted("bias_pct"),
        "coverage_86": weighted("coverage_86"),
    }
    metrics.update(derive_correction(metrics))
    return metrics


def build_payload(results: Iterable[Dict[str, Any]]) -> Dict[str, Any]:
    """把多股票走查结果聚合为线上可读取的校正表。"""
    global_rows: Dict[str, list[Dict[str, Any]]] = {}
    bucket_rows: Dict[str, Dict[str, list[Dict[str, Any]]]] = {}
    context_rows: Dict[str, Dict[str, list[Dict[str, Any]]]] = {}
    codes: list[str] = []
    bucket_distribution: Dict[str, int] = {}

    for result in results:
        if not result or not result.get("success"):
            continue
        code = str(result.get("stock_code") or "").strip()
        if code:
            codes.append(code)
        bucket = market_bucket(code)
        bucket_distribution[bucket] = bucket_distribution.get(bucket, 0) + 1
        bucket_rows.setdefault(bucket, {})
        for horizon, metrics in (result.get("horizons") or {}).items():
            if not isinstance(metrics, dict):
                continue
            global_rows.setdefault(str(horizon), []).append(metrics)
            bucket_rows[bucket].setdefault(str(horizon), []).append(metrics)
        for horizon, contexts in (result.get("contexts") or {}).items():
            for context_key, metrics in (contexts or {}).items():
                composite_key = f"{bucket}|{context_key}"
                context_rows.setdefault(composite_key, {}).setdefault(str(horizon), []).append(metrics)

    fingerprint_source = "\n".join(sorted(codes)).encode("utf-8")
    return {
        "meta": {
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "stocks": len(codes),
            "method": "deterministic_walk_forward",
            "sample_fingerprint": hashlib.sha256(fingerprint_source).hexdigest()[:16],
            "bucket_distribution": dict(sorted(bucket_distribution.items())),
            "thresholds": {
                "global_min_samples": 100,
                "bucket_min_samples": 50,
                "context_min_samples": 30,
            },
            "active": bool(codes),
        },
        "global": {
            horizon: _weighted_metrics(rows)
            for horizon, rows in sorted(global_rows.items())
            if rows
        },
        "buckets": {
            bucket: {
                horizon: _weighted_metrics(rows)
                for horizon, rows in sorted(horizons.items())
                if rows
            }
            for bucket, horizons in sorted(bucket_rows.items())
        },
        "contexts": {
            context_key: {
                horizon: _weighted_metrics(rows)
                for horizon, rows in sorted(horizons.items())
                if rows
            }
            for context_key, horizons in sorted(context_rows.items())
        },
    }


def volatility_bucket(volatility_pct: Optional[float]) -> str:
    if volatility_pct is None:
        return "all_vol"
    if volatility_pct < 1.5:
        return "low_vol"
    if volatility_pct < 3.0:
        return "mid_vol"
    return "high_vol"


def get_correction(
    stock_code: str,
    horizon: int,
    *,
    volatility_pct: Optional[float] = None,
    trend: Optional[str] = None,
) -> Dict[str, Any]:
    """读取指定股票/周期校正，按上下文逐级回退。"""
    payload = _load()
    if not payload or not bool((payload.get("meta") or {}).get("active", True)):
        return derive_correction({})
    key = f"{int(horizon)}d"
    bucket = market_bucket(stock_code)
    vol = volatility_bucket(volatility_pct)
    trend_key = trend if trend in ("up", "down", "range") else "all"
    contexts = payload.get("contexts") or {}
    bucket_metrics = (payload.get("buckets") or {}).get(bucket) or {}
    thresholds = (payload.get("meta") or {}).get("thresholds") or {}

    def _qualified(metrics: Optional[Dict[str, Any]], minimum: int) -> Optional[Dict[str, Any]]:
        if not metrics:
            return None
        if int(metrics.get("samples") or 0) < int(minimum):
            return None
        return metrics

    metrics = (
        _qualified((contexts.get(f"{bucket}|{vol}|{trend_key}") or {}).get(key), int(thresholds.get("context_min_samples", 30)))
        or _qualified((contexts.get(f"{bucket}|{vol}|all") or {}).get(key), int(thresholds.get("context_min_samples", 30)))
        or _qualified((contexts.get(f"{bucket}|all_vol|{trend_key}") or {}).get(key), int(thresholds.get("context_min_samples", 30)))
        or _qualified(bucket_metrics.get(key), int(thresholds.get("bucket_min_samples", 50)))
        or _qualified((payload.get("global") or {}).get(key), int(thresholds.get("global_min_samples", 100)))
        or {}
    )
    return derive_correction(metrics)


def describe() -> Dict[str, Any]:
    payload = _load()
    return {
        "path": _resolve_path(),
        "loaded": bool(payload),
        "generated_at": (payload.get("meta") or {}).get("generated_at"),
        "stocks": (payload.get("meta") or {}).get("stocks", 0),
        "global_horizons": sorted((payload.get("global") or {}).keys()),
        "buckets": sorted((payload.get("buckets") or {}).keys()),
        "contexts": len(payload.get("contexts") or {}),
    }
