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
import math
import os
import sqlite3
import threading
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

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
    -- 实时动态迭代（v2）：因子预测效果与链路监控留痕
    factor_extent_scale  REAL,   -- 因子给出的剩余波动缩放
    factor_close_drift_pct REAL, -- 因子给出的收盘漂移（%）
    pipeline_latency_ms  REAL,   -- 全链路计算耗时（用于 p99 延迟验收）
    signal_action        TEXT,   -- 风控后输出的信号动作
    risk_blocked         TEXT,   -- 被哪些风控项拦截（逗号分隔）
    UNIQUE(trade_date, checkpoint, stock_code)
);
CREATE INDEX IF NOT EXISTS idx_ifp_code ON intraday_four_price(stock_code, trade_date);
"""

#: 老库缺列时幂等补齐（历史库不迁移数据，只扩展结构）
_EXTRA_COLUMNS = {
    "factor_extent_scale": "REAL",
    "factor_close_drift_pct": "REAL", "pipeline_latency_ms": "REAL",
    "signal_action": "TEXT", "risk_blocked": "TEXT",
}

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
                existing = {row[1] for row in conn.execute(
                    "PRAGMA table_info(intraday_four_price)").fetchall()}
                for column, decl in _EXTRA_COLUMNS.items():
                    if column not in existing:
                        conn.execute(
                            "ALTER TABLE intraday_four_price ADD COLUMN %s %s" % (column, decl))
                conn.commit()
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


def complete_forecast(
    forecast: Mapping[str, Any], dynamic: Mapping[str, Any],
) -> tuple[Optional[Dict[str, Any]], Optional[str]]:
    """四价完整性护栏：杜绝「上游无最新价 → 写入半成品留痕」的数据丢失。

    历史 v1 留痕里有 11 行 ``last=None`` 且 dyn_high/low/close 全 NULL，
    ``stability()`` 据此报出 0.4444% 数据丢失 —— 根因是上游行情缺最新价时
    退化分支没有合法锚点，却仍然落库。

    处理优先级：
      1. 四价齐全 → 原样返回（**不改变既有行为**）；
      2. 有可见锚点（last / dyn_open / prev_close）→ 用锚点 ± 振幅/2 兜底，
         ``method`` 追加 ``no_quote_fallback`` 明确标注降级，不伪造精度；
      3. 完全无锚点 → 返回 ``(None, "no_quote_no_anchor")``，调用方跳过写入
         （上游本就没有行情，不该产生一条污染精度分母的半成品行）。

    全部输入均为**预测当时可见**的量，不使用实际 OHLC，不存在未来函数。
    """
    out = dict(forecast or {})

    def _n(value: Any) -> Optional[float]:
        try:
            v = float(value) if value is not None else None
        except (TypeError, ValueError):
            return None
        return v if (v is not None and math.isfinite(v)) else None

    if all(_n(out.get(k)) is not None for k in ("high", "low", "close")):
        return out, None
    anchor = _n(dynamic.get("last")) or _n(out.get("open")) or _n(dynamic.get("prev_close"))
    if anchor is None or anchor <= 0:
        return None, "no_quote_no_anchor"
    half = max(0.0, _n(out.get("amplitude")) or 0.0) / 2.0
    if _n(out.get("high")) is None:
        out["high"] = round(anchor + half, 4)
    if _n(out.get("low")) is None:
        out["low"] = round(max(0.0001, anchor - half), 4)
    if _n(out.get("close")) is None:
        out["close"] = round(anchor, 4)
    tag = "no_quote_fallback"
    method = str(out.get("method") or "")
    out["method"] = (method + "|" + tag) if method and tag not in method else (method or tag)
    return out, tag


def record_snapshot(
    *,
    stock_code: str,
    trade_date: Optional[str],
    dynamic: Dict[str, Any],
    dynamic_forecast: Optional[Dict[str, Any]] = None,
    now: Optional[datetime] = None,
    realtime: Optional[Dict[str, Any]] = None,
) -> bool:
    """留一行（幂等）。写失败只记日志、返回 False——**绝不能影响行情展示**。

    ``realtime`` 为可选的全链路结果：把因子调整量、链路延迟、风控后信号一并留痕，
    供 ``accuracy()`` / ``stability()`` / ``iterative_calibration()`` 做持续校验与迭代。
    """
    if not is_enabled():
        return False
    code = str(stock_code or "").strip().upper()
    date_text = str(trade_date or "").strip()[:10]
    if not code or not date_text:
        return False
    forecast, fallback = complete_forecast(dynamic_forecast or {}, dynamic)
    if forecast is None:
        # 上游完全无行情：不写半成品行（避免污染精度分母 / 误报数据丢失）
        logger.warning("[intraday-ledger] 跳过无行情半成品留痕 %s %s: %s",
                       code, date_text, fallback)
        return False
    rt = realtime or {}
    adjustment = rt.get("adjustment") or {}
    signal = rt.get("signal") or {}
    risk = rt.get("risk") or {}
    blocked = ",".join(str(x) for x in (risk.get("blocked_by") or []))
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
                " amplitude, amplitude_source, method, factor_extent_scale, factor_close_drift_pct,"
                " pipeline_latency_ms, signal_action, risk_blocked) VALUES ("
                " ?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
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
                    _f(adjustment.get("extent_scale")), _f(adjustment.get("close_drift_pct")),
                    _f(rt.get("latency_ms")), str(signal.get("action") or ""),
                    blocked,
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


def _price_apes(items: List[tuple], pred_i: int, actual_i: int) -> List[float]:
    """逐价位绝对百分误差（模块级，避免在循环里定义闭包捕获 loop 变量）。"""
    return [abs(r[pred_i] - r[actual_i]) / r[actual_i] * 100.0
            for r in items if r[pred_i] and r[actual_i]]


def summary(trade_date: Optional[str] = None) -> Dict[str, Any]:
    """按检查点汇总误差（动态档精度）。

    原有四指标（close MAPE / 偏置、high·low 包住率）保持**字段名与口径不变**；
    迭代版追加逐价位 MAPE、链路延迟与交易日数，供 ``accuracy()`` / 监控页消费。
    """
    try:
        conn = _connect()
        try:
            sql = ("SELECT checkpoint, dyn_open, dyn_close, dyn_high, dyn_low, actual_open,"
                   " actual_close, actual_high, actual_low, pipeline_latency_ms, trade_date"
                   " FROM intraday_four_price WHERE actual_close IS NOT NULL")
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
    days: set = set()
    for row in rows:
        by_ck.setdefault(str(row[0]), []).append(tuple(row))
        if row[10]:
            days.add(str(row[10])[:10])
    out: Dict[str, Any] = {"samples": len(rows), "by_checkpoint": {},
                          "trading_days": len(days)}
    for ck in sorted(by_ck):
        items = by_ck[ck]
        devs = [((r[2] - r[6]) / r[6] * 100.0) for r in items if r[2] and r[6]]
        hit_h = sum(1 for r in items if r[3] and r[7] and float(r[3]) >= float(r[7]))
        hit_l = sum(1 for r in items if r[4] and r[8] and float(r[4]) <= float(r[8]))
        n_h = sum(1 for r in items if r[3] and r[7])
        n_l = sum(1 for r in items if r[4] and r[8])
        latencies = [float(r[9]) for r in items if r[9] is not None]
        out["by_checkpoint"][ck] = {
            "n": len(items),
            "close_mape_pct": round(_mean([abs(d) for d in devs]), 3) if devs else None,
            "close_bias_pct": round(_mean(devs), 3) if devs else None,
            "cover_high_pct": round(hit_h / n_h * 100.0, 1) if n_h else None,
            "cover_low_pct": round(hit_l / n_l * 100.0, 1) if n_l else None,
            # 迭代版新增（不改变上方既有指标）
            "open_mape_pct": round(_mean(_price_apes(items, 1, 5)), 3) if _price_apes(items, 1, 5) else None,
            "high_mape_pct": round(_mean(_price_apes(items, 3, 7)), 3) if _price_apes(items, 3, 7) else None,
            "low_mape_pct": round(_mean(_price_apes(items, 4, 8)), 3) if _price_apes(items, 4, 8) else None,
            "avg_pipeline_latency_ms": round(_mean(latencies), 3) if latencies else None,
        }
    return out


def verified_rows(trade_date: Optional[str] = None) -> List[Dict[str, Any]]:
    """取已回填真实四价的留痕行（供精度校验 / 权重迭代复用）。"""
    try:
        conn = _connect()
        try:
            sql = ("SELECT trade_date, checkpoint, stock_code, dyn_open, dyn_high, dyn_low,"
                   " dyn_close, actual_open, actual_high, actual_low, actual_close,"
                   " prev_close, last, pipeline_latency_ms, factor_extent_scale,"
                   " factor_close_drift_pct, signal_action, risk_blocked, method,"
                   " remaining_extent FROM intraday_four_price WHERE actual_close IS NOT NULL")
            params: tuple = ()
            if trade_date:
                sql += " AND trade_date = ?"
                params = (str(trade_date)[:10],)
            cur = conn.execute(sql, params)
            names = [d[0] for d in cur.description]
            return [dict(zip(names, row, strict=False)) for row in cur.fetchall()]
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[intraday-ledger] 读取留痕失败: %s", exc)
        return []


def accuracy(trade_date: Optional[str] = None) -> Dict[str, Any]:
    """实盘精度汇总（持续对比预测值与实际 OHLC 的偏差）。

    输出形状与 ``intraday_accuracy_monitor.aggregate`` 一致，可直接作为
    ``monitor_status(live_aggregate=...)`` 的输入；``standards_met`` 由完整门槛判定。
    """
    from src.services.intraday_accuracy_monitor import aggregate, evaluate_prediction

    rows = verified_rows(trade_date)
    if not rows:
        return {"samples": 0, "standards_met": False, "reason": "暂无已回填留痕"}
    evaluated = []
    for row in rows:
        predicted = {"open": row["dyn_open"], "high": row["dyn_high"],
                     "low": row["dyn_low"], "close": row["dyn_close"]}
        actual = {"open": row["actual_open"], "high": row["actual_high"],
                  "low": row["actual_low"], "close": row["actual_close"],
                  "prev_close": row["prev_close"]}
        evaluated.append(evaluate_prediction(predicted, actual, prev_close=row["prev_close"]))
    out = aggregate(evaluated)
    out["source"] = "intraday_four_price_ledger"
    out["trading_days"] = len({str(r["trade_date"])[:10] for r in rows if r["trade_date"]})
    return out


def stability(trade_date: Optional[str] = None) -> Dict[str, Any]:
    """实盘运行稳定性：链路延迟分位、数据丢失率、计算异常率（v2 行口径）。"""
    from src.services.intraday_accuracy_monitor import _percentile

    try:
        conn = _connect()
        try:
            sql = ("SELECT dyn_high, dyn_low, dyn_close, pipeline_latency_ms, signal_action,"
                   " method, factor_extent_scale, last FROM intraday_four_price")
            params: tuple = ()
            if trade_date:
                sql += " WHERE trade_date = ?"
                params = (str(trade_date)[:10],)
            rows = conn.execute(sql, params).fetchall()
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc), "rows": 0}
    total = len(rows)
    v2 = [r for r in rows if r[3] is not None]
    latencies = [float(r[3]) for r in v2]
    missing = sum(1 for r in rows if None in (r[0], r[1], r[2]))
    missing_v2 = sum(1 for r in v2 if None in (r[0], r[1], r[2]))
    # 计算异常：v2 行没有因子调整量或方法字段（说明链路中途降级）
    errors = sum(1 for r in v2 if r[6] is None or not r[5])
    # 区分「上游无行情」与「链路计算异常」：二者根因与处置完全不同，
    # 不能混成一个 data_loss_pct 去调参。
    upstream_missing = sum(1 for r in rows if r[7] is None)
    degraded = sum(1 for r in rows if "no_quote_fallback" in (r[5] or ""))
    p99 = _percentile(latencies, 0.99)
    return {
        "rows": total, "v2_rows": len(v2), "legacy_rows": total - len(v2),
        "latency_p50_ms": round(_percentile(latencies, 0.5), 3) if latencies else None,
        "latency_p95_ms": round(_percentile(latencies, 0.95), 3) if latencies else None,
        "latency_p99_ms": round(p99, 3) if p99 is not None else None,
        "latency_budget_ms": 1000.0,
        "latency_ok": (p99 <= 1000.0) if p99 is not None else None,
        "data_loss_pct": round(missing / total * 100, 4) if total else None,
        "v2_data_loss_pct": round(missing_v2 / len(v2) * 100, 4) if v2 else None,
        "compute_error_pct": round(errors / len(v2) * 100, 4) if v2 else None,
        "availability_pct": round((1 - missing / total) * 100, 4) if total else None,
        "upstream_missing_rows": upstream_missing,
        "upstream_missing_pct": round(upstream_missing / total * 100, 4) if total else None,
        "degraded_rows": degraded,
        "note": "data_loss_pct 含历史 v1 上游缺行情行；v2 行请用 v2_data_loss_pct，"
                "上游缺失用 upstream_missing_pct 单独观测",
    }


def iterative_calibration(
    current: Optional[Dict[str, float]] = None, trade_date: Optional[str] = None,
) -> Dict[str, Any]:
    """基于实盘留痕**单步有界**迭代因子参数/权重（闭环到配置层）。"""
    from src.services.intraday_accuracy_monitor import calibrate, evaluate_prediction

    rows = verified_rows(trade_date)
    if not rows:
        return {"applied": False, "reason": "暂无已回填留痕"}
    evaluated = [evaluate_prediction(
        {"open": r["dyn_open"], "high": r["dyn_high"], "low": r["dyn_low"],
         "close": r["dyn_close"]},
        {"open": r["actual_open"], "high": r["actual_high"], "low": r["actual_low"],
         "close": r["actual_close"]},
        prev_close=r["prev_close"]) for r in rows]
    return calibrate(evaluated, current=current)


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
