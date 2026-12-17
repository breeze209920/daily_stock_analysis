# -*- coding: utf-8 -*-
"""验证→学习 影子提案服务（智能系统 S2，打通 B2）。

职责：从决策信号 outcome 台账拉取**已验证**的前瞻结果，经
:mod:`src.quant_lab.outcome_learning` 纯桥接装配样本、产出影子权重提案，
追加写入**独立**的影子账本 JSONL（默认 ``data/quant_lab/shadow_proposals.jsonl``）。

红线：
- 本服务**从不**写生产权重文件（``strength_weights.json``），也不提供任何 apply 入口；
  影子账本与生产权重物理隔离，删除影子账本即可完全回滚。
- 默认关闭（``SHADOW_LEARNING_ENABLED=true`` 才启动定时任务），符合系统"不静默启动
  新任务"的既有约定。
- 每轮提案都带审计字段（样本数、来源分布、horizon、生成时间），可追溯、可核对。

本服务是**增量**能力：不改动任何现有验证/评分/写入路径。
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

from src.quant_lab.feedback import DEFAULT_LEARNING_RATE
from src.quant_lab.outcome_learning import (
    build_samples_by_horizon,
    propose_shadow,
)
from src.quant_lab.strength import load_weights, state_dir

logger = logging.getLogger(__name__)

ENABLED_ENV = "SHADOW_LEARNING_ENABLED"
INTERVAL_ENV = "SHADOW_LEARNING_INTERVAL_SECONDS"
DEFAULT_INTERVAL_SECONDS = 1800
SHADOW_LEDGER_NAME = "shadow_proposals.jsonl"

# 单轮拉取上限：outcome 台账可能很大，限定单次扫描量避免长时间占库。
DEFAULT_SCAN_LIMIT = 5000


def _default_ledger_path() -> Path:
    configured = (os.getenv("SHADOW_LEARNING_LEDGER") or "").strip()
    if configured:
        path = Path(configured).expanduser()
        return path if path.is_absolute() else Path.cwd() / path
    return state_dir() / SHADOW_LEDGER_NAME


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _field(row: Any, key: str, default: Any = None) -> Any:
    """同时兼容 ORM 行（属性）与映射（测试/注入场景）。"""
    if isinstance(row, Mapping):
        return row.get(key, default)
    return getattr(row, key, default)


class OutcomeLearningService:
    """验证台账 → 影子权重提案的编排服务。"""

    def __init__(
        self,
        *,
        outcome_repo: Optional[Any] = None,
        signal_repo: Optional[Any] = None,
        ledger_path: Optional[Path] = None,
        scores_resolver: Optional[Callable[[Any, Any], Any]] = None,
        learning_rate: float = DEFAULT_LEARNING_RATE,
    ) -> None:
        self.ledger_path = Path(ledger_path) if ledger_path else _default_ledger_path()
        # S4 数据前置：缺省时注入"从信号真实四维分快照读回"的 resolver。
        # 调用方显式传 scores_resolver（含 None 之外的自定义实现）时以其为准；
        # 无快照的旧信号仍由 dimension_scores_for 降级到 composite_proxy。
        if scores_resolver is None:
            from src.quant_lab.outcome_learning import signal_dimensions_resolver

            scores_resolver = signal_dimensions_resolver
        self.scores_resolver = scores_resolver
        self.learning_rate = learning_rate
        if outcome_repo is None or signal_repo is None:
            from src.repositories.decision_signal_outcome_repo import DecisionSignalOutcomeRepository
            from src.repositories.decision_signal_repo import DecisionSignalRepository

            outcome_repo = outcome_repo or DecisionSignalOutcomeRepository()
            signal_repo = signal_repo or DecisionSignalRepository()
        self.outcome_repo = outcome_repo
        self.signal_repo = signal_repo

    @staticmethod
    def is_enabled() -> bool:
        return os.getenv(ENABLED_ENV, "false").strip().lower() in {"1", "true", "yes", "on"}

    def _load_outcomes(self, *, horizon: Optional[str], limit: int) -> List[Any]:
        """分页拉取 completed 且已落库的前瞻 outcome。repo 不可用时返回空列表。"""
        rows: List[Any] = []
        page = 1
        page_size = 100
        while len(rows) < limit:
            try:
                batch, total = self.outcome_repo.list_outcomes(
                    eval_status="completed",
                    horizon=horizon,
                    page=page,
                    page_size=page_size,
                )
            except Exception as exc:  # noqa: BLE001 - 单页失败留痕并终止，不影响已有批次
                logger.warning("[ShadowLearning] outcome 拉取失败 page=%s: %s", page, exc)
                break
            if not batch:
                break
            rows.extend(batch)
            if len(rows) >= total or len(batch) < page_size:
                break
            page += 1
        return rows[:limit]

    def _load_signals(self, outcomes: Sequence[Any]) -> Dict[int, Any]:
        ids = sorted({int(_field(row, "signal_id", 0) or 0) for row in outcomes} - {0})
        signals: Dict[int, Any] = {}
        for signal_id in ids:
            try:
                signal = self.signal_repo.get(signal_id)
            except Exception as exc:  # noqa: BLE001 - 单个 signal 关联失败降级留痕
                logger.debug("[ShadowLearning] signal 关联失败 id=%s: %s", signal_id, exc)
                continue
            if signal is not None:
                signals[signal_id] = signal
        return signals

    def build_report(
        self,
        *,
        horizon: Optional[str] = None,
        limit: int = DEFAULT_SCAN_LIMIT,
    ) -> Dict[str, Any]:
        """跑一轮影子分析并产出报告字典（不写文件）。"""
        outcomes = self._load_outcomes(horizon=horizon, limit=limit)
        signals_by_id = self._load_signals(outcomes)
        grouped, assembly_audit = build_samples_by_horizon(
            outcomes, signals_by_id, scores_resolver=self.scores_resolver
        )
        before = load_weights()
        proposals: Dict[str, Any] = {}
        for hz, samples in sorted(grouped.items()):
            proposals[hz] = propose_shadow(
                samples, before, learning_rate=self.learning_rate
            )
        return {
            "generated_at": _now_iso(),
            "dry_run": True,
            "weights_written": False,
            "horizon_filter": horizon,
            "scan_limit": limit,
            "assembly": assembly_audit,
            "proposals": proposals,
        }

    def append_ledger(self, report: Mapping[str, Any]) -> Path:
        """把一轮报告追加到影子账本（append-only，物理隔离于生产权重）。"""
        path = self.ledger_path
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(report, ensure_ascii=False, default=str) + "\n")
        return path

    def run_once(
        self,
        *,
        horizon: Optional[str] = None,
        limit: int = DEFAULT_SCAN_LIMIT,
        persist: bool = True,
    ) -> Dict[str, Any]:
        """执行一轮影子学习；默认写影子账本，绝不改生产权重。"""
        report = self.build_report(horizon=horizon, limit=limit)
        if persist:
            report["ledger_path"] = str(self.append_ledger(report))
        return report

    def start_background_scheduler(
        self, interval_seconds: Optional[int] = None
    ) -> Optional[threading.Thread]:
        """后台守护线程：按固定间隔跑影子学习。默认不会被调用（见 is_enabled）。"""
        interval = interval_seconds or int(os.getenv(INTERVAL_ENV, str(DEFAULT_INTERVAL_SECONDS)))

        def _loop() -> None:
            while True:
                try:
                    report = self.run_once()
                    changed = [
                        hz for hz, payload in (report.get("proposals") or {}).items()
                        if (payload.get("proposal") or {}).get("changed")
                    ]
                    if changed:
                        logger.info("[ShadowLearning] 影子提案已生成 horizons=%s", changed)
                    else:
                        logger.debug("[ShadowLearning] 本轮无可提案变更（样本不足或证据持平）")
                except KeyboardInterrupt:
                    return
                except Exception as exc:  # noqa: BLE001 - 单轮异常不终止线程
                    logger.exception("[ShadowLearning] 影子学习任务异常: %s", exc)
                time.sleep(interval)

        thread = threading.Thread(target=_loop, daemon=True, name="shadow-learning")
        thread.start()
        logger.info("[ShadowLearning] 影子学习调度已启动（间隔 %ds，仅写影子账本）", interval)
        return thread


__all__ = ["OutcomeLearningService", "SHADOW_LEDGER_NAME"]
