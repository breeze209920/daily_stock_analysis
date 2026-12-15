# -*- coding: utf-8 -*-
"""Pytest compatibility hooks."""

from __future__ import annotations

import asyncio
import concurrent.futures
import os
import tempfile
import threading
import time
from collections.abc import Awaitable, Callable
from contextvars import copy_context
from functools import wraps
from typing import Any, TypeVar
from warnings import warn

import anyio.to_thread
import fastapi.testclient
import httpx
import pytest
import starlette.testclient
from anyio._backends import _asyncio

import src.logging_config as logging_config

os.environ.setdefault("DSA_DISABLE_STARTUP_CLEANUP", "1")
# API contract tests exercise routes without a platform browser session by
# default. Keep the multi-user gate off inside pytest; platform-auth tests
# explicitly enable it in their own fixtures.
os.environ.setdefault("STOCK_PLATFORM_ENABLED", "false")

T = TypeVar("T")

# ─── 测试环境隔离 ──────────────────────────────────────────────────────────
# 多个模块（scripts/*.py、main.py、api 导入链）会在导入期调用 setup_env()，
# 若 ENV_FILE 未设置，它们会把项目根 .env 写入 os.environ，污染整个 pytest
# 会话（收集期先于任何测试执行）。这里在会话开始前把 ENV_FILE 指向一个空
# .env，使所有导入期的 setup_env() 加载空文件而不是根 .env；各测试在
# setUp 中自行覆盖 ENV_FILE 不受影响。与下方 CLICKHOUSE 隔离 fixture 同模式。
_ENV_ISOLATION_FILE = tempfile.NamedTemporaryFile(
    mode="w",
    suffix=".env",
    prefix="dsa_test_env_",
    delete=False,
)
_ENV_ISOLATION_FILE.write("\n")
_ENV_ISOLATION_FILE.close()
if "ENV_FILE" not in os.environ:
    os.environ["ENV_FILE"] = _ENV_ISOLATION_FILE.name

# litellm 在 DEV 模式下 import 期会执行无参 load_dotenv()
# （litellm/__init__.py、litellm/proxy/proxy_cli.py），绕过 ENV_FILE 直接读取
# 工作目录的项目根 .env，把 LITELLM_MODEL / LITELLM_FALLBACK_MODELS /
# LLM_CHANNELS 等运行时配置写入 os.environ，污染整个 pytest 会话（例如
# system_config 校验读到根 .env 的 fallback 清单后报 unknown_model）。
# 测试进程不需要 litellm proxy 的 .env 自动加载，显式切到 PRODUCTION 关闭它。
os.environ["LITELLM_MODE"] = "PRODUCTION"

# ─── 测试日志隔离 ──────────────────────────────────────────────────────────
# `server.py` 在导入期就调用 `setup_logging(log_prefix="api_server")`，默认写到仓库的
# logs/api_server_<date>.log；而 `tests/test_screening_and_reconciliation.py` 会
# `from server import app`。结果是：pytest 里被测代码的正常 WARNING（例如「台账缺失」
# 的失败降级用例）会和同时在跑的 API 服务混写进同一份线上日志，被误判成线上事故
# （2026-10-28 实测：日志里 4 条「台账读取失败」全部来自测试）。
# 这里在收集期（早于任何测试模块 import）把 setup_logging 的**默认** log_dir 重定向到
# 临时目录；显式传 log_dir 的调用（tests/test_logging_config.py 用 tmp_path）保持原样。
_TEST_LOG_DIR = tempfile.mkdtemp(prefix="dsa_pytest_logs_")
_original_setup_logging = logging_config.setup_logging


def _isolated_setup_logging(*args: Any, **kwargs: Any) -> None:
    if len(args) < 2 and "log_dir" not in kwargs:
        kwargs["log_dir"] = _TEST_LOG_DIR
    _original_setup_logging(*args, **kwargs)


logging_config.setup_logging = _isolated_setup_logging


