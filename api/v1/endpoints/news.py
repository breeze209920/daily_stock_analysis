# -*- coding: utf-8 -*-
"""News aggregation API routes."""

import logging
from typing import Any, Dict, List

from fastapi import APIRouter

router = APIRouter()
logger = logging.getLogger(__name__)

# Very simple memory cache for news to avoid fetching on every request
_news_cache = {}
_last_fetch_time = 0

@router.get("/aggregated")
async def get_aggregated_news() -> Dict[str, List[Dict[str, Any]]]:
    global _news_cache, _last_fetch_time
    import time

    # 5 minutes cache
    now = time.time()
    if now - _last_fetch_time < 300 and _news_cache:
        return _news_cache

    # 延迟导入：hot_news_collector 会经 BaseCollector 拉起整条 src.agent_core 链（约 2s），
    # 只在缓存未命中、真正抓资讯时才导入，不占 API 启动时间。
    from src.services.hot_news_collector import fetch_all_news

    try:
        news = await fetch_all_news()
        _news_cache = news
        _last_fetch_time = now
        return news
    except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
        logger.error(f"Failed to fetch aggregated news: {e}", exc_info=True)
        return _news_cache if _news_cache else {"error": "Failed to fetch news"}
