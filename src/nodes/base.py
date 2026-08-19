"""
节点基类（收敛：与 src/agent_core/base/node.py 逐字节相同，改为从规范位置导入）
"""

from src.agent_core.base.node import BaseNode, TraceContextFilter, trace_filter

__all__ = ["BaseNode", "TraceContextFilter", "trace_filter"]
