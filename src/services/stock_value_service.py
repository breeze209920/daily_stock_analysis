# -*- coding: utf-8 -*-
"""
个股价值时效评估服务（短期投资价值）

定位（非传统财务估值）：
- 聚焦「何时需要持有 / 何时需要卖出」的时效性决策依据；
- 每个交易日 开盘后(09:30-09:55) / 收盘后(15:00-15:30) 两个窗口自动评估个股栏股票；
- 输出 0-100 时效价值分 + 高/中/低三档评级 + 持有/卖出信号 + 关键价位；
- 时效性管理：窗口快照、过期标记、评级迁移记录（upgrade/downgrade）。

数据采集：实时行情(DataFetcherManager) + 日K(StockService) + 大盘情绪(最新大盘复盘 sentiment_score)
评估算法：趋势/动量/位置回调/量能/市场环境 五维加权（纯 pandas 确定性逻辑，可离线单测）
"""

import asyncio
import logging
import os
import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

import pandas as pd

from src.utils.indicators import wilder_rsi

logger = logging.getLogger(__name__)

# 个股栏代码列表短缓存：get_distinct_stocks_from_history 对 337MB 的 analysis_history
# 做全表 GROUP BY，实测单次 1.8~2.6s；个股栏列表在一次分析任务期间基本不变，
# 缓存 60s 可把 /stocks/value-assessments 从秒级降到百毫秒级。
_BAR_CODES_CACHE: Dict[str, Any] = {"at": 0.0, "limit": 0, "rows": []}
_BAR_CODES_LOCK = threading.Lock()
_BAR_CODES_TTL_SEC = max(0.0, float(os.getenv("STOCK_VALUE_BAR_CODES_TTL_SEC", "60") or 60))

_SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")

_ASSESS_OPEN = os.getenv("VALUE_ASSESS_OPEN_WINDOW", "09:30-09:55")
_ASSESS_CLOSE = os.getenv("VALUE_ASSESS_CLOSE_WINDOW", "15:00-15:30")

# 评估窗口（北京时间，开盘后 / 收盘后）
ASSESSMENT_WINDOWS: Dict[str, tuple] = {
    "open": tuple(_ASSESS_OPEN.split("-")),
    "close": tuple(_ASSESS_CLOSE.split("-")),
}
SESSION_LABELS = {"open": "开盘后", "close": "收盘后"}
SESSION_ORDER = {"open": 1, "close": 2}

# 评级分档（时效价值分）
RATING_HIGH_MIN = 62.0
RATING_LOW_MAX = 45.0

RATING_LABELS = {"high": "高价值", "medium": "中等价值", "low": "低价值"}
DECISION_LABELS = {"buy": "值得入手", "hold": "不建议入手", "avoid": "完全远离"}

# 评分权重
SCORE_WEIGHTS = {
    "trend": 0.25,
    "momentum": 0.20,
    "position": 0.20,
    "volume": 0.15,
    "market": 0.20,
}


# ──────────────────────────────────────────────
# 纯函数：时间 / 分档
# ──────────────────────────────────────────────

def get_beijing_now() -> datetime:
    """当前北京时间（带时区）。"""
    return datetime.now(_SHANGHAI_TZ)


def current_assessment_session(now: Optional[datetime] = None) -> Optional[str]:
    """返回当前所处的评估窗口（'open' / 'close' / None）。"""
    now = now or get_beijing_now()
    hhmm = now.strftime("%H:%M")
    for session, (start, end) in ASSESSMENT_WINDOWS.items():
        if start <= hhmm <= end:
            return session
    return None


def rating_from_score(score: float) -> str:
    """时效价值分 → 三档评级（已合并中等价值到低价值）。"""
    if score >= RATING_HIGH_MIN:
        return "high"
    if score >= RATING_LOW_MAX:
        return "medium"
    return "low"


def decision_from_rating(rating: Optional[str]) -> Optional[str]:
    """评级 → 决策信号（buy/hold/avoid）。"""
    if not rating:
        return None
    return {"high": "buy", "medium": "hold", "low": "avoid"}[rating]


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _map_band(value: float, lo: float, hi: float) -> float:
    """把 [lo, hi] 区间线性映射到 0-100，越界截断；区间无效时返回 50。"""
    if hi <= lo:
        return 50.0
    return _clamp((value - lo) / (hi - lo) * 100.0, 0.0, 100.0)


def _safe_float(value: Any, default: Optional[float] = None) -> Optional[float]:
    try:
        if value is None or value == "" or value == "-":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


# ──────────────────────────────────────────────
# 纯函数：指标计算
# ──────────────────────────────────────────────

def _sma(series: pd.Series, window: int) -> float:
    if series.empty:
        return 0.0
    if len(series) < window:
        return float(series.mean())
    return float(series.tail(window).mean())


def _rsi(series: pd.Series, period: int = 14) -> float:
    """RSI14，数据不足时返回中性 50。"""
    if len(series) < period + 1:
        return 50.0
    return float(wilder_rsi(series, period).iloc[-1])


def _build_dataframe(bars: List[Dict[str, Any]]) -> pd.DataFrame:
    """把日K记录归一化为标准 DataFrame（close/high/low/volume）。"""
    rows = []
    for bar in bars:
        close = _safe_float(bar.get("close") if bar.get("close") is not None else bar.get("close_price"))
        if close is None or close <= 0:
            continue
        rows.append({
            "date": str(bar.get("date") or ""),
            "close": close,
            "high": _safe_float(bar.get("high"), close) or close,
            "low": _safe_float(bar.get("low"), close) or close,
            "volume": _safe_float(bar.get("volume"), 0.0) or 0.0,
            "pct_chg": _safe_float(bar.get("pct_chg", bar.get("change_percent")), 0.0) or 0.0,
        })
    df = pd.DataFrame(rows)
    if not df.empty:
        df = df.sort_values("date").reset_index(drop=True)
    return df


