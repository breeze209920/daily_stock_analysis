# -*- coding: utf-8 -*-
"""公司行为日历（除权事件化）。

用途
    缺口识别目前只从价格反推除权：参考前收与上一根收盘不一致、或复权因子变化时
    打 ``ex_rights``。价格反推有两个盲区：

    1. 小额分红（如每股 0.01 元）造成的参考前收变化可能低于 0.2% 容差；
    2. 数据源把前收直接改写成复权后的价格时，价格上根本看不出除权。

    本模块把「某只股票在某交易日发生除权除息」落成显式事件（``code`` +
    ``ex_date`` + ``action_type``），作为价格反推之外的确定性证据；缺口识别与
    实时缺口检查查得到事件就打 ``ex_rights``，查不到仍按原价格口径判断。

存储
    默认读取 ``data/corporate_actions_calendar.json``（可用环境变量
    ``CORPORATE_ACTION_CALENDAR_PATH`` 覆盖），结构为::

        {
          "version": 1,
          "updated_at": "2026-12-30T10:00:00",
          "events": [
            {"code": "600519", "ex_date": "2026-06-30", "action_type": "cash_dividend",
             "cash_dividend_per_share": 10.0, "split_ratio": null,
             "source": "manual", "note": null}
          ]
        }

    文件缺失、损坏或字段非法均按空日历处理（不抛异常）；事件由
    :func:`upsert_events` 原子写入（临时文件 + ``os.replace``），同一进程内按
    文件 mtime / 大小缓存解析结果，外部修改文件后下次读取自动重载。
"""

from __future__ import annotations

import json
import math
import os
import threading
from datetime import date, datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_CALENDAR_PATH = ROOT / "data" / "corporate_actions_calendar.json"
ENV_PATH_KEY = "CORPORATE_ACTION_CALENDAR_PATH"
CALENDAR_VERSION = 1

#: 同一除权日命中多种行为时的展示优先级（除权优先级最高）。
_ACTION_PRIORITY = ("split_adjustment", "rights_issue", "cash_dividend", "ex_rights")

_CACHE_LOCK = threading.RLock()
_WRITE_LOCK = threading.Lock()
_CACHE: Dict[str, Any] = {"key": None, "calendar": None}


def _num(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


def _norm_code(raw: Any) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    try:
        from src.services.stock_code_utils import normalize_code

        normalized = normalize_code(text)
        if normalized:
            return normalized.upper()
    except Exception:  # noqa: BLE001 - 标准化失败时退化为裸代码
        pass
    return text.split(".")[0].upper()


def _iso_date(value: Any) -> Optional[str]:
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value or "").strip()
    if len(text) < 10:
        return None
    try:
        return date.fromisoformat(text[:10]).isoformat()
    except ValueError:
        return None


def calendar_path(path: Optional[Any] = None) -> Path:
    """解析日历文件路径：显式入参 > 环境变量 > ``data/corporate_actions_calendar.json``。"""
    if path is not None and str(path).strip():
        candidate = Path(path)
    else:
        raw = os.getenv(ENV_PATH_KEY, "").strip()
        candidate = Path(raw) if raw else DEFAULT_CALENDAR_PATH
    return candidate if candidate.is_absolute() else ROOT / candidate


def _normalize_event(raw: Any, *, default_source: str = "") -> Optional[Dict[str, Any]]:
    if not isinstance(raw, Mapping):
        return None
    code = _norm_code(raw.get("code") or raw.get("symbol") or raw.get("stock_code"))
    ex_date = _iso_date(
        raw.get("ex_date") or raw.get("ex_dividend_date") or raw.get("effective_date")
    )
    if not code or not ex_date:
        return None
    action_type = str(
        raw.get("action_type") or raw.get("type") or "ex_rights"
    ).strip().lower() or "ex_rights"
    note = raw.get("note")
    return {
        "code": code,
        "ex_date": ex_date,
        "action_type": action_type,
        "cash_dividend_per_share": _num(raw.get("cash_dividend_per_share")),
        "split_ratio": _num(raw.get("split_ratio")),
        "source": str(raw.get("source") or default_source or ""),
        "note": str(note) if note not in (None, "") else None,
    }


