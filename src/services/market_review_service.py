# -*- coding: utf-8 -*-
"""开盘前市场研判 + MARKET REVIEW + 大盘复盘 + 个股分析预测 综合报告服务

架构定位（全链路的一环）：
  开盘前综合研判 = 市场研判（宏观/政策/国际/情绪） + MARKET REVIEW（隔夜全球回顾）
                + 大盘复盘（三大指数技术面） + 个股分析预测（技术 × 资讯 × 价值融合）

数据流：
  1. 市场研判 / MARKET REVIEW：复用 PreMarketAnalysisService 已生成的开盘前报告；
  2. 大盘复盘：akshare 指数日线（上证/深成/创业板）→ StockTrendAnalyzer 技术面
     （均线 / MACD / RSI / 支撑压力 / 量能），叠加市场情绪指标（涨跌家数、涨停数、
     两市成交额、融资融券余额）；
  3. 个股分析预测：个股池（个股栏 + 持仓 + 资讯高影响）→ 技术面 × 资讯信号 ×
     价值评级 融合，输出短期（1-3 交易日）与中期（1-2 周）走势研判。

设计原则：
- 纯规则、可解释、无 LLM 依赖（与开盘前研判模块一致）；
- 全部数据源 fail-open，缺失项在 data_status 中明确标注，不阻塞报告生成。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from datetime import time as dtime
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from src.core.kline_predictor import KLinePredictor
from src.services.pre_market_service import (
    CN_TZ,
    _cn_now,
    _is_in_window,
    _normalize_window,
    today_cn,
)
from src.stock_analyzer import StockTrendAnalyzer
from src.storage import DatabaseManager, MarketReviewAnalysis
from src.utils.data_processing import json_default, safe_float
from src.utils.duckdb_read import open_duckdb_readonly

logger = logging.getLogger(__name__)

# 三大核心指数（akshare 日线 symbol 与展示名称）
A_SHARE_INDICES = [
    {"symbol": "sh000001", "name": "上证指数"},
    {"symbol": "sz399001", "name": "深证成指"},
    {"symbol": "sz399006", "name": "创业板指"},
]

INDEX_HISTORY_DAYS = 90  # 技术分析取用的日线窗口（交易日）

# 市场情绪统计采集上限（秒）——akshare 全市场爬取较慢，超时降级
MARKET_STATS_TIMEOUT_SECONDS = 35.0

# 个股池规模上限
MAX_STOCK_CANDIDATES = 10

# 降级兜底筛选：成交额下限（元），用于剔除流动性不足的标的
FALLBACK_SCREEN_MIN_AMOUNT = float(
    os.getenv("MARKET_REVIEW_FALLBACK_MIN_AMOUNT", "1e8") or 1e8
)

# 特殊处理标的的名称标记（与 src/sim_trading/universe.py 同约定）：
# ST / *ST / 退市整理 / PT 不进个股池。实测 2026-10-08 候选池里出现过 000911 *ST广糖
# （来自资讯关联这一路；本地仓库刷新本身已排除 ST）。
_SPECIAL_TREATMENT_MARKERS = ("ST", "退", "PT")


def _is_special_treatment_name(name: str) -> bool:
    """名称是否属于特殊处理标的（ST/*ST/退市整理/PT）。"""
    text = str(name or "").strip().upper()
    if not text:
        return False
    return any(marker in text for marker in _SPECIAL_TREATMENT_MARKERS)


def _resolve_stock_name(code: str, name: str = "") -> str:
    """个股名称：优先用调用方给的，缺失时回退本地股票索引。"""
    label = str(name or "").strip()
    if label:
        return label
    try:
        from src.data.stock_index_loader import get_index_stock_name

        return get_index_stock_name(str(code or "")) or ""
    except Exception:  # noqa: BLE001 - 名称不可得不影响主流程
        return ""
# MACD 状态：分析器输出中文枚举值，这里映射为英文机器枚举（与 /kline 端点口径一致），
# 中文展示文案由 macd_signal 字段单独承载，避免前端把中文枚举当作机器状态解析。
_MACD_STATUS_EN = {
    "零轴上金叉": "golden_cross_zero",
    "金叉": "golden_cross",
    "多头": "bullish",
    "上穿零轴": "crossing_up",
    "下穿零轴": "crossing_down",
    "空头": "bearish",
    "死叉": "death_cross",
}
# 个股池为空时的蓝筹技术面初筛标的（仅技术面，不含 AI 资讯/价值评级）
BLUE_CHIP_FALLBACK_POOL = [
    ("600519", "贵州茅台"),
    ("000858", "五粮液"),
    ("601318", "中国平安"),
    ("600036", "招商银行"),
    ("000333", "美的集团"),
    ("300750", "宁德时代"),
    ("601899", "紫金矿业"),
    ("002594", "比亚迪"),
]
STOCK_ANALYSIS_WORKERS = 4

# 融合权重：短期（1-3 交易日）资讯权重更高，中期（1-2 周）价值权重更高
SHORT_TERM_WEIGHTS = {"tech": 0.50, "news": 0.35, "value": 0.15}
MEDIUM_TERM_WEIGHTS = {"tech": 0.60, "news": 0.20, "value": 0.20}

# 方向阈值
# 2026-09-21 live calibration: ±0.08 materially improved provisional
# direction accuracy on the latest pending prediction sample.
DIRECTION_THRESHOLD = 0.08

# 降级运行门禁（个股池为空 → 仅蓝筹技术面初筛，资讯/价值维度全缺）：
# 降级日证据面本就残缺，若仍按「剔除缺失维度后重归一化」放大分值，会得到
# 「证据越少、信号越极端」的反向结果。实测 2026-10-08（data_status=partial、
# 当日原为「资讯面缺失、basis 0.65」校准口径）|score| 均值由 0.09 飙至 0.195，
# 并产出「000333 看空 -0.42」这类极端结论，方向命中随之崩坏。
# 因此降级日：① 分值绝对值封顶 DEGRADED_SCORE_CAP；② 方向阈值放大 DEGRADED_DIRECTION_FACTOR 倍。
DEGRADED_SCORE_CAP = 0.15
DEGRADED_DIRECTION_FACTOR = 2.0


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------

# 常驻后台事件循环。本模块的异步调用同时来自 FastAPI 请求线程与后台调度线程：
# 旧实现每次 asyncio.run() 都新建一个事件循环，既让 motor 客户端跨循环复用报
# 「got Future ... attached to a different loop」（2026-10-08：价值评级读取/写入、
# 资讯读取全部静默失败），又每次新建连接池。改为所有调用都派发到同一个常驻循环。
_BACKGROUND_LOOP: Optional[asyncio.AbstractEventLoop] = None
_BACKGROUND_LOOP_LOCK = threading.Lock()
_ASYNC_SAFE_TIMEOUT_SECONDS = float(
    os.getenv("MARKET_REVIEW_ASYNC_TIMEOUT_SECONDS", "30") or 30
)


def _get_background_loop() -> asyncio.AbstractEventLoop:
    """取得（必要时创建）模块级常驻后台事件循环。"""
    global _BACKGROUND_LOOP
    loop = _BACKGROUND_LOOP
    if loop is not None and not loop.is_closed():
        return loop
    with _BACKGROUND_LOOP_LOCK:
        if _BACKGROUND_LOOP is None or _BACKGROUND_LOOP.is_closed():
            new_loop = asyncio.new_event_loop()
            threading.Thread(
                target=new_loop.run_forever,
                name="market-review-async-loop",
                daemon=True,
            ).start()
            _BACKGROUND_LOOP = new_loop
        return _BACKGROUND_LOOP


def _run_async_safe(coro: Any) -> Any:
    """安全地运行协程（统一派发到常驻后台事件循环并等待结果）。

    与旧实现的语义一致（同步阻塞等待），但不新建事件循环，因此其中的
    Mongo / 其它异步客户端始终在同一个循环上，不会跨循环失效。
    """
    loop = _get_background_loop()
    try:
        running = asyncio.get_running_loop()
    except RuntimeError:
        running = None
    if running is loop:
        # 已在常驻循环内：不能阻塞等待自身，退回新建临时循环（实测不出现）
        return asyncio.run(coro)
    return asyncio.run_coroutine_threadsafe(coro, loop).result(
        timeout=_ASYNC_SAFE_TIMEOUT_SECONDS
    )


def _tech_norm(signal_score: float) -> float:
    """技术评分（0-100）归一化到 -1~1。"""
    return max(-1.0, min(1.0, (safe_float(signal_score, 50.0) - 50.0) / 50.0))


def _news_norm(news: Optional[Dict[str, Any]]) -> float:
    if not news:
        return 0.0
    return max(-1.0, min(1.0, safe_float(news.get("news_impact"), 0.0) / 100.0))


def _value_norm(value: Optional[Dict[str, Any]]) -> float:
    """价值评级归一化到 -1~1。

    修复 #7：原实现 High→+0.6 / Med→0.0 / Low→-0.6 三段固定跳变，High 与 Med
    之间存在 0.6 的突变，对融合得分影响过大。改为连续线性映射：
    - High (score ≥ 62)：+0.3 ~ +0.6（分数越高评分越高）
    - Med  (45-62)：-0.15 ~ +0.15
    - Low  (< 45)：最低 -0.45
    若无原始 score 则按 rating 标签估算中间值。
    """
    if not value:
        return 0.0
    rating = value.get("rating")
    # 优先使用数值化的时效评分（stock_value_service 写入的 score 字段）
    raw_score = value.get("score")
    if raw_score is not None:
        s = safe_float(raw_score, 53.5)  # 默认中间值
        if s >= 62.0:
            norm = 0.3 + (s - 62.0) / 38.0 * 0.3
        elif s >= 45.0:
            norm = (s - 45.0) / 17.0 * 0.3 - 0.15
        else:
            norm = max(-0.45, -(45.0 - s) / 45.0 * 0.3 - 0.15)
        return round(max(-1.0, min(1.0, norm)), 3)
    # 无 score 时退化为标签估算（保留一定兼容性，但避免硬跳变）
    return {"high": 0.45, "medium": 0.0, "low": -0.35}.get(rating or "", 0.0)


def _dimension_available(name: str, block: Optional[Dict[str, Any]]) -> bool:
    """该维度是否**真的带数据**。

    「有字典」不等于「有数据」：实测 22/22 条预测的资讯块都是
    ``{"news_count": 0, "news_impact": 0.0}``，若只判断块是否存在，就会把它当成
    「有效的中性证据」继续吃掉 0.35 权重——这正是融合分被系统性压缩的原因。
    """
    if not block:
        return False
    if name == "news":
        count = safe_float(block.get("news_count"), 0.0)
        impact = safe_float(block.get("news_impact"), 0.0)
        return count > 0 or abs(impact) > 0.0
    if name == "value":
        return block.get("rating") is not None or block.get("score") is not None
    return True


def _fuse_evidence(
    tech_score: float,
    news: Optional[Dict],
    value: Optional[Dict],
    weights: Dict[str, float],
) -> Tuple[float, float]:
    """返回 ``(加权和, 参与加权的权重基数)``；缺失维度整体剔除，不投「中性票」。"""
    entries = (
        ("tech", weights.get("tech", 0.0), _tech_norm(tech_score), True),
        ("news", weights.get("news", 0.0), _news_norm(news), _dimension_available("news", news)),
        ("value", weights.get("value", 0.0), _value_norm(value), _dimension_available("value", value)),
    )
    weighted_sum = 0.0
    basis = 0.0
    for _name, weight, normed, available in entries:
        if not available or weight <= 0:
            continue
        weighted_sum += weight * normed
        basis += weight
    return weighted_sum, basis


def _normalized_score(weighted_sum: float, basis: float, cap: float = 1.0) -> float:
    """按实际可用证据重归一化的融合分（-1~1）。

    ``cap`` 为降级运行的封顶值（默认 1.0 表示不封顶）：证据不足时禁止把分值推到极端
    （见 ``DEGRADED_SCORE_CAP``）。默认参数下与历史行为完全一致。
    """
    if basis <= 0:
        return 0.0
    score = weighted_sum / basis
    if cap < 1.0:
        score = max(-cap, min(cap, score))
    return round(max(-1.0, min(1.0, score)), 3)


def _direction_label(weighted_sum: float, threshold_scale: float = 1.0) -> str:
    """方向判定（入参为**未重归一化**的加权和）。

    阈值 ``DIRECTION_THRESHOLD = 0.08`` 是在「资讯面缺失、权重基数 0.65」的口径下
    实盘校准的（见常量注释），因此判定必须作用在同一口径上——这样无论可用维度
    如何变化（资讯源接入 / 断开），判定基准都与校准当时一致，不会漂移。
    与 ``_fuse_score`` 分开的意义即在此：分值做重归一化，判定留在校准口径。
    """
    # threshold_scale > 1 用于降级运行提高门槛（更保守）；默认 1.0 保持校准口径不变。
    threshold = DIRECTION_THRESHOLD * max(1.0, float(threshold_scale))
    score = round(weighted_sum, 3)
    if score >= threshold:
        return "看多"
    if score <= -threshold:
        return "看空"
    return "震荡"


def _fuse_score(tech_score: float, news: Optional[Dict], value: Optional[Dict], weights: Dict[str, float]) -> float:
    """加权融合：技术面 × 资讯面 × 价值面 → -1~1，按**实际可用证据**重归一化。

    旧实现把缺失维度当 0 分继续参与加权：本部署资讯源未接入（``news_count`` 恒为 0），
    0.35 的短期资讯权重等于恒定投给 0 分，tech_score=82（技术面归一化 +0.64）融合后
    只剩 0.32，分数被压缩掉一半，且压缩幅度随资讯可用性变化。
    """
    weighted_sum, basis = _fuse_evidence(tech_score, news, value, weights)
    return _normalized_score(weighted_sum, basis)


def _compute_change_pct(df: pd.DataFrame) -> float:
    if df is None or len(df) < 2:
        return 0.0
    prev = safe_float(df.iloc[-2]["close"])
    last = safe_float(df.iloc[-1]["close"])
    if prev <= 0:
        return 0.0
    return round((last / prev - 1.0) * 100.0, 2)


def _kline_pattern(df: pd.DataFrame, days: int = 3) -> Dict[str, Any]:
    """近 N 根日 K 形态摘要：连续涨跌、振幅、区间高低点。"""
    if df is None or df.empty:
        return {}
    tail = df.tail(days)
    closes = [safe_float(v) for v in tail["close"]]
    changes = []
    for i in range(1, len(closes)):
        prev = closes[i - 1]
        if prev > 0:
            changes.append(round((closes[i] / prev - 1.0) * 100.0, 2))
    up_days = sum(1 for c in changes if c > 0)
    down_days = sum(1 for c in changes if c < 0)
    high = max(safe_float(v) for v in tail["high"]) if "high" in tail.columns else closes[-1]
    low = min(safe_float(v) for v in tail["low"]) if "low" in tail.columns else closes[-1]
    return {
        "days": len(tail),
        "up_days": up_days,
        "down_days": down_days,
        "recent_changes": changes,
        "range_high": round(high, 2),
        "range_low": round(low, 2),
    }


def _compute_period_changes(df: pd.DataFrame, period: str = "W", n: int = 8) -> List[float]:
    """将日线数据按周/月聚合，返回最近 n 个周期的环比涨跌幅（fail-open，数据不足时返回空列表）。

    Args:
        df: 日线 DataFrame，必须包含 'date'（str）和 'close'（float）列。
        period: 周期类型，'W' = 周，'M' = 月。
        n: 返回最近 n 个周期的涨跌幅。

    Returns:
        长度 ≤ n 的涨跌幅列表（百分比，保留2位小数），最新周期在末尾。
    """
    try:
        if df is None or len(df) < 2:
            return []
        tmp = df.copy()
        tmp["date"] = pd.to_datetime(tmp["date"])
        freq = "M" if period.upper().startswith("M") else "W"
        grouped = tmp.groupby(tmp["date"].dt.to_period(freq))["close"].last().dropna()
        if len(grouped) < 2:
            return []
        closes = grouped.values[-(n + 1):]
        changes = []
        for i in range(1, len(closes)):
            prev = safe_float(closes[i - 1])
            cur = safe_float(closes[i])
            if prev > 0:
                changes.append(round((cur / prev - 1.0) * 100.0, 2))
        return changes[-n:]
    except Exception:  # noqa: BLE001 - fail-open，多周期聚合失败不影响主流程
        return []



def _short_summary(index: Dict[str, Any]) -> str:
    """单指数技术面的一句话概括。"""
    name = index.get("name", "")
    close = index.get("close", 0)
    pct = index.get("change_pct", 0)
    trend = index.get("trend_label", "震荡")
    macd = index.get("macd_signal", "")
    rsi = index.get("rsi_signal", "")
    parts = [f"{name}收于 {close:,.2f}（{pct:+.2f}%），技术形态{trend}"]
    if macd:
        parts.append(f"MACD {macd}")
    if rsi:
        parts.append(f"RSI {rsi}")
    vol = index.get("volume_trend", "")
    if vol:
        parts.append(vol)
    return "，".join(parts) + "。"


class MarketReviewAsOfError(ValueError):
    """``as_of`` 指定时点不可满足（未来时点、格式非法，或缺少可回溯的落库数据）。"""


# ``as_of`` 支持的输入格式（一律按北京时间解释）
_AS_OF_FORMATS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d")
_INTRADAY_WINDOWS = ((dtime(9, 30), dtime(11, 30)), (dtime(13, 0), dtime(15, 0)))


def _parse_as_of(raw: str) -> datetime:
    """解析 ``as_of`` 为北京时间 aware datetime；非法格式抛 ``MarketReviewAsOfError``。"""
    text = str(raw or "").strip().replace("T", " ")
    for fmt in _AS_OF_FORMATS:
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=CN_TZ)
        except ValueError:
            continue
    raise MarketReviewAsOfError(
        f"as_of 格式无法解析：{raw!r}（支持 YYYY-MM-DD、YYYY-MM-DD HH:MM、YYYY-MM-DD HH:MM:SS）"
    )


def _as_of_precision(moment: datetime) -> str:
    """时点精度：live=当前正处于交易时段；eod=当日非交易时段；stored=历史时点回放落库记录。"""
    now = _cn_now()
    if moment.date() != now.date():
        return "stored"
    if now.isoweekday() >= 6:
        return "eod"
    clock = now.time()
    return "live" if any(start <= clock < end for start, end in _INTRADAY_WINDOWS) else "eod"


def _market_review_catchup_enabled() -> bool:
    """窗口外补跑开关（MARKET_REVIEW_CATCHUP_ENABLED，默认开；置 0/false 可回滚为旧行为）。"""
    return os.getenv("MARKET_REVIEW_CATCHUP_ENABLED", "true").strip().lower() not in {
        "0", "false", "no", "off",
    }


def _is_after_window(now: datetime, end: str) -> bool:
    """当前时刻是否已过窗口结束时间（按 HH:MM 比较；解析失败当作未过，保守不补跑）。"""
    try:
        parts = str(end).strip().split(":")
        hh, mm = int(parts[0]), int(parts[1])
    except (ValueError, IndexError):
        return False
    return (now.hour, now.minute) > (hh, mm)


# 复盘时点（session）：同一交易日可先盘前预判、再盘后用完整收盘数据升级覆盖。
# 优先级数值越大越"新"，用于判定是否允许覆盖当天已有记录（避免改 record_date 唯一约束）。
REVIEW_SESSION_PRE_OPEN = "pre_open"
REVIEW_SESSION_POST_CLOSE = "post_close"
_REVIEW_SESSION_RANK = {REVIEW_SESSION_PRE_OPEN: 1, REVIEW_SESSION_POST_CLOSE: 2}


def _session_rank(value: Any) -> int:
    """时点优先级；未知/缺失值按盘前(1)处理，保证旧记录可被盘后升级覆盖。"""
    return _REVIEW_SESSION_RANK.get(str(value or "").strip().lower(), 1)


def _review_session_windows() -> Dict[str, Tuple[dtime, dtime]]:
    """从配置读取盘前/盘后两个窗口，均支持 HH:MM 覆盖与跨午夜。"""
    return {
        REVIEW_SESSION_PRE_OPEN: (
            _normalize_window(os.getenv("MARKET_REVIEW_START_TIME", ""), "08:05"),
            _normalize_window(os.getenv("MARKET_REVIEW_END_TIME", ""), "09:30"),
        ),
        REVIEW_SESSION_POST_CLOSE: (
            _normalize_window(os.getenv("MARKET_REVIEW_POST_START_TIME", ""), "15:05"),
            _normalize_window(os.getenv("MARKET_REVIEW_POST_END_TIME", ""), "16:30"),
        ),
    }


def _review_session_for(now: datetime) -> Tuple[Optional[str], str]:
    """判定当前时刻所属复盘时点。

    返回 ``(session, reason)``：
    - 落在盘前/盘后窗口内 → 对应 session + ``in_window``；
    - 已过盘后窗口结束 → ``post_close`` + ``catchup``（盘后补跑，用完整收盘数据）；
    - 盘前窗口之前 → ``(None, "before_window")``（当日数据未就绪，不跑）；
    - 盘前结束到盘后开始之间（盘中） → ``(None, "intraday")``，避免用半日数据覆盖盘前结论。
    """
    windows = _review_session_windows()
    for session, (start, end) in windows.items():
        if _is_in_window(now, start, end):
            return session, "in_window"
    pre_end = windows[REVIEW_SESSION_PRE_OPEN][1]
    post_start, post_end = windows[REVIEW_SESSION_POST_CLOSE]
    current = now.time()
    if current <= pre_end:
        return None, "before_window"
    if current < post_start:
        return None, "intraday"
    if current > post_end and _market_review_catchup_enabled():
        return REVIEW_SESSION_POST_CLOSE, "catchup"
    return None, "outside_window"


def _session_of_record(row: Optional[MarketReviewAnalysis]) -> Optional[str]:
    """从落库记录 payload 解析 review_session（兼容旧记录：缺失按盘前）。"""
    if row is None:
        return None
    try:
        payload = json.loads(getattr(row, "payload", "{}") or "{}")
    except (TypeError, ValueError):
        payload = {}
    value = str(payload.get("review_session") or "").strip().lower()
    return value if value in _REVIEW_SESSION_RANK else REVIEW_SESSION_PRE_OPEN


class MarketReviewService:
    """开盘前综合研判服务：市场研判 + MARKET REVIEW + 大盘复盘 + 个股分析预测。"""

    def __init__(self, db_manager: Optional[DatabaseManager] = None):
        self.db = db_manager or DatabaseManager.get_instance()

    # ------------------------------------------------------------------
    # 数据收集：大盘复盘（指数技术面）
    # ------------------------------------------------------------------
    def _fetch_index_history(self, symbol: str) -> Optional[pd.DataFrame]:
        """akshare 新浪指数日线（上证/深成/创业板）。"""
        try:
            from data_provider.akshare_fetcher import fetch_index_daily_sina

            df = fetch_index_daily_sina(symbol)
            if df is None or df.empty:
                return None
            df = df.tail(INDEX_HISTORY_DAYS).reset_index(drop=True)
            for col in ("open", "high", "low", "close", "volume"):
                if col in df.columns:
                    df[col] = pd.to_numeric(df[col], errors="coerce")
            df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")
            return df.dropna(subset=["close"])
        except Exception as exc:  # noqa: BLE001 - fail-open
            logger.warning("[MarketReview] 获取指数 %s 日线失败: %s", symbol, exc)
            return None

    def _analyze_index(self, spec: Dict[str, str]) -> Optional[Dict[str, Any]]:
        df = self._fetch_index_history(spec["symbol"])
        if df is None or len(df) < 20:
            return None
        try:
            result = StockTrendAnalyzer().analyze(df, spec["symbol"])
            detail = result.to_dict()
        except Exception as exc:  # noqa: BLE001 - fail-open
            logger.warning("[MarketReview] 指数 %s 技术分析失败: %s", spec["name"], exc)
            return None
            
        # 集成高精度 K 线预测引擎
        try:
            predictor = KLinePredictor(rr_threshold=1.5)
            pred_result = predictor.evaluate_signal(df)
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning("[MarketReview] 指数 %s K线引擎预测失败: %s", spec["name"], exc)
            pred_result = {}
            
        close = safe_float(detail.get("current_price"))
        ma5 = safe_float(detail.get("ma5"))
        ma10 = safe_float(detail.get("ma10"))
        ma20 = safe_float(detail.get("ma20"))
        # 支撑 / 压力：MA 与自动识别档位合并去重排序
        support = sorted({round(v, 2) for v in [ma5, ma10, ma20] if v > 0} | set(detail.get("support_levels") or []))
        resistance = sorted({round(v, 2) for v in [ma5, ma10, ma20] if v > 0} | set(detail.get("resistance_levels") or []))
        trend = detail.get("trend_status", "CONSOLIDATION")
        trend_label = {
            "UP": "多头排列（上行趋势）",
            "DOWN": "空头排列（下行趋势）",
            "CONSOLIDATION": "震荡整理",
        }.get(trend, "震荡整理")
        item = {
            "code": spec["symbol"],
            "name": spec["name"],
            "close": close,
            "change_pct": _compute_change_pct(df),
            "trend": trend,
            "trend_label": trend_label,
            "ma_alignment": detail.get("ma_alignment", ""),
            "ma5": ma5,
            "ma10": ma10,
            "ma20": ma20,
            "ma60": safe_float(detail.get("ma60")),
            "bias_ma5": safe_float(detail.get("bias_ma5")),
            "volume_ratio_5d": safe_float(detail.get("volume_ratio_5d"), 1.0),
            "volume_trend": detail.get("volume_trend", ""),
            "macd_dif": round(safe_float(detail.get("macd_dif")), 3),
            "macd_dea": round(safe_float(detail.get("macd_dea")), 3),
            "macd_bar": round(safe_float(detail.get("macd_bar")), 3),
            "macd_status": _MACD_STATUS_EN.get(detail.get("macd_status", ""), "neutral"),
            "macd_signal": detail.get("macd_signal", ""),
            "rsi_6": safe_float(detail.get("rsi_6")),
            "rsi_12": safe_float(detail.get("rsi_12")),
            "rsi_24": safe_float(detail.get("rsi_24")),
            "rsi_status": detail.get("rsi_status", ""),
            "rsi_signal": detail.get("rsi_signal", ""),
            "support_levels": support[-4:],
            "resistance_levels": resistance[:4],
            "signal_score": detail.get("signal_score", 50),
            "playbook_action": detail.get("playbook_action", "观望"),
            "kline": _kline_pattern(df),
            "kline_pred_action": pred_result.get("action", "hold"),
            "kline_pred_reason": pred_result.get("reason", ""),
            "kline_stop_loss": pred_result.get("stop_loss"),
            "kline_target_price": pred_result.get("target_price"),
            "kline_rr_ratio": pred_result.get("rr_ratio"),
            # 多周期聚合（周/月涨跌幅列表，供前端多周期视图使用；基于已有日线数据，无额外网络请求）
            "week_changes": _compute_period_changes(df, period="W", n=8),
            "month_changes": _compute_period_changes(df, period="M", n=3),
            "summary": "",
        }
        item["summary"] = _short_summary(item)
        return item


    def _collect_index_technicals(self) -> List[Dict[str, Any]]:
        results = []
        for spec in A_SHARE_INDICES:
            item = self._analyze_index(spec)
            if item is not None:
                results.append(item)
        return results

    # ------------------------------------------------------------------
    # 数据收集：市场情绪（成交额 / 涨跌家数 / 融资融券 / 北向资金）
    # ------------------------------------------------------------------
    @staticmethod
    def _warehouse_market_stats(trade_date: Optional[date] = None) -> Optional[Dict[str, Any]]:
        """优先从本地日线仓库取被复盘交易日的全市场统计；不可用返回 None（走 akshare 回退）。

        被复盘交易日按 ``get_effective_trading_date`` 解析（盘前如 08:05 → 上一交易日，
        收盘后如 15:35 → 当日），并**显式指定该日期**而非取仓库最新一天：复盘若在收盘后跑，
        当日 bar 通常尚未入库（生产环境仓库 18:30 之后才刷新），取「最新一天」会静默拿到
        前一天的统计。该日期不在仓库里同样返回 None，由调用方回退 akshare。

        成交额覆盖率 <99% 时 ``compute_warehouse_market_stats`` 的 ``total_amount_yi`` 为 None
        （早期日期 amount 缺失），此时整份统计视为不可用，一并回退。
        """
        try:
            from src.core.trading_calendar import get_effective_trading_date
            from src.services.market_stats_alignment import compute_warehouse_market_stats

            target = trade_date or get_effective_trading_date("cn", current_time=_cn_now())
            wh = compute_warehouse_market_stats(
                target.isoformat(), warehouse_path=MarketReviewService._warehouse_path()
            )
        except Exception as exc:  # noqa: BLE001 - 仓库取数失败一律回退 akshare
            logger.debug("[MarketReview] 仓库市场统计不可用，回退 akshare: %s", exc)
            return None
        if wh is None:
            logger.debug("[MarketReview] 仓库无 %s 市场统计，回退 akshare", target.isoformat())
            return None
        if wh.get("total_amount_yi") is None:
            logger.debug(
                "[MarketReview] 仓库 %s 成交额覆盖率不足(%.3f)，视为不可用并回退 akshare",
                wh.get("date"),
                safe_float(wh.get("amount_coverage")),
            )
            return None
        # 字段名与类型与 akshare 分支完全一致，保持调用方与落库 payload 兼容
        return {
            "up_count": int(wh["up"]),
            "down_count": int(wh["down"]),
            "flat_count": int(wh["flat"]),
            "limit_up_count": int(wh["limit_up"]),
            "limit_down_count": int(wh["limit_down"]),
            "total_amount": round(float(wh["total_amount_yi"]), 2),
        }

    @staticmethod
    def _collect_market_stats() -> Optional[Dict[str, Any]]:
        """沪深京涨跌家数 / 涨停跌停 / 成交额。

        优先取本地日线仓库（被复盘交易日口径，与历史回测一致）；仓库不可用、无该日数据
        或成交额覆盖率不足时，回退 akshare 全市场爬取（超时降级）。
        """
        warehouse_stats = MarketReviewService._warehouse_market_stats()
        if warehouse_stats is not None:
            return warehouse_stats
        try:
            from data_provider.base import DataFetcherManager

            manager = DataFetcherManager()
            # 不能用 `with ThreadPoolExecutor(...) as pool`：上下文退出会执行
            # shutdown(wait=True) —— **join 工作线程**，于是 future.result(timeout) 抛超时后
            # 仍要等底层调用真正跑完。实测 2026-10-09：预算 35s，实际耗时 61.88s。
            # 改为显式 shutdown(wait=False)：超时立即返回，工作线程自行结束（无法强杀）。
            pool = ThreadPoolExecutor(max_workers=1)
            future = pool.submit(manager.get_market_stats, purpose="market_review")
            try:
                stats = future.result(timeout=MARKET_STATS_TIMEOUT_SECONDS)
            except TimeoutError:
                logger.warning("[MarketReview] 市场统计采集超时（>%ss），降级跳过", MARKET_STATS_TIMEOUT_SECONDS)
                return None
            finally:
                pool.shutdown(wait=False)
            if not stats:
                return None
            return {
                "up_count": int(safe_float(stats.get("up_count"))),
                "down_count": int(safe_float(stats.get("down_count"))),
                "flat_count": int(safe_float(stats.get("flat_count"))),
                "limit_up_count": int(safe_float(stats.get("limit_up_count"))),
                "limit_down_count": int(safe_float(stats.get("limit_down_count"))),
                "total_amount": round(safe_float(stats.get("total_amount")), 2),
            }
        except Exception as exc:  # noqa: BLE001 - fail-open
            logger.warning("[MarketReview] 市场统计采集失败: %s", exc)
            return None

    @staticmethod
    def _collect_margin() -> Optional[Dict[str, Any]]:
        """融资融券余额（两市合计优先，fail-open）。

        2026-10-15 口径调整：优先用 ``stock_margin_account_info``（两市合计、T+1 更新、
        单位为亿元，不再像 ``stock_margin_sse`` 那样滞后约 5 个交易日且只覆盖上交所）；
        该接口缺失或取数失败时回退 ``stock_margin_sse``（上交所单市口径）。
        对外契约不变：金额字段统一换算为「元」，供调用方 ``/1e8`` 得到亿元。
        """
        try:
            import akshare as ak

            fn = getattr(ak, "stock_margin_account_info", None)
            if fn is not None:
                try:
                    df = fn()
                except Exception as exc:  # noqa: BLE001 - 回退旧接口
                    logger.debug("[MarketReview] 两市融资融券账户信息采集失败，回退上交所: %s", exc)
                    df = None
                if df is not None and not df.empty:
                    row = df.iloc[-1]
                    financing_balance = safe_float(row.get("融资余额"))
                    securities_balance = safe_float(row.get("融券余额"))
                    # 该接口金额单位为「亿元」，按既有契约换算为「元」
                    return {
                        "trade_date": str(row.get("日期", "")),
                        "source": "stock_margin_account_info",
                        "margin_balance": round((financing_balance + securities_balance) * 1e8, 2),
                        "financing_balance": round(financing_balance * 1e8, 2),
                        "financing_buy": round(safe_float(row.get("融资买入额")) * 1e8, 2),
                    }

            # 回退：上交所单市口径（该接口金额单位已是「元」）
            sse = getattr(ak, "stock_margin_sse", None)
            if sse is None:
                return None
            end = _cn_now().date()
            start = end - timedelta(days=7)
            df = sse(start_date=start.strftime("%Y%m%d"), end_date=end.strftime("%Y%m%d"))
            if df is None or df.empty:
                return None
            row = df.iloc[-1]
            return {
                "trade_date": str(row.get("信用交易日期", "")),
                "source": "stock_margin_sse",
                "margin_balance": round(safe_float(row.get("融资融券余额")), 2),  # 元
                "financing_balance": round(safe_float(row.get("融资余额")), 2),
                "financing_buy": round(safe_float(row.get("融资买入额")), 2),
            }
        except Exception as exc:  # noqa: BLE001 - fail-open
            logger.warning("[MarketReview] 融资融券采集失败: %s", exc)
            return None

    @staticmethod
    def _collect_main_capital() -> Optional[Dict[str, Any]]:
        """主力资金净流入（东财大盘资金流向，fail-open）。

        北向实时净买额自 2024-08 起停发，资金子源改用主力净流入。
        ``stock_market_fund_flow`` 的 ``主力净流入-净额`` 单位为「元」，
        这里按展示口径换算为「亿元」（``net_inflow_yi``，保留 2 位），
        并保留接口自带的净占比（``net_ratio_pct``，%）。
        接口缺失 / 抛错 / 无数据 / 字段非数值 一律返回 None，不臆造数值。
        """
        try:
            import akshare as ak

            fn = getattr(ak, "stock_market_fund_flow", None)
            if fn is None:
                logger.debug("[MarketReview] akshare 无 stock_market_fund_flow，主力资金不可用")
                return None
            df = fn()
            if df is None or df.empty:
                return None
            row = df.iloc[-1]
            net = safe_float(row.get("主力净流入-净额"), default=float("nan"))
            if net != net:  # NaN：字段缺失或非数值
                logger.warning("[MarketReview] 主力净流入字段缺失或非数值")
                return None
            ratio = safe_float(row.get("主力净流入-净占比"), default=float("nan"))
            return {
                "trade_date": str(row.get("日期", "")),
                "net_inflow_yi": round(net / 1e8, 2),  # 元 → 亿元
                "net_ratio_pct": None if ratio != ratio else round(ratio, 2),
                "source": "stock_market_fund_flow",
            }
        except Exception as exc:  # noqa: BLE001 - fail-open
            logger.warning("[MarketReview] 主力资金净流入采集失败: %s", exc)
            return None

    @staticmethod
    def _collect_northbound() -> Optional[Dict[str, Any]]:
        """北向资金净流入（akshare 旧版接口缺失时明确标注不可用）。

        2026-10-15 修正：``stock_hsgt_fund_flow_summary_em`` 返回的是沪深港通四行
        （北向沪股通/深股通 + 南向港股通沪/深），且「港股通(深)」排在最后，原实现
        ``df.tail(1)`` 拿到的是**南向**行，等于把南向资金当北向用。含 ``资金方向``
        列时改为只取「北向」行并对其 ``成交净买额`` 求和；2024-08 起交易所已停止披露
        北向实时成交净买额，北向行恒为 0，恒 0 会在天气服务里占 0.6 权重伪造「中性」
        信号，故一律视为不可用返回 None。无 ``资金方向`` 列的时间序列接口
        （如 ``stock_hsgt_north_net_flow_in_em``）保持原 ``tail(1)`` 行为。
        """
        try:
            import akshare as ak

            for name in ("stock_hsgt_fund_flow_summary_em", "stock_hsgt_fund_flow_summary", "stock_hsgt_north_net_flow_in_em"):
                fn = getattr(ak, name, None)
                if fn is None:
                    continue
                try:
                    df = fn()
                except Exception:  # noqa: BLE001 - 换下一个候选接口
                    continue
                if df is None or df.empty:
                    continue
                if "资金方向" in df.columns:
                    return MarketReviewService._northbound_from_direction_rows(name, df)
                latest_row = df.tail(1).to_dict("records")[0]
                return {
                    "source": name,
                    "rows": len(df),
                    "latest": {k: json_default(v) for k, v in latest_row.items()},
                }
        except Exception as exc:  # noqa: BLE001 - fail-open
            logger.warning("[MarketReview] 北向资金采集失败: %s", exc)
        return None

    @staticmethod
    def _northbound_from_direction_rows(interface: str, df: pd.DataFrame) -> Optional[Dict[str, Any]]:
        """只取「北向」行并求和 ``成交净买额``（亿元）；无北向行或净买额全 0 → 不可用。"""
        # 归一化「资金方向」：去除前后空格，避免 " 北向" 之类的脏值漏判
        directions = df["资金方向"].astype(str).str.strip()
        north = df.loc[directions == "北向"]
        if north.empty:
            logger.debug("[MarketReview] %s 无北向行，北向实时净买额已停发，北向资金不可用", interface)
            return None
        values = [safe_float(v, default=float("nan")) for v in north["成交净买额"].tolist()]
        values = [v for v in values if v == v]  # 剔除 NaN
        if not values or all(v == 0 for v in values):
            logger.debug("[MarketReview] %s 北向成交净买额恒为 0（已停发），北向资金不可用", interface)
            return None
        first = north.iloc[0]
        return {
            "source": interface,
            "rows": len(df),
            "latest": {
                "交易日": json_default(first.get("交易日")),
                "资金方向": "北向",
                "成交净买额": round(sum(values), 4),
            },
        }

    # ------------------------------------------------------------------
    # 个股池与个股分析
    # ------------------------------------------------------------------
    def _collect_stock_candidates(self) -> List[Dict[str, str]]:
        """个股池：个股栏 + 持仓 + 资讯高影响个股（去重，按优先级排序）。"""
        seen: Dict[str, str] = {}

        def _add(code: str, name: str) -> None:
            code = (code or "").strip()
            if not code or code in seen:
                return
            label = _resolve_stock_name(code, name)
            if _is_special_treatment_name(label):
                # ST/*ST/退市整理/PT 不进个股池：涨跌幅限制与流动性异于常规标的，
                # 且本地仓库刷新本就排除它们，纳入只会引入数据缺口与噪声。
                logger.debug("[MarketReview] 个股池剔除特殊处理标的: %s %s", code, label)
                return
            seen[code] = label

        # 1) 个股栏（TrackedPrediction）
        try:
            from src.storage import TrackedPrediction

            with self.db.get_session() as session:
                tracked = session.execute(
                    select(TrackedPrediction).order_by(TrackedPrediction.created_at.desc()).limit(60)
                ).scalars().all()
                for r in tracked:
                    _add(getattr(r, "code", ""), getattr(r, "name", ""))
        except Exception as exc:  # noqa: BLE001
            logger.debug("[MarketReview] 读取个股栏失败: %s", exc)

        # 2) 持仓（LockedStock）
        try:
            from src.storage import LockedStock

            with self.db.get_session() as session:
                locked = session.execute(select(LockedStock)).scalars().all()
                for r in locked:
                    _add(getattr(r, "code", ""), getattr(r, "name", ""))
        except Exception as exc:  # noqa: BLE001
            logger.debug("[MarketReview] 读取持仓失败: %s", exc)

        # 3) 资讯高影响个股（全球资讯 → 个股关联）
        try:
            import os

            from src.services.news_stock_link import NewsStockLinkEngine
            linked = _run_async_safe(NewsStockLinkEngine().get_stock_links(
                lookback_hours=int(os.getenv("MARKET_REVIEW_NEWS_LOOKBACK", "24")),
                min_abs_impact=int(os.getenv("MARKET_REVIEW_NEWS_MIN_IMPACT", "5")),
                limit=int(os.getenv("MARKET_REVIEW_NEWS_LIMIT", "15")),
                # 0 = 关闭「被提及 >=2 次即入池」的热度旁路：候选池只收真正有资讯信号的
                # 标的，避免 impact=0 的标的占用名额（实测聚合 82 只里有 29 只 impact==0）。
                min_mentions=int(os.getenv("MARKET_REVIEW_NEWS_MIN_MENTIONS", "0")),
            ))
            for stock in linked.get("stocks", []):
                _add(stock.get("code", ""), stock.get("name", ""))
        except Exception as exc:  # noqa: BLE001
            logger.debug("[MarketReview] 读取资讯高影响个股失败: %s", exc)

        return [{"code": c, "name": n} for c, n in seen.items()][:MAX_STOCK_CANDIDATES]

    @staticmethod
    def _warehouse_path():
        """本地全市场日线仓库路径（``MARKET_QUANT_WAREHOUSE_PATH`` 可覆盖，与其它模块同约定）。"""
        from pathlib import Path

        raw = os.getenv("MARKET_QUANT_WAREHOUSE_PATH", "")
        root = Path(__file__).resolve().parent.parent.parent
        path = Path(raw) if raw else root / "data" / "warehouse.duckdb"
        return path if path.is_absolute() else root / path

    @staticmethod
    def _select_warehouse_fallback_candidates(
        limit: int = MAX_STOCK_CANDIDATES,
    ) -> List[Dict[str, str]]:
        """个股池为空时的降级兜底：本地仓库全市场「流动性 + 技术面」初筛 top-N。

        原兜底是固定的 8 只蓝筹（``BLUE_CHIP_FALLBACK_POOL``），任何降级日都只分析这 8 只，
        横截面为零。改为在本地日线仓库上做一次可解释筛选：先按成交额过滤流动性，再按
        「多头排列 + 量比 + 当日强度」打分取前 N。

        仓库缺失、被刷新进程占用写锁、无数据等情况一律返回空表，由调用方继续退到固定蓝筹。
        """
        try:

            warehouse = MarketReviewService._warehouse_path()
            if not warehouse.is_file():
                return []
            conn = open_duckdb_readonly(str(warehouse))
            try:
                latest = conn.execute("SELECT max(trade_date) FROM daily_bars").fetchone()
                if not latest or latest[0] is None:
                    return []
                rows = conn.execute(
                    """
                    SELECT code, close, pct_chg, ma5, ma10, ma20, volume_ratio
                    FROM daily_bars
                    WHERE trade_date = ?
                      AND amount IS NOT NULL AND amount >= ?
                      AND close IS NOT NULL AND close > 0
                    """,
                    [latest[0], float(FALLBACK_SCREEN_MIN_AMOUNT)],
                ).fetchall()
            finally:
                conn.close()
        except Exception as exc:  # noqa: BLE001 - 仓库不可用则继续退到固定蓝筹
            logger.debug("[MarketReview] 降级兜底：本地仓库不可用: %s", exc)
            return []

        scored: List[Tuple[float, str]] = []
        for code, close, pct_chg, ma5, ma10, ma20, volume_ratio in rows:
            score = 0.0
            # 多头排列三层，每层 12 分
            if ma5 is not None and close > ma5:
                score += 12.0
            if ma5 is not None and ma10 is not None and ma5 > ma10:
                score += 12.0
            if ma10 is not None and ma20 is not None and ma10 > ma20:
                score += 12.0
            # 量比封顶 3 倍，每倍 5 分（最高 15）
            if volume_ratio is not None:
                score += 5.0 * min(max(float(volume_ratio), 0.0), 3.0)
            # 当日强度：±6% 封顶后按百分点计分
            if pct_chg is not None:
                score += max(-6.0, min(6.0, float(pct_chg)))
            scored.append((score, str(code)))

        scored.sort(key=lambda item: item[0], reverse=True)
        picked = scored[: max(1, int(limit))]
        if not picked:
            return []

        try:
            from src.data.stock_index_loader import get_index_stock_name
        except Exception:  # noqa: BLE001 - 名称不可得时留空，不影响筛选
            get_index_stock_name = None  # type: ignore[assignment]

        result: List[Dict[str, str]] = []
        for _, code in picked:
            label = (get_index_stock_name(code) or "") if get_index_stock_name else ""
            if _is_special_treatment_name(label):
                # 与个股池同一约定：仓库刷新虽已排除 ST，这里仍做二次防御
                continue
            result.append({"code": code, "name": label})
        return result

    @staticmethod
    def _analyze_stock_technical(code: str) -> Optional[Dict[str, Any]]:
        """个股技术面：多源日线 + 实时价注入 + StockTrendAnalyzer。"""
        try:
            from src.services.stock_market_data_service import StockMarketDataService

            snapshot = StockMarketDataService().fetch_snapshot(
                code,
                days=INDEX_HISTORY_DAYS,
                include_realtime=True,
            )
            df = snapshot.daily_frame
            if df is None or len(df) < 20:
                return None
            result = StockTrendAnalyzer().analyze(df, code)
            detail = result.to_dict()
            close = safe_float(detail.get("current_price"))
            support = sorted({round(v, 2) for v in detail.get("support_levels") or []} | {round(safe_float(detail.get("ma20")), 2)} if safe_float(detail.get("ma20")) > 0 else set(detail.get("support_levels") or []))
            resistance = sorted({round(v, 2) for v in detail.get("resistance_levels") or []} | {round(safe_float(detail.get("ma20")), 2)} if safe_float(detail.get("ma20")) > 0 else set(detail.get("resistance_levels") or []))
            return {
                "close": close,
                "change_pct": _compute_change_pct(df),
                "trend": detail.get("trend_status", "CONSOLIDATION"),
                "ma_alignment": detail.get("ma_alignment", ""),
                "ma5": safe_float(detail.get("ma5")),
                "ma10": safe_float(detail.get("ma10")),
                "ma20": safe_float(detail.get("ma20")),
                "volume_ratio_5d": safe_float(detail.get("volume_ratio_5d"), 1.0),
                "volume_trend": detail.get("volume_trend", ""),
                "macd_signal": detail.get("macd_signal", ""),
                "rsi_6": safe_float(detail.get("rsi_6")),
                "rsi_12": safe_float(detail.get("rsi_12")),
                "rsi_status": detail.get("rsi_status", ""),
                "support_levels": support[-3:],
                "resistance_levels": resistance[:3],
                "signal_score": detail.get("signal_score", 50),
                "signal_reasons": detail.get("signal_reasons", [])[:5],
                "risk_factors": detail.get("risk_factors", [])[:5],
                "playbook_action": detail.get("playbook_action", "观望"),
                "kline": _kline_pattern(df),
                "data_source": snapshot.daily_source,
                "realtime_injected": snapshot.realtime_injected,
            }
        except Exception as exc:  # noqa: BLE001 - fail-open
            logger.warning("[MarketReview] 个股 %s 技术面失败: %s", code, exc)
            return None

    def _build_stock_forecast(
        self,
        code: str,
        name: str,
        tech: Optional[Dict[str, Any]],
        news: Optional[Dict[str, Any]],
        value: Optional[Dict[str, Any]],
        degraded: bool = False,
    ) -> Dict[str, Any]:
        """融合技术面 × 资讯面 × 价值面，输出短期/中期预测与关键价位。"""
        tech_score = safe_float((tech or {}).get("signal_score"), 50.0)
        # 分值按实际可用证据重归一化；方向判定留在阈值校准口径（见 _direction_label 说明），
        # 两者刻意分开，避免「分值口径」与「判定口径」互相污染。
        short_weighted, short_basis = _fuse_evidence(tech_score, news, value, SHORT_TERM_WEIGHTS)
        medium_weighted, medium_basis = _fuse_evidence(tech_score, news, value, MEDIUM_TERM_WEIGHTS)
        # 降级运行门禁：证据不足时封顶分值、抬高方向门槛，禁止输出极端信号
        score_cap = DEGRADED_SCORE_CAP if degraded else 1.0
        dir_scale = DEGRADED_DIRECTION_FACTOR if degraded else 1.0
        short_score = _normalized_score(short_weighted, short_basis, cap=score_cap)
        medium_score = _normalized_score(medium_weighted, medium_basis, cap=score_cap)
        short_dir = _direction_label(short_weighted, threshold_scale=dir_scale)
        medium_dir = _direction_label(medium_weighted, threshold_scale=dir_scale)

        # 关键价位：支撑 / 压力 / 参考止损
        support = (tech or {}).get("support_levels") or []
        resistance = (tech or {}).get("resistance_levels") or []
        close = safe_float((tech or {}).get("close"))
        # 止损口径：ATR 波动率感知（2×ATR），至少保留 5% 缓冲，避免低波动标的被噪声扫损
        atr = safe_float((tech or {}).get("atr"))
        if close > 0:
            if atr > 0:
                stop = round(close - max(2 * atr, close * 0.05), 2)
            else:
                stop = round(close * 0.95, 2)
        else:
            stop = None

        # 风险因素聚合
        risks: List[str] = []
        for f in (tech or {}).get("risk_factors", []) or []:
            if f not in risks:
                risks.append(f)
        if news and news.get("stance") == "偏空警惕":
            risks.append("全球资讯面偏空（资讯影响 %.1f）" % safe_float(news.get("news_impact")))
        if value and value.get("rating") == "low":
            risks.append("价值评级为低价值（不宜持有）")
        risks = risks[:4]

        # 可解释评估文本
        reasons: List[str] = []
        if tech:
            reasons.append("技术面评分 %d（%s）" % (round(tech_score), (tech.get("trend") or "震荡")))
            if tech.get("volume_trend"):
                reasons.append(tech["volume_trend"])
        if news and news.get("news_count", 0) > 0:
            reasons.append("全球资讯关联 %d 条，影响 %+.1f" % (
                news.get("news_count", 0), safe_float(news.get("news_impact")),
            ))
        if value and value.get("rating"):
            reasons.append("价值评级 %s" % value.get("rating_label", value["rating"]))
        explanation = "；".join(reasons) if reasons else "数据不足，以观望为主"

        return {
            "code": code,
            "name": name,
            "close": close,
            "tech_score": round(tech_score, 1),
            "news_count": (news or {}).get("news_count", 0),
            "news_impact": round(safe_float((news or {}).get("news_impact")), 2),
            "value_rating": (value or {}).get("rating"),
            "value_rating_label": (value or {}).get("rating_label"),
            "short_term": {"direction": short_dir, "score": round(short_score, 3)},
            "medium_term": {"direction": medium_dir, "score": round(medium_score, 3)},
            "support_levels": support,
            "resistance_levels": resistance,
            "stop_loss": stop,
            "risk_factors": risks,
            "explanation": explanation,
            "technical": tech,
            "news": news,
        }

    def _analyze_stocks(
        self, candidates: List[Dict[str, str]], degraded: bool = False
    ) -> List[Dict[str, Any]]:
        """并行分析个股池：技术面（线程池）+ 资讯/价值（异步一次采集）。"""
        if not candidates:
            return []
        codes = [c["code"] for c in candidates]

        # 资讯信号（一次采集，批量计算）
        news_map: Dict[str, Optional[Dict[str, Any]]] = {}
        try:
            from src.services.news_stock_link import NewsStockLinkEngine

            news_map = _run_async_safe(NewsStockLinkEngine().get_stock_signals(codes, lookback_hours=48))
        except Exception as exc:  # noqa: BLE001 - fail-open
            logger.warning("[MarketReview] 个股资讯信号批量获取失败: %s", exc)

        # 价值评级（Mongo 最新评估）
        value_map: Dict[str, Optional[Dict[str, Any]]] = {}
        try:
            from src.services.stock_value_service import StockValueService

            values = _run_async_safe(StockValueService().get_latest_assessments(codes))
            value_map = {v.get("code"): v for v in values if v.get("code")}
        except Exception as exc:  # noqa: BLE001 - fail-open
            logger.warning("[MarketReview] 个股价值评级获取失败: %s", exc)

        # 技术面（线程池并行）
        tech_map: Dict[str, Optional[Dict[str, Any]]] = {}
        with ThreadPoolExecutor(max_workers=STOCK_ANALYSIS_WORKERS) as pool:
            future_map = {pool.submit(self._analyze_stock_technical, c["code"]): c for c in candidates}
            for future in as_completed(future_map):
                cand = future_map[future]
                try:
                    tech_map[cand["code"]] = future.result()
                except Exception:  # noqa: BLE001 - 单股失败不影响整体
                    tech_map[cand["code"]] = None

        forecasts = []
        for cand in candidates:
            code, name = cand["code"], cand["name"]
            forecasts.append(self._build_stock_forecast(
                code, name, tech_map.get(code), news_map.get(code), value_map.get(code),
                degraded=degraded,
            ))
        # 排序：有技术面者优先，其次按 |短期得分| 降序
        forecasts.sort(key=lambda f: (f.get("close") or 0) > 0, reverse=True)
        forecasts.sort(key=lambda f: abs(f["short_term"]["score"]), reverse=True)
        return forecasts

    # ------------------------------------------------------------------
    # 综合报告
    # ------------------------------------------------------------------
    def _build_report(
        self,
        pre_market: Optional[Dict[str, Any]],
        index_technicals: List[Dict[str, Any]],
        sentiment: Dict[str, Any],
        stock_forecasts: List[Dict[str, Any]],
        collected_at: str,
        degraded_stock_pool: bool = False,
        degraded_reason: str = "",
    ) -> Dict[str, Any]:
        src = f"数据来源：akshare 新浪财经 / 腾讯行情 / 东方财富 / Yahoo Finance，采集时间：{collected_at}（北京时间）"

        # 一、市场研判部分：宏观指标 / 政策面 / 国际市场联动 / 市场情绪
        pre_report = (pre_market or {}).get("report") or {}
        market_assessment = pre_report.get("market_assessment") or {
            "title": "市场整体态势",
            "text": "开盘前综合研判尚未生成，请先运行开盘前市场分析。",
            "indicators": [],
        }
        sentiment_summary = self._build_sentiment_summary(sentiment)
        market_assessment = dict(market_assessment)
        market_assessment["sentiment"] = sentiment_summary

        # 二、MARKET REVIEW：隔夜全球市场回顾
        market_review = pre_report.get("global_market") or {
            "title": "全球市场表现",
            "sections": [{"heading": "数据缺失", "text": "隔夜全球市场回顾尚未生成，请先运行开盘前市场分析。"}],
        }

        # 三、大盘复盘：指数技术面 + 板块轮动 + 资金流向
        index_review = {
            "title": "大盘复盘（技术面）",
            "indices": index_technicals,
            "summary": self._build_index_summary(index_technicals),
            "sector_rotation": self._build_sector_rotation(pre_market),
        }

        # 四、个股分析预测
        stock_section = {
            "title": "个股分析预测",
            "stocks": stock_forecasts,
            "summary": self._build_stock_summary(
                stock_forecasts, degraded=degraded_stock_pool, degraded_reason=degraded_reason
            ),
            "degraded": degraded_stock_pool,
        }

        # 五、投资策略建议（整合）
        strategy = self._build_strategy(
            (pre_market or {}).get("risk_posture", "neutral"),
            safe_float((pre_market or {}).get("global_score")),
            index_technicals,
            stock_forecasts,
            sentiment,
        )

        # 六、风险提示
        risk_disclosure = pre_report.get("risk_disclosure") or {
            "title": "风险提示",
            "text": "数据不全，风险提示从略。",
            "items": [],
        }

        return {
            "collected_at": collected_at,
            "source": src,
            "market_assessment": market_assessment,
            "market_review": market_review,
            "index_review": index_review,
            "stock_section": stock_section,
            "strategy": strategy,
            "risk_disclosure": risk_disclosure,
        }

    @staticmethod
    def _build_sentiment_summary(sentiment: Dict[str, Any]) -> Dict[str, Any]:
        stats = sentiment.get("market_stats")
        margin = sentiment.get("margin")
        north = sentiment.get("northbound")
        parts: List[str] = []
        if stats:
            parts.append(
                "沪深京三市成交额 %.0f 亿，上涨 %d 家 / 下跌 %d 家 / 平盘 %d 家，涨停 %d 家 / 跌停 %d 家" % (
                    stats.get("total_amount", 0),
                    stats.get("up_count", 0),
                    stats.get("down_count", 0),
                    stats.get("flat_count", 0),
                    stats.get("limit_up_count", 0),
                    stats.get("limit_down_count", 0),
                )
            )
        if margin:
            parts.append(
                "融资融券余额 %.0f 亿元（%s）" % (margin.get("margin_balance", 0) / 1e8, margin.get("trade_date", ""))
            )
        if north is None:
            parts.append("北向资金数据暂不可用（数据源未开放），以成交额与融资融券替代监测")
        text = "；".join(parts) or "市场情绪指标暂不可用"
        return {"text": text, "market_stats": stats, "margin": margin, "northbound": north}

    @staticmethod
    def _build_index_summary(indices: List[Dict[str, Any]]) -> str:
        if not indices:
            return "指数技术面数据暂不可用。"
        lines = [_short_summary(i) for i in indices]
        avg_score = sum(safe_float(i.get("signal_score"), 50) for i in indices) / len(indices)
        tone = "整体偏强" if avg_score >= 60 else "整体偏弱" if avg_score <= 40 else "整体中性"
        return " ".join(lines) + f" 综合技术评分 {avg_score:.0f}，{tone}。"

    @staticmethod
    def _build_sector_rotation(pre_market: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        groups = (pre_market or {}).get("sector_groups") or []
        result: Dict[str, Any] = {}
        for g in groups:
            key = g.get("key")
            if key not in ("industry", "concept", "region"):
                continue
            result[key] = {
                "label": g.get("label", key),
                "top": (g.get("top") or [])[:5],
                "bottom": (g.get("bottom") or [])[:5],
            }
        return result

    @staticmethod
    def _build_stock_summary(
        forecasts: List[Dict[str, Any]],
        degraded: bool = False,
        degraded_reason: str = "",
    ) -> str:
        if not forecasts:
            return "暂无个股池数据，未能生成个股预测。"
        bullish = sum(1 for f in forecasts if f["short_term"]["direction"] == "看多")
        bearish = sum(1 for f in forecasts if f["short_term"]["direction"] == "看空")
        names = "、".join(f"{f['name'] or f['code']}({f['short_term']['direction']})" for f in forecasts[:5])
        text = f"共研判 {len(forecasts)} 只个股：短期看多 {bullish} 只、看空 {bearish} 只、震荡 {len(forecasts) - bullish - bearish} 只。代表标的：{names}。"
        if degraded:
            label = degraded_reason or "蓝筹技术面初筛"
            text += (
                f" 提示：个股池为空，本次为{label}"
                "（未含 AI 资讯与价值评级），结论仅供参考。"
            )
        return text

    @staticmethod
    def _build_strategy(
        posture: str,
        global_score: float,
        indices: List[Dict[str, Any]],
        forecasts: List[Dict[str, Any]],
        sentiment: Dict[str, Any],
    ) -> Dict[str, Any]:
        """整合投资策略：仓位 / 配置比例 / 重点方向 / 风险控制。"""
        posture_cn = {"risk_on": "偏多", "risk_off": "偏空", "neutral": "中性"}.get(posture, "中性")
        tech_avg = (
            sum(safe_float(i.get("signal_score"), 50) for i in indices) / len(indices)
            if indices else 50.0
        )
        bullish_count = sum(1 for f in forecasts if f["short_term"]["direction"] == "看多")
        total = len(forecasts) or 1

        if posture == "risk_on" and tech_avg >= 60:
            position = "积极（总仓位 70%-80%）"
            core, satellite, theme = 45, 35, 20
        elif posture == "risk_off" or tech_avg <= 40:
            position = "防御（总仓位 30%-40%）"
            core, satellite, theme = 60, 30, 10
        else:
            position = "均衡（总仓位 50%-60%）"
            core, satellite, theme = 50, 35, 15

        # 重点方向：短期看多个股所在方向优先
        focus = "、".join(f["name"] or f["code"] for f in forecasts if f["short_term"]["direction"] == "看多") or "以指数与板块研判为主"
        text = (
            f"外围姿态{posture_cn}（全球综合评分 {global_score:+.2f}），A 股技术面综合评分 {tech_avg:.0f}，"
            f"个股池短期看多占比 {bullish_count}/{total}。建议{position}：核心配置 {core}% + 卫星配置 {satellite}% "
            f"+ 主题配置 {theme}%。重点方向：{focus}。持仓个股严格执行止损纪律，跌破关键支撑或止损位坚决离场，"
            "避免在放量下跌与利空资讯共振时加仓。"
        )
        return {
            "title": "投资策略建议",
            "position": position,
            "allocation": {"core": core, "satellite": satellite, "theme": theme},
            "focus": focus,
            "text": text,
            "risk_control": [
                "单只个股止损位设为关键支撑下方 5% 或价值评估止损位，跌破即离场",
                "总仓位跟随外围姿态与技术面信号动态调整，避免满仓单一方向",
                "放量下跌、MACD 死叉与利空资讯共振时优先减仓，不做左侧抄底",
            ],
        }

    # ------------------------------------------------------------------
    # 持久化与对外接口
    # ------------------------------------------------------------------
    def _market_regime_for(self, record_date: date) -> Dict[str, Any]:
        """市场 regime 单一输出（与盯盘执行/台账共用口径，失败 fail-open）。"""
        try:
            from src.services.quant.market_regime import MarketRegimeService

            return MarketRegimeService().get_regime(record_date)
        except Exception as exc:  # noqa: BLE001 - regime 缺失不影响报告主体
            logger.warning("[MarketReview] regime 标注失败 %s: %s", record_date, exc)
            return {"regime": None, "label": "数据不足", "score": 0.0,
                    "confidence": 0.0, "fallback": True, "features": {}}

    def _get_by_date(self, record_date: date) -> Optional[MarketReviewAnalysis]:
        try:
            with self.db.get_session() as session:
                return session.execute(
                    select(MarketReviewAnalysis).where(MarketReviewAnalysis.record_date == record_date)
                ).scalar_one_or_none()
        except Exception as exc:  # noqa: BLE001
            logger.warning("[MarketReview] 查询记录失败: %s", exc)
            return None

    def get_latest(self, limit: int = 1) -> List[Dict[str, Any]]:
        try:
            with self.db.get_session() as session:
                rows = session.execute(
                    select(MarketReviewAnalysis).order_by(MarketReviewAnalysis.record_date.desc()).limit(limit)
                ).scalars().all()
                return [r.to_dict() for r in rows]
        except Exception as exc:  # noqa: BLE001
            logger.warning("[MarketReview] 读取最新报告失败: %s", exc)
            return []

    def run_analysis(
        self,
        record_date: Optional[date] = None,
        force: bool = False,
        as_of: Optional[str] = None,
        session: Optional[str] = None,
    ) -> Dict[str, Any]:
        """执行一次综合研判并持久化。

        同一交易日默认先盘前(pre_open)预判、收盘后(post_close)自动升级覆盖一次；
        高优先级 session 可覆盖低优先级记录（不改 record_date 唯一约束），force 允许任意覆盖。

        ``as_of`` 支持按**指定时点**生成研判（如 ``2026-09-26 09:19``），口径如实区分：
        - 今日时点：使用当前可得数据即时生成，标记 ``precision=live|eod``，**不落库**
          （避免用指定时点的报告覆盖当日台账）；
        - 历史时点：盘中截面不可回溯重建，只回放该交易日**已落库**的研判记录，标记
          ``precision=stored``；若无落库记录则明确报错，不伪造；
        - 未来时点：直接拒绝。
        """
        as_of_meta: Optional[Dict[str, Any]] = None
        if as_of:
            moment = _parse_as_of(as_of)
            now = _cn_now()
            if moment > now:
                raise MarketReviewAsOfError(
                    f"as_of 不能晚于当前时间（当前 {now.isoformat(timespec='seconds')}）"
                )
            precision = _as_of_precision(moment)
            if precision == "stored":
                day = moment.date()
                existing = self._get_by_date(day)
                if existing is None:
                    raise MarketReviewAsOfError(
                        f"{day.isoformat()} 无落库研判记录，历史盘中截面不可回溯重建"
                    )
                result = existing.to_dict()
                result["cached"] = True
                result["as_of"] = {
                    "requested": as_of,
                    "resolved": moment.isoformat(timespec="seconds"),
                    "precision": "stored",
                    "note": "历史盘中截面不可回溯，此处回放该交易日已落库的 EOD 研判记录。",
                }
                return result
            as_of_meta = {
                "requested": as_of,
                "resolved": moment.isoformat(timespec="seconds"),
                "precision": precision,
                "note": (
                    "该时点未形成独立数据截面：报告以当前可得数据（日线/快照/实时行情）生成，"
                    "并按该时点标注，不代表该时点的盘中快照。"
                ),
            }
            target_date = moment.date()
        else:
            target_date = record_date or today_cn()

        # 复盘时点：显式指定优先；否则按当前时刻推断（盘中默认按盘前口径，不误升级）。
        resolved_session = str(session or "").strip().lower()
        if resolved_session not in _REVIEW_SESSION_RANK:
            inferred, _ = _review_session_for(_cn_now())
            resolved_session = inferred or REVIEW_SESSION_PRE_OPEN

        if not force and as_of_meta is None:
            existing = self._get_by_date(target_date)
            if existing is not None:
                # 仅当新时点严格更新（盘后覆盖盘前）时才继续，否则返回缓存。
                if _session_rank(resolved_session) <= _session_rank(_session_of_record(existing)):
                    result = existing.to_dict()
                    result["cached"] = True
                    return result

        collected_at = _cn_now().isoformat(timespec="seconds")

        # 1) 复用开盘前研判（市场研判 + MARKET REVIEW）
        pre_market = None
        try:
            from src.services.pre_market_service import PreMarketAnalysisService

            latest = PreMarketAnalysisService(self.db).get_latest(limit=1)
            if latest:
                pre_market = latest[0]
        except Exception as exc:  # noqa: BLE001
            logger.warning("[MarketReview] 读取开盘前研判失败: %s", exc)

        # 2) 大盘复盘（指数技术面 + 市场情绪）
        index_technicals = self._collect_index_technicals()
        sentiment = {
            "market_stats": self._collect_market_stats(),
            "margin": self._collect_margin(),
            # 北向实时净买额已停发（仅留档），资金打分改用 main_capital（主力资金净流入）
            "northbound": self._collect_northbound(),
            "main_capital": self._collect_main_capital(),
        }

        # 3) 个股分析预测
        candidates = self._collect_stock_candidates()
        degraded_stock_pool = False
        degraded_reason = ""
        if not candidates:
            # 一级兜底：本地仓库全市场「流动性 + 技术面」初筛（保有横截面）
            candidates = self._select_warehouse_fallback_candidates()
            if candidates:
                degraded_reason = "全市场技术面初筛"
            else:
                # 二级兜底：仓库不可用（缺失 / 被刷新进程占用写锁）→ 固定蓝筹
                candidates = [
                    {"code": code, "name": name}
                    for code, name in BLUE_CHIP_FALLBACK_POOL
                ]
                degraded_reason = "蓝筹技术面初筛"
            degraded_stock_pool = True
            logger.warning(
                "[MarketReview] 个股池为空，降级为%s（%d 只）",
                degraded_reason,
                len(candidates),
            )
        stock_forecasts = self._analyze_stocks(candidates, degraded=degraded_stock_pool)

        posture = (pre_market or {}).get("risk_posture", "neutral")
        global_score = safe_float((pre_market or {}).get("global_score"))
        report = self._build_report(
            pre_market, index_technicals, sentiment, stock_forecasts, collected_at,
            degraded_stock_pool=degraded_stock_pool,
            degraded_reason=degraded_reason,
        )
        report["market_regime"] = self._market_regime_for(target_date)

        payload = {
            "record_date": target_date.isoformat(),
            "risk_posture": posture,
            "global_score": global_score,
            "report": report,
            "data_status": self._build_data_status(
                index_technicals, sentiment, stock_forecasts,
                degraded_stock_pool=degraded_stock_pool,
                degraded_reason=degraded_reason,
            ),
            "collected_at": collected_at,
            "review_session": resolved_session,
            "review_session_label": (
                "收盘后复盘" if resolved_session == REVIEW_SESSION_POST_CLOSE else "开盘前研判"
            ),
        }
        if as_of_meta is not None:
            payload["as_of"] = as_of_meta
            payload["record_date"] = target_date.isoformat()
            # 指定时点的即时研判不落库，避免覆盖当日台账（口径已在 as_of.note 中说明）
            payload["cached"] = False
            payload["persisted"] = False
            return payload

        try:
            with self.db.get_session() as session:
                if force:
                    existing = session.execute(
                        select(MarketReviewAnalysis).where(MarketReviewAnalysis.record_date == target_date)
                    ).scalar_one_or_none()
                    if existing is not None:
                        existing.risk_posture = posture
                        existing.global_score = global_score
                        existing.payload = json.dumps(payload, ensure_ascii=False, default=json_default)
                        session.commit()
                        session.refresh(existing)
                        result = existing.to_dict()
                        result["cached"] = False
                        return result
                row = MarketReviewAnalysis(
                    record_date=target_date,
                    risk_posture=posture,
                    global_score=global_score,
                    payload=json.dumps(payload, ensure_ascii=False, default=json_default),
                )
                session.add(row)
                session.commit()
                session.refresh(row)
                result = row.to_dict()
                result["cached"] = False
                return result
        except IntegrityError:
            existing = self._get_by_date(target_date)
            if existing is not None:
                result = existing.to_dict()
                result["cached"] = True
                return result
            raise

    @staticmethod
    def _build_data_status(
        index_technicals: List[Dict[str, Any]],
        sentiment: Dict[str, Any],
        stock_forecasts: List[Dict[str, Any]],
        degraded_stock_pool: bool = False,
        degraded_reason: str = "",
    ) -> Dict[str, Any]:
        missing: List[str] = []
        if len(index_technicals) < len(A_SHARE_INDICES):
            missing.append(
                "指数日线缺失：%s" % "、".join(
                    s["name"] for s in A_SHARE_INDICES
                    if not any(i.get("code") == s["symbol"] for i in index_technicals)
                )
            )
        if sentiment.get("market_stats") is None:
            missing.append("沪深京涨跌统计/成交额（数据源超时或不可用）")
        if sentiment.get("margin") is None:
            missing.append("融资融券余额（数据源不可用）")
        if sentiment.get("northbound") is None:
            missing.append("北向资金（数据源未开放，以成交额与融资融券替代监测）")
        if degraded_stock_pool:
            label = degraded_reason or "蓝筹技术面初筛"
            missing.append(
                f"个股池为空，已降级为{label}（未含 AI 资讯/价值评级，仅供参考）"
            )
        elif not stock_forecasts:
            missing.append("个股池为空（个股栏/持仓/资讯关联暂无数据）")
        overall = "ok" if not missing else "partial" if len(missing) < 4 else "unavailable"
        capital_sources = MarketReviewService._build_capital_sources(sentiment)
        return {"overall": overall, "missing": missing, "capital_sources": capital_sources}

    @staticmethod
    def _build_capital_sources(sentiment: Dict[str, Any]) -> Dict[str, Any]:
        """资金流向子源明细（2026-10-15 新增，便于线上定位取数问题，fail-open）。

        仅新增 ``capital_sources`` 键，不改动既有 ``overall`` / ``missing`` 的键名与语义。
        ``main_capital``（主力资金净流入）为北向停发后的替代子源；``northbound`` 保留
        结构但标注 ``discontinued``，仅留档、不参与打分。
        """
        # 北向：识别不到的净买额键名一律返回 None，不猜
        northbound_keys = (
            "成交净买额", "当日成交净买额", "净买额", "净流入", "当日净流入", "北向资金净流入",
        )
        north = sentiment.get("northbound")
        if isinstance(north, dict) and isinstance(north.get("latest"), dict):
            latest = north["latest"]
            trade_date = latest.get("交易日") or latest.get("日期") or latest.get("date")
            value_yi: Optional[float] = None
            for key in northbound_keys:
                if key not in latest:
                    continue
                raw = safe_float(latest.get(key), default=float("nan"))
                if raw != raw:
                    continue
                magnitude = abs(raw)
                if magnitude >= 1e8:
                    value_yi = round(raw / 1e8, 3)
                elif magnitude >= 1e4:
                    value_yi = round(raw / 1e4, 3)
                else:
                    value_yi = round(raw, 3)
                break
            northbound_status: Dict[str, Any] = {
                "ok": True,
                "source": str(north.get("source") or ""),
                "trade_date": str(trade_date) if trade_date is not None else None,
                "value_yi": value_yi,
                "discontinued": True,
                "note": "北向实时净买额已停发（2024-08 起），仅留档，不参与打分",
            }
        else:
            northbound_status = {
                "ok": False,
                "source": "",
                "trade_date": None,
                "value_yi": None,
                "error": "北向实时净买额已停发/无北向行",
                "discontinued": True,
                "note": "北向实时净买额已停发（2024-08 起），仅留档，不参与打分",
            }

        margin = sentiment.get("margin")
        if isinstance(margin, dict) and margin:
            margin_status: Dict[str, Any] = {
                "ok": True,
                "source": str(margin.get("source") or "akshare"),
                "trade_date": str(margin.get("trade_date") or "") or None,
            }
        else:
            margin_status = {
                "ok": False,
                "source": "",
                "trade_date": None,
                "error": "接口不可用",
            }

        # 主力资金净流入：北向的替代子源，接口已换算为亿元
        main_capital = sentiment.get("main_capital")
        if isinstance(main_capital, dict) and main_capital:
            net_yi = safe_float(main_capital.get("net_inflow_yi"), default=float("nan"))
            main_capital_status: Dict[str, Any] = {
                "ok": net_yi == net_yi,
                "source": str(main_capital.get("source") or ""),
                "trade_date": str(main_capital.get("trade_date") or "") or None,
                "value_yi": None if net_yi != net_yi else round(net_yi, 2),
            }
            if net_yi != net_yi:
                main_capital_status["error"] = "主力净流入字段缺失或非数值"
        else:
            main_capital_status = {
                "ok": False,
                "source": "",
                "trade_date": None,
                "value_yi": None,
                "error": "接口不可用",
            }
        return {
            "northbound": northbound_status,
            "margin": margin_status,
            "main_capital": main_capital_status,
        }

    # ------------------------------------------------------------------
    # 背景定时调度（交易日 08:05-09:30，晚于开盘前研判 5 分钟）
    # ------------------------------------------------------------------
    @staticmethod
    def is_enabled() -> bool:
        return os.getenv("MARKET_REVIEW_ENABLED", "true").strip().lower() not in {
            "0", "false", "no", "off",
        }

    def should_run_now(self, now: Optional[datetime] = None) -> Tuple[bool, str]:
        """交易日双时点判定：盘前 08:05-09:30 一次，盘后 15:05-16:30（或补跑）再升级覆盖一次。

        同一交易日盘前记录可被盘后复盘升级覆盖（session 优先级 pre_open < post_close）；
        同优先级已存在则跳过，保证 cron 高频探测下每个时点只跑一次。
        """
        from src.core.trading_calendar import is_market_open

        now = now or _cn_now()
        today = now.date()
        if not self.is_enabled():
            return False, "disabled"
        try:
            if not is_market_open("cn", today):
                return False, "not_trading_day"
        except Exception as exc:  # noqa: BLE001 - 交易日历异常时 fail-open 继续
            logger.warning("[MarketReview] 交易日判断失败，按交易日处理: %s", exc)

        target_session, timing = _review_session_for(now)
        if target_session is None:
            # before_window：当日数据未就绪；intraday：半日数据不可靠，均不跑。
            return False, timing

        existing = self._get_by_date(today)
        existing_rank = _session_rank(_session_of_record(existing)) if existing is not None else 0
        target_rank = _session_rank(target_session)
        if existing_rank >= target_rank:
            return False, "already_done"
        reason = "ready_post_close" if target_session == REVIEW_SESSION_POST_CLOSE else "ready"
        if timing == "catchup":
            reason = "catchup_post_close"
        # 已有盘前记录、当前要跑盘后 → 升级覆盖（session_upgrade），不是简单补缺失。
        if existing is not None and target_rank > existing_rank:
            reason = "session_upgrade" if timing != "catchup" else "catchup_post_close"
        return True, reason

    def start_background_scheduler(self, interval_seconds: int = 60) -> threading.Thread:
        """启动背景守护线程：窗口内每分钟检查一次，同一交易日只执行一次。"""
        def _loop() -> None:
            logger.info("[MarketReview] 开盘前综合研判调度线程已启动，窗口 08:05-09:30（交易日）")
            while True:
                try:
                    ok, reason = self.should_run_now()
                    if ok:
                        logger.info("[MarketReview] 到达综合研判窗口，开始执行")
                        try:
                            started = time.time()
                            result = self.run_analysis()
                            logger.info(
                                "[MarketReview] 综合研判完成 posture=%s score=%+.2f 指数=%d 个股=%d 耗时=%.0fs",
                                result.get("risk_posture"),
                                result.get("global_score"),
                                len((result.get("report") or {}).get("index_review", {}).get("indices", []) or []),
                                len((result.get("report") or {}).get("stock_section", {}).get("stocks", []) or []),
                                time.time() - started,
                            )
                        except Exception as exc:  # noqa: BLE001
                            logger.exception("[MarketReview] 综合研判执行失败: %s", exc)
                    elif reason not in ("outside_window", "already_done"):
                        logger.debug("[MarketReview] 本轮跳过，原因=%s", reason)
                except Exception:  # noqa: BLE001 - 调度循环永不退出
                    logger.exception("[MarketReview] 调度检查异常")
                time.sleep(interval_seconds)

        thread = threading.Thread(target=_loop, daemon=True, name="market-review-scheduler")
        thread.start()
        return thread


if __name__ == "__main__":
    """独立进程入口：供 cron / systemd timer 调用，替代 API 进程内的调度线程。

    2026-10-14 起大盘复盘不再在 API 进程内跑（见 ``api/app.py`` 启动段的说明）：
    该复盘会经 ``get_market_stats()`` 在东财受限时回退到新浪全市场分页抓取
    （约 70 页 / 1 分钟），在 API 进程内执行会直接打满小规格机器。

    注意落库目标与 ``main.py --market-review`` **不同**：这里走
    ``MarketReviewService.run_analysis()``，写 ``MarketReviewAnalysis`` 表，
    也就是 ``GET /api/v1/market-review/latest``（开盘前综合研判面板）读取的那张表；
    ``main.py --market-review`` 走 core ``run_market_review()``，只写
    ``analysis_history``。两者不可互换。

    用法：
      python -m src.services.market_review_service              # 按窗口判定后执行
      python -m src.services.market_review_service --session post_close  # 指定盘后时点
      python -m src.services.market_review_service --force      # 忽略窗口/已复盘，强制重算
      python -m src.services.market_review_service --check      # 只打印判定结果，不执行
    """
    import sys

    from src.config import get_config
    from src.core.market_review_lock import (
        release_market_review_lock,
        try_acquire_market_review_lock,
    )

    logging.basicConfig(level=logging.INFO)
    argv = sys.argv[1:]
    service = MarketReviewService()

    requested_session: Optional[str] = None
    if "--session" in argv:
        idx = argv.index("--session")
        if idx + 1 < len(argv):
            requested_session = argv[idx + 1].strip().lower()

    if "--check" in argv:
        should_run, reason = service.should_run_now()
        target, timing = _review_session_for(_cn_now())
        print(
            json.dumps(
                {
                    "should_run": should_run,
                    "reason": reason,
                    "session": requested_session or target,
                    "timing": timing,
                },
                ensure_ascii=False,
            )
        )
        raise SystemExit(0)

    if "--force" not in argv:
        should_run, reason = service.should_run_now()
        if not should_run:
            logger.info("[MarketReview] 跳过本次执行，原因=%s", reason)
            print(json.dumps({"skipped": True, "reason": reason}, ensure_ascii=False))
            raise SystemExit(0)

    # 与 API 手动触发共用同一把锁：cron 与页面按钮不会并发跑两份全市场复盘。
    lock_token = try_acquire_market_review_lock(get_config())
    if lock_token is None:
        logger.warning("[MarketReview] 已有大盘复盘在执行中，跳过本次执行")
        print(json.dumps({"skipped": True, "reason": "already_running"}, ensure_ascii=False))
        raise SystemExit(0)

    started = time.time()
    try:
        result = service.run_analysis(force="--force" in argv, session=requested_session)
    finally:
        release_market_review_lock(lock_token)
    print(
        json.dumps(
            {
                "cached": bool(result.get("cached")),
                "record_date": str(result.get("record_date") or ""),
                "review_session": (result.get("report") or {}).get("review_session")
                or result.get("review_session"),
                "elapsed_seconds": round(time.time() - started, 1),
            },
            ensure_ascii=False,
            default=str,
        )
    )
