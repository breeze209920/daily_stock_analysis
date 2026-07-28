# -*- coding: utf-8 -*-
"""
===================================
多周期 K 线 & 实时行情接口
===================================

职责：
1. GET /api/v1/analysis/kline/{stock_code} - 多周期 K 线数据（含技术指标分值）
2. GET /api/v1/realtime/quote/{stock_code}  - 单只实时行情快照
3. POST /api/v1/realtime/quotes            - 批量实时行情（最多 20 只）

设计原则：
- 优先使用 akshare/efinance fallback 链（复用现有 DataFetcherManager）
- 日线数据内存 LRU 缓存（TTL 5分钟），分钟线 30s TTL
- 自动注入历史 AI 分析分值节点（从 DB 查询并对齐时间轴）
- 技术指标在后端计算（MACD/RSI/MA），减少前端计算压力
"""

import logging
import math
from datetime import datetime, timedelta
from threading import RLock
from typing import Any, Dict, List, Optional, Tuple
import concurrent.futures
try:
    import zoneinfo
    _SHANGHAI_TZ = zoneinfo.ZoneInfo("Asia/Shanghai")
except ImportError:
    # Python < 3.9 备用方案使用 pytz
    try:
        import pytz as _pytz
        _SHANGHAI_TZ = _pytz.timezone("Asia/Shanghai")  # type: ignore[assignment]
    except ImportError:
        _SHANGHAI_TZ = None  # type: ignore[assignment]

import pandas as pd
from fastapi import APIRouter, HTTPException, Query, Body, Path

from api.v1.schemas.kline import (
    KLineBar,
    KLinePeriodData,
    MultiPeriodKLineResponse,
    RealtimeQuote,
    RealtimeQuoteResponse,
    TechnicalScore,
)

logger = logging.getLogger(__name__)
router = APIRouter()

# ────────────────────────────────────────────────────────────────────────────
# 缓存层
# ────────────────────────────────────────────────────────────────────────────

_kline_cache: Dict[str, Tuple[float, Any]] = {}
_kline_cache_lock = RLock()

_DAILY_CACHE_TTL = 300.0       # 日/周/月线 5 分钟
_MINUTE_CACHE_TTL = 30.0       # 分钟线 30 秒
_REALTIME_CACHE_TTL = 10.0     # 实时行情 10 秒

_PERIOD_LABELS: Dict[str, str] = {
    "day":   "日线",
    "week":  "周线",
    "month": "月线",
    "60min": "60分钟",
    "30min": "30分钟",
    "15min": "15分钟",
    "5min":  "5分钟",
    "1min":  "分时",
}

_PERIOD_DAYS: Dict[str, int] = {
    "day":   365,
    "week":  365 * 2,
    "month": 365 * 5,
    "60min": 60,
    "30min": 30,
    "15min": 20,
    "5min":  10,
    "1min":  2,
}

_MINUTE_PERIODS = {"60min", "30min", "15min", "5min", "1min"}


def _get_cache_ttl(period: str) -> float:
    return _MINUTE_CACHE_TTL if period in _MINUTE_PERIODS else _DAILY_CACHE_TTL


def _get_cache_ttl_for_key(key: str) -> float:
    """根据 key 前缀或 period 段确定 TTL。
    - realtime:XXX       → 10 秒
    - kline:CODE:period  → 由 period 决定
    """
    if key.startswith("realtime:"):
        return _REALTIME_CACHE_TTL
    parts = key.split(":")
    period = parts[2] if len(parts) >= 3 else "day"
    return _get_cache_ttl(period)


def _cache_get(key: str) -> Optional[Any]:
    with _kline_cache_lock:
        entry = _kline_cache.get(key)
        if entry is None:
            return None
        ts, data = entry
        import time
        if time.time() - ts > _get_cache_ttl_for_key(key):
            del _kline_cache[key]
            return None
        return data


def _cache_set(key: str, data: Any) -> None:
    import time
    with _kline_cache_lock:
        now = time.time()
        # 1. 先清理过期缓存
        expired_keys = [k for k, (ts, _) in _kline_cache.items() if now - ts > _get_cache_ttl_for_key(k)]
        for k in expired_keys:
            del _kline_cache[k]

        # 2. 如果依然超过 500 条，清除最旧的一半以控制大小
        if len(_kline_cache) >= 500:
            sorted_keys = sorted(_kline_cache.keys(), key=lambda k: _kline_cache[k][0])
            for k in sorted_keys[:250]:
                del _kline_cache[k]
        _kline_cache[key] = (now, data)


