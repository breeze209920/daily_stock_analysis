# -*- coding: utf-8 -*-
"""数据层标的池单测：五维评分 / 噪音剔除 / 幂等生成 / 老库补列。

用内存 SQLite + 假 PlatformUserDatabaseManager，mock 交易日与强度榜数据源，
不依赖真实台账与平台用户库。
"""
from __future__ import annotations

from contextlib import contextmanager

import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import sessionmaker

from src.stock_platform import candidate_pool as cp
from src.stock_platform.candidate_pool import (
    WEIGHTS,
    PlatformUserCandidatePoolService,
    noise_check,
    score_item,
)


class FakeUserDB:
    def __init__(self):
        self.engine = create_engine("sqlite:///:memory:", future=True)
        cp.UserDataBase.metadata.create_all(self.engine)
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


def _gainer(code, name, score, *, close=30.0, prob=68.0, fill=0.34,
            amp=9.0, exp=4.0, lc=6.0, rel=90.0, verified=3, accurate=66.7):
    return {
        "stock_code": code, "stock_name": name,
        "composite_score": score, "close": close, "expected_close": close,
        "prob_up": prob, "fill_prob": fill, "amplitude_pct": amp,
        "expected_pct": exp, "low_to_close_pct": lc,
        "rel_strength_pct": rel, "pct_prev_close": score,
        "high": close * 1.05, "low": close * 0.95,
        "recent_accuracy": {"verified": verified, "grades": {"精准": 1, "标准": 1}}
                           if verified else None,
    }


@pytest.fixture
def svc(monkeypatch):
    db = FakeUserDB()
    monkeypatch.setattr(cp, "_effective_trade_date", lambda: "2026-12-15")
    payload = {
        "target_date": "2026-12-16",
        "gainers": [
            _gainer("300820", "英杰电气", 99.8),
            _gainer("600673", "东阳光", 99.4),
            _gainer("000001", "平安银行", 98.0),
            _gainer("300139", "*ST晓程", 97.5),          # ST → 剔除
            _gainer("603803", "瑞斯康达", 97.0, amp=25.0),  # 振幅过大 → 剔除
            _gainer("000526", "学大教育", 96.5, prob=3.0),  # 方向概率过低 → 剔除
        ],
    }
    import src.services.ledger_four_price_rank as rank_mod
    monkeypatch.setattr(rank_mod, "rank", lambda **kw: payload)
    return PlatformUserCandidatePoolService(database=db)


# ---- 纯函数：评分 ----
def test_weights_sum_to_one():
    assert abs(sum(WEIGHTS.values()) - 1.0) < 1e-9


def test_score_item_dimensions_and_total():
    s = score_item(_gainer("300820", "英杰电气", 99.8))
    assert set(s["dimensions"]) == set(WEIGHTS)
    # 预测强度 ≈ composite 99.8；质量 = 66.7×(3/3)=66.7
    assert s["dimensions"]["prediction"] == pytest.approx(99.8, abs=0.01)
    assert s["dimensions"]["quality"] == pytest.approx(66.7, abs=0.1)
    expected_total = sum(s["dimensions"][k] * WEIGHTS[k] for k in WEIGHTS)
    assert s["total"] == pytest.approx(round(expected_total, 2), abs=0.01)
    assert len(s["reasons"]) >= 1


def test_score_missing_fields_zero_no_crash():
    s = score_item({"stock_code": "000000", "composite_score": None,
                    "recent_accuracy": None})
    assert s["total"] >= 0
    assert all(v >= 0 for v in s["dimensions"].values())


def test_score_momentum_fallback_to_pct_prev_close():
    # rank() 实测：rel_strength_pct 不存在，pct_prev_close 才是现成百分位字段
    item = _gainer("300820", "英杰电气", 90.0, rel=0.0)  # rel 缺失/0
    item.pop("rel_strength_pct")
    item["pct_prev_close"] = 88.5
    s = score_item(item)
    assert s["dimensions"]["momentum"] == pytest.approx(88.5, abs=0.01)


# ---- 纯函数：噪音剔除 ----
def test_noise_check_rules():
    assert noise_check(_gainer("300820", "英杰电气", 99))[0] is True
    assert noise_check(_gainer("300139", "*ST晓程", 99)) == (False, "ST/退市风险")
    assert noise_check(_gainer("603803", "瑞斯康达", 99, amp=25)) == (False, "振幅过大")
    assert noise_check(_gainer("000526", "学大教育", 99, prob=3)) == (False, "方向概率过低")
    assert noise_check(_gainer("abc", "错位", 99)) == (False, "非个股代码")


# ---- 服务：生成 / 幂等 / 剔除落库 ----
def test_ensure_today_generates_and_excludes(svc):
    r = svc.ensure_today(1)
    assert r["generated"] == 6
    assert r["kept"] == 3
    assert r["excluded"] == 3
    assert r["errorCode"] is None
    by_code = {i["code"]: i for i in r["items"]}
    assert by_code["300820"]["kept"] is True
    assert by_code["300820"]["strengthScore"] > 0
    assert by_code["300139"]["kept"] is False
    assert by_code["300139"]["excludedReason"] == "ST/退市风险"
    assert by_code["603803"]["excludedReason"] == "振幅过大"
    assert by_code["000526"]["excludedReason"] == "方向概率过低"


def test_ensure_today_idempotent(svc):
    r1 = svc.ensure_today(1)
    r2 = svc.ensure_today(1)
    assert r1["generated"] == 6
    assert r2["generated"] == 0
    assert len(r2["items"]) == 6


def test_refresh_rebuilds(svc):
    svc.ensure_today(1)
    r = svc.refresh(1)
    assert r["generated"] == 6
    assert len(r["items"]) == 6


# ---- 老库补列 ----
def test_ensure_columns_adds_missing(monkeypatch):
    eng = create_engine("sqlite:///:memory:", future=True)
    with eng.begin() as c:
        c.execute(text("CREATE TABLE user_candidate_pool (id INTEGER PRIMARY KEY, trade_date TEXT)"))
    cols_before = {x["name"] for x in inspect(eng).get_columns("user_candidate_pool")}
    cp._ensure_columns(eng)
    cols_after = {x["name"] for x in inspect(eng).get_columns("user_candidate_pool")}
    assert "strength_score" not in cols_before
    assert "strength_score" in cols_after
    assert "dimensions" in cols_after
    # 幂等
    cp._ensure_columns(eng)
