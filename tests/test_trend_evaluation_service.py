# -*- coding: utf-8 -*-
"""趋势信号回测评估服务测试（walk-forward 命中率 / 分桶校准 / 汇总）。"""

import json
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import numpy as np
import pandas as pd
import pytest

from src.config import Config
from src.services.pre_market_service import _cn_now
from src.services.trend_evaluation_service import TrendEvaluationService
from src.storage import DatabaseManager, TrendEvalRecord


@pytest.fixture
def eval_db(tmp_path):
    """文件型 SQLite 数据库（重置单例避免污染其他测试）。

    不用 `sqlite:///:memory:`：内存库在 StaticPool 下只有一条共享连接，
    连接一旦被失效重建就会退化成空库（`no such table: trend_eval_records`），
    表现为随机的落库丢失、再校准 `KeyError: 'baseline_1d'`。
    文件库跨连接保留表结构，测试之间仍由 tmp_path 与单例重置隔离。
    """
    DatabaseManager.reset_instance()
    Config.reset_instance()
    db_path = (tmp_path / "trend_eval.db").as_posix()
    db = DatabaseManager(db_url=f"sqlite:///{db_path}")
    yield db
    DatabaseManager.reset_instance()
    Config.reset_instance()


def _make_df(close_values: np.ndarray) -> pd.DataFrame:
    n = len(close_values)
    dates = pd.bdate_range(end="2026-08-05", periods=n)
    close = close_values.astype(float)
    return pd.DataFrame({
        "date": dates,
        "open": close * 0.998,
        "high": close * 1.01,
        "low": close * 0.99,
        "close": close,
        "volume": np.full(n, 1e6),
    })


def _uptrend(n: int = 220) -> pd.DataFrame:
    rng = np.random.default_rng(11)
    close = 10 + 0.06 * np.arange(n) + rng.normal(0, 0.1, n)
    return _make_df(close)


def _downtrend(n: int = 220) -> pd.DataFrame:
    rng = np.random.default_rng(12)
    close = 200 - 0.06 * np.arange(n) + rng.normal(0, 0.1, n)
    return _make_df(close)


def _insert_payload_record(eval_db, code: str, record_date, payload: dict) -> None:
    """直接落库手工 payload 台账记录（绕过回放，便于确定性断言）。"""
    rec = TrendEvalRecord(
        code=code,
        record_date=record_date,
        bars=1,
        evaluations=1,
        hit_rate_1d=None,
        avg_return_1d=None,
        payload=json.dumps(payload, ensure_ascii=False),
    )
    with eval_db.get_session() as session:
        session.add(rec)
        session.commit()


def _recalib_payload(strong_up: float, buy_up: float, watch_up: float, climax=None) -> dict:
    """构造 1 日基线 50%（400 方向样本命中 200）的台账 payload。"""
    payload = {
        "score_buckets": [
            {"band": "80-100", "label": "强烈买入", "samples": 100, "up_rate": strong_up},
            {"band": "60-79", "label": "买入", "samples": 100, "up_rate": buy_up},
            {"band": "40-59", "label": "观望", "samples": 100, "up_rate": watch_up},
            {"band": "20-39", "label": "减仓", "samples": 100, "up_rate": 44.0},
            {"band": "0-19", "label": "卖出", "samples": 100, "up_rate": 40.0},
        ],
        "horizons": {
            "1": {"directional": 400, "hit": 200},
            "3": {"directional": 400, "hit": 200},
        },
        "sub_signals": climax or {},
    }
    return payload


def _climax_sub_signals(healthy_rate: float, climax_rate: float) -> dict:
    """健康强共振(≤1旗标，含 none 兜底)与情绪高潮(≥2旗标)子信号。"""
    return {
        "climax:none": {"samples": 50, "directional": 40, "hit_rate_1d": healthy_rate},
        "climax:1": {"samples": 50, "directional": 40, "hit_rate_1d": healthy_rate},
        "climax:2": {"samples": 30, "directional": 24, "hit_rate_1d": climax_rate},
        "climax:3": {"samples": 15, "directional": 12, "hit_rate_1d": climax_rate},
        "climax:4": {"samples": 5, "directional": 4, "hit_rate_1d": climax_rate},
    }


