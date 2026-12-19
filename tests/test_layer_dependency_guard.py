# -*- coding: utf-8 -*-
"""架构守护：业务层（src/）不得反向 import 接口层（api/v1/endpoints）。

背景（架构重构 2026-12-19）：
    日线取数 ``_fetch_daily_bars``、指数判定 ``_cn_index_symbol`` 原定义在
    ``api/v1/endpoints/kline.py``，却被多个业务层模块跨层引用——接口层私有函数
    事实成了公共服务，构成分层倒置。本轮已把它们下沉为
    ``src/services/daily_bar_fetch.py`` 的唯一实现，业务层改为直接依赖 services。

本测试把这条边界固化为 CI 门禁：
    - 扫描 ``src/`` 下所有 .py，用 AST 检出任何 ``from api.v1.endpoints... import ...``；
    - 白名单收录两类：① 已下沉但保留兼容的存量项；② 评审后认定的有意例外（附理由）；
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

# 白名单：已评审的 endpoint 跨层引用例外。
# 键 = 相对 src/ 的 POSIX 路径，值 = 该文件中允许从 api.v1.endpoints 导入的符号集合。
#
# 这两项刻意保留在 endpoint 层，原因不是"还没来得及下沉"，而是下沉会破坏现有契约：
#   - verify_tracked_predictions: 真路由 handler（@router.post("/verify")），7 个判定
#     helper 与单条 verify handler 共用；下沉要么制造两份实现，要么把 HTTPException
#     依赖搬进 services。orchestration 调的是无 Depends 注入的对账函数本体。
#   - get_history_detail: 返回 AnalysisReport schema + Depends 注入；pool_analysis_cache
#     必须复用 endpoint 的构造函数，才能保证写回公共池的 payload 与前端
#     historyApi.getDetail() 拿到的一模一样（见该调用点注释的历史 bug 记录）。
#
# 若未来要清理，正确方向是"抽纯业务核心到 services + endpoint 保留 HTTP 包装"，
# 而非把 handler 整体搬走。新增任何其它跨层引用仍会被本测试拦截。
BASELINE_ENDPOINT_IMPORTS: dict[str, set[str]] = {
    "core/analysis_orchestration.py": {"verify_tracked_predictions"},
    "services/pool_analysis_cache.py": {"get_history_detail"},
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
    from src.services.daily_bar_fetch import fetch_daily_bars, get_stock_name

    assert callable(fetch_daily_bars)
    # 股票名解析同样下沉，kline.py 只保留别名，不得重新出现函数体
    assert "_get_stock_name" not in func_names
    assert "get_stock_name" not in func_names
    assert "_get_stock_name = get_stock_name" in kline_src
    assert callable(get_stock_name)


def test_market_weather_is_single_implementation():
    """天气计算/缓存清理在 weather.py 必须是别名转发，不得重新出现函数体实现。"""
    weather_src = (_REPO_ROOT / "api" / "v1" / "endpoints" / "weather.py").read_text(
        encoding="utf-8"
    )
    tree = ast.parse(weather_src)
    func_names = {
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }
    # 下沉后 weather.py 顶层不再定义这些计算函数（只保留 endpoint 响应包装）
    for name in (
        "_compute_market_weather",
        "compute_market_weather",
        "_fetch_quotes",
        "fetch_quotes",
        "_tracked_top_codes",
        "tracked_top_codes",
        "_compute_selected_stocks",
        "compute_selected_stocks",
        "clear_weather_cache",
    ):
        assert name not in func_names, f"weather.py 不应重新定义 {name}"
    # 唯一实现在 services 层，且 endpoint 保留别名转发
    from src.services.market_weather import (
        clear_weather_cache,
        compute_market_weather,
        compute_selected_stocks,
    )

    assert "_compute_market_weather = compute_market_weather" in weather_src
    assert "_compute_selected_stocks = compute_selected_stocks" in weather_src
    assert callable(compute_market_weather)
    assert callable(compute_selected_stocks)
    assert callable(clear_weather_cache)
