# -*- coding: utf-8 -*-
"""盘中「动态四价」留痕台账：让**盘中那组数**第一次变得可评估。

为什么要它（2026-10-16 用户要求"优先做"）
    固定四价（收盘后生成）早就有台账，能算出 MAPE / 偏置 / 包住率；而卡片上半部分
    每天刷新的「动态四价 + 预估收盘」**从来没落库**——于是它的精度只能靠印象，任何
    调参都变成开环（本仓库在同一类错误上栽过两次）。本模块只做三件事：
      ① **按检查点留痕**：把同一交易日、同一标的的动态四价按 30 分钟检查点各留一行
         （`UNIQUE(trade_date, code, checkpoint)` → 幂等，重复调用不会写第二行）；
      ② **收盘后回填实际**：写入当日真实开/高/低/收，供事后算误差；
      ③ **汇总**：按检查点算 close MAPE / 偏置、high·low 包住率——这就是"动态档精度"的度量。

口径
    · 每行记录**当时可见的信息**：`last / vwap / progress / prev_close` 与
      动态四价、预估收盘、振幅与来源、方法；事后回填 `actual_*` 与 `dev_*`。
    · 检查点是固定的 30 分钟槽（09:30 起，午休 11:30-13:00 归到 11:30 槽），
      所以"同一天同一槽"永远只有一行——**幂等**，不需要额外的去重逻辑。

环境变量
    ``INTRADAY_FOURPRICE_LEDGER``       开关（默认 1；设 0 完全不写）
    ``INTRADAY_FOURPRICE_LEDGER_PATH``  库路径（默认 data/intraday_four_price_ledger.db）
    ``INTRADAY_FOURPRICE_LEDGER_DAYS``  保留天数（默认 180）
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS intraday_four_price (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    trade_date    TEXT NOT NULL,
    checkpoint    TEXT NOT NULL,
    stock_code    TEXT NOT NULL,
    recorded_at   TEXT NOT NULL,
    session       TEXT,
    progress      REAL,
    last          REAL,
    vwap          REAL,
    prev_close    REAL,
    change_pct    REAL,
    dyn_open      REAL,
    dyn_high      REAL,
    dyn_low       REAL,
    dyn_close     REAL,
    remaining_extent REAL,
    amplitude     REAL,
    amplitude_source TEXT,
    method        TEXT,
    actual_open   REAL,
    actual_high   REAL,
    actual_low    REAL,
    actual_close  REAL,
    verified_at   TEXT,
    UNIQUE(trade_date, checkpoint, stock_code)
);
CREATE INDEX IF NOT EXISTS idx_ifp_code ON intraday_four_price(stock_code, trade_date);
"""

_schema_ready_paths: set = set()
_schema_lock = threading.Lock()
_SESSION_SEGMENTS = ((9 * 60 + 30, 11 * 60 + 30), (13 * 60, 15 * 60))


def is_enabled() -> bool:
    raw = os.getenv("INTRADAY_FOURPRICE_LEDGER")
    if raw is None or str(raw).strip() == "":
        return True
    return str(raw).strip().lower() not in ("0", "false", "no", "off")


def _ledger_path() -> Path:
    override = os.getenv("INTRADAY_FOURPRICE_LEDGER_PATH")
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[2] / "data" / "intraday_four_price_ledger.db"


def _connect() -> sqlite3.Connection:
    path = _ledger_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=10)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
    except sqlite3.Error:  # noqa: BLE001
        pass
    key = str(path)
    if key not in _schema_ready_paths:      # 建表只在每个库文件上跑一次（沿用 2026-10-14 的教训）
        with _schema_lock:
            if key not in _schema_ready_paths:
                conn.executescript(_SCHEMA)
                _schema_ready_paths.add(key)
    return conn


