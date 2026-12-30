# -*- coding: utf-8 -*-
"""开盘 25 分钟预测偏差校验与「二次推演」（Prediction Deviation Guard）。

背景
    「下一交易日固定四价」是收盘后生成、当日不再变化的。真实盘面一旦走出与预测
    完全相反的方向（例如前一交易日跌停、次日开盘继续跌停，而固定预测仍按反弹给
    出收盘价），继续用这组四价做交易决策就会把风险放大。本模块在**开盘 25 分钟
    后**用真实盘口做一次硬校验，并在偏差超阈值时用盘中新增信息重新推算当日剩余
    时段的四价，同时向交易模块发出「预测不准」提醒。

流程（与用户口径一一对应）
    ① 校验规则：固定预测 vs 实际开/高/低/现价，按字段算偏差；跌停/方向反向/
       超阈值均可触发。
    ② 时间窗口：交易日 09:55 起（开盘后 25 分钟），一次性校验；进程重启后
       在 09:55-14:50 之间补跑，避免漏检。
    ③ 偏差阈值：开/收/区间突破三档环境变量可调，超过即告警；两条以上或跌停
       方向错配升级为 critical。
    ④ 二次推演：只对触发告警的标的拉取分钟K + 量比 + 资金流，按「已实现振幅
       外推 + 量能热度修正 + 主力净流入偏移」重算当日剩余时段四价。
    ⑤ 输出：二次推演给出剩余检查点（至 15:00 收盘）的 OHLC，落库并通过
       通知通道推送；``active_alert_for`` 供盘中交易模块实时读取。
    ⑥ 范围：登录用户自动校验各自「T+0 实时监控矩阵」中的个股（定时任务遍历
       活跃平台用户并逐户隔离落库）；无用户上下文时退回全局盯盘池。

环境变量
    ``PREDICTION_DEVIATION_GUARD_ENABLED``     开关（默认 true）
    ``PREDICTION_DEVIATION_GUARD_CODES``       额外校验标的（逗号分隔）
    ``PREDICTION_DEVIATION_GUARD_MAX_CODES``   单轮最多校验数（默认 100）
    ``PREDICTION_DEVIATION_GUARD_OPEN_PCT``    开盘偏差阈值（默认 1.0）
    ``PREDICTION_DEVIATION_GUARD_CLOSE_PCT``   现价/预测收盘偏差阈值（默认 1.5）
    ``PREDICTION_DEVIATION_GUARD_RANGE_PCT``   高低点突破阈值（默认 0.0）
    ``PREDICTION_DEVIATION_GUARD_REVERSAL_PCT`` 方向反向判定（默认 0.8）
    ``PREDICTION_DEVIATION_GUARD_CRITICAL_MULT`` 严重级别倍数（默认 2.0）
    ``PREDICTION_DEVIATION_GUARD_DB``          库路径（默认 data/prediction_deviation_guard.db）

CLI::

    python -m src.services.prediction_deviation_guard --run
    python -m src.services.prediction_deviation_guard --alerts
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sqlite3
import threading
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.db.sqlite_connect import connect_sqlite
from src.utils.numbers import loose_float as _num

logger = logging.getLogger(__name__)

try:
    from zoneinfo import ZoneInfo

    _CN_TZ = ZoneInfo("Asia/Shanghai")
except Exception:  # noqa: BLE001 - 缺 tzdata 时退化为固定 +8
    _CN_TZ = timezone(timedelta(hours=8))

# 开盘后 25 分钟触发（09:55）
TRIGGER_MINUTES_AFTER_OPEN = 25
# 收盘前仍允许补跑（错过 09:55 的进程重启不丢当天校验）
LATEST_CATCHUP_MINUTE = 14 * 60 + 50
#: 固定每日任务与 60s 轮询共用，保证同一轮只有一个执行者（避免重复推送）
_RUN_LOCK = threading.Lock()
# 检查点（分钟数，均为收盘前时段）
REMAINING_CHECKPOINTS: Tuple[Tuple[int, str], ...] = (
    (10 * 60, "10:00"),
    (10 * 60 + 30, "10:30"),
    (11 * 60, "11:00"),
    (11 * 60 + 30, "11:30"),
    (13 * 60 + 30, "13:30"),
    (14 * 60, "14:00"),
    (14 * 60 + 30, "14:30"),
    (15 * 60, "15:00"),
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS deviation_alerts (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id         INTEGER NOT NULL DEFAULT 0,
    trade_date      TEXT NOT NULL,
    stock_code      TEXT NOT NULL,
    stock_name      TEXT,
    checked_at      TEXT NOT NULL,
    severity        TEXT NOT NULL,
    trigger_reasons TEXT,
    predicted_json  TEXT,
    actual_json     TEXT,
    deviations_json TEXT,
    context_json    TEXT,
    secondary_json  TEXT,
    notified        INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    UNIQUE(trade_date, stock_code, user_id)
);
CREATE INDEX IF NOT EXISTS idx_pdg_date ON deviation_alerts(trade_date, severity);
-- idx_pdg_user_date 由 _connect 在完成存量迁移后创建：老库还没有 user_id 列，
-- 在这里建索引会让 CREATE INDEX 在迁移前直接失败。
CREATE TABLE IF NOT EXISTS guard_meta (
    key         TEXT PRIMARY KEY,
    value       TEXT,
    updated_at  TEXT
);
"""

#: 存量库没有 user_id 列时重建表（SQLite 无法直接修改内联 UNIQUE 约束）
_ALERTS_TABLE_DDL = """
CREATE TABLE deviation_alerts (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id         INTEGER NOT NULL DEFAULT 0,
    trade_date      TEXT NOT NULL,
    stock_code      TEXT NOT NULL,
    stock_name      TEXT,
    checked_at      TEXT NOT NULL,
    severity        TEXT NOT NULL,
    trigger_reasons TEXT,
    predicted_json  TEXT,
    actual_json     TEXT,
    deviations_json TEXT,
    context_json    TEXT,
    secondary_json  TEXT,
    notified        INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT NOT NULL,
    UNIQUE(trade_date, stock_code, user_id)
)
"""

#: 后台调度单轮最多遍历的活跃用户数（防止异常账号数量把一轮校验拖长）
MAX_SCHEDULE_USERS = 200

_schema_ready_paths: set = set()
_schema_lock = threading.Lock()
#: 进程内告警缓存：{(user_id, code): alert}，供盘中交易模块毫秒级读取
_ACTIVE_ALERTS: Dict[Tuple[int, str], Dict[str, Any]] = {}
#: 「今日已查过且无告警」的代码 → (交易日, 查询时刻)；短 TTL 兜底跨进程场景
_NO_ALERT_CODES: Dict[Tuple[int, str], Tuple[str, float]] = {}
_NO_ALERT_TTL_SECONDS = 60.0
_active_lock = threading.Lock()
#: 进程内「今天跑过」标记（全局调度轮 + 无用户上下文场景）
_LAST_RUN_DATE: Optional[str] = None


# ----------------------------------------------------------------------
# 基础工具
# ----------------------------------------------------------------------
def _round(value: Optional[float], digits: int = 3) -> Optional[float]:
    return round(float(value), digits) if value is not None else None


def _cn_now() -> datetime:
    return datetime.now(_CN_TZ)


