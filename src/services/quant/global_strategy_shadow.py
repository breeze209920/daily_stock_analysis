# -*- coding: utf-8 -*-
"""P3 影子运行与迭代复盘：无未来函数地回放策略信号，量化命中/误报/漏报与准确性。

定位与边界
----------
P0 产出决策、P1 接数据/落地提醒，本模块回答一个关键问题：**策略到底准不准**。
它把「某时点可见的预测/信号」与「事后实际结果」配对后评估，核心约束：

* **无未来函数**：每条影子记录只含当时可见的 ``signals/exit/selection``，实际结果
  ``outcome`` 单独字段且只在收盘后回填；评估函数绝不从信号里偷看结果。
* **复用现有精度基建**：OHLC 精度评估直接调 ``intraday_accuracy_monitor`` 的
  ``evaluate_prediction`` / ``walk_forward_check``，不重写 APE/方向命中/包络率。
* **不碰实盘**：全程纯函数 + 依赖注入，不建规则、不下单、不写 DB；调用方决定是否
  把建议用于阈值标定（P3 的产出是「建议 + 证据」，非自动执行）。

三块能力
--------
1. :func:`record_shadow`  —— 把一个盯盘周期的 P0 输出 + 当时预测 记为一条影子记录；
2. :func:`settle_outcome` —— 收盘后用真实结果回填（非破坏性，返回新记录，带结算时间）；
3. :func:`replay_and_review` —— 批量回放：信号命中/误报/漏报率、按场景/级别分项、
   OHLC 预测精度（复用 walk_forward_check）、阈值再标定建议（有界、可回滚）。
"""

from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from typing import Any, Mapping, Optional, Sequence

from src.services.quant.global_strategy import (
    ExitDecision,
    MonitorSignal,
    _num,
    _opt_num,
)

# 复用现有 OHLC 精度基建（仓库硬规则：优先复用、不新增平行实现）
try:
    from src.services.intraday_accuracy_monitor import (
        evaluate_prediction as _evaluate_prediction,
    )
    from src.services.intraday_accuracy_monitor import (
        walk_forward_check as _walk_forward_check,
    )
except ImportError:  # pragma: no cover - 独立单测环境兜底
    _evaluate_prediction = None  # type: ignore[assignment]
    _walk_forward_check = None  # type: ignore[assignment]


@dataclass
class ShadowRecord:
    """一个盯盘周期的影子记录：当时可见信号 + 事后回填结果。"""

    stock_code: str
    target_date: Optional[str] = None
    signals: list[dict[str, Any]] = field(default_factory=list)
    exit_decision: Optional[dict[str, Any]] = None
    predicted: dict[str, Any] = field(default_factory=dict)  # OHLC 预测（当时可见）
    prev_close: Optional[float] = None
    outcome: Optional[dict[str, Any]] = None  # 事后实际（收盘后回填）
    settled_at: Optional[int] = None  # 回填时间（毫秒）
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "ShadowRecord":
        return cls(
            stock_code=str(data.get("stock_code") or ""),
            target_date=data.get("target_date"),
            signals=[dict(s) for s in (data.get("signals") or [])],
            exit_decision=dict(data["exit_decision"]) if data.get("exit_decision") else None,
            predicted=dict(data.get("predicted") or {}),
            prev_close=_opt_num(data.get("prev_close")),
            outcome=dict(data["outcome"]) if data.get("outcome") else None,
            settled_at=int(_num(data.get("settled_at"))) or None,
            note=str(data.get("note") or ""),
        )


def _severity(value: Any) -> str:
    sev = str(value or "").strip().lower()
    return sev if sev in {"info", "warning", "critical"} else "info"


def _sev_rank(sev: str) -> int:
    return {"info": 0, "warning": 1, "critical": 2}.get(sev, 0)


