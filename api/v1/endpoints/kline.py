# -*- coding: utf-8 -*-
"""
===================================
多周期 K 线 & 实时行情接口
===================================

职责：
1. GET /api/v1/analysis/kline/{stock_code} - 多周期 K 线数据（含技术指标分值）
2. GET /api/v1/realtime/quote/{stock_code}  - 单只实时行情快照
3. POST /api/v1/realtime/quotes            - 批量实时行情（最多 100 只）

设计原则：
- 优先使用 akshare/efinance fallback 链（复用现有 DataFetcherManager）
- 日线数据内存 LRU 缓存（TTL 5分钟），分钟线 30s TTL
- 自动注入历史 AI 分析分值节点（从 DB 查询并对齐时间轴）
- 技术指标在后端计算（MACD/RSI/MA），减少前端计算压力
"""

import logging
import math
import re
import time
from datetime import datetime, timedelta
from threading import Event, RLock, Thread
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
from fastapi import APIRouter, Body, HTTPException, Path, Query
from starlette.concurrency import run_in_threadpool

from api.v1.schemas.kline import (
    ChipDistributionInfo,
    ChipPricePoint,
    KLineBar,
    KLinePeriodData,
    MultiPeriodKLineResponse,
    RealtimeQuote,
    RealtimeQuoteResponse,
    TechnicalScore,
)
from src.services.daily_bar_store import (
    is_daily_stale,
    load_local_daily_rows,
    merge_daily_rows,
    parse_daily_date,
)
from src.services.stock_market_data_service import realtime_bar_from_quote, realtime_bar_patch
from src.utils.indicators import macd, wilder_rsi

logger = logging.getLogger(__name__)
router = APIRouter()

# ────────────────────────────────────────────────────────────────────────────
# 缓存层
# ────────────────────────────────────────────────────────────────────────────

_kline_cache: Dict[str, Tuple[float, Any]] = {}
_kline_cache_lock = RLock()

_DAILY_CACHE_TTL = 300.0       # 日/周/月线 5 分钟
_MINUTE_CACHE_TTL = 30.0       # 分钟线 30 秒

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

# 日线全量历史上限：stock_daily 已覆盖 2021 至今（单只约 1200+ 行），
# 给一个足够大的上限让 _load_local_daily_bars 不做截断，返回该标的完整历史。
_DAY_FULL_HISTORY_LIMIT = 100_000


def _get_cache_ttl(period: str) -> float:
    return _MINUTE_CACHE_TTL if period in _MINUTE_PERIODS else _DAILY_CACHE_TTL


def _get_cache_ttl_for_key(key: str) -> float:
    """根据 key 前缀或 period 段确定 TTL。
    - chip:XXX           → 600 秒（10分钟）
    - kline:CODE:period  → 由 period 决定
    """
    if key.startswith("chip:"):
        return 600.0
    parts = key.split(":")
    period = parts[2] if len(parts) >= 3 else "day"
    return _get_cache_ttl(period)


# 已知与标准前复权口径存在系统性偏差的数据源。2026-09-17 实测：以新浪前复权为参照，
# 新浪/证券宝/Yahoo 三家逐点吻合（差异 ≤0.06 元），而腾讯源在 0.2%~0.9% 区间上系统性
# 偏离（详见 docs/TODO.md）。这里**只做如实标注，不改变取数结果**——目的是避免使用者把
# 两种口径的历史序列放在一起对比（例如纵向比涨跌幅、跑回测）。
_DEVIATING_ADJUSTMENT_SOURCES = {
    "TencentFetcher": (
        "该数据源的前复权与标准口径（新浪/证券宝/Yahoo 互相吻合）存在 ≤0.87% 的"
        "系统性偏差，跨源对比历史序列时请注意"
    ),
}


def _adjustment_note(source: Optional[str]) -> Optional[str]:
    """返回该数据源的复权口径提示；无已知偏差时返回 None。"""
    return _DEVIATING_ADJUSTMENT_SOURCES.get(source or "")


def _cache_get(key: str) -> Optional[Any]:
    with _kline_cache_lock:
        entry = _kline_cache.get(key)
        if entry is None:
            return None
        ts, data = entry
        if time.time() - ts > _get_cache_ttl_for_key(key):
            del _kline_cache[key]
            return None
        return data


def _cache_set(key: str, data: Any) -> None:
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

def _calc_macd(close: pd.Series) -> Tuple[pd.Series, pd.Series, pd.Series]:
    """标准 MACD(12,26,9)：DIF / DEA / HIST，口径见 src.utils.indicators.macd"""
    dif, dea, hist = macd(close)
    return dif.round(4), dea.round(4), hist.round(4)


def _calc_rsi(close: pd.Series, period: int = 14) -> pd.Series:
    return wilder_rsi(close, period).round(2)


def _calc_kdj(
    high: pd.Series,
    low: pd.Series,
    close: pd.Series,
    n: int = 9,
    k_smooth: int = 3,
    d_smooth: int = 3,
) -> Tuple[pd.Series, pd.Series, pd.Series]:
    """标准 KDJ(9,3,3)：RSV → K(SMA) → D(SMA) → J = 3K - 2D"""
    low_n = low.rolling(n, min_periods=1).min()
    high_n = high.rolling(n, min_periods=1).max()
    rng = (high_n - low_n).replace(0, float("nan"))
    rsv = ((close - low_n) / rng * 100).fillna(50.0)
    k = rsv.ewm(alpha=1 / k_smooth, adjust=False).mean()
    d = k.ewm(alpha=1 / d_smooth, adjust=False).mean()
    j = 3 * k - 2 * d
    return k.round(2), d.round(2), j.round(2)


