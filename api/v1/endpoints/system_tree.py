# -*- coding: utf-8 -*-
"""
服务器部署目录浏览接口

提供 GET /api/v1/system/tree：
- 浏览服务器上部署的项目目录（默认项目根），返回条目名称/类型/大小/修改时间，可选文件 md5，
  用于部署后与本地开发目录逐文件核对是否最新、是否对齐。
- 需要登录鉴权（未加入 EXEMPT_PATHS）；路径被限制在项目根目录内，并排除敏感/冗余文件，
  防止目录穿越与敏感信息（.env / 密钥 / 日志 / 构建缓存）泄漏。
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

logger = logging.getLogger(__name__)

router = APIRouter()

PROJECT_ROOT = Path(__file__).resolve().parents[3]

# 敏感 / 冗余条目：目录名直接跳过，文件名命中即跳过
_SENSITIVE_DIRS = frozenset({
    ".git", ".venv", "venv", "env", "node_modules", "__pycache__", "dist", "build",
    ".next", ".idea", ".vscode", ".DS_Store", "coverage", ".pytest_cache",
    ".mypy_cache", ".ruff_cache", ".cache", "static_bak", "backup", "backups",
    "deploy_backup", "old", "bak",
})
_SENSITIVE_PREFIXES = (".env", "id_rsa", "id_ed25519")
_SENSITIVE_SUFFIXES = (
    ".pyc", ".pyo", ".pem", ".key", ".p12", ".pfx", ".tar.gz", ".tgz", ".zip",
    ".gz", ".ipa", ".log", ".sql", ".sqlite", ".db", ".DS_Store", ".map",
)


def _is_sensitive(name: str) -> bool:
    low = name.lower()
    if low in _SENSITIVE_DIRS:
        return True
    if low.startswith(_SENSITIVE_PREFIXES):
        return True
    if low.endswith(_SENSITIVE_SUFFIXES):
        return True
    return False


def _safe_resolve(rel: str) -> Optional[Path]:
    """将相对路径解析到项目根内；越界返回 None。"""
    root = PROJECT_ROOT.resolve()
    target = (root / rel).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return None
    return target


def _md5(path: Path) -> Optional[str]:
    try:
        h = hashlib.md5()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def _mtime(path: Path) -> Optional[str]:
    try:
        ts = path.stat().st_mtime
        return datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds")
    except OSError:
        return None


class TreeEntry(BaseModel):
    name: str = Field(..., description="条目名称")
    type: str = Field(..., description="dir / file")
    path: str = Field(..., description="相对项目根的路径")
    size: Optional[int] = Field(None, description="文件字节数（目录为 null）")
    mtime: Optional[str] = Field(None, description="修改时间（ISO8601，本地时区）")
    md5: Optional[str] = Field(None, description="文件 md5（仅 hash=1 时计算，目录为 null）")


class SystemTreeResponse(BaseModel):
    root: str = Field(..., description="项目根绝对路径")
    path: str = Field(..., description="当前相对路径")
    version: Dict[str, Any] = Field(default_factory=dict, description="部署指纹（src/deploy_info.json）")
    entries: List[TreeEntry] = Field(..., description="当前目录条目")


def _load_deploy_info() -> Dict[str, Any]:
    info_path = PROJECT_ROOT / "src" / "deploy_info.json"
    try:
        with open(info_path, encoding="utf-8") as f:
            import json
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _build_system_tree(path: str, with_hash: bool, limit: int) -> SystemTreeResponse:
    target = _safe_resolve(path)
    if target is None:
        raise HTTPException(status_code=400, detail={"error": "invalid_path", "message": "路径越出项目根目录"})
    if not target.exists():
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": f"路径不存在: {path}"})
    if not target.is_dir():
        raise HTTPException(status_code=400, detail={"error": "not_a_dir", "message": "仅支持浏览目录"})

    entries: List[TreeEntry] = []
    try:
        names = sorted(os.listdir(target), key=str.lower)
    except OSError as exc:
        raise HTTPException(status_code=500, detail={"error": "read_error", "message": str(exc)})

    root = PROJECT_ROOT.resolve()
    for name in names:
        if _is_sensitive(name):
            continue
        child = target / name
        rel = str(child.relative_to(root))
        try:
            is_dir = child.is_dir()
            size = None if is_dir else child.stat().st_size
        except OSError:
            continue
        entries.append(TreeEntry(
            name=name,
            type="dir" if is_dir else "file",
            path=rel,
            size=size,
            mtime=_mtime(child),
            md5=(None if is_dir else _md5(child)) if with_hash else None,
        ))
        if len(entries) >= limit:
            break

    return SystemTreeResponse(
        root=str(root),
        path=path,
        version=_load_deploy_info(),
        entries=entries,
    )


@router.get("", response_model=SystemTreeResponse, tags=["System"])
@router.get("/", response_model=SystemTreeResponse, include_in_schema=False)
async def system_tree(
    path: str = Query("", description="相对项目根的子目录，如 src/services"),
    hash: bool = Query(False, description="是否计算文件 md5（供本地核对一致性）"),
    limit: int = Query(500, ge=1, le=2000, description="单目录最多返回条目数"),
) -> SystemTreeResponse:
    # 全局核查 2026-12-01 P3：hash=1 时对单目录最多 2000 个文件逐个同步
    # 分块读全量计算 md5——大目录下事件循环冻数秒至数十秒（部署核对场景
    # 正是大目录 + hash=1）。整个构建过程（枚举 + stat + md5）丢线程池，
    # HTTPException 会正常透传回事件循环由 FastAPI 处理。
    return await asyncio.to_thread(_build_system_tree, path, hash, limit)
