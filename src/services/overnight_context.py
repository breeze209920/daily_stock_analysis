# -*- coding: utf-8 -*-
"""隔夜外盘上下文（盘前层）的显式特征整理（P1-2）。

只读已持久化且通过新鲜度校验的类目影响评估报告，把隔夜外盘信息整理成
可核对、可追溯的显式特征，供 9:25 盘面重判的 ``market`` 入参使用：

* 盘前层（08:00–09:25）：外盘指数涨跌幅（逐指数明细 + 按区域聚合）与
  个股所属类目的偏置 ``bias_pct``；宏观代理（VIX / 美债 / 美元 / 原油 /
  黄金）单独列出，不混入区域指数均值，避免 VIX 跳升把「美股区域均值」带偏；
* 9:15–09:25 竞价层与 9:25 后开盘价层分别由 ``call_auction_service`` 与
  行情本身提供，本模块不重复搬运；
* 统一打分为 ``overnight_score ∈ [-1, 1]``：有类目偏置时按偏置上限
  ``bias_max_pct`` 归一（偏置上限对应满分）；无类目映射时退回区域外盘加权
  均值（权重与盘前分组的 ``INDEX_GROUPS.weight`` 对齐），按
  ``_REGION_FALLBACK_SCALE_PCT``（2% 对应满分）归一；两者均为冷启动先验，
  待历史台账校准。

本模块不取数、不落库、不触发评估重建；评估不可用或未通过新鲜度校验时返回
``available=False``，由调用方按缺失处理。
"""

from __future__ import annotations

import logging
import math
from collections import defaultdict
from datetime import datetime
from typing import Any, Dict, List, Mapping, Optional

from src.services.quant import category_impact_assessment as _cia

logger = logging.getLogger(__name__)

SCHEMA = "overnight-context-v1"
SOURCE = "category_impact_assessment"
LAYER = "premarket"

# 区域外盘均值映射到 ±1 的尺度（百分点）：2% 的隔夜外盘均值对应满分（冷启动先验）
_REGION_FALLBACK_SCALE_PCT = 2.0
# 与 pre_market_service.INDEX_GROUPS 的 weight 保持一致；仅用于无类目映射时的后备打分
_REGION_WEIGHTS: Dict[str, float] = {
    "us": 0.40,
    "kr": 0.20,
    "hk": 0.15,
    "jp": 0.15,
    "eu": 0.10,
}
_REGION_LABELS: Dict[str, str] = {
    "us": "美股",
    "hk": "港股",
    "jp": "日股",
    "kr": "韩股",
    "eu": "欧股",
}
# pre_market_service.MACRO_SYMBOLS 的本地兜底副本（避免热路径导入盘前服务）
_DEFAULT_MACRO_CODES = frozenset({"VIX", "TNX", "DXY", "WTI", "GOLD"})
_DEFAULT_BIAS_CAP_PCT = 1.5