def test_signal_for_score_bands() -> None:
    assert TrendEvaluationService.signal_for_score(80) == "up"
    assert TrendEvaluationService.signal_for_score(60) == "up"
    assert TrendEvaluationService.signal_for_score(59) == "neutral"
    assert TrendEvaluationService.signal_for_score(40) == "neutral"
    assert TrendEvaluationService.signal_for_score(39) == "down"
    assert TrendEvaluationService.signal_for_score(0) == "down"


def test_uptrend_signal_hits_forward_returns() -> None:
    service = TrendEvaluationService(horizons=(1, 3, 5))
    result = service.evaluate_series(_uptrend(), "TEST_UP")
    assert result["evaluations"] > 50
    horizons = result["horizons"]
    for key in ("1", "3", "5"):
        assert horizons[key]["directional"] > 0
        assert horizons[key]["hit_rate"] >= 70.0  # 单边上涨应高命中
        assert horizons[key]["avg_return"] > 0
    # 分桶校准：最高分档样本最多且上涨概率高
    top_bucket = max(result["score_buckets"], key=lambda b: b["samples"])
    assert top_bucket["up_rate"] >= 70.0
    assert len(result["score_buckets"]) > 0
    assert len(result["recent"]) == 3


def test_downtrend_signal_hits_forward_returns() -> None:
    service = TrendEvaluationService(horizons=(1, 3))
    result = service.evaluate_series(_downtrend(), "TEST_DOWN")
    h1 = result["horizons"]["1"]
    assert h1["directional"] > 0
    # 含噪声的合成下跌序列：命中率应显著高于随机（>60%）
    assert h1["hit_rate"] >= 60.0
    assert h1["avg_return"] < 0


def test_aggregate_pools_multiple_stocks() -> None:
    service = TrendEvaluationService(horizons=(1, 3))
    up = service.evaluate_series(_uptrend(200), "A")
    down = service.evaluate_series(_downtrend(200), "B")
    agg = service.aggregate([up, down])
    assert agg["stocks"] == 2
    assert agg["total_evaluations"] == up["evaluations"] + down["evaluations"]
    h1 = agg["horizons"]["1"]
    assert h1["samples"] == up["horizons"]["1"]["samples"] + down["horizons"]["1"]["samples"]
    assert h1["hit"] == up["horizons"]["1"]["hit"] + down["horizons"]["1"]["hit"]
    # 分桶校准被池化
    assert len(agg["score_buckets"]) >= 3
    total_samples = sum(b["samples"] for b in agg["score_buckets"])
    assert total_samples == agg["total_evaluations"]


def test_build_report_contains_key_metrics() -> None:
    service = TrendEvaluationService(horizons=(1, 3, 5, 10))
    result = service.evaluate_series(_uptrend(), "600519")
    report = service.build_report(result)
    assert "趋势信号回测评估报告" in report
    assert "命中率" in report
    assert "强烈买入" in report


def test_save_records_persist_dedupe_force(eval_db) -> None:
    from datetime import date

    service = TrendEvaluationService(db_manager=eval_db, horizons=(1, 3, 5))
    r1 = service.evaluate_series(_uptrend(200), "A")
    r2 = service.evaluate_series(_downtrend(200), "B")
    target = date(2026, 8, 5)

    saved = service.save_records([r1, r2], record_date=target)
    assert len(saved) == 2
    assert len(service._load_records_by_date(target)) == 2

    # 同日非 force 去重：不再新增记录
    saved2 = service.save_records([r1], record_date=target)
    assert len(saved2) == 1  # 仅返回输入 r1 对应的既有记录
    assert len(service._load_records_by_date(target)) == 2

    # force 覆盖更新
    r1["evaluations"] = 999
    saved3 = service.save_records([r1], record_date=target, force=True)
    assert len(saved3) == 1
    updated = next(r for r in service._load_records_by_date(target) if r.code == "A")
    assert updated.evaluations == 999


