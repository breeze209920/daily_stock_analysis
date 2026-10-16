# -*- coding: utf-8 -*-
"""
单元测试：全链路权重评分涨跌趋势日志服务
"""

import pytest

from src.services.weight_trend_log_service import WeightTrendLogService


@pytest.fixture
def service():
    return WeightTrendLogService()


def test_get_logs_all(service):
    """测试获取全量权重日志"""
    res = service.get_logs()
    assert res["total_count"] > 0
    assert len(res["logs"]) > 0
    assert res["active_alert"] is not None
    assert "一鸣食品" in res["active_alert"]["stock_name"]
    assert res["active_alert"]["profit_pct"] == 10.00


def test_filter_by_stock_code(service):
    """测试按股票代码筛选"""
    res = service.get_logs(stock_code="605179")
    assert res["total_count"] > 0
    assert all(log["stock_code"] == "605179" for log in res["logs"])


def test_filter_by_alerts_only(service):
    """测试仅过滤含预警日志"""
    res = service.get_logs(only_alerts=True)
    assert res["total_count"] > 0
    assert all(log["alert_title"] is not None for log in res["logs"])
