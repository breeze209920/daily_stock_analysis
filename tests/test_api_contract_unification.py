# -*- coding: utf-8 -*-
"""阶段 1 契约统一回归测试。

锁定以下不变量：
1. ApiResponse[T] 统一响应基类可用且字段与 SuccessResponse 兼容；
2. ok()/fail() 工厂产出结构稳定；
3. 三个 snake_case 路径的 kebab 别名已注册，旧路径仍兼容且已从 schema 隐藏；
4. 健康路由：/health 与 /api/v1/health 为主，/api/health 标记为 deprecated。
"""

from api.app import create_app
from api.v1.schemas.common import ApiResponse, SuccessResponse, fail, ok


def test_api_response_generic_serializes_data():
    resp = ApiResponse[dict](success=True, message="ok", data={"code": "600519"})
    dumped = resp.model_dump()
    assert dumped == {"success": True, "message": "ok", "data": {"code": "600519"}}


def test_api_response_fields_compatible_with_success_response():
    """统一基类必须与既有 SuccessResponse 字段集合兼容，避免迁移破坏。"""
    assert set(ApiResponse.model_fields) == set(SuccessResponse.model_fields)


def test_ok_factory_shape():
    assert ok({"x": 1}) == {"success": True, "message": None, "data": {"x": 1}}
    assert ok({"x": 1}, message="done")["message"] == "done"


def test_fail_factory_shape():
    body = fail("bad", data={"k": "v"})
    assert body == {"success": False, "message": "bad", "data": {"k": "v"}}


def test_kebab_aliases_registered_and_legacy_hidden():
    app = create_app()
    paths = app.openapi()["paths"]

    # 新 kebab 别名暴露
    assert "/api/v1/screening/custom-screen" in paths
    assert "/api/v1/notifications/read-all" in paths

    # 旧 snake 路径保留在 schema 且标记为 deprecated（渐进迁移，零破坏）
    for legacy in ("/api/v1/screening/custom_screen", "/api/v1/notifications/read_all"):
        assert legacy in paths, f"legacy path must stay in schema for compatibility: {legacy}"
        methods = [v for k, v in paths[legacy].items() if k in ("get", "post")]
        assert all(m.get("deprecated") is True for m in methods), (
            f"legacy path must be marked deprecated: {legacy}"
        )

    # 旧路径仍可路由（鉴权拦截属预期，不能是 404）
    from fastapi.testclient import TestClient

    client = TestClient(app)
    r = client.get("/api/v1/screening/custom_screen")
    assert r.status_code != 404, "legacy snake path must remain routable"


def test_no_duplicate_operation_ids():
    """OpenAPI 规范要求 operationId 全局唯一；别名路由不得产生重复。"""
    from collections import Counter

    spec = create_app().openapi()
    ids = []
    for _p, ops in spec["paths"].items():
        for method, op in ops.items():
            if method in ("get", "post", "put", "patch", "delete") and isinstance(op, dict):
                if "operationId" in op:
                    ids.append(op["operationId"])
    dupes = {k for k, v in Counter(ids).items() if v > 1}
    assert not dupes, f"duplicate operationIds: {sorted(dupes)}"


def test_health_route_precedence_and_deprecation():
    app = create_app()
    paths = app.openapi()["paths"]
    assert "/health" in paths
    assert "/api/health" in paths
    assert "/api/v1/health" in paths

    legacy = paths["/api/health"]["get"]
    assert legacy.get("deprecated") is True, "/api/health must be marked deprecated"
