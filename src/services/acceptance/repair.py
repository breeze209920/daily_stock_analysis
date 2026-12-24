# -*- coding: utf-8 -*-
"""模块自动验收的修复动作。

设计约束
    1. **幂等**：补写台账走 ``record_items_to_ledger``（``(code, target_date)`` 幂等），
       事后核验走 ``verify_pending``（只回填 actual_*），重复执行不会产生脏数据；
    2. **有闸**：全量重算（``build_all``）代价高，必须受 ``ACCEPTANCE_AUTO_REBUILD``
       与冷却时间双重限制，冷却期内只记录 ``skipped``，不阻塞下一轮验收；
    3. **可审计**：每个动作返回 ``{key, action, ok, skipped, detail}``，由 runner 落盘。
"""

from __future__ import annotations

import logging
import os
import threading
from datetime import datetime
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

#: 全量重算的冷却：同一模块两次重算至少间隔这么久（默认 1 小时）。
_DEFAULT_REBUILD_COOLDOWN = 3600
_rebuild_lock = threading.Lock()
_last_rebuild_at: Dict[str, Optional[datetime]] = {"next_day_prediction": None}


def _action(
    key: str,
    action: str,
    *,
    ok: bool = True,
    skipped: bool = False,
    detail: str = "",
) -> Dict[str, Any]:
    return {"key": key, "action": action, "ok": ok, "skipped": skipped, "detail": detail}