def pytest_sessionfinish(session, exitstatus):
    """会话结束后关闭临时日志文件并删掉目录，避免测试日志残留。

    只关闭指向 ``_TEST_LOG_DIR`` 的文件 handler，不动控制台 handler：直接
    ``logging.shutdown()`` 会让进程退出阶段（如 storage 引擎清理）的日志打到已关闭的流上，
    产生 "--- Logging error ---" 噪音。
    """
    import logging
    import shutil

    del session, exitstatus
    root_logger = logging.getLogger()
    for handler in list(root_logger.handlers):
        base = getattr(handler, "baseFilename", None)
        if isinstance(base, str) and base.startswith(_TEST_LOG_DIR):
            root_logger.removeHandler(handler)
            handler.close()
    shutil.rmtree(_TEST_LOG_DIR, ignore_errors=True)


@pytest.fixture(autouse=True)
def _restore_env_file_isolation() -> None:
    """Restore the ENV_FILE isolation invariant after every test.

    部分测试在 setUp 中直接写入 ENV_FILE 并在 tearDown 中
    os.environ.pop("ENV_FILE", None) 删除。一旦 ENV_FILE 缺失，
    后续 setup_env() 会回退加载项目根 .env，把 LLM_CHANNELS 等配置
    永久写入 os.environ，污染其余测试（如 system_config 系列）。
    这里在每次测试结束后强制恢复隔离文件，保证会话级不变量成立。
    """
    os.environ["ADMIN_AUTH_ENABLED"] = "false"
    os.environ["STOCK_PLATFORM_ENABLED"] = "false"
    import src.auth as auth
    from src.config import Config

    Config._instance = None
    auth._auth_enabled = None
    yield
    os.environ["ENV_FILE"] = _ENV_ISOLATION_FILE.name
    os.environ["ADMIN_AUTH_ENABLED"] = "false"
    os.environ["STOCK_PLATFORM_ENABLED"] = "false"
    Config._instance = None
    auth._auth_enabled = None


@pytest.fixture(autouse=True)
def _disable_next_day_anchor_guard() -> None:
    """台账单测不依赖本地真实仓库：默认关闭「入库前锚点校验」，专项测试自行开启。

    该校验会读 ``data/warehouse.duckdb`` 与行情快照，而台账单测普遍使用虚构日期/价格；
    若开发机恰好存在仓库文件，真实收盘会把虚构锚点判成陈旧并拒写，测试结果随环境漂移。
    """
    key = "KRONOS_NEXT_DAY_ANCHOR_GUARD"
    saved = os.environ.get(key)
    os.environ[key] = "0"
    yield
    if saved is None:
        os.environ.pop(key, None)
    else:
        os.environ[key] = saved


@pytest.fixture(autouse=True)
def _disable_category_assessment_gate() -> None:
    """单测默认关闭「次日四价前置类目评估闸门」，专项测试自行开启。

    生产入口默认要求先产出外盘/类目评估报告；测试环境没有盘前分析数据与仓库快照，
    保持开启会让所有四价/快照单测被闸门阻断。需要验证闸门行为的测试显式设置
    ``NEXT_DAY_CATEGORY_ASSESSMENT_GATE=1``。
    """
    key = "NEXT_DAY_CATEGORY_ASSESSMENT_GATE"
    saved = os.environ.get(key)
    os.environ[key] = "0"
    yield
    if saved is None:
        os.environ.pop(key, None)
    else:
        os.environ[key] = saved


_original_call_soon_threadsafe = asyncio.BaseEventLoop.call_soon_threadsafe


async def _shutdown_default_executor_inline(
    self: asyncio.BaseEventLoop,
    timeout: float | None = None,
) -> None:
    """Avoid lost wakeups while asyncio.run() tears down test-only executors.

    在守护线程中执行 executor.shutdown(wait=True)，避免事件循环线程被
    挂起的网络任务（如未超时的 httpx 调用）阻塞而死锁。守护线程不会
    阻止进程退出，挂起任务会在进程退出时随之终止。timeout 参数保持与
    asyncio 原生签名兼容，但不再依赖其语义。
    """
    del timeout
    executor = getattr(self, "_default_executor", None)
    if executor is None:
        return
    self._executor_shutdown_called = True
    self._default_executor = None
    threading.Thread(
        target=executor.shutdown,
        kwargs={"wait": True},
        daemon=True,
        name="pytest-executor-shutdown",
    ).start()


