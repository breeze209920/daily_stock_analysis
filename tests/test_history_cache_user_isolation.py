# -*- coding: utf-8 -*-
"""回归测试：历史记录分段缓存必须按平台用户隔离。

背景：平台用户按独立库分库，各库 AnalysisHistory 主键独立自增，
不同用户的 id=1 是不同报告。若进程级缓存的 key 只有 record_id，
用户 A 打开 /history/1/diagnostics 写入的摘要会被用户 B 命中，
造成跨用户数据泄露。本测试锁定"缓存 key 含用户维度"这一契约。
"""
import importlib
from unittest.mock import patch

import pytest

from src.stock_platform.user_context import bind_user_data_scope

history_module = importlib.import_module("api.v1.endpoints.history")


@pytest.fixture(autouse=True)
def _clear_history_caches():
    history_module._clear_history_section_cache()
    yield
    history_module._clear_history_section_cache()


def _captured_cache_keys():
    """捕获诊断/资讯/个股栏三个端点实际使用的缓存 key。"""
    keys = {"diagnostics": [], "news": [], "stocks": []}

    class SpyCache:
        def __init__(self, name):
            self.name = name

        def get(self, key):
            keys[self.name].append(("get", key))
            return None

        def set(self, key, value):
            keys[self.name].append(("set", key))

        def clear(self):
            pass

        def delete(self, key):
            pass

    class SpySingleFlight:
        def __init__(self):
            pass

        def run(self, key, fn):
            keys["stocks"].append(("flight", key))
            return fn()

    originals = (
        history_module._diagnostics_cache,
        history_module._news_cache,
        history_module._empty_news_cache,
        history_module._stocks_cache,
        history_module._stocks_singleflight,
    )
    history_module._diagnostics_cache = SpyCache("diagnostics")
    history_module._news_cache = SpyCache("news")
    history_module._empty_news_cache = SpyCache("news")
    history_module._stocks_cache = SpyCache("stocks")
    history_module._stocks_singleflight = SpySingleFlight()
    try:
        # service 全部打桩返回空，端点会走 404/200，但缓存 key 已被捕获。
        with patch.object(history_module, "HistoryService") as MockService:
            svc = MockService.return_value
            svc.resolve_and_get_diagnostics.return_value = None
            svc.resolve_and_get_news.return_value = []
            svc.get_analysis_history_max_id.return_value = 0
            try:
                history_module.get_history_diagnostics("1", db_manager=object())
            except Exception:  # noqa: BLE001 - 测试故意传无效 db_manager 触发异常，只验证缓存 key 捕获
                pass
            try:
                history_module.get_history_news("1", limit=20, db_manager=object())
            except Exception:  # noqa: BLE001 - 同上：容忍端点抛错，关注点在缓存隔离而非异常类型
                pass
    finally:
        (
            history_module._diagnostics_cache,
            history_module._news_cache,
            history_module._empty_news_cache,
            history_module._stocks_cache,
            history_module._stocks_singleflight,
        ) = originals
    return keys


def _diag_key():
    return _captured_cache_keys()["diagnostics"][0][1]


def _news_key():
    return _captured_cache_keys()["news"][0][1]


def test_diagnostics_cache_key_is_user_scoped():
    k1 = _diag_key()
    with bind_user_data_scope(101):
        k2 = _diag_key()
    with bind_user_data_scope(202):
        k3 = _diag_key()

    assert len({repr(k) for k in (k1, k2, k3)}) == 3, (
        f"不同用户上下文下 record_id=1 的诊断缓存 key 必须不同，实际={[k1, k2, k3]}"
    )


def test_news_cache_key_is_user_scoped():
    k1 = _news_key()
    with bind_user_data_scope(101):
        k2 = _news_key()
    with bind_user_data_scope(202):
        k3 = _news_key()

    assert len({repr(k) for k in (k1, k2, k3)}) == 3, (
        f"不同用户上下文下 record_id=1 的资讯缓存 key 必须不同，实际={[k1, k2, k3]}"
    )
