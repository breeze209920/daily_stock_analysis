# -*- coding: utf-8 -*-
"""LLM 失败熔断测试。

线上 2026-10-25 21:30 那轮事件聚类在 LLM 欠费（``Insufficient Balance``）时
100 条新闻 × 4 模型 × 3 重试全部失败，失败路径上的脱敏/traceback 同步卡住
API 事件循环 13~24s。这里固定三层保护：

1. ``is_non_retryable_llm_error`` 能识别欠费/鉴权错误；
2. ``LLMService._call_with_retry`` 命中后不再重试；
3. ``EventClusterEngine.process_pending_news`` 连续失败到阈值后中止本轮，
   并在冷却期内整轮跳过。
"""

import asyncio
import time

import pytest

from tests.litellm_stub import ensure_litellm_stub

ensure_litellm_stub()

from src.agent_core.legacy_llm.service import LLMService  # noqa: E402
from src.agent_core.managers.llm_manager import is_non_retryable_llm_error  # noqa: E402
from src.nodes.data_sync.collector.event_cluster import EventClusterEngine  # noqa: E402


class _PaymentRequiredError(Exception):
    status_code = 402


class _FakeLLM:
    def __init__(self, payload):
        self._payload = payload
        self.calls = 0

    async def invoke_and_parse(self, **_kwargs):
        self.calls += 1
        return self._payload


class _FakeMongo:
    def __init__(self, docs):
        self._docs = docs

    async def find_many(self, *_args, **_kwargs):
        return list(self._docs)


def test_non_retryable_error_detection():
    assert is_non_retryable_llm_error(
        Exception("LLM Provider NOT provided. Insufficient Balance")
    )
    assert is_non_retryable_llm_error(Exception("authentication_error: invalid api key"))
    assert is_non_retryable_llm_error(_PaymentRequiredError("payment required"))
    assert not is_non_retryable_llm_error(Exception("Connection timed out"))
    assert not is_non_retryable_llm_error(Exception("Rate limit reached for requests"))


def test_retry_aborts_on_non_retryable_error():
    service = LLMService(max_retries=3)
    calls = []

    async def _always_fail(**_kwargs):
        calls.append(1)
        raise _PaymentRequiredError("Insufficient Balance")

    with pytest.raises(_PaymentRequiredError):
        asyncio.run(service._call_with_retry(_always_fail))

    assert len(calls) == 1


def _build_engine(monkeypatch, docs, llm, max_consecutive="2", cooldown="1800"):
    monkeypatch.setenv("EVENT_CLUSTERING_FAIL_MAX_CONSECUTIVE", max_consecutive)
    monkeypatch.setenv("EVENT_CLUSTERING_FAIL_COOLDOWN_S", cooldown)
    engine = EventClusterEngine()
    engine._llm_service = llm  # 跳过真实 LLMService 初始化
    engine._mongo_manager = _FakeMongo(docs)
    return engine


def _pending_docs(count=10):
    return [
        {"id": f"n{i}", "title": f"标题{i}", "content": "正文"}
        for i in range(count)
    ]


def test_event_cluster_stops_round_after_consecutive_failures(monkeypatch):
    llm = _FakeLLM(None)  # 每次都返回空 → 指纹提取失败
    engine = _build_engine(monkeypatch, _pending_docs(), llm)

    result = asyncio.run(
        engine.process_pending_news(batch_size=10, trace_id="t-1", max_concurrent=1)
    )

    # 只允许发起阈值次 LLM 请求，剩下的在拿 semaphore 之前就被跳过
    assert llm.calls == 2
    assert result.new_events == 0
    assert engine._circuit_open is True
    assert engine._cooldown_until > time.time()


def test_event_cluster_skips_whole_round_during_cooldown(monkeypatch):
    docs = _pending_docs()
    llm = _FakeLLM({"subject": "x", "action": "y", "time_ref": "今日", "keywords": []})
    engine = _build_engine(monkeypatch, docs, llm)
    engine._cooldown_until = time.time() + 600

    result = asyncio.run(engine.process_pending_news(batch_size=10, trace_id="t-2"))

    assert llm.calls == 0
    assert result.total_processed == len(docs)
    assert result.new_events == 0


def test_event_cluster_breaker_can_be_disabled(monkeypatch):
    llm = _FakeLLM(None)
    engine = _build_engine(monkeypatch, _pending_docs(3), llm, max_consecutive="0")

    asyncio.run(engine.process_pending_news(batch_size=3, trace_id="t-3", max_concurrent=1))

    assert llm.calls == 3
    assert engine._circuit_open is False