def _iso_day(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    try:
        return date.fromisoformat(str(value)[:10]).isoformat()
    except ValueError:
        return None


def is_enabled() -> bool:
    raw = os.getenv("PREDICTION_DEVIATION_GUARD_ENABLED")
    if raw is None or str(raw).strip() == "":
        return True
    return str(raw).strip().lower() not in ("0", "false", "no", "off")


def _db_path() -> Path:
    override = os.getenv("PREDICTION_DEVIATION_GUARD_DB")
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[2] / "data" / "prediction_deviation_guard.db"


def _migrate_alert_user_scope(conn: sqlite3.Connection) -> None:
    """存量告警表补齐 ``user_id``：SQLite 不能直接改内联 UNIQUE，只能重建。"""
    columns = {str(row[1]) for row in conn.execute("PRAGMA table_info(deviation_alerts)").fetchall()}
    if "user_id" in columns:
        return
    conn.executescript(
        "BEGIN;"
        "DROP TABLE IF EXISTS deviation_alerts_v1;"
        "ALTER TABLE deviation_alerts RENAME TO deviation_alerts_v1;"
        "DROP INDEX IF EXISTS idx_pdg_date;"
        "DROP INDEX IF EXISTS idx_pdg_user_date;"
        + _ALERTS_TABLE_DDL + ";"
        "INSERT INTO deviation_alerts ("
        "id, user_id, trade_date, stock_code, stock_name, checked_at, severity,"
        "trigger_reasons, predicted_json, actual_json, deviations_json, context_json,"
        "secondary_json, notified, created_at"
        ") SELECT "
        "id, 0, trade_date, stock_code, stock_name, checked_at, severity,"
        "trigger_reasons, predicted_json, actual_json, deviations_json, context_json,"
        "secondary_json, notified, created_at FROM deviation_alerts_v1;"
        "DROP TABLE deviation_alerts_v1;"
        "CREATE INDEX IF NOT EXISTS idx_pdg_date ON deviation_alerts(trade_date, severity);"
        "CREATE INDEX IF NOT EXISTS idx_pdg_user_date ON deviation_alerts(user_id, trade_date);"
        "COMMIT;"
    )
    logger.info("[DeviationGuard] 告警表已补 user_id 列并重建唯一约束")


def _connect() -> sqlite3.Connection:
    path = _db_path()
    conn = connect_sqlite(
        path,
        timeout=10,
        row_factory=True,
        ensure_parent=True,
        pragmas=("PRAGMA journal_mode=WAL",),
        ignore_pragma_errors=True,
    )
    key = str(path)
    if key not in _schema_ready_paths:
        with _schema_lock:
            if key not in _schema_ready_paths:
                conn.executescript(_SCHEMA)
                _migrate_alert_user_scope(conn)
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_pdg_user_date "
                    "ON deviation_alerts(user_id, trade_date)"
                )
                conn.commit()
                _schema_ready_paths.add(key)
    return conn


# ----------------------------------------------------------------------
# 用户作用域
# ----------------------------------------------------------------------
def _scope_user_id() -> Optional[int]:
    """当前执行上下文绑定的平台用户；无绑定（CLI/后台全局）返回 None。"""
    try:
        from src.stock_platform.user_context import get_user_data_user_id

        user_id = get_user_data_user_id()
        return int(user_id) if user_id is not None else None
    except Exception:  # noqa: BLE001 - 用户上下文不可用时退化为全局口径
        return None


def _meta_key(key: str) -> str:
    user_id = _scope_user_id()
    return key if user_id is None else "user:%d:%s" % (int(user_id), key)


def load_thresholds() -> Dict[str, float]:
    """读取偏差阈值（百分比口径）。"""
    return {
        "open_pct": float(os.getenv("PREDICTION_DEVIATION_GUARD_OPEN_PCT", "1.0") or 1.0),
        "close_pct": float(os.getenv("PREDICTION_DEVIATION_GUARD_CLOSE_PCT", "1.5") or 1.5),
        "range_pct": float(os.getenv("PREDICTION_DEVIATION_GUARD_RANGE_PCT", "0.0") or 0.0),
        "reversal_pct": float(os.getenv("PREDICTION_DEVIATION_GUARD_REVERSAL_PCT", "0.8") or 0.8),
        "critical_mult": float(os.getenv("PREDICTION_DEVIATION_GUARD_CRITICAL_MULT", "2.0") or 2.0),
    }


def _trigger_minute() -> int:
    """校验起点（分钟数）。``PREDICTION_DEVIATION_GUARD_TIME``（HH:MM）优先，
    兼容旧的 ``PREDICTION_DEVIATION_GUARD_TRIGGER_MINUTE``（开盘后分钟数）。"""
    raw = os.getenv("PREDICTION_DEVIATION_GUARD_TIME")
    if raw:
        try:
            hour, minute = (int(part) for part in raw.strip().split(":"))
        except (ValueError, TypeError):
            hour = minute = -1
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return hour * 60 + minute
        logger.warning("[DeviationGuard] PREDICTION_DEVIATION_GUARD_TIME=%r 非法，回落默认", raw)
    raw_offset = os.getenv("PREDICTION_DEVIATION_GUARD_TRIGGER_MINUTE")
    try:
        after_open = int(raw_offset) if raw_offset else TRIGGER_MINUTES_AFTER_OPEN
    except ValueError:
        after_open = TRIGGER_MINUTES_AFTER_OPEN
    return 9 * 60 + 30 + max(1, after_open)


