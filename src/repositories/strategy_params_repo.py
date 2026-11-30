import logging
from typing import Dict

from sqlalchemy import select

from src.storage import DatabaseManager, StrategyParams

logger = logging.getLogger(__name__)

class StrategyParamsRepo:
    """
    策略参数仓库：处理所有阈值、量化参数的动态获取。
    带有内存缓存以防频繁查表。
    """
    _cache: Dict[str, Dict[str, float]] = {}

    @classmethod
    def get_param(cls, strategy_name: str, param_key: str, default_value: float) -> float:
        """获取单个参数的值。优先内存，再查库，无库则返回并持久化默认值"""
        if strategy_name in cls._cache and param_key in cls._cache[strategy_name]:
            return cls._cache[strategy_name][param_key]
            
        try:
            db = DatabaseManager.get_instance()
            with db.get_session() as session:
                param = session.execute(
                    select(StrategyParams)
                    .where(StrategyParams.strategy_name == strategy_name)
                    .where(StrategyParams.param_key == param_key)
                ).scalar_one_or_none()
                
                if param is not None:
                    cls._cache.setdefault(strategy_name, {})[param_key] = float(param.param_value)
                    return cls._cache[strategy_name][param_key]
                
                # 如果没有，作为种子数据插入
                new_param = StrategyParams(
                    strategy_name=strategy_name,
                    param_key=param_key,
                    param_value=default_value,
                    description=f"Auto-generated default for {strategy_name}.{param_key}"
                )
                session.add(new_param)
                session.commit()
                cls._cache.setdefault(strategy_name, {})[param_key] = default_value
                return default_value
                
        except Exception as e:  # noqa: BLE001 - DB 边界降级（审计 H3 第二批）
            logger.warning(f"Failed to fetch param {strategy_name}.{param_key}: {e}. Using fallback {default_value}", exc_info=True)
            return default_value

    @classmethod
    def reload_cache(cls):
        """重新加载所有参数缓存"""
        cls._cache.clear()