def test_run_daily_dedup_returns_cached_summary(eval_db) -> None:
    from datetime import date

    service = TrendEvaluationService(db_manager=eval_db, horizons=(1, 3))
    r1 = service.evaluate_series(_uptrend(200), "600519")
    service.save_records([r1], record_date=date(2026, 8, 5))

    summary = service.run_daily(record_date=date(2026, 8, 5), limit=1)
    assert summary["cached"] is True
    assert summary["stocks"] == 1
    assert summary["total_evaluations"] == r1["evaluations"]


def test_compute_weekly_summary_groups_by_week(eval_db) -> None:
    from datetime import date

    service = TrendEvaluationService(db_manager=eval_db, horizons=(1, 3))
    up = service.evaluate_series(_uptrend(200), "A")
    down = service.evaluate_series(_downtrend(200), "B")
    service.save_records([up], record_date=date(2026, 8, 3))   # 周一
    service.save_records([down], record_date=date(2026, 8, 5))  # 周三（同一 ISO 周）
    service.save_records([up], record_date=date(2026, 7, 27))   # 上一周

    weekly = service.compute_weekly_summary(until=date(2026, 8, 5), weeks=2)
    assert len(weekly) == 2
    assert weekly[0]["stock_days"] == 2  # 新的周在前
    assert weekly[1]["stock_days"] == 1
    assert weekly[0]["total_evaluations"] > 0
    assert "horizons" in weekly[0] and "score_buckets" in weekly[0]


def test_recalibration_advice_structure(eval_db) -> None:
    from datetime import date

    service = TrendEvaluationService(db_manager=eval_db, horizons=(1, 3, 5))
    for code, df in (("A", _uptrend(220)), ("B", _downtrend(220))):
        service.save_records(
            [service.evaluate_series(df, code)],
            record_date=date(2026, 8, 5),
        )
    advice = service.recalibration_advice(until=date(2026, 8, 5), weeks=1)
    assert advice["baseline_1d"] is not None
    assert len(advice["buckets"]) == 5
    assert isinstance(advice["advice"], list) and len(advice["advice"]) > 0
    assert isinstance(advice["top_signals"], list)
    assert isinstance(advice["weak_signals"], list)
    # 分桶应按 canonical 档位完整覆盖且包含有效样本
    assert any(b["samples"] > 0 for b in advice["buckets"])
    # 再校准增强：空头覆盖率与权重提案
    assert "short_coverage" in advice
    assert advice["short_coverage"]["trend_directional"] > 0
    assert isinstance(advice["weight_proposal"], list) and len(advice["weight_proposal"]) > 0
    # 滚动窗口权重微调：结构化校准字段（统一口径）
    assert "weight_calibration" in advice
    assert isinstance(advice["weight_calibration"], dict)
    assert "window_days" in advice["weight_calibration"]


def test_recalibration_advice_weight_calibration_unified(eval_db) -> None:
    from datetime import date

    service = TrendEvaluationService(db_manager=eval_db, horizons=(1, 3))
    # candle_bias 维度池化命中 67.5% vs 基线 50% → +17.5pp → 短期提案 +2
    payload = _recalib_payload(50.0, 52.0, 46.0, {
        "candle_bias:看涨": {
            "samples": 200, "directional": 100,
            "hit_rate_1d": 80.0, "hit_rate_5d": 60.0, "avg_return_5d": 0.1,
        },
        "candle_bias:看跌": {
            "samples": 200, "directional": 100,
            "hit_rate_1d": 55.0, "hit_rate_5d": 50.0, "avg_return_5d": 0.1,
        },
    })
    _insert_payload_record(eval_db, "A", date(2026, 8, 5), payload)

    advice = service.recalibration_advice(until=date(2026, 8, 5), weeks=1)
    wc = advice["weight_calibration"]
    assert wc["baseline_1d"] == 50.0
    assert wc["short_term"]["candle_bias"]["proposed_delta"] == 2
    assert wc["short_term"]["_summary"]["proposed_total"] == 2
    # 统一口径：weight_proposal 文案与结构化校准同源
    assert any("滚动窗口权重微调" in line for line in advice["weight_proposal"])
    assert any("candle_bias" not in line and "形态偏置" in line for line in advice["weight_proposal"])


