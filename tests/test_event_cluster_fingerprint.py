# -*- coding: utf-8 -*-
"""EventClusterEngine.extract_fingerprint 的返回形态兜底测试。

线上曾出现 ``Extract fingerprint error: 'list' object has no attribute 'get'``：
LLM 按「数组里放一条事件」返回 ``[{...}]``，代码直接 ``result.get(...)`` 抛
AttributeError，被兜底吞掉后这条新闻静默不参与聚类。这里把三种返回形态固定住。
"""

import asyncio
from typing import Any

from src.nodes.data_sync.collector.event_cluster import EventClusterEngine


class _FakeLLM:
    def __init__(self, payload: Any) -> None:
        self._payload = payload

    async def invoke_and_parse(self, **_kwargs: Any) -> Any:
        return self._payload


def _extract(payload: Any):
    engine = EventClusterEngine()
    engine._llm_service = _FakeLLM(payload)  # 跳过真实 LLMService 初始化
    return asyncio.run(engine.extract_fingerprint("标题", "正文", trace_id="t-1"))


def test_single_object_payload_keeps_working():
    fingerprint, raw = _extract(
        {"subject": "贵州茅台", "action": "发布", "time_ref": "今日", "keywords": ["白酒"]}
    )

    assert fingerprint is not None
    assert fingerprint.subject == "贵州茅台"
    assert fingerprint.keywords == ["白酒"]
    assert raw == {"subject": "贵州茅台", "action": "发布", "time_ref": "今日", "keywords": ["白酒"]}


def test_array_payload_takes_first_object():
    fingerprint, raw = _extract(
        [
            {"subject": "宁德时代", "action": "扩产", "time_ref": "本周", "keywords": ["电池"]},
            {"subject": "另一条", "action": "无关", "time_ref": "本周", "keywords": []},
        ]
    )

    assert fingerprint is not None
    assert fingerprint.subject == "宁德时代"
    assert raw is not None and raw["action"] == "扩产"


def test_array_without_object_is_rejected():
    assert _extract(["not-a-dict", 42]) == (None, None)


def test_scalar_payload_is_rejected_instead_of_raising():
    assert _extract("纯文本响应") == (None, None)
    assert _extract(None) == (None, None)
