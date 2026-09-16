# -*- coding: utf-8 -*-
"""回测实验与参数扫描服务的回归测试。

覆盖：网格展开与契约校验、组合上限、创建/执行/续跑幂等、最优组合选取、
单组合失败隔离、学习摘要不伪造字段，以及 get_skill_summary 的接通行为。
"""

from __future__ import annotations

import asyncio
import json

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from src.repositories.backtest_experiment_repo import BacktestExperimentRepository
from src.services.backtest_experiment_service import (
    MAX_GRID_COMBINATIONS,
    BacktestExperimentService,
)
from src.storage import Base


class _DummyDBManager:
    """内存 SQLite 的 DatabaseManager 替身（与 test_strategy_params_repo 同模式）。"""

    def __init__(self, session_factory):
        self._session_factory = session_factory

    def get_session(self):
        return self._session_factory()


class _FakeRunner:
    """确定性替身执行器：指标由被扫描参数直接推导，便于断言最优组合。"""

    strategy_name = "factor_rotation"
    metrics_documentation = {
        "sharpe_ratio": "夏普比率",
        "total_return": "区间总收益（%）",
        "max_drawdown": "最大回撤（%）",
    }

    def __init__(self, fail_top_n=None):
        self.calls = []
        self.fail_top_n = fail_top_n

    async def __call__(self, params, context):
        self.calls.append({"params": dict(params), "context": dict(context)})
        top_n = float(params["top_n"])
        if self.fail_top_n is not None and top_n == float(self.fail_top_n):
            raise RuntimeError("模拟回测失败")
        return {
            "sharpe_ratio": top_n / 10.0,
            "total_return": top_n,
            "max_drawdown": top_n,
            "win_rate": 55.0,
            "trade_days": 240,
        }


