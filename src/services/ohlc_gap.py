# -*- coding: utf-8 -*-
"""开盘价格缺口识别与稳健性评估（纯计算，不取数、不落库）。

设计参考 GitHub 开源研究 `manivamshit/nse-gap-recovery-backtesting` 的方法论：
高胜率缺口规则可能被少数集中交易日支配，因此不能只看逐笔胜率，必须同时给出

* 逐笔统计；
* 按信号日聚合后的日均收益；
* 时间顺序切分的训练 / 验证结果；
* 剔除最强若干信号日后的敏感性结果。

本模块只提供可复用的纯函数，不自动接入交易信号；``evaluate_gap_rule``
输出的 ``robust`` 仅表示规则通过了预先设定的样本与时间检验，
不代表未来收益保证。
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping
from typing import Any, Dict, Iterable, List, Optional, Sequence

_ATR_MIN_PCT = 0.1
# 交易所参考前收与上一根日线收盘的相对差超过该阈值，视为除权 / 参考价重置。
# 与 next_day_live_monitor.validate_snapshot_alignment 的 anchor_tolerance_pct 共用同一口径，
# 避免前收差 0.2~0.5% 时缺口报 ex_rights、快照却判 aligned 的分裂（C-08）。
DEFAULT_ANCHOR_TOLERANCE_PCT = 0.5
_EX_RIGHTS_TOLERANCE = DEFAULT_ANCHOR_TOLERANCE_PCT / 100.0
# 开盘缺口绝对值超过该阈值视为异常值（A 股主板涨跌停 10%，留足新股/制度差异缓冲）。
_DEFAULT_MAX_ABS_GAP_PCT = 30.0
# 实时缺口检查里达到该幅度即记为「大缺口」（只打标，不单独升级为告警级别）。
_LIVE_LARGE_GAP_PCT = 5.0
_DEFAULT_NEW_LISTING_DAYS = 5
# 不可用于缺口统计的质量标记：除权假缺口与无交易样本。
_UNUSABLE_FLAGS = ("ex_rights", "suspended")
_PRE_CLOSE_KEYS = ("pre_close", "ref_prev_close", "prev_close")
_LIMIT_UP_KEYS = ("limit_up", "up_limit")
_LIMIT_DOWN_KEYS = ("limit_down", "down_limit")
_BOOL_FLAGS = ("suspended", "is_suspended", "tradable", "is_ex_dividend", "ex_rights", "is_new_listing")
_EXTRA_KEYS = (
    "pre_close", "ref_prev_close", "prev_close",
    "limit_up", "limit_down", "up_limit", "down_limit",
    "volume", "listing_days", "adj_factor",
    "auction_volume_ratio", "auction_ratio", "auction_level",
) + _BOOL_FLAGS


def _num(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _flag(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("1", "true", "yes", "y", "on")


def _price(bar: Any, key: str) -> Optional[float]:
    value = _num(bar.get(key) if isinstance(bar, Mapping) else getattr(bar, key, None))
    return value if value is not None and value > 0 else None


def _date_key(bar: Any) -> str:
    raw = bar.get("date") or bar.get("trade_date") if isinstance(bar, Mapping) else getattr(bar, "date", "")
    return str(raw or "")


def _extra_fields(bar: Any) -> Dict[str, Any]:
    """提取缺口质量标记所需的可选字段（前收参考价 / 涨跌停 / 停牌 / 新股 / 复权因子）。"""
    extra: Dict[str, Any] = {}
    for key in _EXTRA_KEYS:
        raw = bar.get(key) if isinstance(bar, Mapping) else getattr(bar, key, None)
        if raw is None:
            continue
        extra[key] = _flag(raw) if key in _BOOL_FLAGS else raw
    return extra


def _normalize(bars: Optional[Iterable[Any]]) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    for bar in bars or []:
        open_ = _price(bar, "open")
        high = _price(bar, "high")
        low = _price(bar, "low")
        close = _price(bar, "close")
        if None in (open_, high, low, close):
            continue
        item = {
            "date": _date_key(bar),
            "open": float(open_),
            "high": float(high),
            "low": float(low),
            "close": float(close),
        }
        item.update(_extra_fields(bar))
        out.append(item)
    return out


def _resolve_prev_close(bar: Mapping[str, Any], prev_bar_close: float) -> tuple[float, str]:
    """解析缺口基准前收：优先交易所参考前收（除权除息后），退化为上一根日线收盘。"""
    for key in _PRE_CLOSE_KEYS:
        value = _num(bar.get(key))
        if value is not None and value > 0:
            return float(value), key
    return float(prev_bar_close), "prev_bar_close"


def _first_price(bar: Mapping[str, Any], keys: Sequence[str]) -> Optional[float]:
    for key in keys:
        value = _num(bar.get(key))
        if value is not None and value > 0:
            return float(value)
    return None


def _code_limit_rate(code: str, name: str) -> Optional[float]:
    """板块涨跌幅上限（含主板 ST ±5%）；非 A 股或规则不可用返回 None。"""
    if not code:
        return None
    try:
        from src.core.price_limit import board_limit_rate

        return board_limit_rate(code, name or None)
    except Exception:  # noqa: BLE001 - 规则不可用时不做补算，保持 bar 自带字段口径
        return None


def _may_be_new_listing(code: str, bars_count: int) -> bool:
    """该代码在给定序列跨度内是否可能处于上市无涨跌幅窗口（避免对老股逐根查日历）。"""
    if not code:
        return False
    try:
        from src.core.price_limit import listing_elapsed_days, no_limit_window_days

        elapsed = listing_elapsed_days(code)
        if elapsed is None:
            return False
        _board, window = no_limit_window_days(code)
        return int(elapsed) <= int(window) + max(1, int(bars_count))
    except Exception:  # noqa: BLE001 - 上市日不可得按「非新股窗口」处理
        return False


def _in_new_listing_window(code: str, as_of: Any) -> bool:
    if not code:
        return False
    try:
        from src.core.price_limit import in_no_limit_window

        return bool(in_no_limit_window(code, as_of))
    except Exception:  # noqa: BLE001
        return False


def _corporate_action_event(code: str, trade_date: Any) -> Optional[Dict[str, Any]]:
    """查公司行为日历（除权事件化）：命中返回事件，日历缺失或异常返回 None。"""
    if not code or not trade_date:
        return None
    try:
        from src.services.corporate_action_calendar import lookup_ex_rights

        return lookup_ex_rights(code, trade_date)
    except Exception:  # noqa: BLE001 - 日历不可用时退回纯价格口径
        return None


def _gap_quality_flags(
    bar: Mapping[str, Any],
    prev: Mapping[str, Any],
    prev_close: float,
    prev_close_source: str,
    gap_pct: float,
    *,
    limit_up: Optional[float],
    limit_down: Optional[float],
    new_listing_window: bool,
    new_listing_days: int,
    max_abs_gap_pct: float,
    corporate_action: Optional[Mapping[str, Any]] = None,
) -> List[str]:
    """标记影响缺口可比性的样本；只打标签、不静默丢弃。

    ``corporate_action`` 来自公司行为日历：命中除权事件时即使价格上看不出
    参考前收变化，也按 ``ex_rights`` 标记。
    """
    flags: List[str] = []
    prev_bar_close = float(prev["close"])
    ref_diverged = (
        prev_close_source in ("pre_close", "ref_prev_close")
        and prev_bar_close > 0
        and abs(prev_close / prev_bar_close - 1.0) > _EX_RIGHTS_TOLERANCE
    )
    adj_now, adj_prev = _num(bar.get("adj_factor")), _num(prev.get("adj_factor"))
    adj_changed = adj_now is not None and adj_prev is not None and abs(adj_now - adj_prev) > 1e-9
    if (
        corporate_action is not None
        or _flag(bar.get("is_ex_dividend"))
        or _flag(bar.get("ex_rights"))
        or ref_diverged
        or adj_changed
    ):
        flags.append("ex_rights")

    open_price = float(bar["open"])
    if limit_up is not None and abs(open_price - limit_up) <= 0.0051:
        flags.append("limit_open_up")
    if limit_down is not None and abs(open_price - limit_down) <= 0.0051:
        flags.append("limit_open_down")

    volume = _num(bar.get("volume"))
    no_volume = volume is not None and volume <= 0
    if _flag(bar.get("suspended")) or _flag(bar.get("is_suspended")) or no_volume:
        flags.append("suspended")
    if "tradable" in bar and not _flag(bar.get("tradable")):
        flags.append("suspended")

    listing_days = _num(bar.get("listing_days"))
    if (
        new_listing_window
        or _flag(bar.get("is_new_listing"))
        or (listing_days is not None and listing_days <= float(new_listing_days))
    ):
        flags.append("new_listing")

    if abs(gap_pct) > float(max_abs_gap_pct):
        flags.append("gap_outlier")
    return flags


def _prev_atr_pct(bars: Sequence[Dict[str, Any]], index: int, window: int = 14) -> float:
    """只用当前 K 线之前的数据计算 ATR%，避免把未来波动泄漏进缺口特征。"""
    sample = bars[max(0, index - window):index]
    if not sample:
        return _ATR_MIN_PCT
    ranges: List[float] = []
    for pos, bar in enumerate(sample):
        prev_close = sample[pos - 1]["close"] if pos > 0 else bar["close"]
        ranges.append(max(
            bar["high"] - bar["low"],
            abs(bar["high"] - prev_close),
            abs(bar["low"] - prev_close),
        ))
    base = sample[-1]["close"]
    if base <= 0:
        return _ATR_MIN_PCT
    return max(_ATR_MIN_PCT, sum(ranges) / len(ranges) / base * 100.0)


def _true_ranges(rows: Sequence[Dict[str, Any]]) -> List[float]:
    """逐根真实波幅；首根按当日高低计算，与前视口径无关。"""
    values: List[float] = []
    for index, bar in enumerate(rows):
        base = rows[index - 1]["close"] if index > 0 else bar["close"]
        values.append(max(
            bar["high"] - bar["low"],
            abs(bar["high"] - base),
            abs(bar["low"] - base),
        ))
    return values


def _rolling_atr_pcts(
    rows: Sequence[Dict[str, Any]],
    true_ranges: Sequence[float],
    window: int = 14,
) -> List[float]:
    """用滚动和把 ATR 计算摊到 O(n)，语义与逐根调用 ``_prev_atr_pct`` 一致。"""
    width = max(1, int(window))
    running = 0.0
    output: List[float] = []
    for index, value in enumerate(true_ranges):
        running += float(value)
        if index >= width:
            running -= float(true_ranges[index - width])
        count = min(index + 1, width)
        base = rows[index]["close"]
        atr = running / count / base * 100.0 if base > 0 else _ATR_MIN_PCT
        output.append(max(_ATR_MIN_PCT, atr))
    return output


def detect_gaps(
    bars: Optional[Iterable[Any]],
    *,
    min_gap_pct: float = 0.0,
    new_listing_days: int = _DEFAULT_NEW_LISTING_DAYS,
    max_abs_gap_pct: float = _DEFAULT_MAX_ABS_GAP_PCT,
    code: str = "",
    name: str = "",
) -> List[Dict[str, Any]]:
    """逐根识别相对前收 / 前一日价格区间的开盘缺口。

    基准前收按 ``pre_close``（交易所除权除息后的参考前收）→ ``ref_prev_close``
    → ``prev_close`` → 上一根日线收盘 的顺序解析，并把来源写入
    ``prev_close_source``；``prev_bar_close`` 始终保留上一根日线收盘原值，
    便于识别除权造成的假缺口。

    返回字段说明：
    - ``gap_pct``：（开盘 / 基准前收 - 1）×100，正为向上跳空；
    - ``gap_atr``：缺口幅度除以缺口发生前的 ATR%，用于跨股票可比；
    - ``kind``：``breakout_up`` / ``breakout_down`` / ``common_up`` /
      ``common_down``，突破型表示开盘越过前一日整个价格区间；
    - ``filled_prev_close``：当日价格是否回补前收；
    - ``filled_prev_range``：当日价格是否回到前一日价格区间内；
    - ``close_return_pct``：以开盘买入、当日收盘卖出的毛收益率（%）；
    - ``quality_flags``：质量标记列表（``ex_rights`` 除权/参考价重置、
      ``limit_open_up`` / ``limit_open_down`` 涨停/跌停开盘、``suspended``
      停牌或无成交、``new_listing`` 上市初期、``gap_outlier`` 缺口异常大）；
      只打标不丢弃，由消费方决定是否剔除；
    - ``corporate_action``：传入 ``code`` 时查公司行为日历命中的除权事件
      （含 ``action_type`` / ``ex_date`` / ``source`` 等），未命中为 ``None``；
      命中即同时打 ``ex_rights``，补足小额分红等价格上看不出的除权；
    - ``auction_volume_ratio`` / ``auction_level``：bar 自带竞价量比与竞价数据
      等级（``real`` / ``proxy`` / ``missing``）时透传，缺失为 ``None``，
      仅供缺口是否回补的分层统计，不参与缺口方向或幅度判定。

    传入 ``code`` / ``name`` 时，bar 未自带 ``limit_up`` / ``limit_down`` 的
    由 ``src.core.price_limit`` 统一口径补算（主板 ±10%、ST ±5%、创业板/科创板
    ±20%、北交所 ±30%），上市无涨跌幅窗口内的样本打 ``new_listing`` 且不补算
    涨跌停；补算不改变 ``gap_pct`` 的计算口径。
    """
    rows = _normalize(bars)
    atr_pcts = _rolling_atr_pcts(rows, _true_ranges(rows))
    rate_for_code = _code_limit_rate(code, name) if code else None
    window_possible = bool(code) and _may_be_new_listing(code, len(rows))
    records: List[Dict[str, Any]] = []
    for index in range(1, len(rows)):
        prev, bar = rows[index - 1], rows[index]
        prev_bar_close = float(prev["close"])
        prev_close, prev_close_source = _resolve_prev_close(bar, prev_bar_close)
        gap_pct = (bar["open"] / prev_close - 1.0) * 100.0
        if abs(gap_pct) + 1e-12 < abs(float(min_gap_pct)):
            continue
        direction = "up" if gap_pct > 0 else "down" if gap_pct < 0 else "none"
        if direction == "none":
            continue
        atr_pct = atr_pcts[index - 1]
        breakout = bar["open"] > prev["high"] if direction == "up" else bar["open"] < prev["low"]
        kind = f"breakout_{direction}" if breakout else f"common_{direction}"
        filled_prev_close = bar["low"] <= prev_close if direction == "up" else bar["high"] >= prev_close
        filled_prev_range = bar["low"] <= prev["high"] if direction == "up" else bar["high"] >= prev["low"]
        new_listing_window = bool(
            window_possible and _in_new_listing_window(code, bar["date"] or None))
        limit_up = _first_price(bar, _LIMIT_UP_KEYS)
        limit_down = _first_price(bar, _LIMIT_DOWN_KEYS)
        if not new_listing_window and rate_for_code is not None:
            if limit_up is None:
                limit_up = round(prev_close * (1.0 + rate_for_code), 4)
            if limit_down is None:
                limit_down = round(prev_close * (1.0 - rate_for_code), 4)
        corporate_action = _corporate_action_event(code, bar["date"])
        flags = _gap_quality_flags(
            bar, prev, prev_close, prev_close_source, gap_pct,
            limit_up=limit_up,
            limit_down=limit_down,
            new_listing_window=new_listing_window,
            new_listing_days=new_listing_days,
            max_abs_gap_pct=max_abs_gap_pct,
            corporate_action=corporate_action,
        )
        auction_ratio = _num(bar.get("auction_volume_ratio"))
        if auction_ratio is None:
            auction_ratio = _num(bar.get("auction_ratio"))
        auction_level = str(bar.get("auction_level") or "").strip().lower() or None
        records.append({
            "date": bar["date"],
            "prev_date": prev["date"],
            "direction": direction,
            "kind": kind,
            "gap_pct": round(gap_pct, 4),
            "gap_atr": round(abs(gap_pct) / atr_pct, 4),
            "prev_close": prev_close,
            "prev_close_source": prev_close_source,
            "prev_bar_close": prev_bar_close,
            "prev_high": prev["high"],
            "prev_low": prev["low"],
            "open": bar["open"],
            "high": bar["high"],
            "low": bar["low"],
            "close": bar["close"],
            "filled_prev_close": bool(filled_prev_close),
            "filled_prev_range": bool(filled_prev_range),
            "close_return_pct": round((bar["close"] / bar["open"] - 1.0) * 100.0, 4),
            "quality_flags": flags,
            "corporate_action": corporate_action,
            "auction_volume_ratio": auction_ratio,
            "auction_level": auction_level,
        })
    return records


def is_unusable_gap(record: Mapping[str, Any]) -> bool:
    """该缺口记录是否因除权假缺口或无交易而不可用于统计。"""
    flags = record.get("quality_flags") or []
    return any(str(flag) in _UNUSABLE_FLAGS for flag in flags)


def assess_live_gap(
    open_price: Any,
    prev_close: Any,
    *,
    code: str = "",
    name: str = "",
    trade_date: Optional[str] = None,
    limit_up: Any = None,
    limit_down: Any = None,
    anchor_prev_close: Any = None,
    corporate_action: Optional[Mapping[str, Any]] = None,
    max_abs_gap_pct: float = _DEFAULT_MAX_ABS_GAP_PCT,
    large_gap_pct: float = _LIVE_LARGE_GAP_PCT,
) -> Dict[str, Any]:
    """实时口径的开盘缺口异常检查（纯计算，供盘中监控与风险提示调用）。

    与 ``detect_gaps`` 的区别：这里只有「当日开盘价 + 实时前收」这一根样本，
    没有上一根日线，也不落库，只回答「这个开盘缺口能不能按常规缺口解读」。

    标记含义：

    - ``ex_rights``：两种来源任一命中——传入 ``anchor_prev_close``（固定预测的
      基准前收）时实时前收与锚点相差超过 0.2%（疑似除权除息或参考价调整）；
      或公司行为日历在 ``trade_date`` 记录了该代码的除权事件（显式传入
      ``corporate_action``，否则按 ``code`` + ``trade_date`` 自动查询）。此时
      预测绝对价位与实时价不在同一价格尺度上；
    - ``limit_open_up`` / ``limit_open_down``：开盘价触及涨跌停价（优先用调用方传入
      的 ``limit_up`` / ``limit_down``，否则按 ``code`` / ``name`` 用统一板块规则补算，
      上市无涨跌幅窗口内不补算）；
    - ``gap_outlier``：|缺口| > ``max_abs_gap_pct``（默认 30%），疑似数据错误；
    - ``large_gap``：|缺口| ≥ ``large_gap_pct``（默认 5%），幅度较大但不一定异常；
    - ``new_listing``：处于上市初期无涨跌幅窗口；
    - ``prev_close_missing`` / ``open_missing``：关键价格缺失，无法计算或校验缺口。

    只打标、不阻断任何下游计算；``severity`` 为 ``warn``（存在 ex_rights /
    涨跌停开盘 / 缺口异常）、``info``（缺前收、大缺口）或 ``none``。
    """
    open_val = _num(open_price)
    open_val = open_val if open_val is not None and open_val > 0 else None
    prev_val = _num(prev_close)
    prev_val = prev_val if prev_val is not None and prev_val > 0 else None
    anchor_val = _num(anchor_prev_close)
    anchor_val = anchor_val if anchor_val is not None and anchor_val > 0 else None

    result: Dict[str, Any] = {
        "available": False,
        "open": open_val,
        "prev_close": prev_val,
        "anchor_prev_close": anchor_val,
        "anchor_diff_pct": None,
        "gap_pct": None,
        "direction": None,
        "flags": [],
        "severity": "none",
        "limit_up": None,
        "limit_down": None,
        "new_listing_window": False,
        "corporate_action": None,
        "note": None,
    }
    if open_val is None:
        result["flags"].append("open_missing")
        return result
    if prev_val is None:
        result["flags"].append("prev_close_missing")
        result["severity"] = "info"
        result["note"] = "缺少实时前收价，无法校验开盘缺口"
        return result

    gap_pct = (open_val / prev_val - 1.0) * 100.0
    flags: List[str] = result["flags"]
    if abs(gap_pct) < 1e-9:
        direction = "flat"
    else:
        direction = "up" if gap_pct > 0 else "down"
    if abs(gap_pct) >= float(large_gap_pct):
        flags.append("large_gap")

    window_possible = bool(code) and _may_be_new_listing(code, 1)
    new_listing_window = bool(
        window_possible and _in_new_listing_window(code, trade_date))
    result["new_listing_window"] = new_listing_window
    if new_listing_window:
        flags.append("new_listing")

    lu = _num(limit_up)
    ld = _num(limit_down)
    lu = lu if lu is not None and lu > 0 else None
    ld = ld if ld is not None and ld > 0 else None
    if lu is None and ld is None and code and not new_listing_window:
        rate = _code_limit_rate(code, name)
        if rate is not None:
            lu = round(prev_val * (1.0 + rate), 4)
            ld = round(prev_val * (1.0 - rate), 4)
    result["limit_up"] = lu
    result["limit_down"] = ld
    if lu is not None and abs(open_val - lu) <= 0.0051:
        flags.append("limit_open_up")
    if ld is not None and abs(open_val - ld) <= 0.0051:
        flags.append("limit_open_down")

    if abs(gap_pct) > float(max_abs_gap_pct):
        flags.append("gap_outlier")
    calendar_event = (
        dict(corporate_action) if isinstance(corporate_action, Mapping)
        else _corporate_action_event(code, trade_date)
    )
    result["corporate_action"] = calendar_event
    anchor_mismatch = (
        anchor_val is not None and abs(anchor_val / prev_val - 1.0) > _EX_RIGHTS_TOLERANCE
    )
    if anchor_mismatch:
        result["anchor_diff_pct"] = round(abs(prev_val / anchor_val - 1.0) * 100.0, 4)
    if anchor_mismatch or calendar_event is not None:
        flags.append("ex_rights")

    result["available"] = True
    result["gap_pct"] = round(gap_pct, 4)
    result["direction"] = direction
    if any(flag in flags for flag in ("ex_rights", "limit_open_up", "limit_open_down", "gap_outlier")):
        result["severity"] = "warn"
    elif "large_gap" in flags:
        result["severity"] = "info"

    if "ex_rights" in flags:
        if calendar_event is not None and not anchor_mismatch:
            result["note"] = "公司行为日历记录今日除权除息，缺口为除权参考价造成"
        else:
            result["note"] = "实时前收与预测基准前收不一致，疑似除权除息或参考价调整"
    elif "limit_open_up" in flags:
        result["note"] = "开盘价触及涨停价，缺口方向与幅度受涨跌停限制"
    elif "limit_open_down" in flags:
        result["note"] = "开盘价触及跌停价，缺口方向与幅度受涨跌停限制"
    elif "gap_outlier" in flags:
        result["note"] = "开盘缺口超过异常阈值，疑似数据错误或特殊情形"
    elif new_listing_window:
        result["note"] = "处于上市初期无涨跌幅窗口，缺口不按常规涨跌停解读"
    elif "large_gap" in flags:
        result["note"] = "开盘缺口幅度较大，固定预测区间参考意义下降"
    return result


def _fill_rate(items: Sequence[Mapping[str, Any]]) -> Optional[float]:
    if not items:
        return None
    filled = sum(1 for item in items if item.get("filled_prev_close"))
    return round(filled / len(items) * 100.0, 2)


def _auction_ratio_relation(items: Sequence[Mapping[str, Any]]) -> Optional[Dict[str, Any]]:
    """竞价量比高低两组与缺口回补率、开盘到收盘收益的关系；无量比样本返回 None。"""
    pairs = [
        (float(item.get("auction_volume_ratio")), item)
        for item in items
        if _num(item.get("auction_volume_ratio")) is not None
    ]
    if not pairs:
        return None
    ratios = sorted(pair[0] for pair in pairs)
    mid = len(ratios) // 2
    median = ratios[mid] if len(ratios) % 2 else (ratios[mid - 1] + ratios[mid]) / 2.0
    high = [item for ratio, item in pairs if ratio > median]
    low = [item for ratio, item in pairs if ratio <= median]

    def _block(group: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
        returns = [_num(item.get("close_return_pct")) for item in group]
        returns = [value for value in returns if value is not None]
        return {
            "count": len(group),
            "fill_prev_close_rate_pct": _fill_rate(group),
            "close_return_mean_pct": round(sum(returns) / len(returns), 4) if returns else None,
        }

    return {
        "median_auction_volume_ratio": round(median, 4),
        "high": _block(high),
        "low": _block(low),
    }


def gap_quality_summary(records: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """缺口样本质量与回补统计（P2-1）：假缺口率、回补率、来源/标记分布与竞价量比关系。

    - ``false_gap_rate_pct``：``ex_rights`` 或 ``suspended`` 标记样本占比，衡量
      缺口序列里有多少是除权/停牌造成的假缺口；
    - ``fill_prev_close_rate_pct`` / ``fill_prev_range_rate_pct``：仅在可用样本上
      计算（与 ``evaluate_gap_rule`` 的剔除口径一致）；
    - ``auction_ratio_relation``：若样本带 ``auction_volume_ratio``，按中位数分
      高/低两组比较回补率与开盘到收盘收益；没有量比字段时为 ``None``；
    - ``auction_level``：样本携带的竞价数据等级分布（``real`` / ``proxy`` /
      ``missing`` / ``unknown``）。
    """
    items = [dict(record) for record in (records or []) if isinstance(record, Mapping)]
    total = len(items)
    flag_counts: Dict[str, int] = {}
    source_counts: Dict[str, int] = {}
    level_counts: Dict[str, int] = {}
    for item in items:
        for flag in item.get("quality_flags") or []:
            key = str(flag)
            flag_counts[key] = flag_counts.get(key, 0) + 1
        source = str(item.get("prev_close_source") or "unknown")
        source_counts[source] = source_counts.get(source, 0) + 1
        level = str(item.get("auction_level") or "unknown").strip().lower()
        level_counts[level] = level_counts.get(level, 0) + 1

    usable = [item for item in items if not is_unusable_gap(item)]
    by_direction: Dict[str, Any] = {}
    for direction in ("up", "down"):
        group = [item for item in usable if str(item.get("direction") or "") == direction]
        returns = [_num(item.get("close_return_pct")) for item in group]
        returns = [value for value in returns if value is not None]
        by_direction[direction] = {
            "count": len(group),
            "fill_prev_close_rate_pct": _fill_rate(group),
            "fill_prev_range_rate_pct": (
                round(sum(1 for item in group if item.get("filled_prev_range")) / len(group) * 100.0, 2)
                if group else None
            ),
            "close_return_mean_pct": round(sum(returns) / len(returns), 4) if returns else None,
        }

    return {
        "count": total,
        "usable": len(usable),
        "unusable": total - len(usable),
        "false_gap_rate_pct": round((total - len(usable)) / total * 100.0, 2) if total else None,
        "flag_counts": flag_counts,
        "prev_close_source": source_counts,
        "fill_prev_close_rate_pct": _fill_rate(usable),
        "fill_prev_range_rate_pct": (
            round(sum(1 for item in usable if item.get("filled_prev_range")) / len(usable) * 100.0, 2)
            if usable else None
        ),
        "by_direction": by_direction,
        "auction_level": level_counts,
        "auction_ratio_relation": _auction_ratio_relation(usable),
    }


def latest_gap(
    bars: Optional[Iterable[Any]],
    *,
    min_gap_pct: float = 0.0,
    exclude_unusable: bool = True,
    new_listing_days: int = _DEFAULT_NEW_LISTING_DAYS,
    max_abs_gap_pct: float = _DEFAULT_MAX_ABS_GAP_PCT,
    code: str = "",
    name: str = "",
) -> Optional[Dict[str, Any]]:
    """返回最近一个缺口；默认跳过除权假缺口与停牌无成交样本。"""
    records = detect_gaps(
        bars,
        min_gap_pct=min_gap_pct,
        new_listing_days=new_listing_days,
        max_abs_gap_pct=max_abs_gap_pct,
        code=code,
        name=name,
    )
    for record in reversed(records):
        if exclude_unusable and is_unusable_gap(record):
            continue
        return record
    return None


def _stats(values: Sequence[float]) -> Dict[str, Optional[float]]:
    if not values:
        return {"count": 0, "win_rate": None, "mean": None, "worst": None}
    wins = sum(1 for value in values if value > 0)
    return {
        "count": len(values),
        "win_rate": round(wins / len(values) * 100.0, 2),
        "mean": round(sum(values) / len(values), 4),
        "worst": round(min(values), 4),
    }


def _daily_returns(records: Sequence[Mapping[str, Any]]) -> Dict[str, List[float]]:
    by_day: Dict[str, List[float]] = defaultdict(list)
    for record in records:
        day = str(record.get("date") or "")
        by_day[day].append(float(record.get("close_return_pct") or 0.0))
    return {day: values for day, values in by_day.items() if values}


def evaluate_gap_rule(
    records: Sequence[Mapping[str, Any]],
    *,
    direction: str = "down",
    min_gap_pct: Optional[float] = None,
    max_gap_pct: Optional[float] = None,
    breakout_only: bool = False,
    split_date: str = "",
    cost_pct: float = 0.2,
    min_train_trades: int = 40,
    min_train_days: int = 15,
    min_valid_trades: int = 15,
    min_valid_days: int = 8,
    sensitivity_drop_days: int = 1,
    required_win_rate: float = 70.0,
) -> Dict[str, Any]:
    """按开源缺口研究的检验框架评估一个缺口规则。

    做多缺口恢复时用 ``direction="down"``，做空延续时用 ``"up"``；
    成本 ``cost_pct`` 以百分点扣除。返回结果同时包含逐笔、按日、时间切分
    和剔除最强日敏感性统计，``robust`` 只有全部门槛同时满足才为 True。
    """
    selected: List[Dict[str, Any]] = []
    excluded_flagged = 0
    for record in records:
        if str(record.get("direction") or "") != direction:
            continue
        # 除权假缺口（ex_rights）与停牌无成交（suspended）不可用于规则统计
        if is_unusable_gap(record):
            excluded_flagged += 1
            continue
        gap = abs(float(record.get("gap_pct") or 0.0))
        if min_gap_pct is not None and gap < float(min_gap_pct):
            continue
        if max_gap_pct is not None and gap >= float(max_gap_pct):
            continue
        if breakout_only and not str(record.get("kind") or "").startswith("breakout_"):
            continue
        item = dict(record)
        gross = float(record.get("close_return_pct") or 0.0)
        signed = gross if direction == "down" else -gross
        item["net_return_pct"] = signed - float(cost_pct)
        selected.append(item)

    net_records = [
        {"date": item.get("date", ""), "close_return_pct": item["net_return_pct"]}
        for item in selected
    ]
    daily = _daily_returns(net_records)
    day_means = {day: sum(values) / len(values) for day, values in daily.items()}

    train = [item for item in selected if not split_date or str(item.get("date") or "") < str(split_date)]
    valid = [item for item in selected if split_date and str(item.get("date") or "") >= str(split_date)]
    train_days = _daily_returns(
        [{"date": item.get("date", ""), "close_return_pct": item["net_return_pct"]} for item in train]
    )
    valid_days = _daily_returns(
        [{"date": item.get("date", ""), "close_return_pct": item["net_return_pct"]} for item in valid]
    )

    # 敏感性检验：按信号日的平均净收益排序，去掉最强的 N 天。
    drop_count = max(0, int(sensitivity_drop_days))
    ranked_days = sorted(day_means, key=day_means.get, reverse=True)
    sensitive_values = [
        value
        for day, values in daily.items()
        if day not in set(ranked_days[:drop_count])
        for value in values
    ]

    def _block(items: Sequence[Mapping[str, Any]], days: Mapping[str, List[float]]) -> Dict[str, Any]:
        values = [float(item["net_return_pct"]) for item in items]
        result = _stats(values)
        result["signal_days"] = len(days)
        result["daily_mean"] = round(sum(sum(v) / len(v) for v in days.values()) / len(days), 4) if days else None
        return result

    all_block = _block(selected, daily)
    train_block = _block(train, train_days)
    valid_block = _block(valid, valid_days)
    sensitive = _stats(sensitive_values)

    robust = bool(
        train_block["count"] >= min_train_trades
        and train_block["signal_days"] >= min_train_days
        and valid_block["count"] >= min_valid_trades
        and valid_block["signal_days"] >= min_valid_days
        and (train_block["win_rate"] or 0.0) >= required_win_rate
        and (valid_block["win_rate"] or 0.0) >= required_win_rate
        and (sensitive["win_rate"] or 0.0) >= required_win_rate
    )

    return {
        "robust": robust,
        "rule": {
            "direction": direction,
            "min_gap_pct": min_gap_pct,
            "max_gap_pct": max_gap_pct,
            "breakout_only": bool(breakout_only),
            "cost_pct": float(cost_pct),
            "split_date": str(split_date or ""),
        },
        "all": all_block,
        "train": train_block,
        "validation": valid_block,
        "sensitivity_drop_top_days": {
            "dropped_days": drop_count,
            **sensitive,
        },
        "excluded_flagged": excluded_flagged,
        "sample_quality": gap_quality_summary(records),
        "sample_limitations": [
            "逐笔收益按开盘成交假设，日线数据无法验证真实成交价",
            "成本为固定百分点，未建模滑点、税费与涨跌停约束",
            "按信号日聚合用于识别集中交易日效应，不等于组合收益",
        ],
    }
