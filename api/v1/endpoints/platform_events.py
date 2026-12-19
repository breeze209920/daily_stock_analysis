"""SSE real-time sync event endpoint.

已登录用户通过此端点建立长连接，当 watchlist / favorites / settings /
activity 发生变化时，服务端立即推送事件，前端收到后拉取最新数据。
这是多端实时同步的核心：替代轮询，实现毫秒级跨端同步。
"""

from __future__ import annotations

import asyncio
import logging
from typing import AsyncGenerator

from fastapi import APIRouter, Depends
from starlette.responses import StreamingResponse

from api.deps import require_platform_user
from src.stock_platform.sync_event_hub import SyncEventHub

router = APIRouter()
logger = logging.getLogger(__name__)

# 每 25s 发送一次注释心跳，防止中间代理断开连接
KEEPALIVE_INTERVAL = 25.0


@router.get("")
async def stream_sync_events(
    actor=Depends(require_platform_user),
) -> StreamingResponse:
    """Server-Sent Events 流：推送当前用户的数据变更事件。"""
    user_id = int(actor.id)
    hub = SyncEventHub.get_instance()

    async def event_generator() -> AsyncGenerator[str, None]:
        # 每个 SSE 连接专属队列：多端广播时各连接都能收到同一事件，
        # 且不会互相竞争消费。连接结束时必须注销，避免队列随连接累积泄漏。
        queue = hub.create_subscription(user_id)
        try:
            # 初始问候帧
            yield ": connected\nretry: 5000\n\n"
            while True:
                try:
                    # 等待事件，超时则发心跳
                    event = await asyncio.wait_for(
                        queue.get(), timeout=KEEPALIVE_INTERVAL
                    )
                    yield event.to_sse()
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
                except Exception:
                    logger.exception("SSE stream error for user %s", user_id)
                    break
        finally:
            hub.close_subscription(user_id, queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
