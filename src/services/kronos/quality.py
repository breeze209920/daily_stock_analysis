# -*- coding: utf-8 -*-
"""
预测质量校验与可靠性增强模块
=================================

在 Kronos 模型输出之后，从以下维度对预测结果进行“后验”质量校验，
不依赖模型内部参数，独立给出可靠性判断：

1. 多因子共识校验：Kronos 方向 vs 均线趋势、动量、RSI、成交量等
2. 市场状态感知：利用 MarketRegimeDetector 判定当前 mode，
   在震荡/极端市场中自动降权
3. 输入数据异常检测：识别停牌断层、跳空缺口、量能异动
4. 可靠预测期限推断：基于离散度 + 波动率动态估算可信任的预测天数

所有函数均为纯计算，无副作用，可在 forecast_klines 中链式调用。
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

import pandas as pd

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# 数据结构
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class PredictionQualityReport:
    """预测质量综合报告，附加到 ForecastResponse.quality"""

    consensus_score: float  # 0-100，技术指标与 Kronos 方向一致度
    consensus_detail: str  # 简短中文说明
    market_regime: Optional[str] = None  # bull / bear / choppy / crash
    regime_risk_level: str = "normal"  # normal / elevated / high
    data_anomalies: List[str] = field(default_factory=list)  # 检测到的异常项
    data_quality_score: float = 100.0  # 0-100，越低越不可靠
    reliable_horizon: int = 5  # 建议可信预测天数（1 ~ pred_len）
    adjusted_confidence: Optional[float] = None  # 综合调节后的置信度（0-100）


# ─────────────────────────────────────────────────────────────────────────────
# 技术指标计算（简易实现，避免引入 TA-Lib / pandas-ta）
# ─────────────────────────────────────────────────────────────────────────────

def _sma(series: pd.Series, window: int) -> pd.Series:
    return series.rolling(window=window, min_periods=1).mean()


def _ema(series: pd.Series, window: int) -> pd.Series:
    return series.ewm(span=window, adjust=False, min_periods=1).mean()


def _rsi(closes: pd.Series, window: int = 14) -> float:
    if len(closes) < window + 1:
        return 50.0
    delta = closes.diff()
    gain = delta.clip(lower=0).rolling(window=window, min_periods=1).mean()
    loss = (-delta.clip(upper=0)).rolling(window=window, min_periods=1).mean()
    rs = gain / (loss + 1e-9)
    return float(100.0 - 100.0 / (1.0 + rs.iloc[-1]))


def _macd_signal(closes: pd.Series) -> Optional[float]:
    if len(closes) < 26:
        return None
    ema12 = _ema(closes, 12)
    ema26 = _ema(closes, 26)
    macd_line = ema12 - ema26
    signal = _ema(macd_line, 9)
    return float(signal.iloc[-1])


def _volume_ratio(volumes: pd.Series, window: int = 20) -> float:
    if len(volumes) < window:
        return 1.0
    avg = volumes.iloc[-window:].mean()
    return float(volumes.iloc[-1] / avg) if avg > 0 else 1.0


def _ma_trend(closes: pd.Series) -> str:
    """基于 MA5/MA20 位置关系判定趋势方向。"""
    if len(closes) < 20:
        return "neutral"
    ma5 = _sma(closes, 5).iloc[-1]
    ma20 = _sma(closes, 20).iloc[-1]
    price = closes.iloc[-1]
    if price > ma5 > ma20:
        return "up"
    if price < ma5 < ma20:
        return "down"
    return "neutral"


# ─────────────────────────────────────────────────────────────────────────────
# 共识校验
# ─────────────────────────────────────────────────────────────────────────────

def _check_consensus(
    closes: pd.Series,
    volumes: pd.Series,
    kronos_direction: str,
) -> Tuple[float, str]:
    """
    多因子共识校验：统计各技术指标中与 Kronos 预测方向一致的占比。

    检查项：
    1. MA5/MA20 趋势（up/down/neutral）
    2. RSI(14) 多空区间（>70 超买偏空，<30 超卖偏多，30-70 中性）
    3. MACD 信号线方向
    4. 近期 5 日涨跌动量（正/负）
    """
    checks: List[Tuple[str, bool]] = []
    details: List[str] = []

    # 辅助：判断是否一致
    def is_consistent(dir_val: str) -> bool:
        if kronos_direction == "range":
            return dir_val == "neutral"
        return kronos_direction == dir_val

    # 1. MA 趋势
    ma_dir = _ma_trend(closes)
    agree = is_consistent(ma_dir)
    checks.append(("MA趋势", agree))
    details.append(f"MA趋势{ma_dir} {'一致' if agree else '背离'}")

    # 2. RSI
    rsi_val = _rsi(closes, 14)
    if rsi_val > 70:
        rsi_dir = "down"
    elif rsi_val < 30:
        rsi_dir = "up"
    else:
        rsi_dir = "neutral"

    rsi_agree = is_consistent(rsi_dir)
    checks.append(("RSI", rsi_agree))
    details.append(f"RSI({rsi_val:.1f}){'一致' if rsi_agree else '背离'}")

    # 3. MACD
    macd_sig = _macd_signal(closes)
    if macd_sig is not None:
        if kronos_direction == "range":
            # range 方向：MACD 绝对值 < 0.05 视为趋势中性一致
            macd_dir = "neutral" if abs(macd_sig) < 0.05 else ("up" if macd_sig > 0 else "down")
        else:
            macd_dir = "up" if macd_sig > 0 else "down"
        macd_agree = is_consistent(macd_dir)
        checks.append(("MACD", macd_agree))
        details.append(f"MACD{'一致' if macd_agree else '背离'}")
    else:
        details.append("MACD数据不足")

    # 4. 5 日动量
    if len(closes) >= 6:
        momentum_5d = (closes.iloc[-1] / closes.iloc[-6] - 1) * 100
        if kronos_direction == "range":
            # range 方向：动量绝对值 < 1% 视为震荡中性一致
            mom_dir = "neutral" if abs(momentum_5d) < 1.0 else ("up" if momentum_5d > 0 else "down")
        else:
            mom_dir = "up" if momentum_5d > 0 else "down"
        mom_agree = is_consistent(mom_dir)
        checks.append(("5日动量", mom_agree))
        details.append(f"5日动量{momentum_5d:+.1f}%{'一致' if mom_agree else '背离'}")
    else:
        details.append("5日动量数据不足")

    # 5. 量价配合
    vol_ratio = _volume_ratio(volumes, 20)
    if vol_ratio > 1.5:
        details.append("量能放大")
    elif vol_ratio < 0.5:
        details.append("量能萎缩")

    agree_count = sum(1 for _, ok in checks if ok)
    total = len(checks)
    # total=0 时返回 50（中性基准），避免假报警
    score = round(agree_count / total * 100, 1) if total > 0 else 50.0

    return score, "；".join(details)


# ─────────────────────────────────────────────────────────────────────────────
# 方向共识校准（预测精准性专项 2026-08-16）
# ─────────────────────────────────────────────────────────────────────────────

def calibrate_direction(
    *,
    direction: str,
    confidence: float,
    consensus_score: float,
    regime_risk_level: str = "normal",
    data_quality_score: float = 100.0,
) -> tuple[str, bool, str]:
    """
    方向共识校准：当 Kronos 强方向与技术面共识严重背离、或模型自身置信过低时，
    将 up/down 降级为 range（观望），避免「预测稳涨 → 实际大跌」式的反向偏离。

    背景：`_check_consensus` 此前只把共识度用于降低置信度，方向标签仍原样输出；
    单次采样噪声导致 change_pct 恰好越阈时，弱信号也会被前端渲染成「逢低买入/
    逢高抛出」强结论。本函数把方向输出与多因子技术面共振绑定，杜绝无共振强方向。

    规则（按优先级）：
    1. 共识 < 40（技术面全面背离）→ 降级 range；
    2. 共识 40-55 且模型置信 < 60 → 降级 range（弱信号无共振）；
    3. 模型置信 < 45 → 降级 range（模型自身置信过低）；
    4. 市场高/崩溃风险 → 置信度再打 9 折（不改方向，仅降权）；
    5. 数据质量 < 60 → 置信度再打 9 折。
    range 方向保持保守观望，不做升级。

    Returns:
        (direction, revised, reason)
        direction: 校准后的方向标签
        revised:   是否发生了降级
        reason:    降级原因（未降级时为空字符串）
    """
    if direction not in ("up", "down"):
        return direction, False, ""

    revised = False
    reasons: list[str] = []
    adjusted = max(0.0, min(100.0, float(confidence)))

    if consensus_score < 40.0:
        revised = True
        reasons.append(f"技术面共识背离（{consensus_score:.0f}分）")
        adjusted = min(adjusted, 45.0)
    elif consensus_score < 55.0 and confidence < 60.0:
        revised = True
        reasons.append(f"技术面共识不足（{consensus_score:.0f}分）且模型置信偏低（{confidence:.0f}分）")
        adjusted = min(adjusted, 45.0)

    if confidence < 45.0:
        revised = True
        reasons.append(f"模型自身置信过低（{confidence:.0f}分）")

    if regime_risk_level in ("high", "crash"):
        adjusted *= 0.9
    if data_quality_score < 60.0:
        adjusted *= 0.9

    if revised:
        return "range", True, "；".join(reasons) or "方向信号不可信，降级观望"

    return direction, False, ""



def _detect_market_regime(closes: pd.Series) -> Tuple[Optional[str], str]:
    """检测单只股票所处的市场状态模式。"""
    try:
        from src.core.market_regime import MarketRegimeDetector

        regime, _vol = MarketRegimeDetector.detect_regime(closes)
        if regime.value == "bull":
            return "bull", "normal"
        if regime.value == "bear":
            return "bear", "elevated"
        if regime.value == "crash":
            return "crash", "high"
        return "choppy", "elevated"
    except Exception:  # noqa: BLE001
        return None, "normal"


# ─────────────────────────────────────────────────────────────────────────────
# 数据异常检测
# ─────────────────────────────────────────────────────────────────────────────

def _detect_data_anomalies(df: pd.DataFrame) -> Tuple[List[str], float]:
    """
    检测输入历史数据中的异常项。

    检查：
    1. 时间断层（>5 自然日）
    2. 最后 N 根 K 线内存在跳空缺口（|今开-昨收|/昨收 > 5%）
    3. 最后一日成交量是 20 日均量的 3 倍以上
    4. 最后一日振幅 > 10%
    """
    warnings: List[str] = []
    deductions = 0.0

    if "timestamps" not in df.columns or len(df) < 3:
        return warnings, 100.0

    ts = pd.to_datetime(df["timestamps"]).sort_values()
    gaps = ts.diff().dt.days.dropna()
    big_gaps = gaps[gaps > 5]
    if not big_gaps.empty:
        warnings.append(f"检测到 {len(big_gaps)} 处>5 日时间断层")
        deductions += 10.0

    if all(c in df.columns for c in ("open", "close")):
        prev_close = df["close"].shift(1)
        gap_pct = abs(df["open"] - prev_close) / prev_close * 100
        recent_gaps = gap_pct.iloc[-5:] > 5 if len(gap_pct) >= 5 else gap_pct > 5
        if recent_gaps.any():
            warnings.append("近期存在跳空缺口(>5%)")
            deductions += 10.0

    if "volume" in df.columns and len(df) >= 20:
        avg_vol = df["volume"].iloc[-21:-1].mean()
        last_vol = df["volume"].iloc[-1]
        if avg_vol > 0 and last_vol > avg_vol * 3:
            warnings.append(f"尾日量能异常放大({last_vol / avg_vol:.1f}x)")
            deductions += 15.0

    if all(c in df.columns for c in ("high", "low", "close")):
        last_amp = (df["high"].iloc[-1] - df["low"].iloc[-1]) / df["close"].iloc[-1] * 100
        if last_amp > 10:
            warnings.append(f"尾日振幅过大({last_amp:.1f}%)")
            deductions += 10.0

    quality = max(0.0, 100.0 - deductions)
    return warnings, round(quality, 1)


# ─────────────────────────────────────────────────────────────────────────────
# 可靠预测期限推断
# ─────────────────────────────────────────────────────────────────────────────

def _estimate_reliable_horizon(
    pred_len: int,
    dispersion_pct: Optional[float],
    ewma_vol: float,
    direction: str,
) -> int:
    """
    根据离散度与波动率估算可信任的预测天数。

    规则：
    - 离散度 < 2% 且波动率 < 2%：全部天数可信
    - 离散度 2-5% 或波动率 2-4%：可信度减半
    - 离散度 > 5% 或波动率 > 4%：仅首日可信
    - 震荡方向（range）：可信度额外减 1 天
    """
    if dispersion_pct is None:
        dispersion_pct = 2.0

    base = pred_len
    if dispersion_pct > 5.0 or ewma_vol > 0.04:
        base = min(base, 1)
    elif dispersion_pct > 2.0 or ewma_vol > 0.02:
        base = max(1, base // 2)

    if direction == "range":
        base = max(1, base - 1)

    return base


# ─────────────────────────────────────────────────────────────────────────────
# 主入口：生成综合质量报告
# ─────────────────────────────────────────────────────────────────────────────

def analyze_prediction_quality(
    *,
    df: pd.DataFrame,
    kronos_direction: str,
    kronos_confidence: float,
    pred_len: int,
    dispersion_pct: Optional[float],
    ewma_vol: float,
) -> PredictionQualityReport:
    """
    对一次 Kronos 预测做全方位质量校验。

    Args:
        df: 经过预处理的历史日线 DataFrame（含 timestamps, open, high, low, close, volume）
        kronos_direction: Kronos 输出的方向标签（up/down/range）
        kronos_confidence: Kronos 输出的原始置信度（0-100）
        pred_len: 预测长度
        dispersion_pct: 样本离散度（%），单次采样时为 None
        ewma_vol: 历史 EWMA 日波动率

    Returns:
        PredictionQualityReport
    """
    closes = df["close"]
    volumes = df["volume"] if "volume" in df.columns else pd.Series(0, index=df.index)

    # 1. 共识校验
    consensus_score, consensus_detail = _check_consensus(closes, volumes, kronos_direction)

    # 2. 市场状态
    regime, regime_risk = _detect_market_regime(closes)

    # 3. 数据异常
    anomalies, data_quality = _detect_data_anomalies(df)

    # 4. 可靠期限
    reliable_horizon = _estimate_reliable_horizon(
        pred_len=pred_len,
        dispersion_pct=dispersion_pct,
        ewma_vol=ewma_vol,
        direction=kronos_direction,
    )

    # 5. 综合置信度调节
    adjusted = kronos_confidence
    # 共识度低（<40%）→ 降权 20%
    if consensus_score < 40:
        adjusted *= 0.80
    # 市场高 risk → 降权
    if regime_risk == "high":
        adjusted *= 0.75
    elif regime_risk == "elevated":
        adjusted *= 0.85
    # 数据质量扣分 → 降权
    if data_quality < 80:
        adjusted *= 0.85
    if data_quality < 60:
        adjusted *= 0.80
    adjusted = min(100.0, max(0.0, adjusted))

    return PredictionQualityReport(
        consensus_score=consensus_score,
        consensus_detail=consensus_detail,
        market_regime=regime,
        regime_risk_level=regime_risk,
        data_anomalies=anomalies,
        data_quality_score=data_quality,
        reliable_horizon=reliable_horizon,
        adjusted_confidence=round(adjusted, 1),
    )
