# -*- coding: utf-8 -*-
"""Regression tests for fetcher routing and optional-source pruning."""

import datetime
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pandas as pd

if "litellm" not in sys.modules:
    sys.modules["litellm"] = MagicMock()
if "json_repair" not in sys.modules:
    sys.modules["json_repair"] = MagicMock()

from data_provider.base import (
    STANDARD_COLUMNS,
    BaseFetcher,
    DataFetcherManager,
    DataFetchError,
)
from data_provider.realtime_types import RealtimeSource, UnifiedRealtimeQuote


class _EquityProviderStub:
    def __init__(self, name: str, *, markets=("cn",), result=None, error=None):
        self.name = name
        self.markets = markets
        self.is_local_source = False
        self._result = result
        self._error = error
        self.calls = 0

    def fetch(self):
        self.calls += 1
        if self._error is not None:
            raise self._error
        return self._result


class EquityFallbackSourceHealthTest(unittest.TestCase):
    """第二条取数链（EquityMarketDataService）必须并入主链同一套熔断 / 节流状态。"""

    def _service(self, providers):
        from data_provider.equity.service import EquityMarketDataService

        service = EquityMarketDataService.__new__(EquityMarketDataService)
        service.providers = list(providers)
        return service

    def _run(self, service):
        return service._fallback(
            market="cn",
            symbol="000001",
            timeframe="1D",
            operation="kline",
            call=lambda provider: provider.fetch(),
            persist=False,
        )

    def test_repeated_failures_trip_shared_breaker_then_skip_source(self):
        from data_provider.equity.base import EquityDataError

        DataFetcherManager.reset_daily_source_health()
        try:
            bad = _EquityProviderStub("BadEquityProvider", error=RuntimeError("boom"))
            service = self._service([bad])

            for _ in range(10):
                with self.assertRaises(EquityDataError):
                    self._run(service)

            self.assertFalse(DataFetcherManager._is_daily_source_available(bad, "cn"))

            with self.assertRaises(EquityDataError) as ctx:
                self._run(service)
            self.assertIn("CircuitOpen", str(ctx.exception))
        finally:
            DataFetcherManager.reset_daily_source_health()

    def test_success_records_health_and_returns_value(self):
        DataFetcherManager.reset_daily_source_health()
        try:
            good = _EquityProviderStub("GoodEquityProvider", result=["bar"])
            service = self._service([good])

            self.assertEqual(self._run(service), ["bar"])
            self.assertTrue(DataFetcherManager._is_daily_source_available(good, "cn"))
        finally:
            DataFetcherManager.reset_daily_source_health()


class _StubFetcher:
    def __init__(self, name: str, priority: int):
        self.name = name
        self.priority = priority


class _EmptyRawFetcher(BaseFetcher):
    name = "EmptyRawFetcher"
    priority = 0
    allow_empty_daily_data = True

    def _fetch_raw_data(self, stock_code: str, start_date: str, end_date: str) -> pd.DataFrame:
        return pd.DataFrame()

    def _normalize_data(self, df: pd.DataFrame, stock_code: str) -> pd.DataFrame:
        raise AssertionError("empty raw daily data should not be normalized")


class _DefaultEmptyRawFetcher(_EmptyRawFetcher):
    name = "DefaultEmptyRawFetcher"
    allow_empty_daily_data = False


def _make_quote(code: str = "AAPL") -> UnifiedRealtimeQuote:
    return UnifiedRealtimeQuote(
        code=code,
        name="Apple",
        source=RealtimeSource.FALLBACK,
        price=188.8,
        change_pct=1.2,
        volume_ratio=1.0,
        turnover_rate=0.2,
        pe_ratio=20.0,
        pb_ratio=3.0,
        total_mv=1000.0,
        circ_mv=900.0,
        amplitude=2.0,
    )


def _make_daily_df() -> pd.DataFrame:
    return _make_daily_rows(25)


