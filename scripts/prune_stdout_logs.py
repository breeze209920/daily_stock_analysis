#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""安全归档无日期命名的 stdout/stderr 大日志。

背景
----
src/logging_config.py 的 ``_prune_old_logs`` 只清理「名字里带 _YYYYMMDD.log」
的文件，刻意不动无日期文件（因为这类文件常被长驻进程持有）。但由此带来
``serve_stdout.log`` / ``uvicorn_stdout.log`` 这类 **shell 重定向**产生的日志
无限膨胀（实测单个 98MB），既逃过按日期清理，也没有 RotatingFileHandler 接管。

本脚本针对这一类「无日期 + stdout/stderr + 超大」日志，采取保守策略：

1. 只处理 ``logs/*_stdout.log`` / ``logs/*_stderr.log``（不碰按日期命名的日志，
   那部分交给 logging_config 的清理逻辑）。
2. 只用 **mtime 判定活跃度**：文件必须在 ``--idle-hours``（默认 2 小时）内
   没有写入才被处理，避免破坏仍在被进程持有/写入的日志（删活跃文件会导致
   日志静默丢失、磁盘空间不释放）。
3. 处理方式为 **gzip 压缩归档** 到 ``logs/archive/``，归档成功后才删除原文件；
   不直接删除，保证可追溯。
4. 默认 ``--dry-run`` 只读预览；真正执行需要显式 ``--apply``。

用法
----
    python scripts/prune_stdout_logs.py                       # 只读预览
    python scripts/prune_stdout_logs.py --apply               # 执行归档
    python scripts/prune_stdout_logs.py --min-size-mb 50 \
        --idle-hours 2 --retention 30 --apply
"""

from __future__ import annotations

import argparse
import gzip
import re
import shutil
import sys
import time
from pathlib import Path

# 按日期命名的日志由 logging_config._prune_old_logs 负责，本脚本不重复处理
_DATED_STD_RE = re.compile(r"_\d{8}_std(?:out|err)\.log$")


def _default_log_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "logs"


def _iter_candidates(log_dir: Path, min_size_bytes: int):
    """产出符合「无日期 stdout/stderr 且超过最小体积」的日志文件。"""
    if not log_dir.is_dir():
        return
    for path in sorted(log_dir.glob("*_std*.log")):
        if _DATED_STD_RE.search(path.name):
            continue
        try:
            if path.is_file() and path.stat().st_size >= min_size_bytes:
                yield path
        except OSError:
            continue


def _archive(path: Path, archive_dir: Path, retention: int) -> bool:
    """gzip 归档单个文件；成功返回 True。"""
    archive_dir.mkdir(parents=True, exist_ok=True)
    target = archive_dir / (path.name + ".gz")
    try:
        with path.open("rb") as src, gzip.open(target, "wb") as dst:
            shutil.copyfileobj(src, dst, length=1024 * 1024)
        # 归档成功且校验非空后才删原文件
        if target.stat().st_size > 0:
            path.unlink()
        else:
            target.unlink(missing_ok=True)
            return False
    except OSError:
        return False
    _prune_archive(archive_dir, retention)
    return True


def _prune_archive(archive_dir: Path, retention: int) -> None:
    """清理超过 retention 天的归档（0 表示不清理）。"""
    if retention <= 0:
        return
    cutoff = time.time() - retention * 86400
    for old in archive_dir.glob("*.gz"):
        try:
            if old.stat().st_mtime < cutoff:
                old.unlink()
        except OSError:
            continue


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="安全归档无日期的 stdout/stderr 大日志")
    parser.add_argument("--log-dir", type=Path, default=_default_log_dir())
    parser.add_argument("--min-size-mb", type=int, default=20, help="只处理超过该体积(MB)的日志")
    parser.add_argument("--idle-hours", type=float, default=2.0, help="mtime 超过该小时数才判定为不活跃")
    parser.add_argument("--retention", type=int, default=30, help="归档保留天数(0=永久)")
    parser.add_argument("--apply", action="store_true", help="真正执行；默认只读预览")
    args = parser.parse_args(argv)

    log_dir: Path = args.log_dir
    min_size = args.min_size_mb * 1024 * 1024
    cutoff = time.time() - args.idle_hours * 3600
    archive_dir = log_dir / "archive"

    candidates = list(_iter_candidates(log_dir, min_size))
    if not candidates:
        print(f"[prune-stdout] 无需处理（logs 下没有超过 {args.min_size_mb}MB 的无日期 stdout/stderr 日志）")
        return 0

    print(f"[prune-stdout] {'执行' if args.apply else '预览'} — {len(candidates)} 个候选")
    archived = 0
    for path in candidates:
        try:
            stat = path.stat()
        except OSError:
            continue
        size_mb = stat.st_size / (1024 * 1024)
        idle_hours = (time.time() - stat.st_mtime) / 3600
        active = stat.st_mtime >= cutoff
        status = "活跃(跳过)" if active else "可归档"
        print(f"  {status}  {path.name}  {size_mb:.1f}MB  idle={idle_hours:.1f}h")
        if args.apply and not active:
            if _archive(path, archive_dir, args.retention):
                print(f"    -> 已归档至 {archive_dir / (path.name + '.gz')}")
                archived += 1
            else:
                print("    -> 归档失败，原文件保留")
    if args.apply:
        print(f"[prune-stdout] 完成，归档 {archived} 个文件")
    else:
        print("[prune-stdout] 这是只读预览；加 --apply 才会真正归档")
    return 0


if __name__ == "__main__":
    sys.exit(main())
