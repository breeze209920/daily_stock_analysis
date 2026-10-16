# -*- coding: utf-8 -*-
"""下一交易日 A 股大盘走势预测（大盘天气·次日预报）。

与既有「大盘天气」(`api/v1/endpoints/weather.py`) 的关系：
    ``/weather/current`` 是**当日盘面状态**的即时温度计；本模块是它的次日延伸，
    对「下一个交易日的方向 / 波动区间 / 成交量 / 资金流向 / 情绪」给出多维度预测。

口径约定（避免"预测哪天"含糊）：
    - ``anchor_trade_date``：预测所依据的数据基准日，取**最后一次已收盘**的交易日；
    - ``target_trade_date``：``anchor_trade_date`` 之后的下一个交易日，即被预测对象；
    - 若生成时 target 当日盘中尚未收盘，``target_status="in_progress"``，并在
      ``notes`` 里显式说明「盘中口径」；否则 ``target_status="upcoming"``。

数据来源（全部 fail-open，缺哪一维就降权剔除，绝不臆造数值）：
    1. 日线仓库 ``data/warehouse.duckdb`` 的 ``daily_bars``：市场宽度（涨跌家数 /
       board-aware 涨停跌停）、等权全市场收益、逐日成交额 → 宽度 / 动能 / 量能 / 波动；
    2. 大盘复盘落库记录（``MarketReviewService.get_latest``）：指数技术面（MA/MACD/RSI/
       量比/支撑压力）、``market_regime``（位置 / 20 日振幅）、两融、主力资金净流入、外围姿态、
       以及该次复盘自己的 ``data_status``（哪些上游数据缺失）；
    3. 短复盘情绪缓存（``ShortTermReviewService.get_daily_sentiment_data``）：炸板率 /
       昨日涨停溢价 / 赚钱效应 / 连板高度 / 龙虎榜净买额。

可解释性：每个维度输出 ``score``(-1~1) / ``weight`` / ``contribution`` / ``evidence`` /
``source`` / ``as_of`` / ``status``，并汇总 ``data_support``（完备度 + 缺失清单）；
``explain`` 给出结论摘要、主要理由与风险点。
"""

from __future__ import annotations

import logging
import math
import os
import threading
import time
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from src.utils.data_processing import safe_float
from src.utils.duckdb_read import open_duckdb_readonly

logger = logging.getLogger(__name__)

SCHEMA_VERSION = "market-weather-forecast-v1"

#: 方向维度权重（缺失维度会被剔除并按剩余维度重新归一化）
DIMENSION_WEIGHTS: Dict[str, float] = {
    "trend": 0.24,       # 指数技术面（大盘复盘）
    "breadth": 0.20,     # 市场宽度（涨跌家数 / 涨停跌停）
    "capital": 0.18,     # 资金流向（主力 / 两融 / 龙虎榜）
    "sentiment": 0.16,   # 情绪指标（炸板率 / 赚钱效应 / 连板）
    "momentum": 0.12,    # 市场动能（等权全市场近 5/20 日）
    "volume": 0.06,      # 量能（逐日成交额趋势）
    "global": 0.04,      # 外围（盘前全球综合评分）
}

DIMENSION_LABELS: Dict[str, str] = {
    "trend": "指数技术面",
    "breadth": "市场宽度",
    "capital": "资金流向",
    "sentiment": "情绪指标",
    "momentum": "市场动能",
    "volume": "量能",
    "global": "外围市场",
}

#: 方向判定阈值：综合分绝对值低于该值时判为震荡
DIRECTION_THRESHOLD = 0.12
#: 方向概率的展开斜率（综合分越大，偏多概率越高）
PROBABILITY_SCALE = 1.6

#: 方向概率的「温度」（>1 = 向均匀分布回落，抑制过度自信）。
#: 为什么需要（2026-10-15 口径审计）：综合分是有界评分（|composite| 通常 ≤0.5），
#: 而 PROBABILITY_SCALE=1.6 的线性展开没有任何实测依据，于是 composite=−0.27 就把
#: 「上涨概率」压到 4.3%、composite=−0.5 时低到 1% 量级——**等权全市场收涨比例**在
#: 实测样本里从未低于 17.6%（近 5 个交易日区间 0.176~0.544），4% 这种断言不可信；
#: 它还会被当个股先验、并直接显示在首页预报块上。温度缩放是抑制过度自信的标准做法，
#: 且保持概率排序不变。默认 2.0 = 把 4.3% 抬回 13%、69% 压到 41% 一线（可用
#: ``MARKET_PROB_TEMPERATURE=1`` 回滚到旧口径，或用台账逐日核对后再调）。
MARKET_PROB_TEMPERATURE = float(os.getenv("MARKET_PROB_TEMPERATURE", "2.0") or 2.0)


def _apply_probability_temperature(probs: Dict[str, float]) -> Dict[str, float]:
    """对方向概率做温度缩放 p' ∝ p^(1/T) 后归一（T≤1 时原样返回）。"""
    temp = MARKET_PROB_TEMPERATURE
    if not (temp > 1.0):
        return probs
    try:
        scaled = {k: max(0.0, float(v)) ** (1.0 / temp) for k, v in probs.items()}
        total = sum(scaled.values())
        if total <= 0:
            return probs
        return {k: round(v / total, 4) for k, v in scaled.items()}
    except Exception:  # noqa: BLE001 - 概率缩放失败不得影响预报
        return probs
#: 波动区间半宽（%）的下限 / 上限，以及方向漂移的上限
BAND_FLOOR_PCT = 0.35
BAND_CEIL_PCT = 3.20
DRIFT_CEIL_PCT = 1.00
#: 仓库行情超过该天数未更新则标记 stale（仍参与打分，但显式提示）
WAREHOUSE_STALE_DAYS = 5
#: 预测结果进程内缓存秒数（`refresh=True` 可绕过）
DEFAULT_FORECAST_TTL_SECONDS = 300
#: 主力资金净流入的饱和尺度（亿元，tanh 量纲）。实测单日主力净流入常见 ±100~400 亿，
#: 400 亿已接近满仓级极端值，故以 ±400 亿作为接近饱和的经验量纲（对齐原北向 ±60 亿的量纲思想）。
MAIN_NET_INFLOW_SATURATION_YI = 400.0


# ----------------------------------------------------------------------
# 输入快照（采集层产出，纯计算层只消费）
# ----------------------------------------------------------------------


@dataclass(frozen=True)
class MarketProxyPoint:
    """日线仓库聚合出的单个交易日全市场快照。"""

    trade_date: str
    stock_count: int
    avg_pct: float
    up_count: int
    down_count: int
    limit_up_count: int
    limit_down_count: int
    total_amount_yi: Optional[float]


@dataclass(frozen=True)
class IndexSnapshot:
    """大盘复盘记录里的核心指数快照（默认上证指数）。"""

    symbol: str
    name: str
    close: Optional[float]
    change_pct: Optional[float]
    trend: str = ""
    trend_label: str = ""
    ma_alignment: str = ""
    signal_score: Optional[float] = None
    ma20: Optional[float] = None
    ma60: Optional[float] = None
    rsi_12: Optional[float] = None
    macd_status: str = ""
    volume_ratio_5d: Optional[float] = None
    volume_trend: str = ""
    kline_pred_action: str = ""
    kline_pred_reason: str = ""
    support_levels: Tuple[float, ...] = ()
    resistance_levels: Tuple[float, ...] = ()
    as_of: Optional[str] = None


@dataclass(frozen=True)
class CapitalSnapshot:
    """资金流向：主力净流入 / 两融余额变化 / 龙虎榜净买额（均可缺失）。

    ``northbound_*`` 为北向停发前的历史字段，仅保留兼容既有引用、不参与打分。
    """

    northbound_net_yi: Optional[float] = None
    northbound_source: str = ""
    main_net_inflow_yi: Optional[float] = None
    main_net_inflow_ratio_pct: Optional[float] = None
    main_net_inflow_source: str = ""
    main_net_inflow_trade_date: str = ""
    margin_balance_yi: Optional[float] = None
    margin_change_yi: Optional[float] = None
    margin_trade_date: str = ""
    dragon_tiger_net_buy_yi: Optional[float] = None
    institution_buy_count: Optional[int] = None
    trader_buy_count: Optional[int] = None
    as_of: Optional[str] = None