def test_recalibration_advice_reports_low_short_coverage(eval_db) -> None:
    from datetime import date

    service = TrendEvaluationService(db_manager=eval_db, horizons=(1, 3, 5))
    # 仅用单边上涨序列：看空样本应接近 0
    service.save_records(
        [service.evaluate_series(_uptrend(220), "A")],
        record_date=date(2026, 8, 5),
    )
    advice = service.recalibration_advice(until=date(2026, 8, 5), weeks=1)
    coverage = advice["short_coverage"]
    assert coverage["short_samples"] == 0
    assert coverage["short_ratio"] == 0.0
    # 空头样本不足应进入建议列表
    assert any("看空样本占比" in a for a in advice["advice"])


def test_recalibration_advice_flags_strong_bucket_failure(eval_db) -> None:
    from datetime import date

    service = TrendEvaluationService(db_manager=eval_db, horizons=(1, 3))
    _insert_payload_record(
        eval_db, "A", date(2026, 8, 5),
        _recalib_payload(strong_up=40.0, buy_up=50.0, watch_up=46.0),
    )

    advice = service.recalibration_advice(until=date(2026, 8, 5), weeks=1)
    assert any("强烈买入档校准失效" in a for a in advice["advice"])
    assert advice["strong_bucket"]["up_rate"] == 40.0


def test_recalibration_advice_flags_strong_bucket_below_neutral(eval_db) -> None:
    from datetime import date

    service = TrendEvaluationService(db_manager=eval_db, horizons=(1, 3))
    # 80-100(45%) 不劣于 60-79(44%) 但低于 50% 中性线
    _insert_payload_record(
        eval_db, "A", date(2026, 8, 5),
        _recalib_payload(strong_up=45.0, buy_up=44.0, watch_up=43.0),
    )

    advice = service.recalibration_advice(until=date(2026, 8, 5), weeks=1)
    assert any("低于 50% 中性线" in a for a in advice["advice"])


def test_recalibration_advice_climax_downgrade_working(eval_db) -> None:
    from datetime import date

    service = TrendEvaluationService(db_manager=eval_db, horizons=(1, 3))
    # 健康强共振 62% vs 情绪高潮 38%：v3.3 降级方向正确
    _insert_payload_record(
        eval_db, "A", date(2026, 8, 5),
        _recalib_payload(50.0, 52.0, 46.0, _climax_sub_signals(62.0, 38.0)),
    )

    advice = service.recalibration_advice(until=date(2026, 8, 5), weeks=1)
    monitor = advice["climax_monitor"]
    # hit_1d 逐组四舍五入：climax:none/1 各 40×62%→25，合计 50/80=62.5%
    assert monitor["healthy_rate_1d"] == 62.5
    # climax:2/3/4 命中 9+5+2=16 / 方向 24+12+4=40 → 40.0%
    assert monitor["climax_rate_1d"] == 40.0
    # 高潮样本占比 = (30+15+5) / (50+50+30+15+5) = 50/150 = 33.3%
    assert monitor["climax_share_2plus"] == 33.3
    assert any("climax 降级方向正确" in a for a in advice["advice"])


def test_recalibration_advice_climax_downgrade_overdone(eval_db) -> None:
    from datetime import date

    service = TrendEvaluationService(db_manager=eval_db, horizons=(1, 3))
    # 情绪高潮 72% 反超健康强共振 55%：降级可能过度
    _insert_payload_record(
        eval_db, "A", date(2026, 8, 5),
        _recalib_payload(50.0, 52.0, 46.0, _climax_sub_signals(55.0, 72.0)),
    )

    advice = service.recalibration_advice(until=date(2026, 8, 5), weeks=1)
    assert any("climax 降级可能过度" in a for a in advice["advice"])


def test_recalibration_advice_climax_monitor_absent_without_kline(eval_db) -> None:
    from datetime import date

    service = TrendEvaluationService(db_manager=eval_db, horizons=(1, 3))
    _insert_payload_record(
        eval_db, "A", date(2026, 8, 5),
        _recalib_payload(50.0, 52.0, 46.0),  # 无 climax 子信号（默认 stock_trend 台账）
    )

    advice = service.recalibration_advice(until=date(2026, 8, 5), weeks=1)
    assert advice["climax_monitor"]["healthy_rate_1d"] is None
    assert advice["climax_monitor"]["climax_rate_1d"] is None
    assert advice["climax_monitor"]["climax_share_2plus"] is None


