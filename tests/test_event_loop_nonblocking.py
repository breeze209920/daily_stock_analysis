# -*- coding: utf-8 -*-
"""事件循环非阻塞回归守卫。

背景：uvicorn 单进程只有一个事件循环，任何在 ``async def`` 端点里直接执行的
同步阻塞调用（PBKDF2 口令校验、同步 httpx 访问授权中心、同步 SQLite 写库）
都会把整个进程的其它请求一起冻住——线上表现为健康检查超时、静态资源无响应。

本测试两层守卫：

1. ``test_blocking_password_check_does_not_stall_health``：真实调用 ``auth_login``，
   把口令校验替换成 0.5s 的同步阻塞；并发请求 ``/health``，断言健康检查在
   阻塞期间仍能快速返回（即校验已在线程池执行）。
2. ``test_no_async_endpoint_calls_blocking_io_directly``：AST 静态扫描，
   防止后续新增的异步路由把已知阻塞调用直接写回事件循环。
"""

from __future__ import annotations

import ast
import asyncio
import pathlib
import sys
import threading
import time

import httpx
import pytest
from fastapi import FastAPI

from api.v1.endpoints import analysis as analysis_endpoint
from api.v1.endpoints import auth as auth_endpoint

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]
ENDPOINT_DIR = REPO_ROOT / "api" / "v1" / "endpoints"

# 已知会同步阻塞的调用（网络 / 口令派生 / 子进程 / 同步 sqlite），按调用名的点分后缀匹配。
_BLOCKING_CALLS = frozenset({
    "verify_password",
    "verify_stored_password",
    "set_initial_password",
    "change_password",
    "is_auth_enabled",
    "is_password_set",
    "is_password_changeable",
    "has_stored_password",
    "verify_session",
    "create_session",
    "resolve_route_regime",
    "_sync_forecast_to_pool",
    "_today_prediction_for",
    "deterministic_forecast",
    "authenticate",
    "pbkdf2_hmac",
    "LicenseActivationService",
    "PlatformLicenseGuard",
    "httpx.Client",
    "requests.get",
    "requests.post",
    "urlopen",
    "sqlite3.connect",
    "subprocess.run",
    "time.sleep",
})

_OFFLOAD_MARKERS = ("run_in_threadpool", "to_thread", "run_in_executor")


def _build_auth_app() -> FastAPI:
    app = FastAPI()
    app.include_router(auth_endpoint.router, prefix="/api/v1/auth")

    @app.get("/health")
    async def health() -> dict:
        return {"status": "ok"}

    return app


def test_blocking_password_check_does_not_stall_health(monkeypatch: pytest.MonkeyPatch) -> None:
    """口令校验阻塞 0.5s 期间，/health 仍应在 0.25s 内返回。"""

    def slow_verify(_password: str) -> bool:
        time.sleep(0.5)
        return False

    monkeypatch.setattr(auth_endpoint, "is_auth_enabled", lambda: True)
    monkeypatch.setattr(auth_endpoint, "is_password_set", lambda: True)
    monkeypatch.setattr(auth_endpoint, "check_rate_limit", lambda _ip: True)
    monkeypatch.setattr(auth_endpoint, "record_login_failure", lambda _ip: None)
    monkeypatch.setattr(auth_endpoint, "verify_password", slow_verify)

    app = _build_auth_app()

    async def scenario() -> tuple[float, int, float]:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            login_task = asyncio.create_task(
                client.post("/api/v1/auth/login", json={"password": "wrong-password"})
            )
            await asyncio.sleep(0.05)  # 等登录请求进入阻塞点
            started = time.perf_counter()
            health_resp = await client.get("/health")
            health_latency = time.perf_counter() - started
            login_resp = await login_task
            return health_latency, login_resp.status_code, health_resp.status_code

    health_latency, login_status, health_status = asyncio.run(scenario())

    assert login_status == 401
    assert health_status == 200
    # 未移出事件循环时健康检查会被整段阻塞 ≈0.45s；移出后应远小于 0.25s。
    assert health_latency < 0.25, f"health blocked by login for {health_latency:.3f}s"


