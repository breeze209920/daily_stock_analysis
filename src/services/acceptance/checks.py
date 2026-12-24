# -*- coding: utf-8 -*-
"""模块自动验收的判定标准与自检实现。

为什么需要它
    台账与次日四价此前各有一段"自检"，但只服务单个榜单、且没有统一的「缺失 / 异常 /
    不完整」判定，也没有任何自动修复。结果是：数据一断档只能靠人肉发现，线上出现
    "台账读取失败"时也无法区分"还没生成"和"真的坏了"。本模块把两个模块的验收标准
    收敛到一处，产出与 AGENT 控制台同构的 ``checks[{key,label,level,detail}]``，
    供前端按 ``X/10`` 展示，并由 :mod:`runner` 驱动修复闭环。

判定口径
    · ``ok``   —— 满足验收标准；
    · ``warn`` —— 数据仍可用，但已偏离基线（需要关注 / 允许自动修复）；
    · ``fail`` —— 数据不可对外使用（缺库、缺表、无样本、时间戳颠倒等）。
    阈值全部可用环境变量覆盖，默认值按当前线上规模（约 5.5k 只）标定。
"""

from __future__ import annotations

import logging
import os
import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.db.sqlite_connect import connect_sqlite

logger = logging.getLogger(__name__)

#: 两个被验收模块的稳定标识（API / 前端 / 审计共用）。
MODULES: Tuple[str, ...] = ("market_ledger", "next_day_prediction")
MODULE_LABELS: Dict[str, str] = {
    "market_ledger": "全市场台账",
    "next_day_prediction": "下一交易日预测",
}

#: 台账表的必需列：缺任何一个都算结构未初始化。
LEDGER_REQUIRED_COLUMNS = (
    "stock_code",
    "stock_name",
    "as_of_date",
    "target_date",
    "predicted_at",
    "anchor_close",
    "pred_open",
    "pred_high",
    "pred_low",
    "pred_close",
    "engine_tier",
    "actual_close",
    "verified_at",
)

#: 四价合理性上限：主板 10% / 创业板·科创板 20% / 北交所 30%，留 2.5 个点容差。
MAX_AMPLITUDE_PCT = 22.5


def _env_float(name: str, default: float, *, minimum: float = 0.0, maximum: float = 1e9) -> float:
    try:
        value = float(os.getenv(name, "") or default)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, value))


def _env_int(name: str, default: int, *, minimum: int = 0, maximum: int = 10 ** 9) -> int:
    try:
        value = int(os.getenv(name, "") or default)
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, value))


def _now() -> datetime:
    return datetime.now()


def _parse_dt(value: Any) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value
    text = str(value or "").strip()
    if not text:
        return None
    for candidate in (text, text.replace(" ", "T")):
        try:
            return datetime.fromisoformat(candidate)
        except ValueError:
            continue
    return None


def _weekday_gap(start: datetime, end: datetime) -> int:
    """start 之后到 end 之间跨过的交易日（工作日）数。

    用工作日而不是小时判断"过期"：周五收盘后写入、周一开盘前查看不该被误判。
    """
    if end <= start:
        return 0
    cursor = start.date()
    end_day = end.date()
    gap = 0
    while cursor < end_day:
        cursor += timedelta(days=1)
        if cursor.weekday() < 5:
            gap += 1
    if gap == 0 and (end - start).total_seconds() >= 36 * 3600:
        return 1
    return gap


def _pct(numerator: float, denominator: float) -> float:
    return round(numerator / denominator * 100.0, 2) if denominator else 0.0


def _check(key: str, label: str, level: str, detail: str) -> Dict[str, Any]:
    return {"key": key, "label": label, "level": level, "detail": detail}


