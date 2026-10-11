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


def test_factor_bucket_mapping_matches_heuristic_buckets():
    assert ledger.factor_bucket("封单强度", {"seal_strength_pct": 25}) == "ge20"
    assert ledger.factor_bucket("封单强度", {"seal_strength_pct": 1}) == "lt2"
    assert ledger.factor_bucket("首封时间", {"first_seal_time": "09:25:00"}) == "le0925"
    assert ledger.factor_bucket("首封时间", {"first_seal_time": "14:40:00"}) == "gt1400"
    assert ledger.factor_bucket("炸板", {"broken_count": 0}) == "lt1"
    assert ledger.factor_bucket("炸板", {"broken_count": 3}) == "ge2"
    assert ledger.factor_bucket("板块合力", {"sector_zt_count": 6}) == "ge5"
    assert ledger.factor_bucket("板块合力", {"sector_zt_count": 1}) == "lt2"
    assert ledger.factor_bucket("封单强度", {"seal_strength_pct": None}) is None


def _synthetic_ladder(strength: str, count: int):
    strong = strength == "strong"
    rows = []
    for i in range(count):
        rows.append({
            "code": f"{'6000' if strong else '0001'}{i:02d}",
            "name": f"{'强' if strong else '弱'}{i}",
            "board_count": 2,
            "limit_up_prob": 40.0 if strong else 10.0,
            "seal_strength_pct": 25.0 if strong else 1.0,
            "first_seal_time": "09:25:00" if strong else "14:40:00",
            "broken_count": 0 if strong else 2,
            "sector_zt_count": 6 if strong else 1,
            "turnover_rate": 3.0,
            "limit_up_prob_factors": [],
        })
    return {"date": "20261009", "board_stocks": rows}


def test_fit_factors_marks_only_buckets_with_enough_samples(tmp_path, monkeypatch):
    _use_tmp_ledger(tmp_path, monkeypatch)
    monkeypatch.setenv("LIMIT_UP_FACTOR_FIT_PATH", str(tmp_path / "fit.json"))
    ledger.record_ladder(_synthetic_ladder("strong", 40), as_of_date="2026-10-09", target_date="2026-10-12")
    ledger.record_ladder(_synthetic_ladder("weak", 40), as_of_date="2026-10-09", target_date="2026-10-12")
    monkeypatch.setattr(
        ledger, "_load_actual",
        lambda code, day: (
            {"high": 10.0, "close": 10.0, "pct_chg": 10.0} if code.startswith("6000")
            else {"high": 10.0, "close": 9.0, "pct_chg": -1.0}
        ),
    )
    assert ledger.verify_pending(today=date(2026, 10, 13)) == 80

    fit = ledger.fit_factors(days=3650, min_samples=30)
    assert fit["samples"] == 80
    assert fit["overall_rate_pct"] == 50.0
    strength = fit["factors"]["封单强度"]
    assert strength["ge20"]["applied"] is True
    assert strength["ge20"]["multiplier"] == 2.0  # 100% / 50% = 2.0（上限截断）
    assert strength["lt2"]["applied"] is True
    assert strength["lt2"]["multiplier"] == 0.5  # 0% / 50% = 0 → 下限截断
    assert fit["factors"]["炸板"]["ge2"]["multiplier"] == 0.5
    assert fit["factors"]["板块合力"]["ge5"]["multiplier"] == 2.0

    written = ledger.write_factor_fit(days=3650, min_samples=30)
    assert written["path"].endswith("fit.json")

    # 样本门槛抬高后不再接管
    strict = ledger.fit_factors(days=3650, min_samples=100)
    assert strict["factors"]["封单强度"]["ge20"]["applied"] is False


def test_prob_version_is_stamped_and_fit_only_uses_current_version(tmp_path, monkeypatch):
    """换公式必须换版本戳：跨代样本混在一起拟合，倍率就是脏的。"""
    _use_tmp_ledger(tmp_path, monkeypatch)
    ledger.record_ladder(_synthetic_ladder("strong", 40), as_of_date="2026-10-09", target_date="2026-10-12")
    ledger.record_ladder(_synthetic_ladder("weak", 40), as_of_date="2026-10-09", target_date="2026-10-12")
    monkeypatch.setattr(
        ledger, "_load_actual",
        lambda code, day: (
            {"high": 10.0, "close": 10.0, "pct_chg": 10.0} if code.startswith("6000")
            else {"high": 10.0, "close": 9.0, "pct_chg": -1.0}
        ),
    )
    assert ledger.verify_pending(today=date(2026, 10, 13)) == 80
    assert {r["prob_version"] for r in ledger.list_recent(days=3650)} == {ledger.PROB_VERSION}

    # 把一半行改标成初代公式（模拟此前留下的旧代际样本）
    conn = ledger._connect()
    conn.execute(
        "UPDATE limit_up_prob SET prob_version = ? WHERE stock_code LIKE '0001%'",
        (ledger.LEGACY_PROB_VERSION,),
    )
    conn.commit()
    conn.close()

    current = ledger.fit_factors(days=3650, min_samples=30)
    assert current["version"] == ledger.PROB_VERSION
    assert current["samples"] == 40                                  # 只用当前版本
    assert current["versions"][ledger.LEGACY_PROB_VERSION] == 40     # 旧代际如实报出

    everything = ledger.fit_factors(days=3650, min_samples=30, version=None)
    assert everything["samples"] == 80
