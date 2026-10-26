# -*- coding: utf-8 -*-
"""模拟盘自动选股「以四价强弱榜为基准」的对齐测试（2026-10-16）。

覆盖：
  1. 榜序优先：榜内标的排在最前，量化精排只补空缺且不与榜重复；
  2. 榜内标的同样过风控与空间过滤（不在快照 / 振幅超限 / 距预测高位空间不足都要剔除）；
  3. 榜单不可用（异常或空）时自动退回纯量化精排，不抛错；
  4. 开关优先级：策略参数 four_price_align > 环境变量 SIM_TRADING_FOUR_PRICE_ALIGN > 默认开。

全部离线：快照与隔日预测都被 monkeypatch 掉，不触网、不跑模型。
"""

from __future__ import annotations

import pytest

from src.sim_trading import universe as universe_module


def _row(code: str, *, name: str | None = None, close: float = 20.0, amplitude: float = 3.0,
         turnover: float = 5.0, change: float = 1.0, amount: float = 8.0) -> dict:
    return {
        "code": code,
        "name": name or f"标的{code}",
        "close": close,
        "volume": 1_000_000,
        "amount_yi": amount,
        "amplitude_pct": amplitude,
        "turnover_rate": turnover,
        "change_pct": change,
        "data_quality_status": "pass",
        "next_day_probability_pct": 61.0,
        "risk_reward_ratio": 2.4,
        "trend_score": 70.0,
    }


def _snapshot(rows: list[dict]) -> dict:
    return {"trade_date": "2026-10-16", "generated_at": "2026-10-16T15:05:00Z", "universe": rows}


def _board(
    gainers: list[dict],
    *,
    quality: str = "ok",
    summary: str = "自检通过",
    failed: tuple[str, ...] = (),
) -> dict:
    return {
        "target_date": "2026-10-19",
        "as_of": "2026-10-16 17:29",
        "cohort_size": 5361,
        "ranked_size": len(gainers),
        "basis": "prev_close",
        "gainers": gainers,
        "losers": [],
        "caliber": "每只票取最新一次写入",
        "self_check": {
            "status": quality,
            "summary": summary,
            "checks": [
                {"key": key, "label": key, "level": "fail", "detail": ""}
                for key in failed
            ],
        },
    }


def _rank_item(code: str, *, expected_pct: float, high: float, tier: str = "引擎", prob: float = 78.0) -> dict:
    close = round(20.0 * (1 + expected_pct / 100), 2)
    return {
        "stock_code": code,
        "stock_name": f"榜内{code}",
        "anchor_close": 20.0,
        "expected_close": close,
        "expected_pct": expected_pct,
        "open": 20.0,
        "high": high,
        "low": 19.5,
        "close": close,
        "open_to_close_pct": round((close - 20.0) / 20.0 * 100.0, 2),
        "low_to_close_pct": round((close - 19.5) / 19.5 * 100.0, 2),
        "amplitude_pct": 4.0,
        "prob_up": prob,
        "engine_tier": tier,
        "target_date": "2026-10-19",
        "predicted_at": "2026-10-16 17:29",
    }


@pytest.fixture()
def no_predictions(monkeypatch):
    """关掉隔日预测（阶段二），让量化精排退化为纯快照评分。"""
    monkeypatch.setattr(universe_module, "_next_day_prediction_for_candidate", lambda code: None)
    monkeypatch.setattr(universe_module, "MIN_UPSIDE_PCT", 0.0, raising=False)


def _build(rows, gainers, *, limit=5, align=True):
    return universe_module._four_price_baseline(
        limit=limit,
        row_by_code={str(r["code"]): r for r in rows},
        min_amount_yi=2.0,
        price_range=(2.0, 300.0),
        max_amplitude_pct=8.0,
        max_turnover_rate=15.0,
        max_change_pct=9.5,
    )


def test_baseline_keeps_board_order_and_filters(monkeypatch):
    rows = [
        _row("600001"),
        _row("600002", amplitude=12.0),        # 振幅超限 → 风控剔除
        _row("600003", close=19.9),            # 距预测高位空间不足 → 空间过滤剔除
        _row("600004"),
    ]
    monkeypatch.setattr(
        "src.services.ledger_four_price_rank.rank",
        lambda target_date=None, limit=5: _board([
            _rank_item("600001", expected_pct=12.31, high=23.0),
            _rank_item("600002", expected_pct=9.0, high=22.0),
            _rank_item("600003", expected_pct=8.0, high=20.0),
            _rank_item("999999", expected_pct=7.0, high=30.0),   # 不在快照里
            _rank_item("600004", expected_pct=4.67, high=21.5),
        ]),
    )

    picked, meta = _build(rows, None)

    assert [item["code"] for item in picked] == ["600001", "600004"]
    assert all(item["source"] == "four_price" for item in picked)
    assert [item["four_price"]["rank"] for item in picked] == [1, 5]
    assert picked[0]["four_price"]["expected_pct"] == 12.31
    assert picked[0]["four_price"]["prob_up"] == 78.0
    assert "四价强弱榜 #1" in picked[0]["reason"]
    assert meta["available"] is True
    assert meta["target_date"] == "2026-10-19"
    assert meta["skipped_not_in_snapshot"] == 1
    assert meta["skipped_risk"] == 1
    assert meta["skipped_room"] == 1
    assert meta["picked"] == 2


