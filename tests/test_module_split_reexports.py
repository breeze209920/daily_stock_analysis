# -*- coding: utf-8 -*-
"""P2-1 守卫：大文件按职责拆分后，原模块必须原样 re-export 子模块的全部名称。

拆分只做「移动 + re-export」，既有 ``from src.storage import X`` /
``from data_provider.base import X`` 等 import 路径与对象身份都不能变。
本测试解析原模块的 ``from ... import (...)`` 块，逐个断言 ``hasattr`` 且
``getattr(原模块, name) is getattr(子模块, name)``；新增拆分按同样方式登记即可。
"""

from __future__ import annotations

import ast
import importlib
import pathlib

import pytest

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]

#: (原模块, 子模块, 原模块源文件, import 语句的 module 字段)
SPLIT_PAIRS = [
    (
        "src.core.config_registry",
        "src.core.config_registry_data",
        "src/core/config_registry.py",
        "src.core.config_registry_data",
    ),
    (
        "src.storage",
        "src.db.orm_models",
        "src/storage.py",
        "src.db.orm_models",
    ),
    (
        "src.analyzer",
        "src.analyzer_helpers",
        "src/analyzer.py",
        "src.analyzer_helpers",
    ),
    (
        "data_provider.base",
        "data_provider.base_helpers",
        "data_provider/base.py",
        "base_helpers",
    ),
]


def _reexport_names(source_file: str, module_field: str) -> list[str]:
    tree = ast.parse((REPO_ROOT / source_file).read_text(encoding="utf-8"))
    names: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module == module_field:
            names.extend(alias.name for alias in node.names)
    return names


@pytest.mark.parametrize(
    "parent_name,child_name,source_file,module_field",
    SPLIT_PAIRS,
    ids=[pair[0] for pair in SPLIT_PAIRS],
)
def test_split_reexports_keep_identity(
    parent_name: str, child_name: str, source_file: str, module_field: str
) -> None:
    parent = importlib.import_module(parent_name)
    child = importlib.import_module(child_name)
    names = _reexport_names(source_file, module_field)
    assert names, f"{source_file} 未找到 from {module_field} import 的 re-export 块"
    for name in names:
        assert hasattr(parent, name), f"{parent_name} 缺少 re-export 名称 {name}"
        assert getattr(parent, name) is getattr(child, name), (
            f"{parent_name}.{name} 与 {child_name}.{name} 不是同一对象"
        )


def _imports_inside_type_checking(tree: ast.Module) -> set[int]:
    """返回位于 ``if TYPE_CHECKING:`` 块内的 import 节点 id 集合（仅注解用途，允许）。"""
    allowed: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.If) and isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING":
            for sub in ast.walk(node):
                if isinstance(sub, (ast.Import, ast.ImportFrom)):
                    allowed.add(id(sub))
    return allowed


def test_split_children_do_not_import_parent() -> None:
    """子模块不得在运行时反向 import 自己的原模块（否则形成循环依赖；TYPE_CHECKING 注解例外）。"""
    for parent_name, child_name, _, _ in SPLIT_PAIRS:
        child_file = REPO_ROOT / (child_name.replace(".", "/") + ".py")
        tree = ast.parse(child_file.read_text(encoding="utf-8-sig"))
        allowed = _imports_inside_type_checking(tree)
        for node in ast.walk(tree):
            if id(node) in allowed:
                continue
            if isinstance(node, ast.ImportFrom) and node.module == parent_name:
                raise AssertionError(
                    f"{child_name} 反向导入了 {node.module}（第 {node.lineno} 行）"
                )
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name == parent_name:
                        raise AssertionError(f"{child_name} 反向 import 了 {alias.name}")


def test_legacy_import_paths_still_work() -> None:
    """关键历史 import 路径冒烟（拆分前已存在的调用方）。"""
    from data_provider.base import (  # noqa: F401
        DataFetchError,
        DataSourceUnavailableError,
        RateLimitError,
        normalize_stock_code,
    )
    from src.analyzer import (  # noqa: F401
        AnalysisResult,
        GeminiAnalyzer,
        apply_placeholder_fill,
        check_content_integrity,
        fill_price_position_if_needed,
        stabilize_decision_with_structure,
    )
    from src.core.config_registry import (  # noqa: F401
        build_schema_response,
        get_category_definitions,
        get_field_definition,
        get_registered_field_keys,
    )
    from src.storage import (  # noqa: F401
        Base,
        DatabaseManager,
        DatabaseSchemaMigration,
        StockDaily,
        get_db,
        pool_code_key,
        utc_naive_now,
    )
