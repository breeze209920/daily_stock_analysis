# -*- coding: utf-8 -*-
"""交易决策辅助（数据支撑的理性参考，非交易指令）。

背景与边界（务必先读，改本模块前请回到这里）：
------------------------------------------------
本项目曾上线「方向 / 动作交易建议徽章」，1 日 walk-forward 显示方向无预测力
（甚至相反），已于 2026-10-07 下线。本模块是为「实时动态」卡片新增的决策辅助，
设计上把「价格精度」与「方向能力」严格解耦，并把诚实性写进输出契约：

1. **不虚构准确率**：上涨概率直接复用 ``ohlc_direction`` 经实证标定的方向信号，
   被钳制在 0.38~0.62（弱信号不允许包装成高确定性）。``abstain``（样本外因子
   优势普遍反转）或 ``reversal_risk``（高分区看涨系统性失效）时，``actionable``
   为 False，此时**不给任何买入倾向**，可行性强制降级为「数据不足以支持决策」。
2. **盈利空间是情景区间，不是承诺**：基于预测目标日的价格区间与最新价的偏离，
   标注为「参考情景」；真实结果由市场决定。
3. **模式区分**：``short``=短线，预测 T+2（下下个交易日）四价，用两段迭代
   （先测 T+1 再把预测 bar 喂回去测 T+2）；``long``=中长线，评估持有期内的
   趋势概率与空间，目标区间更宽、置信更保守。
4. **纯计算**：不取数、不落库、不触发推理，输入日线 bars 即可，便于单测与回测。

所有对外数值缺失时返回 None / ``available=False``，绝不伪造价格或概率。
"""

from __future__ import annotations

import math
from datetime import date as _date
from datetime import timedelta as _timedelta
from typing import Any, Dict, List, Mapping, Optional, Sequence

from src.utils.numbers import finite_float as _num

SCHEMA_VERSION = 1

# 最新价相对「锚定前收」的合理偏离上限：A 股单日涨跌停多为 10%（创业板/科创板 20%，
# ST 5%），留一档缓冲后仍远超任一单日可想象波动。超出即视为脏输入（如误传 1e12、
# 复权价错位），回落到锚定前收计算空间，避免产出 upside=-100% 这类失真值（P03）。
MAX_LATEST_PRICE_DRIFT = 0.35

# 可行性判定阈值：只有在方向 actionable 且预期盈亏比达到门槛时，才给出「可关注」。
# 门槛刻意偏高——宁可少给结论，也不给无数据支撑的买入倾向。
MIN_REWARD_RISK_RATIO = 1.5
# 短线 T+2 两段迭代的区间外扩：以 ATR×√2（两日随机游走尺度）为半幅下限，
# 解决「两段迭代后区间收缩到单日级、真实价经常跑出区间」的问题（回测实证：
# 原 1.15 固定倍数下预测区间仅真实 T+2 振幅的 ~42%，覆盖率 10~20%）。
# 同时设上限，避免把区间放得过大导致「盈利空间」虚高、失去参考价值。
T2_ATR_SIGMA = 1.414          # √2，两日随机游走尺度
T2_RANGE_WIDEN_MAX = 1.6      # 相对单日预测区间的最大外扩倍数，防止虚高
# 中长线默认持有期（交易日），可由调用方覆盖，钳制在 5~20。
LONG_DEFAULT_HORIZON = 10
LONG_MIN_HORIZON = 5
LONG_MAX_HORIZON = 20

DISCLAIMER = (
    "统计参考·非投资建议·不预测不保收益；"
    "方向为弱信号·样本外优势或反转·风险自负"
)


def _pct(value: Optional[float], base: Optional[float]) -> Optional[float]:
    if value is None or base is None or base == 0:
        return None
    return round((value / base - 1.0) * 100.0, 3)


