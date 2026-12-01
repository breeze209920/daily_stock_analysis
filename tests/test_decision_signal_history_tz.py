# -*- coding: utf-8 -*-
"""上游移植（2026-12-01 D6b，#2595）：历史决策信号按报告日 UTC 偏移换算。

原实现用 ``datetime.now().astimezone().tzinfo``（**当前**时刻的固定偏移）stamp
到历史 naive 时间戳上——跨夏令时边界时 created_at 被平移 1 小时。修复后用
``value.astimezone(utc)``（naive 按系统本地时区在该时刻的真实偏移换算）。
"""
import os
import time as _time
from datetime import datetime

import pytest

from src.services.decision_signal_service import DecisionSignalService

HAS_TZSET = hasattr(_time, "tzset") and os.name != "nt"


@pytest.mark.skipif(not HAS_TZSET, reason="requires a switchable process timezone")
@pytest.mark.parametrize(
    ("report_local", "expected_utc"),
    [
        (datetime(2024, 1, 16, 15, 55), datetime(2024, 1, 16, 20, 55)),
        (datetime(2024, 7, 16, 15, 55), datetime(2024, 7, 16, 19, 55)),
    ],
    ids=["standard-time", "daylight-time"],
)
def test_history_offsets_use_report_date_offset(report_local, expected_utc, monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")
    _time.tzset()
    try:
        assert (
            DecisionSignalService._coerce_history_created_at_to_utc_naive(report_local)
            == expected_utc
        )
    finally:
        monkeypatch.delenv("TZ")
        _time.tzset()


def test_naive_conversion_uses_current_local_offset():
    """不可切换时区平台上，naive 时间按系统本地时区在报告时刻的偏移换算。"""
    naive = datetime(2024, 1, 16, 12, 0)
    local_offset = naive.astimezone().utcoffset()
    converted = DecisionSignalService._coerce_history_created_at_to_utc_naive(naive)
    assert converted.tzinfo is None
    assert converted == (naive - local_offset)


def test_aware_input_normalizes_to_utc_naive():
    import datetime as _dt

    aware = datetime(2024, 1, 16, 12, 0, tzinfo=_dt.timezone.utc)
    out = DecisionSignalService._coerce_history_created_at_to_utc_naive(aware)
    assert out == datetime(2024, 1, 16, 12, 0)
    assert out.tzinfo is None
