# -*- coding: utf-8 -*-
"""公共池预热风控旁路：结果标记与参数透传的回归护栏。

动机（2026-11-04）：公共池缺口 89 只全部被风控硬拦（66 只市值 < 10 亿、6 只疑似停牌、
13 只 ST/退市），覆盖率卡在 98.3%。预热需要「风控拒绝也出报告 + 明确标记 risk_blocked」，
同时 API 用户触发的正常分析必须保持原有「风控命中即终止」的契约。
"""
from typing import Any, Dict

from src.analyzer import AnalysisResult
from src.core.pipeline import StockAnalysisPipeline


def _make_result(**kwargs) -> AnalysisResult:
    base: Dict[str, Any] = dict(
        code="920030",
        name="德众汽车",
        sentiment_score=45,
        trend_prediction="震荡",
        operation_advice="观望",
    )
    base.update(kwargs)
    return AnalysisResult(**base)


def test_bypass_note_marks_result_and_appends_reason():
    result = _make_result(risk_warning="注意流动性")
    marked = StockAnalysisPipeline._apply_risk_bypass_note(
        object(), result, "触发行情规则: 市值过低 (7.51亿 < 10亿)"
    )

    assert marked is result
    assert result.risk_blocked is True
    assert "市值过低" in (result.risk_blocked_reason or "")
    assert "【风控旁路】" in result.risk_warning
    assert "注意流动性" in result.risk_warning
    assert "不作为交易依据" in result.risk_warning


def test_bypass_note_is_noop_without_reason():
    result = _make_result(risk_warning="")
    marked = StockAnalysisPipeline._apply_risk_bypass_note(object(), result, None)

    assert marked is result
    assert result.risk_blocked is False
    assert result.risk_warning == ""


def test_bypass_note_handles_empty_result():
    assert StockAnalysisPipeline._apply_risk_bypass_note(object(), None, "原因") is None


def test_analysis_result_defaults_and_dict_contain_risk_blocked():
    result = _make_result()

    assert result.risk_blocked is False
    assert result.risk_blocked_reason is None
    payload = result.to_dict()
    assert payload["risk_blocked"] is False
    assert payload["risk_blocked_reason"] is None


def test_pool_warmup_forwards_risk_bypass(monkeypatch):
    """脚本必须把 --risk-bypass 透传到 AnalysisService.analyze_stock。"""
    from scripts import pool_report_warmup

    captured: Dict[str, Any] = {}

    class _FakeService:
        def analyze_stock(self, **kwargs):
            captured.update(kwargs)
            return {"stock_code": kwargs["stock_code"]}

    monkeypatch.setattr(
        "src.services.analysis_service.AnalysisService",
        _FakeService,
    )

    assert pool_report_warmup._analyze_one(
        "920030", query_source="pool_warmup_ext", risk_bypass=True
    ) is True
    assert captured["risk_bypass"] is True
    assert captured["stock_code"] == "920030"


def test_pool_warmup_defaults_to_no_bypass(monkeypatch):
    from scripts import pool_report_warmup

    captured: Dict[str, Any] = {}

    class _FakeService:
        def analyze_stock(self, **kwargs):
            captured.update(kwargs)
            return {"stock_code": kwargs["stock_code"]}

    monkeypatch.setattr(
        "src.services.analysis_service.AnalysisService",
        _FakeService,
    )

    assert pool_report_warmup._analyze_one("600519", query_source="pool_warmup_ext") is True
    assert captured["risk_bypass"] is False
