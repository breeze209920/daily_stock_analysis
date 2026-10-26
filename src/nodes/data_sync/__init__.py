"""
数据同步节点

职责:
- 定时同步股票基础数据
- 定时同步日线数据
- 定时同步新闻资讯
- 数据清洗与标准化
"""

__all__ = ["DataSyncNode"]


def __getattr__(name: str):
    """惰性导出 ``DataSyncNode``。

    本包的子模块（如 ``collectors.news.hot_news``）会被资讯接口直接引用，
    而 ``node.py`` 会拉起 ``src.agent_core`` 整条链（约 2s）。用 PEP 562
    惰性导出，既保留 ``from src.nodes.data_sync import DataSyncNode`` 的写法，
    又不让「只取新闻源」的调用方背上节点依赖。
    """
    if name == "DataSyncNode":
        from .node import DataSyncNode

        return DataSyncNode
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
