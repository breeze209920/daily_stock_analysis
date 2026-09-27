# -*- coding: utf-8 -*-
"""新股识别与提醒服务单测。

覆盖：交易日计数与 first_trading_date / 窗口状态与倒计时 / 交易所名录解析 /
多源校验四态（交易所名录 + 仓库首根 K 线 + baostock）/ 三类提醒阈值与去重 /
review correct 重算与日志 / stats 聚合与建议 / 数据源降级。

数据源一律通过 NewStockService 的注入参数替换为假实现，测试不联网。
"""

from __future__ import annotations

import json
import os
import types
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from src.core.trading_calendar import count_trading_days, nth_trading_day
from src.repositories.new_stock_repo import NewStockRepository
from src.services import new_stock_service as svc
from src.services.new_stock_service import (
    NewStockNotFoundError,
    NewStockService,
    NewStockValidationError,
)
from src.storage import DatabaseManager


def _candidate(code: str, first_bar, bars: int = 5):
    return {"code": code, "first_bar": first_bar, "bars": bars}


def _exchange_loader(listings, state=None):
    """交易所名录假实现：返回固定候选与状态。"""
    return lambda days: (list(listings), dict(state or {}))


def _warehouse_loader(candidates, ok: bool = True):
    """日线仓库假实现：返回固定候选与可用性。"""
    return lambda days: (list(candidates), ok)


def _baostock_loader(payload_map):
    """baostock 假实现：按 code 返回上市日，未命中视为 ok=False。"""

    def _load(code: str):
        return payload_map.get(code, {"ok": False, "ipo_date": None, "name": None})

    return _load


def _index_loader(info=None):
    """本地股票索引假实现。"""
    payload = info or {"ok": True, "exists": True, "name": "索引名"}
    return lambda code: dict(payload)


def _fake_akshare(**payloads):
    """构造假 akshare 模块；未提供的接口属性不存在（等价于接口缺失）。"""
    return types.SimpleNamespace(**payloads)


