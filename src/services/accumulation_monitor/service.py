# -*- coding: utf-8 -*-
"""吸筹秒级监控服务：关注池 → 吸筹分析 → 实时快照 → 动作评测 → 留痕 + 通知。

线程模型与交易监控一致（API 进程内单实例守护线程，交易时段按间隔跑，异常自愈）。
与交易监控的差别：
- 评测对象是「现价 vs 吸筹区间」的动作，不是 LC 幅度；
- 吸筹分析来自 CapitalAccumulationService（日线慢变量，进程内缓存 30s），
  快照复用交易监控的 TencentSnapshotProvider，秒级变化的是现价位置。

只读，不写业务库。提醒写独立 JSONL，强动作走统一提醒总线。
"""

from __future__ import annotations

import logging
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Deque, Dict, List, Optional

from src.services import monitor_alert_bus
from src.services.accumulation_monitor import journal
from src.services.accumulation_monitor.config import AccumMonitorConfig, load_config
from src.services.accumulation_monitor.engine import (
    LEVEL_CRITICAL,
    LEVEL_INFO,
    LEVEL_RANK,
    evaluate_action,
)
from src.services.capital_accumulation import get_service as get_accumulation_service
from src.services.trading_monitor.snapshot import TencentSnapshotProvider
from src.services.trading_monitor.universe import UniverseProvider

logger = logging.getLogger(__name__)

_CN_TZ = timezone(timedelta(hours=8))

_SERVICE: Optional["AccumulationMonitorService"] = None
_SERVICE_LOCK = threading.Lock()
_THREAD: Optional[threading.Thread] = None
_STOP = threading.Event()
_THREAD_LOCK = threading.Lock()


def _iso(ts: Optional[float]) -> Optional[str]:
    if not ts:
        return None
    return datetime.fromtimestamp(ts, _CN_TZ).strftime("%Y-%m-%d %H:%M:%S")


def is_trading_session(now: Optional[datetime] = None) -> bool:
    from data_provider.base import cn_is_trading_session

    return cn_is_trading_session(now)


