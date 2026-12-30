# -*- coding: utf-8 -*-
"""``/api/v1/jiayi-score/live`` 的「对照用哪一组固定预测」回归（不触网、不起服务）。

背景（2026-10-16 线上截图）：卡片上方的固定预测四价来自详情页那一轮推理，
实时动态行的对照值却固定读评分快照——同一张卡上出现两组预测数字
（卡片 8.29/8.48/8.20/8.34，动态行 8.25/8.31/8.06/8.16），偏差还算在读者看不到的那组上。
现在调用方可以把「它自己显示的那组」用 ref_* 传进来，偏差与风险提示即以它为准。
"""

from __future__ import annotations

import asyncio

import pytest

from api.v1.endpoints import jiayi_score as ep

SNAPSHOT = {
    "600001": {
        "name": "样例股",
        "trade_date": "2026-10-16",
        "prediction": {
            "open": 8.25, "high": 8.31, "low": 8.06, "close": 8.16,
            "prev_close": 8.27, "target_date": "2026-10-16",
        },
    }
}

QUOTE = {
    "price": 8.34, "open": 8.34, "high": 8.34, "low": 8.34, "prev_close": 8.27,
    "market_phase": "non_trading", "is_trading": False, "trade_date": "2026-10-16",
    "updated_at": "2026-10-16T15:00:00+08:00",
}

#: 调用方（卡片）交给后端的四价
REF = dict(ref_open=8.29, ref_high=8.48, ref_low=8.20, ref_close=8.34,
           ref_prev_close=8.27, ref_target_date="2026-10-16")


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    """评分快照与实时行情都换桩件：本文件只关心「用哪一组预测做对照」。"""
    monkeypatch.setattr(
        ep, "lookup_scores",
        lambda codes: {c: SNAPSHOT[c] for c in codes if c in SNAPSHOT})
    import src.services.kline_service as kline_service

    monkeypatch.setattr(kline_service, "fetch_realtime_quote", lambda code: dict(QUOTE))


def _call(**overrides):
    kwargs = dict(codes="600001", band_warn_pct=0.3, **REF)
    kwargs.update(overrides)
    return asyncio.run(ep.get_live_monitor(**kwargs))


def _item(payload):
    return payload["data"]["items"][0]


def test_single_code_quote_failure_does_not_abort_batch(monkeypatch):
    """单票行情异常只降级该票，其余标的仍返回，不整批 500。"""
    import src.services.kline_service as kline_service

    def _fetch(code: str):
        if code == "600002":
            raise RuntimeError("boom")
        return dict(QUOTE)

    monkeypatch.setattr(kline_service, "fetch_realtime_quote", _fetch)
    monkeypatch.setattr(
        ep,
        "lookup_scores",
        lambda codes: {c: SNAPSHOT["600001"] for c in codes if c in ("600001", "600002")},
    )

    payload = _call(codes="600001,600002")

    assert [i["stock_code"] for i in payload["data"]["items"]] == ["600001", "600002"]


def test_codes_beyond_batch_limit_are_reported_missing(monkeypatch):
    """超过单批 20 只上限的代码显式进入 missing，不再静默丢弃。"""
    codes = [f"6{index:05d}" for index in range(25)]
    monkeypatch.setattr(
        ep,
        "lookup_scores",
        lambda wanted: {c: SNAPSHOT["600001"] for c in wanted},
    )

    payload = _call(codes=",".join(codes))

    assert len(payload["data"]["items"]) == 20
    assert set(payload["data"]["missing"]) == set(codes[20:])


def test_caller_reference_wins_over_snapshot():
    item = _item(_call())

    # 回传的四价就是调用方那组（前端据此渲染对照值）
    assert item["prediction"] == {
        "open": 8.29, "high": 8.48, "low": 8.20, "close": 8.34,
        "prev_close": 8.27, "target_date": "2026-10-16",
    }
    assert item["prediction_trade_date"] == "2026-10-16"
    # 偏差按同一组算：实时 8.34 vs 预测开盘 8.29 = +0.60%；vs 预测收盘 8.34 = 0.00%
    assert item["monitor"]["compare"]["open_pct"] == pytest.approx(0.60, abs=0.02)
    assert item["monitor"]["compare"]["last_pct"] == pytest.approx(0.0, abs=0.02)
    # 快照那组（8.25 / … / 8.16）不再参与对照：它是线上截图里动态行显示的那组
    assert item["monitor"]["compare"]["last_pct"] != pytest.approx(2.21, abs=0.02)


def test_without_reference_keeps_snapshot_caliber():
    """老调用不传 ref_*：维持原口径（读评分快照），不静默改变行为。"""
    item = _item(_call(**{key: None for key in REF}))

    assert item["prediction"]["close"] == 8.16
    assert item["prediction_trade_date"] == "2026-10-16"
    # 实时 8.34 vs 快照 8.16 = +2.21%（线上截图里动态行给出的那个偏差）
    assert item["monitor"]["compare"]["last_pct"] == pytest.approx(2.21, abs=0.02)


def test_premarket_quote_is_not_comparable_and_reports_guard(monkeypatch):
    """盘前快照不得当作当日收盘口径：对照不可比并给出 quote_not_closed 提示。"""
    import src.services.kline_service as kline_service

    premarket_quote = dict(QUOTE)
    premarket_quote.update({"market_phase": "premarket", "is_trading": False})
    monkeypatch.setattr(kline_service, "fetch_realtime_quote", lambda code: dict(premarket_quote))

    item = _item(_call())

    assert item["monitor"]["compare"]["comparable"] is False
    assert "quote_not_closed" in [w["code"] for w in item["monitor"]["warnings"]]


def test_partial_reference_does_not_borrow_snapshot_values():
    """只传一部分：缺的那一项留空，不拿快照的数字补位（否则又是两组数混用）。"""
    item = _item(_call(ref_high=None, ref_low=None))

    assert item["prediction"]["open"] == 8.29
    assert item["prediction"]["high"] is None and item["prediction"]["low"] is None
    assert item["monitor"]["compare"]["open_pct"] is None
    assert "prediction_unavailable" in [w["code"] for w in item["monitor"]["warnings"]]


def test_stocks_endpoint_enables_prefer_ledger(monkeypatch):
    """个股栏/中控台走的 /stocks：必须向 lookup_scores 传 prefer_ledger=True（入库口径）。"""
    captured = {}

    def _lookup(codes, **kwargs):
        captured.update(kwargs)
        return {}

    monkeypatch.setattr(ep, "lookup_scores", _lookup)
    monkeypatch.setattr(ep, "snapshot_meta", lambda: {})

    payload = asyncio.run(ep.get_stocks(codes="600001"))

    assert captured.get("prefer_ledger") is True
    assert payload["success"] is True


def test_live_endpoint_does_not_enable_prefer_ledger(monkeypatch):
    """/live 保持原契约：只传 codes，不带 prefer_ledger（对照由调用方 ref_* 决定）。"""
    captured = {}

    def _lookup(codes, **kwargs):
        captured.update(kwargs)
        return {c: SNAPSHOT[c] for c in codes if c in SNAPSHOT}

    monkeypatch.setattr(ep, "lookup_scores", _lookup)

    _call()

    assert "prefer_ledger" not in captured
