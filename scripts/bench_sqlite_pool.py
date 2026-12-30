# -*- coding: utf-8 -*-
"""SQLite 文件库连接池基准：NullPool vs QueuePool 的单 session 开销。

用法：
    python scripts/bench_sqlite_pool.py
    python scripts/bench_sqlite_pool.py --json

说明：
- 使用临时库文件，不触碰生产数据；
- 每次「session」= 建 session → SELECT COUNT(*) → close，模拟 FastAPI 每请求 get_db 模式；
- 判据：QueuePool 单 session 耗时显著低于 NullPool（复用连接避免 pager 重新初始化）。
"""

from __future__ import annotations

import argparse
import json
import statistics
import tempfile
import time
from pathlib import Path

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool, QueuePool


def _prepare_db(path: Path) -> str:
    url = f"sqlite:///{path}"
    engine = create_engine(url, poolclass=NullPool)
    with engine.begin() as conn:
        conn.execute(text("CREATE TABLE t (a INTEGER)"))
        conn.execute(text("INSERT INTO t VALUES (1)"))
    engine.dispose()
    return url


def _bench(url: str, poolclass, rounds: int = 60) -> float:
    kwargs = {
        "poolclass": poolclass,
        "connect_args": {"timeout": 5, "check_same_thread": False},
        "pool_pre_ping": True,
    }
    if poolclass is QueuePool:
        kwargs.update(pool_size=8, max_overflow=8)
    engine = create_engine(url, **kwargs)
    session_factory = sessionmaker(bind=engine, autocommit=False, autoflush=False)
    started = time.perf_counter()
    for _ in range(rounds):
        session = session_factory()
        session.execute(text("SELECT COUNT(*) FROM t")).scalar()
        session.close()
    elapsed = (time.perf_counter() - started) / rounds * 1000.0
    engine.dispose()
    return elapsed


def main() -> int:
    parser = argparse.ArgumentParser(description="SQLite 连接池基准")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--rounds", type=int, default=60)
    args = parser.parse_args()

    with tempfile.TemporaryDirectory() as tmp:
        url = _prepare_db(Path(tmp) / "bench.db")
        null_samples = [_bench(url, NullPool, args.rounds) for _ in range(3)]
        pool_samples = [_bench(url, QueuePool, args.rounds) for _ in range(3)]

    null_ms = statistics.median(null_samples)
    pool_ms = statistics.median(pool_samples)
    result = {
        "rounds": args.rounds,
        "nullpool_ms_per_session": round(null_ms, 3),
        "queuepool_ms_per_session": round(pool_ms, 3),
        "speedup": round(null_ms / max(pool_ms, 0.001), 2),
    }
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    print(f"per-session (SELECT COUNT(*))  rounds={args.rounds}")
    print(f"  NullPool : {result['nullpool_ms_per_session']:.3f} ms")
    print(f"  QueuePool: {result['queuepool_ms_per_session']:.3f} ms")
    print(f"  提速     : {result['speedup']}x")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
