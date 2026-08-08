# -*- coding: utf-8 -*-
"""
预测结果验证与反馈机制 (Prediction Verification & Feedback)

统一判定“跟踪预测”是否命中：

1. 使用收盘价（而非盘中实时价）作为验证基准，避免盘中噪声干扰判定；
2. 结合预测方向（short_term_prediction 中的看涨/看跌/震荡语义）判定，
   方向正确且幅度达标才算命中，方向相反即未命中；
3. 未达到判定条件时返回 pending，避免过早下结论；
4. 提供批量命中统计（hit_rate / 方向准确率），沉淀预测性能反馈。

可靠性改进：
- 方向推断支持否定前缀（如“不涨”“难跌”）与多空并存句式，减少子串误判；
- 震荡（range）方向按“落在窄幅区间内为命中、越出阈值区间为未命中”判定；
- 支持按交易日（而非自然日）计数的验证窗口，节假日不虚增验证时长。
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

# 预测方向关键词（使用多字短语，避免单字“涨/跌”命中“不涨/不跌”造成误判）
_BULLISH_HINTS = (
    "看涨", "看多", "看高", "上涨", "上行", "反弹", "上升", "拉升", "大涨",
    "回升", "走强", "转强", "突破", "强势", "做多", "加仓", "买入", "bullish", "up",
)
_BEARISH_HINTS = (
    "看跌", "看空", "下跌", "下行", "回落", "走弱", "转弱", "跌破", "大跌",
    "下探", "下挫", "弱势", "做空", "减仓", "卖出", "bearish", "down",
)
_RANGE_HINTS = (
    "震荡", "横盘", "盘整", "整理", "区间", "磨底", "拉锯", "反复", "range", "sideways",
)
# 判定参数
_DEFAULT_THRESHOLD_PCT = 1.0  # 方向命中所需的最小幅度（%）
_DEFAULT_NEUTRAL_BAND_PCT = 0.5  # 幅度在该区间内视为未达标（pending）
_MIN_VERIFY_DAYS = 1  # 至少经过 1 个交易日才允许判定
_NEGATION_CHARS = frozenset("不未难无别非")
_NEGATION_PHRASES = (
    "不会", "难以", "无法", "未能", "并未", "不宜", "不太", "不易", "没有",
    "别想", "休想", "不大", "不易于", "概率较低", "概率低", "可能性小",
    "不会很", "不太可能", "难差很多", "问题不大",
)
# 否定上下文扫描窗口（字数）
_NEGATION_WINDOW = 5


# 后置否定短语：出现在方向词之后，使方向词含义反转
# 例如：下跌[概率较低] → bearish 被否定
_POST_NEGATION_PHRASES = (
    "概率较低", "概率低", "可能性小", "概率不大", "难以成立",
    "暂不支持", "难以为继", "风险较小", "可能性不大",
)
# 后置否定词的扫描窗口（字数）
_POST_NEGATION_WINDOW = 6


def _scan_polarity(text: str, hints: Tuple[str, ...]) -> float:
    """扫描方向词出现次数；前后方的否定标记将权重折半并反转。

    修复 #4：
    - 前置否定：方向词前 _NEGATION_WINDOW 字内出现否定词，权重 -1.0
    - 后置否定：方向词后 _POST_NEGATION_WINDOW 字内出现否定短语，权重 -1.0
    避免"下跌概率较低"被误判为 bearish，"难以上涨"被误判为 bullish。
    """
    score = 0.0
    for hint in hints:
        # 修复 #4：对于纯英文词汇，使用单词边界防止如 drawdown, support 被误判为 down / up
        is_english_word = bool(re.match(r"^[a-zA-Z]+$", hint))
        pattern = rf"\b{re.escape(hint)}\b" if is_english_word else re.escape(hint)
        
        for match in re.finditer(pattern, text, re.IGNORECASE):
            pos = match.start()
            # 前置否定：在 hint 前 _NEGATION_WINDOW 字符内搜索否定线索
            window_start = max(0, pos - _NEGATION_WINDOW)
            pre_window = text[window_start:pos]
            prev_char = text[pos - 1] if pos > 0 else ""
            pre_negated = (
                prev_char in _NEGATION_CHARS
                or any(pre_window.endswith(phrase) or phrase in pre_window for phrase in _NEGATION_PHRASES)
            )
            # 后置否定：在 hint 后 _POST_NEGATION_WINDOW 字符内搜索否定语境
            hint_end = match.end()
            post_window = text[hint_end:hint_end + _POST_NEGATION_WINDOW]
            post_negated = any(post_window.startswith(phrase) or phrase in post_window for phrase in _POST_NEGATION_PHRASES)

            negated = pre_negated or post_negated
            score += -1.0 if negated else 1.0
    return score


def infer_prediction_direction(text: Optional[str]) -> Optional[str]:
    """从预测文本推断方向：up / down / range；无法推断返回 None。"""
    if not text:
        return None
    lowered = text.lower()
    bull = _scan_polarity(lowered, _BULLISH_HINTS)
    bear = _scan_polarity(lowered, _BEARISH_HINTS)

    score = bull - bear
    if bull != 0 or bear != 0:
        # 净方向得分 >= 1 判多、<= -1 判空；其余（多空并存或被否定）判震荡
        if score >= 1.0:
            return "up"
        if score <= -1.0:
            return "down"
        return "range"

    if any(h in lowered for h in _RANGE_HINTS):
        return "range"
    return None


def classify_prediction_outcome(
    *,
    prediction_date: date,
    anchor_price: float,
    verify_price: float,
    direction: Optional[str] = None,
    threshold_pct: float = _DEFAULT_THRESHOLD_PCT,
    neutral_band_pct: float = _DEFAULT_NEUTRAL_BAND_PCT,
    verify_date: Optional[date] = None,
    min_verify_days: int = _MIN_VERIFY_DAYS,
    use_trading_days: bool = False,
    market: Optional[str] = None,
) -> str:
    """
    判定预测是否命中（hit / miss / pending）。

    Args:
        prediction_date: 预测创建日期
        anchor_price: 预测时的锚点价格（创建预测时的现价）
        verify_price: 验证基准价（建议使用验证日收盘价）
        direction: 预测方向（up/down/range；None 表示无法推断方向）
        threshold_pct: 方向命中所需最小涨跌幅（%）
        neutral_band_pct: 幅度落在该区间内视为未达标
        verify_date: 验证日期（默认今天）
        min_verify_days: 至少经过的天数（自然日或交易日，见 use_trading_days）
        use_trading_days: 为 True 时按交易日计数（节假日不计），需提供 market
        market: 股票所属市场（cn/hk/us/...），仅 use_trading_days=True 时使用

    Returns:
        'hit' / 'miss' / 'pending'
    """
    if not anchor_price or anchor_price <= 0:
        return "pending"
    if not verify_price or verify_price <= 0:
        return "pending"

    verify_date = verify_date or date.today()

    if use_trading_days:
        if _trading_days_after(prediction_date, verify_date, market or "cn") < min_verify_days:
            return "pending"
    elif (verify_date - prediction_date).days < min_verify_days:
        return "pending"

    change_pct = (verify_price - anchor_price) / anchor_price * 100

    # 震荡方向：落在窄幅区间内为命中，越出阈值区间为未命中
    if direction == "range":
        if abs(change_pct) <= neutral_band_pct:
            return "hit"
        if abs(change_pct) >= threshold_pct:
            return "miss"
        return "pending"

    # 无方向信息时：只做幅度达标的“方向中立”判定（上涨即 hit，下跌即 miss）
    if direction is None:
        if change_pct >= threshold_pct:
            return "hit"
        if change_pct <= -threshold_pct:
            return "miss"
        return "pending"

    if direction == "up":
        if change_pct >= threshold_pct:
            return "hit"
        if change_pct <= -neutral_band_pct:
            return "miss"
        return "pending"

    if direction == "down":
        if change_pct <= -threshold_pct:
            return "hit"
        if change_pct >= neutral_band_pct:
            return "miss"
        return "pending"

    return "pending"


def classify_prediction_outcome_v2(
    *,
    prediction_date: date,
    anchor_price: float,
    verify_price: float,
    direction: Optional[str] = None,
    atr14: Optional[float] = None,
    stop_loss_price: Optional[float] = None,
    path_prices: Optional[List[float]] = None,
    verify_date: Optional[date] = None,
    min_verify_days: int = _MIN_VERIFY_DAYS,
    use_trading_days: bool = False,
    market: Optional[str] = None,
) -> str:
    """P2 改进版：ATR 归一化阈值 + 路径依赖止损检验。

    改进点：
    1. ATR 归一化：threshold = clamp(0.5*ATR%, 0.8%, 2.5%)，替代固定 1.0%
    2. 路径依赖止损：持仓期间触及止损价 -> 直接 miss
    """
    if not anchor_price or anchor_price <= 0:
        return "pending"
    if not verify_price or verify_price <= 0:
        return "pending"

    verify_date = verify_date or date.today()
    if use_trading_days:
        if _trading_days_after(prediction_date, verify_date, market or "cn") < min_verify_days:
            return "pending"
    elif (verify_date - prediction_date).days < min_verify_days:
        return "pending"

    # 路径依赖止损检验（看多时有效）
    if stop_loss_price and stop_loss_price > 0 and path_prices and direction == "up":
        if any(p <= stop_loss_price for p in path_prices if p and p > 0):
            return "miss"

    # P2优化：ATR 归一化阈值（下限从0.8%降为0.5%，减少蓝筹低波动股误判为pending）
    if atr14 and atr14 > 0:
        atr_pct = atr14 / anchor_price * 100
        threshold_pct = max(0.5, min(2.5, atr_pct * 0.5))   # 原下限0.8% → 0.5%
        neutral_band_pct = threshold_pct * 0.4
    else:
        threshold_pct = _DEFAULT_THRESHOLD_PCT
        neutral_band_pct = _DEFAULT_NEUTRAL_BAND_PCT

    change_pct = (verify_price - anchor_price) / anchor_price * 100

    if direction == "range":
        if abs(change_pct) <= neutral_band_pct:
            return "hit"
        if abs(change_pct) >= threshold_pct:
            return "miss"
        return "pending"

    if direction is None:
        return "hit" if change_pct >= threshold_pct else ("miss" if change_pct <= -threshold_pct else "pending")

    if direction == "up":
        if change_pct >= threshold_pct:
            return "hit"
        if change_pct <= -neutral_band_pct:
            return "miss"
        return "pending"

    if direction == "down":
        if change_pct <= -threshold_pct:
            return "hit"
        if change_pct >= neutral_band_pct:
            return "miss"
        return "pending"

    return "pending"


def _trading_days_after(prediction_date: date, verify_date: date, market: str) -> int:
    """统计 (prediction_date, verify_date] 之间的交易日数。"""
    try:
        from src.core.trading_calendar import is_market_open
    except Exception:  # noqa: BLE001
        return (verify_date - prediction_date).days

    count = 0
    cur = prediction_date + timedelta(days=1)
    while cur <= verify_date:
        if is_market_open(market, cur):
            count += 1
        cur += timedelta(days=1)
    return count


def compute_prediction_stats(
    outcomes: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    汇总预测验证统计，作为预测性能反馈：

    - total / verified / pending
    - hit / miss 数量
    - hit_rate（已验证预测中命中占比）
    - directional_hit_rate（仅统计 up/down 预测的命中率）
    - range_hit_rate（单独统计 range 预测的命中率）
    - direction_accuracy（有方向预测中的方向准确率）

    修复 #13：将 range 预测与有方向预测分离统计。
    range 的 hit 定义（≤±0.5%）过于宽泛，如果与 up/down 混入升会虚高整体胜率。
    """
    total = len(outcomes)
    verified = [o for o in outcomes if o.get("hit_status") in ("hit", "miss")]
    hits = [o for o in verified if o.get("hit_status") == "hit"]
    misses = [o for o in verified if o.get("hit_status") == "miss"]
    pending = [o for o in outcomes if o.get("hit_status") == "pending"]

    # 按方向类型分组
    directional_verified = [o for o in verified if o.get("direction") in ("up", "down")]
    range_verified = [o for o in verified if o.get("direction") == "range"]
    directional_hits = [o for o in directional_verified if o.get("hit_status") == "hit"]
    range_hits = [o for o in range_verified if o.get("hit_status") == "hit"]

    direction_correct = [
        o for o in verified
        if o.get("direction") is not None
        and o.get("direction_correct") is True
    ]
    direction_total = [
        o for o in verified
        if o.get("direction") is not None
    ]

    return {
        "total": total,
        "verified": len(verified),
        "pending": len(pending),
        "hit": len(hits),
        "miss": len(misses),
        "hit_rate": round(len(hits) / len(verified) * 100, 1) if verified else 0.0,
        # 修复 #13：分离统计 up/down 与 range 的命中率
        "directional_hit_rate": (
            round(len(directional_hits) / len(directional_verified) * 100, 1)
            if directional_verified else None
        ),
        "range_hit_rate": (
            round(len(range_hits) / len(range_verified) * 100, 1)
            if range_verified else None
        ),
        "direction_accuracy": (
            round(len(direction_correct) / len(direction_total) * 100, 1)
            if direction_total
            else None
        ),
    }


def _as_date(value: Any) -> Optional[date]:
    """兼容字符串 / datetime / date 的日期解析。"""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            cleaned = value.replace("Z", "+00:00")
            dt = datetime.fromisoformat(cleaned)
            return dt.date()
        except Exception:
            return None
    return None
