# -*- coding: utf-8 -*-
"""大盘天气·次日预报的纯计算核心单测（不触网、不读库）。"""

from __future__ import annotations

import json
from datetime import datetime

import pytest

from src.services.market_weather_forecast_service import (
    BAND_CEIL_PCT,
    BAND_FLOOR_PCT,
    DIMENSION_WEIGHTS,
    MAIN_NET_INFLOW_SATURATION_YI,
    CapitalSnapshot,
    ForecastInputs,
    GlobalSnapshot,
    IndexSnapshot,
    MarketProxyPoint,
    MarketWeatherForecastService,
    SentimentSnapshot,
    _extract_main_net_inflow_yi,
    _score_capital,
    build_next_day_forecast,
)

AS_OF = datetime(2026, 10, 15, 9, 30)


def _history(
    avg_pcts,
    *,
    amounts=None,
    up_count=3200,
    down_count=1700,
    limit_up=70,
    limit_down=8,
    start_day: int = 1,
):
    points = []
    for offset, avg_pct in enumerate(avg_pcts):
        points.append(
            MarketProxyPoint(
                trade_date=f"2026-09-{start_day + offset:02d}",
                stock_count=5000,
                avg_pct=float(avg_pct),
                up_count=up_count,
                down_count=down_count,
                limit_up_count=limit_up,
                limit_down_count=limit_down,
                total_amount_yi=float(amounts[offset]) if amounts else 15000.0,
            )
        )
    return tuple(points)


def _inputs(**overrides) -> ForecastInputs:
    base = dict(
        as_of=AS_OF,
        anchor_trade_date="2026-09-25",
        target_trade_date="2026-09-26",
        market_history=_history([0.35] * 10 + [0.6] * 5 + [0.9] * 5),
        market_history_source="data/warehouse.duckdb",
        index=IndexSnapshot(
            symbol="sh000001",
            name="上证指数",
            close=3800.0,
            change_pct=0.65,
            trend="UP",
            trend_label="多头排列（上行趋势）",
            ma_alignment="多头排列 MA5>MA10>MA20",
            signal_score=68.0,
            ma20=3750.0,
            ma60=3700.0,
            rsi_12=58.5,
            macd_status="金叉",
            volume_ratio_5d=1.18,
            volume_trend="放量",
            as_of="2026-09-25T15:30:00",
        ),
        regime={"regime": "trend_up", "features": {"amplitude_pct20": 1.15, "ret20_pct": 4.2}},
        review_stats={
            "up_count": 3300,
            "down_count": 1600,
            "limit_up_count": 78,
            "limit_down_count": 6,
            "total_amount": 19500,
            "stats_source": "review_live",
        },
        capital=CapitalSnapshot(
            main_net_inflow_yi=85.0,
            main_net_inflow_trade_date="2026-09-25",
            margin_balance_yi=18400.0,
            margin_change_yi=52.0,
            dragon_tiger_net_buy_yi=6.5,
            institution_buy_count=9,
            trader_buy_count=14,
            as_of="2026-09-25T15:30:00",
        ),
        sentiment=SentimentSnapshot(
            limit_up_count=78,
            limit_down_count=6,
            fry_board_rate_pct=12.0,
            prev_limit_up_avg_return_pct=2.4,
            profit_effect_score=8.0,
            profit_effect_label="极佳",
            highest_board=5,
            as_of="2026-09-25T16:10:00",
        ),
        global_snapshot=GlobalSnapshot(
            global_score=1.1, risk_posture="risk_on", as_of="2026-09-25T08:20:00"
        ),
    )
    base.update(overrides)
    return ForecastInputs(**base)


# ----------------------------------------------------------------------
# 方向与概率
# ----------------------------------------------------------------------


def test_bullish_inputs_yield_up_direction_and_normalized_probabilities():
    forecast = build_next_day_forecast(_inputs())
    direction = forecast["direction"]

    assert direction["label"] == "up"
    assert direction["label_cn"] == "偏多"
    assert direction["composite_score"] > 0
    probs = direction["probabilities"]
    assert probs["up"] > probs["down"]
    assert probs["up"] + probs["flat"] + probs["down"] == pytest.approx(1.0, abs=1e-3)
    assert direction["confidence"] in {"高", "中", "低"}
    assert forecast["status"] in {"ok", "partial"}


