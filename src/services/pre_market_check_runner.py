# -*- coding: utf-8 -*-
"""
开盘前预检后台任务
==================

在 RuntimeSchedulerService 的后台任务里按间隔轮询：交易日开盘前窗口
（08:45-09:20 东八区）自动跑一次开盘前预检（scripts/pre_market_check.py
的检查逻辑），仅在存在警告/阻断项时推送通知，全绿时静默落盘
data/cache/pre_market_check_latest.json 供事后查看，当日去重。

开关：PRE_MARKET_CHECK_ENABLED（env，默认 true；设 0/false 关闭）。
推送渠道：route_type=pre_market_check（NOTIFICATION_PRE_MARKET_CHECK_CHANNELS
可单独配置，未配置时回落全部已配置渠道，见 src/notification_routing.py）。
"""

from __future__ import annotations

import importlib.util
import json
import logging
import os
from datetime import date, datetime
from datetime import time as dtime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_OUT = ROOT / "data" / "cache" / "pre_market_check_latest.json"

PRE_MARKET_WINDOW_START = dtime(8, 45)
PRE_MARKET_WINDOW_END = dtime(9, 20)
POLL_INTERVAL_SECONDS = 300  # 调度循环 30s，这里用 5 分钟粒度足够

_ENABLED_ENV = "PRE_MARKET_CHECK_ENABLED"
# 自动预检是否顺带空跑信号复盘（校验 intraday_signal_review 链路；0 信号很快，有信号拉分钟K线）
_REVIEW_ENV = "PRE_MARKET_CHECK_REVIEW"


def _cn_now() -> datetime:
    """返回东八区当前时间（naive），用于 A 股时段判断。"""
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("Asia/Shanghai")).replace(tzinfo=None)
    except Exception:  # noqa: BLE001 - 时区库不可用时退化为本地时间
        return datetime.now()


def _is_trading_day(day: Optional[date] = None) -> bool:
    try:
        from src.core.trading_calendar import is_market_open
        return bool(is_market_open("cn", day or _cn_now().date()))
    except Exception as exc:  # noqa: BLE001 - 日历不可用时按交易日处理
        logger.warning("[PreMarketCheck] 交易日判断失败，按交易日处理: %s", exc)
        return True


def _in_pre_market_window(now: datetime) -> bool:
    return PRE_MARKET_WINDOW_START <= now.time() <= PRE_MARKET_WINDOW_END


def _load_pre_market_module():
    """惰性加载 scripts/pre_market_check.py（与测试同模式，模块级 load_dotenv 无副作用）。"""
    script = ROOT / "scripts" / "pre_market_check.py"
    spec = importlib.util.spec_from_file_location("pre_market_check", script)
    assert spec and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def run_pre_market_check_once(
    *,
    db: Optional[Path] = None,
    warehouse: Optional[Path] = None,
    snapshot: Optional[Path] = None,
    stats: Optional[Path] = None,
    tuning: Optional[Path] = None,
    reports_dir: Optional[Path] = None,
    port: int = 8000,
    with_review: bool = False,
) -> Dict[str, Any]:
    """跑一次预检（复用 scripts/pre_market_check.py 检查逻辑），返回结构化结果。"""
    mod = _load_pre_market_module()
    checks = mod.run_all(
        db or mod.DEFAULT_DB,
        warehouse or mod.DEFAULT_WAREHOUSE,
        snapshot or mod.DEFAULT_SNAPSHOT,
        stats or mod.DEFAULT_STATS,
        tuning or mod.DEFAULT_TUNING,
        reports_dir or mod.DEFAULT_REPORTS_DIR,
        port,
        with_review=with_review,
    )
    counts = {"ok": 0, "warn": 0, "fail": 0}
    for c in checks:
        counts[c.status] = counts.get(c.status, 0) + 1
    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "counts": counts,
        "need_alert": counts.get("warn", 0) > 0 or counts.get("fail", 0) > 0,
        "checks": [{"name": c.name, "status": c.status, "detail": c.detail} for c in checks],
        "text": mod.render_text(checks),
    }


def _persist_latest(result: Dict[str, Any], out_path: Path) -> None:
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8")
    except OSError as exc:
        logger.warning("[PreMarketCheck] 落盘失败: %s", exc)


def _push_alert(result: Dict[str, Any]) -> bool:
    try:
        from src.notification import get_notification_service
        service = get_notification_service()
        return bool(service.send(
            result["text"],
            email_send_to_all=True,
            route_type="pre_market_check",
        ))
    except Exception as exc:  # noqa: BLE001 - 推送失败不阻断预检
        logger.exception("[PreMarketCheck] 推送失败: %s", exc)
        return False


def build_pre_market_check_background_tasks(
    config: Any,
    *,
    config_provider: Optional[Callable[[], Any]] = None,
) -> List[Dict[str, Any]]:
    """构造后台任务定义（与 build_agent_event_monitor_background_tasks 同型）。

    开关：PRE_MARKET_CHECK_ENABLED（默认 true）。任务内部按交易日+窗口+当日去重
    决定是否真正执行，全绿静默、异常才推送，因此默认开启不会产生噪音。
    """
    raw = os.environ.get(_ENABLED_ENV, "true")
    enabled = str(raw).strip().lower() not in {"0", "false", "no", "off"}
    if not enabled:
        logger.info("[PreMarketCheck] 已禁用（%s=%s）", _ENABLED_ENV, raw)
        return []

    review_raw = os.environ.get(_REVIEW_ENV, "true")
    with_review = str(review_raw).strip().lower() not in {"0", "false", "no", "off"}

    def task() -> None:
        _run_scheduled_check(state={"last_push_date": None}, with_review=with_review)

    return [{
        "task": task,
        "interval_seconds": POLL_INTERVAL_SECONDS,
        "run_immediately": False,
        "name": "pre_market_check",
    }]


def _run_scheduled_check(state: Dict[str, Any], *, with_review: bool = False) -> None:
    now = _cn_now()
    if not _in_pre_market_window(now):
        return
    if state.get("last_push_date") == now.date():
        return
    if not _is_trading_day(now.date()):
        return
    try:
        result = run_pre_market_check_once(with_review=with_review)
    except Exception as exc:  # noqa: BLE001 - 单次预检异常不拖垮调度线程
        logger.exception("[PreMarketCheck] 预检执行失败: %s", exc)
        return
    _persist_latest(result, DEFAULT_OUT)
    if result["need_alert"]:
        _push_alert(result)
        logger.info(
            "[PreMarketCheck] %s 存在警告/阻断项，已推送（warn=%d fail=%d）",
            now.date(), result["counts"].get("warn", 0), result["counts"].get("fail", 0),
        )
    else:
        logger.info("[PreMarketCheck] %s 预检全绿，静默（warn=0 fail=0）", now.date())
    state["last_push_date"] = now.date()
