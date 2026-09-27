# -*- coding: utf-8 -*-
"""Kronos 预测链路中面向用户的提示文案。

「历史数据不足」此前直接暴露内部行数口径（如「仅 1 条」「至少需要 3 条才能生成降级预测」），
用户既看不懂「条」指什么，也不知道为什么只有 1 条、什么时候能用。这里统一为两点体验：

1. 口径改为用户能理解的「交易日数」，不出现原始行数；
2. 若能查到该股上市交易日数（与新股系统同源口径），直接说明「还需几个交易日后可用」，
   而不是让用户自己猜；查不到时才回退到「可能原因 + 稍后重试」的通用说明。
"""

from __future__ import annotations

import logging
from typing import Optional

logger = logging.getLogger(__name__)


def _listing_elapsed_days(stock_code: str) -> Optional[int]:
    """该股上市以来第几个交易日（上市日未知/辅助表不可用返回 None）。"""
    try:
        from src.core.price_limit import listing_elapsed_days

        return listing_elapsed_days(stock_code)
    except Exception as exc:  # noqa: BLE001 - 文案生成不应影响预测主流程
        logger.debug("[Kronos] 上市交易日数读取失败，改用通用文案: %s", exc)
        return None


def insufficient_history_message(
    stock_code: str,
    available_rows: int,
    required_rows: int,
    *,
    purpose: str = "K线预测",
) -> str:
    """历史样本不足时的用户可读提示。

    - 新股上市初期（可查得上市交易日数且少于所需）：说明上市了几个交易日、还需几个交易日；
    - 其他情况（数据源未取到足够历史 / 上市日未知）：说明已取到的交易日数与可能原因。
    """
    rows = max(0, int(available_rows))
    need = max(1, int(required_rows))
    elapsed = _listing_elapsed_days(stock_code)

    if elapsed is not None and 0 < elapsed < need:
        return (
            f"该股上市仅 {elapsed} 个交易日，{purpose}至少需要 {need} 个交易日的历史数据，"
            f"还需 {need - elapsed} 个交易日后可用。"
        )

    return (
        f"已取到 {rows} 个交易日的日线数据，{purpose}至少需要 {need} 个交易日；"
        "可能是数据源暂时不可用或该股近期长期停牌，请稍后重试。"
    )