# ────────────────────────────────────────────────────────────────────────────
# 技术指标计算
# ────────────────────────────────────────────────────────────────────────────

def _calc_ema(series: pd.Series, period: int) -> pd.Series:
    return series.ewm(span=period, adjust=False).mean()


def _calc_macd(close: pd.Series) -> Tuple[pd.Series, pd.Series, pd.Series]:
    """标准 MACD(12,26,9)：DIF / DEA / HIST"""
    ema12 = _calc_ema(close, 12)
    ema26 = _calc_ema(close, 26)
    dif = ema12 - ema26
    dea = _calc_ema(dif, 9)
    hist = (dif - dea) * 2
    return dif.round(4), dea.round(4), hist.round(4)


def _calc_rsi(close: pd.Series, period: int = 14) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0).rolling(window=period, min_periods=1).mean()
    loss = (-delta.clip(upper=0)).rolling(window=period, min_periods=1).mean()
    rs = gain / loss.replace(0, float("nan"))
    rsi = 100 - 100 / (1 + rs)
    return rsi.round(2)


def _enrich_df_with_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """为标准日线 DataFrame 补充 MACD / RSI 指标列"""
    if df.empty or "close" not in df.columns:
        return df
    df = df.copy()
    close = df["close"].astype(float)
    df["macd"], df["macd_signal"], df["macd_hist"] = _calc_macd(close)
    df["rsi"] = _calc_rsi(close)
    # MA 系列
    for n in (5, 10, 20):
        col = f"ma{n}"
        if col not in df.columns:
            df[col] = close.rolling(n, min_periods=1).mean().round(3)
    return df


def _compute_technical_score(df: pd.DataFrame) -> TechnicalScore:
    """根据最近一行数据计算技术综合评分"""
    if df.empty:
        return TechnicalScore()
    last = df.iloc[-1]

    def _safe(val) -> Optional[float]:
        try:
            v = float(val)
            return None if math.isnan(v) or math.isinf(v) else v
        except Exception:
            return None

    close = _safe(last.get("close"))
    ma5 = _safe(last.get("ma5"))
    ma10 = _safe(last.get("ma10"))
    ma20 = _safe(last.get("ma20"))
    macd_v = _safe(last.get("macd"))
    macd_sig = _safe(last.get("macd_signal"))
    rsi_v = _safe(last.get("rsi"))

    # MA 排列
    ma_alignment = "mixed"
    if close and ma5 and ma10 and ma20:
        if close > ma5 > ma10 > ma20:
            ma_alignment = "bullish"
        elif close < ma5 < ma10 < ma20:
            ma_alignment = "bearish"

    # MACD 状态
    macd_status = "neutral"
    if macd_v is not None and macd_sig is not None:
        if macd_v > macd_sig and macd_v > 0:
            macd_status = "bullish_diverge"
        elif macd_v > macd_sig and macd_v <= 0:
            macd_status = "golden_cross"
        elif macd_v < macd_sig and macd_v < 0:
            macd_status = "bearish_diverge"
        elif macd_v < macd_sig and macd_v >= 0:
            macd_status = "death_cross"

    # RSI 状态
    rsi_status = "neutral"
    if rsi_v is not None:
        if rsi_v >= 70:
            rsi_status = "overbought"
        elif rsi_v <= 30:
            rsi_status = "oversold"
        elif rsi_v >= 55:
            rsi_status = "bullish"
        elif rsi_v <= 45:
            rsi_status = "bearish"

    # 乖离率
    bias_pct: Optional[float] = None
    if close and ma20:
        bias_pct = round((close - ma20) / ma20 * 100, 2)

    # 趋势得分（简化：MA 排列 + 乖离率）
    trend_score = 50.0
    if ma_alignment == "bullish":
        trend_score = min(90.0, 65.0 + (bias_pct or 0) * 0.5)
    elif ma_alignment == "bearish":
        trend_score = max(10.0, 35.0 + (bias_pct or 0) * 0.5)

    # 动量得分（MACD + RSI 综合）
    momentum_score = 50.0
    if macd_status in ("bullish_diverge", "golden_cross"):
        momentum_score += 15
    elif macd_status in ("bearish_diverge", "death_cross"):
        momentum_score -= 15
    if rsi_status == "bullish":
        momentum_score += 10
    elif rsi_status == "bearish":
        momentum_score -= 10
    momentum_score = max(0.0, min(100.0, momentum_score))

    composite = round((trend_score * 0.6 + momentum_score * 0.4), 1)

    return TechnicalScore(
        trend_score=round(trend_score, 1),
        momentum_score=round(momentum_score, 1),
        composite_score=composite,
        bias_pct=bias_pct,
        ma_alignment=ma_alignment,
        macd_status=macd_status,
        rsi_status=rsi_status,
    )