@pytest.fixture()
def env():
    engine = create_engine(
        "sqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    repo = BacktestExperimentRepository(db_manager=_DummyDBManager(session_factory))
    return repo


def _service(repo, runner):
    def resolve(strategy_name):
        if strategy_name != runner.strategy_name:
            raise KeyError(f"策略 {strategy_name!r} 尚无参数扫描执行器")
        return runner

    return BacktestExperimentService(repo=repo, runner_resolver=resolve)


def _create(repo, runner, **overrides):
    service = _service(repo, runner)
    payload = {
        "name": "轮动参数寻优",
        "strategy_name": "factor_rotation",
        "start_date": "20230101",
        "end_date": "20260101",
        "grid": {"top_n": [10, 20, 30]},
        "objective_metric": "sharpe_ratio",
    }
    payload.update(overrides)
    return service, service.create_experiment(**payload)


# ----------------------------------------------------------------------
# 目标与网格展开
# ----------------------------------------------------------------------


def test_supported_targets_exposes_params_and_metrics(env):
    service = _service(env, _FakeRunner())
    targets = service.supported_targets()

    assert [t["strategy_name"] for t in targets] == ["factor_rotation"]
    target = targets[0]
    assert "top_n" in {p["name"] for p in target["params"]}
    assert "sharpe_ratio" in target["metrics"]
    assert target["max_combinations"] == MAX_GRID_COMBINATIONS


def test_expand_grid_rejects_unknown_param(env):
    service = _service(env, _FakeRunner())
    with pytest.raises(ValueError, match="不支持的参数"):
        service.expand_grid("factor_rotation", {}, {"top_nn": [10]})


def test_expand_grid_rejects_out_of_range_value(env):
    service = _service(env, _FakeRunner())
    with pytest.raises(ValueError, match="不得大于"):
        service.expand_grid("factor_rotation", {}, {"top_n": [999]})


def test_expand_grid_rejects_empty_grid(env):
    service = _service(env, _FakeRunner())
    with pytest.raises(ValueError, match="不能为空"):
        service.expand_grid("factor_rotation", {"top_n": 10}, {})


def test_expand_grid_normalizes_dedupes_and_fills_defaults(env):
    service = _service(env, _FakeRunner())
    combos = service.expand_grid("factor_rotation", {"benchmark": "000300.SH"}, {"top_n": [10, 10, 20]})

    assert len(combos) == 2  # 重复候选值被去重
    params, digest = combos[0]
    assert params["top_n"] == 10
    assert params["benchmark"] == "000300.SH"
    assert params["rebalance_freq"] == "monthly"  # 默认值已补齐
    assert len(digest) == 32


def test_expand_grid_enforces_combination_cap(env):
    service = _service(env, _FakeRunner())
    grid = {
        "top_n": list(range(1, 101)),
        "rebalance_freq": ["daily", "weekly", "monthly", "quarterly"],
    }
    with pytest.raises(ValueError, match="超过上限"):
        service.expand_grid("factor_rotation", {}, grid)


# ----------------------------------------------------------------------
# 创建
# ----------------------------------------------------------------------


def test_create_experiment_rejects_unknown_strategy(env):
    service = _service(env, _FakeRunner())
    with pytest.raises(KeyError, match="尚无参数扫描执行器"):
        service.create_experiment(
            name="x",
            strategy_name="no_such_strategy",
            start_date="20230101",
            end_date="20260101",
            grid={"top_n": [10]},
        )


def test_create_experiment_rejects_unknown_objective_metric(env):
    service = _service(env, _FakeRunner())
    with pytest.raises(ValueError, match="目标指标"):
        service.create_experiment(
            name="x",
            strategy_name="factor_rotation",
            start_date="20230101",
            end_date="20260101",
            grid={"top_n": [10]},
            objective_metric="not_a_metric",
        )


def test_create_experiment_rejects_reversed_date_range(env):
    service = _service(env, _FakeRunner())
    with pytest.raises(ValueError, match="不能晚于"):
        service.create_experiment(
            name="x",
            strategy_name="factor_rotation",
            start_date="20260101",
            end_date="20230101",
            grid={"top_n": [10]},
        )


def test_create_experiment_persists_all_combinations_as_pending(env):
    service, experiment = _create(env, _FakeRunner())

    assert experiment["status"] == "pending"
    assert experiment["total_runs"] == 3
    detail = service.get_experiment(experiment["id"], with_runs=True)
    assert len(detail["runs"]) == 3
    assert {row["status"] for row in detail["runs"]} == {"pending"}
    assert [row["params"]["top_n"] for row in detail["runs"]] == [10, 20, 30]


# ----------------------------------------------------------------------
# 执行与最优选取
# ----------------------------------------------------------------------


def test_run_experiment_picks_best_by_max_direction(env):
    runner = _FakeRunner()
    service, experiment = _create(env, runner)

    result = asyncio.run(service.run_experiment(experiment["id"]))

    assert result["executed_runs"] == 3
    assert result["remaining_runs"] == 0
    summary = result["experiment"]
    assert summary["status"] == "completed"
    assert summary["completed_runs"] == 3
    # sharpe = top_n/10，max 方向应选最大的 top_n
    assert summary["best_params"]["top_n"] == 30
    assert summary["best_objective_value"] == 3.0


def test_run_experiment_picks_best_by_min_direction(env):
    runner = _FakeRunner()
    service, experiment = _create(
        env, runner, objective_metric="max_drawdown", objective_direction="min"
    )

    result = asyncio.run(service.run_experiment(experiment["id"]))

    # max_drawdown 与 top_n 同向，min 方向应选最小的 top_n
    assert result["experiment"]["best_params"]["top_n"] == 10
    assert result["experiment"]["best_objective_value"] == 10.0


def test_run_experiment_is_resumable_and_idempotent(env):
    runner = _FakeRunner()
    service, experiment = _create(env, runner)
    experiment_id = experiment["id"]

    first = asyncio.run(service.run_experiment(experiment_id, max_runs=1))
    assert (first["executed_runs"], first["remaining_runs"]) == (1, 2)
    # partial = 还有未完成组合但当前未在执行，可继续调用续跑
    assert first["experiment"]["status"] == "partial"

    second = asyncio.run(service.run_experiment(experiment_id, max_runs=1))
    assert (second["executed_runs"], second["remaining_runs"]) == (1, 1)

    third = asyncio.run(service.run_experiment(experiment_id, max_runs=10))
    assert (third["executed_runs"], third["remaining_runs"]) == (1, 0)
    assert third["experiment"]["status"] == "completed"

    # 已完成的组合不会被重复执行
    calls_before = len(runner.calls)
    again = asyncio.run(service.run_experiment(experiment_id, max_runs=10))
    assert again["executed_runs"] == 0
    assert len(runner.calls) == calls_before


def test_run_experiment_isolates_single_combination_failure(env):
    runner = _FakeRunner(fail_top_n=20)
    service, experiment = _create(env, runner)

    result = asyncio.run(service.run_experiment(experiment["id"]))
    summary = result["experiment"]

    assert summary["completed_runs"] == 2
    assert summary["failed_runs"] == 1
    assert summary["status"] == "completed"
    runs = service.get_experiment(experiment["id"], with_runs=True)["runs"]
    failed = [row for row in runs if row["status"] == "failed"]
    assert len(failed) == 1
    assert "模拟回测失败" in failed[0]["error"]


def test_run_experiment_marks_failed_when_all_combinations_fail(env):
    runner = _FakeRunner(fail_top_n=10)
    service, experiment = _create(env, runner, grid={"top_n": [10]})

    result = asyncio.run(service.run_experiment(experiment["id"]))

    assert result["experiment"]["status"] == "failed"
    assert result["experiment"]["error"]


def test_run_experiment_rejects_unknown_experiment(env):
    service = _service(env, _FakeRunner())
    with pytest.raises(ValueError, match="不存在"):
        asyncio.run(service.run_experiment(999999))


def test_run_experiment_passes_backtest_range_as_context(env):
    runner = _FakeRunner()
    service, experiment = _create(env, runner)

    asyncio.run(service.run_experiment(experiment["id"]))

    assert runner.calls[0]["context"] == {"start_date": "20230101", "end_date": "20260101"}


def test_experiment_context_reaches_runner(env):
    """实验级非参数上下文（如因子集）必须原样透传给执行器。"""
    runner = _FakeRunner()
    factors = [{"name": "momentum_20d", "weight": 1.0}]
    service, experiment = _create(env, runner, context={"factors": factors})

    assert experiment["context"] == {"factors": factors}

    asyncio.run(service.run_experiment(experiment["id"]))

    assert runner.calls[0]["context"]["factors"] == factors
    assert runner.calls[0]["context"]["start_date"] == "20230101"


def test_create_validates_context_factors_early(env):
    """上下文里的因子名错误应在创建阶段报错，而不是耗尽整轮扫描后才发现。"""
    service = _service(env, _FakeRunner())
    with pytest.raises(KeyError, match="未注册的因子"):
        service.create_experiment(
            name="坏因子",
            strategy_name="factor_rotation",
            start_date="20230101",
            end_date="20260101",
            grid={"top_n": [10]},
            context={"factors": [{"name": "no_such_factor", "weight": 1.0}]},
        )


# ----------------------------------------------------------------------
# 绩效回传与学习摘要
# ----------------------------------------------------------------------


def test_learning_summary_does_not_fabricate_missing_fields(env):
    runner = _FakeRunner()
    service, experiment = _create(env, runner)
    asyncio.run(service.run_experiment(experiment["id"]))

    summary = service.get_learning_summary("factor_rotation")

    assert summary is not None
    assert summary["source"] == "backtest_experiment"
    assert summary["experiment_id"] == experiment["id"]
    assert summary["params"]["top_n"] == 30
    # 组合策略没有的字段必须留空，而不是填充等价指标
    assert summary["direction_accuracy_pct"] is None
    assert summary["avg_simulated_return_pct"] is None
    assert summary["avg_stock_return_pct"] is None
    # 真实可得字段正常回传，且组合级指标单独成键
    assert summary["win_rate_pct"] == 55.0
    assert summary["total_return_pct"] == 30.0
    assert summary["trade_days"] == 240


def test_learning_summary_is_none_without_completed_experiment(env):
    service = _service(env, _FakeRunner())
    assert service.get_learning_summary("factor_rotation") is None
    assert service.best_params("factor_rotation") is None


def test_best_params_returns_latest_completed(env):
    runner = _FakeRunner()
    service, experiment = _create(env, runner)
    asyncio.run(service.run_experiment(experiment["id"]))

    best = service.best_params("factor_rotation")

    assert best["experiment_id"] == experiment["id"]
    assert best["objective_metric"] == "sharpe_ratio"
    assert best["params"]["top_n"] == 30


def test_best_params_ignores_unfinished_experiment(env):
    runner = _FakeRunner()
    service, experiment = _create(env, runner)
    # 只跑一个组合，实验仍处于 running，不应被当作可用绩效
    asyncio.run(service.run_experiment(experiment["id"], max_runs=1))

    assert service.best_params("factor_rotation") is None


def test_skill_summary_normalization_uses_neutral_defaults_for_missing_fields():
    """get_skill_summary 下游归一化：缺失字段必须回到中性值而非虚构数字。"""
    from src.services.backtest_service import BacktestService

    normalized = BacktestService._normalize_learning_summary({
        "win_rate_pct": 55.0,
        "direction_accuracy_pct": None,
        "avg_simulated_return_pct": None,
        "avg_stock_return_pct": None,
    })

    assert normalized["win_rate"] == pytest.approx(0.55)
    assert normalized["direction_accuracy"] == 0.5
    assert normalized["avg_return"] == 0.0


def test_get_skill_summary_returns_none_without_experiment(monkeypatch):
    """无完成实验时保持原有 fail-safe：返回 None 让下游回落中性权重。"""
    from src.services import backtest_service as module

    class _EmptyService:
        def get_learning_summary(self, strategy_name):
            return None

    monkeypatch.setattr(module, "BacktestExperimentService", _EmptyService)
    service = module.BacktestService.__new__(module.BacktestService)  # 规避 DB 初始化

    assert service.get_skill_summary("factor_rotation") is None


def test_get_skill_summary_returns_real_experiment_metrics(monkeypatch):
    from src.services import backtest_service as module

    class _StubService:
        def get_learning_summary(self, strategy_name):
            return {
                "win_rate_pct": 55.0,
                "direction_accuracy_pct": None,
                "avg_simulated_return_pct": None,
                "avg_stock_return_pct": None,
            }

    monkeypatch.setattr(module, "BacktestExperimentService", _StubService)
    service = module.BacktestService.__new__(module.BacktestService)

    summary = service.get_skill_summary("factor_rotation")

    assert summary["win_rate"] == pytest.approx(0.55)
    assert summary["direction_accuracy"] == 0.5


# ----------------------------------------------------------------------
# 列表与删除
# ----------------------------------------------------------------------


def test_list_experiments_filters_by_strategy(env):
    runner = _FakeRunner()
    service, _ = _create(env, runner)

    assert service.list_experiments()["total"] == 1
    assert service.list_experiments(strategy_name="factor_rotation")["total"] == 1
    assert service.list_experiments(strategy_name="other")["total"] == 0


def test_delete_experiment_removes_runs(env):
    runner = _FakeRunner()
    service, experiment = _create(env, runner)
    asyncio.run(service.run_experiment(experiment["id"]))

    assert service.delete_experiment(experiment["id"]) is True
    assert env.get_experiment(experiment["id"]) is None
    assert env.get_runs(experiment["id"]) == []
    assert json.loads(json.dumps(service.list_experiments()))["total"] == 0


def test_delete_unknown_experiment_returns_false(env):
    assert _service(env, _FakeRunner()).delete_experiment(123456) is False
