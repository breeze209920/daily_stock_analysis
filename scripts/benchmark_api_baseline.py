#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""核心接口压测基线（P2-4）：并发梯度 × 延迟分布，输出可对比的 JSON 基线。

用途
────
给核心只读接口建立可重复的延迟基线，纳入发版检查；对 >10s 的异常悬挂请求
单独计数（对应评估报告日志中观测到的单请求 2.76 小时悬挂）。

用法::

    python scripts/benchmark_api_baseline.py
    python scripts/benchmark_api_baseline.py --concurrency 1,4,8 --repeat 3
    python scripts/benchmark_api_baseline.py --out docs/architecture/api-baseline.json
    python scripts/benchmark_api_baseline.py --compare docs/architecture/api-baseline.json

说明：默认使用本地管理员会话 Cookie（tests/conftest.py 同款 create_session），
只读接口，不触发计算/写入；如目标服务关闭了管理员鉴权则无需 Cookie。
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 核心只读接口（覆盖健康 / 行情 / 历史 / 决策信号 / 复盘 / 配置 / 验收 / 大屏）。
# 刻意避开会触发外部抓取、LLM 推理或写入的端点。
CORE_PATHS = (
    "/health",
    "/api/v1/health",
    "/api/v1/health/dependencies",
    "/api/v1/system/version",
    "/api/v1/system/config",
    "/api/v1/system/scheduler/status",
    "/api/v1/stocks/600519/quote",
    "/api/v1/history",
    "/api/v1/decision-signals",
    "/api/v1/decision-signals/outcomes/stats",
    "/api/v1/market-review/latest",
    "/api/v1/acceptance/status",
    "/api/v1/dashboard/ohlc-accuracy?days=7",
    "/api/v1/stocks/value-assessments",
    "/docs",
)

HANG_THRESHOLD_SEC = 10.0
DEFAULT_P95_REGRESSION_RATIO = 1.5
DEFAULT_MAX_NEW_HANGS = 0


def compare_baselines(
    report: Dict[str, object],
    base: Dict[str, object],
    *,
    p95_ratio: float = DEFAULT_P95_REGRESSION_RATIO,
    max_new_hangs: int = DEFAULT_MAX_NEW_HANGS,
) -> List[str]:
    """纯函数：按基线判定回归，返回违规说明列表（便于单测与自定义阈值）。

    检查三项：
      - p95 相对基线劣化 > p95_ratio（默认 1.5×）
      - 新增悬挂请求（> HANG_THRESHOLD_SEC）超过 max_new_hangs
      - 新增 errors（5xx / 超时）
    """
    base_by_key = {
        (lv["concurrency"], path): m
        for lv in base["levels"]
        for path, m in lv["endpoints"].items()
    }
    regressions: List[str] = []
    for lv in report["levels"]:
        for path, m in lv["endpoints"].items():
            ref = base_by_key.get((lv["concurrency"], path))
            if not ref:
                continue
            tag = f"并发{lv['concurrency']} {path}"
            if ref["p95_ms"] > 0 and m["p95_ms"] > ref["p95_ms"] * p95_ratio:
                regressions.append(
                    f"{tag}: p95 {ref['p95_ms']}ms -> {m['p95_ms']}ms (> {p95_ratio}×)"
                )
            new_hangs = int(m.get("hangs", 0)) - int(ref.get("hangs", 0))
            if new_hangs > max_new_hangs:
                regressions.append(
                    f"{tag}: 新增悬挂 {new_hangs} 次 (基线 {ref.get('hangs', 0)} -> {m.get('hangs', 0)})"
                )
            new_errors = int(m.get("errors", 0)) - int(ref.get("errors", 0))
            if new_errors > 0:
                regressions.append(
                    f"{tag}: 新增错误 {new_errors} 次 (基线 {ref.get('errors', 0)} -> {m.get('errors', 0)})"
                )
    return regressions


