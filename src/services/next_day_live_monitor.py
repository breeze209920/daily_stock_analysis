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

import math
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Mapping, Optional, Tuple

from src.services.ohlc_gap import DEFAULT_ANCHOR_TOLERANCE_PCT

#: 实时价距预测上/下沿不足该比例（%）时给「接近」提示
DEFAULT_BAND_WARN_PCT = 0.3
#: 行情更新时间超过该秒数视为滞后（实时接口本身有 10s 缓存，故放宽到 2 分钟）
DEFAULT_STALE_AFTER_SECONDS = 120
#: 当日涨跌判定的「震荡带」：|预估涨跌幅| 小于该值算震荡（避免把噪音读成方向）
TODAY_BIAS_FLAT_PCT = 0.2
#: 预估涨跌幅绝对值达到该值算「强」
TODAY_BIAS_STRONG_PCT = 0.8

#: 「动态四价预测」剩余波动空间的收敛指数：extent = 半幅 × (1-进度)^EXP
#: EXP=0.5 即随机游走口径——日内振幅随时间按平方根扩张，故「剩余空间」按剩余时间的平方根收缩；
#: 收盘时 extent=0，动态预测自然收敛到当日已实现值（不留下凭空的预测尾巴）。
DEFAULT_REMAINING_RANGE_EXP = 0.5

#: 时段代码 → 中文说明（提示文案里用；午休单独一档，见 session 归一化）
SESSION_TEXT = {
    "lunch_break": "午间休市",
    "postmarket": "已收盘",
    "premarket": "盘前",
    "non_trading": "非交易日",
    "intraday": "盘中",
}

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
    """价格口径：有限且 >0。NaN / Infinity / 非正价一律视为缺失。"""
    if isinstance(value, bool) or value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(out) or out <= 0:  # NaN / Infinity / 非正价
        return None
    return out


def _signed_num(value: Any) -> Optional[float]:
    """带符号口径（涨跌幅等）：只要求有限，允许 0 与负数。"""
    if isinstance(value, bool) or value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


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


def session_progress(now: Optional[datetime] = None) -> float:
    """公开口径：当日连续竞价进度 0~1（供实时特征链路复用，避免多套进度算法）。"""
    return _session_progress(now)


def quote_stale_seconds(updated_at: Any, now: Optional[datetime] = None) -> Optional[float]:
    """公开口径：行情时间戳距现在的秒数（供实时链路的新鲜度门禁复用）。"""
    return _stale_seconds(updated_at, now)


def validate_snapshot_alignment(
    live: Optional[Mapping[str, Any]],
    prediction: Optional[Mapping[str, Any]],
    *,
    now: Optional[datetime] = None,
    stale_after_seconds: float = DEFAULT_STALE_AFTER_SECONDS,
    anchor_tolerance_pct: float = DEFAULT_ANCHOR_TOLERANCE_PCT,
) -> Dict[str, Any]:
    """校验实时快照与固定预测是否同一交易日、同一前收尺度，并可被当作当日终值。

    2026-12-30 盘前事故（00:00~02:47）：上游返回的是 12-29 收盘快照，旧链路把
    `trade_date` 写成 12-30、`market_phase` 判成 postmarket，OHLC 自洽检查（high<low /
    last 越界）完全通过，于是 4 条 0930 动态四价把昨日 OHLC 当成今日终值。
    本函数把「交易日归属 / 基准前收尺度 / 盘前不得宣称收盘」显式提升为校验门禁。

    返回 ``aligned`` 表示可用于「当日已收盘、9:25 重判、盘中台账留痕」；
    ``stale`` 只作为置信度与告警信号，不否决盘后正常收盘快照。
    """
    live_map = live or {}
    pred_map = prediction or {}
    live_date = str(live_map.get("trade_date") or "")[:10] or None
    pred_date = str(pred_map.get("target_date") or "")[:10] or None
    live_prev = _num(live_map.get("prev_close"))
    pred_prev = _num(pred_map.get("prev_close"))
    stale = _stale_seconds(live_map.get("updated_at"), now)
    session = str(live_map.get("market_phase") or "unknown")
    is_trading = bool(live_map.get("is_trading"))

    flags: List[str] = []
    reasons: List[str] = []
    date_unknown = live_date is None
    if date_unknown:
        flags.append("quote_date_unknown")
        reasons.append("实时快照缺少可验证的归属交易日，不得当作当日终值")
    date_mismatch = bool(live_date and pred_date and live_date != pred_date)
    if date_mismatch:
        flags.append("date_mismatch")
        reasons.append(f"实时快照属于 {live_date}，固定预测目标日为 {pred_date}")

    anchor_diff_pct: Optional[float] = None
    anchor_mismatch = False
    if live_prev and pred_prev and live_prev > 0:
        anchor_diff_pct = round((live_prev - pred_prev) / pred_prev * 100.0, 3)
        if abs(anchor_diff_pct) > anchor_tolerance_pct:
            anchor_mismatch = True
            flags.append("anchor_mismatch")
            reasons.append(f"实时前收 {live_prev:.2f} 与固定预测基准前收 {pred_prev:.2f} "
                           f"相差 {anchor_diff_pct:+.2f}%")

    stale_flag = stale is not None and stale > stale_after_seconds
    if stale_flag:
        flags.append("stale")
        reasons.append(f"行情时间戳距今 {stale:.0f}s，超过 {stale_after_seconds:.0f}s")

    ref = now or datetime.now(_QUOTE_TZ)
    if ref.tzinfo is None:
        ref = ref.replace(tzinfo=_QUOTE_TZ)
    else:
        ref = ref.astimezone(_QUOTE_TZ)
    # 池分支曾透传昨夜残留的 postmarket，凌晨 00:00~09:00 不可能产生当日收盘价
    premarket_closed_claim = (not is_trading) and (
        session == "premarket" or (ref.hour * 60 + ref.minute < 9 * 60 and session == "postmarket")
    )
    if premarket_closed_claim:
        flags.append("premarket_closed_claim")
        reasons.append("盘前阶段不可能产生当日收盘价")

    aligned = not (date_unknown or date_mismatch or anchor_mismatch or premarket_closed_claim)
    return {
        "aligned": aligned,
        "date_unknown": date_unknown,
        "date_mismatch": date_mismatch,
        "anchor_mismatch": anchor_mismatch,
        "anchor_diff_pct": anchor_diff_pct,
        "stale": stale_flag,
        "stale_seconds": stale,
        "premarket_closed_claim": premarket_closed_claim,
        "flags": flags,
        "reasons": reasons,
        "quote_trade_date": live_date,
        "expected_trade_date": pred_date,
    }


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
    # 「已收盘」只能用于当天真的收了：
    #   · non_trading（周末/节假日）：最新价就是最近一个交易日的收盘价 ✓；
    #   · postmarket：收盘之后 ✓。
    # 午间休市（lunch_break，行情源已单列）不算收盘——否则上午 11:30 的价会被当成
    # 「当日收盘价」写进四价预测（2026-10-16 11:47 线上实测过「收盘 8.23（已收盘）」）。
    # 午休走下面的加权口径，给一个诚实的预估值。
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


