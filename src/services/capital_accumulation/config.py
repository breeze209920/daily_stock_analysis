# -*- coding: utf-8 -*-
"""主力吸筹监测配置：全部走环境变量，未配置也能以安全默认值运行。

约定：
- 阈值是 0~100 的评分，不是涨跌幅百分比；
- 任何非法值都回落到默认值，不让一个手误的环境变量把接口打挂；
- 不写死任何股票代码 / 数据源 / 路径。
"""

from __future__ import annotations

from dataclasses import dataclass

from src.utils.env import env_bool, env_float, env_int

_ENV_PREFIX = "DSA_CAPITAL_ACCUM_"


@dataclass(frozen=True)
class AccumulationConfig:
    #: 判定「吸筹日」的入场评分。
    enter_score: float = 62.0
    #: 区间延续评分下限；跌破后进入迟滞观察。
    exit_score: float = 48.0
    #: 区间内允许连续低于 exit_score 的天数（迟滞，避免单日噪声切断区间）。
    max_gap: int = 2
    #: 确认区间的最短交易日数；低于该值不计入「已确认区间」。
    min_duration: int = 5
    #: 强度分级阈值（strength_score）。
    strong_score: float = 76.0
    medium_score: float = 64.0
    #: 强度分级对最短持续天数的要求（强吸筹必须是足够长的横盘）。
    strong_min_duration: int = 8
    #: 前瞻验证窗口（交易日）。
    forward_bars: int = 20
    #: 评估用日线样本上限。
    lookback_bars: int = 320
    #: 最少可用日线根数。
    min_bars: int = 60
    #: 结果缓存 TTL（秒）。
    cache_ttl_s: float = 30.0
    #: 早期信号：最近多少个交易日内出现的吸筹起涨视为「初始信号」。
    alert_recent_bars: int = 3
    #: 接口最多返回多少个区间。
    max_zones: int = 16
    #: 是否允许用实时行情补全当日未收盘 K 线（只补当日，不改历史）。
    merge_realtime: bool = True


def load_config() -> AccumulationConfig:
    return AccumulationConfig(
        enter_score=env_float(f"{_ENV_PREFIX}ENTER_SCORE", 62.0, 0.0, 100.0),
        exit_score=env_float(f"{_ENV_PREFIX}EXIT_SCORE", 48.0, 0.0, 100.0),
        max_gap=env_int(f"{_ENV_PREFIX}MAX_GAP", 2, 0, 10),
        min_duration=env_int(f"{_ENV_PREFIX}MIN_DURATION", 5, 2, 120),
        strong_score=env_float(f"{_ENV_PREFIX}STRONG_SCORE", 76.0, 0.0, 100.0),
        medium_score=env_float(f"{_ENV_PREFIX}MEDIUM_SCORE", 64.0, 0.0, 100.0),
        strong_min_duration=env_int(f"{_ENV_PREFIX}STRONG_MIN_DURATION", 8, 2, 240),
        forward_bars=env_int(f"{_ENV_PREFIX}FORWARD_BARS", 20, 3, 120),
        lookback_bars=env_int(f"{_ENV_PREFIX}LOOKBACK_BARS", 320, 80, 2000),
        min_bars=env_int(f"{_ENV_PREFIX}MIN_BARS", 60, 30, 1000),
        cache_ttl_s=env_float(f"{_ENV_PREFIX}CACHE_TTL_S", 30.0, 0.0, 3600.0),
        alert_recent_bars=env_int(f"{_ENV_PREFIX}ALERT_RECENT_BARS", 3, 1, 30),
        max_zones=env_int(f"{_ENV_PREFIX}MAX_ZONES", 16, 1, 200),
        merge_realtime=env_bool(f"{_ENV_PREFIX}MERGE_REALTIME", True),
    )
