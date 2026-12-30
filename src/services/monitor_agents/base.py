# -*- coding: utf-8 -*-
"""盯盘大屏 Agent 单元内核。

设计约束：

1. 每个 Agent 只负责一个维度：取数（由 ``AgentContext`` 统一注入）→ 指标计算 →
   特征输出，不直接调用其他 Agent；
2. Agent 之间只通过 ``AgentContext.upstream`` 单向传递结果，禁止横向耦合；
3. 单个 Agent 失败只影响自己的输出，由 ``pipeline`` 隔离，不阻断其他单元；
4. 所有输出字段使用统一契约（``AgentOutput``），前端与优化链路只消费该契约。

数据不足、口径不清时一律返回 ``status="insufficient"`` 或 ``error``，不伪造数值。
"""

from __future__ import annotations

import logging
import math
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from time import perf_counter
from typing import Any, ClassVar, Dict, Iterable, List, Mapping, Optional, Sequence

logger = logging.getLogger(__name__)

AGENT_STATUS_OK = "ok"
AGENT_STATUS_INSUFFICIENT = "insufficient"
AGENT_STATUS_SKIPPED = "skipped"
AGENT_STATUS_ERROR = "error"
# 调度层状态：超时被放弃、熔断被跳过，二者都不属于单元自身计算失败。
AGENT_STATUS_TIMEOUT = "timeout"
AGENT_STATUS_TRIPPED = "tripped"

BIAS_BULLISH = "bullish"
BIAS_BEARISH = "bearish"
BIAS_NEUTRAL = "neutral"

# 单 Agent 特征值统一保留 4 位小数，避免前端出现「0.30000000000000004」这类噪声。
_FEATURE_PRECISION = 4


def safe_float(value: Any) -> Optional[float]:
    """宽松数值解析：None / 空串 / NaN / 布尔一律返回 None。"""
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(parsed):
        return None
    return parsed


def clamp(value: float, low: float, high: float) -> float:
    return min(high, max(low, value))


def normalize_bars(bars: Optional[Iterable[Any]]) -> List[Dict[str, float]]:
    """抽取有效的 OHLC 行；缺任一价格直接丢弃，保证后续计算不会拿到脏数据。"""
    normalized: List[Dict[str, float]] = []
    for bar in bars or []:
        if isinstance(bar, Mapping):
            open_ = safe_float(bar.get("open"))
            high = safe_float(bar.get("high"))
            low = safe_float(bar.get("low"))
            close = safe_float(bar.get("close"))
            volume = safe_float(bar.get("volume"))
        else:
            open_ = safe_float(getattr(bar, "open", None))
            high = safe_float(getattr(bar, "high", None))
            low = safe_float(getattr(bar, "low", None))
            close = safe_float(getattr(bar, "close", None))
            volume = safe_float(getattr(bar, "volume", None))
        if None in (open_, high, low, close) or float(close) <= 0:
            continue
        normalized.append({
            "open": float(open_),
            "high": float(high),
            "low": float(low),
            "close": float(close),
            "volume": float(volume or 0.0),
        })
    return normalized


def closes(bars: Sequence[Mapping[str, float]]) -> List[float]:
    return [float(bar["close"]) for bar in bars]


def pct_change(current: float, previous: float) -> float:
    if previous <= 0:
        return 0.0
    return (current / previous - 1.0) * 100.0


def momentum_pct(bars: Sequence[Mapping[str, float]], days: int = 5) -> float:
    """近 N 日动量（%）：不足 N 根时退化为可用区间。"""
    if len(bars) < 2:
        return 0.0
    window = min(max(1, days), len(bars) - 1)
    base = float(bars[-1 - window]["close"])
    return clamp(pct_change(float(bars[-1]["close"]), base), -20.0, 20.0)