def _norm_cdf(z: float) -> float:
    """标准正态 CDF（用 math.erf，避免为一次概率估计引入 scipy）。"""
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


def _expected_day_amplitude(
    *,
    pred_high: Optional[float],
    pred_low: Optional[float],
    realized_high: Optional[float],
    realized_low: Optional[float],
    progress: float,
    change_pct: Optional[float] = None,
    min_ratio: float = 0.5,
    max_ratio: float = 4.0,
    early_ratio: float = 1.5,
    material_move_pct: float = 1.5,
) -> Tuple[Optional[float], str]:
    """当日振幅（全天最高−最低）的估计：**优先用盘中已经走出来的振幅按进度外推**。

    为什么不能只用固定预测区间（2026-10-16 用户实测后优化）：固定预测是收盘后按上一交易日
    生成的；当天跳空到区间之外时（实测固定区间 8.06~8.31、集合竞价 8.34），把它当硬边界，
    "当日高低"会被直接压成现价——四价动态退化成 8.34/8.34/8.34，等于没有预测。

    口径（每一档都说清楚，前端可直接展示）：
      · 盘中（进度 ≥ 10% 且当日已有振幅）：``振幅 = 已实现振幅 / sqrt(进度)``——随机游走口径下
        振幅随时间的**平方根**增长，故用已实现振幅反推全天；再用固定区间宽度把它夹在
        ``[0.5x, 4x]`` 内，避免拿很短的时间窗外推出离谱振幅；
      · 盘前 / 集合竞价（还没有日内振幅）：退回固定预测区间宽度——**只借振幅量级，不借它的位置**；
      · 两者都没有：返回 None（调用方不臆造，退回"已实现极值"口径）。

    动态补偿（2026-10-16 用户实测「大跌大涨预测不足」后加的三条，全部按台賬口径可回测）：
      ① **早切换**：已实现振幅一旦达到固定带宽的 ``early_ratio``（1.5 倍）就立刻改用盘中口径，
         不再等 10% 进度——大跌/大涨当天往往开盘半小时就把振幅拉开了；
      ② **上限从 3x 放宽到 4x**：原上限会在真波动日把补偿夹掉（实测 600623 在 10-15 跌 7%，
         固定带宽只有 2.6~3.4% → 3x 刚好夹住），放宽后仍由**当日涨跌停**兜底（物理边界）；
      ③ **涨跌幅下限**：当日净涨跌幅本身就是振幅的下界（当日区间必然包含它），
         于是 ``振幅 ≥ |涨跌幅|``——这条让"单边大跌"当天不会给出窄区间。
    """
    band = (float(pred_high) - float(pred_low)) if (
        pred_high is not None and pred_low is not None and float(pred_high) > float(pred_low)) else None
    # 只有**实质波动**的净涨跌幅才当振幅下界：0.4% 的小波动说明不了全天振幅，
    # 拿它当宽度会把"没有任何振幅依据"变成"凭空给一个区间"（回归用例钉住了这一点）。
    raw_move = abs(change_pct) if _signed_num(change_pct) is not None else None
    move = raw_move if (raw_move is not None and raw_move >= material_move_pct) else None
    realized_range = (float(realized_high) - float(realized_low)) if (
        realized_high is not None and realized_low is not None
        and float(realized_high) > float(realized_low)) else None
    big_move = bool(band and realized_range is not None and realized_range >= band * early_ratio)
    if realized_range is not None and (progress >= 0.1 or big_move):
        amplitude = realized_range / math.sqrt(max(0.05, progress))
        if band:
            amplitude = min(max(amplitude, band * min_ratio), band * max_ratio)
        if move is not None:
            amplitude = max(amplitude, move)
        return round(amplitude, 4), ("intraday_big_move" if big_move and progress < 0.1 else "intraday")
    if band:
        # 有固定区间时仍以它的宽度为准（涨跌幅下界只在**没有**固定区间时兜底：
        # 否则 09:25 竞价那点小缺口会把区间整体撑宽，反而不准）
        return round(band, 4), "fixed_band"
    if move is not None:
        return round(move, 4), "change_only"
    return None, "none"


