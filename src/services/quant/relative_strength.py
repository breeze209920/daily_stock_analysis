# -*- coding: utf-8 -*-
"""横截面相对强弱（L4 的「相对强弱」层，唯一实现）。

口径
----
「相对强弱」不预测绝对方向，只回答：**在当日全部有预测的标的里，这只票排第几**。
排序依据是「预测收盘相对锚点收盘的涨跌幅」（即预测收益），因为：

- 它是四价产出里唯一可比的横截面量，且不依赖外部指数数据（本地模式可用）；
- 与 L2 的 MAPE、L3 的覆盖率互不重叠：点估计错多少、区间宽窄如何，都不影响排名；
- 可被台账逐日核对（``rel_strength_pct`` 与实际收益排名的秩相关即 IC）。

两层分位（行业中性化）
----------------------
全市场分位有一个结构性偏差：板块普涨时（如某天新能源整体 +3%），同板块个股会
集体占据高分位，看起来「全市场都很强」，但其中大部分只是板块 beta。因此：

- ``rel_strength_*``：**全市场分位**，保留原有语义，供跨行业比较与纵向回看；
- ``rel_strength_industry_*``：**组内分位**，只在同一行业内比较，抵消板块整体涨跌；
  行业样本 < ``min_industry_size`` 时不打标签（小组分位噪声太大），调用方退回全市场口径。

输出字段（全部是追加字段，不覆盖既有四价与既有全市场分位）
----------------------------------------------------------
全市场：
- ``rel_strength_pct``   0~100 分位（越高越强）
- ``rel_strength_rank``  1 为当日最强（按预测收益降序）
- ``rel_strength_band``  强势领涨 / 偏强 / 中性 / 偏弱 / 弱势领跌
- ``rel_strength_n``     参与排名的样本数
- ``rel_strength_basis`` 口径说明

行业中性（传入 ``industry_of`` 时才有）：
- ``rel_strength_industry_pct`` / ``_rank`` / ``_band`` / ``_n`` / ``_name`` / ``_basis``

全市场样本不足（< 20）时两层都不打标签，避免小批次盘中快照被当成全市场排名。
"""

from __future__ import annotations

import math
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

#: 参与排名的收益字段（优先预测涨跌幅，缺失时用 close/prev_close 现算）。
RETURN_FIELDS = ("change_pct", "pred_change_pct", "expected_pct")

#: 展示收盘被钳到锚点（``KRONOS_NEXT_DAY_CLOSE_MODE=anchor``）时，横截面收益会全部为 0；
#: 此时退回模型原始收盘，否则「排名」只是输入顺序。区分度低于该比例视为退化。
DEGENERATE_DISTINCT_RATIO = 0.2

#: 分位 → 强弱档位（从高到低匹配）。
STRENGTH_BANDS: List[Tuple[float, str]] = [
    (90.0, "强势领涨"),
    (70.0, "偏强"),
    (30.0, "中性"),
    (10.0, "偏弱"),
    (0.0, "弱势领跌"),
]

#: 最低样本量：低于该值不计算分位（榜单/全量文件通常有数千只，盘中批次才会不足）。
MIN_SAMPLES = 20

#: 行业组最低样本量：低于该值只保留全市场分位，不输出组内分位。
MIN_INDUSTRY_SIZE = 5

#: 收益口径的中文说明（写进 ``rel_strength_basis``，便于台账/报告追溯）。
BASIS_LABELS = {
    "change_pct": "预测收盘涨跌幅",
    "pred_change_pct": "预测涨跌幅",
    "expected_pct": "预期涨跌幅",
    "close": "预测收盘 / 锚点收盘",
    "model_raw_close": "模型原始收盘 / 锚点收盘（展示收盘被钳到锚点时回退）",
}

IndustryOf = Callable[[str], Optional[str]]


def _pct_from_prices(price: Any, prev: Any) -> Optional[float]:
    try:
        price_f, prev_f = float(price), float(prev)
    except (TypeError, ValueError):
        return None
    if prev_f > 0 and math.isfinite(price_f):
        return (price_f / prev_f - 1.0) * 100.0
    return None