def atr_pct(bars: Sequence[Mapping[str, float]], window: int = 14, floor: float = 0.2) -> float:
    """平均真实波幅（ATR%，相对前收），用于统一各维度的波动尺度。"""
    if not bars:
        return floor
    sample = list(bars[-max(2, window):])
    ranges: List[float] = []
    for index, bar in enumerate(sample):
        prev_close = float(sample[index - 1]["close"]) if index > 0 else float(bar["close"])
        if prev_close <= 0:
            continue
        high_low = float(bar["high"]) - float(bar["low"])
        high_prev = abs(float(bar["high"]) - prev_close)
        low_prev = abs(float(bar["low"]) - prev_close)
        ranges.append(max(high_low, high_prev, low_prev) / prev_close * 100.0)
    if not ranges:
        return floor
    return clamp(sum(ranges) / len(ranges), floor, 20.0)


def moving_average(values: Sequence[float], period: int) -> Optional[float]:
    if period <= 0 or len(values) < period:
        return None
    window = values[-period:]
    return sum(window) / period


def score_from_delta(delta_pct: float, scale: float = 2.0) -> float:
    """把「相对基准的百分比偏离」映射到 0-100 评分，50 为中性。"""
    if abs(scale) < 1e-9:
        return 50.0
    return clamp(50.0 + delta_pct / scale * 50.0, 0.0, 100.0)


def bias_from_score(score: Optional[float], neutral_band: float = 4.0) -> str:
    """评分 → 多空倾向；中性带避免小幅噪声来回翻转。"""
    if score is None:
        return BIAS_NEUTRAL
    if score >= 50.0 + neutral_band:
        return BIAS_BULLISH
    if score <= 50.0 - neutral_band:
        return BIAS_BEARISH
    return BIAS_NEUTRAL


def squeeze_features(features: Mapping[str, Any]) -> Dict[str, Any]:
    """特征值清洗：数值四舍五入，None / NaN 保留 None，保证 JSON 可序列化。"""
    result: Dict[str, Any] = {}
    for key, value in features.items():
        if isinstance(value, bool) or value is None:
            result[key] = value
            continue
        if isinstance(value, (int, float)):
            result[key] = round(float(value), _FEATURE_PRECISION)
            continue
        if isinstance(value, str):
            result[key] = value
            continue
        if isinstance(value, (list, tuple)):
            result[key] = [round(float(item), _FEATURE_PRECISION) if isinstance(item, (int, float)) else item
                           for item in value]
            continue
        result[key] = str(value)
    return result


@dataclass
class AgentContext:
    """一次推理链路共享的只读上下文。

    ``bars`` / ``market_bars`` 由 pipeline 统一取数后注入；Agent 不再自行触网，
    这样单测与独立调试可以使用固定的行情快照，避免结果随网络抖动漂移。
    """

    code: str = ""
    bars: List[Dict[str, float]] = field(default_factory=list)
    market_bars: List[Dict[str, float]] = field(default_factory=list)
    market_code: str = ""
    source: str = ""
    as_of: str = ""
    extras: Dict[str, Any] = field(default_factory=dict)
    upstream: Dict[str, "AgentOutput"] = field(default_factory=dict)
    # Trailing optional field preserves the historical positional constructor order.
    name: Optional[str] = None

    @property
    def last_close(self) -> Optional[float]:
        return float(self.bars[-1]["close"]) if self.bars else None