def _climax_threshold_sub_signals(
    base_rate: float = 60.0,
    ret3_2_3: float = 50.0,
    ret3_3_4: float = 57.0,
    ret3_gt4: float = 30.0,
    pctb_85_90: float = 58.0,
    pctb_90_95: float = 57.0,
    pctb_gt95: float = 35.0,
) -> dict:
    """强共振人群（cstrong:*）的阈值校准子信号：0 旗标基线 + 逐旗标 + ret3/%B 分段。

    各分段 directional 取值（20/40/100）保证 命中=round(direction×rate/100)
    后重算命中率无取整漂移，便于精确断言。
    """
    return {
        "cstrong:all": {"samples": 200, "directional": 200, "hit_rate_1d": 55.0},
        "cstrong:base": {"samples": 100, "directional": 100, "hit_rate_1d": base_rate},
        "cflag:accel": {"samples": 40, "directional": 20, "hit_rate_1d": 40.0},
        "cflag:near_high": {"samples": 30, "directional": 20, "hit_rate_1d": 45.0},
        "cflag:ret3": {"samples": 25, "directional": 20, "hit_rate_1d": 45.0},
        "cflag:pctb": {"samples": 20, "directional": 20, "hit_rate_1d": 45.0},
        "cret3:le2": {"samples": 80, "directional": 100, "hit_rate_1d": 61.0},
        "cret3:2-3": {"samples": 40, "directional": 40, "hit_rate_1d": ret3_2_3},
        "cret3:3-4": {"samples": 30, "directional": 40, "hit_rate_1d": ret3_3_4},
        "cret3:gt4": {"samples": 20, "directional": 20, "hit_rate_1d": ret3_gt4},
        "cpb:le85": {"samples": 90, "directional": 100, "hit_rate_1d": 61.0},
        "cpb:85-90": {"samples": 40, "directional": 40, "hit_rate_1d": pctb_85_90},
        "cpb:90-95": {"samples": 30, "directional": 40, "hit_rate_1d": pctb_90_95},
        "cpb:gt95": {"samples": 20, "directional": 20, "hit_rate_1d": pctb_gt95},
    }


def test_sub_signal_breakdown_climax_threshold_groups() -> None:
    """_sub_signal_breakdown 按修正前评分 >=80 归类强共振阈值校准组。"""
    samples = [
        {  # 强共振 0 旗标（基线）：方向 up 且命中
            "signal": "up", "fwd_1": 1.0, "fwd_5": 1.0,
            "climax_pre_score": 90.0, "climax_flags": 0,
            "climax_accel": False, "climax_near_high": False,
            "climax_ret3": False, "climax_pctb": False,
            "climax_ret3_pct": 1.0, "climax_pctb_val": 0.5,
        },
        {  # 强共振 1 旗标(accel)：方向 up 未命中
            "signal": "up", "fwd_1": -1.0, "fwd_5": -1.0,
            "climax_pre_score": 92.0, "climax_flags": 1,
            "climax_accel": True, "climax_near_high": False,
            "climax_ret3": False, "climax_pctb": False,
            "climax_ret3_pct": 2.5, "climax_pctb_val": 0.6,
        },
        {  # 强共振 ret3=4.5% 且 %B=0.95：方向 up 命中
            "signal": "up", "fwd_1": 1.0, "fwd_5": 1.0,
            "climax_pre_score": 95.0, "climax_flags": 2,
            "climax_accel": False, "climax_near_high": True,
            "climax_ret3": True, "climax_pctb": True,
            "climax_ret3_pct": 4.5, "climax_pctb_val": 0.95,
        },
        {  # 非强共振（修正前 70）：只进 climax:N，不进 cstrong/cflag 分段
            "signal": "down", "fwd_1": -1.0, "fwd_5": -1.0,
            "climax_pre_score": 70.0, "climax_flags": 3,
            "climax_accel": True, "climax_near_high": True,
            "climax_ret3": True, "climax_pctb": True,
            "climax_ret3_pct": 5.0, "climax_pctb_val": 0.97,
        },
    ]
    b = TrendEvaluationService._sub_signal_breakdown(samples)
    assert b["cstrong:all"]["samples"] == 3
    assert b["cstrong:base"]["samples"] == 1
    assert b["cstrong:base"]["hit_rate_1d"] == 100.0
    assert b["cflag:accel"]["samples"] == 1
    assert b["cflag:near_high"]["samples"] == 1
    assert b["cflag:ret3"]["samples"] == 1
    assert b["cflag:pctb"]["samples"] == 1
    assert b["cret3:le2"]["samples"] == 1
    assert b["cret3:2-3"]["samples"] == 1
    assert b["cret3:gt4"]["samples"] == 1
    assert b["cpb:le85"]["samples"] == 2  # 0.5 与 0.6 两个强共振样本
    assert b.get("cpb:85-90", {}).get("samples", 0) == 0
    assert b["cpb:90-95"]["samples"] == 1
    # 非强共振样本不进 climax 阈值分段（5.0% / 0.97 不应出现在 gt4/gt95）
    assert b["cret3:gt4"]["samples"] == 1
    assert b.get("cpb:gt95", {}).get("samples", 0) == 0
    # 常规 climax:N 拆解不受影响（4 个样本都有旗标数）
    assert b["climax:3"]["samples"] == 1