@dataclass(frozen=True)
class SentimentSnapshot:
    """情绪指标：涨停跌停 / 炸板率 / 昨日涨停溢价 / 赚钱效应 / 连板高度。"""

    limit_up_count: Optional[int] = None
    limit_down_count: Optional[int] = None
    fry_board_rate_pct: Optional[float] = None
    prev_limit_up_avg_return_pct: Optional[float] = None
    profit_effect_score: Optional[float] = None
    profit_effect_label: str = ""
    highest_board: Optional[int] = None
    as_of: Optional[str] = None


@dataclass(frozen=True)
class GlobalSnapshot:
    """外围市场：盘前全球综合评分与风险姿态。"""

    global_score: Optional[float] = None
    risk_posture: str = ""
    as_of: Optional[str] = None


@dataclass(frozen=True)
class ForecastInputs:
    """预测输入：采集层可注入，纯计算层无需触网。"""

    as_of: datetime
    anchor_trade_date: Optional[str] = None
    target_trade_date: Optional[str] = None
    market_history: Tuple[MarketProxyPoint, ...] = ()
    market_history_source: str = ""
    index: Optional[IndexSnapshot] = None
    regime: Dict[str, Any] = field(default_factory=dict)
    review_stats: Dict[str, Any] = field(default_factory=dict)
    capital: Optional[CapitalSnapshot] = None
    sentiment: Optional[SentimentSnapshot] = None
    global_snapshot: Optional[GlobalSnapshot] = None
    notes: Tuple[str, ...] = ()
    missing: Tuple[str, ...] = ()


# ----------------------------------------------------------------------
# 纯计算辅助
# ----------------------------------------------------------------------


def _round(value: Any, digits: int = 2) -> Optional[float]:
    try:
        if value is None:
            return None
        return round(float(value), digits)
    except (TypeError, ValueError):
        return None


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _saturate(value: float, scale: float) -> float:
    """把无界原始量压到 (-1, 1)：``tanh(value / scale)``。

    ``scale`` 是该指标的经验量纲（如北向资金 60 亿、宽度比 1.0），
    这样不同维度可以相加，且增量收益递减（越极端越难再放大）。
    """
    if not scale:
        return 0.0
    try:
        return math.tanh(float(value) / float(scale))
    except (TypeError, ValueError):
        return 0.0


def _weighted_mean(pairs: Sequence[Tuple[float, float]]) -> Optional[float]:
    total_weight = sum(weight for _value, weight in pairs if weight > 0)
    if total_weight <= 0:
        return None
    return sum(value * weight for value, weight in pairs if weight > 0) / total_weight


def _market_level_series(history: Sequence[MarketProxyPoint]) -> List[float]:
    """把等权全市场日收益复原成指数化净值序列（首日 = 100）。"""
    level = 100.0
    series: List[float] = []
    for point in history:
        level *= 1.0 + safe_float(point.avg_pct) / 100.0
        series.append(level)
    return series


def _pct_change(series: Sequence[float], lookback: int) -> Optional[float]:
    if len(series) <= lookback:
        return None
    base = series[-1 - lookback]
    if not base:
        return None
    return (series[-1] / base - 1.0) * 100.0


def _stddev(values: Sequence[float]) -> Optional[float]:
    if len(values) < 2:
        return None
    mean = sum(values) / len(values)
    variance = sum((v - mean) ** 2 for v in values) / (len(values) - 1)
    return math.sqrt(variance)


def _mean(values: Sequence[float]) -> Optional[float]:
    if not values:
        return None
    return sum(values) / len(values)


def _amount_ratio(history: Sequence[MarketProxyPoint]) -> Tuple[Optional[float], Optional[float], Optional[float]]:
    """返回 (近 3 日均额 / 前 5 日均额, 近 3 日均额, 前 5 日均额)。"""
    amounts = [p.total_amount_yi for p in history if p.total_amount_yi]
    if len(amounts) < 8:
        return None, None, None
    recent = _mean(amounts[-3:])
    previous = _mean(amounts[-8:-3])
    if not recent or not previous:
        return None, None, None
    return recent / previous, recent, previous


def _dimension(
    key: str,
    *,
    score: Optional[float],
    evidence: Sequence[str],
    source: str,
    as_of: Optional[str] = None,
    status: str = "ok",
) -> Dict[str, Any]:
    """构造单个维度结果（``score=None`` 表示该维度不可用）。"""
    return {
        "key": key,
        "label": DIMENSION_LABELS.get(key, key),
        "score": _round(score, 4) if score is not None else None,
        "status": status,
        "source": source,
        "as_of": as_of,
        "evidence": [str(item) for item in evidence if item],
    }


def _sign_of(value: Optional[float]) -> float:
    if value is None:
        return 0.0
    return 1.0 if value > 0 else (-1.0 if value < 0 else 0.0)


# ----------------------------------------------------------------------
# 各维度打分（纯函数，便于单测与回归）
# ----------------------------------------------------------------------


def _score_trend(inputs: ForecastInputs) -> Dict[str, Any]:
    index = inputs.index
    if index is None or index.signal_score is None:
        return _dimension(
            "trend",
            score=None,
            evidence=["未取到大盘复盘中的指数技术面（signal_score 缺失）"],
            source="大盘复盘（market_review_analyses）",
            status="missing",
        )

    evidence = [
        f"{index.name or index.symbol} 收 {index.close:.2f}（{index.change_pct:+.2f}%）"
        if index.close is not None and index.change_pct is not None
        else f"{index.name or index.symbol} 技术面快照",
        f"技术面评分 {index.signal_score:.0f}/100",
    ]
    score = _saturate(index.signal_score - 50.0, 25.0) * 0.85
    if index.trend in {"UP", "多头排列"} or (index.trend_label or "").startswith("多头"):
        score += 0.12
        evidence.append("均线多头排列")
    elif index.trend in {"DOWN", "空头排列"} or (index.trend_label or "").startswith("空头"):
        score -= 0.12
        evidence.append("均线空头排列")
    if index.ma_alignment:
        evidence.append(index.ma_alignment)
    if index.close and index.ma20:
        bias = (index.close / index.ma20 - 1.0) * 100.0
        evidence.append(f"相对 MA20 偏离 {bias:+.2f}%")
        score += _clamp(bias / 10.0, -0.15, 0.15)
    if index.macd_status:
        evidence.append(f"MACD {index.macd_status}")
    if index.rsi_12 is not None:
        evidence.append(f"RSI12 {index.rsi_12:.1f}")
    return _dimension(
        "trend",
        score=_clamp(score, -1.0, 1.0),
        evidence=evidence,
        source="大盘复盘（market_review_analyses）",
        as_of=index.as_of,
    )