def _make_daily_rows(count: int) -> pd.DataFrame:
    rows = []
    for index in range(count):
        rows.append(
            {
                "date": pd.Timestamp("2026-05-01") + pd.Timedelta(days=index),
                "open": 100.0 + index,
                "high": 102.0 + index,
                "low": 99.0 + index,
                "close": 101.0 + index,
                "volume": 1000 + index,
                "amount": 101000.0 + index,
                "pct_chg": 1.0,
            }
        )
    return pd.DataFrame(rows)


class TestFetcherSourceOptimization(unittest.TestCase):
    def test_daily_fetch_falls_back_when_first_source_returns_too_few_rows(self):
        DataFetcherManager.reset_daily_source_health()

        short_source = MagicMock()
        short_source.name = "ShortDailyFetcher"
        short_source.priority = 0
        short_source.get_daily_data.return_value = _make_daily_rows(1)

        healthy_source = MagicMock()
        healthy_source.name = "HealthyDailyFetcher"
        healthy_source.priority = 1
        healthy_source.get_daily_data.return_value = _make_daily_rows(25)

        manager = DataFetcherManager(fetchers=[short_source, healthy_source])

        with patch.object(manager, "get_realtime_quote", return_value=None):
            df, source = manager.get_daily_data("000001", days=20, min_rows=20)

        self.assertEqual(source, "HealthyDailyFetcher")
        self.assertEqual(len(df), 25)
        short_source.get_daily_data.assert_called_once()
        healthy_source.get_daily_data.assert_called_once()

    def test_daily_prefetch_reports_tickflow_plus_warehouse_coverage(self):
        tickflow = MagicMock()
        tickflow.name = "TickFlowFetcher"
        tickflow.priority = 0
        tickflow.prefetch_daily_klines.return_value = 1

        manager = DataFetcherManager(fetchers=[tickflow])
        with patch.object(
            manager,
            "_local_warehouse_prefetch_coverage",
            return_value=2,
        ):
            covered = manager.prefetch_daily_klines(
                ["600519", "000001", "300750", "688981"],
                days=120,
            )

        self.assertEqual(covered, 3)
        tickflow.prefetch_daily_klines.assert_called_once()

    def test_base_fetcher_returns_opt_in_empty_daily_data_without_error(self):
        df = _EmptyRawFetcher().get_daily_data(
            "000001",
            start_date="2026-05-01",
            end_date="2026-05-08",
        )

        self.assertTrue(df.empty)
        self.assertEqual(list(df.columns), STANDARD_COLUMNS)

    def test_base_fetcher_rejects_empty_daily_data_by_default(self):
        with self.assertRaises(DataFetchError):
            _DefaultEmptyRawFetcher().get_daily_data(
                "000001",
                start_date="2026-05-01",
                end_date="2026-05-08",
            )

    @patch("src.config.get_config")
    def test_manager_skips_unconfigured_optional_fetchers(self, mock_get_config):
        mock_get_config.return_value = SimpleNamespace(enable_eastmoney_patch=False, 
            tushare_token="",
            longbridge_app_key="",
            longbridge_app_secret="",
            longbridge_access_token="",
            longbridge_oauth_client_id="",
        )

        with patch.dict(
            "os.environ",
            {
                "LONGBRIDGE_OAUTH_CLIENT_ID": "",
                "LONGBRIDGE_APP_KEY": "",
                "LONGBRIDGE_APP_SECRET": "",
                "LONGBRIDGE_ACCESS_TOKEN": "",
                # 本用例断言的是「默认源列表」的组成，必须与 .env 解耦：
                # .env 里既有 *_PRIORITY 覆盖、也有 DISABLED_FETCHERS（禁用结构性不可用的源），
                # 不清空的话结果会随环境漂移。
                "DISABLED_FETCHERS": "",
            },
        ), patch(
            "data_provider.warehouse_fetcher.WarehouseFetcher",
            return_value=_StubFetcher("WarehouseFetcher", -10),
        ), patch("data_provider.efinance_fetcher.EfinanceFetcher", return_value=_StubFetcher("EfinanceFetcher", 0)), patch(
            "data_provider.tencent_fetcher.TencentFetcher",
            return_value=_StubFetcher("TencentFetcher", 0),
        ), patch(
            "data_provider.akshare_fetcher.AkshareFetcher",
            return_value=_StubFetcher("AkshareFetcher", 1),
        ), patch(
            "data_provider.pytdx_fetcher.PytdxFetcher",
            return_value=_StubFetcher("PytdxFetcher", 2),
        ), patch(
            "data_provider.baostock_fetcher.BaostockFetcher",
            return_value=_StubFetcher("BaostockFetcher", 3),
        ), patch(
            "data_provider.yfinance_fetcher.YfinanceFetcher",
            return_value=_StubFetcher("YfinanceFetcher", 4),
        ), patch(
            "data_provider.tushare_fetcher.TushareFetcher",
            return_value=_StubFetcher("TushareFetcher", -1),
        ) as mock_tushare, patch(
            "data_provider.longbridge_fetcher.LongbridgeFetcher",
            return_value=_StubFetcher("LongbridgeFetcher", 5),
        ) as mock_longbridge:
            mock_longbridge.has_configured_credentials.return_value = False
            manager = DataFetcherManager()

        self.assertEqual(
            manager.available_fetchers,
            [
                # 本地日线仓库已插到队首（零网络、毫秒级；当日那根由 manager 用实时行情补齐）
                "WarehouseFetcher",
                "EfinanceFetcher",
                "TencentFetcher",
                "AkshareFetcher",
                "PytdxFetcher",
                "BaostockFetcher",
                "YfinanceFetcher",
            ],
        )
        mock_tushare.assert_not_called()
        mock_longbridge.assert_not_called()

    @patch("src.config.get_config")
    def test_manager_enables_longbridge_with_oauth_client_id(self, mock_get_config):
        mock_get_config.return_value = SimpleNamespace(enable_eastmoney_patch=False, 
            tushare_token="",
            longbridge_app_key="",
            longbridge_app_secret="",
            longbridge_access_token="",
            longbridge_oauth_client_id="client-1",
        )

        with patch("data_provider.efinance_fetcher.EfinanceFetcher", return_value=_StubFetcher("EfinanceFetcher", 0)), patch(
            "data_provider.tencent_fetcher.TencentFetcher",
            return_value=_StubFetcher("TencentFetcher", 0),
        ), patch(
            "data_provider.akshare_fetcher.AkshareFetcher",
            return_value=_StubFetcher("AkshareFetcher", 1),
        ), patch(
            "data_provider.pytdx_fetcher.PytdxFetcher",
            return_value=_StubFetcher("PytdxFetcher", 2),
        ), patch(
            "data_provider.baostock_fetcher.BaostockFetcher",
            return_value=_StubFetcher("BaostockFetcher", 3),
        ), patch(
            "data_provider.yfinance_fetcher.YfinanceFetcher",
            return_value=_StubFetcher("YfinanceFetcher", 4),
        ), patch(
            "data_provider.tushare_fetcher.TushareFetcher",
            return_value=_StubFetcher("TushareFetcher", -1),
        ), patch(
            "data_provider.longbridge_fetcher.LongbridgeFetcher",
            return_value=_StubFetcher("LongbridgeFetcher", 5),
        ) as mock_longbridge:
            mock_longbridge.has_configured_credentials.return_value = True
            manager = DataFetcherManager()

        self.assertIn("LongbridgeFetcher", manager.available_fetchers)
        self.assertIn("TencentFetcher", manager.available_fetchers)
        mock_longbridge.assert_called_once()

    @patch("src.config.get_config")
    def test_us_realtime_route_skips_temporarily_unavailable_longbridge(self, mock_get_config):
        mock_get_config.return_value = SimpleNamespace(enable_eastmoney_patch=False, 
            enable_realtime_quote=True,
            realtime_source_priority="efinance,akshare_em,tushare",
        )

        longbridge = MagicMock()
        longbridge.name = "LongbridgeFetcher"
        longbridge.priority = 5
        longbridge.is_available_for_request.return_value = False

        yfinance = MagicMock()
        yfinance.name = "YfinanceFetcher"
        yfinance.priority = 4
        yfinance.get_realtime_quote.return_value = _make_quote("AAPL")

        manager = DataFetcherManager(fetchers=[longbridge, yfinance])

        quote = manager.get_realtime_quote("AAPL")

        self.assertIsNotNone(quote)
        self.assertEqual(quote.code, "AAPL")
        yfinance.get_realtime_quote.assert_called_once_with("AAPL", force_refresh=False)
        longbridge.get_realtime_quote.assert_not_called()

    @patch("src.config.get_config")
    def test_us_realtime_route_marks_longbridge_fallback_when_secondary_succeeds(self, mock_get_config):
        mock_get_config.return_value = SimpleNamespace(enable_eastmoney_patch=False, 
            enable_realtime_quote=True,
            realtime_source_priority="efinance,akshare_em,tushare",
            realtime_cache_ttl=600,
        )

        longbridge = MagicMock()
        longbridge.name = "LongbridgeFetcher"
        longbridge.priority = 5
        longbridge.is_available_for_request.return_value = True
        longbridge.get_realtime_quote.return_value = None

        yfinance_quote = _make_quote("AAPL")
        yfinance = MagicMock()
        yfinance.name = "YfinanceFetcher"
        yfinance.priority = 4
        yfinance.get_realtime_quote.return_value = yfinance_quote

        manager = DataFetcherManager(fetchers=[longbridge, yfinance])

        quote = manager.get_realtime_quote("AAPL")

        self.assertIs(quote, yfinance_quote)
        self.assertEqual(quote.fallback_from, "longbridge")
        self.assertIsNotNone(quote.fetched_at)
        longbridge.get_realtime_quote.assert_called_once_with("AAPL", force_refresh=False)
        yfinance.get_realtime_quote.assert_called_once_with("AAPL", force_refresh=False)

    @patch("src.config.get_config")
    def test_us_daily_route_skips_temporarily_unavailable_longbridge(self, mock_get_config):
        mock_get_config.return_value = SimpleNamespace(enable_eastmoney_patch=False, 
            longbridge_app_key="app-key",
            longbridge_app_secret="app-secret",
            longbridge_access_token="access-token",
        )

        longbridge = MagicMock()
        longbridge.name = "LongbridgeFetcher"
        longbridge.priority = 5
        longbridge.is_available_for_request.return_value = False

        yfinance = MagicMock()
        yfinance.name = "YfinanceFetcher"
        yfinance.priority = 4
        yfinance.get_daily_data.return_value = _make_daily_df()

        manager = DataFetcherManager(fetchers=[longbridge, yfinance])

        df, source = manager.get_daily_data("AAPL", start_date="2026-05-01", end_date="2026-05-08")

        self.assertFalse(df.empty)
        self.assertEqual(source, "YfinanceFetcher")
        yfinance.get_daily_data.assert_called_once()
        longbridge.get_daily_data.assert_not_called()

    @patch("src.config.get_config")
    def test_hk_daily_route_skips_temporarily_unavailable_longbridge(self, mock_get_config):
        mock_get_config.return_value = SimpleNamespace(enable_eastmoney_patch=False, 
            longbridge_app_key="app-key",
            longbridge_app_secret="app-secret",
            longbridge_access_token="access-token",
        )

        longbridge = MagicMock()
        longbridge.name = "LongbridgeFetcher"
        longbridge.priority = 5
        longbridge.is_available_for_request.return_value = False

        akshare = MagicMock()
        akshare.name = "AkshareFetcher"
        akshare.priority = 1
        akshare.get_daily_data.return_value = _make_daily_df()

        manager = DataFetcherManager(fetchers=[longbridge, akshare])

        df, source = manager.get_daily_data("HK00700", start_date="2026-05-01", end_date="2026-05-08")

        self.assertFalse(df.empty)
        self.assertEqual(source, "AkshareFetcher")
        akshare.get_daily_data.assert_called_once()
        longbridge.get_daily_data.assert_not_called()


    @patch("src.config.get_config")
    def test_daily_source_health_skips_repeatedly_failing_source(self, mock_get_config):
        mock_get_config.return_value = SimpleNamespace(enable_eastmoney_patch=False, )
        DataFetcherManager.reset_daily_source_health()
        try:
            flaky = MagicMock()
            flaky.name = "EfinanceFetcher"
            flaky.priority = 0
            flaky.get_daily_data.side_effect = RuntimeError("timeout")

            backup = MagicMock()
            backup.name = "TencentFetcher"
            backup.priority = 1
            backup.get_daily_data.return_value = _make_daily_df()

            manager = DataFetcherManager(fetchers=[flaky, backup])

            for _ in range(3):
                df, source = manager.get_daily_data("000001", start_date="2026-05-01", end_date="2026-05-08")
                self.assertFalse(df.empty)
                self.assertEqual(source, "TencentFetcher")

            flaky.get_daily_data.reset_mock(side_effect=True)
            flaky.get_daily_data.side_effect = RuntimeError("should be skipped")

            df, source = manager.get_daily_data("000001", start_date="2026-05-01", end_date="2026-05-08")

            self.assertFalse(df.empty)
            self.assertEqual(source, "TencentFetcher")
            flaky.get_daily_data.assert_not_called()
        finally:
            DataFetcherManager.reset_daily_source_health()

    @patch("src.config.get_config")
    def test_required_end_date_falls_back_when_first_source_is_stale(self, mock_get_config):
        mock_get_config.return_value = SimpleNamespace(enable_eastmoney_patch=False, )
        DataFetcherManager.reset_daily_source_health()
        try:
            stale = MagicMock()
            stale.name = "YfinanceFetcher"
            stale.priority = 0
            stale_rows = _make_daily_rows(1)
            stale_rows["date"] = pd.Timestamp("2026-05-07")
            stale.get_daily_data.return_value = stale_rows

            fresh = MagicMock()
            fresh.name = "TencentFetcher"
            fresh.priority = 1
            fresh_rows = _make_daily_rows(1)
            fresh_rows["date"] = pd.Timestamp("2026-05-08")
            fresh.get_daily_data.return_value = fresh_rows

            manager = DataFetcherManager(fetchers=[stale, fresh])

            df, source = manager.get_daily_data(
                "000001",
                start_date="2026-05-01",
                end_date="2026-05-08",
                require_end_date=True,
            )

            self.assertEqual(source, "TencentFetcher")
            self.assertEqual(pd.to_datetime(df["date"]).max(), pd.Timestamp("2026-05-08"))
            stale.get_daily_data.assert_called_once()
            fresh.get_daily_data.assert_called_once()
        finally:
            DataFetcherManager.reset_daily_source_health()

    def _stale_today_manager(self):
        """构造「单源只到 T-1、目标是今天」的 manager，返回 (manager, today)。"""
        today = datetime.date.today()
        stale = MagicMock()
        stale.name = "WarehouseFetcher"
        stale.priority = 0
        stale_rows = _make_daily_rows(20)
        stale_rows["date"] = pd.to_datetime(
            [pd.Timestamp(today) - pd.Timedelta(days=offset) for offset in range(20, 0, -1)]
        )
        stale.get_daily_data.return_value = stale_rows
        stale._calculate_indicators.side_effect = lambda frame: frame
        return DataFetcherManager(fetchers=[stale]), today

    def _request_end_date_today(self, manager, today):
        with patch("src.core.trading_calendar.is_market_open", return_value=True):
            return manager.get_daily_data(
                "000001",
                start_date=(today - datetime.timedelta(days=40)).strftime("%Y-%m-%d"),
                end_date=today.strftime("%Y-%m-%d"),
                require_end_date=True,
            )

    @patch("src.config.get_config")
    def test_stale_source_is_aligned_with_realtime_quote_before_cutoff_check(self, mock_get_config):
        """滞后到 T-1 的源应先被实时行情补出当日那一根，再判覆盖度。

        回归：覆盖度判定原先排在「实时注入」之前，warehouse_fetcher 这类「只到 T-1、
        靠 manager 用实时行情补齐当日」的源会在走到对齐分支之前就被 continue 掉。
        """
        mock_get_config.return_value = SimpleNamespace(enable_eastmoney_patch=False, )
        DataFetcherManager.reset_daily_source_health()
        try:
            manager, today = self._stale_today_manager()
            manager.get_realtime_quote = MagicMock(return_value=_make_quote("000001"))

            df, source = self._request_end_date_today(manager, today)

            self.assertEqual(source, "WarehouseFetcher")
            self.assertEqual(pd.to_datetime(df["date"]).max().date(), today)
        finally:
            DataFetcherManager.reset_daily_source_health()

    @patch("src.config.get_config")
    def test_stale_source_without_realtime_quote_still_fails_cutoff(self, mock_get_config):
        """补不出当日那一根时，滞后源仍须判失败——覆盖度契约不得被削弱。"""
        mock_get_config.return_value = SimpleNamespace(enable_eastmoney_patch=False, )
        DataFetcherManager.reset_daily_source_health()
        try:
            manager, today = self._stale_today_manager()
            manager.get_realtime_quote = MagicMock(return_value=None)

            with self.assertRaises(DataFetchError):
                self._request_end_date_today(manager, today)
        finally:
            DataFetcherManager.reset_daily_source_health()

    @patch("src.config.get_config")
    def test_daily_source_shortfalls_are_recorded_in_diagnostics(self, mock_get_config):
        """行数不足与截止日不足都要留下 provider 诊断（原先两条分支静默 continue，无任何记账）。"""
        from src.services.run_diagnostics import (
            activate_run_diagnostic_context,
            current_diagnostic_snapshot,
            reset_run_diagnostic_context,
        )

        mock_get_config.return_value = SimpleNamespace(enable_eastmoney_patch=False, )
        DataFetcherManager.reset_daily_source_health()
        token = activate_run_diagnostic_context(
            trace_id="trace-daily",
            task_id="task-daily",
            query_id="query-daily",
            stock_code="000001",
            trigger_source="api",
        )
        try:
            short = MagicMock()
            short.name = "ShortRowsFetcher"
            short.priority = 0
            short.get_daily_data.return_value = _make_daily_rows(1)

            DataFetcherManager(fetchers=[short]).get_daily_data(
                "000001",
                start_date="2026-05-01",
                end_date="2026-05-08",
                min_rows=5,
            )

            manager, today = self._stale_today_manager()
            manager.get_realtime_quote = MagicMock(return_value=None)
            with self.assertRaises(DataFetchError):
                self._request_end_date_today(manager, today)

            error_types = [
                run["error_type"]
                for run in current_diagnostic_snapshot()["provider_runs"]
                if not run["success"]
            ]
        finally:
            reset_run_diagnostic_context(token)
            DataFetcherManager.reset_daily_source_health()

        self.assertIn("insufficient_rows", error_types)
        self.assertIn("stale_cutoff", error_types)

    @patch("src.config.get_config")
    def test_bulk_mode_uses_high_threshold_breaker(self, mock_get_config):
        mock_get_config.return_value = SimpleNamespace(enable_eastmoney_patch=False, )
        DataFetcherManager.reset_daily_source_health()
        try:
            primary = MagicMock()
            primary.name = "EfinanceFetcher"
            primary.priority = 0
            primary.get_daily_data.side_effect = RuntimeError("per-symbol source miss")

            backup = MagicMock()
            backup.name = "TencentFetcher"
            backup.priority = 1
            backup.get_daily_data.return_value = _make_daily_df()

            manager = DataFetcherManager(fetchers=[primary, backup])
            for _ in range(6):
                df, source = manager.get_daily_data(
                    "000001",
                    start_date="2026-05-01",
                    end_date="2026-05-08",
                    bulk_mode=True,
                )
                self.assertFalse(df.empty)
                self.assertEqual(source, "TencentFetcher")

            self.assertEqual(primary.get_daily_data.call_count, 6)
        finally:
            DataFetcherManager.reset_daily_source_health()

    @patch("src.config.get_config")
    def test_daily_source_health_does_not_skip_source_after_empty_results(self, mock_get_config):
        mock_get_config.return_value = SimpleNamespace(enable_eastmoney_patch=False, )
        DataFetcherManager.reset_daily_source_health()
        try:
            primary = MagicMock()
            primary.name = "EfinanceFetcher"
            primary.priority = 0
            primary.get_daily_data.return_value = pd.DataFrame()

            backup = MagicMock()
            backup.name = "TencentFetcher"
            backup.priority = 1
            backup.get_daily_data.return_value = _make_daily_df()

            manager = DataFetcherManager(fetchers=[primary, backup])

            for _ in range(3):
                df, source = manager.get_daily_data("000001", start_date="2026-05-01", end_date="2026-05-08")
                self.assertFalse(df.empty)
                self.assertEqual(source, "TencentFetcher")

            primary.get_daily_data.reset_mock()
            primary.get_daily_data.return_value = _make_daily_df()

            df, source = manager.get_daily_data("000001", start_date="2026-05-01", end_date="2026-05-08")

            self.assertFalse(df.empty)
            self.assertEqual(source, "EfinanceFetcher")
            primary.get_daily_data.assert_called_once()
        finally:
            DataFetcherManager.reset_daily_source_health()

    @patch("src.config.get_config")
    def test_daily_source_health_does_not_preconsume_half_open_fallback(self, mock_get_config):
        mock_get_config.return_value = SimpleNamespace(enable_eastmoney_patch=False, )
        DataFetcherManager.reset_daily_source_health()
        try:
            primary = MagicMock()
            primary.name = "EfinanceFetcher"
            primary.priority = 0
            primary.get_daily_data.return_value = _make_daily_df()

            backup = MagicMock()
            backup.name = "TencentFetcher"
            backup.priority = 1
            backup.get_daily_data.return_value = _make_daily_df()

            manager = DataFetcherManager(fetchers=[primary, backup])
            health_key = DataFetcherManager._daily_health_key(backup, "cn")
            breaker = DataFetcherManager._daily_source_health
            for _ in range(breaker.failure_threshold):
                breaker.record_failure(health_key, error="timeout")
            with breaker._lock:
                breaker._states[health_key]["last_failure_time"] -= breaker.cooldown_seconds + 1

            df, source = manager.get_daily_data("000001", start_date="2026-05-01", end_date="2026-05-08")

            self.assertFalse(df.empty)
            self.assertEqual(source, "EfinanceFetcher")
            backup.get_daily_data.assert_not_called()

            primary.get_daily_data.reset_mock()
            primary.get_daily_data.side_effect = RuntimeError("primary down")

            df, source = manager.get_daily_data("000001", start_date="2026-05-01", end_date="2026-05-08")

            self.assertFalse(df.empty)
            self.assertEqual(source, "TencentFetcher")
            backup.get_daily_data.assert_called_once()
        finally:
            DataFetcherManager.reset_daily_source_health()

    @patch("src.config.get_config")
    def test_daily_source_health_releases_half_open_probe_after_empty_result(self, mock_get_config):
        mock_get_config.return_value = SimpleNamespace(enable_eastmoney_patch=False, )
        DataFetcherManager.reset_daily_source_health()
        try:
            primary = MagicMock()
            primary.name = "EfinanceFetcher"
            primary.priority = 0
            primary.get_daily_data.side_effect = RuntimeError("primary down")

            half_open = MagicMock()
            half_open.name = "TencentFetcher"
            half_open.priority = 1
            half_open.get_daily_data.return_value = pd.DataFrame()

            backup = MagicMock()
            backup.name = "AkshareFetcher"
            backup.priority = 2
            backup.get_daily_data.return_value = _make_daily_df()

            manager = DataFetcherManager(fetchers=[primary, half_open, backup])
            health_key = DataFetcherManager._daily_health_key(half_open, "cn")
            breaker = DataFetcherManager._daily_source_health
            for _ in range(breaker.failure_threshold):
                breaker.record_failure(health_key, error="timeout")
            with breaker._lock:
                breaker._states[health_key]["last_failure_time"] -= breaker.cooldown_seconds + 1

            df, source = manager.get_daily_data("000001", start_date="2026-05-01", end_date="2026-05-08")

            self.assertFalse(df.empty)
            self.assertEqual(source, "AkshareFetcher")
            half_open.get_daily_data.assert_called_once()

            half_open.get_daily_data.reset_mock()
            half_open.get_daily_data.return_value = _make_daily_df()

            df, source = manager.get_daily_data("000001", start_date="2026-05-01", end_date="2026-05-08")

            self.assertFalse(df.empty)
            self.assertEqual(source, "TencentFetcher")
            half_open.get_daily_data.assert_called_once()
        finally:
            DataFetcherManager.reset_daily_source_health()


