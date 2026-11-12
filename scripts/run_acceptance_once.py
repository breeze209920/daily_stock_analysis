# -*- coding: utf-8 -*-
"""模块自动验收闭环的一次性执行入口（systemd timer / 手工排查用）。

背景：验收闭环原本在 API 进程内每 10 分钟跑一轮，其中 `market_ledger` 的
"回填实际四价" 会对仓库做 DuckDB 全市场扫描，实测从启动起就跑不停、持续占满
一个核，接口（`/api/v1/acceptance/status` 1.2~2.1s）跟着变慢。为了让接口进程
只做接口服务，把闭环移到独立 unit，由 `dsa-acceptance.timer` 调度。

用法：
    python scripts/run_acceptance_once.py                    # 两个模块各跑一轮
    python scripts/run_acceptance_once.py --module market_ledger
    python scripts/run_acceptance_once.py --no-repair        # 只体检不修复
"""

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.services.acceptance import MODULES, run_acceptance  # noqa: E402


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="模块自动验收闭环（一次性执行）")
    parser.add_argument(
        "--module",
        default="all",
        choices=["all", *MODULES],
        help="要验收的模块，默认 all（两个模块各跑一轮）",
    )
    parser.add_argument(
        "--no-repair",
        action="store_true",
        help="只做体检，不触发任何修复动作",
    )
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    # 定时器场景下强制视为启用：进程内开关（ACCEPTANCE_ENABLED）只约束 API 自身
    os.environ.setdefault("ACCEPTANCE_ENABLED", "true")
    targets = list(MODULES) if args.module == "all" else [args.module]
    failed = []
    for module in targets:
        record = run_acceptance(
            module,
            trigger="systemd",
            allow_repair=not args.no_repair,
        )
        print(json.dumps(record, ensure_ascii=False, default=str))
        if (record.get("after") or {}).get("status") == "fail":
            failed.append(module)
    if failed:
        print(f"[run_acceptance_once] 未通过: {', '.join(failed)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
