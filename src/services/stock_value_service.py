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
from datetime import datetime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

import pandas as pd

logger = logging.getLogger(__name__)

_SHANGHAI_TZ = ZoneInfo("Asia/Shanghai")

# 评估窗口（北京时间，开盘后 / 收盘后）
ASSESSMENT_WINDOWS: Dict[str, tuple] = {
    "open": ("09:30", "09:55"),
    "close": ("15:00", "15:30"),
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
    """时效价值分 → 三档评级。"""
    if score >= RATING_HIGH_MIN:
        return "high"
    if score < RATING_LOW_MAX:
        return "low"
    return "medium"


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
    delta = series.diff()
    gain = delta.clip(lower=0).rolling(period).mean().iloc[-1]
    loss = (-delta.clip(upper=0)).rolling(period).mean().iloc[-1]
    gain = _safe_float(gain, 0.0) or 0.0
    loss = _safe_float(loss, 0.0) or 0.0
    if loss == 0:
        return 100.0 if gain > 0 else 50.0
    return float(100.0 - 100.0 / (1.0 + gain / loss))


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


def compute_trend_score(price: float, ma5: float, ma10: float, ma20: float, ma60: float) -> float:
    """趋势结构：均线多头排列 + 价格站上关键均线。"""
    score = 0.0
    if ma5 > ma10 > ma20 and ma20 > 0:
        score += 40.0
    elif ma5 > ma10 or ma10 > ma20:
        score += 20.0
    if ma5 > 0 and price > ma5:
        score += 20.0
    if ma20 > 0 and price > ma20:
        score += 20.0
    if ma60 > 0 and price > ma60:
        score += 20.0
    return _clamp(score, 0.0, 100.0)


def compute_momentum_score(ret5: float, ret20: float, ret60: float) -> float:
    """短期动量：5/20/60 日收益分段映射。"""
    s5 = _map_band(ret5, -0.08, 0.15)
    s20 = _map_band(ret20, -0.15, 0.30)
    s60 = _map_band(ret60, -0.30, 0.80)
    return _clamp(0.3 * s5 + 0.5 * s20 + 0.2 * s60, 0.0, 100.0)


def compute_position_score(rsi: float, dist_high20: float, drawdown60: float) -> float:
    """位置与回调：RSI 健康区、贴近短期高位、距 60 日高点回撤可控。"""
    if rsi <= 20 or rsi >= 85:
        rsi_score = 15.0
    elif rsi < 35:
        rsi_score = 50.0
    elif rsi <= 65:
        rsi_score = 100.0
    elif rsi <= 80:
        rsi_score = 70.0
    else:
        rsi_score = 30.0
    proximity = _map_band(1.0 - dist_high20, 0.0, 1.0)  # 越贴近20日高点分越高
    drawdown_score = _map_band(1.0 - drawdown60, 0.0, 1.0)
    return _clamp(0.4 * rsi_score + 0.4 * proximity + 0.2 * drawdown_score, 0.0, 100.0)


def compute_volume_score(volume_ratio: Optional[float], turnover_rate: Optional[float], up_vol_ratio: Optional[float]) -> float:
    """量能健康度：量比温和放量、换手适中、上涨放量。"""
    score = 50.0
    if volume_ratio is not None:
        if 1.0 <= volume_ratio <= 2.5:
            score = max(score, 80.0)
        elif 0.6 <= volume_ratio < 1.0:
            score = max(score, 55.0)
        elif volume_ratio > 4.0:
            score = max(score, 45.0)
        else:
            score = max(score, 60.0)
    if turnover_rate is not None:
        if 1.0 <= turnover_rate <= 10.0:
            score += 10.0
        elif turnover_rate > 25.0:
            score -= 10.0
    if up_vol_ratio is not None:
        if up_vol_ratio >= 1.2:
            score += 10.0
        elif up_vol_ratio <= 0.7:
            score -= 10.0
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
) -> Dict[str, str]:
    """根据价格位置与指标生成「何时持有 / 何时卖出」依据文本。"""
    if rating == "low" or (stop > 0 and price <= stop):
        hold_signal = "跌破止损位，不宜持有，等待企稳信号"
        sell_signal = "触发止损/破位，建议清仓离场或完全远离"
    elif ma20 > 0 and price < ma20:
        hold_signal = "跌破 MA20 转弱，仅适合超跌反抽，不宜中线持有"
        sell_signal = "弱势破位，反弹至 MA20 附近应减仓"
    elif rsi >= 80:
        hold_signal = "处于超买区，短线冲高不追，持有者逢高减仓"
        sell_signal = "RSI 超买，建议高抛锁定利润"
    elif ma5 > ma10 > ma20 and price > ma5:
        hold_signal = "多头排列，回踩 MA10/支撑价不破可继续持有"
        sell_signal = "跌破 MA10 或止损价时再考虑离场"
    elif ret20 >= 0.25:
        hold_signal = "短期涨幅较大，注意兑现节奏，不追高"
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
    if df.empty:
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

    closes = df["close"]
    price = float(closes.iloc[-1])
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
        "trend": round(compute_trend_score(price, ma5, ma10, ma20, ma60), 1),
        "momentum": round(compute_momentum_score(ret5, ret20, ret60), 1),
        "position": round(compute_position_score(rsi, dist_high20, drawdown60), 1),
        "volume": round(compute_volume_score(volume_ratio, turnover_rate, up_vol_ratio), 1),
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

    signals = build_signals(price, ma5, ma10, ma20, rsi, ret20, support, stop, rating)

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
        "change_pct": round(_safe_float(quote.get("change_pct") if quote else None, 0.0) or 0.0, 2),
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

