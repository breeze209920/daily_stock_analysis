# -*- coding: utf-8 -*-
"""Runtime scheduler service for long-lived API/Web/Desktop processes."""

from __future__ import annotations

import _thread
import logging
import os
import threading
from dataclasses import dataclass
from datetime import date, datetime
from types import SimpleNamespace
from typing import Any, Callable, Dict, List, Optional, Set

from src.config import Config, get_config
from src.scheduler import Scheduler, normalize_schedule_times

logger = logging.getLogger(__name__)
CLI_SCHEDULER_OWNER_ENV = "DSA_CLI_SCHEDULER_OWNS_SCHEDULE"
RUNTIME_SCHEDULER_FORCE_ENABLED_ENV = "DSA_RUNTIME_SCHEDULER_FORCE_ENABLED"
RUNTIME_SCHEDULER_RUN_IMMEDIATELY_ENV = "DSA_RUNTIME_SCHEDULER_RUN_IMMEDIATELY"
RUNTIME_SCHEDULER_SUPPRESS_START_ENV = "DSA_RUNTIME_SCHEDULER_SUPPRESS_START"
RUNTIME_SCHEDULER_ARGS_ENV = "DSA_RUNTIME_SCHEDULER_ARGS"


# === main → api 同进程调度交接（审计 M9）===
@dataclass
class RuntimeSchedulerHandoff:
    """main.py 启动 Web 服务时交给 api.app 的调度器参数（进程内显式交接）。

    替代隐式 os.environ 写读 + JSON 双向序列化。``args`` 键集合即
    ``SCHEDULE_ARGS_OVERRIDE_KEYS``；``run_immediately`` 为 ``None`` 表示
    未显式指定（回落 config 默认）。旧 env 变量保留一个版本做兼容回落，
    废弃计划见 CHANGELOG。
    """

    suppress_start: bool = False
    force_enabled: bool = False
    run_immediately: Optional[bool] = None
    args: Dict[str, Any] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.args is None:
            self.args = {}


_RUNTIME_SCHEDULER_HANDOFF_LOCK = threading.Lock()
_RUNTIME_SCHEDULER_HANDOFF: Optional[RuntimeSchedulerHandoff] = None


def set_runtime_scheduler_handoff(handoff: RuntimeSchedulerHandoff) -> None:
    """main 写入交接参数（同进程，供 api.app 启动时取用）。"""
    global _RUNTIME_SCHEDULER_HANDOFF
    with _RUNTIME_SCHEDULER_HANDOFF_LOCK:
        _RUNTIME_SCHEDULER_HANDOFF = handoff


def pop_runtime_scheduler_handoff() -> Optional[RuntimeSchedulerHandoff]:
    """api.app 启动时取走交接参数（取后即清，与旧 env pop 语义一致）。"""
    global _RUNTIME_SCHEDULER_HANDOFF
    with _RUNTIME_SCHEDULER_HANDOFF_LOCK:
        handoff = _RUNTIME_SCHEDULER_HANDOFF
        _RUNTIME_SCHEDULER_HANDOFF = None
        return handoff


_RUNTIME_ANALYSIS_LOCK = threading.Lock()
_WAREHOUSE_REFRESH_LOCK = threading.Lock()
SCHEDULE_ARGS_OVERRIDE_KEYS = {
    "no_notify",
    "no_market_review",
    "dry_run",
    "force_run",
    "single_notify",
    "no_context_snapshot",
    "workers",
}


def run_with_global_analysis_lock(
    task_runner: Callable[[Config, Any, Optional[List[str]]], Any],
    config: Config,
    args: Any,
    stock_codes: Optional[List[str]] = None,
    *,
    blocking: bool = True,
) -> bool:
    """Execute a task while holding the shared runtime analysis lock."""
    if not _RUNTIME_ANALYSIS_LOCK.acquire(blocking=blocking):
        return False
    try:
        task_runner(config, args, stock_codes)
    finally:
        _RUNTIME_ANALYSIS_LOCK.release()
    return True


def _agent_event_monitor_interval_seconds(config: Config) -> int:
    """Return the validated Event Monitor polling interval in seconds."""
    interval_minutes = getattr(config, "agent_event_monitor_interval_minutes", 5)
    try:
        interval_minutes = max(1, int(interval_minutes))
    except (TypeError, ValueError):  # pragma: no cover - defensive branch
        logger.warning(
            "Invalid AGENT_EVENT_MONITOR_INTERVAL_MINUTES=%r; use fallback 5",
            interval_minutes,
        )
        interval_minutes = 5
    return interval_minutes * 60


