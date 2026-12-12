#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""为 GitHub Pages 导出静态 JSON 数据（双模式）。

模式 A（api）：从本地运行中的后端拉取只读端点（需要登录会话），原样落盘。
模式 B（offline，默认）：直接从仓库 `data/next_day_four_price_all.json` 离线生成
    与后端 `ledger_four_price_rank.rank()` 同口径的榜单 JSON，**不需要认证**。
    字段、排序口径、tier/basis 过滤都对齐后端，避免静态页与本地页口径漂移。

输出到 apps/dsa-web/public/data-api/ —— 被 git 跟踪，随 Pages 一起发布。
前端 staticAdapter.ts 的映射规则：
    /api/v1/jiayi-score/four-price-rank → jiayi-score__four-price-rank.json
    basis 变体 → jiayi-score__four-price-rank__basis-open_to_close.json

用法：
    python scripts/export_static_data.py                 # 离线生成（推荐）
    python scripts/export_static_data.py --mode api      # 从本地 8000 拉（需会话）
    python scripts/export_static_data.py --check         # 只检查数据源，不写文件

敏感端点（账户/持仓/AI 对话/告警）一律不导出——Pages 是公开静态站点。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
OUT_DIR = REPO / "apps" / "dsa-web" / "public" / "data-api"
FOUR_PRICE_JSON = REPO / "data" / "next_day_four_price_all.json"

API_ENDPOINTS: list[tuple[str, dict[str, str]]] = [
    ("/api/v1/jiayi-score/four-price-rank", {"limit": "50"}),
    ("/api/v1/jiayi-score/four-price-rank", {"limit": "50", "basis": "open_to_close"}),
    ("/api/v1/jiayi-score/four-price-rank", {"limit": "50", "basis": "low_to_close"}),
    ("/api/v1/jiayi-score/four-price-rank", {"limit": "50", "basis": "composite"}),
    ("/api/v1/jiayi-score/four-price-rank", {"limit": "50", "tier": "strict"}),
    ("/api/v1/jiayi-score/four-price-rank", {"limit": "50", "accuracy": "high"}),
]

BASIS_VARIANTS = ["prev_close", "open_to_close", "low_to_close", "composite"]
TIER_VARIANTS = ["all", "strict"]


def log(msg: str) -> None:
    print(msg, flush=True)


def safe_float(value: Any) -> float | None:
    try:
        f = float(value)
        return f if f > 0 else None
    except (TypeError, ValueError):
        return None


def pct(base: float | None, target: float | None) -> float | None:
    if base is None or target is None or base <= 0:
        return None
    return round((target - base) / base * 100.0, 2)


def to_rank_item(raw: dict[str, Any], basis: str) -> dict[str, Any] | None:
    """把 next_day_four_price_all.json 的 item 对齐后端 _row_to_item 的输出结构。"""
    code = str(raw.get("code") or "")
    anchor = safe_float(raw.get("prev_close"))
    pred_close = safe_float(raw.get("close"))
    if not code or anchor is None or pred_close is None:
        return None
    open_px = safe_float(raw.get("open"))
    low_px = safe_float(raw.get("low"))
    high_px = safe_float(raw.get("high"))
    if basis == "open_to_close":
        sort_key = pct(open_px, pred_close)
    elif basis == "low_to_close":
        sort_key = pct(low_px, pred_close)
    elif basis == "composite":
        candidates = [pct(anchor, pred_close), pct(open_px, pred_close), pct(low_px, pred_close)]
        valid = [x for x in candidates if x is not None]
        sort_key = round(sum(valid) / len(valid), 2) if valid else None
    else:
        sort_key = pct(anchor, pred_close)
    if sort_key is None:
        return None
    # source=kronos 视为引擎档（与后端 tier 口径近似；面板/兜底档此离线数据无法区分）
    tier = "engine" if str(raw.get("source") or "").lower() == "kronos" else "panel"
    return {
        "stock_code": code,
        "stock_name": str(raw.get("name") or code),
        "anchor_close": round(anchor, 3),
        "expected_close": round(pred_close, 3),
        "expected_pct": pct(anchor, pred_close),
        "open_to_close_pct": pct(open_px, pred_close),
        "low_to_close_pct": pct(low_px, pred_close),
        "open": round(open_px, 3) if open_px else None,
        "high": round(high_px, 3) if high_px else None,
        "low": round(low_px, 3) if low_px else None,
        "close": round(pred_close, 3),
        "prob_up": safe_float(raw.get("prob_up")),
        "range_low": safe_float(raw.get("range_low")),
        "range_high": safe_float(raw.get("range_high")),
        "engine_tier": tier,
        "target_date": raw.get("target_date"),
        "predicted_at": raw.get("as_of_date"),
        "category_name": raw.get("category_name"),
        "_sort": sort_key,
    }


