# -*- coding: utf-8 -*-
"""模块自动验收的执行器：自检 → 自动修复 → 复检 → 审计留痕。

闭环顺序
    1. ``check_module`` 先出一次体检结论（before）；
    2. 只要不是全绿，就按问题项触发 ``repair`` 中对应的修复动作；
    3. 再体检一次（after），这才是对外暴露的状态；
    4. 整轮写入 ``data/acceptance/audit_YYYYMMDD.jsonl``，同时打结构化日志。

可追溯性
    审计行保留 before/after 的完整 checks、每个修复动作的 ``ok/skipped/detail`` 与
    ``run_id``；``GET /api/v1/acceptance/audit`` 按时间倒序读取，便于复盘某一轮到底
    修了什么、修完是否真的恢复。
"""

from __future__ import annotations

import json
import logging
import os
import threading
import uuid
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

from src.services.acceptance import repair as repair_mod
from src.services.acceptance.checks import MODULES, check_module

logger = logging.getLogger(__name__)

_STATUS_TTL_SECONDS = 30

_LOCK = threading.Lock()
_RUNNING: set = set()
_LAST_RUN_AT: Dict[str, datetime] = {}
_STATUS_CACHE: Dict[str, Dict[str, Any]] = {}
_SCHEDULER_STATE: Dict[str, Any] = {
    "started_at": None,
    "tick_seconds": None,
    "thread": None,
    "stop_event": None,
}

_REPAIR_FUNCS = {
    "market_ledger": repair_mod.repair_market_ledger,
    "next_day_prediction": repair_mod.repair_next_day_prediction,
}


def is_enabled() -> bool:
    return os.getenv("ACCEPTANCE_ENABLED", "true").strip().lower() in ("1", "true", "yes", "on")


def _audit_dir() -> Path:
    """审计目录（每次调用都读环境变量，便于按实例/按测试隔离落盘）。"""
    base = os.getenv("ACCEPTANCE_DATA_DIR") or str(Path(__file__).resolve().parents[3] / "data")
    return Path(base) / "acceptance"


def _audit_path(day: Optional[datetime] = None) -> Path:
    stamp = (day or datetime.now()).strftime("%Y%m%d")
    return _audit_dir() / f"audit_{stamp}.jsonl"


def _write_audit(record: Dict[str, Any]) -> None:
    try:
        _audit_dir().mkdir(parents=True, exist_ok=True)
        with _audit_path().open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")
    except Exception as exc:  # noqa: BLE001 - 审计失败不能反向打断验收
        logger.warning("[acceptance] 审计落盘失败: %s", exc)


def _brief(check: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "status": check.get("status"),
        "summary": check.get("summary"),
        "checks": check.get("checks") or [],
    }


def run_acceptance(
    module: str,
    *,
    trigger: str = "manual",
    allow_repair: bool = True,
) -> Dict[str, Any]:
    """跑一轮完整闭环（同步执行，可能因重算而耗时）。"""
    if module not in MODULES:
        raise ValueError(f"unknown acceptance module: {module}")

    run_id = f"{datetime.now().strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:6]}"
    started = datetime.now()
    before = check_module(module)

    actions: List[Dict[str, Any]] = []
    if allow_repair and before.get("status") != "ok":
        try:
            actions = _REPAIR_FUNCS[module](before) or []
        except Exception as exc:  # noqa: BLE001 - 修复异常要进审计，而不是让整轮消失
            actions = [
                {
                    "key": "repair",
                    "action": "repair",
                    "ok": False,
                    "skipped": False,
                    "detail": f"修复动作异常：{exc}",
                }
            ]

    after = check_module(module)
    finished = datetime.now()
    record = {
        "run_id": run_id,
        "module": module,
        "trigger": trigger,
        "started_at": started.isoformat(timespec="seconds"),
        "finished_at": finished.isoformat(timespec="seconds"),
        "duration_ms": int((finished - started).total_seconds() * 1000),
        "before": _brief(before),
        "repairs": actions,
        "after": _brief(after),
        "metrics": after.get("metrics") or {},
        "ok": after.get("status") == "ok",
    }
    _write_audit(record)

    status = dict(after)
    status["last_run_at"] = finished.isoformat(timespec="seconds")
    status["last_run_id"] = run_id
    status["repairs"] = actions
    status["trigger"] = trigger
    with _LOCK:
        _LAST_RUN_AT[module] = finished
        _STATUS_CACHE[module] = {"cached_at": finished, "payload": status}

    executed = [item for item in actions if not item.get("skipped")]
    logger.info(
        "[acceptance] run_id=%s module=%s trigger=%s before=%s after=%s repairs=%d executed=%d",
        run_id,
        module,
        trigger,
        before.get("status"),
        after.get("status"),
        len(actions),
        len(executed),
    )
    return record


def _cached_status(module: str, *, now: datetime) -> Dict[str, Any]:
    with _LOCK:
        cached = _STATUS_CACHE.get(module)
    if cached and (now - cached["cached_at"]).total_seconds() <= _STATUS_TTL_SECONDS:
        return dict(cached["payload"])
    status = check_module(module)
    with _LOCK:
        _STATUS_CACHE[module] = {"cached_at": now, "payload": status}
        last_run = _LAST_RUN_AT.get(module)
    status["last_run_at"] = last_run.isoformat(timespec="seconds") if last_run else None
    status["last_run_id"] = None
    status["repairs"] = []
    return status


