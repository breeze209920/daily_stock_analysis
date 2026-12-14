# -*- coding: utf-8 -*-
"""P5 生产调度接入：把 P4 策略周期挂进 RuntimeSchedulerService 的后台任务链。

安全边界（与 P2/P4 一致）
--------------------------
* **调度只做预览**：固定 ``dry_run=True, authorized=False``，永远不建 Alert 规则、
  不下单。若需要正式落地，必须由调用方在 API 侧显式授权且服务端总闸打开。
* **默认只取选股候选**：四价榜 ``export_rows(tier='strict', accuracy='high')`` 是
  只读台账；持仓需要 account_id/user_id 权限，调度器**不擅自挑账户**，故默认
  ``positions=[]``。需要逐票盯盘/止盈止损的部署方请注入自己的 input_provider。
* **异常不外抛**：后台任务失败只记 last_result 与 warning，绝不杀死 API 进程。
* **默认关闭**：``GLOBAL_STRATEGY_SCHEDULE_ENABLED`` 默认 false，未显式打开时
  build 函数返回空列表。
* **回填独立开关**：``GLOBAL_STRATEGY_SETTLEMENT_ENABLED`` 默认 false；打开后在
  周期任务末尾用真实日线回填到期影子，仍严格 T+1（不回填当日），不建规则。
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Callable, Dict, List, Mapping, Optional

from src.services.quant.global_strategy_runtime import StrategyRuntime, get_runtime
from src.services.quant.global_strategy_settlement import (
    DbActualBarProvider,
    settle_due_cycles,
)

logger = logging.getLogger(__name__)

TASK_NAME = "global_strategy"
_DEFAULT_INTERVAL_MINUTES = 30


def default_input_provider() -> Dict[str, Any]:
    """只读默认输入：全市场高精度四价榜候选 + 空持仓（不选账户、不下单）。

    台账读取失败时由 ``export_rows`` 内部降级为 ``rows=[]``，这里不抛异常。
    """
    from src.services.ledger_four_price_rank import export_rows

    payload = export_rows(tier="strict", accuracy="high", basis="composite") or {}
    return {
        "four_price_rows": list(payload.get("rows") or []),
        "positions": [],
        "target_date": payload.get("target_date"),
        "note": "scheduled:selection_only",
    }


class GlobalStrategyScheduleTask:
    """可注入取数器的周期任务；每次运行只产出 dry-run 结果。"""

    def __init__(
        self,
        *,
        runtime: Optional[StrategyRuntime] = None,
        input_provider: Optional[Callable[[], Mapping[str, Any]]] = None,
        settlement_enabled: bool = False,
        settlement_max_cycles: int = 50,
    ) -> None:
        self._runtime = runtime
        self._input_provider = input_provider
        self._settlement_enabled = bool(settlement_enabled)
        self._settlement_max_cycles = max(1, min(int(settlement_max_cycles or 1), 200))
        self._lock = threading.Lock()
        self._last_result: Dict[str, Any] = {"status": "never_run"}

    @property
    def last_result(self) -> Dict[str, Any]:
        with self._lock:
            return dict(self._last_result)

    def set_input_provider(self, provider: Optional[Callable[[], Mapping[str, Any]]]) -> None:
        """部署方注入含持仓/行情/预测的完整取数器；传 None 恢复只读默认。"""
        with self._lock:
            self._input_provider = provider

    def configure_settlement(self, enabled: bool, max_cycles: int = 50) -> None:
        """由构建入口同步回填开关；禁止在后台循环里热改配置。"""
        with self._lock:
            self._settlement_enabled = bool(enabled)
            self._settlement_max_cycles = max(1, min(int(max_cycles or 1), 200))

    def run_once(self) -> Dict[str, Any]:
        """调度入口：固定预览模式，异常留痕但不外抛。"""
        runtime = self._runtime or get_runtime()
        try:
            provider = self._input_provider or default_input_provider
            payload = dict(provider() or {})
            rows = list(payload.get("four_price_rows") or payload.get("candidates") or [])
            result = runtime.run_cycle(
                four_price_rows=rows,
                positions=list(payload.get("positions") or []),
                quotes=payload.get("quotes"),
                features=payload.get("features"),
                predicted_by_code=payload.get("predicted_by_code"),
                target_date=payload.get("target_date"),
                dry_run=True,
                authorized=False,
                note=str(payload.get("note") or "scheduled"),
            )
            summary = {
                "status": "ok",
                "cycle_id": result.cycle_id,
                "pipeline_status": result.status,
                "candidates": len(rows),
                "selected": len((result.pipeline.get("selection") or {}).get("pool") or []),
                "signals": len(result.pipeline.get("monitor_signals") or []),
                "dispatch_executed": result.dispatch_executed,
            }
            if self._settlement_enabled:
                try:
                    settled = settle_due_cycles(
                        runtime,
                        provider=DbActualBarProvider(),
                        max_cycles=self._settlement_max_cycles,
                    )
                    summary["settlement"] = {
                        "status": "ok",
                        "processed_cycles": settled.get("processed_cycles", 0),
                        "settled_records": settled.get("settled_records", 0),
                        "pending_records": settled.get("pending_records", 0),
                        "errors": len(settled.get("errors") or []),
                    }
                except Exception as exc:  # noqa: BLE001 - 回填失败不破坏周期结果
                    summary["settlement"] = {
                        "status": "error",
                        "error": f"{type(exc).__name__}: {str(exc)[:200]}",
                    }
                    logger.warning("[GlobalStrategy] scheduled settlement failed: %s", exc)
        except Exception as exc:  # noqa: BLE001 - 后台任务不得杀死 API 进程
            summary = {"status": "error", "error": f"{type(exc).__name__}: {str(exc)[:200]}"}
            logger.warning("[GlobalStrategy] scheduled cycle failed: %s", exc)

        with self._lock:
            self._last_result = summary
        return dict(summary)


_TASK: Optional[GlobalStrategyScheduleTask] = None
_TASK_LOCK = threading.Lock()


def get_schedule_task() -> GlobalStrategyScheduleTask:
    """进程级单例：让 scheduler 缓存的任务对象与状态查询拿到同一实例。"""
    global _TASK
    if _TASK is None:
        with _TASK_LOCK:
            if _TASK is None:
                _TASK = GlobalStrategyScheduleTask()
    return _TASK


def reset_schedule_task(task: Optional[GlobalStrategyScheduleTask] = None) -> None:
    """测试注入点；生产不要调用。"""
    global _TASK
    with _TASK_LOCK:
        _TASK = task


def interval_seconds(config: Any) -> int:
    """从 config 读取轮询间隔（分钟），非法值回落默认并夹在 [1, 1440]。"""
    raw = getattr(config, "global_strategy_schedule_interval_minutes", _DEFAULT_INTERVAL_MINUTES)
    try:
        minutes = int(raw)
    except (TypeError, ValueError):
        minutes = _DEFAULT_INTERVAL_MINUTES
    return max(1, min(1440, minutes)) * 60


def build_global_strategy_background_tasks(
    config: Any,
    *,
    config_provider: Optional[Callable[[], Any]] = None,
) -> List[Dict[str, Any]]:
    """给 RuntimeSchedulerService 的后台任务列表（未开启时返回空）。"""
    del config_provider  # 接口对齐其它 background task builder，本任务不需要重载配置
    if not getattr(config, "global_strategy_schedule_enabled", False):
        return []
    task = get_schedule_task()
    task.configure_settlement(
        getattr(config, "global_strategy_settlement_enabled", False),
        getattr(config, "global_strategy_settlement_max_cycles", 50),
    )
    return [{
        "task": task.run_once,
        "interval_seconds": interval_seconds(config),
        "run_immediately": False,
        "name": TASK_NAME,
    }]


__all__ = [
    "GlobalStrategyScheduleTask", "default_input_provider", "get_schedule_task",
    "reset_schedule_task", "interval_seconds", "build_global_strategy_background_tasks",
]
