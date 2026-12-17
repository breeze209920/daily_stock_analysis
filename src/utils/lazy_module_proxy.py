"""PEP 562 惰性导出代理的共享实现。

四个包级 ``__init__.py``（``nodes`` / ``backtest_engine`` / ``factor_selection`` /
``services.quant``）的 ``__getattr__`` 与 ``__dir__`` 实现逐字相同：都按
``_LAZY_EXPORTS``（符号名 → 模块路径）惰性导入、缓存到包全局。此处提供单一实现。

**为何各包仍保留顶层 ``def __getattr__`` 作为薄委托**：静态守卫
``tests/test_phantom_imports.py`` 通过"目标模块是否存在顶层 ``__getattr__`` 定义"
来识别 PEP 562 惰性导出；若把定义整个搬到本模块，守卫会把惰性符号误报为幻影导入。
薄委托既消除重复实现，又维持守卫可识别性。

**为何在函数内局部 import**：这些包的 ``__init__`` 刻意保持零副作用（惰性加载正是为了
避免包初始化阶段拉起 Redis/Mongo/LLM 整条重依赖栈），顶层 import 会破坏该意图。
"""
from __future__ import annotations

from typing import Any, Mapping


def resolve_lazy_export(
    exports: Mapping[str, str],
    module_globals: dict[str, Any],
    module_name: str,
    name: str,
) -> Any:
    """解析一个惰性导出：命中则导入目标模块、取符号、缓存到包全局并返回。

    未命中时抛出与内联实现完全相同的 ``AttributeError`` 文案。
    """
    module_path = exports.get(name)
    if module_path is None:
        raise AttributeError(f"module {module_name!r} has no attribute {name!r}")
    import importlib

    value = getattr(importlib.import_module(module_path), name)
    module_globals[name] = value
    return value


def lazy_dir(exports: Mapping[str, str], module_globals: dict[str, Any]) -> list[str]:
    """PEP 562 ``__dir__`` 的共享实现：合并包全局与惰性导出键并排序。"""
    return sorted(set(module_globals) | set(exports))