def test_recalibration_advice_climax_threshold_suggests_lower_ret3(eval_db) -> None:
    from datetime import date

    service = TrendEvaluationService(db_manager=eval_db, horizons=(1, 3))
    # ret3 2-3% 段命中 50%（相对基线 60% 衰减 -10pp）→ 危险区下沿低于 3% 阈值
    _insert_payload_record(
        eval_db, "A", date(2026, 8, 5),
        _recalib_payload(50.0, 52.0, 46.0, _climax_threshold_sub_signals(ret3_2_3=50.0, ret3_gt4=30.0)),
    )

    advice = service.recalibration_advice(until=date(2026, 8, 5), weeks=1)
    t = advice["climax_threshold"]
    assert t["strong_samples"] == 200
    assert t["base_rate_1d"] == 60.0
    assert t["flags"]["accel"]["delta_pp"] == -20.0  # 40 - 60
    assert t["flags"]["pctb"]["delta_pp"] == -15.0  # 45 - 60
    assert t["ret3_buckets"][1]["bucket"] == "2-3"
    assert t["ret3_buckets"][1]["delta_pp"] == -10.0
    assert t["pctb_buckets"][3]["bucket"] == "gt95"
    assert t["pctb_buckets"][3]["delta_pp"] == -25.0
    assert any("ret3" in a and "下调至 2.0%" in a for a in advice["advice"])
    assert any("pctb" in a and "仅最高段" in a for a in advice["advice"])


def test_recalibration_advice_climax_threshold_machine_readable_suggestions(eval_db) -> None:
    from datetime import date

    service = TrendEvaluationService(db_manager=eval_db, horizons=(1, 3))
    # recent 样本记录本次生效阈值 2.5% / 0.85（env/构造器落地后可溯源）；
    # ret3 2-3% 段衰减 -10pp → 危险区下沿 2.0% < 当前 2.5% → 建议下调 2.0；
    # %B 仅 gt95 衰减 → 危险区收窄 → 建议上调 0.95。
    payload = _recalib_payload(50.0, 52.0, 46.0, _climax_threshold_sub_signals(ret3_2_3=50.0, ret3_gt4=30.0))
    payload["recent"] = [{
        "signal": "up", "fwd_1": 1.0, "climax_pre_score": 92.0, "climax_flags": 2,
        "climax_accel": False, "climax_near_high": True,
        "climax_ret3": True, "climax_pctb": True,
        "climax_ret3_pct": 4.5, "climax_pctb_val": 0.95,
        "climax_ret3_threshold": 2.5, "climax_pctb_threshold": 0.85,
    }]
    _insert_payload_record(eval_db, "A", date(2026, 8, 5), payload)

    advice = service.recalibration_advice(until=date(2026, 8, 5), weeks=1)
    t = advice["climax_threshold"]
    assert t["current_ret3_threshold"] == 2.5
    assert t["current_pctb_threshold"] == 0.85
    assert t["suggested_ret3_threshold"] == 2.0
    assert t["suggested_pctb_threshold"] == 0.95
    assert any("下调至 2.0%" in a for a in advice["advice"])
    assert any("仅最高段" in a and "0.95" in a for a in advice["advice"])


