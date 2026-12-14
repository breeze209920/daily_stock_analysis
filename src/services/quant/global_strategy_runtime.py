# -*- coding: utf-8 -*-
"""P4 运行时编排器：把 P0–P3 内核串成**一次可审计的策略周期**。

为什么需要这一层
----------------
P0（选股/盯盘/止盈止损）、P1（数据适配/状态/桥接）、P2（安全落地）、P3（影子复盘）
各自可独立测试，但调用方若要手写"适配→跑管线→去重→推进峰值→记录影子→落地→复盘"
这条链，极易漏掉授权门或把未来函数混进影子记录。本模块是**唯一推荐的编排入口**：

* 输入：四价榜原始行 + 持仓行（+ 可选行情/特征/OHLC 预测），全部由调用方注入；
* 输出：一个 :class:`CycleResult`，含管线结果、复盘度量、影子 ID、落地审计；
* 落库：只有影子/状态/审计 JSON（本地可回滚），**绝不写交易库**；
* 授权：默认 dry-run；真正建 Alert 规则需 ``authorized=True`` 且服务端
  ``GLOBAL_STRATEGY_DISPATCH_ENABLED=1`` 双门同时满足；
* 无未来函数：``record_shadow`` 只记录当时可见的信号/预测，实际结果只能由
  :meth:`StrategyRuntime.settle_cycle` 在事后显式回填。

本模块不启动后台线程、不注册定时任务、不猜项目路径以外的外部依赖。
"""

from __future__ import annotations

import json
import os
import tempfile
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Mapping, Optional, Sequence

from src.services.quant.global_strategy import (
    ExitConfig,
    MonitorConfig,
    SelectionConfig,
    run_pipeline,
)
from src.services.quant.global_strategy_adapters import (
    adapt_four_price_rows,
    adapt_positions,
)
from src.services.quant.global_strategy_bridge import (
    SignalDeduplicator,
    build_iteration_review,
)
from src.services.quant.global_strategy_dispatch import (
    StrategyAlertDispatcher,
)
from src.services.quant.global_strategy_shadow import (
    ShadowRecord,
    record_shadow,
    replay_and_review,
    settle_outcome,
)
from src.services.quant.global_strategy_state import (
    JsonFileStateStore,
    StateStore,
    advance_peaks,
    sync_position_with_state,
)

_DISPATCH_ENV = "GLOBAL_STRATEGY_DISPATCH_ENABLED"
_DATA_DIR_ENV = "GLOBAL_STRATEGY_DATA_DIR"


def _default_data_dir() -> Path:
    """默认状态目录：项目根/data/global_strategy（可由环境变量覆盖）。"""
    override = os.environ.get(_DATA_DIR_ENV)
    if override:
        return Path(override).expanduser()
    # __file__ = <root>/src/services/quant/global_strategy_runtime.py
    return Path(__file__).resolve().parents[2] / "data" / "global_strategy"


def dispatch_enabled_from_env() -> bool:
    """服务端落地总闸：默认关闭，只有显式设为 1/true/yes/on 才打开。"""
    return str(os.environ.get(_DISPATCH_ENV, "")).strip().lower() in {"1", "true", "yes", "on"}


class _JsonBlobStore:
    """带锁的 JSON blob 存储，原子替换写入，损坏时视作空但不破坏原文件。"""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._lock = threading.RLock()
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def load(self, default: Any) -> Any:
        with self._lock:
            if not self.path.exists():
                return default
            try:
                with self.path.open("r", encoding="utf-8") as fh:
                    data = json.load(fh)
            except (OSError, ValueError):
                return default
            return data if isinstance(data, type(default)) else default

    def save(self, data: Any) -> None:
        with self._lock:
            fd, tmp = tempfile.mkstemp(prefix=f".{self.path.stem}_", suffix=".json", dir=str(self.path.parent))
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(data, fh, ensure_ascii=False, indent=2)
                    fh.flush()
                    os.fsync(fh.fileno())
                os.replace(tmp, self.path)
            finally:
                if os.path.exists(tmp):  # pragma: no cover - 异常清理
                    os.unlink(tmp)


