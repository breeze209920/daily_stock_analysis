# -*- coding: utf-8 -*-
"""db_slim 裁剪契约与周度脚本的隔离单测（纯函数 + 临时库）。"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from src.db_slim import (
    SLIM_MARKER,
    SLIM_VERSION,
    slim_context_snapshot,
    slim_pool_payload,
    verify_no_core_loss,
)


def _kp() -> dict:
    return {
        "success": True,
        "historical_data": [{"date": "2026-01-01", "close": 10.0}] * 400,
        "predicted_data": [{"date": "2026-01-02", "close": 10.5}],
        "summary": {"direction": "up", "confidence": 0.7},
        "quality": {"consensus_score": 0.8},
        "scenario": {"advice": "hold"},
        "engine_signal": {"action": "buy"},
        "data_freshness": {"is_stale": False},
        "as_of_date": "2026-01-01",
        "next_trading_date": "2026-01-02",
    }


def _ctx() -> dict:
    return {
        "enhanced_context": {
            "today": {"close": 10.0},
            "yesterday": {"close": 9.8},
            "realtime": {"price": 10.1},
            "chip": {"profit_ratio": 0.5},
            "trend_analysis": {"trend": "up"},
            "technical": {"rsi": 60},
            "fundamental_context": {"pe": 20},
            "comprehensive_analysis": {"score": 70},
            "kronos_prediction": _kp(),
        },
        "news_content": "同一份新闻",
        "news_retrieval_content": "同一份新闻",
        "market_gate_mode": "normal",
        "diagnostics": {"ok": True},
    }


def _pool() -> dict:
    return {
        "meta": {"query_id": "q1", "created_at": "2026-12-01"},
        "summary": {"score": 70},
        "strategy": {"action": "buy"},
        "comprehensive_analysis": {"text": "x"},
        "details": {"news_content": "n", "raw_result": {}, "context_snapshot": _ctx(), "belong_boards": []},
    }


def test_context_slim_removes_only_derived_and_core_survives():
    orig = _ctx()
    r = slim_context_snapshot(json.dumps(orig, ensure_ascii=False))
    assert r["ok"] is True and r["changed"] is True
    out = json.loads(r["payload"])
    kp = out["enhanced_context"]["kronos_prediction"]
    assert "historical_data" not in kp
    assert "news_retrieval_content" not in out  # 与 news_content 相等 → 删
    for k in ("today", "yesterday", "trend_analysis", "technical", "fundamental_context"):
        assert k in out["enhanced_context"]
    for k in ("summary", "quality", "scenario", "engine_signal", "predicted_data", "data_freshness"):
        assert k in kp
    v = verify_no_core_loss(orig, r["payload"], table="analysis_history")
    assert v["ok"] is True and v["missing"] == []


def test_context_keeps_news_when_not_duplicate():
    ctx = _ctx()
    ctx["news_retrieval_content"] = "不同新闻"
    out = json.loads(slim_context_snapshot(ctx)["payload"])
    assert out["news_retrieval_content"] == "不同新闻"


def test_context_slim_is_idempotent_and_marked():
    first = slim_context_snapshot(_ctx())
    second = slim_context_snapshot(first["payload"])
    assert first["changed"] is True
    assert second["changed"] is False
    out = json.loads(first["payload"])
    assert out[SLIM_MARKER]["version"] == SLIM_VERSION


def test_pool_slim_keeps_all_top_level_and_details():
    orig = _pool()
    r = slim_pool_payload(json.dumps(orig, ensure_ascii=False))
    assert r["ok"] is True
    out = json.loads(r["payload"])
    for k in ("meta", "summary", "strategy", "comprehensive_analysis", "details"):
        assert k in out
    for k in orig["details"]:
        assert k in out["details"]
    assert "historical_data" not in out["details"]["context_snapshot"]["enhanced_context"]["kronos_prediction"]
    v = verify_no_core_loss(orig, r["payload"], table="pool_analysis")
    assert v["ok"] is True


def test_invalid_json_degrades():
    for fn in (slim_context_snapshot, slim_pool_payload):
        r = fn("not json")
        assert r["ok"] is False and r["changed"] is False


def test_verify_detects_core_loss():
    """变异防护：若裁剪器误删判定字段，校验必须报错。"""
    orig = _ctx()
    damaged = json.loads(json.dumps(orig))
    damaged["enhanced_context"]["kronos_prediction"].pop("summary")
    v = verify_no_core_loss(orig, json.dumps(damaged), table="analysis_history")
    assert v["ok"] is False
    assert any("kronos_prediction.summary" in m for m in v["missing"])


def test_weekly_script_plan_and_dry_run(tmp_path: Path):
    """隔离临时库验证 plan 与 slim 默认 dry-run 不写回。"""
    import subprocess
    import sys

    db = tmp_path / "t.db"
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE analysis_history (id INTEGER PRIMARY KEY, context_snapshot TEXT, created_at TEXT)")
    con.execute("CREATE TABLE pool_analysis (id INTEGER PRIMARY KEY, payload TEXT, generated_at TEXT)")
    con.execute("INSERT INTO analysis_history VALUES (1, ?, '2026-12-02 10:00:00')",
                (json.dumps(_ctx(), ensure_ascii=False),))
    con.execute("INSERT INTO pool_analysis VALUES (1, ?, '2026-12-02 10:00:00')",
                (json.dumps(_pool(), ensure_ascii=False),))
    con.commit()
    before_ctx = con.execute("SELECT context_snapshot FROM analysis_history WHERE id=1").fetchone()[0]
    con.close()

    script = str(Path(__file__).resolve().parents[1] / "scripts" / "weekly_db_slim.py")
    work = tmp_path / "weekly"
    plan = subprocess.run([sys.executable, script, "--db", str(db), "--work", str(work), "plan"],
                          capture_output=True, text=True)
    assert plan.returncode == 0, plan.stderr
    pdata = json.loads(plan.stdout)
    assert pdata["tables"]["analysis_history"]["eligible_rows"] == 1
    assert pdata["tables"]["analysis_history"]["compression_pct"] > 30

    slim = subprocess.run([sys.executable, script, "--db", str(db), "--work", str(work), "slim"],
                          capture_output=True, text=True)
    assert slim.returncode == 0, slim.stderr
    # 周文件已生成，但 dry-run 不写回主库
    assert list(work.glob("*.jsonl"))
    con = sqlite3.connect(str(db))
    after_ctx = con.execute("SELECT context_snapshot FROM analysis_history WHERE id=1").fetchone()[0]
    con.close()
    assert after_ctx == before_ctx  # 未写回
    sdata = json.loads(slim.stdout)
    assert sdata["apply"] is False


def test_weekly_apply_and_resume_and_rollback(tmp_path: Path):
    """临时库验证 --apply 事务写回 + checkpoint 续传 + rollback。"""
    import subprocess
    import sys

    db = tmp_path / "t.db"
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE analysis_history (id INTEGER PRIMARY KEY, context_snapshot TEXT, created_at TEXT)")
    for i in range(4):
        con.execute("INSERT INTO analysis_history VALUES (?, ?, '2026-12-02 10:00:00')",
                    (i + 1, json.dumps(_ctx(), ensure_ascii=False)))
    con.commit()
    con.close()
    script = str(Path(__file__).resolve().parents[1] / "scripts" / "weekly_db_slim.py")
    work = tmp_path / "weekly"
    bdir = tmp_path / "backup"

    apply = subprocess.run([sys.executable, script, "--db", str(db), "--work", str(work),
                            "--backup-dir", str(bdir), "slim", "--apply", "--batch-size", "2"],
                           capture_output=True, text=True)
    assert apply.returncode == 0, apply.stderr
    adata = json.loads(apply.stdout)
    assert adata["backup"] and Path(adata["backup"]).exists()
    con = sqlite3.connect(str(db))
    rows = con.execute("SELECT context_snapshot FROM analysis_history").fetchall()
    con.close()
    assert all("historical_data" not in (r[0] or "") for r in rows)  # 全部裁剪
    assert all(SLIM_MARKER in (r[0] or "") for r in rows)

    # 二次 apply 幂等（checkpoint + 已裁剪）
    again = subprocess.run([sys.executable, script, "--db", str(db), "--work", str(work),
                            "--backup-dir", str(bdir), "slim", "--apply"],
                           capture_output=True, text=True)
    assert again.returncode == 0, again.stderr

    # 回滚：从备份恢复到备份时的原始状态
    rb = subprocess.run([sys.executable, script, "--db", str(db), "rollback", "--backup", str(adata["backup"])],
                        capture_output=True, text=True)
    assert rb.returncode == 0, rb.stderr
    con = sqlite3.connect(str(db))
    restored = con.execute("SELECT context_snapshot FROM analysis_history WHERE id=1").fetchone()[0]
    con.close()
    assert "historical_data" in restored  # 回滚后恢复原样


def test_backup_names_do_not_collide_within_same_second(tmp_path: Path):
    """回归：秒级时间戳会让连续备份同名、互相覆盖，导致 rollback 源错误。"""
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import weekly_db_slim as w

    db = tmp_path / "t.db"
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE x (id INTEGER)")
    con.commit()
    con.close()
    bdir = tmp_path / "bak"
    b1 = w._backup(db, bdir)
    b2 = w._backup(db, bdir)
    assert b1 != b2 and b1.exists() and b2.exists()


def test_merge_idempotent_creates_no_extra_backup(tmp_path: Path):
    """回归：幂等 merge（0 变更）不应生成新备份，避免磁盘被无用备份占满。"""
    import subprocess
    import sys

    db = tmp_path / "t.db"
    con = sqlite3.connect(str(db))
    con.execute("CREATE TABLE analysis_history (id INTEGER PRIMARY KEY, context_snapshot TEXT, created_at TEXT)")
    con.execute("INSERT INTO analysis_history VALUES (1, ?, '2026-12-02')",
                (json.dumps(_ctx(), ensure_ascii=False),))
    con.commit()
    con.close()
    script = str(Path(__file__).resolve().parents[1] / "scripts" / "weekly_db_slim.py")
    work = tmp_path / "weekly"
    bdir = tmp_path / "backup"

    # 第一次 slim --apply：产生 1 份备份 + 周文件
    subprocess.run([sys.executable, script, "--db", str(db), "--work", str(work),
                    "--backup-dir", str(bdir), "slim", "--apply"], capture_output=True, text=True, check=True)
    n1 = len(list(bdir.glob("*.db")))
    assert n1 >= 1
    # merge 幂等重跑：不应新增备份
    r = subprocess.run([sys.executable, script, "--db", str(db), "--work", str(work),
                        "--backup-dir", str(bdir), "merge", "--apply"], capture_output=True, text=True, check=True)
    n2 = len(list(bdir.glob("*.db")))
    assert n2 == n1, f"备份从 {n1} 增到 {n2}，幂等 run 不应备份"
    md = json.loads(r.stdout)
    assert "backup" not in md
    assert all(x.get("validated", 0) == 0 for x in md["results"])
