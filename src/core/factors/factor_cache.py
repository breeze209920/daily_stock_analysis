# -*- coding: utf-8 -*-
"""
=========================================================
因子特征计算轻量级哈希缓存 (Factor Feature Cache)
=========================================================
"""

import hashlib
import logging
from typing import Any, Callable, Dict, Optional

import pandas as pd

logger = logging.getLogger(__name__)


def compute_df_signature(df: pd.DataFrame) -> str:
    """基于 DataFrame 形状、首尾日期与最新行数值生成轻量级哈希签名。"""
    if df is None or df.empty:
        return "empty"
    n = len(df)
    last_row = df.iloc[-1]
    last_close = float(last_row.get("close", 0.0))
    last_vol = float(last_row.get("volume", 0.0))
    last_date = str(last_row.get("date", n))
    first_date = str(df.iloc[0].get("date", 0))

    raw_sig = f"{n}_{first_date}_{last_date}_{last_close:.4f}_{last_vol:.0f}"
    return hashlib.md5(raw_sig.encode("utf-8")).hexdigest()[:16]


class FactorFeatureCache:
    """轻量级内存 LRU 特征缓存器，提升批量和轮询执行效率。"""

    def __init__(self, max_size: int = 256):
        self.max_size = max_size
        self._cache: Dict[str, Dict[str, Any]] = {}

    def get_or_compute(
        self,
        provider_name: str,
        df: pd.DataFrame,
        compute_fn: Callable[[pd.DataFrame], Dict[str, Any]],
        stock_code: Optional[str] = None,
    ) -> Dict[str, Any]:
        """获取已缓存的因子结果，若未命中则调用 compute_fn 计算并缓存。"""
        if df is None or df.empty:
            return compute_fn(df)

        sig = compute_df_signature(df)
        cache_key = f"{stock_code or 'anon'}:{provider_name}:{sig}"

        if cache_key in self._cache:
            return self._cache[cache_key]

        # 计算并写入缓存
        result = compute_fn(df)
        if len(self._cache) >= self.max_size:
            # 淘汰最早的一半元素
            keys_to_remove = list(self._cache.keys())[: (self.max_size // 2)]
            for k in keys_to_remove:
                self._cache.pop(k, None)

        self._cache[cache_key] = result
        return result

    def clear(self) -> None:
        """清空缓存。"""
        self._cache.clear()


# 全局默认因子单例缓存
default_factor_cache = FactorFeatureCache(max_size=512)