class NewStockServiceTestCase(unittest.TestCase):
    """NewStockService 业务规则单测。"""

    def setUp(self) -> None:
        DatabaseManager.reset_instance()
        self.db = DatabaseManager(db_url="sqlite:///:memory:")
        self.repo = NewStockRepository(db_manager=self.db)
        self.service = self._make_service()
        # 熔断状态是进程级模块变量，用例之间必须复位
        svc._BAOSTOCK_DISABLED_UNTIL = None

    def tearDown(self) -> None:
        svc._BAOSTOCK_DISABLED_UNTIL = None
        DatabaseManager.reset_instance()

    def _make_service(
        self, *, exchange=None, warehouse=None, baostock=None, index=None
    ) -> NewStockService:
        """构造注入了假数据源的 service（默认各源为空/已降级，绝不联网）。"""
        return NewStockService(
            repo=self.repo,
            exchange_loader=exchange or _exchange_loader([]),
            warehouse_loader=warehouse or _warehouse_loader([]),
            baostock_loader=baostock or _baostock_loader({}),
            index_lookup=index or _index_loader(),
        )

    def _seed_registry(self, code: str = "600001", first: date = date(2026, 1, 5)) -> None:
        self.repo.upsert_registry(
            code,
            {
                "name": "测试一",
                "listing_date": first,
                "first_trading_date": first,
                "regular_start_date": date(2026, 1, 12),
                "window_trading_days": 5,
                "verified": True,
                "conflict": False,
                "review_status": "none",
                "last_computed_at": datetime.now(),
            },
        )

    # ① 交易日计数与首个交易日
    def test_trading_day_counting_and_first_trading_date(self) -> None:
        self.assertEqual(count_trading_days("cn", date(2026, 1, 5), date(2026, 1, 9)), 5)
        self.assertEqual(count_trading_days("cn", date(2026, 1, 5), date(2026, 1, 12)), 6)
        self.assertEqual(count_trading_days("cn", date(2026, 1, 9), date(2026, 1, 5)), 0)
        self.assertEqual(nth_trading_day("cn", date(2026, 1, 5), 1), date(2026, 1, 5))
        self.assertEqual(nth_trading_day("cn", date(2026, 1, 5), 6), date(2026, 1, 12))
        self.assertEqual(nth_trading_day("cn", date(2026, 1, 10), 1), date(2026, 1, 12))

    def test_first_trading_date_skips_non_trading_listing_date(self) -> None:
        # 上市日 2026-01-10 为周六 → 首个交易日顺延至 2026-01-12（周一）
        schedule = self.service._compute_schedule("301686", date(2026, 1, 10), date(2026, 1, 12))
        self.assertEqual(schedule["first_trading_date"], date(2026, 1, 12))
        self.assertEqual(schedule["regular_start_date"], date(2026, 1, 19))

    def test_first_trading_date_uses_listing_date_when_trading_day(self) -> None:
        schedule = self.service._compute_schedule("301686", date(2026, 1, 5), date(2026, 1, 7))
        self.assertEqual(schedule["first_trading_date"], date(2026, 1, 5))
        self.assertEqual(schedule["regular_start_date"], date(2026, 1, 12))
        self.assertEqual(schedule["trading_days_elapsed"], 3)
        self.assertEqual(schedule["remaining_window_days"], 2)
        self.assertEqual(schedule["state"], "in_window")

    # ② in_window / regular 与倒计时
    def test_window_state_and_countdown(self) -> None:
        self._seed_registry("301686", date(2026, 1, 5))  # 创业板：前 5 个交易日不设涨跌幅
        with patch.object(svc, "get_effective_trading_date", return_value=date(2026, 1, 9)):
            item = self.service.get_item("301686")
        self.assertEqual(item["state"], "in_window")
        self.assertEqual(item["tradingDaysElapsed"], 5)
        self.assertEqual(item["remainingWindowDays"], 0)
        self.assertEqual(item["board"], "gem")
        self.assertEqual(item["boardLabel"], "创业板")
        self.assertEqual(item["noLimitTradingDays"], 5)
        self.assertEqual(item["afterLimitPct"], 20)
        self.assertEqual(item["stateLabel"], "创业板 · 无涨跌幅 第 5/5 日")

        with patch.object(svc, "get_effective_trading_date", return_value=date(2026, 1, 12)):
            item = self.service.get_item("301686")
        self.assertEqual(item["state"], "regular")
        self.assertEqual(item["tradingDaysElapsed"], 6)
        self.assertEqual(item["remainingWindowDays"], 0)
        self.assertEqual(item["stateLabel"], "常规交易")

    def test_list_items_status_filter(self) -> None:
        self._seed_registry("301686", date(2026, 1, 5))
        self.repo.upsert_registry(
            "600002",
            {
                "name": "测试二",
                "first_trading_date": date(2025, 1, 5),
                "conflict": True,
                "verified": False,
                "review_status": "pending",
                "last_computed_at": datetime.now(),
            },
        )
        with patch.object(svc, "get_effective_trading_date", return_value=date(2026, 1, 6)):
            window_data = self.service.list_items(status="in_window")
            review_data = self.service.list_items(status="review")
        self.assertEqual([item["code"] for item in window_data["items"]], ["301686"])
        self.assertEqual(window_data["windowTradingDays"], 5)
        self.assertEqual([item["code"] for item in review_data["items"]], ["600002"])

    # ③ 多源校验四态（仓库首根 K 线 + baostock，交易所名录缺省）
    def test_multi_source_verification_states(self) -> None:
        cases = [
            ("600001", date(2026, 1, 5), {"ok": True, "ipo_date": date(2026, 1, 5), "name": "一致"}),
            ("600002", date(2026, 1, 5), {"ok": True, "ipo_date": date(2026, 1, 8), "name": "冲突"}),
            ("600003", date(2026, 1, 5), {"ok": False, "ipo_date": None, "name": None}),
        ]
        baostock_map = {code: payload for code, _bar, payload in cases}
        candidates = [_candidate(code, bar) for code, bar, _payload in cases]
        service = self._make_service(
            warehouse=_warehouse_loader(candidates),
            baostock=_baostock_loader(baostock_map),
        )
        with patch.object(svc, "get_effective_trading_date", return_value=date(2026, 1, 7)):
            result = service.refresh()

        self.assertEqual(result["scanned"], 3)
        self.assertEqual(result["upserted"], 3)
        self.assertEqual(result["verified"], 1)
        self.assertEqual(result["conflicts"], 1)

        consistent = self.repo.get_by_code("600001")
        self.assertTrue(consistent.verified)
        self.assertEqual(consistent.verified_by, "multi_source")  # ②仓库 + baostock 一致
        self.assertFalse(consistent.conflict)

        conflict_row = self.repo.get_by_code("600002")
        self.assertTrue(conflict_row.conflict)
        self.assertFalse(conflict_row.verified)
        self.assertIsNone(conflict_row.verified_by)
        self.assertEqual(conflict_row.review_status, "pending")
        self.assertIn("baostock 上市日", conflict_row.conflict_detail)

        single_row = self.repo.get_by_code("600003")
        self.assertFalse(single_row.verified)
        self.assertIsNone(single_row.verified_by)
        self.assertFalse(single_row.conflict)

    # ③b 交易所名录作为发现源与权威上市日
    def test_refresh_exchange_listing_plus_warehouse_is_verified(self) -> None:
        service = self._make_service(
            exchange=_exchange_loader(
                [
                    {
                        "code": "600101",
                        "name": "交易所名",
                        "listing_date": date(2026, 1, 5),
                        "market": "sh",
                    }
                ]
            ),
            warehouse=_warehouse_loader([_candidate("600101", date(2026, 1, 5))]),
        )
        with patch.object(svc, "get_effective_trading_date", return_value=date(2026, 1, 7)):
            result = service.refresh()

        self.assertEqual(result["scanned"], 1)
        self.assertEqual(result["verified"], 1)
        self.assertEqual(result["conflicts"], 0)
        row = self.repo.get_by_code("600101")
        self.assertTrue(row.verified)
        self.assertEqual(row.verified_by, "multi_source")  # ②交易所名录 + 仓库一致
        self.assertEqual(row.listing_date, date(2026, 1, 5))
        self.assertEqual(row.name, "交易所名")  # 名称优先取交易所名录
        self.assertIsNone(row.ipo_date)
        sources = {item["key"]: item for item in json.loads(row.sources_json)}
        self.assertEqual(
            [item["key"] for item in json.loads(row.sources_json)][0], "exchange_listing"
        )
        self.assertEqual(sources["exchange_listing"]["value"], "2026-01-05")
        self.assertTrue(sources["exchange_listing"]["ok"])
        self.assertTrue(sources["warehouse_first_bar"]["ok"])
        self.assertFalse(sources["baostock_ipo"]["ok"])
        self.assertTrue(sources["stock_index"]["ok"])

    def test_refresh_exchange_conflicts_with_warehouse(self) -> None:
        service = self._make_service(
            exchange=_exchange_loader(
                [
                    {
                        "code": "600102",
                        "name": "交易所名",
                        "listing_date": date(2026, 1, 5),
                        "market": "sh",
                    }
                ]
            ),
            warehouse=_warehouse_loader([_candidate("600102", date(2026, 1, 8))]),
        )
        with patch.object(svc, "get_effective_trading_date", return_value=date(2026, 1, 12)):
            result = service.refresh()

        self.assertEqual(result["conflicts"], 1)
        row = self.repo.get_by_code("600102")
        self.assertTrue(row.conflict)
        self.assertFalse(row.verified)
        self.assertIsNone(row.verified_by)  # ③分歧 → 冲突 + 待复核，verifiedBy 置空
        self.assertEqual(row.review_status, "pending")
        self.assertIn("交易所名录", row.conflict_detail)
        self.assertIn("日线仓库首日", row.conflict_detail)

    def test_refresh_exchange_only_verified_by_exchange(self) -> None:
        service = self._make_service(
            exchange=_exchange_loader(
                [
                    {
                        "code": "000103",
                        "name": "深市新股",
                        "listing_date": date(2026, 1, 5),
                        "market": "sz",
                    }
                ]
            )
        )
        with patch.object(svc, "get_effective_trading_date", return_value=date(2026, 1, 7)):
            result = service.refresh()

        self.assertEqual(result["scanned"], 1)
        self.assertEqual(result["upserted"], 1)
        self.assertEqual(result["verified"], 1)
        self.assertEqual(result["conflicts"], 0)
        row = self.repo.get_by_code("000103")
        # ①交易所名录是权威源：单独命中即视为已验证
        self.assertTrue(row.verified)
        self.assertEqual(row.verified_by, "exchange")
        self.assertFalse(row.conflict)
        self.assertEqual(row.listing_date, date(2026, 1, 5))
        self.assertEqual(row.name, "深市新股")
        self.assertEqual(service.get_item("000103")["verifiedBy"], "exchange")

    def test_refresh_merges_exchange_and_warehouse_by_code(self) -> None:
        service = self._make_service(
            exchange=_exchange_loader(
                [
                    {
                        "code": "600104",
                        "name": "交易所名",
                        "listing_date": date(2026, 1, 5),
                        "market": "sh",
                    }
                ]
            ),
            warehouse=_warehouse_loader([_candidate("600104", date(2026, 1, 5))]),
        )
        with patch.object(svc, "get_effective_trading_date", return_value=date(2026, 1, 7)):
            result = service.refresh()
        self.assertEqual(result["scanned"], 1)  # 同一 code 只计一次

    # ④ 缺少交易所名录时，单一非权威源仍判未验证
    def test_warehouse_only_single_source_stays_unverified(self) -> None:
        service = self._make_service(
            warehouse=_warehouse_loader([_candidate("600201", date(2026, 1, 5))])
        )
        with patch.object(svc, "get_effective_trading_date", return_value=date(2026, 1, 7)):
            result = service.refresh()
        self.assertEqual(result["upserted"], 1)
        self.assertEqual(result["verified"], 0)
        row = self.repo.get_by_code("600201")
        self.assertFalse(row.verified)
        self.assertIsNone(row.verified_by)
        self.assertFalse(row.conflict)

    # ⑤ 交易所名录已给出上市日 → 每票 baostock 调用次数为 0
    def test_baostock_not_called_when_exchange_listing_date_present(self) -> None:
        calls = []

        def _counting_baostock(code: str):
            calls.append(code)
            return {"ok": True, "ipo_date": date(2026, 1, 5), "name": "不应被调用"}

        service = self._make_service(
            exchange=_exchange_loader(
                [
                    {
                        "code": "600301",
                        "name": "沪市新股",
                        "listing_date": date(2026, 1, 5),
                        "market": "sh",
                    }
                ]
            ),
            warehouse=_warehouse_loader([_candidate("600301", date(2026, 1, 5))]),
            baostock=_counting_baostock,
        )
        with patch.object(svc, "get_effective_trading_date", return_value=date(2026, 1, 7)):
            service.refresh()
        self.assertEqual(calls, [])
        self.assertEqual(self.repo.get_by_code("600301").verified_by, "multi_source")

    def test_baostock_forced_by_env_even_when_exchange_listing_date_present(self) -> None:
        calls = []

        def _counting_baostock(code: str):
            calls.append(code)
            return {"ok": False, "ipo_date": None, "name": None}

        service = self._make_service(
            exchange=_exchange_loader(
                [
                    {
                        "code": "600302",
                        "name": "沪市新股",
                        "listing_date": date(2026, 1, 5),
                        "market": "sh",
                    }
                ]
            ),
            baostock=_counting_baostock,
        )
        with patch.dict(os.environ, {"DSA_NEW_STOCK_BAOSTOCK": "1"}):
            with patch.object(svc, "get_effective_trading_date", return_value=date(2026, 1, 7)):
                service.refresh()
        self.assertEqual(calls, ["600302"])

    # ⑥ 熔断：首次登录失败后，同进程内第二次 refresh 不再发起 baostock 调用
    def test_baostock_circuit_breaker_skips_subsequent_calls(self) -> None:
        calls = []

        def _failing_query(code: str):
            calls.append(code)
            return {
                "ok": False,
                "ipo_date": None,
                "name": None,
                "failure": "登录失败: 10001011 黑名单用户",
            }

        # 注入默认的真实 loader（_fetch_baostock_ipo 内部负责熔断判定），
        # 再用假实现替换真正的网络查询入口 _query_baostock_ipo。
        service = self._make_service(
            warehouse=_warehouse_loader([_candidate("600401", date(2026, 1, 5))]),
            baostock=svc._fetch_baostock_ipo,
        )
        with patch.object(svc, "_query_baostock_ipo", side_effect=_failing_query):
            with patch.object(svc, "get_effective_trading_date", return_value=date(2026, 1, 7)):
                service.refresh()
                service.refresh()
        self.assertEqual(calls, ["600401"])
        self.assertTrue(svc._baostock_circuit_open())

    def test_baostock_cooldown_seconds_env_override(self) -> None:
        self.assertEqual(svc._baostock_cooldown_seconds(), 21600.0)
        with patch.dict(os.environ, {"DSA_NEW_STOCK_BAOSTOCK_COOLDOWN_SECONDS": "42"}):
            self.assertEqual(svc._baostock_cooldown_seconds(), 42.0)
        with patch.dict(os.environ, {"DSA_NEW_STOCK_BAOSTOCK_COOLDOWN_SECONDS": "bad"}):
            self.assertEqual(svc._baostock_cooldown_seconds(), 21600.0)

    def test_zero_date_source_candidate_is_not_persisted(self) -> None:
        service = self._make_service(
            warehouse=_warehouse_loader([_candidate("600004", None)]),
            index=_index_loader({"ok": False, "exists": False, "name": None}),
        )
        result = service.refresh()
        self.assertEqual(result["scanned"], 1)
        self.assertEqual(result["upserted"], 0)
        self.assertIsNone(self.repo.get_by_code("600004"))

    def test_all_sources_unavailable_degrades_without_exception(self) -> None:
        service = self._make_service(
            exchange=_exchange_loader([], {"akshare": {"ok": False, "rows": 0}}),
            warehouse=_warehouse_loader([], ok=False),
            index=_index_loader({"ok": False, "exists": False, "name": None}),
        )
        result = service.refresh()
        self.assertEqual(result["scanned"], 0)
        self.assertEqual(result["upserted"], 0)
        self.assertIn("tradingDate", result)

    def test_warehouse_missing_path_returns_empty(self) -> None:
        with patch.object(
            svc, "_warehouse_path", return_value=Path("Z:/no/such/warehouse.duckdb")
        ):
            candidates, ok = svc._load_warehouse_first_bars(90)
        self.assertEqual(candidates, [])
        self.assertFalse(ok)

    # ④ 提醒阈值与去重
    def test_notice_thresholds_and_dedup(self) -> None:
        self._seed_registry("301686", date(2026, 1, 5))  # 创业板 5 日窗口

        t_minus_1 = self.service.detect_today_notices(date(2026, 1, 8))
        self.assertEqual([n["noticeType"] for n in t_minus_1["notices"]], ["window_t_minus_1"])
        self.assertEqual(t_minus_1["notices"][0]["severity"], "warning")
        self.assertIn("明天是 5 天无涨跌幅期最后一日", t_minus_1["notices"][0]["message"])

        last_day = self.service.detect_today_notices(date(2026, 1, 9))
        self.assertEqual([n["noticeType"] for n in last_day["notices"]], ["window_last_day"])
        self.assertIn("今天是 5 天无涨跌幅期最后一日", last_day["notices"][0]["message"])

        promoted = self.service.detect_today_notices(date(2026, 1, 12))
        self.assertEqual([n["noticeType"] for n in promoted["notices"]], ["promoted"])
        self.assertEqual(promoted["notices"][0]["severity"], "info")
        self.assertIn("已进入首个常规交易日", promoted["notices"][0]["message"])
        self.assertIn("±20%", promoted["notices"][0]["message"])

        again = self.service.detect_today_notices(date(2026, 1, 9))
        self.assertEqual(len(again["notices"]), 1)
        self.assertEqual(len(self.repo.list_notices(date(2026, 1, 9))), 1)
        self.assertEqual(again["notices"][0]["key"], "301686:window_last_day:2026-01-09")

    # ⑤ review correct 重算与日志
    def test_review_correct_recomputes_and_logs(self) -> None:
        self._seed_registry()
        item = self.service.review("600001", "correct", listing_date="2026-01-06", note="以交易所公告为准")
        self.assertEqual(item["listingDate"], "2026-01-06")
        self.assertEqual(item["firstTradingDate"], "2026-01-06")
        # 600001 属主板：无无涨跌幅期 → 第 2 个交易日即转常规
        self.assertEqual(item["regularStartDate"], "2026-01-07")
        self.assertEqual(item["board"], "main")
        self.assertEqual(item["noLimitTradingDays"], 0)
        self.assertEqual(item["afterLimitPct"], 10)
        self.assertEqual(item["reviewStatus"], "confirmed")
        self.assertEqual(item["reviewNote"], "以交易所公告为准")
        self.assertEqual(self.repo.get_by_code("600001").listing_date, date(2026, 1, 6))
        self.assertEqual(self.repo.count_corrections(), 1)

    def test_review_invalid_inputs(self) -> None:
        with self.assertRaises(NewStockNotFoundError):
            self.service.review("999999", "confirm")
        self._seed_registry()
        with self.assertRaises(NewStockValidationError):
            self.service.review("600001", "bogus")
        with self.assertRaises(NewStockValidationError):
            self.service.review("600001", "correct", listing_date="2026/01/06")

    # ⑥ stats 聚合与建议
    def test_stats_aggregation_and_suggestions(self) -> None:
        self.repo.upsert_registry("600001", {"verified": True, "conflict": False, "review_status": "confirmed", "last_computed_at": datetime.now()})
        self.repo.upsert_registry("600002", {"verified": False, "conflict": True, "review_status": "pending", "last_computed_at": datetime.now()})
        self.repo.upsert_registry("600003", {"verified": False, "conflict": False, "review_status": "none", "last_computed_at": datetime.now()})
        self.repo.add_review_log({
            "code": "600001",
            "decision": "correct",
            "previous_listing_date": date(2026, 1, 5),
            "new_listing_date": date(2026, 1, 6),
            "note": "修正",
            "created_at": datetime.now(),
        })

        stats = self.service.stats()
        self.assertEqual(stats["total"], 3)
        self.assertEqual(stats["verified"], 1)
        self.assertEqual(stats["conflicts"], 1)
        self.assertEqual(stats["unverified"], 1)
        self.assertEqual(stats["reviewed"], 1)
        self.assertEqual(stats["corrected"], 1)
        self.assertEqual(stats["accuracyPct"], 33.3)
        self.assertEqual(stats["windowDays"], 5)
        self.assertTrue(any("多源冲突" in s for s in stats["suggestions"]))
        self.assertTrue(any("已人工纠正 1 只" in s for s in stats["suggestions"]))

    def test_stats_healthy_suggestion(self) -> None:
        self.repo.upsert_registry("600001", {"verified": True, "conflict": False, "review_status": "none", "last_computed_at": datetime.now()})
        stats = self.service.stats()
        self.assertEqual(stats["accuracyPct"], 100.0)
        self.assertEqual(stats["suggestions"], ["各源一致，识别状态健康"])

    # ⑦ 仓库未覆盖近期上市个股 → 建议扩大仓库股票池更新范围
    def test_stats_suggestion_when_warehouse_not_covering(self) -> None:
        self.repo.upsert_registry(
            "600501",
            {
                "verified": True,
                "verified_by": "exchange",
                "conflict": False,
                "review_status": "none",
                "last_computed_at": datetime.now(),
            },
        )
        for code in ("600502", "600503", "600504"):
            self.repo.upsert_registry(
                code,
                {
                    "verified": False,
                    "conflict": False,
                    "review_status": "none",
                    "first_bar_date": None,  # 本地日线仓库没有这些新股的行情
                    "last_computed_at": datetime.now(),
                },
            )
        stats = self.service.stats()
        self.assertEqual(stats["unverified"], 3)
        joined = " | ".join(stats["suggestions"])
        self.assertIn("本地日线仓库未覆盖近期上市个股，建议扩大仓库股票池更新范围", joined)
        self.assertNotIn("baostock", joined)

    def test_window_env_override(self) -> None:
        # DSA_NEW_STOCK_WINDOW_DAYS 只影响列表响应的「最大窗口」字段，不改变板块无涨跌幅规则
        with patch.dict(os.environ, {"DSA_NEW_STOCK_WINDOW_DAYS": "3"}):
            service = NewStockService(repo=self.repo)
            self.assertEqual(service._window(), 3)
            schedule = service._compute_schedule("301686", date(2026, 1, 5), date(2026, 1, 7))
        self.assertEqual(schedule["state"], "in_window")  # 创业板 5 日窗口，第 3 个交易日仍在期内
        self.assertEqual(schedule["regular_start_date"], date(2026, 1, 12))

    # ⑧ baostock 代码前缀与北交所跳过
    def test_to_baostock_code_prefix_and_bse_skip(self) -> None:
        self.assertEqual(svc._to_baostock_code("600519"), "sh.600519")
        self.assertEqual(svc._to_baostock_code("300750"), "sz.300750")
        self.assertEqual(svc._to_baostock_code("000001"), "sz.000001")
        # baostock 不覆盖北交所（4/8/9 开头）→ 返回 None 表示跳过
        self.assertIsNone(svc._to_baostock_code("920201"))
        self.assertIsNone(svc._to_baostock_code("430001"))
        self.assertIsNone(svc._to_baostock_code("832566"))

    def test_query_baostock_ipo_skips_bse_without_failure(self) -> None:
        # 「该源不覆盖」而非基础设施故障：空结果且不写 failure（不得触发熔断）
        result = svc._query_baostock_ipo("920201")
        self.assertEqual(result, {"ok": False, "ipo_date": None, "name": None})
        self.assertNotIn("failure", result)

    def test_bse_new_stock_keeps_exchange_verification(self) -> None:
        # 北交所新股在交易所名录命中（权威源），并强制走一次 baostock：
        # baostock 跳过不应把它变成 conflict，verified/verifiedBy 语义保持不变。
        service = self._make_service(
            exchange=_exchange_loader(
                [
                    {
                        "code": "920201",
                        "name": "N百瑞吉",
                        "listing_date": date(2026, 9, 10),
                        "market": "bj",
                    }
                ]
            ),
            baostock=svc._fetch_baostock_ipo,
        )
        with patch.dict(os.environ, {"DSA_NEW_STOCK_BAOSTOCK": "1"}):
            with patch.object(svc, "get_effective_trading_date", return_value=date(2026, 9, 11)):
                result = service.refresh()

        self.assertEqual(result["conflicts"], 0)
        self.assertEqual(result["verified"], 1)
        row = self.repo.get_by_code("920201")
        self.assertTrue(row.verified)
        self.assertEqual(row.verified_by, "exchange")  # 单一权威源
        self.assertFalse(row.conflict)
        self.assertFalse(svc._baostock_circuit_open())  # 跳过不熔断
        sources = {item["key"]: item for item in json.loads(row.sources_json)}
        self.assertFalse(sources["baostock_ipo"]["ok"])

    # ⑨ 板块感知：交易规则识别（主板/创业板/科创板/北交所）
    def test_resolve_board_prefixes_and_rules(self) -> None:
        cases = {
            "601091": "main",
            "600519": "main",
            "000001": "main",
            "002594": "main",
            "003816": "main",
            "300750": "gem",
            "301686": "gem",
            "688801": "star",
            "689009": "star",
            "920201": "bse",
            "430047": "bse",
            "832566": "bse",
            "871981": "bse",
            "777777": "main",  # 未识别前缀按主板处理
        }
        for code, expected in cases.items():
            self.assertEqual(svc._resolve_board(code), expected, code)

        self.assertEqual(svc.BOARD_RULES["main"]["no_limit_trading_days"], 0)
        self.assertEqual(svc.BOARD_RULES["gem"]["no_limit_trading_days"], 5)
        self.assertEqual(svc.BOARD_RULES["star"]["no_limit_trading_days"], 5)
        self.assertEqual(svc.BOARD_RULES["bse"]["no_limit_trading_days"], 1)
        self.assertEqual(svc.BOARD_RULES["main"]["after_limit_pct"], 10)
        self.assertEqual(svc.BOARD_RULES["gem"]["after_limit_pct"], 20)
        self.assertEqual(svc.BOARD_RULES["star"]["after_limit_pct"], 20)
        self.assertEqual(svc.BOARD_RULES["bse"]["after_limit_pct"], 30)

    def test_main_board_first_day_and_promotion(self) -> None:
        self._seed_registry("601091", date(2026, 1, 5))
        with patch.object(svc, "get_effective_trading_date", return_value=date(2026, 1, 5)):
            day1 = self.service.get_item("601091")
        self.assertEqual(day1["board"], "main")
        self.assertEqual(day1["boardLabel"], "主板")
        self.assertEqual(day1["noLimitTradingDays"], 0)
        self.assertEqual(day1["afterLimitPct"], 10)
        self.assertEqual(day1["state"], "in_window")
        self.assertIn("首日", day1["stateLabel"])
        self.assertEqual(day1["remainingWindowDays"], 0)

        # 主板窗口只有首日 → 首日仍产出 window_last_day
        day1_notices = self.service.detect_today_notices(date(2026, 1, 5))
        self.assertEqual([n["noticeType"] for n in day1_notices["notices"]], ["window_last_day"])
        self.assertIn("±44%", day1_notices["notices"][0]["message"])
        self.assertIn("36%", day1_notices["notices"][0]["message"])
        self.assertIn("±10%", day1_notices["notices"][0]["message"])

        with patch.object(svc, "get_effective_trading_date", return_value=date(2026, 1, 6)):
            day2 = self.service.get_item("601091")
        self.assertEqual(day2["state"], "regular")
        self.assertEqual(day2["stateLabel"], "常规交易")
        self.assertEqual(day2["remainingWindowDays"], 0)

        day2_notices = self.service.detect_today_notices(date(2026, 1, 6))
        types = [n["noticeType"] for n in day2_notices["notices"]]
        self.assertEqual(types, ["promoted"])
        # 主板/北交所窗口只有 1 天，第 2 日不得产出 window_last_day / window_t_minus_1
        self.assertNotIn("window_last_day", types)
        self.assertNotIn("window_t_minus_1", types)

    def test_gem_board_window_and_notices(self) -> None:
        self._seed_registry("301686", date(2026, 1, 5))
        with patch.object(svc, "get_effective_trading_date", return_value=date(2026, 1, 7)):
            day3 = self.service.get_item("301686")
        self.assertEqual(day3["board"], "gem")
        self.assertEqual(day3["boardLabel"], "创业板")
        self.assertEqual(day3["noLimitTradingDays"], 5)
        self.assertEqual(day3["afterLimitPct"], 20)
        self.assertEqual(day3["state"], "in_window")
        self.assertEqual(day3["stateLabel"], "创业板 · 无涨跌幅 第 3/5 日")
        self.assertEqual(day3["remainingWindowDays"], 2)

        t_minus_1 = self.service.detect_today_notices(date(2026, 1, 8))
        self.assertEqual([n["noticeType"] for n in t_minus_1["notices"]], ["window_t_minus_1"])
        self.assertIn("±20%", t_minus_1["notices"][0]["message"])

        last_day = self.service.detect_today_notices(date(2026, 1, 9))
        self.assertEqual([n["noticeType"] for n in last_day["notices"]], ["window_last_day"])
        self.assertIn("5 天无涨跌幅期最后一日", last_day["notices"][0]["message"])

        promoted = self.service.detect_today_notices(date(2026, 1, 12))
        self.assertEqual([n["noticeType"] for n in promoted["notices"]], ["promoted"])
        self.assertIn("±20%", promoted["notices"][0]["message"])

    def test_star_board_shares_gem_window(self) -> None:
        self._seed_registry("688801", date(2026, 1, 5))
        with patch.object(svc, "get_effective_trading_date", return_value=date(2026, 1, 9)):
            item = self.service.get_item("688801")
        self.assertEqual(item["board"], "star")
        self.assertEqual(item["boardLabel"], "科创板")
        self.assertEqual(item["noLimitTradingDays"], 5)
        self.assertEqual(item["afterLimitPct"], 20)
        self.assertEqual(item["state"], "in_window")
        self.assertEqual(item["stateLabel"], "科创板 · 无涨跌幅 第 5/5 日")
        self.assertEqual(item["remainingWindowDays"], 0)
        last_day = self.service.detect_today_notices(date(2026, 1, 9))
        self.assertEqual([n["noticeType"] for n in last_day["notices"]], ["window_last_day"])

    def test_bse_board_first_day_and_promotion(self) -> None:
        self._seed_registry("920201", date(2026, 1, 5))
        with patch.object(svc, "get_effective_trading_date", return_value=date(2026, 1, 5)):
            day1 = self.service.get_item("920201")
        self.assertEqual(day1["board"], "bse")
        self.assertEqual(day1["boardLabel"], "北交所")
        self.assertEqual(day1["noLimitTradingDays"], 1)
        self.assertEqual(day1["afterLimitPct"], 30)
        self.assertEqual(day1["state"], "in_window")
        self.assertIn("首日无涨跌幅", day1["stateLabel"])

        day1_notices = self.service.detect_today_notices(date(2026, 1, 5))
        self.assertEqual([n["noticeType"] for n in day1_notices["notices"]], ["window_last_day"])
        self.assertIn("±30%", day1_notices["notices"][0]["message"])

        with patch.object(svc, "get_effective_trading_date", return_value=date(2026, 1, 6)):
            day2 = self.service.get_item("920201")
        self.assertEqual(day2["state"], "regular")
        self.assertEqual(day2["stateLabel"], "常规交易")

        # 北交所窗口只有 1 天 → 不产出 window_t_minus_1
        day2_notices = self.service.detect_today_notices(date(2026, 1, 6))
        types = [n["noticeType"] for n in day2_notices["notices"]]
        self.assertEqual(types, ["promoted"])
        self.assertNotIn("window_t_minus_1", types)


