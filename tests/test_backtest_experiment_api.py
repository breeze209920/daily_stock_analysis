# -*- coding: utf-8 -*-
"""回测实验与参数扫描接口的回归测试。

用内存 SQLite + 服务注入，既不触碰真实数据库，也不 mock 服务内部逻辑
（服务与仓储都是真实实现，仅把「扫描执行器」替换为确定性替身）。
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from api.middlewares.error_handler import add_error_handlers
from api.v1.endpoints import backtest_experiments as endpoints
from src.repositories.backtest_experiment_repo import BacktestExperimentRepository
from src.services.backtest_experiment_service import BacktestExperimentService
from src.storage import Base


class _DummyDBManager:
    def __init__(self, session_factory):
        self._session_factory = session_factory

    def get_session(self):
        return self._session_factory()


class _FakeRunner:
    strategy_name = "factor_rotation"
    metrics_documentation = {
        "sharpe_ratio": "夏普比率",
        "total_return": "区间总收益（%）",
        "max_drawdown": "最大回撤（%）",
    }

    def __init__(self):
        self.calls = []

    async def __call__(self, params, context):
        self.calls.append({"params": dict(params), "context": dict(context)})
        top_n = float(params["top_n"])
        return {
            "sharpe_ratio": top_n / 10.0,
            "total_return": top_n,
            "max_drawdown": top_n,
            "win_rate": 55.0,
            "trade_days": 240,
        }


@pytest.fixture()
def client(monkeypatch):
    # StaticPool + check_same_thread=False：FastAPI 会把同步端点放进工作线程执行，
    # 而 sqlite:///:memory: 默认是线程级连接，工作线程会看不到 fixture 建好的表。
    engine = create_engine(
        "sqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    repo = BacktestExperimentRepository(db_manager=_DummyDBManager(session_factory))
    runner = _FakeRunner()

    def resolve(strategy_name):
        if strategy_name != runner.strategy_name:
            raise KeyError(f"策略 {strategy_name!r} 尚无参数扫描执行器")
        return runner

    service = BacktestExperimentService(repo=repo, runner_resolver=resolve)
    monkeypatch.setattr(endpoints, "_get_service", lambda: service)

    app = FastAPI()
    add_error_handlers(app)  # 统一错误体 {error, message, detail}
    app.include_router(endpoints.router, prefix="/api/v1")
    return TestClient(app)


def _create_payload(**overrides):
    payload = {
        "name": "轮动参数寻优",
        "strategy_name": "factor_rotation",
        "start_date": "20230101",
        "end_date": "20260101",
        "grid": {"top_n": [10, 30]},
        "objective_metric": "sharpe_ratio",
    }
    payload.update(overrides)
    return payload


def test_list_targets_exposes_params_and_metrics(client):
    res = client.get("/api/v1/backtest-experiments/targets")

    assert res.status_code == 200
    targets = res.json()["targets"]
    assert [t["strategy_name"] for t in targets] == ["factor_rotation"]
    assert "top_n" in {p["name"] for p in targets[0]["params"]}
    assert "sharpe_ratio" in targets[0]["metrics"]


def test_create_run_best_flow(client):
    created = client.post("/api/v1/backtest-experiments", json=_create_payload())
    assert created.status_code == 200
    experiment = created.json()["experiment"]
    assert experiment["status"] == "pending"
    assert experiment["total_runs"] == 2

    experiment_id = experiment["id"]
    detail = client.get(f"/api/v1/backtest-experiments/{experiment_id}", params={"with_runs": True})
    assert detail.status_code == 200
    assert len(detail.json()["runs"]) == 2

    run = client.post(f"/api/v1/backtest-experiments/{experiment_id}/run", json={"max_runs": 10})
    assert run.status_code == 200
    body = run.json()
    assert body["executed_runs"] == 2
    assert body["remaining_runs"] == 0
    assert body["experiment"]["status"] == "completed"

    best = client.get(f"/api/v1/backtest-experiments/{experiment_id}/best")
    assert best.status_code == 200
    best_body = best.json()
    assert best_body["available"] is True
    assert best_body["params"]["top_n"] == 30
    assert best_body["objective_value"] == 3.0


def test_run_is_resumable(client):
    experiment_id = client.post("/api/v1/backtest-experiments", json=_create_payload()).json()[
        "experiment"
    ]["id"]

    first = client.post(f"/api/v1/backtest-experiments/{experiment_id}/run", json={"max_runs": 1})
    assert first.json()["executed_runs"] == 1
    assert first.json()["experiment"]["status"] == "partial"

    second = client.post(f"/api/v1/backtest-experiments/{experiment_id}/run", json={"max_runs": 1})
    assert second.json()["remaining_runs"] == 0
    assert second.json()["experiment"]["status"] == "completed"


def test_create_rejects_unknown_param(client):
    res = client.post("/api/v1/backtest-experiments", json=_create_payload(grid={"top_nn": [10]}))

    assert res.status_code == 400
    assert res.json()["error"] == "invalid_experiment"
    assert "不支持的参数" in res.json()["message"]


def test_create_rejects_out_of_range_value(client):
    res = client.post("/api/v1/backtest-experiments", json=_create_payload(grid={"top_n": [999]}))

    assert res.status_code == 400
    assert "不得大于" in res.json()["message"]


def test_create_rejects_unknown_strategy(client):
    res = client.post("/api/v1/backtest-experiments", json=_create_payload(strategy_name="nope"))

    assert res.status_code == 400
    assert "尚无参数扫描执行器" in res.json()["message"]


def test_create_rejects_bad_objective_direction(client):
    res = client.post(
        "/api/v1/backtest-experiments", json=_create_payload(objective_direction="up")
    )

    assert res.status_code == 422  # pydantic 契约拦截，不进入业务层


def test_get_unknown_experiment_returns_404(client):
    res = client.get("/api/v1/backtest-experiments/999999")

    assert res.status_code == 404
    assert res.json()["error"] == "experiment_not_found"


def test_best_available_false_before_run(client):
    experiment_id = client.post("/api/v1/backtest-experiments", json=_create_payload()).json()[
        "experiment"
    ]["id"]

    body = client.get(f"/api/v1/backtest-experiments/{experiment_id}/best").json()

    assert body["available"] is False
    assert body["reason"]


def test_objective_reports_unavailable_then_summary(client):
    before = client.get("/api/v1/backtest-experiments/objective/factor_rotation").json()
    assert before["available"] is False
    assert before["learning_summary"] is None

    experiment_id = client.post("/api/v1/backtest-experiments", json=_create_payload()).json()[
        "experiment"
    ]["id"]
    client.post(f"/api/v1/backtest-experiments/{experiment_id}/run", json={"max_runs": 10})

    after = client.get("/api/v1/backtest-experiments/objective/factor_rotation").json()
    assert after["available"] is True
    assert after["best"]["params"]["top_n"] == 30
    summary = after["learning_summary"]
    assert summary["source"] == "backtest_experiment"
    assert summary["direction_accuracy_pct"] is None
    assert summary["win_rate_pct"] == 55.0


def test_list_and_delete(client):
    experiment_id = client.post("/api/v1/backtest-experiments", json=_create_payload()).json()[
        "experiment"
    ]["id"]

    listing = client.get("/api/v1/backtest-experiments").json()
    assert listing["total"] == 1
    assert listing["items"][0]["id"] == experiment_id

    filtered = client.get(
        "/api/v1/backtest-experiments", params={"strategy_name": "other"}
    ).json()
    assert filtered["total"] == 0

    deleted = client.delete(f"/api/v1/backtest-experiments/{experiment_id}")
    assert deleted.status_code == 200
    assert deleted.json()["deleted"] is True
    assert client.get(f"/api/v1/backtest-experiments/{experiment_id}").status_code == 404
    assert client.delete(f"/api/v1/backtest-experiments/{experiment_id}").status_code == 404
