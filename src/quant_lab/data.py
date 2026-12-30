# -*- coding: utf-8 -*-
"""本地 OHLCV 日线加载与归一（Quant Lab 的唯一取数入口）。

只接受本地文件（CSV / JSON），不联网、不读数据库，保证离线可复现：

- CSV：首行表头，支持 ``date/open/high/low/close/volume``，也兼容
  ``日期/开盘/最高/最低/收盘/成交量`` 等常见中文列名；
- JSON：``[{"date": "...", "open": ...}, ...]`` 或 ``{"bars": [...]}``。

归一规则（**不伪造行情**）：
- OHLC 任一缺失、非数值、收盘 <= 0 的行直接丢弃；
- 高/低与开收不自洽的行（high < max(open, close) 或 low > min(open, close)）丢弃；
- ``volume`` 缺失时填 0，量能维度据此退化为中性，而不是编造成交量。
"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import pandas as pd

#: 价量字段的别名（统一转小写/去空格后匹配）。
COLUMN_ALIASES: Dict[str, tuple] = {
    "date": ("date", "trade_date", "datetime", "time", "日期", "交易日", "时间"),
    "open": ("open", "o", "开盘", "开盘价"),
    "high": ("high", "h", "最高", "最高价"),
    "low": ("low", "l", "最低", "最低价"),
    "close": ("close", "c", "收盘", "收盘价"),
    "volume": ("volume", "vol", "v", "成交量", "成交额"),
}

REQUIRED_PRICE_COLUMNS = ("open", "high", "low", "close")


class BarsError(ValueError):
    """输入文件无法解析为有效日线。"""


def _canonical_name(name: Any) -> str:
    text = str(name or "").strip().lower().replace(" ", "")
    for canonical, aliases in COLUMN_ALIASES.items():
        if text in aliases:
            return canonical
    return text


def _read_json(path: Path) -> List[Dict[str, Any]]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise BarsError(f"JSON 读取失败: {exc}") from exc
    if isinstance(payload, dict):
        rows = payload.get("bars") or payload.get("data") or payload.get("rows")
    else:
        rows = payload
    if not isinstance(rows, list):
        raise BarsError("JSON 需为记录的数组，或包含 bars/data/rows 数组")
    return [row for row in rows if isinstance(row, dict)]


def frame_from_records(records: Iterable[Any]) -> pd.DataFrame:
    """把记录列表归一为标准化日线帧。"""
    rows: List[Dict[str, Any]] = []
    for record in records or []:
        if isinstance(record, dict):
            rows.append(record)
        elif hasattr(record, "_asdict"):
            rows.append(dict(record._asdict()))
    if not rows:
        raise BarsError("没有可用的日线记录")
    frame = pd.DataFrame(rows)
    frame = frame.rename(columns={column: _canonical_name(column) for column in frame.columns})
    return normalize_frame(frame)


def normalize_frame(frame: Optional[pd.DataFrame]) -> pd.DataFrame:
    """校验并归一 OHLCV 帧；返回列顺序固定、按日期升序、索引重置的新帧。"""
    if frame is None or frame.empty:
        raise BarsError("日线为空")
    frame = frame.rename(columns={column: _canonical_name(column) for column in frame.columns})
    missing = [column for column in REQUIRED_PRICE_COLUMNS if column not in frame.columns]
    if missing:
        raise BarsError(f"缺少必要列: {', '.join(missing)}")

    working = frame.copy()
    if "date" not in working.columns:
        working["date"] = ""
    if "volume" not in working.columns:
        working["volume"] = 0.0

    for column in ("open", "high", "low", "close", "volume"):
        working[column] = pd.to_numeric(working[column], errors="coerce")

    working = working.dropna(subset=list(REQUIRED_PRICE_COLUMNS))
    working["volume"] = working["volume"].fillna(0.0)
    working = working[
        (working["close"] > 0)
        & (working["open"] > 0)
        & (working["high"] >= working[["open", "close"]].max(axis=1) - 1e-9)
        & (working["low"] <= working[["open", "close"]].min(axis=1) + 1e-9)
        & (working["high"] >= working["low"] - 1e-9)
    ]
    if working.empty:
        raise BarsError("归一后没有有效日线（价格缺失或高低不自洽）")

    working["date"] = working["date"].astype(str).str.strip()
    parsed = pd.to_datetime(working["date"], errors="coerce")
    if parsed.notna().any():
        working["date"] = parsed.dt.strftime("%Y-%m-%d").fillna(working["date"])
        working = working.sort_values("date", kind="stable")

    columns = ["date", "open", "high", "low", "close", "volume"]
    return working.loc[:, columns].reset_index(drop=True)


def load_bars(path: str | Path) -> pd.DataFrame:
    """从 CSV / JSON 文件加载标准化日线。"""
    target = Path(path).expanduser()
    if not target.exists():
        raise BarsError(f"文件不存在: {target}")
    suffix = target.suffix.lower()
    if suffix == ".json":
        return frame_from_records(_read_json(target))
    try:
        raw = pd.read_csv(target, encoding="utf-8-sig")
    except UnicodeDecodeError:
        raw = pd.read_csv(target, encoding="gbk")
    except (OSError, ValueError) as exc:
        raise BarsError(f"CSV 读取失败: {exc}") from exc
    return normalize_frame(raw)


def resolve_bars_path(input_path: Optional[str], code: Optional[str], state_dir: Path) -> Path:
    """解析输入路径：显式 ``--input`` 优先，否则按 ``<state_dir>/bars/<code>.csv|json`` 查找。"""
    if input_path:
        return Path(input_path).expanduser()
    if not code:
        raise BarsError("需要 --input 或 --code 指定日线来源")
    for suffix in (".csv", ".json"):
        candidate = Path(state_dir) / "bars" / f"{code}{suffix}"
        if candidate.exists():
            return candidate
    raise BarsError(
        f"未找到 {code} 的本地日线，请先放置 {Path(state_dir) / 'bars' / (code + '.csv')}"
    )


def frame_to_records(frame: pd.DataFrame) -> List[Dict[str, float]]:
    """DataFrame → 纯 Python 记录（供纯计算模块使用，避免依赖 pandas 类型）。

    逐列 ``tolist()`` 后按行组装（替代 ``to_dict("records")`` 的逐行 Series 装箱）：
    语义保持一致——``date`` 转字符串，其余仅保留有限数值并转 float，NaN/Inf/非数列丢弃。
    """
    if frame is None or frame.empty:
        return []
    columns = list(frame.columns)
    date_values = frame["date"].astype(str).tolist() if "date" in columns else None
    numeric = {
        column: frame[column].to_numpy(dtype=float).tolist()
        for column in columns
        if column != "date" and pd.api.types.is_numeric_dtype(frame[column])
    }
    keys = list(numeric)
    finite = math.isfinite
    records: List[Dict[str, float]] = []
    for index in range(len(frame)):
        record: Dict[str, float] = {}
        if date_values is not None:
            record["date"] = date_values[index]
        for key in keys:
            value = numeric[key][index]
            if finite(value):
                record[key] = value
        records.append(record)
    return records
