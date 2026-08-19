#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
盯盘面板一站式服务（只读）
==========================

在指定目录起静态 HTTP 服务，并每 N 秒刷新一次盯盘快照（latest.json）与
面板（panel.html，含当日信号回看）。盘中自动刷新，非交易时段等待，Ctrl-C 退出。

用法：
  python scripts/intraday_watch_serve.py                    # 默认 8000 端口 / data/watch
  python scripts/intraday_watch_serve.py --port 9000 --interval 30 --signals 20
  python scripts/intraday_watch_serve.py --review               # 面板追加信号复盘（命中率）
  python scripts/intraday_watch_serve.py --once --out-dir /tmp/watch   # 仅刷新一次后退出
"""

from __future__ import annotations

import argparse
import functools
import http.server
import importlib.util
import json
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.services.intraday_execution_service import IntradayExecutionService  # noqa: E402

_PANEL_PATH = ROOT / "scripts" / "intraday_watch_panel.py"
_SPEC = importlib.util.spec_from_file_location("intraday_watch_panel", _PANEL_PATH)
assert _SPEC and _SPEC.loader is not None
_PANEL = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_PANEL)

_DEFAULT_OUT_DIR = ROOT / "data" / "watch"


def generate_artifacts(out_dir: Path, snapshot: Dict[str, Any],
                       signals: Optional[List[Dict[str, Any]]] = None,
                       review: Optional[Dict[str, Any]] = None,
                       refresh_seconds: int = 15) -> Dict[str, Any]:
    """落盘 latest.json + panel.html（纯文件操作，供测试与循环复用）。"""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    latest_path = out_dir / "latest.json"
    panel_path = out_dir / "panel.html"
    latest_path.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    panel_path.write_text(
        _PANEL.render_html(snapshot, signals=signals, review=review,
                           refresh_seconds=refresh_seconds),
        encoding="utf-8")
    return {"latest": str(latest_path), "panel": str(panel_path)}


def _refresh_once(service: IntradayExecutionService, out_dir: Path,
                  codes: Optional[List[str]], refresh_seconds: int,
                  signals_limit: int, with_review: bool = False,
                  df_provider: Optional[Any] = None,
                  no_stats: bool = False) -> Dict[str, Any]:
    """刷新一次：快照 + 当日信号 + 落盘，返回产物路径。"""
    snapshot = service.watch_snapshot(codes=codes)
    signals = None
    if signals_limit and signals_limit > 0:
        try:
            signals = _PANEL.load_today_signals(limit=signals_limit)
        except Exception as exc:  # noqa: BLE001 - 信号回看失败不阻断
            print(f"信号回看失败（已跳过）: {exc}", file=sys.stderr)
            signals = []
    review = None
    if with_review:
        review = _PANEL.load_review(signals, df_provider=df_provider)
    if review is None and not no_stats:
        stats_path = Path(_PANEL.DEFAULT_STATS_PATH)
        if stats_path.is_file():
            try:
                review = json.loads(stats_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                review = None
    # 信号回看摘要并入快照：latest.json 自包含，外部消费者无需读库即可取当日信号/复盘
    if signals is not None:
        snapshot["signals"] = signals
    if review is not None:
        snapshot["review"] = review
    return generate_artifacts(out_dir, snapshot, signals=signals, review=review,
                              refresh_seconds=refresh_seconds)


def _serve_forever(out_dir: Path, port: int) -> threading.Thread:
    """后台静态服务线程（daemon）。"""
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(out_dir))
    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), handler)

    def _run() -> None:
        server.serve_forever()

    thread = threading.Thread(target=_run, daemon=True, name="watch-http")
    thread.start()
    return thread


def main(argv: Optional[List[str]] = None,
         service: Optional[IntradayExecutionService] = None,
         df_provider: Optional[Any] = None) -> int:
    parser = argparse.ArgumentParser(description="盯盘面板一站式服务（只读）")
    parser.add_argument("codes", nargs="*", help="股票代码（缺省为盯盘池全部）")
    parser.add_argument("--out-dir", default=str(_DEFAULT_OUT_DIR), help="产物目录（latest.json + panel.html）")
    parser.add_argument("--port", type=int, default=8000, help="静态服务端口（默认 8000）")
    parser.add_argument("--interval", type=int, default=60, help="盘中刷新间隔秒数（默认 60）")
    parser.add_argument("--refresh", type=int, default=15, help="面板 HTML 自动刷新秒数（默认 15）")
    parser.add_argument("--signals", type=int, default=20, help="当日信号回看条数（默认 20，0=关闭）")
    parser.add_argument("--review", action="store_true", help="追加信号复盘（命中率，需拉取分钟K线）")
    parser.add_argument("--no-stats", action="store_true", help="禁用自动带出盘后台账")
    parser.add_argument("--once", action="store_true", help="仅刷新一次后退出（不启动服务）")
    args = parser.parse_args(argv)

    out_dir = Path(args.out_dir)
    codes = [c for c in args.codes if c] or None
    if service is None:
        service = IntradayExecutionService()

    result = _refresh_once(service, out_dir, codes, args.refresh, args.signals,
                           with_review=args.review, df_provider=df_provider,
                           no_stats=args.no_stats)
    print(f"快照已刷新 -> {result['latest']}")
    print(f"面板已生成 -> {result['panel']}")

    if args.once:
        return 0

    _serve_forever(out_dir, args.port)
    print(f"盯盘面板服务：http://localhost:{args.port}/panel.html（Ctrl-C 退出）")
    last_state = None
    try:
        while True:
            ok, reason = service.should_run_now()
            if ok:
                result = _refresh_once(service, out_dir, codes, args.refresh, args.signals,
                                       with_review=args.review, df_provider=df_provider,
                                       no_stats=args.no_stats)
                print(f"[{time.strftime('%H:%M:%S')}] 快照已刷新 -> {result['latest']}")
                if last_state != "running":
                    print("盘中轮询开始（每 %ds 刷新）" % args.interval)
                last_state = "running"
            else:
                if last_state != reason:
                    print(f"非交易时段（{reason}），等待盘中…", flush=True)
                last_state = reason
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\n盯盘服务已退出")
        return 0


if __name__ == "__main__":
    sys.exit(main())
