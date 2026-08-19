# -*- coding: utf-8 -*-
"""
持仓风险历史对比 / 市场趋势评级 / 个股行业归属

对应前端 utils/positionRiskHistory.ts 的纯函数算法（后端权威实现，带缓存）：
1. analyze_risk_history   — 历史类似案例对比 + 极端统计（恐慌日样本、后 5 日表现）
2. analyze_market_trend   — 近 5/20 日涨跌与趋势评级
3. get_stock_industry     — 个股所属行业（efinance get_belong_board，24h 内存缓存）

K 线数据由调用方传入（复用 api/v1/endpoints/kline.py 的缓存+重试链路）。
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

# ────────────────────────────────────────────────────────────────────────────
# 历史类似案例对比 + 市场趋势（纯函数，与前端 TS 实现保持行为一致）
# ────────────────────────────────────────────────────────────────────────────

_FORWARD_WINDOW = 5
_FALLBACK_THRESHOLD = -5.0


def _daily_pct(bars: List[Dict[str, Any]], i: int) -> Optional[float]:
    """当日涨跌幅：优先 pct_chg 字段，缺失时用相邻收盘价计算。"""
    if i < 0 or i >= len(bars):
        return None
    bar = bars[i]
    pct_chg = bar.get("pct_chg")
    if pct_chg is not None and isinstance(pct_chg, (int, float)) and _is_finite(pct_chg):
        return float(pct_chg)
    prev_close = bars[i - 1].get("close") if i > 0 else None
    close = bar.get("close")
    if not prev_close or not close or prev_close <= 0 or close <= 0:
        return None
    return (float(close) - float(prev_close)) / float(prev_close) * 100.0


def _is_finite(v: Any) -> bool:
    try:
        return float(v) == float(v)  # NaN 不等自身
    except (TypeError, ValueError):
        return False


def analyze_risk_history(bars: List[Dict[str, Any]], current_loss_pct: float) -> Dict[str, Any]:
    """历史类似案例对比 + 极端统计（恐慌日样本、后 5 日平均涨跌/上涨概率、最大单日跌幅/回撤）。"""
    closes = [float(b["close"]) for b in bars if b.get("close") is not None and float(b["close"]) > 0]
    result: Dict[str, Any] = {
        "sample_count": 0,
        "forward_avg_pct": None,
        "forward_win_rate": None,
        "used_fallback_threshold": False,
        "max_single_day_drop": None,
        "max_drawdown": None,
    }
    if len(bars) < 5:
        return result

    # 历史最大单日跌幅
    max_drop: Optional[float] = None
    for i in range(1, len(bars)):
        pct = _daily_pct(bars, i)
        if pct is not None and (max_drop is None or pct < max_drop):
            max_drop = pct
    if max_drop is not None:
        result["max_single_day_drop"] = round(max_drop, 2)

    # 历史最大回撤（收盘价序列）
    peak = float("-inf")
    max_drawdown: Optional[float] = None
    for c in closes:
        if c > peak:
            peak = c
        dd = (c - peak) / peak * 100.0 if peak > 0 else 0.0
        if max_drawdown is None or dd < max_drawdown:
            max_drawdown = dd
    if max_drawdown is not None:
        result["max_drawdown"] = round(max_drawdown, 2)

    def collect(threshold: float) -> List[float]:
        cases: List[float] = []
        for i in range(1, len(bars) - _FORWARD_WINDOW):
            pct = _daily_pct(bars, i)
            if pct is None or pct > threshold:
                continue
            start = bars[i].get("close")
            end = bars[i + _FORWARD_WINDOW].get("close")
            if start is None or end is None or float(start) <= 0:
                continue
            cases.append((float(end) - float(start)) / float(start) * 100.0)
        return cases

    threshold = float(current_loss_pct)
    used_fallback = False
    cases = collect(threshold)
    if len(cases) < 3:
        fallback_cases = collect(_FALLBACK_THRESHOLD)
        if len(fallback_cases) > len(cases):
            cases = fallback_cases
            used_fallback = True
            threshold = _FALLBACK_THRESHOLD

    if cases:
        avg = sum(cases) / len(cases)
        win = sum(1 for v in cases if v > 0) / len(cases)
        result["sample_count"] = len(cases)
        result["forward_avg_pct"] = round(avg, 2)
        result["forward_win_rate"] = round(win * 100)
        result["used_fallback_threshold"] = used_fallback
    return result


def analyze_market_trend(bars: List[Dict[str, Any]]) -> Dict[str, Any]:
    """市场趋势：近 5/20 日涨跌与评级（1 强势上行 ~ 5 深度下行）。"""
    closes = [float(b["close"]) for b in bars if b.get("close") is not None and float(b["close"]) > 0]

    def pct(offset: int) -> Optional[float]:
        if len(closes) < offset + 1:
            return None
        base = closes[len(closes) - 1 - offset]
        last = closes[-1]
        if base <= 0:
            return None
        return (last - base) / base * 100.0

    pct5d = pct(5)
    pct20d = pct(20)

    trend_level = 3
    trend_label = "震荡"
    if pct5d is not None and pct20d is not None:
        if pct5d <= -3 or pct20d <= -5:
            trend_level = 5
            trend_label = "深度下行"
        elif pct5d <= -1.5 or pct20d <= -2.5:
            trend_level = 4
            trend_label = "走弱"
        elif pct5d >= 2 and pct20d >= 3:
            trend_level = 1
            trend_label = "强势上行"
        elif pct5d >= 1 or pct20d >= 2:
            trend_level = 2
            trend_label = "温和上行"
    elif pct5d is not None and pct5d <= -1.5:
        trend_level = 4
        trend_label = "走弱"

    return {
        "pct5d": round(pct5d, 2) if pct5d is not None else None,
        "pct20d": round(pct20d, 2) if pct20d is not None else None,
        "trend_level": trend_level,
        "trend_label": trend_label,
    }


# ────────────────────────────────────────────────────────────────────────────
# 个股行业归属（efinance get_belong_board + 24h 内存缓存）
# ────────────────────────────────────────────────────────────────────────────

_INDUSTRY_CACHE: Dict[str, Tuple[float, Optional[Dict[str, Any]]]] = {}
_INDUSTRY_CACHE_LOCK = threading.RLock()
_INDUSTRY_CACHE_TTL = 24 * 3600  # 行业归属变化极低频

# 常见风格/主题/指数类板块（非行业），用于从 get_belong_board 结果中过滤行业候选
_CONCEPT_KEYWORDS = (
    "MSCI", "富时", "标普", "沪股通", "深股通", "沪港通", "深港通", "融资融券", "转融券",
    "大盘股", "中盘股", "小盘股", "百元股", "权重股", "低价股", "高价股", "基金重仓",
    "社保重仓", "QFII", "机构重仓", "预盈预增", "预亏预减", "破净", "高送转", "次新股",
    "送转预期", "股权激励", "回购", "举牌", "壳资源", "债转股", "独角兽", "苹果概念",
    "华为概念", "5G", "区块链", "国企改革", "央企", "一带一路", "雄安新区", "创投",
    "AH股", "AB股", "上证180", "上证380", "上证50", "沪深300", "中证500", "中证1000",
    "科创板", "创业板综", "深证100", "深证成指", "央视50", "行业龙头", "白马股",
    "高股息", "含H股", "参股金融", "金融改革", "土地流转", "沪伦通", "CDR",
    "标普道琼斯A股", "富时罗素概念", "转融券标的", "融资融券标的", "HS300",
    "标准普尔", "小盘价值", "长江三角", "破增发", "含B股", "恒生指数", "深股通标的",
    "沪股通标的", "基金重仓股", "社保重仓股", "机构重仓股",
)

# 个股行业名 ↔ 板块榜名 常见别名（归一化后仍不一致时才需要），统一映射到规范形
_INDUSTRY_ALIASES = {
    "白酒": "酿酒",
}


def _classify_board(name: str) -> str:
    """将 get_belong_board 返回的板块名分类为 industry / concept / region。"""
    if name.endswith("板块"):
        return "region"
    if name.endswith("概念"):
        return "concept"
    for kw in _CONCEPT_KEYWORDS:
        if kw in name:
            return "concept"
    return "industry"


def _normalize_industry_name(name: str) -> str:
    """归一化板块名：去 Ⅰ/Ⅱ/Ⅲ 级别后缀、去 行业/板块/概念 后缀、去空白。"""
    n = name.strip()
    for suffix in ("Ⅰ", "Ⅱ", "Ⅲ", "行业", "板块", "概念"):
        if n.endswith(suffix):
            n = n[: -len(suffix)]
    return n.replace(" ", "").replace("　", "")


def _industry_candidates(raw_rows: List[Dict[str, Any]]) -> Dict[str, Any]:
    """从 get_belong_board 原始行中提取行业候选，返回结构化信息。"""
    industries: List[str] = []
    regions: List[str] = []
    concepts: List[str] = []
    for row in raw_rows:
        name = str(row.get("板块名称") or "").strip()
        if not name:
            continue
        kind = _classify_board(name)
        if kind == "industry":
            industries.append(name)
        elif kind == "region":
            regions.append(name)
        else:
            concepts.append(name)

    # 主行业：优先取不带级别后缀的一级行业（与板块榜命名空间更接近），否则取最具体的 Ⅲ/Ⅱ 子行业
    primary: Optional[str] = None
    leveled = [n for n in industries if any(s in n for s in ("Ⅰ", "Ⅱ", "Ⅲ"))]
    top_level = [n for n in industries if n not in leveled]
    if top_level:
        primary = top_level[0]
    elif leveled:
        primary = leveled[0]
    return {
        "industries": industries,
        "primary_industry": primary,
        "regions": regions,
        "concepts": concepts,
    }


def get_stock_industry(stock_code: str) -> Optional[Dict[str, Any]]:
    """获取个股所属行业（efinance get_belong_board），24h 内存缓存。

    返回 None 表示外部数据源不可用（降级为前端仅展示行业名）。
    """
    cache_key = stock_code.strip().upper()
    now = _now()
    with _INDUSTRY_CACHE_LOCK:
        cached = _INDUSTRY_CACHE.get(cache_key)
        if cached is not None and now - cached[0] < _INDUSTRY_CACHE_TTL:
            return cached[1]

    try:
        import efinance as ef

        df = ef.stock.get_belong_board(cache_key)
        if df is None or getattr(df, "empty", True):
            logger.warning("[行业归属] %s 无板块数据", cache_key)
            result = None
        else:
            rows = df.to_dict("records")
            result = _industry_candidates(rows)
            result["source"] = "efinance"
            logger.info(
                "[行业归属] %s 行业=%s 主行业=%s",
                cache_key,
                result["industries"][:3],
                result.get("primary_industry"),
            )
    except Exception as exc:  # noqa: BLE001 - 外部数据源异常时降级
        logger.warning("[行业归属] %s 获取失败: %s", cache_key, exc)
        result = None

    with _INDUSTRY_CACHE_LOCK:
        _INDUSTRY_CACHE[cache_key] = (now, result)
    return result


def _now() -> float:
    import time

    return time.time()


# 供单测直接使用的归一化/别名接口
def industry_match_key(name: str) -> str:
    """归一化 + 别名转换，用于与板块榜名做精确匹配。"""
    key = _normalize_industry_name(name)
    return _INDUSTRY_ALIASES.get(key, key)