def test_build_candidates_puts_baseline_first_and_quant_fills_rest(monkeypatch, no_predictions):
    rows = [_row("600001"), _row("600010"), _row("600011"), _row("600012")]
    monkeypatch.setattr(universe_module, "load_snapshot", lambda: _snapshot(rows))
    monkeypatch.setattr(
        "src.services.ledger_four_price_rank.rank",
        lambda target_date=None, limit=5: _board([_rank_item("600001", expected_pct=12.31, high=23.0)]),
    )

    picked = universe_module._build_candidates(limit=3, four_price_align=True)

    assert picked[0]["code"] == "600001"
    assert picked[0]["source"] == "four_price"
    # 其余名额由量化精排补齐，且不与榜首重复
    assert len(picked) == 3
    assert [item["code"] for item in picked[1:]] == ["600010", "600011"]
    assert all(item.get("source") != "four_price" for item in picked[1:])


def test_build_candidates_skips_baseline_when_disabled(monkeypatch, no_predictions):
    rows = [_row("600001"), _row("600010")]
    monkeypatch.setattr(universe_module, "load_snapshot", lambda: _snapshot(rows))

    def _boom(target_date=None, limit=5):
        raise AssertionError("four_price_align=False 时不应读榜")

    monkeypatch.setattr("src.services.ledger_four_price_rank.rank", _boom)
    picked = universe_module._build_candidates(limit=2, four_price_align=False)
    assert [item["code"] for item in picked] == ["600001", "600010"]
    assert all(item.get("source") != "four_price" for item in picked)


def test_board_failure_degrades_to_quant(monkeypatch, no_predictions):
    rows = [_row("600010")]
    monkeypatch.setattr(universe_module, "load_snapshot", lambda: _snapshot(rows))

    def _boom(target_date=None, limit=5):
        raise RuntimeError("ledger offline")

    monkeypatch.setattr("src.services.ledger_four_price_rank.rank", _boom)
    picked = universe_module._build_candidates(limit=1, four_price_align=True)
    assert [item["code"] for item in picked] == ["600010"]


def test_rank_meta_reports_target_date_and_availability(monkeypatch):
    monkeypatch.setattr(
        "src.services.ledger_four_price_rank.rank",
        lambda target_date=None, limit=1: _board([_rank_item("600001", expected_pct=5.0, high=21.0)]),
    )
    meta = universe_module.four_price_rank_meta()
    assert meta["available"] is True
    assert meta["target_date"] == "2026-10-19"
    assert meta["cohort_size"] == 5361


def test_align_switch_precedence(monkeypatch):
    monkeypatch.delenv("SIM_TRADING_FOUR_PRICE_ALIGN", raising=False)
    assert universe_module.four_price_align_enabled() is True          # 默认开
    assert universe_module.four_price_align_enabled({"four_price_align": False}) is False
    assert universe_module.four_price_align_enabled({"four_price_align": "false"}) is False
    monkeypatch.setenv("SIM_TRADING_FOUR_PRICE_ALIGN", "0")
    assert universe_module.four_price_align_enabled() is False         # 环境变量可全局关
    assert universe_module.four_price_align_enabled({"four_price_align": True}) is True  # 参数优先


def test_candidates_expose_prediction_path_value_and_board_quality(monkeypatch):
    """候选要带上「开→收 / 低→收 / 价值分」与榜单自检状态，供选股溯源与前端展示。"""
    monkeypatch.setattr(
        "src.services.ledger_four_price_rank.rank",
        lambda target_date=None, limit=5: _board(
            [_rank_item("600001", expected_pct=12.31, high=23.0)],
        ),
    )

    picked, meta = _build([_row("600001")], None)

    assert meta["quality_status"] == "ok"
    assert meta["quality_summary"] == "自检通过"
    assert meta["quality_failed_checks"] == []
    assert meta["basis"] == "prev_close"
    detail = picked[0]["four_price"]
    # 预测收盘 22.46：开→收 = (22.46-20)/20，低→收 = (22.46-19.5)/19.5
    assert detail["open_to_close_pct"] == pytest.approx(12.3)
    assert detail["low_to_close_pct"] == pytest.approx(15.18)
    # 0.7×12.3 + 0.3×15.18
    assert detail["value_score"] == pytest.approx(13.16)
    assert detail["quality_status"] == "ok"


def test_require_healthy_gate_degrades_only_when_enabled(monkeypatch):
    """自检 fail：默认只标记不改变选股标准；开关打开后退回量化精排。"""
    rows = [_row("600001")]
    monkeypatch.setattr(
        "src.services.ledger_four_price_rank.rank",
        lambda target_date=None, limit=5: _board(
            [_rank_item("600001", expected_pct=12.31, high=23.0)],
            quality="fail",
            summary="样本量不足",
            failed=("cohort",),
        ),
    )

    monkeypatch.delenv("SIM_FOUR_PRICE_REQUIRE_HEALTHY", raising=False)
    picked, meta = _build(rows, None)
    assert [item["code"] for item in picked] == ["600001"]
    assert meta["quality_status"] == "fail"
    assert meta["quality_failed_checks"] == ["cohort"]
    assert picked[0]["four_price"]["quality_status"] == "fail"

    monkeypatch.setenv("SIM_FOUR_PRICE_REQUIRE_HEALTHY", "1")
    gated, gated_meta = _build(rows, None)
    assert gated == []
    assert gated_meta["available"] is False
    assert "自检未通过" in (gated_meta["error"] or "")
