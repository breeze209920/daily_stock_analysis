# -*- coding: utf-8 -*-
"""
AstrBot 发送提醒服务

职责：
1. 通过 Astrbot API 发送 AstrBot 消息
"""
import hashlib
import hmac
import json
import logging
from typing import Optional

import requests

from src.config import Config
from src.formatters import markdown_to_html_document
from src.notification_sender._retry import send_with_retry

logger = logging.getLogger(__name__)


class AstrbotSender:

    def __init__(self, config: Config):
        """
        初始化 AstrBot 配置

        Args:
            config: 配置对象
        """
        self._astrbot_config = {
            'astrbot_url': getattr(config, 'astrbot_url', None),
            'astrbot_token': getattr(config, 'astrbot_token', None),
        }
        self._webhook_verify_ssl = getattr(config, 'webhook_verify_ssl', True)

    def send_to_astrbot(self, content: str, *, timeout_seconds: Optional[float] = None) -> bool:
        """
        推送消息到 AstrBot（通过适配器支持）

        Args:
            content: Markdown 格式的消息内容

        Returns:
            是否发送成功
        """
        if self._astrbot_config['astrbot_url']:
            return self._send_astrbot(content, timeout_seconds=timeout_seconds)

        logger.warning("AstrBot 配置不完整，跳过推送")
        return False


    def _send_astrbot(self, content: str, *, timeout_seconds: Optional[float] = None) -> bool:
        import time
        """
        使用 Bot API 发送消息到 AstrBot

        Args:
            content: Markdown 格式的消息内容

        Returns:
            是否发送成功
        """

        html_content = markdown_to_html_document(content)

        try:
            payload = {
                'content': html_content
            }
            signature =  ""
            timestamp = str(int(time.time()))
            if self._astrbot_config['astrbot_token']:
                """计算请求签名"""
                payload_json = json.dumps(payload, sort_keys=True)
                sign_data = f"{timestamp}.{payload_json}".encode('utf-8')
                key = self._astrbot_config['astrbot_token']
                signature = hmac.new(
                    key.encode('utf-8'),
                    sign_data,
                    hashlib.sha256
                ).hexdigest()
            url = self._astrbot_config['astrbot_url']
            # 审计 M11 批次 2：传输层失败指数退避重试（原为单发）
            response = send_with_retry(
                lambda: requests.post(
                    url, json=payload, timeout=timeout_seconds or 10,
                    headers={
                        "Content-Type": "application/json",
                        "X-Signature": signature,
                        "X-Timestamp": timestamp
                    },
                    verify=self._webhook_verify_ssl
                ),
                describe="AstrBot",
            )

            if response is not None and response.status_code == 200:
                logger.info("AstrBot 消息发送成功")
                return True
            else:
                if response is None:
                    logger.error("AstrBot 发送失败: 传输层错误（重试耗尽）")
                else:
                    logger.error(f"AstrBot 发送失败: {response.status_code} {response.text}")
                return False
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第九批）
            logger.error(f"AstrBot 发送异常: {e}")
            return False
