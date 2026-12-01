# -*- coding: utf-8 -*-
"""
===================================
机器人命令触发系统
===================================

通过 @机器人 或发送命令触发股票分析等功能。
支持飞书、钉钉（Stream 长连接模式，无需公网 IP）。

模块结构：
- models.py: 统一的消息/响应模型
- dispatcher.py: 命令分发器
- commands/: 命令处理器
- platforms/: Stream 模式适配器（dingtalk_stream / feishu_stream）

使用方式：
1. 配置环境变量（各平台的 App Token 等）
2. 启动 WebUI 服务（main.py --schedule / 直接启动），Stream 适配器随
   服务自动拉起 WebSocket 长连接，无需公网 IP 或 Webhook 回调 URL

支持的命令：
- /analyze <股票代码>  - 分析指定股票
- /market             - 大盘复盘
- /batch              - 批量分析自选股
- /help               - 显示帮助
- /status             - 系统状态
"""

from bot.dispatcher import CommandDispatcher, get_dispatcher
from bot.models import BotMessage, BotResponse, ChatType

__all__ = [
    'BotMessage',
    'BotResponse',
    'ChatType',
    'CommandDispatcher',
    'get_dispatcher',
]