def _candidates(item: Dict[str, Any]) -> Dict[str, float]:
    """一只股票可用的「预测收益」候选口径，按优先级排列。"""
    out: Dict[str, float] = {}
    for field in RETURN_FIELDS:
        value = item.get(field)
        if isinstance(value, (int, float)) and math.isfinite(float(value)):
            out[field] = float(value)
    close_pct = _pct_from_prices(item.get("close"), item.get("prev_close"))
    if close_pct is not None:
        out.setdefault("close", close_pct)
    raw_pct = _pct_from_prices(item.get("model_raw_close"), item.get("prev_close"))
    if raw_pct is not None:
        out.setdefault("model_raw_close", raw_pct)
    return out


def _return_pct(item: Dict[str, Any], basis: Optional[str] = None) -> Optional[float]:
    """按指定口径取预测收益；``basis`` 为空时按旧优先级取第一个可用值。"""
    candidates = _candidates(item)
    if basis:
        return candidates.get(basis)
    for key in (*RETURN_FIELDS, "close", "model_raw_close"):
        if key in candidates:
            return candidates[key]
    return None


def _distinct_ratio(values: List[float]) -> float:
    if not values:
        return 0.0
    return len({round(value, 4) for value in values}) / len(values)


def _choose_basis(
    items: Dict[str, Dict[str, Any]], min_samples: int
) -> Tuple[Optional[str], Dict[str, float], Dict[str, Any]]:
    """选择横截面收益口径：优先展示口径，退化时退回模型原始收盘。

    为什么必须做这件事：本地/线上均可配置 ``KRONOS_NEXT_DAY_CLOSE_MODE=anchor``，
    此时 ``close`` 与 ``change_pct`` 恒等于锚点，全体收益为 0，任何排名都只是输入顺序。
    继续输出分位会把「无信号」伪装成「全员中性」。
    """
    columns: Dict[str, List[float]] = {}
    per_item: Dict[str, Dict[str, float]] = {}
    for code, item in (items or {}).items():
        candidates = _candidates(item)
        per_item[code] = candidates
        for key, value in candidates.items():
            columns.setdefault(key, []).append(value)

    diagnostics: Dict[str, Any] = {
        "order": list(RETURN_FIELDS) + ["close", "model_raw_close"],
        "distinct_ratio": {
            key: round(_distinct_ratio(values), 4) for key, values in columns.items()
        },
        "counts": {key: len(values) for key, values in columns.items()},
    }
    for key in (*RETURN_FIELDS, "close", "model_raw_close"):
        values = columns.get(key) or []
        if len(values) >= min_samples and _distinct_ratio(values) >= DEGENERATE_DISTINCT_RATIO:
            diagnostics["chosen"] = key
            diagnostics["degenerate"] = False
            mapping = {
                code: candidates[key]
                for code, candidates in per_item.items()
                if key in candidates
            }
            return key, mapping, diagnostics

    # 全部口径都退化：宁可不出分位，也不伪造排名。
    diagnostics["degenerate"] = True
    diagnostics["chosen"] = None
    return None, {}, diagnostics


def _band(pct: float, bands: Sequence[Tuple[float, str]] = STRENGTH_BANDS) -> str:
    for floor, label in bands:
        if pct >= floor:
            return label
    return bands[-1][1]


def _percentile_rank(ranked: List[Tuple[str, float]]) -> List[Tuple[str, float, int]]:
    """收益降序 → ``(code, 分位, 名次)``；分位对并列取「严格小于 + 半数相等」。"""
    n = len(ranked)
    values = [value for _, value in ranked]
    out: List[Tuple[str, float, int]] = []
    for index, (code, value) in enumerate(ranked, start=1):
        less = sum(1 for other in values if other < value)
        equal = sum(1 for other in values if other == value)
        out.append((code, (less + 0.5 * equal) / n * 100.0, index))
    return out


