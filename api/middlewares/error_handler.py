# -*- coding: utf-8 -*-
"""
===================================
全局异常处理中间件
===================================

职责：
1. 捕获未处理的异常
2. 统一错误响应格式
3. 记录错误日志
"""

import logging
import re
import traceback
from typing import Callable

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

logger = logging.getLogger(__name__)

# 计费/额度关键词 → 402 的重映射规则。
# 必须用词边界：金融领域词 imbalance / rebalance 含子串 "balance"，却与计费无关
# （order_book_imbalance、rebalance_freq 等消息都会出现），
# 纯子串匹配会把普通 400/500 误报成 402 Payment Required（C-07）。
_BILLING_KEYWORDS_PATTERN = re.compile(
    r"\bquota\b|\bbalance\b|\bbilling\b|insufficient balance"
)


class ErrorHandlerMiddleware(BaseHTTPMiddleware):
    """
    全局异常处理中间件
    
    【注意：此类目前并未被应用挂载】
    当前应用通过 FastAPI 的 exception_handler 机制（见下方的 add_error_handlers）
    处理全局异常，这比使用 BaseHTTPMiddleware 具有更好的性能且不会破坏 FastAPI 内部逻辑。
    保留此类仅作历史兼容或备用。
    """

    async def dispatch(
        self,
        request: Request,
        call_next: Callable
    ) -> Response:
        """
        处理请求，捕获异常
        
        Args:
            request: 请求对象
            call_next: 下一个处理器
            
        Returns:
            Response: 响应对象
        """
        try:
            response = await call_next(request)
            return response

        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第九批）
            # 记录错误日志
            logger.error(
                f"未处理的异常: {e}\n"
                f"请求路径: {request.url.path}\n"
                f"请求方法: {request.method}\n"
                f"堆栈: {traceback.format_exc()}"
            )

            # 返回统一格式的错误响应
            return JSONResponse(
                status_code=500,
                content={
                    "error": "internal_error",
                    "message": "服务器内部错误，请稍后重试",
                    "detail": str(e) if logger.isEnabledFor(logging.DEBUG) else None
                }
            )


def add_error_handlers(app) -> None:
    """
    添加全局异常处理器
    
    为 FastAPI 应用添加各类异常的处理器
    
    Args:
        app: FastAPI 应用实例
    """
    from fastapi import HTTPException
    from fastapi.exceptions import RequestValidationError

    @app.exception_handler(HTTPException)
    async def http_exception_handler(request: Request, exc: HTTPException):
        """处理 HTTP 异常"""
        status_code = exc.status_code
        detail_msg = ""

        # 尝试提取具体错误信息以进行状态码修正
        if isinstance(exc.detail, dict) and "message" in exc.detail:
            detail_msg = str(exc.detail["message"]).lower()
        elif isinstance(exc.detail, str):
            detail_msg = exc.detail.lower()

        # 额度与计费异常映射为 402
        if status_code in (400, 500):
            if _BILLING_KEYWORDS_PATTERN.search(detail_msg):
                status_code = 402

        # 上游代理与网关异常映射为 502：仅覆盖服务端/上游失败，不改写 400 参数校验错误
        if status_code in (500, 424):
            if any(token in detail_msg for token in ("bad gateway", "proxy", "timeout", "econnrefused", "alphasift_screen_failed", "alphasift_unavailable")):
                status_code = 502

        # 如果 detail 已经是 ErrorResponse 格式的 dict，直接使用
        if isinstance(exc.detail, dict) and "error" in exc.detail and "message" in exc.detail:
            return JSONResponse(
                status_code=status_code,
                content=exc.detail
            )
        # 否则将 detail 包装成 ErrorResponse 格式
        return JSONResponse(
            status_code=status_code,
            content={
                "error": "http_error",
                "message": str(exc.detail) if exc.detail else "HTTP Error",
                "detail": None
            }
        )

    @app.exception_handler(RequestValidationError)
    async def validation_exception_handler(request: Request, exc: RequestValidationError):
        """处理请求验证异常"""
        return JSONResponse(
            status_code=422,
            content={
                "error": "validation_error",
                "message": "请求参数验证失败",
                "detail": exc.errors()
            }
        )

    @app.exception_handler(Exception)
    async def general_exception_handler(request: Request, exc: Exception):
        """处理通用异常"""
        logger.error(
            f"未处理的异常: {exc}\n"
            f"请求路径: {request.url.path}\n"
            f"堆栈: {traceback.format_exc()}"
        )

        status_code = 500
        detail_msg = str(exc).lower()

        # 额度与计费异常映射为 402
        if _BILLING_KEYWORDS_PATTERN.search(detail_msg):
            status_code = 402

        # 上游代理与网关异常映射为 502
        if any(token in detail_msg for token in ("bad gateway", "proxy", "timeout", "econnrefused")):
            status_code = 502

        return JSONResponse(
            status_code=status_code,
            content={
                "error": "internal_error",
                "message": "服务器内部错误" if status_code == 500 else str(exc),
                "detail": None
            }
        )
