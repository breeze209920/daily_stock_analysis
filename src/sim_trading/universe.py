# -*- coding: utf-8 -*-
"""自动选股：从每日量化快照里按硬性风控 + 概率/盈亏比排序挑选候选标的。

数据来源
    ``data/market_quant/latest.json``（全市场日度快照，含 ``next_day_probability_pct``、
    ``risk_reward_ratio``、``trend_score``、``amount_yi``、``data_quality_status`` 等），
    由既有量化链路每日刷新，本模块只读取、不触发计算。

筛选口径（按大 A 实际可交易性）
    - 排除 ST / *ST / 退市整理（按名称）；
    - 排除当日无成交（停牌）与数据质量不达标（``data_quality_status != pass``）；
    - 成交额下限（默认 2 亿）保证流动性；
    - 价格区间（默认 2~300 元）避免仙股与超高价股难以整手配置；
    - 风险过滤（剔除高波动票）：振幅 ``amplitude_pct`` 上限、换手率 ``turnover_rate`` 上限，
      并拦掉接近涨跌停的异动（``|change_pct|`` 上限）；
    - 排序优先取 ``strict_opportunity`` / ``entry_ready``，否则按综合分排序。

说明
    快照里的 ``risk_level`` 字段实测无区分度（全市场几乎全为「高」），故不作为过滤依据，
    改用有真实分布、可量化的振幅与换手率作为波动度量。
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Optional

from src.sim_trading.entry_timing import rank_candidate_timing

logger = logging.getLogger(__name__)

DEFAULT_UNIVERSE_SIZE = int(os.getenv("SIM_TRADING_UNIVERSE_SIZE", "10"))
DEFAULT_MIN_AMOUNT_YI = float(os.getenv("SIM_TRADING_MIN_AMOUNT_YI", "2.0"))
DEFAULT_MIN_PRICE = float(os.getenv("SIM_TRADING_MIN_PRICE", "2.0"))
DEFAULT_MAX_PRICE = float(os.getenv("SIM_TRADING_MAX_PRICE", "300.0"))
# 风险过滤（剔除高波动票）：振幅 / 换手率上限 + 涨跌停异动拦截
DEFAULT_MAX_AMPLITUDE_PCT = float(os.getenv("SIM_TRADING_MAX_AMPLITUDE_PCT", "8.0"))
DEFAULT_MAX_TURNOVER_RATE = float(os.getenv("SIM_TRADING_MAX_TURNOVER_RATE", "15.0"))
DEFAULT_MAX_CHANGE_PCT = float(os.getenv("SIM_TRADING_MAX_CHANGE_PCT", "9.5"))
MAX_SNAPSHOT_AGE_DAYS = float(os.getenv("SIM_TRADING_SNAPSHOT_MAX_AGE_DAYS", "7"))

_BAD_NAME_MARKERS = ("ST", "退", "PT")


def snapshot_path() -> Path:
    """定位每日快照文件（与 ``Config.database_path`` 同级的 data 目录）。"""
    from src.config import Config

    data_dir = Path(Config.get_instance().database_path).expanduser().resolve().parent
    return data_dir / "market_quant" / "latest.json"


def _num(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return default
    return result if result == result else default


def _eligible(
    row: dict[str, Any],
    *,
    min_amount_yi: float,
    price_range: tuple[float, float],
    max_amplitude_pct: float,
    max_turnover_rate: float,
    max_change_pct: float,
) -> bool:
    name = str(row.get("name") or "")
    if not name or any(marker in name for marker in _BAD_NAME_MARKERS):
        return False
    if str(row.get("data_quality_status") or "pass") != "pass":
        return False
    if _num(row.get("volume")) <= 0:
        return False
    price = _num(row.get("close"))
    low, high = price_range
    if price < low or price > high:
        return False
    if _num(row.get("amount_yi")) < min_amount_yi:
        return False
    # 风险过滤：剔除高波动 / 高换手 / 涨跌停异动
    if max_amplitude_pct > 0 and _num(row.get("amplitude_pct")) > max_amplitude_pct:
        return False
    if max_turnover_rate > 0 and _num(row.get("turnover_rate")) > max_turnover_rate:
        return False
    if max_change_pct > 0 and abs(_num(row.get("change_pct"))) > max_change_pct:
        return False
    return True


def risk_limits(params: Optional[dict[str, Any]] = None) -> dict[str, float]:
    """从策略参数解析波动过滤阈值，缺省回落环境变量/内置默认值。

    参数名与前端配置项一致：``min_amount_yi`` / ``max_amplitude_pct`` /
    ``max_turnover_rate`` / ``max_change_pct``。
    """
    params = params or {}

    def pick(key: str, default: float) -> float:
        value = params.get(key)
        return default if value is None else _num(value, default)

    return {
        "min_amount_yi": pick("min_amount_yi", DEFAULT_MIN_AMOUNT_YI),
        "max_amplitude_pct": pick("max_amplitude_pct", DEFAULT_MAX_AMPLITUDE_PCT),
        "max_turnover_rate": pick("max_turnover_rate", DEFAULT_MAX_TURNOVER_RATE),
        "max_change_pct": pick("max_change_pct", DEFAULT_MAX_CHANGE_PCT),
    }


def _rank_score(row: dict[str, Any]) -> float:
    """综合排序分：优先严格机会/可入场，再按概率、盈亏比、趋势与价值分加权。"""
    score = 0.0
    if row.get("strict_opportunity"):
        score += 40.0
    if row.get("entry_ready"):
        score += 20.0
    score += _num(row.get("next_day_probability_pct")) * 0.8
    score += min(_num(row.get("risk_reward_ratio")), 5.0) * 6.0
    score += _num(row.get("trend_score")) * 0.2
    score += _num(row.get("next_day_value_score")) * 0.15
    score += min(_num(row.get("amount_yi")), 50.0) * 0.2
    score -= {"低": 0.0, "中": 4.0, "高": 8.0}.get(str(row.get("risk_level") or ""), 4.0)
    return score


def load_snapshot() -> Optional[dict[str, Any]]:
    path = snapshot_path()
    if not path.exists():
        logger.warning("[sim_universe] 快照不存在：%s", path)
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("[sim_universe] 快照解析失败：%s", exc)
        return None


def select_candidates(
    *,
    limit: int = DEFAULT_UNIVERSE_SIZE,
    min_amount_yi: float = DEFAULT_MIN_AMOUNT_YI,
    price_range: tuple[float, float] = (DEFAULT_MIN_PRICE, DEFAULT_MAX_PRICE),
    max_amplitude_pct: float = DEFAULT_MAX_AMPLITUDE_PCT,
    max_turnover_rate: float = DEFAULT_MAX_TURNOVER_RATE,
    max_change_pct: float = DEFAULT_MAX_CHANGE_PCT,
) -> list[dict[str, Any]]:
    """返回按综合分排序的候选标的（含选入理由），取不到快照时返回空列表。"""
    snapshot = load_snapshot()
    if not snapshot:
        return []
    universe = snapshot.get("universe") or []
    if not isinstance(universe, list):
        return []

    scored: list[tuple[float, dict[str, Any]]] = []
    for row in universe:
        if not isinstance(row, dict) or not row.get("code"):
            continue
        if not _eligible(
            row,
            min_amount_yi=min_amount_yi,
            price_range=price_range,
            max_amplitude_pct=max_amplitude_pct,
            max_turnover_rate=max_turnover_rate,
            max_change_pct=max_change_pct,
        ):
            continue
        scored.append((_rank_score(row), row))
    scored.sort(key=lambda item: item[0], reverse=True)

    picked: list[dict[str, Any]] = []
    for score, row in scored[: max(1, int(limit))]:
        timing = rank_candidate_timing(row)
        picked.append(
            {
                "code": str(row.get("code")),
                "name": str(row.get("name") or ""),
                "close": _num(row.get("close")),
                "probability_pct": _num(row.get("next_day_probability_pct")),
                "risk_reward_ratio": _num(row.get("risk_reward_ratio")),
                "trend_score": _num(row.get("trend_score")),
                "amount_yi": _num(row.get("amount_yi")),
                "amplitude_pct": _num(row.get("amplitude_pct")),
                "turnover_rate": _num(row.get("turnover_rate")),
                "change_pct": _num(row.get("change_pct")),
                # 模型预测区间（供「极值反转」策略计算相对高位/低位参考带）
                "expected_upside_pct": _num(row.get("expected_upside_pct")),
                "expected_downside_pct": _num(row.get("expected_downside_pct")),
                "risk_level": str(row.get("risk_level") or ""),
                "grade": str(row.get("opportunity_grade") or ""),
                "score": round(score, 2),
                "entry_score": timing["entry_score"],
                "entry_label": timing["entry_label"],
                "entry_reasons": timing["entry_reasons"],
                "reason": "；".join(str(r) for r in (row.get("reasons") or [])[:3]) or "量化快照综合优选",
            }
        )
    return picked


def snapshot_meta() -> dict[str, Any]:
    snapshot = load_snapshot() or {}
    return {
        "available": bool(snapshot),
        "trade_date": snapshot.get("trade_date") or "",
        "generated_at": snapshot.get("generated_at") or "",
        "universe_size": snapshot.get("universe_size") or 0,
        "data_source": snapshot.get("data_source") or "",
    }
