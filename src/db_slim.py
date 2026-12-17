# -*- coding: utf-8 -*-
"""stock_analysis.db 轻量化的纯函数裁剪契约（零 I/O，可单测）。

设计红线（与方案文档一致）：
- 只裁"可由其他数据源重建或已有独立接口提供"的衍生明细，保留所有业务判定/展示字段；
- 裁剪语义对消费方透明：删掉的 ``kronos_prediction.historical_data`` 是模型输入的历史
  K 线，已完整存于 ``stock_daily``；``news_retrieval_content`` 仅在与其同表
  ``news_content`` 完全相等时删除（纯重复存储）；
- 纯函数：不读库、不写文件、不碰生产权重、不加 API 路由；
- 幂等：已裁剪内容再次调用返回 ``changed=False``，不重复改写。
"""
from __future__ import annotations

import json
from typing import Any, Dict, Mapping, Optional, Tuple

SLIM_MARKER = "_slim"
SLIM_VERSION = 1
# 从 kronos_prediction 中移除的、可由 stock_daily 重建的历史 K 线明细键
REDUNDANT_KRONOS_KEYS = ("historical_data",)
# 当与其同表字段完全相等时可安全删除的重复键
DEDUP_NEWS_KEYS = ("news_retrieval_content",)
NEWS_SOURCE_KEY = "news_content"


def _loads(value: Any) -> Optional[Dict[str, Any]]:
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, str):
        try:
            data = json.loads(value)
        except (TypeError, ValueError):
            return None
        return dict(data) if isinstance(data, dict) else None
    return None


def _dumps(obj: Mapping[str, Any]) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _mark_slim(obj: Dict[str, Any]) -> None:
    marker = obj.get(SLIM_MARKER)
    if isinstance(marker, Mapping) and marker.get("version") == SLIM_VERSION:
        return
    obj[SLIM_MARKER] = {"version": SLIM_VERSION, "policy": "weekly-slim-2026-12-17"}


def _slim_kronos(kp: Any) -> Tuple[Any, int]:
    """裁剪 kronos_prediction 里可重建的历史 K 线；返回 (新值, 删除字节数)。"""
    if not isinstance(kp, dict):
        return kp, 0
    removed = 0
    out = dict(kp)
    for key in REDUNDANT_KRONOS_KEYS:
        if key in out:
            removed += len(_dumps(out[key]))
            out.pop(key)
    return out, removed


def slim_context_snapshot(value: Any) -> Dict[str, Any]:
    """裁剪 analysis_history.context_snapshot。

    返回 ``{"payload": str, "changed": bool, "removed_bytes": int, "ok": bool, "reason": str}``。
    ``payload`` 始终是合法 JSON 字符串；``ok=False`` 时 changed=False、payload 为原文。
    """
    data = _loads(value)
    if data is None:
        return {"payload": value if isinstance(value, str) else "{}", "changed": False,
                "removed_bytes": 0, "ok": False, "reason": "invalid_json"}
    original = _dumps(data)
    before = original
    result = dict(data)
    removed = 0

    ec = result.get("enhanced_context")
    if isinstance(ec, dict):
        new_ec = dict(ec)
        kp = new_ec.get("kronos_prediction")
        if kp is not None:
            new_kp, r = _slim_kronos(kp)
            removed += r
            new_ec["kronos_prediction"] = new_kp
        result["enhanced_context"] = new_ec

    # 重复新闻字段：仅当与 news_content 完全相等时删除（顶层或 enhanced_context 内）
    source = result.get(NEWS_SOURCE_KEY)
    if source is not None:
        for key in DEDUP_NEWS_KEYS:
            if key in result and result[key] == source:
                removed += len(_dumps(result[key]))
                result.pop(key)

    was_slim = isinstance(data.get(SLIM_MARKER), Mapping) and data[SLIM_MARKER].get("version") == SLIM_VERSION
    changed = removed > 0 or not was_slim
    if changed:
        _mark_slim(result)
    payload = _dumps(result)
    return {"payload": payload, "changed": changed, "removed_bytes": removed,
            "ok": True, "reason": "slim" if changed else "already_slim",
            "before_bytes": len(before), "after_bytes": len(payload)}