def _percentile(values: List[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = (len(ordered) - 1) * pct / 100.0
    lo = int(idx)
    hi = min(lo + 1, len(ordered) - 1)
    frac = idx - lo
    return round(ordered[lo] + (ordered[hi] - ordered[lo]) * frac, 2)


def _one(client, path: str, timeout: float) -> Dict[str, object]:
    start = time.monotonic()
    try:
        resp = client.get(path, timeout=timeout)
        elapsed = time.monotonic() - start
        return {"status": resp.status_code, "elapsed": elapsed, "error": None}
    except Exception as exc:  # noqa: BLE001 - 压测需记录任意客户端异常
        return {"status": 0, "elapsed": time.monotonic() - start, "error": type(exc).__name__}


def _session_cookie() -> Dict[str, str]:
    try:
        from src.auth import COOKIE_NAME, create_session

        return {COOKIE_NAME: create_session()}
    except Exception:  # noqa: BLE001 - 鉴权关闭时无需 Cookie
        return {}


def run_suite(base_url: str, concurrency: int, repeat: int, timeout: float) -> Dict[str, object]:
    import httpx

    cookie = _session_cookie()
    results: Dict[str, Dict[str, object]] = {}
    wall_start = time.monotonic()
    tasks = [(path, i) for path in CORE_PATHS for i in range(repeat)]
    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        client = httpx.Client(base_url=base_url, cookies=cookie, follow_redirects=False)
        futures = {pool.submit(_one, client, path, timeout): path for path, _ in tasks}
        for fut in as_completed(futures):
            path = futures[fut]
            r = fut.result()
            bucket = results.setdefault(path, {"latencies": [], "statuses": {}, "errors": 0, "hangs": 0})
            bucket["latencies"].append(float(r["elapsed"]) * 1000.0)
            status = str(r["status"])
            bucket["statuses"][status] = bucket["statuses"].get(status, 0) + 1
            if r["error"]:
                bucket["errors"] += 1
            if float(r["elapsed"]) > HANG_THRESHOLD_SEC:
                bucket["hangs"] += 1
        client.close()
    wall = time.monotonic() - wall_start

    summary = {}
    for path, bucket in results.items():
        lat = bucket["latencies"]
        summary[path] = {
            "count": len(lat),
            "statuses": bucket["statuses"],
            "errors": bucket["errors"],
            "hangs": bucket["hangs"],
            "p50_ms": _percentile(lat, 50),
            "p95_ms": _percentile(lat, 95),
            "max_ms": round(max(lat), 2),
            "mean_ms": round(statistics.mean(lat), 2),
        }
    return {
        "base_url": base_url,
        "concurrency": concurrency,
        "repeat": repeat,
        "timeout_sec": timeout,
        "hang_threshold_sec": HANG_THRESHOLD_SEC,
        "wall_sec": round(wall, 2),
        "total_requests": len(tasks),
        "endpoints": summary,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="核心接口压测基线")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--concurrency", default="1,4,8", help="逗号分隔的并发梯度")
    parser.add_argument("--repeat", type=int, default=2, help="每接口每梯度重复次数")
    parser.add_argument("--timeout", type=float, default=15.0, help="单请求超时（秒）")
    parser.add_argument("--out", help="把结果写入 JSON 路径")
    parser.add_argument("--compare", help="与既有基线 JSON 对比（p95 劣化/新增悬挂/新增错误判回归）")
    parser.add_argument(
        "--p95-ratio", type=float, default=DEFAULT_P95_REGRESSION_RATIO,
        help="p95 相对基线劣化倍数阈值（默认 1.5）",
    )
    args = parser.parse_args(argv)

    levels = [int(x.strip()) for x in args.concurrency.split(",") if x.strip()]
    report = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "levels": [run_suite(args.base_url, c, args.repeat, args.timeout) for c in levels],
    }

    for level in report["levels"]:
        print(
            f"并发 {level['concurrency']}：{level['total_requests']} 请求 / "
            f"{level['wall_sec']}s，悬挂(>{HANG_THRESHOLD_SEC}s)={sum(e['hangs'] for e in level['endpoints'].values())}"
        )
        for path, m in level["endpoints"].items():
            print(f"  p50={m['p50_ms']:>7}ms  p95={m['p95_ms']:>7}ms  max={m['max_ms']:>8}ms  {m['statuses']}  {path}")

    if args.out:
        out = Path(args.out)
        if not out.is_absolute():
            out = ROOT / out
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"基线已写入: {out}")

    if args.compare:
        base = json.loads(Path(args.compare).read_text(encoding="utf-8"))
        regressions = compare_baselines(report, base, p95_ratio=args.p95_ratio)
        if regressions:
            print(f"⚠️ 相对基线回归 {len(regressions)} 项:")
            for item in regressions:
                print(f"  {item}")
            return 1
        print("✅ 与基线相比无 p95 劣化 / 新增悬挂 / 新增错误")
    return 0


if __name__ == "__main__":
    sys.exit(main())