def test_bearish_inputs_yield_down_direction():
    forecast = build_next_day_forecast(
        _inputs(
            market_history=_history(
                [-0.4] * 10 + [-0.9] * 5 + [-1.4] * 5, up_count=900, down_count=4200, limit_up=8, limit_down=60
            ),
            index=IndexSnapshot(
                symbol="sh000001",
                name="上证指数",
                close=3600.0,
                change_pct=-1.4,
                trend="DOWN",
                trend_label="空头排列（下行趋势）",
                signal_score=32.0,
                ma20=3700.0,
                rsi_12=38.0,
                volume_ratio_5d=1.25,
                volume_trend="放量",
                as_of="2026-09-25T15:30:00",
            ),
            review_stats={
                "up_count": 900,
                "down_count": 4200,
                "limit_up_count": 8,
                "limit_down_count": 62,
            },
            capital=CapitalSnapshot(main_net_inflow_yi=-90.0, margin_change_yi=-60.0),
            sentiment=SentimentSnapshot(
                fry_board_rate_pct=52.0,
                prev_limit_up_avg_return_pct=-3.5,
                profit_effect_score=2.0,
                limit_up_count=8,
                limit_down_count=62,
            ),
            global_snapshot=GlobalSnapshot(global_score=-1.4, risk_posture="risk_off"),
        )
    )
    assert forecast["direction"]["label"] == "down"
    assert forecast["direction"]["composite_score"] < 0
    assert forecast["direction"]["probabilities"]["down"] > forecast["direction"]["probabilities"]["up"]


def test_neutral_inputs_yield_sideways_with_flat_peak():
    forecast = build_next_day_forecast(
        _inputs(
            market_history=_history([0.05] * 20, up_count=2500, down_count=2400),
            index=IndexSnapshot(
                symbol="sh000001",
                name="上证指数",
                close=3800.0,
                change_pct=0.02,
                trend="CONSOLIDATION",
                signal_score=50.0,
                ma20=3800.0,
                rsi_12=50.0,
                as_of="2026-09-25T15:30:00",
            ),
            review_stats={
                "up_count": 2500,
                "down_count": 2400,
                "limit_up_count": 40,
                "limit_down_count": 35,
            },
            capital=CapitalSnapshot(main_net_inflow_yi=1.0, margin_change_yi=-1.0),
            sentiment=SentimentSnapshot(
                fry_board_rate_pct=20.0,
                prev_limit_up_avg_return_pct=0.0,
                profit_effect_score=5.0,
            ),
            global_snapshot=GlobalSnapshot(global_score=0.0, risk_posture="neutral"),
        )
    )
    direction = forecast["direction"]
    assert direction["label"] == "sideways"
    assert direction["probabilities"]["flat"] == max(direction["probabilities"].values())


# ----------------------------------------------------------------------
# 缺失维度处理与完备度
# ----------------------------------------------------------------------


def test_missing_dimensions_are_dropped_and_weights_renormalized():
    forecast = build_next_day_forecast(
        _inputs(capital=None, sentiment=None, global_snapshot=None, index=None)
    )
    dimensions = {d["key"]: d for d in forecast["dimensions"]}
    assert dimensions["capital"]["score"] is None
    assert dimensions["sentiment"]["score"] is None
    assert dimensions["global"]["score"] is None
    assert dimensions["trend"]["score"] is None
    assert set(forecast["data_support"]["missing_keys"]) == {"trend", "capital", "sentiment", "global"}
    assert forecast["data_support"]["completeness"] == pytest.approx(
        (len(DIMENSION_WEIGHTS) - 4) / len(DIMENSION_WEIGHTS), abs=1e-3
    )

    available = [d for d in forecast["dimensions"] if d["score"] is not None]
    for item in available:
        assert item["weight"] == pytest.approx(DIMENSION_WEIGHTS[item["key"]], abs=1e-9)
    for item in forecast["dimensions"]:
        if item["score"] is None:
            assert item["weight"] == 0.0
            assert item["contribution"] == 0.0

    total_weight = sum(DIMENSION_WEIGHTS[d["key"]] for d in available)
    expected = sum(d["score"] * DIMENSION_WEIGHTS[d["key"]] for d in available) / total_weight
    assert forecast["direction"]["composite_score"] == pytest.approx(expected, abs=1e-4)


