# -*- coding: utf-8 -*-
"""打板概率台账：留存不可修改、次日回填、校准汇总。"""
from __future__ import annotations

from datetime import date

from src.services import limit_up_prob_ledger as ledger


def _ladder():
    return {
        "date": "20261009",
        "board_stocks": [
            {
                "code": "600825", "name": "新华传媒", "board_count": 9,
                "limit_up_prob": 45.9, "limit_up_prob_base": 45.9, "limit_up_prob_prior": "pool",
                "seal_strength_pct": 10.85, "seal_amount_yi": 14.21, "first_seal_time": "09:25:00",
                "broken_count": 0, "sector_zt_count": 5, "turnover_rate": 3.2,
                "limit_up_prob_factors": [{"name": "封单强度", "value": "10.85%", "multiplier": 1.35}],
                "limit_up_prob_reasons": ["基准：示例"],
            },
            {
                "code": "002733", "name": "雄韬股份", "board_count": 2,
                "limit_up_prob": 21.7, "limit_up_prob_base": 15.1, "limit_up_prob_prior": "historical",
                "seal_strength_pct": 3.0, "seal_amount_yi": 1.98, "first_seal_time": "09:31:03",
                "broken_count": 0, "sector_zt_count": 6, "turnover_rate": 5.0,
                "limit_up_prob_factors": [{"name": "封单强度", "value": "3%", "multiplier": 0.8}],
                "limit_up_prob_reasons": ["基准：示例"],
            },
        ],
    }


def _use_tmp_ledger(tmp_path, monkeypatch):
    monkeypatch.setenv("LIMIT_UP_PROB_LEDGER_PATH", str(tmp_path / "lup.db"))


def test_record_ladder_is_idempotent_and_keeps_first_write(tmp_path, monkeypatch):
    _use_tmp_ledger(tmp_path, monkeypatch)
    assert ledger.record_ladder(_ladder(), as_of_date="2026-10-09", target_date="2026-10-12") == 2
    # 同 (股票, 目标日) 重复写入不覆盖
    changed = _ladder()
    changed["board_stocks"][0]["limit_up_prob"] = 99.0
    assert ledger.record_ladder(changed, as_of_date="2026-10-09", target_date="2026-10-12") == 0

    rows = {r["stock_code"]: r for r in ledger.list_recent(days=3650)}
    assert set(rows) == {"600825", "002733"}
    assert rows["600825"]["limit_up_prob"] == 45.9
    assert rows["600825"]["target_date"] == "2026-10-12"
    assert rows["002733"]["base_prob"] == 15.1
    assert rows["002733"]["prior"] == "historical"


def test_verify_pending_backfills_actual_outcome(tmp_path, monkeypatch):
    _use_tmp_ledger(tmp_path, monkeypatch)
    ledger.record_ladder(_ladder(), as_of_date="2026-10-09", target_date="2026-10-12")

    def _fake_actual(code, day):
        if code == "600825":
            return {"high": 12.61, "close": 12.61, "pct_chg": 10.0}
        return None

    monkeypatch.setattr(ledger, "_load_actual", _fake_actual)
    # 目标日 2026-10-12 需「已到期」才会回填（真实运行由收盘后自然满足）
    assert ledger.verify_pending(today=date(2026, 10, 13)) == 1
    assert ledger.verify_pending(today=date(2026, 10, 11)) == 0

    rows = {r["stock_code"]: r for r in ledger.list_recent(days=3650)}
    assert rows["600825"]["promoted"] == 1
    assert rows["600825"]["actual_close"] == 12.61
    assert rows["002733"]["promoted"] is None


def test_stats_reports_prob_height_and_factor_lift(tmp_path, monkeypatch):
    _use_tmp_ledger(tmp_path, monkeypatch)
    ledger.record_ladder(_ladder(), as_of_date="2026-10-09", target_date="2026-10-12")

    monkeypatch.setattr(
        ledger, "_load_actual",
        lambda code, day: {"high": 10.0, "close": 10.0, "pct_chg": 0.0},
    )
    assert ledger.verify_pending(today=date(2026, 10, 13)) == 2

    report = ledger.stats(days=3650)
    assert report["verified"] == 2
    assert report["overall"]["rate_pct"] == 0.0
    assert set(report["by_prob"]) == {"30~60（中性）", "<30（偏弱）"}
    assert report["by_height"]["9"]["n"] == 1
    lift = report["by_factor"]["封单强度"]
    assert lift["boost_gt1"]["n"] == 1 and lift["neutral_or_cut_le1"]["n"] == 1
