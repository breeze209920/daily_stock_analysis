# -*- coding: utf-8 -*-
"""「用户查看个股 = 读公共池 + 刷新分析」全链路契约。

2026-10-16 盘查出的三处断点，逐个锁死：
① 池内有两族 payload 形状（``price`` / ``current_price``、``change_pct`` / ``change_percent``），
   两个读池入口各只认一族 → 各自漏掉一半行、白白回落抓上游；
② 「打开个股」必走的 ``POST /analysis/forecast`` 完全不碰池：预测进不了池、也不触发分析刷新；
③ 评分卡的四价兜底只读全量文件，与池里刚算出来的四价对不上。
"""

from __future__ import annotations

import os
import tempfile
import unittest
from datetime import datetime, timezone

from src.services import stock_pool


class _TempPoolCase(unittest.TestCase):
    def setUp(self):
        fd, self.db = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        self._prev_db = os.environ.get("DATABASE_PATH")
        os.environ["DATABASE_PATH"] = self.db
        stock_pool.ensure_schema(self.db)

    def tearDown(self):
        if self._prev_db is None:
            os.environ.pop("DATABASE_PATH", None)
        else:
            os.environ["DATABASE_PATH"] = self._prev_db
        for suffix in ("", "-wal", "-shm"):
            try:
                os.remove(self.db + suffix)
            except OSError:
                pass

    @staticmethod
    def _fresh_ts() -> str:
        return datetime.now(timezone.utc).isoformat(timespec="seconds")