if __name__ == "__main__":
    unittest.main()


def test_waf_throttle_responses_are_not_counted_as_source_failure() -> None:
    """回归：被上游 WAF/限流拦截（HTTP 4xx/5xx）不得计入数据源熔断。

    2026-10-08：腾讯 WAF 返回 501（响应体 waf.tencent.com/501page.html），每次都被
    记成数据源失败，25 次即熔断，随后整轮 5000+ 只全部 CircuitOpen、warehouse 0 行入库。
    """
    from data_provider.base import _is_waf_throttled

    assert _is_waf_throttled(
        "HTTPError",
        "[TencentFetcher] 000411: 501 Server Error: Not Implemented for url: https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
    )
    assert _is_waf_throttled("HTTPError", "429 Too Many Requests")
    assert _is_waf_throttled("HTTPError", "403 Forbidden")
    assert _is_waf_throttled("HTTPError", "503 Service Unavailable")

    # 真实网络故障与超时仍应计入熔断
    assert not _is_waf_throttled(
        "ProtocolError", "Max retries exceeded ... Connection aborted"
    )
    assert not _is_waf_throttled(
        "DataFetchError", "[PytdxFetcher] 单次取数 超时（>0.5s），已放弃等待"
    )
    assert not _is_waf_throttled("DataFetchError", "Yahoo Finance 未查询到 605111 的数据")


