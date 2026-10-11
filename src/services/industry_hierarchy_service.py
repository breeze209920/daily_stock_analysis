# -*- coding: utf-8 -*-
"""行业势力图（可动势力图）：申万一级 / 二级行业层级 x 仓库日线当日行情聚合。

与 ``industry_heatmap_service`` 的关系：

- 热力图那份走 ``stock_basic.industry``（证监会行业大类，单层 86 个），
  是「分类 chip / 个股行业」那条链路的既有口径，保持不变；
- 本模块走申万一级 -> 二级两层层级（31 / 131），用于把「势力图」升级成
  有层级关系、可展开收起的动态图。

数据链路（层级词典离线落盘，行情走本地仓库，运行时不依赖外网）：

1. ``data/industry_hierarchy.json`` 提供 一级 -> 二级 -> 成分股代码；
   该文件由 ``scripts/sync_industry_hierarchy.py`` 用 akshare 的
   ``sw_index_first_info`` / ``sw_index_second_info`` / ``index_component_sw``
   生成（行业分类变化很慢，按需重跑即可）；
2. DuckDB ``data/warehouse.duckdb`` 的 ``daily_bars`` 提供目标交易日逐票
   ``pct_chg`` 与 ``amount``；
3. 逐票落到最细的二级行业，再向上汇总成一级行业。

口径与热力图一致：等权平均涨跌幅、成交额累加、涨跌家数、领涨/领跌；
``pct_chg`` 为空的票只累加成交额，不计入均值与家数。

文件缺失时不报错：返回 ``success=False`` 并给出提示，前端继续用旧热力图视图。
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from src.services.industry_heatmap_service import (
    _read_daily_snapshot,
    clamp_min_members,
)

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_HIERARCHY_PATH = ROOT / "data" / "industry_hierarchy.json"

#: 层级词典变化很慢，进程级缓存 1 小时；文件重新同步后最多 1 小时生效。
_HIERARCHY_TTL_SECONDS = 3600.0
#: 结果缓存：盘后只算一次，2 分钟足够挡住 TAB 来回切换。
_RESULT_TTL_SECONDS = 120.0
_RESULT_CACHE_MAX_KEYS = 16

_hierarchy_cache: Optional[Tuple[float, Dict[str, Any]]] = None
_result_cache: Dict[Tuple[Any, ...], Tuple[float, Dict[str, Any]]] = {}
_cache_lock = threading.Lock()


def hierarchy_path() -> Path:
    """层级词典路径（可用 ``DSA_INDUSTRY_HIERARCHY_PATH`` 覆盖）。"""
    configured = (os.getenv("DSA_INDUSTRY_HIERARCHY_PATH") or "").strip()
    return Path(configured).expanduser() if configured else DEFAULT_HIERARCHY_PATH


def _now() -> float:
    return time.time()


def _utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_hierarchy(*, use_cache: bool = True) -> Optional[Dict[str, Any]]:
    """读取层级词典（进程级缓存 1h）；文件缺失或损坏返回 ``None``。"""
    global _hierarchy_cache
    if use_cache and _hierarchy_cache is not None and _now() - _hierarchy_cache[0] < _HIERARCHY_TTL_SECONDS:
        return _hierarchy_cache[1]

    path = hierarchy_path()
    if not path.is_file():
        logger.info("[行业势力图] 层级词典不存在：%s（先跑 scripts/sync_industry_hierarchy.py）", path)
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - 词典坏了不该把接口打挂
        logger.warning("[行业势力图] 层级词典解析失败：%s", exc)
        return None

    if not isinstance(payload.get("levels"), list) or not payload["levels"]:
        logger.warning("[行业势力图] 层级词典结构不合法")
        return None

    _hierarchy_cache = (_now(), payload)
    return payload


def _empty_bucket() -> Dict[str, Any]:
    return {
        "sum": 0.0,
        "member_count": 0,
        "up_count": 0,
        "down_count": 0,
        "flat_count": 0,
        "amount": 0.0,
        "member_total": 0,
        "leader": None,
        "laggard": None,
    }


def _fold_quote(bucket: Dict[str, Any], code: str, name: str, pct_value: float) -> None:
    bucket["sum"] += pct_value
    bucket["member_count"] += 1
    if pct_value > 0:
        bucket["up_count"] += 1
    elif pct_value < 0:
        bucket["down_count"] += 1
    else:
        bucket["flat_count"] += 1

    quote = {"code": code, "name": name or code, "change_pct": round(pct_value, 2)}
    leader = bucket["leader"]
    if leader is None or pct_value > leader["change_pct"]:
        bucket["leader"] = quote
    laggard = bucket["laggard"]
    if laggard is None or pct_value < laggard["change_pct"]:
        bucket["laggard"] = quote


def _serialize_bucket(bucket: Dict[str, Any]) -> Dict[str, Any]:
    member_count = bucket["member_count"]
    return {
        "change_pct": round(bucket["sum"] / member_count, 2) if member_count else 0.0,
        "member_count": member_count,
        "member_total": bucket["member_total"],
        "up_count": bucket["up_count"],
        "down_count": bucket["down_count"],
        "flat_count": bucket["flat_count"],
        "amount_yi": round(bucket["amount"] / 1e8, 2),
        "leader": bucket["leader"],
        "laggard": bucket["laggard"],
    }


def aggregate_hierarchy(
    rows: List[Tuple[Any, Any, Any]],
    levels: List[Dict[str, Any]],
    min_members: int,
    names: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """把逐票行情折叠成「一级 -> 二级」两层节点。"""
    names = names or {}
    quotes: Dict[str, Tuple[Optional[float], float]] = {}
    total_amount = 0.0
    for code, pct_chg, amount in rows:
        try:
            amount_value = float(amount or 0.0)
        except (TypeError, ValueError):
            amount_value = 0.0
        total_amount += amount_value
        try:
            pct_value: Optional[float] = float(pct_chg) if pct_chg is not None else None
        except (TypeError, ValueError):
            pct_value = None
        quotes[str(code)] = (pct_value, amount_value)

    matched_codes = 0
    entry_codes = set()
    groups: List[Dict[str, Any]] = []

    for level1 in levels:
        l1_bucket = _empty_bucket()
        children_out: List[Dict[str, Any]] = []

        for level2 in level1.get("children") or []:
            members = [str(code) for code in (level2.get("members") or []) if str(code)]
            l2_bucket = _empty_bucket()

            for code in members:
                entry_codes.add(code)
                quote = quotes.get(code)
                if quote is None:
                    continue
                pct_value, amount_value = quote
                matched_codes += 1
                l2_bucket["amount"] += amount_value
                l1_bucket["amount"] += amount_value
                l2_bucket["member_total"] += 1
                l1_bucket["member_total"] += 1
                if pct_value is None:
                    continue
                _fold_quote(l2_bucket, code, names.get(code, ""), pct_value)
                _fold_quote(l1_bucket, code, names.get(code, ""), pct_value)

            if l2_bucket["member_total"] < min_members:
                continue
            children_out.append(
                {
                    "code": str(level2.get("code") or ""),
                    "name": str(level2.get("name") or ""),
                    **_serialize_bucket(l2_bucket),
                }
            )

        children_out.sort(key=lambda item: item["amount_yi"], reverse=True)
        groups.append(
            {
                "code": str(level1.get("code") or ""),
                "name": str(level1.get("name") or ""),
                "children_count": len(level1.get("children") or []),
                **_serialize_bucket(l1_bucket),
                "children": children_out,
            }
        )

    groups.sort(key=lambda item: item["amount_yi"], reverse=True)

    changes = sorted(item["change_pct"] for item in groups if item["member_count"])
    if changes:
        mid = len(changes) // 2
        median = changes[mid] if len(changes) % 2 else round((changes[mid - 1] + changes[mid]) / 2, 2)
        avg = round(sum(changes) / len(changes), 2)
    else:
        median = 0.0
        avg = 0.0

    return {
        "industries": groups,
        "matched_count": matched_codes,
        "unmatched_count": max(0, len(quotes) - len(entry_codes & set(quotes))),
        "universe_size": len(quotes),
        "total_amount_yi": round(total_amount / 1e8, 2),
        "stats": {
            "industry_count": len(groups),
            "sub_industry_count": sum(len(group["children"]) for group in groups),
            "up_industries": sum(1 for item in groups if item["change_pct"] > 0),
            "down_industries": sum(1 for item in groups if item["change_pct"] < 0),
            "flat_industries": sum(1 for item in groups if item["change_pct"] == 0),
            "avg_change_pct": avg,
            "median_change_pct": median,
        },
    }


async def build_industry_force_graph(
    trade_date: Optional[str] = None,
    min_members: int = 3,
    use_cache: bool = True,
) -> Dict[str, Any]:
    """组装「行业势力图」响应体（``{"success": ..., "data": ...}``）。"""
    members = clamp_min_members(min_members)
    cache_key = ("force_graph", members, trade_date or "")
    if use_cache:
        with _cache_lock:
            hit = _result_cache.get(cache_key)
            if hit and _now() - hit[0] < _RESULT_TTL_SECONDS:
                return hit[1]

    hierarchy = load_hierarchy()
    if hierarchy is None:
        return {
            "success": False,
            "data": None,
            "message": "行业层级词典未就绪：先跑 scripts/sync_industry_hierarchy.py 生成 data/industry_hierarchy.json",
        }

    try:
        snapshot = _read_daily_snapshot(trade_date)
    except Exception as exc:  # noqa: BLE001 - 仓库不可用时如实返回
        logger.warning("[行业势力图] 日线仓库读取失败: %s", exc)
        return {"success": False, "data": None, "message": "日线仓库暂不可用，请稍后重试"}

    # 个股名称（领涨/领跌展示用）复用热力图那份 code -> {name, industry} 词典
    names: Dict[str, str] = {}
    try:
        from src.services.industry_heatmap_service import _load_industry_map

        industry_map = await _load_industry_map()
        names = {code: str(info.get("name") or "") for code, info in industry_map.items()}
    except Exception as exc:  # noqa: BLE001 - 取不到名称就退回显示代码
        logger.warning("[行业势力图] 个股名称词典不可用：%s", exc)

    aggregated = aggregate_hierarchy(snapshot["rows"], hierarchy["levels"], members, names)
    payload = {
        "success": True,
        "data": {
            "trade_date": snapshot["trade_date"],
            "generated_at": _utc_iso(),
            "min_members": members,
            "level_scheme": hierarchy.get("level_scheme") or "申万",
            "source": hierarchy.get("source") or "",
            "hierarchy_updated_at": hierarchy.get("generated_at") or "",
            **aggregated,
        },
    }

    if use_cache:
        with _cache_lock:
            if len(_result_cache) >= _RESULT_CACHE_MAX_KEYS:
                oldest = min(_result_cache.items(), key=lambda item: item[1][0])[0]
                _result_cache.pop(oldest, None)
            _result_cache[cache_key] = (_now(), payload)
    return payload


def build_hierarchy_payload(source: Any = None) -> Dict[str, Any]:
    """拉申万一级 / 二级 + 成分股，生成层级词典（需要外网，只在同步脚本里调用）。

    ``source`` 可注入（测试用假的 akshare 替身）；默认直接用 akshare。
    """
    if source is None:
        import akshare as ak  # 局部导入：运行时不需要 akshare，只有同步才用

        source = ak

    first_records = source.sw_index_first_info().to_dict("records")
    second_records = source.sw_index_second_info().to_dict("records")

    def component_fetcher(symbol: str) -> List[str]:
        frame = source.index_component_sw(symbol=symbol)
        # 统一走 to_dict('records')，不直接吃 DataFrame 的列索引，便于替换数据源与测试注入。
        records = frame.to_dict("records")
        return [
            str(row.get("证券代码") or "").strip().zfill(6)
            for row in records
            if str(row.get("证券代码") or "").strip()
        ]

    children_by_parent: Dict[str, List[Dict[str, Any]]] = {}
    for row in second_records:
        parent = str(row.get("上级行业") or "").strip()
        children_by_parent.setdefault(parent, []).append(
            {
                "code": str(row.get("行业代码") or "").strip(),
                "name": str(row.get("行业名称") or "").strip(),
                "declared_members": int(row.get("成份个数") or 0),
            }
        )

    levels: List[Dict[str, Any]] = []
    missing: List[str] = []
    for row in first_records:
        name = str(row.get("行业名称") or "").strip()
        children: List[Dict[str, Any]] = []
        for child in children_by_parent.get(name, []):
            symbol = child["code"].split(".")[0]
            try:
                members = component_fetcher(symbol)
            except Exception as exc:  # noqa: BLE001 - 单个二级行业失败不该拖垮整次同步
                logger.warning("[行业层级同步] %s(%s) 成分股拉取失败：%s", child["name"], symbol, exc)
                missing.append(child["name"])
                members = []
            children.append({**child, "members": members})
        levels.append(
            {
                "code": str(row.get("行业代码") or "").strip(),
                "name": name,
                "declared_members": int(row.get("成份个数") or 0),
                "children": children,
            }
        )

    return {
        "source": "akshare:sw_index_first_info + sw_index_second_info + index_component_sw",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "level_scheme": "申万",
        "levels": levels,
        "missing_children": missing,
    }


def save_hierarchy(payload: Dict[str, Any], path: Optional[Path] = None) -> Path:
    """把层级词典写到磁盘（默认 ``data/industry_hierarchy.json``）。"""
    target = Path(path) if path is not None else hierarchy_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return target
