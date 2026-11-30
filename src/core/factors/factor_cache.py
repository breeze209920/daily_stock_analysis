# -*- coding: utf-8 -*-
"""
=========================================================
因子特征计算轻量级哈希缓存 (Factor Feature Cache)
=========================================================

审计 M12：统一到标准实现 ``src/utils.simple_ttl_cache.TTLCache``。
原 dict 实现无 TTL、无锁、按插入序淘汰一半；现由 TTLCache 提供
线程安全与容量淘汰。语义差异见类 docstring。
"""

import hashlib
import logging
import math
from typing import Any, Callable, Dict, Optional

import pandas as pd

from src.utils.simple_ttl_cache import TTLCache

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
    """轻量级内存特征缓存器（标准 TTLCache 封装），提升批量和轮询执行效率。

    审计 M12 迁移说明（相对原 dict 实现的差异）：

    - **线程安全**：TTLCache 的 get/set 持锁，原实现无锁（轮询线程并发下有
      dict 竞态隐患），此处是安全改进；
    - **TTL = math.inf**：因子签名（df 形状+首尾日期+最新数值）变化即换 key，
      旧条目天然失活，故保留原"无时间过期"语义，容量淘汰交给 max_size；
      淘汰策略从"插入序一次淘汰一半"变为"标准的最旧一条"，条目可重算，无影响；
    - **None 不缓存**：``compute_fn`` 返回 ``None`` 时不再缓存（标准 TTLCache
      契约），每次重算——因子结果契约为 ``Dict``，实际不可达。
    """

    def __init__(self, max_size: int = 256):
        self.max_size = max_size
        self._cache = TTLCache(ttl_seconds=math.inf, max_entries=max_size)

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

        cached = self._cache.get(cache_key)
        if cached is not None:
            return cached

        # 计算并写入缓存（计算不持锁，并发未命中可能重复算一次，可接受）
        result = compute_fn(df)
        self._cache.set(cache_key, result)
        return result

    def clear(self) -> None:
        """清空缓存。"""
        self._cache.clear()


# 全局默认因子单例缓存
default_factor_cache = FactorFeatureCache(max_size=512)
