# -*- coding: utf-8 -*-
"""用户策略沙箱的回归测试。

背景（2026-10-28）：策略引擎只做了进程隔离子进程 + 5s 超时，
``exec`` 的 builtins 里保留了原生的 ``getattr``，任意登录用户提交
``().__class__.__base__.__subclasses__()`` 即可拿到 ``os.system``，
等同于在 API 进程同 OS 用户下执行任意命令。
"""

import pytest

from src.stock_platform.strategy_engine import (
    StrategyEvaluationSession,
    StrategyExecutionError,
    _validate_strategy_code,
    execute_strategy_code,
)


@pytest.mark.parametrize(
    "code",
    [
        "x = ().__class__.__base__.__subclasses__()",
        "x = (1).__class__",
        "import os\nos.system('id')",
        "from os import system",
        "x = eval('1+1')",
        "x = open('/etc/passwd')",
        "x = globals()",
        "x = __import__('os')",
        "x = '{}'.format(1)",
        "x = '{0.__class__}'.format(())",
        "def evaluate(ctx):\n    return getattr(ctx, '__class__')",
    ],
)
def test_escape_patterns_are_rejected_before_spawn(code):
    with pytest.raises(StrategyExecutionError):
        _validate_strategy_code(code)


def test_session_rejects_before_spawning_child():
    code = "x = ().__class__.__base__"

    with pytest.raises(StrategyExecutionError):
        StrategyEvaluationSession(code=code)


def test_getattr_bypass_is_blocked_at_runtime():
    """字符串拼接可绕过静态校验，运行时 _safe_getattr 必须兜住。"""
    code = (
        "def evaluate(ctx):\n"
        "    name = '__cl' + 'ass__'\n"
        "    return getattr(ctx, name)\n"
    )

    with pytest.raises(StrategyExecutionError):
        execute_strategy_code(code=code, context={})


def test_public_attribute_access_is_still_allowed():
    code = (
        "def evaluate(ctx):\n"
        "    return {'action': 'hold', 'reason': ctx.get('reason', '')}\n"
    )

    signal = execute_strategy_code(code=code, context={"reason": "ok"})

    assert signal.action == "hold"
    assert signal.reason == "ok"


def test_valid_strategy_runs_in_child_process():
    code = (
        "def evaluate(ctx):\n"
        "    return {'action': 'buy', 'quantity': 100, 'reason': 'entry'}\n"
    )

    signal = execute_strategy_code(code=code, context={})

    assert signal.action == "buy"
    assert signal.quantity == 100.0
    assert signal.reason == "entry"
