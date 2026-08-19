# -*- coding: utf-8 -*-
"""
===================================
麻雀战法确定性筛选引擎
===================================

把 `strategies/sparrow_playbook.yaml` 的纪律转成可执行的确定性打分：

- 大盘环境定仓：强势（可加仓）/ 震荡偏弱（轻仓严格 2%）/ 极差普跌（空仓观望）
- 尾盘候选筛选：多头排列回踩支撑 + 温和放量 + 涨幅尚小，一票否决高位暴涨等
- 输出操盘指令：买入价区间、次日止盈位、破成本止损位

设计约束：
- 核心函数保持纯函数（只吃 dict / list），便于单元测试与多路复用；
- 数据获取与判定解耦：`fetch_*` 只负责取数，判定逻辑不依赖具体数据源；
- 任何缺失字段都安全降级为"信息不足"，绝不臆造数据。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 麻雀战法常量（与 playbook 评分权重表对齐）
# ---------------------------------------------------------------------------

# 大盘环境阈值（主要指数平均涨跌幅 %）
REGIME_STRONG_AVG_PCT = 0.8    # 平均涨幅 >= +0.8% 视为强势普涨
REGIME_BAD_AVG_PCT = -1.0      # 平均跌幅 <= -1.0% 视为极差普跌

# 仓位与止盈档位
TIER_STRONG = {
    "key": "strong",
    "label": "强势普涨",
    "position": "可小幅加仓",
    "take_profit_pct": 3.0,     # 止盈区间放宽到 2.5%~3%
}
TIER_WEAK = {
    "key": "weak",
    "label": "震荡偏弱",
    "position": "轻仓操作",
    "take_profit_pct": 2.0,     # 严格 2% 止盈
}
TIER_BAD = {
    "key": "bad",
    "label": "极差普跌",
    "position": "空仓观望",
    "take_profit_pct": 2.0,
}

# 评分权重（加分）
SCORE_BULL_PULLBACK = 18   # 多头排列未被破坏 + 回踩支撑未破
SCORE_LOW_POSITION = 12    # 相对低位（非高位暴涨）
SCORE_MILD_VOLUME = 10     # 温和放量（量比 1.0~2.5）
SCORE_THEME_GAIN = 10      # 题材跟风但涨幅尚小（0%~+4%）
SCORE_REGIME_STRONG = 8    # 大盘强势普涨
SCORE_REGIME_WEAK = 5      # 大盘震荡偏弱
SCORE_REGIME_BAD = -30     # 大盘极差普跌（否决，空仓）

# 一票否决项（减分即否决）
VETO_HIGH_POSITION = -30   # 高位暴涨 / 巨量换手
VETO_LIMIT_UP = -25        # 涨停附近 / 分时剧烈波动
VETO_NEWS = -30            # 利空消息（引擎内默认不判定，由 LLM 补充）

# 判定阈值
VOLUME_RATIO_MIN = 1.0     # 温和放量下界
VOLUME_RATIO_MAX = 2.5     # 温和放量上界
GAIN_MIN = 0.0             # 题材跟风涨幅下界（%）
GAIN_MAX = 4.0             # 题材跟风涨幅上界（%）
LIMIT_UP_PCT = 9.5         # A 股涨停阈值（距涨停 1.5% 内视为涨停附近）
TURNOVER_HUGE_PCT = 25.0   # 巨量换手阈值（%）
HIGH_GAIN_20D_PCT = 20.0   # 20 日累计涨幅过高阈值（%）
HIGH_GAIN_60D_PCT = 35.0   # 60 日累计涨幅过高阈值（%）
LOW_POSITION_PERCENTILE = 0.95   # 60 日区间分位 <= 95% 视为相对低位（非极端顶部）
HIGH_POSITION_PERCENTILE = 0.98  # 60 日区间分位极端顶部阈值
AMPLITUDE_WILD_PCT = 9.0   # 当日振幅过大（分时剧烈波动）阈值（%）

# 信号档位（理论满分：强势普涨 58 分，故买入线设 48）
SIGNAL_BUY_SCORE = 48
SIGNAL_WATCH_SCORE = 30

# 买入价区间（尾盘价 ± 0.5%）
BUY_RANGE_SLIP_PCT = 0.5


# ---------------------------------------------------------------------------
# 基础工具函数
# ---------------------------------------------------------------------------

def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        if value is None:
            return default
        parsed = float(value)
        if parsed != parsed:  # NaN
            return default
        return parsed
    except (TypeError, ValueError):
        return default


def _safe_get(row: Dict[str, Any], *keys: str) -> Any:
    """按候选 key 顺序安全取字段（兼容不同数据源字段命名差异）。"""
    for key in keys:
        if key in row and row[key] is not None:
            return row[key]
    return None


def _compute_ma(closes: List[float], period: int) -> Optional[float]:
    if len(closes) < period:
        return None
    window = closes[-period:]
    return sum(window) / period


# ---------------------------------------------------------------------------
# 一、大盘环境定仓
# ---------------------------------------------------------------------------

def classify_market_regime(indices: Optional[List[Dict[str, Any]]]) -> Dict[str, Any]:
    """根据主要指数涨跌幅判定大盘环境，输出仓位档位。

    Args:
        indices: 指数行情列表，每项含 change_pct / 涨跌幅 等字段；可为 None/空。

    Returns:
        dict: regime/label/position/take_profit_pct/basis；数据不足时按
        震荡偏弱处理（最保守的可用档位，避免空仓误伤也避免追高）。
    """
    pcts: List[float] = []
    for row in indices or []:
        if not isinstance(row, dict):
            continue
        value = _safe_get(row, "change_pct", "涨跌幅", "change", "pct_chg")
        pct = _safe_float(value, default=float("nan"))
        if pct == pct:  # 过滤 NaN
            pcts.append(pct)

    if not pcts:
        basis = "主要指数行情缺失，按震荡偏弱保守定仓"
        return {
            "regime": TIER_WEAK["key"],
            "label": TIER_WEAK["label"],
            "position": TIER_WEAK["position"],
            "take_profit_pct": TIER_WEAK["take_profit_pct"],
            "basis": basis,
        }

    avg_pct = sum(pcts) / len(pcts)
    if avg_pct >= REGIME_STRONG_AVG_PCT:
        tier = TIER_STRONG
    elif avg_pct <= REGIME_BAD_AVG_PCT:
        tier = TIER_BAD
    else:
        tier = TIER_WEAK

    return {
        "regime": tier["key"],
        "label": tier["label"],
        "position": tier["position"],
        "take_profit_pct": tier["take_profit_pct"],
        "basis": f"主要指数平均涨跌幅 {avg_pct:+.2f}%（{len(pcts)} 个指数）",
    }


# ---------------------------------------------------------------------------
# 二、个股判定
# ---------------------------------------------------------------------------

def _history_series(history: Optional[List[Dict[str, Any]]]) -> Dict[str, List[float]]:
    """从历史 K 线提取收盘价/成交量/涨跌幅序列，缺失字段安全降级。"""
    closes: List[float] = []
    volumes: List[float] = []
    pct_chgs: List[float] = []
    for row in history or []:
        if not isinstance(row, dict):
            continue
        close = _safe_float(_safe_get(row, "close", "收盘", "收盘价"), default=float("nan"))
        if close == close and close > 0:
            closes.append(close)
        volume = _safe_float(_safe_get(row, "volume", "成交量"), default=float("nan"))
        if volume == volume and volume > 0:
            volumes.append(volume)
        pct_chg = _safe_float(_safe_get(row, "pct_chg", "涨跌幅"), default=float("nan"))
        if pct_chg == pct_chg:
            pct_chgs.append(pct_chg)
    return {"closes": closes, "volumes": volumes, "pct_chgs": pct_chgs}


def _position_metrics(
    closes: List[float],
    pct_chgs: List[float],
    current_price: float,
) -> Dict[str, Any]:
    """计算相对低位 / 高位暴涨 / 区间分位等位置指标。"""
    if not closes:
        return {"low_position": False, "high_surge": False, "high_position": False, "percentile": None}

    window = min(60, len(closes))
    recent = closes[-window:]
    low = min(recent)
    high = max(recent)
    span = high - low
    percentile = (current_price - low) / span if span > 0 else 1.0

    gain_20d = None
    if len(closes) >= 21:
        gain_20d = (closes[-1] / closes[-21] - 1) * 100
    gain_60d = None
    if len(closes) >= 61:
        gain_60d = (closes[-1] / closes[-61] - 1) * 100

    return {
        "low_position": percentile <= LOW_POSITION_PERCENTILE,
        "high_position": percentile > HIGH_POSITION_PERCENTILE,
        "percentile": round(percentile, 4),
        "gain_20d": round(gain_20d, 2) if gain_20d is not None else None,
        "gain_60d": round(gain_60d, 2) if gain_60d is not None else None,
        "high_surge": bool(
            (gain_20d is not None and gain_20d > StrategyParamsRepo.get_param('sparrow', 'high_gain_20d_pct', HIGH_GAIN_20D_PCT))
            or (gain_60d is not None and gain_60d > StrategyParamsRepo.get_param('sparrow', 'high_gain_60d_pct', HIGH_GAIN_60D_PCT))
            or percentile > 0.98
        ),
    }


def _bull_pullback_metrics(closes: List[float]) -> Dict[str, Any]:
    """多头排列 + 回踩支撑判定：MA5 > MA10 > MA20 且现价贴住 MA5/MA10。"""
    if len(closes) < 20:
        return {"bull_aligned": False, "pullback_support": False, "ma5": None, "ma10": None, "ma20": None}
    ma5 = _compute_ma(closes, 5)
    ma10 = _compute_ma(closes, 10)
    ma20 = _compute_ma(closes, 20)
    if ma5 is None or ma10 is None or ma20 is None:
        return {"bull_aligned": False, "pullback_support": False, "ma5": ma5, "ma10": ma10, "ma20": ma20}

    bull_aligned = ma5 > ma10 > ma20 and closes[-1] > ma20
    # 回踩支撑未破：现价位于 MA5/MA10 上方 0%~+3% 区间（贴住支撑而非偏离追高）
    price = closes[-1]
    near_ma5 = ma5 * 0.99 <= price <= ma5 * 1.03
    near_ma10 = ma10 * 0.99 <= price <= ma10 * 1.03
    pullback_support = (near_ma5 or near_ma10) and price > ma20

    return {
        "bull_aligned": bull_aligned,
        "pullback_support": bool(pullback_support),
        "ma5": round(ma5, 2),
        "ma10": round(ma10, 2),
        "ma20": round(ma20, 2),
    }


def _quote_metrics(quote: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """从实时行情提取现价/涨幅/量比/换手/振幅等指标（缺失安全降级）。"""
    if not isinstance(quote, dict):
        return {
            "price": None,
            "change_pct": None,
            "volume_ratio": None,
            "turnover_rate": None,
            "amplitude": None,
            "pre_close": None,
        }
    return {
        "price": _safe_float(_safe_get(quote, "price", "current", "最新价"), default=float("nan")),
        "change_pct": _safe_float(_safe_get(quote, "change_pct", "涨跌幅"), default=float("nan")),
        "volume_ratio": _safe_float(_safe_get(quote, "volume_ratio", "量比"), default=float("nan")),
        "turnover_rate": _safe_float(_safe_get(quote, "turnover_rate", "换手率"), default=float("nan")),
        "amplitude": _safe_float(_safe_get(quote, "amplitude", "振幅"), default=float("nan")),
        "pre_close": _safe_float(_safe_get(quote, "pre_close", "昨收"), default=float("nan")),
    }


def _detect_vetoes(
    *,
    regime: str,
    price: float,
    change_pct: Optional[float],
    volume_ratio: Optional[float],
    turnover_rate: Optional[float],
    amplitude: Optional[float],
    position: Dict[str, Any],
) -> List[Dict[str, Any]]:
    """按 playbook 一票否决项逐项排查，返回否决原因列表（空 = 未触发否决）。"""
    vetoes: List[Dict[str, Any]] = []

    if regime == "bad":
        vetoes.append({"rule": "regime_bad", "reason": "大盘极差普跌，空仓观望（否决）"})

    if position.get("high_surge"):
        vetoes.append({"rule": "high_position", "reason": "高位暴涨 / 区间分位过高（否决）"})

    if turnover_rate is not None and turnover_rate >= TURNOVER_HUGE_PCT:
        vetoes.append({"rule": "huge_turnover", "reason": f"巨量换手 {turnover_rate:.1f}%（否决）"})

    if change_pct is not None and change_pct >= LIMIT_UP_PCT:
        vetoes.append({"rule": "near_limit_up", "reason": f"涨幅 {change_pct:+.2f}% 涨停附近（否决）"})

    if change_pct is not None and ((change_pct <= -3.5 and volume_ratio is not None and volume_ratio >= 1.3) or change_pct <= -5.0):
        vetoes.append({"rule": "heavy_bear_dump", "reason": f"放量杀跌大阴线 {change_pct:+.2f}%，主力资金出逃（否决）"})

    if amplitude is not None and amplitude >= AMPLITUDE_WILD_PCT:
        vetoes.append({"rule": "wild_amplitude", "reason": f"当日振幅 {amplitude:.1f}% 分时剧烈波动（否决）"})

    return vetoes


def _score_candidate(
    *,
    regime: str,
    change_pct: Optional[float],
    volume_ratio: Optional[float],
    bull: Dict[str, Any],
    position: Dict[str, Any],
) -> int:
    """按 playbook 评分权重表打分（不含否决项，否决在信号映射时处理）。"""
    score = 0

    if bull.get("bull_aligned") and bull.get("pullback_support"):
        score += SCORE_BULL_PULLBACK
    elif bull.get("bull_aligned"):
        score += 10  # 多头排列但未回踩支撑：降级加分

    if position.get("low_position"):
        score += SCORE_LOW_POSITION

    if volume_ratio is not None and StrategyParamsRepo.get_param('sparrow', 'volume_ratio_min', VOLUME_RATIO_MIN) <= volume_ratio <= VOLUME_RATIO_MAX:
        score += SCORE_MILD_VOLUME

    if change_pct is not None and StrategyParamsRepo.get_param('sparrow', 'gain_min', GAIN_MIN) <= change_pct <= GAIN_MAX:
        score += SCORE_THEME_GAIN

    if regime == "strong":
        score += SCORE_REGIME_STRONG
    elif regime == "weak":
        score += SCORE_REGIME_WEAK
    elif regime == "bad":
        score += SCORE_REGIME_BAD

    return score


def _build_trade_card(
    *,
    price: float,
    regime: Dict[str, Any],
) -> Dict[str, Any]:
    """按 playbook 生成操盘卡：买入价区间 / 次日止盈位 / 破成本止损位。"""
    take_profit_pct = float(regime.get("take_profit_pct", 2.0))
    slip = price * StrategyParamsRepo.get_param('sparrow', 'buy_range_slip_pct', BUY_RANGE_SLIP_PCT) / 100.0
    return {
        "buy_price_low": round(price - slip, 2),
        "buy_price_high": round(price + slip, 2),
        "take_profit_price": round(price * (1 + take_profit_pct / 100.0), 2),
        "take_profit_pct": take_profit_pct,
        "stop_loss_price": round(price, 2),
        "stop_loss_rule": "跌破尾盘买入成本价即离场，不扛单、不补仓",
        "position_advice": regime.get("position", ""),
    }


def evaluate_stock(
    stock_code: str,
    quote: Optional[Dict[str, Any]] = None,
    history: Optional[List[Dict[str, Any]]] = None,
    regime: str = "weak",
    stock_name: str = "",
) -> Dict[str, Any]:
    """评估单只股票是否符合麻雀战法（纯函数，不发起任何数据请求）。

    Args:
        stock_code: 股票代码
        quote: 实时行情 dict（字段兼容 get_realtime_quote 输出）
        history: 历史 K 线 list（字段兼容 get_daily_history 输出）
        regime: 大盘环境 key（strong/weak/bad）
        stock_name: 股票名称（可选）

    Returns:
        dict: code/name/score/signal/price/reasons/vetoes/trade_card/regime
    """
    regime_info = TIER_STRONG if regime == "strong" else TIER_BAD if regime == "bad" else TIER_WEAK

    qm = _quote_metrics(quote)
    price = qm["price"]
    if not price or price != price:
        return {
            "code": stock_code,
            "name": stock_name or "",
            "score": 0,
            "signal": "hold",
            "price": None,
            "reasons": ["缺少实时行情，无法判定，等待数据恢复"],
            "vetoes": [{"rule": "no_quote", "reason": "缺少实时行情数据"}],
            "trade_card": None,
            "regime": regime_info["label"],
        }

    series = _history_series(history)
    closes = series["closes"]
    if not closes:
        return {
            "code": stock_code,
            "name": stock_name or "",
            "score": 0,
            "signal": "hold",
            "price": round(price, 2),
            "reasons": ["缺少历史 K 线，无法判定趋势与位置"],
            "vetoes": [{"rule": "no_history", "reason": "缺少历史 K 线数据"}],
            "trade_card": None,
            "regime": regime_info["label"],
        }

    bull = _bull_pullback_metrics(closes)
    position = _position_metrics(closes, series["pct_chgs"], price)
    qm_change = qm["change_pct"] if qm["change_pct"] == qm["change_pct"] else None
    qm_volume_ratio = qm["volume_ratio"] if qm["volume_ratio"] == qm["volume_ratio"] else None
    qm_turnover = qm["turnover_rate"] if qm["turnover_rate"] == qm["turnover_rate"] else None
    qm_amplitude = qm["amplitude"] if qm["amplitude"] == qm["amplitude"] else None

    vetoes = _detect_vetoes(
        regime=regime,
        price=price,
        change_pct=qm_change,
        volume_ratio=qm_volume_ratio,
        turnover_rate=qm_turnover,
        amplitude=qm_amplitude,
        position=position,
    )
    if not bull.get("bull_aligned"):
        vetoes.append({
            "rule": "bull_alignment",
            "reason": "未满足多头排列（MA5>MA10>MA20），按麻雀战法纪律排除",
        })

    score = _score_candidate(
        regime=regime,
        change_pct=qm_change,
        volume_ratio=qm_volume_ratio,
        bull=bull,
        position=position,
    )

    # 信号映射：一票否决 / 空仓 → hold；高分 → buy；其余 watch
    if vetoes or regime == "bad" or score < int(StrategyParamsRepo.get_param('sparrow', 'signal_watch_score', SIGNAL_WATCH_SCORE)):
        signal = "hold"
    elif score >= SIGNAL_BUY_SCORE:
        signal = "buy"
    else:
        signal = "watch"

    reasons: List[str] = []
    if bull.get("bull_aligned"):
        reasons.append(
            f"多头排列 MA5>{bull['ma5']} > MA10>{bull['ma10']} > MA20>{bull['ma20']}"
            + ("，现价回踩支撑未破" if bull.get("pullback_support") else "，未贴住支撑等待回踩")
        )
    else:
        reasons.append("未满足多头排列（MA5>MA10>MA20），按纪律不参与")
    if qm_volume_ratio is not None:
        reasons.append(f"量比 {qm_volume_ratio:.2f}（{'温和放量区间' if StrategyParamsRepo.get_param('sparrow', 'volume_ratio_min', VOLUME_RATIO_MIN) <= qm_volume_ratio <= VOLUME_RATIO_MAX else '不在 1.0~2.5 温和放量区间'}）")
    if qm_change is not None:
        reasons.append(f"当日涨幅 {qm_change:+.2f}%")
    reasons.append(f"60 日区间分位 {position['percentile'] * 100:.0f}%")

    return {
        "code": stock_code,
        "name": stock_name or "",
        "score": score,
        "signal": signal,
        "price": round(price, 2),
        "reasons": reasons,
        "vetoes": vetoes,
        "trade_card": _build_trade_card(price=price, regime=regime_info),
        "regime": regime_info["label"],
    }


# ---------------------------------------------------------------------------
# 三、批量筛选（数据获取由调用方注入，便于测试与工具复用）
# ---------------------------------------------------------------------------

def rank_candidates(
    evaluations: List[Dict[str, Any]],
    top_n: int = 10,
) -> List[Dict[str, Any]]:
    """按得分排序，输出最终候选（buy 优先，watch 次之，hold 剔除）。"""
    actionable = [e for e in evaluations if e.get("signal") in ("buy", "watch")]
    actionable.sort(
        key=lambda e: (
            e.get("signal") == "buy",
            float(e.get("score", 0)),
        ),
        reverse=True,
    )
    return actionable[: max(1, int(top_n))]


# ---------------------------------------------------------------------------
# 四、筛选结果转个股栏「今日推荐」契约
# ---------------------------------------------------------------------------

# 麻雀评分满分（强势普涨档 18+12+10+10+8）→ 映射到 0-100 便于前端统一展示
SPARROW_SCORE_MAX = 58


def build_sparrow_final_stocks(
    evaluations: List[Dict[str, Any]],
    top_n: int = 10,
) -> List[Dict[str, Any]]:
    """把评估结果转成筛选任务 final_stocks 契约（供个股栏「今日推荐」直接消费）。

    只保留 buy/watch 候选（hold 已被 rank_candidates 剔除），并在 reason 中
    内嵌操盘卡文本，另附 `sparrow` 结构化字段供前端精展示。
    """
    ranked = rank_candidates(evaluations, top_n=top_n)
    final_stocks: List[Dict[str, Any]] = []
    for evaluation in ranked:
        tc = evaluation.get("trade_card") or {}
        code = evaluation.get("code", "")
        raw_score = int(evaluation.get("score") or 0)
        scaled_score = min(100, max(0, int(round(raw_score * 100 / SPARROW_SCORE_MAX))))
        signal = evaluation.get("signal", "hold")
        stars = 5 if signal == "buy" else 3 if signal == "watch" else 1
        reasons = "；".join(evaluation.get("reasons") or [])
        if tc:
            reasons = (
                f"买入区间 {tc.get('buy_price_low')}~{tc.get('buy_price_high')}；"
                f"止盈 {tc.get('take_profit_price')}（+{tc.get('take_profit_pct')}%）；"
                f"止损 {tc.get('stop_loss_price')}（破成本离场）。{reasons}"
            )
        veto_text = "；".join(v.get("reason", "") for v in evaluation.get("vetoes") or [])
        final_stocks.append({
            "code": code,
            "name": evaluation.get("name") or code,
            "score": scaled_score,
            "ui_climax": scaled_score >= 80,
            "stars": stars,
            "reason": reasons[:200],
            "short_term": "次日冲高+2%~3%止盈",
            "mid_term": "小利即走，滚动复利",
            "long_term": "日积月累复利制胜",
            "risk": veto_text or "破成本即止损，单笔风险可控",
            "advice": "尾盘低吸，次日套利，小利即走，严止损盈",
            "sparrow": {
                "signal": signal,
                "score": raw_score,
                "regime": evaluation.get("regime"),
                "trade_card": tc,
                "vetoes": evaluation.get("vetoes") or [],
            },
        })
    return final_stocks


def fetch_market_regime(fetcher: Any) -> Dict[str, Any]:
    """通过 DataFetcherManager 获取主要指数并判定大盘环境。"""
    try:
        indices = fetcher.get_main_indices(region="cn")
    except Exception as exc:
        logger.warning("[sparrow] fetch market indices failed: %s", exc)
        indices = []
    return classify_market_regime(indices)


def fetch_stock_evaluation(
    fetcher: Any,
    stock_code: str,
    *,
    regime: str,
    history_days: int = 60,
) -> Dict[str, Any]:
    """获取单只股票行情 + 历史并评估（供工具/脚本复用）。"""
    stock_name = ""
    quote: Optional[Dict[str, Any]] = None
    try:
        raw_quote = fetcher.get_realtime_quote(stock_code)
        if raw_quote is not None:
            quote = {
                "code": getattr(raw_quote, "code", stock_code),
                "name": getattr(raw_quote, "name", ""),
                "price": getattr(raw_quote, "price", None),
                "change_pct": getattr(raw_quote, "change_pct", None),
                "volume_ratio": getattr(raw_quote, "volume_ratio", None),
                "turnover_rate": getattr(raw_quote, "turnover_rate", None),
                "amplitude": getattr(raw_quote, "amplitude", None),
            }
            stock_name = quote.get("name") or ""
    except Exception as exc:
        logger.warning("[sparrow] realtime quote failed for %s: %s", stock_code, exc)

    history: Optional[List[Dict[str, Any]]] = None
    try:
        from src.services.history_loader import load_history_df

        df, _source = load_history_df(stock_code, days=history_days)
        if df is not None and not df.empty:
            history = df.tail(history_days).to_dict(orient="records")
    except Exception as exc:
        logger.warning("[sparrow] history load failed for %s: %s", stock_code, exc)

    return evaluate_stock(
        stock_code=stock_code,
        quote=quote,
        history=history,
        regime=regime,
        stock_name=stock_name,
    )


class SparrowService:
    """麻雀战法高胜率量化选股与诊断服务类。"""

    def __init__(self, data_manager: Optional[Any] = None) -> None:
        if data_manager is None:
            try:
                from src.data_fetcher_manager import DataFetcherManager
                self.data_manager = DataFetcherManager()
            except Exception:
                self.data_manager = None
        else:
            self.data_manager = data_manager

    def screen_candidates(self, **kwargs) -> Dict[str, Any]:
        """批量筛选麻雀战法候选标的"""
        if self.data_manager is None:
            return {"regime": "neutral", "candidates": [], "error": "data_manager_unavailable"}
        candidates = screen_candidates_for_analysis(self.data_manager, **kwargs)
        regime_info = fetch_market_regime(self.data_manager)
        return {
            "regime": regime_info.get("regime", "neutral"),
            "regime_detail": regime_info,
            "candidates": candidates,
        }

    def evaluate_stock(self, stock_code: str, **kwargs) -> Dict[str, Any]:
        """评估单只股票"""
        if self.data_manager is None:
            return {"stock_code": stock_code, "error": "data_manager_unavailable"}
        regime_info = fetch_market_regime(self.data_manager)
        regime = regime_info.get("regime", "neutral")
        return fetch_stock_evaluation(self.data_manager, stock_code, regime=regime, **kwargs)
