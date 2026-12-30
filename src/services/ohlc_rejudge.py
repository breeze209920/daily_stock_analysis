# -*- coding: utf-8 -*-
"""9:25 盘面重判（Open-anchored Rejudge）与先验失准门控。

设计目标（对应 ``OHLC四价盘面重判与实时动态增强方案_2026-12-29.md``）
--------------------------------------------------------------------
固定四价预测在 T-1 盘后生成，无法吸收隔夜信息与 T 日集合竞价缺口；一旦开盘价
偏离预测开盘，最高/最低/收盘会整体平移。本模块把「预测当天四价」改成
「以已实现开盘价为硬锚的条件重估」：

    1. ``confirm_open``   开盘价确认：trade_date / open>0 / 涨跌停内 / 新鲜度；
    2. ``prior_gate``     先验失准门控：开盘偏差 + 最近 N 期收盘 MAPE → 先验权重 λ；
                          门控不通过时 λ=0，固定预测只作对照，不参与当日数值；
    3. ``rejudge_v1``     9:25 重判 v1：O 为已实现事实，H/L/C 以 O 为锚，由缺口、
                          竞价强度、波动率状态、主力吸筹区间、板块/大盘共同重估；
    4. ``roll_update``    盘中滚动：剩余半振幅随进度收缩，已实现极值一侧绝不收缩，
                          收盘估计向最新价收敛。

纪律
----
· 纯函数、无 I/O、无全局状态；所有输入由调用方注入，便于单测与属性测试；
· 每个修正都有上下界并写入 ``contributions``，可解释、可回滚；
· 代理数据（如由实时行情推算的竞价形态、盘中临时日线）只以减半权重参与，
  且压低置信度上限，绝不冒充真实数据；
· 所有阈值是冷启动先验（需由台账 walk-forward 校准），不是已验证结论；
· 本模块输出是条件估计，不构成收益承诺。
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Mapping, Optional, Sequence

REJUDGE_VERSION = "rejudge-v1"

#: 冷启动默认 ATR（%）：日线不可得时使用，并在结果里显式标注来源
DEFAULT_ATR_PCT = 2.0

#: 先验门控默认阈值（%）：均为初始值，需由历史台账校准
GATE_BASE_WEIGHT = 0.5
GATE_TAU_GAP = 1.5
GATE_TAU_MAPE = 1.5
GATE_MAPE_FLOOR = 1.5
GATE_GAP_FAIL_PCT = 2.0
GATE_MAPE_FAIL_PCT = 2.5

#: 置信度封顶
CONF_CAP_REAL_AUCTION = 0.85
CONF_CAP_PROXY_AUCTION = 0.60

#: 单因子振幅乘子边界（合成后另夹在 0.70–1.35）
_AMP_FACTOR_LO = 0.85
_AMP_FACTOR_HI = 1.15
_AMP_TOTAL_LO = 0.70
_AMP_TOTAL_HI = 1.35

#: 漂移占比边界
_DRIFT_LO = -0.35
_DRIFT_HI = 0.35

#: 隔夜外盘证据的区域标签（与 overnight_context / 盘前分组一致）
_OVERNIGHT_REGION_LABELS = {
    "us": "美股",
    "hk": "港股",
    "jp": "日股",
    "kr": "韩股",
    "eu": "欧股",
}


def _num(value: Any) -> Optional[float]:
    """有限数值；bool / 非数值 / NaN / Inf 一律视为缺失。"""
    if isinstance(value, bool) or value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _pos(value: Any) -> Optional[float]:
    out = _num(value)
    return out if (out is not None and out > 0) else None


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _snap(value: float, tick: float) -> float:
    """按最小价位对齐（四舍五入到 tick 整数倍）；tick 非法时按 0.01。"""
    step = tick if (isinstance(tick, (int, float)) and tick > 0) else 0.01
    return round(round(float(value) / step) * step, 4)


def _round(value: Optional[float], digits: int = 3) -> Optional[float]:
    if value is None:
        return None
    return round(float(value), digits)


# ---------------------------------------------------------------------------
# 1. 开盘价确认
# ---------------------------------------------------------------------------

def confirm_open(
    quote: Mapping[str, Any],
    *,
    expected_trade_date: Optional[str] = None,
    limit_up: Optional[float] = None,
    limit_down: Optional[float] = None,
    stale_after_seconds: float = 60.0,
) -> Dict[str, Any]:
    """校验 9:25 后的开盘价是否可作为「已实现事实」。

    必须同时满足：open 为正有限数；提供期望交易日时行情必须带 trade_date
    且与之相等（缺失视为无法确认，不通过）；open 落在当日涨跌停区间内（若提供）；
    行情年龄不超过阈值（若提供）。任一不满足则 ``confirmed=False``，调用方应保持
    「开盘价待确认」，不得输出重判结果。
    """
    q = quote or {}
    open_price = _pos(q.get("open"))
    if open_price is None:
        open_price = _pos(q.get("open_price"))
    trade_date = str(q.get("trade_date") or q.get("date") or "")[:10] or None
    expected = str(expected_trade_date)[:10] if expected_trade_date else None

    checks: List[Dict[str, Any]] = []

    def _add(key: str, passed: bool, detail: str) -> None:
        checks.append({"key": key, "passed": bool(passed), "detail": detail})

    _add("open_positive", open_price is not None,
         "开盘价有效" if open_price is not None else "开盘价缺失或非正")

    if expected is None:
        _add("trade_date_match", True, "未提供期望交易日，跳过日期比对")
    elif trade_date is None:
        _add("trade_date_match", False, "行情缺少交易日，无法确认开盘价归属")
    else:
        _add("trade_date_match", trade_date == expected,
             "行情交易日 %s 与期望交易日 %s %s" % (
                 trade_date, expected, "一致" if trade_date == expected else "不一致"))

    if open_price is not None and limit_up is not None and limit_down is not None:
        in_band = float(limit_down) <= open_price <= float(limit_up)
        _add("price_limit", in_band,
             "开盘价 %s 在涨跌停区间 [%s, %s] 内" % (open_price, limit_down, limit_up)
             if in_band else "开盘价 %s 超出涨跌停区间 [%s, %s]" % (open_price, limit_down, limit_up))
    else:
        _add("price_limit", True, "涨跌停规则不可用，跳过区间校验")

    age = _num(q.get("quote_age_ms"))
    if age is None:
        age = _num(q.get("stale_seconds"))
        age_ms = age * 1000.0 if age is not None else None
    else:
        age_ms = age
    if age_ms is None:
        _add("freshness", True, "行情时间戳缺失，跳过新鲜度校验")
    else:
        fresh = age_ms <= float(stale_after_seconds) * 1000.0
        _add("freshness", fresh,
             "行情年龄 %.1fs %s %.0fs 阈值" % (
                 age_ms / 1000.0, "≤" if fresh else ">", stale_after_seconds))

    reasons = [c["detail"] for c in checks if not c["passed"]]
    return {
        "confirmed": not reasons,
        "open": open_price,
        "trade_date": trade_date,
        "checks": checks,
        "reasons": reasons,
    }


# ---------------------------------------------------------------------------
# 2. 先验失准门控
# ---------------------------------------------------------------------------

def prior_gate(
    *,
    open_price: Any,
    pred_open: Any = None,
    pred_high: Any = None,
    pred_low: Any = None,
    recent_mape_pct: Any = None,
    base_weight: float = GATE_BASE_WEIGHT,
    tau_gap: float = GATE_TAU_GAP,
    tau_mape: float = GATE_TAU_MAPE,
    mape_floor: float = GATE_MAPE_FLOOR,
    gap_fail_pct: float = GATE_GAP_FAIL_PCT,
    mape_fail_pct: float = GATE_MAPE_FAIL_PCT,
) -> Dict[str, Any]:
    """给固定预测先验打分：返回先验权重 λ ∈ {0, 0.25, 0.5} 与门控状态。

    规则（初始值，待校准）：
      · 开盘偏差 ``gap_err = |O − P_open| / P_open × 100%``；
      · ``gap_err ≥ 2.0%`` 或最近 N 期收盘 MAPE ``≥ 2.5%`` → 先验失准，λ = 0；
      · 否则 ``λ = λ_base × exp(−gap_err/1.5) × exp(−max(0, mape − 1.5)/1.5)``，
        并离散化为 {0, 0.25, 0.5}（避免伪精确）。
    """
    o = _pos(open_price)
    p_open = _pos(pred_open)
    p_high = _pos(pred_high)
    p_low = _pos(pred_low)
    mape = _num(recent_mape_pct)
    if mape is not None and mape < 0:
        mape = None

    if o is None or p_open is None:
        return {
            "status": "unavailable",
            "weight": 0.0,
            "gap_err_pct": None,
            "recent_mape_pct": _round(mape, 2),
            "prior_band": [p_low, p_high] if (p_low is not None and p_high is not None) else None,
            "reasons": ["缺少开盘价或固定预测开盘，无法评估先验"],
            "note": "先验不可评估，当日四价由盘面重判给出",
        }

    gap_err = abs(o - p_open) / p_open * 100.0
    reasons: List[str] = []
    if gap_err >= float(gap_fail_pct):
        reasons.append("开盘偏差 %.2f%% ≥ %.1f%%" % (gap_err, gap_fail_pct))
    if mape is not None and mape >= float(mape_fail_pct):
        reasons.append("近 N 期收盘 MAPE %.2f%% ≥ %.1f%%" % (mape, mape_fail_pct))

    if reasons:
        return {
            "status": "failed",
            "weight": 0.0,
            "gap_err_pct": _round(gap_err, 2),
            "recent_mape_pct": _round(mape, 2),
            "prior_band": [p_low, p_high] if (p_low is not None and p_high is not None) else None,
            "reasons": reasons,
            "note": "固定预测先验失准：权重归零，仅作对照，当日四价由盘面重判给出",
        }

    raw = float(base_weight) * math.exp(-gap_err / float(tau_gap))
    if mape is not None:
        raw *= math.exp(-max(0.0, mape - float(mape_floor)) / float(tau_mape))
    if raw < 0.125:
        weight = 0.0
    elif raw < 0.375:
        weight = 0.25
    else:
        weight = 0.5
    note = ("先验门控通过：权重 %.2f（开盘偏差 %.2f%%%s）" % (
        weight, gap_err, "，近 N 期 MAPE %.2f%%" % mape if mape is not None else ""))
    if weight == 0.0:
        note = "先验门控通过但权重不足，先验不参与数值（开盘偏差 %.2f%%）" % gap_err
    return {
        "status": "passed",
        "weight": weight,
        "gap_err_pct": _round(gap_err, 2),
        "recent_mape_pct": _round(mape, 2),
        "prior_band": [p_low, p_high] if (p_low is not None and p_high is not None) else None,
        "reasons": [],
        "note": note,
    }


# ---------------------------------------------------------------------------
# 3. 9:25 盘面重判 v1
# ---------------------------------------------------------------------------

def _auction_summary(auction: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """把竞价证据整理成统一口径（缺字段为 None，不臆造）。"""
    a = dict(auction or {}) if isinstance(auction, Mapping) else {}
    bp = _num(a.get("buy_pressure_ratio"))
    p2 = _num(a.get("phase2_ratio"))
    vrp = _num(a.get("volume_ratio_vs_prev"))
    ptype = str(a.get("pattern_type") or "neutral").lower()
    if ptype not in ("bullish", "bearish", "neutral"):
        ptype = "neutral"
    is_fallback = bool(a.get("is_fallback", False))
    has_any = bool(a) and any(v is not None for v in (bp, p2, vrp)) or bool(a.get("pattern"))
    level = "missing" if not has_any else ("proxy" if is_fallback else "real")
    return {
        "present": has_any,
        "level": level,
        "buy_pressure_ratio": bp,
        "phase2_ratio": p2,
        "volume_ratio_vs_prev": vrp,
        "pattern": a.get("pattern"),
        "pattern_label": a.get("pattern_label") or a.get("pattern"),
        "pattern_type": ptype,
        "is_fallback": is_fallback,
        "source": a.get("data_source"),
    }


def _archetype(
    *, gap_pct: float, auction: Mapping[str, Any], open_price: float,
    pred_high: Optional[float], pred_low: Optional[float],
) -> Dict[str, Any]:
    """日内路径形态分类（规则先验，系数待台账校准）。"""
    bp = auction.get("buy_pressure_ratio")
    p2 = auction.get("phase2_ratio")
    vrp = auction.get("volume_ratio_vs_prev")
    bearish = auction.get("pattern_type") == "bearish" or (bp is not None and bp <= 0.35)
    strong_bull = (auction.get("pattern_type") == "bullish" or (bp is not None and bp >= 0.6)) \
        and (p2 is None or p2 >= 0.7) and not bearish
    shrink = vrp is not None and vrp <= 0.6

    if gap_pct > 1.0:
        if bearish:
            return _arch("high_open_fade", "高开冲高回落", 0.55, 0.55, -0.15,
                         "高开且竞价偏空（卖压形态或买盘比≤0.35）")
        if strong_bull:
            return _arch("high_open_strong", "高开走强", 0.55, 0.35, 0.15,
                         "高开且竞价强（买盘比≥0.6、9:20 后量占比≥0.7）")
        return _arch("high_open_range", "高开震荡", 0.55, 0.45, 0.0,
                     "高开但竞价证据不足，按对称震荡处理")
    if gap_pct < -1.0:
        if bearish:
            return _arch("low_open_weak", "低开续跌", 0.40, 0.60, -0.20,
                         "低开且竞价偏空（卖压形态或买盘比≤0.35）")
        if shrink:
            return _arch("low_open_reversal", "低开反包/洗盘", 0.55, 0.45, 0.05,
                         "低开但竞价缩量（竞价量/昨量≤0.6），抛压衰竭")
        return _arch("low_open_range", "低开震荡", 0.50, 0.55, -0.05,
                     "低开且无明确竞价方向")
    if pred_high is not None and open_price > pred_high:
        return _arch("break_up", "趋势上破", 0.60, 0.40, 0.20,
                     "开盘已在固定预测区间上方")
    if pred_low is not None and open_price < pred_low:
        return _arch("break_down", "趋势下破", 0.40, 0.60, -0.20,
                     "开盘已在固定预测区间下方")
    return _arch("flat_range", "平开震荡", 0.50, 0.50, 0.0,
                 "开盘缺口在 ±1% 内且无区间突破")


def _arch(key: str, label: str, up: float, dn: float, drift: float, basis: str) -> Dict[str, Any]:
    return {"key": key, "label": label, "up_frac": up, "dn_frac": dn,
            "drift_frac": drift, "basis": basis}


def _accumulation_adjustment(
    accumulation: Optional[Mapping[str, Any]], open_price: float,
) -> Dict[str, Any]:
    """主力吸筹修正：区间作为候选支撑/压力，按位置施加有界修正。

    权重：medium/strong 且新鲜且非临时且非早期信号 → 1.0；否则 0.5（weak / 早期信号 /
    as_of 过旧 / 盘中临时日线均视为较弱证据）。
    """
    acc = dict(accumulation or {}) if isinstance(accumulation, Mapping) else {}
    low = _pos(acc.get("low"))
    high = _pos(acc.get("high"))
    status = str(acc.get("status") or "active").lower()
    if not acc or low is None or high is None or high < low or status != "active":
        return {"applied": False, "position": None, "weight": 0.0,
                "up_mult": 1.0, "dn_mult": 1.0, "drift_delta": 0.0, "drift_mult": 1.0,
                "evidence_level": "缺失", "text": "无活跃吸筹区间，吸筹因子不参与"}

    grade = str(acc.get("grade") or "").lower()
    fresh = acc.get("as_of_fresh", True) is not False
    provisional = bool(acc.get("provisional", False))
    early = bool(acc.get("early", False))
    weight = 1.0 if grade in ("medium", "strong") else 0.5
    if early or not fresh or provisional:
        weight *= 0.5
    weight = max(0.25, weight)
    level = "代理" if (provisional or not fresh) else "真实"
    suffix = ("（盘中临时日线，更新中）" if (provisional or not fresh)
              else ("（早期信号，弱证据）" if early else ""))

    if low * 0.99 <= open_price <= high:
        return {"applied": True, "position": "inside", "weight": round(weight, 3),
                "up_mult": 1.0, "dn_mult": round(1.0 - 0.15 * weight, 4),
                "drift_delta": round(0.08 * weight, 4), "drift_mult": 1.0,
                "evidence_level": level,
                "text": "开盘位于吸筹区间内（区间视为支撑，下沿占比收紧、收盘向区间中枢回归）" + suffix}
    if open_price > high:
        return {"applied": True, "position": "above", "weight": round(weight, 3),
                "up_mult": round(1.0 + 0.10 * weight, 4), "dn_mult": 1.0,
                "drift_delta": 0.0, "drift_mult": round(1.0 - 0.5 * weight, 4),
                "evidence_level": level,
                "text": "开盘已上破吸筹区间上沿（不再视为压力，上沿占比放宽但收盘漂移收敛）" + suffix}
    return {"applied": True, "position": "below", "weight": round(weight, 3),
            "up_mult": 1.0, "dn_mult": round(1.0 + 0.15 * weight, 4),
            "drift_delta": round(-0.15 * weight, 4), "drift_mult": 1.0,
            "evidence_level": level,
            "text": "开盘已跌破吸筹区间下沿（区间结构失效，下沿占比放宽、收盘漂移转负）" + suffix}


def _market_summary(market: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """整理市场与板块输入：实时大盘/板块优先，隔夜外盘仅作后备。

    ``overnight_score`` 来自 ``overnight_context.apply_overnight_market`` 生成的
    ``market`` 补丁；``overnight`` 明细用于证据层展示。只有当实时大盘与实时
    板块涨跌都缺失时，隔夜分才参与市场修正（``basis == "overnight"``），否则
    只作背景证据（``overnight_used=False``）。
    """
    m = dict(market or {}) if isinstance(market, Mapping) else {}
    index_pct = _num(m.get("index_change_pct"))
    sector_pct = _num(m.get("change_pct"))
    if sector_pct is None:
        sector_pct = _num(m.get("sector_change_pct"))
    raw_detail = m.get("overnight")
    detail = dict(raw_detail) if isinstance(raw_detail, Mapping) else None
    overnight = _num(m.get("overnight_score"))
    if overnight is None and detail is not None:
        overnight = _num(detail.get("score"))
    basis: Optional[str] = None
    if index_pct is not None and sector_pct is not None:
        score: Optional[float] = 0.6 * sector_pct + 0.4 * index_pct
        basis = "sector_index"
    elif sector_pct is not None:
        score = sector_pct
        basis = "sector"
    elif index_pct is not None:
        score = index_pct
        basis = "index"
    elif overnight is not None:
        score = _clamp(overnight * 0.5, -1.0, 1.0)
        basis = "overnight"
    else:
        score = None
    if detail is not None and overnight is not None:
        detail.setdefault("score", overnight)
    return {
        "present": score is not None,
        "score": score,
        "basis": basis,
        "index_pct": index_pct,
        "sector_pct": sector_pct,
        "overnight": overnight,
        "overnight_detail": detail,
        "overnight_used": basis == "overnight",
    }


def _order_book_summary(order_book: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """盘口五档委托量失衡：仅当同时有买/卖委托量时可用（只有价格不算）。"""
    ob = dict(order_book or {}) if isinstance(order_book, Mapping) else {}
    bid_vol = ob.get("bid_volumes") if ob.get("bid_volumes") is not None else ob.get("bid_vol")
    ask_vol = ob.get("ask_volumes") if ob.get("ask_volumes") is not None else ob.get("ask_vol")
    if not isinstance(bid_vol, (list, tuple)) or not isinstance(ask_vol, (list, tuple)):
        return {"present": False, "imbalance": None, "bid_total": None, "ask_total": None,
                "text": "无盘口委托量数据"}
    bt = sum(v for v in (_num(x) for x in bid_vol) if v is not None and v > 0)
    at = sum(v for v in (_num(x) for x in ask_vol) if v is not None and v > 0)
    if bt + at <= 0:
        return {"present": False, "imbalance": None, "bid_total": None, "ask_total": None,
                "text": "盘口委托量为 0 或无效"}
    imb = (bt - at) / (bt + at)
    return {"present": True, "imbalance": round(imb, 4), "bid_total": bt, "ask_total": at,
            "text": "五档委托失衡 %+.0f%%（买 %.0f / 卖 %.0f）" % (imb * 100.0, bt, at)}


def _fund_flow_summary(fund_flow: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """资金流证据：只做背景说明，不直接改价格；缺数据如实标注。"""
    ff = dict(fund_flow or {}) if isinstance(fund_flow, Mapping) else {}
    net = _num(ff.get("main_net_inflow"))
    if net is None:
        net = _num(ff.get("net_amount"))
    pct = _num(ff.get("main_net_inflow_pct"))
    if pct is None:
        pct = _num(ff.get("net_amount_rate"))
    if net is None and pct is None:
        return {"present": False, "direction": "neutral", "text": "无资金流数据"}
    parts: List[str] = []
    if net is not None:
        parts.append("主力净流入 %+.2f 亿" % (net / 1e8) if abs(net) >= 1e6
                     else "主力净流入 %+.0f 万" % (net / 1e4))
    if pct is not None:
        parts.append("净占比 %+.2f%%" % pct)
    score = pct if pct is not None else (net / 1e8)
    return {"present": True,
            "direction": "up" if score > 0.1 else ("down" if score < -0.1 else "neutral"),
            "text": " · ".join(parts)}


def _quote_profile_summary(profile: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    """量能与路径证据（现价相对均价、量比、换手、涨跌幅）：9:25 时只作证据不改价格。"""
    pf = dict(profile or {}) if isinstance(profile, Mapping) else {}
    last = _pos(pf.get("last"))
    vwap = _pos(pf.get("vwap"))
    vr = _num(pf.get("volume_ratio"))
    tr = _num(pf.get("turnover_rate"))
    chg = _num(pf.get("change_pct"))
    parts: List[str] = []
    premium = None
    if last is not None and vwap is not None and vwap > 0:
        premium = (last - vwap) / vwap * 100.0
        parts.append("现价较均价 %+.2f%%" % premium)
    if vr is not None:
        parts.append("量比 %.2f" % vr)
    if tr is not None:
        parts.append("换手 %.2f%%" % tr)
    if chg is not None:
        parts.append("涨跌幅 %+.2f%%" % chg)
    if not parts:
        return {"present": False, "direction": "neutral", "text": "无分时量能数据"}
    signal = premium if premium is not None else (chg if chg is not None else 0.0)
    return {"present": True,
            "direction": "up" if signal > 0.2 else ("down" if signal < -0.2 else "neutral"),
            "text": " · ".join(parts)}


def gap_bucket(gap_pct: Optional[float]) -> str:
    """缺口分档键（与校准参数 ``amp_scale_by_gap`` 的键一致）。"""
    g = _num(gap_pct) or 0.0
    if g <= -3.0:
        return "le_-3"
    if g < -1.0:
        return "m3_m1"
    if g <= 1.0:
        return "m1_p1"
    if g <= 3.0:
        return "p1_p3"
    return "gt_3"


def _calibration_scale(params: Optional[Mapping[str, Any]], gap_pct: float) -> float:
    """读取校准后的振幅缩放系数（分缺口桶优先，其次全局；缺省 1.0，夹在 0.75–1.3）。"""
    if not isinstance(params, Mapping):
        return 1.0
    by_gap = params.get("amp_scale_by_gap")
    scale = None
    if isinstance(by_gap, Mapping):
        scale = _num(by_gap.get(gap_bucket(gap_pct)))
    if scale is None:
        scale = _num(params.get("amp_scale"))
    if scale is None:
        return 1.0
    return _clamp(scale, 0.75, 1.30)


def rejudge_v1(
    *,
    open_price: Any,
    prev_close: Any = None,
    pred_open: Any = None,
    pred_high: Any = None,
    pred_low: Any = None,
    pred_close: Any = None,
    atr_pct: Any = None,
    prev_amplitude_pct: Any = None,
    recent_mape_pct: Any = None,
    auction: Optional[Mapping[str, Any]] = None,
    accumulation: Optional[Mapping[str, Any]] = None,
    market: Optional[Mapping[str, Any]] = None,
    order_book: Optional[Mapping[str, Any]] = None,
    fund_flow: Optional[Mapping[str, Any]] = None,
    quote_profile: Optional[Mapping[str, Any]] = None,
    params: Optional[Mapping[str, Any]] = None,
    limit_up: Any = None,
    limit_down: Any = None,
    progress: float = 0.0,
    tick: float = 0.01,
    data_quality: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """9:25 盘面重判 v1：O 为已实现事实，H/L/C 以 O 为锚重估。

    返回 dict；``available=False`` 表示开盘价不可用（调用方保持旧口径）。
    """
    o_raw = _pos(open_price)
    if o_raw is None:
        return {"available": False, "version": REJUDGE_VERSION,
                "reason": "open_unavailable", "open_realized": False}
    o = _snap(o_raw, tick)
    prev = _pos(prev_close)
    p_high, p_low = _pos(pred_high), _pos(pred_low)
    gap_pct = ((o - prev) / prev * 100.0) if prev else 0.0

    # 波动率状态
    atr_val = _pos(atr_pct)
    prev_amp = _pos(prev_amplitude_pct)
    if atr_val is not None:
        atr, atr_source = atr_val, "atr"
    elif prev_amp is not None:
        atr, atr_source = prev_amp, "prev_amplitude"
    else:
        atr, atr_source = DEFAULT_ATR_PCT, "default"

    gate = prior_gate(
        open_price=o, pred_open=pred_open, pred_high=p_high, pred_low=p_low,
        recent_mape_pct=recent_mape_pct)

    au = _auction_summary(auction)
    acc_adj = _accumulation_adjustment(accumulation, o)
    mk = _market_summary(market)
    ob = _order_book_summary(order_book)
    ff = _fund_flow_summary(fund_flow)
    qp = _quote_profile_summary(quote_profile)
    cal_scale = _calibration_scale(params, gap_pct)

    # ---- 振幅乘子（各自有界，合成后再夹一次） ----
    f_gap = _clamp(1.0 + min(0.15, abs(gap_pct) * 0.03), _AMP_FACTOR_LO, _AMP_FACTOR_HI)
    f_vol = 1.0
    if prev_amp is not None and atr_val is not None and atr_val > 0:
        f_vol = _clamp(prev_amp / atr_val, 0.9, 1.1)
    f_auction = 1.0
    if au["present"]:
        effect = 0.0
        if au["buy_pressure_ratio"] is not None:
            effect += (au["buy_pressure_ratio"] - 0.5) * 0.3
        if au["phase2_ratio"] is not None:
            effect += (au["phase2_ratio"] - 0.6) * 0.1
        if au["is_fallback"]:
            effect *= 0.5
        f_auction = _clamp(1.0 + effect, 0.9, 1.1)
    f_market = 1.0
    if mk["present"] and mk["score"] is not None:
        f_market = 1.0 + _clamp(abs(mk["score"]) * 0.01, 0.0, 0.10)
    total_mult = _clamp(f_gap * f_vol * f_auction * f_market * cal_scale,
                        _AMP_TOTAL_LO, _AMP_TOTAL_HI)
    amp_pct = _clamp(atr * total_mult, atr * 0.6, atr * 1.6)
    amp_price = o * amp_pct / 100.0

    # ---- 路径形态与修正 ----
    arch = _archetype(gap_pct=gap_pct, auction=au, open_price=o,
                      pred_high=p_high, pred_low=p_low)
    up_frac, dn_frac, drift_frac = arch["up_frac"], arch["dn_frac"], arch["drift_frac"]

    contributions: List[Dict[str, Any]] = [{
        "factor": "波动率与缺口",
        "effect": "预期振幅 %.2f%%（ATR %s %.2f%% × 合成乘子 %.3f）" % (
            amp_pct, {"atr": "ATR20", "prev_amplitude": "昨日振幅", "default": "默认值"}[atr_source],
            atr, total_mult),
        "detail": "缺口乘子 %.3f / 量能乘子 %.3f / 竞价乘子 %.3f / 市场乘子 %.3f / 校准系数 %.3f" % (
            f_gap, f_vol, f_auction, f_market, cal_scale),
    }, {
        "factor": "路径形态",
        "effect": arch["label"],
        "detail": "上沿占比 %.2f / 下沿占比 %.2f / 漂移占比 %+.2f；依据：%s" % (
            up_frac, dn_frac, drift_frac, arch["basis"]),
    }]

    if acc_adj["applied"]:
        up_frac *= acc_adj["up_mult"]
        dn_frac *= acc_adj["dn_mult"]
        drift_frac = drift_frac * acc_adj["drift_mult"] + acc_adj["drift_delta"]
        contributions.append({
            "factor": "主力吸筹",
            "effect": "权重 %.2f · %s" % (acc_adj["weight"], acc_adj["text"]),
            "detail": "上沿乘子 %.3f / 下沿乘子 %.3f / 漂移修正 %+.3f / 漂移乘子 %.3f" % (
                acc_adj["up_mult"], acc_adj["dn_mult"], acc_adj["drift_delta"],
                acc_adj["drift_mult"]),
        })
    else:
        contributions.append({"factor": "主力吸筹", "effect": "未参与",
                              "detail": acc_adj["text"]})

    market_basis_label = {
        "sector_index": "板块 0.6 / 大盘 0.4 加权",
        "sector": "仅板块涨跌（大盘实时缺失）",
        "index": "仅大盘涨跌（板块实时缺失）",
        "overnight": "隔夜外盘后备（大盘与板块实时均缺失）",
    }.get(str(mk.get("basis") or ""), "综合分")
    if mk["present"] and mk["score"] is not None:
        mk_delta = _clamp(mk["score"] * 0.05, -0.10, 0.10)
        drift_frac += mk_delta
        contributions.append({
            "factor": "市场与板块",
            "effect": "漂移修正 %+.3f" % mk_delta,
            "detail": "综合分 %.2f（%s）" % (mk["score"], market_basis_label),
        })
    else:
        contributions.append({"factor": "市场与板块", "effect": "未参与",
                              "detail": "缺少大盘/板块数据，市场修正取 0"})

    if ob["present"] and ob["imbalance"] is not None:
        ob_delta = _clamp(ob["imbalance"] * 0.10, -0.05, 0.05)
        drift_frac += ob_delta
        contributions.append({
            "factor": "盘口委托", "effect": "漂移修正 %+.3f" % ob_delta, "detail": ob["text"],
        })
    else:
        contributions.append({"factor": "盘口委托", "effect": "未参与", "detail": ob["text"]})

    drift_frac = _clamp(drift_frac, _DRIFT_LO, _DRIFT_HI)
    high = o + up_frac * amp_price
    low = o - dn_frac * amp_price
    close = o + drift_frac * amp_price
    close = _clamp(close, o - 0.6 * amp_price, o + 0.6 * amp_price)

    # ---- 先验门控：通过时对 H/L 做有界收缩；失败时权重为 0，仅作对照 ----
    lam = float(gate.get("weight") or 0.0)
    if lam > 0 and p_high is not None and p_low is not None and p_high > p_low:
        target_high = max(o, p_high)
        target_low = min(o, p_low)
        high = high + lam * 0.25 * (target_high - high)
        low = low + lam * 0.25 * (target_low - low)
        contributions.append({
            "factor": "固定预测先验",
            "effect": "H/L 向先验区间有界收缩（权重 %.2f，幅度 ≤25%%）" % lam,
            "detail": "先验区间 %.2f–%.2f，开盘偏差 %.2f%%" % (
                p_low, p_high, float(gate.get("gap_err_pct") or 0.0)),
        })
    else:
        contributions.append({
            "factor": "固定预测先验",
            "effect": "不参与数值（仅对照）",
            "detail": str(gate.get("note") or ""),
        })

    # ---- 硬约束：涨跌停、OHLC 包络、最小价位 ----
    lu = _pos(limit_up)
    ld = _pos(limit_down)
    if lu is not None and ld is not None and lu > ld:
        o = _clamp(o, ld, lu)
        high = _clamp(high, ld, lu)
        low = _clamp(low, ld, lu)
        close = _clamp(close, ld, lu)
    high = max(high, o, close)
    low = min(low, o, close)
    high, low, close = _snap(high, tick), _snap(low, tick), _snap(close, tick)
    # 吸附后再保证包络与边界
    if lu is not None:
        high, low, close = min(high, lu), min(low, lu), min(close, lu)
    if ld is not None:
        high, low, close = max(high, ld), max(low, ld), max(close, ld)
    high = max(high, o, close)
    low = min(low, o, close)
    if high < low:
        high, low = low, high

    # ---- 区间与置信度 ----
    sigma = 0.25 * amp_price
    close_50 = [_snap(_clamp(close - 0.674 * sigma, low, high), tick),
                _snap(_clamp(close + 0.674 * sigma, low, high), tick)]
    close_80 = [_snap(_clamp(close - 1.28 * sigma, low, high), tick),
                _snap(_clamp(close + 1.28 * sigma, low, high), tick)]
    if lu is not None and ld is not None:
        close_50 = [_clamp(v, ld, lu) for v in close_50]
        close_80 = [_clamp(v, ld, lu) for v in close_80]

    dq = dict(data_quality or {}) if isinstance(data_quality, Mapping) else {}
    quote_fresh = dq.get("quote_fresh", True) is not False
    bid_ask = ob["present"] or bool(dq.get("bid_ask_available", False))
    fund_flow_avail = ff["present"] or bool(dq.get("fund_flow_available", False))
    auction_level = au["level"]

    conf = 0.35
    if quote_fresh:
        conf += 0.05
    if auction_level == "real":
        conf += 0.12
    elif auction_level == "proxy":
        conf += 0.04
    if bid_ask:
        conf += 0.04
    if fund_flow_avail:
        conf += 0.03
    if gate.get("status") == "passed" and lam > 0:
        conf += 0.08

    # 证据一致性：竞价方向 / 吸筹位置 / 市场方向 与漂移方向的一致比例
    dirs: List[int] = []
    bp = au.get("buy_pressure_ratio")
    if bp is not None:
        dirs.append(1 if bp > 0.55 else (-1 if bp < 0.45 else 0))
    if acc_adj["applied"]:
        dirs.append({"inside": 0, "above": 1, "below": -1}.get(acc_adj["position"], 0))
    if mk["present"] and mk["score"] is not None:
        dirs.append(1 if mk["score"] > 0.3 else (-1 if mk["score"] < -0.3 else 0))
    drift_sign = 1 if drift_frac > 0.02 else (-1 if drift_frac < -0.02 else 0)
    nonzero = [d for d in dirs if d != 0]
    if nonzero and drift_sign != 0:
        agree = sum(1 for d in nonzero if d == drift_sign) / len(nonzero)
        conf += 0.05 * agree
    cap = CONF_CAP_REAL_AUCTION if auction_level == "real" else CONF_CAP_PROXY_AUCTION
    if not quote_fresh:
        cap = min(cap, 0.55)
    conf = round(_clamp(conf, 0.10, cap), 3)

    # ---- 隔夜外盘证据（盘前层显式特征，见 overnight_context） ----
    ov_detail = mk.get("overnight_detail") or {}
    ov_score = mk.get("overnight")
    ov_warnings = ov_detail.get("warnings") if isinstance(ov_detail, Mapping) else None
    ov_basis = str(ov_detail.get("basis") or "") if isinstance(ov_detail, Mapping) else ""
    if ov_score is None and not ov_detail:
        ov_level_cn = "缺失"
        ov_direction = "neutral"
        ov_value = "无隔夜外盘特征"
        ov_text = "盘前类目评估不可用或未通过新鲜度校验，隔夜因子不参与"
    else:
        ov_level_cn = "真实"
        if ov_basis == "region_index_mean" or ov_warnings or mk.get("overnight_used"):
            # 区域均值后备、带新鲜度告警、或作为实时市场后备参与时，按代理证据标注
            ov_level_cn = "代理"
        ov_direction = (
            "up" if (ov_score is not None and ov_score > 0.3)
            else ("down" if (ov_score is not None and ov_score < -0.3) else "neutral")
        )
        ov_parts: List[str] = []
        region_pct = ov_detail.get("region_pct") if isinstance(ov_detail, Mapping) else None
        if isinstance(region_pct, Mapping):
            for region in ("us", "hk", "jp", "kr", "eu"):
                pct = _num(region_pct.get(region))
                if pct is not None:
                    ov_parts.append("%s %+.2f%%" % (_OVERNIGHT_REGION_LABELS[region], pct))
        bias = _num(ov_detail.get("category_bias_pct")) if isinstance(ov_detail, Mapping) else None
        if bias is not None:
            ov_parts.append("类目偏置 %+.2f%%" % bias)
        if ov_score is not None:
            ov_parts.append("隔夜分 %+.2f" % ov_score)
        ov_value = " · ".join(ov_parts) if ov_parts else "隔夜特征可用"
        if mk.get("overnight_used"):
            ov_text = "大盘与板块实时缺失，隔夜外盘后备参与市场修正（权重减半）"
        elif ov_score is not None:
            ov_text = "仅作背景证据，实时大盘/板块存在时不参与市场修正"
        else:
            ov_text = "隔夜特征无得分，不参与市场修正"
    ov_level = {"真实": "real", "代理": "proxy", "缺失": "missing"}[ov_level_cn]

    # ---- 证据列表（前端证据层） ----
    evidence: List[Dict[str, Any]] = []
    if auction_level == "missing":
        evidence.append({"key": "auction", "label": "集合竞价", "level": "缺失",
                         "direction": "neutral", "value": "竞价数据不可用",
                         "text": "未提供竞价结构，竞价因子不参与"})
    else:
        parts: List[str] = []
        if bp is not None:
            parts.append("买盘比 %.0f%%" % (bp * 100))
        if au["phase2_ratio"] is not None:
            parts.append("9:20后量占比 %.0f%%" % (au["phase2_ratio"] * 100))
        if au["volume_ratio_vs_prev"] is not None:
            parts.append("竞价量/昨量 %.2f" % au["volume_ratio_vs_prev"])
        if au["pattern_label"]:
            parts.append("形态 %s" % au["pattern_label"])
        evidence.append({
            "key": "auction", "label": "集合竞价",
            "level": "代理" if auction_level == "proxy" else "真实",
            "direction": ("up" if (bp is not None and bp > 0.55) else
                          ("down" if (bp is not None and bp < 0.45) else "neutral")),
            "value": " · ".join(parts) if parts else "竞价数据可用",
            "text": "代理估算（由实时行情推算），权重减半且置信度封顶 60%" if auction_level == "proxy"
                    else "来自竞价快照",
        })
    if acc_adj["applied"]:
        evidence.append({
            "key": "accumulation", "label": "主力吸筹",
            "level": acc_adj["evidence_level"],
            "direction": {"inside": "neutral", "above": "up", "below": "down"}[acc_adj["position"]],
            "value": "区间 %.2f–%.2f · %s" % (
                float(accumulation.get("low")), float(accumulation.get("high")),
                acc_adj["text"]),
            "text": "权重 %.2f" % acc_adj["weight"],
        })
    else:
        evidence.append({"key": "accumulation", "label": "主力吸筹", "level": "缺失",
                         "direction": "neutral", "value": "无活跃吸筹区间",
                         "text": acc_adj["text"]})
    if mk["present"] and mk["score"] is not None:
        evidence.append({
            "key": "market", "label": "市场与板块",
            "level": "真实" if mk.get("basis") != "overnight" else "代理",
            "direction": ("up" if mk["score"] > 0.3 else ("down" if mk["score"] < -0.3 else "neutral")),
            "value": "综合分 %+.2f" % mk["score"],
            "text": market_basis_label,
        })
    else:
        evidence.append({"key": "market", "label": "市场与板块", "level": "缺失",
                         "direction": "neutral", "value": "缺少大盘/板块数据",
                         "text": "市场修正取 0"})
    evidence.append({
        "key": "overnight", "label": "隔夜外盘", "level": ov_level_cn,
        "direction": ov_direction, "value": ov_value, "text": ov_text,
    })
    evidence.append({
        "key": "order_book", "label": "盘口委托",
        "level": "真实" if ob["present"] else "缺失",
        "direction": ("up" if (ob["imbalance"] is not None and ob["imbalance"] > 0.1) else
                      ("down" if (ob["imbalance"] is not None and ob["imbalance"] < -0.1) else "neutral")),
        "value": ob["text"] if ob["present"] else "无盘口委托量数据",
        "text": "仅作短周期买卖压力证据，漂移修正 ≤±0.05" if ob["present"] else "盘口因子不参与",
    })
    evidence.append({
        "key": "fund_flow", "label": "资金流",
        "level": "真实" if ff["present"] else "缺失",
        "direction": ff["direction"],
        "value": ff["text"] if ff["present"] else "无资金流数据",
        "text": "仅作背景证据，不直接改价格" if ff["present"] else "资金流因子不参与",
    })
    evidence.append({
        "key": "quote_path", "label": "量能与路径",
        "level": "真实" if qp["present"] else "缺失",
        "direction": qp["direction"],
        "value": qp["text"] if qp["present"] else "无分时量能数据",
        "text": "来自实时行情的量比/换手/均价偏离" if qp["present"] else "量能路径不参与",
    })
    evidence.append({
        "key": "volatility", "label": "波动率状态", "level": "真实", "direction": "neutral",
        "value": "预期振幅 %.2f%%（ATR %s %.2f%%）" % (
            amp_pct, {"atr": "ATR20", "prev_amplitude": "昨日振幅", "default": "默认值"}[atr_source],
            atr),
        "text": "缺口/量能/竞价/市场乘子合成 %.3f" % total_mult,
    })
    evidence.append({
        "key": "prior", "label": "固定预测先验",
        "level": "真实" if gate.get("status") != "unavailable" else "缺失",
        "direction": "neutral",
        "value": ("先验失准：开盘偏差 %.2f%%" % float(gate.get("gap_err_pct") or 0.0)
                  if gate.get("status") == "failed" else str(gate.get("note") or "")),
        "text": "仅作对照" if gate.get("status") == "failed" else "有界参与 H/L 中枢",
    })

    return {
        "available": True,
        "version": REJUDGE_VERSION,
        "checkpoint": "9:25",
        "method": "rejudge_v1",
        "progress": round(_clamp(float(progress or 0.0), 0.0, 1.0), 4),
        "open_realized": True,
        "open": o, "high": high, "low": low, "close": close,
        "prev_close": prev, "gap_pct": round(gap_pct, 2),
        "expected_amplitude_pct": round(amp_pct, 3),
        "amplitude_price": round(amp_price, 4),
        "amplitude_source": atr_source,
        "archetype": {"key": arch["key"], "label": arch["label"],
                      "up_frac": round(up_frac, 4), "dn_frac": round(dn_frac, 4),
                      "drift_frac": round(drift_frac, 4), "basis": arch["basis"]},
        "gate": gate,
        "prior": {"used": bool(lam > 0), "weight": lam,
                  "pred_open": _pos(pred_open), "pred_high": p_high, "pred_low": p_low,
                  "pred_close": _pos(pred_close)},
        "sigma": round(sigma, 4),
        "close_range_p50": close_50,
        "close_range_p80": close_80,
        "confidence": conf,
        "limit_up": lu, "limit_down": ld,
        "overnight": {
            "available": ov_level != "missing",
            "score": ov_score,
            "used": bool(mk.get("overnight_used")),
            "market_basis": mk.get("basis"),
            "level": ov_level,
            "detail": ov_detail or None,
        },
        "data_quality": {"auction": auction_level, "quote_fresh": quote_fresh,
                         "bid_ask_available": bid_ask, "fund_flow_available": fund_flow_avail,
                         "order_book": "real" if ob["present"] else "missing",
                         "fund_flow": "real" if ff["present"] else "missing",
                         "overnight": ov_level},
        "caliber": {
            "open": "集合竞价结果（已实现，不再预测）",
            "high": "以开盘价为锚，按条件振幅与形态占比估计（9:25 盘面重判 v1）",
            "low": "以开盘价为锚，按条件振幅与形态占比估计（9:25 盘面重判 v1）",
            "close": "开盘价 + 形态漂移 × 条件振幅（9:25 盘面重判 v1）",
        },
        "contributions": contributions,
        "evidence": evidence,
        "notes": [
            "开盘价为已实现事实；H/L/C 为条件估计，不构成收益承诺",
            "阈值与形态系数为冷启动先验，需由历史台账 walk-forward 校准",
        ],
    }


# ---------------------------------------------------------------------------
# 4. 盘中滚动更新
# ---------------------------------------------------------------------------

def roll_update(
    state: Optional[Mapping[str, Any]],
    *,
    last: Any,
    realized_high: Any = None,
    realized_low: Any = None,
    progress: float = 0.0,
    vwap: Any = None,
    market: Optional[Mapping[str, Any]] = None,
    accumulation: Optional[Mapping[str, Any]] = None,
    order_book: Optional[Mapping[str, Any]] = None,
    limit_up: Any = None,
    limit_down: Any = None,
    tick: float = 0.01,
    checkpoint: Optional[str] = None,
) -> Dict[str, Any]:
    """盘中滚动更新：剩余半振幅随进度收缩，已实现极值一侧绝不收缩。"""
    if not state or not state.get("available"):
        return dict(state or {})
    out = dict(state)
    o = _pos(state.get("open"))
    px_last = _pos(last)
    if o is None or px_last is None:
        return out
    prog = _clamp(float(progress or 0.0), 0.0, 1.0)
    amp_pct = _pos(state.get("expected_amplitude_pct")) or DEFAULT_ATR_PCT
    amp_price0 = o * amp_pct / 100.0
    rh, rl = _pos(realized_high), _pos(realized_low)
    if rh is not None and rl is not None and rh < rl:
        rh, rl = rl, rh

    # 已实现振幅按 √进度外推，超过先验振幅时上调（上限 2.5 倍），否则保持先验
    amp_eff = amp_price0
    if rh is not None and rl is not None and prog >= 0.05:
        extrapolated = (rh - rl) / math.sqrt(max(0.05, prog))
        amp_eff = _clamp(max(amp_price0, extrapolated), amp_price0, amp_price0 * 2.5)

    remaining = (amp_eff / 2.0) * (max(0.0, 1.0 - prog) ** 0.5)

    # 非对称倾斜：形态漂移 + 吸筹位置 + 市场 + 现价相对 VWAP
    arch = state.get("archetype") or {}
    skew = float(arch.get("drift_frac") or 0.0) * 0.8
    acc_adj = _accumulation_adjustment(accumulation, px_last)
    if acc_adj["applied"]:
        skew += {"inside": 0.0, "above": 0.10, "below": -0.10}[acc_adj["position"]] * acc_adj["weight"]
    mk = _market_summary(market)
    if mk["present"] and mk["score"] is not None:
        skew += _clamp(mk["score"] * 0.05, -0.10, 0.10)
    ob = _order_book_summary(order_book)
    if ob["present"] and ob["imbalance"] is not None:
        skew += _clamp(ob["imbalance"] * 0.08, -0.05, 0.05)
    vw = _pos(vwap)
    if vw is not None:
        skew += _clamp((px_last - vw) / px_last * 100.0 * 0.03, -0.10, 0.10)
    skew = _clamp(skew, -0.30, 0.30)

    up_rem = remaining * (1.0 + skew)
    dn_rem = remaining * (1.0 - skew)
    base_high = max([v for v in (rh, o, px_last) if v is not None])
    base_low = min([v for v in (rl, o, px_last) if v is not None])
    high = max(base_high, px_last + up_rem)
    low = min(base_low, px_last - dn_rem)

    drift_frac = float(arch.get("drift_frac") or 0.0)
    if acc_adj["applied"]:
        drift_frac = drift_frac * acc_adj["drift_mult"] + acc_adj["drift_delta"]
    if mk["present"] and mk["score"] is not None:
        drift_frac += _clamp(mk["score"] * 0.05, -0.10, 0.10)
    close = px_last + drift_frac * 0.5 * remaining
    if prog >= 0.999:
        close = px_last
    close = _clamp(close, low, high)

    lu, ld = _pos(limit_up), _pos(limit_down)
    if lu is None:
        lu = _pos(state.get("limit_up"))
    if ld is None:
        ld = _pos(state.get("limit_down"))
    if lu is not None and ld is not None and lu > ld:
        high, low, close = _clamp(high, ld, lu), _clamp(low, ld, lu), _clamp(close, ld, lu)
    high = max(high, o, close)
    low = min(low, o, close)
    high, low, close = _snap(high, tick), _snap(low, tick), _snap(close, tick)
    if lu is not None:
        high, low, close = min(high, lu), min(low, lu), min(close, lu)
    if ld is not None:
        high, low, close = max(high, ld), max(low, ld), max(close, ld)
    high = max(high, o, close)
    low = min(low, o, close)
    if high < low:
        high, low = low, high

    sigma_rem = remaining * 0.6
    close_50 = [_snap(_clamp(close - 0.674 * sigma_rem, low, high), tick),
                _snap(_clamp(close + 0.674 * sigma_rem, low, high), tick)]
    close_80 = [_snap(_clamp(close - 1.28 * sigma_rem, low, high), tick),
                _snap(_clamp(close + 1.28 * sigma_rem, low, high), tick)]
    if lu is not None and ld is not None:
        close_50 = [_clamp(v, ld, lu) for v in close_50]
        close_80 = [_clamp(v, ld, lu) for v in close_80]

    dq = dict(state.get("data_quality") or {})
    cap = CONF_CAP_REAL_AUCTION if dq.get("auction") == "real" else CONF_CAP_PROXY_AUCTION
    if dq.get("quote_fresh") is False:
        cap = min(cap, 0.55)
    base_conf = float(state.get("confidence") or 0.35)
    conf = round(_clamp(base_conf + 0.30 * prog, 0.10, cap), 3)

    out.update({
        "checkpoint": checkpoint or ("progress_%d" % round(prog * 100)),
        "method": "rejudge_roll",
        "progress": round(prog, 4),
        "high": high, "low": low, "close": close,
        "remaining_extent": round(remaining, 4),
        "sigma_remaining": round(sigma_rem, 4),
        "expected_amplitude_pct": round(amp_eff / o * 100.0, 3),
        "amplitude_price": round(amp_eff, 4),
        "skew": round(skew, 4),
        "close_range_p50": close_50,
        "close_range_p80": close_80,
        "confidence": conf,
        "limit_up": lu, "limit_down": ld,
    })
    out["caliber"] = {
        "open": "集合竞价结果（已实现，不再预测）",
        "high": "已实现最高与「最新价 + 剩余上行空间」取大（9:25 盘面重判滚动）",
        "low": "已实现最低与「最新价 − 剩余下行空间」取小（9:25 盘面重判滚动）",
        "close": "最新价 + 剩余漂移（随进度收敛到最新价；9:25 盘面重判滚动）",
    }
    return out


# ---------------------------------------------------------------------------
# 5. 辅助：从既有服务结果提取证据
# ---------------------------------------------------------------------------

def auction_evidence_from_service(result: Optional[Mapping[str, Any]]) -> Optional[Dict[str, Any]]:
    """把 ``call_auction_service.evaluate_auction`` 的输出映射成重判所需的竞价证据。

    证据等级口径：只有来源为真实竞价快照（``auction_data``）才算「真实」；
    ``data_source=realtime_quote``（由实时行情推算）或 ``is_fallback=True`` 一律记为
    「代理」——``call_auction_service`` 对 quote 推算结果默认 ``is_fallback=False``，
    这里不能照抄该标志，否则代理值会冒充真实竞价。
    """
    if not isinstance(result, Mapping) or not result:
        return None
    source = str(result.get("data_source") or "")
    proxy = bool(result.get("is_fallback", True)) or source in ("", "realtime_quote", "unavailable")
    return {
        "pattern": result.get("pattern_code") or result.get("pattern_name"),
        "pattern_label": result.get("pattern_label") or result.get("pattern_name"),
        "pattern_type": result.get("pattern_type") or "neutral",
        "buy_pressure_ratio": result.get("buy_pressure_ratio"),
        "phase2_ratio": result.get("phase2_ratio"),
        "is_fallback": proxy,
        "data_source": result.get("data_source"),
        "auction_score": result.get("auction_score"),
    }


def accumulation_evidence_from_analysis(
    analysis: Optional[Mapping[str, Any]], *, provisional: bool = False,
    as_of: Optional[str] = None, as_of_fresh: bool = True,
) -> Optional[Dict[str, Any]]:
    """把 ``capital_accumulation`` 的分析结果映射成重判所需的吸筹证据（无活跃区间返回 None）。"""
    if not isinstance(analysis, Mapping):
        return None
    zone = analysis.get("active_zone")
    if not isinstance(zone, Mapping):
        return None
    low = _pos(zone.get("low"))
    high = _pos(zone.get("high"))
    if low is None or high is None or high < low:
        return None
    return {
        "low": low,
        "high": high,
        "grade": zone.get("grade") or zone.get("strength_label"),
        "score": zone.get("peak_score") or zone.get("score"),
        "status": zone.get("status") or "active",
        "early": bool(analysis.get("early_signal")),
        "as_of": as_of,
        "as_of_fresh": bool(as_of_fresh),
        "provisional": bool(provisional),
    }


def atr_pct_from_bars(bars: Optional[Sequence[Mapping[str, Any]]], window: int = 20) -> Optional[float]:
    """从日线序列计算 ATR（%）的近似值：取最近 window 根真实波幅均值 / 最新收盘 × 100。"""
    rows: List[Dict[str, float]] = []
    for raw in bars or []:
        if not isinstance(raw, Mapping):
            continue
        h, low, c = _pos(raw.get("high")), _pos(raw.get("low")), _pos(raw.get("close"))
        if h is None or low is None or c is None or h < low:
            continue
        rows.append({"high": h, "low": low, "close": c})
    if len(rows) < 2:
        return None
    recent = rows[-(window + 1):]
    trs: List[float] = []
    for i in range(1, len(recent)):
        prev_close = recent[i - 1]["close"]
        tr = max(recent[i]["high"] - recent[i]["low"],
                 abs(recent[i]["high"] - prev_close),
                 abs(recent[i]["low"] - prev_close))
        trs.append(tr)
    if not trs:
        return None
    last_close = recent[-1]["close"]
    if last_close <= 0:
        return None
    return round(sum(trs) / len(trs) / last_close * 100.0, 3)


def prev_amplitude_pct_from_bars(bars: Optional[Sequence[Mapping[str, Any]]]) -> Optional[float]:
    """最近一根完整日线的振幅（%）= (最高 − 最低) / 昨收 × 100。"""
    rows: List[Dict[str, float]] = []
    for raw in bars or []:
        if not isinstance(raw, Mapping):
            continue
        h, low, c = _pos(raw.get("high")), _pos(raw.get("low")), _pos(raw.get("close"))
        if h is None or low is None or c is None or h < low:
            continue
        rows.append({"high": h, "low": low, "close": c})
    if len(rows) < 2:
        return None
    last, prev = rows[-1], rows[-2]
    base = prev["close"]
    if base <= 0:
        return None
    return round((last["high"] - last["low"]) / base * 100.0, 3)
