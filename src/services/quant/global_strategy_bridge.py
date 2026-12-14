# -*- coding: utf-8 -*-
"""P1 信号触达桥接 + 去重冷却 + 迭代复盘闭环。

职责边界（严格遵守仓库「复用现有、不新增平行实现」硬规则）
--------------------------------------------------------
本模块**不自己发通知**：只把 P0 产出的 ``MonitorSignal`` / ``ExitDecision``
翻译成 Alert Center 能接受的规则 payload（alert_type / parameters / severity /
target_scope 全部对齐 ``AlertService._normalize_rule_payload``），真正的规则落库、
触发判定、冷却与推送仍由 ``AlertService.create_rule`` + ``AlertWorker`` 负责。
调用方拿到 payload 后显式决定「建规则」还是「dry-run」，决策权不在此模块。

三块能力
--------
1. :func:`signal_to_rule_payload` —— 盯盘信号 → 合法 Alert 规则 payload；
   :func:`decision_to_rule_payload` —— 止盈止损决策 → 同类 payload（一次性价格穿越）。
2. :class:`SignalDeduplicator` —— 同标的/同场景/同方向的信号在冷却窗口内只发一次，
   抑制盯盘循环高频重复触发（误报轰炸控制）；severity 升级可穿透冷却。
3. :func:`build_iteration_review` —— 迭代复盘：把信号与事后结果对齐，统计触达率、
   命中/误报、动作分布、校验错误，输出可直接用于阈值标定的度量（不臆造结果：
   事后结果由调用方回填 ``outcomes``）。
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Mapping, Optional, Sequence

from src.services.quant.global_strategy import (
    ExitDecision,
    MonitorSignal,
    PipelineResult,
    _as_bool,
    _opt_num,
)

# 与 alert_service 常量一致（此处只声明用到的子集，避免跨模块循环导入）
_VALID_SEVERITIES = frozenset({"info", "warning", "critical"})
_VALID_SCOPES = frozenset({
    "single_symbol", "watchlist", "portfolio_holdings", "portfolio_account", "market",
})
# 盯盘场景 → Alert Center alert_type（均为 single_symbol 支持的个股口径）
_SCENARIO_TO_ALERT_TYPE = {
    "price_move": "price_change_percent",  # LEGACY_RUNTIME_ALERT_TYPES
    "volume_spike": "volume_spike",        # LEGACY_RUNTIME_ALERT_TYPES
    "trend_pivot": "ma_price_cross",       # TECHNICAL_ALERT_TYPES（MA 价 crossing）
    "band_break": "price_cross",           # LEGACY_RUNTIME_ALERT_TYPES（固定价位穿越）
}
_SEVERITY_RANK = {"info": 0, "warning": 1, "critical": 2}


def _severity(value: Any, default: str = "warning") -> str:
    sev = str(value or "").strip().lower()
    return sev if sev in _VALID_SEVERITIES else default


def _rule_base(
    code: str,
    alert_type: str,
    parameters: dict[str, Any],
    severity: str,
    *,
    name: str,
    source: str,
    cooldown_policy: Optional[Mapping[str, Any]] = None,
) -> dict[str, Any]:
    """构造与 AlertService 规则 payload 同构的字典（不含 DB 字段）。"""
    payload: dict[str, Any] = {
        "name": name[:64],
        "target_scope": "single_symbol",
        "target": code,
        "alert_type": alert_type,
        "parameters": parameters,
        "severity": severity,
        "enabled": True,
        "source": source[:16],
    }
    if cooldown_policy is not None:
        payload["cooldown_policy"] = dict(cooldown_policy)
    return payload


def signal_to_rule_payload(
    signal: MonitorSignal,
    *,
    source: str = "global_strategy",
    cooldown_policy: Optional[Mapping[str, Any]] = None,
) -> Optional[dict[str, Any]]:
    """盯盘信号 → Alert 规则 payload；无对应 alert_type 时返回 None（不硬塞）。

    - ``price_move``  → ``price_change_percent``（direction up/down, change_pct）
    - ``volume_spike``→ ``volume_spike``（multiplier）
    - ``trend_pivot`` → ``ma_price_cross``（direction above/below, window）
    - ``band_break``  → ``price_cross``（direction above/below, price）
    参数名与 ``AlertService._normalize_parameters`` 完全对齐，可直接喂 ``create_rule``。
    """
    code = str(signal.stock_code or "").strip()
    if not code:
        return None
    alert_type = _SCENARIO_TO_ALERT_TYPE.get(signal.scenario)
    if not alert_type:
        return None

    sev = _severity(signal.severity)
    observed = _opt_num(signal.observed)
    threshold = _opt_num(signal.threshold)

    if alert_type == "price_change_percent":
        parameters = {
            "direction": "up" if signal.direction == "up" else "down",
            "change_pct": round(abs(observed or 0.0), 4),
        }
    elif alert_type == "volume_spike":
        parameters = {"multiplier": round(max(observed or 0.0, 0.01), 4)}
    elif alert_type == "ma_price_cross":
        parameters = {
            "direction": "above" if signal.direction == "up" else "below",
            "window": 20,
        }
    else:  # price_cross
        parameters = {
            "direction": "above" if signal.direction == "up" else "below",
            "price": round(threshold or 0.0, 4),
        }

    return _rule_base(
        code, alert_type, parameters, sev,
        name=f"GS·{signal.scenario}·{code}", source=source, cooldown_policy=cooldown_policy,
    )


def decision_to_rule_payload(
    decision: ExitDecision,
    *,
    source: str = "global_strategy",
    cooldown_policy: Optional[Mapping[str, Any]] = None,
) -> Optional[dict[str, Any]]:
    """止盈止损决策 → Alert 规则 payload（仅触发动作：reduce/exit）。

    ``hold`` 不产生提醒（避免无用推送）。触发时用 ``price_cross`` 表达「现价穿越
    动态止损/止盈线」，方向由动作推断：止损向下、止盈向上。
    """
    code = str(decision.stock_code or "").strip()
    if not code or decision.action not in {"reduce", "exit"}:
        return None
    triggered_stop = decision.condition in {
        "stop_loss", "chandelier", "break_low", "trailing", "trailing_stop",
    }
    ref_price = decision.dynamic_stop if triggered_stop else decision.dynamic_target
    if ref_price is None:
        return None
    return _rule_base(
        code,
        "price_cross",
        {
            "direction": "below" if triggered_stop else "above",
            "price": round(float(ref_price), 4),
        },
        "critical" if decision.action == "exit" else "warning",
        name=f"GS·{decision.condition}·{code}",
        source=source,
        cooldown_policy=cooldown_policy,
    )


@dataclass
class DedupDecision:
    """去重判定结果：accepted=应触达；reason=抑制原因。"""

    accepted: bool
    reason: str = ""


class SignalDeduplicator:
    """信号去重与冷却：同一 key 在窗口内只放行一次；severity 升级可穿透。

    key 默认由 ``(stock_code, scenario, direction)`` 组成——同标的同场景同方向的
    重复信号被抑制，但「价格异动 warning → critical」因 severity 升级放行，
    保证分级提醒的及时性，同时压住高频抖动带来的误报轰炸。
    """

    def __init__(self, cooldown_seconds: float = 300.0, *, clock: Any = time.monotonic) -> None:
        self.cooldown_seconds = max(0.0, float(cooldown_seconds))
        self._clock = clock
        self._last: dict[tuple[str, str, str, str], tuple[float, str]] = {}

    @staticmethod
    def make_key(signal: MonitorSignal) -> tuple[str, str, str, str]:
        return (
            str(signal.stock_code or "").strip(),
            str(signal.scenario or ""),
            str(signal.direction or ""),
            _severity(signal.severity),
        )

    def check(self, signal: MonitorSignal, *, now: Optional[float] = None) -> DedupDecision:
        code = str(signal.stock_code or "").strip()
        if not code:
            return DedupDecision(False, "empty_stock_code")
        now_v = self._clock() if now is None else now
        sev = _severity(signal.severity)
        base = self.make_key(signal)[:3]

        # 同 key 的更高 severity 记录：用于升级穿透判定
        prev_same = None
        prev_highest = None
        for key, (ts, prev_sev) in self._last.items():
            if key[:3] != base:
                continue
            if key[3] == sev:
                prev_same = (key, ts, prev_sev)
            if prev_highest is None or _SEVERITY_RANK.get(prev_sev, 0) > _SEVERITY_RANK.get(prev_highest[2], 0):
                prev_highest = (key, ts, prev_sev)

        if prev_same is not None:
            elapsed = now_v - prev_same[1]
            if elapsed < self.cooldown_seconds:
                # severity 升级穿透：此前最高级别低于当前
                if prev_highest is not None and _SEVERITY_RANK.get(sev, 0) > _SEVERITY_RANK.get(prev_highest[2], 0):
                    self._last[self.make_key(signal)] = (now_v, sev)
                    return DedupDecision(True, "severity_escalation")
                return DedupDecision(False, f"cooldown({elapsed:.1f}s<{self.cooldown_seconds:.0f}s)")

        self._last[self.make_key(signal)] = (now_v, sev)
        return DedupDecision(True, "")

    def filter(
        self, signals: Sequence[MonitorSignal], *, now: Optional[float] = None
    ) -> tuple[list[MonitorSignal], list[tuple[MonitorSignal, str]]]:
        """批量去重：返回 (放行列表, [(被抑制信号, 原因)])。"""
        accepted: list[MonitorSignal] = []
        suppressed: list[tuple[MonitorSignal, str]] = []
        for s in signals:
            d = self.check(s, now=now)
            (accepted if d.accepted else suppressed).append(
                s if d.accepted else (s, d.reason)  # type: ignore[arg-type]
            )
        return accepted, suppressed

    def reset(self) -> None:
        self._last.clear()


def build_iteration_review(
    pipeline: PipelineResult,
    *,
    outcomes: Optional[Mapping[str, Mapping[str, Any]]] = None,
    dedup_suppressed: int = 0,
) -> dict[str, Any]:
    """迭代复盘：闭环度量 + 事后结果对齐（可解释、可审计、可标定）。

    ``outcomes`` 为 ``stock_code → {"hit": bool, "scenario": str, "note": str}``，
    由调用方在 T+1 结果回填。未提供时不臆造命中率，只输出流程度量并把
    ``outcome_backfilled=False`` 显式标出。
    """
    outcomes = outcomes or {}
    signals = pipeline.monitor_signals
    by_sev = {
        sev: sum(1 for s in signals if s.severity == sev)
        for sev in ("info", "warning", "critical")
    }
    by_scenario: dict[str, int] = {}
    for s in signals:
        by_scenario[s.scenario] = by_scenario.get(s.scenario, 0) + 1

    hits = sum(1 for o in outcomes.values() if _as_bool(o.get("hit")))
    misses = sum(1 for o in outcomes.values() if not _as_bool(o.get("hit")))

    review: dict[str, Any] = {
        "pipeline_status": pipeline.status,
        "selection": {
            "evaluated": pipeline.selection.evaluated,
            "selected": len(pipeline.selection.pool),
            "rejected_by_gate": dict(pipeline.selection.rejected_by_gate),
        },
        "signals": {
            "total": len(signals),
            "by_severity": by_sev,
            "by_scenario": by_scenario,
            "dedup_suppressed": dedup_suppressed,
            "suppression_rate": round(
                dedup_suppressed / max(1, len(signals) + dedup_suppressed), 4
            ),
        },
        "exits": {
            "total": len(pipeline.exit_decisions),
            "by_action": {
                act: sum(1 for d in pipeline.exit_decisions if d.action == act)
                for act in ("hold", "reduce", "exit")
            },
            "manual_override": sum(1 for d in pipeline.exit_decisions if d.manual_override),
        },
        "validation": {
            "errors": sum(1 for v in pipeline.validation if v.severity == "error"),
            "warnings": sum(1 for v in pipeline.validation if v.severity == "warning"),
        },
        "outcome_backfilled": bool(outcomes),
        "outcome": {
            "samples": len(outcomes),
            "hits": hits,
            "misses": misses,
            "hit_rate": round(hits / len(outcomes), 4) if outcomes else None,
        },
    }

    # 标定建议：只基于已回填结果给出方向，不自动改阈值（参数调整权在调用方）
    suggestions: list[str] = []
    if outcomes:
        hr = hits / len(outcomes)
        if hr < 0.4:
            suggestions.append("信号命中率偏低：建议收紧盯盘阈值或提高 min_rr_ratio")
        if dedup_suppressed > len(signals):
            suggestions.append("去重抑制量偏高：可能冷却窗口过长，建议缩短 cooldown_seconds")
        if review["exits"]["by_action"]["exit"] > 0 and hr < 0.5:
            suggestions.append("止损触发多且命中低：建议复核 chandelier_stop_pct 与预测低位口径")
    else:
        suggestions.append("尚未回填 T+1 结果：本次仅流程度量，命中/误报待复盘")
    review["calibration_suggestions"] = suggestions
    return review


__all__ = [
    "signal_to_rule_payload",
    "decision_to_rule_payload",
    "SignalDeduplicator",
    "DedupDecision",
    "build_iteration_review",
]
