# -*- coding: utf-8 -*-
"""P1-1：/decision-signals/outcomes/stats 短 TTL 缓存与写端点失效。"""

from __future__ import annotations

from unittest.mock import patch

from api.v1.endpoints import decision_signals as ds_ep


def _stats_payload(tag: str = "base") -> dict:
    bucket = {
        "dimension": "action",
        "value": tag,
        "total": 1,
        "completed": 1,
        "unable": 0,
        "hit": 1,
        "miss": 0,
        "neutral": 0,
    }
    return {
        "engine_version": "v1",
        "horizons": ["3d"],
        "statuses": ["active"],
        "total": 1,
        "completed": 1,
        "unable": 0,
        "hit": 1,
        "miss": 0,
        "neutral": 0,
        "breakdowns": {"action": [bucket]},
    }


def test_outcome_stats_cache_hits_for_same_params_and_invalidates_on_write():
    ds_ep._outcome_stats_cache.clear()
    calls = {"n": 0}

    def _fake_get_stats(self, **kwargs):
        calls["n"] += 1
        return _stats_payload(f"v{calls['n']}")

    with patch.object(ds_ep.DecisionSignalOutcomeService, "get_stats", _fake_get_stats):
        r1 = ds_ep.get_outcome_stats(horizons=None, engine_version=None, statuses=None)
        r2 = ds_ep.get_outcome_stats(horizons=None, engine_version=None, statuses=None)
        assert calls["n"] == 1
        assert r1.breakdowns["action"][0].value == "v1"
        assert r2.breakdowns["action"][0].value == "v1"

        # 不同参数应独立缓存
        r3 = ds_ep.get_outcome_stats(horizons=["5d"], engine_version=None, statuses=None)
        assert calls["n"] == 2  # 不同参数未命中缓存，触发重算

        # 写端点主动失效后重新计算
        ds_ep._invalidate_outcome_stats()
        r4 = ds_ep.get_outcome_stats(horizons=None, engine_version=None, statuses=None)
        assert calls["n"] == 3
        assert r4.breakdowns["action"][0].value == "v3"
    ds_ep._outcome_stats_cache.clear()