def build_agent_event_monitor_background_tasks(
    config: Config,
    *,
    config_provider: Callable[[], Config],
) -> List[Dict[str, Any]]:
    """Build scheduler background tasks used by the runtime scheduler."""
    if not getattr(config, "agent_event_monitor_enabled", False):
        return []

    from src.services.alert_worker import AlertWorker

    interval_seconds = _agent_event_monitor_interval_seconds(config)
    try:
        alert_worker = AlertWorker(config_provider=config_provider, price_debounce_count=3)
    except Exception as exc:  # pragma: no cover - defensive branch  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
        logger.warning("Failed to initialize AlertWorker for event monitor: %s", exc)
        return []

    def event_monitor_task() -> None:
        stats = alert_worker.run_once()
        triggered_count = stats.get("triggered", 0)
        if triggered_count:
            logger.info("[EventMonitor] triggered %d alert(s)", triggered_count)

    return [{
        "task": event_monitor_task,
        "interval_seconds": interval_seconds,
        "run_immediately": True,
        "name": "agent_event_monitor",
    }]


class RuntimeSchedulerService:
    """Manage scheduled analysis inside the current API/Web/Desktop process."""

    def __init__(
        self,
        *,
        config_provider: Callable[[], Config] = get_config,
        task_runner: Optional[Callable[[Config, Any, Optional[List[str]]], Any]] = None,
        owns_schedule: Optional[bool] = None,
        force_enabled: bool = False,
        run_immediately_in_background: bool = False,
        background_tasks_provider: Optional[Callable[[Config], List[Dict[str, Any]]]] = None,
        schedule_args_overrides: Optional[Dict[str, Any]] = None,
    ) -> None:
        self._config_provider = config_provider
        self._task_runner = task_runner
        if owns_schedule is None:
            owns_schedule = os.getenv(CLI_SCHEDULER_OWNER_ENV, "").strip().lower() not in {
                "1",
                "true",
                "yes",
                "on",
            }
        self._owns_schedule = owns_schedule
        self._force_enabled = force_enabled
        self._run_immediately_in_background = run_immediately_in_background
        self._background_tasks_provider = background_tasks_provider
        self._schedule_args_overrides = {
            key: value
            for key, value in (schedule_args_overrides or {}).items()
            if key in SCHEDULE_ARGS_OVERRIDE_KEYS
        }
        self._background_task_cache: Dict[str, Dict[str, Any]] = {}
        self._background_task_registered_names: Set[str] = set()
        self._lock = threading.RLock()
        self._run_lock = _RUNTIME_ANALYSIS_LOCK
        self._scheduler: Optional[Scheduler] = None
        self._thread: Optional[threading.Thread] = None
        self._enabled = False
        self._last_run_at: Optional[str] = None
        self._last_success_at: Optional[str] = None
        self._last_error: Optional[str] = None
        self._last_skipped_at: Optional[str] = None
        self._last_skip_reason: Optional[str] = None

    def _make_schedule_args(self) -> SimpleNamespace:
        defaults = {
            "schedule": True,
            "no_run_immediately": True,
            "no_notify": False,
            "no_market_review": False,
            "dry_run": False,
            "force_run": False,
            "single_notify": False,
            "no_context_snapshot": False,
            "market_review": False,
            "serve": False,
            "serve_only": True,
            "stocks": None,
            "workers": None,
        }
        defaults.update(self._schedule_args_overrides)
        return SimpleNamespace(**defaults)

    def _reload_config(self) -> Config:
        # 已知组合根缝隙（审计 M14 残留）：_reload_runtime_config 连同 .env 重载簇
        # （_INITIAL_PROCESS_ENV / _RUNTIME_ENV_FILE_KEYS 等）是 main 的模块级状态，
        # 下沉属审计 M19 范围，需同步迁移 tests/test_main_schedule_mode.py 的 patch 目标。
        from main import _reload_runtime_config

        return _reload_runtime_config()

    def _record_analysis_busy_skip(self) -> None:
        self._last_skipped_at = datetime.now().isoformat()
        self._last_skip_reason = "analysis_already_running"
        logger.warning("Runtime scheduler skipped run: analysis already running")

    def _run_analysis_locked(self, stock_codes: Optional[List[str]]) -> None:
        try:
            config = self._reload_config()
            runner = self._task_runner
            if runner is None:
                # 已知组合根缝隙（审计 M14 残留）：run_scheduled_analysis 只是
                # main.run_full_analysis 的薄包装，下沉需先解耦编排器本身
                # （审计 M17 的"批量语义统一"），此处保留注入缺省。
                from main import run_scheduled_analysis

                runner = run_scheduled_analysis
            self._last_run_at = datetime.now().isoformat()
            result = runner(config, self._make_schedule_args(), stock_codes)
            if result is False:
                raise RuntimeError("runtime scheduled analysis reported failure")
            self._last_success_at = datetime.now().isoformat()
            self._last_error = None
        except Exception as exc:  # noqa: BLE001 - scheduled runs must not kill API process.
            self._last_error = str(exc)
            logger.exception("Runtime scheduled analysis failed: %s", exc)

    def _run_analysis_once(self, stock_codes: Optional[List[str]] = None) -> bool:
        if not self._run_lock.acquire(blocking=False):
            self._record_analysis_busy_skip()
            return False
        try:
            self._run_analysis_locked(stock_codes)
        finally:
            self._run_lock.release()
        return True

    def _current_times(self) -> List[str]:
        config = self._config_provider()
        return normalize_schedule_times(
            getattr(config, "schedule_times", None),
            fallback_time=getattr(config, "schedule_time", "18:00"),
        )

    def _current_sparrow_times(self, config: Config) -> List[str]:
        """返回麻雀战法尾盘自动跑池的每日触发时间（未启用时为空）。"""
        if not getattr(config, "sparrow_auto_screen_enabled", False):
            return []
        raw_time = str(getattr(config, "sparrow_auto_screen_time", "14:45") or "14:45").strip()
        return normalize_schedule_times([raw_time], fallback_time="14:45")

    def _current_recommendation_times(self, config: Config) -> List[str]:
        """返回股票推荐自动推送的每日触发时间（未启用时为空）。"""
        if not getattr(config, "recommendation_push_enabled", False):
            return []
        raw_time = str(getattr(config, "recommendation_push_time", "09:15") or "09:15").strip()
        return normalize_schedule_times([raw_time], fallback_time="09:15")

    def _run_custom_screen_once(self) -> None:
        try:
            import json
            import os
            import subprocess
            script_path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), 'src', 'services', 'daily_wencai_screen.py')
            subprocess.run(["python3", script_path], check=True)
            
            data_file = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), 'data', 'custom_screen.json')
            if os.path.exists(data_file):
                with open(data_file, encoding='utf-8') as f:
                    data = json.load(f)
                codes = [s.get("code") for s in data.get("stocks", []) if s.get("code")]
                if codes:
                    logger.info(f"[RuntimeScheduler] 准备自动分析自定义选股结果，共 {len(codes)} 只股票")
                    self._run_analysis_once(stock_codes=codes)
                    
            logger.info("[RuntimeScheduler] 自定义选股及自动分析执行完成")
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.error(f"[RuntimeScheduler] 自定义选股及自动分析执行失败: {e}")

    def _run_sparrow_screen_once(self) -> None:
        """执行一次麻雀战法尾盘自动跑池（含通知推送）。"""
        try:
            from src.services.sparrow_schedule import run_sparrow_screen_scheduled

            config = self._config_provider()
            notify = bool(getattr(config, "sparrow_auto_screen_notify", True))
            result = run_sparrow_screen_scheduled(notify=notify)
            logger.info(
                "[RuntimeScheduler] 麻雀战法自动跑池完成: status=%s candidates=%s",
                result.get("status"),
                result.get("final_stock_count"),
            )
        except Exception as exc:  # noqa: BLE001 - 单次失败不影响调度循环
            logger.exception("[RuntimeScheduler] 麻雀战法自动跑池失败: %s", exc)

    def _run_recommendation_push_once(self) -> None:
        """执行一次股票推荐自动推送。"""
        try:
            from src.services.recommendation_service import run_recommendation_push_scheduled

            run_recommendation_push_scheduled(notify=True)
            logger.info("[RuntimeScheduler] 股票推荐自动推送完成")
        except Exception as exc:  # noqa: BLE001
            logger.exception("[RuntimeScheduler] 股票推荐自动推送失败: %s", exc)

    def _current_warehouse_refresh_times(self, config: Config) -> List[str]:
        """返回数据仓盘后增量刷新的每日触发时间（未启用时为空）。"""
        if not getattr(config, "warehouse_refresh_enabled", False):
            return []
        raw_time = str(getattr(config, "warehouse_refresh_time", "15:35") or "15:35").strip()
        return normalize_schedule_times([raw_time], fallback_time="15:35")

    def _run_warehouse_refresh_once(self, *, allow_non_trading_day: bool = False) -> None:
        """盘后自动刷新 warehouse.duckdb（增量短窗口 + Baostock 换手率覆盖）。

        非交易日默认跳过；启动补跑会显式允许非交易日，以补齐上一交易日数据。
        任务较重，放入后台线程执行，避免阻塞调度循环。
        """
        try:
            from src.core.trading_calendar import is_market_open

            if not allow_non_trading_day:
                try:
                    if not is_market_open("cn", date.today()):
                        logger.info("[RuntimeScheduler] 非交易日，跳过数据仓盘后刷新")
                        return
                except Exception as exc:  # noqa: BLE001 - 交易日历异常时 fail-open 继续
                    logger.warning("[RuntimeScheduler] 交易日判断失败，按交易日处理: %s", exc)

            if not _WAREHOUSE_REFRESH_LOCK.acquire(blocking=False):
                logger.info("[RuntimeScheduler] 数据仓刷新已在运行，跳过重复任务")
                return

            def _job() -> None:
                try:
                    from scripts.build_daily_warehouse import run_incremental_refresh

                    cfg = self._config_provider()
                    workers = int(getattr(cfg, "warehouse_refresh_workers", 8) or 8)
                    retry_attempts = int(
                        getattr(cfg, "warehouse_refresh_retry_attempts", 2) or 0
                    )
                    retry_base_delay = float(
                        getattr(cfg, "warehouse_refresh_retry_base_delay", 2.0) or 0.0
                    )
                    result = run_incremental_refresh(
                        workers=workers,
                        retry_attempts=retry_attempts,
                        retry_base_delay=retry_base_delay,
                    )
                    logger.info(
                        "[RuntimeScheduler] 数据仓盘后刷新完成: ok=%s fail=%s retry_ok=%s bars=%s",
                        result.get("ok"),
                        result.get("fail"),
                        result.get("retry_ok"),
                        result.get("bars"),
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.exception("[RuntimeScheduler] 数据仓盘后刷新失败: %s", exc)
                finally:
                    _WAREHOUSE_REFRESH_LOCK.release()

            try:
                self._run_in_background_thread(_job)
            except Exception:
                _WAREHOUSE_REFRESH_LOCK.release()
                raise
        except Exception as exc:  # noqa: BLE001
            logger.exception("[RuntimeScheduler] 数据仓盘后刷新启动失败: %s", exc)

    def _maybe_schedule_warehouse_catch_up(self, config: Config) -> None:
        """服务启动后，仅在仓库未覆盖目标交易日时补跑一次增量刷新。"""
        if not bool(getattr(config, "warehouse_refresh_enabled", False)):
            return
        if not bool(getattr(config, "warehouse_refresh_startup_catch_up", True)):
            return

        def _probe() -> None:
            try:
                from scripts.build_daily_warehouse import get_warehouse_freshness

                freshness = get_warehouse_freshness()
            except Exception as exc:  # noqa: BLE001 - 启动补跑探测失败不影响主服务
                logger.warning("[RuntimeScheduler] 数据仓新鲜度检查失败: %s", exc)
                return
            if not freshness.get("refresh_required"):
                logger.info(
                    "[RuntimeScheduler] 数据仓已覆盖目标交易日 %s，无需启动补跑",
                    freshness.get("expected_trade_date"),
                )
                return
            logger.info(
                "[RuntimeScheduler] 数据仓最新完整交易日 %s 落后目标 %s，启动补跑",
                freshness.get("latest_complete_date"),
                freshness.get("expected_trade_date"),
            )
            self._run_warehouse_refresh_once(allow_non_trading_day=True)

        self._run_in_background_thread(_probe)

    def _current_market_quant_times(self, config: Config) -> List[str]:
        """返回全市场量化雷达开盘前预计算时间（默认 08:30）。"""
        if not bool(getattr(config, "market_quant_precompute_enabled", False)):
            return []
        raw_time = str(
            getattr(config, "market_quant_precompute_time", "08:30") or "08:30"
        ).strip() or "08:30"
        return normalize_schedule_times(raw_time, fallback_time="08:30")

    def _run_market_quant_precompute_once(self) -> None:
        """开盘前预计算全市场统计和次日模型，页面无需等待实时计算。"""
        try:
            from src.core.trading_calendar import is_market_open

            if not is_market_open("cn", date.today()):
                logger.info("[RuntimeScheduler] 非交易日，跳过全市场量化预计算")
                return

            def _job() -> None:
                try:
                    from src.services.market_quant_service import refresh_market_quant_snapshot

                    result = refresh_market_quant_snapshot(
                        force=True,
                        async_refresh=False,
                        refresh_warehouse=True,
                    )
                    logger.info(
                        "[RuntimeScheduler] 全市场量化预计算完成: date=%s universe=%s elapsed=%ss",
                        result.get("trade_date"),
                        result.get("universe_size"),
                        result.get("elapsed_seconds"),
                    )
                except Exception as exc:  # noqa: BLE001
                    logger.exception("[RuntimeScheduler] 全市场量化预计算失败: %s", exc)

            self._run_in_background_thread(_job)
        except Exception as exc:  # noqa: BLE001
            logger.exception("[RuntimeScheduler] 全市场量化预计算启动失败: %s", exc)

    def _current_jiayi_robot_times(self, config: Config) -> List[str]:
        """返回甲乙机器人每日触发时间（未启用时为空）。"""
        if not getattr(config, "jiayi_robot_enabled", False):
            return []
        raw_time = str(getattr(config, "jiayi_robot_time", "14:50") or "14:50").strip()
        return normalize_schedule_times([raw_time], fallback_time="14:50")
        
    def _run_jiayi_robot_once(self) -> None:
        """执行一次甲乙机器人完整流水线。"""
        try:
            from src.services.jiayi_robot import run_jiayi_robot_scheduled
            
            run_jiayi_robot_scheduled(notify=True)
            logger.info("[RuntimeScheduler] 甲乙机器人流水线完成")
        except Exception as exc: # noqa: BLE001
            logger.exception("[RuntimeScheduler] 甲乙机器人流水线失败: %s", exc)

    def _current_playbook_pre_market_times(self, config: Config) -> List[str]:
        """返回每日开盘前 30 分钟作战指引触发时间（默认 09:00）。"""
        if not getattr(config, "playbook_enabled", False):
            return []
        raw_time = str(getattr(config, "playbook_pre_market_time", "09:00") or "09:00").strip()
        return normalize_schedule_times([raw_time], fallback_time="09:00")

    def _run_playbook_pre_market_once(self) -> None:
        """09:00 自动生成并推送开盘前 30 分钟作战指引。"""
        try:
            from src.core.trading_calendar import is_market_open
            from src.services.pre_market_playbook_service import PreMarketPlaybookService

            if not is_market_open("cn", date.today()):
                logger.info("[RuntimeScheduler] 非交易日，跳过开盘前作战指引生成")
                return

            def _job() -> None:
                service = PreMarketPlaybookService()
                data = service.generate_pre_market_playbook()
                service.push_playbook_notification(data)
                logger.info("[RuntimeScheduler] 09:00 操盘作战指引自动生成并推送完成")

            self._run_in_background_thread(_job)
        except Exception as exc:  # noqa: BLE001
            logger.exception("[RuntimeScheduler] 09:00 操盘作战指引生成失败: %s", exc)

    def _current_playbook_auction_times(self, config: Config) -> List[str]:
        """返回每日集合竞价真实性评估触发时间（默认 09:26）。"""
        if not getattr(config, "playbook_enabled", False):
            return []
        raw_time = str(getattr(config, "playbook_auction_time", "09:26") or "09:26").strip()
        return normalize_schedule_times([raw_time], fallback_time="09:26")

    def _run_playbook_auction_once(self) -> None:
        """09:26 自动评估集合竞价溢价真实性。"""
        try:
            from src.core.trading_calendar import is_market_open
            from src.services.pre_market_playbook_service import PreMarketPlaybookService

            if not is_market_open("cn", date.today()):
                return

            def _job() -> None:
                service = PreMarketPlaybookService()
                service.evaluate_call_auction_authenticity()
                logger.info("[RuntimeScheduler] 09:26 集合竞价溢价真实性评估完成")

            self._run_in_background_thread(_job)
        except Exception as exc:  # noqa: BLE001
            logger.exception("[RuntimeScheduler] 集合竞价真实性评估失败: %s", exc)

    def _current_playbook_momentum_times(self, config: Config) -> List[str]:
        """返回每日开盘 15 分钟龙头承接评估触发时间（默认 09:45）。"""
        if not getattr(config, "playbook_enabled", False):
            return []
        raw_time = str(getattr(config, "playbook_momentum_time", "09:45") or "09:45").strip()
        return normalize_schedule_times([raw_time], fallback_time="09:45")

    def _run_playbook_momentum_once(self) -> None:
        """09:45 自动评估开盘初期龙头量能承接与虚高个股。"""
        try:
            from src.core.trading_calendar import is_market_open
            from src.services.pre_market_playbook_service import PreMarketPlaybookService

            if not is_market_open("cn", date.today()):
                return

            def _job() -> None:
                service = PreMarketPlaybookService()
                service.evaluate_opening_momentum()
                logger.info("[RuntimeScheduler] 09:45 开盘初期龙头量能承接评估完成")

            self._run_in_background_thread(_job)
        except Exception as exc:  # noqa: BLE001
            logger.exception("[RuntimeScheduler] 开盘初期量能评估失败: %s", exc)

    @staticmethod
    def _current_deviation_guard_times() -> List[str]:
        """开盘后预测偏差校验的固定触发时间（未启用时为空）。"""
        try:
            from src.services.prediction_deviation_guard import is_enabled, trigger_time_label
        except Exception:  # noqa: BLE001 - 可选模块缺失不影响其它调度
            return []
        if not is_enabled():
            return []
        return normalize_schedule_times([trigger_time_label()], fallback_time="09:55")

    @staticmethod
    def _run_deviation_guard_once() -> None:
        """09:55 固定校验一轮；时间窗/当日去重与 60s 轮询共用 guard 模块内锁。"""
        try:
            from src.services.prediction_deviation_guard import run_if_due

            stats = run_if_due(notify=True)
            reason = stats.get("skipped_reason")
            if reason:
                logger.debug("[DeviationGuard] 固定任务跳过: %s", reason)
            elif stats.get("alerts"):
                logger.info(
                    "[DeviationGuard] 固定任务告警 %d 条（critical %d / warn %d）",
                    stats.get("alerts"), stats.get("critical"), stats.get("warn"),
                )
        except Exception as exc:  # noqa: BLE001 - 单次失败不阻断调度器
            logger.warning("[DeviationGuard] 固定任务执行失败: %s", exc)

    def _is_schedule_enabled(self, config: Config) -> bool:
        return self._force_enabled or bool(getattr(config, "schedule_enabled", False))

    def _current_background_tasks(self, config: Config) -> List[Dict[str, Any]]:
        if self._background_tasks_provider is not None:
            return self._background_tasks_provider(config)
        tasks: List[Dict[str, Any]] = []
        tasks.extend(self._current_agent_event_monitor_background_tasks(config))
        tasks.extend(self._current_pre_market_check_background_tasks(config))
        tasks.extend(self._current_stock_category_sync_background_tasks(config))
        tasks.extend(self._current_global_strategy_background_tasks(config))
        return tasks

    def _current_global_strategy_background_tasks(self, config: Config) -> List[Dict[str, Any]]:
        """全局策略预览周期：默认关闭，开启后只跑 dry-run，不建提醒规则。"""
        from src.services.quant.global_strategy_schedule import (
            TASK_NAME,
            build_global_strategy_background_tasks,
        )

        name = TASK_NAME
        if not getattr(config, "global_strategy_schedule_enabled", False):
            self._background_task_cache.pop(name, None)
            self._background_task_registered_names.discard(name)
            return []

        cached = self._background_task_cache.get(name)
        if cached is None:
            entries = build_global_strategy_background_tasks(
                config, config_provider=self._reload_config
            )
            if not entries:
                return []
            cached = dict(entries[0])
            cached["name"] = name
            self._background_task_cache[name] = cached

        # 不在服务启动时立即跑全市场候选，避免启动阻塞；首轮按 interval 到期再执行。
        return [{
            "task": cached["task"],
            "interval_seconds": int(cached["interval_seconds"]),
            "run_immediately": False,
            "name": name,
        }]

    def _current_stock_category_sync_background_tasks(self, config: Config) -> List[Dict[str, Any]]:
        if not bool(getattr(config, "stock_category_sync_enabled", False)):
            return []
        name = "stock_category_sync"
        cached = self._background_task_cache.get(name)
        if cached is None:
            def sync_task() -> None:
                try:
                    from src.services.stock_category_service import StockCategoryService
                    res = StockCategoryService().auto_sync_all_stocks(overwrite_manual=False)
                    logger.info(f"[CategorySync] 自动定期同步股票分类完成: {res.get('message')}")
                except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                    logger.warning(f"[CategorySync] 自动定期同步股票分类失败: {exc}")

            # 默认每 6 小时自动同步一次分类信息
            interval_seconds = 6 * 3600
            cached = {
                "task": sync_task,
                "interval_seconds": interval_seconds,
                "run_immediately": False,
                "name": name,
            }
            self._background_task_cache[name] = cached
        return [cached]

    def _current_pre_market_check_background_tasks(self, config: Config) -> List[Dict[str, Any]]:
        from src.services.pre_market_check_runner import (
            build_pre_market_check_background_tasks,
        )
        return build_pre_market_check_background_tasks(
            config,
            config_provider=self._reload_config,
        )

    def _current_agent_event_monitor_background_tasks(self, config: Config) -> List[Dict[str, Any]]:
        name = "agent_event_monitor"
        if not getattr(config, "agent_event_monitor_enabled", False):
            self._background_task_cache.pop(name, None)
            self._background_task_registered_names.discard(name)
            return []

        cached = self._background_task_cache.get(name)
        if cached is None:
            entries = build_agent_event_monitor_background_tasks(
                config,
                config_provider=self._reload_config,
            )
            if not entries:
                self._background_task_cache.pop(name, None)
                self._background_task_registered_names.discard(name)
                return []
            cached = dict(entries[0])
            cached["name"] = name
            self._background_task_cache[name] = cached
            interval_seconds = int(cached["interval_seconds"])
        else:
            interval_seconds = _agent_event_monitor_interval_seconds(config)

        run_immediately = (
            bool(cached.get("run_immediately", False))
            and name not in self._background_task_registered_names
        )
        self._background_task_registered_names.add(name)
        return [{
            "task": cached["task"],
            "interval_seconds": interval_seconds,
            "run_immediately": run_immediately,
            "name": name,
        }]

    @staticmethod
    def _run_in_background_thread(target: Callable[[], None]) -> None:
        """Run a callback in a background thread without blocking startup."""
        try:
            _thread.start_new_thread(target, ())
            return
        except Exception:  # noqa: BLE001 - best-effort 环境回退（审计 H3 第五批）
            # Best-effort fallback for environments where the low-level thread API
            # is unavailable or restricted.
            thread = threading.Thread(target=target, daemon=True)
            thread.start()

    def start(self, *, run_immediately: bool = False) -> None:
        with self._lock:
            if not self._owns_schedule:
                self.stop()
                return
            config = self._config_provider()
            if not self._is_schedule_enabled(config):
                self.stop()
                return
            background_tasks = self._current_background_tasks(config)
            self.stop()
            times = normalize_schedule_times(
                getattr(config, "schedule_times", None),
                fallback_time=getattr(config, "schedule_time", "18:00"),
            )
            scheduler = Scheduler(
                schedule_time=getattr(config, "schedule_time", "18:00"),
                schedule_times=times,
                schedule_times_provider=self._current_times,
                register_signals=False,
            )
            if run_immediately and self._run_immediately_in_background:
                scheduler.set_daily_task(self._run_analysis_once, run_immediately=False)
            else:
                scheduler.set_daily_task(self._run_analysis_once, run_immediately=run_immediately)
            sparrow_times = self._current_sparrow_times(config)
            if sparrow_times:
                scheduler.add_additional_daily_task(
                    self._run_sparrow_screen_once,
                    times=sparrow_times,
                    name="sparrow_auto_screen",
                )
            recommendation_times = self._current_recommendation_times(config)
            if recommendation_times:
                scheduler.add_additional_daily_task(
                    self._run_recommendation_push_once,
                    times=recommendation_times,
                    name="recommendation_push",
                )
            jiayi_times = self._current_jiayi_robot_times(config)
            if jiayi_times:
                scheduler.add_additional_daily_task(
                    self._run_jiayi_robot_once,
                    times=jiayi_times,
                    name="jiayi_robot",
                )
            warehouse_refresh_times = self._current_warehouse_refresh_times(config)
            if warehouse_refresh_times:
                scheduler.add_additional_daily_task(
                    self._run_warehouse_refresh_once,
                    times=warehouse_refresh_times,
                    name="warehouse_refresh",
                )
            market_quant_times = self._current_market_quant_times(config)
            if market_quant_times:
                scheduler.add_additional_daily_task(
                    self._run_market_quant_precompute_once,
                    times=market_quant_times,
                    name="market_quant_precompute",
                )
            playbook_pre_market_times = self._current_playbook_pre_market_times(config)
            if playbook_pre_market_times:
                scheduler.add_additional_daily_task(
                    self._run_playbook_pre_market_once,
                    times=playbook_pre_market_times,
                    name="playbook_pre_market",
                )
            playbook_auction_times = self._current_playbook_auction_times(config)
            if playbook_auction_times:
                scheduler.add_additional_daily_task(
                    self._run_playbook_auction_once,
                    times=playbook_auction_times,
                    name="playbook_auction",
                )
            playbook_momentum_times = self._current_playbook_momentum_times(config)
            if playbook_momentum_times:
                scheduler.add_additional_daily_task(
                    self._run_playbook_momentum_once,
                    times=playbook_momentum_times,
                    name="playbook_momentum",
                )
            deviation_guard_times = self._current_deviation_guard_times()
            if deviation_guard_times:
                scheduler.add_additional_daily_task(
                    self._run_deviation_guard_once,
                    times=deviation_guard_times,
                    name="prediction_deviation_guard_fixed",
                )
            for entry in background_tasks:
                scheduler.add_background_task(
                    entry["task"],
                    interval_seconds=entry["interval_seconds"],
                    run_immediately=entry.get("run_immediately", False),
                    name=entry.get("name"),
                )
            if run_immediately and self._run_immediately_in_background:
                self._run_in_background_thread(self._run_analysis_once)
            thread = threading.Thread(
                target=scheduler.run,
                daemon=True,
                name="runtime-scheduler",
            )
            self._scheduler = scheduler
            self._thread = thread
            self._enabled = True
            thread.start()
            self._maybe_schedule_warehouse_catch_up(config)

    def stop(self) -> None:
        scheduler = self._scheduler
        if scheduler is not None:
            scheduler.stop()
        self._scheduler = None
        self._thread = None
        self._enabled = False

    def reconcile_from_config(
        self,
        *,
        run_immediately: bool = False,
        clear_enabled_override: bool = False,
    ) -> None:
        if clear_enabled_override:
            self._force_enabled = False
        if not self._owns_schedule:
            self.stop()
            return
        config = self._config_provider()
        if self._is_schedule_enabled(config):
            self.start(run_immediately=run_immediately)
        else:
            self.stop()

    def run_now(self) -> Dict[str, Any]:
        if not self._run_lock.acquire(blocking=False):
            self._record_analysis_busy_skip()
            return {
                "accepted": False,
                "running": True,
                "reason": "analysis_already_running",
            }

        def run_and_release() -> None:
            try:
                self._run_analysis_locked(None)
            finally:
                self._run_lock.release()

        worker = threading.Thread(
            target=run_and_release,
            daemon=True,
            name="runtime-scheduler-run-now",
        )
        try:
            worker.start()
        except Exception:
            self._run_lock.release()
            raise
        return {"accepted": True, "running": True}

    def status(self) -> Dict[str, Any]:
        scheduler = self._scheduler
        jobs = scheduler.schedule.get_jobs() if scheduler is not None else []
        next_run = None
        if jobs:
            next_run = min(job.next_run for job in jobs).isoformat()
        if scheduler is not None:
            schedule_times = list(getattr(scheduler, "schedule_times", []))
        else:
            try:
                schedule_times = self._current_times()
            except Exception:  # pragma: no cover - defensive status fallback  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                logger.debug("调度时间解析失败（按空列表处理）")
                schedule_times = []
        running = self._run_lock.locked()
        return {
            "enabled": self._enabled,
            "running": running,
            "schedule_times": schedule_times,
            "next_run_at": next_run,
            "last_run_at": self._last_run_at,
            "last_success_at": self._last_success_at,
            "last_error": self._last_error,
            "last_skipped_at": self._last_skipped_at,
            "last_skip_reason": self._last_skip_reason,
        }
