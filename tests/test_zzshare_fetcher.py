# -*- coding: utf-8 -*-
"""zzshare 批量快照适配的离线单测：代码映射、字段标准化与匿名限频自约束。"""

from __future__ import annotations

import pandas as pd
import pytest

from data_provider import zzshare_fetcher
from data_provider.realtime_types import RealtimeSource


class _FakeApi:
    def __init__(self, frame):
        self._frame = frame
        self.calls = []

    def rt_k(self, ts_code):
        self.calls.append(ts_code)
        return self._frame


def _frame():
    return pd.DataFrame([
        {
            "ts_code": "600519.SH", "name": "贵州茅台", "pre_close": 1481.06,
            "open": 1470.58, "high": 1494.74, "low": 1462.0, "close": 1481.78,
            "vol": 3982832, "amount": 5.897556e9,
        },
        {
            "ts_code": "000001.SZ", "name": "平安银行", "pre_close": 12.1,
            "open": 12.09, "high": 12.2, "low": 11.92, "close": 12.19,
            "vol": 153325541, "amount": 1.849947e9,
        },
    ])


@pytest.mark.parametrize("raw,expected", [
    ("600519", "600519.SH"),
    ("SH600519", "600519.SH"),
    ("000001", "000001.SZ"),
    ("300750", "300750.SZ"),
    ("830799", "830799.BJ"),
    ("920001", "920001.BJ"),
    ("600519.SH", "600519.SH"),
    ("AAPL", None),
    ("", None),
])
def test_to_ts_code(raw, expected):
    assert zzshare_fetcher._to_ts_code(raw) == expected


def test_batch_quotes_are_normalized(monkeypatch):
    monkeypatch.setenv("ZZSHARE_TOKEN", "token-for-test")
    api = _FakeApi(_frame())
    monkeypatch.setattr(zzshare_fetcher, "_get_api", lambda token: api)

    quotes = zzshare_fetcher.get_realtime_quotes_batch(["600519", "000001", "300750"])

    assert set(quotes) == {"600519", "000001"}
    moutai = quotes["600519"]
    assert moutai.source is RealtimeSource.ZZSHARE
    assert moutai.price == pytest.approx(1481.78)
    assert moutai.pre_close == pytest.approx(1481.06)
    assert moutai.change_pct == pytest.approx(0.0486, abs=1e-3)
    assert moutai.volume == 3982832
    assert moutai.market == "cn"
    # 一次合并请求覆盖全部有效代码
    assert api.calls == ["000001.SZ,300750.SZ,600519.SH"]


def test_batch_failure_returns_empty_without_raising(monkeypatch):
    monkeypatch.setenv("ZZSHARE_TOKEN", "token-for-test")

    class _BoomApi:
        def rt_k(self, ts_code):
            raise RuntimeError("rate limited")

    monkeypatch.setattr(zzshare_fetcher, "_get_api", lambda token: _BoomApi())
    assert zzshare_fetcher.get_realtime_quotes_batch(["600519"]) == {}


def test_anonymous_calls_are_self_throttled(monkeypatch):
    monkeypatch.delenv("ZZSHARE_TOKEN", raising=False)
    api = _FakeApi(_frame())
    monkeypatch.setattr(zzshare_fetcher, "_get_api", lambda token: api)
    monkeypatch.setattr(zzshare_fetcher, "_last_anonymous_call", 0.0)

    first = zzshare_fetcher.get_realtime_quotes_batch(["600519"])
    assert first  # 首次匿名调用放行
    calls_after_first = len(api.calls)
    second = zzshare_fetcher.get_realtime_quotes_batch(["600519"])
    assert second == {}  # 窗口内第二次直接跳过，不再外呼
    assert len(api.calls) == calls_after_first