def _call_soon_threadsafe_with_extra_wakeup(
    self: asyncio.BaseEventLoop,
    callback,
    *args,
    context=None,
):
    """Wake the selector again for sandboxed test runs where the first wake is lost."""
    handle = _original_call_soon_threadsafe(self, callback, *args, context=context)
    write_to_self = getattr(self, "_write_to_self", None)
    if callable(write_to_self):
        write_to_self()
        threading.Timer(0.001, write_to_self).start()
    return handle


asyncio.BaseEventLoop.call_soon_threadsafe = _call_soon_threadsafe_with_extra_wakeup
asyncio.BaseEventLoop.shutdown_default_executor = _shutdown_default_executor_inline


async def _run_sync_via_asyncio_to_thread(
    func: Callable[..., T],
    *args: Any,
    abandon_on_cancel: bool = False,
    cancellable: bool | None = None,
    limiter: Any = None,
) -> T:
    """Use asyncio's executor path when AnyIO worker queues miss wakeups."""
    del abandon_on_cancel, limiter
    if cancellable is not None:
        warn(
            "The `cancellable=` keyword argument to `anyio.to_thread.run_sync` is "
            "deprecated since AnyIO 4.1.0; use `abandon_on_cancel=` instead",
            DeprecationWarning,
            stacklevel=2,
        )
    future: concurrent.futures.Future[T] = concurrent.futures.Future()
    context = copy_context()

    def runner() -> None:
        try:
            future.set_result(context.run(func, *args))
        except BaseException as exc:  # noqa: BLE001 - 测试容错/探测（审计 H3 第九批）
            future.set_exception(exc)

    threading.Thread(target=runner, name="pytest-anyio-worker", daemon=True).start()
    while not future.done():
        await asyncio.sleep(0.001)
    return future.result()


def _wait_for_cross_thread_result(loop: asyncio.AbstractEventLoop, future: concurrent.futures.Future[T]) -> T:
    write_to_self = getattr(loop, "_write_to_self", None)
    while not future.done():
        if callable(write_to_self):
            write_to_self()
        time.sleep(0.001)
    return future.result()


def _run_sync_from_thread_with_wakeup(
    cls,
    func: Callable[..., T],
    args: tuple[Any, ...],
    token: object,
) -> T:
    @wraps(func)
    def wrapper() -> None:
        try:
            _asyncio.set_current_async_library("asyncio")
            future.set_result(func(*args))
        except BaseException as exc:
            future.set_exception(exc)
            if not isinstance(exc, Exception):
                raise

    loop = token or _asyncio.threadlocals.current_token.native_token
    if loop.is_closed():
        raise _asyncio.RunFinishedError
    future: concurrent.futures.Future[T] = concurrent.futures.Future()
    loop.call_soon_threadsafe(wrapper)
    return _wait_for_cross_thread_result(loop, future)


def _run_async_from_thread_with_wakeup(
    cls,
    func: Callable[..., Awaitable[T]],
    args: tuple[Any, ...],
    token: object,
) -> T:
    loop = token or _asyncio.threadlocals.current_token.native_token
    if loop.is_closed():
        raise _asyncio.RunFinishedError
    context = copy_context()
    context.run(_asyncio.set_current_async_library, "asyncio")
    future = context.run(asyncio.run_coroutine_threadsafe, func(*args), loop=loop)
    return _wait_for_cross_thread_result(loop, future)


anyio.to_thread.run_sync = _run_sync_via_asyncio_to_thread
_asyncio.AsyncIOBackend.run_sync_from_thread = classmethod(_run_sync_from_thread_with_wakeup)
_asyncio.AsyncIOBackend.run_async_from_thread = classmethod(_run_async_from_thread_with_wakeup)


