"""独立验收写者 worker（P2-2：把验收写者从 API 进程拆出，API 只读预计算快照）。

用法::

    # 跑一轮全部模块后退出（适合 cron / 计划任务 / 离线窗口）
    python -m src.services.acceptance.worker --once

    # 常驻独立 worker（默认每 600s 一轮）
    python -m src.services.acceptance.worker --tick 600

架构关系：
- ``run_acceptance`` 内置按模块的跨进程单一写者锁，因此即使 API 进程内调度
  同时开启，同一模块也只有一个写者在执行，其余自动跳过（不会并发重算台账）；
- 每轮产出的状态原子写入 ``data/acceptance/status_snapshot.json``；
  API ``GET /api/v1/acceptance/status`` 优先只读该快照，不在请求线程重算。
- 若希望验收只在独立 worker 运行（API 完全不跑写者），设置
  ``ACCEPTANCE_ENABLED=false`` 关闭 API 进程内调度/触发，同时给 worker 传
  ``--force`` 忽略该总开关。
"""

from __future__ import annotations

import argparse
import logging
import time
from typing import List, Optional

from src.services.acceptance.checks import MODULES
from src.services.acceptance.runner import is_enabled, run_acceptance

logger = logging.getLogger(__name__)


def run_once(*, trigger: str = "worker", force: bool = False) -> List[dict]:
    """执行一轮全部模块验收，返回各模块执行结果列表。"""
    if not force and not is_enabled():
        logger.info("[acceptance-worker] ACCEPTANCE_ENABLED=false，跳过本轮（可用 --force 覆盖）")
        return []
    results = []
    for module in MODULES:
        try:
            results.append(run_acceptance(module, trigger=trigger))
        except Exception as exc:  # noqa: BLE001 - 单模块异常不影响其余模块
            logger.exception("[acceptance-worker] module=%s 执行异常: %s", module, exc)
            results.append({"module": module, "error": str(exc)})
    return results


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="独立验收写者 worker（单一写者 + 预计算状态快照）")
    parser.add_argument("--once", action="store_true", help="只跑一轮后退出（默认常驻循环）")
    parser.add_argument("--tick", type=int, default=600, help="循环间隔秒数（默认 600，最小 30）")
    parser.add_argument("--force", action="store_true", help="忽略 ACCEPTANCE_ENABLED=false 总开关执行")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    tick = max(30, int(args.tick))

    if args.once:
        results = run_once(trigger="worker:once", force=args.force)
        summary = [
            {"module": r.get("module"), "skipped": r.get("skipped", False), "ok": r.get("ok")}
            for r in results
        ]
        logger.info("[acceptance-worker] --once 完成: %s", summary)
        # 若因 writer_busy 全部跳过，返回退出码 3 便于调度方区分
        if results and all(r.get("skipped") for r in results):
            return 3
        return 0

    logger.info("[acceptance-worker] 启动独立验收 worker，tick=%ds", tick)
    while True:
        try:
            run_once(trigger="worker:loop", force=args.force)
        except Exception as exc:  # noqa: BLE001 - 守护循环不退出
            logger.exception("[acceptance-worker] 循环异常: %s", exc)
        time.sleep(tick)


if __name__ == "__main__":
    raise SystemExit(main())
