# -*- coding: utf-8 -*-
"""守护：forecast_klines 附加自评估时必须透传 top_p，避免缓存键错配。

背景（2026-12-19 bug 修复）：
    评估缓存键 v2 已把 top_p 纳入（src/services/kronos/evaluation.py::_cache_key），
    写入侧 evaluate_forecast_history 用请求实际 top_p 写缓存。若 endpoint 的
    get_cached_evaluation 调用点漏传 top_p，则读侧回落默认 0.9，导致非默认
    top_p 请求永远读不到刚写入的评估值，每次都重复推理。

缓存层语义（传了 top_p 能区分）已由 test_kronos_evaluation.py 覆盖；
本测试锁定的是**调用点契约**——参数必须从 request 透传，防止未来再次遗漏。
用 AST 静态检查，不依赖 torch 或复杂运行时 mock。
"""
from __future__ import annotations

import ast
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[1]
_ANALYSIS_PY = _REPO_ROOT / "api" / "v1" / "endpoints" / "analysis.py"


def _find_calls(tree: ast.AST, func_name: str) -> list[ast.Call]:
    return [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == func_name
    ]


def test_forecast_klines_passes_top_p_to_evaluation_cache() -> None:
    tree = ast.parse(_ANALYSIS_PY.read_text(encoding="utf-8"))
    calls = _find_calls(tree, "get_cached_evaluation")
    assert calls, "forecast_klines 中未找到 get_cached_evaluation 调用点"

    for call in calls:
        kw_names = {kw.arg for kw in call.keywords}
        assert "top_p" in kw_names, (
            "get_cached_evaluation 调用点未透传 top_p：缓存键 v2 含 top_p，"
            "漏传会让非默认 top_p 请求读不到刚写入的评估缓存"
        )
        # 必须来自 request，而非写死的默认值
        top_p_kw = next(kw for kw in call.keywords if kw.arg == "top_p")
        assert isinstance(top_p_kw.value, ast.Attribute), "top_p 必须取自 request.top_p"
        assert top_p_kw.value.attr == "top_p"