# ────────────────────────────────────────────────────────────────────────────
# 数据获取辅助函数
# ────────────────────────────────────────────────────────────────────────────

def _safe_float(val: Any) -> Optional[float]:
    try:
        v = float(val)
        return None if math.isnan(v) or math.isinf(v) else v
    except Exception:
        return None


def _safe_int(val: Any) -> Optional[int]:
    v = _safe_float(val)
    return int(round(v)) if v is not None else None


def _df_to_bars(
    df: pd.DataFrame,
    report_map: Optional[Dict[str, Dict]] = None,
    is_minute: bool = False,
) -> List[KLineBar]:
    """将 DataFrame 转换为 KLineBar 列表，同时注入历史 AI 分析分值。

    is_minute=True 时保留 'YYYY-MM-DD HH:MM' 格式，保证同一天多根分钟K线
    拥有不同的时间戳，轻量图表库才能正确渲染。
    """
    bars = []
    for _, row in df.iterrows():
        date_val = row.get("date")
        if date_val is None:
            continue
        # 统一日期格式为字符串，分钟线保留时分
        if hasattr(date_val, "strftime"):
            if is_minute:
                date_str = date_val.strftime("%Y-%m-%d %H:%M")
            else:
                date_str = date_val.strftime("%Y-%m-%d")
        else:
            s = str(date_val)
            date_str = s[:16] if is_minute else s[:10]

        # 历史分析注入
        report_info = report_map.get(date_str, {}) if report_map else {}

        bars.append(KLineBar(
            date=date_str,
            open=_safe_float(row.get("open")),
            high=_safe_float(row.get("high")),
            low=_safe_float(row.get("low")),
            close=_safe_float(row.get("close")),
            volume=_safe_float(row.get("volume")),
            amount=_safe_float(row.get("amount")),
            pct_chg=_safe_float(row.get("pct_chg")),
            ma5=_safe_float(row.get("ma5")),
            ma10=_safe_float(row.get("ma10")),
            ma20=_safe_float(row.get("ma20")),
            macd=_safe_float(row.get("macd")),
            macd_signal=_safe_float(row.get("macd_signal")),
            macd_hist=_safe_float(row.get("macd_hist")),
            rsi=_safe_float(row.get("rsi")),
            volume_ratio=_safe_float(row.get("volume_ratio")),
            sentiment_score=report_info.get("sentiment_score"),
            action=report_info.get("action"),
            report_id=report_info.get("id"),
        ))
    return bars


_LOOKBACK_MULTIPLIER = 1.6

def _fetch_daily_bars(stock_code: str, days: int) -> Tuple[Optional[pd.DataFrame], str]:
    """通过 DataFetcherManager 获取日线数据，返回 (DataFrame, source_name)"""
    try:
        from data_provider.base import DataFetcherManager
        manager = DataFetcherManager()
        end_date = datetime.now().strftime("%Y-%m-%d")
        start_dt = datetime.now() - timedelta(days=int(days * _LOOKBACK_MULTIPLIER))
        start_date = start_dt.strftime("%Y-%m-%d")
        result = manager.get_daily_data(stock_code, start_date=start_date, end_date=end_date)
        if isinstance(result, tuple):
            df, src = result
            source = src if src else getattr(manager, "_last_successful_fetcher", "unknown") or "unknown"
        else:
            df = result
            source = getattr(manager, "_last_successful_fetcher", "unknown") or "unknown"
        return df, source
    except Exception as exc:
        logger.warning("[KLine] 获取日线失败 %s: %s", stock_code, exc)
        return None, "error"


