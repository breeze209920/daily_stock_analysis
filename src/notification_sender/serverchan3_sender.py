# -*- coding: utf-8 -*-
"""
Server酱3 发送提醒服务

职责：
1. 通过 Server酱3 API 发送 Server酱3 消息
"""
import logging
import re
from datetime import datetime
from typing import Optional

import requests

from src.config import Config
from src.notification_sender._retry import send_with_retry

logger = logging.getLogger(__name__)


class Serverchan3Sender:

    def __init__(self, config: Config):
        """
        初始化 Server酱3 配置

        Args:
            config: 配置对象
        """
        self._serverchan3_sendkey = getattr(config, 'serverchan3_sendkey', None)

    def send_to_serverchan3(
        self,
        content: str,
        title: Optional[str] = None,
        *,
        timeout_seconds: Optional[float] = None,
    ) -> bool:
        """
        推送消息到 Server酱3

        Server酱3 API 格式：
        POST https://sctapi.ftqq.com/{sendkey}.send
        或
        POST https://{num}.push.ft07.com/send/{sendkey}.send
        {
            "title": "消息标题",
            "desp": "消息内容",
            "options": {}
        }

        Server酱3 特点：
        - 国内推送服务，支持多家国产系统推送通道，可无后台推送
        - 简单易用的 API 接口

        Args:
            content: 消息内容（Markdown 格式）
            title: 消息标题（可选）

        Returns:
            是否发送成功
        """
        if not self._serverchan3_sendkey:
            logger.warning("Server酱3 SendKey 未配置，跳过推送")
            return False

        # 处理消息标题
        if title is None:
            date_str = datetime.now().strftime('%Y-%m-%d')
            title = f"📈 股票分析报告 - {date_str}"

        try:
            # 根据 sendkey 格式构造 URL
            sendkey = self._serverchan3_sendkey
            if sendkey.startswith('sctp'):
                match = re.match(r'sctp(\d+)t', sendkey)
                if match:
                    num = match.group(1)
                    url = f"https://{num}.push.ft07.com/send/{sendkey}.send"
                else:
                    logger.error("Invalid sendkey format for sctp")
                    return False
            else:
                url = f"https://sctapi.ftqq.com/{sendkey}.send"

            # 构建请求参数
            params = {
                'title': title,
                'desp': content,
                'options': {}
            }

            # 发送请求（审计 M11 批次 2：传输层失败指数退避重试，原为单发）
            headers = {
                'Content-Type': 'application/json;charset=utf-8'
            }
            response = send_with_retry(
                lambda: requests.post(url, json=params, headers=headers, timeout=timeout_seconds or 10),
                describe="Server酱3",
            )

            if response is not None and response.status_code == 200:
                result = response.json()
                logger.info(f"Server酱3 消息发送成功: {result}")
                return True
            else:
                if response is None:
                    logger.error("Server酱3 请求失败: 传输层错误（重试耗尽）")
                else:
                    logger.error(f"Server酱3 请求失败: HTTP {response.status_code}")
                    logger.error(f"响应内容: {response.text}")
                return False

        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第九批）
            logger.error(f"发送 Server酱3 消息失败: {e}")
            import traceback
            logger.debug(traceback.format_exc())
            return False