class AccumulationMonitorService:
    def __init__(
        self,
        config: Optional[AccumMonitorConfig] = None,
        *,
        provider: Optional[Any] = None,
        now_provider: Callable[[], float] = time.time,
        universe_provider: Optional[UniverseProvider] = None,
        accumulation_service: Optional[Any] = None,
    ) -> None:
        self.config = config or load_config()
        self.provider = provider or TencentSnapshotProvider(
            chunk_size=self.config.snapshot_chunk_size,
            max_workers=self.config.snapshot_workers,
            timeout_s=self.config.request_timeout_s,
        )
        self.now_provider = now_provider
        self.universe_provider = universe_provider or UniverseProvider(self.config)  # type: ignore[arg-type]
        self.accumulation_service = accumulation_service or get_accumulation_service()
        self._lock = threading.RLock()
        self._last_action: Dict[str, str] = {}
        self._last_emit_at: Dict[tuple, float] = {}
        self._recent: Deque[Dict[str, Any]] = deque(maxlen=300)
        self._session_active = False
        self._latest: Dict[str, Any] = self._empty_state()

    def _empty_state(self) -> Dict[str, Any]:
        return {
            "enabled": self.config.enabled,
            "session_active": False,
            "universe_mode": self.config.universe_mode,
            "universe": 0,
            "analyzed": 0,
            "actions": {"zone_break": 0, "zone_breakout": 0, "zone_touch": 0},
            "signals": [],
            "watch_universe": None,
            "data_age_ms": None,
            "last_run_at": None,
            "interval_ms": self.config.interval_ms,
            "error": None,
            "note": "吸筹监控默认关闭；DSA_ACCUM_MONITOR_ENABLED=true 后交易时段自动运行",
        }

    def latest(self) -> Dict[str, Any]:
        with self._lock:
            payload = dict(self._latest)
            payload["signals"] = list(self._latest.get("signals") or [])
            payload["actions"] = dict(self._latest.get("actions") or {})
            payload["session_active"] = self._session_active
            payload["enabled"] = self.config.enabled
            return payload

    def recent_alerts(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock:
            return list(self._recent)[-limit:]

    def journal_alerts(self, limit: int = 50) -> List[Dict[str, Any]]:
        return journal.tail(self.config.alert_log_path, limit)

    def run_once(self) -> Dict[str, Any]:
        if not self.config.enabled:
            return self.latest()

        # 吸筹监控不需要预测四价作为前提，直接用关注池代码。
        watch = self.universe_provider.get()
        codes = list(watch.codes)
        if watch.mode != "focused":
            # all 模式：回退到当日预测池代码，避免无界全市场扫描。
            from src.services.trading_monitor.predictions import load_predictions

            _, predictions, _, _ = load_predictions()
            codes = list(predictions.keys())

        if not codes:
            with self._lock:
                self._latest.update({"enabled": True, "universe": 0, "analyzed": 0,
                                     "watch_universe": watch.as_dict(),
                                     "last_run_at": _iso(self.now_provider())})
            return self.latest()

        snapshot = self.provider.fetch(codes)
        now_ts = self.now_provider()
        age_ms = snapshot.age_ms(now_ts)

        results: List[Dict[str, Any]] = []
        for code in codes:
            quote = snapshot.quotes.get(code)
            if not quote or quote.get("price") is None:
                continue
            try:
                analysis = self.accumulation_service.analyze(code, include_realtime=True)
            except Exception as exc:  # noqa: BLE001 - 单只分析失败不影响其余
                logger.debug("[AccumMonitor] %s 吸筹分析失败: %s", code, exc)
                continue
            item = evaluate_action(analysis, quote.get("price"), self.config)
            if item is None:
                continue
            item["stock_name"] = quote.get("name") or ""
            item["stock_code"] = code
            item["watch_source"] = watch.sources.get(code, "")
            item["data_age_ms"] = int(age_ms) if age_ms is not None else None
            item["snapshot_at"] = snapshot.fetched_at
            results.append(item)

        self._emit_alerts(results, now_ts)
        state = self._build_state(results, watch, snapshot, age_ms, now_ts)
        with self._lock:
            self._latest = state
        return self.latest()

    def _emit_alerts(self, results: List[Dict[str, Any]], now_ts: float) -> int:
        emitted = 0
        for item in results:
            rank = int(item.get("level_rank") or 0)
            if rank <= LEVEL_RANK[LEVEL_INFO]:
                continue  # info 级只在面板显示，不发通知/留痕（降噪）
            code = item["stock_code"]
            action = item["action"]
            level = item["level"]
            key = (code, action, level)
            with self._lock:
                last_action = self._last_action.get(code)
                last_at = self._last_emit_at.get(key, 0.0)
                # 结构失效(critical)等级最高，不受低等级冷却压制
                if rank < LEVEL_RANK.get(last_action or "", 0):
                    continue
                if rank == LEVEL_RANK.get(last_action or "", 0) and now_ts - last_at < self.config.cooldown_seconds:
                    continue
                self._last_action[code] = level
                self._last_emit_at[key] = now_ts
            record = {
                "triggered_at": _iso(now_ts),
                "source": "accumulation_monitor",
                "stock_code": code,
                "stock_name": item.get("stock_name"),
                "watch_source": item.get("watch_source") or "",
                "action": action,
                "level": level,
                "grade": item.get("grade"),
                "price": item.get("price"),
                "zone_low": item.get("zone_low"),
                "zone_high": item.get("zone_high"),
                "duration_days": item.get("duration_days"),
                "reasons": item.get("reasons"),
                "data_age_ms": item.get("data_age_ms"),
            }
            with self._lock:
                self._recent.append(record)
            journal.append(self.config.alert_log_path, record)
            title = f"吸筹{'结构失效' if level == LEVEL_CRITICAL else '异动'} | {item.get('stock_name') or ''}（{code}）"
            content = "；".join(item.get("reasons") or [])
            monitor_alert_bus.emit(
                source="accumulation_monitor",
                code=code,
                name=item.get("stock_name") or "",
                title=title,
                content=content,
                level=level,
                action=action,
                notify=self.config.notify_strong,
            )
            emitted += 1
        return emitted

    def _build_state(
        self,
        results: List[Dict[str, Any]],
        watch: Any,
        snapshot: Any,
        age_ms: Optional[float],
        now_ts: float,
    ) -> Dict[str, Any]:
        counts = {"zone_break": 0, "zone_breakout": 0, "zone_touch": 0}
        for item in results:
            action = item.get("action")
            if action in counts:
                counts[action] += 1
        ranked = sorted(results, key=lambda x: (int(x.get("level_rank") or 0), x.get("price") or 0), reverse=True)
        state = self._empty_state()
        state.update({
            "enabled": True,
            "session_active": True,
            "universe": len(watch.codes),
            "analyzed": len(results),
            "actions": counts,
            "signals": ranked[: self.config.max_items],
            "watch_universe": watch.as_dict(),
            "data_age_ms": int(age_ms) if age_ms is not None else None,
            "last_run_at": _iso(now_ts),
            "error": snapshot.error,
        })
        return state


# ── 进程级单例与启动入口 ────────────────────────────────────────────────
def get_service() -> AccumulationMonitorService:
    global _SERVICE
    with _SERVICE_LOCK:
        if _SERVICE is None:
            _SERVICE = AccumulationMonitorService()
        return _SERVICE


def reset_service_for_tests(service: Optional[AccumulationMonitorService]) -> None:
    global _SERVICE
    with _SERVICE_LOCK:
        _SERVICE = service


def start_accumulation_monitor() -> Optional[threading.Thread]:
    config = load_config()
    if not config.enabled:
        logger.info("[AccumMonitor] 未启用（DSA_ACCUM_MONITOR_ENABLED != true），跳过")
        return None
    global _THREAD
    with _THREAD_LOCK:
        if _THREAD is not None and _THREAD.is_alive():
            return _THREAD
        _STOP.clear()
        service = get_service()
        service.config = config
        # 关注池 provider 持有构造时的 config；仅换 service.config 不重建它，
        # universe_mode / 缓存 TTL 会继续用旧值（focused 开关可能不生效）。
        if getattr(service.universe_provider, "config", None) is not config:
            service.universe_provider = UniverseProvider(config)
        interval = max(0.2, config.interval_ms / 1000.0)
        idle = max(5.0, float(config.idle_seconds))

        def _loop() -> None:
            logger.info("[AccumMonitor] 线程已启动：间隔 %.2fs", interval)
            while not _STOP.is_set():
                if not is_trading_session():
                    with service._lock:
                        service._session_active = False
                    _STOP.wait(idle)
                    continue
                with service._lock:
                    service._session_active = True
                tick = time.monotonic()
                try:
                    service.run_once()
                except Exception as exc:  # noqa: BLE001
                    logger.warning("[AccumMonitor] 本轮评测失败: %s", exc)
                elapsed = time.monotonic() - tick
                _STOP.wait(max(0.05, interval - elapsed))

        _THREAD = threading.Thread(target=_loop, daemon=True, name="accum-monitor")
        _THREAD.start()
        return _THREAD


def stop_accumulation_monitor() -> None:
    _STOP.set()
    with _THREAD_LOCK:
        thread = _THREAD
    if thread is not None:
        thread.join(timeout=2.0)
