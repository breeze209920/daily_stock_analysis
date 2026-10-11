# -*- coding: utf-8 -*-
"""全量个股次日四价预测（确定性引擎，独立进程预生成，API 侧只读）。

为什么独立：
    全量 ~5359 只 × 0.21s ≈ 18.5 分钟，放在 API 进程里会拖死在线服务
    （2026-10-10 事故教训）。因此由 cron 独立进程预生成
    ``data/next_day_four_price_all.json``，API 侧只读该文件做兜底展示。

Kronos 面板只覆盖候选池；未入选的股票用确定性引擎给出四价，保证「任意个股
都能看到次日四价预测（口径标注 engine）」。

⚠️ 重要（勿删）：本模块是「全量四价」的唯一数据入口，只做采集与缓存，不做评分。
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

logger = logging.getLogger("NextDayFourPriceAll")


def _path() -> Path:
    override = os.getenv("NEXT_DAY_FOUR_PRICE_ALL_PATH")
    if override:
        return Path(override)
    here = Path(__file__).resolve()
    return here.parents[3] / "data" / "next_day_four_price_all.json"


_CACHE: Dict[str, Any] = {"mtime": None, "payload": {}}


def load_all() -> Dict[str, Dict[str, Any]]:
    """读取全量四价文件（按 mtime 缓存）；缺失/损坏返回空。"""
    path = _path()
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
        logger.warning("[FourPriceAll] 读取失败: %s", exc)
        return {}
    _CACHE["mtime"] = mtime
    _CACHE["payload"] = result
    return result


def build_all(
    codes: Optional[Iterable[str]] = None,
    *,
    limit: int = 0,
    out_path: Optional[str] = None,
) -> Dict[str, Any]:
    """为全量（或指定）个股生成次日四价；独立进程调用。"""
    from src.services.quant.jiayi_composite_score import (
        _load_quant_universe,
        predict_ohlc,
    )

    quant_universe = _load_quant_universe()
    if codes is None:
        code_list: List[str] = list(quant_universe.keys())
    else:
        code_list = [str(c).strip() for c in codes if str(c).strip()]
    if limit and limit > 0:
        code_list = code_list[:limit]

    items: Dict[str, Dict[str, Any]] = {}
    started = time.time()
    for code in code_list:
        try:
            pred = predict_ohlc(code, tier="engine")
        except Exception:  # noqa: BLE001
            continue
        if not pred:
            continue
        row = quant_universe.get(code) or {}
        items[code] = {
            "code": code,
            "name": row.get("name") or "",
            "open": pred.get("open"),
            "high": pred.get("high"),
            "low": pred.get("low"),
            "close": pred.get("close"),
            "prev_close": pred.get("prev_close"),
            "model_raw_close": pred.get("model_raw_close"),
            "source": pred.get("source") or "engine",
            "as_of_date": pred.get("as_of_date"),
            "target_date": pred.get("target_date"),
            "regime": pred.get("regime"),
        }

    path = Path(out_path) if out_path else _path()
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
    ap = argparse.ArgumentParser(description="全量个股次日四价（确定性引擎）")
    ap.add_argument("--codes", default="", help="逗号分隔；缺省全量")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--out", default="")
    args = ap.parse_args()
    codes = [c.strip() for c in args.codes.split(",") if c.strip()] or None
    payload = build_all(codes, limit=args.limit, out_path=args.out or None)
    print(json.dumps(
        {"count": payload["count"], "elapsed_seconds": payload["elapsed_seconds"]},
        ensure_ascii=False,
    ))
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