def _summarize(module: str, checks: List[Dict[str, Any]], *, metrics: Dict[str, Any]) -> Dict[str, Any]:
    levels = {item["level"] for item in checks}
    status = "fail" if "fail" in levels else ("warn" if "warn" in levels else "ok")
    passed = sum(1 for item in checks if item["level"] == "ok")
    warns = sum(1 for item in checks if item["level"] == "warn")
    fails = sum(1 for item in checks if item["level"] == "fail")
    deferred = sum(1 for item in checks if item.get("state") in ("running", "grace"))
    return {
        "module": module,
        "label": MODULE_LABELS.get(module, module),
        "status": status,
        "checked_at": _now().isoformat(timespec="seconds"),
        "summary": f"{len(checks)} 项：{passed} 通过 / {warns} 告警 / {fails} 未通过",
        "passed": passed,
        "warn": warns,
        "fail": fails,
        "deferred": deferred,
        "total": len(checks),
        "checks": checks,
        "metrics": metrics,
    }


def _open_ro(path: Path) -> sqlite3.Connection:
    """只读打开台账；文件缺失时抛 ``FileNotFoundError``（与"打开但读不动"区分）。"""
    if not path.exists():
        raise FileNotFoundError(f"台账库不存在: {path}")
    conn = connect_sqlite(path, timeout=5, readonly=True, row_factory=True)
    return conn


def _load_prediction_payload() -> Dict[str, Any]:
    from src.services.quant.next_day_four_price_all import load_payload

    try:
        return load_payload() or {}
    except Exception as exc:  # noqa: BLE001 - 产物损坏只能记为不可用
        logger.warning("[acceptance] 读取全量四价失败: %s", exc)
        return {}


def _ledger_row_count(target_date: str) -> int:
    from src.services.kronos.next_day_ledger import ledger_db_path

    path = ledger_db_path()
    try:
        conn = _open_ro(path)
    except Exception:  # noqa: BLE001 - 台账不可读时由台账模块自己报错
        return 0
    try:
        row = conn.execute(
            "SELECT COUNT(*) FROM next_day_forecasts WHERE target_date = ?", (target_date,)
        ).fetchone()
        return int(row[0] or 0) if row else 0
    except sqlite3.DatabaseError:
        return 0
    finally:
        conn.close()


def _batch_job_running() -> Optional[Tuple[str, float]]:
    """探测全量四价批处理是否在运行。

    约定：批处理入口 ``next_day_four_price_all._main`` 启动时持有
    ``data/.next_day_four_price_all.lock`` 单实例锁。这里用非阻塞抢锁探测——
    抢到说明没有批处理在跑（立即释放）；抢不到说明正在运行，读 PID 与锁文件
    年龄（约等于已运行时长）。运行超过 ``ACCEPTANCE_BATCH_MAX_RUNNING_HOURS``
    （默认 8 小时）视为僵死，不再当作 running 态放行，避免掩盖真实故障。
    """
    try:
        from src.utils.single_instance import SingleInstanceLock

        lock = SingleInstanceLock("next_day_four_price_all")
        if lock.acquire():
            lock.release()
            return None
        pid = lock.owner_pid() or "?"
        try:
            age = max(0.0, time.time() - lock.path.stat().st_mtime)
        except OSError:
            age = 0.0
        max_hours = _env_float("ACCEPTANCE_BATCH_MAX_RUNNING_HOURS", 8.0, minimum=0.0)
        if max_hours > 0 and age > max_hours * 3600.0:
            logger.warning(
                "[acceptance] 批处理锁已持有 %.1fh（PID %s），超过上限 %.1fh，按僵死处理",
                age / 3600.0, pid, max_hours,
            )
            return None
        return str(pid), age
    except Exception:  # noqa: BLE001 - 探测失败不阻断验收
        return None


def _cohort_grace_cutoff() -> Optional[Tuple[int, int]]:
    """样本量宽限截止时刻（HH, MM），默认 09:30；置空/off 关闭宽限。"""
    raw = (os.getenv("ACCEPTANCE_COHORT_GRACE_UNTIL", "09:30") or "").strip().lower()
    if not raw or raw in ("0", "off", "false", "none", "disabled"):
        return None
    try:
        hour_text, minute_text = raw.split(":", 1)
        hour, minute = int(hour_text), int(minute_text)
    except (TypeError, ValueError):
        return 9, 30
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return 9, 30
    return hour, minute


