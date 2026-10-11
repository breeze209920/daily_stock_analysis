# -*- coding: utf-8 -*-
"""Regression coverage for PredictionDriftAlertService ledger reading."""

from __future__ import annotations

from datetime import date

from src.services.prediction_drift_alert_service import PredictionDriftAlertService


class _FakeRow:
    def __init__(self, record_date, verify_horizons):
        self.record_date = record_date
        self.verify_horizons = verify_horizons


class _FakeScalars:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows


class _FakeResult:
    def __init__(self, rows):
        self._rows = rows

    def scalars(self):
        return _FakeScalars(self._rows)


class _FakeSession:
    def __init__(self, rows):
        self._rows = rows

    def execute(self, *args, **kwargs):
        return _FakeResult(self._rows)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class _FakeDb:
    def __init__(self, rows):
        self._rows = rows

    def get_session(self):
        return _FakeSession(self._rows)


def test_drift_reads_hit_bool_written_by_verification_service() -> None:
    """回归：必须读取写入方落库的 ``hit`` 布尔值，否则漂移防线永远「暂无台账数据」。

    2026-10-08 实测：台账 30 条全部已复核、字段键为
    ``{"fwd_return","hit","actual_close","mfe","mae","bench_median","bench_basis"}``，
    但漂移服务只认 ``outcome``，于是 ``--check`` 恒返回
    ``{"alert": false, "reason": "暂无台账数据", "details": []}``。
    """
    rows = [
        _FakeRow(date(2026, 10, 8), {"3": {"hit": True, "fwd_return": 0.01}}),
        _FakeRow(date(2026, 10, 8), {"3": {"hit": False, "fwd_return": -0.01}}),
        _FakeRow(date(2026, 10, 7), {"3": {"hit": True, "fwd_return": 0.02}}),
    ]
    svc = PredictionDriftAlertService(db_manager=_FakeDb(rows))

    rates = svc.compute_recent_daily_hit_rates(days=10, horizon=3)

    assert rates == [
        {"date": "2026-10-07", "hit": 1, "miss": 0, "total": 1, "hit_rate": 1.0},
        {"date": "2026-10-08", "hit": 1, "miss": 1, "total": 2, "hit_rate": 0.5},
    ]
    # 有样本时不应再落到「暂无台账数据」
    assert svc.detect_drift(rates)["reason"] != "暂无台账数据"


def test_drift_still_accepts_legacy_outcome_wording() -> None:
    """兼容历史/外部写入的 ``outcome: "hit"/"miss"`` 写法。"""
    rows = [
        _FakeRow(date(2026, 10, 8), {"3": {"outcome": "hit"}}),
        _FakeRow(date(2026, 10, 8), {"3": {"outcome": "miss"}}),
    ]
    svc = PredictionDriftAlertService(db_manager=_FakeDb(rows))

    rates = svc.compute_recent_daily_hit_rates(days=10, horizon=3)

    assert rates == [
        {"date": "2026-10-08", "hit": 1, "miss": 1, "total": 2, "hit_rate": 0.5},
    ]


def test_drift_ignores_entries_without_hit_or_outcome() -> None:
    """既无 hit 也无 outcome 的条目不得被计入样本。"""
    rows = [
        _FakeRow(date(2026, 10, 8), {"3": {"fwd_return": 0.01}}),
        _FakeRow(date(2026, 10, 8), {"1": {"hit": True}}),
    ]
    svc = PredictionDriftAlertService(db_manager=_FakeDb(rows))

    assert svc.compute_recent_daily_hit_rates(days=10, horizon=3) == []