def _fetch_minute_bars(stock_code: str, period: str, days: int) -> Tuple[Optional[pd.DataFrame], str]:
    """获取分钟线数据（通过 akshare fallback）"""
    try:
        import akshare as ak
        # akshare period 映射
        period_map = {"60min": "60", "30min": "30", "15min": "15", "5min": "5", "1min": "1"}
        ak_period = period_map.get(period, "60")
        # 仅支持 A 股分钟线
        df = ak.stock_zh_a_hist_min_em(
            symbol=stock_code,
            period=ak_period,
            adjust="qfq",
        )
        if df is None or df.empty:
            return None, "akshare"
        df = df.rename(columns={
            "时间": "date", "开盘": "open", "最高": "high",
            "最低": "low", "收盘": "close", "成交量": "volume",
            "成交额": "amount", "涨跌幅": "pct_chg",
        })
        # 按 days 截断
        if "date" in df.columns:
            df["date"] = pd.to_datetime(df["date"])
            cutoff = datetime.now() - timedelta(days=days)
            df = df[df["date"] >= cutoff]
        return df, "akshare"
    except Exception as exc:
        logger.warning("[KLine] 获取分钟线失败 %s %s: %s", stock_code, period, exc)
        return None, "error"


def _fetch_week_month_bars(stock_code: str, period: str, days: int) -> Tuple[Optional[pd.DataFrame], str]:
    """获取周/月线数据（从日线 resample）"""
    df, source = _fetch_daily_bars(stock_code, days)
    if df is None or df.empty:
        return None, source
    try:
        df["date"] = pd.to_datetime(df["date"])
        df = df.set_index("date")
        freq = "W-FRI" if period == "week" else "ME"
        ohlcv = df[["open", "high", "low", "close", "volume", "amount", "pct_chg"]].resample(freq).agg({
            "open": "first",
            "high": "max",
            "low": "min",
            "close": "last",
            "volume": "sum",
            "amount": "sum",
            "pct_chg": "sum",
        }).dropna(subset=["close"])
        ohlcv = ohlcv.reset_index()
        return ohlcv, source
    except Exception as exc:
        logger.warning("[KLine] 周月线 resample 失败 %s %s: %s", stock_code, period, exc)
        return None, source


def _load_report_annotations(stock_code: str) -> Dict[str, Dict]:
    """从数据库加载该股票的历史 AI 分析记录，按日期索引"""
    try:
        from src.storage import DatabaseManager
        from src.services.history_service import HistoryService
        db = DatabaseManager.get_instance()
        svc = HistoryService(db)
        items = svc.get_stock_history(stock_code, limit=500)
        result: Dict[str, Dict] = {}
        for item in (items or []):
            created_at = getattr(item, "created_at", None) or ""
            date_key = str(created_at)[:10]
            if date_key and date_key not in result:
                result[date_key] = {
                    "id": getattr(item, "id", None),
                    "sentiment_score": getattr(item, "sentiment_score", None),
                    "action": getattr(item, "action", None),
                }
        return result
    except Exception as exc:
        logger.debug("[KLine] 加载历史分析注释失败 %s: %s", stock_code, exc)
        return {}


def _get_stock_name(stock_code: str) -> Optional[str]:
    try:
        from data_provider.base import DataFetcherManager
        mgr = DataFetcherManager()
        return mgr.get_stock_name(stock_code)
    except Exception:
        return None


# ────────────────────────────────────────────────────────────────────────────
# GET /api/v1/analysis/kline/{stock_code}
# ────────────────────────────────────────────────────────────────────────────

