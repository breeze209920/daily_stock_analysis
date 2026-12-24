# -*- coding: utf-8 -*-
"""Agent 公共兼容门面（阶段 4 冻结层）。

``src.agent`` 与 ``src.agent_core`` 两套体系短期无法一次性合并（104 个文件
直接引用 core，73 个引用新 agent）。本模块提供**单一、稳定的导入门面**：

- 新代码只从 ``src.agent.compat`` 导入核心基础设施符号；
- 旧 ``src.agent_core.*`` 引用保持可用，但不再作为新增代码的推荐路径；
- 门面使用惰性 ``__getattr__``，不会在导入时拉起重型 LLM/DB 依赖。

迁移策略：冻结新增引用 → 新模块统一走门面 → 按文件分批替换存量 import。

当前门面已覆盖 ``agent_core`` 全部对外符号（含 protocols / adapters / factories /
legacy_llm / report_generator），新代码可 100% 通过本门面访问，无需再直接引用
``src.agent_core.*``。存量调用方暂保持旧路径（功能等价、零加载时序风险），
后续可在独立专项中按文件分批收敛；``assert_no_new_agent_core_import`` 守卫用于
阻止新增直接引用。
"""
from __future__ import annotations

import warnings
from typing import Any, Dict, Tuple

# 符号 → (提供模块, 是否 deprecated 别名)
_EXPORTS: Dict[str, Tuple[str, bool]] = {
    # settings / base
    "settings": ("src.agent_core.settings", False),
    "Settings": ("src.agent_core.settings", False),
    "BaseManager": ("src.agent_core.base", False),
    "BaseNode": ("src.agent_core.base", False),
    "BaseTool": ("src.agent_core.base", False),
    "BaseCollector": ("src.agent_core.base", False),
    "BaseTask": ("src.agent_core.base", False),
    "BaseGenerator": ("src.agent_core.base", False),
    "ToolResult": ("src.agent_core.base", False),
    "ScheduledJob": ("src.agent_core.base", False),
    # protocols
    "NodeType": ("src.agent_core.protocols", False),
    "TaskType": ("src.agent_core.protocols", False),
    "TaskStatus": ("src.agent_core.protocols", False),
    "SignalType": ("src.agent_core.protocols", False),
    "NodeInfo": ("src.agent_core.protocols", False),
    "AgentTask": ("src.agent_core.protocols", False),
    "AgentResponse": ("src.agent_core.protocols", False),
    "TaskProgress": ("src.agent_core.protocols", False),
    "AnalysisResult": ("src.agent_core.protocols", False),
    "ToolRequest": ("src.agent_core.protocols", False),
    "ToolResponse": ("src.agent_core.protocols", False),
    # protocols（存量引用补齐，令门面成为完整单一入口）
    "StrategyType": ("src.agent_core.protocols", False),
    "StrategyAlert": ("src.agent_core.protocols", False),
    "StrategySubscription": ("src.agent_core.protocols", False),
    "MarketSnapshot": ("src.agent_core.protocols", False),
    "AnalysisConflict": ("src.agent_core.protocols", False),
    "ConfidenceScore": ("src.agent_core.protocols", False),
    "MCPToolCall": ("src.agent_core.protocols", False),
    "ReasoningStep": ("src.agent_core.protocols", False),
    "RoundSummary": ("src.agent_core.protocols", False),
    "StockAnalysisState": ("src.agent_core.protocols", False),
    "StructuredSummary": ("src.agent_core.protocols", False),
    "SupplementaryData": ("src.agent_core.protocols", False),
    # base.node（存量引用补齐）
    "TraceContextFilter": ("src.agent_core.base.node", False),
    "trace_filter": ("src.agent_core.base.node", False),
    # adapters（存量引用补齐）
    "AKShareAdapter": ("src.agent_core.adapters", False),
    "BaoStockAdapter": ("src.agent_core.adapters", False),
    "TushareAdapter": ("src.agent_core.adapters", False),
    "AsyncDataSourceAdapter": ("src.agent_core.adapters", False),
    "DSAFetcherAdapter": ("src.agent_core.adapters.dsa_adapter", False),
    # managers（存量引用补齐：工厂函数与类）
    "DataSourceManager": ("src.agent_core.managers", False),
    "get_mongo_manager": ("src.agent_core.managers.mongo_manager", False),
    "PromptManager": ("src.agent_core.managers.prompt_manager", False),
    "is_non_retryable_llm_error": ("src.agent_core.managers.llm_manager", False),
    # legacy_llm / report_generator / settings（存量引用补齐）
    "LLMService": ("src.agent_core.legacy_llm.service", False),
    "llm_service": ("src.agent_core.legacy_llm", False),
    "ReportGenerator": ("src.agent_core.report_generator", False),
    "ReportType": ("src.agent_core.report_generator", False),
    "load_or_create_jwt_secret": ("src.agent_core.settings", False),
    "jwt_secret_problem": ("src.agent_core.settings", False),
    "reset_settings_cache": ("src.agent_core.settings", False),
    # managers（单例与类）
    "redis_manager": ("src.agent_core.managers", False),
    "mongo_manager": ("src.agent_core.managers", False),
    "llm_manager": ("src.agent_core.managers", False),
    "milvus_manager": ("src.agent_core.managers", False),
    "analysis_manager": ("src.agent_core.managers", False),
    "theme_manager": ("src.agent_core.managers", False),
    "prompt_manager": ("src.agent_core.managers", False),
    "notification_manager": ("src.agent_core.managers", False),
    "data_source_manager": ("src.agent_core.managers", False),
    "config_manager": ("src.agent_core.legacy_config", True),
    "initialize_all_managers": ("src.agent_core.managers", False),
    "shutdown_all_managers": ("src.agent_core.managers", True),
    "health_check_all": ("src.agent_core.managers", True),
    # 遗留别名（可选导入，缺失时 AttributeError）
    "rpc_manager": ("src.agent_core.rpc", True),
    "RPCServer": ("src.agent_core.rpc", True),
    "RPCClient": ("src.agent_core.rpc", True),
}