def test_breadth_falls_back_to_warehouse_history():
    forecast = build_next_day_forecast(
        _inputs(
            review_stats={},
            market_history=_history([0.5] * 20, up_count=4000, down_count=800, limit_up=90, limit_down=3),
        )
    )
    breadth = next(d for d in forecast["dimensions"] if d["key"] == "breadth")
    assert breadth["status"] == "ok"
    assert breadth["score"] > 0
    assert any("仓库" in item for item in breadth["evidence"] + [breadth["source"]])
    assert breadth["as_of"] == "2026-09-20"


def test_insufficient_data_returns_explicit_status_without_fabricating():
    forecast = build_next_day_forecast(
        _inputs(
            market_history=(),
            index=None,
            regime={},
            review_stats={},
            capital=None,
            sentiment=None,
            global_snapshot=None,
            notes=("日线仓库聚合失败",),
        )
    )
    assert forecast["status"] == "insufficient_data"
    assert forecast["direction"]["label"] == "unknown"
    assert forecast["direction"]["probabilities"] == {"up": None, "flat": None, "down": None}
    assert forecast["direction"]["composite_score"] is None
    assert forecast["data_support"]["completeness"] == 0.0
    assert forecast["volatility"]["band_pct"] is None
    assert len(forecast["data_support"]["missing_keys"]) == len(DIMENSION_WEIGHTS)


# ----------------------------------------------------------------------
# 波动区间 / 量能 / 资金 / 情绪
# ----------------------------------------------------------------------


def test_volatility_band_is_bounded_and_monotone_in_direction_score():
    weak = build_next_day_forecast(_inputs())
    strong = build_next_day_forecast(
        _inputs(
            index=IndexSnapshot(
                symbol="sh000001",
                name="上证指数",
                close=3800.0,
                change_pct=1.2,
                trend="UP",
                signal_score=88.0,
                ma20=3600.0,
                rsi_12=62.0,
                as_of="2026-09-25T15:30:00",
            ),
            capital=CapitalSnapshot(main_net_inflow_yi=160.0, margin_change_yi=90.0),
            sentiment=SentimentSnapshot(profit_effect_score=10.0, fry_board_rate_pct=5.0),
        )
    )

    band = strong["volatility"]["band_pct"]
    assert BAND_FLOOR_PCT <= band <= BAND_CEIL_PCT
    assert strong["volatility"]["pred_low_pct"] < strong["volatility"]["pred_close_pct"]
    assert strong["volatility"]["pred_close_pct"] < strong["volatility"]["pred_high_pct"]
    assert strong["volatility"]["range_pct"] == pytest.approx(
        strong["volatility"]["pred_high_pct"] - strong["volatility"]["pred_low_pct"], abs=1e-3
    )
    points = strong["volatility"]["points"]
    assert points["pred_low"] < points["pred_close"] < points["pred_high"]
    assert strong["direction"]["composite_score"] > weak["direction"]["composite_score"]
    assert points["pred_close"] > weak["volatility"]["points"]["pred_close"]


def test_volume_block_reports_regime_and_expected_change():
    rising = build_next_day_forecast(
        _inputs(market_history=_history([0.6] * 20, amounts=[10000] * 15 + [16000] * 5))
    )
    assert rising["volume"]["regime"] == "放量"
    assert rising["volume"]["expected_change_pct"] > 0
    assert rising["volume"]["ratio_3d_5d"] > 1.1

    shrinking = build_next_day_forecast(
        _inputs(market_history=_history([-0.6] * 20, amounts=[18000] * 15 + [11000] * 5))
    )
    assert shrinking["volume"]["regime"] == "缩量"
    assert shrinking["volume"]["expected_change_pct"] < 0
    volume_dim = next(d for d in shrinking["dimensions"] if d["key"] == "volume")
    assert volume_dim["score"] > 0  # 缩量下跌：恐慌略有缓解，符号与动能相反


