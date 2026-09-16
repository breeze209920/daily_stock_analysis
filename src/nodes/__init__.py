"""
分布式节点

节点类型:
- WebNode: Web 网关节点
- DataSyncNode: 数据同步节点
- MCPNode: MCP 服务节点
- InferenceNode: 分析智能体节点
- ListenerNode: 实时监听节点

注意：本包的 ``__init__`` 采用 PEP 562 惰性导出。
各节点模块会连带导入 Redis / Mongo / Milvus / LLM 整条运行栈，而下游经常
只需要包内某个轻量模块（例如统一因子注册表只依赖
``backtest_engine.factor_selection.factor_library``）。
急切 re-export 会让这类调用方被迫加载全部重依赖，因此改为按需加载。
"""

__all__ = [
    "BaseNode",
    "WebNode",
    "DataSyncNode",
    "MCPNode",
    "InferenceNode",
    "ListenerNode",
]

_LAZY_EXPORTS = {
    "BaseNode": "src.agent_core.base",
    "WebNode": "src.nodes.web.node",
    "DataSyncNode": "src.nodes.data_sync.node",
    "MCPNode": "src.nodes.mcp.node",
    "InferenceNode": "src.nodes.inference.node",
    "ListenerNode": "src.nodes.listener.node",
}


def __getattr__(name: str):
    module_path = _LAZY_EXPORTS.get(name)
    if module_path is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    import importlib

    value = getattr(importlib.import_module(module_path), name)
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()) | set(_LAZY_EXPORTS))
