# -*- coding: utf-8 -*-
"""把全市场 A 股基础信息批量预热进公共池（stock_pool）。

- 只写「代码 + 名称 + 来源」，不写行情/分析：行情与分析由 On-demand 刷新按需回填，
  避免一次性把 5000+ 只票的重数据塞进池里（那正是 2 核机器扛不住的）。
- 幂等：重复执行只更新名称，不产生重复行。
- 数据源优先级：data/a_share_pool.json → apps/dsa-web/public/stocks.index.json → 库内 stock_daily。

用法：
    python scripts/preload_stock_pool.py            # 写默认库（DATABASE_PATH）
    python scripts/preload_stock_pool.py --dry-run  # 只看能读到多少只
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path
from typing import Iterable, List, Tuple

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from src.services import stock_pool  # noqa: E402

CANDIDATE_INDEXES = (
    REPO / "data" / "a_share_pool.json",
    REPO / "apps" / "dsa-web" / "public" / "stocks.index.json",
    REPO / "static" / "stocks.index.json",
)


def _iter_pairs(payload: object) -> Iterable[Tuple[str, str]]:
    """从各种形态的索引里抽出 (code, name)。"""
    if isinstance(payload, dict):
        for key in ("stocks", "items", "data", "list"):
            if key in payload:
                yield from _iter_pairs(payload[key])
                return
        for code, value in payload.items():
            if isinstance(value, str):
                yield str(code), value
            elif isinstance(value, dict):
                name = value.get("name") or value.get("stock_name") or ""
                yield str(code), str(name)
        return
    if isinstance(payload, list):
        for item in payload:
            if isinstance(item, dict):
                code = item.get("code") or item.get("stock_code") or item.get("symbol") or ""
                name = item.get("name") or item.get("stock_name") or ""
                if code:
                    yield str(code), str(name)
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                yield str(item[0]), str(item[1])


def load_from_index_files() -> List[Tuple[str, str]]:
    for path in CANDIDATE_INDEXES:
        if not path.exists():
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - CLI/CI 脚本有意 print 或探测降级（审计 H3 第九批）
            continue
        pairs = [(c, n) for c, n in _iter_pairs(payload) if c and c.strip()]
        if pairs:
            print(f"[preload] 索引来源：{path.relative_to(REPO)}（{len(pairs)} 只）")
            return pairs
    return []


def load_from_db(db_path: str) -> List[Tuple[str, str]]:
    try:
        conn = sqlite3.connect(db_path, timeout=5)
    except sqlite3.Error:
        return []
    try:
        rows = conn.execute(
            "SELECT DISTINCT code, COALESCE(name, '') FROM stock_daily WHERE code IS NOT NULL"
        ).fetchall()
    except sqlite3.Error:
        rows = []
    finally:
        conn.close()
    if rows:
        print(f"[preload] 索引来源：库内 stock_daily（{len(rows)} 只）")
    return [(str(r[0]), str(r[1] or "")) for r in rows]


def main() -> int:
    ap = argparse.ArgumentParser(description="批量预热公共池（仅基础信息）")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()

    db_path = os.getenv("DATABASE_PATH", "./data/stock_analysis.db")
    pairs = load_from_index_files() or load_from_db(db_path)
    if not pairs:
        print("[preload] 没有可用的个股索引，先跑一次数据同步或放入 stocks.index.json")
        return 1
    if args.limit:
        pairs = pairs[: args.limit]

    if args.dry_run:
        print(f"[preload][dry-run] 将写入 {len(pairs)} 只，示例：{pairs[:3]}")
        return 0

    stock_pool.ensure_schema(db_path)
    written = 0
    for code, name in pairs:
        stock_pool.upsert_stock(
            code,
            name=name or None,
            analysis_status="idle",
            source="bulk_preload",
            db_path=db_path,
        )
        written += 1
    print(f"[preload] 完成：公共池现有 {stock_pool.pool_size(db_path=db_path)} 只（本次写入 {written}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