# 子模块门面：外部测试/工具需要整个 managers 模块（如打桩 _probe_all_managers），
# 通过门面统一导出，避免新增 `from src.agent_core import managers` 破坏契约守卫。
_SUBMODULES = {"managers": "src.agent_core.managers"}

__all__ = sorted(set(_EXPORTS) | set(_SUBMODULES))


def __getattr__(name: str) -> Any:
    submodule = _SUBMODULES.get(name)
    if submodule is not None:
        import importlib

        return importlib.import_module(submodule)
    spec = _EXPORTS.get(name)
    if spec is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, deprecated = spec
    if deprecated:
        warnings.warn(
            f"src.agent.compat.{name} is a legacy alias; prefer the non-deprecated facade symbols",
            DeprecationWarning,
            stacklevel=2,
        )
    import importlib

    module = importlib.import_module(module_name)
    if not hasattr(module, name):
        raise AttributeError(f"{module_name} has no attribute {name!r}")
    return getattr(module, name)


def assert_no_new_agent_core_import(paths) -> list[str]:
    """静态守卫：返回新增/修改文件中直接 import ``src.agent_core`` 的路径。

    迁移期允许存量文件继续使用旧路径，但新落地文件应统一走 ``src.agent.compat``。
    ``paths`` 为可迭代的文件路径（通常来自 git diff --name-only）。
    """
    import ast
    from pathlib import Path

    offenders = []
    for raw in paths:
        path = Path(raw)
        if path.suffix != ".py" or not path.is_file():
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for node in ast.walk(tree):
            target = None
            if isinstance(node, ast.ImportFrom) and node.module:
                target = node.module
            elif isinstance(node, ast.Import):
                target = next((a.name for a in node.names if a.name.startswith("src.agent_core")), None)
            if target and target.startswith("src.agent_core"):
                offenders.append(str(path))
                break
    return sorted(set(offenders))