def _band_position(
    last: Optional[float],
    pred_high: Optional[float],
    pred_low: Optional[float],
) -> Optional[str]:
    """现价相对固定预测区间的位置：``inside`` / ``above`` / ``below``（缺数据返回 None）。"""
    if last is None or pred_high is None or pred_low is None:
        return None
    if float(last) > float(pred_high):
        return "above"
    if float(last) < float(pred_low):
        return "below"
    return "inside"


def _day_price_limits(
    code: str,
    prev_close: Optional[float],
    *,
    as_of: Any = None,
    name: Optional[str] = None,
) -> Tuple[Optional[float], Optional[float]]:
    """按当日目标交易日计算涨跌停价，拿不到规则时不做上下界钳制。"""
    if not code or prev_close is None or float(prev_close) <= 0:
        return None, None
    try:
        from src.core.price_limit import limit_prices

        return limit_prices(code, float(prev_close), as_of=as_of, name=name)
    except Exception:  # noqa: BLE001 - 拿不到限制就不钳制（fail-open）
        return None, None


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


def _dynamic_four_price(
    *,
    pred_open: Optional[float],
    pred_high: Optional[float],
    pred_low: Optional[float],
    live_open: Optional[float],
    live_high: Optional[float],
    live_low: Optional[float],
    last: Optional[float],
    est_close: Optional[float],
    progress: float,
    is_trading: bool,
    session: str,
    prev_close: Optional[float] = None,
    code: str = "",
    as_of: Any = None,
    name: Optional[str] = None,
    change_pct: Optional[float] = None,
    exp: float = DEFAULT_REMAINING_RANGE_EXP,
    adjustment: Optional[Dict[str, Any]] = None,
    stale_seconds: Optional[float] = None,
    day_aligned: bool = True,
) -> Dict[str, Any]:
    """当日四价的**实时预测**（与「收盘后生成、当天不再变」的固定预测是两回事）。

    口径（每一价都说清楚，前端逐格标注）：
      · 开盘：集合竞价结果，09:25 后即确定——所以它是「已实现的预测」，不再变化；
      · 最高/最低：**动态预测**（按盘中实时数据）。当日振幅由 ``_expected_day_amplitude`` 估计
        （盘中优先用已实现振幅按进度外推，盘前退回固定区间宽度），剩余时段波动空间按随机游走
        收缩为 ``半振幅 × (1-进度)^EXP``，再从现价向两侧铺开、与当日已实现极值取包络：
            动态预测最高 = max(已实现最高, 现价 + 剩余空间)
            动态预测最低 = min(已实现最低, 现价 − 剩余空间)
        上下界只受**当日涨跌停**约束（物理限制）；不再被固定预测区间硬夹——那会在跳空/突破时
        把预测压成"现价重复"（2026-10-16 用户实测 8.34/8.34/8.34）。收盘时剩余空间为 0，
        自然收敛到当日实际高低。
      · 收盘：动态预估收盘（``est_close``，以当日均价为锚随时间切换到最新价）。

    没有可用振幅（既无盘中振幅也无固定区间）时不臆造：高低退化为当日已实现极值，标注 ``last_only``。

    **因子增强（2026-12-13 实时动态板块迭代）**：可选 ``adjustment`` 来自
    ``intraday_realtime_pipeline``，只做三件有界的事——
      · ``extent_scale`` 缩放剩余波动空间（五大类因子 + 日内衍生 + 市场适配折算）；
      · ``close_drift_pct`` 对盘中预估收盘做 ≤0.8% 的漂移修正；
      · ``confidence_delta`` 只影响置信度读数，不改价格。
    不传 ``adjustment`` 时本函数行为与迭代前**完全一致**（既有回归用例钉住这一点）。
    """
    realized_candidates = [v for v in (live_high, live_low, live_open, last) if v]
    realized_high = max(realized_candidates) if realized_candidates else None
    realized_low = min(realized_candidates) if realized_candidates else None

    # day_aligned=False 表示快照与预测目标日/前收尺度不一致（或盘前误报收盘），
    # 即使 session=postmarket 也不得把旧行情的 H/L 当成当日终值。
    day_closed = day_aligned and (not is_trading) and session in ("postmarket", "non_trading")
    # 当日净涨跌幅（由最新价与昨收直接算，不依赖上游是否传 change_pct）——它是当日振幅的下界
    day_move_pct: Optional[float] = None
    if last is not None and prev_close:
        day_move_pct = abs((float(last) - float(prev_close)) / float(prev_close) * 100.0)
    amplitude, amplitude_source = _expected_day_amplitude(
        pred_high=pred_high, pred_low=pred_low,
        realized_high=realized_high, realized_low=realized_low, progress=progress,
        change_pct=day_move_pct if day_move_pct is not None else change_pct)
    band_position = _band_position(last, pred_high, pred_low)
    limit_up, limit_down = _day_price_limits(code, prev_close, as_of=as_of, name=name)
    extent: Optional[float] = None
    method = "last_only"
    if day_closed:
        dyn_high, dyn_low, method = realized_high, realized_low, "closed"
    elif amplitude and last is not None:
        extent = round(
            (amplitude / 2.0) * (max(0.0, 1.0 - progress) ** max(0.05, exp)), 4)
        if adjustment is not None:
            scale = _signed_num((adjustment or {}).get("extent_scale"))
            if scale is not None:
                extent = round(extent * max(0.70, min(1.60, scale)), 4)
        raw_high, raw_low = last + extent, last - extent
        if limit_up is not None:
            raw_high = min(raw_high, float(limit_up))
        if limit_down is not None:
            raw_low = max(raw_low, float(limit_down))
        dyn_high = max(
            [v for v in (realized_high, last) if v] + [round(raw_high, 4)])
        dyn_low = min(
            [v for v in (realized_low, last) if v] + [round(raw_low, 4)])
        method = "remaining_vol"
    else:
        dyn_high, dyn_low = realized_high, realized_low

    dyn_open = live_open if live_open is not None else pred_open
    dyn_close = est_close if est_close is not None else last
    # 因子漂移：只对**盘中预估收盘**做 ≤0.8% 的有界修正，收盘/已实现口径不动
    drift_pct: Optional[float] = None
    if adjustment is not None and not day_closed and dyn_close is not None:
        drift_pct = _signed_num((adjustment or {}).get("close_drift_pct"))
        if drift_pct is not None:
            dyn_close = round(float(dyn_close) * (1.0 + max(-0.8, min(0.8, drift_pct)) / 100.0), 4)
            if dyn_high is not None:
                dyn_high = max(float(dyn_high), dyn_close)
            if dyn_low is not None:
                dyn_low = min(float(dyn_low), dyn_close)

    # 后置漂移和 OHLC 包络校正也不能再次越过当日交易边界。
    if limit_up is not None and limit_down is not None:
        def _clamp_day_price(value: Optional[float]) -> Optional[float]:
            if value is None:
                return None
            return min(max(float(value), float(limit_down)), float(limit_up))

        dyn_open = _clamp_day_price(dyn_open)
        dyn_high = _clamp_day_price(dyn_high)
        dyn_low = _clamp_day_price(dyn_low)
        dyn_close = _clamp_day_price(dyn_close)
    refs = [float(value) for value in (dyn_open, dyn_close) if value is not None]
    if dyn_high is not None and refs:
        dyn_high = max(float(dyn_high), max(refs))
    if dyn_low is not None and refs:
        dyn_low = min(float(dyn_low), min(refs))
    if dyn_high is not None and dyn_low is not None and dyn_high < dyn_low:
        dyn_high, dyn_low = dyn_low, dyn_high

    amplitude_text = {
        "intraday": "振幅取自当日已实现振幅按进度外推",
        "intraday_big_move": "当日振幅已明显超过固定区间，按盘中口径外推（大跌/大涨补偿）",
        "fixed_band": "振幅取自固定预测区间宽度（盘前无日内振幅）",
        "change_only": "振幅取自当日净涨跌幅（无固定区间可用）",
    }.get(amplitude_source, "振幅不可得，退回已实现极值")
    if band_position in ("above", "below"):
        amplitude_text += "；现价已在固定预测区间%s，该区间只作对照" % (
            "之上" if band_position == "above" else "之下")
    out: Dict[str, Any] = {
        "open": dyn_open,
        "high": dyn_high,
        "low": dyn_low,
        "close": dyn_close,
        "remaining_extent": extent,
        "amplitude": amplitude,
        "amplitude_source": amplitude_source,
        "sigma_remaining": extent,
        "limit_up": limit_up,
        "limit_down": limit_down,
        "progress": progress,
        "method": method,
        "closed": day_closed,
        "breakout": {
            "position": band_position,
            "note": (
                None if band_position in (None, "inside") else
                "现价 %s 已在固定预测区间 %s~%s %s，四价动态已按盘中振幅重新定中心；固定预测只作对照"
                % (last, pred_low, pred_high, "之上" if band_position == "above" else "之下")
            ),
        },
        "caliber": {
            "open": "集合竞价结果（已确定）" if live_open is not None else "集合竞价前：沿用固定预测开盘",
            "high": "随行情刷新的当日预测（现价＋剩余波动；%s）" % amplitude_text,
            "low": "随行情刷新的当日预测（现价−剩余波动；%s）" % amplitude_text,
            "close": "动态预估收盘（当日均价→最新价加权）",
        },
    }
    if adjustment is not None:
        delta = _signed_num((adjustment or {}).get("confidence_delta")) or 0.0
        # 置信度只作读数：行情越新、进度越靠后、口径越确定越高；因子修正有界叠加
        freshness_penalty = 0.0
        if stale_seconds is not None:
            freshness_penalty = min(0.20, max(0.0, (float(stale_seconds) - 60.0) / 600.0))
        base = 0.42 + 0.35 * progress + 0.10 * (1.0 if method == "closed" else 0.0)
        base += max(-0.2, min(0.2, delta)) - freshness_penalty
        overall = round(max(5.0, min(95.0, base * 100.0)), 1)
        out["factor_adjustment"] = {
            "extent_scale": _signed_num((adjustment or {}).get("extent_scale")),
            "close_drift_pct": drift_pct,
            "confidence_delta": round(delta, 3),
            "factor_derived": bool((adjustment or {}).get("factor_derived")),
        }
        out["confidence"] = {
            "open": (round(min(95.0, overall + 12.0), 1) if live_open is not None else None),
            "high": overall, "low": overall, "close": overall,
            "overall": overall,
            "note": "随行情新鲜度、竞价进度与因子共振度变化（只影响可信度读数，不改价格）",
        }
    return out


