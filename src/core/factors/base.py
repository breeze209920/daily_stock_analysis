# -*- coding: utf-8 -*-
"""
=========================================================
因子提供者抽象基类 (Base Factor Provider)
=========================================================
"""

import abc
import logging
from typing import Any, Dict
import pandas as pd

logger = logging.getLogger(__name__)


class BaseFactorProvider(abc.ABC):
    """因子提供者抽象基类。"""

    name: str = "base_factor"
    category: str = "general"

    @abc.abstractmethod
    def compute(self, df: pd.DataFrame, **kwargs: Any) -> Dict[str, Any]:
        """
        计算因子特征并返回字典。
        Args:
            df: 包含 open, high, low, close, volume 等列的行情数据
        Returns:
            Dict[str, Any]: 计算出的因子特征字典
        """
        raise NotImplementedError
