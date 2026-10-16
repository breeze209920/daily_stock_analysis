# -*- coding: utf-8 -*-
"""逐股资金流/龙虎榜快照（独立进程预生成，API 侧只读）。

为什么独立：
    逐股 `get_capital_flow_context` / `get_dragon_tiger_context` 会走外部数据源，
    放在 API 进程里做会耗尽共享线程池、拖死在线服务（2026-10-10 事故）。
    因此改为独立进程按计划生成 `data/capital_flow_snapshot.json`，快照构建时只读本地文件。

⚠️ 重要（勿删）：本模块是「机构资金维度」的数据入口，只做采集与缓存，不做评分。
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

logger = logging.getLogger("CapitalFlowSnapshot")


def _snapshot_path() -> Path:
    override = os.getenv("CAPITAL_FLOW_SNAPSHOT_PATH")
    if override:
        return Path(override)
    here = Path(__file__).resolve()
    return here.parents[3] / "data" / "capital_flow_snapshot.json"


_CACHE: Dict[str, Any] = {"mtime": None, "payload": {}}


def load_capital_flow_snapshot() -> Dict[str, Dict[str, Any]]:
    """读取本地快照（按 mtime 缓存）；文件缺失/损坏返回空。"""
    path = _snapshot_path()
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return {}
    if _CACHE["mtime"] == mtime and isinstance(_CACHE["payload"], dict):
        return _CACHE["payload"]
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        items = payload.get("items") if isinstance(payload, dict) else None
        result = items if isinstance(items, dict) else {}
    except Exception as exc:  # noqa: BLE001
        logger.warning("[CapitalFlowSnapshot] 读取失败: %s", exc)
        return {}
    _CACHE["mtime"] = mtime
    _CACHE["payload"] = result
    return result


def build_capital_flow_snapshot(
    codes: Iterable[str],
    *,
    budget_seconds: float = 3.0,
    out_path: Optional[str] = None,
) -> Dict[str, Any]:
    """逐股抓取资金流/龙虎榜并写入本地快照（独立进程调用）。"""
    from data_provider.base import DataFetcherManager

    manager = DataFetcherManager()
    items: Dict[str, Dict[str, Any]] = {}
    started = time.time()
    for code in codes:
        code = str(code or "").strip()
        if not code:
            continue
        entry: Dict[str, Any] = {}
        try:
            entry["capital_flow"] = manager.get_capital_flow_context(code, budget_seconds=budget_seconds)
        except Exception as exc:  # noqa: BLE001
            entry["capital_flow"] = {"status": "failed", "data": {}, "errors": [str(exc)]}
        try:
            entry["dragon_tiger"] = manager.get_dragon_tiger_context(code, budget_seconds=budget_seconds)
        except Exception as exc:  # noqa: BLE001
            entry["dragon_tiger"] = {"status": "failed", "data": {}, "errors": [str(exc)]}
        items[code] = entry

    path = Path(out_path) if out_path else _snapshot_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "elapsed_seconds": round(time.time() - started, 2),
        "count": len(items),
        "items": items,
    }
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)
    return payload


def _main() -> int:
    ap = argparse.ArgumentParser(description="逐股资金流/龙虎榜快照")
    ap.add_argument("--codes", default="", help="逗号分隔；缺省从候选池自动取")
    ap.add_argument("--budget", type=float, default=3.0, help="单股单块抓取预算（秒）")
    ap.add_argument("--out", default="", help="输出路径")
    args = ap.parse_args()
    codes: List[str] = [c.strip() for c in args.codes.split(",") if c.strip()]
    if not codes:
        from src.services.quant.jiayi_composite_score import (
            _collect_targets,
            _load_limit_up_ladder,
            _load_quant_universe,
        )

        quant_universe = _load_quant_universe()
        ladder = _load_limit_up_ladder()
        codes = _collect_targets(quant_universe, ladder)
    payload = build_capital_flow_snapshot(codes, budget_seconds=args.budget, out_path=args.out or None)
    ok = sum(
        1 for e in payload["items"].values()
        if (e.get("capital_flow") or {}).get("status") == "ok"
        or (e.get("dragon_tiger") or {}).get("status") == "ok"
    )
    print(
        json.dumps(
            {"count": payload["count"], "with_data": ok, "elapsed_seconds": payload["elapsed_seconds"]},
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
