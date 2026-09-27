# -*- coding: utf-8 -*-
"""
单元测试：系统化对账与红利防御选股测试
"""

import pytest
import pandas as pd
import numpy as np
from fastapi.testclient import TestClient

from server import app
from src.services.live_market_audit_service import LiveMarketAuditService
from src.services.market_scan_service import _dividend_filter, _yaogu_filter, _steady_filter


def test_dividend_filter_picks_low_drawdown_and_low_vol():
    """测试红利防御选股过滤逻辑"""
    candidates = [
        {
            "code": "601088",
            "name": "中国神华",
            "price": 46.0,
            "ma60": 44.0,
            "volatility30": 0.085,
            "max_drawdown_20": 4.2,
            "score": 75.0,
            "vol_ratio": 1.5,
            "turnover_cross": "正常",
            "features": ["技术指标优异"],
        },
        {
            "code": "000001",
            "name": "高回撤标的",
            "price": 10.0,
            "ma60": 12.0,
            "volatility30": 0.25,
            "max_drawdown_20": 18.0,  # 回撤过大
            "score": 50.0,
            "vol_ratio": 0.8,
            "turnover_cross": "正常",
            "features": [],
        },
    ]
    picks = _dividend_filter(candidates)
    assert len(picks) == 1
    assert picks[0]["code"] == "601088"
    assert "🛡️ 红利防御" in picks[0]["pick_labels"]
    assert "🔒 极低回撤" in picks[0]["pick_labels"]


def test_live_market_audit_service_structure():
    """测试实盘对账服务输出契约结构"""
    audit_svc = LiveMarketAuditService()
    # 使用少量样本测试对账流水线
    mini_basket = [
        {"code": "601088", "name": "中国神华", "sector": "煤炭高股息"},
        {"code": "600030", "name": "中信证券", "sector": "头部券商"},
    ]
    res = audit_svc.run_reconciliation(basket=mini_basket)
    assert "total_samples" in res
    assert "alignment_rate_pct" in res
    assert "results" in res
    assert len(res["results"]) == 2
    for r in res["results"]:
        assert "aligned" in r
        assert "checks" in r
        assert "pred_3d_pct" in r


def test_reconciliation_api_endpoint():
    """测试 /api/v1/reconciliation/live-audit 路由端点"""
    from unittest.mock import patch
    # AuthMiddleware 先看平台多用户身份闸门 _platform_auth_enabled()（读 config.stock_platform_enabled，
    # 默认 True），因此只 patch is_auth_enabled 时请求仍会被判为 platform_unauthorized 而 401。
    with patch("src.auth.is_auth_enabled", return_value=False), \
         patch("api.middlewares.auth.is_auth_enabled", return_value=False), \
         patch("api.middlewares.auth._platform_auth_enabled", return_value=False):
        client = TestClient(app)
        resp = client.get("/api/v1/reconciliation/live-audit")
        assert resp.status_code == 200
        data = resp.json()
        assert "total_samples" in data
        assert "alignment_rate_pct" in data