def _enrich_df_with_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """为标准 K 线 DataFrame 补充 MACD / RSI / KDJ / MA 指标列"""
    if df.empty or "close" not in df.columns or "high" not in df.columns or "low" not in df.columns:
        return df
    df = df.copy()
    close = df["close"].astype(float)
    df["macd"], df["macd_signal"], df["macd_hist"] = _calc_macd(close)
    df["rsi"] = _calc_rsi(close)
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    df["kdj_k"], df["kdj_d"], df["kdj_j"] = _calc_kdj(high, low, close)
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

    close = _safe_float(last.get("close"))
    ma5 = _safe_float(last.get("ma5"))
    ma10 = _safe_float(last.get("ma10"))
    ma20 = _safe_float(last.get("ma20"))
    macd_v = _safe_float(last.get("macd"))
    macd_sig = _safe_float(last.get("macd_signal"))
    rsi_v = _safe_float(last.get("rsi"))
    kdj_k_v = _safe_float(last.get("kdj_k"))
    kdj_d_v = _safe_float(last.get("kdj_d"))
    kdj_j_v = _safe_float(last.get("kdj_j"))

    # MA 排列
    ma_alignment = "mixed"
    if close and ma5 and ma10 and ma20:
        if close > ma5 > ma10 > ma20:
            ma_alignment = "bullish"
        elif close < ma5 < ma10 < ma20:
            ma_alignment = "bearish"

    # MACD 状态（DIF 与 DEA 的相对位置 = 金叉/死叉；此处无价格序列，无法判定真正背离，
    # 原实现将 "DIF>DEA 且 DIF>0" 误标为 bullish_diverge、对称误标 bearish_diverge，
    # 与前端 golden_cross/death_cross 口径不一致，已纠正）
    macd_status = "neutral"
    if macd_v is not None and macd_sig is not None:
        if macd_v > macd_sig:
            macd_status = "golden_cross"
        elif macd_v < macd_sig:
            macd_status = "death_cross"

    # RSI 状态（rsi_v 可能因数据量不足/NaN 为 None，须显式判空避免比较崩溃）
    rsi_status = "neutral"
    if rsi_v is not None:
        if rsi_v >= 64.04:  # RSI 迁移阈值：由 SMA 口径分位数等值映射而来
            rsi_status = "overbought"
        elif rsi_v <= 36.58:  # RSI 迁移阈值：由 SMA 口径分位数等值映射而来
            rsi_status = "oversold"
        elif rsi_v >= 52.92:  # RSI 迁移阈值：由 SMA 口径分位数等值映射而来
            rsi_status = "bullish"
        elif rsi_v <= 46.38:  # RSI 迁移阈值：由 SMA 口径分位数等值映射而来
            rsi_status = "bearish"

    # KDJ 状态（K/D 相对位置 = 金叉/死叉；K/D 高低位 = 超买/超卖）
    kdj_status = "neutral"
    if kdj_k_v is not None and kdj_d_v is not None:
        if kdj_k_v > kdj_d_v:
            kdj_status = "golden_cross"
        elif kdj_k_v < kdj_d_v:
            kdj_status = "death_cross"
        if kdj_j_v is not None:
            if kdj_j_v >= 100 or kdj_k_v >= 80:
                kdj_status = "overbought"
            elif kdj_j_v <= 0 or kdj_k_v <= 20:
                kdj_status = "oversold"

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
    if kdj_status == "golden_cross":
        momentum_score += 5
    elif kdj_status == "death_cross":
        momentum_score -= 5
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
        kdj_status=kdj_status,
    )


# ────────────────────────────────────────────────────────────────────────────
# 数据获取辅助函数
# ────────────────────────────────────────────────────────────────────────────