def test_volume_falls_back_to_index_ratio_without_history():
    forecast = build_next_day_forecast(
        _inputs(
            market_history=_history([0.4] * 3),
            index=IndexSnapshot(
                symbol="sh000001",
                name="上证指数",
                close=3800.0,
                change_pct=0.4,
                signal_score=60.0,
                volume_ratio_5d=0.82,
                volume_trend="缩量",
                as_of="2026-09-25T15:30:00",
            ),
        )
    )
    volume_dim = next(d for d in forecast["dimensions"] if d["key"] == "volume")
    assert volume_dim["status"] == "partial"
    assert any("量比" in item for item in volume_dim["evidence"])
    assert forecast["volume"]["expected_change_pct"] is None


def test_capital_and_sentiment_labels_follow_thresholds():
    outflow = build_next_day_forecast(
        _inputs(
            capital=CapitalSnapshot(main_net_inflow_yi=-120.0, margin_change_yi=-80.0),
            sentiment=SentimentSnapshot(
                fry_board_rate_pct=55.0, prev_limit_up_avg_return_pct=-4.0, profit_effect_score=1.0
            ),
        )
    )
    assert outflow["capital_flow"]["label"] == "净流出"
    assert outflow["sentiment"]["label"] == "情绪偏冷"

    neutral = build_next_day_forecast(_inputs(capital=None, sentiment=None))
    assert neutral["capital_flow"]["label"] == "数据不足"
    assert neutral["sentiment"]["label"] == "数据不足"


def test_explainability_and_json_serializability():
    forecast = build_next_day_forecast(_inputs())
    assert forecast["schema_version"] == "market-weather-forecast-v1"
    assert "不构成投资建议" in forecast["disclaimer"]
    explain = forecast["explain"]
    assert "综合分" in explain["summary"]
    assert explain["reasons"], "至少给出一条主因"
    assert forecast["data_support"]["missing_keys"] == []
    for item in forecast["dimensions"]:
        assert set(item) >= {"key", "label", "score", "weight", "contribution", "status", "source", "evidence"}
    assert json.loads(json.dumps(forecast, ensure_ascii=False))["direction"]["label"] == "up"


# ----------------------------------------------------------------------
# 资金流向：北向停发后改用主力资金净流入
# ----------------------------------------------------------------------


def test_extract_main_net_inflow_reads_snapshot_field():
    assert _extract_main_net_inflow_yi({"net_inflow_yi": -367.55}) == pytest.approx(-367.55)
    assert _extract_main_net_inflow_yi({"net_inflow_yi": "N/A"}) is None
    assert _extract_main_net_inflow_yi({"net_inflow_yi": None}) is None
    assert _extract_main_net_inflow_yi(None) is None


def test_capital_evidence_uses_main_net_inflow_and_follows_sign():
    positive = _score_capital(
        _inputs(
            capital=CapitalSnapshot(
                main_net_inflow_yi=200.0, main_net_inflow_trade_date="2026-10-14"
            )
        )
    )
    assert positive["score"] > 0
    assert any("主力资金净流入 +200.0 亿" in item for item in positive["evidence"])
    assert "主力资金" in positive["source"]

    negative = _score_capital(
        _inputs(
            capital=CapitalSnapshot(
                main_net_inflow_yi=-367.5, main_net_inflow_trade_date="2026-10-14"
            )
        )
    )
    assert negative["score"] < 0
    assert any("主力资金净流入 -367.5 亿" in item for item in negative["evidence"])


def test_capital_evidence_includes_main_net_ratio_when_present():
    """净占比与亿元一起展示：绝对值受当日成交额影响，占比才跨日可比。"""
    with_ratio = _score_capital(
        _inputs(
            capital=CapitalSnapshot(
                main_net_inflow_yi=-367.5,
                main_net_inflow_ratio_pct=-2.6,
                main_net_inflow_trade_date="2026-10-14",
            )
        )
    )
    assert any(
        "主力资金净流入 -367.5 亿（-2.60%，2026-10-14）" in item
        for item in with_ratio["evidence"]
    )

    # 占比缺失时不能留下空括号
    without = _score_capital(
        _inputs(
            capital=CapitalSnapshot(
                main_net_inflow_yi=-367.5, main_net_inflow_trade_date="2026-10-14"
            )
        )
    )
    assert any("主力资金净流入 -367.5 亿（2026-10-14）" in item for item in without["evidence"])


