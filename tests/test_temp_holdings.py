# -*- coding: utf-8 -*-
"""每日强度前5临时持仓服务单测：生成 / 确认 / 跨日失效 / 重生成 / 幂等。

用内存 SQLite + 假 PlatformUserDatabaseManager，mock 交易日与强度榜数据源，
不依赖真实台账与平台用户库。
"""
from __future__ import annotations

from contextlib import contextmanager

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from src.stock_platform import temp_holdings as th
from src.stock_platform.temp_holdings import (
    STATUS_CONFIRMED,
    STATUS_EXPIRED,
    STATUS_IGNORED,
    STATUS_PENDING,
    PlatformUserTempHoldingsService,
    UserDailyCandidate,
)


class FakeUserDB:
    """最小化的 per-user DB 管理器：内存 SQLite，建表，提供 session/transaction。"""

    def __init__(self):
        self.engine = create_engine("sqlite:///:memory:", future=True)
        th.UserDataBase.metadata.create_all(self.engine)
        self.factory = sessionmaker(bind=self.engine, expire_on_commit=False)

    def session(self, user_id):
        return self.factory()

    @contextmanager
    def transaction(self, user_id, *, immediate=False):
        s = self.factory()
        try:
            yield s
            s.commit()
        except Exception:
            s.rollback()
            raise
        finally:
            s.close()


# 假强度榜：5 只候选
def _gainer(code, name, score, lc, *, high, low, close, op, expected):
    """构造一只带选股决策字段的假榜单行。"""
    return {
        "stock_code": code, "stock_name": name, "composite_score": score,
        "low_to_close_pct": lc, "open": op, "high": high, "low": low, "close": close,
        "expected_pct": expected, "fill_prob": 0.34, "prob_up": 68.8,
        "amplitude_pct": 9.9, "range_low": low * 0.9, "range_high": high * 1.1,
        "low_to_close_adj_pct": round(lc * 0.4, 2), "engine_tier": "kronos",
        "recent_accuracy": {"verified": 3, "grades": {"精准": 1, "标准": 1}},
    }


FAKE_GAINERS = [
    _gainer("300820", "英杰电气", 99.8, 8.83, high=61.29, low=55.63, close=60.54, op=56.71, expected=4.85),
    _gainer("600673", "东阳光", 99.4, 9.30, high=20.10, low=18.20, close=19.80, op=18.50, expected=5.12),
    _gainer("300139", "晓程科技", 99.1, 5.84, high=15.60, low=14.50, close=15.20, op=14.70, expected=3.30),
    _gainer("603803", "瑞斯康达", 98.5, 5.37, high=12.30, low=11.60, close=12.00, op=11.70, expected=2.90),
    _gainer("000526", "学大教育", 98.4, 6.04, high=42.10, low=39.80, close=41.50, op=40.00, expected=3.85),
]


class FakePortfolioService:
    """内存版真实持仓记账器：记录 buy trade 与删除，供联动测试断言，不碰主库。"""

    def __init__(self, *, fail_record=False):
        self.trades = {}
        self._seq = 1000
        self.fail_record = fail_record

    def list_accounts(self, include_inactive=False):
        return [{"id": 7, "name": "测试账户", "is_active": True}]

    def record_trade(self, **kwargs):
        if self.fail_record:
            raise RuntimeError("主库不可用")
        self._seq += 1
        self.trades[self._seq] = dict(kwargs)
        return {"id": self._seq}

    def delete_trade_event(self, trade_id):
        return self.trades.pop(int(trade_id), None) is not None


@pytest.fixture
def service(monkeypatch):
    fake_db = FakeUserDB()
    monkeypatch.setattr(th, "_effective_trade_date", lambda: "2026-12-15")
    # 屏蔽同步事件（无 hub 环境）
    monkeypatch.setattr(
        PlatformUserTempHoldingsService, "_publish", lambda self, uid: None
    )
    import src.services.ledger_four_price_rank as rank_mod

    def fake_rank(*, limit, basis, accuracy):
        assert basis == "composite" and accuracy == "high" and limit == 5
        return {"target_date": "2026-12-16", "gainers": FAKE_GAINERS}

    monkeypatch.setattr(rank_mod, "rank", fake_rank)
    monkeypatch.setattr(
        rank_mod, "resolve_universe", lambda: {"target_date": "2026-12-16"}
    )
    fake_portfolio = FakePortfolioService()
    return PlatformUserTempHoldingsService(
        database=fake_db, portfolio_service=fake_portfolio
    ), monkeypatch