def _attach_industry(
    items: Dict[str, Dict[str, Any]],
    ranked: List[Tuple[str, float]],
    industry_of: Optional[IndustryOf],
    min_industry_size: int,
    bands: Sequence[Tuple[float, str]],
    meta: Dict[str, Any],
) -> None:
    info: Dict[str, Any] = {
        "applied": False,
        "mode": "global",
        "min_industry_size": int(min_industry_size),
        "groups": 0,
        "applied_groups": 0,
        "covered": 0,
        "skipped_small_groups": 0,
        "basis": "同一行业内按预测收益计算分位（行业中性）",
    }
    meta["industry"] = info
    if industry_of is None:
        info["reason"] = "no_industry_mapper"
        return

    grouped: Dict[str, List[Tuple[str, float]]] = {}
    missing = 0
    for code, value in ranked:
        try:
            name = industry_of(code)
        except Exception:  # noqa: BLE001 - 映射失败按「无行业」处理
            name = None
        name = str(name or "").strip()
        if not name:
            missing += 1
            continue
        grouped.setdefault(name, []).append((code, value))

    info["groups"] = len(grouped)
    info["covered"] = len(ranked) - missing
    info["unmapped"] = missing
    if not grouped:
        info["reason"] = "industry_unavailable"
        return

    for name, rows in grouped.items():
        if len(rows) < int(min_industry_size):
            info["skipped_small_groups"] += 1
            continue
        info["applied_groups"] += 1
        rows.sort(key=lambda pair: pair[1], reverse=True)
        for code, pct, rank in _percentile_rank(rows):
            item = items.get(code)
            if item is None:
                continue
            item["rel_strength_industry_pct"] = round(pct, 1)
            item["rel_strength_industry_rank"] = rank
            item["rel_strength_industry_band"] = _band(pct, bands)
            item["rel_strength_industry_n"] = len(rows)
            item["rel_strength_industry_name"] = name
            item["rel_strength_industry_basis"] = info["basis"]

    info["applied"] = info["applied_groups"] > 0
    info["mode"] = "industry" if info["applied"] else "global"
    if not info["applied"]:
        info["reason"] = "all_groups_too_small"


def attach_relative_strength(
    items: Dict[str, Dict[str, Any]],
    *,
    industry_of: Optional[IndustryOf] = None,
    min_industry_size: int = MIN_INDUSTRY_SIZE,
    min_samples: int = MIN_SAMPLES,
    bands: Optional[Sequence[Tuple[float, str]]] = None,
) -> Dict[str, Any]:
    """就地给 ``items`` 里的每一行追加相对强弱字段，返回汇总元数据。

    只处理「有预测收益」的行；缺失行不打标签（不伪造 0 分位）。
    ``industry_of`` 为 ``None`` 时只算全市场分位，行为与旧版完全一致。
    """
    basis, values, diagnostics = _choose_basis(items, min_samples)
    if basis is None:
        counts = diagnostics.get("counts") or {}
        available = max(counts.values()) if counts else 0
        reason = "insufficient_samples" if available < min_samples else "degenerate_returns"
        meta: Dict[str, Any] = {
            "n": available,
            "applied": False,
            "basis": (
                "样本不足，不计算横截面分位"
                if reason == "insufficient_samples"
                else "预测收益全为同一值，横截面分位无意义"
            ),
            "reason": reason,
            "return_basis": None,
            "return_basis_diagnostics": diagnostics,
            "industry": {"applied": False, "mode": "global", "reason": reason},
        }
        return meta

    label = BASIS_LABELS.get(basis, basis)
    meta = {
        "n": len(values),
        "basis": f"{label}（横截面分位）",
        "applied": True,
        "return_basis": basis,
        "return_basis_diagnostics": diagnostics,
    }
    ranked: List[Tuple[str, float]] = list(values.items())

    # 收益降序 → 排名 1 为最强；分位用「严格小于的数量 + 半数相等」计算，避免并列被放大。
    ranked.sort(key=lambda pair: pair[1], reverse=True)
    effective_bands = list(bands) if bands else STRENGTH_BANDS
    for code, pct, rank in _percentile_rank(ranked):
        item = items.get(code)
        if item is None:
            continue
        item["rel_strength_return_pct"] = round(values[code], 4)
        item["rel_strength_return_basis"] = basis
        item["rel_strength_pct"] = round(pct, 1)
        item["rel_strength_rank"] = rank
        item["rel_strength_band"] = _band(pct, effective_bands)
        item["rel_strength_n"] = len(values)
        item["rel_strength_basis"] = meta["basis"]

    _attach_industry(items, ranked, industry_of, min_industry_size, effective_bands, meta)
    return meta


def pick_fields(item: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """从全量产物的一行里挑出相对强弱字段（供详情页只读复用）。"""
    if not item:
        return {}
    keys = (
        "rel_strength_return_pct",
        "rel_strength_return_basis",
        "rel_strength_pct",
        "rel_strength_rank",
        "rel_strength_band",
        "rel_strength_n",
        "rel_strength_basis",
        "rel_strength_industry_pct",
        "rel_strength_industry_rank",
        "rel_strength_industry_band",
        "rel_strength_industry_n",
        "rel_strength_industry_name",
        "rel_strength_industry_basis",
    )
    return {key: item[key] for key in keys if key in item}