def _normalize_bars(bars: Optional[Sequence[Any]]) -> List[Dict[str, Any]]:
    """抽取有效 OHLCV 行，兼顾 dict 与对象两种输入。"""
    out: List[Dict[str, Any]] = []
    for bar in bars or []:
        def field(current: Any, key: str) -> Optional[float]:
            if isinstance(current, Mapping):
                return _num(current.get(key))
            return _num(getattr(current, key, None))

        o, h, low, c = (field(bar, k) for k in ("open", "high", "low", "close"))
        if None in (o, h, low, c) or (c or 0) <= 0:
            continue
        # 脏 OHLC 守卫（P04）：high 必须是四价最高、low 必须是四价最低。字段错位
        # （如 high<low、high<open/close、low>open/close）时整行丢弃，绝不喂给预测核心，
        # 否则会算出负区间/负空间等失真结果却被标记 available=True。
        assert o is not None and h is not None and low is not None and c is not None
        if h < low or h < o or h < c or low > o or low > c:
            continue
        date_val = bar.get("date") or bar.get("trade_date") if isinstance(bar, Mapping) else getattr(bar, "date", None)
        out.append({
            "date": str(date_val or "")[:10],
            "open": o, "high": h, "low": low, "close": c,
            "volume": max(0.0, field(bar, "volume") or 0.0),
        })
    return out


def _first_trade_date(bars: Sequence[Mapping[str, Any]]) -> Optional[str]:
    for bar in bars:
        if bar.get("date"):
            return str(bar["date"])[:10]
    return None


def _target_date_hint(last_date: Optional[str], days: int) -> Optional[str]:
    """按最后一根 K 线日期顺延 N 个交易日的**估算**目标日（跳过周末，不含节假日）。

    P09：旧实现把 ``date_hint`` 取成历史首根 K 线日期，语义完全错误。这里给出的是
    预测目标日的近似值——只按周一至周五顺延，不含法定节假日调休，故字段名保持 hint，
    前端只能当作「大致落在哪天」的参考，不能当作精确交易日。
    """
    if not last_date:
        return None
    try:
        current = _date.fromisoformat(str(last_date)[:10])
    except (ValueError, TypeError):
        return None
    added = 0
    while added < max(0, int(days)):
        current += _timedelta(days=1)
        if current.weekday() < 5:  # 周一=0 ... 周五=4
            added += 1
    return current.isoformat()


def _trading_days_between(start: str, end: str) -> List[str]:
    """列出 [start, end] 之间的 A 股交易日（交易日历优先，失败回退工作日）。"""
    try:
        start_d = _date.fromisoformat(str(start)[:10])
        end_d = _date.fromisoformat(str(end)[:10])
    except (ValueError, TypeError):
        return []
    if end_d < start_d:
        return []
    try:
        from src.core.trading_calendar import is_market_open

        calendar_ok = True
    except Exception:  # noqa: BLE001 - 交易日历不可用时降级工作日
        calendar_ok = False
        is_market_open = None
    out: List[str] = []
    cur = start_d
    while cur <= end_d:
        if calendar_ok:
            open_ = bool(is_market_open("cn", cur))
        else:
            open_ = cur.weekday() < 5
        if open_:
            out.append(cur.isoformat())
        cur += _timedelta(days=1)
    return out


def assess_daily_bar_gaps(
    bars: Sequence[Mapping[str, Any]],
    *,
    expected_latest_date: Optional[str] = None,
) -> Dict[str, Any]:
    """检测日线序列在最新交易日附近是否存在断档（2026-12-30 仓库刷新中断事故）。

    仅当调用方显式给出 ``expected_latest_date``（最新已完成交易日）时启用严格校验：
      · 序列末根日期滞后于预期 → ``missing_latest``；
      · 最近 5 个相邻 K 线之间缺交易日（如 12-28 → 12-30 跳过 12-29）→ ``internal_gaps``。
    任一项非空即 ``ok=False``，决策辅助必须降级为「数据不足以支持决策」，
    而不是在断档序列上算出失真的 ret1d 与方向结论。
    """
    empty = {"ok": True, "stale": False, "missing_latest": [], "internal_gaps": [],
             "last_date": None, "expected_latest_date": expected_latest_date}
    expected = str(expected_latest_date or "")[:10]
    if not expected:
        return empty
    dates = [str(b.get("date") or "")[:10] for b in bars if b.get("date")]
    if not dates:
        return empty
    last_date = dates[-1]
    missing_latest: List[str] = []
    if last_date < expected:
        missing_latest = [d for d in _trading_days_between(last_date, expected)
                          if last_date < d <= expected]
    internal_gaps: List[str] = []
    recent = dates[-6:]
    for prev, curr in zip(recent[:-1], recent[1:], strict=True):
        if not prev or not curr or prev >= curr:
            continue
        internal_gaps.extend(d for d in _trading_days_between(prev, curr) if prev < d < curr)
    # 去重并保持升序
    internal_gaps = sorted(set(internal_gaps))
    return {
        "ok": not missing_latest and not internal_gaps,
        "stale": bool(missing_latest),
        "missing_latest": missing_latest,
        "internal_gaps": internal_gaps,
        "last_date": last_date,
        "expected_latest_date": expected,
    }


