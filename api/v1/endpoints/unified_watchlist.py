# -*- coding: utf-8 -*-
"""统一自选股门面（阶段 3 路由收敛）。

三套历史实现继续保留，本模块只新增一条可演进的统一入口：

- ``scope=global``：管理员全局 WatchlistService（旧 `/api/v1/watchlist`）；
- ``scope=user``：平台用户隔离表（旧 `/api/v1/platform/watchlist`）；
- ``scope=config``：STOCK_LIST 配置字符串（旧 `/api/v1/stocks/watchlist`）。

响应统一为 ``{items:[{symbol,name,scope}], version, total, scope}``；写操作
沿用各域原有 service，保证数据语义零变化。旧路由不标记 deprecated——它们是
仍在被前端使用的生产契约，收敛通过文档与统一入口完成，不制造即时破坏。
"""
from __future__ import annotations

import logging
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query, Request

from api.deps import get_system_config_service, require_admin, require_platform_user
from api.platform_session import resolve_platform_user
from api.v1.schemas.common import ErrorResponse
from api.v1.schemas.unified_watchlist import (
    UnifiedWatchlistDeleteOut,
    UnifiedWatchlistItem,
    UnifiedWatchlistMutationRequest,
    UnifiedWatchlistOut,
)
from src.services.watchlist_service import WatchlistService
from src.stock_platform.user_watchlist import PlatformUserWatchlistService

logger = logging.getLogger(__name__)

router = APIRouter()

_SCOPES = {"global", "user", "config"}


def _scope(value: str) -> str:
    scope = (value or "global").strip().lower()
    if scope not in _SCOPES:
        raise HTTPException(
            status_code=400,
            detail={"error": "invalid_scope", "message": f"scope must be one of {sorted(_SCOPES)}"},
        )
    return scope


def _actor_id(request: Request) -> Optional[int]:
    actor = resolve_platform_user(request)
    return int(actor.id) if actor is not None else None


def _config_user_id() -> Optional[int]:
    # 与旧 /stocks/watchlist 完全同源：沿用请求作用域内绑定的用户上下文。
    from src.stock_platform.user_context import get_user_data_user_id

    return get_user_data_user_id()


def _name_of(item: Dict[str, Any], symbol: str) -> Optional[str]:
    for key in ("name", "stock_name"):
        if item.get(key):
            return str(item[key])
    return symbol


def _list_global() -> UnifiedWatchlistOut:
    items = WatchlistService().list_all()
    return UnifiedWatchlistOut(
        items=[
            UnifiedWatchlistItem(
                symbol=str(i["symbol"]),
                name=_name_of(i, str(i["symbol"])),
                scope="global",
                level=i.get("level"),
                market=i.get("market"),
            )
            for i in items
        ],
        total=len(items),
        version=str(max((str(i.get("updated_at") or "") for i in items), default="")),
        scope="global",
    )


def _list_user(request: Request) -> UnifiedWatchlistOut:
    actor = require_platform_user(request)
    user_id = int(actor.id)
    service = PlatformUserWatchlistService()
    rows = service.list_all(user_id)
    return UnifiedWatchlistOut(
        items=[
            UnifiedWatchlistItem(
                symbol=str(i["symbol"]),
                name=_name_of(i, str(i["symbol"])),
                scope="user",
                level=i.get("level"),
                market=i.get("market"),
                pinned=bool(i.get("pinned")),
            )
            for i in rows
        ],
        total=len(rows),
        version=service.version(user_id),
        scope="user",
    )


def _list_config(request: Request) -> UnifiedWatchlistOut:
    from api.v1.endpoints.stocks import _read_watchlist_codes

    service = get_system_config_service(request)
    codes = _read_watchlist_codes(service, _config_user_id())
    config_data = service.get_config(include_schema=False)
    version = str(config_data.get("config_version", ""))
    return UnifiedWatchlistOut(
        items=[
            UnifiedWatchlistItem(symbol=str(code), name=str(code), scope="config")
            for code in codes
        ],
        total=len(codes),
        version=version,
        scope="config",
    )


@router.get(
    "",
    response_model=UnifiedWatchlistOut,
    responses={400: {"model": ErrorResponse}, 401: {"model": ErrorResponse}},
    summary="统一自选列表（scope=global|user|config）",
    operation_id="unified_watchlist_list",
)
def list_unified_watchlist(
    request: Request,
    scope: str = Query(default="global", description="global=管理全局 / user=当前平台用户 / config=STOCK_LIST"),
) -> UnifiedWatchlistOut:
    resolved = _scope(scope)
    if resolved == "user":
        return _list_user(request)
    if resolved == "config":
        return _list_config(request)
    require_admin(request)
    return _list_global()


