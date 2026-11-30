import json
import logging
from functools import wraps
from typing import Any, Callable

logger = logging.getLogger(__name__)


def _redis_manager():
    """延迟导入 agent_core 的 redis_manager。

    顶层导入会把整条 ``src.agent_core`` 链拖进 API 启动（约 2s），
    而缓存装饰器只有在真正处理带缓存的请求时才需要它。
    """
    from src.agent_core.managers import redis_manager

    return redis_manager


def api_cache(expire: int = 60):
    """
    Decorator to cache FastAPI endpoint responses in Redis.
    Uses function name and arguments as cache key.
    """
    def decorator(func: Callable) -> Callable:
        @wraps(func)
        async def wrapper(*args, **kwargs) -> Any:
            redis_manager = _redis_manager()
            redis_unavailable = False
            if not getattr(redis_manager, "is_initialized", False):
                try:
                    await redis_manager.initialize()
                except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第九批）
                    logger.warning(f"Redis not initialized and failed to init: {e}")
                    redis_unavailable = True

            # Execute outside the Redis exception handler so its connection error is
            # not attached as __context__ to the endpoint's real exception.
            if redis_unavailable:
                import inspect
                if inspect.iscoroutinefunction(func):
                    return await func(*args, **kwargs)
                return func(*args, **kwargs)

            # Generate cache key based on function name and args
            key_parts = [func.__name__]
            if args:
                key_parts.extend([str(a) for a in args])
            if kwargs:
                key_parts.extend([f"{k}={v}" for k, v in sorted(kwargs.items())])

            cache_key = f"api_cache:{':'.join(key_parts)}"

            try:
                if hasattr(redis_manager, "redis") and redis_manager.redis:
                    cached = await redis_manager.redis.get(cache_key)
                    if cached:
                        return json.loads(cached)
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第九批）
                logger.warning(f"Cache read failed for {cache_key}: {e}")

            # Execute function
            import inspect
            if inspect.iscoroutinefunction(func):
                result = await func(*args, **kwargs)
            else:
                result = func(*args, **kwargs)
            try:
                if hasattr(redis_manager, "redis") and redis_manager.redis:
                    await redis_manager.redis.setex(cache_key, expire, json.dumps(result))
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第九批）
                logger.warning(f"Cache write failed for {cache_key}: {e}")

            return result
        return wrapper
    return decorator