def checkpoint_for(now: Optional[datetime] = None) -> str:
    """把时间落到 30 分钟检查点槽（HHMM，槽起点）：09:30-10:00 → ``0930`` … 14:30-15:00 → ``1430``。

    午休（11:30-13:00）全部归到 ``1130``——那段时间行情不动，多留几行没有信息量。
    """
    ref = now or datetime.now()
    minutes = ref.hour * 60 + ref.minute
    if minutes < _SESSION_SEGMENTS[0][0]:
        return "0930"                       # 盘前也算开盘前那一槽，盘前只有竞价价可留
    if minutes >= _SESSION_SEGMENTS[-1][1]:
        return "1430"                       # 收盘后归到最后一槽（收盘价就是当日终值）
    for start, end in _SESSION_SEGMENTS:
        if start <= minutes < end:
            slot = start + ((minutes - start) // 30) * 30
            return "%02d%02d" % (slot // 60, slot % 60)
    return "1130"                           # 午休


def record_snapshot(
    *,
    stock_code: str,
    trade_date: Optional[str],
    dynamic: Dict[str, Any],
    dynamic_forecast: Optional[Dict[str, Any]] = None,
    now: Optional[datetime] = None,
) -> bool:
    """留一行（幂等）。写失败只记日志、返回 False——**绝不能影响行情展示**。"""
    if not is_enabled():
        return False
    code = str(stock_code or "").strip().upper()
    date_text = str(trade_date or "").strip()[:10]
    if not code or not date_text:
        return False
    forecast = dynamic_forecast or {}
    stamp = now or datetime.now()

    def _f(value: Any) -> Optional[float]:
        try:
            return float(value) if value is not None else None
        except (TypeError, ValueError):
            return None

    try:
        conn = _connect()
        try:
            conn.execute(
                "INSERT OR IGNORE INTO intraday_four_price ("
                " trade_date, checkpoint, stock_code, recorded_at, session, progress, last, vwap,"
                " prev_close, change_pct, dyn_open, dyn_high, dyn_low, dyn_close, remaining_extent,"
                " amplitude, amplitude_source, method) VALUES ("
                " ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    date_text, checkpoint_for(stamp), code,
                    stamp.isoformat(timespec="seconds"),
                    str(dynamic.get("session") or ""),
                    _f(dynamic.get("session_progress")), _f(dynamic.get("last")),
                    _f(dynamic.get("vwap")), _f(dynamic.get("prev_close")),
                    _f(dynamic.get("change_pct")),
                    _f(forecast.get("open")), _f(forecast.get("high")),
                    _f(forecast.get("low")), _f(forecast.get("close")),
                    _f(forecast.get("remaining_extent")), _f(forecast.get("amplitude")),
                    str(forecast.get("amplitude_source") or ""), str(forecast.get("method") or ""),
                ),
            )
            conn.commit()
        finally:
            conn.close()
        return True
    except Exception as exc:  # noqa: BLE001 - 留痕失败不影响行情
        logger.warning("[intraday-ledger] 写入失败 %s: %s", code, exc)
        return False


def verify_day(trade_date: str) -> int:
    """回填某交易日的真实四价（从固定四价台账取，那里已有 actual_*）。返回更新行数。"""
    date_text = str(trade_date or "").strip()[:10]
    if not date_text or not is_enabled():
        return 0
    try:
        from src.services.kronos import next_day_ledger as ndl

        conn = _connect()
        try:
            source = ndl._connect() if hasattr(ndl, "_connect") else None
            if source is None:
                return 0
            try:
                rows = source.execute(
                    "SELECT stock_code, actual_open, actual_high, actual_low, actual_close"
                    " FROM next_day_forecasts WHERE target_date = ? AND actual_close IS NOT NULL",
                    (date_text,),
                ).fetchall()
            finally:
                source.close()
            stamp = datetime.now().isoformat(timespec="seconds")
            updated = 0
            for code, ao, ah, al, ac in rows:
                cur = conn.execute(
                    "UPDATE intraday_four_price SET actual_open=?, actual_high=?, actual_low=?,"
                    " actual_close=?, verified_at=? WHERE trade_date=? AND stock_code=?",
                    (ao, ah, al, ac, stamp, date_text, str(code).upper()),
                )
                updated += int(cur.rowcount or 0)
            conn.commit()
            return updated
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[intraday-ledger] 回填失败 %s: %s", date_text, exc)
        return 0


def _mean(values: List[float]) -> Optional[float]:
    return sum(values) / len(values) if values else None


def summary(trade_date: Optional[str] = None) -> Dict[str, Any]:
    """按检查点汇总误差：close MAPE / 偏置、high·low 包住率（这就是动态档精度）。"""
    try:
        conn = _connect()
        try:
            sql = ("SELECT checkpoint, dyn_close, dyn_high, dyn_low, actual_close, actual_high,"
                   " actual_low FROM intraday_four_price WHERE actual_close IS NOT NULL")
            params: tuple = ()
            if trade_date:
                sql += " AND trade_date = ?"
                params = (str(trade_date)[:10],)
            rows = conn.execute(sql, params).fetchall()
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc), "samples": 0}

    by_ck: Dict[str, List[tuple]] = {}
    for row in rows:
        by_ck.setdefault(str(row[0]), []).append(tuple(row))
    out: Dict[str, Any] = {"samples": len(rows), "by_checkpoint": {}}
    for ck in sorted(by_ck):
        items = by_ck[ck]
        devs = [((c - a) / a * 100.0) for _ck, c, _h, _l, a, _ah, _al in items if c and a]
        hit_h = sum(1 for _ck, _c, h, _l, _a, ah, _al in items if h and ah and float(h) >= float(ah))
        hit_l = sum(1 for _ck, _c, _h, low, _a, _ah, al in items if low and al and float(low) <= float(al))
        n_h = sum(1 for _ck, _c, h, _l, _a, ah, _al in items if h and ah)
        n_l = sum(1 for _ck, _c, _h, low, _a, _ah, al in items if low and al)
        out["by_checkpoint"][ck] = {
            "n": len(items),
            "close_mape_pct": round(_mean([abs(d) for d in devs]), 3) if devs else None,
            "close_bias_pct": round(_mean(devs), 3) if devs else None,
            "cover_high_pct": round(hit_h / n_h * 100.0, 1) if n_h else None,
            "cover_low_pct": round(hit_l / n_l * 100.0, 1) if n_l else None,
        }
    return out