@router.post(
    "",
    response_model=UnifiedWatchlistItem,
    responses={400: {"model": ErrorResponse}, 401: {"model": ErrorResponse}},
    summary="统一自选新增/更新",
    operation_id="unified_watchlist_upsert",
)
def upsert_unified_watchlist(
    body: UnifiedWatchlistMutationRequest,
    request: Request,
    scope: str = Query(default="global"),
) -> UnifiedWatchlistItem:
    resolved = _scope(scope)
    symbol = body.symbol.strip().upper()
    if resolved == "user":
        actor = require_platform_user(request)
        item = PlatformUserWatchlistService().upsert(
            int(actor.id),
            symbol=symbol,
            level=body.level,
            market=body.market,
            pinned=body.pinned,
        )
        return UnifiedWatchlistItem(
            symbol=str(item["symbol"]),
            name=body.name or str(item["symbol"]),
            scope="user",
            level=item.get("level"),
            market=item.get("market"),
            pinned=bool(item.get("pinned")),
            version=item.get("updated_at"),
        )
    if resolved == "config":
        from api.v1.endpoints.stocks import (
            _read_watchlist_codes,
            _validate_and_normalize_stock_code,
            _write_watchlist_codes,
        )
        from src.services.watchlist_sync import WatchlistSyncService

        _validate_and_normalize_stock_code(body.symbol)
        service = get_system_config_service(request)
        codes = _read_watchlist_codes(service, _config_user_id())
        if symbol not in codes:
            codes.append(symbol)
            _write_watchlist_codes(service, codes, _config_user_id())
            WatchlistSyncService().sync_upsert(symbol)
        return UnifiedWatchlistItem(symbol=symbol, name=body.name or symbol, scope="config", level=body.level)
    require_admin(request)
    item = WatchlistService().upsert(
        symbol=symbol,
        level=body.level,
        market=body.market,
    )
    return UnifiedWatchlistItem(
        symbol=str(item["symbol"]),
        name=body.name or str(item["symbol"]),
        scope="global",
        level=item.get("level"),
        market=item.get("market"),
        version=item.get("updated_at"),
    )


@router.patch(
    "/{symbol}",
    response_model=UnifiedWatchlistItem,
    responses={400: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
    summary="统一自选局部更新",
    operation_id="unified_watchlist_patch",
)
def patch_unified_watchlist(
    symbol: str,
    body: UnifiedWatchlistMutationRequest,
    request: Request,
    scope: str = Query(default="global"),
) -> UnifiedWatchlistItem:
    resolved = _scope(scope)
    code = symbol.strip().upper()
    if resolved == "user":
        actor = require_platform_user(request)
        item = PlatformUserWatchlistService().patch(
            int(actor.id),
            code,
            level=body.level,
            market=body.market,
            pinned=body.pinned,
        )
        if item is None:
            raise HTTPException(status_code=404, detail={"error": "not_found", "message": f"not found: {code}"})
        return UnifiedWatchlistItem(
            symbol=str(item["symbol"]),
            name=body.name or str(item["symbol"]),
            scope="user",
            level=item.get("level"),
            market=item.get("market"),
            pinned=bool(item.get("pinned")),
            version=item.get("updated_at"),
        )
    if resolved == "config":
        # 配置域没有逐条元数据，PATCH 语义为“确保存在”。
        return upsert_unified_watchlist(body, request, scope=scope)
    require_admin(request)
    item = WatchlistService().patch(code, level=body.level, market=body.market)
    if item is None:
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": f"not found: {code}"})
    return UnifiedWatchlistItem(
        symbol=str(item["symbol"]),
        name=body.name or str(item["symbol"]),
        scope="global",
        level=item.get("level"),
        market=item.get("market"),
        version=item.get("updated_at"),
    )


@router.delete(
    "/{symbol}",
    response_model=UnifiedWatchlistDeleteOut,
    responses={400: {"model": ErrorResponse}, 404: {"model": ErrorResponse}},
    summary="统一自选删除",
    operation_id="unified_watchlist_delete",
)
def delete_unified_watchlist(
    symbol: str,
    request: Request,
    scope: str = Query(default="global"),
) -> UnifiedWatchlistDeleteOut:
    resolved = _scope(scope)
    code = symbol.strip().upper()
    if resolved == "user":
        actor = require_platform_user(request)
        ok = PlatformUserWatchlistService().delete(int(actor.id), code)
    elif resolved == "config":
        from api.v1.endpoints.stocks import _read_watchlist_codes, _write_watchlist_codes
        from src.services.watchlist_sync import WatchlistSyncService

        service = get_system_config_service(request)
        codes = _read_watchlist_codes(service, _config_user_id())
        key = code.replace(".", "")
        kept = [c for c in codes if str(c).replace(".", "").upper() != key]
        ok = len(kept) != len(codes)
        if ok:
            _write_watchlist_codes(service, kept, _config_user_id())
            WatchlistSyncService().sync_delete(code)
    else:
        require_admin(request)
        ok = WatchlistService().delete(code)
    if not ok:
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": f"not found: {code}"})
    return UnifiedWatchlistDeleteOut(deleted=1, scope=resolved)