def compute_trend_score(
    price: float,
    ma5: float,
    ma10: float,
    ma20: float,
    ma60: float,
    change_pct: Optional[float] = None,
) -> float:
    """趋势结构：均线多头排列 + 价格站上关键均线 + 下行破位严厉扣分（涨跌评判真实依据）。"""
    score = 0.0
    # 1. 均线多头形态
    if ma5 > ma10 > ma20 and ma20 > 0:
        score += 35.0
    elif ma5 > ma10 or ma10 > ma20:
        score += 15.0
    elif ma5 < ma10 < ma20 and ma20 > 0:
        score -= 20.0  # 均线空头排列严厉惩罚

    # 2. 价格站上关键均线
    if ma5 > 0 and price >= ma5:
        score += 20.0
    elif ma5 > 0 and price < ma5:
        score -= 10.0  # 跌破 MA5 短期拐头

    if ma20 > 0 and price >= ma20:
        score += 25.0
    elif ma20 > 0 and price < ma20:
        score -= 20.0  # 跌破 MA20 趋势破位

    if ma60 > 0 and price >= ma60:
        score += 20.0
    elif ma60 > 0 and price < ma60:
        score -= 15.0  # 跌破 MA60 中长期走熊

    # 3. 当日大幅下挫与破位下杀惩罚（防范盲目给满分）
    chg = change_pct or 0.0
    if chg <= -5.0:
        score -= 40.0  # 单日跌超 5%，短期多头形态严重瓦解
    elif chg <= -3.0:
        score -= 25.0  # 单日跌超 3%，中阴线破坏短期节奏
    elif chg <= -1.5:
        score -= 10.0

    return _clamp(score, 0.0, 100.0)


def compute_momentum_score(ret5: float, ret20: float, ret60: float, change_pct: Optional[float] = None) -> float:
    """短期动量：5/20/60 日收益分段映射 + 当日动量修正。"""
    s5 = _map_band(ret5, -0.08, 0.15)
    s20 = _map_band(ret20, -0.15, 0.30)
    s60 = _map_band(ret60, -0.30, 0.80)
    base = 0.3 * s5 + 0.5 * s20 + 0.2 * s60

    chg = change_pct or 0.0
    if chg <= -5.0:
        base -= 30.0
    elif chg <= -3.0:
        base -= 15.0
    elif chg >= 4.0:
        base += 10.0

    return _clamp(base, 0.0, 100.0)


def compute_position_score(rsi: float, dist_high20: float, drawdown60: float) -> float:
    """位置与回调：RSI 健康区、贴近短期高位、距 60 日高点回撤可控（超买风险扣分）。"""
    if rsi <= 29.76:  # RSI 迁移阈值：由 SMA 口径分位数等值映射而来
        rsi_score = 30.0  # 严重超卖但有惯性下杀风险
    elif rsi < 39.93:  # RSI 迁移阈值：由 SMA 口径分位数等值映射而来
        rsi_score = 50.0
    elif rsi <= 60.11:  # RSI 迁移阈值：由 SMA 口径分位数等值映射而来
        rsi_score = 100.0  # 黄金平衡健康区
    elif rsi <= 68.33:  # RSI 迁移阈值：由 SMA 口径分位数等值映射而来
        rsi_score = 60.0  # 偏高偏强
    elif rsi <= 78.06:  # RSI 迁移阈值：由 SMA 口径分位数等值映射而来
        rsi_score = 25.0  # 严重超买诱多风险
    else:
        rsi_score = 10.0  # 极度超买，见顶概率极高

    proximity = _map_band(1.0 - dist_high20, 0.0, 1.0)  # 越贴近20日高点分越高
    drawdown_score = _map_band(1.0 - drawdown60, 0.0, 1.0)
    return _clamp(0.4 * rsi_score + 0.4 * proximity + 0.2 * drawdown_score, 0.0, 100.0)


def compute_volume_score(volume_ratio: Optional[float], turnover_rate: Optional[float], up_vol_ratio: Optional[float], change_pct: Optional[float] = None) -> float:
    """量能健康度：量比温和放量、换手适中、上涨放量（放量大跌为派发抛压扣分）。"""
    score = 50.0
    chg = change_pct or 0.0
    if volume_ratio is not None:
        if 1.0 <= volume_ratio <= 2.5:
            score = max(score, 75.0)
        elif 0.6 <= volume_ratio < 1.0:
            score = max(score, 55.0)
        elif volume_ratio > 3.0:
            # 放量暴跌说明主力大举出逃，扣分
            if chg < -2.0:
                score = 25.0
            else:
                score = max(score, 60.0)
        else:
            score = max(score, 60.0)

    if turnover_rate is not None:
        if 1.0 <= turnover_rate <= 10.0:
            score += 10.0
        elif turnover_rate > 25.0:
            score -= 15.0

    if up_vol_ratio is not None:
        if up_vol_ratio >= 1.2:
            score += 10.0
        elif up_vol_ratio <= 0.7:
            score -= 10.0

    # 放量下杀惩罚
    if chg <= -4.0 and volume_ratio is not None and volume_ratio >= 1.2:
        score -= 25.0

    return _clamp(score, 0.0, 100.0)