def test_generate_then_idempotent(service):
    svc, _ = service
    r1 = svc.ensure_today(1)
    assert r1["generated"] == 5
    assert len(r1["items"]) == 5
    assert all(i["status"] == STATUS_PENDING for i in r1["items"])
    assert all(i["compositeScore"] > 0 for i in r1["items"])
    # 选股决策字段已落库（HLC + 入手信号）
    top = r1["items"][0]
    assert top["predHigh"] == 61.29 and top["predLow"] == 55.63 and top["predClose"] == 60.54
    assert top["expectedPct"] == 4.85 and top["probUp"] == 68.8 and top["fillProb"] == 0.34
    assert top["engineTier"] == "kronos"
    # 再次调用不重复生成
    r2 = svc.ensure_today(1)
    assert r2["generated"] == 0
    assert len(r2["items"]) == 5
    assert r2["items"][0]["predClose"] == 60.54  # 回填不覆盖已有值


def test_pending_candidates_follow_target_date_change(service):
    """同一自然交易日内台账目标日推进：未确认候选换快照，已确认行保持原决策。"""
    svc, monkeypatch = service
    svc.ensure_today(1)
    svc.confirm(1, "300820", 10000.0, 1000)

    import src.services.ledger_four_price_rank as rank_mod

    next_day = [
        _gainer("300820", "英杰电气", 97.1, 7.1, high=62.10, low=56.10,
                close=61.10, op=57.10, expected=5.20),
        _gainer("600673", "东阳光", 99.4, 9.30, high=21.10, low=19.20,
                close=20.80, op=19.50, expected=5.42),
        *FAKE_GAINERS[2:],
    ]
    monkeypatch.setattr(rank_mod, "rank", lambda *, limit, basis, accuracy: {
        "target_date": "2026-12-17", "gainers": next_day,
    })
    monkeypatch.setattr(rank_mod, "resolve_universe", lambda: {"target_date": "2026-12-17"})

    result = svc.ensure_today(1)
    pending = next(i for i in result["items"] if i["code"] == "300820" and i["status"] == STATUS_CONFIRMED)
    # 已确认行是用户当时的决策依据，不能被新目标日覆盖
    assert pending["targetDate"] == "2026-12-16"
    assert pending["predClose"] == 60.54

    fresh = [i for i in result["items"] if i["status"] == STATUS_PENDING]
    assert len(fresh) == 4
    # 其余未确认行要整体切到新目标日，不能混着旧四价
    assert {i["targetDate"] for i in fresh} == {"2026-12-17"}
    assert all(i["predClose"] is not None for i in fresh)
    refreshed = next(i for i in fresh if i["code"] == "600673")
    assert refreshed["predClose"] == 20.80 and refreshed["expectedPct"] == 5.42


def test_backfill_decision_fields_keeps_confirmed_status(service):
    """老库场景：决策字段缺失的行被回填，但 confirmed 状态/金额不被改动。"""
    svc, _ = service
    svc.ensure_today(1)
    svc.confirm(1, "300820", 10000.0, 1000)
    # 模拟老库：抹掉首行的决策字段
    with svc.db.transaction(1) as s:
        row = s.scalar(
            select(UserDailyCandidate).where(UserDailyCandidate.code == "300820")
        )
        row.pred_high = None
        row.expected_pct = None
    # 再次 ensure_today 应回填，且不改变 confirmed
    r = svc.ensure_today(1)
    assert r["generated"] == 0
    backfilled = next(i for i in r["items"] if i["code"] == "300820")
    assert backfilled["predHigh"] == 61.29 and backfilled["expectedPct"] == 4.85
    assert backfilled["status"] == STATUS_CONFIRMED and backfilled["amount"] == 10000.0


def test_confirm_undo_ignore(service):
    svc, _ = service
    svc.ensure_today(1)
    item = svc.confirm(1, "300820", 10000.0, 1000)
    assert item["status"] == STATUS_CONFIRMED
    assert item["amount"] == 10000.0 and item["quantity"] == 1000
    # 已确认后再次 confirm 返回 None（不可重复）
    assert svc.confirm(1, "300820", 1, 1) is None
    # 撤销恢复 pending
    undone = svc.undo_confirm(1, "300820")
    assert undone["status"] == STATUS_PENDING and undone["amount"] is None
    # 忽略
    ignored = svc.ignore(1, "600673")
    assert ignored["status"] == STATUS_IGNORED


def test_confirm_links_real_holding_at_avg_price(service):
    """确认按计划均价（金额/股数）写入真实持仓，并落关联字段。"""
    svc, _ = service
    svc.ensure_today(1)
    item = svc.confirm(1, "300820", 10000.0, 800)  # 均价 12.50
    assert item["realLinkStatus"] == "linked"
    assert item["realTradeId"] is not None
    assert item["realAccountId"] == 7
    fake_pf = svc._get_portfolio_service()
    trade = fake_pf.trades[item["realTradeId"]]
    assert trade["symbol"] == "300820"
    assert trade["side"] == "buy"
    assert trade["quantity"] == 800
    assert abs(trade["price"] - 12.5) < 1e-9
    assert trade["account_id"] == 7


