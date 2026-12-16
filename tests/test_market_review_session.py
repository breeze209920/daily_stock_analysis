# -*- coding: utf-8 -*-
"""大盘复盘双时点（开盘前 / 收盘后）调度判定单测。

覆盖：
- 纯函数 _review_session_for 的窗口 / 盘中 / 盘前 / 补跑判定；
- _session_rank / _session_of_record 的优先级解析（含旧记录兼容）；
- MarketReviewService.should_run_now 在盘前→盘后升级覆盖、同优先级去重、
  非交易日、窗口外的行为。
"""

import json
import os
import sys
from datetime import datetime
from unittest.mock import MagicMock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), '..')))

import pytest

from src.services.market_review_service import (
    MarketReviewService,
    REVIEW_SESSION_POST_CLOSE,
    REVIEW_SESSION_PRE_OPEN,
    _review_session_for,
    _review_session_windows,
    _session_of_record,
    _session_rank,
)


def _cn(dt_str: str) -> datetime:
    """按北京时间解析（should_run_now / _review_session_for 用 naive 本地时间比较）。"""
    return datetime.strptime(dt_str, "%Y-%m-%d %H:%M")


class TestSessionRank:
    def test_ranks(self):
        assert _session_rank(REVIEW_SESSION_PRE_OPEN) == 1
        assert _session_rank(REVIEW_SESSION_POST_CLOSE) == 2
        # 未知 / 缺失按盘前，保证旧记录可被盘后升级覆盖
        assert _session_rank(None) == 1
        assert _session_rank("legacy_unknown") == 1

    def test_session_of_record(self):
        row = MagicMock()
        row.payload = json.dumps({"review_session": "post_close"})
        assert _session_of_record(row) == REVIEW_SESSION_POST_CLOSE
        row.payload = "{}"  # 旧记录无时点字段
        assert _session_of_record(row) == REVIEW_SESSION_PRE_OPEN
        row.payload = "not-json"
        assert _session_of_record(row) == REVIEW_SESSION_PRE_OPEN
        assert _session_of_record(None) is None


class TestReviewSessionFor:
    def test_pre_open_window(self):
        session, timing = _review_session_for(_cn("2026-12-16 08:30"))
        assert (session, timing) == (REVIEW_SESSION_PRE_OPEN, "in_window")

    def test_post_close_window(self):
        session, timing = _review_session_for(_cn("2026-12-16 15:30"))
        assert (session, timing) == (REVIEW_SESSION_POST_CLOSE, "in_window")

    def test_before_window(self):
        session, timing = _review_session_for(_cn("2026-12-16 07:30"))
        assert (session, timing) == (None, "before_window")

    def test_intraday_no_upgrade(self):
        # 盘前结束到盘后开始之间：不用半日数据覆盖盘前结论
        session, timing = _review_session_for(_cn("2026-12-16 11:00"))
        assert (session, timing) == (None, "intraday")

    def test_after_post_window_catchup(self, monkeypatch):
        monkeypatch.setenv("MARKET_REVIEW_CATCHUP_ENABLED", "true")
        session, timing = _review_session_for(_cn("2026-12-16 18:00"))
        assert (session, timing) == (REVIEW_SESSION_POST_CLOSE, "catchup")

    def test_windows_configurable(self, monkeypatch):
        monkeypatch.setenv("MARKET_REVIEW_POST_START_TIME", "16:00")
        windows = _review_session_windows()
        assert windows[REVIEW_SESSION_POST_CLOSE][0].hour == 16


class TestShouldRunNow:
    """用轻量替身服务注入 _get_by_date / is_market_open，隔离 DB 与交易日历。"""

    def _service(self, monkeypatch, existing_session):
        svc = MarketReviewService.__new__(MarketReviewService)
        monkeypatch.setattr(svc, "is_enabled", lambda: True)
        if existing_session is None:
            monkeypatch.setattr(svc, "_get_by_date", lambda d: None)
        else:
            row = MagicMock()
            row.payload = json.dumps({"review_session": existing_session})
            monkeypatch.setattr(svc, "_get_by_date", lambda d: row)
        # 打桩 trading_calendar.is_market_open（should_run_now 内部 import）
        import src.core.trading_calendar as cal

        monkeypatch.setattr(cal, "is_market_open", lambda *a, **k: True)
        return svc

    def test_fresh_day_pre_open_runs(self, monkeypatch):
        svc = self._service(monkeypatch, None)
        ok, reason = svc.should_run_now(now=_cn("2026-12-16 08:30"))
        assert ok and reason == "ready"

    def test_pre_open_twice_skipped(self, monkeypatch):
        svc = self._service(monkeypatch, REVIEW_SESSION_PRE_OPEN)
        ok, reason = svc.should_run_now(now=_cn("2026-12-16 08:35"))
        assert not ok and reason == "already_done"

    def test_post_close_upgrades_pre_open(self, monkeypatch):
        svc = self._service(monkeypatch, REVIEW_SESSION_PRE_OPEN)
        ok, reason = svc.should_run_now(now=_cn("2026-12-16 15:30"))
        assert ok and reason == "session_upgrade"

    def test_post_close_twice_skipped(self, monkeypatch):
        svc = self._service(monkeypatch, REVIEW_SESSION_POST_CLOSE)
        ok, reason = svc.should_run_now(now=_cn("2026-12-16 15:35"))
        assert not ok and reason == "already_done"

    def test_intraday_skipped_even_with_pre_open(self, monkeypatch):
        svc = self._service(monkeypatch, REVIEW_SESSION_PRE_OPEN)
        ok, reason = svc.should_run_now(now=_cn("2026-12-16 11:00"))
        assert not ok and reason == "intraday"

    def test_not_trading_day(self, monkeypatch):
        import src.core.trading_calendar as cal

        svc = self._service(monkeypatch, None)
        monkeypatch.setattr(cal, "is_market_open", lambda *a, **k: False)
        ok, reason = svc.should_run_now(now=_cn("2026-12-16 08:30"))
        assert not ok and reason == "not_trading_day"
