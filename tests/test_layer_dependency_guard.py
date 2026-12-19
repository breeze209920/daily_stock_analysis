# -*- coding: utf-8 -*-
"""架构守护：业务层（src/）不得反向 import 接口层（api/v1/endpoints）。

背景（架构重构 2026-12-19）：
    日线取数 ``_fetch_daily_bars``、指数判定 ``_cn_index_symbol`` 原定义在
    ``api/v1/endpoints/kline.py``，却被多个业务层模块跨层引用——接口层私有函数
    事实成了公共服务，构成分层倒置。本轮已把它们下沉为
    ``src/services/daily_bar_fetch.py`` 的唯一实现，业务层改为直接依赖 services。

本测试把这条边界固化为 CI 门禁：
    - 扫描 ``src/`` 下所有 .py，用 AST 检出任何 ``from api.v1.endpoints... import ...``；
    - 存量未下沉项列入 ``BASELINE_ENDPOINT_IMPORTS`` 白名单（附 TODO，逐项清理）；
    - 任何**新增**的反向引用都会让测试失败，防止分层倒置回潮。

白名单只按「文件路径 + 导入符号」精确匹配；删掉某处引用后白名单条目不会被误用，
但如果把旧引用换到别的文件、或导入新符号，都会被拦下。
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

_REPO_ROOT = Path(__file__).resolve().parents[1]
_SRC_DIR = _REPO_ROOT / "src"

# 存量白名单：架构重构时尚未下沉的接口层引用（逐项带 TODO，清理后从此处删除）。
# 键 = 相对 src/ 的 POSIX 路径，值 = 该文件中允许从 api.v1.endpoints 导入的符号集合。
BASELINE_ENDPOINT_IMPORTS: dict[str, set[str]] = {
    # TODO(架构债): 次日预测校验应下沉到 services/verification，勿长期依赖 endpoint
    "core/analysis_orchestration.py": {"verify_tracked_predictions"},
    # TODO(架构债): 大盘天气计算应下沉到 services/market_weather，websocket 直接依赖 services
    "nodes/web/websocket.py": {"_compute_market_weather"},
    # TODO(架构债): 历史详情取数应下沉到 services/history，缓存层直接依赖 services
    "services/pool_analysis_cache.py": {"get_history_detail"},
    # TODO(架构债): 股票名解析随 _fetch_daily_bars 一并下沉到 services/daily_bar_fetch
    "services/screening_service.py": {"_get_stock_name"},
    # TODO(架构债): 天气缓存清理应下沉到 services/weather_pool 的公共 API
    "services/system_cache_service.py": {"clear_weather_cache"},
}


def _scan_endpoint_imports() -> list[tuple[str, str]]:
    """返回 src/ 下所有 (相对路径, 从 api.v1.endpoints 导入的符号)。"""
    found: list[tuple[str, str]] = []
    for py in _SRC_DIR.rglob("*.py"):
        if "__pycache__" in py.parts:
            continue
        try:
            tree = ast.parse(py.read_text(encoding="utf-8", errors="ignore"))
        except (SyntaxError, OSError):
            continue
        rel = py.relative_to(_SRC_DIR).as_posix()
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            if not node.module or not node.module.startswith("api.v1.endpoints"):
                continue
            for alias in node.names:
                found.append((rel, alias.name))
    return found


def test_no_new_business_to_endpoint_imports():
    """白名单之外的任何 src/ -> api/v1/endpoints 引用都是新增的分层倒置。"""
    unexpected: list[str] = []
    for rel, symbol in _scan_endpoint_imports():
        allowed = BASELINE_ENDPOINT_IMPORTS.get(rel, set())
        if symbol not in allowed:
            unexpected.append(f"{rel}: from api.v1.endpoints import {symbol}")
    assert not unexpected, (
        "业务层不得新增对接口层的反向 import（应下沉到 src/services 后直接依赖）:\n"
        + "\n".join(unexpected)
    )


def test_baseline_whitelist_has_no_stale_entries():
    """白名单里出现过、但已不再反向引用的符号应被删除（防止清单腐化）。"""
    present = set(_scan_endpoint_imports())
    stale: list[str] = []
    for rel, symbols in BASELINE_ENDPOINT_IMPORTS.items():
        for symbol in symbols:
            if (rel, symbol) not in present:
                stale.append(f"{rel}: {symbol}")
    assert not stale, (
        "这些反向引用已清理，请从 BASELINE_ENDPOINT_IMPORTS 删除对应条目:\n"
        + "\n".join(stale)
    )


def test_daily_bar_fetch_is_single_implementation():
    """_fetch_daily_bars 在 kline.py 必须是别名转发，不得重新出现函数体实现。"""
    kline_src = (_REPO_ROOT / "api" / "v1" / "endpoints" / "kline.py").read_text(
        encoding="utf-8"
    )
    tree = ast.parse(kline_src)
    func_names = {
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    # 取数实现已下沉，kline.py 顶层不应再定义同名函数（只保留别名）
    assert "_fetch_daily_bars" not in func_names
    assert "fetch_daily_bars" not in func_names
    # 别名转发必须存在
    assert "_fetch_daily_bars = fetch_daily_bars" in kline_src

    # 唯一实现在 services 层
    from src.services.daily_bar_fetch import fetch_daily_bars

    assert callable(fetch_daily_bars)