@dataclass
class CycleResult:
    """一次策略周期的不可变快照（可直接序列化给 API）。"""

    cycle_id: str
    target_date: Optional[str]
    status: str
    pipeline: dict[str, Any]
    review: dict[str, Any]
    shadow_ids: list[str] = field(default_factory=list)
    dispatch: list[dict[str, Any]] = field(default_factory=list)
    dispatch_requested: bool = False
    dispatch_executed: bool = False
    created_at_ms: int = 0
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class StrategyRuntime:
    """选股→盯盘→止盈止损→影子→复盘的唯一编排入口。"""

    def __init__(
        self,
        *,
        data_dir: Optional[os.PathLike | str] = None,
        state_store: Optional[StateStore] = None,
        dispatcher_factory: Optional[Callable[[bool, Optional[str]], StrategyAlertDispatcher]] = None,
        dispatch_enabled: Optional[bool] = None,
        cooldown_seconds: float = 300.0,
        clock: Any = None,
    ) -> None:
        self.data_dir = Path(data_dir) if data_dir is not None else _default_data_dir()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.state_store: StateStore = state_store or JsonFileStateStore(
            str(self.data_dir / "peak_state.json")
        )
        self._shadows = _JsonBlobStore(self.data_dir / "shadow_records.json")
        self._cycles = _JsonBlobStore(self.data_dir / "cycles.json")
        self._dispatcher_factory = dispatcher_factory
        self._dispatch_enabled = (
            dispatch_enabled_from_env() if dispatch_enabled is None else bool(dispatch_enabled)
        )
        self._clock = clock or time.time
        self._dedup = SignalDeduplicator(cooldown_seconds)

    # ------------------------------------------------------------------
    # 内部工具
    # ------------------------------------------------------------------
    @staticmethod
    def _default_dispatcher(authorized: bool, target_date: Optional[str]) -> StrategyAlertDispatcher:
        # 延迟导入：避免无 DB 环境下导入本模块即触发存储层初始化。
        from src.services.alert_service import AlertService

        return StrategyAlertDispatcher(
            lambda: AlertService(), authorized=authorized, target_date=target_date
        )

    def _make_dispatcher(self, authorized: bool, target_date: Optional[str]) -> StrategyAlertDispatcher:
        factory = self._dispatcher_factory or self._default_dispatcher
        return factory(authorized, target_date)

    @staticmethod
    def _cycle_id(now_ms: int) -> str:
        stamp = datetime.fromtimestamp(now_ms / 1000.0).strftime("%Y%m%d%H%M%S")
        return f"gs-{stamp}-{uuid.uuid4().hex[:6]}"

    def _shadow_wrappers(self) -> list[dict[str, Any]]:
        return [w for w in self._shadows.load([]) if isinstance(w, dict)]

    def pending_shadow_wrappers(self) -> list[dict[str, Any]]:
        """未回填的影子记录（供 T+1 自动结算扫描，不暴露私有存储）。"""
        return [
            w for w in self._shadow_wrappers()
            if (w.get("record") or {}).get("outcome") is None
        ]

    # ------------------------------------------------------------------
    # 一个完整策略周期
    # ------------------------------------------------------------------
    def run_cycle(
        self,
        *,
        four_price_rows: Sequence[Mapping[str, Any]] = (),
        positions: Sequence[Mapping[str, Any]] = (),
        candidates: Optional[Sequence[Mapping[str, Any]]] = None,
        quotes: Optional[Mapping[str, Mapping[str, Any]]] = None,
        features: Optional[Mapping[str, Mapping[str, Any]]] = None,
        frames: Optional[Mapping[str, Any]] = None,
        predicted_by_code: Optional[Mapping[str, Mapping[str, Any]]] = None,
        target_date: Optional[str] = None,
        dry_run: bool = True,
        authorized: bool = False,
        selection_config: Optional[SelectionConfig] = None,
        monitor_config: Optional[MonitorConfig] = None,
        exit_config: Optional[ExitConfig] = None,
        note: str = "",
    ) -> CycleResult:
        """执行一个策略周期（默认只预览，不建规则、不下单）。

        ``authorized=True`` 且 ``dry_run=False`` 仍不够——必须同时满足服务端
        ``dispatch_enabled``（环境变量或构造参数），否则自动降级为 dry_run 并在
        结果里用 ``dispatch_requested / dispatch_executed`` 明示差异。
        """
        now_ms = int(self._clock() * 1000)
        cycle_id = self._cycle_id(now_ms)

        # 1) 数据适配 + 峰值状态回填（只上移，防后退）
        adapted_candidates = (
            list(candidates)
            if candidates is not None
            else adapt_four_price_rows(four_price_rows, target_date=target_date)
        )
        adapted_positions = [
            sync_position_with_state(p, self.state_store.get(str(p.get("stock_code") or "").strip()))
            for p in adapt_positions(positions, quotes=quotes, feature=features)
        ]

        # 2) P0 闭环
        pipeline = run_pipeline(
            adapted_candidates,
            adapted_positions,
            selection_config=selection_config,
            monitor_config=monitor_config,
            exit_config=exit_config,
            target_date=target_date,
            frames=frames,
        )

        # 3) 冷却去重（抑制量必须进入复盘，否则误报率被低估）
        accepted, suppressed = self._dedup.filter(pipeline.monitor_signals)

        # 4) HLC 峰值推进 + 影子记录（此时 outcome 必为空）
        decisions_by_code = {
            str(d.stock_code or "").strip(): d for d in pipeline.exit_decisions
        }
        predicted_by_code = predicted_by_code or {}
        wrappers = self._shadow_wrappers()
        shadow_ids: list[str] = []
        for pos in adapted_positions:
            code = str(pos.get("stock_code") or "").strip()
            if not code:
                continue
            decision = decisions_by_code.get(code)
            advance_peaks(
                code,
                pos.get("high"),
                pos.get("low"),
                pos.get("last_price"),
                store=self.state_store,
                prev_stop=decision.dynamic_stop if decision else None,
                prev_target=decision.dynamic_target if decision else None,
                now_ms=now_ms,
                meta={"cycle_id": cycle_id},
            )
            rec = record_shadow(
                code,
                signals=accepted,
                exit_decision=decision,
                predicted=predicted_by_code.get(code),
                prev_close=pos.get("prev_close"),
                target_date=target_date or pipeline.selection.target_date,
                note=note,
            )
            sid = f"{cycle_id}:{code}"
            shadow_ids.append(sid)
            wrappers.append({"cycle_id": cycle_id, "shadow_id": sid, "record": rec.to_dict()})

        # 5) 落地（默认 dry-run；双门未同时满足则强制降级）
        requested = bool(authorized) and not bool(dry_run)
        executed = requested and self._dispatch_enabled
        dispatcher = self._make_dispatcher(executed, target_date)
        dispatch_results = dispatcher.dispatch_signals(accepted, dry_run=not executed)
        dispatch_results += dispatcher.dispatch_decisions(pipeline.exit_decisions, dry_run=not executed)
        dispatch_payload = [r.to_dict() for r in dispatch_results]

        # 6) 复盘 + 持久化
        review = build_iteration_review(
            pipeline, dedup_suppressed=len(suppressed)
        )
        review["dispatch"] = {
            "requested": requested,
            "executed": executed,
            "server_gate": self._dispatch_enabled,
            "by_mode": {
                mode: sum(1 for r in dispatch_results if r.mode == mode)
                for mode in ("dry_run", "created", "duplicate", "skipped", "error")
            },
        }

        result = CycleResult(
            cycle_id=cycle_id,
            target_date=target_date or pipeline.selection.target_date,
            status=pipeline.status,
            pipeline=pipeline.to_dict(),
            review=review,
            shadow_ids=shadow_ids,
            dispatch=dispatch_payload,
            dispatch_requested=requested,
            dispatch_executed=executed,
            created_at_ms=now_ms,
            note=note,
        )
        self._shadows.save(wrappers)
        cycles = self._cycles.load([])
        cycles.append(result.to_dict())
        self._cycles.save(cycles)
        return result

    # ------------------------------------------------------------------
    # 事后回填与复盘
    # ------------------------------------------------------------------
    def settle_cycle(
        self,
        cycle_id: str,
        actual_by_code: Mapping[str, Mapping[str, Any]],
        *,
        hit_signals_by_code: Optional[Mapping[str, Sequence[str]]] = None,
        missed_signals_by_code: Optional[Mapping[str, Sequence[str]]] = None,
        unverified_signals_by_code: Optional[Mapping[str, Sequence[str]]] = None,
        exit_verification_by_code: Optional[Mapping[str, Mapping[str, Any]]] = None,
        settled_at: Optional[int] = None,
    ) -> dict[str, Any]:
        """用 T+1 真实结果回填指定周期的影子记录（非破坏性、可重复调用）。

        未出现在 ``actual_by_code`` 的标的保持 pending，不会被臆造结果。
        命中/漏报/无证据身份与止盈止损验证由调用方显式给出，本模块不自行推断
        行情是否"命中"；``unverified_signals_by_code`` 中的信号不计入误报分母。
        """
        hit_signals_by_code = hit_signals_by_code or {}
        missed_signals_by_code = missed_signals_by_code or {}
        unverified_signals_by_code = unverified_signals_by_code or {}
        exit_verification_by_code = exit_verification_by_code or {}
        wrappers = self._shadow_wrappers()
        matched = [w for w in wrappers if str(w.get("cycle_id") or "") == cycle_id]
        if not matched:
            return {"error": "cycle_not_found", "cycle_id": cycle_id}

        changed = 0
        for w in matched:
            code = str((w.get("record") or {}).get("stock_code") or "").strip()
            actual = actual_by_code.get(code)
            if not actual:
                continue
            record = ShadowRecord.from_dict(w["record"])
            w["record"] = settle_outcome(
                record,
                actual,
                hit_signals=hit_signals_by_code.get(code),
                missed_signals=missed_signals_by_code.get(code),
                unverified_signals=unverified_signals_by_code.get(code),
                exit_verification=exit_verification_by_code.get(code),
                settled_at=settled_at,
            ).to_dict()
            changed += 1
        self._shadows.save(wrappers)
        all_records = [ShadowRecord.from_dict(w["record"]) for w in wrappers]
        return {
            "cycle_id": cycle_id,
            "matched": len(matched),
            "settled": changed,
            "pending": len(matched) - changed,
            "review": replay_and_review(all_records),
        }

    def review(self, *, cycle_id: Optional[str] = None) -> dict[str, Any]:
        """影子复盘：默认全量；可限定某个周期。"""
        wrappers = self._shadow_wrappers()
        if cycle_id:
            wrappers = [w for w in wrappers if str(w.get("cycle_id") or "") == cycle_id]
        records = [ShadowRecord.from_dict(w["record"]) for w in wrappers]
        review = replay_and_review(records)
        cycles = self._cycles.load([])
        review["cycles"] = {
            "total": len(cycles),
            "last": cycles[-1] if cycles else None,
        }
        return review

    def audit_log(self, *, limit: int = 50) -> list[dict[str, Any]]:
        """已执行周期的落地审计（按时间倒序，含 dry-run 校验结果）。"""
        cycles = self._cycles.load([])
        out: list[dict[str, Any]] = []
        for cycle in reversed(cycles):
            for item in cycle.get("dispatch") or []:
                out.append({
                    "cycle_id": cycle.get("cycle_id"),
                    "created_at_ms": cycle.get("created_at_ms"),
                    **item,
                })
        return out[:max(0, limit)]

    def state_snapshot(self) -> dict[str, Any]:
        return {code: s.to_dict() for code, s in self.state_store.all().items()}

    def list_cycles(self, *, limit: int = 20) -> list[dict[str, Any]]:
        cycles = self._cycles.load([])
        return list(reversed(cycles))[:max(0, limit)]


_RUNTIME: Optional[StrategyRuntime] = None
_RUNTIME_LOCK = threading.Lock()


def get_runtime() -> StrategyRuntime:
    """进程级单例：与 API/CLI 共享状态、影子记录与去重窗口。"""
    global _RUNTIME
    if _RUNTIME is None:
        with _RUNTIME_LOCK:
            if _RUNTIME is None:
                _RUNTIME = StrategyRuntime()
    return _RUNTIME


def reset_runtime(instance: Optional[StrategyRuntime] = None) -> None:
    """测试注入点；生产不要调用（会丢失进程内去重窗口）。"""
    global _RUNTIME
    with _RUNTIME_LOCK:
        _RUNTIME = instance


__all__ = [
    "CycleResult", "StrategyRuntime", "get_runtime", "reset_runtime",
    "dispatch_enabled_from_env",
]