class StockValueService:
    """个股价值时效评估服务。"""

    def __init__(self) -> None:
        self._running = False

    # ── 数据采集 ──

    @staticmethod
    def get_bar_stock_codes(limit: int = 200) -> List[Dict[str, str]]:
        """从个股栏（历史分析去重）提取股票代码与名称。"""
        from src.storage import get_db
        try:
            db = get_db()
            records = db.get_distinct_stocks_from_history(limit=limit)
        except Exception as exc:
            logger.warning("[StockValue] get bar stocks failed: %s", exc)
            return []
        seen: Dict[str, str] = {}
        for record in records:
            code = str(getattr(record, "code", "") or "").strip()
            if not code:
                continue
            seen.setdefault(code, str(getattr(record, "name", "") or code))
        return [{"code": c, "name": n} for c, n in seen.items()]

    @staticmethod
    def get_latest_market_sentiment() -> Optional[float]:
        """最新大盘复盘情绪分（0-100），缺失返回 None。"""
        try:
            from src.storage import AnalysisHistory, get_db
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
        except Exception as exc:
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
        except Exception as exc:
            logger.warning("[StockValue] quote fetch failed %s: %s", code, exc)
            return None

    @staticmethod
    def _fetch_bars(code: str, days: int = 120) -> List[Dict[str, Any]]:
        try:
            from src.services.stock_service import StockService
            history = StockService().get_history_data(code, period="daily", days=days)
            data = (history or {}).get("data") or []
            return [d for d in data if isinstance(d, dict)]
        except Exception as exc:
            logger.warning("[StockValue] bars fetch failed %s: %s", code, exc)
            return []

    # ── Mongo 持久化 ──

    @staticmethod
    async def _mongo_db():
        from src.agent_core.managers.mongo_manager import get_mongo_manager
        try:
            return get_mongo_manager().db
        except Exception:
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
        except Exception as exc:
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
        except Exception as exc:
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
    ) -> Dict[str, Any]:
        if self._running:
            return {"status": "already_running", "assessed": 0, "total": 0}
        session = session or current_assessment_session() or "close"
        if codes:
            stocks = [{"code": c, "name": c} for c in codes]
        else:
            stocks = self.get_bar_stock_codes(limit=limit)
        if not stocks:
            return {"status": "done", "assessed": 0, "total": 0}

        self._running = True
        sem = asyncio.Semaphore(concurrency)

        async def _one(stock: Dict[str, str]) -> Dict[str, Any]:
            async with sem:
                return await self.assess_one(stock["code"], stock.get("name"), session=session)

        try:
            results = await asyncio.gather(*(_one(s) for s in stocks), return_exceptions=True)
            ok = [r for r in results if isinstance(r, dict) and r.get("rating")]
            logger.info(
                "[StockValue] session=%s assessed=%d/%d",
                session, len(ok), len(stocks),
            )
            return {"status": "done", "assessed": len(ok), "total": len(stocks)}
        finally:
            self._running = False

    # ── 查询 ──

    async def get_latest_assessments(self, codes: List[str]) -> List[Dict[str, Any]]:
        db = await self._mongo_db()
        if db is None:
            return []
        today = get_beijing_now().date().isoformat()
        sem = asyncio.Semaphore(20)

        async def _read_one(code: str) -> Optional[Dict[str, Any]]:
            async with sem:
                try:
                    doc = await db.stock_value_assessments.find_one(
                        {"code": code},
                        sort=[("trade_date", -1), ("session_order", -1)],
                    )
                except Exception as exc:
                    logger.warning("[StockValue] read latest failed %s: %s", code, exc)
                    return None
                if not doc:
                    return None
                doc["_id"] = str(doc.get("_id"))
                rating = doc.get("rating")
                doc["rating_label"] = RATING_LABELS.get(rating) if rating else None
                doc["decision_label"] = DECISION_LABELS.get(doc.get("decision")) if doc.get("decision") else None
                doc["stale"] = doc.get("trade_date") != today
                doc["session_label"] = SESSION_LABELS.get(doc.get("session"))
                return doc

        results = await asyncio.gather(*(_read_one(code) for code in codes), return_exceptions=True)
        return [r for r in results if isinstance(r, dict)]

    async def get_assessment_history(self, code: str, days: int = 10) -> List[Dict[str, Any]]:
        db = await self._mongo_db()
        if db is None:
            return []
        try:
            cursor = db.stock_value_assessments.find(
                {"code": code},
            ).sort("trade_date", -1).sort("session_order", -1).limit(max(days * 2, 2))
            docs = [d async for d in cursor]
        except Exception as exc:
            logger.warning("[StockValue] history read failed %s: %s", code, exc)
            return []
        docs.reverse()
        for doc in docs:
            doc["_id"] = str(doc.get("_id"))
            rating = doc.get("rating")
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
        except Exception as exc:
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
        except Exception as exc:
            logger.warning("[StockValue] meta write failed: %s", exc)
