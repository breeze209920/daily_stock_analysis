# -*- coding: utf-8 -*-
"""
通知渠道共享的传输层重试原语（审计 M11）。

此前仅 telegram 有指数退避重试（Fixes #287），pushplus/wechat/dingtalk/slack
均为单次请求——瞬时网络抖动即丢通知。本模块提供与 telegram 口径一致的
传输层重试：

- 重试：``ConnectionError``/``Timeout``/HTTP 429/HTTP >= 500；
- **不重试业务级错误**：如钉钉 errcode!=0、PushPlus code!=200、Slack ok=false
  （令牌无效等，重试无意义），由调用方检查响应体后自行判定；
- 429 尊重 ``Retry-After`` 响应头（缺省按指数退避）；
- 退避：``base_delay ** attempt``（2s, 4s, ...），与 telegram 既有策略一致。

行为变更说明（CHANGELOG 已标注）：原本无重试的渠道在"服务端已处理但连接
中断"的极端情况下可能重复通知——与 telegram 现状对齐，属可接受的一致性
代价。
"""

from __future__ import annotations

import logging
import time
from typing import Callable, Optional

import requests

logger = logging.getLogger(__name__)

#: 与 telegram_sender 既有重试策略一致的默认参数
DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_BASE_DELAY = 2.0

_RETRYABLE_EXCEPTIONS = (
    requests.exceptions.ConnectionError,
    requests.exceptions.Timeout,
)


def send_with_retry(
    request_fn: Callable[[], requests.Response],
    *,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    base_delay: float = DEFAULT_BASE_DELAY,
    retry_after_header: Optional[str] = None,
    describe: str = "notification request",
    sleep: Optional[Callable[[float], None]] = None,
) -> Optional[requests.Response]:
    """执行 ``request_fn()`` 并对传输层失败做指数退避重试。

    Args:
        request_fn: 无参函数，发起一次 HTTP 请求并返回 ``requests.Response``。
        max_attempts: 总尝试次数（含首次）。
        base_delay: 退避基数，第 n 次重试前等待 ``base_delay ** n`` 秒。
        retry_after_header: 若提供且响应为 429，优先使用该响应头的秒数。
        describe: 日志描述（渠道名）。
        sleep: 等待实现，便于测试注入。

    Returns:
        最终的 ``requests.Response``；传输层失败重试耗尽时返回 ``None``。
        调用方仍需自行检查业务级错误（状态码 2xx 不代表业务成功）。
    """
    last_error: Optional[Exception] = None
    sleep_fn = sleep or time.sleep

    for attempt in range(1, max_attempts + 1):
        try:
            response = request_fn()
        except _RETRYABLE_EXCEPTIONS as exc:
            last_error = exc
            if attempt < max_attempts:
                delay = base_delay**attempt
                logger.warning(
                    "%s failed (attempt %s/%s): %s, retrying in %.0fs...",
                    describe,
                    attempt,
                    max_attempts,
                    exc,
                    delay,
                )
                sleep_fn(delay)
                continue
            logger.error("%s failed after %s attempts: %s", describe, max_attempts, exc)
            return None
        except requests.exceptions.RequestException as exc:
            # 其他请求级异常（SSL/URL/重定向等）不可重试，直接失败
            logger.error("%s non-retryable request error: %s", describe, exc)
            return None

        if response.status_code == 429:
            if attempt < max_attempts:
                delay = base_delay**attempt
                if retry_after_header:
                    try:
                        delay = float(response.headers.get(retry_after_header, delay))
                    except (TypeError, ValueError):
                        pass
                logger.warning(
                    "%s rate limited (attempt %s/%s), retrying in %.0fs...",
                    describe,
                    attempt,
                    max_attempts,
                    delay,
                )
                sleep_fn(delay)
                continue
            logger.error("%s rate limited after %s attempts", describe, max_attempts)
            return response

        if response.status_code >= 500 and attempt < max_attempts:
            delay = base_delay**attempt
            logger.warning(
                "%s server error HTTP %s (attempt %s/%s), retrying in %.0fs...",
                describe,
                response.status_code,
                attempt,
                max_attempts,
                delay,
            )
            sleep_fn(delay)
            continue

        return response

    # 理论不可达（循环内必返回），防御式兜底
    if last_error is not None:  # pragma: no cover
        raise last_error
    raise RuntimeError("send_with_retry exited loop unexpectedly")  # pragma: no cover