def trigger_time_label() -> str:
    """校验起点（HH:MM），固定每日任务与面板展示共用同一口径。"""
    minute = _trigger_minute()
    return "%02d:%02d" % (minute // 60, minute % 60)


def in_trigger_window(now: Optional[datetime] = None) -> bool:
    """是否处于「开盘后 25 分钟 ~ 14:50」的可校验窗口（纯时间判断）。"""
    ref = now or _cn_now()
    minutes = ref.hour * 60 + ref.minute
    return _trigger_minute() <= minutes <= LATEST_CATCHUP_MINUTE


# ----------------------------------------------------------------------
# 偏差判定
# ----------------------------------------------------------------------
def _field_dev(actual: Optional[float], predicted: Optional[float]) -> Optional[float]:
    if actual is None or predicted is None or abs(predicted) < 1e-9:
        return None
    return round((float(actual) - float(predicted)) / float(predicted) * 100.0, 3)


def evaluate_deviation(
    prediction: Dict[str, Any],
    live: Dict[str, Any],
    *,
    thresholds: Optional[Dict[str, float]] = None,
    prior_limit_down_days: int = 0,
) -> Dict[str, Any]:
    """把固定预测与实时盘口做字段级对照，输出触发/严重级别/原因。

    Args:
        prediction: ``forecast_for_day`` 的行（open/high/low/close/prev_close）。
        live: 实时行情（price/open/high/low/prev_close/change_pct）。
        thresholds: 阈值覆盖（测试可注入）。
        prior_limit_down_days: 之前连续跌停的交易日数（来自台账实际值）。
    """
    th = thresholds or load_thresholds()
    pred = {
        "open": _num(prediction.get("open")),
        "high": _num(prediction.get("high")),
        "low": _num(prediction.get("low")),
        "close": _num(prediction.get("close")),
        "prev_close": _num(prediction.get("prev_close")),
    }
    actual = {
        "open": _num(live.get("open")),
        "high": _num(live.get("high")),
        "low": _num(live.get("low")),
        "price": _num(live.get("price")) or _num(live.get("close")),
        "prev_close": _num(live.get("prev_close")) or pred["prev_close"],
    }
    deviations = {
        "open": _field_dev(actual["open"], pred["open"]),
        "high": _field_dev(actual["high"], pred["high"]),
        "low": _field_dev(actual["low"], pred["low"]),
        "close": _field_dev(actual["price"], pred["close"]),
    }

    reasons: List[str] = []
    severity = "normal"

    def escalate(level: str, reason: str) -> None:
        nonlocal severity
        rank = {"normal": 0, "warn": 1, "critical": 2}
        if rank[level] > rank[severity]:
            severity = level
        reasons.append(reason)

    # ① 开盘偏差（09:30 后开盘价已是事实）
    if deviations["open"] is not None and abs(deviations["open"]) > th["open_pct"]:
        escalate("warn", "开盘价较预测开盘偏离 %.2f%%（阈值 %.2f%%）" % (
            deviations["open"], th["open_pct"]))

    # ② 现价 vs 预测收盘
    if deviations["close"] is not None and abs(deviations["close"]) > th["close_pct"]:
        escalate("warn", "现价较预测收盘偏离 %.2f%%（阈值 %.2f%%）" % (
            deviations["close"], th["close_pct"]))

    # ③ 区间突破
    if deviations["high"] is not None and deviations["high"] > th["range_pct"]:
        escalate("warn", "实际最高已高于预测高点 %.2f%%" % deviations["high"])
    if deviations["low"] is not None and deviations["low"] < -th["range_pct"]:
        escalate("warn", "实际最低已跌破预测低点 %.2f%%" % abs(deviations["low"]))

    # ④ 方向反向（预测涨、实际跌，或相反）
    direction_reversed = False
    prev_close = actual["prev_close"]
    if prev_close and pred["close"] is not None and actual["price"] is not None:
        pred_move = pred["close"] - prev_close
        act_move = actual["price"] - prev_close
        act_move_pct = abs(act_move) / prev_close * 100.0
        if pred_move * act_move < 0 and act_move_pct >= th["reversal_pct"]:
            direction_reversed = True
            escalate("warn", "方向反向：预测%s %.2f%%，实际%s %.2f%%" % (
                "上涨" if pred_move > 0 else "下跌", abs(pred_move) / prev_close * 100.0,
                "上涨" if act_move > 0 else "下跌", act_move_pct))

    # ⑤ 跌停错配（典型场景：前一日跌停后建仓，次日预测仍给反弹、实际再次跌停）
    limit_down_hit = False
    limit_down: Optional[float] = None
    try:
        from src.core.price_limit import limit_prices

        if prev_close:
            _, limit_down = limit_prices(
                str(prediction.get("stock_code") or live.get("stock_code") or ""),
                float(prev_close),
                as_of=live.get("trade_date") or prediction.get("target_date"),
                name=prediction.get("stock_name") or live.get("stock_name"),
            )
    except Exception:  # noqa: BLE001 - 涨跌停规则取不到就不做该判定
        limit_down = None
    if limit_down is not None:
        limit_down = float(limit_down)
        low_now = actual["low"]
        if (low_now is not None and low_now <= limit_down * 1.0001) or (
                actual["price"] is not None and actual["price"] <= limit_down * 1.0001):
            limit_down_hit = True
            if pred["close"] is not None and pred["close"] > limit_down * 1.01:
                escalate("critical", "实际已触及跌停 %.2f，但预测收盘 %.2f（高于跌停价 %.2f%%）" % (
                    limit_down, pred["close"], (pred["close"] / limit_down - 1) * 100.0))
            else:
                escalate("warn", "实际已触及跌停 %.2f，预测未考虑跌停情形" % limit_down)

    if prior_limit_down_days > 0:
        reasons.append("前 %d 个交易日已出现跌停，固定预测的锚点已失真" % prior_limit_down_days)
        if limit_down_hit and severity != "critical":
            severity = "critical"

    # ⑥ 严重级别：偏差达到阈值倍数 / 反向且幅度超过收盘阈值 / 低点+收盘双破
    severe_dev = max(
        [abs(v) for v in (deviations["open"], deviations["close"]) if v is not None] or [0.0])
    if severe_dev >= th["close_pct"] * th["critical_mult"]:
        escalate("critical", "最大偏差 %.2f%% ≥ 严重阈值 %.2f%%" % (
            severe_dev, th["close_pct"] * th["critical_mult"]))
    if direction_reversed and deviations["close"] is not None and abs(deviations["close"]) >= th["close_pct"]:
        escalate("critical", "方向反向且收盘偏差 %.2f%% ≥ %.2f%%" % (
            deviations["close"], th["close_pct"]))
    if (deviations["low"] is not None and deviations["low"] < -th["range_pct"]
            and deviations["close"] is not None and deviations["close"] < -th["close_pct"]):
        escalate("critical", "实际最低跌破预测低点且现价低于预测收盘，区间整体失效")

    return {
        "triggered": severity != "normal",
        "severity": severity,
        "reasons": reasons,
        "deviations": deviations,
        "predicted": pred,
        "actual": actual,
        "thresholds": th,
        "flags": {
            "limit_down_hit": limit_down_hit,
            "limit_down": _round(limit_down),
            "direction_reversed": direction_reversed,
            "prior_limit_down_days": int(prior_limit_down_days or 0),
        },
        "summary": "；".join(reasons) if reasons else "预测与实际基本一致",
    }


# ----------------------------------------------------------------------
# 二次推演
# ----------------------------------------------------------------------
def _progress_minutes(minutes: float) -> float:
    """把 HHMM 分钟数换算成连续竞价进度（09:30-11:30 + 13:00-15:00）。"""
    elapsed = 0.0
    for start, end in ((9 * 60 + 30, 11 * 60 + 30), (13 * 60, 15 * 60)):
        if minutes <= start:
            break
        elapsed += min(minutes, end) - start
    return min(1.0, max(0.0, elapsed / 240.0))


def _quote_vwap(live: Dict[str, Any]) -> Optional[float]:
    from src.services.next_day_live_monitor import _vwap_from_quote

    return _vwap_from_quote(
        _num(live.get("volume")), _num(live.get("amount")),
        _num(live.get("low")), _num(live.get("high")))


def _minute_vwap(df: Any) -> Optional[float]:
    """分钟K的成交量加权典型价（单位无关、口径稳定）。"""
    try:
        if df is None or getattr(df, "empty", True):
            return None
        cols = {str(c).lower(): c for c in df.columns}
        high, low, close = cols.get("high"), cols.get("low"), cols.get("close")
        volume = cols.get("volume")
        if not (high and low and close):
            return None
        typical = (df[high].astype(float) + df[low].astype(float) + df[close].astype(float)) / 3.0
        if volume:
            weights = df[volume].astype(float).clip(lower=0.0)
            total = float(weights.sum())
            if total > 0:
                return round(float((typical * weights).sum() / total), 4)
        return round(float(typical.mean()), 4)
    except Exception:  # noqa: BLE001 - 分钟K口径异常不影响主推演
        return None


def _capital_flow_bias_pct(capital_flow: Optional[Dict[str, Any]]) -> Tuple[float, Dict[str, Any]]:
    """主力净流入占比 → 剩余时段收盘的温和偏移（±0.5% 上限）。

    口径：``主力净流入-净占比``（百分数，如 5.2 表示 5.2%）×0.05 系数，
    再夹到 ±0.5%。这是**方向性微调**，不改变振幅；数据不可用时返回 0 并注明。
    """
    info: Dict[str, Any] = {"status": "unavailable", "main_net_inflow_ratio": None}
    if not capital_flow:
        return 0.0, info
    data = capital_flow.get("data") if isinstance(capital_flow.get("data"), dict) else {}
    flow = data.get("stock_flow") if isinstance(data.get("stock_flow"), dict) else {}
    status = str(capital_flow.get("status") or "").lower()
    info["status"] = status or "unknown"
    ratio = _num(flow.get("main_net_inflow_ratio"))
    if ratio is None:
        return 0.0, info
    if abs(ratio) <= 1.0:  # 有的通道给小数口径
        ratio *= 100.0
    ratio = max(-20.0, min(20.0, ratio))
    info["main_net_inflow_ratio"] = round(ratio, 3)
    info["main_net_inflow"] = _num(flow.get("main_net_inflow"))
    if status and status not in ("ok", "partial"):
        info["status"] = status
        return 0.0, info
    return max(-0.5, min(0.5, ratio * 0.05)), info


def _volume_factor(live: Dict[str, Any]) -> Tuple[float, Optional[float]]:
    """量比热度 → 剩余振幅修正（1.15 放量 / 0.85 缩量，其余不动）。"""
    vr = _num(live.get("volume_ratio"))
    if vr is None or vr <= 0:
        return 1.0, None
    hot = float(os.getenv("INTRADAY_VOL_RATIO_HOT", "1.8") or 1.8)
    shrink = float(os.getenv("INTRADAY_VOL_RATIO_SHRINK", "0.7") or 0.7)
    if vr >= hot:
        return 1.15, vr
    if vr <= shrink:
        return 0.85, vr
    return 1.0, vr


def _remaining_checkpoints(now: datetime) -> List[Tuple[int, str]]:
    current = now.hour * 60 + now.minute
    return [(m, label) for m, label in REMAINING_CHECKPOINTS
            if m > current and m <= 15 * 60]


def build_secondary_forecast(
    *,
    stock_code: str,
    prediction: Dict[str, Any],
    live: Dict[str, Any],
    now: Optional[datetime] = None,
    minute_df: Any = None,
    capital_flow: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """基于盘中新增信息，重算当日**剩余时段**四价（含至收盘的检查点序列）。

    维度：已实现振幅按进度外推（主）+ 量比热度修正（量）+ 主力净流入占比（资金）。
    所有价格均受当日涨跌停物理边界钳制；缺数据时明确标注而不臆造。
    """
    from src.services.next_day_live_monitor import (
        _day_price_limits,
        _estimate_close,
        _expected_day_amplitude,
        _session_progress,
    )

    ref = now or _cn_now()
    progress = _session_progress(ref)
    last = _num(live.get("price")) or _num(live.get("close"))
    live_open = _num(live.get("open"))
    live_high = _num(live.get("high"))
    live_low = _num(live.get("low"))
    prev_close = _num(live.get("prev_close")) or _num(prediction.get("prev_close"))
    pred_high = _num(prediction.get("high"))
    pred_low = _num(prediction.get("low"))

    realized_candidates = [v for v in (live_high, live_low, live_open, last) if v]
    realized_high = max(realized_candidates) if realized_candidates else None
    realized_low = min(realized_candidates) if realized_candidates else None

    vwap = _quote_vwap(live) or _minute_vwap(minute_df)
    est_close, close_method = _estimate_close(
        last, vwap, live_open, progress, is_trading=True, session="intraday")
    amplitude, amplitude_source = _expected_day_amplitude(
        pred_high=pred_high, pred_low=pred_low,
        realized_high=realized_high, realized_low=realized_low, progress=progress,
        change_pct=_num(live.get("change_pct")))
    volume_factor, volume_ratio = _volume_factor(live)
    flow_bias_pct, flow_info = _capital_flow_bias_pct(capital_flow)
    limit_up, limit_down = _day_price_limits(
        str(stock_code),
        prev_close,
        as_of=live.get("trade_date") or prediction.get("target_date"),
        name=live.get("stock_name") or prediction.get("stock_name"),
    )

    remaining = max(0.0, 1.0 - progress)
    close_est = est_close
    if close_est is not None and prev_close and flow_bias_pct:
        close_est = close_est + prev_close * (flow_bias_pct / 100.0) * remaining
    if close_est is not None:
        if limit_up is not None:
            close_est = min(float(close_est), float(limit_up))
        if limit_down is not None:
            close_est = max(float(close_est), float(limit_down))

    half_extent = (float(amplitude) / 2.0) * (remaining ** 0.5) * volume_factor \
        if amplitude else None
    anchors = [v for v in (realized_high, last, close_est) if v]
    high_est = (max(anchors) + half_extent) if (half_extent is not None and anchors) else None
    low_anchors = [v for v in (realized_low, last, close_est) if v]
    low_est = (min(low_anchors) - half_extent) if (half_extent is not None and low_anchors) else None
    if high_est is None:
        high_est = realized_high
    if low_est is None:
        low_est = realized_low
    # OHLC 自洽：高低必须包住已知价与二次收盘
    if high_est is not None:
        high_est = max(v for v in (high_est, realized_high, live_open, last, close_est) if v)
        if limit_up is not None:
            high_est = min(high_est, float(limit_up))
    if low_est is not None:
        low_est = min(v for v in (low_est, realized_low, live_open, last, close_est) if v)
        if limit_down is not None:
            low_est = max(low_est, float(limit_down))

    # 剩余检查点：收盘前全时段覆盖（open 衔接上一检查点收盘）
    series: List[Dict[str, Any]] = []
    prev_point_close = last
    if last is None:
        return {
            "stock_code": str(stock_code),
            "trade_date": _iso_day(live.get("trade_date")) or ref.date().isoformat(),
            "generated_at": ref.isoformat(timespec="seconds"),
            "basis": "intraday_secondary",
            "progress": round(progress, 4),
            "open": _round(live_open if live_open is not None else prediction.get("open")),
            "high": None,
            "low": None,
            "close": None,
            "remaining": [],
            "notes": ["实时最新价不可用，无法二次推演"],
        }
    for target_minutes, label in _remaining_checkpoints(ref):
        p = _progress_minutes(float(target_minutes))
        if p <= progress:
            continue
        frac = (p - progress) / max(1e-9, remaining)
        point_close = last + (close_est - last) * frac if close_est is not None else last
        point_extent = None
        if amplitude:
            point_extent = (float(amplitude) / 2.0) * ((p - progress) ** 0.5) * volume_factor
        high_candidates = [v for v in (realized_high, prev_point_close, point_close) if v]
        low_candidates = [v for v in (realized_low, prev_point_close, point_close) if v]
        if point_extent:
            high_candidates.append(prev_point_close + point_extent)
            low_candidates.append(prev_point_close - point_extent)
        point_high = max(high_candidates)
        point_low = min(low_candidates)
        point_high = max(point_high, point_low, point_close)
        point_low = min(point_low, point_close)
        if limit_up is not None:
            point_high = min(point_high, float(limit_up))
        if limit_down is not None:
            point_low = max(point_low, float(limit_down))
        series.append({
            "time": label,
            "progress": round(p, 4),
            "open": _round(prev_point_close),
            "high": _round(point_high),
            "low": _round(point_low),
            "close": _round(point_close),
        })
        prev_point_close = point_close

    dims = {
        "volume_ratio": _round(volume_ratio),
        "amount": _num(live.get("amount")),
        "price_volatility_pct": _round(
            float(amplitude) / prev_close * 100.0) if (amplitude and prev_close) else None,
        "capital_flow": flow_info,
    }
    notes = [
        "振幅（价格波动）按已实现振幅/√进度外推，全天约 %.2f%%（来源 %s）" % (
            float(amplitude) / prev_close * 100.0 if (amplitude and prev_close) else 0.0,
            amplitude_source),
        "量比热度修正 ×%.2f（量比 %s）" % (
            volume_factor, volume_ratio if volume_ratio is not None else "不可用"),
        "主力净流入占比偏移 %+.2f%%（数据 %s）" % (flow_bias_pct, flow_info.get("status")),
    ]
    return {
        "stock_code": str(stock_code),
        "trade_date": _iso_day(live.get("trade_date")) or ref.date().isoformat(),
        "generated_at": ref.isoformat(timespec="seconds"),
        "basis": "intraday_secondary",
        "progress": round(progress, 4),
        "open": _round(live_open if live_open is not None else prediction.get("open")),
        "high": _round(high_est),
        "low": _round(low_est),
        "close": _round(close_est),
        "close_before_flow": _round(est_close),
        "vwap": _round(vwap),
        "amplitude": _round(amplitude),
        "amplitude_source": amplitude_source,
        "volume_factor": round(volume_factor, 4),
        "volume_ratio": _round(volume_ratio),
        "flow_bias_pct": round(flow_bias_pct, 4),
        "capital_flow": flow_info,
        "dimensions": dims,
        "remaining": series,
        "close_method": close_method,
        "limit_up": _round(limit_up),
        "limit_down": _round(limit_down),
        "notes": notes,
    }


# ----------------------------------------------------------------------
# 台账与告警缓存
# ----------------------------------------------------------------------
_SEVERITY_RANK = {"normal": 0, "warn": 1, "critical": 2}


def record_alert(
    *,
    trade_date: str,
    stock_code: str,
    stock_name: Optional[str],
    checked_at: str,
    evaluation: Dict[str, Any],
    secondary: Optional[Dict[str, Any]],
    user_id: Optional[int] = None,
) -> bool:
    """落库一条偏差告警（按 trade_date+user_id+code 幂等），返回是否新增/升级。"""
    uid = int(user_id) if user_id is not None else (_scope_user_id() or 0)
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT severity FROM deviation_alerts "
            "WHERE trade_date = ? AND stock_code = ? AND user_id = ?",
            (trade_date, stock_code, uid),
        ).fetchone()
        previous = str(row[0]) if row else None
        effective_severity = evaluation["severity"]
        if (previous and _SEVERITY_RANK.get(previous, 0)
                > _SEVERITY_RANK.get(effective_severity, 0)):
            effective_severity = previous  # 同日重跑不回退已升级的严重级别
        upgraded = row is None or _SEVERITY_RANK.get(
            evaluation["severity"], 0) > _SEVERITY_RANK.get(previous or "normal", 0)
        now_iso = _cn_now().isoformat(timespec="seconds")
        conn.execute(
            """
            INSERT INTO deviation_alerts (
                user_id, trade_date, stock_code, stock_name, checked_at, severity,
                trigger_reasons, predicted_json, actual_json, deviations_json, context_json,
                secondary_json, notified, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(trade_date, stock_code, user_id) DO UPDATE SET
                stock_name = excluded.stock_name,
                checked_at = excluded.checked_at,
                severity = excluded.severity,
                trigger_reasons = excluded.trigger_reasons,
                predicted_json = excluded.predicted_json,
                actual_json = excluded.actual_json,
                deviations_json = excluded.deviations_json,
                context_json = excluded.context_json,
                secondary_json = COALESCE(excluded.secondary_json, deviation_alerts.secondary_json),
                notified = CASE WHEN ? THEN 0 ELSE deviation_alerts.notified END
            """,
            (
                uid, trade_date, stock_code, stock_name, checked_at, effective_severity,
                json.dumps(evaluation.get("reasons") or [], ensure_ascii=False),
                json.dumps(evaluation.get("predicted") or {}, ensure_ascii=False),
                json.dumps(evaluation.get("actual") or {}, ensure_ascii=False),
                json.dumps(evaluation.get("deviations") or {}, ensure_ascii=False),
                json.dumps({"flags": evaluation.get("flags"), "summary": evaluation.get("summary")},
                           ensure_ascii=False),
                json.dumps(secondary, ensure_ascii=False) if secondary else None,
                0, now_iso,
                1 if upgraded else 0,
            ),
        )
        conn.commit()
        return upgraded
    finally:
        conn.close()


def mark_notified(trade_date: str, stock_code: str, user_id: Optional[int] = None) -> None:
    uid = int(user_id) if user_id is not None else (_scope_user_id() or 0)
    conn = _connect()
    try:
        conn.execute(
            "UPDATE deviation_alerts SET notified = 1 "
            "WHERE trade_date = ? AND stock_code = ? AND user_id = ?",
            (trade_date, stock_code, uid),
        )
        conn.commit()
    finally:
        conn.close()


def _row_to_alert(row: sqlite3.Row) -> Dict[str, Any]:
    def _decode(raw: Any, default: Any) -> Any:
        if not raw:
            return default
        try:
            return json.loads(raw)
        except Exception:  # noqa: BLE001
            return default

    return {
        "user_id": int(row["user_id"]) if "user_id" in row.keys() else 0,
        "trade_date": row["trade_date"],
        "stock_code": row["stock_code"],
        "stock_name": row["stock_name"],
        "checked_at": row["checked_at"],
        "severity": row["severity"],
        "reasons": _decode(row["trigger_reasons"], []),
        "predicted": _decode(row["predicted_json"], {}),
        "actual": _decode(row["actual_json"], {}),
        "deviations": _decode(row["deviations_json"], {}),
        "context": _decode(row["context_json"], {}),
        "secondary": _decode(row["secondary_json"], None),
        "notified": bool(row["notified"]),
    }


def recent_alerts(
    *,
    trade_date: Optional[str] = None,
    days: int = 1,
    limit: int = 50,
    user_id: Optional[int] = None,
    codes: Optional[List[str]] = None,
) -> List[Dict[str, Any]]:
    """按时间倒序读取偏差告警。

    - 绑定平台用户时默认只看该用户自己的告警；
    - 无用户上下文（CLI / 全局后台）返回全部告警；
    - ``codes`` 用于按 T+0 监控矩阵过滤（空列表直接返回空）。
    """
    uid = int(user_id) if user_id is not None else _scope_user_id()
    clauses: List[str] = []
    params: List[Any] = []
    if trade_date:
        clauses.append("trade_date = ?")
        params.append(trade_date)
    else:
        cutoff = (date.today() - timedelta(days=max(1, days) - 1)).isoformat()
        clauses.append("trade_date >= ?")
        params.append(cutoff)
    if uid is not None and uid > 0:
        clauses.append("user_id = ?")
        params.append(uid)
    if codes is not None:
        normalized = [str(code or "").strip().upper() for code in codes]
        normalized = [code for code in normalized if code]
        if not normalized:
            return []
        placeholders = ", ".join("?" for _ in normalized)
        clauses.append("stock_code IN (%s)" % placeholders)
        params.extend(normalized)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    conn = _connect()
    try:
        rows = conn.execute(
            "SELECT * FROM deviation_alerts%s ORDER BY trade_date DESC, "
            "checked_at DESC LIMIT ?" % where,
            (*params, int(limit)),
        ).fetchall()
        return [_row_to_alert(r) for r in rows]
    finally:
        conn.close()


def _alert_for_code(
    stock_code: str, trade_date: str, user_id: Optional[int] = None
) -> Optional[Dict[str, Any]]:
    """按 (交易日, 标的[, 用户]) 精确取一条告警（比 recent_alerts 全表扫描轻）。"""
    uid = int(user_id) if user_id is not None else _scope_user_id()
    conn = _connect()
    try:
        sql = (
            "SELECT * FROM deviation_alerts WHERE trade_date = ? AND stock_code = ?"
            + (" AND user_id = ?" if uid is not None and uid > 0 else "")
            + " ORDER BY CASE severity WHEN 'critical' THEN 2 WHEN 'warn' THEN 1 ELSE 0 END DESC "
            "LIMIT 1"
        )
        params: Tuple[Any, ...] = (trade_date, stock_code)
        if uid is not None and uid > 0:
            params = (trade_date, stock_code, uid)
        row = conn.execute(sql, params).fetchone()
        return _row_to_alert(row) if row else None
    finally:
        conn.close()


def active_alert_for(stock_code: str, now: Optional[datetime] = None) -> Optional[Dict[str, Any]]:
    """交易模块读取入口：返回该标的**今日**仍未失效的偏差告警（warn/critical）。

    绑定用户时只读该用户告警；全局盘中引擎无用户上下文时读取任意用户命中的告警
    （偏差由同一份预测与实时行情算得，跨用户结果一致）。
    """
    today = (now or _cn_now()).date().isoformat()
    code = str(stock_code or "").strip().upper()
    if not code:
        return None
    uid = _scope_user_id()
    cache_key = (int(uid) if uid else 0, code)
    with _active_lock:
        cached = _ACTIVE_ALERTS.get(cache_key)
        if cached and cached.get("trade_date") == today:
            return cached
        negative = _NO_ALERT_CODES.get(cache_key)
        if negative and negative[0] == today and (time.monotonic() - negative[1]) < _NO_ALERT_TTL_SECONDS:
            return None
    alert = _alert_for_code(code, today)
    with _active_lock:
        if alert and alert.get("severity") in ("warn", "critical"):
            _ACTIVE_ALERTS[cache_key] = alert
            _NO_ALERT_CODES.pop(cache_key, None)
        elif not alert:
            _NO_ALERT_CODES[cache_key] = (today, time.monotonic())
    if alert and alert.get("severity") not in ("warn", "critical"):
        return None
    return alert


def entry_block(stock_code: str, now: Optional[datetime] = None) -> Tuple[bool, Optional[Dict[str, Any]]]:
    """开仓闸门：当日出现 **critical** 偏差告警时，禁止该标的输出新的开仓信号。

    为什么只有 critical 阻断：``warn`` 只说明预测与实时行情有偏差，仍可能是计划内
    的正常偏离；``critical`` 代表开盘/现价/高低点同时大幅偏离，此时"预测低点"已经
    不可信，继续按它挂限价就是"炒到山腰"的直接来源（2026-11-09 奥精医疗：预测低点
    比实际最低价低 18%，挂单永不成交，随后追高）。

    返回 ``(blocked, alert)``：``blocked=True`` 时调用方必须丢弃开仓动作，
    并把 ``alert["trigger_reasons"]`` 写进信号原因，便于复盘。
    """
    alert = active_alert_for(stock_code, now=now)
    if not alert:
        return False, None
    return alert.get("severity") == "critical", alert


def _remember_active(alert: Dict[str, Any]) -> None:
    if alert.get("severity") not in ("warn", "critical"):
        return
    code = str(alert["stock_code"]).upper()
    uid = _scope_user_id()
    cache_key = (int(uid) if uid else 0, code)
    with _active_lock:
        _ACTIVE_ALERTS[cache_key] = alert
        _NO_ALERT_CODES.pop(cache_key, None)


def _meta_get(key: str) -> Optional[str]:
    conn = _connect()
    try:
        row = conn.execute("SELECT value FROM guard_meta WHERE key = ?", (_meta_key(key),)).fetchone()
        return str(row[0]) if row else None
    finally:
        conn.close()


def _meta_set(key: str, value: str) -> None:
    conn = _connect()
    try:
        conn.execute(
            "INSERT INTO guard_meta (key, value, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            (_meta_key(key), value, _cn_now().isoformat(timespec="seconds")),
        )
        conn.commit()
    finally:
        conn.close()


# ----------------------------------------------------------------------
# 主流程
# ----------------------------------------------------------------------
def _resolve_codes(max_codes: int) -> List[str]:
    """校验范围：显式配置 > 用户 T+0 监控矩阵 > 锁仓 + INTRADAY_WATCH_CODES > 今日预测。"""
    codes: List[str] = []

    def _add(raw: Any) -> None:
        code = str(raw or "").strip().upper()
        if code and code not in codes:
            codes.append(code)

    for raw in str(os.getenv("PREDICTION_DEVIATION_GUARD_CODES", "") or "").split(","):
        _add(raw)
    user_id = _scope_user_id()
    if user_id is not None and len(codes) < max_codes:
        try:
            from src.stock_platform.user_watchlist import PlatformUserWatchlistService

            for item in PlatformUserWatchlistService().list_all(int(user_id)):
                if str(item.get("level") or "watch") != "watch":
                    continue
                _add(item.get("symbol") or item.get("code"))
        except Exception as exc:  # noqa: BLE001
            logger.warning("[DeviationGuard] 读取用户 T+0 监控矩阵失败: %s", exc)
    if len(codes) < max_codes:
        try:
            from src.repositories.locked_stock_repo import LockedStockRepository
            from src.storage import DatabaseManager

            repo = LockedStockRepository(DatabaseManager.get_instance())
            for item in repo.list_locked_stocks(status="active"):
                _add(getattr(item, "code", ""))
        except Exception as exc:  # noqa: BLE001
            logger.warning("[DeviationGuard] 读取锁仓失败: %s", exc)
    if len(codes) < max_codes:
        for raw in str(os.getenv("INTRADAY_WATCH_CODES", "") or "").split(","):
            _add(raw.split(":")[0])
    if len(codes) < max_codes:
        try:
            from src.services.kronos.next_day_ledger import codes_for_day

            for code in codes_for_day(date.today(), limit=max_codes):
                _add(code)
                if len(codes) >= max_codes:
                    break
        except Exception as exc:  # noqa: BLE001
            logger.warning("[DeviationGuard] 读取今日预测标的失败: %s", exc)
    return codes[:max_codes]


def _fetch_quote(fetcher: Any, code: str) -> Optional[Dict[str, Any]]:
    try:
        quote = fetcher.get_realtime_quote(code)
        if quote is None:
            return None
        data = quote.to_dict() if hasattr(quote, "to_dict") else dict(quote)
        if not isinstance(data, dict):
            return None
    except Exception as exc:  # noqa: BLE001 - 单标的失败不阻断整轮
        logger.warning("[DeviationGuard] %s 实时行情失败: %s", code, exc)
        return None
    # 上游 UnifiedRealtimeQuote 用 open_price/pre_close，本模块按 open/prev_close 判定；
    # 不做别名归一的话，开盘偏差、方向反向、跌停错配三项在真实链路里永远不会触发。
    if data.get("open") is None and data.get("open_price") is not None:
        data["open"] = data.get("open_price")
    if data.get("prev_close") is None and data.get("pre_close") is not None:
        data["prev_close"] = data.get("pre_close")
    if not data.get("trade_date"):
        try:
            from src.services.kline_service import market_phase_snapshot

            snapshot = market_phase_snapshot(code)
            data.setdefault("trade_date", snapshot.get("trade_date"))
            data.setdefault("market_phase", snapshot.get("market_phase"))
            data.setdefault("is_trading", snapshot.get("is_trading"))
        except Exception as exc:  # noqa: BLE001 - 日期补全失败不阻断校验
            logger.debug("[DeviationGuard] %s 交易日补全失败: %s", code, exc)
    return data


def _prior_limit_down_days(code: str, today: str) -> int:
    """统计今日之前连续跌停的交易日数（来自固定预测台账的实际回填值）。"""
    try:
        from src.core.price_limit import limit_prices
        from src.services.kronos.next_day_ledger import list_recent

        rows = list_recent(code=code, days=15, limit=20)
    except Exception as exc:  # noqa: BLE001
        logger.debug("[DeviationGuard] %s 历史台账读取失败: %s", code, exc)
        return 0
    streak = 0
    for row in rows:
        target = str(row.get("target_date") or "")[:10]
        if target >= today:
            continue
        anchor = _num(row.get("anchor_close"))
        actual = _num(row.get("actual_close"))
        if not anchor or not actual:
            continue
        try:
            _, limit_down = limit_prices(
                code,
                float(anchor),
                as_of=target,
                name=row.get("stock_name"),
            )
        except Exception:  # noqa: BLE001
            limit_down = None
        if limit_down is not None and actual <= float(limit_down) * 1.0001:
            streak += 1
        else:
            break
    return streak


def _minute_df(fetcher: Any, code: str) -> Any:
    try:
        result = fetcher.get_minute_data(code, days=1, interval="1m")
        if isinstance(result, tuple):
            return result[0]
        return result
    except Exception as exc:  # noqa: BLE001
        logger.debug("[DeviationGuard] %s 分钟K拉取失败: %s", code, exc)
        return None


def _format_notification(items: List[Dict[str, Any]], checked_at: str) -> str:
    lines = ["## 预测偏差预警（开盘后 25 分钟校验）", "", "校验时间：%s" % checked_at, ""]
    for item in items:
        code = item["stock_code"]
        name = item.get("stock_name") or ""
        pl = "🔴" if item["severity"] == "critical" else "🟠"
        lines.append("%s **%s %s** — %s" % (pl, code, name, item["severity"]))
        pred = item.get("predicted") or {}
        actual = item.get("actual") or {}
        dev = item.get("deviations") or {}
        lines.append(
            "- 预测 开/高/低/收：%s / %s / %s / %s" % (
                pred.get("open"), pred.get("high"), pred.get("low"), pred.get("close")))
        lines.append(
            "- 实际 开/高/低/现：%s / %s / %s / %s" % (
                actual.get("open"), actual.get("high"), actual.get("low"), actual.get("price")))
        lines.append(
            "- 偏差 开 %+.2f%% / 高 %+.2f%% / 低 %+.2f%% / 收 %+.2f%%" % (
                dev.get("open") or 0.0, dev.get("high") or 0.0,
                dev.get("low") or 0.0, dev.get("close") or 0.0))
        lines.append("- 原因：%s" % "；".join(item.get("reasons") or []))
        sec = item.get("secondary") or {}
        if sec.get("remaining"):
            lines.append(
                "- 二次推演：收 %s，剩余区间 %s~%s（至 %s）" % (
                    sec.get("close"), sec.get("low"), sec.get("high"),
                    sec["remaining"][-1].get("time")))
        lines.append("")
    lines.append("> 已向盘中交易模块推送「预测不准」提醒：critical 标的当日禁止新开仓。")
    return "\n".join(lines)


def _push_notification(items: List[Dict[str, Any]]) -> bool:
    if not items:
        return False
    try:
        from src.notification import NotificationService

        svc = NotificationService(source_message="PREDICTION_DEVIATION_GUARD")
        if not svc.is_available():
            return False
        content = _format_notification(items, items[0].get("checked_at") or "")
        return bool(svc.send(content, route_type="alert"))
    except Exception as exc:  # noqa: BLE001 - 通知失败不影响落库与交易拦截
        logger.warning("[DeviationGuard] 告警推送失败: %s", exc)
        return False


def run_guard(
    codes: Optional[List[str]] = None,
    *,
    now: Optional[datetime] = None,
    notify: bool = True,
    force: bool = False,
) -> Dict[str, Any]:
    """执行一轮开盘后偏差校验 + 二次推演。"""
    started = time.time()
    ref = now or _cn_now()
    today = ref.date().isoformat()
    result: Dict[str, Any] = {
        "user_id": _scope_user_id(),
        "trade_date": today,
        "checked_at": ref.isoformat(timespec="seconds"),
        "enabled": is_enabled(),
        "triggered": False,
        "codes_checked": 0,
        "alerts": 0,
        "critical": 0,
        "warn": 0,
        "skipped": 0,
        "items": [],
        "skipped_items": [],
        "notified": False,
    }
    if not is_enabled() and not force:
        result["skipped_reason"] = "disabled"
        return result

    if not force:
        try:
            from src.core.trading_calendar import is_market_open

            if not is_market_open("cn", ref.date()):
                result["skipped_reason"] = "not_trading_day"
                return result
        except Exception as exc:  # noqa: BLE001 - 日历不可用按交易日处理
            logger.warning("[DeviationGuard] 交易日判断失败: %s", exc)
        if not in_trigger_window(ref):
            result["skipped_reason"] = "outside_trigger_window"
            return result
        try:
            if _meta_get("last_run_date") == today:
                result["skipped_reason"] = "already_ran_today"
                return result
        except Exception:  # noqa: BLE001 - 标记读取失败按未跑处理
            pass

    max_codes = int(os.getenv("PREDICTION_DEVIATION_GUARD_MAX_CODES", "100") or 100)
    wanted = [str(c).strip().upper() for c in (codes or []) if str(c).strip()]
    if wanted:
        codes = wanted[:max_codes]
    else:
        codes = _resolve_codes(max_codes)

    from src.services.kronos.next_day_ledger import forecast_for_day

    try:
        from data_provider.base import DataFetcherManager

        fetcher = DataFetcherManager()
    except Exception as exc:  # noqa: BLE001
        logger.exception("[DeviationGuard] 数据源初始化失败")
        result["skipped_reason"] = "fetcher_unavailable: %s" % exc
        return result

    alerts: List[Dict[str, Any]] = []
    for code in codes:
        result["codes_checked"] += 1
        prediction = forecast_for_day(code, today)
        if not prediction:
            result["skipped"] += 1
            result["skipped_items"].append({"code": code, "reason": "no_prediction_for_today"})
            continue
        quote = _fetch_quote(fetcher, code)
        if not quote:
            result["skipped"] += 1
            result["skipped_items"].append({"code": code, "reason": "quote_unavailable"})
            continue
        trade_day = _iso_day(quote.get("trade_date"))
        if trade_day and trade_day != today:
            result["skipped"] += 1
            result["skipped_items"].append({"code": code, "reason": "stale_quote:%s" % trade_day})
            continue

        evaluation = evaluate_deviation(prediction, quote)
        if not evaluation["triggered"]:
            result["skipped"] += 1
            result["skipped_items"].append({"code": code, "reason": "within_threshold"})
            continue

        # 前序跌停语境只在已触发时补算（正常日不必逐只翻历史台账）
        prior_days = _prior_limit_down_days(code, today)
        if prior_days:
            evaluation = evaluate_deviation(
                prediction, quote, prior_limit_down_days=prior_days)
        # ④ 二次推演：仅对触发标的拉取分钟K + 资金流，避免全池高频取数
        minute_df = _minute_df(fetcher, code)
        capital_flow: Optional[Dict[str, Any]] = None
        try:
            capital_flow = fetcher.get_capital_flow_context(code, budget_seconds=8)
        except Exception as exc:  # noqa: BLE001 - 资金流缺失不阻断推演
            logger.debug("[DeviationGuard] %s 资金流不可用: %s", code, exc)
        secondary = build_secondary_forecast(
            stock_code=code, prediction=prediction, live=quote,
            now=ref, minute_df=minute_df, capital_flow=capital_flow,
        )
        alert = {
            "user_id": _scope_user_id(),
            "trade_date": today,
            "stock_code": code,
            "stock_name": prediction.get("stock_name"),
            "checked_at": result["checked_at"],
            "severity": evaluation["severity"],
            "reasons": evaluation["reasons"],
            "predicted": evaluation["predicted"],
            "actual": evaluation["actual"],
            "deviations": evaluation["deviations"],
            "context": {"flags": evaluation["flags"], "summary": evaluation["summary"]},
            "secondary": secondary,
            "notified": False,
        }
        try:
            record_alert(
                trade_date=today, stock_code=code, stock_name=alert["stock_name"],
                checked_at=alert["checked_at"], evaluation=evaluation, secondary=secondary,
            )
        except Exception as exc:  # noqa: BLE001 - 落库失败仍要提醒交易模块
            logger.warning("[DeviationGuard] %s 告警落库失败: %s", code, exc)
        _remember_active(alert)
        alerts.append(alert)
        if alert["severity"] == "critical":
            result["critical"] += 1
        else:
            result["warn"] += 1

    result["alerts"] = len(alerts)
    result["items"] = alerts
    result["triggered"] = bool(alerts)
    result["user_id"] = _scope_user_id()

    if alerts and notify:
        result["notified"] = _push_notification(alerts)
        if result["notified"]:
            for item in alerts:
                try:
                    mark_notified(today, item["stock_code"])
                except Exception:  # noqa: BLE001
                    pass

    # 用户级校验只写各自 meta；全局批次完成后再由调度层统一标记
    if _scope_user_id() is None:
        global _LAST_RUN_DATE
        _LAST_RUN_DATE = today
    try:
        _meta_set("last_run_date", today)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[DeviationGuard] 记录运行日期失败: %s", exc)
    result["duration_ms"] = int((time.time() - started) * 1000)
    logger.info(
        "[DeviationGuard] 完成：校验 %d 只，告警 %d（critical %d / warn %d），耗时 %dms",
        result["codes_checked"], result["alerts"], result["critical"], result["warn"],
        result["duration_ms"])
    return result


def _active_platform_user_ids() -> List[int]:
    """调度遍历用的活跃平台用户。平台未启用/不可用时返回空，退回全局口径。"""
    try:
        from src.config import get_config

        if not bool(getattr(get_config(), "stock_platform_enabled", False)):
            return []
    except Exception:  # noqa: BLE001
        pass
    try:
        from sqlalchemy import select

        from src.stock_platform.database import StockPlatformDatabase
        from src.stock_platform.models import PlatformUser

        db = StockPlatformDatabase.get_instance()
        with db.session() as session:
            rows = session.scalars(
                select(PlatformUser)
                .where(PlatformUser.status == "active")
                .order_by(PlatformUser.id.asc())
                .limit(MAX_SCHEDULE_USERS)
            ).all()
        return [int(row.id) for row in rows]
    except Exception as exc:  # noqa: BLE001
        logger.warning("[DeviationGuard] 活跃用户枚举失败，退化为全局校验: %s", exc)
        return []


def _merge_user_results(results: List[Dict[str, Any]], ref: datetime) -> Dict[str, Any]:
    """把逐用户校验结果汇总为一次调度输出。"""
    checked = sum(int(item.get("codes_checked") or 0) for item in results)
    alerts = [alert for item in results for alert in (item.get("items") or [])]
    notified = any(bool(item.get("notified")) for item in results)
    merged: Dict[str, Any] = {
        "trade_date": ref.date().isoformat(),
        "checked_at": ref.isoformat(timespec="seconds"),
        "enabled": is_enabled(),
        "triggered": bool(alerts),
        "codes_checked": checked,
        "alerts": len(alerts),
        "critical": sum(1 for a in alerts if a.get("severity") == "critical"),
        "warn": sum(1 for a in alerts if a.get("severity") == "warn"),
        "skipped": sum(int(item.get("skipped") or 0) for item in results),
        "items": alerts,
        "notified": notified,
        "users": results,
        "user_count": len(results),
    }
    reasons = [item.get("skipped_reason") for item in results]
    if all(reasons):
        merged["skipped_reason"] = reasons[0]
    return merged


def should_run_now(now: Optional[datetime] = None) -> Tuple[bool, str]:
    """后台调度判断：交易日 09:55-14:50 且今日尚未跑过。"""
    ref = now or _cn_now()
    if not is_enabled():
        return False, "disabled"
    try:
        from src.core.trading_calendar import is_market_open

        if not is_market_open("cn", ref.date()):
            return False, "not_trading_day"
    except Exception as exc:  # noqa: BLE001
        logger.warning("[DeviationGuard] 交易日判断失败，按交易日处理: %s", exc)
    if not in_trigger_window(ref):
        return False, "outside_trigger_window"
    today = ref.date().isoformat()
    if _scope_user_id() is None and _LAST_RUN_DATE == today:
        return False, "already_ran_today"
    try:
        if _meta_get("last_run_date") == today:
            return False, "already_ran_today"
    except Exception:  # noqa: BLE001
        pass
    return True, "ready"


def run_if_due(*, notify: bool = True, now: Optional[datetime] = None) -> Dict[str, Any]:
    """固定每日任务与 60s 轮询共用的唯一入口。

    两条调度线程都会在 09:55 附近命中同一时间窗，进程内非阻塞锁保证同一轮只有一个
    执行者；未抢到锁或时间窗/当日去重不通过时返回 ``skipped_reason``，不会重复推送。

    无用户上下文的后台调度会遍历活跃平台用户，逐个绑定用户数据域执行，
    使每个用户自动核检自己的 T+0 实时监控矩阵。
    """
    if not _RUN_LOCK.acquire(blocking=False):
        return {"skipped_reason": "already_running"}
    try:
        ready, reason = should_run_now(now)
        if not ready:
            return {"skipped_reason": reason}
        if _scope_user_id() is not None:
            return run_guard(notify=notify, now=now)
        user_ids = _active_platform_user_ids()
        if not user_ids:
            return run_guard(notify=notify, now=now)
        ref = now or _cn_now()
        results: List[Dict[str, Any]] = []
        for user_id in user_ids:
            item: Dict[str, Any]
            try:
                from src.stock_platform.user_context import bind_user_data_scope

                with bind_user_data_scope(user_id):
                    item = run_guard(notify=notify, now=ref)
            except Exception as exc:  # noqa: BLE001 - 单用户失败不影响其他用户
                logger.warning("[DeviationGuard] 用户 %s 校验失败: %s", user_id, exc)
                item = {"user_id": user_id, "skipped_reason": "user_scope_error"}
            item["user_id"] = user_id
            results.append(item)
        merged = _merge_user_results(results, ref)
        global _LAST_RUN_DATE
        _LAST_RUN_DATE = ref.date().isoformat()
        try:
            _meta_set("last_run_date", ref.date().isoformat())
        except Exception as exc:  # noqa: BLE001
            logger.warning("[DeviationGuard] 记录批次运行日期失败: %s", exc)
        return merged
    finally:
        _RUN_LOCK.release()


def start_background_scheduler(interval_seconds: int = 60) -> Optional[threading.Thread]:
    """交易日 09:55 起每分钟检查一次；跑过一次即停到次日。"""
    if not is_enabled():
        logger.info("[DeviationGuard] 未启用，跳过调度")
        return None

    def _loop() -> None:
        while True:
            try:
                result = run_if_due(notify=True)
                reason = result.get("skipped_reason")
                if reason:
                    logger.debug("[DeviationGuard] 跳过: %s", reason)
            except Exception as exc:  # noqa: BLE001 - 调度线程不允许退出
                logger.exception("[DeviationGuard] 调度异常: %s", exc)
            time.sleep(max(30, int(interval_seconds)))

    thread = threading.Thread(target=_loop, name="prediction-deviation-guard", daemon=True)
    thread.start()
    return thread


def status() -> Dict[str, Any]:
    """运行状态（面板/运维只读）。绑定用户时只看该用户自己的告警与运行标记。"""
    today = _cn_now().date().isoformat()
    user_id = _scope_user_id()
    items = recent_alerts(trade_date=today, limit=200, user_id=user_id)
    last_run = _meta_get("last_run_date")
    if last_run is None and user_id is None:
        last_run = _LAST_RUN_DATE
    return {
        "enabled": is_enabled(),
        "trigger_minute": _trigger_minute(),
        "trigger_time": trigger_time_label(),
        "window": "%s-14:50" % trigger_time_label(),
        "thresholds": load_thresholds(),
        "last_run_date": last_run,
        "today_ran": today == _iso_day(last_run),
        "today_alerts": len(items),
        "today_critical": sum(1 for i in items if i["severity"] == "critical"),
        "today_warn": sum(1 for i in items if i["severity"] == "warn"),
        "scope_user_id": user_id,
    }


def _cli() -> int:
    parser = argparse.ArgumentParser(description="预测偏差校验与二次推演")
    parser.add_argument("--run", action="store_true", help="立即执行一轮")
    parser.add_argument("--codes", default="", help="逗号分隔标的（缺省=盯盘池/今日有预测标的）")
    parser.add_argument("--no-notify", action="store_true", help="只落库不推送")
    parser.add_argument("--force", action="store_true", help="忽略时间窗与当日已跑标记")
    parser.add_argument("--alerts", action="store_true", help="打印今日告警")
    args = parser.parse_args()
    if args.alerts:
        print(json.dumps(recent_alerts(trade_date=_cn_now().date().isoformat(), limit=100),
                         ensure_ascii=False, indent=2))
        return 0
    if args.run:
        codes = [c.strip().upper() for c in args.codes.split(",") if c.strip()]
        out = run_guard(codes or None, notify=not args.no_notify, force=args.force)
        print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
        return 0
    parser.print_help()
    return 1


if __name__ == "__main__":
    import sys

    sys.exit(_cli())
