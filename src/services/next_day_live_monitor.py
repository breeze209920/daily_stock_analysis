# -*- coding: utf-8 -*-
"""「下一交易日固定预测」× 「实时动态高低收」的对照与风险提示。

用途
    「甲乙K线分析预测」卡片上半部分是**固定预测四价**（收盘后生成、当次不再变化），
    下半部分要新增一行**实时动态**（当前交易日的运行高 / 运行低 / 最新价），
    由实时行情接口高频刷新。两者必须**口径分明**，不能被读成同一个东西：

      · 固定预测：目标交易日 = 下一交易日，来源 = 评分快照（panel / engine）；
      · 实时动态：属于**当前交易日**，来源 = 实时行情（10s TTL 缓存）。

    因此本模块只在「预测目标日 == 实时行情所处的交易日」时才给出**可比对照**
    （涨跌偏移、区间位置、是否突破区间）；否则只并列展示，并给出口径提示，
    避免拿"明天的预测"去和"今天的实时价"硬比——那正是这类卡片最容易误导人的地方。

风险提示分级
    danger：实时最低已跌破预测最低（下行偏离，预测区间失效）；
    warn  ：实时最高已突破预测最高；行情滞后；实时价接近区间上下沿；
    info  ：不可比（口径不同日）、已收盘（取最近一次行情）、实时行情不可用。
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

#: 实时价距预测上/下沿不足该比例（%）时给「接近」提示
DEFAULT_BAND_WARN_PCT = 0.3
#: 行情更新时间超过该秒数视为滞后（实时接口本身有 10s 缓存，故放宽到 2 分钟）
DEFAULT_STALE_AFTER_SECONDS = 120
#: 当日涨跌判定的「震荡带」：|预估涨跌幅| 小于该值算震荡（避免把噪音读成方向）
TODAY_BIAS_FLAT_PCT = 0.2
#: 预估涨跌幅绝对值达到该值算「强」
TODAY_BIAS_STRONG_PCT = 0.8

#: A 股连续竞价时段（分钟）：09:30-11:30 + 13:00-15:00 = 240
_SESSION_SEGMENTS = ((9 * 60 + 30, 11 * 60 + 30), (13 * 60, 15 * 60))
_SESSION_MINUTES = sum(end - start for start, end in _SESSION_SEGMENTS)

#: 行情时间戳口径：``fetch_realtime_quote`` 用服务器本地时间（沪深市场 → Asia/Shanghai）
#: 生成**裸时间**。此前按 UTC 解释它，于是"距今秒数"恒为 −8 小时，滞后检测被静默废掉
#: （2026-10-15 盘中巡检脚本首次运行发现，见 scripts/audit_next_day_live.py）。
try:
    from zoneinfo import ZoneInfo

    _QUOTE_TZ = ZoneInfo("Asia/Shanghai")
except Exception:  # noqa: BLE001 - 缺 tzdata 时退化为固定 +8 偏移
    _QUOTE_TZ = timezone(timedelta(hours=8))


def _num(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if out != out or out <= 0:  # NaN / 非正价
        return None
    return out


def _pct(value: Optional[float], base: Optional[float]) -> Optional[float]:
    """相对偏差（%）：(value - base) / base * 100；任一侧缺失返回 None。"""
    if value is None or base is None or base == 0:
        return None
    return round((value - base) / base * 100.0, 2)


def _stale_seconds(updated_at: Any, now: Optional[datetime]) -> Optional[float]:
    """行情时间戳距现在的秒数（≥0）。裸时间一律按行情口径（Asia/Shanghai）解释。"""
    if not updated_at:
        return None
    try:
        parsed = datetime.fromisoformat(str(updated_at).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    ref = now or datetime.now(_QUOTE_TZ)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_QUOTE_TZ)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=_QUOTE_TZ)
    return max(0.0, round((ref - parsed).total_seconds(), 1))


def _session_progress(now: Optional[datetime]) -> float:
    """当日连续竞价进度（0~1）：用于「越接近收盘越信最新价」的权重。

    口径：09:30-11:30 与 13:00-15:00 共 240 分钟；盘前为 0、收盘后为 1。
    时间一律按行情口径（Asia/Shanghai）解释。
    """
    ref = now or datetime.now(_QUOTE_TZ)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=_QUOTE_TZ)
    else:
        ref = ref.astimezone(_QUOTE_TZ)
    minutes = ref.hour * 60 + ref.minute + ref.second / 60.0
    elapsed = 0.0
    for start, end in _SESSION_SEGMENTS:
        if minutes <= start:
            break
        elapsed += min(minutes, end) - start
    return round(min(1.0, max(0.0, elapsed / _SESSION_MINUTES)), 4)


def _estimate_close(
    last: Optional[float],
    vwap: Optional[float],
    open_: Optional[float],
    progress: float,
    *,
    is_trading: bool,
    session: str,
) -> Tuple[Optional[float], str]:
    """动态预估当日收盘价（**不是**固定预测；口径显式返回给前端展示）。

    规则（诚实、可解释、不臆造）：
      · 已收盘：最新价即当日收盘价 → 取最新价，口径 ``closed``；
      · 盘中：``est = (1-progress)·锚 + progress·最新价``——早盘成交稀疏、最新价噪声大，
        以当日均价（VWAP）为锚，随时间线性切换到最新价（尾盘几乎等于最新价）；
        均价不可得（缺成交额/成交量）时退化为最新价，口径 ``last_only``；
      · 集合竞价（开盘价已出、尚未连续竞价）：以开盘价为锚，口径 ``auction_open``。
    """
    if last is None:
        return None, "unavailable"
    if not is_trading and session in ("postmarket", "non_trading"):
        return last, "closed"
    if progress <= 0.0 and open_ is not None and session in ("premarket", "unknown"):
        return open_, "auction_open"
    anchor = vwap if vwap is not None else open_
    if anchor is None:
        return last, "last_only"
    est = (1.0 - progress) * anchor + progress * last
    return round(est, 3), ("vwap_to_last" if vwap is not None else "open_to_last")


def _estimate_note(method: str, progress: float) -> str:
    """给「动态预估收盘」配上可读口径（前端直接展示，避免读者猜算法）。"""
    if method == "closed":
        return "已收盘：动态值即当日收盘价"
    if method == "auction_open":
        return "集合竞价阶段：以开盘价预估（连续竞价后按均价→最新价逐级切换）"
    if method == "vwap_to_last":
        return "盘中预估：以当日均价为锚，随时间推进切换到最新价（当前进度 %.0f%%）" % (
            progress * 100.0)
    if method == "open_to_last":
        return "盘中预估：缺少成交额，以开盘价为锚线性切换到最新价（当前进度 %.0f%%）" % (
            progress * 100.0)
    if method == "last_only":
        return "盘中预估：缺少均价锚，暂以最新价替代"
    return "动态预估不可用"


def _vwap_from_quote(
    volume: Optional[float],
    amount: Optional[float],
    low: Optional[float],
    high: Optional[float],
) -> Optional[float]:
    """从成交额/成交量推算当日均价，并用「当日高低区间」自校验单位。

    为什么不能直接 ``amount / (volume * 100)``：行情源的 ``volume`` 单位在不同通道间
    并不一致（有的按「手」、有的按「股」），此前按手折算会算出约 1/100 的均价
    （2026-10-15 线上核对：价格 11.41 而算出的 VWAP 是 0.114）。这会让盘中预估收盘
    整体偏离 1 个数量级。故这里两种折算都试，**只有落在当日 [low, high] 附近**的才采用，
    否则返回 None（退化为「开盘价→最新价」口径，宁可少一个锚也不臆造）。
    """
    if not volume or not amount or volume <= 0 or amount <= 0:
        return None
    if not low or not high or high < low:
        return None
    for factor in (1.0, 100.0):
        candidate = amount / (volume * factor)
        if low * 0.98 <= candidate <= high * 1.02:
            return round(candidate, 4)
    return None


def build_live_monitor(
    prediction: Optional[Dict[str, Any]],
    live: Optional[Dict[str, Any]],
    *,
    now: Optional[datetime] = None,
    band_warn_pct: float = DEFAULT_BAND_WARN_PCT,
    stale_after_seconds: float = DEFAULT_STALE_AFTER_SECONDS,
) -> Dict[str, Any]:
    """把「固定预测」与「实时动态」组装成给前端的一段结构化数据（含风险提示）。

    Args:
        prediction: 评分快照里的 ``prediction``（含 open/high/low/close/prev_close/target_date）。
        live: 实时行情（含 price/high/low/prev_close/market_phase/trade_date/updated_at/is_trading）。
    """
    warnings: List[Dict[str, str]] = []
    pred_high = _num((prediction or {}).get("high"))
    pred_low = _num((prediction or {}).get("low"))
    pred_close = _num((prediction or {}).get("close"))
    pred_target = str((prediction or {}).get("target_date") or "")[:10] or None

    live_high = _num((live or {}).get("high"))
    live_low = _num((live or {}).get("low"))
    live_open = _num((live or {}).get("open"))
    live_last = _num((live or {}).get("price")) or _num((live or {}).get("close"))
    live_prev_close = _num((live or {}).get("prev_close"))
    live_trade_date = str((live or {}).get("trade_date") or "")[:10] or None
    session = str((live or {}).get("market_phase") or "unknown")
    is_trading = bool((live or {}).get("is_trading"))
    stale = _stale_seconds((live or {}).get("updated_at"), now)

    # 当日均价（VWAP）：单位由 _vwap_from_quote 用当日高低区间自校验（源口径不一致）
    vwap = _vwap_from_quote(
        _num((live or {}).get("volume")),
        _num((live or {}).get("amount")),
        live_low,
        live_high,
    )
    progress = _session_progress(now)
    est_close, est_method = _estimate_close(
        live_last, vwap, live_open, progress, is_trading=is_trading, session=session)

    # 当天涨跌预判：以「动态预估收盘」对昨收的偏离为准（口径=预估，不是固定预测）
    today_change_pct = None
    today_bias: Dict[str, Any] = {"label": "unknown", "change_pct": None,
                                 "strength": None, "basis": est_method, "note": None}
    if est_close is not None and live_prev_close:
        today_change_pct = round((est_close - live_prev_close) / live_prev_close * 100.0, 2)
        if today_change_pct > TODAY_BIAS_FLAT_PCT:
            label = "up"
        elif today_change_pct < -TODAY_BIAS_FLAT_PCT:
            label = "down"
        else:
            label = "flat"
        today_bias = {
            "label": label,
            "change_pct": today_change_pct,
            "strength": ("strong" if abs(today_change_pct) >= TODAY_BIAS_STRONG_PCT else "weak"),
            "basis": est_method,
            "note": _estimate_note(est_method, progress),
        }

    live_available = any(v is not None for v in (live_high, live_low, live_last))
    if not live_available:
        warnings.append({
            "level": "info", "code": "live_unavailable",
            "text": "实时行情暂不可用，动态值将在行情恢复后自动刷新（固定预测不受影响）",
        })
    if stale is not None and stale > stale_after_seconds:
        warnings.append({
            "level": "warn", "code": "live_stale",
            "text": f"行情更新时间距今约 {int(stale)} 秒，动态值可能滞后",
        })
    if live_available and not is_trading:
        warnings.append({
            "level": "info", "code": "session_closed",
            "text": f"当前非交易时段（{session}），动态值为最近一次行情",
        })

    # 可比性：只有「预测目标日 == 实时行情所属交易日」才做区间对照
    comparable = bool(pred_target and live_trade_date and pred_target == live_trade_date)
    if pred_high is None or pred_low is None:
        warnings.append({
            "level": "info", "code": "prediction_unavailable",
            "text": "缺少固定预测区间，无法给出区间对照",
        })
    elif live_available and pred_target and live_trade_date and not comparable:
        warnings.append({
            "level": "info", "code": "different_session",
            "text": f"固定预测目标日为 {pred_target}，实时动态属于 {live_trade_date}，两者不可直接比对",
        })

    compare: Dict[str, Any] = {
        "comparable": comparable,
        "high_pct": None, "low_pct": None, "last_pct": None,
        "range_position_pct": None, "breached": None, "band_covered": None,
    }
    if comparable and live_available and pred_high is not None and pred_low is not None:
        compare["high_pct"] = _pct(live_high, pred_high)
        compare["low_pct"] = _pct(live_low, pred_low)
        compare["last_pct"] = _pct(live_last, pred_close)
        if live_last is not None and pred_high > pred_low:
            pos = (live_last - pred_low) / (pred_high - pred_low) * 100.0
            compare["range_position_pct"] = round(min(200.0, max(-100.0, pos)), 1)
        breached = None
        if live_high is not None and live_high > pred_high:
            breached = "above"
        elif live_low is not None and live_low < pred_low:
            breached = "below"
        compare["breached"] = breached
        compare["band_covered"] = breached is None

        if breached == "below":
            warnings.append({
                "level": "danger", "code": "broke_predicted_low",
                "text": f"实际最低 {live_low:.2f} 已跌破预测最低 {pred_low:.2f}，"
                        "预测下限失效，注意下行风险",
            })
        if breached == "above":
            warnings.append({
                "level": "warn", "code": "broke_predicted_high",
                "text": f"实际最高 {live_high:.2f} 已突破预测最高 {pred_high:.2f}，"
                        "预测上限失效，勿按原区间追高",
            })
        near = max(0.0, float(band_warn_pct)) / 100.0
        if breached is None and near > 0:
            if live_high is not None and live_high >= pred_high * (1 - near):
                warnings.append({
                    "level": "warn", "code": "near_predicted_high",
                    "text": f"实时最高 {live_high:.2f} 已接近预测最高 {pred_high:.2f}",
                })
            if live_low is not None and live_low <= pred_low * (1 + near):
                warnings.append({
                    "level": "warn", "code": "near_predicted_low",
                    "text": f"实时最低 {live_low:.2f} 已接近预测最低 {pred_low:.2f}",
                })
        # 实时预判 vs 固定预测：同交易日时两者方向不一致是重要提醒
        # （固定预测是收盘后那份；实时预判随行情变化——背离说明盘中走势在修正预期）
        if today_bias["label"] in ("up", "down") and pred_close and live_prev_close:
            pred_dir = "up" if pred_close > live_prev_close else (
                "down" if pred_close < live_prev_close else "flat")
            if pred_dir in ("up", "down") and pred_dir != today_bias["label"]:
                warnings.append({
                    "level": "warn", "code": "today_bias_diverges",
                    "text": f"盘中预判{'上涨' if today_bias['label'] == 'up' else '下跌'}"
                            f"（预估收盘 {est_close:.2f}），与固定预测方向"
                            f"{'看涨' if pred_dir == 'up' else '看跌'}不一致，注意修正预期",
                })

    return {
        "prediction_status": "ok" if pred_high is not None and pred_low is not None else "unavailable",
        "prediction_target_date": pred_target,
        "live_available": live_available,
        "session": session,
        "is_trading": is_trading,
        "dynamic": {
            "open": live_open,
            "high": live_high, "low": live_low, "last": live_last,
            "prev_close": live_prev_close,
            "change_pct": (round(float(live["change_pct"]), 2)
                           if isinstance((live or {}).get("change_pct"), (int, float)) else None),
            "vwap": (round(vwap, 3) if vwap is not None else None),
            "session_progress": progress,
            "close_estimate": est_close,
            "close_estimate_method": est_method,
            "close_estimate_note": _estimate_note(est_method, progress),
            "trade_date": live_trade_date,
            "updated_at": (live or {}).get("updated_at"),
            "stale_seconds": stale,
            "data_source": (live or {}).get("data_source"),
        },
        "today_bias": today_bias,
        "compare": compare,
        "warnings": warnings,
    }