def test_blocking_session_creation_does_not_stall_health(monkeypatch: pytest.MonkeyPatch) -> None:
    """首次写 session secret 阻塞时，健康探针仍应快速返回。"""
    def slow_create_session() -> str:
        time.sleep(0.5)
        return "nonce.1.signature"

    monkeypatch.setattr(auth_endpoint, "is_auth_enabled", lambda: True)
    monkeypatch.setattr(auth_endpoint, "is_password_set", lambda: False)
    monkeypatch.setattr(auth_endpoint, "check_rate_limit", lambda _ip: True)
    monkeypatch.setattr(auth_endpoint, "set_initial_password", lambda _password: None)
    monkeypatch.setattr(auth_endpoint, "clear_rate_limit", lambda _ip: None)
    monkeypatch.setattr(auth_endpoint, "create_session", slow_create_session)

    app = _build_auth_app()

    async def scenario() -> tuple[float, int, int]:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            login_task = asyncio.create_task(
                client.post(
                    "/api/v1/auth/login",
                    json={"password": "new-password", "passwordConfirm": "new-password"},
                )
            )
            await asyncio.sleep(0.05)
            started = time.perf_counter()
            health_resp = await client.get("/health")
            health_latency = time.perf_counter() - started
            login_resp = await login_task
            return health_latency, login_resp.status_code, health_resp.status_code

    health_latency, login_status, health_status = asyncio.run(scenario())
    assert login_status == 200
    assert health_status == 200
    assert health_latency < 0.25, f"health blocked by session creation for {health_latency:.3f}s"


@pytest.mark.parametrize(
    "blocking_step",
    [
        "resolve_route_regime",
        "_sync_forecast_to_pool",
        "_today_prediction_for",
        "deterministic_fallback",
    ],
)
def test_forecast_sync_storage_steps_do_not_stall_health(
    monkeypatch: pytest.MonkeyPatch,
    blocking_step: str,
) -> None:
    """动态路由/池同步/今日预测的慢同步路径期间，健康探针仍须可响应。"""
    from src.services import forecast_router as forecast_router_module
    from src.services.forecast_router import ForecastRouter
    from src.services.kronos import evaluation

    monkeypatch.setenv("FORECAST_AUTO_ROUTE", "true")
    monkeypatch.setenv("FORECAST_ENGINE_MODE", "engine")
    monkeypatch.setattr(forecast_router_module, "router", ForecastRouter())
    monkeypatch.setattr(evaluation, "get_cached_evaluation", lambda **_kwargs: None)

    app = FastAPI()
    app.include_router(analysis_endpoint.router, prefix="/api/v1/analysis")

    @app.get("/health")
    async def health() -> dict:
        return {"status": "ok"}

    slow_started = asyncio.Event()
    release_slow_step = threading.Event()
    event_loop: asyncio.AbstractEventLoop | None = None

    def maybe_delay(step_name: str, return_value):
        def call(*_args, **_kwargs):
            if blocking_step == step_name:
                assert event_loop is not None
                event_loop.call_soon_threadsafe(slow_started.set)
                release_slow_step.wait(timeout=3.0)
            return return_value
        return call

    monkeypatch.setattr(
        forecast_router_module,
        "resolve_route_regime",
        maybe_delay("resolve_route_regime", "range"),
    )
    monkeypatch.setattr(
        analysis_endpoint,
        "_sync_forecast_to_pool",
        maybe_delay("_sync_forecast_to_pool", None),
    )
    monkeypatch.setattr(
        analysis_endpoint,
        "_today_prediction_for",
        maybe_delay("_today_prediction_for", None),
    )
    forecast_result = {"success": True, "stock_code": "600519", "model_type": "engine-v3"}
    if blocking_step == "deterministic_fallback":
        # Simulate the optional Kronos service import failing so the explicit
        # deterministic fallback branch is exercised.
        monkeypatch.setitem(sys.modules, "src.services.kronos.service", None)
    monkeypatch.setattr(
        "src.services.kronos.deterministic.deterministic_forecast",
        maybe_delay("deterministic_fallback", forecast_result),
    )

    async def scenario() -> tuple[bool, int, int]:
        nonlocal event_loop
        event_loop = asyncio.get_running_loop()
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            safety_release = threading.Timer(4.0, release_slow_step.set)
            safety_release.daemon = True
            safety_release.start()
            forecast_task = asyncio.create_task(
                client.post(
                    "/api/v1/analysis/forecast",
                    json={"stock_code": "600519", "fast_only": True},
                )
            )
            try:
                await asyncio.wait_for(slow_started.wait(), timeout=5.0)
                health_response = await asyncio.wait_for(client.get("/health"), timeout=1.0)
                health_before_release = not release_slow_step.is_set()
            finally:
                release_slow_step.set()
                safety_release.cancel()
            forecast_response = await asyncio.wait_for(forecast_task, timeout=3.0)
            return health_before_release, health_response.status_code, forecast_response.status_code

    health_before_release, health_status, forecast_status = asyncio.run(scenario())
    assert health_status == 200
    assert forecast_status == 200
    assert health_before_release, f"health waited for {blocking_step} to finish"


