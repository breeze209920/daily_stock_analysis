# -*- coding: utf-8 -*-
"""旁路影子评分账本（智能系统受控灰度第 1 档，纯模块 + append-only JSONL）。

对每条**已有真实四维分快照**的决策信号，用生产权重与影子权重各算一次
``composite`` 分，把差值写入独立旁路账本，用于持续积累"影子权重是否更好"的证据。

设计红线：
- **只对照不生效**：本模块不 import ``save_weights``、不提供 apply 入口、
  不触碰生产权重文件 ``strength_weights.json``；不改决策信号的 ``score``/``action``。
- **确定性小流量**：按 ``prediction_id`` 哈希取模分流，同一 ID 恒定命中/不命中，
  可复现、无 stateful 漂移；弱证据（无四维分）信号一律跳过，不臆造数据。
- **默认关闭**：``SHADOW_SCORE_ENABLED`` 默认 false，``SHADOW_SCORE_TRAFFIC`` 默认 0.05。
- **append-only + 诚实降级**：旁路账本只追加不改写；缺失/损坏不抛异常阻塞调用方。
- **零 API 变更**：服务/脚本层模块，不注册任何路由。
"""
from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from src.quant_lab.strength import DIMENSIONS, composite, normalize_weights, state_dir
from src.utils.numbers import finite_float

SHADOW_SCORE_LEDGER_NAME = "shadow_score_shadow.jsonl"
ENABLED_ENV = "SHADOW_SCORE_ENABLED"
TRAFFIC_ENV = "SHADOW_SCORE_TRAFFIC"
DEFAULT_TRAFFIC = 0.05

# 四维齐全且为有限 0-100 分才视为可用证据（与 dimensions_json 落库口径一致）。
_SCORE_MIN, _SCORE_MAX = 0.0, 100.0


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def is_enabled() -> bool:
    """开关默认关闭；仅显式 true/1/yes/on 才开启。"""
    return str(os.getenv(ENABLED_ENV, "") or "").strip().lower() in {"1", "true", "yes", "on"}


def traffic_ratio() -> float:
    """灰度流量比例，范围 [0,1]；非法/越界回退默认 0.05。"""
    raw = finite_float(os.getenv(TRAFFIC_ENV, "") or None)
    if raw is None:
        return DEFAULT_TRAFFIC
    return min(1.0, max(0.0, raw))


def parse_dimensions(value: Any) -> Optional[Dict[str, float]]:
    """解析四维分快照：接受 dict 或 JSON 字符串；四维齐全且合法才返回，否则 None。"""
    data = value
    if isinstance(value, str):
        try:
            data = json.loads(value)
        except (TypeError, ValueError):
            return None
    if not isinstance(data, Mapping):
        return None
    result: Dict[str, float] = {}
    for name in DIMENSIONS:
        number = finite_float(data.get(name))
        if number is None or not (_SCORE_MIN <= number <= _SCORE_MAX):
            return None
        result[name] = number
    return result


def score_delta(
    dimensions: Mapping[str, float],
    production_weights: Mapping[str, Any],
    shadow_weights: Mapping[str, Any],
) -> Optional[Dict[str, Any]]:
    """对同一组四维分算生产/影子权重下的 composite 分差（纯函数，零 I/O）。

    返回 ``None`` 表示证据不足（四维分不合法），不臆造对照结果。
    """
    dims = parse_dimensions(dimensions)
    if dims is None:
        return None
    before = composite(dims, normalize_weights(dict(production_weights)))
    after = composite(dims, normalize_weights(dict(shadow_weights)))
    score_before = float(before["score"])
    score_after = float(after["score"])
    return {
        "score_before": score_before,
        "score_after": score_after,
        "delta": round(score_after - score_before, 4),
        "band_before": before.get("band"),
        "band_after": after.get("band"),
        "dimensions": dims,
        "production_weights": normalize_weights(dict(production_weights)),
        "shadow_weights": normalize_weights(dict(shadow_weights)),
    }


