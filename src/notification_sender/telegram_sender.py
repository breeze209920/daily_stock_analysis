# -*- coding: utf-8 -*-
"""
Telegram 发送提醒服务

职责：
1. 通过 Telegram Bot API 发送 文本消息
2. 通过 Telegram Bot API 发送 图片消息
"""
import logging
from typing import Optional

import requests

from src.config import Config
from src.formatters import chunk_markdown_preserving_blocks, format_telegram_markdown
from src.notification_sender._retry import send_with_retry

logger = logging.getLogger(__name__)


class TelegramSender:

    def __init__(self, config: Config):
        """
        初始化 Telegram 配置

        Args:
            config: 配置对象
        """
        self._telegram_config = {
            'bot_token': getattr(config, 'telegram_bot_token', None),
            'chat_id': getattr(config, 'telegram_chat_id', None),
            'message_thread_id': getattr(config, 'telegram_message_thread_id', None),
        }

    def _is_telegram_configured(self) -> bool:
        """检查 Telegram 配置是否完整"""
        return bool(self._telegram_config['bot_token'] and self._telegram_config['chat_id'])

    def send_to_telegram(
        self,
        content: str,
        *,
        chat_id: Optional[str] = None,
        message_thread_id: Optional[str] = None,
        timeout_seconds: Optional[float] = None,
    ) -> bool:
        """
        推送消息到 Telegram 机器人

        Telegram Bot API 格式：
        POST https://api.telegram.org/bot<token>/sendMessage
        {
            "chat_id": "xxx",
            "text": "消息内容",
            "parse_mode": "Markdown"
        }

        Args:
            content: 消息内容（Markdown 格式）

        Returns:
            是否发送成功
        """
        target_chat_id = chat_id if chat_id is not None else self._telegram_config.get("chat_id")
        target_message_thread_id = (
            message_thread_id
            if message_thread_id is not None
            else self._telegram_config.get("message_thread_id")
        )

        if not (self._telegram_config["bot_token"] and target_chat_id):
            logger.warning("Telegram 配置不完整，跳过推送")
            return False

        bot_token = self._telegram_config['bot_token']
        chat_id = target_chat_id
        message_thread_id = target_message_thread_id

        try:
            # Telegram API 端点
            api_url = f"https://api.telegram.org/bot{bot_token}/sendMessage"

            # Telegram 消息最大长度 4096 字符
            max_length = 4096

            if len(content) <= max_length:
                # 单条消息发送
                return self._send_telegram_message(api_url, chat_id, content, message_thread_id, timeout_seconds=timeout_seconds)
            else:
                # 分段发送长消息
                return self._send_telegram_chunked(api_url, chat_id, content, max_length, message_thread_id, timeout_seconds=timeout_seconds)

        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第九批）
            logger.error(f"发送 Telegram 消息失败: {e}")
            import traceback
            logger.debug(traceback.format_exc())
            return False

    def _send_telegram_message(
        self,
        api_url: str,
        chat_id: str,
        text: str,
        message_thread_id: Optional[str] = None,
        *,
        timeout_seconds: Optional[float] = None,
    ) -> bool:
        """Send a single Telegram message with transport-layer retry (Fixes #287).

        审计 M11 收口：重试逻辑委托共享原语 ``send_with_retry``（本渠道的既有
        指数退避策略即该原语的口径原型：ConnectionError/Timeout/429/5xx 重试，
        429 尊重 Retry-After）。原语返回最终 Response；业务级失败（200+ok=false、
        429 耗尽、5xx 耗尽、其他非 200）由本方法做 Markdown 降级与日志判定。
        """
        # Convert Markdown to Telegram-compatible format
        telegram_text = format_telegram_markdown(text)

        payload = {
            "chat_id": chat_id,
            "text": telegram_text,
            "parse_mode": "Markdown",
            "disable_web_page_preview": True
        }

        if message_thread_id:
            payload['message_thread_id'] = message_thread_id

        response = send_with_retry(
            lambda: requests.post(api_url, json=payload, timeout=timeout_seconds or 10),
            retry_after_header='Retry-After',
            describe="Telegram",
        )
        if response is None:
            # 传输层失败重试耗尽（ConnectionError/Timeout）
            return False

        if response.status_code == 200:
            try:
                result = response.json()
            except ValueError:
                logger.error("Telegram 返回非 JSON 响应")
                return False
            if result.get('ok'):
                logger.info("Telegram 消息发送成功")
                return True

            error_desc = result.get('description', '未知错误')
            logger.error(f"Telegram 返回错误: {error_desc}")
            # If Markdown parsing failed, fall back to plain text
            if self._should_fallback_to_plain_text(error_desc=error_desc):
                if self._send_plain_text_fallback(api_url, payload, text, timeout_seconds=timeout_seconds):
                    return True
            return False

        if response.status_code == 429:
            # 原语已按 Retry-After 重试至耗尽，此处仅记录
            logger.error("Telegram rate limited after retries")
            return False

        # 5xx 耗尽或其他非 200：尝试 Markdown 降级
        if self._should_fallback_to_plain_text(response_text=response.text):
            if self._send_plain_text_fallback(api_url, payload, text, timeout_seconds=timeout_seconds):
                return True

        logger.error(f"Telegram 请求失败: HTTP {response.status_code}")
        logger.error(f"响应内容: {response.text}")
        return False

    @staticmethod
    def _should_fallback_to_plain_text(error_desc: str = "", response_text: str = "") -> bool:
        """Detect Telegram Markdown parsing failures that should retry as plain text."""
        haystack = f"{error_desc}\n{response_text}".lower()
        markers = (
            "can't parse entities",
            "can't parse entity",
            "can't find end of the entity",
            "parse entities",
            "parse_mode",
            "markdown",
        )
        return any(marker in haystack for marker in markers)

    def _send_plain_text_fallback(
        self,
        api_url: str,
        payload: dict,
        text: str,
        *,
        timeout_seconds: Optional[float] = None,
    ) -> bool:
        """Retry Telegram send without parse_mode when Markdown parsing fails."""
        logger.info("Telegram Markdown 解析失败，尝试使用纯文本格式重新发送...")
        plain_payload = dict(payload)
        plain_payload.pop('parse_mode', None)
        plain_payload['text'] = text

        try:
            response = requests.post(api_url, json=plain_payload, timeout=timeout_seconds or 10)
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout) as e:
            logger.error(f"Telegram plain-text fallback failed: {e}")
            return False

        if response.status_code == 200:
            try:
                result = response.json()
            except ValueError:
                logger.error("Telegram 纯文本回退失败: 响应不是有效 JSON")
                logger.error(f"响应内容: {response.text}")
                return False

            if result.get('ok'):
                logger.info("Telegram 消息发送成功（纯文本）")
                return True

            logger.error("Telegram 纯文本回退失败: Telegram API 返回 ok=false")
            logger.error(f"响应内容: {response.text}")
            return False

        logger.error(f"Telegram 纯文本回退失败: HTTP {response.status_code}")
        logger.error(f"响应内容: {response.text}")
        return False

    def _send_telegram_chunked(
        self,
        api_url: str,
        chat_id: str,
        content: str,
        max_length: int,
        message_thread_id: Optional[str] = None,
        *,
        timeout_seconds: Optional[float] = None,
    ) -> bool:
        """分段发送长 Telegram 消息"""
        chunks = chunk_markdown_preserving_blocks(content, max_length)
        all_success = True
        
        for i, chunk in enumerate(chunks):
            logger.info(f"发送 Telegram 消息块 {i + 1}/{len(chunks)}...")
            if not self._send_telegram_message(api_url, chat_id, chunk, message_thread_id, timeout_seconds=timeout_seconds):
                all_success = False
                
        return all_success

    def _send_telegram_photo(self, image_bytes: bytes) -> bool:
        """Send image via Telegram sendPhoto API (Issue #289)."""
        if not self._is_telegram_configured():
            return False
        bot_token = self._telegram_config['bot_token']
        chat_id = self._telegram_config['chat_id']
        message_thread_id = self._telegram_config.get('message_thread_id')
        api_url = f"https://api.telegram.org/bot{bot_token}/sendPhoto"
        try:
            data = {"chat_id": chat_id}
            if message_thread_id:
                data['message_thread_id'] = message_thread_id
            files = {"photo": ("report.png", image_bytes, "image/png")}
            # 审计 M11 收口：图片发送此前单发（瞬时抖动即丢图），与文本链路同口径重试
            response = send_with_retry(
                lambda: requests.post(api_url, data=data, files=files, timeout=30),
                describe="Telegram photo",
            )
            if response is None:
                logger.error("Telegram 图片发送失败: 传输层错误（重试耗尽）")
                return False
            if response.status_code == 200 and response.json().get('ok'):
                logger.info("Telegram 图片发送成功")
                return True
            logger.error("Telegram 图片发送失败: %s", response.text[:200])
            return False
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第九批）
            logger.error("Telegram 图片发送异常: %s", e)
            return False
