# -*- coding: utf-8 -*-
"""
Web UI 发送提醒服务

职责：
1. 通过 WebSocket 将通知广播到 Web UI 前端浮窗
"""
import asyncio
import logging
from typing import Optional

from src.config import Config

logger = logging.getLogger(__name__)

# 后台广播任务强引用集：asyncio 只持弱引用，不持会被 GC；done 时释放
_BG_TASKS: set = set()


class WebUISender:
    """
    通过内部 WebSocket 广播通知到所有连接的 WebUI 客户端
    """
    def __init__(self, config: Config):
        pass

    def send_to_webui(self, content: str, *, timeout_seconds: Optional[float] = None) -> bool:
        """
        向 Web UI WebSocket 广播通知消息
        
        Returns:
            是否发送请求成功（不代表客户端一定收到）
        """
        if content is None:
            return False
            
        try:
            # 简单处理：保留前 300 字符作为摘要
            summary = content
            if len(summary) > 300:
                summary = summary[:300] + "..."
            
            from src.nodes.web.websocket import manager
            coro = manager.broadcast_system_notification(summary)
            
            try:
                loop = asyncio.get_running_loop()
                _bg = loop.create_task(coro)
                _BG_TASKS.add(_bg)
                _bg.add_done_callback(_BG_TASKS.discard)
            except RuntimeError:
                # No running event loop
                asyncio.run(coro)
                
            return True
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第九批）
            logger.error(f"发送 WebUI 通知异常: {e}")
            return False