def _score_breadth(inputs: ForecastInputs) -> Dict[str, Any]:
    stats = dict(inputs.review_stats or {})
    latest = inputs.market_history[-1] if inputs.market_history else None

    up = stats.get("up_count")
    down = stats.get("down_count")
    limit_up = stats.get("limit_up_count")
    limit_down = stats.get("limit_down_count")
    source = "大盘复盘·市场统计（live/warehouse 对齐）"
    as_of = str(stats.get("stats_date") or "") or None

    if up is None or down is None:
        if latest is None:
            return _dimension(
                "breadth",
                score=None,
                evidence=["涨跌家数与仓库宽度均不可用"],
                source=source,
                status="missing",
            )
        up = latest.up_count
        down = latest.down_count
        limit_up = latest.limit_up_count
        limit_down = latest.limit_down_count
        source = f"日线仓库 daily_bars（{inputs.market_history_source or 'warehouse.duckdb'}）"
        as_of = latest.trade_date
        stats["stats_source"] = "warehouse"

    up_i = int(safe_float(up))
    down_i = int(safe_float(down))
    denom = max(up_i + down_i, 1)
    ratio = (up_i - down_i) / denom  # -1 ~ 1
    lu_i = int(safe_float(limit_up))
    ld_i = int(safe_float(limit_down))
    limit_tilt = _saturate(lu_i - ld_i, 30.0)

    evidence = [
        f"上涨 {up_i} 家 / 下跌 {down_i} 家（宽度 {ratio * 100:+.1f}%）",
        f"涨停 {lu_i} 家 / 跌停 {ld_i} 家（净 {lu_i - ld_i:+d}）",
    ]
    amount_yi = stats.get("total_amount")
    if amount_yi:
        evidence.append(f"成交额 {safe_float(amount_yi):.0f} 亿")
    if stats.get("stats_source"):
        evidence.append(f"统计口径 {stats.get('stats_source')}")

    return _dimension(
        "breadth",
        score=_clamp(ratio * 0.75 + limit_tilt * 0.35, -1.0, 1.0),
        evidence=evidence,
        source=source,
        as_of=as_of,
    )


def _score_momentum(inputs: ForecastInputs) -> Dict[str, Any]:
    history = inputs.market_history
    if len(history) < 6:
        return _dimension(
            "momentum",
            score=None,
            evidence=["等权全市场收益序列不足 6 个交易日"],
            source="日线仓库 daily_bars",
            status="missing",
        )
    level = _market_level_series(history)
    mom5 = _pct_change(level, 5)
    mom20 = _pct_change(level, 20)
    ma20 = _mean(level[-20:]) if len(level) >= 20 else None
    bias20 = (level[-1] / ma20 - 1.0) * 100.0 if ma20 else None

    blended = (0.55 * safe_float(mom5) + 0.45 * safe_float(bias20)) if bias20 is not None else safe_float(mom5)
    latest = history[-1]
    evidence = [
        f"等权全市场近 5 日 {safe_float(mom5):+.2f}%"
        + (f"、近 20 日 {safe_float(mom20):+.2f}%" if mom20 is not None else ""),
    ]
    if bias20 is not None:
        evidence.append(f"相对 20 日均线 {bias20:+.2f}%")
    evidence.append(
        f"样本 {latest.stock_count} 只（{latest.trade_date}），当日等权 {latest.avg_pct:+.2f}%"
    )
    return _dimension(
        "momentum",
        score=_clamp(_saturate(blended, 2.5), -1.0, 1.0),
        evidence=evidence,
        source="日线仓库 daily_bars",
        as_of=latest.trade_date,
    )


def _score_volume(inputs: ForecastInputs, momentum_score: Optional[float]) -> Dict[str, Any]:
    ratio, recent, previous = _amount_ratio(inputs.market_history)
    sign = _sign_of(momentum_score)
    if ratio is None:
        index = inputs.index
        vr = index.volume_ratio_5d if index else None
        if vr is None:
            return _dimension(
                "volume",
                score=None,
                evidence=["成交额序列不足 8 个交易日，且指数量比缺失"],
                source="日线仓库 daily_bars / 大盘复盘指数量比",
                status="missing",
            )
        regime = inputs.index.volume_trend or ("放量" if vr >= 1.1 else "缩量" if vr <= 0.9 else "持平")
        return _dimension(
            "volume",
            score=_clamp(_saturate(vr - 1.0, 0.35) * sign, -1.0, 1.0),
            evidence=[
                f"指数 5 日量比 {safe_float(vr):.2f}（{regime}）",
                f"量价配合方向：{'上涨放量' if sign > 0 else '下跌放量' if sign < 0 else '方向中性'}",
            ],
            source="大盘复盘指数量比（warehouse 成交额序列不足）",
            as_of=inputs.index.as_of,
            status="partial",
        )

    regime = "放量" if ratio >= 1.12 else ("缩量" if ratio <= 0.90 else "持平")
    if regime == "持平":
        coupling = f"量能持平（方向{'偏多' if sign > 0 else '偏空' if sign < 0 else '中性'}）"
    else:
        coupling = f"{regime}{'上涨' if sign > 0 else '下跌' if sign < 0 else '（方向中性）'}"
    evidence = [
        f"近 3 日均额 {safe_float(recent):.0f} 亿 / 前 5 日均额 {safe_float(previous):.0f} 亿（{ratio:.2f}×，{regime}）",
        f"量价配合：{coupling}（动能分 "
        f"{_round(momentum_score) if momentum_score is not None else 'N/A'}）",
    ]
    return _dimension(
        "volume",
        score=_clamp(_saturate(ratio - 1.0, 0.15) * sign, -1.0, 1.0),
        evidence=evidence,
        source="日线仓库 daily_bars 成交额",
        as_of=inputs.market_history[-1].trade_date,
    )


def _score_capital(inputs: ForecastInputs) -> Dict[str, Any]:
    capital = inputs.capital
    if capital is None:
        return _dimension(
            "capital",
            score=None,
            evidence=["主力 / 两融 / 龙虎榜资金数据均未取到"],
            source="大盘复盘·主力资金/两融 + 短复盘龙虎榜",
            status="missing",
        )

    parts: List[Tuple[float, float]] = []
    evidence: List[str] = []
    # 北向实时净买额已停发，资金打分改用主力资金净流入（权重与原北向一致 0.6）
    if capital.main_net_inflow_yi is not None:
        parts.append((_saturate(capital.main_net_inflow_yi, MAIN_NET_INFLOW_SATURATION_YI), 0.6))
        # 净占比跨日可比（绝对值受成交额影响），与亿元并列展示
        detail = []
        if capital.main_net_inflow_ratio_pct is not None:
            detail.append(f"{capital.main_net_inflow_ratio_pct:+.2f}%")
        if capital.main_net_inflow_trade_date:
            detail.append(capital.main_net_inflow_trade_date)
        evidence.append(
            f"主力资金净流入 {capital.main_net_inflow_yi:+.1f} 亿"
            + (f"（{'，'.join(detail)}）" if detail else "")
        )
    if capital.margin_change_yi is not None:
        parts.append((_saturate(capital.margin_change_yi, 60.0), 0.4))
        evidence.append(
            f"两融余额 {safe_float(capital.margin_balance_yi):.0f} 亿，日变化 {capital.margin_change_yi:+.1f} 亿"
            + (f"（{capital.margin_trade_date}）" if capital.margin_trade_date else "")
        )
    if capital.dragon_tiger_net_buy_yi is not None:
        parts.append((_saturate(capital.dragon_tiger_net_buy_yi, 8.0), 0.35))
        detail = []
        if capital.institution_buy_count is not None:
            detail.append(f"机构席位 {capital.institution_buy_count} 家")
        if capital.trader_buy_count is not None:
            detail.append(f"游资/主力席位 {capital.trader_buy_count} 家")
        evidence.append(
            f"龙虎榜净买额 TOP10 合计 {capital.dragon_tiger_net_buy_yi:+.2f} 亿"
            + (f"（{'、'.join(detail)}）" if detail else "")
        )

    score = _weighted_mean(parts)
    if score is None:
        return _dimension(
            "capital",
            score=None,
            evidence=evidence or ["资金面数据不可用"],
            source="大盘复盘·主力资金/两融 + 短复盘龙虎榜",
            status="missing",
        )
    return _dimension(
        "capital",
        score=_clamp(score, -1.0, 1.0),
        evidence=evidence,
        source="大盘复盘·主力资金/两融 + 短复盘龙虎榜",
        as_of=capital.as_of,
        status="ok" if len(parts) >= 2 else "partial",
    )