def _problem_keys(check: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """非 ok 且需要修复的问题项。

    ``state`` 为 ``running`` / ``grace`` 的检查属于「暂缓判定」（批处理运行中或
    目标日未开盘），不是真实故障，不能触发补写/重建等修复动作。
    """
    return {
        item["key"]: item
        for item in (check.get("checks") or [])
        if item.get("level")
        and item["level"] != "ok"
        and item.get("state") not in ("running", "grace")
    }


def _auto_rebuild_enabled() -> bool:
    return os.getenv("ACCEPTANCE_AUTO_REBUILD", "true").strip().lower() in ("1", "true", "yes", "on")


def _rebuild_cooldown_seconds() -> int:
    try:
        return max(60, int(os.getenv("ACCEPTANCE_REBUILD_COOLDOWN_SECONDS", "") or _DEFAULT_REBUILD_COOLDOWN))
    except (TypeError, ValueError):
        return _DEFAULT_REBUILD_COOLDOWN


# ---------------------------------------------------------------------------
# 全市场台账
# ---------------------------------------------------------------------------
def _ensure_ledger_schema() -> Dict[str, Any]:
    try:
        from src.services.kronos.next_day_ledger import ensure_schema

        ensure_schema()
        return _action("db_open", "ensure_schema", detail="台账库/表结构已就绪")
    except Exception as exc:  # noqa: BLE001 - 修复失败要留在审计里
        return _action("db_open", "ensure_schema", ok=False, detail=f"建库失败：{exc}")


def _backfill_ledger_from_artifact() -> Dict[str, Any]:
    """用已生成的全量四价补齐台账缺失行（不重新推理，代价可控）。"""
    try:
        from src.services.quant.next_day_four_price_all import load_all, record_items_to_ledger

        items = load_all() or {}
        if not items:
            return _action(
                "ledger_sync", "backfill_from_artifact", ok=False, skipped=True, detail="无全量四价产物可补写"
            )
        result = record_items_to_ledger(items)
        return _action(
            "ledger_sync",
            "backfill_from_artifact",
            detail=(
                f"全量 {result.get('total', 0)} 只：新增/更新 {result.get('written', 0)} 行，"
                f"跳过 {result.get('skipped', 0)} 行"
            ),
        )
    except Exception as exc:  # noqa: BLE001
        return _action("ledger_sync", "backfill_from_artifact", ok=False, detail=f"补写失败：{exc}")


def _verify_pending_actuals() -> Dict[str, Any]:
    """回填历史目标日的真实四价（事后核验），让"核验率"这条验收项能自愈。

    为什么不用 ``verify_pending()``：它按 id 分页扫完**所有**待核验行（当前 7k+），
    每 10 分钟一轮会把仓库打满。这里只处理 ``target_date < 今天``、且仓库已有该日
    日线的行，并按轮次限额（``ACCEPTANCE_VERIFY_LIMIT``，默认 200 行）逐步收敛。
    """
    from src.db.sqlite_connect import connect_sqlite

    try:
        budget = max(1, int(os.getenv("ACCEPTANCE_VERIFY_LIMIT", "") or 200))
    except (TypeError, ValueError):
        budget = 200

    try:
        from src.services.kronos.next_day_ledger import (
            ledger_db_path,
            verify_one,
            warehouse_bar_count,
        )

        path = ledger_db_path()
        if not path.exists():
            return _action("verify", "verify_pending", ok=False, skipped=True, detail="台账库不存在")
        conn = connect_sqlite(path, timeout=5, readonly=True, row_factory=True)
        try:
            rows = conn.execute(
                "SELECT stock_code, target_date FROM next_day_forecasts "
                "WHERE actual_close IS NULL AND unavailable_reason IS NULL AND target_date < ? "
                "ORDER BY target_date, id LIMIT ?",
                (datetime.now().date().isoformat(), budget),
            ).fetchall()
        finally:
            conn.close()

        if not rows:
            return _action("verify", "verify_pending", detail="无待回填的历史行")

        ready_days: Dict[str, bool] = {}
        filled = 0
        skipped_days = set()
        for row in rows:
            day = str(row["target_date"])
            if day not in ready_days:
                try:
                    ready_days[day] = bool(warehouse_bar_count(day))
                except Exception:  # noqa: BLE001 - 仓库不可用则本轮跳过该日
                    ready_days[day] = False
            if not ready_days[day]:
                skipped_days.add(day)
                continue
            if verify_one(row["stock_code"], day):
                filled += 1
        detail = f"本轮回填实际四价 {filled} 行（预算 {budget} 行）"
        if skipped_days:
            detail += f"；仓库无日线跳过：{', '.join(sorted(skipped_days))}"
        return _action("verify", "verify_pending", detail=detail)
    except Exception as exc:  # noqa: BLE001
        return _action("verify", "verify_pending", ok=False, detail=f"回填核验失败：{exc}")


def repair_market_ledger(check: Dict[str, Any]) -> List[Dict[str, Any]]:
    problems = _problem_keys(check)
    actions: List[Dict[str, Any]] = []

    if "db_open" in problems:
        actions.append(_ensure_ledger_schema())

    # 样本量 / 字段 / 来源分层 / 与产物不同步：都优先用"已有产物补写台账"来修
    if set(problems) & {"cohort", "fields", "tier", "ledger_sync"}:
        actions.append(_backfill_ledger_from_artifact())

    if "verify" in problems:
        actions.append(_verify_pending_actuals())

    return actions


# ---------------------------------------------------------------------------
# 下一交易日预测
# ---------------------------------------------------------------------------
def _sync_predictions_to_ledger() -> Dict[str, Any]:
    try:
        from src.services.quant.next_day_four_price_all import load_all, record_items_to_ledger

        items = load_all() or {}
        if not items:
            return _action("ledger_sync", "sync_to_ledger", ok=False, skipped=True, detail="无产物可同步")
        result = record_items_to_ledger(items)
        return _action(
            "ledger_sync",
            "sync_to_ledger",
            detail=f"全量 {result.get('total', 0)} 只 → 台账新增/更新 {result.get('written', 0)} 行",
        )
    except Exception as exc:  # noqa: BLE001
        return _action("ledger_sync", "sync_to_ledger", ok=False, detail=f"同步失败：{exc}")


def _failed_codes(payload: Optional[Dict[str, Any]] = None) -> List[str]:
    from src.services.quant.next_day_four_price_all import load_payload

    data = payload if payload is not None else (load_payload() or {})
    rows = (data.get("coverage") or {}).get("failed_codes") or []
    codes = []
    for row in rows:
        code = row.get("code") if isinstance(row, dict) else row
        if code:
            codes.append(str(code))
    return codes


def _rebuild_predictions(problems: Dict[str, Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """重新生成次日四价；全量重算受冷却与开关约束，只有失败清单可单独补跑。"""
    if not _auto_rebuild_enabled():
        return _action(
            "artifact",
            "rebuild_predictions",
            ok=False,
            skipped=True,
            detail="ACCEPTANCE_AUTO_REBUILD=false，未触发重算",
        )

    cooldown = _rebuild_cooldown_seconds()
    with _rebuild_lock:
        last = _last_rebuild_at.get("next_day_prediction")
        now = datetime.now()
        if last is not None and (now - last).total_seconds() < cooldown:
            remain = int(cooldown - (now - last).total_seconds())
            return _action(
                "artifact",
                "rebuild_predictions",
                ok=False,
                skipped=True,
                detail=f"冷却中，{remain}s 后可再次重算",
            )
        _last_rebuild_at["next_day_prediction"] = now

    try:
        from src.services.quant.next_day_four_price_all import build_all

        codes = _failed_codes()
        only_failed = set(problems) == {"failed"} and bool(codes)
        if only_failed:
            result = build_all(codes=codes, record_ledger=True)
            scope = f"失败清单 {len(codes)} 只"
        else:
            result = build_all(record_ledger=True)
            scope = "全市场"
        coverage = (result or {}).get("coverage") or {}
        detail = (
            f"{scope}重算：成功 {coverage.get('succeeded', 0)}/{coverage.get('requested', 0)} 只，"
            f"覆盖 {coverage.get('coverage_pct', 0)}%"
        )
        ok = int(coverage.get("succeeded") or 0) > 0
        return _action("artifact", "rebuild_predictions", ok=ok, detail=detail)
    except Exception as exc:  # noqa: BLE001
        with _rebuild_lock:
            _last_rebuild_at["next_day_prediction"] = None
        return _action("artifact", "rebuild_predictions", ok=False, detail=f"重算失败：{exc}")


def repair_next_day_prediction(check: Dict[str, Any]) -> List[Dict[str, Any]]:
    problems = _problem_keys(check)
    actions: List[Dict[str, Any]] = []

    if set(problems) & {"artifact", "coverage", "failed", "target", "freshness"}:
        action = _rebuild_predictions(problems)
        if action:
            actions.append(action)

    if "ledger_sync" in problems and "artifact" not in problems:
        actions.append(_sync_predictions_to_ledger())

    return actions
