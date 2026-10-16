# -*- coding: utf-8 -*-
"""``/api/v1/intraday/*`` 供数 API 的契约回归（不触网、不起服务）。

面板要的就是这两件事：① 盯盘快照（市场环境 + 个股分钟级预测 + 运行状态 + 今日信号）；
② 信号台账。这里用假服务锁住「载荷形状」「codes 归一化与上限」「refresh 透传」
以及「信号读取失败不影响快照」四条契约。
"""

from __future__ import annotations

import asyncio

import pytest
from fastapi import HTTPException

from api.v1.endpoints import intraday as ep


class _FakeService:
    def __init__(self):
        self.forced: list = []
        self.signal_calls: list = []
        self.fail_snapshot = False
        self.fail_signals = False

    def cached_watch_snapshot(self, codes=None, *, force=False):
        if self.fail_snapshot:
            raise RuntimeError("boom")
        self.forced.append(force)
        return {
            "generated_at": "2026-10-16T10:30:00",
            "market": {
                "regime": {"regime": "range", "label": "震荡整理", "score": 0.0},
                "sentiment": {"level": "neutral", "label": "中性"},
            },
            "stocks": [
                {"code": (codes or ["TEST"])[0], "source": "engine_cycle", "score": 82.0},
            ],
            "cache": {"hit": False, "age_seconds": 0.0, "ttl_seconds": 15},
        }

    def status(self):
        return {"enabled": True, "in_session": True, "session": "morning", "cycles": 3,
                "last_duration_ms": 4200, "observed_stocks": 1}

    def recent_signals(self, days=1, limit=50):
        if self.fail_signals:
            raise RuntimeError("ledger down")
        self.signal_calls.append((days, limit))
        return [{"code": "TEST", "signal_type": "entry_buy", "trade_date": "2026-10-16"}]


@pytest.fixture()
def fake(monkeypatch):
    service = _FakeService()
    monkeypatch.setattr(ep, "_SERVICE", service)
    return service


def test_watch_payload_shape(fake):
    out = asyncio.run(ep.get_intraday_watch(
        codes="600519,600519, 000001 ", refresh=True, include_signals=True, signals_limit=5))

    assert out["success"] is True
    data = out["data"]
    assert data["watch_count"] == 1
    assert data["snapshot"]["stocks"][0]["source"] == "engine_cycle"
    assert data["status"]["cycles"] == 3
    assert data["signals"][0]["signal_type"] == "entry_buy"
    # refresh 透传 + 去重/大写化（重复代码只算一次）
    assert fake.forced == [True]
    assert fake.signal_calls == [(1, 5)]


def test_watch_without_signals_skips_ledger(fake):
    out = asyncio.run(ep.get_intraday_watch(
        codes=None, refresh=False, include_signals=False, signals_limit=20))
    assert "signals" not in out["data"]
    assert fake.signal_calls == []
    assert fake.forced == [False]


def test_watch_survives_ledger_failure(fake):
    """台账读不到（新库/锁冲突）时，快照主体照常返回，面板不至于整块空白。"""
    fake.fail_signals = True
    out = asyncio.run(ep.get_intraday_watch(
        codes="600519", refresh=False, include_signals=True, signals_limit=20))
    assert out["data"]["snapshot"]["stocks"]
    assert out["data"]["signals"] == []


def test_watch_snapshot_failure_is_500(fake):
    fake.fail_snapshot = True
    with pytest.raises(HTTPException) as exc:
        asyncio.run(ep.get_intraday_watch(
            codes="600519", refresh=False, include_signals=False, signals_limit=20))
    assert exc.value.status_code == 500


def test_signals_endpoint_returns_items(fake):
    out = asyncio.run(ep.get_intraday_signals(days=3, limit=10))
    assert out["success"] is True
    assert out["data"]["count"] == 1
    assert out["data"]["days"] == 3
    assert fake.signal_calls == [(3, 10)]


def test_codes_are_capped_and_normalized():
    raw = ",".join(f"60000{i}" for i in range(50))
    codes = ep._normalize_codes(raw)
    assert len(codes) == ep.MAX_CODES
    assert codes[0] == "600000"
    assert ep._normalize_codes("") == []
    assert ep._normalize_codes(None) == []
