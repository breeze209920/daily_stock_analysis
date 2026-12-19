# -*- coding: utf-8 -*-
"""LLM 因子自提自评原型测试（受限 DSL 安全 + 迭代闭环）。"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from src.core.factors.auto_factor import (
    AutoFactorResult,
    UnsafeExpressionError,
    compute_expression,
    run_auto_factor,
    validate_expression,
)
from src.core.factors.factor_evaluation import compute_forward_returns


def _single_df(n: int = 60, seed: int = 3) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    close = 20 + np.cumsum(rng.normal(0, 0.3, n))
    return pd.DataFrame(
        {
            "close": close,
            "high": close + np.abs(rng.normal(0, 0.2, n)),
            "low": close - np.abs(rng.normal(0, 0.2, n)),
            "open": close + rng.normal(0, 0.1, n),
            "vol": rng.integers(1000, 5000, n).astype(float),
        },
        index=pd.Index([f"2026{(i//28)+1:02d}{(i%28)+1:02d}" for i in range(n)], name="trade_date"),
    )


# --------------------------- DSL 安全 ---------------------------


def test_valid_expression_passes():
    assert validate_expression("ts_rank(close, 20) - ts_rank(close, 60)") is not None
    assert validate_expression("-1 * delta(close, 5)") is not None


@pytest.mark.parametrize(
    "expr",
    [
        "__import__('os').system('echo hack')",
        "close.__class__",
        "lambda x: x",
        "[x for x in close]",
        "close[0]",
        "eval('1')",
        "open('/etc/passwd').read()",
    ],
)
def test_unsafe_expression_rejected(expr):
    with pytest.raises(UnsafeExpressionError):
        validate_expression(expr)


def test_unknown_identifier_rejected():
    with pytest.raises(UnsafeExpressionError):
        validate_expression("my_secret_factor + 1")


def test_compute_expression_aligned_and_finite():
    df = _single_df()
    out = compute_expression("ts_rank(close, 20) - ts_rank(close, 5)", df)
    assert isinstance(out, pd.Series)
    assert out.index.equals(df.index)
    assert not np.isinf(out.dropna()).any()


def test_compute_expression_auto_fields():
    df = _single_df()
    # returns / vwap / vol 缺失字段应自动补齐
    out = compute_expression("ts_rank(returns, 10) + ts_rank(vwap, 10)", df[["close", "high", "low"]])
    assert out.notna().any()


# --------------------------- 迭代闭环 ---------------------------


def _panel_with_returns(n_dates=25, n_stocks=8):
    """构造宽表收盘价面板 + 与其对齐的前瞻收益（因子与收益有真实相关）。"""
    rng = np.random.default_rng(11)
    dates = pd.date_range("2026-01-01", periods=n_dates, freq="D")
    codes = [f"S{i}" for i in range(n_stocks)]
    # close 面板：每只股票带自己的动量
    data = {}
    for j, code in enumerate(codes):
        drift = 0.02 if j % 2 == 0 else -0.02
        data[code] = 10 * np.exp(np.cumsum(rng.normal(drift, 0.01, n_dates)))
    panel = pd.DataFrame(data, index=dates)
    fwd = compute_forward_returns(panel, periods=(5,))
    return panel, fwd


def test_run_auto_factor_with_mock_llm():
    panel, fwd = _panel_with_returns()
    calls = []

    def fake_llm(prompt: str) -> str:
        calls.append(prompt)
        # 第一轮给非法表达式，第二轮给合法表达式
        if len(calls) == 1:
            return "close.__class__"
        return "ts_rank(close, 10)"

    result = run_auto_factor(fake_llm, panel, fwd, max_iterations=2)
    assert result.iterations == 2
    assert len(result.proposals) == 2
    assert result.proposals[0].accepted is False
    assert "不安全" in result.proposals[0].error
    assert result.proposals[1].accepted in (True, False)  # 取决于 IC，表达式本身合法
    assert "反馈" in calls[-1]  # 第二轮 prompt 含反馈
    assert isinstance(result.summary(), str)


def test_scalar_constant_functions_do_not_crash():
    """标量常量作函数参数是合法 DSL，log/abs/sign 必须兼容标量，不能抛 AttributeError。"""
    df = _single_df()
    for expr in ("log(20)", "abs(-3)", "sign(-2)"):
        out = compute_expression(expr, df)
        assert isinstance(out, pd.Series)
        assert out.index.equals(df.index)


def test_runtime_error_expression_does_not_break_iteration_loop():
    """语法合法但运行时报错的表达式必须降级为拒绝，且后续轮次照常执行。

    回归背景：``ts_corr(close, 5, 3)`` 通过 DSL 白名单校验，但把标量 5 当序列
    传给 rolling.corr 会抛异常。修复前 run_auto_factor 整体崩溃，后续轮次不执行。
    """
    panel, fwd = _panel_with_returns()
    calls = []

    def flaky_llm(prompt: str) -> str:
        calls.append(prompt)
        if len(calls) == 1:
            return "ts_corr(close, 5, 3)"  # 语法合法，运行时崩溃
        return "ts_rank(close, 10)"

    result = run_auto_factor(flaky_llm, panel, fwd, max_iterations=3)
    # 闭环未被击穿：3 轮全部执行，3 条提案齐全
    assert result.iterations == 3
    assert len(calls) == 3
    assert len(result.proposals) == 3
    # 坏表达式被记为拒绝且带运行时错误信息
    assert result.proposals[0].accepted is False
    assert "求值失败" in result.proposals[0].error
    # 反馈确实写进下一轮 prompt
    assert "运行时求值失败" in calls[1]


def test_auto_factor_result_summary_empty():
    result = AutoFactorResult()
    assert "0 提案" in result.summary()


def test_max_iterations_zero_is_noop():
    panel, fwd = _panel_with_returns()
    result = run_auto_factor(lambda p: "ts_rank(close, 5)", panel, fwd, max_iterations=0)
    assert result.iterations == 0
    assert result.proposals == []
