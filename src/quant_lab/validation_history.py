# -*- coding: utf-8 -*-
"""影子权重验证历史账本（观察 IC 差异随样本积累的变化趋势）。

验证本身 (:mod:`shadow_validation`) 是纯函数、零 I/O；本模块单独承担"把每次
验证结果持久化成可对比序列"的职责，二者互不污染。

设计红线：
- **只写自身账本** ``shadow_validation_history.jsonl``：不 import save_weights、
  不碰生产权重文件、不改决策信号 score/action、不注册任何 API 路由。
- **append-only + 诚实降级**：账本缺失/损坏不抛异常阻塞验证；只读汇总返回零值。
- **幂等**：同一天 + 同样本数 + 同两套权重 hash 只记一次，避免同一轮重复跑
  污染趋势；样本数或权重变化则记新的一条，真实反映"证据积累"过程。
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from src.quant_lab.strength import state_dir
from src.quant_lab.weight_versions import weights_hash

VALIDATION_HISTORY_NAME = "shadow_validation_history.jsonl"


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _default_path() -> Path:
    return state_dir() / VALIDATION_HISTORY_NAME


def build_snapshot(report: Mapping[str, Any]) -> Dict[str, Any]:
    """从验证报告抽取一条历史快照（纯函数，不含时间戳）。

    只保留可对比的标量字段与权重 hash，避免把整份报告写进账本。
    """
    overall = report.get("overall") if isinstance(report.get("overall"), Mapping) else {}
    shadow_w = report.get("shadow_weights")
    prod_w = report.get("production_weights")
    return {
        "ledger_records": report.get("ledger_records"),
        "outcome_samples": report.get("outcome_samples"),
        "samples_valid": overall.get("samples_valid"),
        "production_ic": overall.get("production_ic"),
        "shadow_ic": overall.get("shadow_ic"),
        "ic_delta": overall.get("ic_delta"),
        "min_delta": overall.get("min_delta"),
        "verdict": overall.get("verdict"),
        "shadow_weights_hash": weights_hash(shadow_w) if isinstance(shadow_w, dict) else None,
        "production_weights_hash": weights_hash(prod_w) if isinstance(prod_w, dict) else None,
        "weights_written": False,
        "production_weights_untouched": True,
    }


def record_identity(snapshot: Mapping[str, Any], *, recorded_at: str) -> str:
    """历史记录身份：UTC 日期 + 样本数 + 两套权重 hash。

    同一天、同样本数、同权重 → 幂等跳过；样本或权重变化 → 新记录。
    """
    date_part = str(recorded_at)[:10]
    return "%s|%s|%s|%s" % (
        date_part,
        snapshot.get("samples_valid"),
        snapshot.get("shadow_weights_hash"),
        snapshot.get("production_weights_hash"),
    )


class ValidationHistoryLedger:
    """验证历史账本（append-only，只写自身文件）。"""

    def __init__(self, ledger_path: Optional[Path] = None) -> None:
        self.ledger_path = Path(ledger_path) if ledger_path else _default_path()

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

    def append(self, report: Mapping[str, Any]) -> Dict[str, Any]:
        """追加一条验证快照（幂等；只写自身账本，不碰生产权重）。

        返回附带 ``appended`` 布尔与 ``record_identity``，调用方可统计是否新增。
        """
        snapshot = build_snapshot(report)
        recorded_at = _now_iso()
        identity = record_identity(snapshot, recorded_at=recorded_at)
        for row in self._read_all():
            if row.get("record_identity") == identity:
                return {**snapshot, "record_identity": identity, "appended": False}
        payload = {
            **snapshot,
            "record_identity": identity,
            "recorded_at": recorded_at,
            "appended": True,
        }
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        with self.ledger_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
        return payload

    def list_records(self, *, limit: int = 50) -> List[Dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 500))
        rows = self._read_all()
        return list(reversed(rows[-safe_limit:]))

    def trend(self) -> Dict[str, Any]:
        """只读趋势汇总：样本数/IC 差异序列、裁决分布，供观察'是否随样本扩大'。"""
        rows = self._read_all()
        samples = [r.get("samples_valid") for r in rows]
        deltas = [r.get("ic_delta") for r in rows]
        verdicts: Dict[str, int] = {}
        for row in rows:
            key = str(row.get("verdict") or "unknown")
            verdicts[key] = verdicts.get(key, 0) + 1
        observation = "无历史记录"
        if len(rows) == 1:
            observation = "仅 1 条记录，尚无可对比趋势"
        elif len(rows) > 1:
            grew = samples[-1] is not None and samples[0] is not None and samples[-1] > samples[0]
            observation = (
                "样本规模已增长，可对比 IC 差异是否收敛/扩大"
                if grew
                else "样本规模未变化，IC 差异暂无新的可比增量"
            )
        return {
            "records": len(rows),
            "samples_series": samples,
            "ic_delta_series": deltas,
            "verdict_counts": verdicts,
            "first_recorded_at": rows[0].get("recorded_at") if rows else None,
            "last_recorded_at": rows[-1].get("recorded_at") if rows else None,
            "observation": observation,
        }


__all__ = [
    "VALIDATION_HISTORY_NAME",
    "build_snapshot",
    "record_identity",
    "ValidationHistoryLedger",
]
