# -*- coding: utf-8 -*-
"""权重版本账本（智能系统 S4 自进化治理，纯模块 + append-only JSONL）。

每次权重变更（影子提案 / A/B 对照 / 未来受控生效）都可登记一个**带哈希与来源**
的版本，做到「有因有据、可回溯、可撤销」。

设计红线：
- **不生效**：本模块只登记/查询版本、生成回滚计划，**不 import ``save_weights``、
  不提供 apply 入口、不触碰生产权重文件** ``strength_weights.json``。
- **append-only**：版本只追加不改写；回滚=登记一条"指向历史版本"的新版本，
  历史永久保留（审计友好）。
- **内容寻址**：版本 id 由规范化权重 + provenance + 时间的 SHA256 前缀生成，
  同一内容可复现；``weights_hash`` 便于比对生产权重是否与某版本一致。
- **诚实降级**：账本缺失/损坏时返回空列表，不抛异常阻塞调用方。
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from src.quant_lab.strength import DIMENSIONS, normalize_weights, state_dir

VERSIONS_LEDGER_NAME = "weight_versions.jsonl"
VERSION_ID_LENGTH = 12


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def weights_hash(weights: Mapping[str, Any]) -> str:
    """对规范化权重做稳定哈希，用于比对生产权重是否等于某版本。"""
    normalized = normalize_weights(dict(weights))
    canonical = json.dumps(normalized, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]


def _make_version_id(record: Mapping[str, Any]) -> str:
    payload = json.dumps(
        {
            "weights_hash": record.get("weights_hash"),
            "provenance": record.get("provenance"),
            "recorded_at": record.get("recorded_at"),
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:VERSION_ID_LENGTH]


def _default_ledger_path() -> Path:
    return state_dir() / VERSIONS_LEDGER_NAME


class WeightVersionLedger:
    """权重版本账本：登记、查询、对照、回滚计划（全部只读生产权重、只写自身账本）。"""

    def __init__(self, ledger_path: Optional[Path] = None) -> None:
        self.ledger_path = Path(ledger_path) if ledger_path else _default_ledger_path()

    def _read_all(self) -> List[Dict[str, Any]]:
        if not self.ledger_path.exists():
            return []
        rows: List[Dict[str, Any]] = []
        try:
            for line in self.ledger_path.read_text(encoding="utf-8").splitlines():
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

    def register(
        self,
        weights: Mapping[str, Any],
        provenance: Mapping[str, Any],
        *,
        kind: str = "shadow",
        note: Optional[str] = None,
    ) -> Dict[str, Any]:
        """登记一个权重版本（只写本账本，不影响生产权重）。"""
        normalized = normalize_weights(dict(weights))
        record: Dict[str, Any] = {
            "version_id": "",
            "recorded_at": _now_iso(),
            "kind": str(kind or "shadow"),
            "weights": normalized,
            "weights_hash": weights_hash(normalized),
            "provenance": dict(provenance or {}),
            "note": note,
            "production_weights_untouched": True,
        }
        record["version_id"] = _make_version_id(record)
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        with self.ledger_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True) + "\n")
        return record

    def list_versions(self, *, limit: int = 50) -> List[Dict[str, Any]]:
        rows = self._read_all()
        safe_limit = max(1, min(int(limit), 500))
        return list(reversed(rows[-safe_limit:]))

    def get_version(self, version_id: str) -> Optional[Dict[str, Any]]:
        target = str(version_id or "").strip()
        for row in self._read_all():
            if str(row.get("version_id") or "") == target:
                return row
        return None

    def compare(self, version_id_a: str, version_id_b: str) -> Optional[Dict[str, Any]]:
        """对比两个版本的逐维差异（只读，不改任何版本）。"""
        a = self.get_version(version_id_a)
        b = self.get_version(version_id_b)
        if a is None or b is None:
            return None
        wa = a.get("weights") or {}
        wb = b.get("weights") or {}
        deltas = {
            dim: round(float(wb.get(dim, 0.0)) - float(wa.get(dim, 0.0)), 6)
            for dim in DIMENSIONS
        }
        return {
            "a": a.get("version_id"),
            "b": b.get("version_id"),
            "deltas": deltas,
            "a_hash": a.get("weights_hash"),
            "b_hash": b.get("weights_hash"),
        }

    def rollback_plan(self, version_id: str) -> Optional[Dict[str, Any]]:
        """生成回滚到目标版本的计划（仅返回目标权重与说明，绝不应用）。

        真正的回滚需运营侧显式确认后，自行把 ``target_weights`` 交给受控流程；
        本方法只生成可审计的计划，不写生产权重、不登记版本。
        """
        target = self.get_version(version_id)
        if target is None:
            return None
        return {
            "type": "rollback_plan",
            "target_version_id": target.get("version_id"),
            "target_weights": dict(target.get("weights") or {}),
            "target_weights_hash": target.get("weights_hash"),
            "original_recorded_at": target.get("recorded_at"),
            "original_provenance": dict(target.get("provenance") or {}),
            "requires_explicit_apply": True,
            "production_weights_untouched": True,
            "note": "需在受控流程中显式应用；本账本只生成计划，不执行回滚",
        }


__all__ = ["VERSIONS_LEDGER_NAME", "WeightVersionLedger", "weights_hash"]