def build_rank_payload(items: dict[str, dict], *, basis: str, tier: str,
                       limit: int = 50) -> dict[str, Any]:
    converted = [x for x in (to_rank_item(v, basis) for v in items.values()) if x]
    if tier == "strict":
        converted = [x for x in converted if x["engine_tier"] == "engine"]
    converted.sort(key=lambda x: x["_sort"], reverse=True)
    gainers = converted[:limit]
    losers = sorted(converted, key=lambda x: x["_sort"])[:limit]
    for row in (*gainers, *losers):
        row.pop("_sort", None)  # 内部排序键不外泄

    def stats_of(rows: list[dict[str, Any]]) -> dict[str, Any]:
        vals = [r["_sort"] for r in rows if "_sort" in r]
        return {
            "count": len(rows),
            "avg_pct": round(sum(vals) / len(vals), 2) if vals else None,
        }

    target_dates = sorted({str(v.get("target_date")) for v in items.values() if v.get("target_date")})
    as_ofs = sorted({str(v.get("as_of_date")) for v in items.values() if v.get("as_of_date")})
    return {
        "target_date": target_dates[-1] if target_dates else None,
        "as_of": as_ofs[-1] if as_ofs else None,
        "basis": basis,
        "tier": tier,
        "stats": {
            "universe": len(converted),
            "gainers": stats_of(gainers),
            "losers": stats_of(losers),
        },
        "gainers": gainers,
        "losers": losers,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "source": "offline:data/next_day_four_price_all.json",
    }


def file_name(path: str, params: dict[str, str]) -> str:
    stripped = re.sub(r"^/api/v1/", "", path)
    segs = [s for s in stripped.split("/") if s]
    name = "__".join(segs) if segs else "index"
    extra = {k: v for k, v in params.items() if k != "limit"}
    if extra:
        suffix = "__".join(f"{k}-{v}" for k, v in sorted(extra.items()))
        name = f"{name}__{re.sub(r'[^A-Za-z0-9_-]', '-', suffix)}"
    return f"{name}.json"


def fetch_api(base: str, path: str, params: dict[str, str], timeout: float) -> bytes:
    url = base.rstrip("/") + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def write_json(name: str, payload: Any, check_only: bool) -> None:
    raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if check_only:
        log(f"OK    {name}  {len(raw) / 1024:.1f} KB")
        return
    target = OUT_DIR / name
    target.write_bytes(raw)
    log(f"WRITE {name}  {len(raw) / 1024:.1f} KB")


def main() -> int:
    ap = argparse.ArgumentParser(description="导出 Pages 静态数据")
    ap.add_argument("--mode", choices=["offline", "api"], default="offline")
    ap.add_argument("--base", default="http://127.0.0.1:8000")
    ap.add_argument("--timeout", type=float, default=30.0)
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()

    log(f"模式: {args.mode}\n输出: {OUT_DIR}\n")
    if args.mode == "api":
        if args.check:
            log("--check 在 api 模式下仅探测端点")
        ok = 0
        for path, params in API_ENDPOINTS:
            try:
                raw = fetch_api(args.base, path, params, args.timeout)
                json.loads(raw.decode("utf-8"))
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
                log(f"FAIL  {path} {params} → {type(exc).__name__}: {exc}")
                continue
            if not args.check:
                (OUT_DIR / file_name(path, params)).write_bytes(raw)
            log(f"{'OK  ' if args.check else 'WRITE'} {file_name(path, params)}")
            ok += 1
        log(f"\n完成 {ok}/{len(API_ENDPOINTS)}")
        return 0 if ok == len(API_ENDPOINTS) else 1

    # offline 模式
    if not FOUR_PRICE_JSON.exists():
        log(f"数据源不存在：{FOUR_PRICE_JSON}")
        log("先在项目根目录运行分析生成四价快照，或改用 --mode api。")
        return 1
    data = json.loads(FOUR_PRICE_JSON.read_text(encoding="utf-8"))
    items = data.get("items") or {}
    if not items:
        log("四价快照里没有 items，无法导出")
        return 1
    log(f"数据源: {FOUR_PRICE_JSON.name}（{len(items)} 只，{data.get('generated_at', '?')}）\n")

    if not args.check:
        OUT_DIR.mkdir(parents=True, exist_ok=True)

    written: list[str] = []
    for basis in BASIS_VARIANTS:
        for tier in TIER_VARIANTS:
            payload = build_rank_payload(items, basis=basis, tier=tier)
            name = "jiayi-score__four-price-rank.json" if (
                basis == "prev_close" and tier == "all"
            ) else file_name(
                "/api/v1/jiayi-score/four-price-rank",
                {"basis": basis} if tier == "all" else {"tier": tier, "basis": basis},
            )
            if name not in written:
                write_json(name, payload, args.check)
                written.append(name)

    # 榜单页还读公共池覆盖率统计；离线用当前快照的规模给一个近似值，
    # 让面板不因缺文件报错（数值非权威，manifest 里标注了来源）。
    pool_payload = {
        "total": len(items),
        "count": len(items),
        "coverage_pct": 100.0,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "source": "offline:current-snapshot",
    }
    write_json("pool__analysis__stats.json", pool_payload, args.check)
    written.append("pool__analysis__stats.json")

    if not args.check:
        (OUT_DIR / "manifest.json").write_text(json.dumps({
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "source": "data/next_day_four_price_all.json",
            "source_generated_at": data.get("generated_at"),
            "files": sorted(written) + ["manifest.json"],
            "notes": "pool__analysis__stats.json 为离线近似值，非权威统计",
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        log("\n已写入 manifest.json")
    log(f"\n完成：{len(written)} 个榜单快照" + ("（--check 未写文件）" if args.check else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
