# -*- coding: utf-8 -*-
"""
=========================================================
因子提供者抽象基类 (Base Factor Provider)
=========================================================
"""

import abc
import logging
from typing import Any, Dict, List, Tuple

import pandas as pd

logger = logging.getLogger(__name__)


class BaseFactorProvider(abc.ABC):
    """因子提供者抽象基类。

    除 ``compute`` 外，子类应覆盖下列声明式元数据：它们会被
    ``src/core/factors/registry.py`` 投影为 FactorSpec，并真正参与
    「必需字段校验」与「回溯窗口计算」；未覆盖时按基类默认值注册。
    """

    name: str = "base_factor"
    category: str = "general"
    display_name: str = "基础因子"
    description: str = "未声明描述的基础因子提供者"
    required_fields: Tuple[str, ...] = ("close",)
    lookback_days: int = 0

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


def merge_factor_payloads(*payloads: Dict[str, Any]) -> Dict[str, Any]:
    """合并多个因子提供者的输出，显式处理「不可用」与「同名键冲突」。

    约定（与各 Provider 一致）：数据不足时 Provider 返回
    ``{"available": False, "error": ...}``。此前调用方直接 ``{**a, **b, ...}`` 平铺，
    既不检查 available，也不防键冲突，冲突键会被后写入者静默覆盖。

    策略：
    - available 为 False 的载荷整体丢弃，其错误信息收集到 ``_unavailable``；
    - 不同 Provider 出现同名键时保留先写入者，冲突记录到 ``_conflicts`` 并告警，
      避免静默覆盖导致指标口径不可追溯。
    """
    merged: Dict[str, Any] = {}
    unavailable: List[str] = []
    conflicts: Dict[str, Any] = {}

    for payload in payloads:
        if not payload:
            continue
        if payload.get("available") is False:
            unavailable.append(str(payload.get("error") or "unavailable"))
            continue
        for key, value in payload.items():
            if key == "available" or key.startswith("_"):
                continue
            if key in merged:
                conflicts[key] = value
                continue
            merged[key] = value

    if unavailable:
        merged["_unavailable"] = unavailable
    if conflicts:
        merged["_conflicts"] = conflicts
        logger.warning("因子载荷存在同名键，已保留先写入者: %s", sorted(conflicts))

    return merged
