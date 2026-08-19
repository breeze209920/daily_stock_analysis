# -*- coding: utf-8 -*-
"""盘后信号统计台账调度服务（SignalStatsService）v1.0

交易日收盘后（15:05-23:59）自动运行一次信号统计台账（§10.27）：
- 复用 scripts/update_signal_stats.py 的统计/调参/提醒逻辑；
- 每日去重（data/intraday_stats_last_run.txt），避免重复生成；
- 有「建议收紧/调参草案」时经通知渠道推送调参提醒（--notify 同款）。

开关：INTRADAY_SIGNAL_STATS_ENABLED=true（默认关闭，避免静默启动网络任务）。
"""

from __future__ import annotations

import importlib.util
import logging
import os
import threading
import time
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent.parent
_SCRIPT = ROOT / "scripts" / "update_signal_stats.py"

INTRADAY_SIGNAL_STATS_ENABLED_ENV = "INTRADAY_SIGNAL_STATS_ENABLED"
DEFAULT_INTERVAL_SECONDS = 300

_MODULE: Optional[Any] = None


def _module():
    """加载台账脚本模块（复用其统计/调参/通知函数）。"""
    global _MODULE
    if _MODULE is None:
        spec = importlib.util.spec_from_file_location("update_signal_stats", _SCRIPT)
        assert spec and spec.loader is not None
        _MODULE = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_MODULE)
    return _MODULE


class SignalStatsService:
    """盘后信号统计台账调度服务。"""

    def __init__(
        self,
        days: int = 10,
        threshold: float = 0.50,
        notify: bool = True,
        codes: Optional[list] = None,
        limit: int = 1000,
        out_path: Optional[Path] = None,
        last_run_path: Optional[Path] = None,
        history_path: Optional[Path] = None,
        df_provider: Optional[Any] = None,
    ) -> None:
        mod = _module()
        self.days = days
        self.threshold = threshold
        self.notify = notify
        self.codes = codes
        self.limit = limit
        self.out_path = Path(out_path) if out_path else mod.DEFAULT_OUT
        self.last_run_path = Path(last_run_path) if last_run_path else mod.DEFAULT_LAST_RUN
        self.history_path = Path(history_path) if history_path else mod.DEFAULT_HISTORY
        self.df_provider = df_provider

    @staticmethod
    def is_enabled() -> bool:
        return os.environ.get(INTRADAY_SIGNAL_STATS_ENABLED_ENV, "false").lower() == "true"

    def _already_run_today(self, day: date) -> bool:
        path = Path(self.last_run_path)
        return path.is_file() and path.read_text(encoding="utf-8").strip() == str(day)

    def should_run_now(self, now: Optional[datetime] = None) -> Tuple[bool, str]:
        """交易日 15:05-23:59 且当日未生成 → (True, 'after_close')。"""
        mod = _module()
        now = now or mod._cn_now()
        if now.weekday() >= 5:
            return False, "not_trading_day"
        try:
            from src.core.trading_calendar import is_market_open
            if not bool(is_market_open("cn", now.date())):
                return False, "not_trading_day"
        except Exception as exc:  # noqa: BLE001 - 日历不可用按交易日处理
            logger.warning("[SignalStats] 交易日判断失败，按交易日处理: %s", exc)
        hm = now.hour * 100 + now.minute
        if not (1505 <= hm <= 2359):
            return False, "outside_window"
        if self._already_run_today(now.date()):
            return False, "already_run"
        return True, "after_close"

    def run_daily(self) -> Dict[str, Any]:
        """生成台账 + 提醒，并写每日去重标记。"""
        from types import SimpleNamespace
        mod = _module()
        args = SimpleNamespace(
            days=self.days, codes=self.codes, limit=self.limit,
            threshold=self.threshold, out=str(self.out_path), notify=self.notify,
            history=str(self.history_path),
        )
        stats = mod._run_stats_job(args, df_provider=self.df_provider)
        Path(self.last_run_path).parent.mkdir(parents=True, exist_ok=True)
        Path(self.last_run_path).write_text(mod._cn_now().date().isoformat(), encoding="utf-8")
        return stats

    def start_background_scheduler(self, interval_seconds: Optional[int] = None) -> threading.Thread:
        """后台守护线程：盘后窗口轮询，每日仅执行一次。"""
        interval = interval_seconds or DEFAULT_INTERVAL_SECONDS

        def _loop() -> None:
            while True:
                try:
                    ok, reason = self.should_run_now()
                    if ok:
                        self.run_daily()
                        logger.info("[SignalStats] 盘后信号统计台账已生成")
                    elif reason not in ("outside_window", "already_run"):
                        logger.debug("[SignalStats] 本轮跳过，原因=%s", reason)
                    time.sleep(interval)
                except KeyboardInterrupt:
                    return
                except Exception as exc:  # noqa: BLE001 - 单轮异常不终止线程
                    logger.exception("[SignalStats] 台账任务异常: %s", exc)
                    time.sleep(interval)

        thread = threading.Thread(target=_loop, daemon=True, name="signal-stats")
        thread.start()
        logger.info("[SignalStats] 盘后台账调度已启动（交易日 15:05-23:59，间隔 %ds）", interval)
        return thread