# ──────────────────────────────────────────────
# 纯函数：持有/卖出信号
# ──────────────────────────────────────────────

def build_signals(
    price: float,
    ma5: float,
    ma10: float,
    ma20: float,
    rsi: float,
    ret20: float,
    support: float,
    stop: float,
    rating: Optional[str],
    change_pct: Optional[float] = None,
) -> Dict[str, str]:
    """根据价格位置与指标生成「何时持有 / 何时卖出」依据文本（真实涨跌依据）。"""
    chg = change_pct or 0.0
    if chg <= -4.0:
        hold_signal = f"单日大幅重挫({chg:.2f}%)，短期破位严禁盲目抄底"
        sell_signal = "放量破位下杀，触及风控线应坚决离场"
    elif rating == "low" or (stop > 0 and price <= stop):
        hold_signal = "跌破止损位，不宜持有，等待企稳信号"
        sell_signal = "触发止损/破位，建议清仓离场或完全远离"
    elif ma20 > 0 and price < ma20:
        hold_signal = "跌破 MA20 转弱，仅适合超跌反抽，不宜中线持有"
        sell_signal = "弱势破位，反弹至 MA20 附近应减仓"
    elif rsi >= 68.33:  # RSI 迁移阈值：由 SMA 口径分位数等值映射而来
        hold_signal = f"RSI({rsi:.0f})处于高危超买区，冲高不追，防范见顶回撤"
        sell_signal = "严重超买，建议分批高抛锁定利润"
    elif ma5 > ma10 > ma20 and price >= ma5:
        hold_signal = "多头排列，回踩 MA10/支撑价不破可继续持有"
        sell_signal = "跌破 MA10 或止损价时再考虑离场"
    elif ret20 >= 0.25:
        hold_signal = "短期涨幅过大，注意兑现节奏，不追高"
        sell_signal = "累计涨幅过大，分批止盈"
    else:
        hold_signal = "支撑价上方震荡，可持有观察，企稳后可低吸"
        sell_signal = "跌破支撑价/止损价即离场"
    return {"hold_signal": hold_signal, "sell_signal": sell_signal}


# ──────────────────────────────────────────────
# 纯函数：核心评估
# ──────────────────────────────────────────────

def assess_stock_timing(
    code: str,
    name: str,
    quote: Optional[Dict[str, Any]],
    bars: List[Dict[str, Any]],
    market_score: float,
    prev_rating: Optional[str] = None,
) -> Dict[str, Any]:
    """个股时效价值评估（纯函数，可离线单测复现）。

    返回：评分、评级、决策、五维因子明细、关键价位与持有/卖出信号。
    """
    df = _build_dataframe(bars)
    if df.empty and not quote:
        return {
            "code": code,
            "name": name or code,
            "rating": None,
            "score": None,
            "decision": None,
            "data_status": "insufficient",
            "hold_signal": "行情数据不足，暂无法评估",
            "sell_signal": "等待数据恢复后重新评估",
        }

    # 动态将今日实时盘口合并入日K序列（彻底消除脱节与滞后）
    quote_price = _safe_float(quote.get("price") if quote else None)
    quote_chg = _safe_float(quote.get("change_pct") if quote else None)
    if quote_price is not None and quote_price > 0:
        if not df.empty:
            last_close = float(df["close"].iloc[-1])
            # 若实时盘口与历史最新K线价格不同，动态合成今日最新盘口 Bar
            if abs(quote_price - last_close) > 1e-3 or (quote_chg is not None and abs(quote_chg) > 0.01):
                new_bar = {
                    "date": "today_realtime",
                    "close": quote_price,
                    "high": max(float(df["high"].iloc[-1]), quote_price),
                    "low": min(float(df["low"].iloc[-1]), quote_price),
                    "volume": _safe_float(quote.get("volume"), float(df["volume"].iloc[-1])) or float(df["volume"].iloc[-1]),
                    "pct_chg": quote_chg if quote_chg is not None else 0.0,
                }
                df = pd.concat([df, pd.DataFrame([new_bar])], ignore_index=True)
        else:
            df = pd.DataFrame([{
                "date": "today_realtime",
                "close": quote_price,
                "high": quote_price,
                "low": quote_price,
                "volume": 10000.0,
                "pct_chg": quote_chg if quote_chg is not None else 0.0,
            }])

    closes = df["close"]
    price = quote_price if quote_price is not None and quote_price > 0 else float(closes.iloc[-1])
    ma5 = _sma(closes, 5)
    ma10 = _sma(closes, 10)
    ma20 = _sma(closes, 20)
    ma60 = _sma(closes, 60)
    rsi = _rsi(closes)

    close_5 = float(closes.iloc[-6]) if len(closes) > 5 else float(closes.iloc[0])
    close_20 = float(closes.iloc[-21]) if len(closes) > 20 else float(closes.iloc[0])
    close_60 = float(closes.iloc[-61]) if len(closes) > 60 else float(closes.iloc[0])
    ret5 = (price - close_5) / close_5 if close_5 > 0 else 0.0
    ret20 = (price - close_20) / close_20 if close_20 > 0 else 0.0
    ret60 = (price - close_60) / close_60 if close_60 > 0 else 0.0

    high20 = float(df["high"].tail(20).max())
    high60 = float(df["high"].tail(60).max())
    low20 = float(df["low"].tail(20).min())
    dist_high20 = (high20 - price) / high20 if high20 > 0 else 0.0
    drawdown60 = (high60 - price) / high60 if high60 > 0 else 0.0

    # 量价配合：近5个上涨日平均量 / 近20日均量
    up_vol_ratio: Optional[float] = None
    if len(df) >= 20:
        avg20 = float(df["volume"].tail(20).mean())
        up_rows = df.tail(5)[df.tail(5)["pct_chg"] > 0]
        if avg20 > 0 and not up_rows.empty:
            up_vol_ratio = float(up_rows["volume"].mean()) / avg20

    volume_ratio = _safe_float(quote.get("volume_ratio") if quote else None)
    turnover_rate = _safe_float(quote.get("turnover_rate") if quote else None)

    factors = {
        "trend": round(compute_trend_score(price, ma5, ma10, ma20, ma60, quote_chg), 1),
        "momentum": round(compute_momentum_score(ret5, ret20, ret60, quote_chg), 1),
        "position": round(compute_position_score(rsi, dist_high20, drawdown60), 1),
        "volume": round(compute_volume_score(volume_ratio, turnover_rate, up_vol_ratio, quote_chg), 1),
        "market": round(_clamp(market_score, 0.0, 100.0), 1),
    }
    score = round(
        sum(SCORE_WEIGHTS[k] * factors[k] for k in SCORE_WEIGHTS),
        1,
    )
    rating = rating_from_score(score)
    decision = decision_from_rating(rating)

    support = round(ma20, 2) if ma20 > 0 else round(low20, 2)
    resistance = round(high20, 2) if high20 > 0 else round(price, 2)
    stop = round(min(ma20, low20) * 0.98, 2) if ma20 > 0 and low20 > 0 else round(low20 * 0.97, 2)

    signals = build_signals(price, ma5, ma10, ma20, rsi, ret20, support, stop, rating, quote_chg)

    changed = prev_rating is not None and prev_rating != rating
    rank = {"high": 3, "medium": 2, "low": 1}
    change_direction = None
    if changed and prev_rating in rank and rating in rank:
        change_direction = "upgrade" if rank[rating] > rank[prev_rating] else "downgrade"

    return {
        "code": code,
        "name": name or code,
        "score": score,
        "rating": rating,
        "rating_label": RATING_LABELS[rating],
        "decision": decision,
        "decision_label": DECISION_LABELS[decision],
        "data_status": "ok",
        "price": round(price, 2),
        "change_pct": round(quote_chg or 0.0, 2),
        "factors": factors,
        "ma5": round(ma5, 2),
        "ma10": round(ma10, 2),
        "ma20": round(ma20, 2),
        "ma60": round(ma60, 2),
        "rsi": round(rsi, 1),
        "ret20": round(ret20 * 100, 2),
        "support_price": support,
        "resistance_price": resistance,
        "stop_price": stop,
        "hold_signal": signals["hold_signal"],
        "sell_signal": signals["sell_signal"],
        "prev_rating": prev_rating,
        "changed": changed,
        "change_direction": change_direction,
    }


