# -*- coding: utf-8 -*-
"""News aggregation API routes."""

from fastapi import APIRouter
from src.services.hot_news_collector import fetch_all_news
import asyncio
from typing import Dict, List, Any
import logging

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
        
    try:
        news = await fetch_all_news()
        _news_cache = news
        _last_fetch_time = now
        return news
    except Exception as e:
        logger.error(f"Failed to fetch aggregated news: {e}")
        return _news_cache if _news_cache else {"error": "Failed to fetch news"}
