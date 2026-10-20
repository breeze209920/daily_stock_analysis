# -*- coding: utf-8 -*-
"""全自动操盘后台调度：按固定间隔盯盘、自动选股与下单。

启动方式
    API 进程启动时通过 ``start_sim_scheduler()`` 起一个守护线程（单实例）。

行为
    - 仅在 A 股交易时段内实际撮合（``is_trading_time()``），非交易时段空转等待；
    - 每轮遍历所有 ``auto_enabled`` 的账户各跑一次 tick；
    - 同一账户同一时刻只跑一个 tick（进程内互斥），避免重复下单；
    - 任何异常都被吞掉并记录，绝不影响 API 主进程。
"""

from __future__ import annotations

import logging
import os
import threading
from typing import Any, Optional

logger = logging.getLogger(__name__)

DEFAULT_TICK_SECONDS = float(os.getenv("SIM_TRADING_TICK_SECONDS", "300"))
# 开启自动做 T 后需要实时高低位判定，轮询窗口缩短
T0_TICK_SECONDS = float(os.getenv("SIM_TRADING_T0_TICK_SECONDS", "60"))
IDLE_SLEEP_SECONDS = float(os.getenv("SIM_TRADING_IDLE_SLEEP_SECONDS", "30"))
FOLLOW_PREWARM_SECONDS = float(os.getenv("SIM_FOLLOW_PREWARM_SECONDS", "600"))
FOLLOW_PREWARM_IDLE_SECONDS = float(
    os.getenv("SIM_FOLLOW_PREWARM_IDLE_SECONDS", "1800")
)


def _follow_prewarm_enabled() -> bool:
    """跟随候选预热开关：默认开，SIM_FOLLOW_PREWARM_ENABLED=false/0/off 可关。

    与自动交易调度（主操盘循环 tick_all_accounts）完全独立 —— 关掉预热只是
    停掉后台定时触发的 Kronos 批量推理，不影响每个账户 tick 里的正常选股链路。
    """
    raw = (os.getenv("SIM_FOLLOW_PREWARM_ENABLED", "true") or "").strip().lower()
    return raw not in {"0", "false", "no", "off"}