def test_recalibration_advice_climax_threshold_confirmed_and_absent(eval_db) -> None:
    from datetime import date

    service = TrendEvaluationService(db_manager=eval_db, horizons=(1, 3))
    # ret3 衰减起点在 3-4%（当前阈值 3% 已覆盖）；%B 各段无显著衰减
    _insert_payload_record(
        eval_db, "A", date(2026, 8, 5),
        _recalib_payload(50.0, 52.0, 46.0,
                         _climax_threshold_sub_signals(ret3_2_3=58.0, ret3_3_4=50.0, ret3_gt4=60.0, pctb_gt95=58.0)),
    )

    advice = service.recalibration_advice(until=date(2026, 8, 5), weeks=1)
    t = advice["climax_threshold"]
    assert t["base_rate_1d"] == 60.0
    # 3-4% 段 50% → 衰减 -10pp 触发；2-3% 段 57.5% 不触发
    assert any("当前阈值 3.0 已覆盖危险区" in a for a in advice["advice"])
    assert any("维持当前阈值 0.9" in a for a in advice["advice"])
    # 机器可读建议：维持现状 → None（当前阈值 None 时按默认 3.0/0.9 判定）
    assert t["current_ret3_threshold"] is None
    assert t["current_pctb_threshold"] is None
    assert t["suggested_ret3_threshold"] is None
    assert t["suggested_pctb_threshold"] is None


def test_recalibration_advice_climax_threshold_absent_without_kline(eval_db) -> None:
    from datetime import date

    service = TrendEvaluationService(db_manager=eval_db, horizons=(1, 3))
    # 无 cstrong 台账（默认 stock_trend 引擎）→ climax_threshold 空默认值
    _insert_payload_record(
        eval_db, "A", date(2026, 8, 5),
        _recalib_payload(50.0, 52.0, 46.0),
    )
    advice = service.recalibration_advice(until=date(2026, 8, 5), weeks=1)
    t = advice["climax_threshold"]
    assert t["base_rate_1d"] is None
    assert t["strong_samples"] == 0
    assert t["flags"] == {}
    assert t["ret3_buckets"] == []
    assert t["pctb_buckets"] == []
    assert t["current_ret3_threshold"] is None
    assert t["current_pctb_threshold"] is None
    assert t["suggested_ret3_threshold"] is None
    assert t["suggested_pctb_threshold"] is None


def test_should_run_now_disabled_when_env_off(eval_db) -> None:
    import os

    service = TrendEvaluationService(db_manager=eval_db)
    os.environ["TREND_EVAL_ENABLED"] = "false"
    try:
        ok, reason = service.should_run_now(now=_cn_now())
        assert ok is False
        assert reason == "disabled"
    finally:
        os.environ.pop("TREND_EVAL_ENABLED", None)


def test_maybe_auto_apply_weight_calibration_once_per_week(eval_db, monkeypatch) -> None:
    """滚动窗口权重校准自动落地：同周最多执行一次（周级游标）。"""
    from datetime import datetime, timedelta, timezone

    service = TrendEvaluationService(db_manager=eval_db)
    calls = {"n": 0}

    class _FakeCalibrationService:
        def __init__(self, db_manager=None):
            pass

        def maybe_auto_apply(self, **kwargs):
            calls["n"] += 1
            return "/tmp/weight_calibration.json"

    def _now(day: int) -> datetime:
        return datetime(2026, 8, day, 16, 0, tzinfo=timezone(timedelta(hours=8)))

    monkeypatch.setattr("src.services.trend_evaluation_service._cn_now", lambda: _now(7))
    monkeypatch.setattr(
        "src.services.weight_calibration_service.WeightCalibrationService", _FakeCalibrationService
    )

    assert service._maybe_auto_apply_weight_calibration() == "/tmp/weight_calibration.json"
    # 同周（8/7 周五与 8/6 周四）不再重复执行
    monkeypatch.setattr("src.services.trend_evaluation_service._cn_now", lambda: _now(6))
    assert service._maybe_auto_apply_weight_calibration() is None
    assert calls["n"] == 1
    # 跨周（8/10 下周一）重新放开
    monkeypatch.setattr("src.services.trend_evaluation_service._cn_now", lambda: _now(10))
    assert service._maybe_auto_apply_weight_calibration() == "/tmp/weight_calibration.json"
    assert calls["n"] == 2