def test_capital_main_net_inflow_saturates_to_bounds():
    huge = _score_capital(
        _inputs(capital=CapitalSnapshot(main_net_inflow_yi=MAIN_NET_INFLOW_SATURATION_YI * 100))
    )
    assert huge["score"] == pytest.approx(1.0, abs=1e-3)

    deep = _score_capital(
        _inputs(capital=CapitalSnapshot(main_net_inflow_yi=-MAIN_NET_INFLOW_SATURATION_YI * 100))
    )
    assert deep["score"] == pytest.approx(-1.0, abs=1e-3)


def test_capital_falls_back_to_margin_and_dragon_when_main_missing():
    dim = _score_capital(
        _inputs(
            capital=CapitalSnapshot(margin_change_yi=30.0, dragon_tiger_net_buy_yi=5.0),
        )
    )
    assert dim["score"] is not None
    assert not any("主力资金净流入" in item for item in dim["evidence"])
    assert any("两融余额" in item for item in dim["evidence"])
    assert any("龙虎榜" in item for item in dim["evidence"])


def test_collect_inputs_marks_capital_missing_as_main_margin_dragon(monkeypatch):
    """三个资金子源全缺时，missing 文案为「资金流向（主力/两融/龙虎榜）」。"""
    service = MarketWeatherForecastService()
    monkeypatch.setattr(service, "collect_market_history", lambda: ([], "", []))
    monkeypatch.setattr(
        service,
        "collect_review",
        lambda: {
            "index": None,
            "regime": {},
            "review_stats": {},
            "capital": None,
            "global_snapshot": GlobalSnapshot(global_score=0.0, risk_posture="neutral"),
            "as_of": None,
            "missing": [],
            "notes": [],
        },
    )
    monkeypatch.setattr(service, "collect_sentiment", lambda: (None, []))
    monkeypatch.setattr(service, "collect_dragon_tiger", lambda: (None, None, None))

    inputs = MarketWeatherForecastService.collect_inputs(service, now=datetime(2026, 10, 15, 9, 30))

    assert "资金流向（主力/两融/龙虎榜）" in inputs.missing


# ----------------------------------------------------------------------
# 方向概率的温度缩放（抑制过度自信）
# ----------------------------------------------------------------------


def test_probability_temperature_softens_extremes_keeps_order():
    """线性展开出的极端概率必须被拉回可辩护区间，且排序与归一化不变。"""
    import src.services.market_weather_forecast_service as mkt

    raw = {"up": 0.0433, "flat": 0.5411, "down": 0.4155}
    out = mkt._apply_probability_temperature(dict(raw))

    # 每个概率各自四舍五入到 4 位小数，故归一化只保证到 1e-3 量级（与原实现一致）
    assert sum(out.values()) == pytest.approx(1.0, abs=1e-3)
    assert out["up"] > raw["up"] * 2          # 4.3% 这种断言站不住脚
    assert out["down"] > out["up"]             # 排序保持（偏空）
    assert out["flat"] > out["down"]
    # 极端情形：不再宣称 93% 的确定性
    extreme = mkt._apply_probability_temperature({"up": 0.02, "flat": 0.05, "down": 0.93})
    assert extreme["down"] < 0.80


def test_probability_temperature_one_is_rollback(monkeypatch):
    """T=1 时必须逐位返回原值（回滚口径）。"""
    import src.services.market_weather_forecast_service as mkt

    monkeypatch.setattr(mkt, "MARKET_PROB_TEMPERATURE", 1.0)
    raw = {"up": 0.0433, "flat": 0.5411, "down": 0.4155}
    assert mkt._apply_probability_temperature(dict(raw)) == raw


def test_direction_probabilities_are_temperature_scaled():
    """端到端：偏空综合分下的上涨概率不再是 4% 量级。"""
    inputs = ForecastInputs(
        anchor_trade_date="2026-10-14",
        target_trade_date="2026-10-15",
        market_history=_history([-1.2, -0.8, -1.5, -2.0, -1.1]),
        index=None,
        capital=None,
        sentiment=None,
        global_snapshot=None,
        as_of=AS_OF,
        missing=[],
        notes=[],
    )
    forecast = build_next_day_forecast(inputs)
    probs = forecast["direction"]["probabilities"]
    if probs.get("up") is None:
        pytest.skip("该输入未产生方向概率（数据不足）")
    assert sum(probs.values()) == pytest.approx(1.0, abs=1e-3)
    assert probs["up"] >= 0.10, probs