def _cohort_state(target_date: str, clock: datetime) -> Tuple[str, str]:
    """判断样本量不足时的验收态：``running`` / ``grace`` / ``settled``。

    - ``running``：批处理进程存活（持锁），样本仍在写入，暂缓判定；
    - ``grace``：目标日就是今天且尚未开盘（默认 09:30 前），仍处于隔夜批处理的
      生成窗口内，暂缓判定；
    - ``settled``：其余情况，按阈值正常判定 fail/warn。
    """
    running = _batch_job_running()
    if running is not None:
        pid, age_sec = running
        return "running", f"全量四价批处理运行中（PID {pid}，已运行 {age_sec / 60.0:.0f} 分钟），暂缓判定"
    cutoff = _cohort_grace_cutoff()
    if cutoff is not None and target_date == clock.date().isoformat() and (
        clock.hour, clock.minute
    ) < cutoff:
        return "grace", (
            f"目标日 {target_date} 尚未开盘（{cutoff[0]:02d}:{cutoff[1]:02d} 前），"
            "样本仍在隔夜生成窗口内，暂缓判定"
        )
    return "settled", ""


# ---------------------------------------------------------------------------
# 模块一：全市场台账（data/kronos_next_day_ledger.db）
# ---------------------------------------------------------------------------
def check_market_ledger(*, now: Optional[datetime] = None) -> Dict[str, Any]:
    """对「全市场台账」做 10 项验收，返回与 AGENT 控制台同构的结构。"""
    from src.services.kronos.next_day_ledger import ledger_db_path

    clock = now or _now()
    path = ledger_db_path()
    checks: List[Dict[str, Any]] = []
    metrics: Dict[str, Any] = {
        "path": str(path),
        "target_date": None,
        "rows": 0,
        "min_rows": _env_int("ACCEPTANCE_LEDGER_MIN_ROWS", 3000, minimum=1),
        "cohort_state": "settled",
        "verified_pct": None,
        "sync_pct": None,
    }

    # 1) 库可读 + 结构齐全
    try:
        conn = _open_ro(path)
        columns = {row[1] for row in conn.execute("PRAGMA table_info(next_day_forecasts)")}
    except Exception as exc:  # noqa: BLE001 - 这里就是要把它变成一条验收结论
        checks.append(_check("db_open", "库可读", "fail", f"台账库不可用：{exc}"))
        for key, label in (
            ("cohort", "样本量"),
            ("fields", "字段完整性"),
            ("timestamps", "时间戳"),
            ("freshness", "新鲜度"),
            ("tier", "来源分层"),
            ("price_order", "四价大小关系"),
            ("amplitude", "振幅合理性"),
            ("verify", "事后核验"),
            ("ledger_sync", "全量覆盖"),
        ):
            checks.append(_check(key, label, "fail", "台账库不可用，无法验收"))
        return _summarize("market_ledger", checks, metrics=metrics)

    missing_columns = [name for name in LEDGER_REQUIRED_COLUMNS if name not in columns]
    if missing_columns:
        checks.append(
            _check("db_open", "库可读", "fail", f"台账缺列：{', '.join(missing_columns)}")
        )
    else:
        checks.append(_check("db_open", "库可读", "ok", f"表结构与必需列齐全（{len(columns)} 列）"))

    try:
        latest = conn.execute(
            "SELECT target_date, COUNT(*) AS n, MAX(predicted_at) AS last_at "
            "FROM next_day_forecasts GROUP BY target_date ORDER BY target_date DESC LIMIT 1"
        ).fetchone()
    except sqlite3.DatabaseError as exc:
        conn.close()
        checks.append(_check("cohort", "样本量", "fail", f"无法统计台账：{exc}"))
        return _summarize("market_ledger", checks, metrics=metrics)

    if latest is None or not latest["target_date"]:
        conn.close()
        for key, label in (
            ("cohort", "样本量"),
            ("fields", "字段完整性"),
            ("timestamps", "时间戳"),
            ("freshness", "新鲜度"),
            ("tier", "来源分层"),
            ("price_order", "四价大小关系"),
            ("amplitude", "振幅合理性"),
            ("verify", "事后核验"),
            ("ledger_sync", "全量覆盖"),
        ):
            checks.append(_check(key, label, "warn", "台账暂无任何预测行"))
        return _summarize("market_ledger", checks, metrics=metrics)

    target_date = str(latest["target_date"])
    metrics["target_date"] = target_date
    metrics["rows"] = int(latest["n"] or 0)

    rows = conn.execute(
        "SELECT stock_code, as_of_date, target_date, predicted_at, anchor_close, "
        "pred_open, pred_high, pred_low, pred_close, engine_tier, actual_close, "
        "unavailable_reason FROM next_day_forecasts WHERE target_date = ?",
        (target_date,),
    ).fetchall()

    history = conn.execute(
        "SELECT COUNT(*) AS total, "
        "SUM(CASE WHEN actual_close IS NOT NULL THEN 1 ELSE 0 END) AS verified "
        "FROM next_day_forecasts WHERE target_date < ? AND unavailable_reason IS NULL",
        (clock.date().isoformat(),),
    ).fetchone()
    conn.close()

    sizes = [int(latest["n"] or 0), len(rows)]
    metrics["rows"] = max(sizes)

    # 2) 样本量（批处理运行中 / 目标日未开盘的宽限窗口内暂缓判定，避免把
    #    「正在生成」误报成 fail 并触发无意义的重建修复）
    min_rows = metrics["min_rows"]
    cohort_state, cohort_note = ("settled", "")
    if metrics["rows"] < min_rows:
        cohort_state, cohort_note = _cohort_state(target_date, clock)
    metrics["cohort_state"] = cohort_state
    if cohort_state in ("running", "grace"):
        check = _check(
            "cohort", "样本量", "warn",
            f"目标日 {target_date} 仅 {metrics['rows']} 只（下限 {min_rows}）；{cohort_note}",
        )
        check["state"] = cohort_state
        checks.append(check)
    elif metrics["rows"] < min_rows * 0.6:
        checks.append(
            _check("cohort", "样本量", "fail", f"目标日 {target_date} 仅 {metrics['rows']} 只，低于下限 {min_rows}")
        )
    elif metrics["rows"] < min_rows:
        checks.append(
            _check("cohort", "样本量", "warn", f"目标日 {target_date} {metrics['rows']} 只，低于下限 {min_rows}")
        )
    else:
        checks.append(
            _check("cohort", "样本量", "ok", f"目标日 {target_date} {metrics['rows']} 只（下限 {min_rows}）")
        )

    # 3) 字段完整性（四价 + 锚点）
    missing = 0
    for row in rows:
        for key in ("anchor_close", "pred_open", "pred_high", "pred_low", "pred_close"):
            value = row[key]
            if value is None or float(value) <= 0:
                missing += 1
                break
    missing_pct = _pct(missing, len(rows))
    if missing_pct > 10:
        checks.append(_check("fields", "字段完整性", "fail", f"{missing} 只四价/锚点缺失（{missing_pct}%）"))
    elif missing_pct > 0.5:
        checks.append(_check("fields", "字段完整性", "warn", f"{missing} 只四价/锚点缺失（{missing_pct}%）"))
    else:
        checks.append(_check("fields", "字段完整性", "ok", f"四价/锚点齐全（缺失 {missing} 只）"))

    # 4) 时间戳有效性：predicted_at 可解析，且落在 [as_of_date, target_date] 区间
    unparsed = 0
    reversed_ts = 0
    for row in rows:
        predicted_at = _parse_dt(row["predicted_at"])
        if predicted_at is None:
            unparsed += 1
            continue
        if str(row["as_of_date"] or "") > predicted_at.date().isoformat() or (
            predicted_at.date().isoformat() > str(row["target_date"] or "")
        ):
            reversed_ts += 1
    if unparsed or reversed_ts:
        level = "fail" if unparsed else "warn"
        checks.append(
            _check(
                "timestamps",
                "时间戳",
                level,
                f"不可解析 {unparsed} 行 / 时序颠倒 {reversed_ts} 行",
            )
        )
    else:
        checks.append(_check("timestamps", "时间戳", "ok", "predicted_at 全部可解析且介于锚点日与目标日之间"))

    # 5) 新鲜度（跨周末/节假日按工作日计）
    last_at = _parse_dt(latest["last_at"])
    gap = _weekday_gap(last_at, clock) if last_at else 999
    if gap > 3:
        checks.append(_check("freshness", "新鲜度", "fail", f"最近写入 {latest['last_at']}，已跨 {gap} 个交易日"))
    elif gap > 2:
        checks.append(_check("freshness", "新鲜度", "warn", f"最近写入 {latest['last_at']}，已跨 {gap} 个交易日"))
    else:
        checks.append(_check("freshness", "新鲜度", "ok", f"最近写入 {latest['last_at']}（跨 {gap} 个交易日）"))

    # 6) 来源分层：engine_tier 为空的行无法判断可信度
    no_tier = sum(1 for row in rows if not str(row["engine_tier"] or "").strip())
    tier_pct = _pct(no_tier, len(rows))
    if tier_pct > 10:
        checks.append(_check("tier", "来源分层", "fail", f"{no_tier} 行缺 engine_tier（{tier_pct}%）"))
    elif tier_pct > 1:
        checks.append(_check("tier", "来源分层", "warn", f"{no_tier} 行缺 engine_tier（{tier_pct}%）"))
    else:
        checks.append(_check("tier", "来源分层", "ok", f"engine_tier 齐全（缺失 {no_tier} 行）"))

    # 7) 四价大小关系
    bad_order = 0
    for row in rows:
        open_px, high_px, low_px, close_px = (
            row["pred_open"], row["pred_high"], row["pred_low"], row["pred_close"]
        )
        if None in (open_px, high_px, low_px, close_px):
            continue
        if float(high_px) + 1e-6 < max(float(open_px), float(close_px)) or float(low_px) - 1e-6 > min(
            float(open_px), float(close_px)
        ):
            bad_order += 1
    order_pct = _pct(bad_order, len(rows))
    if order_pct > 2:
        checks.append(_check("price_order", "四价大小关系", "fail", f"{bad_order} 行 high/low 包不住 open/close（{order_pct}%）"))
    elif bad_order:
        checks.append(_check("price_order", "四价大小关系", "warn", f"{bad_order} 行 high/low 包不住 open/close（{order_pct}%）"))
    else:
        checks.append(_check("price_order", "四价大小关系", "ok", "high ≥ max(open,close)、low ≤ min(open,close)"))

    # 8) 振幅合理性（超过板块涨跌停容忍上限视为异常）
    bad_amp = 0
    for row in rows:
        anchor, high_px, low_px = row["anchor_close"], row["pred_high"], row["pred_low"]
        if None in (anchor, high_px, low_px) or float(anchor) <= 0:
            continue
        if (float(high_px) - float(low_px)) / float(anchor) * 100.0 > MAX_AMPLITUDE_PCT:
            bad_amp += 1
    amp_pct = _pct(bad_amp, len(rows))
    if amp_pct > 2:
        checks.append(_check("amplitude", "振幅合理性", "fail", f"{bad_amp} 行振幅 > {MAX_AMPLITUDE_PCT}%（{amp_pct}%）"))
    elif bad_amp:
        checks.append(_check("amplitude", "振幅合理性", "warn", f"{bad_amp} 行振幅 > {MAX_AMPLITUDE_PCT}%（{amp_pct}%）"))
    else:
        checks.append(_check("amplitude", "振幅合理性", "ok", f"全部振幅 ≤ {MAX_AMPLITUDE_PCT}%"))

    # 9) 事后核验：历史目标日的真实四价是否已回填
    total_hist = int(history["total"] or 0) if history else 0
    verified_hist = int(history["verified"] or 0) if history else 0
    if total_hist:
        verified_pct = _pct(verified_hist, total_hist)
        metrics["verified_pct"] = verified_pct
        pending_pct = round(100.0 - verified_pct, 2)
        if pending_pct > 50:
            checks.append(_check("verify", "事后核验", "fail", f"{total_hist - verified_hist}/{total_hist} 行历史目标日未回填实际（{pending_pct}%）"))
        elif pending_pct > 20:
            checks.append(_check("verify", "事后核验", "warn", f"{total_hist - verified_hist}/{total_hist} 行待回填（{pending_pct}%）"))
        else:
            checks.append(_check("verify", "事后核验", "ok", f"历史目标日已核验 {verified_hist}/{total_hist}"))
    else:
        checks.append(_check("verify", "事后核验", "ok", "暂无需要核验的历史目标日"))

    # 10) 与全量四价产物的目标日覆盖比对
    payload = _load_prediction_payload()
    items = payload.get("items") or {}
    artifact_targets = (payload.get("coverage") or {}).get("target_dates") or {}
    artifact_rows = 0
    if isinstance(items, dict):
        artifact_rows = sum(
            1 for item in items.values() if str((item or {}).get("target_date") or "")[:10] == target_date
        )
    if not artifact_rows:
        checks.append(_check("ledger_sync", "全量覆盖", "ok", "无同目标日全量产物，跳过覆盖比对"))
        metrics["sync_pct"] = None
    else:
        sync_pct = _pct(metrics["rows"], artifact_rows)
        metrics["sync_pct"] = sync_pct
        if target_date not in artifact_targets:
            checks.append(_check("ledger_sync", "全量覆盖", "warn", f"全量产物目标日不含 {target_date}"))
        elif sync_pct < 90:
            checks.append(_check("ledger_sync", "全量覆盖", "fail", f"台账 {metrics['rows']} 行 / 产物 {artifact_rows} 行（{sync_pct}%）"))
        elif sync_pct < 95:
            checks.append(_check("ledger_sync", "全量覆盖", "warn", f"台账 {metrics['rows']} 行 / 产物 {artifact_rows} 行（{sync_pct}%）"))
        else:
            checks.append(_check("ledger_sync", "全量覆盖", "ok", f"台账 {metrics['rows']} 行 / 产物 {artifact_rows} 行（{sync_pct}%）"))

    return _summarize("market_ledger", checks, metrics=metrics)