@router.get(
    "/kline/{stock_code}",
    response_model=MultiPeriodKLineResponse,
    summary="获取个股多周期 K 线数据",
    description=(
        "返回指定股票的多周期 K 线数据（日/周/月/分钟），每个周期包含 OHLCV、"
        "MACD/RSI/MA 技术指标以及对应历史 AI 分析分值节点。"
    ),
    tags=["KLine"],
)
def get_multi_period_kline(
    stock_code: str = Path(..., description="股票代码，如 600519 / HK00700 / AAPL"),
    periods: str = Query(
        "day,week",
        description="周期列表（逗号分隔）：day/week/month/60min/30min/15min/5min",
    ),
    with_annotations: bool = Query(True, description="是否注入历史 AI 分析分值节点"),
) -> MultiPeriodKLineResponse:
    from data_provider.base import canonical_stock_code
    code = canonical_stock_code(stock_code)

    requested_periods = [p.strip() for p in periods.split(",") if p.strip() in _PERIOD_LABELS]
    if not requested_periods:
        requested_periods = ["day"]

    # 加载历史分析注释
    report_map: Dict[str, Dict] = {}
    if with_annotations:
        cache_key = f"annotations:{code}"
        cached = _cache_get(cache_key)
        if cached is None:
            report_map = _load_report_annotations(code)
            _cache_set(cache_key, report_map)
        else:
            report_map = cached

    period_results: List[KLinePeriodData] = []
    latest_price: Optional[float] = None
    latest_change_pct: Optional[float] = None

    for period in requested_periods:
        cache_key = f"kline:{code}:{period}"
        cached_df = _cache_get(cache_key)

        if cached_df is not None:
            df = cached_df
            source = "cache"
        else:
            days = _PERIOD_DAYS.get(period, 365)
            if period in ("day",):
                df, source = _fetch_daily_bars(code, days)
            elif period in ("week", "month"):
                df, source = _fetch_week_month_bars(code, period, days)
            else:
                df, source = _fetch_minute_bars(code, period, days)

            if df is not None and not df.empty:
                df = _enrich_df_with_indicators(df)
                _cache_set(cache_key, df)

        if df is None or df.empty:
            period_results.append(KLinePeriodData(
                period=period,
                period_label=_PERIOD_LABELS.get(period, period),
                bars=[],
                error="数据获取失败",
                data_source=source,
                fetched_at=datetime.now().isoformat(),
            ))
            continue

        # 获取最新价格（从日线第一个周期）
        if latest_price is None and not df.empty:
            last_row = df.iloc[-1]
            latest_price = _safe_float(last_row.get("close"))
            latest_change_pct = _safe_float(last_row.get("pct_chg"))

        is_minute = period in _MINUTE_PERIODS
        bars = _df_to_bars(df, report_map if with_annotations else None, is_minute=is_minute)
        tech_score = _compute_technical_score(df)

        period_results.append(KLinePeriodData(
            period=period,
            period_label=_PERIOD_LABELS.get(period, period),
            bars=bars,
            technical_score=tech_score,
            data_source=source,
            fetched_at=datetime.now().isoformat(),
            is_partial=False,
        ))

    # 最新 AI 分析摘要
    latest_report_id: Optional[int] = None
    latest_sentiment: Optional[int] = None
    latest_action: Optional[str] = None
    if report_map:
        sorted_dates = sorted(report_map.keys(), reverse=True)
        if sorted_dates:
            latest = report_map[sorted_dates[0]]
            latest_report_id = latest.get("id")
            latest_sentiment = latest.get("sentiment_score")
            latest_action = latest.get("action")

    stock_name = _get_stock_name(code)

    return MultiPeriodKLineResponse(
        stock_code=code,
        stock_name=stock_name,
        market=_detect_market(code),
        periods=period_results,
        latest_price=latest_price,
        latest_change_pct=latest_change_pct,
        latest_sentiment_score=latest_sentiment,
        latest_action=latest_action,
        latest_report_id=latest_report_id,
        generated_at=datetime.now().isoformat(),
    )


# ────────────────────────────────────────────────────────────────────────────
# GET /api/v1/realtime/quote/{stock_code}
# ────────────────────────────────────────────────────────────────────────────

@router.get(
    "/realtime/quote/{stock_code}",
    response_model=RealtimeQuote,
    summary="获取个股实时行情",
    description="获取单只股票的实时盘中行情快照，专为前端 10-15s 轮询优化，响应 < 500ms。",
    tags=["Realtime"],
)
def get_realtime_quote(
    stock_code: str = Path(..., description="股票代码"),
) -> RealtimeQuote:
    from data_provider.base import canonical_stock_code
    code = canonical_stock_code(stock_code)

    cache_key = f"realtime:{code}"
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    quote = _fetch_realtime_quote(code)
    _cache_set(cache_key, quote)
    return quote


