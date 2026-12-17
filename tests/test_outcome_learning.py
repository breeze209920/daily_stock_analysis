# -*- coding: utf-8 -*-
"""S2 验证→学习桥接测试：outcome 台账 → 影子权重提案（默认 dry-run）。

覆盖：
- 四维分来源优先级（outcome 快照 > resolver > 综合代理）与诚实标注；
- 缺收益/无分维度证据的样本跳过；
- horizon 分组隔离，不同周期收益不混算；
- 样本不足护栏（<20）不提案、权重 before==after；
- propose_shadow 结构保证：dry_run / weights_written=False / 不触碰生产权重；
- 服务层从假 repo 拉数据、影子账本 append-only、默认 env 关闭。
"""
from __future__ import annotations

import json

import pytest

from src.quant_lab import outcome_learning as ol
from src.quant_lab.feedback import MIN_DIRECTION_SAMPLES
from src.quant_lab.strength import DIMENSIONS
from src.services.outcome_learning_service import (
    ENABLED_ENV,
    OutcomeLearningService,
)


def _outcome(**overrides):
    base = {
        "signal_id": 1,
        "horizon": "5d",
        "eval_status": "completed",
        "outcome": "hit",
        "direction_correct": True,
        "stock_return_pct": 2.5,
        "prediction_id": "pid-1",
        "score_source": None,
    }
    base.update(overrides)
    return base


def _signal(**overrides):
    base = {"id": 1, "score": 72, "prediction_id": "pid-1"}
    base.update(overrides)
    return base


def _dims(value=60.0):
    return {dim: value for dim in DIMENSIONS}


def test_dimension_scores_prefers_outcome_snapshot():
    outcome = _outcome(scores=_dims(61.0))
    signal = _signal(score=10)
    scores, source = ol.dimension_scores_for(outcome, signal)
    assert source == ol.SOURCE_DIMENSIONS
    assert scores == _dims(61.0)


def test_dimension_scores_uses_resolver_then_composite_proxy():
    outcome = _outcome()
    signal = _signal(score=66)

    def resolver(o, s):
        return _dims(55.0)

    assert ol.dimension_scores_for(outcome, signal, resolver) == (_dims(55.0), ol.SOURCE_RESOLVER)
    assert ol.dimension_scores_for(outcome, signal) == (_dims(66.0), ol.SOURCE_COMPOSITE_PROXY)


def test_dimension_scores_resolver_error_falls_back_to_proxy():
    def broken(o, s):
        raise RuntimeError("resolver down")

    scores, source = ol.dimension_scores_for(_outcome(), _signal(score=50), broken)
    assert source == ol.SOURCE_COMPOSITE_PROXY
    assert scores == _dims(50.0)


def test_dimension_scores_incomplete_snapshot_falls_back_and_none_without_evidence():
    # 不完整快照不能当真实四维证据 → 降级为代理，且如实标注来源。
    scores, source = ol.dimension_scores_for(
        _outcome(scores={"trend": 60.0}), _signal(score=72)
    )
    assert source == ol.SOURCE_COMPOSITE_PROXY
    assert scores == _dims(72.0)
    # 无任何快照/信号分数 → 无样本，明确返回 None。
    scores, source = ol.dimension_scores_for(_outcome(), None)
    assert scores is None and source is None


def test_build_sample_skips_missing_return():
    sample = ol.build_sample(_outcome(stock_return_pct=None), _signal())
    assert sample is None


def test_build_sample_marks_source_and_uses_real_return():
    sample = ol.build_sample(_outcome(stock_return_pct=3.33), _signal(score=70))
    assert sample["next_return_pct"] == pytest.approx(3.33)
    assert sample["score_source"] == ol.SOURCE_COMPOSITE_PROXY
    assert sample["prediction_id"] == "pid-1"
    assert sample["horizon"] == "5d"