def _score_sentiment(inputs: ForecastInputs) -> Dict[str, Any]:
    snap = inputs.sentiment
    if snap is None:
        return _dimension(
            "sentiment",
            score=None,
            evidence=["短复盘情绪数据未取到"],
            source="短复盘（short_term_review）",
            status="missing",
        )

    parts: List[Tuple[float, float]] = []
    evidence: List[str] = []
    if snap.profit_effect_score is not None:
        parts.append((_saturate(snap.profit_effect_score - 5.0, 2.5), 0.4))
        evidence.append(
            f"赚钱效应 {safe_float(snap.profit_effect_score):.0f}/10"
            + (f"（{snap.profit_effect_label}）" if snap.profit_effect_label else "")
        )
    if snap.fry_board_rate_pct is not None:
        parts.append((-_saturate(snap.fry_board_rate_pct - 20.0, 25.0), 0.3))
        evidence.append(f"炸板率 {snap.fry_board_rate_pct:.1f}%")
    if snap.prev_limit_up_avg_return_pct is not None:
        parts.append((_saturate(snap.prev_limit_up_avg_return_pct, 2.5), 0.3))
        evidence.append(f"昨日涨停今日平均溢价 {snap.prev_limit_up_avg_return_pct:+.2f}%")
    if snap.limit_up_count is not None or snap.limit_down_count is not None:
        evidence.append(
            f"涨停 {int(safe_float(snap.limit_up_count))} 家 / 跌停 {int(safe_float(snap.limit_down_count))} 家"
        )
    if snap.highest_board is not None:
        evidence.append(f"最高连板 {snap.highest_board} 板")

    score = _weighted_mean(parts)
    if score is None:
        return _dimension(
            "sentiment",
            score=None,
            evidence=evidence or ["情绪分项均缺失"],
            source="短复盘（short_term_review）",
            status="missing",
        )
    return _dimension(
        "sentiment",
        score=_clamp(score, -1.0, 1.0),
        evidence=evidence,
        source="短复盘（short_term_review）",
        as_of=snap.as_of,
        status="ok" if len(parts) >= 2 else "partial",
    )


def _score_global(inputs: ForecastInputs) -> Dict[str, Any]:
    snap = inputs.global_snapshot
    if snap is None or snap.global_score is None:
        return _dimension(
            "global",
            score=None,
            evidence=["盘前全球综合评分缺失"],
            source="盘前研判（pre_market_analyses）",
            status="missing",
        )
    posture_cn = {"risk_on": "偏多", "risk_off": "偏空"}.get(snap.risk_posture or "", "中性")
    return _dimension(
        "global",
        score=_clamp(_saturate(snap.global_score, 2.0), -1.0, 1.0),
        evidence=[
            f"全球综合评分 {snap.global_score:+.2f}（外围姿态{posture_cn}）",
        ],
        source="盘前研判（pre_market_analyses）",
        as_of=snap.as_of,
    )


