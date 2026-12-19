# -*- coding: utf-8 -*-
"""自动操盘预测限价缓存测试：会话切换不得复用盘中口径。"""

from __future__ import annotations

from src.sim_trading import prediction_levels as levels


def _level_payload():
    return {
        "open": 10.0, "high": 10.5, "low": 9.5, "close": 10.1,
        "base_close": 10.0, "target_date": "2026-12-19",
        "as_of_date": "2026-12-18", "degraded": False,
    }


def test_cache_key_is_session_aware(monkeypatch):
    levels.clear_cache()
    tokens = iter(["2026-12-18:preclose", "2026-12-18:postclose", "2026-12-18:postclose"])
    monkeypatch.setattr(levels, "_cache_session_token", lambda: next(tokens))
    calls = {"n": 0}

    def fake_fetch(code):
        calls["n"] += 1
        return _level_payload()

    monkeypatch.setattr(levels, "_fetch_from_forecast", fake_fetch)
    try:
        first = levels.fetch_levels("600519")
        second = levels.fetch_levels("600519")   # 同会话命中缓存
        third = levels.fetch_levels("600519")    # 跨会话必须重新取数
        assert first == second == third
        assert calls["n"] == 2
    finally:
        levels.clear_cache()


def test_bypass_cache_always_refetches(monkeypatch):
    levels.clear_cache()
    monkeypatch.setattr(levels, "_cache_session_token", lambda: "2026-12-18:preclose")
    calls = {"n": 0}

    def fake_fetch(code):
        calls["n"] += 1
        return _level_payload()

    monkeypatch.setattr(levels, "_fetch_from_forecast", fake_fetch)
    try:
        levels.fetch_levels("600519", use_cache=False)
        levels.fetch_levels("600519", use_cache=False)
        assert calls["n"] == 2
    finally:
        levels.clear_cache()


def test_session_token_uses_shanghai_clock():
    token = levels._cache_session_token()
    assert len(token) in (19, 20)
    assert token.split(":")[1] in ("preclose", "postclose")