def test_undo_removes_real_holding(service):
    """撤销恢复 pending，并删除对应那笔真实持仓；二次撤销不重复删。"""
    svc, _ = service
    svc.ensure_today(1)
    item = svc.confirm(1, "300139", 5000.0, 500)
    trade_id = item["realTradeId"]
    fake_pf = svc._get_portfolio_service()
    assert trade_id in fake_pf.trades
    undone = svc.undo_confirm(1, "300139")
    assert undone["status"] == STATUS_PENDING
    assert undone["realTradeId"] is None and undone["realLinkStatus"] == "none"
    assert trade_id not in fake_pf.trades
    # 二次撤销返回 None，不误删其它 trade
    assert svc.undo_confirm(1, "300139") is None


def test_confirm_degrades_when_portfolio_fails(monkeypatch):
    """真实持仓登记失败时降级为仅标记，不阻断确认。"""
    fake_db = FakeUserDB()
    monkeypatch.setattr(th, "_effective_trade_date", lambda: "2026-12-15")
    monkeypatch.setattr(PlatformUserTempHoldingsService, "_publish", lambda self, uid: None)
    import src.services.ledger_four_price_rank as rank_mod

    monkeypatch.setattr(
        rank_mod, "rank",
        lambda *, limit, basis, accuracy: {"target_date": "2026-12-16", "gainers": FAKE_GAINERS},
    )
    svc = PlatformUserTempHoldingsService(
        database=fake_db, portfolio_service=FakePortfolioService(fail_record=True)
    )
    svc.ensure_today(1)
    item = svc.confirm(1, "300820", 10000.0, 1000)
    assert item["status"] == STATUS_CONFIRMED
    assert item["realLinkStatus"] == "failed"
    assert item["realTradeId"] is None
    assert "失败" in item["note"]


def test_get_by_code(service):
    """中控详情页按代码定位候选。"""
    svc, _ = service
    svc.ensure_today(1)
    found = svc.get_by_code(1, "300820")
    assert found is not None and found["code"] == "300820"
    assert svc.get_by_code(1, "999999") is None


def test_cross_day_expire_and_regenerate(service):
    svc, mp = service
    svc.ensure_today(1)  # 2026-12-15 生成 5 只
    svc.confirm(1, "300820", 10000.0, 1000)  # 确认 1 只
    svc.ignore(1, "600673")  # 忽略 1 只

    # 推进到下一交易日
    mp.setattr(th, "_effective_trade_date", lambda: "2026-12-16")
    r = svc.ensure_today(1)
    assert r["tradeDate"] == "2026-12-16"
    assert r["generated"] == 5
    assert len(r["items"]) == 5
    # 昨日 3 只未确认（300139/603803/000526）失效
    assert r["expired"] == 3

    # 已确认的跨日保留
    confirmed = svc.confirmed_holdings(1)
    assert any(c["code"] == "300820" and c["tradeDate"] == "2026-12-15" for c in confirmed)
    # 历史含失效 + 忽略
    history = svc.history(1)
    codes_status = {(h["code"], h["status"]) for h in history}
    assert ("300139", STATUS_EXPIRED) in codes_status
    assert ("600673", STATUS_IGNORED) in codes_status


def test_invalid_amount_rejected(service):
    svc, _ = service
    svc.ensure_today(1)
    with pytest.raises(ValueError):
        svc.confirm(1, "300820", 0, 1000)
    with pytest.raises(ValueError):
        svc.confirm(1, "300820", 1000, -5)


def test_effective_trade_date_natural_calendar(monkeypatch):
    """自然交易日口径：交易日 0 点起即当日；周末沿用最近交易日（不等收盘）。"""
    import datetime as _dt

    class _FrozenDate(_dt.date):
        _frozen = _dt.date.today()

        @classmethod
        def today(cls):
            return cls._frozen

    monkeypatch.setattr(th, "date", _FrozenDate)
    cases = [
        (_dt.date(2026, 12, 16), "2026-12-16"),  # 交易日当天
        (_dt.date(2026, 12, 17), "2026-12-17"),  # 次日交易日凌晨即算当日
        (_dt.date(2026, 12, 19), "2026-12-18"),  # 周六 -> 周五
        (_dt.date(2026, 12, 20), "2026-12-18"),  # 周日 -> 周五
        (_dt.date(2026, 12, 21), "2026-12-21"),  # 周一交易日当天
    ]
    for frozen, expected in cases:
        _FrozenDate._frozen = frozen
        assert th._effective_trade_date() == expected, (frozen, expected)