def test_build_samples_by_horizon_isolates_and_audits():
    outcomes = [
        _outcome(signal_id=1, horizon="5d", stock_return_pct=2.0),
        _outcome(signal_id=2, horizon="1d", stock_return_pct=-1.0),
        _outcome(signal_id=3, horizon="5d", stock_return_pct=None),  # 缺收益跳过
        _outcome(signal_id=4, horizon="30d", stock_return_pct=9.0),  # 非白名单跳过
    ]
    signals = {1: _signal(id=1, score=70), 2: _signal(id=2, score=40)}
    grouped, audit = ol.build_samples_by_horizon(outcomes, signals)
    assert set(grouped) == {"5d", "1d"}
    assert len(grouped["5d"]) == 1 and len(grouped["1d"]) == 1
    assert audit["outcomes_seen"] == 4
    assert audit["samples_built"] == 2
    assert audit["skipped_no_return"] == 1


def test_propose_shadow_guard_blocks_insufficient_samples():
    samples = [ol.build_sample(_outcome(), _signal())]
    result = ol.propose_shadow(samples)
    assert result["dry_run"] is True
    assert result["weights_written"] is False
    assert result["production_weights_untouched"] is True
    proposal = result["proposal"]
    assert proposal["changed"] is False
    assert proposal["before"] == proposal["after"]
    assert "不足" in proposal["reason"]
    assert result["score_sources"][ol.SOURCE_COMPOSITE_PROXY] == 1


def test_propose_shadow_can_produce_proposal_with_real_dimensions():
    # 用**真实差异化四维快照**（非综合代理）构造 >= 门槛的方向样本：
    # trend 高分恒看多且收益为正 → 该维度有正向证据 → 应产生变更提案。
    samples = []
    for i in range(MIN_DIRECTION_SAMPLES + 5):
        dims = {**_dims(50.0), "trend": 80.0}
        s = ol.build_sample(_outcome(signal_id=i, stock_return_pct=3.0, scores=dims), None)
        samples.append(s)
    result = ol.propose_shadow(samples)
    assert result["proposal"]["changed"] is True
    assert result["proposal"]["after"] != result["proposal"]["before"]
    assert result["score_sources"][ol.SOURCE_DIMENSIONS] >= MIN_DIRECTION_SAMPLES
    assert result["weights_written"] is False  # 即便有提案也绝不落生产


def test_composite_proxy_alone_cannot_drive_weight_change():
    """综合代理四维同值 → 归一化后等比例抵消，必然 before==after。

    这是刻意的诚实护栏：纯代理证据（台账当前形态）不能伪造出"权重变准"的假象，
    只有真实差异化分维度证据才能驱动变更——正是 B2 断点的实测体现。
    """
    samples = [
        ol.build_sample(_outcome(signal_id=i, stock_return_pct=3.0), _signal(id=i, score=75))
        for i in range(MIN_DIRECTION_SAMPLES + 5)
    ]
    result = ol.propose_shadow(samples)
    assert result["proposal"]["before"] == result["proposal"]["after"]
    assert result["score_sources"][ol.SOURCE_COMPOSITE_PROXY] >= MIN_DIRECTION_SAMPLES


def test_propose_shadow_does_not_touch_production_weights(tmp_path, monkeypatch):
    from src.quant_lab import strength

    weights_file = tmp_path / "strength_weights.json"
    weights_file.write_text("ORIGINAL", encoding="utf-8")
    monkeypatch.setenv("QUANT_LAB_STATE_DIR", str(tmp_path))
    assert strength.weights_path() == weights_file

    samples = [ol.build_sample(_outcome(), _signal()) for _ in range(3)]
    ol.propose_shadow(samples)
    assert weights_file.read_text(encoding="utf-8") == "ORIGINAL"


class _FakeOutcomeRepo:
    def __init__(self, rows):
        self.rows = rows

    def list_outcomes(self, *, eval_status, horizon, page, page_size):
        assert eval_status == "completed"
        selected = [r for r in self.rows if horizon is None or r.horizon == horizon]
        start = (page - 1) * page_size
        return selected[start : start + page_size], len(selected)


class _FakeSignalRepo:
    def __init__(self, signals):
        self.signals = signals

    def get(self, signal_id):
        return self.signals.get(signal_id)


