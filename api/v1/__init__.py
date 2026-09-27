# -*- coding: utf-8 -*-
"""
===================================
API v1 模块初始化
===================================

职责：
1. 按需导出 v1 版本 API 的路由
"""

from importlib import import_module

__all__ = ["api_v1_router"]


def __getattr__(name: str):
    if name == "api_v1_router":
        return import_module("api.v1.router").router
    raise AttributeError(name)
