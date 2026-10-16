# -*- coding: utf-8 -*-
"""``GeminiAnalyzer.batch_analyze`` 的逐只隔离语义。

回归：循环内原先直接 ``result = self.analyze(context)``，没有任何 try/except。而
``analyze()`` 的 try 是「准备阶段之后」才开始的（``_get_runtime_config`` /
``_get_analysis_system_prompt`` 都在它之前），所以单只标的抛出的异常会终止**整批**，
后续标的全部拿不到结果。
"""

import time
from unittest.mock import MagicMock

import pytest

from src.analyzer import AnalysisResult, GeminiAnalyzer


def _ok_result(code: str) -> AnalysisResult:
    return AnalysisResult(
        code=code,
        name=f"股票{code}",
        sentiment_score=60,
        trend_prediction="看多",
        operation_advice="买入",
        success=True,
    )


def test_one_stock_failure_does_not_abort_the_batch(monkeypatch: pytest.MonkeyPatch) -> None:
    """单只标的抛异常时只跳过它自己，后续标的仍必须被分析。"""
    monkeypatch.setattr(time, "sleep", lambda *_: None)

    analyzer = GeminiAnalyzer.__new__(GeminiAnalyzer)
    calls: list = []

    def _analyze(context):
        code = context["code"]
        calls.append(code)
        if code == "000002":
            raise RuntimeError("prepare stage blew up")
        return _ok_result(code)

    analyzer.analyze = MagicMock(side_effect=_analyze)

    contexts = [
        {"code": "000001", "stock_name": "平安银行"},
        {"code": "000002", "stock_name": "万科A"},
        {"code": "000003", "stock_name": "国农科技"},
    ]
    results = analyzer.batch_analyze(contexts)

    assert calls == ["000001", "000002", "000003"], "抛异常后没有继续分析后续标的"
    assert len(results) == 3, "结果条数与入参不一致"
    assert [item.success for item in results] == [True, False, True]

    failed = results[1]
    assert failed.code == "000002"
    assert failed.name == "万科A"
    assert "RuntimeError" in (failed.error_message or "")
    # 失败占位不得被下游误读成看空信号
    assert failed.sentiment_score == 50
    assert failed.trend_prediction == "震荡"
    assert failed.operation_advice == "持有"
