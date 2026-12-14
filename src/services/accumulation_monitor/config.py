# -*- coding: utf-8 -*-
"""吸筹秒级监控配置（DSA_ACCUM_MONITOR_*）。

与交易监控（LC × OHLC）并列的第二条秒级链路：盯「现价 vs 吸筹区间」的动作变化，
而不是 LC 幅度。吸筹区间本身是日线慢变量（CapitalAccumulationService 已有缓存），
秒级变化的是现价相对区间的位置与强度状态，因此这里按秒评测、按区间缓存。

默认关闭，避免未确认就高频外呼。非法值一律回落默认值。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from src.utils.env import env_bool, env_float, env_int

_ENV_PREFIX = "DSA_ACCUM_MONITOR_"


def default_journal_path() -> Path:
    override = (os.getenv(f"{_ENV_PREFIX}ALERT_LOG_PATH") or "").strip()
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[3] / "data" / "accumulation_monitor_alerts.jsonl"


@dataclass(frozen=True)
class AccumMonitorConfig:
    enabled: bool = False
    #: 评测节奏（毫秒），秒级默认 1000。
    interval_ms: int = 1000
    #: 关注池模式：focused=持仓 ∪ 四价选股 ∪ 自选；all=全市场预测池。
    #: 吸筹更聚焦，默认 focused。
    universe_mode: str = "focused"
    include_holdings: bool = True
    include_picks: bool = True
    picks_limit: int = 30
    watch_codes: str = ""
    universe_cache_s: float = 30.0
    #: 快照取数（复用交易监控的腾讯 provider）。
    snapshot_chunk_size: int = 300
    snapshot_workers: int = 6
    request_timeout_s: float = 2.5
    #: 触发动作：现价相对吸筹区间的容差（%），进入边界带内视为「到位」。
    zone_touch_pct: float = 0.3
    #: 只提醒 medium/strong 强度的区间；weak 仅在面板显示。
    min_grade: str = "medium"
    #: 同标的同动作冷却（秒）。
    cooldown_seconds: int = 60
    #: 强动作（结构失效 / 强吸筹启动）是否走通知渠道。
    notify_strong: bool = True
    #: 非交易时段休眠（秒）。
    idle_seconds: int = 30
    alert_log_path: Path = default_journal_path()
    max_items: int = 50


def load_config() -> AccumMonitorConfig:
    mode = (os.getenv(f"{_ENV_PREFIX}UNIVERSE_MODE", "focused") or "focused").strip().lower()
    if mode not in {"all", "focused"}:
        mode = "focused"
    grade = (os.getenv(f"{_ENV_PREFIX}MIN_GRADE", "medium") or "medium").strip().lower()
    if grade not in {"weak", "medium", "strong"}:
        grade = "medium"
    return AccumMonitorConfig(
        enabled=env_bool(f"{_ENV_PREFIX}ENABLED", False),
        interval_ms=env_int(f"{_ENV_PREFIX}INTERVAL_MS", 1000, 200, 60_000),
        universe_mode=mode,
        include_holdings=env_bool(f"{_ENV_PREFIX}INCLUDE_HOLDINGS", True),
        include_picks=env_bool(f"{_ENV_PREFIX}INCLUDE_PICKS", True),
        picks_limit=env_int(f"{_ENV_PREFIX}PICKS_LIMIT", 30, 1, 50),
        watch_codes=(os.getenv(f"{_ENV_PREFIX}WATCH_CODES", "") or "").strip(),
        universe_cache_s=env_float(f"{_ENV_PREFIX}UNIVERSE_CACHE_S", 30.0, 0.0, 3600.0),
        snapshot_chunk_size=env_int(f"{_ENV_PREFIX}SNAPSHOT_CHUNK_SIZE", 300, 50, 1000),
        snapshot_workers=env_int(f"{_ENV_PREFIX}SNAPSHOT_WORKERS", 6, 1, 16),
        request_timeout_s=env_float(f"{_ENV_PREFIX}REQUEST_TIMEOUT_S", 2.5, 0.2),
        zone_touch_pct=env_float(f"{_ENV_PREFIX}ZONE_TOUCH_PCT", 0.3, 0.0, 20.0),
        min_grade=grade,
        cooldown_seconds=env_int(f"{_ENV_PREFIX}COOLDOWN_SECONDS", 60, 0, 86_400),
        notify_strong=env_bool(f"{_ENV_PREFIX}NOTIFY_STRONG", True),
        idle_seconds=env_int(f"{_ENV_PREFIX}IDLE_SECONDS", 30, 5, 3600),
        alert_log_path=default_journal_path(),
        max_items=env_int(f"{_ENV_PREFIX}MAX_ITEMS", 50, 5, 500),
    )