class _ThreadlessTestClient:
    """Small TestClient replacement that avoids AnyIO's cross-thread portal."""

    def __init__(
        self,
        app,
        base_url: str = "http://testserver",
        raise_server_exceptions: bool = True,
        follow_redirects: bool = True,
        **_: Any,
    ) -> None:
        self.app = app
        self.base_url = base_url
        self.raise_server_exceptions = raise_server_exceptions
        self.follow_redirects = follow_redirects
        self.cookies = httpx.Cookies()
        self._lifespan_ctx = None
        self._lifespan_enter_count = 0
        self._loop: asyncio.AbstractEventLoop | None = None
        self._async_client: httpx.AsyncClient | None = None

    def _get_lifespan_context(self):
        return getattr(getattr(self.app, "router", None), "lifespan_context", None)

    def _build_async_client(self, follow_redirects: bool) -> httpx.AsyncClient:
        transport = httpx.ASGITransport(
            app=self.app,
            raise_app_exceptions=self.raise_server_exceptions,
        )
        return httpx.AsyncClient(
            transport=transport,
            base_url=self.base_url,
            follow_redirects=follow_redirects,
            cookies=self.cookies,
        )

    def __enter__(self):
        if self._lifespan_enter_count == 0:
            self._loop = asyncio.new_event_loop()
            lifespan_context = self._get_lifespan_context()
            if callable(lifespan_context):
                self._lifespan_ctx = lifespan_context(self.app)
                self._loop.run_until_complete(self._lifespan_ctx.__aenter__())
            self._async_client = self._build_async_client(self.follow_redirects)
        self._lifespan_enter_count += 1
        return self

    def __exit__(self, *args: Any) -> None:
        if self._lifespan_enter_count == 0:
            return None

        self._lifespan_enter_count -= 1
        if self._lifespan_enter_count == 0 and self._loop is not None:
            try:
                async def _close() -> None:
                    if self._async_client is not None:
                        await self._async_client.aclose()
                    if self._lifespan_ctx is not None:
                        await self._lifespan_ctx.__aexit__(*args)

                self._loop.run_until_complete(_close())
            finally:
                self._lifespan_ctx = None
                self._async_client = None
                self._loop.close()
                self._loop = None
        return None

    def request(self, method: str, url: str, **kwargs: Any) -> httpx.Response:
        follow_redirects = kwargs.pop("follow_redirects", self.follow_redirects)
        kwargs.pop("allow_redirects", None)

        if self._lifespan_enter_count > 0 and self._loop is not None and self._async_client is not None:
            response = self._loop.run_until_complete(
                self._async_client.request(method, url, follow_redirects=follow_redirects, **kwargs)
            )
            self.cookies = httpx.Cookies(self._async_client.cookies)
            return response

        async def _send() -> httpx.Response:
            async with self._build_async_client(follow_redirects) as client:
                response = await client.request(method, url, **kwargs)
                self.cookies = httpx.Cookies(client.cookies)
                return response

        return asyncio.run(_send())

    def get(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("POST", url, **kwargs)

    def patch(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("PATCH", url, **kwargs)

    def put(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("PUT", url, **kwargs)

    def delete(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("DELETE", url, **kwargs)

    def head(self, url: str, **kwargs: Any) -> httpx.Response:
        return self.request("HEAD", url, **kwargs)


fastapi.testclient.TestClient = _ThreadlessTestClient
starlette.testclient.TestClient = _ThreadlessTestClient


@pytest.fixture(autouse=True)
def _fast_fail_clickhouse():
    """Disable ClickHouse for offline tests so no test touches the network.

    原先仅把 host 指向关闭的本地端口 127.0.0.1:1 期待「快速失败后回退 SQLite」，
    但在 Windows 上连接会停在 SynSent，且客户端当时未设连接超时，导致全量测试
    永久挂死。显式关闭后 query_df 直接返回空 DataFrame，调用方自然走既有 SQLite
    降级路径，既无网络依赖也无等待。
    """
    saved = {
        key: os.environ.get(key)
        for key in ("CLICKHOUSE_ENABLED", "CLICKHOUSE_HOST", "CLICKHOUSE_PORT")
    }
    os.environ["CLICKHOUSE_ENABLED"] = "false"
    os.environ["CLICKHOUSE_HOST"] = "127.0.0.1"
    os.environ["CLICKHOUSE_PORT"] = "1"
    yield
    for key, value in saved.items():
        if value is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = value
