# -*- coding: utf-8 -*-
"""P6 真实 T+1 回填：把影子记录与日线仓库的真实 OHLC 配对。

为什么单独成模块
----------------
P3 的 ``settle_outcome`` 刻意不猜命中；P4 的 ``settle_cycle`` 只接受调用方判定。
本模块补上"判定引擎 + 取数器"，但仍守住三条边界：

* **只取真实日线**：默认经 ``StockRepository.get_daily_on_date(code, target_date)``
  读取仓库数据；缺行/异常一律保持 pending，不拿预测值或模拟值顶替。
* **无未来函数**：只处理 ``target_date <= today`` 的记录；默认严格 T+1
  （``target_date == today`` 也跳过），同一天回填必须调用方显式 ``allow_same_day=True``。
* **判定可审计**：信号命中用日线高低收/量比/均线做证据；证据字段缺失时记为
  ``unverified``（不计误报分母）；漏报只列"行情满足但当时未触发"的候选，
  不宣称穷尽；止盈止损只验证真实高低价是否触线，不模拟 P&L。

本模块不建 Alert 规则、不下单、不写交易库；只调用 ``StrategyRuntime.settle_cycle``
修改影子/审计 JSON。
"""

from __future__ import annotations

import logging
import time
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Callable, Mapping, Optional

from src.services.quant.global_strategy_runtime import StrategyRuntime
from src.services.quant.global_strategy_shadow import ShadowRecord, _signal_identity

logger = logging.getLogger(__name__)

ActualProvider = Callable[[str, date], Optional[Mapping[str, Any]]]


@dataclass
class SignalEvidence:
    """单只标的的信号判定证据（身份串与 ``_signal_identity`` 保持一致）。"""

    hits: list[str] = field(default_factory=list)
    unverified: list[str] = field(default_factory=list)
    missed: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _num(value: Any, default: Optional[float] = None) -> Optional[float]:
    try:
        if value is None or isinstance(value, bool):
            return default
        out = float(value)
        return out if out == out and out not in (float("inf"), float("-inf")) else default
    except (TypeError, ValueError):
        return default


def _parse_date(value: Any) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    if not text:
        return None
    candidates = [text[:10], text]
    for candidate in candidates:
        for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d"):
            try:
                return datetime.strptime(candidate, fmt).date()
            except ValueError:
                continue
    return None


def normalize_bar(raw: Any) -> Optional[dict[str, Any]]:
    """把 ORM 对象/字典统一成可审计的真实 OHLC；非法数据返回 None。"""
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raw = vars(raw) if hasattr(raw, "__dict__") else None
    if not isinstance(raw, Mapping):
        return None

    open_ = _num(raw.get("open"))
    high = _num(raw.get("high"))
    low = _num(raw.get("low"))
    close = _num(raw.get("close"))
    if None in (open_, high, low, close):
        return None
    if min(open_, high, low, close) <= 0:  # type: ignore[arg-type]
        return None
    # A 股日线允许极小浮点误差；超过 1 分钱视为坏数据，不参与回填。
    if low > min(open_, close) + 0.01 or high < max(open_, close) - 0.01:  # type: ignore[arg-type]
        return None

    out: dict[str, Any] = {
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
    }
    for key in ("prev_close", "volume", "volume_ratio", "ma5", "ma10", "ma20",
                "pct_chg", "date", "data_source"):
        value = raw.get(key)
        if value is not None:
            out[key] = value.isoformat() if isinstance(value, (date, datetime)) else value

    if out.get("prev_close") is None:
        pct = _num(out.get("pct_chg"))
        if pct is not None and pct > -100:
            out["prev_close"] = round(close / (1.0 + pct / 100.0), 6)  # type: ignore[operator]
    return out


class DbActualBarProvider:
    """默认取数器：复用项目日线仓储；缺行/异常返回 None，由上层保持 pending。"""

    def __init__(self, repository_factory: Optional[Callable[[], Any]] = None) -> None:
        self._repository_factory = repository_factory

    def __call__(self, code: str, target_date: date) -> Optional[Mapping[str, Any]]:
        try:
            if self._repository_factory is not None:
                repo = self._repository_factory()
            else:
                # 延迟导入：无 DB 环境的单元测试不因模块导入触发存储层初始化。
                from src.repositories.stock_repo import StockRepository

                repo = StockRepository()
            row = repo.get_daily_on_date(code=code, target_date=target_date)
            return normalize_bar(row)
        except Exception as exc:  # noqa: BLE001 - 取数失败只留痕，绝不伪造行情
            logger.warning("[GlobalStrategySettle] bar fetch failed %s %s: %s", code, target_date, exc)
            return None