def _unavailable_assist(
    code: str, mode: str, reason: str,
    *, data_gaps: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """数据不足时的完整回执（P05）。

    与 ``available=True`` 分支保持同一字段形状与类型，仅把数值位置填 None、布尔/枚举
    填中性降级值，避免前端 ``DecisionAssist`` 全必填契约在降级路径下拿到缺字段的对象
    （toCamelCase 后访问 target/t1/confidence 等会得到 undefined）。
    """
    return {
        "schema_version": SCHEMA_VERSION,
        "available": False,
        "code": code,
        "mode": mode,
        "horizon_days": 2 if mode == "short" else LONG_DEFAULT_HORIZON,
        "as_of": None,
        "base_price": None,
        "target": {
            "open": None, "high": None, "low": None, "close": None,
            "change_pct": None, "date_hint": None,
        },
        "t1": None,
        "holding": None,
        "up_probability": 0.5,
        "direction_label": "观望",
        "actionable": False,
        "abstain": True,
        "upside_pct": None,
        "downside_pct": None,
        "close_change_pct": None,
        "reward_risk_ratio": None,
        "feasibility": "insufficient",
        "feasibility_cn": "数据不足以支持明确决策",
        "reasons": [reason] if reason else [],
        "confidence": None,
        "method": None,
        "factors": None,
        "range_widening": None,
        "disclaimer": DISCLAIMER,
        "reason": reason,
        "data_gaps": data_gaps,
    }


def _forecast(
    bars: List[Dict[str, Any]],
    code: str,
    target: str,
    *,
    name: Optional[str] = None,
) -> Dict[str, Any]:
    """调用既有 OHLC 预测核心（含技术因子 + 方向信号），单独 try 防止依赖缺失时崩溃。"""
    from src.services.ohlc_forecast import build_ohlc_forecast

    return build_ohlc_forecast(
        bars,
        code=code,
        name=name,
        target=target,
    )


def _build_short(
    bars: List[Dict[str, Any]],
    code: str,
    *,
    name: Optional[str] = None,
) -> Dict[str, Any]:
    """短线：两段迭代预测 T+2。

    T+1 = 用历史预测下一交易日；T+2 = 把 T+1 预测作为一根合成 bar 追加后，
    再预测一次。第二段区间按 ATR 轻微外扩，反映迭代不确定性累积。
    """
    t1 = _forecast(bars, code, "t1", name=name)
    if not t1.get("available"):
        return t1
    t1_bar = {
        "date": "",
        "open": t1["open"], "high": t1["high"], "low": t1["low"],
        "close": t1["close"], "volume": bars[-1]["volume"] if bars else 0.0,
    }
    t2 = _forecast(bars + [t1_bar], code, "t2", name=name)
    if not t2.get("available"):
        return t2
    # 迭代不确定性累积：区间半幅锚定 ATR×√2（两日随机游走尺度），
    # 同时不超过单日预测区间的 T2_RANGE_WIDEN_MAX 倍，兼顾覆盖率与空间参考的可用性。
    from src.services.ohlc_forecast import price_limit_pct_for

    limit = price_limit_pct_for(
        code,
        name=name,
        as_of=t2.get("limit_as_of"),
    )
    anchor = t2["prev_close"]
    atr_pct = float((t2.get("inputs") or {}).get("atr_pct") or 1.5)
    iter_half = anchor * (atr_pct / 100.0) * T2_ATR_SIGMA
    current_half = (t2["high"] - t2["low"]) / 2.0
    # 原 T+2 区间可能相对收盘不对称（例如 close 贴近 low），只按 current_half
    # 计算外扩会在 cap 较小时把区间反向收缩，甚至丢掉原有 high/low 包络。
    # 这里把「不得收缩」写成硬下限：floor_half 取现有半幅与近侧半幅的较大者。
    existing_half = max(t2["high"] - t2["close"], t2["close"] - t2["low"], 0.0)
    floor_half = max(current_half, existing_half)
    cap_half = floor_half * T2_RANGE_WIDEN_MAX
    target_half = min(max(iter_half, floor_half), cap_half)
    proposed_high = max(t2["high"], t2["close"] + target_half)
    proposed_low = min(t2["low"], t2["close"] - target_half)
    if limit is not None and limit > 0:
        upper_limit = anchor * (1 + limit / 100)
        lower_limit = anchor * (1 - limit / 100)
        proposed_high = min(upper_limit, proposed_high)
        proposed_low = max(lower_limit, proposed_low)
    t2["high"] = round(proposed_high, 2)
    t2["low"] = round(proposed_low, 2)
    t2["high"] = max(t2["high"], t2["open"], t2["close"])
    t2["low"] = min(t2["low"], t2["open"], t2["close"])
    t2["t1"] = {k: t1.get(k) for k in ("open", "high", "low", "close", "change_pct")}
    t2["range_widening"] = {
        "iter_half": round(iter_half, 4),
        "floor_half": round(floor_half, 4),
        "cap_half": round(cap_half, 4),
        "target_half": round(target_half, 4),
        "never_shrinks": True,
    }
    t2["method"] = "iterative-two-step-t2"
    return t2


def _build_long(
    bars: List[Dict[str, Any]],
    code: str,
    horizon: int,
    *,
    name: Optional[str] = None,
) -> Dict[str, Any]:
    """中长线：以最后一次 T+1 预测为锚，评估持有期趋势概率与空间。

    中长线不逐日迭代（误差会快速累积），而是用 T+1 预测作为「方向锚」，
    结合最近 ATR 给出持有期的情景区间，并显式降低置信度。
    """
    base = _forecast(bars, code, f"long_{horizon}d", name=name)
    if not base.get("available"):
        return base

    anchor = base["prev_close"]
    # 持有期区间 = 单日振幅 × sqrt(持有期)（随机游走尺度），再叠加方向漂移。
    daily_range_pct = float((base.get("inputs") or {}).get("atr_pct") or 1.5)
    scale = math.sqrt(max(1, horizon))
    band_pct = min(35.0, daily_range_pct * scale)  # 上限 35%，避免长期外推失真
    drift = float(base.get("change_pct") or 0.0) * scale * 0.5
    center = anchor * (1 + drift / 100.0)
    base["holding"] = {
        "horizon_days": horizon,
        "scenario_center": round(center, 2),
        "scenario_low": round(max(0.01, center * (1 - band_pct / 100.0)), 2),
        "scenario_high": round(center * (1 + band_pct / 100.0), 2),
        "band_pct": round(band_pct, 2),
        "note": "持有期区间按单日真实波幅×√持有期外推，为情景参考，随持有期增长不确定性显著上升",
    }
    # 与短线 _build_short 对齐：build_decision_assist 统一透传 range_widening。
    # 中长线不是迭代外扩而是 √持有期 情景外推，故用独立 strategy 标记，避免前端误读为短线口径。
    base["range_widening"] = {
        "applied": True,
        "strategy": "sqrt_horizon_band",
        "band_pct": round(band_pct, 4),
        "iter_half": None,
        "floor_half": None,
        "cap_half": None,
        "target_half": None,
        "never_shrinks": True,
    }
    # 中长线方向置信度整体下调，避免把弱信号包装成中期确定性。
    conf = dict(base.get("confidence") or {})
    score = _num(conf.get("score"))
    if score is not None:
        conf["score"] = round(max(0.15, score * 0.85), 3)
        conf["level"] = "中" if conf["score"] >= 0.6 else "低"
    base["confidence"] = conf
    base["method"] = f"trend-anchor-long-{horizon}d"
    return base


def build_decision_assist(
    bars: Optional[Sequence[Any]],
    code: str,
    mode: str = "short",
    *,
    horizon: int = LONG_DEFAULT_HORIZON,
    latest_price: Optional[float] = None,
    name: Optional[str] = None,
    expected_latest_date: Optional[str] = None,
) -> Dict[str, Any]:
    """构建交易决策辅助回执。

    Args:
        bars: 历史日线（至少 2 根），dict 或对象均可。
        code: 标的代码（用于涨跌停幅度）。
        mode: ``short``（T+2）/ ``long``（持有 5~20 交易日）。
        horizon: 中长线持有期交易日，钳制到 5~20。
        latest_price: 最新价；缺省用最后一根收盘作为空间计算基准。
        name: 股票名称；用于主板 ST 的目标日涨跌幅规则识别。
        expected_latest_date: 最新已完成交易日 YYYY-MM-DD；给出时启用日线断档守卫，
            发现末根滞后或相邻 K 线跳日即降级为「数据不足以支持决策」。

    Returns:
        含目标价、上涨概率、盈利空间、趣味性最低的可行性判断与免责声明的字典；
        数据不足时 ``available=False``，不抛错。
    """
    raw_bars = list(bars or [])
    resolved_name = str(name).strip() if name is not None else ""
    if not resolved_name:
        for bar in reversed(raw_bars):
            if isinstance(bar, Mapping):
                candidate_name = bar.get("stock_name") or bar.get("name")
            else:
                candidate_name = getattr(bar, "stock_name", None) or getattr(bar, "name", None)
            if candidate_name:
                resolved_name = str(candidate_name).strip()
                if resolved_name:
                    break
    resolved_name = resolved_name or None
    normalized = _normalize_bars(raw_bars)
    requested_mode = str(mode or "short").strip().lower()
    if requested_mode not in ("short", "long"):
        requested_mode = "short"
    if len(normalized) < 2:
        return _unavailable_assist(code, requested_mode, "有效日线不足 2 根，无法生成决策辅助")

    gaps = assess_daily_bar_gaps(normalized, expected_latest_date=expected_latest_date)
    if not gaps["ok"]:
        missing = gaps["missing_latest"] + gaps["internal_gaps"]
        return _unavailable_assist(
            code, requested_mode,
            "日线数据存在断档（缺失交易日 %s），不足以支持方向结论" % "、".join(missing[:6]),
            data_gaps=gaps,
        )

    mode = requested_mode
    horizon = int(max(LONG_MIN_HORIZON, min(LONG_MAX_HORIZON, horizon)))

    try:
        forecast = (
            _build_short(normalized, code, name=resolved_name)
            if mode == "short"
            else _build_long(normalized, code, horizon, name=resolved_name)
        )
    except Exception as exc:  # noqa: BLE001 - 预测核心异常时降级，不伪造
        return _unavailable_assist(
            code, mode, f"预测核心不可用: {type(exc).__name__}: {str(exc)[:120]}")
    if not forecast.get("available"):
        return _unavailable_assist(code, mode, forecast.get("reason") or "预测不可用")

    direction = forecast.get("direction") or {}
    # 概率：直接复用经标定的方向信号，禁止二次放大。
    up_probability = _num(direction.get("probability"))
    if up_probability is None:
        up_probability = _num((direction.get("confidence") or {}).get("score")) or 0.5
    abstain = bool(direction.get("abstain"))
    actionable = bool(direction.get("actionable"))

    # 空间基准：优先用前收（与预测锚点同源），其次最新收盘，最后才用调用方传的最新价。
    # 传入的最新价必须落在锚定前收的合理波动带内，否则视为脏输入（P03）：
    # 复权错位 / 单位错误 / 误传 1e12 时不再产出 upside=downside=-100% 的失真结果。
    anchor_price = _num((forecast.get("inputs") or {}).get("prev_close")) or normalized[-1]["close"]
    requested_price = _num(latest_price)
    price_note = ""
    base_price = anchor_price
    if requested_price is not None and requested_price > 0:
        if abs(requested_price / anchor_price - 1.0) <= MAX_LATEST_PRICE_DRIFT:
            base_price = requested_price
        else:
            price_note = (
                f"最新价 {requested_price:.2f} 偏离前收 {anchor_price:.2f} 超 "
                f"{MAX_LATEST_PRICE_DRIFT:.0%}·回落前收为基准"
            )

    # 盈利空间：以目标日情景区间相对现价的偏离表示（参考，不是承诺）。
    if mode == "short":
        target_low, target_high, target_close = forecast["low"], forecast["high"], forecast["close"]
    else:
        holding = forecast.get("holding") or {}
        target_low = _num(holding.get("scenario_low")) or forecast["low"]
        target_high = _num(holding.get("scenario_high")) or forecast["high"]
        target_close = _num(holding.get("scenario_center")) or forecast["close"]

    upside_pct = _pct(target_high, base_price)
    downside_pct = _pct(target_low, base_price)
    close_change_pct = _pct(target_close, base_price)
    reward = max(0.0, upside_pct) if upside_pct is not None else 0.0
    risk = abs(downside_pct) if downside_pct is not None else 0.0
    rr_ratio = round(reward / risk, 2) if risk > 1e-9 else None

    # 可行性：诚实优先。方向 abstain / 反向校准 / 非 actionable 时一律降级。
    reasons: List[str] = []
    if abstain:
        reasons.append("置信度低·样本外优势反转·观望")
    if (direction.get("calibration") or {}).get("reversal_risk"):
        reasons.append("高分区看涨外推失效·勿追涨")
    for text in ((direction.get("calibration") or {}).get("reasons") or []):
        if text not in reasons:
            reasons.append(text)
    if price_note and price_note not in reasons:
        reasons.insert(0, price_note)

    if not actionable:
        feasibility = "insufficient"
        feasibility_cn = "数据不足·无法明确决策"
    elif rr_ratio is not None and rr_ratio >= MIN_REWARD_RISK_RATIO and up_probability >= 0.5:
        feasibility = "watch"
        feasibility_cn = "略占优·可观察(非买入)"
    else:
        feasibility = "neutral"
        feasibility_cn = "方向弱/盈亏比不足·中性"

    # P09：目标日按最后一根 K 线顺延交易日的估算，而非历史首根日期。
    last_bar_date = normalized[-1].get("date") if normalized else None
    target_date = forecast.get("limit_as_of") or _target_date_hint(
        last_bar_date,
        2 if mode == "short" else horizon,
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "available": True,
        "code": code,
        "mode": mode,
        "horizon_days": horizon if mode == "long" else 2,
        "as_of": forecast.get("as_of"),
        "base_price": round(base_price, 2),
        "target": {
            "open": forecast.get("open"),
            "high": forecast.get("high"),
            "low": forecast.get("low"),
            "close": forecast.get("close"),
            "change_pct": forecast.get("change_pct"),
            "date_hint": target_date,
        },
        "t1": forecast.get("t1"),
        "holding": forecast.get("holding"),
        "up_probability": round(up_probability, 3),
        "direction_label": direction.get("label_cn") or "观望",
        "actionable": actionable,
        "abstain": abstain,
        "upside_pct": upside_pct,
        "downside_pct": downside_pct,
        "close_change_pct": close_change_pct,
        "reward_risk_ratio": rr_ratio,
        "feasibility": feasibility,
        "feasibility_cn": feasibility_cn,
        "reasons": reasons,
        "confidence": forecast.get("confidence"),
        "method": forecast.get("method"),
        "factors": forecast.get("factor_adjustment"),
        "range_widening": forecast.get("range_widening"),
        "disclaimer": DISCLAIMER,
        "data_gaps": None,
    }


def verify_assist(
    assist: Optional[Mapping[str, Any]],
    actual: Optional[Mapping[str, Any]],
) -> Dict[str, Any]:
    """回测校验：把辅助回执的目标价区间 vs 真实 T+2 四价核对。

    只做诚实的逐字段偏差与「区间是否覆盖真实价」判断，不输出任何胜率美化。
    """
    if not assist or not assist.get("available") or not actual:
        return {"available": False, "reason": "缺少有效辅助回执或真实价"}
    target = assist.get("target") or {}
    out: Dict[str, Any] = {"available": True, "fields": {}}
    for key in ("open", "high", "low", "close"):
        pred, real = _num(target.get(key)), _num(actual.get(key))
        if pred is None or real is None or real <= 0:
            continue
        out["fields"][key] = {
            "pred": round(pred, 2),
            "actual": round(real, 2),
            "dev_pct": round((pred - real) / real * 100.0, 3),
        }
    low, high, close = _num(target.get("low")), _num(target.get("high")), _num(actual.get("close"))
    out["range_covers_close"] = (
        bool(low is not None and high is not None and close is not None and low <= close <= high)
    )
    real_close = _num(actual.get("close"))
    base = _num(assist.get("base_price"))
    out["actual_change_pct"] = _pct(real_close, base)
    out["direction_hit"] = (
        bool(out["actual_change_pct"] is not None
             and _num(assist.get("close_change_pct")) is not None
             and (out["actual_change_pct"] > 0) == (_num(assist.get("close_change_pct")) > 0))
    )
    return out
