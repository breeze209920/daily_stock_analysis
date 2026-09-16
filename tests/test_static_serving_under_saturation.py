# -*- coding: utf-8 -*-
"""回归守卫：默认线程池（同步 handler 的 24 个线程）被占满时，静态资源仍须可用。

背景是 2026-09-17 的线上故障：行情/K线这类同步 handler 单个要几十秒到几分钟，
把 ``api/app.py`` 调优后默认执行器的 24 个线程占满后，**静态资源（SPA 外壳）也一起
排队**，表现为整站首页直连 30s 超时、``ttfb=0``，而纯 async 的 ``/docs`` 仍 0.12s
正常。根因是 ``FileResponse`` / ``StaticFiles`` 内部用 ``run_in_threadpool`` 取 stat
和读文件，同样要抢那 24 个线程。

本用例把事件循环的默认执行器压到 1 个线程并占住它，然后：
* **先自证模拟有效**——走 ``run_in_threadpool`` 的调用必须被卡住，否则本次模拟不成立；
* 再断言 ``/``、``/index.html``、``/assets/*``、``/stocks.index.json``、SPA 回退
  路径全部照常 200，且 ETag / 304 / HEAD 语义与 Content-Type 都没丢。

只要有人把静态服务改回 ``FileResponse`` / ``StaticFiles``，这条用例就会红。

注：这里压的是**事件循环的默认执行器**，而不是 anyio 的限流器、也不走
``starlette.concurrency.run_in_threadpool``——``tests/conftest.py`` 已把
``anyio.to_thread.run_sync`` 换成「每次调用新起一个线程」的实现（既无执行器也无
限流器），因此在 pytest 环境里「压满线程池」只能通过默认执行器表达；而那也正是
生产代码实际的形态（``api/app.py`` 把默认执行器设为 24 线程，所有同步 handler 都
在上面排队）。静态服务若改回 ``FileResponse`` / ``StaticFiles``，它们内部会去默认
执行器排队，这条用例就会红。
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import time
from pathlib import Path

import httpx

from api.app import create_app

_REQUEST_TIMEOUT = 3.0
_CONTROL_TIMEOUT = 2.5
_OCCUPY_SECONDS = 8.0


def _build_static_bundle(root: Path) -> Path:
    (root / "assets").mkdir(parents=True)
    (root / "index.html").write_text(
        '<!doctype html><html><head><meta charset="utf-8">'
        '<script type="module" src="/assets/index-abc.js"></script></head><body>ok</body></html>',
        encoding="utf-8",
    )
    (root / "assets" / "index-abc.js").write_text("console.log('ok')", encoding="utf-8")
    (root / "stocks.index.json").write_text(
        '[["000001.SZ","000001","平安银行"]]',
        encoding="utf-8",
    )
    return root


async def _probe_static_paths_under_saturation(static_dir: Path) -> list[str]:
    """返回失败说明列表；空列表表示静态路径不受默认线程池饱和影响。"""
    app = create_app(static_dir=static_dir)
    transport = httpx.ASGITransport(app=app)

    # 把默认执行器压到 1 个线程（线上是 24 个），占住它即可复现「同步 handler 排队」
    loop = asyncio.get_running_loop()
    loop.set_default_executor(
        concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="blocked")
    )

    holding = asyncio.Event()

    async def occupy_the_only_thread() -> None:
        def _block() -> None:
            time.sleep(_OCCUPY_SECONDS)

        holding.set()
        await loop.run_in_executor(None, _block)

    occupant = asyncio.create_task(occupy_the_only_thread())
    await holding.wait()
    await asyncio.sleep(0.2)

    failures: list[str] = []
    try:
        # 自证：占位生效时，任何走默认执行器的调用都必须被卡住
        try:
            await asyncio.wait_for(loop.run_in_executor(None, lambda: "x"), timeout=_CONTROL_TIMEOUT)
            failures.append("模拟无效：占位期间走默认执行器的调用没有被卡住")
        except asyncio.TimeoutError:
            pass

        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            for path in (
                "/",
                "/index.html",
                "/assets/index-abc.js",
                "/stocks.index.json",
                "/analysis/history",
            ):
                try:
                    response = await asyncio.wait_for(client.get(path), timeout=_REQUEST_TIMEOUT)
                except asyncio.TimeoutError:
                    failures.append(f"{path} 超时（被默认线程池饿死，ttfb=0）")
                    continue
                if response.status_code != 200:
                    failures.append(f"{path} 返回 {response.status_code}")
                if not response.headers.get("content-type"):
                    failures.append(f"{path} 缺少 Content-Type")

            first = await asyncio.wait_for(
                client.get("/assets/index-abc.js"), timeout=_REQUEST_TIMEOUT
            )
            etag = first.headers.get("etag")
            if not etag:
                failures.append("/assets/* 未返回 ETag")
            else:
                cached = await asyncio.wait_for(
                    client.get("/assets/index-abc.js", headers={"if-none-match": etag}),
                    timeout=_REQUEST_TIMEOUT,
                )
                if cached.status_code != 304:
                    failures.append(f"if-none-match 未返回 304（得到 {cached.status_code}）")

            head = await asyncio.wait_for(
                client.head("/assets/index-abc.js"), timeout=_REQUEST_TIMEOUT
            )
            if head.content != b"":
                failures.append("HEAD 返回了响应体")
    finally:
        occupant.cancel()
        try:
            await occupant
        except asyncio.CancelledError:
            pass

    return failures


def test_static_assets_stay_available_when_default_threadpool_is_saturated(tmp_path: Path) -> None:
    static_dir = _build_static_bundle(tmp_path / "static")

    failures = asyncio.run(_probe_static_paths_under_saturation(static_dir))

    assert failures == [], "\n".join(failures)