def _num(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _macro_codes() -> frozenset:
    try:
        from src.services.pre_market_service import MACRO_SYMBOLS

        return frozenset(str(key).upper() for key in MACRO_SYMBOLS)
    except Exception:  # noqa: BLE001 - 常量不可用时退回本地副本
        return _DEFAULT_MACRO_CODES


def _bias_cap_pct() -> float:
    try:
        cap = float(_cia.bias_max_pct())
    except Exception:  # noqa: BLE001 - 配置不可用时退回默认上限
        return _DEFAULT_BIAS_CAP_PCT
    return cap if math.isfinite(cap) and cap > 0 else _DEFAULT_BIAS_CAP_PCT


def _unavailable(reason: str) -> Dict[str, Any]:
    return {
        "schema": SCHEMA,
        "available": False,
        "reason": reason or "assessment_unavailable",
        "source": SOURCE,
        "layer": LAYER,
        "overnight_score": None,
        "score_basis": None,
        "features": {},
    }


def build_overnight_context(
    *,
    stock_code: str = "",
    assessment: Optional[Mapping[str, Any]] = None,
    now: Optional[datetime] = None,
) -> Dict[str, Any]:
    """整理盘前层的隔夜外盘显式特征。

    Args:
        stock_code: 股票代码（用于解析所属类目偏置；不传则只用外盘指数特征）。
        assessment: 可选的类目影响评估载荷；不传时只读缓存并做新鲜度校验。
        now: 可选当前时间（测试注入用）。

    Returns:
        ``available=False`` 时带 ``reason``；可用时包含 ``overnight_score``、
        ``score_basis``（``category_bias`` / ``region_index_mean``）、
        逐指数 ``index_returns``、区域均值 ``region_pct``、宏观代理
        ``macro_returns``、类目偏置与扁平 ``features``。
    """
    reason = ""
    if assessment is None:
        try:
            assessment, reason = _cia.load_fresh_assessment(now=now)
        except Exception as exc:  # noqa: BLE001 - 评估不可用按缺失处理
            logger.debug("[overnight] 读取评估失败: %s", exc)
            assessment, reason = None, "assessment_unavailable"

    if not isinstance(assessment, Mapping) or assessment.get("status") != "ready":
        return _unavailable(reason or "assessment_unavailable")

    pre = (assessment.get("source") or {}).get("pre_market") or {}
    if not isinstance(pre, Mapping):
        pre = {}
    details = pre.get("index_details") if isinstance(pre.get("index_details"), Mapping) else {}
    raw_indices = pre.get("indices") if isinstance(pre.get("indices"), Mapping) else {}
    macro_codes = _macro_codes()

    index_returns: Dict[str, float] = {}
    macro_returns: Dict[str, float] = {}
    region_values: Dict[str, List[float]] = defaultdict(list)
    as_of_dates: List[str] = []

    for code, meta in details.items():
        if not isinstance(meta, Mapping):
            continue
        key = str(meta.get("code") or code).strip().upper()
        pct = _num(meta.get("change_pct"))
        if key and pct is not None:
            if key in macro_codes:
                macro_returns[key] = round(pct, 4)
            else:
                index_returns[key] = round(pct, 4)
                region = str(meta.get("region") or "").strip().lower()
                if region:
                    region_values[region].append(pct)
        as_of = str(meta.get("as_of") or "")[:10]
        if as_of:
            as_of_dates.append(as_of)

    for code, pct in raw_indices.items():
        key = str(code).strip().upper()
        value = _num(pct)
        if not key or value is None or key in index_returns or key in macro_returns:
            continue
        if key in macro_codes:
            macro_returns[key] = round(value, 4)
        else:
            index_returns[key] = round(value, 4)

    region_pct = {
        region: round(sum(values) / len(values), 4)
        for region, values in region_values.items()
        if values
    }

    impact: Optional[Mapping[str, Any]] = None
    if stock_code:
        try:
            impact = _cia.resolve_category_impact(dict(assessment), stock_code)
        except Exception as exc:  # noqa: BLE001 - 映射缺失按无类目处理
            logger.debug("[overnight] 解析类目影响失败 %s: %s", stock_code, exc)
            impact = None

    category_code: Optional[str] = None
    category_bias_raw: Optional[float] = None
    category_bias_effective: Optional[float] = None
    if isinstance(impact, Mapping):
        category_code = str(impact.get("category_code") or "").strip() or None
        category_bias_raw = _num(impact.get("bias_pct"))
        try:
            category_bias_effective = _num(_cia.category_bias_pct(dict(assessment), stock_code))
        except Exception:  # noqa: BLE001
            category_bias_effective = category_bias_raw

    score: Optional[float] = None
    basis: Optional[str] = None
    if isinstance(impact, Mapping):
        cap = _bias_cap_pct()
        base_bias = category_bias_effective if category_bias_effective is not None else 0.0
        score = round(_clamp(base_bias / cap, -1.0, 1.0), 4)
        basis = "category_bias"
    elif region_pct:
        weighted_sum = 0.0
        weight_total = 0.0
        for region, pct in region_pct.items():
            weight = _REGION_WEIGHTS.get(region)
            if weight is None:
                continue
            weighted_sum += pct * weight
            weight_total += weight
        if weight_total > 0:
            mean = weighted_sum / weight_total
        else:
            mean = sum(region_pct.values()) / len(region_pct)
        score = round(_clamp(mean / _REGION_FALLBACK_SCALE_PCT, -1.0, 1.0), 4)
        basis = "region_index_mean"

    features: Dict[str, Any] = {
        "overnight_score": score,
        "score_basis": basis,
        "category_bias_pct": category_bias_effective,
        "category_bias_raw_pct": category_bias_raw,
        "region_index_pct": region_pct,
        "macro_returns": macro_returns,
        "index_count": len(index_returns),
    }
    for region in ("us", "hk", "jp", "kr", "eu"):
        features[f"{region}_index_pct"] = region_pct.get(region)

    freshness = assessment.get("freshness")
    warnings: List[str] = []
    if isinstance(freshness, Mapping):
        warnings = [str(item) for item in (freshness.get("warnings") or [])]

    return {
        "schema": SCHEMA,
        "available": True,
        "source": SOURCE,
        "layer": LAYER,
        "record_date": str(pre.get("record_date") or assessment.get("as_of_date") or "")[:10] or None,
        "target_date": str(assessment.get("target_date") or "")[:10] or None,
        "generated_at": assessment.get("generated_at"),
        "index_as_of": max(as_of_dates) if as_of_dates else None,
        "index_returns": index_returns,
        "macro_returns": macro_returns,
        "region_pct": region_pct,
        "category_code": category_code,
        "category_bias_pct": category_bias_effective,
        "category_bias_raw_pct": category_bias_raw,
        "overnight_score": score,
        "score_basis": basis,
        "warnings": warnings,
        "features": features,
    }


def apply_overnight_market(
    context: Optional[Mapping[str, Any]]
) -> Optional[Dict[str, Any]]:
    """把隔夜上下文转成 ``market`` 入参补丁；不可用或无得分时返回 None。

    返回的 ``overnight_score`` 即 ``ohlc_rejudge._market_summary`` 读取的字段，
    仅在实时大盘 / 板块涨跌都缺失时作为后备参与市场修正，否则只作背景证据。
    """
    if not isinstance(context, Mapping) or not context.get("available"):
        return None
    score = _num(context.get("overnight_score"))
    if score is None:
        return None
    detail = {
        "score": score,
        "basis": context.get("score_basis"),
        "region_pct": dict(context.get("region_pct") or {}),
        "macro_returns": dict(context.get("macro_returns") or {}),
        "category_code": context.get("category_code"),
        "category_bias_pct": context.get("category_bias_pct"),
        "as_of": context.get("record_date"),
        "target_date": context.get("target_date"),
        "generated_at": context.get("generated_at"),
        "warnings": list(context.get("warnings") or []),
    }
    return {"overnight_score": score, "overnight": detail}