def _event_key(event: Mapping[str, Any]) -> Tuple[str, str, str]:
    return (
        str(event.get("code") or ""),
        str(event.get("ex_date") or ""),
        str(event.get("action_type") or ""),
    )


def _empty_calendar() -> Dict[str, Any]:
    return {"updated_at": None, "events": [], "index": {}}


def _build_calendar(payload: Any) -> Dict[str, Any]:
    if isinstance(payload, list):
        raw_events: Iterable[Any] = payload
        updated_at = None
    elif isinstance(payload, Mapping):
        raw_events = payload.get("events") or []
        updated_at = payload.get("updated_at")
    else:
        return _empty_calendar()
    events: List[Dict[str, Any]] = []
    seen = set()
    for raw in raw_events:
        event = _normalize_event(raw)
        if event is None:
            continue
        key = _event_key(event)
        if key in seen:
            continue
        seen.add(key)
        events.append(event)
    events.sort(key=lambda item: (item["ex_date"], item["code"], item["action_type"]))
    index: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for event in events:
        index.setdefault((event["code"], event["ex_date"]), []).append(event)
    return {
        "updated_at": str(updated_at) if updated_at else None,
        "events": events,
        "index": index,
    }


def _read_payload(path: Path) -> Any:
    if not path.is_file():
        return None
    try:
        with path.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except Exception:  # noqa: BLE001 - 损坏文件按空日历处理
        return None


def load_calendar(
    path: Optional[Any] = None,
    *,
    force: bool = False,
) -> Dict[str, Any]:
    """加载日历（按文件 mtime / 大小缓存；缺文件或损坏返回空日历）。"""
    target = calendar_path(path)
    try:
        stat = target.stat()
        file_key = (str(target), stat.st_mtime_ns, stat.st_size)
    except OSError:
        file_key = (str(target), None, None)
    with _CACHE_LOCK:
        if not force and _CACHE["key"] == file_key and _CACHE["calendar"] is not None:
            return _CACHE["calendar"]
    calendar = _build_calendar(_read_payload(target) if file_key[1] is not None else None)
    with _CACHE_LOCK:
        _CACHE["key"] = file_key
        _CACHE["calendar"] = calendar
    return calendar


def lookup_ex_rights(
    code: Any,
    trade_date: Any,
    *,
    path: Optional[Any] = None,
) -> Optional[Dict[str, Any]]:
    """查询某代码在某交易日是否有除权事件；命中返回主事件（附带同日全部 ``events``）。

    只做精确日期匹配（不做前后偏移）：除权参考价只在除权日当天生效。
    """
    normalized_code = _norm_code(code)
    iso_date = _iso_date(trade_date)
    if not normalized_code or not iso_date:
        return None
    calendar = load_calendar(path)
    matches = calendar["index"].get((normalized_code, iso_date)) or []
    if not matches:
        return None
    ranked = sorted(
        matches,
        key=lambda item: (
            _ACTION_PRIORITY.index(item["action_type"])
            if item["action_type"] in _ACTION_PRIORITY else len(_ACTION_PRIORITY),
            item["action_type"],
        ),
    )
    primary = dict(ranked[0])
    primary["events"] = [dict(item) for item in ranked]
    return primary


def is_ex_rights_day(
    code: Any,
    trade_date: Any,
    *,
    path: Optional[Any] = None,
) -> bool:
    """该代码在该交易日是否落在公司行为日历的除权事件上。"""
    return lookup_ex_rights(code, trade_date, path=path) is not None


