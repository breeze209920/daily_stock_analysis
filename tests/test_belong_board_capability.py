# -*- coding: utf-8 -*-
"""get_belong_board 能力测试：WarehouseFetcher（本地申万词典）+ AkshareFetcher（联网兜底）。

全部离线：行业词典走临时文件 + ``DSA_INDUSTRY_HIERARCHY_PATH``；akshare 通过
``sys.modules`` stub 模拟，不触网。
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd

from data_provider.akshare_fetcher import AkshareFetcher
from data_provider.base import DataFetcherManager
from data_provider.warehouse_fetcher import WarehouseFetcher
from src.services.quant import industry_map

_HIERARCHY = {
    "levels": [
        {
            "code": "801080.SI",
            "name": "传媒",
            "children": [
                {
                    "code": "801081.SI",
                    "name": "出版",
                    "members": ["301052", "601999.SH"],
                }
            ],
        },
        {"code": "801780.SI", "name": "银行", "children": []},
    ]
}


class _HierarchyEnvMixin:
    """把行业词典指到临时文件，并清理 industry_map 的 mtime 缓存。"""

    def _activate_hierarchy(self, payload):
        tmpdir = tempfile.TemporaryDirectory()
        self.addCleanup(tmpdir.cleanup)
        path = Path(tmpdir.name) / "industry_hierarchy.json"
        if payload is not None:
            path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        patcher = patch.dict("os.environ", {"DSA_INDUSTRY_HIERARCHY_PATH": str(path)})
        patcher.start()
        self.addCleanup(patcher.stop)
        industry_map.clear_cache()
        self.addCleanup(industry_map.clear_cache)


class WarehouseGetBelongBoardTestCase(_HierarchyEnvMixin, unittest.TestCase):
    def test_hit_returns_sw1_then_sw2_rows(self):
        self._activate_hierarchy(_HIERARCHY)
        df = WarehouseFetcher().get_belong_board("301052")
        self.assertIsNotNone(df)
        self.assertEqual(list(df.columns), ["板块名称", "板块类型"])
        # 申万一级在前：manager 消费方 boards[0] 取到主行业
        self.assertEqual(df.iloc[0]["板块名称"], "传媒")
        self.assertEqual(df.iloc[0]["板块类型"], "申万一级行业")
        self.assertEqual(df.iloc[1]["板块名称"], "出版")
        self.assertEqual(df.iloc[1]["板块类型"], "申万二级行业")

    def test_hit_normalizes_prefixed_code(self):
        self._activate_hierarchy(_HIERARCHY)
        df = WarehouseFetcher().get_belong_board("SH601999")
        self.assertIsNotNone(df)
        self.assertEqual(df.iloc[0]["板块名称"], "传媒")

    def test_miss_returns_none_for_unlisted_code(self):
        self._activate_hierarchy(_HIERARCHY)
        self.assertIsNone(WarehouseFetcher().get_belong_board("000001"))

    def test_missing_file_returns_none(self):
        # 词典缺失 → fail-open 让位给联网源，而不是抛错
        self._activate_hierarchy(None)
        self.assertIsNone(WarehouseFetcher().get_belong_board("301052"))


class ManagerBelongBoardWithWarehouseTestCase(_HierarchyEnvMixin, unittest.TestCase):
    def test_manager_probes_warehouse_capability(self):
        self._activate_hierarchy(_HIERARCHY)
        manager = DataFetcherManager(fetchers=[WarehouseFetcher()])
        boards = manager.get_belong_boards("301052")
        # manager 归一化契约：[{name, ...}]，第一行为申万一级
        self.assertEqual(boards[0]["name"], "传媒")
        self.assertEqual(boards[1]["name"], "出版")
        self.assertEqual(boards[0]["type"], "申万一级行业")

    def test_manager_falls_back_when_warehouse_misses(self):
        self._activate_hierarchy(_HIERARCHY)

        class _OnlineStub:
            name = "OnlineStub"
            priority = 1

            def get_belong_board(self, _stock_code: str):
                return pd.DataFrame([{"板块名称": "游戏", "板块类型": "东财行业"}])

        manager = DataFetcherManager(fetchers=[WarehouseFetcher(), _OnlineStub()])
        boards = manager.get_belong_boards("000001")
        # 本地词典未收录 → Warehouse 让位，落到联网兜底
        self.assertEqual([b["name"] for b in boards], ["游戏"])


class AkshareGetBelongBoardTestCase(unittest.TestCase):
    def _patch_akshare(self, fake_df):
        stub = SimpleNamespace(stock_individual_info_em=lambda symbol, timeout=None: fake_df)
        return patch.dict(sys.modules, {"akshare": stub})

    def test_hit_extracts_industry_row(self):
        fake = pd.DataFrame(
            {"item": ["总股本", "行业", "上市时间"], "value": ["1.2亿", "传媒", "20210901"]}
        )
        with self._patch_akshare(fake):
            df = AkshareFetcher().get_belong_board("301052")
        self.assertIsNotNone(df)
        self.assertEqual(list(df.columns), ["板块名称", "板块类型"])
        self.assertEqual(df.iloc[0]["板块名称"], "传媒")
        self.assertEqual(df.iloc[0]["板块类型"], "东财行业")

    def test_missing_industry_field_returns_none(self):
        fake = pd.DataFrame({"item": ["总股本"], "value": ["1.2亿"]})
        with self._patch_akshare(fake):
            self.assertIsNone(AkshareFetcher().get_belong_board("301052"))

    def test_exception_returns_none(self):
        def _boom(symbol, timeout=None):
            raise RuntimeError("RemoteDisconnected")

        stub = SimpleNamespace(stock_individual_info_em=_boom)
        with patch.dict(sys.modules, {"akshare": stub}):
            self.assertIsNone(AkshareFetcher().get_belong_board("301052"))

    def test_passes_explicit_timeout_to_akshare(self):
        """akshare 默认无超时（连接挂起会占用线程池 worker），必须显式传 timeout。"""
        captured = {}

        def _capture(symbol, timeout=None):
            captured["timeout"] = timeout
            return pd.DataFrame({"item": ["行业"], "value": ["传媒"]})

        stub = SimpleNamespace(stock_individual_info_em=_capture)
        with patch.dict(sys.modules, {"akshare": stub}):
            AkshareFetcher().get_belong_board("301052")
        self.assertIsNotNone(captured.get("timeout"))
        self.assertLessEqual(captured["timeout"], 8.0)

    def test_non_digit_code_returns_none(self):
        self.assertIsNone(AkshareFetcher().get_belong_board("AAPL"))


if __name__ == "__main__":
    unittest.main()
