# -*- coding: utf-8 -*-
"""主力吸筹识别引擎（纯函数，无 I/O、无 pandas，便于回归测试）。

设计要点
--------
1. **只用真实量价数据**：不伪造资金流。资金方向使用「有符号成交额」代理
   （收 > 开记流入、收 < 开记流出），叠加 OBV 斜率与量比，全部由日线 OHLCV 推导。
2. **多因子打分**：资金方向、量能扩张、OBV 累积、价格形态（振幅/收盘位置/箱体压缩）、
   相对 MA20 的位置、下跌缩量，共 6 个维度加权成 0~100 分。
3. **迟滞 + 硬条件降误报**：入场需同时满足评分与至少 2 条核心条件；区间内允许
   最多 ``max_gap`` 天回落；跌破区间低点 3% 立即终止。
4. **强度分级**：峰值分 + 均分 + 持续天数共同决定 weak/medium/strong。
5. **前瞻验证**：对每个已闭合区间统计后续 5/10/20 日收益、最大涨幅与回撤，
   并给出 validated/neutral/failed/pending 判定，供回溯验证与命中率统计。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from src.services.capital_accumulation.config import AccumulationConfig
from src.utils.numbers import optional_float as _num
from src.utils.numbers import pct_change as _pct

_VOL_WINDOW = 20
_TREND_WINDOW = 10
_POSITION_WINDOW = 20
_WARMUP = max(_VOL_WINDOW, _POSITION_WINDOW) + 1


# ────────────────────────────────────────────────────────────────────────────
# 基础工具
# ────────────────────────────────────────────────────────────────────────────

def _mean(values: Sequence[float]) -> Optional[float]:
    clean = [v for v in values if v is not None]
    if not clean:
        return None
    return sum(clean) / len(clean)


def _ramp(value: Optional[float], low: float, high: float) -> float:
    """线性映射到 0~1；低于 low 为 0，高于 high 为 1；None 视为 0。"""
    if value is None or high <= low:
        return 0.0
    return max(0.0, min(1.0, (value - low) / (high - low)))


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _normalize_bars(bars: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """按日期升序、过滤缺失关键字段的行，并统一数值类型。"""
    rows: List[Dict[str, Any]] = []
    for raw in bars:
        close = _num(raw.get("close"))
        high = _num(raw.get("high"))
        low = _num(raw.get("low"))
        open_ = _num(raw.get("open"))
        volume = _num(raw.get("volume"))
        if close is None or high is None or low is None or open_ is None:
            continue
        if close <= 0 or high < low or volume is None or volume < 0:
            continue
        rows.append({
            "date": str(raw.get("date") or "")[:10],
            "open": open_,
            "high": high,
            "low": low,
            "close": close,
            "volume": volume,
            "amount": _num(raw.get("amount")) or 0.0,
        })
    rows.sort(key=lambda item: item["date"])
    return rows


# ────────────────────────────────────────────────────────────────────────────
# 逐日特征
# ────────────────────────────────────────────────────────────────────────────

def _obv_series(bars: Sequence[Dict[str, Any]]) -> List[float]:
    obv = [0.0]
    for i in range(1, len(bars)):
        volume = bars[i]["volume"]
        if bars[i]["close"] >= bars[i - 1]["close"]:
            obv.append(obv[-1] + volume)
        else:
            obv.append(obv[-1] - volume)
    return obv


def _day_features(
    bars: Sequence[Dict[str, Any]],
    index: int,
    obv: Sequence[float],
) -> Optional[Dict[str, float]]:
    if index < _WARMUP or index >= len(bars):
        return None
    bar = bars[index]
    prev_close = bars[index - 1]["close"]
    if prev_close <= 0:
        return None

    window20 = bars[index - _VOL_WINDOW:index]
    vol_ma20 = _mean([item["volume"] for item in window20])
    vol_ma5 = _mean([bars[j]["volume"] for j in range(index - 4, index + 1)])
    vol_ratio = (bar["volume"] / vol_ma20) if vol_ma20 else None
    sustained_ratio = (vol_ma5 / vol_ma20) if (vol_ma5 and vol_ma20) else None

    amplitude = (bar["high"] - bar["low"]) / prev_close
    span = bar["high"] - bar["low"]
    close_pos = ((bar["close"] - bar["low"]) / span) if span > 0 else 0.5
    ret_pct = (bar["close"] / prev_close - 1.0) * 100.0

    closes20 = [bars[j]["close"] for j in range(index - _POSITION_WINDOW + 1, index + 1)]
    ma20 = _mean(closes20)
    dev20 = ((bar["close"] - ma20) / ma20 * 100.0) if ma20 else None

    highs20 = [bars[j]["high"] for j in range(index - _POSITION_WINDOW + 1, index + 1)]
    lows20 = [bars[j]["low"] for j in range(index - _POSITION_WINDOW + 1, index + 1)]
    range20 = ((max(highs20) - min(lows20)) / ma20 * 100.0) if ma20 else None

    flow_amount = 0.0
    total_amount = 0.0
    for j in range(index - 4, index + 1):
        row = bars[j]
        amount = row["amount"]
        if amount <= 0:
            amount = row["close"] * row["volume"]
        total_amount += amount
        # CLV（Chaikin 资金流乘数）：(收盘-最低)-(最高-收盘) 归一化到 [-1, 1]，
        # 比单纯「收 > 开」更能刻画日内承接力度，也避免连续小阳线被高估。
        row_span = row["high"] - row["low"]
        if row_span > 0:
            clv = ((row["close"] - row["low"]) - (row["high"] - row["close"])) / row_span
        else:
            clv = 1.0 if row["close"] > row["open"] else (-1.0 if row["close"] < row["open"] else 0.0)
        flow_amount += amount * clv
    signed_flow = (flow_amount / total_amount) if total_amount > 0 else 0.0

    avg_vol10 = _mean([bars[j]["volume"] for j in range(index - _TREND_WINDOW + 1, index + 1)])
    obv_norm = None
    if avg_vol10 and avg_vol10 > 0:
        obv_norm = (obv[index] - obv[index - _TREND_WINDOW]) / (avg_vol10 * _TREND_WINDOW)

    up_volumes: List[float] = []
    down_volumes: List[float] = []
    for j in range(index - 9, index + 1):
        if j <= 0:
            continue
        if bars[j]["close"] >= bars[j - 1]["close"]:
            up_volumes.append(bars[j]["volume"])
        else:
            down_volumes.append(bars[j]["volume"])
    down_up_ratio = None
    if up_volumes and down_volumes:
        down_up_ratio = _mean(down_volumes) / max(1e-9, _mean(up_volumes) or 0.0)

    return {
        "vol_ratio": vol_ratio,
        "sustained_ratio": sustained_ratio,
        "amplitude": amplitude,
        "close_pos": close_pos,
        "ret_pct": ret_pct,
        "dev20": dev20,
        "range20": range20,
        "signed_flow": signed_flow,
        "obv_norm": obv_norm,
        "down_up_ratio": down_up_ratio,
    }


def _score_day(features: Dict[str, float]) -> Dict[str, Any]:
    """把逐日特征折算成 0~100 评分与核心条件命中数。"""
    flow = features["signed_flow"]
    vol_ratio = features["vol_ratio"]
    sustained = features["sustained_ratio"]
    obv_norm = features["obv_norm"]
    amplitude = features["amplitude"]
    close_pos = features["close_pos"]
    dev20 = features["dev20"]
    range20 = features["range20"]
    down_up_ratio = features["down_up_ratio"]

    flow_c = _ramp(flow, -0.05, 0.35)
    vol_c = 0.65 * _ramp(vol_ratio, 0.85, 1.55) + 0.35 * _ramp(sustained, 0.95, 1.35)
    if vol_ratio is not None and vol_ratio > 4.0:
        # 4 倍以上的单日爆量更可能是事件驱动而非吸筹，压低量能维度权重
        vol_c = min(vol_c, 0.6)
    obv_c = _ramp(obv_norm, 0.0, 0.9)

    stability_c = (
        0.55 * (1.0 - _ramp(amplitude, 0.02, 0.075))
        + 0.45 * (1.0 - _ramp(range20, 8.0, 30.0))
    )
    stability_c = 0.7 * stability_c + 0.3 * _ramp(close_pos, 0.45, 0.85)

    position_c = _clamp(1.0 - abs((dev20 if dev20 is not None else 0.0) + 1.0) / 18.0, 0.0, 1.0)
    if dev20 is not None and dev20 < -25.0:
        position_c *= 0.5  # 深度下跌趋势中的「低吸」更可能是接飞刀
    if dev20 is not None and dev20 > 20.0:
        position_c *= 0.4  # 已大幅拉升后的横盘更可能是派发

    shrink_c = _ramp((1.2 - down_up_ratio) if down_up_ratio is not None else 0.3, 0.0, 0.8)

    score = 100.0 * (
        0.30 * flow_c
        + 0.20 * vol_c
        + 0.16 * obv_c
        + 0.18 * stability_c
        + 0.09 * position_c
        + 0.07 * shrink_c
    )

    core_hits = 0
    if flow > 0.02:
        core_hits += 1
    if (vol_ratio is not None and vol_ratio >= 1.05) or (obv_norm is not None and obv_norm > 0.08):
        core_hits += 1
    if (range20 is not None and range20 <= 30.0) or (dev20 is not None and abs(dev20) <= 12.0):
        core_hits += 1

    return {
        "score": _clamp(score, 0.0, 100.0),
        "core_hits": core_hits,
        "components": {
            "flow": flow_c,
            "volume": vol_c,
            "obv": obv_c,
            "stability": stability_c,
            "position": position_c,
            "shrink": shrink_c,
        },
    }


def _qualifies(
    features: Dict[str, float],
    scored: Dict[str, Any],
    cfg: AccumulationConfig,
    *,
    threshold: Optional[float] = None,
) -> bool:
    """吸筹日判定。``threshold`` 缺省用入场分；区间延续时传更低的 exit_score 形成迟滞。"""
    dev20 = features["dev20"]
    if features["ret_pct"] < -6.0:
        return False  # 恐慌长阴不是吸筹
    if features["amplitude"] > 0.12:
        return False  # 单日振幅过大，更像事件冲击
    if features["signed_flow"] <= 0.05:
        return False  # 日内承接不足（CLV 资金流代理必须为正）
    if dev20 is not None and dev20 > 12.0:
        return False  # 已明显偏离 MA20，属于拉升段而不是吸筹段
    # 吸筹需要「温和放量」：单日放量或 5 日持续放量至少满足其一，否则视为普通缩量横盘
    volume_ok = (
        (features["vol_ratio"] is not None and features["vol_ratio"] >= 1.08)
        or (features["sustained_ratio"] is not None and features["sustained_ratio"] >= 1.05)
    )
    structure_ok = (
        (features["range20"] is not None and features["range20"] <= 28.0)
        or (dev20 is not None and abs(dev20) <= 10.0)
    )
    if not (volume_ok and structure_ok):
        return False
    if dev20 is not None and dev20 > 16.0 and features["signed_flow"] < 0:
        return False  # 高位放量流出，排除派发
    limit = cfg.enter_score if threshold is None else threshold
    return scored["score"] >= limit and scored["core_hits"] >= 2


# ────────────────────────────────────────────────────────────────────────────
# 区间识别
# ────────────────────────────────────────────────────────────────────────────

def _grade(strength: float, duration: int, cfg: AccumulationConfig) -> str:
    if strength >= cfg.strong_score and duration >= cfg.strong_min_duration:
        return "strong"
    if strength >= cfg.medium_score:
        return "medium"
    return "weak"


def _build_zone(
    bars: Sequence[Dict[str, Any]],
    features: List[Optional[Dict[str, float]]],
    scored: List[Optional[Dict[str, Any]]],
    start: int,
    end: int,
    cfg: AccumulationConfig,
) -> Dict[str, Any]:
    day_scores = [scored[i]["score"] for i in range(start, end + 1) if scored[i]]
    peak = max(day_scores) if day_scores else 0.0
    avg = _mean(day_scores) or 0.0
    duration = end - start + 1
    duration_score = 100.0 * _ramp(duration, cfg.min_duration, 25.0)
    strength = round(_clamp(0.5 * peak + 0.25 * avg + 0.25 * duration_score, 0.0, 100.0), 1)

    window = [bars[i] for i in range(start, end + 1)]
    price_low = min(item["low"] for item in window)
    price_high = max(item["high"] for item in window)
    total_amount = 0.0
    net_amount = 0.0
    vol_ratios: List[float] = []
    for i in range(start, end + 1):
        row = bars[i]
        amount = row["amount"] or (row["close"] * row["volume"])
        total_amount += amount
        if row["close"] > row["open"]:
            net_amount += amount
        elif row["close"] < row["open"]:
            net_amount -= amount
        ratio = features[i]["vol_ratio"] if features[i] else None
        if ratio is not None:
            vol_ratios.append(ratio)

    return {
        "start_date": bars[start]["date"],
        "end_date": bars[end]["date"],
        "start_index": start,
        "end_index": end,
        "duration_days": duration,
        "strength_score": strength,
        "grade": _grade(strength, duration, cfg),
        "peak_score": round(peak, 1),
        "avg_score": round(avg, 1),
        "price_low": round(price_low, 3),
        "price_high": round(price_high, 3),
        "price_range_pct": round((price_high / price_low - 1.0) * 100.0, 2) if price_low else None,
        "avg_volume_ratio": round(_mean(vol_ratios), 2) if vol_ratios else None,
        "net_flow_ratio": round(net_amount / total_amount, 3) if total_amount > 0 else None,
    }


def _verify_zone(
    zone: Dict[str, Any],
    bars: Sequence[Dict[str, Any]],
    cfg: AccumulationConfig,
) -> Dict[str, Any]:
    end = zone["end_index"]
    base = bars[end]["close"]
    forward = min(cfg.forward_bars, len(bars) - 1 - end)
    detail: Dict[str, Any] = {
        "forward_bars": forward,
        "ret_5d_pct": None,
        "ret_10d_pct": None,
        "ret_20d_pct": None,
        "max_gain_pct": None,
        "max_drawdown_pct": None,
        "breakout": False,
        "verdict": "pending",
    }
    if forward <= 0 or base <= 0:
        return detail

    def _close_at(offset: int) -> Optional[float]:
        if offset > forward:
            return None
        return bars[end + offset]["close"]

    detail["ret_5d_pct"] = _round_opt(_pct(_close_at(min(5, forward)), base))
    detail["ret_10d_pct"] = _round_opt(_pct(_close_at(min(10, forward)), base)) if forward >= 5 else None
    detail["ret_20d_pct"] = _round_opt(_pct(_close_at(min(20, forward)), base)) if forward >= 10 else None

    future = [bars[end + offset] for offset in range(1, forward + 1)]
    max_high = max(item["high"] for item in future)
    min_low = min(item["low"] for item in future)
    detail["max_gain_pct"] = round((max_high / base - 1.0) * 100.0, 2)
    detail["max_drawdown_pct"] = round((min_low / base - 1.0) * 100.0, 2)
    detail["breakout"] = max_high > zone["price_high"] * 1.03

    if forward < 10:
        detail["verdict"] = "pending"
        return detail
    ret10 = detail["ret_10d_pct"] or 0.0
    if ret10 >= 3.0 or detail["breakout"]:
        detail["verdict"] = "validated"
    elif ret10 <= -5.0 or min_low < zone["price_low"] * 0.97:
        detail["verdict"] = "failed"
    else:
        detail["verdict"] = "neutral"
    return detail


def _round_opt(value: Optional[float]) -> Optional[float]:
    return None if value is None else round(value, 2)


def _zone_stats(zones: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    closed = [z for z in zones if z["verification"]["verdict"] != "pending"]
    validated = [z for z in closed if z["verification"]["verdict"] == "validated"]
    failed = [z for z in closed if z["verification"]["verdict"] == "failed"]
    gains = [
        z["verification"]["max_gain_pct"] for z in validated
        if z["verification"]["max_gain_pct"] is not None
    ]
    durations = [z["duration_days"] for z in validated]
    return {
        "zones": len(zones),
        "closed": len(closed),
        "validated": len(validated),
        "failed": len(failed),
        "hit_rate": round(len(validated) / len(closed), 3) if closed else None,
        "avg_forward_gain_pct": round(_mean(gains), 2) if gains else None,
        "avg_validated_duration": round(_mean(durations), 1) if durations else None,
    }


def _build_outlook(zone: Dict[str, Any], stats: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """基于同股历史已验证区间，给出潜在后续走势参考；无历史证据时返回 None。"""
    if not stats.get("validated"):
        return None
    avg_gain = stats.get("avg_forward_gain_pct")
    if avg_gain is None:
        return None
    return {
        "historical_hit_rate": stats.get("hit_rate"),
        "sample_size": stats.get("validated"),
        "avg_forward_gain_pct": avg_gain,
        "expected_days": stats.get("avg_validated_duration"),
        "target_price_low": round(zone["price_low"] * (1.0 + avg_gain / 100.0), 3),
        "target_price_high": round(zone["price_high"] * (1.0 + avg_gain / 100.0), 3),
        "basis": "同股历史同类吸筹区间突破后的平均最大涨幅，仅作参考，不构成预测",
    }


# ────────────────────────────────────────────────────────────────────────────
# 主入口
# ────────────────────────────────────────────────────────────────────────────

def detect(bars: Sequence[Dict[str, Any]], config: Optional[AccumulationConfig] = None) -> Dict[str, Any]:
    """识别主力吸筹区间并返回结构化结果。

    Returns:
        dict: ``bars_used`` / ``zones`` / ``active_zone`` / ``early_signal`` / ``stats`` /
        ``latest_date`` / ``data_quality``。
    """
    cfg = config or AccumulationConfig()
    rows = _normalize_bars(bars)
    if len(rows) < cfg.min_bars:
        return {
            "bars_used": len(rows),
            "latest_date": rows[-1]["date"] if rows else None,
            "zones": [],
            "active_zone": None,
            "early_signal": None,
            "stats": _zone_stats([]),
            "data_quality": "insufficient",
        }

    obv = _obv_series(rows)
    features: List[Optional[Dict[str, float]]] = [None] * len(rows)
    scored: List[Optional[Dict[str, Any]]] = [None] * len(rows)
    for i in range(len(rows)):
        feat = _day_features(rows, i, obv)
        if feat is None:
            continue
        features[i] = feat
        scored[i] = _score_day(feat)

    zones: List[Dict[str, Any]] = []
    current_start: Optional[int] = None
    gap = 0
    zone_low = 0.0

    def _flush(end_index: int) -> None:
        nonlocal current_start
        if current_start is None:
            return
        if end_index - current_start + 1 >= cfg.min_duration:
            zone = _build_zone(rows, features, scored, current_start, end_index, cfg)
            zone["status"] = "active" if end_index == len(rows) - 1 else "closed"
            zone["verification"] = _verify_zone(zone, rows, cfg)
            zones.append(zone)
        current_start = None

    for i in range(_WARMUP, len(rows)):
        feat = features[i]
        s = scored[i]
        if feat is None or s is None:
            if current_start is not None:
                gap += 1
                if gap > cfg.max_gap:
                    _flush(i - gap)
                    gap = 0
            continue

        qualifies = _qualifies(feat, s, cfg)
        if current_start is None:
            if qualifies:
                current_start = i
                gap = 0
                zone_low = rows[i]["low"]
            continue

        zone_low = min(zone_low, rows[i]["low"])
        breakdown = rows[i]["close"] < zone_low * 0.97
        overextended = feat["dev20"] is not None and feat["dev20"] > 12.0
        continues = _qualifies(feat, s, cfg, threshold=cfg.exit_score)
        if continues:
            gap = 0
        else:
            gap += 1

        if breakdown or overextended or gap > cfg.max_gap:
            _flush(i - gap if not (breakdown or overextended) else i - 1)
            gap = 0
            if (breakdown or overextended) and qualifies:
                current_start = i
                zone_low = rows[i]["low"]

    if current_start is not None:
        _flush(len(rows) - 1)

    if len(zones) > cfg.max_zones:
        zones = zones[-cfg.max_zones:]

    active_zone = None
    for zone in reversed(zones):
        if zone["status"] == "active":
            active_zone = zone
            break

    stats = _zone_stats(zones)
    for zone in zones:
        zone["outlook"] = _build_outlook(zone, stats) if zone is active_zone else None

    early_signal = _build_early_signal(rows, features, scored, cfg, stats)

    return {
        "bars_used": len(rows),
        "latest_date": rows[-1]["date"],
        "zones": zones,
        "active_zone": active_zone,
        "early_signal": early_signal,
        "stats": stats,
        "data_quality": "ok",
    }


def _build_early_signal(
    rows: Sequence[Dict[str, Any]],
    features: List[Optional[Dict[str, float]]],
    scored: List[Optional[Dict[str, Any]]],
    cfg: AccumulationConfig,
    stats: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """最近 N 日内新起的一段连续吸筹日 → 初始预警（早于区间确认）。"""
    latest = len(rows) - 1
    run_start = latest
    while run_start > _WARMUP:
        prev = scored[run_start - 1]
        feat_prev = features[run_start - 1]
        if prev is None or feat_prev is None or not _qualifies(feat_prev, prev, cfg):
            break
        run_start -= 1
    today = scored[latest]
    if today is None or not _qualifies(features[latest], today, cfg):
        return None
    length = latest - run_start + 1
    if length < 2 or latest - run_start >= cfg.alert_recent_bars:
        return None

    window = rows[run_start:latest + 1]
    price_low = min(item["low"] for item in window)
    price_high = max(item["high"] for item in window)
    scores = [scored[i]["score"] for i in range(run_start, latest + 1) if scored[i]]
    peak = max(scores) if scores else 0.0
    strength = round(_clamp(0.70 * peak + 0.30 * (100.0 * _ramp(length, 2, 10)), 0.0, 100.0), 1)
    grade = _grade(strength, length, cfg)

    total_amount = 0.0
    net_amount = 0.0
    for i in range(run_start, latest + 1):
        row = rows[i]
        amount = row["amount"] or (row["close"] * row["volume"])
        total_amount += amount
        if row["close"] > row["open"]:
            net_amount += amount
        elif row["close"] < row["open"]:
            net_amount -= amount

    zone_preview = {
        "start_date": rows[run_start]["date"],
        "end_date": rows[latest]["date"],
        "duration_days": length,
        "strength_score": strength,
        "grade": grade,
        "price_low": round(price_low, 3),
        "price_high": round(price_high, 3),
        "net_flow_ratio": round(net_amount / total_amount, 3) if total_amount > 0 else None,
    }
    level = "strong" if grade == "strong" else ("confirm" if grade == "medium" else "watch")
    outlook = _build_outlook(zone_preview, stats)
    message = (
        f"检测到主力吸筹早期信号：{rows[run_start]['date']} 起连续 {length} 个交易日"
        f"量价同步转强，强度 {strength} 分（{_grade_label(grade)}）"
    )
    if outlook and outlook.get("avg_forward_gain_pct") is not None:
        message += (
            f"；历史同类区间平均最大涨幅 +{outlook['avg_forward_gain_pct']}%"
            f"（{outlook.get('sample_size')} 个样本）"
        )
    return {
        "signal": "capital_accumulation_start",
        "level": level,
        "trigger_date": rows[latest]["date"],
        "score": round(today["score"], 1),
        "zone_preview": zone_preview,
        "outlook": outlook,
        "message": message,
    }


def _grade_label(grade: str) -> str:
    return {"strong": "强", "medium": "中", "weak": "弱"}.get(grade, "弱")
