# -*- coding: utf-8 -*-
"""模块自动验收闭环的判定标准与自愈回归（不触网）。

覆盖点
    1. 两个模块各自 10 项验收的 ok / warn / fail 分级；
    2. 缺库、缺列、缺产物这类「不可用」必须在自检里显性化；
    3. 修复动作：建库 + 用全量产物补写台账；
    4. 审计：before / repairs / after 全部落 JSONL，可按倒序读回；
    5. 总开关关闭时人工触发不产生任何后台任务。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta

import pytest

from src.services import acceptance
from src.services.acceptance import checks as checks_mod
from src.services.acceptance import runner as runner_mod

NOW = datetime(2026, 10, 28, 20, 0, 0)
TARGET = "2026-10-29"
AS_OF = "2026-10-28"
HIST = "2026-10-16"


@pytest.fixture(autouse=True)
def _isolate(tmp_path, monkeypatch):
    """隔离台账 / 产物 / 审计目录，避免读写本机真实数据。"""
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(tmp_path / "ledger.db"))
    monkeypatch.setenv("NEXT_DAY_FOUR_PRICE_ALL_PATH", str(tmp_path / "four_price.json"))
    monkeypatch.setenv("ACCEPTANCE_DATA_DIR", str(tmp_path / "acceptance_data"))
    monkeypatch.setattr(runner_mod, "_STATUS_CACHE", {})
    monkeypatch.setattr(runner_mod, "_LAST_RUN_AT", {})
    # 隔离真实批处理进程：默认视为没有批处理在跑，避免测试结果依赖机器上是否有任务存活
    monkeypatch.setattr(checks_mod, "_batch_job_running", lambda: None)
    monkeypatch.delenv("ACCEPTANCE_COHORT_GRACE_UNTIL", raising=False)
    yield
    runner_mod._RUNNING.clear()


def _create_ledger(rows, *, ensure=True):
    from src.services.kronos.next_day_ledger import ensure_schema

    if ensure:
        ensure_schema()
    import os

    path = os.environ["KRONOS_NEXT_DAY_LEDGER_PATH"]
    conn = sqlite3.connect(path)
    conn.executemany(
        "INSERT INTO next_day_forecasts (stock_code, stock_name, as_of_date, target_date, "
        "predicted_at, anchor_close, shrink_k, pred_open, pred_high, pred_low, pred_close, "
        "engine_tier, actual_close, verified_at, unavailable_reason, created_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        rows,
    )
    conn.commit()
    conn.close()


def _cohort(count, *, target=TARGET, as_of=AS_OF, predicted_at="2026-10-28T19:35:00", tier="engine"):
    return [
        (
            f"60{i:04d}", f"样本{i}", as_of, target, predicted_at,
            10.0, 1.0, 10.0, 10.4, 9.8, 10.2,
            tier, None, None, None, predicted_at,
        )
        for i in range(count)
    ]


def _write_artifact(count, *, generated_at="2026-10-28T19:35:57", target=TARGET,
                    coverage_pct=100.0, failed=0, degraded=0):
    import os

    items = {
        f"60{i:04d}": {
            "code": f"60{i:04d}", "name": f"样本{i}",
            "open": 10.0, "high": 10.4, "low": 9.8, "close": 10.2, "prev_close": 10.0,
            "source": "engine", "as_of_date": AS_OF, "target_date": target,
        }
        for i in range(count)
    }
    payload = {
        "generated_at": generated_at,
        "items": items,
        "coverage": {
            "requested": count,
            "succeeded": count - failed,
            "coverage_pct": coverage_pct,
            "failed_codes": [{"code": f"60{i:04d}", "reason": "no_data"} for i in range(failed)],
            "degraded_codes": [f"60{i:04d}" for i in range(degraded)],
            "target_dates": {target: count - failed},
            "expected_target_date": target,
            "stale_anchor": 0,
        },
    }
    path = os.environ["NEXT_DAY_FOUR_PRICE_ALL_PATH"]
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)
    return payload


def _by_key(check):
    return {item["key"]: item for item in check["checks"]}


# ---------------------------------------------------------------------------
# 自检：全市场台账
# ---------------------------------------------------------------------------
def test_market_ledger_all_green():
    _create_ledger(_cohort(3200) + [
        ("600001", "历史甲", "2026-10-15", HIST, "2026-10-15T19:30:00",
         10.0, 1.0, 10.0, 10.3, 9.9, 10.1, "engine", 10.05, "2026-10-16T19:00:00", None, "2026-10-15T19:30:00"),
    ])
    _write_artifact(3200)

    out = checks_mod.check_market_ledger(now=NOW)

    assert out["module"] == "market_ledger" and out["label"] == "全市场台账"
    assert out["status"] == "ok"
    assert out["total"] == 10 and out["passed"] == 10
    assert out["summary"] == "10 项：10 通过 / 0 告警 / 0 未通过"
    by_key = _by_key(out)
    assert by_key["cohort"]["level"] == "ok" and "3200 只" in by_key["cohort"]["detail"]
    assert by_key["ledger_sync"]["level"] == "ok"
    assert by_key["verify"]["level"] == "ok"
    assert all(item["label"] and item["detail"] for item in out["checks"])


def test_market_ledger_missing_db_is_fail_not_silent():
    out = checks_mod.check_market_ledger(now=NOW)

    assert out["status"] == "fail" and out["total"] == 10 and out["fail"] == 10
    assert _by_key(out)["db_open"]["level"] == "fail"
    assert "台账库不可用" in _by_key(out)["db_open"]["detail"]
    # 库不可用时其余 9 项也必须逐条给出结论，而不是整块消失
    assert all(item["level"] == "fail" for item in out["checks"])


def test_market_ledger_detects_missing_fields_and_bad_order():
    rows = _cohort(10)
    # 3/10 只 high 包不住 open/close → 30% > 2% → fail
    rows[0] = (rows[0][0], "坏序", AS_OF, TARGET, "2026-10-28T19:35:00",
               10.0, 1.0, 10.0, 9.5, 9.4, 10.2, "engine", None, None, None, "x")
    rows[1] = (rows[1][0], "坏序2", AS_OF, TARGET, "2026-10-28T19:35:00",
               10.0, 1.0, 10.0, 9.5, 9.4, 10.2, "engine", None, None, None, "x")
    rows[2] = (rows[2][0], "坏序3", AS_OF, TARGET, "2026-10-28T19:35:00",
               10.0, 1.0, 10.0, 9.5, 9.4, 10.2, "engine", None, None, None, "x")
    # 2/10 只缺锚点/四价 → 20% > 10% → fail
    rows[3] = (rows[3][0], "缺价", AS_OF, TARGET, "2026-10-28T19:35:00",
               0.0, 1.0, None, None, None, None, "engine", None, None, None, "x")
    rows[4] = (rows[4][0], "缺价2", AS_OF, TARGET, "2026-10-28T19:35:00",
               0.0, 1.0, None, None, None, None, "engine", None, None, None, "x")
    # 1 只缺来源分层 → 10% 未超 fail 阈值（>10 才 fail），应为 warn 边界之外
    _create_ledger(rows)
    _write_artifact(10, coverage_pct=60.0, failed=4)

    out = checks_mod.check_market_ledger(now=NOW)
    by_key = _by_key(out)

    assert out["status"] == "fail"
    assert by_key["price_order"]["level"] == "fail" and "包不住" in by_key["price_order"]["detail"]
    assert by_key["fields"]["level"] == "fail" and "缺失" in by_key["fields"]["detail"]
    assert by_key["cohort"]["level"] == "fail"           # 10 只远低于下限 3000
    assert by_key["ledger_sync"]["level"] == "ok"        # 台账 10 行 / 产物 10 行


def test_market_ledger_reports_timestamp_anomaly():
    rows = _cohort(5)
    # predicted_at 早于锚点日 → 时序颠倒（warn）；不可解析 → fail
    rows[0] = (rows[0][0], "倒挂", AS_OF, TARGET, "2026-10-20T19:35:00",
               10.0, 1.0, 10.0, 10.4, 9.8, 10.2, "engine", None, None, None, "x")
    rows[1] = (rows[1][0], "坏时间", AS_OF, TARGET, "not-a-date",
               10.0, 1.0, 10.0, 10.4, 9.8, 10.2, "engine", None, None, None, "x")
    _create_ledger(rows)

    by_key = _by_key(checks_mod.check_market_ledger(now=NOW))

    assert by_key["timestamps"]["level"] == "fail"
    assert "不可解析 1 行" in by_key["timestamps"]["detail"]
    assert "时序颠倒 1 行" in by_key["timestamps"]["detail"]


# ---------------------------------------------------------------------------
# 样本量 running / grace 态
# ---------------------------------------------------------------------------
def test_market_ledger_cohort_running_state_defers_fail(monkeypatch):
    """批处理存活时样本不足只报 running/warn，不判 fail 且不触发补写修复。"""
    _create_ledger(_cohort(10))
    _write_artifact(10)
    monkeypatch.setattr(checks_mod, "_batch_job_running", lambda: ("12345", 300.0))

    out = checks_mod.check_market_ledger(now=NOW)
    by_key = _by_key(out)

    assert out["status"] == "warn"
    assert out["fail"] == 0 and out["deferred"] == 1
    assert out["metrics"]["cohort_state"] == "running"
    assert by_key["cohort"]["level"] == "warn"
    assert by_key["cohort"]["state"] == "running"
    assert "批处理运行中" in by_key["cohort"]["detail"] and "12345" in by_key["cohort"]["detail"]
    # running/grace 不属于可修复问题，不应触发全量补写
    from src.services.acceptance import repair as repair_mod

    assert "cohort" not in repair_mod._problem_keys(out)


def test_market_ledger_cohort_grace_before_open_then_fail_after_open(monkeypatch):
    """目标日=今天且未开盘 → grace；开盘后仍不足 → fail。"""
    rows = _cohort(10, target="2026-10-29", as_of="2026-10-28",
                   predicted_at="2026-10-28T22:00:00")
    _create_ledger(rows)

    before_open = checks_mod.check_market_ledger(now=datetime(2026, 10, 29, 3, 0, 0))
    by_key = _by_key(before_open)
    assert before_open["status"] == "warn" and before_open["deferred"] == 1
    assert by_key["cohort"]["level"] == "warn"
    assert by_key["cohort"]["state"] == "grace"
    assert "尚未开盘" in by_key["cohort"]["detail"]

    after_open = checks_mod.check_market_ledger(now=datetime(2026, 10, 29, 10, 0, 0))
    by_key = _by_key(after_open)
    assert after_open["status"] == "fail" and after_open["deferred"] == 0
    assert by_key["cohort"]["level"] == "fail"
    assert "state" not in by_key["cohort"]


def test_market_ledger_cohort_grace_can_be_disabled(monkeypatch):
    monkeypatch.setenv("ACCEPTANCE_COHORT_GRACE_UNTIL", "off")
    rows = _cohort(10, target="2026-10-29", as_of="2026-10-28",
                   predicted_at="2026-10-28T22:00:00")
    _create_ledger(rows)

    out = checks_mod.check_market_ledger(now=datetime(2026, 10, 29, 3, 0, 0))

    assert out["metrics"]["cohort_state"] == "settled"
    assert _by_key(out)["cohort"]["level"] == "fail"


# ---------------------------------------------------------------------------
# 自检：下一交易日预测
# ---------------------------------------------------------------------------
def test_prediction_all_green():
    _create_ledger(_cohort(120))
    _write_artifact(120)

    out = checks_mod.check_next_day_prediction(now=NOW)

    assert out["module"] == "next_day_prediction" and out["label"] == "下一交易日预测"
    assert out["status"] == "ok" and out["passed"] == 10
    by_key = _by_key(out)
    assert by_key["target"]["level"] == "ok"
    assert by_key["ledger_sync"]["level"] == "ok"
    assert by_key["freshness"]["level"] == "ok"


def test_prediction_missing_artifact_is_fail():
    out = checks_mod.check_next_day_prediction(now=NOW)

    assert out["status"] == "fail" and out["fail"] == 10
    assert _by_key(out)["artifact"]["level"] == "fail"
    assert "缺失或不可解析" in _by_key(out)["artifact"]["detail"]


def test_prediction_warns_on_partial_coverage_and_stale_anchor():
    _create_ledger(_cohort(100))
    payload = _write_artifact(100, coverage_pct=90.0)
    payload["coverage"]["stale_anchor"] = 3
    payload["coverage"]["failed_codes"] = [{"code": "600099", "reason": "no_data"}]
    import os

    with open(os.environ["NEXT_DAY_FOUR_PRICE_ALL_PATH"], "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)

    out = checks_mod.check_next_day_prediction(now=NOW)
    by_key = _by_key(out)

    assert out["status"] == "warn" and out["warn"] >= 1 and out["fail"] == 0
    assert by_key["coverage"]["level"] == "warn"
    assert by_key["failed"]["level"] == "warn"
    assert by_key["target"]["level"] == "warn" and "锚点日陈旧" in by_key["target"]["detail"]


def test_prediction_flags_broken_price_relations():
    payload = _write_artifact(10)
    for item in payload["items"].values():
        item["high"] = 9.0          # high 低于 open/close
        item["low"] = 9.5
    import os

    with open(os.environ["NEXT_DAY_FOUR_PRICE_ALL_PATH"], "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False)

    by_key = _by_key(checks_mod.check_next_day_prediction(now=NOW))

    assert by_key["order"]["level"] == "fail"
    assert "包不住" in by_key["order"]["detail"]


# ---------------------------------------------------------------------------
# 修复 + 审计：完整闭环
# ---------------------------------------------------------------------------
def test_runner_self_heals_missing_ledger_and_audits(monkeypatch):
    """台账库被误删 → 自动建库 + 用全量产物补写，并落审计。

    补写链路 ``record_items_to_ledger`` 不传 ``now``，会落到真实时钟；而台账自
    2026-10-14 起禁止「目标日早于写入日」的回溯写入，真实日期一旦越过 ``TARGET``
    这条用例就会从"通过"翻成"失败"。这里冻结时钟，让夹具不随墙上时间漂移。
    """
    import src.services.kronos.next_day_ledger as ndl_mod

    monkeypatch.setattr(ndl_mod, "_record_time", lambda value=None: NOW)
    # 全局核查 2026-12-01：record_forecast 写入后触发 30 天滚动清理，其
    # _today() 是独立时钟函数——真实日期越过 NOW+30 天后（12-01 起），
    # cutoff 晚于夹具 as_of，刚补写的行会被立即清掉，rows 恒为 0。
    # 同步冻结 _today，让保留窗口与夹具日历一致。
    monkeypatch.setattr(ndl_mod, "_today", lambda: NOW.date())
    _write_artifact(2)

    record = acceptance.run_acceptance("market_ledger", trigger="test")

    assert record["before"]["status"] == "fail"
    assert record["before"]["checks"][0]["key"] == "db_open"
    assert record["before"]["checks"][0]["level"] == "fail"
    # 修复动作逐条可审计
    keys = [item["action"] for item in record["repairs"]]
    assert "ensure_schema" in keys
    assert "backfill_from_artifact" in keys
    assert all(item["ok"] for item in record["repairs"])
    # 建库 + 补写真的发生了
    import os

    path = os.environ["KRONOS_NEXT_DAY_LEDGER_PATH"]
    assert os.path.exists(path)
    conn = sqlite3.connect(path)
    rows = conn.execute("SELECT COUNT(*) FROM next_day_forecasts WHERE target_date = ?", (TARGET,)).fetchone()[0]
    conn.close()
    assert rows == 2
    # 复检：库这一项已恢复
    assert _by_key(record["after"])["db_open"]["level"] == "ok"
    assert record["after"]["status"] in ("ok", "warn", "fail")


def test_run_acceptance_writes_audit_jsonl_and_reads_back(monkeypatch):
    """固定验收时钟，避免历史夹具随真实日期变陈旧并触发全市场重算。"""
    monkeypatch.setattr(checks_mod, "_now", lambda: NOW)
    _create_ledger(_cohort(3200) + [
        ("600001", "历史甲", "2026-10-15", "2026-10-16", "2026-10-15T19:30:00",
         10.0, 1.0, 10.0, 10.3, 9.9, 10.1, "engine", 10.05, "2026-10-16T19:00:00", None, "x"),
    ])
    _write_artifact(3200)

    record = acceptance.run_acceptance("next_day_prediction", trigger="pytest")

    assert record["before"]["status"] == "ok"
    assert record["repairs"] == []

    import os
    from datetime import datetime

    # 审计文件名按「运行当天」滚动，写死日期会让这套用例在次日必然失败。
    today = datetime.now().strftime("%Y-%m-%d")
    audit_file = os.path.join(
        os.environ["ACCEPTANCE_DATA_DIR"], "acceptance",
        f"audit_{today.replace('-', '')}.jsonl",
    )
    assert os.path.exists(audit_file)
    with open(audit_file, "r", encoding="utf-8") as handle:
        lines = [json.loads(line) for line in handle if line.strip()]
    assert len(lines) == 1
    assert lines[0]["run_id"] == record["run_id"]
    assert lines[0]["module"] == "next_day_prediction"
    assert lines[0]["trigger"] == "pytest"
    assert set(lines[0]["before"]) == {"status", "summary", "checks"}
    assert lines[0]["after"]["status"] == record["after"]["status"]
    assert isinstance(lines[0]["duration_ms"], int)

    back = acceptance.list_audit(limit=10, day=today)
    assert [item["run_id"] for item in back] == [record["run_id"]]
    assert acceptance.list_audit(limit=10, day="2026-01-01") == []


def test_status_exposes_both_modules_and_scheduler():
    _create_ledger(_cohort(3200))
    _write_artifact(3200)

    status = acceptance.get_status()

    assert [item["module"] for item in status["modules"]] == list(acceptance.MODULES)
    assert {item["module"]: item["label"] for item in status["modules"]} == {
        "market_ledger": "全市场台账",
        "next_day_prediction": "下一交易日预测",
    }
    assert status["scheduler"]["enabled"] is True
    assert status["audit_dir"].endswith("acceptance")
    assert all(item["total"] == 10 for item in status["modules"])


def test_trigger_respects_master_switch(monkeypatch):
    monkeypatch.setenv("ACCEPTANCE_ENABLED", "false")
    assert acceptance.trigger_acceptance("all") == []


def test_repair_skips_rebuild_when_disabled(monkeypatch):
    """ACCEPTANCE_AUTO_REBUILD=false：只记录 skipped，不触发全量重算。"""
    monkeypatch.setenv("ACCEPTANCE_AUTO_REBUILD", "false")
    action = runner_mod._REPAIR_FUNCS["next_day_prediction"](
        {"checks": [{"key": "artifact", "level": "fail", "detail": "x"}]}
    )
    assert len(action) == 1
    assert action[0]["skipped"] is True and action[0]["ok"] is False
    assert "AUTO_REBUILD" in action[0]["detail"]


def test_weekday_gap_ignores_weekend():
    friday = datetime(2026, 10, 23, 20, 0, 0)      # 周五
    monday = datetime(2026, 10, 26, 9, 0, 0)       # 下周一
    assert checks_mod._weekday_gap(friday, monday) == 1
    assert checks_mod._weekday_gap(monday, monday + timedelta(minutes=5)) == 0