def evaluate_signal_evidence(
    record: ShadowRecord,
    actual: Mapping[str, Any],
    *,
    price_move_critical_pct: float = 8.0,
) -> SignalEvidence:
    """用真实日线给当时触发的信号打证据；不修改影子记录。"""
    bar = normalize_bar(actual)
    if bar is None:
        return SignalEvidence(
            unverified=[_signal_identity(s) for s in record.signals],
            notes=["invalid_actual_bar"],
        )

    prev_close = record.prev_close if record.prev_close is not None else _num(bar.get("prev_close"))
    change_pct = None
    if prev_close and prev_close > 0:
        change_pct = (bar["close"] / prev_close - 1.0) * 100.0

    evidence = SignalEvidence()
    for signal in record.signals:
        ident = _signal_identity(signal)
        scenario = str(signal.get("scenario") or "")
        direction = str(signal.get("direction") or "flat")
        threshold = _num(signal.get("threshold"))

        if scenario == "price_move" and change_pct is not None:
            same_direction = (
                (direction == "up" and change_pct > 0)
                or (direction == "down" and change_pct < 0)
            )
            bar_pct = abs(_num(threshold, price_move_critical_pct) or price_move_critical_pct)
            if same_direction and abs(change_pct) + 1e-9 >= bar_pct:
                evidence.hits.append(ident)
            else:
                evidence.notes.append(f"price_move_unconfirmed:{change_pct:.2f}")
        elif scenario == "band_break" and threshold and threshold > 0:
            observed = bar["high"] if direction == "up" else bar["low"]
            touched = observed >= threshold if direction == "up" else observed <= threshold
            if touched:
                evidence.hits.append(ident)
            else:
                evidence.notes.append(f"band_break_unconfirmed:{observed:.3f}")
        elif scenario == "volume_spike":
            ratio = _num(bar.get("volume_ratio"))
            if ratio is None:
                evidence.unverified.append(ident)
            elif threshold is not None and ratio + 1e-9 >= abs(threshold):
                evidence.hits.append(ident)
            else:
                evidence.notes.append(f"volume_spike_unconfirmed:{ratio:.2f}")
        elif scenario == "trend_pivot":
            fast = _num(bar.get("ma5"))
            slow = _num(bar.get("ma20"))
            if fast is None or slow is None:
                evidence.unverified.append(ident)
            elif (direction == "up" and fast > slow) or (direction == "down" and fast < slow):
                evidence.hits.append(ident)  # 收盘均线方向确认，非严格交叉重演
                evidence.notes.append("trend_pivot_close_ma_confirmation")
            else:
                evidence.notes.append("trend_pivot_unconfirmed")
        else:
            # 无证据/未知场景：既不命中，也不算误报。
            evidence.unverified.append(ident)

    # 漏报候选：行情满足明确阈值但当时没有同类信号；刻意保守，不宣称穷尽。
    triggered = {(str(s.get("scenario") or ""), str(s.get("direction") or "")) for s in record.signals}
    pred = record.predicted or {}
    pred_high = _num(pred.get("high"))
    pred_low = _num(pred.get("low"))
    if pred_high and bar["high"] >= pred_high and ("band_break", "up") not in triggered:
        evidence.missed.append("band_break:up")
    if pred_low and bar["low"] <= pred_low and ("band_break", "down") not in triggered:
        evidence.missed.append("band_break:down")
    if change_pct is not None and abs(change_pct) >= price_move_critical_pct:
        direction = "up" if change_pct > 0 else "down"
        if ("price_move", direction) not in triggered:
            evidence.missed.append(f"price_move:{direction}")

    evidence.hits = list(dict.fromkeys(evidence.hits))
    evidence.unverified = [x for x in dict.fromkeys(evidence.unverified) if x not in set(evidence.hits)]
    evidence.missed = list(dict.fromkeys(evidence.missed))
    return evidence


def evaluate_exit_evidence(
    decision: Optional[Mapping[str, Any]],
    actual: Mapping[str, Any],
) -> Optional[dict[str, Any]]:
    """验证止盈止损决策是否被真实高低价触线；不模拟成交与 P&L。"""
    if not isinstance(decision, Mapping):
        return None
    action = str(decision.get("action") or "hold")
    condition = str(decision.get("condition") or "none")
    base = {"action": action, "condition": condition}
    if action not in {"reduce", "exit"}:
        return {**base, "verified": None, "reason": "no_exit_claim"}

    bar = normalize_bar(actual)
    if bar is None:
        return {**base, "verified": None, "reason": "invalid_actual_bar"}

    stop = _num(decision.get("dynamic_stop"))
    target = _num(decision.get("dynamic_target"))
    if condition in {"take_profit", "pred_target_take_profit"} and target:
        return {**base, "verified": bar["high"] >= target, "threshold": target,
                "observed": bar["high"], "side": "high", "reason": "target_touch"}
    if condition in {"stop_loss", "break_low", "chandelier"} and stop:
        return {**base, "verified": bar["low"] <= stop, "threshold": stop,
                "observed": bar["low"], "side": "low", "reason": "stop_touch"}
    if condition in {"trailing", "trailing_take_profit"}:
        if stop and bar["low"] <= stop:
            return {**base, "verified": True, "threshold": stop,
                    "observed": bar["low"], "side": "low", "reason": "trailing_stop_touch"}
        if target and bar["high"] >= target:
            return {**base, "verified": True, "threshold": target,
                    "observed": bar["high"], "side": "high", "reason": "trailing_target_touch"}
    return {**base, "verified": None, "reason": "no_usable_threshold"}