def _iter_async_route_handlers(path: pathlib.Path):
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    route_attrs = {"get", "post", "put", "patch", "delete", "head", "options", "api_route"}
    for node in tree.body:
        if not isinstance(node, ast.AsyncFunctionDef):
            continue
        decorators = {
            d.func.attr
            for d in node.decorator_list
            if isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute)
        }
        if decorators & route_attrs:
            yield node


def _dotted_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        prefix = _dotted_name(node.value)
        return f"{prefix}.{node.attr}" if prefix else node.attr
    if isinstance(node, ast.Call):
        return _dotted_name(node.func)
    return ""


def _direct_calls(handler: ast.AsyncFunctionDef) -> list[tuple[str, ast.AST]]:
    """收集处理器自身（不含嵌套函数）里的调用，跳过已 await / 已显式投递线程池的调用。"""
    found: list[tuple[str, ast.AST]] = []

    def walk(node: ast.AST, awaited: bool, offloaded: bool) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            return
        if isinstance(node, ast.Await):
            for child in ast.iter_child_nodes(node):
                walk(child, True, offloaded)
            return
        if isinstance(node, ast.Call):
            name = _dotted_name(node.func)
            if name in _OFFLOAD_MARKERS:
                for child in ast.iter_child_nodes(node):
                    walk(child, awaited, True)
                return
            if not awaited and not offloaded and name:
                found.append((name, node))
        for child in ast.iter_child_nodes(node):
            walk(child, awaited, offloaded)

    for stmt in handler.body:
        walk(stmt, False, False)
    return found


def _matches_blocking(name: str) -> bool:
    for candidate in _BLOCKING_CALLS:
        if name == candidate or name.endswith("." + candidate):
            return True
    return False


def test_no_async_endpoint_calls_blocking_io_directly() -> None:
    """异步路由处理器不得直接同步调用已知阻塞 API（必须显式移出事件循环）。"""
    violations: list[str] = []
    for path in sorted(ENDPOINT_DIR.glob("*.py")):
        for node in _iter_async_route_handlers(path):
            hits = sorted({name for name, _ in _direct_calls(node) if _matches_blocking(name)})
            if hits:
                violations.append(f"{path.name}:{node.name} -> {', '.join(hits)}")
    assert not violations, "异步端点内存在未移出事件循环的阻塞调用: " + "; ".join(violations)