class SimAutoScheduler:
    """轻量守护线程调度器（进程内单实例）。"""

    def __init__(self, *, interval_seconds: Optional[float] = None) -> None:
        self._interval = max(30.0, float(interval_seconds or DEFAULT_TICK_SECONDS))
        self._thread: Optional[threading.Thread] = None
        self._prewarm_thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()
        self._prewarm_stop = threading.Event()
        self._running_accounts: set[int] = set()
        self._lock = threading.Lock()
        self._last_result: dict[str, Any] = {}

    # ---- 生命周期 ----
    @property
    def interval_seconds(self) -> float:
        return self._interval

    def is_alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        if self.is_alive():
            return
        self._stop_event.clear()
        self._prewarm_stop.clear()
        self._thread = threading.Thread(
            target=self._loop, daemon=True, name="sim-auto-trader-scheduler"
        )
        self._thread.start()
        if _follow_prewarm_enabled():
            self._prewarm_thread = threading.Thread(
                target=self._follow_prewarm_loop,
                daemon=True,
                name="sim-follow-candidate-prewarm",
            )
            self._prewarm_thread.start()
            logger.info("[sim_scheduler] started, interval=%ss, prewarm=on", self._interval)
        else:
            self._prewarm_thread = None
            logger.info(
                "[sim_scheduler] started, interval=%ss, prewarm=off "
                "(SIM_FOLLOW_PREWARM_ENABLED)",
                self._interval,
            )

    def stop(self) -> None:
        self._stop_event.set()
        self._prewarm_stop.set()

    # ---- 主循环 ----
    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                if _is_trading_time():
                    self.tick_all_accounts()
                    sleep_seconds = self._effective_interval()
                else:
                    sleep_seconds = IDLE_SLEEP_SECONDS
            except Exception as exc:  # noqa: BLE001 - 调度线程必须自愈
                logger.warning("[sim_scheduler] tick failed: %s", exc)
                sleep_seconds = IDLE_SLEEP_SECONDS
            self._stop_event.wait(sleep_seconds)

    def _effective_interval(self) -> float:
        """开启自动做 T 的账户存在时，用更短的轮询窗口做实时高低位判定。"""
        try:
            from src.sim_trading.t0_auto import SimT0Trader

            if SimT0Trader().any_enabled():
                return max(30.0, min(self._interval, T0_TICK_SECONDS))
        except Exception as exc:  # noqa: BLE001
            logger.warning("[sim_scheduler] t0 interval probe failed: %s", exc)
        return self._interval

    def _follow_prewarm_loop(self) -> None:
        """启动即预热跟随候选，交易时段每 10 分钟续热，非交易时段每 30 分钟。

        开关由 ``SIM_FOLLOW_PREWARM_ENABLED`` 控制（默认开）；``start()`` 已提前判断，
        这里再做一次防御性检查（防线程被外部直接启动时绕过开关）。
        """
        if not _follow_prewarm_enabled():
            logger.info(
                "[sim_scheduler] follow candidate prewarm disabled by "
                "SIM_FOLLOW_PREWARM_ENABLED"
            )
            return
        while not self._prewarm_stop.is_set():
            try:
                from src.sim_trading.follow_plans import prewarm_follow_candidates

                result = prewarm_follow_candidates()
                if result.get("ok"):
                    logger.info(
                        "[sim_scheduler] follow candidates warmed: %s",
                        result.get("count"),
                    )
                else:
                    logger.warning(
                        "[sim_scheduler] follow candidate warmup failed: %s",
                        result.get("error"),
                    )
            except Exception as exc:  # noqa: BLE001
                logger.warning("[sim_scheduler] follow candidate prewarm crashed: %s", exc)
            interval = (
                FOLLOW_PREWARM_SECONDS if _is_trading_time() else FOLLOW_PREWARM_IDLE_SECONDS
            )
            self._prewarm_stop.wait(max(60.0, interval))

    def tick_all_accounts(self) -> dict[str, Any]:
        """对全部开启自动操盘的账户各跑一次 tick（策略信号 + 自动做 T）。"""
        from src.sim_trading.accounts import SimAccountService
        from src.sim_trading.auto_trader import SimAutoTrader
        from src.sim_trading.t0_auto import SimT0Trader

        # 跟随交易清单：与自动操盘是否开启无关，每个 tick 都推进一次
        # （同步成交状态 → 到点挂次日卖单 → 过期作废），失败不影响自动操盘。
        follow_result: dict[str, Any] = {}
        try:
            from src.sim_trading.follow_plans import sweep_due_sells

            follow_result = sweep_due_sells()
        except Exception as exc:  # noqa: BLE001
            logger.warning("[sim_scheduler] follow plan sweep failed: %s", exc)

        account_ids = SimAccountService().list_auto_accounts()
        results: list[dict[str, Any]] = []
        trader = SimAutoTrader()
        t0_trader = SimT0Trader()
        for account_id in account_ids:
            if not self._acquire(account_id):
                continue
            try:
                outcome = trader.run_account_tick(
                    account_id=account_id,
                    trigger="scheduler",
                )
                summary = outcome.get("summary", "")
                entry = {
                    "account_id": account_id,
                    "summary": summary,
                    "executed": len(outcome.get("executed") or []),
                    "signals": len(outcome.get("signals") or []),
                }
                results.append(entry)
                self._run_t0(t0_trader, account_id, summary, entry)
            except Exception as exc:  # noqa: BLE001
                logger.warning("[sim_scheduler] account %s tick failed: %s", account_id, exc)
                results.append({"account_id": account_id, "error": str(exc)[:200]})
            finally:
                self._release(account_id)

        self._last_result = {
            "accounts": len(account_ids),
            "results": results,
            "follow_plans": follow_result,
        }
        return self._last_result

    def _run_t0(self, t0_trader, account_id: int, summary: str, entry: dict[str, Any]) -> None:
        """在自动操盘 tick 之后执行一次自动做 T，并把摘要并入账户状态。"""
        try:
            t0 = t0_trader.run_for_account_id(account_id=account_id)
        except Exception as exc:  # noqa: BLE001 - 做T失败不影响策略 tick
            logger.warning("[sim_scheduler] account %s 做T失败: %s", account_id, exc)
            return
        if not t0.get("enabled"):
            return
        try:
            from src.sim_trading.auto_logs import SimAutoLogService

            auto_logs = SimAutoLogService()
            auto_logs.append_t0(account_id=account_id, t0=t0)
        except Exception as exc:  # noqa: BLE001 - 日志失败不影响交易主链路
            logger.warning("[sim_scheduler] account %s 做T日志写入失败: %s", account_id, exc)
        entry["t0"] = t0.get("summary", "")
        entry["t0_opened"] = int(t0.get("opened") or 0)
        entry["t0_closed"] = int(t0.get("closed") or 0)
        merged = f"{summary}｜{t0.get('summary', '')}" if summary else str(t0.get("summary", ""))
        t0_trader.update_summary(int(account_id), merged)

    def trigger_now(self, account_id: int) -> bool:
        """立即异步补跑一次该账户的 tick（不阻塞调用方，用于「启动」按钮）。"""
        if not self._acquire(account_id):
            return False
        thread = threading.Thread(
            target=self._run_one,
            args=(int(account_id),),
            daemon=True,
            name=f"sim-tick-{account_id}",
        )
        thread.start()
        return True

    def _run_one(self, account_id: int) -> None:
        from src.sim_trading.auto_trader import SimAutoTrader

        try:
            SimAutoTrader().run_account_tick(account_id=account_id, trigger="start")
        except Exception as exc:  # noqa: BLE001
            logger.warning("[sim_scheduler] immediate tick for %s failed: %s", account_id, exc)
        finally:
            self._release(account_id)

    # ---- 账户级互斥 ----
    def _acquire(self, account_id: int) -> bool:
        with self._lock:
            if account_id in self._running_accounts:
                return False
            self._running_accounts.add(account_id)
            return True

    def _release(self, account_id: int) -> None:
        with self._lock:
            self._running_accounts.discard(account_id)


def _is_trading_time() -> bool:
    try:
        from src.services.kline_service import is_trading_time

        return bool(is_trading_time())
    except Exception as exc:  # noqa: BLE001 - 判断失败时按交易时段处理，避免完全不工作
        logger.warning("[sim_scheduler] is_trading_time unavailable: %s", exc)
        return True


_scheduler: Optional[SimAutoScheduler] = None
_scheduler_lock = threading.Lock()


def start_sim_scheduler(*, interval_seconds: Optional[float] = None) -> SimAutoScheduler:
    """启动（幂等）全局调度器；``SIM_TRADING_SCHEDULER_ENABLED=false`` 可关闭。"""
    global _scheduler
    with _scheduler_lock:
        if _scheduler is None:
            _scheduler = SimAutoScheduler(interval_seconds=interval_seconds)
        if os.getenv("SIM_TRADING_SCHEDULER_ENABLED", "true").strip().lower() in {
            "0",
            "false",
            "no",
            "off",
        }:
            logger.info("[sim_scheduler] disabled by SIM_TRADING_SCHEDULER_ENABLED")
            return _scheduler
        _scheduler.start()
        return _scheduler


def get_sim_scheduler() -> Optional[SimAutoScheduler]:
    return _scheduler