def test_service_build_report_and_append_ledger(tmp_path):
    outcomes = [_outcome(signal_id=i, horizon="5d", stock_return_pct=2.0) for i in range(1, 4)]
    signals = {i: _signal(id=i, score=68) for i in range(1, 4)}
    service = OutcomeLearningService(
        outcome_repo=_FakeOutcomeRepo(outcomes),
        signal_repo=_FakeSignalRepo(signals),
        ledger_path=tmp_path / "shadow.jsonl",
    )
    first = service.run_once()
    assert first["dry_run"] is True and first["weights_written"] is False
    assert "5d" in first["proposals"]
    assert first["ledger_path"].endswith("shadow.jsonl")

    second = service.run_once()
    lines = (tmp_path / "shadow.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2  # append-only
    assert all(json.loads(line)["dry_run"] is True for line in lines)
    assert first["generated_at"] and second["generated_at"]


def test_service_is_enabled_default_off(monkeypatch):
    monkeypatch.delenv(ENABLED_ENV, raising=False)
    assert OutcomeLearningService.is_enabled() is False
    monkeypatch.setenv(ENABLED_ENV, "true")
    assert OutcomeLearningService.is_enabled() is True


def test_service_repo_failure_degrades_to_empty():
    class BrokenRepo:
        def list_outcomes(self, **kwargs):
            raise RuntimeError("db down")

    service = OutcomeLearningService(
        outcome_repo=BrokenRepo(),
        signal_repo=_FakeSignalRepo({}),
        ledger_path="unused.jsonl",
    )
    report = service.build_report()
    assert report["assembly"]["samples_built"] == 0
    assert report["proposals"] == {}


def test_service_with_real_repos_on_isolated_db(tmp_path, monkeypatch):
    """端到端：隔离库写入 signal+outcome → 真实 repo 拉取 → 影子提案 + 账本落盘。"""
    import os

    from src.config import Config
    from src.repositories.decision_signal_outcome_repo import DecisionSignalOutcomeRepository
    from src.repositories.decision_signal_repo import DecisionSignalRepository
    from src.storage import (
        DatabaseManager,
        DecisionSignalOutcomeRecord,
        DecisionSignalRecord,
    )

    old_db = os.environ.get("DATABASE_PATH")
    old_ledger = os.environ.get("SHADOW_LEARNING_LEDGER")
    os.environ["DATABASE_PATH"] = str(tmp_path / "shadow_learning.db")
    os.environ["SHADOW_LEARNING_LEDGER"] = str(tmp_path / "shadow.jsonl")
    Config.reset_instance()
    DatabaseManager.reset_instance()
    db = DatabaseManager.get_instance()
    try:
        with db.get_session() as session:
            for i in range(1, 4):
                signal = DecisionSignalRecord(
                    stock_code=f"60000{i}",
                    market="cn",
                    source_type="analysis",
                    trigger_source="api",
                    action="buy",
                    score=70,
                    plan_quality="minimal",
                    status="active",
                )
                session.add(signal)
                session.flush()
                session.add(
                    DecisionSignalOutcomeRecord(
                        signal_id=signal.id,
                        horizon="5d",
                        engine_version="decision-signal-v1",
                        eval_status="completed",
                        outcome="hit",
                        direction_correct=True,
                        stock_return_pct=2.5,
                        action="buy",
                        market="cn",
                        source_type="analysis",
                        plan_quality="minimal",
                        holding_state="unknown",
                    )
                )
            session.commit()

        service = OutcomeLearningService(
            outcome_repo=DecisionSignalOutcomeRepository(db_manager=db),
            signal_repo=DecisionSignalRepository(db_manager=db),
        )
        report = service.run_once()
        assert report["dry_run"] is True and report["weights_written"] is False
        assert report["assembly"]["samples_built"] == 3
        assert "5d" in report["proposals"]
        assert report["proposals"]["5d"]["score_sources"][ol.SOURCE_COMPOSITE_PROXY] == 3
        assert (tmp_path / "shadow.jsonl").is_file()
        lines = (tmp_path / "shadow.jsonl").read_text(encoding="utf-8").strip().splitlines()
        assert len(lines) == 1
    finally:
        DatabaseManager.reset_instance()
        Config.reset_instance()
        if old_db is None:
            os.environ.pop("DATABASE_PATH", None)
        else:
            os.environ["DATABASE_PATH"] = old_db
        if old_ledger is None:
            os.environ.pop("SHADOW_LEARNING_LEDGER", None)
        else:
            os.environ["SHADOW_LEARNING_LEDGER"] = old_ledger