def traffic_key(prediction_id: Any, signal_id: Any = None) -> str:
    """灰度分流键：优先 prediction_id，缺省降级 ``signal:{id}``。

    真实约束：存量决策信号在 S1 迁移时 prediction_id 保持 NULL（新信号才派生），
    故单靠 prediction_id 分流会全部跳过、灰度空转。signal_id 每行稳定唯一，
    作为降级键可保证存量信号也可复现分流；同一信号恒定命中/不命中。
    """
    text = str(prediction_id or "").strip()
    if text:
        return text
    sid = str(signal_id or "").strip()
    return f"signal:{sid}" if sid else ""


def traffic_gate(prediction_id: Any, ratio: Optional[float] = None, signal_id: Any = None) -> bool:
    """按分流键确定性小流量：同一信号恒定命中，比例 ratio∈[0,1]。

    键来源见 :func:`traffic_key`。``ratio<=0`` 永不命中，``ratio>=1`` 恒命中；
    空键（既无 prediction_id 也无 signal_id）不命中。
    """
    text = traffic_key(prediction_id, signal_id)
    if not text:
        return False
    value = traffic_ratio() if ratio is None else min(1.0, max(0.0, ratio))
    if value <= 0.0:
        return False
    if value >= 1.0:
        return True
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    bucket = int(digest[:16], 16) / float(0xFFFFFFFFFFFFFFFF)
    return bucket < value


def _default_ledger_path() -> Path:
    return state_dir() / SHADOW_SCORE_LEDGER_NAME


class ShadowScoreLedger:
    """旁路影子评分账本（append-only，只写自身文件）。"""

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

    @staticmethod
    def _identity(record: Mapping[str, Any]) -> str:
        """旁路记录身份：signal_id + 影子权重 hash（同一信号同一影子权重只记一次）。"""
        from src.quant_lab.weight_versions import weights_hash

        shadow = record.get("shadow_weights")
        return f"{record.get('signal_id')}:{weights_hash(shadow) if isinstance(shadow, dict) else 'none'}"

    def append(self, record: Mapping[str, Any]) -> Dict[str, Any]:
        """追加一条旁路评分记录（只写自身账本，不碰任何权重文件）。

        幂等：同一 ``signal_id`` + 同一影子权重 hash 已存在则跳过（避免重复跑污染账本）；
        返回附带 ``appended`` 布尔，调用方可统计新增/跳过。
        """
        identity = self._identity(record)
        for row in self._read_all():
            if self._identity(row) == identity:
                return {**dict(record), "appended": False}
        payload = dict(record)
        payload["record_identity"] = identity
        payload.setdefault("recorded_at", _now_iso())
        payload.setdefault("dry_run", True)
        payload.setdefault("weights_written", False)
        payload.setdefault("production_weights_untouched", True)
        payload["appended"] = True
        self.ledger_path.parent.mkdir(parents=True, exist_ok=True)
        with self.ledger_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n")
        return payload

    def list_records(self, *, limit: int = 50) -> List[Dict[str, Any]]:
        safe_limit = max(1, min(int(limit), 500))
        rows = self._read_all()
        return list(reversed(rows[-safe_limit:]))

    def summary(self) -> Dict[str, Any]:
        """只读汇总：条数、平均/最大分差、正负分布；空/坏账本诚实返回零值。"""
        rows = self._read_all()
        deltas = [
            finite_float(row.get("delta"))
            for row in rows
            if finite_float(row.get("delta")) is not None
        ]
        negatives = [d for d in deltas if d < 0]
        positives = [d for d in deltas if d > 0]
        return {
            "records": len(rows),
            "scored_records": len(deltas),
            "mean_delta": round(sum(deltas) / len(deltas), 4) if deltas else None,
            "max_abs_delta": round(max(abs(d) for d in deltas), 4) if deltas else None,
            "positive": len(positives),
            "negative": len(negatives),
        }


__all__ = [
    "SHADOW_SCORE_LEDGER_NAME",
    "ENABLED_ENV",
    "TRAFFIC_ENV",
    "DEFAULT_TRAFFIC",
    "is_enabled",
    "traffic_ratio",
    "parse_dimensions",
    "score_delta",
    "traffic_key",
    "traffic_gate",
    "ShadowScoreLedger",
]