def reference_prediction(
    *,
    open_: Any = None,
    high: Any = None,
    low: Any = None,
    close_: Any = None,
    prev_close: Any = None,
    target_date: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """把「调用方正在展示的那组固定预测」整理成 ``build_live_monitor`` 的 prediction 形状。

    为什么需要它：同一张卡片上，固定预测四价来自详情页那一轮推理（或评分快照），而实时动态
    行的对照值此前固定取评分快照——两者不一致时，同一张卡上会出现两组预测数字（2026-10-16
    线上截图：卡片 8.29 / 8.48 / 8.20 / 8.34，动态行 8.25 / 8.31 / 8.06 / 8.16），
    偏差也就跟着算在了读者看不到的那组数上。现在由调用方把「它自己显示的那组数」传进来，
    偏差、区间位置与突破判定都用同一组算。

    四个价格一个都没给时返回 ``None``：调用方无可对照的固定预测，维持旧口径（用评分快照）。
    只给一部分也照收——缺的那一侧自然得不到对照值，**不拿别处的数字补位**。
    """
    if all(_num(value) is None for value in (open_, high, low, close_)):
        return None
    return {
        "open": _num(open_),
        "high": _num(high),
        "low": _num(low),
        "close": _num(close_),
        "prev_close": _num(prev_close),
        "target_date": (str(target_date)[:10] if target_date else None),
    }


def build_live_monitor(
    prediction: Optional[Dict[str, Any]],
    live: Optional[Dict[str, Any]],
    *,
    now: Optional[datetime] = None,
    band_warn_pct: float = DEFAULT_BAND_WARN_PCT,
    stale_after_seconds: float = DEFAULT_STALE_AFTER_SECONDS,
    realtime: Optional[Dict[str, Any]] = None,
    rejudge_inputs: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """把「固定预测」与「实时动态」组装成给前端的一段结构化数据（含风险提示）。

    Args:
        prediction: 评分快照里的 ``prediction``（含 open/high/low/close/prev_close/target_date）。
        live: 实时行情（含 price/high/low/prev_close/market_phase/trade_date/updated_at/is_trading）。
        realtime: 可选，``intraday_realtime_pipeline.run_realtime_pipeline`` 的结果。
            传入后把因子 adjustment 用于四价动态预测，并把链路延迟、五层证据链、
            校验与风控信号透传给前端；不传时输出与迭代前完全一致。
        rejudge_inputs: 可选，9:25 盘面重判的输入（atr_pct / prev_amplitude_pct /
            recent_mape_pct / auction / accumulation / market / data_quality）。
            传入且开盘价可用时，输出追加 ``rejudge`` 段，并在未收盘时用重判结果覆盖
            ``dynamic_forecast`` 的四价；不传时行为与迭代前完全一致。
    """
    warnings: List[Dict[str, str]] = []
    pred_open = _num((prediction or {}).get("open"))
    pred_high = _num((prediction or {}).get("high"))
    pred_low = _num((prediction or {}).get("low"))
    pred_close = _num((prediction or {}).get("close"))
    pred_target = str((prediction or {}).get("target_date") or "")[:10] or None

    live_high = _num((live or {}).get("high"))
    live_low = _num((live or {}).get("low"))
    live_open = _num((live or {}).get("open"))
    live_last = _num((live or {}).get("price")) or _num((live or {}).get("close"))
    live_prev_close = _num((live or {}).get("prev_close"))
    live_change_pct = _signed_num((live or {}).get("change_pct"))
    live_code = str((live or {}).get("stock_code") or (live or {}).get("code") or "")
    live_trade_date = str((live or {}).get("trade_date") or "")[:10] or None
    session = str((live or {}).get("market_phase") or "unknown")
    is_trading = bool((live or {}).get("is_trading"))
    stale = _stale_seconds((live or {}).get("updated_at"), now)
    progress = _session_progress(now)
    # 快照对齐校验：错日 / 前收尺度不一致 / 盘前误宣称收盘时，禁止进入
    # 「当日已收盘」或「9:25 重判」分支，也禁止写入当日盘中台账。
    alignment = validate_snapshot_alignment(
        live, prediction, now=now, stale_after_seconds=stale_after_seconds)
    day_aligned = bool(alignment["aligned"])

    # 开盘缺口异常检查（P2-2）：实时前收 vs 固定预测基准前收、涨跌停开盘、异常缺口。
    # 只产出标记与提示，不阻断重判或动态四价；失败时静默为 None。
    gap_check: Optional[Dict[str, Any]] = None
    if live_open is not None:
        try:
            from src.services.ohlc_gap import assess_live_gap

            gap_check = assess_live_gap(
                live_open,
                live_prev_close,
                code=live_code,
                name=str((live or {}).get("stock_name")
                         or (prediction or {}).get("stock_name") or ""),
                trade_date=live_trade_date or pred_target,
                anchor_prev_close=_num((prediction or {}).get("prev_close")),
            )
        except Exception:  # noqa: BLE001 - 缺口异常检查失败只降级
            gap_check = None

    # 当日均价（VWAP）：单位由 _vwap_from_quote 用当日高低区间自校验（源口径不一致）
    vwap = _vwap_from_quote(
        _num((live or {}).get("volume")),
        _num((live or {}).get("amount")),
        live_low,
        live_high,
    )
    est_close, est_method = _estimate_close(
        live_last, vwap, live_open, progress, is_trading=is_trading, session=session)

    # 当日四价的实时预测（与固定预测是两回事，见 _dynamic_four_price 的 docstring）
    dynamic_forecast = _dynamic_four_price(
        pred_open=pred_open, pred_high=pred_high, pred_low=pred_low,
        live_open=live_open, live_high=live_high, live_low=live_low,
        last=live_last, est_close=est_close, progress=progress,
        is_trading=is_trading, session=session,
        prev_close=live_prev_close, code=live_code,
        as_of=live_trade_date or pred_target,
        name=(live or {}).get("stock_name") or (prediction or {}).get("stock_name"),
        change_pct=live_change_pct,
        adjustment=(realtime or {}).get("adjustment"),
        stale_seconds=stale,
        day_aligned=day_aligned,
    )

    # ── 9:25 盘面重判（可选）：以已实现开盘价为硬锚，重估当日 H/L/C ──
    # 不传 rejudge_inputs 时 rejudge_state 为 None，下方一切行为与迭代前完全一致。
    rejudge_state: Optional[Dict[str, Any]] = None
    open_confirm_failed: List[str] = []
    day_closed_for_rejudge = day_aligned and (not is_trading) and session in ("postmarket", "non_trading")
    if rejudge_inputs is not None and live_open is not None:
        try:
            from src.services.ohlc_rejudge import confirm_open, rejudge_v1, roll_update

            rj_in = dict(rejudge_inputs or {})
            lu_rj, ld_rj = _day_price_limits(
                live_code, live_prev_close, as_of=live_trade_date or pred_target,
                name=(live or {}).get("stock_name") or (prediction or {}).get("stock_name"))
            # 开盘价确认（P0-2）：交易日一致 / 涨跌停区间内 / 新鲜度；未确认时不输出重判
            open_confirm = confirm_open(
                {
                    "open": live_open,
                    "trade_date": live_trade_date,
                    "stale_seconds": stale,
                },
                expected_trade_date=pred_target,
                limit_up=lu_rj,
                limit_down=ld_rj,
                stale_after_seconds=stale_after_seconds,
            )
            if not open_confirm.get("confirmed"):
                open_confirm_failed = list(open_confirm.get("reasons") or [])
                base_state = None
            else:
                base_state = rejudge_v1(
                    open_price=live_open, prev_close=live_prev_close,
                    pred_open=pred_open, pred_high=pred_high, pred_low=pred_low,
                    pred_close=pred_close,
                    atr_pct=rj_in.get("atr_pct"),
                    prev_amplitude_pct=rj_in.get("prev_amplitude_pct"),
                    recent_mape_pct=rj_in.get("recent_mape_pct"),
                    auction=rj_in.get("auction"),
                    accumulation=rj_in.get("accumulation"),
                    market=rj_in.get("market"),
                    order_book=rj_in.get("order_book"),
                    fund_flow=rj_in.get("fund_flow"),
                    quote_profile=rj_in.get("quote_profile"),
                    params=rj_in.get("params"),
                    limit_up=lu_rj, limit_down=ld_rj,
                    progress=progress,
                    data_quality=rj_in.get("data_quality"),
                )
            if base_state and base_state.get("available"):
                if day_closed_for_rejudge:
                    # 收盘后以实际值定型：重判段保留口径与证据，四价取实际
                    rejudge_state = dict(base_state)
                    rejudge_state.update({
                        "checkpoint": "closed", "method": "closed", "closed": True,
                        "progress": 1.0,
                        "high": max([v for v in (live_high, live_open, live_last) if v is not None]),
                        "low": min([v for v in (live_low, live_open, live_last) if v is not None]),
                        "close": live_last if live_last is not None else base_state.get("close"),
                        "confidence": 0.95,
                    })
                else:
                    if progress > 0.02:
                        rejudge_state = roll_update(
                            base_state, last=live_last,
                            realized_high=live_high, realized_low=live_low,
                            progress=progress, vwap=vwap,
                            market=rj_in.get("market"),
                            accumulation=rj_in.get("accumulation"),
                            order_book=rj_in.get("order_book"),
                            limit_up=lu_rj, limit_down=ld_rj,
                        )
                    else:
                        rejudge_state = dict(base_state)
                    # 未收盘时用重判结果接管「动态四价预测」，固定预测只作对照
                    amp_price = float(rejudge_state.get("amplitude_price") or 0.0)
                    remaining = rejudge_state.get("remaining_extent")
                    if remaining is None:
                        remaining = round(
                            (amp_price / 2.0) * (max(0.0, 1.0 - progress) ** DEFAULT_REMAINING_RANGE_EXP), 4)
                    conf_pct = round(float(rejudge_state.get("confidence") or 0.0) * 100.0, 1)
                    dyn = dict(dynamic_forecast)
                    dyn.update({
                        "open": rejudge_state.get("open"),
                        "high": rejudge_state.get("high"),
                        "low": rejudge_state.get("low"),
                        "close": rejudge_state.get("close"),
                        "remaining_extent": remaining,
                        "amplitude": round(float(rejudge_state.get("high") or 0)
                                           - float(rejudge_state.get("low") or 0), 4),
                        "amplitude_source": "rejudge",
                        "sigma_remaining": rejudge_state.get(
                            "sigma_remaining", rejudge_state.get("sigma")),
                        "method": rejudge_state.get("method") or "rejudge_v1",
                        "closed": False,
                        "caliber": rejudge_state.get("caliber") or dyn.get("caliber"),
                        "confidence": {
                            "open": 95.0, "high": conf_pct, "low": conf_pct,
                            "close": conf_pct, "overall": conf_pct,
                            "note": "9:25 盘面重判置信度（由证据等级、门控与时段决定，代理数据封顶 60）",
                        },
                        "rejudge_applied": True,
                    })
                    dynamic_forecast = dyn
        except Exception:  # noqa: BLE001 - 重判失败只降级，保持旧口径
            rejudge_state = None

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

    # 「预估涨跌」不只给一个点估计：用**剩余时段波动**补上量级与概率。
    # 口径：剩余波动 σ_rem = 半振幅 × (1-进度)^EXP（与四价动态同一套）；概率取
    # Φ((预估收盘 − 昨收) / σ_rem) —— 即"以剩余波动为尺度，收在昨收之上的可能性"。
    sigma_remaining = dynamic_forecast.get("sigma_remaining")
    if isinstance(sigma_remaining, (int, float)) and live_prev_close:
        sigma_pct = round(float(sigma_remaining) / float(live_prev_close) * 100.0, 3)
        today_bias["sigma_remaining_pct"] = sigma_pct
        if est_close is not None and float(sigma_remaining) > 0:
            today_bias["up_probability"] = round(
                _norm_cdf((float(est_close) - float(live_prev_close)) / float(sigma_remaining)), 3)
            today_bias["close_band"] = [
                round(float(est_close) - float(sigma_remaining), 3),
                round(float(est_close) + float(sigma_remaining), 3),
            ]
        today_bias["uncertainty_note"] = (
            "剩余时段波动 ±%.2f%%（随机游走口径，随进度收缩）；概率为「收在昨收之上」的正态近似估计"
            % sigma_pct)

    live_available = any(v is not None for v in (live_high, live_low, live_last))
    if not live_available:
        warnings.append({
            "level": "info", "code": "live_unavailable",
            "text": "实时行情暂不可用，动态值将在行情恢复后自动刷新（固定预测不受影响）",
        })
    if stale is not None and stale > stale_after_seconds:
        # 午休不算「滞后」：行情本就停在 11:30，提示只会是噪音（时段说明已单独给出）
        if session != "lunch_break":
            warnings.append({
                "level": "warn", "code": "live_stale",
                "text": f"行情更新时间距今约 {int(stale)} 秒，动态值可能滞后",
            })
    if live_available and not is_trading:
        warnings.append({
            "level": "info", "code": "session_closed",
            "text": f"当前非交易时段（{SESSION_TEXT.get(session, session)}），动态值为最近一次行情",
        })
    breakout = dynamic_forecast.get("breakout") or {}
    if live_available and breakout.get("note"):
        # 跳空/突破固定区间时必须说清楚：否则那几格"偏离%"会被读成预测精度
        warnings.append({
            "level": "info", "code": "outside_fixed_band", "text": str(breakout["note"]),
        })
    if live_available and (alignment["premarket_closed_claim"] or alignment["date_unknown"]
                           or (alignment["anchor_mismatch"] and not alignment["date_mismatch"])):
        warnings.append({
            "level": "warn",
            "code": ("quote_not_closed" if alignment["premarket_closed_claim"]
                     else "quote_date_unknown" if alignment["date_unknown"]
                     else "quote_anchor_mismatch"),
            "text": "实时快照与预测不对齐（%s），已禁止按当日收盘口径输出四价与留痕"
                    % "；".join(alignment["reasons"]),
        })
    if open_confirm_failed:
        warnings.append({
            "level": "info", "code": "open_unconfirmed",
            "text": "开盘价待确认（%s），9:25 盘面重判暂不输出，固定预测与动态四价仍按原口径"
                    % "；".join(open_confirm_failed),
        })
    if gap_check:
        gap_flags = set(gap_check.get("flags") or [])
        gap_pct_text = f"{float(gap_check.get('gap_pct') or 0.0):+.2f}%"
        if "ex_rights" in gap_flags:
            action = gap_check.get("corporate_action") or {}
            reasons: List[str] = []
            if action:
                reasons.append("公司行为日历记录今日除权事件（%s）" % action.get("action_type"))
            if gap_check.get("anchor_diff_pct") is not None and gap_check.get("anchor_prev_close"):
                reasons.append("实时前收 %.2f 与固定预测基准前收 %.2f 相差 %.2f%%" % (
                    float(gap_check["prev_close"]), float(gap_check["anchor_prev_close"]),
                    float(gap_check.get("anchor_diff_pct") or 0.0)))
            if not reasons:
                reasons.append("实时前收与固定预测基准前收不一致")
            warnings.append({
                "level": "warn", "code": "gap_ex_rights",
                "text": "；".join(reasons) + "（疑似除权除息或参考价调整），"
                        "固定预测价位与实时价不在同一尺度，缺口与重判按实时前收计算",
            })
        if "limit_open_up" in gap_flags or "limit_open_down" in gap_flags:
            is_up = "limit_open_up" in gap_flags
            limit_price = gap_check.get("limit_up") if is_up else gap_check.get("limit_down")
            warnings.append({
                "level": "warn", "code": "gap_limit_open",
                "text": "开盘 %.2f 触及%s %.2f（缺口 %s），价格与回补判断受涨跌停限制" % (
                    float(gap_check["open"]), "涨停价" if is_up else "跌停价",
                    float(limit_price or 0.0), gap_pct_text),
            })
        if "gap_outlier" in gap_flags:
            warnings.append({
                "level": "warn", "code": "gap_outlier",
                "text": "开盘缺口 %s 超过异常阈值，疑似行情错误或特殊情形，请核对后再参考"
                        % gap_pct_text,
            })
        if "prev_close_missing" in gap_flags:
            warnings.append({
                "level": "info", "code": "gap_unverified",
                "text": "实时行情缺少前收价，无法校验开盘缺口幅度",
            })
    if rejudge_state:
        gate_info = rejudge_state.get("gate") or {}
        if gate_info.get("status") == "failed":
            reasons = "；".join(str(r) for r in (gate_info.get("reasons") or [])) or "先验误差超阈值"
            warnings.append({
                "level": "warn", "code": "prior_stale_rejudge",
                "text": "固定预测先验失准（%s），当日四价改按 9:25 盘面重判，固定预测仅作对照" % reasons,
            })

    # 可比性：必须同时满足「快照对齐」与「预测目标日 == 实时行情所属交易日」，
    # 否则前收尺度不同，区间对照会给出误导性百分比。
    comparable = bool(day_aligned and pred_target and live_trade_date and pred_target == live_trade_date)
    if pred_high is None or pred_low is None:
        warnings.append({
            "level": "info", "code": "prediction_unavailable",
            "text": "缺少固定预测区间，无法给出区间对照",
        })
    elif live_available and pred_target and live_trade_date and not comparable:
        warnings.append({
            "level": "warn" if alignment["date_mismatch"] else "info",
            "code": "different_session",
            "text": f"固定预测目标日为 {pred_target}，实时动态属于 {live_trade_date}，两者不可直接比对"
                    + ("；已禁止按当日收盘口径输出四价与留痕" if alignment["date_mismatch"] else ""),
        })

    compare: Dict[str, Any] = {
        "comparable": comparable,
        "open_pct": None, "high_pct": None, "low_pct": None, "last_pct": None,
        "range_position_pct": None, "breached": None, "band_covered": None,
    }
    if comparable and live_available and pred_high is not None and pred_low is not None:
        compare["open_pct"] = _pct(live_open, pred_open)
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

    # 实时链路预警并入既有 warnings（按 code 去重，前端同一套风险提示渲染）
    if realtime:
        existing_codes = {str(w.get("code")) for w in warnings}
        for alert in (realtime.get("alerts") or []):
            code = str(alert.get("code") or "")
            if code and code not in existing_codes:
                warnings.append({
                    "level": "warn" if alert.get("level") in ("warn", "danger") else "info",
                    "code": code, "text": str(alert.get("text") or code),
                })
                existing_codes.add(code)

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
            "change_pct": (round(live_change_pct, 2) if live_change_pct is not None else None),
            "vwap": (round(vwap, 3) if vwap is not None else None),
            "session_progress": progress,
            "close_estimate": est_close,
            "close_estimate_method": est_method,
            "close_estimate_note": _estimate_note(est_method, progress),
            "trade_date": live_trade_date,
            "session": session,
            "quote_aligned": day_aligned,
            "quote_date_source": (live or {}).get("quote_date_source"),
            "alignment_flags": list(alignment["flags"]),
            "updated_at": (live or {}).get("updated_at"),
            "stale_seconds": stale,
            "data_source": (live or {}).get("data_source"),
        },
        "today_bias": today_bias,
        "compare": compare,
        # 当日四价的**实时预测**（随行情刷新）＋它与固定预测的偏离。
        # 与 `compare` 的区别：compare 是「实时动态值 vs 固定预测」，这里比的是「**动态预测** vs 固定预测」，
        # 让前端能在同一格里既显示「现在走到哪」，也显示「模型/口径给出的当日四价」。
        "dynamic_forecast": dynamic_forecast,
        "dynamic_compare": {
            "open_pct": _pct(dynamic_forecast.get("open"), pred_open),
            "high_pct": _pct(dynamic_forecast.get("high"), pred_high),
            "low_pct": _pct(dynamic_forecast.get("low"), pred_low),
            "close_pct": _pct(dynamic_forecast.get("close"), pred_close),
            "comparable": bool(pred_target and live_trade_date and pred_target == live_trade_date),
        },
        # 9:25 盘面重判段（可选）：未传 rejudge_inputs 时为 None，前端自动隐藏
        "rejudge": rejudge_state,
        # 开盘缺口异常检查（可选）：无开盘价时为 None
        "gap_check": gap_check,
        "warnings": warnings,
        # ── 实时动态板块迭代（可选）：不传 realtime 时这些键为 None/空，前端自动隐藏 ──
        "engine": (realtime or {}).get("engine"),
        "technical_context": (realtime or {}).get("technical_context"),
        "forecast_context": (realtime or {}).get("forecast_context"),
        "validation": (realtime or {}).get("validation"),
        "signal": (realtime or {}).get("signal"),
        "pipeline": ({
            "latency_ms": (realtime or {}).get("latency_ms"),
            "budget_ms": (realtime or {}).get("budget_ms"),
            "budget_ok": (realtime or {}).get("budget_ok"),
            "stages": (realtime or {}).get("stages") or [],
            "risk": (realtime or {}).get("risk"),
            "dedup_key": (realtime or {}).get("dedup_key"),
            "version": "intraday-realtime-v2",
        } if realtime else None),
    }