@dataclass
class AgentOutput:
    """Agent 单元的统一输出契约（前端 + 优化链路共同消费）。"""

    key: str
    label: str
    dimension: str
    status: str = AGENT_STATUS_OK
    score: Optional[float] = None
    bias: str = BIAS_NEUTRAL
    confidence: float = 0.0
    weight: float = 0.0
    features: Dict[str, Any] = field(default_factory=dict)
    payload: Dict[str, Any] = field(default_factory=dict)
    notes: List[str] = field(default_factory=list)
    error: Optional[str] = None
    elapsed_ms: float = 0.0
    # 调度层观测字段：排队等待时长与执行次数（含重试），便于定位资源争抢。
    queue_ms: float = 0.0
    attempts: int = 1

    @property
    def ok(self) -> bool:
        return self.status == AGENT_STATUS_OK

    def to_dict(self) -> Dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "dimension": self.dimension,
            "status": self.status,
            "score": round(self.score, 2) if isinstance(self.score, (int, float)) else None,
            "bias": self.bias,
            "confidence": round(clamp(float(self.confidence or 0.0), 0.0, 1.0), 3),
            "weight": round(float(self.weight or 0.0), 3),
            "features": squeeze_features(self.features),
            "payload": self.payload,
            "notes": list(self.notes),
            "error": self.error,
            "elapsed_ms": round(float(self.elapsed_ms or 0.0), 2),
            "queue_ms": round(float(self.queue_ms or 0.0), 2),
            "attempts": int(self.attempts or 1),
        }


class MonitorAgent(ABC):
    """单个维度的 Agent 单元基类。

    子类只需实现 ``evaluate``；启停、隔离、计时、异常兜底都在基类完成，
    以保证任意一个 Agent 的缺陷不会污染其他 Agent。
    """

    key: ClassVar[str] = ""
    label: ClassVar[str] = ""
    dimension: ClassVar[str] = ""
    description: ClassVar[str] = ""
    weight: ClassVar[float] = 0.0
    min_bars: ClassVar[int] = 2
    # 是否为最终汇入 OHLC 优化的方向性投票单元（校验器不参与方向投票）
    directional: ClassVar[bool] = True

    def available(self, ctx: AgentContext) -> bool:
        return len(ctx.bars) >= self.min_bars

    @abstractmethod
    def evaluate(self, ctx: AgentContext) -> Mapping[str, Any]:
        """返回 ``score`` / ``bias`` / ``confidence`` / ``features`` / ``notes``。"""

    def run(self, ctx: AgentContext) -> AgentOutput:
        started = perf_counter()
        try:
            if not self.available(ctx):
                return AgentOutput(
                    key=self.key,
                    label=self.label,
                    dimension=self.dimension,
                    status=AGENT_STATUS_INSUFFICIENT,
                    weight=self.weight,
                    notes=[f"有效日线不足 {self.min_bars} 根，本单元跳过计算"],
                    elapsed_ms=(perf_counter() - started) * 1000.0,
                )
            raw = self.evaluate(ctx) or {}
            score = safe_float(raw.get("score"))
            bias = str(raw.get("bias") or bias_from_score(score))
            if bias not in (BIAS_BULLISH, BIAS_BEARISH, BIAS_NEUTRAL):
                bias = BIAS_NEUTRAL
            confidence = safe_float(raw.get("confidence"))
            return AgentOutput(
                key=self.key,
                label=self.label,
                dimension=self.dimension,
                status=AGENT_STATUS_OK,
                score=score,
                bias=bias,
                confidence=clamp(confidence if confidence is not None else 0.5, 0.0, 1.0),
                weight=self.weight,
                features=dict(raw.get("features") or {}),
                payload=dict(raw.get("payload") or {}),
                notes=[str(item) for item in (raw.get("notes") or [])],
                elapsed_ms=(perf_counter() - started) * 1000.0,
            )
        except Exception as exc:  # noqa: BLE001 - 单 Agent 异常必须被隔离
            logger.warning("[monitor-agent] %s 执行失败: %s", self.key, exc)
            return AgentOutput(
                key=self.key,
                label=self.label,
                dimension=self.dimension,
                status=AGENT_STATUS_ERROR,
                weight=self.weight,
                error=str(exc)[:240],
                elapsed_ms=(perf_counter() - started) * 1000.0,
            )

    def descriptor(self, *, enabled: bool) -> Dict[str, Any]:
        return {
            "key": self.key,
            "label": self.label,
            "dimension": self.dimension,
            "description": self.description,
            "weight": round(self.weight, 3),
            "directional": self.directional,
            "min_bars": self.min_bars,
            "enabled": enabled,
        }
