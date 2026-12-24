# -*- coding: utf-8 -*-
"""涨停梯队 ``_calc_limit_up_ladder`` 的逐字段表征快照网（P1-4 拆分前置）。

背景：``ShortTermReviewService._calc_limit_up_ladder`` 是 440 行的巨型函数，
内部含 6 个嵌套 helper（_num / _seal_time / _score / _hist_prior /
_factor_multiplier / _limit_up_prob），报告 P1-4 要求「先补逐字段表征快照网，
再拆巨型函数」。本测试在**不改任何生产代码**的前提下，用固定校准表与固定
因子拟合锁定该函数在多个典型输入下的**完整逐字段输出表征**，作为后续
纯等价拆分的回归基线：任何拆分只要能让本快照网全绿，即可证明零行为偏差。

隔离：monkeypatch 掉 load_promotion_calibration / load_factor_fit 与
LIMIT_UP_PROMOTION_MIN_SAMPLES，确保快照不依赖磁盘上的实时标定文件、
拟合台账或环境变量漂移。
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pytest

from src.services import short_term_review_service as svc

_GOLDEN = Path(__file__).parent / "fixtures" / "limit_up_ladder_characterization.json"

# 固定历史晋级率标定表：覆盖 1~4 板及细档，保证先验与降级口径完全确定。
_CALIB = {
    "generated_at": "2026-01-01T00:00:00",
    "events": 18893,
    "overall_rate_pct": 18.5,
    "by_height": {
        "1": {"n": 8000, "rate_pct": 22.0},
        "2": {"n": 2231, "rate_pct": 30.2},
        "3": {"n": 900, "rate_pct": 40.0},
        "4": {"n": 400, "rate_pct": 50.0},
    },
    "by_height_turnover": {
        "2|<2": {"n": 329, "rate_pct": 58.4},
        "3|3-15": {"n": 210, "rate_pct": 45.0},
    },
}


@pytest.fixture(autouse=True)
def _isolate_external_state(monkeypatch):
    monkeypatch.setattr(svc, "load_promotion_calibration", lambda: _CALIB)
    monkeypatch.setattr(svc, "load_factor_fit", lambda: {"factors": {}})
    monkeypatch.setenv("LIMIT_UP_PROMOTION_MIN_SAMPLES", "30")


def _rows():
    """构造覆盖首板/连板/炸板回封/板块合力/高位板的涨停池。"""
    zt = pd.DataFrame([
        {"代码": "600001", "名称": "甲", "连板数": 2, "最新价": 10.0, "所属行业": "半导体",
         "封板资金": 1e8, "流通市值": 1e9, "首次封板时间": 92500, "最后封板时间": 92500,
         "炸板次数": 0, "换手率": 1.5, "涨停统计": "2/2", "涨跌幅": 10.0, "成交额": 2e8},
        {"代码": "600002", "名称": "乙", "连板数": 2, "最新价": 20.0, "所属行业": "半导体",
         "封板资金": 1e7, "流通市值": 1e9, "首次封板时间": 143000, "最后封板时间": 143500,
         "炸板次数": 3, "换手率": 25.0, "涨停统计": "2/2", "涨跌幅": 10.0, "成交额": 3e8},
        {"代码": "000001", "名称": "丙", "连板数": 1, "最新价": 5.0, "所属行业": "医药",
         "封板资金": 5e7, "流通市值": 5e8, "首次封板时间": 100000, "最后封板时间": 100000,
         "炸板次数": 0, "换手率": 8.0, "涨停统计": "1/1", "涨跌幅": 10.0, "成交额": 1e8},
        {"代码": "300001", "名称": "丁", "连板数": 4, "最新价": 30.0, "所属行业": "半导体",
         "封板资金": 2e8, "流通市值": 2e9, "首次封板时间": 93000, "最后封板时间": 93000,
         "炸板次数": 1, "换手率": 6.0, "涨停统计": "4/5", "涨跌幅": 20.0, "成交额": 5e8},
    ])
    prev = pd.DataFrame([
        {"代码": "600001", "昨日连板数": 1, "名称": "甲", "涨跌幅": 10.0, "振幅": 10.0},
        {"代码": "600002", "昨日连板数": 3, "名称": "乙", "涨跌幅": 9.0, "振幅": 12.0},
        {"代码": "000001", "昨日连板数": 1, "名称": "丙", "涨跌幅": 10.0, "振幅": 11.0},
    ])
    return {"limit_up": zt, "prev_limit_up": prev}


def _normalize(result):
    """JSON 规范化，便于逐字段稳定比对（NaN/Inf 转 None/字符串）。"""
    return json.loads(json.dumps(result, sort_keys=True, ensure_ascii=False, default=str))


def test_empty_input_fail_open():
    """空涨停池走 fail-open 分支，逐字段锁定返回骨架。"""
    result = svc.ShortTermReviewService()._calc_limit_up_ladder({})
    assert _normalize(result) == {
        "max_continuous_limit": 0,
        "ladder": {},
        "gaps": [],
        "top_stocks": [],
    }


def test_full_ladder_matches_golden_characterization():
    """混合场景完整输出必须与 golden 快照逐字段一致（拆分零行为偏差基线）。"""
    result = _normalize(svc.ShortTermReviewService()._calc_limit_up_ladder(_rows()))
    expected = json.loads(_GOLDEN.read_text(encoding="utf-8"))
    assert result == expected


def test_full_ladder_key_field_characterization():
    """对 golden 中的关键表征字段做可读性断言，便于拆分时快速定位偏差。"""
    result = _normalize(svc.ShortTermReviewService()._calc_limit_up_ladder(_rows()))

    assert set(result.keys()) == {
        "max_continuous_limit", "ladder", "gaps", "top_stocks",
        "board_stocks", "board_stats", "promotion_stats",
        "limit_up_prob_note", "yesterday_high_pos_tracking",
    }
    assert result["max_continuous_limit"] == 4
    assert result["ladder"] == {"1": 1, "2": 2, "4": 1}
    assert result["gaps"] == [3]
    assert result["board_stats"] == {
        "total": 4, "first_board": 1, "continuous": 3, "resealed": 1,
    }
    assert result["promotion_stats"] == [
        {"from_board": 1, "total": 2, "promoted": 1, "rate_pct": 50.0},
        {"from_board": 3, "total": 1, "promoted": 0, "rate_pct": 0.0},
    ]
    assert result["top_stocks"] == [
        {"代码": "300001", "名称": "丁", "连板数": 4, "所属行业": "半导体"},
    ]
    assert result["yesterday_high_pos_tracking"] == [
        {"代码": "600002", "名称": "乙", "昨日连板数": 3, "涨跌幅": 9.0, "振幅": 12.0},
    ]

    board = {r["code"]: r for r in result["board_stocks"]}
    assert [r["code"] for r in result["board_stocks"]] == [
        "600001", "000001", "300001", "600002",
    ]

    # 600001：早盘强封 + 厚封单 + 缩量 2 板细档先验 + 板块合力
    b1 = board["600001"]
    assert b1["board_type"] == "连板"
    assert b1["first_seal_time"] == "09:25:00"
    assert b1["seal_strength_pct"] == 10.0
    assert b1["sector_zt_count"] == 3
    assert b1["promote_score"] == 92.0
    assert b1["promote_level"] == "高"
    assert b1["limit_up_prob_base"] == 58.4
    assert b1["limit_up_prob_prior"] == "height_turnover"
    assert b1["limit_up_prob"] is not None and 0 < b1["limit_up_prob"] < 100

    # 600002：尾盘封板 + 薄封单 + 炸板 3 次回封
    b2 = board["600002"]
    assert b2["first_seal_time"] == "14:30:00"
    assert b2["last_seal_time"] == "14:35:00"
    assert b2["broken_count"] == 3
    assert b2["resealed"] is True
    assert b2["promote_level"] == "中"
    assert b2["limit_up_prob_base"] == 30.2

    # 000001：首板，基准分与首板说明
    b3 = board["000001"]
    assert b3["board_count"] == 1
    assert b3["board_type"] == "首板"
    assert "首板，次日看承接与板块延续" in b3["promote_reasons"]
    assert b3["limit_up_prob_base"] == 22.0

    # 300001：4 板高位，炸板未回封 + 近 5 日 4 次涨停
    b4 = board["300001"]
    assert b4["board_count"] == 4
    assert any("近 5 日 4 次涨停" in r for r in b4["promote_reasons"])
    assert any("炸板 1 次未回封" in r for r in b4["promote_reasons"])
    assert b4["limit_up_prob_base"] == 50.0


def test_determinism_same_input_same_output():
    """同一输入连续两次调用输出逐字节一致（拆分不得引入随机性）。"""
    a = _normalize(svc.ShortTermReviewService()._calc_limit_up_ladder(_rows()))
    b = _normalize(svc.ShortTermReviewService()._calc_limit_up_ladder(_rows()))
    assert a == b


def test_missing_calibration_falls_back_to_pool_rate(monkeypatch):
    """标定表缺失时降级到当日全池晋级率，锁定降级口径表征。"""
    monkeypatch.setattr(svc, "load_promotion_calibration", lambda: {})
    result = _normalize(svc.ShortTermReviewService()._calc_limit_up_ladder(_rows()))
    board = {r["code"]: r for r in result["board_stocks"]}
    for code in ("600001", "600002", "000001", "300001"):
        assert isinstance(board[code]["limit_up_prob_base"], (int, float))
        assert board[code]["limit_up_prob_prior"] == "pool_fallback"
