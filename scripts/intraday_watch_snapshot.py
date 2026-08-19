#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
盯盘状态快照（只读）
====================

汇总当前市场环境（regime + 情绪）与盯盘池每只股票的预测/门槛/建议仓位，
供人工盯盘或前端展示使用。不产生信号、不落库、不影响执行服务状态。

用法：
  python scripts/intraday_watch_snapshot.py                      # 盯盘池全部，打印一次
  python scripts/intraday_watch_snapshot.py 600519 300750        # 指定代码，打印一次
  python scripts/intraday_watch_snapshot.py --out-dir data/watch # 落盘 latest.json + snapshots/<时间戳>.json
  python scripts/intraday_watch_snapshot.py --interval 60 --out-dir data/watch 600519
        # 盘中每 60 秒轮询落盘（仅交易时段），Ctrl-C 退出
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.services.intraday_execution_service import IntradayExecutionService  # noqa: E402


def main(argv: Optional[List[str]] = None,
         service: Optional[IntradayExecutionService] = None) -> int:
    parser = argparse.ArgumentParser(description="盯盘状态快照（只读）")
    parser.add_argument("codes", nargs="*", help="股票代码（缺省为盯盘池全部）")
    parser.add_argument("--out-dir", default=None, help="落盘目录（缺省仅打印 JSON）")
    parser.add_argument("--interval", type=int, default=0,
                        help="盘中轮询间隔秒数（>0 时进入定时落盘模式）")
    args = parser.parse_args(argv)

    codes = [c for c in args.codes if c] or None
    if service is None:
        service = IntradayExecutionService()
    if args.interval and args.interval > 0:
        if not args.out_dir:
            print("定时落盘模式需要 --out-dir", file=sys.stderr)
            return 2
        return _run_loop(service, codes, args.out_dir, args.interval)

    snapshot = service.watch_snapshot(codes=codes)
    payload = json.dumps(snapshot, ensure_ascii=False, indent=2, default=str)
    if args.out_dir:
        result = service.save_watch_snapshot(args.out_dir, codes=codes)
        print(f"快照已落盘: latest={result['latest']}")
        print(f"            snapshot={result['snapshot']}")
        print(payload)
    else:
        print(payload)
    return 0


def _run_loop(service: IntradayExecutionService, codes, out_dir: str, interval: int) -> int:
    """盘中定时轮询落盘；非交易时段等待，Ctrl-C 优雅退出。"""
    last_state = None
    while True:
        try:
            ok, reason = service.should_run_now()
            if ok:
                result = service.save_watch_snapshot(out_dir, codes=codes)
                print(f"[{result['generated_at']}] 快照已落盘 -> {result['latest']}")
                if last_state != "running":
                    print("盘中盯盘轮询开始（Ctrl-C 退出）")
                last_state = "running"
            else:
                if last_state != reason:
                    print(f"非交易时段（{reason}），等待盘中…", flush=True)
                last_state = reason
            time.sleep(interval)
        except KeyboardInterrupt:
            print("\n盯盘轮询已退出")
            return 0


if __name__ == "__main__":
    sys.exit(main())
