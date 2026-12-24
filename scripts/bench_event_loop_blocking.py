# -*- coding: utf-8 -*-
"""事件循环阻塞基准：验证「同步阻塞留在 async 端点」vs「移出线程池」的并发差异。

用法：
    python scripts/bench_event_loop_blocking.py
    python scripts/bench_event_loop_blocking.py --slow 0.3 --concurrency 5 --json

指标：
    - health_p50 / health_p95 / health_max：并发慢请求期间探针接口的延迟（ms）
    - slow_wall：全部慢请求完成的总耗时（s）

结论判据（写进 CI / 验收）：
    - blocked 模式下 health_max ≈ slow * concurrency（事件循环被串行冻结）
    - offloaded 模式下 health_max 应 < 150ms（与慢请求耗时无关）
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import time

import httpx
from fastapi import FastAPI
from starlette.concurrency import run_in_threadpool


def _slow_blocking(seconds: float) -> str:
    """模拟 PBKDF2 口令校验 / 同步 httpx 授权校验。"""
    time.sleep(seconds)
    return "done"


def build_app() -> FastAPI:
    app = FastAPI()

    @app.get("/health")
    async def health() -> dict:
        return {"status": "ok"}

    @app.get("/blocked")
    async def blocked() -> dict:
        # 反模式：同步阻塞直接跑在事件循环上
        return {"result": _slow_blocking(0.0)}

    @app.get("/offloaded")
    async def offloaded() -> dict:
        return {"result": await run_in_threadpool(_slow_blocking, 0.0)}

    return app


async def _measure(slow_seconds: float, concurrency: int, path: str) -> dict:
    app = build_app()

    # 用闭包注入慢耗时，避免把参数暴露到路由上
    async def slow_route() -> dict:
        return {"result": _slow_blocking(slow_seconds)}

    async def offload_route() -> dict:
        return {"result": await run_in_threadpool(_slow_blocking, slow_seconds)}

    app.router.routes = [
        route for route in app.router.routes if getattr(route, "path", "") not in {"/blocked", "/offloaded"}
    ]
    app.add_api_route(path, slow_route if path == "/blocked" else offload_route, methods=["GET"])

    transport = httpx.ASGITransport(app=app)
    health_latencies: list[float] = []
    health_stamps: list[float] = []
    stop_probe = asyncio.Event()

    async with httpx.AsyncClient(transport=transport, base_url="http://bench", timeout=60.0) as client:

        async def probe() -> None:
            while not stop_probe.is_set():
                started = time.perf_counter()
                resp = await client.get("/health")
                assert resp.status_code == 200
                health_latencies.append((time.perf_counter() - started) * 1000.0)
                health_stamps.append(time.perf_counter())
                await asyncio.sleep(0.02)

        probe_task = asyncio.create_task(probe())
        await asyncio.sleep(0.05)
        started = time.perf_counter()
        await asyncio.gather(*(client.get(path) for _ in range(concurrency)))
        ended = time.perf_counter()
        slow_wall = ended - started
        stop_probe.set()
        await probe_task

    ordered = sorted(health_latencies) or [0.0]
    # 事件循环被冻结时，探针协程自身也无法被调度：单次请求耗时看不出问题，
    # 相邻两次探针完成时间戳之间的「空窗」才是真实卡顿。首尾用慢请求窗口边界补齐，
    # 否则冻结期间最后一个探针会被 stop 信号吞掉。
    boundary_stamps = [started, *[s for s in health_stamps if started <= s <= ended], ended]
    gaps = [
        (later - earlier) * 1000.0
        for earlier, later in zip(boundary_stamps, boundary_stamps[1:], strict=False)
    ] or [0.0]
    probes_during_slow = sum(1 for s in health_stamps if started <= s <= ended)
    ordered_gaps = sorted(gaps)

    def _pct(values: list[float], ratio: float) -> float:
        index = min(len(values) - 1, int(round(ratio * (len(values) - 1))))
        return round(values[index], 2)

    return {
        "mode": path.lstrip("/"),
        "slow_seconds": slow_seconds,
        "concurrency": concurrency,
        "slow_wall_s": round(slow_wall, 3),
        "health_samples": len(ordered),
        "probes_during_slow": probes_during_slow,
        "health_p50_ms": _pct(ordered, 0.50),
        "health_p95_ms": _pct(ordered, 0.95),
        "health_max_ms": round(ordered[-1], 2),
        "health_mean_ms": round(statistics.fmean(ordered), 2),
        "probe_gap_max_ms": round(ordered_gaps[-1], 2),
        "probe_gap_p95_ms": _pct(ordered_gaps, 0.95),
    }


async def _run(args: argparse.Namespace) -> list[dict]:
    blocked = await _measure(args.slow, args.concurrency, "/blocked")
    offloaded = await _measure(args.slow, args.concurrency, "/offloaded")
    return [blocked, offloaded]


def main() -> int:
    parser = argparse.ArgumentParser(description="事件循环阻塞基准")
    parser.add_argument("--slow", type=float, default=0.3, help="单个慢请求阻塞秒数")
    parser.add_argument("--concurrency", type=int, default=5, help="并发慢请求数")
    parser.add_argument("--json", action="store_true", help="仅输出 JSON")
    args = parser.parse_args()

    results = asyncio.run(_run(args))
    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
        return 0

    print(f"slow={args.slow}s concurrency={args.concurrency}")
    for row in results:
        print(
            f"[{row['mode']:9}] slow_wall={row['slow_wall_s']:.3f}s "
            f"health p50={row['health_p50_ms']:.1f}ms p95={row['health_p95_ms']:.1f}ms "
            f"max={row['health_max_ms']:.1f}ms | "
            f"probes_during_slow={row['probes_during_slow']} "
            f"probe_gap p95={row['probe_gap_p95_ms']:.1f}ms max={row['probe_gap_max_ms']:.1f}ms"
        )
    blocked, offloaded = results
    speedup = blocked["probe_gap_max_ms"] / max(offloaded["probe_gap_max_ms"], 0.01)
    print(
        f"事件循环最大卡顿: {blocked['probe_gap_max_ms']:.1f}ms -> "
        f"{offloaded['probe_gap_max_ms']:.1f}ms ({speedup:.1f}x), "
        f"慢请求期间健康探测次数: {blocked['probes_during_slow']} -> {offloaded['probes_during_slow']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
