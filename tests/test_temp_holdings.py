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
    return PlatformUserTempHoldingsService(database=fake_db), monkeypatch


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