class ExchangeListingSourceTestCase(unittest.TestCase):
    """交易所名录源解析（用假 akshare 模块替换 _import_akshare，测试不联网）。"""

    def test_parses_sh_string_and_sz_date_payloads(self) -> None:
        today = date.today()
        recent = today - timedelta(days=2)
        stale = today - timedelta(days=400)

        sh_rows = [
            {"证券代码": "600111", "证券简称": "沪市新股", "上市日期": recent.isoformat()},
            {"证券代码": "600222", "证券简称": "沪市老股", "上市日期": stale.isoformat()},
        ]
        star_rows = [
            {"证券代码": "688333", "证券简称": "科创板新股", "上市日期": recent.isoformat()}
        ]
        sz_rows = [
            {"A股代码": "000555", "A股简称": "深市新股", "A股上市日期": recent},
            {"A股代码": "1234567", "A股简称": "异常代码", "A股上市日期": recent},
        ]
        ak = _fake_akshare(
            stock_info_sh_name_code=lambda symbol: star_rows if symbol == "科创板" else sh_rows,
            stock_info_sz_name_code=lambda symbol: sz_rows,
        )
        with patch.object(svc, "_import_akshare", return_value=ak):
            candidates, state = svc._load_exchange_listings(90)

        by_code = {item["code"]: item for item in candidates}
        # 超期老股与 7 位异常代码都被过滤
        self.assertEqual(set(by_code), {"600111", "688333", "000555"})
        self.assertEqual(by_code["600111"]["listing_date"], recent)
        self.assertEqual(by_code["600111"]["market"], "sh")
        self.assertEqual(by_code["600111"]["name"], "沪市新股")
        self.assertEqual(by_code["688333"]["listing_date"], recent)
        self.assertEqual(by_code["000555"]["listing_date"], recent)  # datetime.date 输入
        self.assertEqual(by_code["000555"]["market"], "sz")
        self.assertEqual(by_code["000555"]["name"], "深市新股")

        self.assertTrue(state["sh_main"]["ok"])
        self.assertEqual(state["sh_main"]["rows"], 2)
        self.assertEqual(state["sh_main"]["matched"], 1)
        self.assertTrue(state["sh_star"]["ok"])
        self.assertEqual(state["sh_star"]["matched"], 1)
        self.assertTrue(state["sz_main"]["ok"])
        self.assertEqual(state["sz_main"]["rows"], 2)
        self.assertEqual(state["sz_main"]["matched"], 1)
        # 北交所接口在当前假模块中不存在 → 跳过而非报错
        self.assertFalse(state["bj"]["ok"])
        self.assertTrue(state["bj"]["skipped"])

    def test_all_sources_fail_degrades_without_exception(self) -> None:
        def _boom(*args, **kwargs):
            raise ConnectionError("no network")

        ak = _fake_akshare(
            stock_info_sh_name_code=_boom,
            stock_info_sz_name_code=_boom,
        )
        with patch.object(svc, "_import_akshare", return_value=ak):
            candidates, state = svc._load_exchange_listings(90)

        self.assertEqual(candidates, [])
        self.assertFalse(state["sh_main"]["ok"])
        self.assertIn("no network", state["sh_main"]["error"])
        self.assertFalse(state["sh_star"]["ok"])
        self.assertFalse(state["sz_main"]["ok"])
        self.assertTrue(state["bj"]["skipped"])

    def test_akshare_unavailable_degrades_without_exception(self) -> None:
        with patch.object(svc, "_import_akshare", return_value=None):
            candidates, state = svc._load_exchange_listings(90)
        self.assertEqual(candidates, [])
        self.assertFalse(state["akshare"]["ok"])


if __name__ == "__main__":
    unittest.main()
