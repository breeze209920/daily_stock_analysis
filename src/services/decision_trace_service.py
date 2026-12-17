# -*- coding: utf-8 -*-
"""决策链可解释报告（智能系统 S4 自进化治理，只读聚合层）。

把 S2 影子提案、S3 门槛/A/B 判定、S4 权重版本串成一条**可追溯的决策链**：
每条提案回答四个问题——为何提案（证据来源）/ 为何准入或拒绝（gate）/ 是否
做过对照（A/B）/ 是否登记版本（provenance），并对照当前生产权重状态。

设计红线：
- **纯只读**：不写任何账本、不 import ``save_weights``、不改生产权重。
- **诚实标注**：账本缺失/为空/损坏时如实标注，绝不伪造提案/准入/版本。
- **可回溯**：每条结论带来源账本与时间戳；数据现状与能力现状分开陈述。
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from src.quant_lab.strength import state_dir
from src.quant_lab.weight_versions import VERSIONS_LEDGER_NAME, WeightVersionLedger, weights_hash

SHADOW_LEDGER_NAME = "shadow_proposals.jsonl"
AB_LEDGER_NAME = "shadow_ab_comparison.jsonl"


def _read_jsonl(path: Path) -> List[Dict[str, Any]]:
    if not path.exists():
        return []
    rows: List[Dict[str, Any]] = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except (TypeError, ValueError):
                continue
            if isinstance(item, dict):
                rows.append(item)
    except OSError:
        return []
    return rows


class DecisionTraceService:
    """只读聚合 S2/S3/S4 账本，生成可解释决策链报告。"""

    def __init__(
        self,
        *,
        shadow_ledger_path: Optional[Path] = None,
        ab_ledger_path: Optional[Path] = None,
        versions_ledger_path: Optional[Path] = None,
        production_weights: Optional[Mapping[str, Any]] = None,
    ) -> None:
        base = state_dir()
        self.shadow_ledger_path = Path(shadow_ledger_path) if shadow_ledger_path else base / SHADOW_LEDGER_NAME
        self.ab_ledger_path = Path(ab_ledger_path) if ab_ledger_path else base / AB_LEDGER_NAME
        self.versions_ledger_path = (
            Path(versions_ledger_path) if versions_ledger_path else base / VERSIONS_LEDGER_NAME
        )
        self._production_weights_override = production_weights
        self.version_ledger = WeightVersionLedger(self.versions_ledger_path)

    def _production_weights(self) -> Mapping[str, Any]:
        if self._production_weights_override is not None:
            return dict(self._production_weights_override)
        from src.quant_lab.strength import load_weights

        return load_weights()

    @staticmethod
    def _match_ab(ab_rows: List[Dict[str, Any]], generated_at: Any, horizon: Any) -> Optional[Dict[str, Any]]:
        """匹配 A/B 准入记录。

        ``source_generated_at`` 实战中出现在两处口径：S3 落盘的 ``admitted`` 子项上，
        以及历史/外部构造的账本行顶层。两口径均兼容，倒序取最近一次判定。
        """
        for row in reversed(ab_rows):
            row_time = row.get("source_generated_at")
            for item in row.get("admitted") or []:
                if not isinstance(item, Mapping):
                    continue
                if item.get("horizon") != horizon:
                    continue
                item_time = item.get("source_generated_at", row_time)
                if item_time == generated_at:
                    return dict(item)
        return None

    @staticmethod
    def _match_rejection(ab_rows: List[Dict[str, Any]], generated_at: Any, horizon: Any) -> Optional[Dict[str, Any]]:
        """从 A/B 账本读取被拒提案的 gate 判定结论（S3 现会把被拒提案也留痕）。"""
        # 倒序：同一提案可能被多轮 A/B 记录过，取最近一次的判定（含最新文案/口径）。
        for row in reversed(ab_rows):
            for item in row.get("rejected_details") or []:
                if not isinstance(item, Mapping):
                    continue
                same_time = item.get("source_generated_at") == generated_at
                if same_time and item.get("horizon") == horizon:
                    return dict(item)
        return None

    def build_report(self) -> Dict[str, Any]:
        shadow = _read_jsonl(self.shadow_ledger_path)
        ab_rows = _read_jsonl(self.ab_ledger_path)
        versions = self.version_ledger.list_versions(limit=100)
        production = self._production_weights()
        prod_hash = weights_hash(production)

        version_by_hash: Dict[str, Dict[str, Any]] = {}
        for version in versions:
            key = str(version.get("weights_hash") or "")
            if key:
                version_by_hash.setdefault(key, version)

        traces: List[Dict[str, Any]] = []
        for record in shadow:
            generated_at = record.get("generated_at")
            assembly = record.get("assembly") or {}
            for horizon, payload in (record.get("proposals") or {}).items():
                if not isinstance(payload, Mapping):
                    continue
                proposal = payload.get("proposal") or {}
                score_sources = dict(payload.get("score_sources") or {})
                has_real_evidence = any(
                    key in {"dimensions", "resolver"} and int(value or 0) > 0
                    for key, value in score_sources.items()
                )
                ab = self._match_ab(ab_rows, generated_at, horizon)
                rejection = None if ab else self._match_rejection(ab_rows, generated_at, horizon)
                after = proposal.get("after") if isinstance(proposal, Mapping) else None
                matched_version = version_by_hash.get(weights_hash(after)) if isinstance(after, Mapping) else None

                traces.append(
                    {
                        "generated_at": generated_at,
                        "horizon": horizon,
                        "assembly": {
                            "outcomes_seen": assembly.get("outcomes_seen"),
                            "samples_built": assembly.get("samples_built"),
                        },
                        "why_proposed": {
                            "score_sources": score_sources,
                            "has_real_dimensional_evidence": has_real_evidence,
                            "changed": bool(proposal.get("changed")) if isinstance(proposal, Mapping) else False,
                            "reason": proposal.get("reason") if isinstance(proposal, Mapping) else None,
                            "explanation": (
                                "含真实分维度证据，可进入门槛判定"
                                if has_real_evidence
                                else "仅综合分代理，护栏下必然不提案（弱证据，如实标注）"
                            ),
                        },
                        "gate_and_ab": (
                            {
                                "admitted": True,
                                "gate": ab.get("gate"),
                                "comparison": ab.get("comparison"),
                                "explanation": "已过门槛并留下 A/B 对照（仅对照，未改生产权重）",
                            }
                            if ab
                            else {
                                "admitted": False,
                                "gate": rejection.get("gate") if rejection else None,
                                "comparison": None,
                                "explanation": (
                                    "门槛未过："
                                    + "；".join(
                                        str(x)
                                        for x in ((rejection.get("gate") or {}).get("reasons") or [])
                                    )
                                    if rejection
                                    else "尚无门槛判定记录（可能未开启灰度或账本未落盘，如实标注）"
                                ),
                            }
                        ),
                        "version": {
                            "registered": matched_version is not None,
                            "version_id": matched_version.get("version_id") if matched_version else None,
                            "provenance": matched_version.get("provenance") if matched_version else None,
                            "explanation": (
                                "影子权重已登记版本（可回溯、可撤销）"
                                if matched_version
                                else "影子权重未登记版本（如实标注，不伪造 provenance）"
                            ),
                        },
                        "source": str(self.shadow_ledger_path),
                    }
                )

        matched_production = version_by_hash.get(prod_hash)
        return {
            "readonly": True,
            "production_weights_untouched": True,
            "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "data_status": {
                "shadow_records": len(shadow),
                "ab_runs": len(ab_rows),
                "versions": len(versions),
                "note": (
                    "账本为空属数据积累缺口（非代码缺陷）：先回填 outcome、上游写入真实四维分快照，"
                    "再开启影子学习与 A/B，决策链才会有实质记录"
                    if not shadow and not ab_rows and not versions
                    else "已有账本记录，决策链按真实数据生成"
                ),
            },
            "production_weights": {
                "hash": prod_hash,
                "matches_version_id": matched_production.get("version_id") if matched_production else None,
                "note": (
                    "当前生产权重与某登记版本一致"
                    if matched_production
                    else "当前生产权重未匹配到任何登记版本（默认先验或未经版本登记）"
                ),
            },
            "traces": traces,
            "ledger_paths": {
                "shadow": str(self.shadow_ledger_path),
                "ab": str(self.ab_ledger_path),
                "versions": str(self.versions_ledger_path),
            },
        }


__all__ = ["DecisionTraceService", "SHADOW_LEDGER_NAME", "AB_LEDGER_NAME"]
