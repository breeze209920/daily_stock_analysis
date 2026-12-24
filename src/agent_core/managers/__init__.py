"""
资源管理器 (单例模式)

所有外部服务必须通过全局 Manager 单例访问。
禁止在业务代码中直接 import 外部库。

Example:
    from src.agent_core.managers import data_source_manager
    
    # 确保已初始化 (在 main.py lifespan 中完成)
    data = await data_source_manager.get_daily("000001.SZ")
    
使用规范:
    1. 导入: from src.agent_core.managers import redis_manager, mongo_manager, ...
    2. 初始化: 在 main.py 的 lifespan 中按依赖顺序调用 await xxx_manager.initialize()
    3. 调用: 直接使用全局单例的方法
"""

import asyncio
import time

from src.agent_core.base import BaseManager

from .analysis_manager import AnalysisManager, MarketCycle, analysis_manager
from .data_source_manager import DataSourceManager, data_source_manager
from .llm_manager import LLMManager, llm_manager
from .milvus_manager import MilvusManager, milvus_manager
from .mongo_manager import MongoManager, mongo_manager
from .notification_manager import NotificationManager, notification_manager
from .prompt_manager import PromptManager, prompt_manager
from .redis_manager import RedisManager, redis_manager
from .theme_manager import ThemeManager, ThemeStatus, theme_manager

__all__ = [
    # 基类
    "BaseManager",
    # Manager 类 (用于类型标注)
    "RedisManager",
    "MongoManager",
    "LLMManager",
    "MilvusManager",
    "AnalysisManager",
    "MarketCycle",
    "ThemeManager",
    "ThemeStatus",
    "PromptManager",
    "NotificationManager",
    "DataSourceManager",
    # 全局单例 (推荐使用)
    "redis_manager",
    "mongo_manager",
    "llm_manager",
    "milvus_manager",
    "analysis_manager",
    "theme_manager",
    "prompt_manager",
    "notification_manager",
    "data_source_manager",
]


async def initialize_all_managers() -> None:
    """
    按依赖顺序初始化所有管理器
    
    初始化顺序:
    1. Redis (基础设施)
    2. MongoDB (基础设施)
    3. DataSource (统一数据源管理)
    4. LLM (AI 服务)
    5. Milvus (向量数据库)
    6. Prompt (提示词管理)
    7. Notification (通知服务)
    """
    await redis_manager.initialize()
    await mongo_manager.initialize()
    await data_source_manager.initialize()
    await llm_manager.initialize()
    await milvus_manager.initialize()
    await prompt_manager.initialize()
    await notification_manager.initialize()


async def shutdown_all_managers() -> None:
    """关闭所有管理器"""
    await notification_manager.shutdown()
    await prompt_manager.shutdown()
    await milvus_manager.shutdown()
    await llm_manager.shutdown()
    await data_source_manager.shutdown()
    await mongo_manager.shutdown()
    await redis_manager.shutdown()


# 依赖探针短 TTL 缓存：并发探测时避免 N 个请求同时触发 6 路外部健康检查
# （Mongo/Redis 不可用时每路都可能等待超时），并让 singleflight 只放行一次真实探测。
# 用 monotonic 时钟避免系统时间调整影响；TTL 内返回上一次快照，过期后自动刷新。
_HEALTH_CACHE_TTL_SEC = 5.0
_health_cache: dict = {"expires": 0.0, "components": None}
_health_lock = asyncio.Lock()


async def health_check_all(*, use_cache: bool = True) -> dict[str, bool]:
    """检查所有管理器健康状态（带短 TTL 缓存 + singleflight）。

    探测失败不会被缓存成「健康」：异常直接向上传播，由调用方（如
    ``/health/dependencies``）转为 degraded/503，避免观测面与真实状态分裂。
    """
    if not use_cache:
        return await _probe_all_managers()

    now = time.monotonic()
    cached = _health_cache["components"]
    if cached is not None and now < _health_cache["expires"]:
        return dict(cached)

    async with _health_lock:
        now = time.monotonic()
        cached = _health_cache["components"]
        if cached is not None and now < _health_cache["expires"]:
            return dict(cached)
        components = await _probe_all_managers()
        _health_cache["components"] = dict(components)
        _health_cache["expires"] = time.monotonic() + _HEALTH_CACHE_TTL_SEC
        return dict(components)


# 单路依赖探针超时（秒）：此前 6 路串行 await，Redis/Mongo 不可达时选路超时
# 叠加导致 /health/dependencies 冷启动实测 2.1–4.0s；并发化后整体耗时由最慢一路
# 决定，再用单路超时兜底，避免任一挂起依赖拖垮探针。
_HEALTH_PROBE_TIMEOUT_SEC = 1.5


async def _probe_one(name: str) -> tuple[str, bool]:
    probes = {
        "redis": redis_manager.health_check,
        "mongo": mongo_manager.health_check,
        "data_source": data_source_manager.health_check,
        "llm": llm_manager.health_check,
        "milvus": milvus_manager.health_check,
        "notification": notification_manager.health_check,
    }
    try:
        ok = await asyncio.wait_for(probes[name](), timeout=_HEALTH_PROBE_TIMEOUT_SEC)
        return name, bool(ok)
    except Exception:  # noqa: BLE001 - 探针失败/超时统一收敛为 False
        return name, False


async def _probe_all_managers() -> dict[str, bool]:
    names = ("redis", "mongo", "data_source", "llm", "milvus", "notification")
    pairs = await asyncio.gather(*(_probe_one(name) for name in names))
    return dict(pairs)
