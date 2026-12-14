# -*- coding: utf-8 -*-
"""P1 数据接入适配层：真实数据源 → :mod:`global_strategy` 的纯函数映射。

为什么单独一层
--------------
P0 内核是「纯逻辑 + 依赖注入」，刻意不碰 DB / 网络。但真实数据的字段口径与内核
输入并不一致（这是上一轮真实数据冒烟实际踩到的坑）：

    · 四价榜导出 ``export_rows`` 的精度字段是**平铺**的
      ``recent_verified / recent_accurate_pct / recent_precise_pct``，不是嵌套 dict；
    · 四价榜 ``prob_up`` 是**百分数**（68.8），评分快照是 0~1，内核已做值域兼容，
      但映射时不能再次换算；
    · 预测高低字段名是 ``high`` / ``low``，内核要求 ``predicted_high`` / ``predicted_low``；
    · 持仓 ``serialize_position`` 用 ``symbol``，四价榜用 ``stock_code``。

把这些口径差异**固化在本模块**，而不是留在一次性冒烟脚本里，是本层的唯一职责。
本模块同样保持纯函数：只做 dict → dict 映射，不读 DB、不发请求、不写时钟。
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Mapping, Optional, Sequence

from src.services.quant.global_strategy import (
    SelectionConfig,
    _opt_num,  # 复用内核数值归一化，避免两套口径
)


def _pick(row: Mapping[str, Any], *keys: str, default: Any = None) -> Any:
    """按给定顺序取第一个存在且非 None 的字段（兼容不同数据源别名）。"""
    for key in keys:
        if key in row and row[key] is not None:
            return row[key]
    return default


# 四价榜字段 → 内核候选字段。左侧是真实导出行字段，右侧是内核输入字段。
_FOUR_PRICE_FIELD_MAP: dict[str, tuple[str, ...]] = {
    "stock_code": ("stock_code", "symbol", "code"),
    "stock_name": ("stock_name", "name"),
    "target_date": ("target_date", "date"),
    "anchor_close": ("anchor_close", "prev_close", "reference_close"),
    "expected_close": ("expected_close", "predicted_close"),
    "expected_pct": ("expected_pct", "predicted_pct", "expected_change_pct"),
    "predicted_high": ("predicted_high", "high", "pred_high"),
    "predicted_low": ("predicted_low", "low", "pred_low"),
    "composite_score": ("composite_score", "strength_score", "score"),
    "prob_up": ("prob_up", "probability_up"),
    "fill_prob": ("fill_prob", "fill_probability"),
    "amplitude_pct": ("amplitude_pct", "amplitude", "amp_pct"),
    "recent_verified": ("recent_verified", "verified"),
    "recent_accurate_pct": ("recent_accurate_pct", "accurate_pct"),
    "recent_precise_pct": ("recent_precise_pct", "precise_pct"),
    "engine_tier": ("engine_tier", "tier"),
    "degraded": ("degraded", "is_degraded"),
}


def adapt_four_price_rows(
    rows: Sequence[Mapping[str, Any]],
    *,
    target_date: Optional[str] = None,
    include_source: bool = True,
) -> list[dict[str, Any]]:
    """把 ``ledger_four_price_rank.export_rows`` 的真实行映射为选股引擎候选。

    - 精度字段兼容**平铺**与**嵌套 ``recent_accuracy`` dict** 两种形态；
    - ``prob_up`` / ``fill_prob`` 原样透传（内核 ``_prob_0_1`` 自动兼容百分数与 0~1）；
    - 无 ``stock_code`` 的行原样保留该字段为空，由内核 ``select_pool`` 明确判为
      ``invalid_input`` / 剔除，本层不静默丢弃、不伪造数据；
    - ``include_source=True`` 时附带 ``_source_row`` 原始引用，便于审计追溯（不参与打分）。
    """
    out: list[dict[str, Any]] = []
    for idx, row in enumerate(rows):
        cand: dict[str, Any] = {}
        for target, aliases in _FOUR_PRICE_FIELD_MAP.items():
            cand[target] = _pick(row, *aliases)

        # 精度字段：真实导出为平铺；兼容历史嵌套形态
        nested = row.get("recent_accuracy")
        if isinstance(nested, Mapping):
            for target, aliases in (
                ("recent_verified", ("verified",)),
                ("recent_accurate_pct", ("accurate_pct",)),
                ("recent_precise_pct", ("precise_pct",)),
            ):
                if cand.get(target) is None:
                    cand[target] = _pick(nested, *aliases)

        if cand.get("target_date") is None and target_date is not None:
            cand["target_date"] = target_date
        if include_source:
            cand["_source_row"] = row
            cand["_source_index"] = idx
        out.append(cand)
    return out


def adapt_positions(
    positions: Sequence[Mapping[str, Any]],
    *,
    quotes: Optional[Mapping[str, Mapping[str, Any]]] = None,
    feature: Optional[Mapping[str, Mapping[str, Any]]] = None,
) -> list[dict[str, Any]]:
    """把持仓行（``serialize_position``）+ 行情快照 + 衍生特征 合成盯盘/止盈止损输入。

    ``quotes`` / ``feature`` 均为 ``code → dict``，由调用方注入（本层不取数）。
    字段别名兼容 ``symbol``（持仓）与 ``stock_code``（四价榜）；行情字段兼容
    ``last_price`` / ``price`` / ``close``、``change_pct`` / ``pct_change``、
    ``volume_ratio`` / ``vol_ratio``。缺失字段保持 None，由内核判定为「无证据、不报警」。
    """
    quotes = quotes or {}
    feature = feature or {}
    out: list[dict[str, Any]] = []
    for row in positions:
        code = str(_pick(row, "stock_code", "symbol", "code", default="") or "").strip()
        if not code:
            continue
        q = quotes.get(code) or {}
        f = feature.get(code) or {}

        merged: dict[str, Any] = {
            "stock_code": code,
            "stock_name": _pick(row, "stock_name", "name", default=""),
            "avg_cost": _pick(row, "avg_cost", "cost"),
            "last_price": _pick(q, "last_price", "price", "close") or _pick(row, "last_price"),
            "quantity": _pick(row, "quantity"),
            "high": _pick(q, "high", "day_high"),
            "low": _pick(q, "low", "day_low"),
            # 盯盘字段既可由 quotes/feature 注入，也允许持仓行自带；
            # 之前只看注入源，导致仅传 positions 时信号恒为 0（P6 实数据冒烟暴露）。
            "change_pct": _pick(q, "change_pct", "pct_change", "change_percent")
            or _pick(row, "change_pct", "pct_change", "change_percent"),
            "volume_ratio": _pick(f, "volume_ratio", "vol_ratio")
            or _pick(q, "volume_ratio") or _pick(row, "volume_ratio", "vol_ratio"),
            "ma_fast": _pick(f, "ma_fast") or _pick(row, "ma_fast"),
            "ma_slow": _pick(f, "ma_slow") or _pick(row, "ma_slow"),
            "prev_ma_fast": _pick(f, "prev_ma_fast") or _pick(row, "prev_ma_fast"),
            "prev_ma_slow": _pick(f, "prev_ma_slow") or _pick(row, "prev_ma_slow"),
            "predicted_high": _pick(f, "predicted_high", "pred_high")
            or _pick(row, "predicted_high", "pred_high"),
            "predicted_low": _pick(f, "predicted_low", "pred_low")
            or _pick(row, "predicted_low", "pred_low"),
            "pred_high_source": _pick(f, "pred_high_source", default="panel"),
            "data_timestamp": _pick(q, "data_timestamp", "timestamp", "quote_datetime")
            or _pick(row, "data_timestamp", "updated_at", "timestamp"),
            "params": _pick(f, "params", default={}),
        }
        out.append(merged)
    return out


def high_precision_selection_config(**overrides: Any) -> SelectionConfig:
    """针对 ``accuracy=high`` 口径的实盘推荐配置（**不改内核默认值**）。

    依据（上一轮真实数据冒烟）：1280 只高精度样本中 ``fill_prob`` 普遍约 0.49，
    内核默认 ``min_fill_prob=0.50`` 会一次性剔除 786 只（61%），标的池被过度收窄。
    推荐值把可成交门槛下调到 0.10，由「精度 + 风险收益比 + 上涨概率」三道门槛兜底；
    单票权重上限收紧到 10%，总仓位 70%，更贴合高精度小样本的风控口径。
    """
    base = SelectionConfig(
        min_fill_prob=0.10,
        min_rr_ratio=1.2,
        max_symbols=8,
        max_weight_per_symbol=0.10,
        max_weight_total=0.70,
    )
    return replace(base, **overrides) if overrides else base


def adaptive_fill_prob_floor(
    rows: Sequence[Mapping[str, Any]],
    *,
    percentile: float = 25.0,
    floor: float = 0.05,
    cap: float = 0.30,
) -> float:
    """按当前批次分布自适应给出 ``fill_prob`` 门槛（迭代标定建议，非强制值）。

    取真实样本 ``fill_prob`` 的 ``percentile`` 分位并夹在 ``[floor, cap]``：
    - 批次整体可成交率高时自动抬高门槛，避免低质量票混入；
    - 批次整体偏低时自动降低，避免标的池被清空（不静默放行——门槛仍显式输出）。
    样本不足或无有效值时返回 ``floor``。
    """
    vals = sorted(
        v for v in (
            _opt_num(_pick(r, "fill_prob", "fill_probability"))
            for r in rows
        ) if v is not None
    )
    if not vals:
        return floor
    idx = min(len(vals) - 1, max(0, int(round((percentile / 100.0) * (len(vals) - 1)))))
    return round(min(cap, max(floor, vals[idx])), 4)


__all__ = [
    "adapt_four_price_rows",
    "adapt_positions",
    "high_precision_selection_config",
    "adaptive_fill_prob_floor",
]
