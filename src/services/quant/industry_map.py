# -*- coding: utf-8 -*-
"""个股行业映射（只读、离线、fail-open）。

为什么单独一层
--------------
横截面相对强弱原先只做「全市场分位」。板块普涨时（例如某天新能源整体 +3%），
同一板块的票会集体排到前列，分位看起来很强，但那只是 beta，不是个股 alpha。
行业中性化需要的输入只有「代码 → 行业」这一条，与行情、模型、台账都无关，
因此单独成模块，供 ``relative_strength`` 与报告脚本共用。

数据来源
--------
``data/industry_hierarchy.json``（申万一级/二级 + 成分股），由
``scripts/sync_industry_hierarchy.py`` 生成，本地已有 31 个一级行业 / 5220 只成分股。
路径沿用 ``DSA_INDUSTRY_HIERARCHY_PATH``（与行业势力图同一份文件，不新增配置项）。

口径
----
- ``level="sw1"``（默认）：申万一级，约 170 只/组，行业中性化分组更稳；
- ``level="sw2"``：申万二级，约 40 只/组，更细但小分组多，需配合 ``min_industry_size``。
- 文件缺失 / 损坏 / 代码不在成分表：``industry_of`` 返回 ``None``，调用方退回全市场分位，
  **不允许**伪造行业名。
"""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

DEFAULT_LEVEL = "sw1"
#: 层级名 → ``levels[n]`` 的下标（0 = 申万一级，1 = 二级）。
LEVEL_INDEX = {"sw1": 0, "sw2": 1}

_CACHE: Dict[str, Any] = {"key": None, "payload": {}}
_LOCK = threading.Lock()


def hierarchy_path() -> Path:
    """层级词典路径（与 ``industry_hierarchy_service`` 共用同一个环境变量）。"""
    configured = (os.getenv("DSA_INDUSTRY_HIERARCHY_PATH") or "").strip()
    if configured:
        return Path(configured).expanduser()
    return Path(__file__).resolve().parents[3] / "data" / "industry_hierarchy.json"


def _normalize_code(raw: Any) -> str:
    """把 ``600519`` / ``600519.SH`` / ``sh600519`` 统一成裸 6 位代码。

    审计 M10：行业板块映射键——从可能含噪声的文本中提取数字并 zfill 6 位，
    宽容提取语义（与校验/剥离两族均不同），有意独立。
    """
    digits = "".join(ch for ch in str(raw or "") if ch.isdigit())
    if not digits:
        return ""
    if len(digits) > 6:
        digits = digits[-6:]
    return digits.zfill(6)


def _normalize_level(level: Optional[str]) -> str:
    value = str(level or DEFAULT_LEVEL).strip().lower()
    return value if value in LEVEL_INDEX else DEFAULT_LEVEL


def _build_map(payload: Dict[str, Any], level: str) -> Dict[str, str]:
    levels = payload.get("levels")
    if not isinstance(levels, list) or not levels:
        return {}
    out: Dict[str, str] = {}
    if level == "sw2":
        for level1 in levels:
            for child in level1.get("children") or []:
                name = str(child.get("name") or "").strip()
                if not name:
                    continue
                for raw in child.get("members") or []:
                    code = _normalize_code(raw)
                    if code:
                        out.setdefault(code, name)
        return out
    for level1 in levels:
        name = str(level1.get("name") or "").strip()
        if not name:
            continue
        for child in level1.get("children") or []:
            for raw in child.get("members") or []:
                code = _normalize_code(raw)
                if code:
                    out.setdefault(code, name)
    return out


def load_industry_map(level: Optional[str] = None) -> Dict[str, str]:
    """读取「代码 → 行业名」（按文件 mtime 缓存）；缺失/损坏返回空字典。"""
    scheme = _normalize_level(level)
    path = hierarchy_path()
    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        return {}
    key = f"{path}|{mtime}|{scheme}"
    with _LOCK:
        if _CACHE.get("key") == key and isinstance(_CACHE.get("payload"), dict):
            return _CACHE["payload"]
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - 词典坏了不能打挂分析主流程
        logger.warning("[行业映射] 读取失败 %s: %s", path, exc)
        return {}
    mapping = _build_map(payload if isinstance(payload, dict) else {}, scheme)
    with _LOCK:
        _CACHE.update({"key": key, "payload": mapping})
    return mapping


def industry_of(code: Any, level: Optional[str] = None) -> Optional[str]:
    """单只代码的行业名；未收录返回 ``None``（调用方按「无行业」处理）。"""
    normalized = _normalize_code(code)
    if not normalized:
        return None
    return load_industry_map(level).get(normalized)


def clear_cache() -> None:
    """测试 / 同步词典后热更新用。"""
    with _LOCK:
        _CACHE.update({"key": None, "payload": {}})


def describe(level: Optional[str] = None) -> Dict[str, Any]:
    """当前映射状态（供报告回显与测试断言）。"""
    scheme = _normalize_level(level)
    mapping = load_industry_map(scheme)
    path = hierarchy_path()
    return {
        "path": str(path),
        "exists": path.is_file(),
        "level": scheme,
        "codes": len(mapping),
        "industries": len(set(mapping.values())),
    }
