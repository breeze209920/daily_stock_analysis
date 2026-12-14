# -*- coding: utf-8 -*-
"""P2 信号落地调度器：把桥接 payload 经**明确授权**后落到 Alert Center。

职责与安全边界（最重要，先读这段）
----------------------------------
本模块只做一件事：把 :mod:`global_strategy_bridge` 产出的规则 payload，在调用方
显式授权后，交给 ``AlertService.create_rule`` 建立**提醒规则**。它：

* **绝不下单**：不引用 auto_trader / orders / exit 执行侧，不存在任何交易动作；
* **显式授权门**：``dry_run=True``（默认）只做归一化校验、不落库；只有调用方显式
  传 ``dry_run=False`` 且 ``authorized=True`` 才真正 ``create_rule``；
* **幂等**：以血缘键 ``source|scenario|code|alert_type|参数`` 去重，同一信号不重复建规则；
* **可审计**：每条落地结果带 lineage（来源模块/策略目标日/信号身份）与审计日志；
* **依赖注入**：AlertService 由调用方传入（或一个工厂 callable），本模块不直连 DB、
  不猜项目路径、不启动 worker。

AlertService 契约（已核对真实实现）：``create_rule(payload) -> dict`` 同步落库；
``_normalize_rule_payload(payload, source=...)`` 是纯校验，可用于 dry-run。
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import asdict, dataclass, field
from typing import Any, Callable, Mapping, Optional, Sequence

from src.services.quant.global_strategy import ExitDecision, MonitorSignal
from src.services.quant.global_strategy_bridge import (
    decision_to_rule_payload,
    signal_to_rule_payload,
)

_SOURCE = "global_strategy"  # AlertService source 字段上限 16 字符


@dataclass
class DispatchResult:
    """单条信号落地结果（可审计）。"""

    stock_code: str
    identity: str
    mode: str = ""                  # dry_run / created / duplicate / skipped / error
    alert_type: Optional[str] = None
    rule_id: Optional[int] = None
    lineage: dict[str, Any] = field(default_factory=dict)
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _identity(payload: Mapping[str, Any]) -> str:
    """幂等键：target + alert_type + 归一化参数（确定性排序，忽略 name/cooldown）。"""
    params = payload.get("parameters") or {}
    if not isinstance(params, dict):
        params = {"raw": str(params)}
    canon = "|".join(f"{k}={params[k]}" for k in sorted(params))
    raw = f"{payload.get('target', '')}|{payload.get('alert_type', '')}|{canon}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


class StrategyAlertDispatcher:
    """信号 → Alert Center 规则的安全调度器。

    ``alert_service`` 可为 ``AlertService`` 实例或返回它的 callable（延迟实例化）。
    ``authorized`` 是全局授权门：False 时无论 dry_run 参数如何都只做校验。
    """

    def __init__(
        self,
        alert_service: Any,
        *,
        authorized: bool = False,
        target_date: Optional[str] = None,
        clock: Any = time.time,
    ) -> None:
        self._service_factory: Callable[[], Any] = (
            alert_service if callable(alert_service) else (lambda: alert_service)
        )
        self.authorized = bool(authorized)
        self.target_date = target_date
        self._clock = clock
        self._seen: dict[str, DispatchResult] = {}  # 幂等表（进程内，调用方可持久化）

    def _service(self) -> Any:
        return self._service_factory()

    @staticmethod
    def _severity(value: Any) -> str:
        sev = str(value or "").strip().lower()
        return sev if sev in {"info", "warning", "critical"} else "warning"

    def dispatch_payload(
        self,
        payload: Mapping[str, Any],
        *,
        identity: Optional[str] = None,
        dry_run: bool = True,
        note: str = "",
    ) -> DispatchResult:
        """落地单条 payload。

        - ``dry_run=True`` 或未授权：只走 ``_normalize_rule_payload`` 校验（纯函数，不落库）；
        - 授权且 ``dry_run=False``：走 ``create_rule`` 落库，返回 rule_id；
        - 同幂等键已处理过：返回 ``duplicate``，不重复建规则。
        """
        result = DispatchResult(
            stock_code=str(payload.get("target") or ""),
            identity=identity or _identity(payload),
            alert_type=str(payload.get("alert_type") or "") or None,
        )
        lineage = {
            "source": _SOURCE,
            "target_date": self.target_date,
            "identity": result.identity,
            "note": note,
        }

        if result.identity in self._seen:
            result.mode = "duplicate"
            result.lineage = lineage
            result.detail = "幂等命中：该信号已处理，跳过"
            return result

        # 统一补血缘：source 由调度器掌控，避免 payload 伪造来源
        enriched = dict(payload)
        enriched["source"] = _SOURCE

        service = self._service()
        try:
            if dry_run or not self.authorized:
                normalized = service._normalize_rule_payload(enriched, source=_SOURCE)
                result.mode = "dry_run"
                result.rule_id = None
                result.detail = "校验通过（未落库）: " + str(normalized.get("name") or "")
            else:
                created = service.create_rule(enriched)
                result.mode = "created"
                rid = created.get("id") if isinstance(created, Mapping) else None
                result.rule_id = int(rid) if rid is not None else None
                result.detail = "提醒规则已建立"
            result.lineage = lineage
        except Exception as exc:  # noqa: BLE001 - 落地失败留痕，不中断批处理
            result.mode = "error"
            result.lineage = lineage
            result.detail = f"{type(exc).__name__}: {str(exc)[:200]}"

        self._seen[result.identity] = result
        return result

    def dispatch_signals(
        self,
        signals: Sequence[MonitorSignal],
        *,
        dry_run: bool = True,
    ) -> list[DispatchResult]:
        """批量落地盯盘信号（无对应 alert_type 的信号返回 skipped）。"""
        out: list[DispatchResult] = []
        for s in signals:
            payload = signal_to_rule_payload(s, source=_SOURCE)
            if payload is None:
                out.append(DispatchResult(
                    str(s.stock_code or ""), _signal_identity(s), "skipped",
                    detail=f"场景 {s.scenario} 无对应 alert_type",
                ))
                continue
            out.append(self.dispatch_payload(
                payload,
                identity=_signal_identity(s),
                dry_run=dry_run,
                note=f"scenario={s.scenario};severity={s.severity}",
            ))
        return out

    def dispatch_decisions(
        self,
        decisions: Sequence[ExitDecision],
        *,
        dry_run: bool = True,
    ) -> list[DispatchResult]:
        """批量落地止盈止损决策（hold 返回 skipped）。"""
        out: list[DispatchResult] = []
        for d in decisions:
            payload = decision_to_rule_payload(d, source=_SOURCE)
            identity = f"{d.stock_code}|{d.action}|{d.condition}"
            if payload is None:
                out.append(DispatchResult(
                    str(d.stock_code or ""), identity, "skipped",
                    detail=f"决策 {d.action}/{d.condition} 无需落地提醒",
                ))
                continue
            out.append(self.dispatch_payload(
                payload, identity=identity, dry_run=dry_run,
                note=f"condition={d.condition};action={d.action}",
            ))
        return out

    def audit_log(self) -> list[dict[str, Any]]:
        """导出审计日志（落地结果快照，供复核与回归）。"""
        return [r.to_dict() for r in self._seen.values()]


def _signal_identity(signal: MonitorSignal) -> str:
    return "|".join([
        str(signal.stock_code or ""),
        str(signal.scenario or ""),
        str(signal.direction or ""),
        StrategyAlertDispatcher._severity(signal.severity),
    ])


__all__ = ["StrategyAlertDispatcher", "DispatchResult"]
