# -*- coding: utf-8 -*-
"""
===================================
通用响应模型
===================================

职责：
1. 定义通用的响应模型（HealthResponse, ErrorResponse 等）
2. 提供统一的响应格式
"""

from typing import Any, Generic, Optional, TypeVar

from pydantic import BaseModel, ConfigDict, Field

_T = TypeVar("_T")


class RootResponse(BaseModel):
    """API 根路由响应"""

    message: str = Field(..., description="API 运行状态消息", json_schema_extra={"example": "Daily Stock Analysis API is running"})
    version: Optional[str] = Field(None, description="API 版本", json_schema_extra={"example": "1.0.0"})

    model_config = ConfigDict(json_schema_extra={
        "example": {
            "message": "Daily Stock Analysis API is running",
            "version": "1.0.0"
        }
    })


class HealthResponse(BaseModel):
    """健康检查响应"""

    status: str = Field(..., description="服务状态", json_schema_extra={"example": "ok"})
    timestamp: Optional[str] = Field(None, description="时间戳")

    model_config = ConfigDict(json_schema_extra={
        "example": {
            "status": "ok",
            "timestamp": "2024-01-01T12:00:00"
        }
    })


class ErrorResponse(BaseModel):
    """错误响应"""

    error: str = Field(..., description="错误类型", json_schema_extra={"example": "validation_error"})
    message: str = Field(..., description="错误详情", json_schema_extra={"example": "请求参数错误"})
    detail: Optional[Any] = Field(None, description="附加错误信息")

    model_config = ConfigDict(json_schema_extra={
        "example": {
            "error": "not_found",
            "message": "资源不存在",
            "detail": None
        }
    })


class SuccessResponse(BaseModel):
    """通用成功响应"""

    success: bool = Field(True, description="是否成功")
    message: Optional[str] = Field(None, description="成功消息")
    data: Optional[Any] = Field(None, description="响应数据")

    model_config = ConfigDict(json_schema_extra={
        "example": {
            "success": True,
            "message": "操作成功",
            "data": None
        }
    })


class ApiResponse(BaseModel, Generic[_T]):
    """统一 API 响应包（阶段 1 契约规范基准）。

    新增端点应优先使用本模型作为 response_model，以统一响应结构：
        {"success": bool, "message": str | None, "data": T | None}

    设计约束：
    - 纯增量：存量端点仍沿用各自的 XxxResponse，本次不强制迁移（避免破坏 439 个既有契约）；
    - data 为泛型 T，保留强类型，前端可按 data 字段稳定解析；
    - 与既有 SuccessResponse 字段完全兼容（success/message/data），仅额外提供泛型能力。
    """

    success: bool = Field(True, description="是否成功")
    message: Optional[str] = Field(None, description="响应消息")
    data: Optional[_T] = Field(None, description="响应数据")

    model_config = ConfigDict(json_schema_extra={
        "example": {
            "success": True,
            "message": "ok",
            "data": None
        }
    })


def ok(data: Any = None, message: Optional[str] = None) -> dict:
    """构造统一成功响应体，供新端点复用。

    Example:
        return ok(MyData(...), message="ok")
    """
    return {"success": True, "message": message, "data": data}


def fail(message: str, data: Any = None) -> dict:
    """构造统一失败响应体（业务层失败，HTTP 状态仍由端点决定）。"""
    return {"success": False, "message": message, "data": data}