def list_events(
    code: Optional[Any] = None,
    *,
    start: Optional[Any] = None,
    end: Optional[Any] = None,
    path: Optional[Any] = None,
) -> List[Dict[str, Any]]:
    """按代码与日期区间筛选事件（闭区间，任一条件为空则不限）。"""
    normalized_code = _norm_code(code) if code is not None else ""
    start_date = _iso_date(start) if start is not None else None
    end_date = _iso_date(end) if end is not None else None
    out: List[Dict[str, Any]] = []
    for event in load_calendar(path)["events"]:
        if normalized_code and event["code"] != normalized_code:
            continue
        if start_date and event["ex_date"] < start_date:
            continue
        if end_date and event["ex_date"] > end_date:
            continue
        out.append(dict(event))
    return out


def events_from_dividend_events(
    code: Any,
    events: Iterable[Any],
    *,
    source: str = "fundamental_dividend",
) -> List[Dict[str, Any]]:
    """把分红明细行转成日历事件。

    只接收带明确 ``ex_dividend_date`` 的行；缺除权除息日的行（仅有公告日或
    股权登记日）不臆造除权日，直接跳过。调用方传入的原始明细若含未来事件，
    这里会一并保留，供 ``upsert_events`` 写入未来除权日。
    """
    out: List[Dict[str, Any]] = []
    for raw in events or []:
        if not isinstance(raw, Mapping):
            continue
        ex_date = _iso_date(raw.get("ex_dividend_date") or raw.get("ex_date"))
        if not ex_date:
            continue
        event = _normalize_event(
            {
                "code": code,
                "ex_date": ex_date,
                "action_type": raw.get("action_type") or "cash_dividend",
                "cash_dividend_per_share": raw.get("cash_dividend_per_share"),
                "split_ratio": raw.get("split_ratio"),
                "source": raw.get("source") or source,
                "note": raw.get("note"),
            },
            default_source=source,
        )
        if event is not None:
            out.append(event)
    return out


def _write_payload(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path = path.with_name(f"{path.name}.tmp.{os.getpid()}")
    with temp_path.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.replace(temp_path, path)


def upsert_events(
    events: Iterable[Any],
    *,
    path: Optional[Any] = None,
    updated_at: Optional[Any] = None,
    source: str = "",
) -> Dict[str, Any]:
    """合并写入除权事件（以 ``(code, ex_date, action_type)`` 为唯一键）。

    同一键再次写入时用新事件的非空字段覆盖旧字段，便于人工纠正来源或金额；
    返回 ``added`` / ``updated`` / ``skipped`` / ``total`` 与写入路径。
    """
    target = calendar_path(path)
    with _WRITE_LOCK:
        existing = _build_calendar(_read_payload(target))
        merged: Dict[Tuple[str, str, str], Dict[str, Any]] = {
            _event_key(item): dict(item) for item in existing["events"]
        }
        added = updated = skipped = 0
        for raw in events or []:
            event = _normalize_event(raw, default_source=source)
            if event is None:
                skipped += 1
                continue
            key = _event_key(event)
            previous = merged.get(key)
            if previous is None:
                merged[key] = event
                added += 1
                continue
            combined = dict(previous)
            combined.update({k: v for k, v in event.items() if v is not None})
            if combined.get("source") in (None, "") and previous.get("source"):
                combined["source"] = previous["source"]
            merged[key] = combined
            updated += 1
        ordered = sorted(
            merged.values(),
            key=lambda item: (item["ex_date"], item["code"], item["action_type"]),
        )
        stamp = (
            updated_at.isoformat() if isinstance(updated_at, (datetime, date))
            else (str(updated_at) if updated_at else datetime.now().isoformat(timespec="seconds"))
        )
        payload = {
            "version": CALENDAR_VERSION,
            "updated_at": stamp,
            "events": ordered,
        }
        _write_payload(target, payload)
        with _CACHE_LOCK:
            _CACHE["key"] = None
            _CACHE["calendar"] = None
    return {
        "path": str(target),
        "added": added,
        "updated": updated,
        "skipped": skipped,
        "total": len(ordered),
    }
