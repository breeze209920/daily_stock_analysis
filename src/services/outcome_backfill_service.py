# -*- coding: utf-8 -*-
"""Outcome 前瞻回填的**安全编排层**（S4 数据前置，补齐 S2/S3 的证据来源）。

背景：配置库 ``decision_signals`` 已有上万条，但 ``decision_signal_outcomes`` 为 0，
导致 S2 影子学习、S3 A/B 对照全部空转（无真实前瞻结果）。本服务让运营侧能
**先预览、再显式授权**地执行回填。

设计红线：
- **默认 dry-run**：:meth:`preview` 只读不写；:meth:`apply` 必须同时
  ``confirm=True`` 且 ``dry_run=False`` 才会调用唯一的写入口 ``run_outcomes``。
- **不重复造写入逻辑**：本模块自身不 import/调用 ``upsert_outcome``，写入全部委托给
  :class:`DecisionSignalOutcomeService.run_outcomes`（同一引擎版本、同一口径）。
- **可审计**：返回统计与审计字段（dry_run / confirmed / 委托写入口名），可留痕回溯。
- **可回滚边界**：回填只写 outcome 台账，不改决策信号、不改评分、不碰权重文件。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from src.services.decision_signal_outcome_service import (
    DECISION_SIGNAL_OUTCOME_ENGINE_VERSION,
    DEFAULT_STATS_STATUSES,
    DecisionSignalOutcomeService,
)
from src.services.decision_signal_service import (
    SIGNAL_STATUSES,
    SOURCE_TYPES,
    DecisionSignalService,
)

logger = logging.getLogger(__name__)

WRITE_ENTRYPOINT = "DecisionSignalOutcomeService.run_outcomes"


class OutcomeBackfillService:
    """Outcome 回填的安全门面：预览只读、写入需双重显式确认。"""

    def __init__(self, outcome_service: Optional[Any] = None) -> None:
        self.outcome_service = outcome_service or DecisionSignalOutcomeService()

    @staticmethod
    def is_dry_run(*, confirm: bool, dry_run: bool) -> bool:
        """真实写入的充要条件：confirm=True 且 dry_run=False；其余一律 dry-run。"""
        return not (bool(confirm) and not bool(dry_run))

    def preview(
        self,
        *,
        signal_id: Optional[int] = None,
        horizons: Optional[List[str]] = None,
        market: Optional[str] = None,
        stock_code: Optional[str] = None,
        action: Optional[str] = None,
        source_type: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 500,
    ) -> Dict[str, Any]:
        """只读预览：有多少 signal×horizon 将被回填；绝不写库。

        复用 outcome 服务自身的候选枚举与可操作性判定，口径与真实回填一致。
        """
        svc = self.outcome_service
        signal_id_norm = svc._optional_positive_int(signal_id, "signal_id")
        market_norm = DecisionSignalService._normalize_optional_market(market)
        action_norm = DecisionSignalService._normalize_optional_action(action)
        source_type_norm = svc._normalize_optional_enum(source_type, SOURCE_TYPES, "source_type")
        status_norm = svc._normalize_optional_enum(status, SIGNAL_STATUSES, "status")
        stock_codes_norm = DecisionSignalService._stock_filter_codes(stock_code, market=market_norm)
        horizons_norm = svc._normalize_horizons(horizons)
        safe_limit = max(1, min(int(limit), 500))

        statuses = [status_norm] if status_norm else None
        if signal_id_norm is None and statuses is None:
            statuses = list(DEFAULT_STATS_STATUSES)

        if signal_id_norm is not None:
            signals = [svc._require_existing_signal(signal_id_norm)]
        else:
            # 与 force=False 的 run_outcomes 同口径：只枚举 actionable 候选（只读）。
            signals = svc._list_actionable_candidate_signals(
                stock_codes=stock_codes_norm,
                market=market_norm,
                action=action_norm,
                source_type=source_type_norm,
                statuses=statuses,
                requested_horizons=horizons_norm,
                limit=safe_limit,
            )

        by_horizon: Dict[str, int] = {}
        sample: List[Dict[str, Any]] = []
        for signal in signals:
            for horizon in svc._horizons_for_signal(signal, horizons_norm):
                by_horizon[horizon] = by_horizon.get(horizon, 0) + 1
                if len(sample) < 5:
                    sample.append(
                        {
                            "signal_id": int(signal.id),
                            "stock_code": str(signal.stock_code),
                            "horizon": horizon,
                        }
                    )

        total = sum(by_horizon.values())
        return {
            "dry_run": True,
            "writes_performed": False,
            "write_entrypoint": WRITE_ENTRYPOINT,
            "engine_version": DECISION_SIGNAL_OUTCOME_ENGINE_VERSION,
            "candidate_signals": len(signals),
            "evaluations_planned": total,
            "by_horizon": by_horizon,
            "sample": sample,
            "note": "预览只读；真实回填需 apply(confirm=True, dry_run=False)",
        }

    def apply(
        self,
        *,
        confirm: bool = False,
        dry_run: bool = True,
        force: bool = False,
        signal_id: Optional[int] = None,
        horizons: Optional[List[str]] = None,
        market: Optional[str] = None,
        stock_code: Optional[str] = None,
        action: Optional[str] = None,
        source_type: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 500,
    ) -> Dict[str, Any]:
        """执行回填。默认 dry-run；仅 confirm=True 且 dry_run=False 才写库。"""
        if self.is_dry_run(confirm=confirm, dry_run=dry_run):
            report = self.preview(
                signal_id=signal_id,
                horizons=horizons,
                market=market,
                stock_code=stock_code,
                action=action,
                source_type=source_type,
                status=status,
                limit=limit,
            )
            report.update(
                {
                    "confirmed": bool(confirm),
                    "requested_dry_run": bool(dry_run),
                    "reason": "未同时满足 confirm=True 且 dry_run=False，已降级为只读预览",
                }
            )
            return report

        logger.warning(
            "[OutcomeBackfill] 显式授权回填：confirm=True dry_run=False limit=%s engine=%s",
            limit,
            DECISION_SIGNAL_OUTCOME_ENGINE_VERSION,
        )
        result = self.outcome_service.run_outcomes(
            signal_id=signal_id,
            horizons=horizons,
            force=force,
            market=market,
            stock_code=stock_code,
            action=action,
            source_type=source_type,
            status=status,
            limit=limit,
        )
        result.update(
            {
                "dry_run": False,
                "writes_performed": True,
                "confirmed": True,
                "write_entrypoint": WRITE_ENTRYPOINT,
            }
        )
        return result


__all__ = ["OutcomeBackfillService", "WRITE_ENTRYPOINT"]
