# -*- coding: utf-8 -*-
"""影子权重 A/B 对照服务（智能系统 S3，有界回流）。

把 S2 影子账本里的提案经 :mod:`src.quant_lab.weight_gate` 判定，只有 ``admit``
的提案才进入 A/B 对照：用**生产权重**与**影子权重**在同一批维度分样本上分别算
composite 分数，记录差值到独立 A/B 账本，供人工观察与灰度决策。

设计红线（与 S2 一脉相承）：
- **默认关闭**：``SHADOW_AB_ENABLED=true`` 才由调度器调用；手动 ``run_once`` 不改开关语义。
- **只对照、不生效**：本服务**从不**调用 ``save_weights``、**从不**改生产权重文件；
  ``after`` 权重只用于计算对照分数。生产评分链路（predictor/composite 默认入参）零改动。
- **一键回滚**：关闭开关即停止；A/B 账本是独立 append-only 文件，删除即彻底回滚；
  生产权重从未被写，无需回滚。
- **门槛先行**：纯综合代理证据（当前台账形态）被 gate 拒绝，天然不会进对照。
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence

from src.quant_lab.strength import composite, load_weights, state_dir
from src.quant_lab.weight_gate import GateDecision, evaluate_gate

logger = logging.getLogger(__name__)

ENABLED_ENV = "SHADOW_AB_ENABLED"
INTERVAL_ENV = "SHADOW_AB_INTERVAL_SECONDS"
LEDGER_ENV = "SHADOW_AB_LEDGER"
DEFAULT_INTERVAL_SECONDS = 3600
AB_LEDGER_NAME = "shadow_ab_comparison.jsonl"

GateEvaluator = Callable[[Mapping[str, Any]], GateDecision]
DimensionsProvider = Callable[[], Sequence[Mapping[str, Any]]]


def _default_ledger_path() -> Path:
    configured = (os.getenv(LEDGER_ENV) or "").strip()
    if configured:
        path = Path(configured).expanduser()
        return path if path.is_absolute() else Path.cwd() / path
    return state_dir() / AB_LEDGER_NAME


def _empty_dimensions_provider() -> List[Mapping[str, Any]]:
    """默认不提供对照样本——需显式注入真实维度分样本，避免臆造数据。"""
    return []


class ShadowABService:
    """影子权重 A/B 对照服务（只读生产权重、只写独立对照账本）。"""

    def __init__(
        self,
        *,
        shadow_ledger_path: Optional[Path] = None,
        ab_ledger_path: Optional[Path] = None,
        gate_config: Optional[Mapping[str, Any]] = None,
        dimensions_provider: Optional[DimensionsProvider] = None,
        gate_evaluator: Optional[GateEvaluator] = None,
    ) -> None:
        self.shadow_ledger_path = (
            Path(shadow_ledger_path) if shadow_ledger_path else state_dir() / "shadow_proposals.jsonl"
        )
        self.ab_ledger_path = Path(ab_ledger_path) if ab_ledger_path else _default_ledger_path()
        self.gate_config = dict(gate_config) if gate_config else None
        self.dimensions_provider = dimensions_provider or _empty_dimensions_provider
        self.gate_evaluator = gate_evaluator or (
            lambda payload: evaluate_gate(payload, self.gate_config)
        )

    @staticmethod
    def is_enabled() -> bool:
        return os.getenv(ENABLED_ENV, "false").strip().lower() in {"1", "true", "yes", "on"}

    def _read_shadow_ledger(self) -> List[Dict[str, Any]]:
        """读取 S2 影子账本（JSONL）；文件不存在或坏行按空/跳过处理。"""
        path = self.shadow_ledger_path
        if not path.is_file():
            return []
        records: List[Dict[str, Any]] = []
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                item = json.loads(line)
            except (ValueError, TypeError):  # noqa: BLE001 - 坏行降级跳过
                continue
            if isinstance(item, dict):
                records.append(item)
        return records

    @staticmethod
    def _compare(
        dimension_samples: Sequence[Mapping[str, Any]],
        production_weights: Mapping[str, float],
        shadow_weights: Mapping[str, float],
    ) -> Dict[str, Any]:
        """同一样本分别用生产/影子权重算 composite 分数，记录差值（不改任何权重文件）。"""
        deltas: List[float] = []
        for sample in dimension_samples:
            dims = sample.get("dimensions") if isinstance(sample, Mapping) else None
            if not isinstance(dims, Mapping):
                continue
            base = composite(dict(dims), dict(production_weights))["score"]
            shadow = composite(dict(dims), dict(shadow_weights))["score"]
            deltas.append(round(float(shadow) - float(base), 4))
        if not deltas:
            return {"samples": 0, "mean_delta": None, "max_abs_delta": None}
        return {
            "samples": len(deltas),
            "mean_delta": round(sum(deltas) / len(deltas), 4),
            "max_abs_delta": round(max(abs(d) for d in deltas), 4),
            "deltas": deltas,
        }

    def build_report(self) -> Dict[str, Any]:
        """跑一轮 A/B 判定与对照（不写文件、不改生产权重）。"""
        records = self._read_shadow_ledger()
        samples = list(self.dimensions_provider() or [])
        production = load_weights()
        evaluated = 0
        admitted: List[Dict[str, Any]] = []
        rejected_details: List[Dict[str, Any]] = []

        for record in records:
            for horizon, payload in (record.get("proposals") or {}).items():
                if not isinstance(payload, Mapping):
                    continue
                evaluated += 1
                decision = self.gate_evaluator(payload)
                if not decision.admit:
                    # 被拒提案也留痕：门槛判定结论（含逐条 reasons/metrics）写入账本，
                    # 供 S4 决策链解释"为何不进灰度"，做到有因有据、可回溯。
                    rejected_details.append(
                        {
                            "source_generated_at": record.get("generated_at"),
                            "horizon": horizon,
                            "gate": decision.to_dict(),
                        }
                    )
                    continue
                after = (payload.get("proposal") or {}).get("after")
                if not isinstance(after, Mapping):
                    rejected_details.append(
                        {
                            "source_generated_at": record.get("generated_at"),
                            "horizon": horizon,
                            "gate": decision.to_dict(),
                            "reason": "shadow proposal missing after-weights",
                        }
                    )
                    continue
                admitted.append(
                    {
                        "source_generated_at": record.get("generated_at"),
                        "horizon": horizon,
                        "gate": decision.to_dict(),
                        "comparison": self._compare(samples, production, after),
                        "shadow_weights": dict(after),
                        "production_weights": dict(production),
                        "production_weights_untouched": True,
                    }
                )

        return {
            "dry_run": True,
            "weights_written": False,
            "production_weights_untouched": True,
            "shadow_records_seen": len(records),
            "proposals_evaluated": evaluated,
            "proposals_admitted": len(admitted),
            "proposals_rejected": len(rejected_details),
            "comparison_samples": len(samples),
            "admitted": admitted,
            "rejected_details": rejected_details,
        }

    def append_ledger(self, report: Mapping[str, Any]) -> Path:
        path = self.ab_ledger_path
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(report, ensure_ascii=False, default=str) + "\n")
        return path

    def run_once(self, *, persist: bool = True) -> Dict[str, Any]:
        report = self.build_report()
        if persist:
            report["ledger_path"] = str(self.append_ledger(report))
        return report

    def start_background_scheduler(
        self, interval_seconds: Optional[int] = None
    ) -> Optional[threading.Thread]:
        """后台守护线程：默认不会被调用（见 is_enabled）。"""
        interval = interval_seconds or int(os.getenv(INTERVAL_ENV, str(DEFAULT_INTERVAL_SECONDS)))

        def _loop() -> None:
            while True:
                try:
                    report = self.run_once()
                    if report["proposals_admitted"]:
                        logger.info(
                            "[ShadowAB] A/B 对照已记录 admitted=%s（仅对照，未改生产权重）",
                            report["proposals_admitted"],
                        )
                    else:
                        logger.debug("[ShadowAB] 本轮无提案通过门槛（纯代理证据被拒属预期）")
                except KeyboardInterrupt:
                    return
                except Exception as exc:  # noqa: BLE001 - 单轮异常不终止线程
                    logger.exception("[ShadowAB] A/B 对照任务异常: %s", exc)
                time.sleep(interval)

        thread = threading.Thread(target=_loop, daemon=True, name="shadow-ab")
        thread.start()
        logger.info("[ShadowAB] 影子权重 A/B 对照调度已启动（仅对照不改生产）")
        return thread


__all__ = ["AB_LEDGER_NAME", "ShadowABService"]