# ---------------------------------------------------------------------------
# 模块二：下一交易日预测（data/next_day_four_price_all.json + 台账同目标日覆盖）
# ---------------------------------------------------------------------------
def check_next_day_prediction(*, now: Optional[datetime] = None) -> Dict[str, Any]:
    """对「下一交易日预测」做 10 项验收。"""
    clock = now or _now()
    payload = _load_prediction_payload()
    items: Dict[str, Any] = payload.get("items") or {}
    coverage: Dict[str, Any] = payload.get("coverage") or {}
    generated_at = _parse_dt(payload.get("generated_at"))
    metrics: Dict[str, Any] = {
        "items": len(items),
        "generated_at": payload.get("generated_at"),
        "target_date": coverage.get("expected_target_date"),
        "coverage_pct": coverage.get("coverage_pct"),
        "failed": len(coverage.get("failed_codes") or []),
        "degraded": len(coverage.get("degraded_codes") or []),
        "ledger_rows": None,
    }
    checks: List[Dict[str, Any]] = []

    # 1) 产物存在且可解析
    if not items or generated_at is None:
        detail = "全量四价产物缺失或不可解析" if not items else "generated_at 不可解析"
        checks.append(_check("artifact", "产物可用", "fail", detail))
        for key, label in (
            ("coverage", "覆盖率"),
            ("failed", "失败清单"),
            ("target", "目标日一致"),
            ("fields", "字段完整性"),
            ("order", "四价大小关系"),
            ("amplitude", "振幅合理性"),
            ("degraded", "降级占比"),
            ("freshness", "新鲜度"),
            ("ledger_sync", "台账同步"),
        ):
            checks.append(_check(key, label, "fail", "产物不可用，无法验收"))
        return _summarize("next_day_prediction", checks, metrics=metrics)
    checks.append(
        _check("artifact", "产物可用", "ok", f"{len(items)} 只，生成于 {payload.get('generated_at')}")
    )

    # 2) 覆盖率
    coverage_pct = float(coverage.get("coverage_pct") or 0.0)
    metrics["coverage_pct"] = coverage_pct
    if coverage_pct < 80:
        checks.append(_check("coverage", "覆盖率", "fail", f"覆盖率 {coverage_pct}%（请求 {coverage.get('requested')} 只）"))
    elif coverage_pct < 95:
        checks.append(_check("coverage", "覆盖率", "warn", f"覆盖率 {coverage_pct}%"))
    else:
        checks.append(_check("coverage", "覆盖率", "ok", f"覆盖率 {coverage_pct}%"))

    # 3) 失败清单
    requested = int(coverage.get("requested") or len(items) or 0)
    failed = len(coverage.get("failed_codes") or [])
    failed_pct = _pct(failed, requested)
    if failed_pct > 5:
        checks.append(_check("failed", "失败清单", "fail", f"{failed}/{requested} 只失败（{failed_pct}%）"))
    elif failed:
        checks.append(_check("failed", "失败清单", "warn", f"{failed}/{requested} 只失败（{failed_pct}%）"))
    else:
        checks.append(_check("failed", "失败清单", "ok", "无失败标的"))

    # 4) 目标日一致 + 锚点不陈旧
    expected = coverage.get("expected_target_date")
    target_dates = coverage.get("target_dates") or {}
    stale = int(coverage.get("stale_anchor") or 0)
    if not expected:
        checks.append(_check("target", "目标日一致", "warn", "产物未声明 expected_target_date"))
    elif set(target_dates) != {str(expected)}:
        checks.append(
            _check("target", "目标日一致", "warn", f"产物目标日分布 {sorted(target_dates)} ≠ 期望 {expected}")
        )
    elif stale:
        checks.append(_check("target", "目标日一致", "warn", f"{stale} 只锚点日陈旧，未跟上最新交易日"))
    else:
        checks.append(_check("target", "目标日一致", "ok", f"全部预测目标日 {expected}，锚点无陈旧"))

    # 5) 字段完整性
    missing = 0
    for raw in items.values():
        row = raw or {}
        for key in ("open", "high", "low", "close", "prev_close"):
            value = row.get(key)
            if not isinstance(value, (int, float)) or float(value) <= 0:
                missing += 1
                break
    missing_pct = _pct(missing, len(items))
    if missing_pct > 5:
        checks.append(_check("fields", "字段完整性", "fail", f"{missing} 只字段缺失（{missing_pct}%）"))
    elif missing:
        checks.append(_check("fields", "字段完整性", "warn", f"{missing} 只字段缺失（{missing_pct}%）"))
    else:
        checks.append(_check("fields", "字段完整性", "ok", "四价 + 前收全部齐全"))

    # 6) 四价大小关系
    bad_order = 0
    for raw in items.values():
        row = raw or {}
        try:
            open_px = float(row.get("open"))
            high_px = float(row.get("high"))
            low_px = float(row.get("low"))
            close_px = float(row.get("close"))
        except (TypeError, ValueError):
            continue
        if high_px + 1e-6 < max(open_px, close_px) or low_px - 1e-6 > min(open_px, close_px):
            bad_order += 1
    order_pct = _pct(bad_order, len(items))
    if order_pct > 2:
        checks.append(_check("order", "四价大小关系", "fail", f"{bad_order} 只 high/low 包不住 open/close（{order_pct}%）"))
    elif bad_order:
        checks.append(_check("order", "四价大小关系", "warn", f"{bad_order} 只 high/low 包不住 open/close"))
    else:
        checks.append(_check("order", "四价大小关系", "ok", "high/low 包络全部合法"))

    # 7) 振幅合理性
    bad_amp = 0
    for raw in items.values():
        row = raw or {}
        try:
            anchor = float(row.get("prev_close"))
            high_px = float(row.get("high"))
            low_px = float(row.get("low"))
        except (TypeError, ValueError):
            continue
        if anchor > 0 and (high_px - low_px) / anchor * 100.0 > MAX_AMPLITUDE_PCT:
            bad_amp += 1
    amp_pct = _pct(bad_amp, len(items))
    if amp_pct > 2:
        checks.append(_check("amplitude", "振幅合理性", "fail", f"{bad_amp} 只振幅 > {MAX_AMPLITUDE_PCT}%（{amp_pct}%）"))
    elif bad_amp:
        checks.append(_check("amplitude", "振幅合理性", "warn", f"{bad_amp} 只振幅 > {MAX_AMPLITUDE_PCT}%"))
    else:
        checks.append(_check("amplitude", "振幅合理性", "ok", f"全部振幅 ≤ {MAX_AMPLITUDE_PCT}%"))

    # 8) 降级占比（新股上市先验等非引擎档）
    degraded = len(coverage.get("degraded_codes") or [])
    degraded_pct = _pct(degraded, len(items))
    max_degraded = _env_float("ACCEPTANCE_PRED_DEGRADED_MAX_PCT", 10.0, maximum=100.0)
    if degraded_pct > max_degraded * 2:
        checks.append(_check("degraded", "降级占比", "fail", f"{degraded} 只降级（{degraded_pct}%，上限 {max_degraded}%）"))
    elif degraded_pct > max_degraded:
        checks.append(_check("degraded", "降级占比", "warn", f"{degraded} 只降级（{degraded_pct}%，上限 {max_degraded}%）"))
    else:
        checks.append(_check("degraded", "降级占比", "ok", f"降级 {degraded} 只（{degraded_pct}%）"))

    # 9) 新鲜度
    max_gap = _env_int("ACCEPTANCE_PRED_MAX_GAP_DAYS", 2, minimum=0)
    gap = _weekday_gap(generated_at, clock)
    if gap > max_gap + 1:
        checks.append(_check("freshness", "新鲜度", "fail", f"产物生成于 {payload.get('generated_at')}，已跨 {gap} 个交易日"))
    elif gap > max_gap:
        checks.append(_check("freshness", "新鲜度", "warn", f"产物生成于 {payload.get('generated_at')}，已跨 {gap} 个交易日"))
    else:
        checks.append(_check("freshness", "新鲜度", "ok", f"产物生成于 {payload.get('generated_at')}（跨 {gap} 个交易日）"))

    # 10) 台账同步：同目标日的台账落库率
    ledger_target = str(expected or "")
    ledger_rows = _ledger_row_count(ledger_target) if ledger_target else 0
    metrics["ledger_rows"] = ledger_rows
    if not ledger_target:
        checks.append(_check("ledger_sync", "台账同步", "warn", "无目标日，无法比对台账"))
    else:
        sync_pct = _pct(ledger_rows, len(items))
        if sync_pct < 90:
            checks.append(_check("ledger_sync", "台账同步", "fail", f"目标日 {ledger_target} 台账 {ledger_rows}/{len(items)} 只（{sync_pct}%）"))
        elif sync_pct < 95:
            checks.append(_check("ledger_sync", "台账同步", "warn", f"目标日 {ledger_target} 台账 {ledger_rows}/{len(items)} 只（{sync_pct}%）"))
        else:
            checks.append(_check("ledger_sync", "台账同步", "ok", f"目标日 {ledger_target} 台账覆盖 {ledger_rows}/{len(items)} 只（{sync_pct}%）"))

    return _summarize("next_day_prediction", checks, metrics=metrics)


def check_module(module: str, *, now: Optional[datetime] = None) -> Dict[str, Any]:
    if module == "market_ledger":
        return check_market_ledger(now=now)
    if module == "next_day_prediction":
        return check_next_day_prediction(now=now)
    raise ValueError(f"unknown acceptance module: {module}")
