"""System cache management endpoints."""

from __future__ import annotations

import logging
from typing import Any, Dict

from fastapi import APIRouter

from src.services.system_cache_service import clear_system_caches

logger = logging.getLogger(__name__)

router = APIRouter()


@router.post("/clear")
def clear_system_cache() -> Dict[str, Any]:
    """清理整个系统的运行期缓存（天气、股票指数等），返回清理清单。"""
    return clear_system_caches()