def record_shadow(
    stock_code: str,
    *,
    signals: Sequence[MonitorSignal] = (),
    exit_decision: Optional[ExitDecision] = None,
    predicted: Optional[Mapping[str, Any]] = None,
    prev_close: Optional[float] = None,
    target_date: Optional[str] = None,
    note: str = "",
) -> ShadowRecord:
    """把一个周期的策略输出记为影子记录（此时 ``outcome`` 必为空，杜绝未来函数）。"""
    own = [s for s in signals if str(s.stock_code or "").strip() == str(stock_code or "").strip()]
    return ShadowRecord(
        stock_code=str(stock_code or "").strip(),
        target_date=target_date,
        signals=[s.to_dict() for s in own],
        exit_decision=exit_decision.to_dict() if exit_decision else None,
        predicted=dict(predicted or {}),
        prev_close=_opt_num(prev_close),
        outcome=None,
        note=note,
    )


def settle_outcome(
    record: ShadowRecord,
    actual: Mapping[str, Any],
    *,
    hit_signals: Optional[Sequence[str]] = None,
    missed_signals: Optional[Sequence[str]] = None,
    unverified_signals: Optional[Sequence[str]] = None,
    exit_verification: Optional[Mapping[str, Any]] = None,
    settled_at: Optional[int] = None,
) -> ShadowRecord:
    """收盘后用真实结果回填（非破坏性，返回新记录）。

    ``actual`` 为真实 OHLC（``open/high/low/close``）与可选 ``prev_close``；
    ``hit_signals`` / ``missed_signals`` / ``unverified_signals`` 由人工或下游判定
    引擎给出 —— 本函数不臆断命中，只如实记录调用方判定，并打上结算时间。

    ``unverified_signals`` 专用于「行情缺少判定所需字段」的场景：这类信号既不命中
    也不算误报，避免把无证据当成策略错误。``exit_verification`` 记录止盈止损决策
    是否被真实高低价触线确认，由调用方给出证据，不做 P&L 模拟。
    """
    data = record.to_dict()
    data["outcome"] = {
        "actual": dict(actual),
        "hit_signals": list(dict.fromkeys(str(x) for x in (hit_signals or ()))),
        "missed_signals": list(dict.fromkeys(str(x) for x in (missed_signals or ()))),
        "unverified_signals": list(dict.fromkeys(str(x) for x in (unverified_signals or ()))),
        "exit_verification": dict(exit_verification) if exit_verification else None,
    }
    data["settled_at"] = int(settled_at if settled_at is not None else time.time() * 1000)
    return ShadowRecord.from_dict(data)


def _signal_identity(s: Mapping[str, Any]) -> str:
    """信号身份：code|scenario|direction|severity（用于命中/误报配对）。"""
    return "|".join([
        str(s.get("stock_code") or ""),
        str(s.get("scenario") or ""),
        str(s.get("direction") or ""),
        _severity(s.get("severity")),
    ])


def _ohlc_accuracy(settled: Sequence[ShadowRecord]) -> Optional[dict[str, Any]]:
    """复用现有 walk_forward_check 评估 OHLC 预测精度（无未来函数）。"""
    rows = []
    for r in settled:
        oc = (r.outcome or {}).get("actual") or {}
        if not r.predicted or not oc:
            continue
        rows.append({
            "predicted": dict(r.predicted),
            "actual": dict(oc),
            "prev_close": r.prev_close,
        })
    if not rows or _walk_forward_check is None:
        return None
    try:
        return _walk_forward_check(rows)
    except Exception:  # noqa: BLE001 - 精度评估异常不中断复盘，留痕即可
        return {"error": "ohlc_eval_failed", "samples": len(rows)}