def slim_pool_payload(value: Any) -> Dict[str, Any]:
    """裁剪 pool_analysis.payload：仅裁剪 details.context_snapshot 内的衍生明细。

    meta/summary/strategy/comprehensive_analysis/details 其余键全部保留——
    pool API 把整份 payload 原样返回给前端，任何字段缺失都会破坏展示。
    """
    data = _loads(value)
    if data is None:
        return {"payload": value if isinstance(value, str) else "{}", "changed": False,
                "removed_bytes": 0, "ok": False, "reason": "invalid_json"}
    before = _dumps(data)
    result = dict(data)
    removed = 0
    details = result.get("details")
    if isinstance(details, dict):
        new_details = dict(details)
        ctx = new_details.get("context_snapshot")
        if ctx is not None:
            slim = slim_context_snapshot(ctx)
            if slim["ok"] and slim["changed"]:
                removed += slim["removed_bytes"]
                new_details["context_snapshot"] = _loads(slim["payload"])
        result["details"] = new_details
    was_slim = isinstance(data.get(SLIM_MARKER), Mapping) and data[SLIM_MARKER].get("version") == SLIM_VERSION
    changed = removed > 0 or not was_slim
    if changed:
        _mark_slim(result)
    payload = _dumps(result)
    return {"payload": payload, "changed": changed, "removed_bytes": removed,
            "ok": True, "reason": "slim" if changed else "already_slim",
            "before_bytes": len(before), "after_bytes": len(payload)}


def verify_no_core_loss(original: Any, slimmed: Any, *, table: str) -> Dict[str, Any]:
    """校验裁剪后核心字段未丢失（比对白名单路径）。返回 {"ok", "missing"}。"""
    orig = _loads(original)
    new = _loads(slimmed)
    if orig is None or new is None:
        return {"ok": False, "missing": ["unparseable_json"]}

    missing: list[str] = []

    def check(mapping: Mapping[str, Any], keys: Tuple[str, ...], prefix: str) -> None:
        for k in keys:
            if k not in mapping:
                missing.append(f"{prefix}{k}")

    if table == "analysis_history":
        check(orig, ("enhanced_context",), "")
        check(new, ("enhanced_context",), "")
        o_ec = orig.get("enhanced_context") or {}
        n_ec = new.get("enhanced_context") or {}
        core = ("today", "yesterday", "realtime", "chip", "trend_analysis", "technical",
                "fundamental_context", "comprehensive_analysis")
        if isinstance(o_ec, dict) and isinstance(n_ec, dict):
            check(n_ec, tuple(k for k in core if k in o_ec), "enhanced_context.")
        o_kp = o_ec.get("kronos_prediction") if isinstance(o_ec, dict) else None
        n_kp = n_ec.get("kronos_prediction") if isinstance(n_ec, dict) else None
        if isinstance(o_kp, dict) and isinstance(n_kp, dict):
            kp_core = ("summary", "quality", "scenario", "engine_signal", "predicted_data",
                       "data_freshness", "as_of_date", "next_trading_date")
            check(n_kp, tuple(k for k in kp_core if k in o_kp), "enhanced_context.kronos_prediction.")
    elif table == "pool_analysis":
        check(new, ("meta", "summary", "strategy", "comprehensive_analysis", "details"), "")
        o_det = orig.get("details") or {}
        n_det = new.get("details") or {}
        if isinstance(o_det, dict) and isinstance(n_det, dict):
            check(n_det, tuple(k for k in o_det if k != "context_snapshot"), "details.")
    else:
        return {"ok": False, "missing": [f"unknown_table:{table}"]}
    return {"ok": not missing, "missing": missing}


__all__ = [
    "SLIM_MARKER", "SLIM_VERSION", "REDUNDANT_KRONOS_KEYS", "DEDUP_NEWS_KEYS",
    "slim_context_snapshot", "slim_pool_payload", "verify_no_core_loss",
]
