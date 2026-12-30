# -*- coding: utf-8 -*-
"""单测：2026-12-14 全链路对齐评估 P0/P1/P2 打磨项。

覆盖：
    1. 对账服务在 real_price=0 时标 pending、不计入对齐率（P0-2 自证漏洞）；
    2. 四价收盘口径守卫的不一致率计算与阈值退出码（P0-1 观测项）；
    3. 留痕轮转默认关闭、开启后按行数归档（P2-6）；
    4. v4 仍为默认、v5 opt-in 系数表存在且仅配置切换生效（P1）；
    5. 方向命中率口径守卫：close 硬判 vs 消费 pred_direction 死区（三轮打磨）；
    6. v6 opt-in 候选、跳空日系数冲突与可提前识别性、批次留痕可观测性（五轮打磨）；
    7. --production 生产口径分组验收、口径错配与默认行为不变（六轮深入）。
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path  # noqa: F401

import pytest


# ── P0-2 评估自证 ──────────────────────────────────────────────────────────
def test_reconciliation_pending_samples_excluded_from_rate(monkeypatch):
    """real_price=0 的样本标 pending 且不进对齐率分母。"""
    from src.services.live_market_audit_service import LiveMarketAuditService

    svc = LiveMarketAuditService()

    class _Quote:
        def __init__(self, price):
            self.price = price
            self.change_pct = 0.0
            self.volume_ratio = 1.0

    # 第一只无行情（pending），第二只有行情（verified）
    prices = {"601088": 0.0, "600030": 10.5}
    monkeypatch.setattr(
        svc.fetcher, "get_realtime_quote",
        lambda code, **kw: _Quote(prices.get(code, 0.0)),
    )
    import pandas as pd

    df = pd.DataFrame(
        {
            "open": [10.0] * 90, "high": [11.0] * 90,
            "low": [9.0] * 90, "close": [10.0] * 90,
            "volume": [1000] * 90,
        }
    )
    monkeypatch.setattr(svc.fetcher, "get_daily_data", lambda code, days=90: (df.copy(), None))
    monkeypatch.setattr(
        svc.playbook_svc, "generate_pre_market_playbook",
        lambda: {"market_tone": "neutral", "tone_label": "中性", "suggested_position": "50%"},
    )
    monkeypatch.setattr(svc, "audit_dir", Path("."))

    res = svc.run_reconciliation(
        basket=[{"code": "601088", "name": "A"}, {"code": "600030", "name": "B"}]
    )
    assert res["alignment_basis"] == "real_quote_verified_only"
    assert res["verified_count"] == 1
    assert res["pending_count"] == 1
    assert res["total_samples"] == 2
    statuses = {r["code"]: r["verification_status"] for r in res["results"]}
    assert statuses["601088"] == "pending"
    assert statuses["600030"] == "verified"
    # 对齐率分母只含 1 个 verified 样本 → 吻合数 0/1 或 1/1，符合 0/100 之一
    assert res["aligned_count"] <= res["verified_count"]


def test_reconciliation_all_pending_rate_zero(monkeypatch):
    """全部无行情时对齐率应为 0，并给出 note，不再自证 100%。"""
    from src.services.live_market_audit_service import LiveMarketAuditService

    svc = LiveMarketAuditService()

    class _Quote:
        price = 0.0
        change_pct = 0.0
        volume_ratio = 1.0

    monkeypatch.setattr(svc.fetcher, "get_realtime_quote", lambda code, **kw: _Quote())
    import pandas as pd

    df = pd.DataFrame(
        {
            "open": [10.0] * 90, "high": [11.0] * 90,
            "low": [9.0] * 90, "close": [10.0] * 90,
            "volume": [1000] * 90,
        }
    )
    monkeypatch.setattr(svc.fetcher, "get_daily_data", lambda code, days=90: (df.copy(), None))
    monkeypatch.setattr(svc, "audit_dir", Path("."))

    res = svc.run_reconciliation(basket=[{"code": "601088", "name": "A"}])
    assert res["verified_count"] == 0
    assert res["alignment_rate_pct"] == 0.0
    assert "未参与" in res["alignment_note"]


# ── P0-1 口径守卫 ──────────────────────────────────────────────────────────
def _make_fixtures(tmp_path):
    """构造同目标日 3 只票：1 只一致、2 只不一致。"""
    ledger = tmp_path / "ledger.db"
    conn = sqlite3.connect(str(ledger))
    conn.execute(
        "CREATE TABLE next_day_forecasts ("
        "stock_code TEXT, target_date TEXT, predicted_at TEXT, pred_close REAL, "
        "unavailable_reason TEXT)"
    )
    for code, close in (("000001", 10.0), ("000002", 20.0), ("000003", 30.0)):
        conn.execute(
            "INSERT INTO next_day_forecasts VALUES (?,?,?,?,?)",
            (code, "2026-12-14", "2026-12-13T20:00:00", close, None),
        )
    conn.commit()
    conn.close()

    artifact = tmp_path / "four_price.json"
    payload = {
        "generated_at": "2026-12-13T21:00:00",
        "items": {
            "000001": {"close": 10.0, "target_date": "2026-12-14"},
            "000002": {"close": 21.0, "target_date": "2026-12-14"},
            "000003": {"close": 31.0, "target_date": "2026-12-14"},
        },
    }
    artifact.write_text(json.dumps(payload), encoding="utf-8")
    return ledger, artifact


def test_guard_compare_calibers(tmp_path):
    from scripts.guard_four_price_caliber import compare_calibers

    ledger, artifact = _make_fixtures(tmp_path)
    res = compare_calibers(ledger_db=ledger, artifact_json=artifact, target_date="2026-12-14")
    assert res["status"] == "ok"
    assert res["overlap_count"] == 3
    assert res["mismatch_count"] == 2
    assert res["mismatch_rate_pct"] == pytest.approx(66.667, abs=0.01)
    assert res["max_abs_dev_pct"] == pytest.approx(5.0, abs=0.01)


def test_guard_strict_exit_code(tmp_path):
    from scripts.guard_four_price_caliber import _main

    ledger, artifact = _make_fixtures(tmp_path)
    # 默认只报告：退出码 0
    assert _main(["--ledger-db", str(ledger), "--artifact", str(artifact),
                  "--target-date", "2026-12-14"]) == 0
    # strict + 低阈值：退出码 2
    assert _main(["--ledger-db", str(ledger), "--artifact", str(artifact),
                  "--target-date", "2026-12-14", "--max-mismatch-pct", "1.0",
                  "--strict"]) == 2
    # strict + 高阈值：退出码 0
    assert _main(["--ledger-db", str(ledger), "--artifact", str(artifact),
                  "--target-date", "2026-12-14", "--max-mismatch-pct", "90.0",
                  "--strict"]) == 0


# ── P2-6 留痕轮转 ──────────────────────────────────────────────────────────
def test_journal_rotate_disabled_by_default(tmp_path, monkeypatch):
    from src.services.trading_monitor import journal

    monkeypatch.delenv("DSA_TRADING_MONITOR_JOURNAL_MAX_LINES", raising=False)
    path = tmp_path / "alerts.jsonl"
    for i in range(5):
        journal.append(path, {"n": i})
    assert len(path.read_text(encoding="utf-8").strip().split("\n")) == 5
    assert not list(tmp_path.glob("alerts.jsonl.*"))


def test_journal_rotate_when_enabled(tmp_path, monkeypatch):
    from src.services.trading_monitor import journal

    monkeypatch.setenv("DSA_TRADING_MONITOR_JOURNAL_MAX_LINES", "3")
    monkeypatch.setenv("DSA_TRADING_MONITOR_JOURNAL_KEEP_FILES", "2")
    path = tmp_path / "alerts.jsonl"
    for i in range(7):
        journal.append(path, {"n": i})
    # 「先轮转再写」：第 4、7 次写入时各触发一次轮转（满 3 行即归档），
    # 主文件在第 7 次轮转后重新累积，只剩最后 1 行；归档最多 keep_files=2 份。
    lines = path.read_text(encoding="utf-8").strip().split("\n")
    assert lines == ['{"n": 6}']
    archives = sorted(tmp_path.glob("alerts.jsonl.*"))
    assert len(archives) == 2  # keep_files=2，最旧 .3 已被删除
    # 归档内容各 3 行，合并历史 + 主文件 = 全部 7 行，无丢失
    archived_lines = sum(
        len(p.read_text(encoding="utf-8").strip().split("\n")) for p in archives
    )
    assert archived_lines + len(lines) == 7


# ── P1 v5 opt-in ───────────────────────────────────────────────────────────
def test_v5_is_opt_in_default_unchanged(monkeypatch):
    from src.services.quant import jiayi_composite_score as jcs

    monkeypatch.delenv("KRONOS_NEXT_DAY_BAND_MODE", raising=False)
    assert jcs._band_mode() == "v4"
    assert "v5" in jcs._POINT_CALIB_TABLES
    monkeypatch.setenv("KRONOS_NEXT_DAY_BAND_MODE", "v5")
    assert jcs._band_mode() == "v5"
    assert jcs._WIDENING_BASE_MODE["v5"] == "v3"


# ── P0-1 盯盘消费端收敛到台账单一真源（opt-in）────────────────────────────
def _make_prediction_fixtures(tmp_path):
    """构造台账 + 产物两份数据源，同目标日 close 不同（模拟双轨）。"""
    import sqlite3

    ledger = tmp_path / "pred_ledger.db"
    conn = sqlite3.connect(str(ledger))
    conn.execute(
        "CREATE TABLE next_day_forecasts ("
        "stock_code TEXT, stock_name TEXT, as_of_date TEXT, target_date TEXT, predicted_at TEXT, "
        "anchor_close REAL, pred_open REAL, pred_high REAL, pred_low REAL, "
        "pred_close REAL, engine_tier TEXT, unavailable_reason TEXT, "
        "range_low REAL, range_high REAL, prob_up REAL, prob_raw REAL)"
    )
    cols = ("stock_code,stock_name,as_of_date,target_date,predicted_at,anchor_close,"
            "pred_open,pred_high,pred_low,pred_close,engine_tier,unavailable_reason,"
            "range_low,range_high,prob_up,prob_raw")
    ph = ",".join("?" for _ in range(16))

    def _ins(code, name, pred_at, anchor, op, hi, lo, cl, tier, reason=None):
        conn.execute(
            f"INSERT INTO next_day_forecasts ({cols}) VALUES ({ph})",
            (code, name, "2026-12-13", "2026-12-14", pred_at, anchor,
             op, hi, lo, cl, tier, reason, None, None, None, None),
        )

    # 每票两行（旧/新写入），验证取 MAX(predicted_at)
    _ins("000001", "平安", "2026-12-13T20:00:00", 10, 10, 11, 9.5, 10.5, "kronos")
    _ins("000001", "平安", "2026-12-13T21:00:00", 10, 10.1, 11.2, 9.6, 10.8, "kronos")
    _ins("000002", "万科", "2026-12-13T21:00:00", 20, 20, 21, 19, 20.5, "engine")
    # 不可用行必须被过滤
    _ins("999999", "坏票", "2026-12-13T21:00:00", 30, 30, 31, 29, 30.5, "kronos", "x")
    conn.commit()
    conn.close()

    artifact = tmp_path / "pred_artifact.json"
    artifact.write_text(json.dumps({
        "generated_at": "2026-12-13T22:00:00",
        "items": {
            "000001": {"close": 10.2, "prev_close": 10, "open": 10, "high": 11,
                       "low": 9.5, "target_date": "2026-12-14", "name": "平安"},
            "000002": {"close": 20.9, "prev_close": 20, "open": 20, "high": 21,
                       "low": 19, "target_date": "2026-12-14", "name": "万科"},
        },
    }), encoding="utf-8")
    return ledger, artifact


def test_pred_source_default_is_ledger(monkeypatch):
    from src.services.trading_monitor import predictions

    monkeypatch.delenv("DSA_TRADING_MONITOR_PRED_SOURCE", raising=False)
    assert predictions._pred_source() == "ledger"  # 二轮打磨后默认收敛
    monkeypatch.setenv("DSA_TRADING_MONITOR_PRED_SOURCE", "artifact")
    assert predictions._pred_source() == "artifact"  # 一键回滚
    monkeypatch.delenv("DSA_TRADING_MONITOR_PRED_SOURCE", raising=False)


def test_ledger_fills_missing_codes_from_artifact(tmp_path, monkeypatch):
    """台账缺的票由产物同目标日补齐（与四价榜同构），且台账优先不被覆盖。"""
    from src.services.kronos import next_day_ledger as ledger
    from src.services.quant import next_day_four_price_all as artifact_mod
    from src.services.trading_monitor import predictions

    pred_ledger, pred_artifact = _make_prediction_fixtures(tmp_path)
    # 给产物加一只台账里没有的票 000004
    payload = json.loads(pred_artifact.read_text(encoding="utf-8"))
    payload["items"]["000004"] = {
        "close": 40.9, "prev_close": 40, "open": 40, "high": 41, "low": 39,
        "target_date": "2026-12-14", "name": "新增",
    }
    pred_artifact.write_text(json.dumps(payload), encoding="utf-8")

    monkeypatch.setattr(ledger, "_connect_readonly",
                        lambda: sqlite3_connect_ro(pred_ledger))
    monkeypatch.setattr(artifact_mod, "load_payload",
                        lambda: json.loads(pred_artifact.read_text(encoding="utf-8")))
    monkeypatch.delenv("DSA_TRADING_MONITOR_PRED_SOURCE", raising=False)

    day, items, stale, gen = predictions.load_predictions("2026-12-14")
    assert day == "2026-12-14" and not stale
    # 台账票用台账 close（10.8），不被产物 10.2 覆盖
    assert items["000001"]["close"] == pytest.approx(10.8)
    # 台账缺失的 000004 用产物补齐
    assert "000004" in items
    assert items["000004"]["close"] == pytest.approx(40.9)
    assert len(items) == 3


def test_ledger_source_takes_latest_write_and_filters_unavailable(tmp_path, monkeypatch):
    from src.services.kronos import next_day_ledger as ledger
    from src.services.trading_monitor import predictions

    pred_ledger, _ = _make_prediction_fixtures(tmp_path)
    monkeypatch.setattr(ledger, "_connect_readonly",
                        lambda: sqlite3_connect_ro(pred_ledger))

    day, items, stale, gen = predictions._load_predictions_from_ledger("2026-12-14")
    assert day == "2026-12-14" and not stale
    assert set(items) == {"000001", "000002"}  # 999999 不可用被过滤
    # 取最新写入：000001 的 close 应为 10.8（21:00 批次），不是 10.5
    assert items["000001"]["close"] == pytest.approx(10.8)
    assert items["000001"]["low"] == pytest.approx(9.6)
    assert items["000001"]["prev_close"] == pytest.approx(10.0)
    assert gen == "ledger:2026-12-14"


def test_ledger_source_stale_fallback(tmp_path, monkeypatch):
    from src.services.kronos import next_day_ledger as ledger
    from src.services.trading_monitor import predictions

    pred_ledger, _ = _make_prediction_fixtures(tmp_path)
    monkeypatch.setattr(ledger, "_connect_readonly",
                        lambda: sqlite3_connect_ro(pred_ledger))

    # 目标日不存在 → 回退到台账最近目标日并标记 stale
    day, items, stale, gen = predictions._load_predictions_from_ledger("2020-01-01")
    assert stale is True
    assert day == "2026-12-14"
    assert len(items) == 2


def test_ledger_source_empty_falls_back_to_artifact(tmp_path, monkeypatch):
    """台账无数据时 load_predictions 自动回退产物 JSON，返回结构不变。"""
    from src.services.kronos import next_day_ledger as ledger
    from src.services.quant import next_day_four_price_all as artifact_mod
    from src.services.trading_monitor import predictions

    pred_ledger, pred_artifact = _make_prediction_fixtures(tmp_path)
    # 清空台账
    conn = sqlite3.connect(str(pred_ledger))
    conn.execute("DELETE FROM next_day_forecasts")
    conn.commit()
    conn.close()
    monkeypatch.setattr(ledger, "_connect_readonly",
                        lambda: sqlite3_connect_ro(pred_ledger))
    monkeypatch.setattr(artifact_mod, "load_payload",
                        lambda: json.loads(pred_artifact.read_text(encoding="utf-8")))

    monkeypatch.delenv("DSA_TRADING_MONITOR_PRED_SOURCE", raising=False)  # 默认 ledger
    day, items, stale, gen = predictions.load_predictions("2026-12-14")
    # 台账清空 → 自动回退产物：close=10.2（产物口径），目标日与结构保持
    assert day == "2026-12-14"
    assert items["000001"]["close"] == pytest.approx(10.2)
    assert gen == "2026-12-13T22:00:00"


def sqlite3_connect_ro(path):
    """测试辅助：以只读模式连接临时台账（与生产 _connect_readonly 一致）。"""
    import sqlite3

    conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, timeout=5)
    conn.row_factory = sqlite3.Row
    return conn


def test_converged_source_matches_rank_single_source(tmp_path, monkeypatch):
    """开启台账真源后，盯盘四价与四价榜同函数 forecast_for_day 100% 一致。"""
    from src.services.kronos import next_day_ledger as ledger
    from src.services.trading_monitor import predictions

    pred_ledger, _ = _make_prediction_fixtures(tmp_path)

    def _ro():
        conn = sqlite3_connect_ro(pred_ledger)
        return conn

    monkeypatch.setattr(ledger, "_connect_readonly", _ro)
    monkeypatch.setattr(ledger, "_connect", _ro)

    _, items, _, _ = predictions._load_predictions_from_ledger("2026-12-14")
    for code, item in items.items():
        row = ledger.forecast_for_day(code, "2026-12-14")
        assert row is not None
        for field in ("close", "low", "open", "high"):
            assert item[field] == pytest.approx(float(row[field]), abs=0.001)


def test_load_predictions_caches_and_invalidates_on_file_change(tmp_path, monkeypatch):
    """预测加载按文件签名缓存：同签名直接复用，台账更新后自动失效重读。"""
    from src.services.trading_monitor import predictions

    pred_ledger, pred_artifact = _make_prediction_fixtures(tmp_path)
    monkeypatch.setenv("KRONOS_NEXT_DAY_LEDGER_PATH", str(pred_ledger))
    monkeypatch.setenv("NEXT_DAY_FOUR_PRICE_ALL_PATH", str(pred_artifact))
    monkeypatch.delenv("DSA_TRADING_MONITOR_PRED_SOURCE", raising=False)

    day, items, stale, gen = predictions.load_predictions("2026-12-14")
    assert items["000001"]["close"] == pytest.approx(10.8)
    # 同签名第二次调用命中缓存（返回同一 dict 对象，不再查库）
    _, items2, _, _ = predictions.load_predictions("2026-12-14")
    assert items2 is items

    # 台账更新 → 文件签名变化 → 缓存失效，读到新值
    conn = sqlite3.connect(str(pred_ledger))
    conn.execute(
        "UPDATE next_day_forecasts SET pred_close = 11.5 "
        "WHERE stock_code = '000001' AND predicted_at = '2026-12-13T21:00:00'"
    )
    conn.commit()
    conn.close()
    _, items3, _, _ = predictions.load_predictions("2026-12-14")
    assert items3["000001"]["close"] == pytest.approx(11.5)
    assert items3 is not items


# ── 三轮打磨：方向命中率口径守卫 ──────────────────────────────────────────
def _make_direction_db(tmp_path):
    """构造可控台账：flat 行的 close 微小符号与实际方向相反（噪声）。"""
    db = tmp_path / "dir_ledger.db"
    conn = sqlite3.connect(str(db))
    conn.execute(
        "CREATE TABLE next_day_forecasts ("
        "stock_code TEXT, target_date TEXT, anchor_close REAL, pred_close REAL, "
        "actual_close REAL, pred_direction TEXT, prob_source TEXT, engine_tier TEXT)"
    )
    rows = []
    for day in ("2026-11-16", "2026-11-17"):
        # 8 只有明确方向：6 对 2 错；2 只 flat：close 微涨但实际下跌
        for i in range(6):
            rows.append((f"{day}-{i}-ok", day + "T00:00:00", 10.0, 10.5, 10.8, "up", "model-band", "kronos"))
        for i in range(2):
            rows.append((f"{day}-{i}-bad", day + "T00:00:00", 10.0, 10.5, 9.4, "up", "model-band", "kronos"))
        for i in range(2):
            rows.append((f"{day}-{i}-flat", day + "T00:00:00", 10.0, 10.001, 9.5, "flat", "sample-frequency", "kronos"))
    conn.executemany("INSERT INTO next_day_forecasts VALUES (?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    conn.close()
    return db


def test_direction_caliber_deadzone_explains_low_hit(tmp_path, monkeypatch):
    """close 硬判被 flat 噪声拖低；消费生产死区字段后达标且逐日稳定更优。"""
    from scripts import guard_four_price_caliber as guard

    db = _make_direction_db(tmp_path)
    r = guard.check_direction_caliber(
        ledger_db=db, start_date="2026-11-16", end_date="2026-11-18"
    )
    assert r["status"] == "ok"
    assert r["sample_count"] == 20
    # 原始口径：6 命中 / 10 = 60%（flat 微涨但实际跌，硬判失败）→ 每日 60%
    assert r["close_hard_hit_pct"] == pytest.approx(60.0, abs=0.01)
    # flat 样本自身硬判命中 0%
    assert r["flat_excluded_count"] == 4
    assert r["flat_hard_hit_pct"] == pytest.approx(0.0, abs=0.01)
    # 生产口径只含 up/down：6/8 = 75%
    assert r["production_hit_pct"] == pytest.approx(75.0, abs=0.01)
    assert r["production_sample_count"] == 16
    assert r["improvement_pp"] == pytest.approx(15.0, abs=0.01)
    assert r["days_better"] == 2 and r["days_total"] == 2
    assert r["meets_random_baseline"] is True
    # 死区扫描：t=0 未排除 flat 噪声(60%)，t>=0.05 排除后达峰(75%)，加大不再提升
    sweep = {s["deadzone_pct"]: s["hit_pct"] for s in r["deadzone_sweep"]}
    assert sweep[0.0] == pytest.approx(60.0, abs=0.01)
    assert sweep[0.05] == pytest.approx(75.0, abs=0.01)
    assert max(sweep.values()) == pytest.approx(75.0, abs=0.01)
    # 分档读数可用
    assert any(s["prob_source"] == "model-band" for s in r["by_prob_source"])


def test_direction_caliber_strict_and_unavailable(tmp_path, monkeypatch, capsys):
    """生产口径低于下限时 strict 返回 2；数据不可用时只报告不阻断。"""
    from scripts import guard_four_price_caliber as guard

    db = _make_direction_db(tmp_path)
    assert guard._main(["--direction", "--ledger-db", str(db),
                        "--start-date", "2026-11-16", "--end-date", "2026-11-18",
                        "--min-hit-pct", "90", "--strict"]) == 2
    capsys.readouterr()
    assert guard._main(["--direction", "--ledger-db", str(db),
                        "--start-date", "2026-11-16", "--end-date", "2026-11-18",
                        "--min-hit-pct", "50", "--strict"]) == 0
    capsys.readouterr()
    out = guard.check_direction_caliber(ledger_db=tmp_path / "nope.db")
    assert out["status"] == "unavailable"


# ── 四轮深度打磨：留痕幂等去重 ────────────────────────────────────────────
def _bj_ts(day, hour=10):
    """构造北京时间某日某时的 Unix 时间戳（与 _iso 的 _CN_TZ 对齐）。"""
    from datetime import datetime, timedelta, timezone
    dt = datetime.strptime(day, "%Y-%m-%d").replace(
        hour=hour, tzinfo=timezone(timedelta(hours=8))
    )
    return dt.timestamp()


def _dedupe_service(tmp_path, *, dedupe):
    from src.services.trading_monitor.config import MonitorConfig
    from src.services.trading_monitor.service import TradingMonitorService

    config = MonitorConfig(
        enabled=True, cooldown_seconds=60, journal_dedupe=dedupe,
        notify_strong=False, alert_log_path=tmp_path / "alerts.jsonl",
    )
    return TradingMonitorService(
        config=config, provider=object(),
        predictions_loader=lambda: ("2026-12-14", {}, False, "gen"),
    )


def _warn_item(code="000001", action="watch"):
    return {"stock_code": code, "stock_name": "测试", "level": "deviation_warn",
            "level_label": "普通偏差预警", "action": action, "action_label": "观察",
            "level_rank": 1}


def test_journal_dedupe_default_off_keeps_legacy_behavior(tmp_path):
    """默认关闭：冷却后同 key 重复触发仍每次落盘（既有语义不变）。"""
    svc = _dedupe_service(tmp_path, dedupe=False)
    t1, t2 = _bj_ts("2026-12-11", 10), _bj_ts("2026-12-11", 10) + 120
    svc._emit_alerts([_warn_item()], t1)
    svc._emit_alerts([_warn_item()], t2)
    lines = (tmp_path / "alerts.jsonl").read_text(encoding="utf-8").strip().split("\n")
    assert len(lines) == 2
    assert len(svc._recent) == 2  # 面板记录不受影响


def test_journal_dedupe_optin_writes_once_per_day_key(tmp_path):
    """开启后同交易日同 key 只落盘一次；换 key 仍写；换日清空后可再写；_recent 不变。"""
    svc = _dedupe_service(tmp_path, dedupe=True)
    t1 = _bj_ts("2026-12-11", 10)
    svc._emit_alerts([_warn_item()], t1)
    svc._emit_alerts([_warn_item()], t1 + 120)          # 同 key，冷却后重复 → 不落盘
    svc._emit_alerts([_warn_item(action="exit")], t1 + 240)  # 换 action → 新 key，写
    lines = (tmp_path / "alerts.jsonl").read_text(encoding="utf-8").strip().split("\n")
    assert len(lines) == 2
    assert len(svc._recent) == 3   # 面板仍记录三次，语义不变
    # 换交易日：_journal_day 变化 → 清空后同 key 可再写
    t2 = _bj_ts("2026-12-14", 10)
    svc._emit_alerts([_warn_item()], t2)
    lines = (tmp_path / "alerts.jsonl").read_text(encoding="utf-8").strip().split("\n")
    assert len(lines) == 3


# ── 四轮深度打磨：低点偏差根因诊断 ────────────────────────────────────────
def _deep_records():
    """可控 3 日 × 60 条样本，覆盖两个分桶，不依赖真实台账。"""
    import random
    random.seed(11)
    out = []
    for di, day in enumerate(("2026-11-16", "2026-11-17", "2026-11-18")):
        for i in range(60):
            a = 10.0 + i * 0.01
            depth = 0.03 if i % 2 else 0.07   # 3% / 7% 两个分桶
            low_px = a * (1 - depth)
            h = a * (1 + depth * 1.2)
            al = low_px * (1 + random.uniform(-0.02, 0.02))
            ah = h * (1 + random.uniform(-0.02, 0.02))
            out.append({"day": day, "code": f"{di}{i:03d}", "a": a, "o": a,
                        "h": h, "l": low_px, "c": a * 1.01, "rate": 0.10,
                        "ah": ah, "al": al, "ac": a * 1.01})
    return out


def test_deep_diagnosis_structure_and_conclusions():
    """深度诊断输出结构化、含候选四层验证，且不抛异常。"""
    from scripts.backtest_kronos_ohlc_accuracy import deep_diagnosis

    d = deep_diagnosis(_deep_records())
    assert d["n"] == 180 and d["days"] == ["2026-11-16", "2026-11-17", "2026-11-18"]
    assert d["buckets"] and d["daily"] and d["walk_forward"] and d["loo"]
    assert isinstance(d["v4_days_all_positive"], bool)
    assert d["worst_day"] in d["days"]
    names = {c["name"] for c in d["candidates"]}
    assert "v4" in names and "v5" in names and any("candB" in n for n in names)
    for c in d["candidates"]:
        assert 0 <= c["days_ok"] <= c["days_total"]
        assert len(c["low"]) == 3
    assert all("bias" in w for w in d["walk_forward"])


def test_deep_flag_does_not_change_verdict():
    """--deep 只追加诊断，不掩盖 v4 验收未通过（退出码仍为 1）。"""
    from scripts import backtest_kronos_ohlc_accuracy as bt

    rec = _deep_records()
    v4 = bt.simulate(rec, bt.make_calibrator(None))
    assert bt.check_thresholds(v4), "可控样本下 v4 应存在未过项"
    assert bt.deep_diagnosis(rec)["n"] == len(rec)


# ── 五轮打磨：v6 稳健候选 / 跳空日结构性冲突 / 批次留痕 ────────────────────
def test_v6_opt_in_and_default_unchanged(monkeypatch):
    """v6 只是 opt-in 候选：默认仍 v4，配置切换才生效，加宽底座复用 v3。"""
    from src.services.quant import jiayi_composite_score as jcs

    monkeypatch.delenv("KRONOS_NEXT_DAY_BAND_MODE", raising=False)
    assert jcs._DEFAULT_BAND_MODE == "v4"
    assert jcs._band_mode() == "v4"
    assert "v6" in jcs._BAND_MODE_CHOICES
    assert "v6" in jcs._POINT_CALIB_TABLES
    assert jcs._WIDENING_BASE_MODE["v6"] == "v3"
    assert [k for _, k in jcs._POINT_CALIB_TABLES["v6"]["low"]] == [1.0, 0.725, 0.775]
    # 与 v5 共用 high 表，只改 low 系数（逐日达标优先）
    assert jcs._POINT_CALIB_TABLES["v6"]["high"] == jcs._POINT_CALIB_TABLES["v5"]["high"]

    a, h, low = 100.0, 105.0, 94.0  # 低点距锚 6% → 桶2(>=5%)，k_low=0.775
    nh, nl = jcs.apply_point_calibration(h, low, a, mode="v6")
    assert nl == pytest.approx(a + 0.775 * (low - a), abs=1e-6)
    assert nh == pytest.approx(a + 0.1393 * (h - a), abs=1e-6)
    monkeypatch.setenv("KRONOS_NEXT_DAY_BAND_MODE", "v6")
    assert jcs._band_mode() == "v6"
    assert jcs._amplitude_bucket_ks(4.0, "v6") == jcs._amplitude_bucket_ks(4.0, "v3")


def test_gap_day_analysis_structure_and_conflict():
    """网格可行性 / 最差日单独拟合 / 冲突判定在可控样本上结构完整。"""
    from scripts.backtest_kronos_ohlc_accuracy import deep_diagnosis, gap_day_analysis

    rec = _deep_records()
    g = gap_day_analysis(rec)
    assert g["grid_size"] > 0 and 0 <= g["feasible"] <= g["grid_size"]
    assert g["worst_day"] in {"2026-11-16", "2026-11-17", "2026-11-18"}
    assert len(g["single_day_fit_low"]) == 3
    assert 0 <= g["single_day_fit_on_full"]["days_ok"] <= 3
    assert isinstance(g["structural_conflict"], bool)
    assert isinstance(g["adaptive_not_viable"], bool)
    # deep 诊断把 gap 挂上，不影响原有四层字段
    d = deep_diagnosis(rec)
    assert d["gap"]["grid_size"] == g["grid_size"]
    names = {c["name"] for c in d["candidates"]}
    assert any("v6" in n for n in names) and any("candC" in n for n in names)
    assert d["buckets"] and d["daily"] and d["walk_forward"] and d["loo"]


def _make_feature_db(tmp_path, worst_is_near_extreme):
    """构造 5 日 × 3 行的可识别性台账：失效日为极小值但几乎不分离。"""
    tmp_path.mkdir(parents=True, exist_ok=True)
    db = tmp_path / "feat.db"
    conn = sqlite3.connect(str(db))
    conn.execute(
        "CREATE TABLE next_day_forecasts (target_date TEXT, anchor_close REAL, "
        "actual_low REAL, actual_open REAL, band_width_pre_pct REAL, "
        "model_raw_gap_pct REAL, model_raw_amplitude_pct REAL, "
        "model_raw_first_bar_dispersion_pct REAL, model_raw_close REAL, regime TEXT, "
        "params_json TEXT, prob_sigma_pct REAL, prob_market_prior REAL, "
        "consensus_score REAL, confidence REAL)"
    )
    days = ["2026-11-17", "2026-11-18", "2026-11-19", "2026-11-20", "2026-11-23"]
    vals = [13.05, 13.81, 13.11, 13.03, 13.32] if worst_is_near_extreme else [
        13.81, 13.11, 13.32, 10.03, 13.05]
    for d, mkt in zip(days, vals, strict=False):
        for _ in range(3):
            conn.execute(
                "INSERT INTO next_day_forecasts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (d, 10.0, 9.7, 9.9, 5.5, None, None, None, None, None,
                 json.dumps({"KRONOS_NEXT_DAY_BAND_MODE": "v4"}),
                 5.5, mkt, 60.0, 45.0),
            )
    conn.commit()
    conn.close()
    return db


def test_feature_detectability_rejects_weak_extreme(tmp_path):
    """失效日"恰好取到最小值"不算可提前识别（分离比过低）。"""
    from scripts.backtest_kronos_ohlc_accuracy import check_feature_detectability

    worst = "2026-11-20"
    near = check_feature_detectability(_make_feature_db(tmp_path, True), worst)
    assert near["status"] == "ok"
    assert near["advance_detectable"] is False
    assert near["feature_extremes"]["prob_market_prior"]["worst_day_is_extreme"] is True
    assert near["feature_extremes"]["prob_market_prior"]["margin_ratio"] < 0.5
    assert near["coverage_pct"]["model_raw_gap_pct"] == 0.0
    assert near["coverage_pct"]["params_json"] == 100.0
    assert len(near["gap_attribution"]) == 5
    # 明显分离（失效日 10.03 远离其余 13.x）时可检出，证明判据不是恒 False
    far = check_feature_detectability(_make_feature_db(tmp_path / "far", False), worst)
    assert far["advance_detectable"] is True
    assert check_feature_detectability(tmp_path / "nope.db", worst)["status"] == "unavailable"


def _make_params_fixtures(tmp_path, with_params):
    tmp_path.mkdir(parents=True, exist_ok=True)
    ledger = tmp_path / "ledger.db"
    conn = sqlite3.connect(str(ledger))
    conn.execute("CREATE TABLE next_day_forecasts (target_date TEXT, params_json TEXT)")
    for _ in range(3):
        conn.execute("INSERT INTO next_day_forecasts VALUES (?,?)",
                     ("2026-12-14", json.dumps({"KRONOS_NEXT_DAY_BAND_MODE": "v4"})))
    conn.commit()
    conn.close()
    artifact = tmp_path / "artifact.json"
    payload = {"generated_at": "2026-12-13T21:39:08",
               "coverage": {"target_dates": {"2026-12-14": 3}}, "items": {}}
    if with_params:
        payload["params"] = {"KRONOS_NEXT_DAY_BAND_MODE": "v4"}
    artifact.write_text(json.dumps(payload), encoding="utf-8")
    return ledger, artifact


def test_params_trace_detects_missing_caliber_keys(tmp_path):
    """产物无口径留痕 → 不可自动核验；--params --strict 返回 2，补留痕后返回 0。"""
    from scripts import guard_four_price_caliber as guard

    ledger, artifact = _make_params_fixtures(tmp_path / "missing", False)
    r = guard.check_params_trace(ledger_db=ledger, artifact_json=artifact)
    assert r["status"] == "ok" and r["target_date"] == "2026-12-14"
    assert r["artifact_has_caliber_trace"] is False and r["auto_verifiable"] is False
    assert r["ledger_params_coverage_pct"] == 100.0
    assert r["ledger_params"]["KRONOS_NEXT_DAY_BAND_MODE"] == "v4"
    assert guard._main(["--ledger-db", str(ledger), "--artifact", str(artifact),
                        "--params"]) == 0
    assert guard._main(["--ledger-db", str(ledger), "--artifact", str(artifact),
                        "--params", "--strict"]) == 2

    ledger2, artifact2 = _make_params_fixtures(tmp_path / "present", True)
    r2 = guard.check_params_trace(ledger_db=ledger2, artifact_json=artifact2)
    assert r2["artifact_has_caliber_trace"] is True and r2["auto_verifiable"] is True
    assert guard._main(["--ledger-db", str(ledger2), "--artifact", str(artifact2),
                        "--params", "--strict"]) == 0


# ── 六轮深入：生产口径验收（口径错配） ─────────────────────────────────────
def _make_prod_caliber_db(tmp_path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    db = tmp_path / "ledger.db"
    conn = sqlite3.connect(str(db))
    conn.execute("""CREATE TABLE next_day_forecasts (
        stock_code TEXT, target_date TEXT, band_mode TEXT, band_width_pre_pct REAL,
        anchor_close REAL, pred_open REAL, pred_high REAL, pred_low REAL, pred_close REAL,
        actual_open REAL, actual_high REAL, actual_low REAL, actual_close REAL,
        params_json TEXT, row_state TEXT, actual_quality_reason TEXT, engine_tier TEXT)""")
    for group, n in (("v3", 3), ("v4", 3)):
        traced = group == "v3"
        for i in range(n):
            conn.execute(
                "INSERT INTO next_day_forecasts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                ("%06d" % i, "2026-12-11", "v3" if traced else None,
                 1.0 if traced else 0.0, 10.0, 10.0, 10.3, 9.7, 10.0,
                 10.0, 10.3, 9.7, 10.0,
                 json.dumps({"KRONOS_NEXT_DAY_BAND_MODE": group}),
                 None, None, "kronos"),
            )
    conn.commit()
    conn.close()
    return db


def test_production_diagnosis_splits_caliber_groups(tmp_path):
    """--production 按 params_json 分组、用台账最终四价恒等验收，默认加载仍只取 band 留痕行。"""
    from scripts import backtest_kronos_ohlc_accuracy as bt

    db = _make_prod_caliber_db(tmp_path / "prod")
    assert bt.IDENTITY_CALIBRATOR(10.3, 9.7, 10.0) == (10.3, 9.7)
    assert len(bt.load_rows(db)) == 3                      # 默认口径不变
    assert len(bt.load_rows(db, require_band_trace=False)) == 6
    pd = bt.production_diagnosis(db)
    assert pd["status"] == "ok" and pd["production_mode"] == "v4"
    assert set(pd["groups"]) == {"v3", "v4"}
    assert pd["groups"]["v3"]["n"] == 3 and pd["groups"]["v4"]["n"] == 3
    assert pd["n"] == 3 and pd["failures"] == []
    assert abs(pd["metrics"]["low_bias_median"]) < 0.001
    assert pd["daily_total"] == 0 and pd["daily"] == [] and pd["lodo"] == []
    assert abs(pd["distribution"]["median_pct"]) < 0.001
    assert len(pd["candidates"]) == 4
    assert {c["name"] for c in pd["candidates"]} == {
        "v4(生产恒等)", "fit(全窗口重拟合)", "v5", "v6"}
    assert all(isinstance(c["failures"], list) and isinstance(c["days_ok"], int)
               for c in pd["candidates"])
    assert pd["candidates"][0]["failures"] == []   # 恒等（线上真实口径）达标
    assert "low" in pd["fit_tables"] and "high" in pd["fit_tables"]
    assert bt.production_diagnosis(tmp_path / "missing.db")["status"] == "unavailable"


def test_production_flag_does_not_change_default_verdict(tmp_path, monkeypatch, capsys):
    """--production 只读分支返回 0；默认 main 的退出码仍由历史口径 check_thresholds 决定。"""
    import sys

    from scripts import backtest_kronos_ohlc_accuracy as bt

    db = _make_prod_caliber_db(tmp_path / "cli")
    monkeypatch.setattr(sys, "argv", ["bt", "--production", "--db", str(db)])
    assert bt.main() == 0
    assert "主验收口径" in capsys.readouterr().out

    rows = bt.load_rows(db)
    rec = bt.build_records(rows)
    expected = 1 if bt.check_thresholds(
        bt.simulate(rec, bt.make_calibrator(None))) else 0
    monkeypatch.setattr(sys, "argv", ["bt", "--db", str(db), "--mode", "v4"])
    assert bt.main() == expected
    assert "非主验收口径" in capsys.readouterr().out
