# -*- coding: utf-8 -*-
"""交易数据监控配置：全部走环境变量，未配置也能以安全默认值启动。

约定：
- 后台取数默认**关闭**（``DSA_TRADING_MONITOR_ENABLED=false``），与告警评测线程保持一致，
  避免未确认就对外部行情接口做高频轮询；
- 阈值是「百分比数值」，例如 ``2.0`` 表示 2%；
- 任何非法值都回落到默认值，不让一个手误的环境变量把监控线程打挂。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from src.utils.env import env_bool, env_float, env_int

_ENV_PREFIX = "DSA_TRADING_MONITOR_"


def default_journal_path() -> Path:
    override = (os.getenv(f"{_ENV_PREFIX}ALERT_LOG_PATH") or "").strip()
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[3] / "data" / "trading_monitor_alerts.jsonl"


@dataclass(frozen=True)
class MonitorConfig:
    enabled: bool = False
    #: 评测节奏（毫秒）。需求要求 ≤1s；实际新鲜度取决于上游快照耗时，接口会回传 data_age_ms。
    interval_ms: int = 1000
    #: 全市场快照的分片大小与并发数（腾讯多标的接口，单次可带数百只）。
    snapshot_chunk_size: int = 300
    snapshot_workers: int = 6
    request_timeout_s: float = 2.5
    #: LC（低→收 / 低→高）三档阈值（%）。
    lc_warn_pct: float = 2.0
    lc_confirm_pct: float = 4.0
    lc_strong_pct: float = 6.0
    #: 实际 OHLC 与预测 OHLC 的平均绝对偏差预警阈值（%）。
    dev_warn_pct: float = 1.5
    #: 预测匹配度（0~100）门槛：低于该值视为「预测已失效」，不给确认/强信号。
    match_confirm_min: float = 60.0
    match_strong_min: float = 75.0
    #: 策略：低→收达到该幅度视为「入场窗口」，跌破预测低点该幅度视为「抛售」。
    entry_lc_pct: float = 4.0
    exit_break_pct: float = 1.0
    #: 同标的同等级提醒的最小间隔（秒），避免 1s 轮询刷屏。
    cooldown_seconds: int = 60
    #: 磁盘留痕幂等去重（默认关闭）。开启后同一交易日同一 (code, level, action)
    #: 只写一次 JSONL，冷却后重复触发仍更新面板 _recent / 仍可推送，但不重复落盘。
    #: 背景：all 模式 + cooldown=60 实测 12-11 单日 135.8 万条，其中 85% 为
    #: deviation_warn 观察级重复留痕；按 key 去重压缩率 99.29%（→ 9658 条）。
    journal_dedupe: bool = False
    #: 强交易信号是否走现有通知渠道。
    notify_strong: bool = True
    #: 非交易时段的休眠间隔（秒）。
    idle_seconds: int = 30
    alert_log_path: Path = default_journal_path()
    #: 接口最多返回多少条提醒 / 信号。
    max_items: int = 50
    #: 关注池模式（打通对齐）：all=全市场；focused=只看「持仓 ∪ 选股 ∪ 自选盯盘」。
    #: focused 时 universe 由持仓代码 + 四价强弱榜前 picks_limit + watch_codes 组成，
    #: 仍落在 predictions 内（只做交集），不额外跑预测、不引入场外标的。
    universe_mode: str = "all"
    include_holdings: bool = True
    include_picks: bool = True
    picks_limit: int = 30
    #: 自选盯盘代码，逗号分隔的裸 6 位 A 股代码（可与持仓/选股重叠）。
    watch_codes: str = ""
    #: 关注池缓存 TTL（秒）：持仓/选股都是慢变量，秒级评测不必每轮都读库。
    universe_cache_s: float = 30.0
    #: 全市场强信号按需扫描的缓存 TTL（秒）。前端「全量所有个股 · 强交易信号」
    #: 走独立只读接口，不在 focused 后台线程里扫全市场（避免 1s 轮询打爆行情接口、
    #: 污染告警留痕）。扫描一次全市场较贵，短 TTL 缓存供前端 1s 轮询复用。
    all_strong_cache_s: float = 15.0


def load_config() -> MonitorConfig:
    mode = (os.getenv(f"{_ENV_PREFIX}UNIVERSE_MODE", "all") or "all").strip().lower()
    if mode not in {"all", "focused"}:
        mode = "all"
    return MonitorConfig(
        enabled=env_bool(f"{_ENV_PREFIX}ENABLED", False),
        interval_ms=env_int(f"{_ENV_PREFIX}INTERVAL_MS", 1000, 200, 60_000),
        snapshot_chunk_size=env_int(f"{_ENV_PREFIX}SNAPSHOT_CHUNK_SIZE", 300, 50, 1000),
        snapshot_workers=env_int(f"{_ENV_PREFIX}SNAPSHOT_WORKERS", 6, 1, 16),
        request_timeout_s=env_float(f"{_ENV_PREFIX}REQUEST_TIMEOUT_S", 2.5, 0.2),
        lc_warn_pct=env_float(f"{_ENV_PREFIX}LC_WARN_PCT", 2.0, 0.0),
        lc_confirm_pct=env_float(f"{_ENV_PREFIX}LC_CONFIRM_PCT", 4.0, 0.0),
        lc_strong_pct=env_float(f"{_ENV_PREFIX}LC_STRONG_PCT", 6.0, 0.0),
        dev_warn_pct=env_float(f"{_ENV_PREFIX}DEV_WARN_PCT", 1.5, 0.0),
        match_confirm_min=env_float(f"{_ENV_PREFIX}MATCH_CONFIRM_MIN", 60.0, 0.0),
        match_strong_min=env_float(f"{_ENV_PREFIX}MATCH_STRONG_MIN", 75.0, 0.0),
        entry_lc_pct=env_float(f"{_ENV_PREFIX}ENTRY_LC_PCT", 4.0, 0.0),
        exit_break_pct=env_float(f"{_ENV_PREFIX}EXIT_BREAK_PCT", 1.0, 0.0),
        cooldown_seconds=env_int(f"{_ENV_PREFIX}COOLDOWN_SECONDS", 60, 0, 86_400),
        journal_dedupe=env_bool(f"{_ENV_PREFIX}JOURNAL_DEDUPE", False),
        notify_strong=env_bool(f"{_ENV_PREFIX}NOTIFY_STRONG", True),
        idle_seconds=env_int(f"{_ENV_PREFIX}IDLE_SECONDS", 30, 5, 3600),
        alert_log_path=default_journal_path(),
        max_items=env_int(f"{_ENV_PREFIX}MAX_ITEMS", 50, 5, 500),
        universe_mode=mode,
        include_holdings=env_bool(f"{_ENV_PREFIX}INCLUDE_HOLDINGS", True),
        include_picks=env_bool(f"{_ENV_PREFIX}INCLUDE_PICKS", True),
        picks_limit=env_int(f"{_ENV_PREFIX}PICKS_LIMIT", 30, 1, 50),
        watch_codes=(os.getenv(f"{_ENV_PREFIX}WATCH_CODES", "") or "").strip(),
        universe_cache_s=env_float(f"{_ENV_PREFIX}UNIVERSE_CACHE_S", 30.0, 0.0, 3600.0),
        all_strong_cache_s=env_float(f"{_ENV_PREFIX}ALL_STRONG_CACHE_S", 15.0, 0.0, 3600.0),
    )