def test_platform_license_handlers_offload_to_threadpool() -> None:
    """平台授权相关端点（同步 httpx 访问授权中心）必须经线程池执行。"""
    source = (ENDPOINT_DIR / "platform_auth.py").read_text(encoding="utf-8-sig")
    tree = ast.parse(source)
    targets = {
        "platform_auth_status",
        "platform_authorization_detail",
        "platform_rebind_current_device",
        "platform_login",
        "platform_change_password",
        "platform_membership_notice",
        "platform_authorization_notice",
        "platform_logout",
    }
    seen: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.AsyncFunctionDef) and node.name in targets:
            segment = ast.get_source_segment(source, node) or ""
            assert any(marker in segment for marker in _OFFLOAD_MARKERS), (
                f"{node.name} 未把阻塞调用移出事件循环"
            )
            seen.add(node.name)
    assert seen == targets, f"缺少端点检查: {sorted(targets - seen)}"


_BATCH_ONE_DB_HANDLERS = {
    "notepad.py": {"list_notes", "create_note", "get_note", "update_note", "delete_note", "clear_notes"},
    "temp_holdings.py": {
        "get_candidate",
        "get_today",
        "get_confirmed",
        "get_history",
        "confirm_candidate",
        "undo_candidate",
        "ignore_candidate",
    },
    "market_review.py": {
        "get_latest_market_review",
        "get_market_review_history",
        "refresh_market_force_map",
    },
    "pre_market.py": {"get_latest_pre_market", "get_pre_market_history"},
    "jiayi_score.py": {"get_meta", "get_snapshot", "post_refresh"},
}


def test_batch_one_db_handlers_offload_to_threadpool() -> None:
    """Phase 1 首批零 await 端点（同步 SQLite/文件读写）必须经线程池执行。"""
    for filename, targets in _BATCH_ONE_DB_HANDLERS.items():
        source = (ENDPOINT_DIR / filename).read_text(encoding="utf-8-sig")
        tree = ast.parse(source)
        seen: set[str] = set()
        for node in tree.body:
            if isinstance(node, ast.AsyncFunctionDef) and node.name in targets:
                segment = ast.get_source_segment(source, node) or ""
                assert any(marker in segment for marker in _OFFLOAD_MARKERS), (
                    f"{filename}:{node.name} 未把同步 DB/文件读写移出事件循环"
                )
                seen.add(node.name)
        assert seen == targets, f"{filename} 缺少端点检查: {sorted(targets - seen)}"


# 纯内存、无阻塞 IO，允许保持 async def 的例外（新增例外需在此显式登记）。
_ZERO_AWAIT_ASYNC_ALLOWLIST = {("health.py", "health_check")}


def test_no_new_zero_await_async_route_handlers() -> None:
    """禁止新增「async 但零 await」的路由处理器：它们会阻塞事件循环。

    同步处理器请直接用 ``def``（FastAPI 自动进线程池），或保留 ``async def``
    并把阻塞 body 用 ``run_in_threadpool`` 投递。唯一例外是纯内存的 health_check。
    """
    violations: list[str] = []
    for path in sorted(ENDPOINT_DIR.glob("*.py")):
        source = path.read_text(encoding="utf-8-sig")
        tree = ast.parse(source)
        route_attrs = {"get", "post", "put", "patch", "delete", "head", "options", "api_route"}
        for node in tree.body:
            if not isinstance(node, ast.AsyncFunctionDef):
                continue
            decorators = {
                d.func.attr
                for d in node.decorator_list
                if isinstance(d, ast.Call) and isinstance(d.func, ast.Attribute)
            }
            if not decorators & route_attrs:
                continue
            if (path.name, node.name) in _ZERO_AWAIT_ASYNC_ALLOWLIST:
                continue
            segment = ast.get_source_segment(source, node) or ""
            if any(marker in segment for marker in _OFFLOAD_MARKERS):
                continue
            has_await = any(
                isinstance(child, (ast.Await, ast.AsyncFor, ast.AsyncWith))
                for child in ast.walk(node)
            )
            if not has_await:
                violations.append(f"{path.name}:{node.name}")
    assert not violations, (
        "存在 async 但零 await 的路由处理器（会阻塞事件循环），请改为 def 或 run_in_threadpool: "
        + ", ".join(violations)
    )