def test_maybe_auto_apply_weight_calibration_failure_fail_open(eval_db, monkeypatch) -> None:
    """自动落地失败仅告警不抛异常，且当周不重复重试。"""
    from datetime import datetime, timedelta, timezone

    service = TrendEvaluationService(db_manager=eval_db)
    calls = {"n": 0}

    class _FakeCalibrationService:
        def __init__(self, db_manager=None):
            pass

        def maybe_auto_apply(self, **kwargs):
            calls["n"] += 1
            raise RuntimeError("disk full")

    monkeypatch.setattr(
        "src.services.trend_evaluation_service._cn_now",
        lambda: datetime(2026, 8, 7, 16, 0, tzinfo=timezone(timedelta(hours=8))),
    )
    monkeypatch.setattr(
        "src.services.weight_calibration_service.WeightCalibrationService", _FakeCalibrationService
    )

    assert service._maybe_auto_apply_weight_calibration() is None  # 不应抛异常
    assert service._maybe_auto_apply_weight_calibration() is None
    assert calls["n"] == 1


class TestKlineEngineBacktest:
    """KLinePredictor 引擎评分接入 walk-forward 回测（分桶校准）。"""

    def test_kline_engine_evaluate_series(self) -> None:
        service = TrendEvaluationService(horizons=(1, 3, 5), engine="kline")
        result = service.evaluate_series(_uptrend(), "TEST_UP")
        assert result["engine"] == "kline"
        assert result["evaluations"] > 30
        assert len(result["score_buckets"]) > 0
        for bucket in result["score_buckets"]:
            assert 0 <= bucket["samples"] >= 0
            if bucket["samples"]:
                assert bucket["up_rate"] is not None
        # 子信号拆解包含多周期维度
        sub = result["sub_signals"]
        assert any(k.startswith("weekly:") for k in sub)
        assert any(k.startswith("macd2d:") for k in sub)
        assert any(k.startswith("candle_bias:") for k in sub)

    def test_kline_engine_scores_are_symmetric(self) -> None:
        up = TrendEvaluationService(horizons=(1, 5), engine="kline").evaluate_series(_uptrend(), "T_UP")
        down = TrendEvaluationService(horizons=(1, 5), engine="kline").evaluate_series(_downtrend(), "T_DOWN")
        # 单边上涨：高分（看多）样本的实际上涨概率应显著高于单边下跌场景
        up_high = [b for b in up["score_buckets"] if b["band"].startswith("60-") or b["band"].startswith("80-")]
        down_high = [b for b in down["score_buckets"] if b["band"].startswith("60-") or b["band"].startswith("80-")]
        assert up_high and down_high
        up_rate = max(b["up_rate"] or 0 for b in up_high)
        down_rate = max(b["up_rate"] or 0 for b in down_high)
        assert up_rate > 60.0
        assert down_rate < 40.0

    def test_kline_engine_aggregate_marks_engine(self) -> None:
        service = TrendEvaluationService(horizons=(1, 5), engine="kline")
        result = service.aggregate([
            service.evaluate_series(_uptrend(), "T_UP"),
            service.evaluate_series(_downtrend(), "T_DOWN"),
        ])
        assert result["engine"] == "kline"
        assert result["total_evaluations"] > 0

    def test_default_engine_still_stock_trend(self) -> None:
        service = TrendEvaluationService(horizons=(1, 5))
        assert service.engine == "stock_trend"
        assert service.kline_predictor is None
