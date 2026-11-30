# -*- coding: utf-8 -*-
"""API 契约测试：/forecast 依赖缺失时确定性引擎降级（mock，不依赖 torch）。"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

import src.auth as auth

_ORIGINAL_ENVIRON = dict(os.environ)
_MODULE_TEMP_DIR = tempfile.TemporaryDirectory()
_MODULE_ENV_FILE = Path(_MODULE_TEMP_DIR.name) / ".env"
_MODULE_ENV_FILE.write_text("STOCK_LIST=600519\nADMIN_AUTH_ENABLED=false\n", encoding="utf-8")
os.environ["ENV_FILE"] = str(_MODULE_ENV_FILE)

try:
    from api.app import create_app
except Exception:  # pragma: no cover  # noqa: BLE001 - 测试容错/探测（审计 H3 第九批）
    create_app = None

from fastapi.testclient import TestClient

from api.v1.endpoints.analysis import (
    _build_deterministic_forecast_judgment,
    _is_kronos_dependency_missing,
)


def _reset_auth_globals() -> None:
    """重置 auth 模块全局缓存，使 is_auth_enabled() 重新读取 ENV_FILE。"""
    auth._auth_enabled = None
    auth._session_secret = None
    auth._password_hash_salt = None
    auth._password_hash_stored = None
    auth._rate_limit = {}


@pytest.fixture(autouse=True)
def _isolate_auth_state(monkeypatch: pytest.MonkeyPatch) -> None:
    """保持 ADMIN_AUTH_ENABLED=false，消除与其它测试文件的执行顺序依赖。

    src.auth.is_auth_enabled() 缓存模块级结果，而 conftest 的 autouse fixture
    会在每个测试后把 ENV_FILE 恢复为空隔离文件（默认开启鉴权）。这里在每个
    测试前重新指向本模块的 .env 并清空缓存，避免 /forecast 返回 401 no_token。
    另外 AuthMiddleware 会先看平台多用户身份闸门 _platform_auth_enabled()（读
    config.stock_platform_enabled，默认 True），故一并关闭，否则仍会被拦成
    401 platform_unauthorized。
    """
    os.environ["ENV_FILE"] = str(_MODULE_ENV_FILE)
    _reset_auth_globals()
    monkeypatch.setattr("api.middlewares.auth._platform_auth_enabled", lambda: False)
    yield
    _reset_auth_globals()


@pytest.fixture(autouse=True)
def _offline_ai_judgment_inputs(monkeypatch: pytest.MonkeyPatch) -> None:
    """AI 判定链路在本套件内不得触碰真实行情。

    `_generate_ai_judgment` 会先拉引擎信号快照，再在当日没有作战指引时现场
    生成 Pre-Market Playbook（外围市场评分 / A50 期指 / 板块排行等真实行情）。
    离线套件里这两个调用会拖满 25s 判定超时；超时后执行器线程仍在继续跑，
    其对全局 requests.get 的调用会串进后续用例（如 test_tencent_fetcher 的
    捕获 dict 被并发请求覆盖，报 KeyError: 'param'）。这里统一给空快照。
    """
    monkeypatch.setattr(
        "src.services.kronos.deterministic.engine_signal_snapshot",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        "src.services.pre_market_playbook_service.PreMarketPlaybookService.get_latest_playbook",
        lambda self: {},
    )


def _sample_deterministic_result() -> dict:
    return {
        "success": True,
        "stock_code": "600519",
        "stock_name": "贵州茅台",
        "model_type": "engine-v3",
        "engine_tier": "engine",
        "degraded_reason": "Kronos 模型依赖缺失（未安装 requirements-ml）。",
        "historical_data": [
            {"date": "2026-08-01", "open": 100.0, "high": 101.0, "low": 99.0,
             "close": 100.5, "volume": 100000.0},
        ],
        "predicted_data": [
            {"date": "2026-08-04", "open": 100.5, "high": 101.2, "low": 99.8,
             "close": 100.9, "volume": 110000.0, "upper_bound": 102.0,
             "lower_bound": 99.5, "upper_bound_95": 103.0, "lower_bound_95": 98.5,
             "sample_std_pct": 1.5, "prob_up": 0.6, "turn_point": None,
             "reliable_horizon": True},
        ],
        "summary": {
            "last_close": 100.5,
            "pred_final_close": 100.9,
            "pred_change_pct": 0.4,
            "pred_max_close": 100.9,
            "pred_min_close": 100.9,
            "up_days": 1,
            "down_days": 0,
            "up_ratio": 100.0,
            "direction": "range",
            "confidence": 60.0,
            "dispersion_pct": 1.5,
            "reliable_horizon": 1,
            "data_source": "mock",
        },
        "quality": {
            "consensus_score": 55.0,
            "consensus_detail": "mock",
            "market_regime": "choppy",
            "regime_risk_level": "normal",
            "data_anomalies": [],
            "data_quality_score": 80.0,
            "reliable_horizon": 1,
            "adjusted_confidence": 55.0,
            "data_source": "mock",
        },
        "scenario": None,
        "ai_judgment": "**核心结论**：Kronos 模型依赖缺失。本次为确定性引擎降级结果（非 Kronos 大模型）。",
    }


def _missing_dep_error() -> dict:
    return {
        "success": False,
        "stock_code": "600519",
        "error": "Kronos 模型依赖未满足。请先安装 requirements-ml.txt（torch >= 2.0, einops 等）。",
    }


class TestIsKronosDependencyMissing:
    def test_marks_dependency_errors(self) -> None:
        assert _is_kronos_dependency_missing("Kronos 模型依赖未满足。请先安装 requirements-ml.txt")
        assert _is_kronos_dependency_missing("Kronos 服务未安装，请先安装 requirements-ml.txt 中的依赖。")
        assert _is_kronos_dependency_missing("No module named 'torch'")
        assert not _is_kronos_dependency_missing("")

    def test_other_errors_not_marked(self) -> None:
        assert not _is_kronos_dependency_missing(
            "已取到 5 个交易日的日线数据，K线预测至少需要 3 个交易日；请稍后重试"
        )
        assert not _is_kronos_dependency_missing("无法获取 600519 的历史数据")


def test_deterministic_next_day_judgment_neutralizes_trading_semantics() -> None:
    """方向 / 上涨概率 / 动作 / 引擎评分 于 2026-10-07 从 AI 综合趋势判定中下线。

    见 api/v1/endpoints/analysis.py 的
    ENABLE_NEXT_DAY_TRADING_SEMANTICS_IN_JUDGMENT 与 ENABLE_ENGINE_SIGNAL_IN_JUDGMENT。
    本用例固化「核心结论中性化 + 方向/上涨概率/引擎评分不再出现 + 量化驱动力保留」的现状；
    若把这两个开关置回 True，应同步恢复对「震荡观望」「Kronos 下一交易日方向偏弱」
    「上涨概率 28%」「引擎评分 38 / 动作 观望」的断言。
    """
    text = _build_deterministic_forecast_judgment(
        {
            "next_day_action_label": "震荡观望",
            "next_day_action_reason": "模型偏弱但技术共识不足",
            "next_day_direction": "down",
            "next_day_change_pct": -1.2,
            "next_day_prob_up": 28.0,
            "next_day_confidence": 52.0,
            "next_day_consensus_score": 32.0,
            "dispersion_pct": 0.0,
            "path_calibrated": True,
        },
        engine_signal={"score": 38, "action_cn": "观望"},
    )
    # 已下线：动作标签、动作依据、方向标签、上涨概率
    assert "震荡观望" not in text
    assert "模型偏弱但技术共识不足" not in text
    assert "Kronos 下一交易日方向" not in text
    assert "上涨概率" not in text
    # 中性核心结论
    assert "1 日回测无预测力" in text
    # 保留的量化驱动力
    assert "预测涨跌幅 -1.20%" in text
    assert "技术共识 32 分" in text
    assert "原始极值路径已按技术共识收敛" in text
    # 引擎评分 / 动作 已于 2026-10-07 下线（见 ENABLE_ENGINE_SIGNAL_IN_JUDGMENT）
    assert "引擎评分" not in text
    assert "动作 观望" not in text


def test_forecast_reuses_precomputed_engine_signal() -> None:
    if create_app is None:  # pragma: no cover
        return
    app = create_app()
    client = TestClient(app)
    result = _sample_deterministic_result()
    result["summary"].update({
        "next_day_action": "hold",
        "next_day_action_label": "震荡观望",
        "next_day_action_reason": "模型与技术面尚未形成交易共振",
        "next_day_direction": "range",
        "next_day_change_pct": 0.2,
        "next_day_prob_up": 52.0,
        "next_day_confidence": 56.0,
        "next_day_consensus_score": 48.0,
    })
    result["engine_signal"] = {
        "score": 88.0,
        "action": "buy",
        "action_cn": "买入",
        "bias": "看多",
        "confidence": 80.0,
        "climax_flags": 0,
        "climax_detail": "无",
        "weekly_trend": "多头",
    }

    with (
        patch(
            "src.services.kronos.service.forecast_service.forecast_klines",
            return_value=result,
        ),
        patch(
            "src.services.kronos.deterministic.engine_signal_snapshot",
            side_effect=AssertionError("不应重复拉取引擎信号"),
        ),
    ):
        resp = client.post("/api/v1/analysis/forecast", json={
            "stock_code": "600519",
            "lookback": 120,
            "pred_len": 5,
        })

    assert resp.status_code == 200, resp.text
    body = resp.json()
    # engine_signal 数据本身仍保留在响应中（前端另经 /engine-signals 独立消费），
    # 但已于 2026-10-07 不再写入 ai_judgment 正文（见 ENABLE_ENGINE_SIGNAL_IN_JUDGMENT）。
    assert body["engine_signal"]["score"] == 88.0
    assert "引擎评分" not in body["ai_judgment"]
    assert "动作 买入" not in body["ai_judgment"]


def test_forecast_does_not_fall_back_when_kronos_unavailable() -> None:
    """默认口径为 Kronos 时，依赖缺失必须直接失败，不得静默改用本地引擎。"""
    if create_app is None:  # pragma: no cover
        return
    app = create_app()
    client = TestClient(app)

    with (
        patch(
            "src.services.kronos.service.forecast_service.forecast_klines",
            return_value=_missing_dep_error(),
        ),
        patch(
            "src.services.kronos.deterministic.deterministic_forecast",
            side_effect=AssertionError("严格 Kronos 口径不得降级到本地引擎"),
        ) as deterministic,
    ):
        resp = client.post("/api/v1/analysis/forecast", json={
            "stock_code": "600519",
            "lookback": 120,
            "pred_len": 5,
        })
    deterministic.assert_not_called()
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is False
    assert "requirements-ml" in body["error"]


def test_forecast_kronos_error_is_preserved() -> None:
    if create_app is None:  # pragma: no cover
        return
    app = create_app()
    client = TestClient(app)

    with (
        patch(
            "src.services.kronos.service.forecast_service.forecast_klines",
            return_value={"success": False, "stock_code": "600519", "error": "无法获取历史数据"},
        ),
        patch(
            "src.services.kronos.deterministic.deterministic_forecast",
            side_effect=AssertionError("严格 Kronos 口径不得降级到本地引擎"),
        ),
    ):
        resp = client.post("/api/v1/analysis/forecast", json={"stock_code": "600519"})
    assert resp.status_code == 200
    body = resp.json()
    assert body["success"] is False
    assert "无法获取历史数据" in body["error"]


def test_forecast_engine_mode_uses_deterministic(monkeypatch: pytest.MonkeyPatch) -> None:
    """系统设置选择 engine 时，详情页直接走本地引擎，不触发 Kronos。"""
    if create_app is None:  # pragma: no cover
        return
    monkeypatch.setenv("FORECAST_ENGINE_MODE", "engine")
    app = create_app()
    client = TestClient(app)

    with (
        patch(
            "src.services.kronos.service.forecast_service.forecast_klines",
            side_effect=AssertionError("engine 口径不应触发 Kronos 推理"),
        ) as infer,
        patch(
            "src.services.kronos.deterministic.deterministic_forecast",
            return_value=_sample_deterministic_result(),
        ),
    ):
        resp = client.post("/api/v1/analysis/forecast", json={
            "stock_code": "600519",
            "lookback": 120,
            "pred_len": 5,
        })
    infer.assert_not_called()
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is True
    assert body["model_type"] == "engine-v3"
    assert body["engine_tier"] == "engine"


def test_forecast_fast_only_skips_kronos_inference() -> None:
    """浏览态（fast_only）不得触发 Kronos 推理，也不得静默改用引擎口径。

    回归：接口此前没有 fast_only 字段，前端传的 fast_only 被 Pydantic 静默忽略，
    浏览态同样跑全量推理 + 首次模型加载，弱机器或并发分析时面板必报
    「K 线预测超时（>90s）」。
    """
    if create_app is None:  # pragma: no cover
        return
    app = create_app()
    client = TestClient(app)

    with (
        patch(
            "src.services.kronos.service.forecast_service.forecast_klines",
            side_effect=AssertionError("fast_only 不应触发 Kronos 推理"),
        ) as infer,
        patch(
            "src.services.kronos.deterministic.deterministic_forecast",
            side_effect=AssertionError("Kronos 口径下 fast_only 不得降级引擎"),
        ) as deterministic,
        patch(
            "api.v1.endpoints.analysis._generate_ai_judgment",
            side_effect=AssertionError("浏览态不应进 LLM 判定"),
        ),
    ):
        resp = client.post("/api/v1/analysis/forecast", json={
            "stock_code": "600519",
            "lookback": 120,
            "pred_len": 5,
            "fast_only": True,
        })
    infer.assert_not_called()
    deterministic.assert_not_called()
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["success"] is False
    assert "浏览态快速预览已跳过" in body["error"]


@pytest.mark.network
def test_forecast_ai_judgment_generated_via_analyzer_backend(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """回归：AI 综合趋势判定通过 GeminiAnalyzer 后端生成（修复 create_generation_backend 缺 config 参数）。

    此前 `create_generation_backend(get_config())` 参数错位（config 传入 backend_id，
    且缺 litellm_completion_callable），生产环境每次预测的 AI 判定都静默失败。
    依赖真实行情接口获取 K 线数据，纳入 network 标记，离线套件跳过。
    """
    if create_app is None:  # pragma: no cover
        return
    monkeypatch.setenv("FORECAST_ENGINE_MODE", "engine")
    app = create_app()
    client = TestClient(app)

    class _FakeGenResult:
        text = "**核心结论**：短线看涨。"

    class _FakeBackend:
        def generate(self, prompt, generation_config, **kwargs):
            return _FakeGenResult()

    class _FakeAnalyzer:
        def __init__(self, config=None):
            pass

        def _get_generation_backend(self, backend_id):
            return _FakeBackend()

    with (
        patch(
            "src.services.kronos.service.forecast_service.forecast_klines",
            return_value=_missing_dep_error(),
        ),
        patch(
            "src.services.kronos.deterministic.deterministic_forecast",
            return_value=_sample_deterministic_result(),
        ),
        patch("src.analyzer.GeminiAnalyzer", _FakeAnalyzer),
    ):
        resp = client.post("/api/v1/analysis/forecast", json={
            "stock_code": "600519",
            "lookback": 120,
            "pred_len": 5,
        })
    assert resp.status_code == 200, resp.text
    assert "短线看涨" in resp.json()["ai_judgment"]


def test_forecast_ma5_strategy_referenced_without_action_requirement() -> None:
    """回归：前端 MA5 参数快照仍注入 LLM 综合趋势判定，作为辅助参考。

    但「引擎评分 / 动作」与「结论必须给出逢低买入/逢高抛出/观望」的强制要求
    已于 2026-10-07 下线（见 ENABLE_ENGINE_SIGNAL_IN_JUDGMENT 与
    ENABLE_NEXT_DAY_TRADING_SEMANTICS_IN_JUDGMENT）。
    """
    if create_app is None:  # pragma: no cover
        return
    app = create_app()
    client = TestClient(app)

    captured: dict = {}

    class _FakeGenResult:
        text = "**核心结论**：逢低买入（低吸）。"

    class _FakeBackend:
        def generate(self, prompt, generation_config, **kwargs):
            captured["prompt"] = prompt
            return _FakeGenResult()

    class _FakeAnalyzer:
        def __init__(self, config=None):
            pass

        def _get_generation_backend(self, backend_id):
            return _FakeBackend()

    with (
        patch(
            "src.services.kronos.service.forecast_service.forecast_klines",
            return_value=_sample_deterministic_result(),
        ),
        # 引擎信号快照与作战指引已由本模块 autouse fixture 置空（见上方说明），
        # 本用例只验证 LLM 提示词透传。
        patch("src.analyzer.GeminiAnalyzer", _FakeAnalyzer),
    ):
        resp = client.post("/api/v1/analysis/forecast", json={
            "stock_code": "600519",
            "lookback": 120,
            "pred_len": 5,
            "ma5_strategy": {
                "entry_status": "forbidden",
                "entry_reason": "近期无大阳线，主力未进场，建议短线回避",
                "ma5_bias_pct": -2.5,
                "consecutive_below_ma5": 1,
            },
        })
    assert resp.status_code == 200, resp.text
    assert "逢低买入" in resp.json()["ai_judgment"]  # mock LLM 文本原样透传
    prompt = captured["prompt"]
    assert "MA5 参数参考" in prompt
    assert "近期无大阳线，主力未进场，建议短线回避" in prompt
    # 交易语义已于 2026-10-07 下线：不再注入引擎段，也不再强制交易动作结论
    assert "引擎评分" not in prompt
    assert "必须直接给出下一交易日可执行的明确动作" not in prompt
    assert "不得输出『逢低买入（低吸）/逢高抛出（高抛）』等可执行交易动作" in prompt
    # Playbook 的「开盘动作指引」（含「高抛低吸」等可执行动作）亦已从提示词下线，
    # 仅保留「大盘基调」作为市场环境上下文（见 INCLUDE_PLAYBOOK_OPEN_ACTION_IN_PROMPT）。
    assert "开盘动作指引" not in prompt
    assert "强制协调约束" not in prompt
    assert "禁止入场（破线空头）" not in prompt
