"""Cross-device data sync version endpoint.

返回当前用户各数据域的版本戳，前端比对本地缓存版本后决定是否重新拉取。
这是多端同步的核心枢纽：所有设备定期轮询此接口，发现版本变化则拉取对应域的最新数据。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from api.deps import require_platform_user
from api.v1.schemas.platform_watchlist import PlatformSyncVersionResponse
from src.stock_platform.user_activity import PlatformUserActivityService
from src.stock_platform.user_favorites import PlatformUserFavoritesService
from src.stock_platform.user_settings import PlatformUserSettingsService
from src.stock_platform.user_watchlist import PlatformUserWatchlistService

router = APIRouter()


@router.get("", response_model=PlatformSyncVersionResponse)
async def get_sync_versions(
    actor=Depends(require_platform_user),
) -> PlatformSyncVersionResponse:
    """返回当前用户各数据域的版本戳，供跨端同步比对。"""
    user_id = int(actor.id)
    watchlist_version = PlatformUserWatchlistService().version(user_id)
    activity_version = PlatformUserActivityService().version(user_id)
    favorites_version = PlatformUserFavoritesService().version(user_id)
    settings_version = PlatformUserSettingsService().version(user_id)

    return PlatformSyncVersionResponse(
        watchlist_version=watchlist_version,
        settings_version=settings_version,
        favorites_version=favorites_version,
        activity_version=activity_version,
    )