def _compose_direction(dimensions: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    available = [d for d in dimensions if d["score"] is not None]
    if not available:
        return {
            "label": "unknown",
            "label_cn": "数据不足",
            "composite_score": None,
            "confidence": "低",
            "confidence_score": 0.0,
            "probabilities": {"up": None, "flat": None, "down": None},
        }

    total_weight = 0.0
    composite = 0.0
    for item in available:
        weight = DIMENSION_WEIGHTS.get(item["key"], 0.0)
        item["weight"] = round(weight, 4)
        contribution = item["score"] * weight
        item["contribution"] = round(contribution, 4)
        composite += contribution
        total_weight += weight
    composite = composite / total_weight if total_weight else 0.0

    for item in dimensions:
        if item["score"] is None:
            item["weight"] = 0.0
            item["contribution"] = 0.0

    if composite >= DIRECTION_THRESHOLD:
        label, label_cn = "up", "偏多"
    elif composite <= -DIRECTION_THRESHOLD:
        label, label_cn = "down", "偏空"
    else:
        label, label_cn = "sideways", "震荡"

    raw_up = max(0.0, composite) * PROBABILITY_SCALE + 0.05
    raw_down = max(0.0, -composite) * PROBABILITY_SCALE + 0.05
    raw_flat = max(0.05, 1.0 - abs(composite) * 1.4)
    total = raw_up + raw_flat + raw_down
    probabilities = {
        "up": round(raw_up / total, 4),
        "flat": round(raw_flat / total, 4),
        "down": round(raw_down / total, 4),
    }
    # 抑制过度自信：线性展开的极端概率（如 up=4%）在实测的等权全市场收涨比例
    # （0.176~0.544）面前站不住脚，且会被当个股先验与对外显示（见 MARKET_PROB_TEMPERATURE）。
    probabilities = _apply_probability_temperature(probabilities)

    completeness = len(available) / max(len(DIMENSION_WEIGHTS), 1)
    confidence_score = _clamp(0.55 * completeness + 0.45 * min(1.0, abs(composite) / 0.35), 0.0, 1.0)
    confidence = "高" if confidence_score >= 0.75 else ("中" if confidence_score >= 0.5 else "低")
    return {
        "label": label,
        "label_cn": label_cn,
        "composite_score": round(composite, 4),
        "confidence": confidence,
        "confidence_score": round(confidence_score, 4),
        "probabilities": probabilities,
    }


def _build_volatility(inputs: ForecastInputs, composite: Optional[float]) -> Dict[str, Any]:
    regime_features = dict(inputs.regime.get("features") or {}) if inputs.regime else {}
    amplitude_pct20 = regime_features.get("amplitude_pct20")
    returns = [safe_float(p.avg_pct) for p in inputs.market_history]
    sigma_market = _stddev(returns[-20:]) if len(returns) >= 5 else None

    if amplitude_pct20 is None:
        return {
            "status": "missing",
            "band_pct": None,
            "drift_pct": None,
            "pred_low_pct": None,
            "pred_high_pct": None,
            "pred_close_pct": None,
            "range_pct": None,
            "anchor_close": None,
            "points": None,
            "amplitude_pct20": None,
            "sigma_market_pct": _round(sigma_market, 3),
            "volatility_regime": None,
            "method": "缺少指数 20 日振幅（market_regime 未落库）",
            "evidence": [
                "大盘复盘记录的 market_regime.features.amplitude_pct20 缺失，无法给出点位区间"
            ],
        }

    band_pct = _clamp(0.55 * safe_float(amplitude_pct20) + 0.20, BAND_FLOOR_PCT, BAND_CEIL_PCT)
    drift_pct = _clamp(safe_float(composite) * 0.45 * band_pct, -DRIFT_CEIL_PCT, DRIFT_CEIL_PCT)
    pred_close_pct = drift_pct
    pred_low_pct = pred_close_pct - band_pct
    pred_high_pct = pred_close_pct + band_pct

    volatility_regime = None
    if sigma_market is not None:
        volatility_regime = "高" if sigma_market >= 3.0 else ("低" if sigma_market <= 1.8 else "中")

    anchor_close = inputs.index.close if inputs.index else None
    points = None
    if anchor_close:
        points = {
            "pred_low": _round(anchor_close * (1.0 + pred_low_pct / 100.0), 2),
            "pred_close": _round(anchor_close * (1.0 + pred_close_pct / 100.0), 2),
            "pred_high": _round(anchor_close * (1.0 + pred_high_pct / 100.0), 2),
        }

    evidence = [
        f"指数 20 日均振幅 {safe_float(amplitude_pct20):.2f}% → 次日区间半宽 {band_pct:.2f}%",
    ]
    if sigma_market is not None:
        evidence.append(f"全市场等权日收益波动 {sigma_market:.2f}%（{len(returns[-20:])} 日）")
    if anchor_close:
        evidence.append(f"以 {anchor_close:.2f} 为锚：{points['pred_low']:.2f} ~ {points['pred_high']:.2f}")

    return {
        "status": "ok",
        "band_pct": _round(band_pct, 3),
        "drift_pct": _round(drift_pct, 3),
        "pred_low_pct": _round(pred_low_pct, 3),
        "pred_high_pct": _round(pred_high_pct, 3),
        "pred_close_pct": _round(pred_close_pct, 3),
        "range_pct": _round(pred_high_pct - pred_low_pct, 3),
        "anchor_close": _round(anchor_close, 2),
        "anchor_since": inputs.index.as_of if inputs.index else None,
        "points": points,
        "amplitude_pct20": _round(amplitude_pct20, 3),
        "sigma_market_pct": _round(sigma_market, 3),
        "volatility_regime": volatility_regime,
        "method": "区间半宽 = 0.55×指数20日均振幅 + 0.20%（限幅 0.35~3.20%）；方向漂移 = 综合分 × 0.45 × 半宽",
        "evidence": evidence,
    }


def _build_explain(
    direction: Dict[str, Any],
    dimensions: Sequence[Dict[str, Any]],
    volatility: Dict[str, Any],
    inputs: ForecastInputs,
) -> Dict[str, Any]:
    scored = [d for d in dimensions if d["score"] is not None]
    positives = sorted(scored, key=lambda d: d["contribution"] or 0.0, reverse=True)
    reasons = [
        f"{d['label']} {d['score']:+.2f}（权重 {d['weight']:.2f}，贡献 {d['contribution']:+.3f}）：{(d['evidence'] or ['—'])[0]}"
        for d in positives[:3]
        if (d["contribution"] or 0.0) > 0
    ]
    risks: List[str] = [
        f"{d['label']} {d['score']:+.2f}：{(d['evidence'] or ['—'])[0]}"
        for d in positives[-2:]
        if (d["contribution"] or 0.0) < 0
    ]
    missing = [d["label"] for d in dimensions if d["score"] is None]
    if missing:
        risks.append("数据缺失维度：" + "、".join(missing) + "（已从权重中剔除）")
    for note in inputs.notes:
        risks.append(note)

    if direction["composite_score"] is None:
        summary = "关键数据不足，无法给出方向判断"
    else:
        probs = direction["probabilities"]
        summary = (
            f"综合分 {direction['composite_score']:+.2f}（{direction['label_cn']}，置信{direction['confidence']}）："
            f"上涨 {probs['up'] * 100:.0f}% / 震荡 {probs['flat'] * 100:.0f}% / 下跌 {probs['down'] * 100:.0f}%"
        )
        if volatility.get("points"):
            pts = volatility["points"]
            summary += (
                f"；预计区间 {pts['pred_low']:.2f}~{pts['pred_high']:.2f}"
                f"（中枢 {pts['pred_close']:.2f}，振幅 {volatility['range_pct']:.2f}%）"
            )
    return {"summary": summary, "reasons": reasons, "risks": risks}


def build_next_day_forecast(inputs: ForecastInputs) -> Dict[str, Any]:
    """纯计算入口：把采集到的快照合成为次日大盘预测（无 IO、可回归）。"""
    trend = _score_trend(inputs)
    momentum = _score_momentum(inputs)
    dimensions = [
        trend,
        _score_breadth(inputs),
        _score_capital(inputs),
        _score_sentiment(inputs),
        momentum,
        _score_volume(inputs, momentum["score"]),
        _score_global(inputs),
    ]
    direction = _compose_direction(dimensions)
    volatility = _build_volatility(inputs, direction["composite_score"])
    volume_ratio, recent_amount, previous_amount = _amount_ratio(inputs.market_history)
    volume_block = {
        "status": "ok" if volume_ratio is not None else "partial",
        "regime": (
            "放量" if volume_ratio is not None and volume_ratio >= 1.12
            else "缩量" if volume_ratio is not None and volume_ratio <= 0.90
            else "持平" if volume_ratio is not None else None
        ),
        "ratio_3d_5d": _round(volume_ratio, 4),
        "recent_amount_yi": _round(recent_amount, 1),
        "previous_amount_yi": _round(previous_amount, 1),
        "expected_change_pct": (
            _round(_clamp((volume_ratio - 1.0) * 100.0 * 0.6, -45.0, 60.0), 2)
            if volume_ratio is not None else None
        ),
        "evidence": list(dimensions[5]["evidence"]),
    }
    index_block = None
    if inputs.index is not None:
        index_block = {
            "symbol": inputs.index.symbol,
            "name": inputs.index.name,
            "close": _round(inputs.index.close, 2),
            "change_pct": _round(inputs.index.change_pct, 2),
            "trend_label": inputs.index.trend_label,
            "signal_score": _round(inputs.index.signal_score, 2),
            "as_of": inputs.index.as_of,
        }
    available = [d for d in dimensions if d["score"] is not None]
    data_support = {
        "available_dimensions": len(available),
        "total_dimensions": len(DIMENSION_WEIGHTS),
        "completeness": round(len(available) / len(DIMENSION_WEIGHTS), 4),
        "missing_dimensions": [d["label"] for d in dimensions if d["score"] is None],
        "missing_keys": [d["key"] for d in dimensions if d["score"] is None],
        "dimension_sources": {
            d["key"]: {"source": d["source"], "as_of": d["as_of"], "status": d["status"]}
            for d in dimensions
        },
        "notes": list(inputs.notes),
    }
    explain = _build_explain(direction, dimensions, volatility, inputs)
    status = "ok"
    if direction["composite_score"] is None:
        status = "insufficient_data"
    elif data_support["missing_dimensions"] or direction["confidence"] == "低":
        status = "partial"

    return {
        "schema_version": SCHEMA_VERSION,
        "status": status,
        "as_of": inputs.as_of.isoformat(timespec="seconds"),
        "anchor_trade_date": inputs.anchor_trade_date,
        "target_trade_date": inputs.target_trade_date,
        "target_status": "unknown",
        "target_note": _target_note(inputs.anchor_trade_date, inputs.target_trade_date),
        "direction": direction,
        "index": index_block,
        "volatility": volatility,
        "volume": volume_block,
        "capital_flow": {
            "status": next((d["status"] for d in dimensions if d["key"] == "capital"), "missing"),
            "label": _capital_label(next((d["score"] for d in dimensions if d["key"] == "capital"), None)),
            "evidence": list(next((d["evidence"] for d in dimensions if d["key"] == "capital"), [])),
        },
        "sentiment": {
            "status": next((d["status"] for d in dimensions if d["key"] == "sentiment"), "missing"),
            "label": _sentiment_label(next((d["score"] for d in dimensions if d["key"] == "sentiment"), None)),
            "evidence": list(next((d["evidence"] for d in dimensions if d["key"] == "sentiment"), [])),
        },
        "dimensions": dimensions,
        "data_support": data_support,
        "explain": explain,
        "disclaimer": "预测基于历史统计与规则模型，仅用于研究与复盘参考，不构成投资建议。",
    }


def _capital_label(score: Optional[float]) -> str:
    if score is None:
        return "数据不足"
    if score >= 0.18:
        return "净流入"
    if score <= -0.18:
        return "净流出"
    return "中性"


def _sentiment_label(score: Optional[float]) -> str:
    if score is None:
        return "数据不足"
    if score >= 0.20:
        return "情绪偏暖"
    if score <= -0.20:
        return "情绪偏冷"
    return "情绪中性"


# ----------------------------------------------------------------------
# 采集层
# ----------------------------------------------------------------------


class MarketWeatherForecastService:
    """大盘天气·次日预报服务：采集快照 → 纯计算 → 结果缓存。"""

    def __init__(
        self,
        *,
        warehouse_path: Optional[Path] = None,
        ttl_seconds: int = DEFAULT_FORECAST_TTL_SECONDS,
        lookback_days: int = 30,
    ) -> None:
        self.warehouse_path = warehouse_path
        self.ttl_seconds = max(0, int(ttl_seconds))
        self.lookback_days = max(8, int(lookback_days))
        self._cache_lock = threading.Lock()
        self._cache: Dict[str, Any] = {"at": 0.0, "data": None}

    # -- 缓存 ---------------------------------------------------------

    def clear_cache(self) -> None:
        with self._cache_lock:
            self._cache["data"] = None
            self._cache["at"] = 0.0

    # -- 仓库：全市场逐日快照 -----------------------------------------

    def _warehouse_file(self) -> Path:
        if self.warehouse_path is not None:
            return Path(self.warehouse_path)
        from src.services.market_stats_alignment import DEFAULT_WAREHOUSE_PATH

        return Path(DEFAULT_WAREHOUSE_PATH)

    def collect_market_history(self) -> Tuple[List[MarketProxyPoint], str, List[str]]:
        """从日线仓库聚合逐日全市场宽度 / 等权收益 / 成交额。"""
        notes: List[str] = []
        path = self._warehouse_file()
        if not path.is_file():
            return [], "", [f"日线仓库不存在：{path}"]
        try:

            from src.services.market_stats_alignment import (
                limit_count_sql,
                listing_tables_available,
            )

            con = open_duckdb_readonly(str(path))
            try:
                # 与 compute_warehouse_market_stats 同口径：辅助表可用时按真实上市日豁免新股孱弱期，
                # 否则回退旧口径。limit_count_sql 生成的片段按名引用 daily_bars，故不能用 CTE 别名。
                align = listing_tables_available(con)
                rows = con.execute(
                    f"""
                    SELECT trade_date,
                           count(*) AS n,
                           avg(COALESCE(pct_chg, 0)) AS avg_pct,
                           sum(CASE WHEN pct_chg > 0 THEN 1 ELSE 0 END) AS up,
                           sum(CASE WHEN pct_chg < 0 THEN 1 ELSE 0 END) AS dn,
                           {limit_count_sql(align_listing_dates=align)},
                           sum(amount) AS total_amount,
                           count(amount) AS amount_n
                    FROM daily_bars
                    WHERE trade_date >= (
                        SELECT MAX(trade_date) FROM daily_bars
                    ) - INTERVAL '{self.lookback_days + 15} days'
                    GROUP BY trade_date
                    ORDER BY trade_date
                    """
                ).fetchall()
            finally:
                con.close()
        except Exception as exc:  # noqa: BLE001 - 仓库不可用只降级
            logger.warning("[WeatherForecast] 日线仓库聚合失败: %s", exc)
            return [], "", [f"日线仓库聚合失败：{exc}"]

        points: List[MarketProxyPoint] = []
        for row in rows[-self.lookback_days:]:
            trade_date, count, avg_pct, up, dn, limit_up, limit_down, amount, amount_n = row
            count_i = int(safe_float(count))
            coverage = (safe_float(amount_n) / count_i) if count_i else 0.0
            points.append(
                MarketProxyPoint(
                    trade_date=str(trade_date),
                    stock_count=count_i,
                    avg_pct=safe_float(avg_pct),
                    up_count=int(safe_float(up)),
                    down_count=int(safe_float(dn)),
                    limit_up_count=int(safe_float(limit_up)),
                    limit_down_count=int(safe_float(limit_down)),
                    total_amount_yi=(
                        _round(safe_float(amount) / 1e8, 1) if coverage >= 0.99 else None
                    ),
                )
            )
        return points, str(path), notes

    # -- 大盘复盘记录 -------------------------------------------------

    def collect_review(self) -> Dict[str, Any]:
        """读取最近两次大盘复盘记录，抽出指数技术面 / regime / 资金面 / 外围。"""
        out: Dict[str, Any] = {
            "index": None,
            "regime": {},
            "review_stats": {},
            "capital": None,
            "global_snapshot": None,
            "as_of": None,
            "missing": [],
            "notes": [],
        }
        try:
            from src.services.market_review_service import MarketReviewService

            rows = MarketReviewService().get_latest(limit=2)
        except Exception as exc:  # noqa: BLE001 - 复盘记录不可用只降级
            logger.warning("[WeatherForecast] 读取大盘复盘失败: %s", exc)
            out["missing"].append("大盘复盘记录")
            out["notes"].append(f"大盘复盘记录读取失败：{exc}")
            return out
        if not rows:
            out["missing"].append("大盘复盘记录")
            out["notes"].append("尚无大盘复盘落库记录")
            return out

        latest = rows[0]
        out["as_of"] = latest.get("created_at") or latest.get("record_date")
        report = ((latest.get("payload") or {}).get("report") or {})
        indices = ((report.get("index_review") or {}).get("indices") or [])
        preferred = next((i for i in indices if str(i.get("code") or "").lower() in {"sh000001", "000001.sh"}), None)
        target = preferred or (indices[0] if indices else None)
        if target:
            out["index"] = IndexSnapshot(
                symbol=str(target.get("code") or ""),
                name=str(target.get("name") or "上证指数"),
                close=_round(target.get("close"), 3),
                change_pct=_round(target.get("change_pct"), 2),
                trend=str(target.get("trend") or ""),
                trend_label=str(target.get("trend_label") or ""),
                ma_alignment=str(target.get("ma_alignment") or ""),
                signal_score=_round(target.get("signal_score"), 2),
                ma20=_round(target.get("ma20"), 3),
                ma60=_round(target.get("ma60"), 3),
                rsi_12=_round(target.get("rsi_12"), 2),
                macd_status=str(target.get("macd_status") or ""),
                volume_ratio_5d=_round(target.get("volume_ratio_5d"), 3),
                volume_trend=str(target.get("volume_trend") or ""),
                kline_pred_action=str(target.get("kline_pred_action") or ""),
                kline_pred_reason=str(target.get("kline_pred_reason") or ""),
                support_levels=tuple(safe_float(v) for v in (target.get("support_levels") or [])),
                resistance_levels=tuple(safe_float(v) for v in (target.get("resistance_levels") or [])),
                as_of=out["as_of"],
            )
        else:
            out["missing"].append("指数技术面")

        out["regime"] = dict(report.get("market_regime") or {})
        if not out["regime"]:
            out["missing"].append("市场 regime（20 日振幅）")

        sentiment = ((report.get("market_assessment") or {}).get("sentiment") or {})
        stats = dict(sentiment.get("market_stats") or {})
        if stats:
            stats["stats_source"] = "review_live"
            out["review_stats"] = stats
        else:
            out["missing"].append("涨跌家数/涨停跌停（review 侧）")

        margin_prev = {}
        if len(rows) > 1:
            prev_report = ((rows[1].get("payload") or {}).get("report") or {})
            margin_prev = dict(
                (((prev_report.get("market_assessment") or {}).get("sentiment") or {}).get("margin") or {})
            )
        margin = dict(sentiment.get("margin") or {})
        northbound = sentiment.get("northbound")
        main_capital = sentiment.get("main_capital")
        margin_balance_yi = None
        margin_change_yi = None
        if margin:
            margin_balance_yi = _round(safe_float(margin.get("margin_balance")) / 1e8, 2)
            if margin_prev:
                # 相邻两次复盘可能引用同一天的融资融券数据（同日重复拉取），
                # 差值 0 并不代表"零变化"，按缺失处理，避免输出假信号。
                same_day = bool(str(margin.get("trade_date") or "")) and str(
                    margin_prev.get("trade_date") or ""
                ) == str(margin.get("trade_date") or "")
                prev_balance = safe_float(margin_prev.get("margin_balance"))
                if prev_balance and not same_day:
                    margin_change_yi = _round((safe_float(margin.get("margin_balance")) - prev_balance) / 1e8, 2)
        out["capital"] = CapitalSnapshot(
            northbound_net_yi=_extract_northbound_net_yi(northbound),
            northbound_source=str((northbound or {}).get("source") or "") if isinstance(northbound, dict) else "",
            main_net_inflow_yi=_extract_main_net_inflow_yi(main_capital),
            main_net_inflow_ratio_pct=_extract_main_net_ratio_pct(main_capital),
            main_net_inflow_source=(
                str((main_capital or {}).get("source") or "") if isinstance(main_capital, dict) else ""
            ),
            main_net_inflow_trade_date=(
                str((main_capital or {}).get("trade_date") or "") if isinstance(main_capital, dict) else ""
            ),
            margin_balance_yi=margin_balance_yi,
            margin_change_yi=margin_change_yi,
            margin_trade_date=str(margin.get("trade_date") or ""),
            as_of=out["as_of"],
        )
        if latest.get("global_score") is not None or latest.get("risk_posture"):
            out["global_snapshot"] = GlobalSnapshot(
                global_score=_round(latest.get("global_score")),
                risk_posture=str(latest.get("risk_posture") or ""),
                as_of=out["as_of"],
            )
        data_missing = list(((latest.get("payload") or {}).get("data_status") or {}).get("missing") or [])
        out["notes"].extend([f"大盘复盘缺失项：{item}" for item in data_missing[:3]])
        return out

    # -- 短复盘情绪 ---------------------------------------------------

    def collect_sentiment(self) -> Tuple[Optional[SentimentSnapshot], List[str]]:
        notes: List[str] = []
        try:
            from src.services.short_term_review_service import ShortTermReviewService

            payload = ShortTermReviewService().get_daily_sentiment_data()
        except Exception as exc:  # noqa: BLE001 - 情绪数据不可用只降级
            logger.warning("[WeatherForecast] 短复盘情绪读取失败: %s", exc)
            return None, [f"短复盘情绪读取失败：{exc}"]
        if not isinstance(payload, dict) or not payload:
            return None, ["短复盘情绪返回为空"]

        step1 = dict(payload.get("step1_sentiment") or {})
        ladder = dict(payload.get("step2_limit_up_ladder") or {})
        highest_board = None
        for key in ("highest_board", "max_board", "highest_streak"):
            if ladder.get(key) is not None:
                highest_board = int(safe_float(ladder.get(key)))
                break
        if highest_board is None:
            boards = ladder.get("ladder") or ladder.get("boards") or []
            if isinstance(boards, list):
                for item in boards:
                    board = safe_float((item or {}).get("board") if isinstance(item, dict) else item)
                    if board:
                        highest_board = max(highest_board or 0, int(board))
        return (
            SentimentSnapshot(
                limit_up_count=_int_or_none(step1.get("limit_up_count")),
                limit_down_count=_int_or_none(step1.get("limit_down_count")),
                fry_board_rate_pct=_round(step1.get("fry_board_rate_pct"), 2),
                prev_limit_up_avg_return_pct=_round(step1.get("prev_limit_up_avg_return_pct"), 2),
                profit_effect_score=_round(step1.get("profit_effect_score"), 2),
                profit_effect_label=str(step1.get("profit_effect_label") or ""),
                highest_board=highest_board,
                as_of=str(payload.get("generated_at") or payload.get("date") or "") or None,
            ),
            notes,
        )

    def collect_dragon_tiger(self) -> Tuple[Optional[float], Optional[int], Optional[int]]:
        """短复盘里的龙虎榜净买额 TOP10 合计（亿）与机构/游资家数。"""
        try:
            from src.services.short_term_review_service import ShortTermReviewService

            payload = ShortTermReviewService().get_daily_sentiment_data()
        except Exception as exc:  # noqa: BLE001
            logger.warning("[WeatherForecast] 龙虎榜数据读取失败: %s", exc)
            return None, None, None
        capital = dict((payload or {}).get("step4_capital_flow") or {})
        rows = capital.get("top_net_buy") or []
        total = None
        if isinstance(rows, list) and rows:
            values = [
                safe_float(row.get("龙虎榜净买额"))
                for row in rows
                if isinstance(row, dict) and row.get("龙虎榜净买额") is not None
            ]
            if values:
                # 东财龙虎榜净买额单位为元
                total = _round(sum(values) / 1e8, 3)
        return (
            total,
            _int_or_none(capital.get("institution_buy_count")),
            _int_or_none(capital.get("trader_buy_count")),
        )

    # -- 采集汇总 -----------------------------------------------------

    def collect_inputs(self, *, now: Optional[datetime] = None) -> ForecastInputs:
        from src.core.trading_calendar import nth_trading_day

        moment = now or datetime.now()
        today = moment.date()
        notes: List[str] = []
        missing: List[str] = []

        history, source, history_notes = self.collect_market_history()
        notes.extend(history_notes)
        if not history:
            missing.append("日线仓库全市场快照")
        else:
            lag_days = (today - _parse_date(history[-1].trade_date or "")).days if _parse_date(history[-1].trade_date or "") else 0
            if lag_days > WAREHOUSE_STALE_DAYS:
                notes.append(f"日线仓库最新交易日 {history[-1].trade_date} 距今 {lag_days} 天，宽度/量能可能滞后")

        review = self.collect_review()
        notes.extend(review.get("notes") or [])
        missing.extend(review.get("missing") or [])

        sentiment, sentiment_notes = self.collect_sentiment()
        notes.extend(sentiment_notes)

        capital = review.get("capital")
        dragon_net, inst_cnt, trader_cnt = self.collect_dragon_tiger()
        if capital is None or dragon_net is not None or inst_cnt is not None:
            base = capital or CapitalSnapshot()
            capital = CapitalSnapshot(
                northbound_net_yi=base.northbound_net_yi,
                northbound_source=base.northbound_source,
                main_net_inflow_yi=base.main_net_inflow_yi,
                main_net_inflow_ratio_pct=base.main_net_inflow_ratio_pct,
                main_net_inflow_source=base.main_net_inflow_source,
                main_net_inflow_trade_date=base.main_net_inflow_trade_date,
                margin_balance_yi=base.margin_balance_yi,
                margin_change_yi=base.margin_change_yi,
                margin_trade_date=base.margin_trade_date,
                dragon_tiger_net_buy_yi=dragon_net,
                institution_buy_count=inst_cnt,
                trader_buy_count=trader_cnt,
                as_of=base.as_of,
            )
        if capital is None or (
            capital.main_net_inflow_yi is None
            and capital.margin_change_yi is None
            and capital.dragon_tiger_net_buy_yi is None
        ):
            missing.append("资金流向（主力/两融/龙虎榜）")
        elif capital.dragon_tiger_net_buy_yi is None:
            # 龙虎榜由交易所收盘后才披露：盘前/盘中取不到是正常节奏，不是数据源故障。
            # 明确写进 notes，免得把这栏的 partial 当成故障去排查（此时资金流向天然只有两个子源）。
            notes.append("龙虎榜净买额仅收盘后披露，盘中/盘前为空属正常")

        global_snapshot = review.get("global_snapshot")
        if global_snapshot is None:
            global_snapshot = _collect_premarket_global()
            if global_snapshot is None:
                missing.append("外围全球综合评分")

        anchor = history[-1].trade_date if history else None
        index = review.get("index")
        if not anchor and index is not None and index.as_of:
            anchor = str(index.as_of)[:10]
        target = None
        if anchor:
            anchor_day = _parse_date(anchor)
            if anchor_day is not None:
                target = nth_trading_day("cn", anchor_day, 2).isoformat()
        if anchor and target == today.isoformat():
            notes.append("预测口径：数据基准日之后的第一个交易日即为今日，属当日盘中口径")

        return ForecastInputs(
            as_of=moment,
            anchor_trade_date=anchor,
            target_trade_date=target,
            market_history=tuple(history),
            market_history_source=source,
            index=index,
            regime=dict(review.get("regime") or {}),
            review_stats=dict(review.get("review_stats") or {}),
            capital=capital,
            sentiment=sentiment,
            global_snapshot=global_snapshot,
            notes=tuple(dict.fromkeys(notes)),
            missing=tuple(dict.fromkeys(missing)),
        )

    # -- 对外接口 -----------------------------------------------------

    def get_next_day_forecast(
        self,
        *,
        refresh: bool = False,
        now: Optional[datetime] = None,
    ) -> Dict[str, Any]:
        """返回次日大盘预测（带进程内 TTL 缓存）。"""
        if not refresh and self.ttl_seconds > 0:
            with self._cache_lock:
                cached = self._cache["data"]
                if cached and (time.time() - float(self._cache["at"])) < self.ttl_seconds:
                    return cached
        try:
            inputs = self.collect_inputs(now=now)
            forecast = build_next_day_forecast(inputs)
        except Exception as exc:  # noqa: BLE001 - 采集异常不外抛，返回可解释的降级结果
            logger.exception("[WeatherForecast] 生成次日预测失败")
            forecast = {
                "schema_version": SCHEMA_VERSION,
                "status": "insufficient_data",
                "as_of": (now or datetime.now()).isoformat(timespec="seconds"),
                "anchor_trade_date": None,
                "target_trade_date": None,
                "target_status": "unknown",
                "target_note": "生成失败：无法确定数据基准日",
                "direction": {
                    "label": "unknown",
                    "label_cn": "数据不足",
                    "composite_score": None,
                    "confidence": "低",
                    "confidence_score": 0.0,
                    "probabilities": {"up": None, "flat": None, "down": None},
                },
                "volatility": {"status": "missing", "evidence": [f"生成失败：{exc}"]},
                "volume": {"status": "missing", "evidence": []},
                "capital_flow": {"status": "missing", "label": "数据不足", "evidence": []},
                "sentiment": {"status": "missing", "label": "数据不足", "evidence": []},
                "dimensions": [],
                "data_support": {
                    "available_dimensions": 0,
                    "total_dimensions": len(DIMENSION_WEIGHTS),
                    "completeness": 0.0,
                    "missing_dimensions": list(DIMENSION_LABELS.values()),
                    "missing_keys": list(DIMENSION_LABELS.keys()),
                    "dimension_sources": {},
                    "notes": [f"生成失败：{exc}"],
                },
                "explain": {"summary": "预测生成失败", "reasons": [], "risks": [str(exc)]},
                "disclaimer": "预测基于历史统计与规则模型，仅用于研究与复盘参考，不构成投资建议。",
            }
        else:
            forecast["target_status"] = _target_status(forecast.get("target_trade_date"))
        # 留存 + 回填（2026-10-15）：把「当时预测了什么」固化进台账，并在目标日收盘后
        # 回填等权全市场的真实结果——大盘概率此前**无任何历史记录**，正因为如此，
        # 「先验准不准」只能靠印象，也就没法校准它给个股当先验。失败一律不影响预报本身。
        try:
            from src.services import market_forecast_ledger as mfl

            if mfl.is_enabled():
                mfl.record_forecast(forecast)
                mfl.verify_pending()
        except Exception as exc:  # noqa: BLE001 - 台账不可用不影响预报
            logger.info("[WeatherForecast] 台账留存/回填跳过: %s", exc)
        with self._cache_lock:
            self._cache["data"] = forecast
            self._cache["at"] = time.time()
        return forecast


# ----------------------------------------------------------------------
# 模块级工具
# ----------------------------------------------------------------------


def _int_or_none(value: Any) -> Optional[int]:
    if value is None or value == "":
        return None
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return None


def _parse_date(raw: str) -> Optional[date]:
    try:
        return date.fromisoformat(str(raw)[:10])
    except (TypeError, ValueError):
        return None


def _target_status(target: Optional[str]) -> str:
    day = _parse_date(target or "")
    if day is None:
        return "unknown"
    today = datetime.now().date()
    if day > today:
        return "upcoming"
    if day == today:
        return "in_progress"
    return "past"


def _target_note(anchor: Optional[str], target: Optional[str]) -> str:
    """用人话说明"基准日 → 预测日"的口径，避免把盘中nowcast当成次日预判。"""
    if not anchor or not target:
        return "数据基准日缺失，无法确定预测目标交易日"
    status = _target_status(target)
    if status == "in_progress":
        return (
            f"数据基准日 {anchor}（已收盘）→ 预测 {target}；该交易日的盘中行情仍在进行，"
            "属当日盘中口径（收盘后重新生成即自动顺延到下一交易日）"
        )
    if status == "upcoming":
        return f"数据基准日 {anchor}（已收盘）→ 预测下一个交易日 {target}"
    return f"数据基准日 {anchor} → 目标交易日 {target}（已过去，结果仅作复盘口径参考）"


def _extract_northbound_net_yi(northbound: Any) -> Optional[float]:
    """从北向资金原始行里提取净流入（亿元）；识别不了就返回 None，不猜。"""
    if not isinstance(northbound, dict):
        return None
    latest = northbound.get("latest")
    if not isinstance(latest, dict):
        return None
    candidates = (
        "当日净流入",
        "净流入",
        "北向资金净流入",
        "当日成交净买额",
        "成交净买额",
        "净买额",
    )
    for key in candidates:
        if key not in latest:
            continue
        raw_value = safe_float(latest.get(key), default=float("nan"))
        if raw_value != raw_value:  # NaN
            continue
        # akshare 该口径通常为「亿元」，但也可能返回「万元/元」：按量级归一化到亿
        magnitude = abs(raw_value)
        if magnitude >= 1e8:
            return _round(raw_value / 1e8, 3)
        if magnitude >= 1e4:
            return _round(raw_value / 1e4, 3)
        return _round(raw_value, 3)
    return None


def _extract_main_net_inflow_yi(main_capital: Any) -> Optional[float]:
    """从复盘 ``sentiment.main_capital`` 读取主力净流入（亿元）；缺失/非数值返回 None。"""
    if not isinstance(main_capital, dict):
        return None
    value = safe_float(main_capital.get("net_inflow_yi"), default=float("nan"))
    if value != value:  # NaN
        return None
    return _round(value, 2)


def _extract_main_net_ratio_pct(main_capital: Any) -> Optional[float]:
    """从复盘 ``sentiment.main_capital`` 读取主力净占比（%）；缺失/非数值返回 None。

    净占比 = 主力净流入 / 成交额，跨日可比（绝对值受当日成交额影响），
    因此展示时和亿元一起给出。
    """
    if not isinstance(main_capital, dict):
        return None
    value = safe_float(main_capital.get("net_ratio_pct"), default=float("nan"))
    if value != value:  # NaN
        return None
    return _round(value, 2)


def _collect_premarket_global() -> Optional[GlobalSnapshot]:
    try:
        from src.services.pre_market_service import PreMarketAnalysisService

        rows = PreMarketAnalysisService().get_latest(limit=1)
    except Exception as exc:  # noqa: BLE001 - 盘前数据缺失只降级
        logger.warning("[WeatherForecast] 盘前全球研判读取失败: %s", exc)
        return None
    if not rows:
        return None
    row = rows[0]
    return GlobalSnapshot(
        global_score=_round(row.get("global_score")),
        risk_posture=str(row.get("risk_posture") or ""),
        as_of=str(row.get("created_at") or row.get("record_date") or "") or None,
    )


_SERVICE_SINGLETON: Optional[MarketWeatherForecastService] = None
_SINGLETON_LOCK = threading.Lock()


def get_market_weather_forecast_service() -> MarketWeatherForecastService:
    """进程级单例（保留缓存；供 API 与后台任务共用）。"""
    global _SERVICE_SINGLETON
    if _SERVICE_SINGLETON is None:
        with _SINGLETON_LOCK:
            if _SERVICE_SINGLETON is None:
                _SERVICE_SINGLETON = MarketWeatherForecastService()
    return _SERVICE_SINGLETON


def clear_forecast_cache() -> None:
    """清空预测缓存（供「清系统缓存」与测试调用）。"""
    get_market_weather_forecast_service().clear_cache()


def reset_service_for_tests() -> None:
    """仅测试使用：丢弃单例，避免用例间缓存串味。"""
    global _SERVICE_SINGLETON
    with _SINGLETON_LOCK:
        _SERVICE_SINGLETON = None