def _safe_float(val: Any) -> Optional[float]:
    try:
        v = float(val)
        return None if math.isnan(v) or math.isinf(v) else v
    except (ValueError, TypeError):  # 审计 H3 第三批：float() 仅抛这两类，收窄异常类型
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

    性能说明：按列 tolist() 后按索引取值，替代 df.iterrows()（逐行构造 Series），
    分钟线/长周期数据量较大时序列化耗时显著降低（多周期请求场景收益明显）。
    """
    if df is None or df.empty or "date" not in df.columns:
        return []

    cols: Dict[str, List[Any]] = {name: df[name].tolist() for name in df.columns}
    n = len(df)

    def _col(name: str, i: int) -> Any:
        values = cols.get(name)
        return None if values is None else values[i]

    bars = []
    for i in range(n):
        date_val = _col("date", i)
        # 跳过空/NaN/NaT 日期行，避免将 'nan' 字符串注入前端 K 线
        if date_val is None or pd.isna(date_val):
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
            open=_safe_float(_col("open", i)),
            high=_safe_float(_col("high", i)),
            low=_safe_float(_col("low", i)),
            close=_safe_float(_col("close", i)),
            volume=_safe_float(_col("volume", i)),
            amount=_safe_float(_col("amount", i)),
            pct_chg=_safe_float(_col("pct_chg", i)),
            ma5=_safe_float(_col("ma5", i)),
            ma10=_safe_float(_col("ma10", i)),
            ma20=_safe_float(_col("ma20", i)),
            macd=_safe_float(_col("macd", i)),
            macd_signal=_safe_float(_col("macd_signal", i)),
            macd_hist=_safe_float(_col("macd_hist", i)),
            rsi=_safe_float(_col("rsi", i)),
            kdj_k=_safe_float(_col("kdj_k", i)),
            kdj_d=_safe_float(_col("kdj_d", i)),
            kdj_j=_safe_float(_col("kdj_j", i)),
            volume_ratio=_safe_float(_col("volume_ratio", i)),
            sentiment_score=report_info.get("sentiment_score"),
            action=report_info.get("action"),
            report_id=report_info.get("id"),
        ))
    return bars


_LOOKBACK_MULTIPLIER = 1.6
_FAST_REFRESHING_LOCK = RLock()
_FAST_REFRESHING: set[str] = set()


def _load_local_daily_bars(stock_code: str, limit: int = 240) -> Optional[pd.DataFrame]:
    """Load already-persisted daily bars for instant first paint."""
    rows = load_local_daily_rows(stock_code, max(20, limit))
    if not rows:
        return None
    try:
        frame = pd.DataFrame(rows)
        frame["date"] = pd.to_datetime(frame["date"])
        return frame.sort_values("date").reset_index(drop=True)
    except Exception as exc:  # noqa: BLE001
        logger.debug("[KLine] local fast cache missed %s: %s", stock_code, exc)
        return None


def _merge_recent_daily_bars(code: str, local_df: pd.DataFrame, days: int) -> Tuple[pd.DataFrame, bool]:
    """本地全量日线若停更，则与上游近端日线合并，返回 (合并后数据, 是否合并)。

    只补「本地最后一天之后」的近端数据，保留本地更长的历史，不用上游短周期数据覆盖。
    上游取数失败时原样返回本地数据，不影响接口可用性。
    """
    if local_df is None or local_df.empty or "date" not in local_df.columns:
        return local_df, False
    last_date = parse_daily_date(local_df.iloc[-1]["date"])
    if last_date is None or not is_daily_stale(last_date):
        return local_df, False

    fresh_df = _cache_get(f"kline:{code}:day")
    if fresh_df is None or fresh_df.empty:
        try:
            fresh_df, _ = _fetch_bars_single_flight(code, "day", max(days, _PERIOD_DAYS["day"]))
        except Exception as exc:  # noqa: BLE001 - 补拉失败时保持本地数据可用
            logger.debug("[KLine] full history tail refresh failed %s: %s", code, exc)
            return local_df, False
    if fresh_df is None or fresh_df.empty or "date" not in fresh_df.columns:
        return local_df, False
    fresh_last = parse_daily_date(fresh_df.iloc[-1]["date"])
    if fresh_last is None or fresh_last <= last_date:
        return local_df, False

    merged = pd.DataFrame(merge_daily_rows(local_df.to_dict("records"), fresh_df.to_dict("records")))
    merged["date"] = pd.to_datetime(merged["date"])
    merged = merged.sort_values("date").reset_index(drop=True)
    logger.info(
        "[KLine] full history refreshed tail %s: %s -> %s",
        code, last_date, fresh_last,
    )
    return merged, True


def _schedule_fast_daily_refresh(stock_code: str, days: int) -> None:
    with _FAST_REFRESHING_LOCK:
        if stock_code in _FAST_REFRESHING:
            return
        _FAST_REFRESHING.add(stock_code)

    def refresh() -> None:
        try:
            frame, source = _fetch_daily_bars(stock_code, days)
            if frame is not None and not frame.empty:
                _cache_set(f"kline:{stock_code}:day", _enrich_df_with_indicators(frame))
                logger.info("[KLine] fast cache refreshed %s via %s", stock_code, source)
        finally:
            with _FAST_REFRESHING_LOCK:
                _FAST_REFRESHING.discard(stock_code)

    Thread(
        target=refresh,
        daemon=True,
        name=f"kline-fast-refresh-{stock_code}",
    ).start()


_MINUTE_COLUMN_MAP: Dict[str, str] = {
    "日期": "date", "时间": "date",
    "开盘": "open", "最高": "high", "最低": "low", "收盘": "close",
    "成交量": "volume", "成交额": "amount", "涨跌幅": "pct_chg",
}


def _normalize_minute_df(df: pd.DataFrame, days: int) -> pd.DataFrame:
    """efinance / akshare 的中文列名统一成标准列，并按 days 截断。"""
    df = df.rename(columns=_MINUTE_COLUMN_MAP)
    if "date" in df.columns:
        df["date"] = pd.to_datetime(df["date"])
        cutoff = datetime.now() - timedelta(days=days)
        df = df[df["date"] >= cutoff]
    return df


# A 股主要指数 → akshare 指数日线 symbol。
# 只收录本系统首页盯盘需要的宽基与板块指数，避免把任意带前缀代码当指数。
_CN_INDEX_SYMBOLS: Dict[str, str] = {
    "SH000001": "sh000001",  # 上证指数
    "SH000016": "sh000016",  # 上证50
    "SH000300": "sh000300",  # 沪深300
    "SH000688": "sh000688",  # 科创50
    "SH000905": "sh000905",  # 中证500
    "SZ399001": "sz399001",  # 深证成指
    "SZ399005": "sz399005",  # 中小100
    "SZ399006": "sz399006",  # 创业板指
}

_CN_INDEX_NAMES: Dict[str, str] = {
    "SH000001": "上证指数",
    "SH000016": "上证50",
    "SH000300": "沪深300",
    "SH000688": "科创50",
    "SH000905": "中证500",
    "SZ399001": "深证成指",
    "SZ399005": "中小100",
    "SZ399006": "创业板指",
}


def _cn_index_key(stock_code: str) -> Optional[str]:
    """把带交易所标识的指数代码归一成 `SH000001` 形式；非指数返回 None。

    裸 6 位数字一律按个股处理（例如 000001 是平安银行，而不是上证指数），
    只有显式带 SH/SS/SZ 前缀或 .SH/.SZ 后缀时才判定为指数。
    """
    raw = (stock_code or "").strip().upper()
    prefixed = re.match(r"^(SH|SS|SZ)(\d{6})$", raw)
    suffixed = re.match(r"^(\d{6})\.(SH|SS|SZ)$", raw)
    if prefixed:
        market, digits = prefixed.groups()
    elif suffixed:
        digits, market = suffixed.groups()
    else:
        return None
    code = ("SH" if market in ("SH", "SS") else "SZ") + digits
    return code if code in _CN_INDEX_SYMBOLS else None


def _cn_index_symbol(stock_code: str) -> Optional[str]:
    """指数代码 → akshare 指数 symbol；非指数返回 None。"""
    key = _cn_index_key(stock_code)
    return _CN_INDEX_SYMBOLS.get(key) if key else None


def _cn_index_name(stock_code: str) -> Optional[str]:
    """指数代码 → 指数中文名；非指数返回 None。"""
    key = _cn_index_key(stock_code)
    return _CN_INDEX_NAMES.get(key) if key else None


def _fetch_index_daily_bars(symbol: str, days: int) -> Tuple[Optional[pd.DataFrame], str]:
    """通过 akshare 指数日线通道获取 A 股指数行情（新浪源，指数不复权）。

    与个股不同，指数没有复权概念；该接口也不返回成交额，这里补齐 amount=0，
    保证周/月线 resample 与 `_df_to_bars` 的列契约一致。返回 None 时
    由上层按「数据获取失败」处理，不阻塞个股链路。
    """
    try:
        from data_provider.akshare_fetcher import fetch_index_daily_sina

        frame = fetch_index_daily_sina(symbol)
    except Exception as exc:  # noqa: BLE001 - 指数源失败交由上层降级
        logger.warning("[KLine] 获取指数日线失败 %s: %s", symbol, exc)
        return None, "error"
    if frame is None or frame.empty or "close" not in frame.columns:
        return None, "error"

    frame = frame.copy()
    frame["date"] = pd.to_datetime(frame["date"])
    cutoff = datetime.now() - timedelta(days=int(days * _LOOKBACK_MULTIPLIER))
    frame = frame[frame["date"] >= cutoff]
    for col in ("open", "high", "low", "close", "volume"):
        if col in frame.columns:
            frame[col] = pd.to_numeric(frame[col], errors="coerce")
    if "amount" not in frame.columns:
        frame["amount"] = 0.0
    frame = frame.dropna(subset=["open", "high", "low", "close"]).sort_values("date")
    if frame.empty:
        return None, "error"
    frame = frame.reset_index(drop=True)
    # 指数通道不返回涨跌幅，按收盘价补齐，保持与个股 bar 的字段契约一致
    frame["pct_chg"] = (frame["close"].pct_change() * 100).round(2)
    return frame, "akshare_index"


def _fetch_daily_bars(stock_code: str, days: int) -> Tuple[Optional[pd.DataFrame], str]:
    """通过 DataFetcherManager 获取日线数据，返回 (DataFrame, source_name)
    增加重试机制应对偶发网络抖动
    """
    index_symbol = _cn_index_symbol(stock_code)
    if index_symbol:
        return _fetch_index_daily_bars(index_symbol, days)

    for attempt in range(3):
        try:
            # 全局核查 2026-12-01 P4：原每请求（含每次重试）构造 DataFetcherManager，
            # 实测 ~69ms/次纯 CPU；换用进程级复用池（与 trend_forecast/dividend
            # 服务同款），重试共用同一实例。
            from data_provider.base import acquire_data_manager, release_data_manager
            manager = acquire_data_manager()
            try:
                end_date = datetime.now().strftime("%Y-%m-%d")
                start_dt = datetime.now() - timedelta(days=int(days * _LOOKBACK_MULTIPLIER))
                start_date = start_dt.strftime("%Y-%m-%d")
                result = manager.get_daily_data(stock_code, start_date=start_date, end_date=end_date)
            finally:
                release_data_manager(manager)
            if isinstance(result, tuple):
                df, src = result
                source = src if src else getattr(manager, "_last_successful_fetcher", "unknown") or "unknown"
            else:
                df = result
                source = getattr(manager, "_last_successful_fetcher", "unknown") or "unknown"
            return df, source
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
            if attempt < 2:
                time.sleep(0.5)
                continue
            logger.warning("[KLine] 获取日线失败 %s (重试 %d 次): %s", stock_code, attempt, exc)
            return None, "error"
    return None, "error"


def _fetch_minute_bars(stock_code: str, period: str, days: int) -> Tuple[Optional[pd.DataFrame], str]:
    """获取分钟线数据（腾讯极速通道优先，efinance / akshare 依次 Fallback）"""
    from data_provider.base import normalize_stock_code
    clean_code = normalize_stock_code(stock_code)

    # 0. 腾讯分钟线通道优先（1min 分时约 30-50ms，5/15/30/60min 通常低于 1s）
    if period in _MINUTE_PERIODS:
        try:
            df, tsrc = _fetch_tencent_minute_bars(clean_code, period)
            if df is not None and not df.empty:
                return df, tsrc
        except Exception as ten_err:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
            logger.debug("[KLine] 腾讯 1min 分时极速通道未命中 %s: %s", clean_code, ten_err)

    # 1. 尝试使用 efinance 获取分钟 K 线
    try:
        import efinance as ef
        ef_period_map = {"60min": 60, "30min": 30, "15min": 15, "5min": 5, "1min": 1}
        klt = ef_period_map.get(period, 60)
        beg_date = (datetime.now() - timedelta(days=days)).strftime("%Y%m%d")

        df = _run_with_timeout(
            lambda: ef.stock.get_quote_history(
                stock_codes=clean_code,
                beg=beg_date,
                klt=klt,
                fqt=1  # 前复权
            ),
            timeout=5.0
        )
        if df is not None and not df.empty:
            return _normalize_minute_df(df, days), "efinance"
    except Exception as ef_err:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
        logger.debug("[KLine] efinance 获取分钟线失败 %s %s, 尝试 akshare: %s", clean_code, period, ef_err)

    # 2. 失败后 fallback 备用通道 akshare
    try:
        import akshare as ak
        period_map = {"60min": "60", "30min": "30", "15min": "15", "5min": "5", "1min": "1"}
        ak_period = period_map.get(period, "60")

        df = ak.stock_zh_a_hist_min_em(
            symbol=clean_code,
            period=ak_period,
            adjust="qfq",
        )
        if df is not None and not df.empty:
            return _normalize_minute_df(df, days), "akshare"
    except Exception as ak_err:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
        logger.warning("[KLine] akshare 获取分钟线失败 %s %s: %s", clean_code, period, ak_err, exc_info=True)

    return None, "error"


def _fetch_tencent_minute_bars(stock_code: str, period: str) -> Tuple[Optional[pd.DataFrame], str]:
    """腾讯分钟线通道：1min 分时（minute/query）+ 5/15/30/60min K线（mkline）。

    东财历史K线接口（push2his.eastmoney.com）对部分服务器 IP 存在风控断连，
    腾讯接口（web.ifzq.gtimg.cn / ifzq.gtimg.cn）作为分钟线兜底数据源。
    """
    import requests

    from data_provider.base import is_bse_code

    # A 股代码 → 腾讯 symbol 前缀（北交所先判定：92x 若按首位 9 会被误判为沪市）
    if is_bse_code(stock_code):
        symbol = "bj" + stock_code
    elif stock_code.startswith(("6", "9")):
        symbol = "sh" + stock_code
    elif stock_code.startswith(("0", "2", "3")):
        symbol = "sz" + stock_code
    elif stock_code.startswith(("4", "8")):
        symbol = "bj" + stock_code
    else:
        return None, "error"

    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"}

    if period == "1min":
        # 分时：逐分钟 price / 累计成交量 / 累计成交额。
        # 坑：`web.ifzq.gtimg.cn` 在部分机房被腾讯 WAF 拦截（返回 501 HTML 而非 JSON），
        # 裸域 `ifzq.gtimg.cn` 仍可用。先试裸域，再回退带 web 的域名；两者都拿到非 JSON
        # 时按失败处理，交给上层换源，避免整条分钟线链路被单点卡死。
        node = None
        for host in ("ifzq.gtimg.cn", "web.ifzq.gtimg.cn"):
            try:
                response = requests.get(
                    f"https://{host}/appstock/app/minute/query?code={symbol}",
                    timeout=8.0,
                    headers=headers,
                )
                payload = response.json()
            except Exception as exc:  # noqa: BLE001 - 换源继续尝试
                logger.debug("[KLine] 腾讯分时通道失败 %s %s: %s", host, symbol, exc)
                continue
            candidate = payload.get("data", {}).get(symbol, {}).get("data")
            if candidate and candidate.get("data"):
                node = candidate
                break
        if not node or not node.get("data"):
            return None, "error"
        day = str(node.get("date", "")).strip()
        rows = []
        prev_vol = 0.0
        for line in node["data"]:
            parts = str(line).split()
            if len(parts) < 3:
                continue
            hm, price, vol = parts[0], float(parts[1]), float(parts[2])
            # 腾讯返回累计成交量，差分得到单分钟量（首行即当日首分钟）
            minute_vol = max(0.0, vol - prev_vol) if prev_vol > 0 else vol
            prev_vol = vol
            if day and len(hm) == 4:
                ts = pd.Timestamp(f"{day[:4]}-{day[4:6]}-{day[6:]} {hm[:2]}:{hm[2:]}")
            else:
                ts = pd.Timestamp.now().normalize() + pd.Timedelta(hours=int(hm[:2]), minutes=int(hm[2:]))
            rows.append({
                "date": ts, "open": price, "high": price,
                "low": price, "close": price, "volume": minute_vol,
                "amount": minute_vol * price,
            })
        if not rows:
            return None, "error"
        df = pd.DataFrame(rows)
        return df, "tencent_minute"
    else:
        # 5/15/30/60 分钟 K 线
        tencent_period = {"5min": "m5", "15min": "m15", "30min": "m30", "60min": "m60"}.get(period)
        if not tencent_period:
            return None, "error"
        url = f"https://ifzq.gtimg.cn/appstock/app/kline/mkline?param={symbol},{tencent_period},,320"
        payload = requests.get(url, timeout=8.0, headers=headers).json()
        klines = payload.get("data", {}).get(symbol, {}).get(tencent_period)
        if not isinstance(klines, list) or not klines:
            return None, "error"
        rows = []
        for k in klines:
            if not isinstance(k, list) or len(k) < 6:
                continue
            # 腾讯顺序：时间, 开盘, 收盘, 最高, 最低, 成交量
            try:
                rows.append({
                    "date": pd.Timestamp(str(k[0])),
                    "open": float(k[1]), "close": float(k[2]),
                    "high": float(k[3]), "low": float(k[4]),
                    "volume": float(k[5]),
                    "amount": float(k[5]) * float(k[2]),
                })
            except (ValueError, TypeError):
                continue
        if not rows:
            return None, "error"
        df = pd.DataFrame(rows)
        return df, "tencent_mkline"


def _fetch_week_month_bars(stock_code: str, period: str, days: int) -> Tuple[Optional[pd.DataFrame], str]:
    """获取周/月线数据（从日线 resample）"""
    df, source = _fetch_daily_bars(stock_code, days)
    if df is None or df.empty:
        return None, source
    try:
        df["date"] = pd.to_datetime(df["date"])
        df = df.set_index("date")
        freq = "W-FRI" if period == "week" else "ME"
        ohlcv = df[["open", "high", "low", "close", "volume", "amount"]].resample(freq).agg({
            "open": "first",
            "high": "max",
            "low": "min",
            "close": "last",
            "volume": "sum",
            "amount": "sum",
        }).dropna(subset=["close"])

        # 重新计算周/月线级别的涨跌幅
        ohlcv["pct_chg"] = (ohlcv["close"].pct_change() * 100).round(2)
        # 第一根K线没有前一根的close，用 (close - open) / open 近似
        if not ohlcv.empty and pd.isna(ohlcv["pct_chg"].iloc[0]):
            first_open = ohlcv["open"].iloc[0]
            if first_open > 0:
                ohlcv.iloc[0, ohlcv.columns.get_loc("pct_chg")] = round((ohlcv["close"].iloc[0] - first_open) / first_open * 100, 2)
            else:
                ohlcv.iloc[0, ohlcv.columns.get_loc("pct_chg")] = 0.0

        ohlcv = ohlcv.reset_index()
        return ohlcv, source
    except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
        logger.warning("[KLine] 周月线 resample 失败 %s %s: %s", stock_code, period, exc, exc_info=True)
        return None, source


def _load_report_annotations(stock_code: str) -> Dict[str, Dict]:
    """从数据库加载该股票的历史 AI 分析记录，按日期索引"""
    try:
        from src.services.history_service import HistoryService
        from src.storage import DatabaseManager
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
    except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
        logger.debug("[KLine] 加载历史分析注释失败 %s: %s", stock_code, exc)
        return {}


def _get_stock_name(stock_code: str) -> Optional[str]:
    try:
        # 全局核查 2026-12-01 P4：换复用池（同 _fetch_daily_bars）
        from data_provider.base import acquire_data_manager, release_data_manager
        mgr = acquire_data_manager()
        try:
            return mgr.get_stock_name(stock_code)
        finally:
            release_data_manager(mgr)
    except Exception as exc:  # 审计 H3：补降级留痕  # noqa: BLE001
        logger.debug("[KLine] 获取股票名称失败 %s: %s", stock_code, exc)
        return None


def _estimate_chip_distribution(df: pd.DataFrame, bins: int = 60) -> Optional[List[Dict[str, float]]]:
    """基于日K线估算筹码分布直方图（价格→占比，通达信筹码峰样式）。

    复用 data_provider.base.estimate_cyq_distribution —— 东方财富 CYQCalculator 同款算法
    （150 桶 + 换手衰减 + 上下三角叠加 + 一字板矩形），与 chip 字段（avg_cost/获利比例/
    90/70 区间与集中度）完全同口径，避免直方图与筹码指标口径不一致。返回 [{price, ratio}]
    升序，ratio 归一化。无有效数据时返回 None（接口保持向后兼容）。
    """
    if df is None or df.empty or "low" not in df.columns or "high" not in df.columns:
        return None
    try:
        from data_provider.base import estimate_cyq_distribution as _est_cyq
        res = _est_cyq(
            df["open"].astype(float).tolist(),
            df["close"].astype(float).tolist(),
            df["high"].astype(float).tolist(),
            df["low"].astype(float).tolist(),
            df["volume"].astype(float).tolist(),
        )
    except Exception as exc:  # 审计 H3：补降级留痕  # noqa: BLE001
        logger.debug("[KLine] 筹码分布估算失败: %s", exc)
        return None
    if res is None:
        return None
    yrange, xdata, total = res
    if total <= 0:
        return None
    return [
        {
            "price": round(float(yrange[i]), 2),
            "ratio": round(float(xdata[i]) / total, 4),
        }
        for i in range(len(yrange))
        if xdata[i] > 0
    ]


def _fetch_chip_data(stock_code: str) -> Optional[ChipDistributionInfo]:
    """并发获取筹码分布数据（带 10 分钟缓存与 10 秒超时，防主接口阻塞）。

    注意：akshare 筹码源常失败（RemoteDisconnected），走本地 K 线估算兜底需约 7s，
    0.8s 的历史超时会让 K 线接口永远丢弃 chip，前端筹码峰始终不显示（2026-10-02 实测修复）。
    K 线 full 链路属后台增强，不阻塞首屏渲染；首次慢、缓存 10 分钟内秒回。
    """
    cache_key = f"chip:{stock_code}"
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached

    def _do_fetch():
        try:
            from data_provider.base import DataFetcherManager
            mgr = DataFetcherManager()
            chip = mgr.get_chip_distribution(stock_code)
            if chip is None:
                return None
            return ChipDistributionInfo(
                avg_cost=chip.avg_cost or None,
                profit_ratio=chip.profit_ratio or None,
                cost_90_low=chip.cost_90_low or None,
                cost_90_high=chip.cost_90_high or None,
                cost_70_low=chip.cost_70_low or None,
                cost_70_high=chip.cost_70_high or None,
                concentration_90=chip.concentration_90 or None,
                source=chip.source,
                date=chip.date or None,
                main_force_trend=chip.main_force_trend or None,
                main_force_desc=chip.main_force_desc or None,
                main_force_score=chip.main_force_score,
            )
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
            logger.debug("[KLine] 筹码数据获取失败 %s: %s", stock_code, exc)
            return None

    # 刻意不用 ThreadPoolExecutor：其 with 退出时 shutdown(wait=True) 会阻塞等待卡死的
    # 线程，使限时保护失效（_run_with_timeout 用 daemon 线程 + join 硬超时，超时即遗弃）。
    # 本接口是高频路径，历史上单个 AnyIO worker 被永久占用曾导致线程与内存持续累积
    # （见 2026-09-18 线上故障：进程 RSS 2.3G + swap 3.7G + 547 线程）。
    try:
        res = _run_with_timeout(_do_fetch, 10.0)
    except TimeoutError:
        logger.debug("[KLine] 筹码数据超时 %s", stock_code)
        res = None
    except BaseException as exc:  # noqa: BLE001 - 线程内异常不向外抛，只记日志
        logger.debug("[KLine] 筹码数据获取失败 %s: %s", stock_code, exc)
        res = None

    if res is not None:
        _cache_set(cache_key, res)
    return res


# ────────────────────────────────────────────────────────────────────────────
# GET /api/v1/analysis/kline/{stock_code}
# ────────────────────────────────────────────────────────────────────────────

# 同一 (code, period) 的缓存 miss 只允许一个请求打上游。
# 首屏会并发请求同一只票的 K 线（个股栏卡片、T+0 矩阵、K 线抽屉），
# 以前每次 miss 各打一次上游（3~20s），24 个线程槽位很快被占满，
# 势力图/资讯/诊断等面板请求只能排队，表现就是「中控台整体卡住、数据过期」。
_kline_inflight: Dict[str, Event] = {}
_kline_inflight_lock = RLock()
_KLINE_INFLIGHT_WAIT_SECONDS = 30.0


def _fetch_bars_single_flight(code: str, period: str, days: int, full_history: bool = False) -> Tuple[Optional[pd.DataFrame], str]:
    """拉取并缓存某个周期的 K 线；并发同 key 时只有一个请求真正打上游。"""
    cache_key = f"kline:{code}:{period}{'_full' if (full_history is True and period == 'day') else ''}"
    with _kline_inflight_lock:
        event = _kline_inflight.get(cache_key)
        is_leader = event is None
        if is_leader:
            event = Event()
            _kline_inflight[cache_key] = event

    if not is_leader:
        # 跟随者等领导者把结果写进缓存；超时还没等到就自己回一次缓存（通常为空）
        event.wait(timeout=_KLINE_INFLIGHT_WAIT_SECONDS)
        cached = _cache_get(cache_key)
        return cached, ("cache" if cached is not None else "error")

    try:
        if period == "day":
            df, source = _fetch_daily_bars(code, days)
        elif period in ("week", "month"):
            df, source = _fetch_week_month_bars(code, period, days)
        else:
            df, source = _fetch_minute_bars(code, period, days)
        if df is not None and not df.empty:
            df = _enrich_df_with_indicators(df)
            _cache_set(cache_key, df)
        return df, source
    finally:
        with _kline_inflight_lock:
            _kline_inflight.pop(cache_key, None)
        event.set()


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
    fast: bool = Query(False, description="快速模式：跳过实时行情、筹码与历史注释，优先首屏渲染"),
    full_history: bool = Query(
        False,
        description="日线返回本地 stock_daily 的完整历史（2021 至今），忽略 365 天上限与 180 根截断；仅 day 生效，走独立缓存键",
    ),
) -> MultiPeriodKLineResponse:
    from data_provider.base import canonical_stock_code
    code = canonical_stock_code(stock_code)
    # 指数没有复权、筹码、历史 AI 分析等个股语义，下面这些个股专属链路全部跳过
    is_index = _cn_index_symbol(code) is not None

    requested_periods = [p.strip() for p in periods.split(",") if p.strip() in _PERIOD_LABELS]
    if not requested_periods:
        requested_periods = ["day"]

    # 加载历史分析注释
    report_map: Dict[str, Dict] = {}
    if with_annotations and not fast and not is_index:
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
    recommended_entry_price: Optional[float] = None
    best_target_price: Optional[float] = None
    day_df: Optional[pd.DataFrame] = None

    # 获取一次盘中实时行情（指数不走个股实时行情，避免把个股价格并进指数日线）
    rt_quote = None
    if not fast and not is_index:
        from src.services.kline_service import fetch_realtime_quote
        try:
            rt_quote = fetch_realtime_quote(code)
        except Exception as exc:  # 审计 H3：补降级留痕  # noqa: BLE001
            logger.debug("[KLine] 盘中实时行情获取失败 %s: %s", code, exc)
            rt_quote = None

    for period in requested_periods:
        # 日线全量历史走独立缓存键，避免与默认 365 天结果互相覆盖。
        # 用 `is True` 严格判断：直接调用端点函数时未传的 Query 参数会拿到
        # Query 对象本身（truthy），普通 bool() 会误判为开启全量。
        want_full_day = bool(full_history is True and period == "day" and not is_index)
        cache_key = f"kline:{code}:{period}{'_full' if want_full_day else ''}"
        cached_df = _cache_get(cache_key)
        df: Optional[pd.DataFrame] = None
        source = "cache"
        used_local_fast = False

        if cached_df is not None:
            df = cached_df
            source = "cache"
        else:
            days = _PERIOD_DAYS.get(period, 365)
            if want_full_day:
                # 全量历史：直接读本地 stock_daily（2021 至今），不限 365 天、不截断。
                # stock_daily 是当前最完整来源，无需再用 warehouse 回刷覆盖（避免把 5 年
                # 历史缩成 warehouse 的 1.5 年）；stock_daily 缺失该标的时再回退仓库通道。
                df = _load_local_daily_bars(code, _DAY_FULL_HISTORY_LIMIT)
                source = "local_sqlite_full" if df is not None and not df.empty else "error"
                if df is not None and not df.empty:
                    # stock_daily 由分析任务落库，个股可能停更数日；全量历史路径若只读本地
                    # 会让 K 线日期停在停更日（预测台账图“日期停在上月”的根因）。
                    # 这里仅在本地明显落后时补拉上游近端日线，保留本地更长的历史。
                    df, merged_tail = _merge_recent_daily_bars(code, df, days)
                    if merged_tail:
                        source = "local_sqlite_full+remote_tail"
                    df = _enrich_df_with_indicators(df)
                    _cache_set(cache_key, df)
            # 指数不走个股日线落库表（stock_daily 里没有指数序列），直接打指数通道
            elif fast and period == "day" and _cn_index_symbol(code) is None:
                df = _load_local_daily_bars(code, max(240, days))
                source = "local_sqlite" if df is not None and not df.empty else "error"
                if df is not None and not df.empty:
                    used_local_fast = True
                    df = _enrich_df_with_indicators(df)
                    _schedule_fast_daily_refresh(code, days)
            if df is None or df.empty:
                # 并发同 key 只让一个请求打上游，避免首屏 K 线风暴占满线程池
                df, source = _fetch_bars_single_flight(code, period, days, full_history=want_full_day)

        if df is None or df.empty:
            period_results.append(KLinePeriodData(
                period=period,
                period_label=_PERIOD_LABELS.get(period, period),
                bars=[],
                error="数据获取失败",
                data_source=source,
                adjustment_note=_adjustment_note(source),
                fetched_at=datetime.now().isoformat(),
            ))
            continue

        # 获取最新价格（从日线第一个周期）
        if latest_price is None and not df.empty:
            last_row = df.iloc[-1]
            latest_price = _safe_float(last_row.get("close"))
            latest_change_pct = _safe_float(last_row.get("pct_chg"))

        # 合并实时行情到当天的 K 线（仅日线，且只覆盖当日那一根）
        if period == 'day' and rt_quote is not None and not df.empty:
            rt_bar = realtime_bar_from_quote(rt_quote)
            if rt_bar is not None and parse_daily_date(df.iloc[-1]['date']) == rt_bar['date']:
                patch = realtime_bar_patch(
                    rt_bar,
                    previous_high=df.iloc[-1]['high'],
                    previous_low=df.iloc[-1]['low'],
                )
                for column, value in patch.items():
                    df.at[df.index[-1], column] = value
                # 重新计算指标
                df = _enrich_df_with_indicators(df)

        is_minute = period in _MINUTE_PERIODS
        # 全量历史不截断；其余快速模式仍按原上限裁剪，保持首屏载荷稳定
        if fast and len(df) > 0 and not want_full_day:
            df = df.tail(240 if is_minute else 180).copy()
        bars = _df_to_bars(df, report_map if with_annotations else None, is_minute=is_minute)
        tech_score = _compute_technical_score(df)
        
        if period == 'day' and tech_score and latest_price:
            # 简单计算建议入场点：MA10或支撑位
            try:
                ma10 = df.iloc[-1]['ma10']
                ma20 = df.iloc[-1]['ma20']
                if not pd.isna(ma10):
                    recommended_entry_price = round(float(ma10) * 0.99, 2)
                if not pd.isna(ma20):
                    best_target_price = round(float(ma20) * 1.01, 2)
            except Exception as exc:  # 审计 H3：补降级留痕  # noqa: BLE001
                logger.debug("[KLine] 建议入场点/目标价计算失败 %s: %s", code, exc)

        period_results.append(KLinePeriodData(
            period=period,
            period_label=_PERIOD_LABELS.get(period, period),
            bars=bars,
            technical_score=tech_score,
            data_source=source,
            adjustment_note=_adjustment_note(source),
            fetched_at=datetime.now().isoformat(),
            is_partial=used_local_fast,
        ))
        # 保留完整日线供筹码分布直方图估算（fast 模式裁剪后不参与，chip 本身也只走 full 链路）
        if period == "day" and df is not None and not df.empty:
            day_df = df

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

    stock_name = _cn_index_name(code) if is_index else (None if fast else _get_stock_name(code))

    # 获取筹码分布（仅 A 股个股，并发不阻塞，超时 4s 自动跳过）
    chip_info: Optional[ChipDistributionInfo] = None
    market_str = _detect_market(code)
    if market_str == 'cn' and not fast and not is_index:
        chip_info = _fetch_chip_data(code)
        # 基于完整日K线估算筹码分布直方图（价格→占比），供前端 K 线图右侧叠加筹码峰
        if chip_info is not None and day_df is not None:
            try:
                dist = _estimate_chip_distribution(day_df)
                if dist:
                    chip_info.distribution = [ChipPricePoint(**p) for p in dist]
            except Exception as exc:  # 审计 H3：补降级留痕  # noqa: BLE001
                logger.debug("[KLine] 筹码直方图叠加失败 %s: %s", code, exc)

    return MultiPeriodKLineResponse(
        stock_code=code,
        stock_name=stock_name,
        market=market_str,
        periods=period_results,
        latest_price=latest_price,
        latest_change_pct=latest_change_pct,
        latest_sentiment_score=latest_sentiment,
        latest_action=latest_action,
        latest_report_id=latest_report_id,
        recommended_entry_price=recommended_entry_price,
        best_target_price=best_target_price,
        chip=chip_info,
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
    fast: bool = False,
) -> RealtimeQuote:
    from src.services.kline_service import fetch_realtime_quote

    return fetch_realtime_quote(stock_code, force=fast)


@router.post(
    "/realtime/quotes",
    response_model=RealtimeQuoteResponse,
    summary="批量获取实时行情",
    description="批量获取多只股票实时行情，最多 100 只。使用异步线程池优化并发吞吐。",
    tags=["Realtime"],
)
async def get_realtime_quotes_batch(
    stock_codes: List[str] = Body(..., description="股票代码列表（最多 100 只）"),
) -> RealtimeQuoteResponse:
    if not stock_codes:
        raise HTTPException(status_code=400, detail="stock_codes 不能为空")
    if len(stock_codes) > 100:
        raise HTTPException(status_code=400, detail="批量查询最多支持 100 只股票")

    from src.services.kline_service import get_multi_realtime_quotes

    quotes = await run_in_threadpool(get_multi_realtime_quotes, stock_codes)
    items = [quotes[code] for code in stock_codes if code in quotes]

    return RealtimeQuoteResponse(
        items=items,
        total=len(items),
        fetched_at=datetime.now().isoformat(),
    )

def _run_with_timeout(func, timeout: float):
    """限时执行 func；超时后遗弃线程而不阻塞调用方。

    刻意不用 ThreadPoolExecutor 的 with 语句：其退出时 shutdown(wait=True) 会阻塞等待
    卡死的线程，使 result(timeout) 的限时保护完全失效（同一缺陷已在 _fetch_chip_data
    与 data_provider._call_with_deadline 修正）。
    """
    outcome: Dict[str, Any] = {}

    def _runner() -> None:
        try:
            outcome["value"] = func()
        except BaseException as exc:  # noqa: BLE001 - 原样回抛给调用方
            outcome["error"] = exc

    worker = Thread(target=_runner, name="kline-timeout-runner", daemon=True)
    worker.start()
    worker.join(max(0.05, float(timeout)))

    if worker.is_alive():
        raise TimeoutError(f"Task timed out after {timeout} seconds")
    if "error" in outcome:
        raise outcome["error"]
    return outcome.get("value")


def _detect_market(code: str) -> str:
    """快速市场识别"""
    from data_provider.base import _market_tag
    try:
        return _market_tag(code)
    except Exception as exc:  # 审计 H3：补降级留痕  # noqa: BLE001
        logger.debug("[KLine] 市场识别失败 %s，默认 cn: %s", code, exc)
        return "cn"