def get_status() -> Dict[str, Any]:
    """对外状态：两模块的实时体检结论 + 修复结果 + 调度信息。"""
    now = datetime.now()
    modules = []
    for module in MODULES:
        status = _cached_status(module, now=now)
        status["running"] = module in _RUNNING
        modules.append(status)
    return {
        "modules": modules,
        "running": sorted(_RUNNING),
        "scheduler": {
            "started_at": _SCHEDULER_STATE.get("started_at"),
            "tick_seconds": _SCHEDULER_STATE.get("tick_seconds"),
            "alive": bool(getattr(_SCHEDULER_STATE.get("thread"), "is_alive", lambda: False)()),
            "enabled": is_enabled(),
        },
        "audit_dir": str(_audit_dir()),
        "checked_at": now.isoformat(timespec="seconds"),
    }


def list_audit(*, limit: int = 50, day: Optional[str] = None) -> List[Dict[str, Any]]:
    """按时间倒序返回最近若干轮审计记录（默认读当天文件）。"""
    limit = max(1, min(int(limit or 50), 500))
    path = _audit_path()
    if day:
        try:
            path = _audit_path(datetime.fromisoformat(f"{str(day)[:10]}T00:00:00"))
        except ValueError:
            pass
    if not path.exists():
        return []
    records: List[Dict[str, Any]] = []
    try:
        with path.open("r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    records.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError as exc:
        logger.warning("[acceptance] 读取审计失败: %s", exc)
        return []
    return list(reversed(records[-limit:]))


def _run_in_thread(module: str, *, trigger: str) -> None:
    try:
        run_acceptance(module, trigger=trigger)
    except Exception as exc:  # noqa: BLE001 - 后台线程必须活着
        logger.exception("[acceptance] 后台验收失败 module=%s: %s", module, exc)
    finally:
        with _LOCK:
            _RUNNING.discard(module)


def trigger_acceptance(module: str = "all", *, trigger: str = "manual") -> List[str]:
    """异步触发一轮验收（API / 面板按钮用），返回真正启动的模块列表。"""
    if not is_enabled():
        return []
    targets = list(MODULES) if module in ("all", "", None) else [module]
    started: List[str] = []
    for target in targets:
        if target not in MODULES:
            raise ValueError(f"unknown acceptance module: {target}")
        with _LOCK:
            if target in _RUNNING:
                continue
            _RUNNING.add(target)
        thread = threading.Thread(
            target=_run_in_thread,
            args=(target,),
            kwargs={"trigger": trigger},
            name=f"acceptance-{target}",
            daemon=True,
        )
        thread.start()
        started.append(target)
    return started


def start_acceptance_scheduler(
    *,
    tick_seconds: Optional[int] = None,
    stop_event: Optional[threading.Event] = None,
) -> Optional[threading.Thread]:
    """在 API 进程内周期执行两个模块的验收闭环。

    每个模块独立计时（默认 10 分钟一轮），一轮修不好下一轮会继续，不依赖人工点击；
    ``ACCEPTANCE_ENABLED=false`` 可整体关闭。
    """
    if not is_enabled():
        logger.info("[acceptance] 自动验收已按配置关闭（ACCEPTANCE_ENABLED=false）")
        return None
    try:
        interval = int(tick_seconds or os.getenv("ACCEPTANCE_TICK_SECONDS", "") or 600)
    except (TypeError, ValueError):
        interval = 600
    interval = max(60, interval)
    stop = stop_event or threading.Event()
    next_due: Dict[str, datetime] = {module: datetime.now() for module in MODULES}

    def _loop() -> None:
        while not stop.is_set():
            now = datetime.now()
            for module in MODULES:
                if now < next_due.get(module, now):
                    continue
                with _LOCK:
                    busy = module in _RUNNING
                    if not busy:
                        _RUNNING.add(module)
                next_due[module] = now + timedelta(seconds=interval)
                if busy:
                    logger.info("[acceptance] %s 上一轮仍在执行，跳过本轮", module)
                    continue
                thread = threading.Thread(
                    target=_run_in_thread,
                    args=(module,),
                    kwargs={"trigger": "scheduler"},
                    name=f"acceptance-{module}",
                    daemon=True,
                )
                thread.start()
            stop.wait(30)

    thread = threading.Thread(target=_loop, name="acceptance-scheduler", daemon=True)
    _SCHEDULER_STATE.update(
        {
            "started_at": datetime.now().isoformat(timespec="seconds"),
            "tick_seconds": interval,
            "thread": thread,
            "stop_event": stop,
        }
    )
    thread.start()
    logger.info("[acceptance] 自动验收调度已启动（每 %ds 一轮）", interval)
    return thread


def stop_acceptance_scheduler(*, timeout: float = 5.0) -> bool:
    """停止自动验收调度线程（供 lifespan shutdown / 测试隔离调用）。

    设置内部 stop_event 并等待调度线程退出；正在执行的修复子线程不受影响
    （它们是 daemon 线程，会随进程退出）。返回是否在 timeout 内退出。
    """
    stop = _SCHEDULER_STATE.get("stop_event")
    thread = _SCHEDULER_STATE.get("thread")
    if stop is None or thread is None or not thread.is_alive():
        return True
    stop.set()
    thread.join(timeout=timeout)
    return not thread.is_alive()