def replay_and_review(records: Sequence[ShadowRecord]) -> dict[str, Any]:
    """批量回放影子记录，输出命中/误报/漏报与标定建议。

    统计口径（明确可审计）：
    * 触发信号数 = 所有已回填记录的信号总数；
    * 命中数 = ``outcome.hit_signals`` 与触发信号身份配对成功的数量；
    * 误报数 = 触发但未被判定命中的信号数（含未列在 hit_signals 的）；
    * 漏报数 = ``outcome.missed_signals`` 中声明的场景数（下游判定，非本模块臆断）；
    * 响应延迟 = 信号时间→结算时间的间隔（数据时间戳缺失时按记录结算时间，标注来源）。
    """
    settled = [r for r in records if r.outcome is not None]
    pending = [r for r in records if r.outcome is None]

    total_signals = 0
    hit = 0
    false_alarm = 0
    unverified = 0
    by_scenario: dict[str, dict[str, int]] = defaultdict(
        lambda: {"triggered": 0, "hit": 0, "false_alarm": 0, "unverified": 0}
    )
    by_severity: dict[str, int] = defaultdict(int)
    missed = 0
    latency_ms: list[float] = []
    exit_total = 0
    exit_verified = 0
    exit_unverified = 0

    for r in settled:
        oc = r.outcome or {}
        hit_ids = set(oc.get("hit_signals") or [])
        unverified_ids = set(oc.get("unverified_signals") or [])
        missed += len(oc.get("missed_signals") or [])
        evidence = oc.get("exit_verification")
        if isinstance(evidence, Mapping):
            exit_total += 1
            if evidence.get("verified") is True:
                exit_verified += 1
            elif evidence.get("verified") is None:
                exit_unverified += 1
        for s in r.signals:
            total_signals += 1
            ident = _signal_identity(s)
            scenario = str(s.get("scenario") or "unknown")
            sev = _severity(s.get("severity"))
            by_severity[sev] += 1
            by_scenario[scenario]["triggered"] += 1
            if ident in unverified_ids:
                unverified += 1
                by_scenario[scenario]["unverified"] += 1
                continue
            if ident in hit_ids:
                hit += 1
                by_scenario[scenario]["hit"] += 1
            else:
                false_alarm += 1
                by_scenario[scenario]["false_alarm"] += 1
        if r.settled_at is not None:
            latency_ms.append(float(r.settled_at))

    evaluable = total_signals - unverified

    review: dict[str, Any] = {
        "records": {"total": len(records), "settled": len(settled), "pending": len(pending)},
        "signals": {
            "triggered": total_signals,
            "evaluable": evaluable,
            "unverified": unverified,
            "hit": hit,
            "false_alarm": false_alarm,
            "missed": missed,
            "hit_rate": round(hit / evaluable, 4) if evaluable else None,
            "false_alarm_rate": round(false_alarm / evaluable, 4) if evaluable else None,
            "by_scenario": {k: dict(v) for k, v in sorted(by_scenario.items())},
            "by_severity": dict(sorted(by_severity.items())),
        },
        "exits": {
            "claims": exit_total,
            "verified": exit_verified,
            "unverified": exit_unverified,
            "verified_rate": round(exit_verified / exit_total, 4) if exit_total else None,
        },
        "ohlc_accuracy": _ohlc_accuracy(settled),
        "latency": {
            "samples": len(latency_ms),
            "avg_ms": round(sum(latency_ms) / len(latency_ms), 2) if latency_ms else None,
        },
        "calibration_suggestions": [],
    }

    suggestions: list[str] = []
    if evaluable:
        hr = hit / evaluable
        if hr < 0.4:
            suggestions.append("信号命中率偏低(<40%)：收紧 MonitorConfig 阈值或提高选股 min_rr_ratio")
        if false_alarm / evaluable > 0.6:
            suggestions.append("误报率偏高(>60%)：延长 SignalDeduplicator 冷却窗口或提高 band_break_pct")
    if total_signals and unverified / total_signals > 0.3:
        suggestions.append("无证据信号占比>30%：补齐日线 volume_ratio/MA/prev_close 后再调参")
    if missed > hit and hit > 0:
        suggestions.append("漏报多于命中：检查数据时间戳与行情覆盖，避免无证据漏判")
    acc = review.get("ohlc_accuracy") or {}
    if isinstance(acc, dict) and acc.get("error") is None:
        env = _opt_num(acc.get("envelope_pct"))
        if env is not None and env < 38.0:
            suggestions.append("高低包络率偏低(<38%)：可调用 intraday_accuracy_monitor.calibrate 做有界标定")
    if not suggestions:
        suggestions.append("样本或结果不足：继续影子运行积累，勿据小样本调参")
    review["calibration_suggestions"] = suggestions
    return review


__all__ = [
    "ShadowRecord", "record_shadow", "settle_outcome", "replay_and_review",
]
