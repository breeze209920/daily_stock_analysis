# -*- coding: utf-8 -*-
"""直连缺 key 的护栏：显式报配置错误，而不是发出空 Authorization。"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from src.analyzer import (
    GeminiAnalyzer,
    _managed_key_env_names,
    _missing_api_key_error,
)
from src.llm.generation_backend import GenerationError, GenerationErrorCode

DEEPSEEK_MODEL = "deepseek/deepseek-v4-flash"


def _analyzer() -> GeminiAnalyzer:
    analyzer = GeminiAnalyzer.__new__(GeminiAnalyzer)
    analyzer._router = None
    return analyzer


def _config(model: str, *, keys=(), model_list=()) -> SimpleNamespace:
    return SimpleNamespace(
        llm_model_list=list(model_list),
        litellm_model=model,
        litellm_fallback_models=[],
        deepseek_api_keys=list(keys) if model.startswith("deepseek/") else [],
        openai_api_keys=list(keys) if model.startswith("openai") else [],
        anthropic_api_keys=[],
        gemini_api_keys=[],
        openai_base_url=None,
    )


def test_managed_key_env_names_covers_managed_providers_only():
    assert _managed_key_env_names(DEEPSEEK_MODEL) == ("DEEPSEEK_API_KEYS", "DEEPSEEK_API_KEY")
    assert "OPENAI_API_KEY" in _managed_key_env_names("openai/gpt-5.5")
    assert _managed_key_env_names("anthropic/claude-sonnet-4-6")[0] == "ANTHROPIC_API_KEYS"
    # 非托管 provider 仍交给 litellm 自行从 env 解析
    assert _managed_key_env_names("cohere/command-r") == ()
    assert _managed_key_env_names("xai/grok-4") == ()


def test_missing_api_key_error_is_actionable_and_fallbackable():
    error = _missing_api_key_error(DEEPSEEK_MODEL)
    assert isinstance(error, GenerationError)
    assert error.error_code == GenerationErrorCode.UNSAFE_CONFIG
    assert error.stage == "configuration"
    assert error.fallbackable is True
    assert error.provider == "deepseek"
    assert error.details["reason"] == "missing_api_key"
    assert "DEEPSEEK_API_KEYS" in error.details["message"]
    assert error.details["model"] == DEEPSEEK_MODEL


def test_direct_dispatch_raises_before_calling_litellm(monkeypatch):
    calls = {"count": 0}

    def _completion(**_kwargs):
        calls["count"] += 1
        return "should-not-be-called"

    monkeypatch.setattr("src.analyzer.litellm.completion", _completion)

    with pytest.raises(GenerationError) as excinfo:
        _analyzer()._dispatch_litellm_completion(
            DEEPSEEK_MODEL,
            {"messages": [{"role": "user", "content": "hi"}]},
            config=_config(DEEPSEEK_MODEL),
            use_channel_router=False,
            router_model_names=set(),
        )

    assert excinfo.value.details["reason"] == "missing_api_key"
    assert calls["count"] == 0


def test_direct_dispatch_keeps_working_when_key_is_resolved(monkeypatch):
    captured = {}

    def _completion(**kwargs):
        captured.update(kwargs)
        return "ok"

    monkeypatch.setattr("src.analyzer.litellm.completion", _completion)

    analyzer = _analyzer()
    result = analyzer._dispatch_litellm_completion(
        DEEPSEEK_MODEL,
        {"messages": [{"role": "user", "content": "hi"}]},
        config=_config(DEEPSEEK_MODEL, keys=["sk-1234567890"]),
        use_channel_router=False,
        router_model_names=set(),
    )

    assert result == "ok"
    assert captured["api_key"] == "sk-1234567890"


def test_non_managed_provider_is_not_blocked(monkeypatch):
    calls = {"count": 0}

    def _completion(**_kwargs):
        calls["count"] += 1
        return "ok"

    monkeypatch.setattr("src.analyzer.litellm.completion", _completion)
    analyzer = _analyzer()
    result = analyzer._dispatch_litellm_completion(
        "cohere/command-r",
        {"messages": [{"role": "user", "content": "hi"}]},
        config=_config("cohere/command-r"),
        use_channel_router=False,
        router_model_names=set(),
    )

    assert result == "ok"
    assert calls["count"] == 1