@router.post(
    "/realtime/quotes",
    response_model=RealtimeQuoteResponse,
    summary="批量获取实时行情",
    description="批量获取多只股票实时行情，最多 20 只。",
    tags=["Realtime"],
)
def get_realtime_quotes_batch(
    stock_codes: List[str] = Body(..., description="股票代码列表（最多 20 只）"),
) -> RealtimeQuoteResponse:
    if not stock_codes:
        raise HTTPException(status_code=400, detail="stock_codes 不能为空")
    if len(stock_codes) > 20:
        raise HTTPException(status_code=400, detail="批量查询最多支持 20 只股票")

    from data_provider.base import canonical_stock_code
    import concurrent.futures
    
    codes = [canonical_stock_code(c) for c in stock_codes]

    items = []
    missing_codes = []
    
    for code in codes:
        cache_key = f"realtime:{code}"
        cached = _cache_get(cache_key)
        if cached is not None:
            items.append(cached)
        else:
            missing_codes.append(code)
            
    if missing_codes:
        def fetch_and_cache(code):
            try:
                quote = _fetch_realtime_quote(code)
                _cache_set(f"realtime:{code}", quote)
                return quote
            except Exception as e:
                logger.error(f"[Realtime] batch fetch error for {code}: {e}")
                return None
                
        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as executor:
            results = list(executor.map(fetch_and_cache, missing_codes))
            for res in results:
                if res:
                    items.append(res)

    return RealtimeQuoteResponse(
        items=items,
        total=len(items),
        fetched_at=datetime.now().isoformat(),
    )


def _run_with_timeout(func, timeout: float):
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as executor:
        future = executor.submit(func)
        try:
            return future.result(timeout=timeout)
        except concurrent.futures.TimeoutError:
            raise TimeoutError(f"Task timed out after {timeout} seconds")

def _fetch_realtime_quote(code: str) -> RealtimeQuote:
    """获取单只实时行情，使用 DataFetcherManager 统一接入"""
    updated_at = datetime.now().isoformat()
    market_phase, is_trading = _get_market_phase(code)
    
    try:
        from data_provider.base import DataFetcherManager
        mgr = DataFetcherManager()
        unified_quote = mgr.get_realtime_quote(code)
        
        if unified_quote:
            return RealtimeQuote(
                stock_code=code,
                stock_name=unified_quote.name,
                price=unified_quote.price,
                open=unified_quote.open_price,
                high=unified_quote.high,
                low=unified_quote.low,
                prev_close=unified_quote.pre_close,
                change=unified_quote.change_amount,
                change_pct=unified_quote.change_pct,
                volume=unified_quote.volume,
                amount=unified_quote.amount,
                market_phase=market_phase,
                is_trading=is_trading,
                updated_at=updated_at,
                data_source=unified_quote.source.value if hasattr(unified_quote.source, 'value') else str(unified_quote.source),
            )
    except Exception as exc:
        logger.warning("[Realtime] DataFetcherManager 获取行情失败 %s: %s", code, exc)

    # 所有数据源失败，返回空行情
    return RealtimeQuote(
        stock_code=code,
        price=None,
        market_phase=market_phase,
        is_trading=is_trading,
        updated_at=updated_at,
        data_source="unavailable",
    )


def _get_market_phase(code: str) -> Tuple[str, bool]:
    """简化版市场阶段判断，强制使用上海时区避免服务器时区差异导致误判。"""
    try:
        from src.market_phase_summary import extract_market_phase_summary
        summary = extract_market_phase_summary(code)
        if summary:
            phase = getattr(summary, "phase", "unknown")
            is_trading = phase == "intraday"
            return str(phase), is_trading
    except Exception:
        pass

    # 使用上海时区 (Asia/Shanghai) 不依赖服务器本地时区
    if _SHANGHAI_TZ is not None:
        now = datetime.now(_SHANGHAI_TZ)
    else:
        # 备用：无法导入时区库时使用本地时间并记录警告
        logger.warning("[KLine] 无法加载时区库(zoneinfo/pytz)，市场阶段判断将使用本地时间，请安装 zoneinfo 或 pytz")
        now = datetime.now()
    hour_min = now.hour * 60 + now.minute
    weekday = now.weekday()

    if weekday >= 5:  # 周末
        return "non_trading", False
    # A 股交易时间
    if 9 * 60 + 30 <= hour_min < 11 * 60 + 30:
        return "intraday", True
    if 13 * 60 <= hour_min < 15 * 60:
        return "intraday", True
    if 9 * 60 <= hour_min < 9 * 60 + 30:
        return "premarket", False
    return "postmarket", False


def _detect_market(code: str) -> str:
    """快速市场识别"""
    from data_provider.base import _market_tag
    try:
        return _market_tag(code)
    except Exception:
        return "cn"