def test_daily_source_throttle_enforces_per_source_min_interval(monkeypatch) -> None:
    """回归：同一数据源的两次日线取数必须至少间隔配置的最小间隔。

    2026-10-08：全市场刷新以约 50 次/秒提交触发腾讯 WAF（501）与东财 IP 风控，
    六源熔断、整轮 0 行入库。按源限速从源头避免再次被封。
    """
    import time as _time

    import data_provider.base as base_mod
    from data_provider.base import DataFetcherManager

    class _Fetcher:
        name = "DummyThrottleFetcher"

    monkeypatch.setattr(base_mod, "_DAILY_SOURCE_MIN_INTERVAL_SECONDS", 0.3, raising=True)
    monkeypatch.setattr(DataFetcherManager, "_daily_source_next_slot", {}, raising=False)

    started = _time.time()
    DataFetcherManager._throttle_daily_source(_Fetcher(), "cn")
    DataFetcherManager._throttle_daily_source(_Fetcher(), "cn")
    elapsed = _time.time() - started

    assert elapsed >= 0.25, "第二次调用未被限速（elapsed=%.3f）" % elapsed

    # 关闭限速后必须零等待
    monkeypatch.setattr(base_mod, "_DAILY_SOURCE_MIN_INTERVAL_SECONDS", 0.0, raising=True)
    monkeypatch.setattr(DataFetcherManager, "_daily_source_next_slot", {}, raising=False)
    started = _time.time()
    for _ in range(5):
        DataFetcherManager._throttle_daily_source(_Fetcher(), "cn")
    assert _time.time() - started < 0.1