class PoolShapeTests(_TempPoolCase):
    def test_two_write_families_both_readable(self):
        # 行情热池/实时回填写 price；阈值批处理与单只行情回填写 current_price
        self.assertEqual(stock_pool.pooled_price({"price": 11.11}), 11.11)
        self.assertEqual(stock_pool.pooled_price({"current_price": 22.22}), 22.22)
        self.assertEqual(stock_pool.pooled_change_pct({"change_pct": 1.5}), 1.5)
        self.assertEqual(stock_pool.pooled_change_pct({"change_percent": -2.5}), -2.5)
        self.assertIsNone(stock_pool.pooled_price({}))
        self.assertIsNone(stock_pool.pooled_price({"price": None, "current_price": None}))

    def test_kline_reader_hits_current_price_family(self):
        """K线/批量实时行情此前只认 ``price``：现在也要能吃 ``current_price`` 那一族。"""
        from src.services.kline_service import _build_quote

        stock_pool.upsert_stock(
            "600519", name="贵州茅台",
            payload={"current_price": 1111.0, "change_percent": 1.23, "open": 1100.0,
                     "high": 1120.0, "low": 1090.0, "prev_close": 1097.5,
                     "data_source": "tencent"},
            data_ts=self._fresh_ts(), source="pool_batch",
        )

        quote = _build_quote("600519", None)      # 上游行情缺席，命中池子就不该再回落

        self.assertEqual(quote.price, 1111.0)
        self.assertEqual(quote.change_pct, 1.23)
        # 必填字段必须给全：`updated_at` 曾漏传 → 池优先分支被 except 静默吞掉、秒回从未生效
        self.assertTrue(quote.updated_at)
        # 数据源标记取「行情来源」而不是池的写入方（pool_batch 是写入方，不是数据源）
        self.assertEqual(quote.data_source, "pool:tencent")

    def test_fresh_upstream_quote_is_not_overridden_by_pool(self):
        """上游刚取到的价不能被池里的旧价盖掉：池优先只在上游**缺席**时生效。

        2026-10-16 复核：`_build_quote` 是被 `fetch_realtime_quote` 在**上游已经取完之后**
        调用的，无条件池优先一分上游成本都省不掉，只会把展示值换旧——池窗口放宽到 180s 之后，
        批量/WS 链路（个股栏就靠它）会用最多 3 分钟前的价盖掉刚取回来的新价。
        真正省成本的池优先在取数**之前**（单只行情端点 / `_pooled_quote`）。
        """
        from types import SimpleNamespace

        from src.services.kline_service import _build_quote

        stock_pool.upsert_stock(
            "600519", name="贵州茅台",
            payload={"price": 1000.0, "change_pct": 0.1, "market_phase": "intraday"},
            data_ts=self._fresh_ts(), source="realtime_quote",
        )
        upstream = SimpleNamespace(
            name="贵州茅台", price=1010.0, open_price=1005.0, high=1012.0, low=1000.0,
            pre_close=1000.0, change_amount=10.0, change_pct=1.0, volume=1, amount=2,
            turnover_rate=3.0, volume_ratio=1.2, source="tencent",
        )

        quote = _build_quote("600519", upstream)

        self.assertEqual(quote.price, 1010.0)           # 上游新价胜出
        self.assertEqual(quote.change_pct, 1.0)
        self.assertEqual(quote.data_source, "tencent")  # 不是 pool:*

        # 上游缺席时池优先仍然生效（语义不变：这条才是"秒回"的用武之地）
        pooled = _build_quote("600519", None)
        self.assertEqual(pooled.price, 1000.0)
        self.assertEqual(pooled.data_source, "pool")

    def test_after_hours_window_is_relaxed_but_session_is_strict(self):
        """收盘后当日价不再变：2 小时前的行情也能直接秒回；盘中同一份就算过期。"""
        from datetime import timedelta

        from zoneinfo import ZoneInfo

        ref = datetime(2026, 10, 16, 19, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
        old = "2026-10-16T17:00:00+08:00"
        postmarket = {"price": 9.99, "market_phase": "postmarket"}
        intraday = {"price": 9.99, "market_phase": "intraday"}

        ok_closed, age_closed = stock_pool.pooled_quote_usable(postmarket, old, now=ref)
        ok_open, _ = stock_pool.pooled_quote_usable(intraday, old, now=ref)

        self.assertTrue(ok_closed)
        self.assertGreater(age_closed, 3600)
        self.assertFalse(ok_open)

    def test_intraday_window_is_three_minutes(self):
        """盘中窗口默认 3 分钟（用户确认可接受「最多 2~5 分钟前的价」）：这是拿窗口换上游请求量。

        线上实测（2026-10-16，只算**盘中行**的 393 条池内快照）：60s → 5%、180s → 31%、
        300s → 37%、1800s → 38%——60s→180s 是唯一一段陡坡（约 6 倍），再往上就平了。
        （早期那句"放宽窗口几乎没收益"是全池抽样的口径错误：全池近半行是收盘后写的，
        本来就被 12h 的收盘窗口兜住，把盘中行的差异稀释掉了。）
        """
        from datetime import timedelta

        now = datetime.now(timezone.utc)
        just_over_two_min = (now - timedelta(seconds=150)).isoformat(timespec="seconds")
        ten_min_ago = (now - timedelta(seconds=600)).isoformat(timespec="seconds")
        payload = {"price": 9.99, "market_phase": "intraday"}

        self.assertEqual(stock_pool.DEFAULT_QUOTE_FRESH_SECONDS, 180)
        ok_two_min, age_two_min = stock_pool.pooled_quote_usable(payload, just_over_two_min)
        self.assertTrue(ok_two_min)
        self.assertGreater(age_two_min, 120)
        ok_ten_min, _ = stock_pool.pooled_quote_usable(payload, ten_min_ago)
        self.assertFalse(ok_ten_min)

    def test_single_quote_endpoint_serves_after_hours_pool_row(self):
        """收盘后放宽窗口对**两个**读池入口一致生效（不再各写一份判断）。"""
        from datetime import timedelta

        from api.v1.endpoints.stocks import get_stock_quote

        old = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat(timespec="seconds")
        stock_pool.upsert_stock(
            "600519", name="贵州茅台",
            payload={"price": 1313.0, "change_pct": 0.5, "market_phase": "postmarket",
                     "trade_date": "2026-10-16"},
            data_ts=old, source="realtime_quote",
        )

        quote = get_stock_quote("600519")

        self.assertEqual(quote.current_price, 1313.0)
        self.assertEqual(quote.change_percent, 0.5)

    def test_hit_counters_are_observable(self):
        """命中率可观测：`pooled_quote_stats()` 能看出「有没有真的读池」。"""
        stock_pool.reset_pooled_quote_stats()
        stock_pool.pooled_quote_usable({"price": 1.0, "market_phase": "intraday"},
                                       datetime.now(timezone.utc).isoformat(timespec="seconds"))
        stock_pool.pooled_quote_usable({"market_phase": "intraday"}, None)
        stock_pool.pooled_quote_usable({"price": 1.0, "market_phase": "intraday"},
                                       "2020-01-01T00:00:00+00:00")

        stats = stock_pool.pooled_quote_stats()

        self.assertEqual(stats["hit_fresh"], 1)
        self.assertEqual(stats["miss_no_price"], 1)
        self.assertEqual(stats["miss_stale"], 1)

    def test_pool_writers_carry_market_phase(self):
        """写入方必须带上 market_phase：否则读者无法判断「已收盘可放宽」，
        线上抽样 400 行曾有 238 行缺它（2026-10-16 复核）。"""
        from scripts.pool_analyze_batch import _run_quote_only
        from src.services.kline_service import market_phase_snapshot

        snapshot = market_phase_snapshot("600519")
        self.assertIn(snapshot["market_phase"], {"intraday", "premarket", "lunch_break",
                                                "postmarket", "non_trading", "unknown"})
        self.assertEqual(len(str(snapshot["trade_date"])), 10)

        import src.services.stock_service as stock_service

        prev = stock_service.StockService.get_realtime_quote
        stock_service.StockService.get_realtime_quote = lambda self, code: {
            "stock_code": code, "stock_name": "贵州茅台", "current_price": 1313.0,
            "change_percent": 0.5, "open": 1310.0, "high": 1320.0, "low": 1305.0,
            "prev_close": 1306.5, "volume": 1.0, "amount": 1.0, "update_time": "now",
        }
        try:
            outcome = _run_quote_only("600519")
        finally:
            stock_service.StockService.get_realtime_quote = prev

        self.assertEqual(outcome["payload"]["current_price"], 1313.0)
        self.assertIn("market_phase", outcome["payload"])
        self.assertEqual(len(str(outcome["payload"]["trade_date"])), 10)

    def test_pool_writer_keeps_volume_ratio_and_turnover(self):
        """量比/换手率是「做T四条铁律」的门控输入：池优先秒回生效后，
        写入方漏了这两个字段，门控就会静默失效（2026-10-16 复核）。"""
        import src.services.stock_service as stock_service
        from scripts.pool_analyze_batch import _run_quote_only

        prev = stock_service.StockService.get_realtime_quote
        stock_service.StockService.get_realtime_quote = lambda self, code: {
            "stock_code": code, "stock_name": "样例", "current_price": 10.0,
            "change_percent": 1.0, "open": 9.9, "high": 10.1, "low": 9.8,
            "prev_close": 9.9, "volume": 1.0, "amount": 1.0,
            "turnover_rate": 3.21, "volume_ratio": 1.87, "update_time": "now",
        }
        try:
            outcome = _run_quote_only("600519")
        finally:
            stock_service.StockService.get_realtime_quote = prev

        self.assertEqual(outcome["payload"]["turnover_rate"], 3.21)
        self.assertEqual(outcome["payload"]["volume_ratio"], 1.87)


class HealthDiagnosticsTests(_TempPoolCase):
    def test_dependency_health_exposes_pool_diagnostics(self):
        """「有没有读公共池」要能一眼看到：依赖探针里给出窗口/容量/命中计数。"""

        from api.v1.endpoints import health as health_ep

        stock_pool.reset_pooled_quote_stats()
        stock_pool.pooled_quote_usable({"price": 1.0, "market_phase": "intraday"},
                                       datetime.now(timezone.utc).isoformat(timespec="seconds"))
        block = health_ep._shared_pool_diagnostics()

        self.assertEqual(block["pool_size"], 0)          # 临时空池
        self.assertEqual(block["quote_stats"]["hit_fresh"], 1)
        self.assertIn("quote_fresh_seconds", block)
        self.assertIn("quote_fresh_seconds_closed", block)

    def test_single_quote_endpoint_hits_price_family(self):
        """单只行情端点此前只认 ``current_price``：现在也要能吃行情热池那一族。"""
        from api.v1.endpoints.stocks import get_stock_quote

        stock_pool.upsert_stock(
            "600000", name="浦发银行",
            payload={"price": 9.99, "change_pct": -0.5, "open": 10.0, "high": 10.1,
                     "low": 9.9, "prev_close": 10.04},
            data_ts=self._fresh_ts(), source="realtime_quote",
        )

        quote = get_stock_quote("600000")

        self.assertEqual(quote.current_price, 9.99)
        self.assertEqual(quote.change_percent, -0.5)


class ForecastSyncTests(_TempPoolCase):
    def test_forecast_merges_into_pool_and_triggers_refresh(self):
        from api.v1.endpoints import analysis as ep
        from src.services import stock_pool_refresher as refresher

        stock_pool.upsert_stock(
            "600519", name="贵州茅台",
            payload={"current_price": 1111.0, "change_percent": 1.0},
            data_ts="2026-10-16T02:00:00+00:00", source="pool_batch", analysis_status="idle",
        )
        triggered: dict = {}
        prev = refresher.refresh_if_stale
        refresher.refresh_if_stale = lambda code, runner, **kw: triggered.setdefault("code", code)
        try:
            ep._sync_forecast_to_pool(
                "600519",
                {"next_day_open": 8.29, "next_day_high": 8.48, "next_day_low": 8.2,
                 "next_day_close": 8.34, "last_close": 8.27,
                 "next_day_target_date": "2026-10-16"},
                {"engine_tier": "kronos"},
            )
        finally:
            refresher.refresh_if_stale = prev

        row = stock_pool.get_stock("600519")
        # 行情字段/来源/新鲜度戳都没被预测同步冲掉（各写各的）
        self.assertEqual(row["payload"]["current_price"], 1111.0)
        self.assertEqual(row["source"], "pool_batch")
        self.assertEqual(row["data_ts"], "2026-10-16T02:00:00+00:00")
        # 预测被合并进 payload
        self.assertEqual(row["payload"]["forecast"]["close"], 8.34)
        self.assertEqual(row["payload"]["forecast"]["target_date"], "2026-10-16")
        self.assertEqual(row["payload"]["forecast"]["engine_tier"], "kronos")
        # 「查看即刷新」：过期时投递了一次完整分析
        self.assertEqual(triggered.get("code"), "600519")


class ScoreFallbackTests(_TempPoolCase):
    def test_lookup_scores_prefers_pool_forecast(self):
        """评分卡兜底：池内刚算出来的四价优先于全量文件（两边口径才不会打架）。"""
        from src.services.quant import jiayi_composite_score as jcs

        stock_pool.upsert_stock(
            "600519", name="贵州茅台",
            payload={"forecast": {"open": 8.29, "high": 8.48, "low": 8.2, "close": 8.34,
                                  "prev_close": 8.27, "target_date": "2026-10-16",
                                  "engine_tier": "kronos", "source": "forecast"}},
            data_ts=self._fresh_ts(), source="pool_batch",
        )
        prev_peek = jcs.peek_composite_snapshot
        jcs.peek_composite_snapshot = lambda: {"items": {}}
        try:
            items = jcs.lookup_scores(["600519"])
        finally:
            jcs.peek_composite_snapshot = prev_peek

        self.assertIn("600519", items)
        prediction = items["600519"]["prediction"]
        self.assertEqual(prediction["close"], 8.34)
        self.assertEqual(prediction["target_date"], "2026-10-16")
        self.assertIn("公共池", items["600519"]["reasons"][0])

    def test_lookup_scores_prefer_ledger_overrides_pool_forecast(self):
        """prefer_ledger=True：目标日精确命中台账时，入库值覆盖公共池 forecast（与四强榜同源）。"""
        from src.services.kronos import next_day_ledger
        from src.services.quant import jiayi_composite_score as jcs

        stock_pool.upsert_stock(
            "600519", name="贵州茅台",
            payload={"forecast": {"open": 8.29, "high": 8.48, "low": 8.2, "close": 8.34,
                                  "prev_close": 8.27, "target_date": "2026-10-16",
                                  "engine_tier": "kronos", "source": "forecast"}},
            data_ts=self._fresh_ts(), source="pool_batch",
        )
        ledger_row = {
            "stock_code": "600519", "stock_name": "贵州茅台",
            "as_of_date": "2026-10-15", "target_date": "2026-10-16",
            "prev_close": 8.27, "open": 9.0, "high": 9.3, "low": 8.9, "close": 9.2,
            "source": "engine",
            "range_low": 8.95, "range_high": 9.25, "prob_up": 58, "prob_raw": 0.58,
        }
        prev_peek = jcs.peek_composite_snapshot
        prev_forecast_for_day = next_day_ledger.forecast_for_day
        prev_latest_full = next_day_ledger.latest_forecast_full
        jcs.peek_composite_snapshot = lambda: {"items": {}}
        next_day_ledger.latest_forecast_full = lambda code: None
        next_day_ledger.forecast_for_day = lambda code, day: ledger_row
        try:
            items = jcs.lookup_scores(["600519"], prefer_ledger=True)
        finally:
            jcs.peek_composite_snapshot = prev_peek
            next_day_ledger.forecast_for_day = prev_forecast_for_day
            next_day_ledger.latest_forecast_full = prev_latest_full

        prediction = items["600519"]["prediction"]
        self.assertEqual(prediction["close"], 9.2)
        self.assertEqual(prediction["source"], "engine")
        self.assertEqual(prediction["prob_up"], 58)
        self.assertTrue(prediction["ledger_synced"])
        self.assertTrue(prediction["note"].startswith("入库台账口径·与四强榜同源；"))