# ──────────────────────────────────────────────
# 服务类：数据采集 / 持久化 / 批量评估 / 时效
# ──────────────────────────────────────────────

# 模块级单例锁：所有 StockValueService 实例共享，避免 new 实例绕过锁
_GLOBAL_RUNNING: bool = False
_GLOBAL_PROGRESS: Dict[str, Any] = {}   # {"done": int, "total": int, "session": str}


def force_reset_running() -> Dict[str, Any]:
    """运维入口：复位评估运行状态（全局核查 2026-12-01 P7）。

    批量评估经 API 的 fire-and-forget 任务执行，任务若在 ``_running = True``
    之后、try 保护之前意外终止（或早期版本无异常观察），``/progress`` 会
    永远显示"运行中"。此函数供强制释放端点调用。
    """
    global _GLOBAL_RUNNING, _GLOBAL_PROGRESS
    was_running = _GLOBAL_RUNNING
    _GLOBAL_RUNNING = False
    _GLOBAL_PROGRESS = {}
    return {"was_running": was_running}


class StockValueService:
    """个股价值时效评估服务。"""

    def __init__(self) -> None:
        pass  # _running 已提升到模块级

    @property
    def _running(self) -> bool:
        return _GLOBAL_RUNNING

    @_running.setter
    def _running(self, val: bool) -> None:
        global _GLOBAL_RUNNING
        _GLOBAL_RUNNING = val

    # ── 数据采集 ──

    @staticmethod
    def get_bar_stock_codes(limit: int = 200) -> List[Dict[str, str]]:
        """从个股栏（历史分析去重）提取股票代码与名称（带短 TTL 缓存）。"""
        now = time.monotonic()
        with _BAR_CODES_LOCK:
            cached = _BAR_CODES_CACHE
            if (
                _BAR_CODES_TTL_SEC > 0
                and cached["rows"]
                and cached["limit"] >= limit
                and now - cached["at"] < _BAR_CODES_TTL_SEC
            ):
                return [dict(item) for item in cached["rows"][:limit]]
        from src.storage import get_db
        try:
            db = get_db()
            records = db.get_distinct_stocks_from_history(limit=limit)
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning("[StockValue] get bar stocks failed: %s", exc)
            return []
        seen: Dict[str, str] = {}
        for record in records:
            code = str(getattr(record, "code", "") or "").strip()
            if not code:
                continue
            seen.setdefault(code, str(getattr(record, "name", "") or code))
        rows = [{"code": c, "name": n} for c, n in seen.items()]
        if rows:
            with _BAR_CODES_LOCK:
                _BAR_CODES_CACHE.update({"at": now, "limit": limit, "rows": rows})
        return [dict(item) for item in rows]

    @staticmethod
    def get_latest_market_sentiment(db=None) -> Optional[float]:
        """最新大盘复盘情绪分（0-100），缺失返回 None。

        Args:
            db: 可选的 DatabaseManager 实例；不传时回退到全局 get_db()。
                调度线程应传入构造时捕获的 db，避免 chdir 后重新解析路径。
        """
        try:
            from src.storage import AnalysisHistory, get_db
            if db is None:
                db = get_db()
            with db.get_session() as session:
                row = (
                    session.query(AnalysisHistory)
                    .filter(
                        AnalysisHistory.report_type == "market_review",
                        AnalysisHistory.sentiment_score.isnot(None),
                    )
                    .order_by(AnalysisHistory.id.desc())
                    .first()
                )
                if row is None or row.sentiment_score is None:
                    return None
                return _clamp(float(row.sentiment_score), 0.0, 100.0)
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning("[StockValue] market sentiment unavailable: %s", exc)
            return None

    @staticmethod
    def _fetch_quote(code: str) -> Optional[Dict[str, Any]]:
        try:
            from data_provider.base import DataFetcherManager
            quote = DataFetcherManager().get_realtime_quote(code)
            if quote is None:
                return None
            return {
                "price": _safe_float(getattr(quote, "price", None)),
                "change_pct": _safe_float(getattr(quote, "change_pct", None)),
                "volume_ratio": _safe_float(getattr(quote, "volume_ratio", None)),
                "turnover_rate": _safe_float(getattr(quote, "turnover_rate", None)),
                "amplitude": _safe_float(getattr(quote, "amplitude", None)),
            }
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning("[StockValue] quote fetch failed %s: %s", code, exc)
            return None

    @staticmethod
    def _fetch_bars(code: str, days: int = 120) -> List[Dict[str, Any]]:
        try:
            from src.services.stock_service import StockService
            history = StockService().get_history_data(code, period="daily", days=days)
            data = (history or {}).get("data") or []
            return [d for d in data if isinstance(d, dict)]
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning("[StockValue] bars fetch failed %s: %s", code, exc)
            return []

    # ── Mongo 持久化 ──

    @staticmethod
    async def _mongo_db():
        from src.agent_core.managers.mongo_manager import get_mongo_manager
        try:
            return get_mongo_manager().db
        except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.debug("指标获取失败（按 None 处理）")
            return None

    async def _latest_assessment(self, code: str) -> Optional[Dict[str, Any]]:
        db = await self._mongo_db()
        if db is None:
            return None
        try:
            return await db.stock_value_assessments.find_one(
                {"code": code},
                sort=[("trade_date", -1), ("session_order", -1)],
            )
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning("[StockValue] latest assessment read failed %s: %s", code, exc)
            return None

    async def _upsert(self, doc: Dict[str, Any]) -> None:
        db = await self._mongo_db()
        if db is None:
            return
        try:
            await db.stock_value_assessments.update_one(
                {
                    "code": doc["code"],
                    "trade_date": doc["trade_date"],
                    "session": doc["session"],
                },
                {"$set": doc},
                upsert=True,
            )
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning("[StockValue] upsert failed %s: %s", doc.get("code"), exc)

    # ── 单只评估 ──

    async def assess_one(
        self,
        code: str,
        name: Optional[str] = None,
        session: Optional[str] = None,
    ) -> Dict[str, Any]:
        session = session or current_assessment_session() or "close"
        # 同步数据抓取（行情/日K/大盘情绪）放入线程池执行，避免阻塞 FastAPI
        # 事件循环：否则批量评估期间所有其它请求（SSE/轮询/行情）全部排队超时，
        # 网关层表现为 502/504。
        market_score = await asyncio.to_thread(self.get_latest_market_sentiment)
        if market_score is None:
            market_score = 50.0
        quote = await asyncio.to_thread(self._fetch_quote, code)
        bars = await asyncio.to_thread(self._fetch_bars, code)
        prev = await self._latest_assessment(code)
        prev_rating = prev.get("rating") if prev and prev.get("rating") else None

        result = assess_stock_timing(
            code,
            name or "",
            quote,
            bars,
            market_score,
            prev_rating=prev_rating,
        )
        now = get_beijing_now()
        result.update({
            "session": session,
            "session_order": SESSION_ORDER[session],
            "trade_date": now.date().isoformat(),
            "assessed_at": get_beijing_now().isoformat(),
            "market_score": round(market_score, 1),
        })
        await self._upsert(result)
        return result

    # ── 批量评估 ──

    async def assess_bar_stocks(
        self,
        session: Optional[str] = None,
        codes: Optional[List[str]] = None,
        limit: int = 200,
        concurrency: int = 5,
        force: bool = False,
    ) -> Dict[str, Any]:
        """批量评估个股栏股票。

        Args:
            force: True 时跳过 already_running 检查，适用于手动触发的全量评估。
        """
        global _GLOBAL_PROGRESS
        if self._running and not force:
            return {"status": "already_running", "assessed": 0, "total": 0,
                    "progress": _GLOBAL_PROGRESS}
        # 手动触发时：无论当前是否在评估窗口，都按最近一次合法 session 执行
        session = session or current_assessment_session() or "close"

        if codes:
            # 前端传入的代码可能含前缀（sh/sz/hk），统一剥离为纯数字/字母代码
            cleaned: List[str] = []
            for c in codes:
                c = c.strip().upper()
                # 剥离 sh./sz./hk./bj. 等前缀（含北交所 BJ）
                for prefix in ("SH.", "SZ.", "HK.", "BJ.", "SH", "SZ", "BJ"):
                    if c.startswith(prefix) and c[len(prefix):].startswith("0") is not False:
                        c = c[len(prefix):]
                        break
                if c:
                    cleaned.append(c)
            # 用传入 codes 时同时尝试从 DB 补全 name
            bar_stocks = {s["code"]: s["name"] for s in self.get_bar_stock_codes(limit=500)}
            stocks = [{"code": c, "name": bar_stocks.get(c, c)} for c in cleaned]
        else:
            stocks = self.get_bar_stock_codes(limit=limit)

        if not stocks:
            return {"status": "done", "assessed": 0, "total": 0}

        self._running = True
        _GLOBAL_PROGRESS = {"done": 0, "total": len(stocks), "session": session}
        sem = asyncio.Semaphore(concurrency)
        done_count = 0

        async def _one(stock: Dict[str, str]) -> Dict[str, Any]:
            nonlocal done_count
            async with sem:
                result = await self.assess_one(stock["code"], stock.get("name"), session=session)
                done_count += 1
                _GLOBAL_PROGRESS["done"] = done_count
                return result

        try:
            results = await asyncio.gather(*(_one(s) for s in stocks), return_exceptions=True)
            ok = [r for r in results if isinstance(r, dict) and r.get("rating")]
            logger.info(
                "[StockValue] session=%s assessed=%d/%d force=%s",
                session, len(ok), len(stocks), force,
            )
            return {"status": "done", "assessed": len(ok), "total": len(stocks)}
        finally:
            self._running = False
            _GLOBAL_PROGRESS = {}

    # ── 查询 ──

    async def get_latest_assessments(self, codes: List[str]) -> List[Dict[str, Any]]:
        db = await self._mongo_db()
        if db is None:
            return []
        today = get_beijing_now().date().isoformat()
        if not codes:
            return []

        try:
            # 聚合查询：一次查出所有指定代码的最新评估
            pipeline = [
                {"$match": {"code": {"$in": codes}}},
                {"$sort": {"trade_date": -1, "session_order": -1}},
                {"$group": {
                    "_id": "$code",
                    "doc": {"$first": "$$ROOT"}
                }},
                {"$replaceRoot": {"newRoot": "$doc"}}
            ]
            cursor = db.stock_value_assessments.aggregate(pipeline)
            results = []
            async for doc in cursor:
                doc["_id"] = str(doc.get("_id"))
                rating = doc.get("rating")
                if rating == "medium":
                    rating = "low"
                    doc["rating"] = "low"
                doc["rating_label"] = RATING_LABELS.get(rating) if rating else None
                doc["decision_label"] = DECISION_LABELS.get(doc.get("decision")) if doc.get("decision") else None
                doc["stale"] = doc.get("trade_date") != today
                doc["session_label"] = SESSION_LABELS.get(doc.get("session"))
                results.append(doc)
            return results
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.error("[StockValue] aggregate get_latest_assessments failed: %s", exc)
            return []

    async def get_assessment_history(self, code: str, days: int = 10) -> List[Dict[str, Any]]:
        db = await self._mongo_db()
        if db is None:
            return []
        try:
            cursor = db.stock_value_assessments.find(
                {"code": code},
            ).sort("trade_date", -1).sort("session_order", -1).limit(max(days * 2, 2))
            docs = [d async for d in cursor]
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning("[StockValue] history read failed %s: %s", code, exc)
            return []
        docs.reverse()
        for doc in docs:
            doc["_id"] = str(doc.get("_id"))
            rating = doc.get("rating")
            if rating == "medium":
                rating = "low"
                doc["rating"] = "low"
            doc["rating_label"] = RATING_LABELS.get(rating) if rating else None
            doc["session_label"] = SESSION_LABELS.get(doc.get("session"))
        return docs

    # ── 时效窗口调度 ──

    async def should_run_session(self, session: str, now: Optional[datetime] = None) -> bool:
        """该窗口本交易日是否尚未自动运行。"""
        now = now or get_beijing_now()
        db = await self._mongo_db()
        if db is None:
            return False
        key = f"{now.date().isoformat()}:{session}"
        try:
            doc = await db.stock_value_assessment_meta.find_one({"_id": key})
            return doc is None
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning("[StockValue] meta read failed: %s", exc)
            return False

    async def mark_session_run(self, session: str, now: Optional[datetime] = None) -> None:
        now = now or get_beijing_now()
        db = await self._mongo_db()
        if db is None:
            return
        key = f"{now.date().isoformat()}:{session}"
        try:
            await db.stock_value_assessment_meta.update_one(
                {"_id": key},
                {"$set": {"ran_at": get_beijing_now().isoformat(), "session": session}},
                upsert=True,
            )
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning("[StockValue] meta write failed: %s", exc)

    # ── 收盘日报 ──

    async def generate_daily_review_report(self, trade_date: Optional[str] = None) -> Dict[str, Any]:
        """生成指定交易日的收盘价值评估日报数据。

        返回结构供 src/reports/daily_review_report.py 的 render_daily_review() 使用。
        trade_date 默认取今日北京时间日期。
        """
        today = trade_date or get_beijing_now().date().isoformat()
        db = await self._mongo_db()
        if db is None:
            return {"trade_date": today, "total": 0, "error": "MongoDB 不可用"}

        try:
            # 当日所有评估快照
            cursor = db.stock_value_assessments.find({"trade_date": today})
            docs = [d async for d in cursor]
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.error("[StockValue] daily_review query failed: %s", exc)
            return {"trade_date": today, "total": 0, "error": str(exc)}

        if not docs:
            return {"trade_date": today, "total": 0, "high_count": 0, "medium_count": 0, "low_count": 0}

        # 每只股取最新一条（按 session_order 最大值）
        latest_by_code: Dict[str, Any] = {}
        for doc in docs:
            code = doc.get("code", "")
            existing = latest_by_code.get(code)
            if existing is None or (doc.get("session_order", 0) > existing.get("session_order", 0)):
                latest_by_code[code] = doc

        latest_docs = list(latest_by_code.values())
        scores = [float(d.get("score") or 0) for d in latest_docs if d.get("score") is not None]
        avg_score = sum(scores) / len(scores) if scores else None

        high_count = sum(1 for d in latest_docs if d.get("rating") == "high")
        medium_count = sum(1 for d in latest_docs if d.get("rating") == "medium")
        low_count = sum(1 for d in latest_docs if d.get("rating") == "low")

        # 昨日均分：查前一次 trade_date 的数据
        avg_score_prev = None
        try:
            # 旧实现用 sort + limit=500 取数后再筛同日文档：全市场数千条只取到 500 条，
            # 等于用一个**被截断、且成员由存储内部顺序决定**的样本算「昨日均分」，
            # 数值错误且不可复现。现改为：先定位上一个 trade_date，再取该日全量快照，
            # 并按 code 取 session_order 最大的一条（与当日均分的口径保持一致）。
            prev_date_doc = await db.stock_value_assessments.find_one(
                {"trade_date": {"$lt": today}},
                sort=[("trade_date", -1)],
                projection={"_id": 0, "trade_date": 1},
            )
            prev_date = (prev_date_doc or {}).get("trade_date")
            if prev_date:
                prev_cursor = db.stock_value_assessments.find({"trade_date": prev_date})
                prev_docs = [d async for d in prev_cursor]
                prev_latest_by_code: Dict[str, Any] = {}
                for doc in prev_docs:
                    code = doc.get("code", "")
                    existing = prev_latest_by_code.get(code)
                    if existing is None or (
                        doc.get("session_order", 0) > existing.get("session_order", 0)
                    ):
                        prev_latest_by_code[code] = doc
                prev_scores = [
                    float(d.get("score") or 0)
                    for d in prev_latest_by_code.values()
                    if d.get("score") is not None
                ]
                avg_score_prev = sum(prev_scores) / len(prev_scores) if prev_scores else None
        except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.debug("计算失败（跳过）")
            pass

        # 评分变化排行（需要与前一日最新评估对比）
        # 构建 prev_score_map: code -> prev_score
        prev_score_map: Dict[str, float] = {}
        try:
            pipeline = [
                {"$match": {"trade_date": {"$lt": today}}},
                {"$sort": {"trade_date": -1, "session_order": -1}},
                {"$group": {"_id": "$code", "doc": {"$first": "$$ROOT"}}},
                {"$replaceRoot": {"newRoot": "$doc"}},
            ]
            async for doc in db.stock_value_assessments.aggregate(pipeline):
                if doc.get("score") is not None:
                    prev_score_map[doc["code"]] = float(doc["score"])
        except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.debug("计算失败（跳过）")
            pass

        changes = []
        for d in latest_docs:
            code = d.get("code", "")
            cur = d.get("score")
            prev = prev_score_map.get(code)
            if cur is not None and prev is not None:
                changes.append({
                    "code": code,
                    "name": d.get("name", code),
                    "score": float(cur),
                    "prev_score": float(prev),
                    "change": float(cur) - float(prev),
                })

        changes_sorted = sorted(changes, key=lambda x: x["change"], reverse=True)
        top_upgrades = [c for c in changes_sorted if c["change"] > 0][:5]
        top_downgrades = list(reversed([c for c in changes_sorted if c["change"] < 0]))[:5]

        # 持仓股摘要
        holdings_summary = await self._build_holdings_summary(latest_by_code)

        # 周期完成情况
        cycle = await self.get_cycle_summary(today)

        pre_count = sum(1 for d in docs if d.get("session") == "open")
        close_count = sum(1 for d in docs if d.get("session") == "close")

        return {
            "trade_date": today,
            "total": len(latest_docs),
            "high_count": high_count,
            "medium_count": medium_count,
            "low_count": low_count,
            "avg_score": round(avg_score, 1) if avg_score is not None else None,
            "avg_score_prev": round(avg_score_prev, 1) if avg_score_prev is not None else None,
            "top_upgrades": top_upgrades,
            "top_downgrades": top_downgrades,
            "holdings_summary": holdings_summary,
            "pre_count": pre_count,
            "close_count": close_count,
            "cycle_complete": cycle.get("cycle_complete", False),
        }

    # ── 持仓专项报告 ──

    async def generate_holdings_report(self, trade_date: Optional[str] = None) -> Dict[str, Any]:
        """生成持仓个股的专项评估报告数据。

        返回结构供 src/reports/holdings_report.py 的 render_holdings_report() 使用。
        """
        today = trade_date or get_beijing_now().date().isoformat()

        # 读取 LockedStocks（持仓）
        holdings_raw = []
        try:
            from src.storage import get_db
            db_sql = get_db()
            holdings_raw = db_sql.get_locked_stocks(status="active") or []
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning("[StockValue] holdings query failed: %s", exc)

        if not holdings_raw:
            return {
                "trade_date": today,
                "total_holdings": 0,
                "stocks": [],
                "avg_score": None,
                "high_count": 0,
                "medium_count": 0,
                "low_count": 0,
                "stop_alert_count": 0,
            }

        codes = [str(getattr(h, "code", "") or "").strip() for h in holdings_raw]
        codes = [c for c in codes if c]

        # 获取最新评估快照
        assessments = await self.get_latest_assessments(codes)
        assess_map = {a.get("code", ""): a for a in assessments}

        stocks_out = []
        for h in holdings_raw:
            code = str(getattr(h, "code", "") or "").strip()
            if not code:
                continue
            a = assess_map.get(code, {})
            price = a.get("price") or getattr(h, "current_price", None)
            buy_price = getattr(h, "buy_price", None) or getattr(h, "lock_price", None)
            stop = a.get("stop_price")

            # 盈亏 %
            pnl_pct = None
            if price is not None and buy_price is not None:
                try:
                    pnl_pct = (float(price) - float(buy_price)) / float(buy_price) * 100
                except (ZeroDivisionError, TypeError):
                    pass

            # 距止损 %
            risk_pct = None
            if price is not None and stop is not None:
                try:
                    risk_pct = (float(price) - float(stop)) / float(price) * 100
                except (ZeroDivisionError, TypeError):
                    pass

            # 评分变化（与昨日最新对比，简化：直接取评估历史第2条）
            score_change = None
            try:
                hist = await self.get_assessment_history(code, days=5)
                if len(hist) >= 2:
                    score_change = (float(a.get("score") or 0)) - (float(hist[-2].get("score") or 0))
            except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                logger.debug("计算失败（跳过）")
                pass

            stocks_out.append({
                "code": code,
                "name": a.get("name") or getattr(h, "name", code),
                "score": a.get("score"),
                "rating": a.get("rating"),
                "decision": a.get("decision"),
                "price": price,
                "buy_price": buy_price,
                "pnl_pct": round(pnl_pct, 2) if pnl_pct is not None else None,
                "stop_price": stop,
                "risk_pct": round(risk_pct, 2) if risk_pct is not None else None,
                "support_price": a.get("support_price"),
                "resistance_price": a.get("resistance_price"),
                "hold_signal": a.get("hold_signal", ""),
                "sell_signal": a.get("sell_signal", ""),
                "score_change": round(score_change, 1) if score_change is not None else None,
            })

        scores = [float(s["score"]) for s in stocks_out if s.get("score") is not None]
        avg_score = sum(scores) / len(scores) if scores else None

        return {
            "trade_date": today,
            "total_holdings": len(stocks_out),
            "avg_score": round(avg_score, 1) if avg_score is not None else None,
            "high_count": sum(1 for s in stocks_out if s.get("rating") == "high"),
            "medium_count": sum(1 for s in stocks_out if s.get("rating") == "medium"),
            "low_count": sum(1 for s in stocks_out if s.get("rating") == "low"),
            "stop_alert_count": sum(1 for s in stocks_out if s.get("risk_pct") is not None and s["risk_pct"] <= 3.0),
            "stocks": stocks_out,
        }

    # ── 评估周期摘要 ──

    async def get_cycle_summary(self, trade_date: Optional[str] = None) -> Dict[str, Any]:
        """返回指定交易日的评估周期完成情况。"""
        today = trade_date or get_beijing_now().date().isoformat()
        db = await self._mongo_db()
        if db is None:
            return {"trade_date": today, "cycle_complete": False, "error": "MongoDB 不可用"}

        try:
            pre_meta = await db.stock_value_assessment_meta.find_one({"_id": f"{today}:open"})
            close_meta = await db.stock_value_assessment_meta.find_one({"_id": f"{today}:close"})

            pre_count_cur = await db.stock_value_assessments.count_documents(
                {"trade_date": today, "session": "open"}
            )
            close_count_cur = await db.stock_value_assessments.count_documents(
                {"trade_date": today, "session": "close"}
            )

            return {
                "trade_date": today,
                "pre_open_assessed": pre_meta is not None,
                "close_assessed": close_meta is not None,
                "pre_open_count": pre_count_cur,
                "close_count": close_count_cur,
                "cycle_complete": pre_meta is not None and close_meta is not None,
                "pre_open_ran_at": pre_meta.get("ran_at") if pre_meta else None,
                "close_ran_at": close_meta.get("ran_at") if close_meta else None,
            }
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.error("[StockValue] cycle_summary failed: %s", exc)
            return {"trade_date": today, "cycle_complete": False, "error": str(exc)}

    # ── 内部辅助 ──

    async def _build_holdings_summary(self, assess_map: Dict[str, Any]) -> List[Dict[str, Any]]:
        """从 LockedStocks 和评估快照构建持仓摘要列表（供日报用）。"""
        try:
            from src.storage import get_db
            db_sql = get_db()
            holdings_raw = db_sql.get_locked_stocks(status="active") or []
        except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.debug("列表构建失败（返回空）")
            return []

        result = []
        for h in holdings_raw:
            code = str(getattr(h, "code", "") or "").strip()
            if not code:
                continue
            a = assess_map.get(code, {})
            price = a.get("price") or getattr(h, "current_price", None)
            stop = a.get("stop_price")
            risk_pct = None
            if price is not None and stop is not None:
                try:
                    risk_pct = (float(price) - float(stop)) / float(price) * 100
                except (ZeroDivisionError, TypeError):
                    pass
            result.append({
                "code": code,
                "name": a.get("name") or getattr(h, "name", code),
                "score": a.get("score"),
                "rating": a.get("rating"),
                "decision": a.get("decision"),
                "risk_pct": round(risk_pct, 2) if risk_pct is not None else None,
            })
        return result
