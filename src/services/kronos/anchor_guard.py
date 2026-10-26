# -*- coding: utf-8 -*-
"""次日预测「入库前」锚点校验（纯函数，不做 I/O）。

为什么需要（2026-10-26 线上台账复核）
-------------------------------------
复盘 869 条可解析记录后发现：54 条（6.2%）的 ``anchor_close`` 与锚点日真实收盘不一致，
这些行的收盘 MAPE 9.92%、有符号偏差 −9.49%、方向命中仅 34.8%；剔除后 Kronos 口径
收盘 MAPE 从 5.23% 降到 4.87%。原因不在模型，而在**喂给模型的最后一根 K 线是旧价**
（数据源返回了过期/未更新的日线，锚点因此比真实收盘低或高一大截）。

台账是「不可修改」的审计凭证（``UNIQUE(stock_code, target_date)`` + ``INSERT OR IGNORE``
保留首条），一条锚点错误的行会**永久**污染精度统计与定级分布，还会挡住同日后续生成的
正确预测。所以校验必须发生在 ``record_forecast`` 写库之前。

处理口径
--------
- 锚点与真实收盘偏离超过容差 → **拒写**：预测值已按错误锚点生成，入库时无法修正；
- 取不到真实收盘（仓库未刷新、行情快照不可用）→ **fail-open 放行**，行为与未接入本功能一致；
- 本模块只做判断，真实收盘由调用方（``next_day_ledger``）负责取，便于单测与复用。

环境变量
--------
``KRONOS_NEXT_DAY_ANCHOR_GUARD``           入库前锚点校验开关（默认 1）
``KRONOS_NEXT_DAY_ANCHOR_TOLERANCE_PCT``   允许的相对偏离（%，默认 0.5）
"""

from __future__ import annotations

import logging
import math
import os
from typing import NamedTuple, Optional

logger = logging.getLogger("KronosAnchorGuard")

#: 默认容差：收盘价相对偏离 0.5%。锚点由数据源日线直接取得，正常情况下与真实收盘同位
#: （仅差四舍五入），0.5% 已足够覆盖停牌复牌、分红除权带来的小数位差异。
DEFAULT_TOLERANCE_PCT = 0.5
#: 绝对差异下限（元）：低价股 0.5% 可能只有几厘，避免把四舍五入当成锚点陈旧。
MIN_ABS_DIFF = 0.02


def _env_float(name: str, default: float, *, minimum: float, maximum: float) -> float:
    try:
        value = float(os.getenv(name, str(default)) or default)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(value):
        return default
    return max(minimum, min(maximum, value))


def anchor_guard_enabled() -> bool:
    """入库前锚点校验是否开启（每次调用读环境变量，便于运行时切换与测试）。"""
    raw = str(os.getenv("KRONOS_NEXT_DAY_ANCHOR_GUARD", "1")).strip().lower()
    return raw not in ("0", "false", "no", "off")


def anchor_tolerance_pct() -> float:
    """允许的相对偏离（%）。"""
    return _env_float(
        "KRONOS_NEXT_DAY_ANCHOR_TOLERANCE_PCT",
        DEFAULT_TOLERANCE_PCT,
        minimum=0.0,
        maximum=50.0,
    )


class AnchorCheck(NamedTuple):
    """锚点校验结果。``reason`` 取值：ok / unverifiable / anchor_stale / anchor_invalid。"""

    ok: bool
    reason: str
    deviation_pct: Optional[float] = None
    anchor_close: Optional[float] = None
    actual_close: Optional[float] = None


def check_anchor(
    anchor_close: Optional[float],
    actual_close: Optional[float],
    *,
    tolerance_pct: Optional[float] = None,
) -> AnchorCheck:
    """比对「锚点收盘」与「锚点日真实收盘」。

    ``actual_close`` 为 ``None`` 表示当前拿不到真实收盘（仓库还没刷新到那天、
    或行情快照不可用），此时返回 ``unverifiable`` 并放行——宁可漏拦，不能因为
    数据源迟到而把正常预测全部挡在台账之外。
    """
    try:
        anchor = float(anchor_close)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return AnchorCheck(False, "anchor_invalid")
    if not math.isfinite(anchor) or anchor <= 0:
        return AnchorCheck(False, "anchor_invalid", anchor_close=anchor)

    if actual_close is None:
        return AnchorCheck(True, "unverifiable", anchor_close=anchor)
    try:
        actual = float(actual_close)
    except (TypeError, ValueError):
        return AnchorCheck(True, "unverifiable", anchor_close=anchor)
    if not math.isfinite(actual) or actual <= 0:
        return AnchorCheck(True, "unverifiable", anchor_close=anchor)

    diff = anchor - actual
    deviation_pct = diff / actual * 100.0
    tolerance = anchor_tolerance_pct() if tolerance_pct is None else float(tolerance_pct)
    stale = abs(diff) > MIN_ABS_DIFF and abs(deviation_pct) > tolerance
    return AnchorCheck(
        ok=not stale,
        reason="anchor_stale" if stale else "ok",
        deviation_pct=round(deviation_pct, 3),
        anchor_close=anchor,
        actual_close=actual,
    )
