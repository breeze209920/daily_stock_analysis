# -*- coding: utf-8 -*-
"""热点新闻源审计回归测试（2026-12-15）。

锁定两项修复：
1. 财联社 CLSSource 改用 v1/roll/get_roll_list + md5(sha1(sorted query)) 签名，
   并对 errno 业务错误显式抛错（raise_for_status 不拦截 errno）。
2. 工信部 MIITSource（search-api/moreNews 持续 404）已从产线源列表移除。
"""

import asyncio
import hashlib
import os
import sys
import urllib.parse

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))


from src.nodes.data_sync.collectors.news.hot_news import CLSSource, _cls_sign


def test_cls_sign_algorithm():
    """签名须为 md5(sha1(按 key 排序的 k=v&k=v 查询串))。"""
    params = {"app": "CailianpressWeb", "os": "web", "sv": "8.7.9", "rn": 30}
    query = urllib.parse.urlencode(sorted((str(k), str(v)) for k, v in params.items()))
    expected = hashlib.md5(hashlib.sha1(query.encode()).hexdigest().encode()).hexdigest()
    assert _cls_sign(params) == expected


def test_cls_sign_is_order_independent():
    """参数顺序不影响签名（内部按 key 排序）。"""
    a = {"app": "CailianpressWeb", "sv": "8.7.9", "os": "web"}
    b = {"os": "web", "app": "CailianpressWeb", "sv": "8.7.9"}
    assert _cls_sign(a) == _cls_sign(b)


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


class _FakeClient:
    def __init__(self, payload, capture=None):
        self._payload = payload
        self._capture = capture

    async def get(self, url, params=None, headers=None):
        if self._capture is not None:
            self._capture.update(url=url, params=params, headers=headers)
        return _FakeResponse(self._payload)

    async def aclose(self):
        return None


def _run(coro):
    return asyncio.run(coro)


def test_cls_fetch_parses_roll_data():
    """正常响应解析为统一新闻结构。"""
    payload = {
        "errno": 0,
        "data": {
            "roll_data": [
                {"id": 123, "title": "标题A", "brief": "摘要A", "ctime": 1700000000, "is_ad": 0},
                {"id": 456, "title": "广告", "brief": "广告", "ctime": 1, "is_ad": 1},
            ]
        },
    }
    src = CLSSource()
    src.client = _FakeClient(payload)
    items = _run(src.fetch())
    assert len(items) == 1
    assert items[0]["title"] == "标题A"
    assert items[0]["url"] == "https://www.cls.cn/detail/123"
    assert items[0]["extra"]["time"] == 1700000000 * 1000


def test_cls_fetch_uses_new_endpoint_and_sign():
    """请求须发往新接口且携带 sign 与 Referer。"""
    capture = {}
    src = CLSSource()
    src.client = _FakeClient({"errno": 0, "data": {"roll_data": []}}, capture=capture)
    _run(src.fetch())
    assert capture["url"] == "https://www.cls.cn/v1/roll/get_roll_list"
    assert "sign" in capture["params"]
    assert capture["headers"]["Referer"] == "https://www.cls.cn/telegraph"


def test_cls_fetch_raises_on_business_errno():
    """errno 非 0（如签名错误 10012）须返回空列表而非异常数据。"""
    src = CLSSource()
    src.client = _FakeClient({"errno": 10012, "msg": "签名错误"})
    assert _run(src.fetch()) == []


def test_miit_source_not_registered_in_production_fetch_all():
    """工信部失效源不得注册进产线 fetch_all_news。"""
    import inspect

    import src.services.hot_news_collector as mod

    src_code = inspect.getsource(mod.fetch_all_news)
    assert "MIITSource()" not in src_code
    assert not hasattr(mod, "MIITSource")
