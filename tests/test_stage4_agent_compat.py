# -*- coding: utf-8 -*-
"""阶段 4 agent 兼容门面测试。"""
from __future__ import annotations

import warnings

import pytest

from src.agent import compat


@pytest.mark.parametrize("name", [
    "settings", "BaseManager", "BaseCollector", "BaseTool", "ToolResult",
    "NodeType", "TaskStatus", "AnalysisResult", "mongo_manager",
    "data_source_manager", "redis_manager", "settings",
])
def test_facade_resolves_core_symbols(name):
    assert getattr(compat, name) is not None


def test_legacy_alias_emits_deprecation_warning():
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        getattr(compat, "config_manager")
    assert any(w.category is DeprecationWarning for w in caught)


def test_unknown_attribute_raises():
    with pytest.raises(AttributeError):
        compat.__getattr__("does_not_exist")


def test_import_guard_detects_direct_core_import(tmp_path):
    good = tmp_path / "good.py"
    good.write_text("from src.agent.compat import mongo_manager\n", encoding="utf-8")
    bad = tmp_path / "bad.py"
    bad.write_text("from src.agent_core.managers import mongo_manager\n", encoding="utf-8")
    offenders = compat.assert_no_new_agent_core_import([good, bad])
    assert offenders == [str(bad)]


# ── 门面完整性（阶段 4 存量收敛前置）：全部导出均可解析且无 deprecated 副作用 ──
@pytest.mark.parametrize("name", [
    "StrategyType", "StrategyAlert", "StrategySubscription", "MarketSnapshot",
    "AnalysisConflict", "ConfidenceScore", "MCPToolCall", "ReasoningStep",
    "RoundSummary", "StockAnalysisState", "StructuredSummary", "SupplementaryData",
    "TraceContextFilter", "trace_filter", "AKShareAdapter", "BaoStockAdapter",
    "TushareAdapter", "AsyncDataSourceAdapter", "DSAFetcherAdapter",
    "DataSourceManager", "get_mongo_manager", "PromptManager",
    "is_non_retryable_llm_error", "LLMService", "llm_service",
    "ReportGenerator", "ReportType", "load_or_create_jwt_secret",
    "jwt_secret_problem", "reset_settings_cache",
])
def test_complete_facade_resolves_new_symbols(name):
    assert getattr(compat, name) is not None


def test_complete_facade_symbols_match_core_source():
    """门面解析出的对象与其提供模块中的对象为同一实例（零行为差异）。"""
    import importlib

    checks = {
        "settings": "src.agent_core.settings",
        "BaseManager": "src.agent_core.base",
        "NodeType": "src.agent_core.protocols",
        "StrategyType": "src.agent_core.protocols",
        "mongo_manager": "src.agent_core.managers",
        "get_mongo_manager": "src.agent_core.managers.mongo_manager",
        "DataSourceManager": "src.agent_core.managers",
        "PromptManager": "src.agent_core.managers.prompt_manager",
        "LLMService": "src.agent_core.legacy_llm.service",
        "ReportGenerator": "src.agent_core.report_generator",
        "load_or_create_jwt_secret": "src.agent_core.settings",
    }
    for name, module_name in checks.items():
        module = importlib.import_module(module_name)
        assert getattr(compat, name) is getattr(module, name), name


def test_facade_covers_all_agent_core_external_symbols():
    """门面覆盖集合应包含当前所有外部文件从 agent_core 导入的符号。

    少数未覆盖符号（如 setup_logging 来自不存在的 src.agent_core.logging）为
    既有函数内延迟导入，不纳入门面契约。
    """
    import ast
    from pathlib import Path

    # setup_logging: 既有损坏引用（来源模块不存在），非门面职责
    # node: tests/test_agent_node_lifecycle.py 的模块别名 `base import node as node_module`，
    #       属模块级别名而非符号导出，门面以符号方式无法覆盖
    excluded = {"setup_logging", "node"}
    covered = set(compat.__all__)
    missing = set()
    for root in ("src", "api", "scripts", "tests"):
        for path in Path(root).rglob("*.py"):
            if str(path).startswith("src/agent_core") or str(path).startswith("src\\agent_core"):
                continue  # agent_core 内部自引用不属外部契约
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"))
            except (SyntaxError, UnicodeDecodeError):
                continue
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("src.agent_core"):
                    for alias in node.names:
                        if alias.name != "*" and alias.name not in covered and alias.name not in excluded:
                            missing.add(alias.name)
    assert missing == set(), f"门面缺失符号: {sorted(missing)}"
