# -*- coding: utf-8 -*-
"""
===================================
平台适配器模块
===================================

仅包含 Stream 模式（WebSocket 长连接）适配器，无需公网 IP 与 Webhook 回调：
- 钉钉 Stream（dingtalk_stream.py）
- 飞书 Stream（feishu_stream.py）

历史注记（全局核查 2026-12-01 R1）：原 Webhook 回调模式（handler.py +
platforms/dingtalk.py + platforms/base.py + WebhookResponse）从未被任何
路由挂载（api/ 下 0 引用），已整体删除；Stream 适配器不继承原 BotPlatform
基类，消息回推经 src/notification.py 的 sessionWebhook/Stream reply 实现。
"""

# 钉钉 Stream 模式（可选）
try:
    from bot.platforms.dingtalk_stream import (
        DINGTALK_STREAM_AVAILABLE,
        DingtalkStreamClient,
        DingtalkStreamHandler,
        get_dingtalk_stream_client,
        start_dingtalk_stream_background,
    )
except ImportError:
    DINGTALK_STREAM_AVAILABLE = False
    DingtalkStreamClient = None
    DingtalkStreamHandler = None

    def get_dingtalk_stream_client():
        return None

    def start_dingtalk_stream_background():
        return False

# 飞书 Stream 模式（可选）
try:
    from bot.platforms.feishu_stream import (
        FEISHU_SDK_AVAILABLE,
        FeishuReplyClient,
        FeishuStreamClient,
        FeishuStreamHandler,
        get_feishu_stream_client,
        start_feishu_stream_background,
    )
except ImportError:
    FEISHU_SDK_AVAILABLE = False
    FeishuStreamClient = None
    FeishuStreamHandler = None
    FeishuReplyClient = None

    def get_feishu_stream_client():
        return None

    def start_feishu_stream_background():
        return False

__all__ = [
    # 钉钉 Stream 模式
    'DingtalkStreamClient',
    'DingtalkStreamHandler',
    'get_dingtalk_stream_client',
    'start_dingtalk_stream_background',
    'DINGTALK_STREAM_AVAILABLE',
    # 飞书 Stream 模式
    'FeishuStreamClient',
    'FeishuStreamHandler',
    'FeishuReplyClient',
    'get_feishu_stream_client',
    'start_feishu_stream_background',
    'FEISHU_SDK_AVAILABLE',
]
