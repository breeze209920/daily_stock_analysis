# -*- coding: utf-8 -*-
"""个股周报：日线 → 周线标准化、指标计算与本地留存。

链路约定：

1. 解析：只接受带完整 OHLC 四价的日线行，缺价直接丢弃（不插值、不伪造）；
2. 清洗：按交易日升序去重，同一周以「周五（W-FRI）」为收口日聚合；
3. 标准化：输出 ``date + open/high/low/close/volume`` 的 OHLC 周线数组；
4. 存储：以 ``data/weekly_reports/{code}.json`` 留存带 ``schema_version`` 的快照，
   读取时按 TTL 判定新鲜度，支持「实时刷新 / 读取缓存」两条路径。

本模块不负责取数，取数由 API 层复用既有 K 线数据通道完成。
"""

from __future__ import annotations

import json
import os
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional

SCHEMA_VERSION = 1
DEFAULT_MAX_WEEKS = 52
DEFAULT_TTL_SECONDS = 900


def _num(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if parsed != parsed or parsed in (float("inf"), float("-inf")):
        return None
    return parsed


def _parse_day(value: Any) -> Optional[date]:
    text = str(value or "").strip()[:10]
    if not text:
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None


def normalize_daily_bars(raw: Optional[Iterable[Any]]) -> List[Dict[str, Any]]:
    """把任意日线来源归一成内部行；缺价/坏日期丢弃，按交易日升序去重。"""
    rows: Dict[str, Dict[str, Any]] = {}
    for item in raw or []:
        if isinstance(item, Mapping):
            day_value = item.get("date") or item.get("trade_date") or item.get("timestamp")
            open_ = _num(item.get("open"))
            high = _num(item.get("high"))
            low = _num(item.get("low"))
            close = _num(item.get("close"))
            volume = _num(item.get("volume")) or 0.0
        else:
            day_value = getattr(item, "date", None)
            open_ = _num(getattr(item, "open", None))
            high = _num(getattr(item, "high", None))
            low = _num(getattr(item, "low", None))
            close = _num(getattr(item, "close", None))
            volume = _num(getattr(item, "volume", None)) or 0.0
        day = _parse_day(day_value)
        if day is None or None in (open_, high, low, close) or close <= 0:
            continue
        if high < max(open_, close) or low > min(open_, close) or high < low:
            # 上游数据自相矛盾时整根丢弃，避免污染周线极值
            continue
        rows[day.isoformat()] = {
            "date": day,
            "open": float(open_),
            "high": float(high),
            "low": float(low),
            "close": float(close),
            "volume": float(volume),
        }
    return [rows[key] for key in sorted(rows)]


def _week_anchor(day: date) -> date:
    """返回本周周五（周一=0），与既有 K 线接口的 W-FRI 口径一致。"""
    return day + timedelta(days=(4 - day.weekday()) % 7)


def resample_weekly(daily: List[Dict[str, Any]], max_weeks: int = DEFAULT_MAX_WEEKS) -> List[Dict[str, Any]]:
    """日线 → 周线 OHLC（周五收口）；返回最近 ``max_weeks`` 周。"""
    buckets: Dict[str, Dict[str, Any]] = {}
    order: List[str] = []
    for row in daily:
        anchor = _week_anchor(row["date"]).isoformat()
        bucket = buckets.get(anchor)
        if bucket is None:
            buckets[anchor] = {
                "date": anchor,
                "open": row["open"],
                "high": row["high"],
                "low": row["low"],
                "close": row["close"],
                "volume": row["volume"],
            }
            order.append(anchor)
            continue
        bucket["high"] = max(bucket["high"], row["high"])
        bucket["low"] = min(bucket["low"], row["low"])
        bucket["close"] = row["close"]
        bucket["volume"] += row["volume"]

    weeks = [buckets[key] for key in order]
    for index, week in enumerate(weeks):
        previous = weeks[index - 1]["close"] if index > 0 else week["open"]
        week["pct_chg"] = round((week["close"] / previous - 1) * 100, 2) if previous else 0.0
        week["open"] = round(week["open"], 2)
        week["high"] = round(week["high"], 2)
        week["low"] = round(week["low"], 2)
        week["close"] = round(week["close"], 2)
        week["volume"] = round(week["volume"], 2)
    return weeks[-max_weeks:]


def _ema(values: List[float], period: int) -> List[float]:
    if not values:
        return []
    alpha = 2.0 / (period + 1)
    seeded = values[0]
    output = [seeded]
    for value in values[1:]:
        seeded = alpha * value + (1 - alpha) * seeded
        output.append(seeded)
    return output


def _macd(closes: List[float]) -> Dict[str, Optional[float]]:
    """周线 MACD（12/26/9），柱值为国内行情软件口径 ×2。"""
    if len(closes) < 26:
        return {"dif": None, "dea": None, "hist": None}
    dif = [fast - slow for fast, slow in zip(_ema(closes, 12), _ema(closes, 26), strict=True)]
    dea = _ema(dif, 9)
    return {
        "dif": round(dif[-1], 4),
        "dea": round(dea[-1], 4),
        "hist": round((dif[-1] - dea[-1]) * 2, 4),
    }


def _ma(values: List[float], period: int) -> Optional[float]:
    if len(values) < period:
        return None
    window = values[-period:]
    return sum(window) / period


def compute_weekly_metrics(weekly: List[Dict[str, Any]]) -> Dict[str, Any]:
    """基于周线序列计算趋势、均线、MACD、区间与量能指标。"""
    if not weekly:
        return {"available": False}
    closes = [float(week["close"]) for week in weekly]
    last_close = closes[-1]
    ma12 = _ma(closes, 12)
    ma12_prev = _ma(closes[:-1], 12) if len(closes) > 12 else None
    slope = (ma12 - ma12_prev) if (ma12 is not None and ma12_prev is not None) else None

    if ma12 is not None and last_close > ma12 and slope is not None and slope > 0:
        trend = "up"
    elif ma12 is not None and last_close < ma12 and slope is not None and slope < 0:
        trend = "down"
    else:
        trend = "flat"

    def _return(period: int) -> Optional[float]:
        if len(closes) <= period:
            return None
        base = closes[-1 - period]
        return round((last_close / base - 1) * 100, 2) if base else None

    recent = weekly[-8:]
    support = min(float(week["low"]) for week in recent)
    resistance = max(float(week["high"]) for week in recent)
    year = weekly[-52:]
    year_high = max(float(week["high"]) for week in year)
    year_low = min(float(week["low"]) for week in year)

    volumes = [float(week["volume"]) for week in weekly]
    avg_volume_4 = sum(volumes[-4:]) / min(4, len(volumes)) if volumes else 0.0
    volume_ratio = round(volumes[-1] / avg_volume_4, 3) if avg_volume_4 > 0 else None

    streak = 0
    for week in reversed(weekly):
        change = float(week.get("pct_chg") or 0.0)
        if change > 0:
            direction = 1
        elif change < 0:
            direction = -1
        else:
            break
        if streak == 0 or (streak > 0) == (direction > 0):
            streak += direction
        else:
            break

    macd = _macd(closes)
    return {
        "available": True,
        "weeks": len(weekly),
        "last_close": round(last_close, 2),
        "week_change_pct": round(float(weekly[-1].get("pct_chg") or 0.0), 2),
        "trend": trend,
        "ma12": round(ma12, 2) if ma12 is not None else None,
        "ma12_slope": round(slope, 4) if slope is not None else None,
        "returns": {
            "w4_pct": _return(4),
            "w12_pct": _return(12),
            "w26_pct": _return(26),
        },
        "macd": {
            **macd,
            "bullish": bool(macd["dif"] is not None and macd["dif"] > (macd["dea"] or 0) and (macd["hist"] or 0) > 0),
            "bearish": bool(macd["dif"] is not None and macd["dif"] < (macd["dea"] or 0) and (macd["hist"] or 0) < 0),
        },
        "support": round(support, 2),
        "resistance": round(resistance, 2),
        "year_high": round(year_high, 2),
        "year_low": round(year_low, 2),
        "year_position_pct": round((last_close - year_low) / (year_high - year_low) * 100, 1)
        if year_high > year_low else None,
        "volume_ratio": volume_ratio,
        "streak": streak,
    }


def build_weekly_report(
    daily: Optional[Iterable[Any]],
    *,
    code: str,
    name: Optional[str] = None,
    source: Optional[str] = None,
    max_weeks: int = DEFAULT_MAX_WEEKS,
) -> Dict[str, Any]:
    """组装标准化个股周报；数据不足时返回 ``available=False`` 而非抛错。"""
    bars = normalize_daily_bars(daily)
    weekly = resample_weekly(bars, max_weeks=max_weeks)
    if not weekly:
        return {
            "schema_version": SCHEMA_VERSION,
            "available": False,
            "code": code,
            "reason": "日线数据不足，无法生成周报",
        }
    return {
        "schema_version": SCHEMA_VERSION,
        "available": True,
        "code": code,
        "name": name or code,
        "source": source or "unknown",
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "as_of": weekly[-1]["date"],
        "bars": weekly,
        "metrics": compute_weekly_metrics(weekly),
    }


# ── 本地标准化存储 ──────────────────────────────────────────────────────────


def _data_dir() -> Path:
    override = os.getenv("DSA_WEEKLY_REPORT_DIR")
    path = Path(override) if override else Path(__file__).resolve().parents[2] / "data" / "weekly_reports"
    path.mkdir(parents=True, exist_ok=True)
    return path


def report_path(code: str) -> Path:
    safe = "".join(ch for ch in str(code or "") if ch.isalnum() or ch in ("-", "_"))
    return _data_dir() / f"{safe or 'unknown'}.json"


def save_weekly_report(report: Dict[str, Any]) -> Dict[str, Any]:
    """原子写入快照（先写临时文件再替换，避免读到半截 JSON）。"""
    path = report_path(str(report.get("code") or ""))
    payload = {**report, "stored_at": time.time()}
    temp = path.with_suffix(".json.tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    temp.replace(path)
    return payload


def load_weekly_report(code: str, *, max_age_seconds: int = DEFAULT_TTL_SECONDS) -> Optional[Dict[str, Any]]:
    """读取 TTL 内的周报快照；过期 / 损坏 / 不存在返回 None。"""
    path = report_path(code)
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    stored_at = _num(payload.get("stored_at"))
    if stored_at is None or time.time() - stored_at > max_age_seconds:
        return None
    if payload.get("schema_version") != SCHEMA_VERSION:
        return None
    return payload