def _due_date(
    value: Any,
    *,
    today: date,
    target_date: Optional[date],
    allow_same_day: bool,
) -> Optional[date]:
    parsed = _parse_date(value)
    if parsed is None or parsed > today:
        return None
    if parsed == today and not allow_same_day:
        return None
    if target_date is not None and parsed != target_date:
        return None
    return parsed


def settle_due_cycles(
    runtime: StrategyRuntime,
    *,
    provider: Optional[ActualProvider] = None,
    target_date: Any = None,
    allow_same_day: bool = False,
    max_cycles: int = 50,
    today: Any = None,
    settled_at: Optional[int] = None,
) -> dict[str, Any]:
    """扫描 pending 影子记录，用真实日线回填到期周期。

    ``max_cycles`` 只限制单次扫描的周期数，防止后台任务长时间占锁；未扫到的记录
    保持 pending，下一轮继续。任一周期缺行情时只跳过该标的，不影响同周期其它票。
    """
    provider = provider or DbActualBarProvider()
    today_date = _parse_date(today) or date.today()
    wanted = _parse_date(target_date)
    limit = max(1, min(int(max_cycles or 1), 200))

    groups: dict[str, list[tuple[str, ShadowRecord, date]]] = defaultdict(list)
    for wrapper in runtime.pending_shadow_wrappers():
        record = ShadowRecord.from_dict(wrapper.get("record") or {})
        code = str(record.stock_code or "").strip()
        cycle_id = str(wrapper.get("cycle_id") or "").strip()
        if not code or not cycle_id:
            continue
        due = _due_date(
            record.target_date,
            today=today_date,
            target_date=wanted,
            allow_same_day=allow_same_day,
        )
        if due is not None:
            groups[cycle_id].append((code, record, due))

    summaries: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []
    for cycle_id, items in list(groups.items())[:limit]:
        actual_by_code: dict[str, dict[str, Any]] = {}
        hits: dict[str, list[str]] = {}
        missed: dict[str, list[str]] = {}
        unverified: dict[str, list[str]] = {}
        exits: dict[str, dict[str, Any]] = {}
        matched_date: Optional[date] = None

        for code, record, due in items:
            matched_date = matched_date or due
            try:
                raw = provider(code, due)
            except Exception as exc:  # noqa: BLE001 - 自定义 provider 异常也不中断结算
                errors.append({"cycle_id": cycle_id, "stock_code": code, "error": f"{type(exc).__name__}: {exc}"})
                continue
            bar = normalize_bar(raw)
            if bar is None:
                errors.append({"cycle_id": cycle_id, "stock_code": code, "error": "actual_bar_missing"})
                continue
            actual_by_code[code] = bar
            evidence = evaluate_signal_evidence(record, bar)
            hits[code] = evidence.hits
            missed[code] = evidence.missed
            unverified[code] = evidence.unverified
            exit_evidence = evaluate_exit_evidence(record.exit_decision, bar)
            if exit_evidence is not None:
                exits[code] = exit_evidence

        if not actual_by_code:
            summaries.append({
                "cycle_id": cycle_id,
                "target_date": matched_date.isoformat() if matched_date else None,
                "matched": len(items),
                "settled": 0,
                "pending": len(items),
                "status": "no_actual_bar",
            })
            continue

        result = runtime.settle_cycle(
            cycle_id,
            actual_by_code,
            hit_signals_by_code=hits,
            missed_signals_by_code=missed,
            unverified_signals_by_code=unverified,
            exit_verification_by_code=exits,
            settled_at=settled_at if settled_at is not None else int(time.time() * 1000),
        )
        summaries.append({
            "cycle_id": cycle_id,
            "target_date": matched_date.isoformat() if matched_date else None,
            "matched": result.get("matched", len(items)),
            "settled": result.get("settled", 0),
            "pending": result.get("pending", 0),
            "status": "settled" if result.get("settled") else "no_actual_bar",
            "evidence": {
                "hit_signals": sum(len(v) for v in hits.values()),
                "unverified_signals": sum(len(v) for v in unverified.values()),
                "missed_candidates": sum(len(v) for v in missed.values()),
                "exit_verified": sum(1 for v in exits.values() if v.get("verified") is True),
            },
        })

    return {
        "scanned_cycles": len(groups),
        "processed_cycles": len(summaries),
        "settled_records": sum(int(item.get("settled") or 0) for item in summaries),
        "pending_records": sum(int(item.get("pending") or 0) for item in summaries),
        "cycles": summaries,
        "errors": errors,
        "review": runtime.review(),
        "policy": {
            "strict_t1": not allow_same_day,
            "today": today_date.isoformat(),
            "target_date": wanted.isoformat() if wanted else None,
            "source": "stock_daily",
        },
    }


__all__ = [
    "SignalEvidence", "DbActualBarProvider", "normalize_bar", "_parse_date",
    "evaluate_signal_evidence", "evaluate_exit_evidence", "settle_due_cycles",
]