def purge(days: Optional[int] = None) -> int:
    """按保留天数清理。返回删除行数。"""
    keep = days if days is not None else int(os.getenv("INTRADAY_FOURPRICE_LEDGER_DAYS", "180") or 180)
    cutoff = (datetime.now() - timedelta(days=max(7, keep))).date().isoformat()
    try:
        conn = _connect()
        try:
            cur = conn.execute("DELETE FROM intraday_four_price WHERE trade_date < ?", (cutoff,))
            conn.commit()
            return int(cur.rowcount or 0)
        finally:
            conn.close()
    except Exception:  # noqa: BLE001
        return 0


def start_verify_scheduler(*, tick_seconds: int = 1800, stop_event: Optional[threading.Event] = None
                           ) -> Optional[threading.Thread]:
    """盘后自动「回填实际 + 汇总」：收盘后把当日留痕补上真实四价，并记一份逐检查点精度。

    为什么要有它：留痕本身只是原料，**回填+汇总**才是可读的结论。若靠人工想起来再跑，
    下一个交易日一忙就会断档（本仓库在"留痕不闭环"上吃过亏）。这里每 30 分钟看一次，
    收盘后（>=15:05）对当日验证一次；周末/节假日跑也不会有行可更（幂等、无声）。
    """
    if not is_enabled() or tick_seconds <= 0:
        return None
    stop = stop_event or threading.Event()

    def _loop() -> None:
        last_done = ""
        while not stop.is_set():
            try:
                now = datetime.now()
                day = now.date().isoformat()
                if now.hour * 60 + now.minute >= 15 * 60 + 5 and last_done != day:
                    updated = verify_day(day)
                    if updated:
                        logger.info("[intraday-ledger] %s 已回填 %d 行；精度汇总=%s",
                                    day, updated, summary(day).get("by_checkpoint"))
                        last_done = day
                purge()
            except Exception as exc:  # noqa: BLE001 - 后台循环必须活着
                logger.warning("[intraday-ledger] 盘后回填异常: %s", exc)
            stop.wait(tick_seconds)

    thread = threading.Thread(target=_loop, name="intraday-fourprice-verify", daemon=True)
    thread.start()
    logger.info("[intraday-ledger] 盘后自动回填已启动（每 %ds 检查一次）", tick_seconds)
    return thread
