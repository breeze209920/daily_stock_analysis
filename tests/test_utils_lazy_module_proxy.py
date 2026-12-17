# -*- coding: utf-8 -*-
"""src.utils.lazy_module_proxy 的等价性测试。

锁定三件事：
1. 共享 resolver 的行为与原先内联实现逐字等价（命中导入/缓存、未命中 AttributeError 文案）；
2. lazy_dir 返回包全局与惰性键的排序并集；
3. 四个改用薄委托的包仍暴露顶层 __getattr__/__dir__，且能真实解析各自的惰性符号——
   这同时守住 test_phantom_imports 的惰性导出识别（其依赖顶层 def __getattr__）。
"""
from __future__ import annotations

import sys
import types

import pytest

from src.utils.lazy_module_proxy import lazy_dir, resolve_lazy_export


def test_resolve_lazy_export_imports_and_caches(monkeypatch):
    fake_module = types.ModuleType("fake_lazy_target")
    fake_module.Target = object()
    monkeypatch.setitem(sys.modules, "fake_lazy_target", fake_module)
    exports = {"Target": "fake_lazy_target"}
    module_globals: dict = {}

    first = resolve_lazy_export(exports, module_globals, "fake_pkg", "Target")
    assert first is fake_module.Target
    assert module_globals["Target"] is first


def test_resolve_lazy_export_missing_raises_identical_message():
    exports = {"Known": "some.module"}
    with pytest.raises(AttributeError) as exc:
        resolve_lazy_export(exports, {}, "my.pkg", "Unknown")
    assert str(exc.value) == "module 'my.pkg' has no attribute 'Unknown'"


def test_lazy_dir_returns_sorted_union():
    exports = {"Beta": "m.b", "Alpha": "m.a"}
    module_globals = {"Eager": 1, "Alpha": "already cached"}
    assert lazy_dir(exports, module_globals) == ["Alpha", "Beta", "Eager"]


LAZY_PACKAGES = [
    "src.nodes",
    "src.nodes.backtest_engine",
    "src.nodes.backtest_engine.factor_selection",
    "src.services.quant",
]


@pytest.mark.parametrize("module_name", LAZY_PACKAGES)
def test_lazy_packages_expose_top_level_getattr_and_dir(module_name):
    import importlib

    mod = importlib.import_module(module_name)
    assert callable(getattr(mod, "__getattr__", None))
    assert callable(getattr(mod, "__dir__", None))
    # 惰性键必须出现在 __dir__ 中（守卫与实际可发现性双重锁定）。
    listing = mod.__dir__()
    for key in mod._LAZY_EXPORTS:
        assert key in listing


@pytest.mark.parametrize(
    ("module_name", "symbol"),
    [
        ("src.nodes", "BaseNode"),
        ("src.nodes.backtest_engine", "FactorData"),
        ("src.nodes.backtest_engine.factor_selection", "FactorEngine"),
        ("src.services.quant", "MarketRegimeService"),
    ],
)
def test_lazy_packages_resolve_real_symbol(module_name, symbol):
    import importlib

    mod = importlib.import_module(module_name)
    value = getattr(mod, symbol)  # 触发 PEP 562 惰性解析
    assert value is not None
    # 解析后应缓存到包全局，第二次访问不再走 __getattr__。
    assert symbol in vars(mod)
