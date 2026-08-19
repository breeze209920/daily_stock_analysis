# -*- coding: utf-8 -*-
"""
版本与部署指纹接口

提供 /api/v1/system/version：
- 返回构建信息（build_time / git_sha）与前后端指纹（frontend_md5 / backend_md5），
  用于部署后快速确认服务器运行的是哪个版本。
- 构建信息由 scripts/generate_deploy_info.py 在打包时生成到 src/deploy_info.json，
  随后端一起部署；文件缺失时优雅降级为运行时计算值。
"""

from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
from typing import Any, Dict, Optional

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

logger = logging.getLogger(__name__)

router = APIRouter()

PROJECT_ROOT = Path(__file__).resolve().parents[3]
_DEPLOY_INFO_PATH = PROJECT_ROOT / "src" / "deploy_info.json"
_FRONTEND_INDEX_PATH = PROJECT_ROOT / "static" / "index.html"

DEFAULT_VERSION = "1.0.0"


class SystemVersionResponse(BaseModel):
    """系统版本与部署指纹响应"""

    version: str = Field(..., description="系统版本号")
    git_sha: str = Field(..., description="部署时的 git 提交短哈希（无 git 时为 unknown）")
    build_time: Optional[str] = Field(None, description="打包/构建时间（ISO8601）")
    frontend_md5: Optional[str] = Field(None, description="当前 static/index.html 的 md5")
    backend_md5: str = Field(..., description="部署时后端代码清单指纹")

    model_config = ConfigDict(json_schema_extra={
        "example": {
            "version": "1.0.0",
            "git_sha": "16decf0",
            "build_time": "2026-08-15T22:20:00+08:00",
            "frontend_md5": "54f1831212ae39aee04502532bddad1d",
            "backend_md5": "abc123...",
        }
    })


def _md5_of_file(path: Path) -> Optional[str]:
    """计算文件 md5，不存在或不可读时返回 None。"""
    try:
        h = hashlib.md5()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def _load_deploy_info() -> Dict[str, Any]:
    """读取打包时生成的部署指纹；缺失时返回空字典。"""
    try:
        with open(_DEPLOY_INFO_PATH, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
    except (OSError, ValueError):
        pass
    return {}


@router.get("", response_model=SystemVersionResponse, tags=["System"])
@router.get("/", response_model=SystemVersionResponse, include_in_schema=False)
async def system_version() -> SystemVersionResponse:
    """返回系统版本与部署指纹（无需鉴权，供部署验证与监控使用）。"""
    info = _load_deploy_info()
    return SystemVersionResponse(
        version=str(info.get("version") or DEFAULT_VERSION),
        git_sha=str(info.get("git_sha") or "unknown"),
        build_time=info.get("build_time"),
        frontend_md5=_md5_of_file(_FRONTEND_INDEX_PATH) or info.get("frontend_md5"),
        backend_md5=str(info.get("backend_md5") or "unknown"),
    )
