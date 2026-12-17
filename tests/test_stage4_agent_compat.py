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
