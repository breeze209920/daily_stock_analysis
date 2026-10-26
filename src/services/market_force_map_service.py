# -*- coding: utf-8 -*-
"""Build a multi-layer A-share market force map.

The map is intentionally explicit about provenance:

- participants: public/private funds (institutional-holdings proxy), executives,
  foreign institutions, hot money
- transactions: block trades, margin financing
- anomalies: industry price/volume, external-market linkage
- fundamentals: per-stock performance/valuation

AkShare is used for the daily disclosure data.  The force-map endpoint serves a
cached JSON snapshot so a browser request never waits for a dozen upstream
providers.  Slow or unavailable providers are reported in ``data_sources``.
"""

from __future__ import annotations

import json
import logging
import os
import signal
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

from src.services.industry_flow_enrichment import (
    _load_sources,
    _members_by_code,
    _node_metrics,
    _normalize_sector_name,
    _stock_maps,
)
from src.services.industry_hierarchy_service import load_hierarchy
from src.utils.http_compression import encode_payloads

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent.parent
DATA_DIR = ROOT / "data"
OUTPUT_PATH = DATA_DIR / "market_force_map.json"
SCHEMA_VERSION = 1
CACHE_TTL_SECONDS = 600.0
_cache: Tuple[float, Dict[str, Any]] | None = None
_cache_lock = threading.Lock()
# 预序列化的 HTTP 响应体缓存：(文件 mtime, 原始 bytes, gzip bytes, brotli bytes)。
# 快照 4MB，每个请求都重新 json.dumps / gzip 一遍是纯浪费；按 mtime 失效即可。
# 按 "full"/"slim" 两种形态各缓存一份（slim 去掉 stocks 明细）。
_payload_cache: Optional[Dict[str, Tuple[float, bytes, bytes, Optional[bytes]]]] = None
_payload_lock = threading.Lock()
# 瘦包（行业层）用 brotli 最高档：实测 39.0KB -> 27.8KB（-29%），在 10~40KB/s 的
# 慢链路上一来一回就省下约 1s；压缩只在快照 mtime 变化时做一次并缓存。
# 全量包（含 5800 只个股，2.3MB）仍用默认档位：q11 要压数秒，不值得为冷路径付。
SLIM_BROTLI_QUALITY = 11


def _snapshot_etag(mtime: float, mode: str) -> str:
    """按快照文件 mtime + 响应形态生成 ETag：重验证可走 304。

    带上 ``mode``，这样「瘦包投影规则变化」时旧 ETag 不会一直被 304 命中，
    浏览器会重新取一次新形态。
    """
    return '"%d-%s"' % (int(mtime * 1000), mode)


def _num(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if number == number else None


def _round(value: Optional[float], digits: int = 3) -> Optional[float]:
    return round(value, digits) if value is not None else None


def _mean(values: Iterable[Optional[float]]) -> Optional[float]:
    clean = [value for value in values if value is not None]
    return sum(clean) / len(clean) if clean else None


def _market_stats(stocks: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """全市场涨跌家数 / 成交额 / 平均涨跌幅。

    首屏瘦身后不再下发 ``stocks``，前端无法再自己遍历统计，必须由快照直接给。
    """
    up = down = flat = 0
    total_amount = 0.0
    change_sum = 0.0
    change_count = 0
    for item in stocks.values():
        change = _num(item.get("change_pct"))
        if change is not None:
            if change > 0:
                up += 1
            elif change < 0:
                down += 1
            else:
                flat += 1
            change_sum += change
            change_count += 1
        amount = _num(item.get("amount_yi"))
        if amount is not None:
            total_amount += amount
    return {
        "up": up,
        "down": down,
        "flat": flat,
        "total_amount_yi": round(total_amount, 2),
        "avg_change_pct": round(change_sum / change_count, 3) if change_count else 0.0,
    }


def _safe_call(name: str, function, timeout: int = 25) -> Tuple[Any, Optional[str]]:
    """Run a blocking provider call with a best-effort SIGALRM timeout."""
    if not hasattr(signal, "SIGALRM"):
        try:
            return function(), None
        except Exception as exc:  # noqa: BLE001
            return None, f"{type(exc).__name__}: {exc}"

    def _handler(_signum, _frame):
        raise TimeoutError(f"{name} timed out after {timeout}s")

    previous = signal.signal(signal.SIGALRM, _handler)
    signal.setitimer(signal.ITIMER_REAL, timeout)
    try:
        return function(), None
    except Exception as exc:  # noqa: BLE001
        return None, f"{type(exc).__name__}: {exc}"
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, previous)


def _frame_records(frame: Any) -> List[Dict[str, Any]]:
    if frame is None or not hasattr(frame, "to_dict"):
        return []
    try:
        return list(frame.to_dict("records"))
    except Exception:  # noqa: BLE001
        return []


def _stock_force(code: str) -> Dict[str, Any]:
    return {
        "code": code,
        "name": "",
        "change_pct": None,
        "amount_yi": None,
        "turnover_rate": None,
        "volume_ratio": None,
        "next_day_probability_pct": None,
        "expected_return_pct": None,
        "trend_score": None,
        "support_score": None,
        "next_day_value_score": None,
        "fundamental_score": None,
        "composite_score": None,
        "pe": None,
        "pb": None,
        "roe": None,
        "main_net_inflow_yi": None,
        "main_net_inflow_ratio_pct": None,
        "hot_money_net_buy_yi": None,
        "hot_money_buy_yi": None,
        "hot_money_sell_yi": None,
        "hot_money_on_list": False,
        "hot_money_reason": "",
        "institution_buy_count": 0,
        "institution_sell_count": 0,
        "institution_net_buy_yi": None,
        "institution_buy_yi": None,
        "institution_sell_yi": None,
        "block_trade_amount_yi": None,
        "block_trade_premium_pct": None,
        "block_trade_count": 0,
        "block_trade_institution": False,
        "margin_balance_yi": None,
        "margin_buy_yi": None,
        "margin_repay_yi": None,
        "margin_net_buy_yi": None,
        "margin_short_balance_yi": None,
        "institution_count": None,
        "institution_holding_ratio_pct": None,
        "institution_holding_change_pct": None,
        "institution_float_ratio_pct": None,
        "executive_add_amount_yi": None,
        "executive_reduce_amount_yi": None,
        "executive_net_amount_yi": None,
        "executive_event_count": 0,
        "forecast_open_gap_pct": None,
        "forecast_change_pct": None,
    }


def _parse_lhb_detail(records: List[Dict[str, Any]], stocks: Dict[str, Dict[str, Any]]) -> int:
    count = 0
    for row in records:
        code = str(row.get("代码") or "").strip()
        if not code:
            continue
        item = stocks.setdefault(code, _stock_force(code))
        item["name"] = item["name"] or str(row.get("名称") or "")
        item["hot_money_on_list"] = True
        item["hot_money_net_buy_yi"] = _round((_num(row.get("龙虎榜净买额")) or 0) / 1e8, 3)
        item["hot_money_buy_yi"] = _round((_num(row.get("龙虎榜买入额")) or 0) / 1e8, 3)
        item["hot_money_sell_yi"] = _round((_num(row.get("龙虎榜卖出额")) or 0) / 1e8, 3)
        item["hot_money_reason"] = str(row.get("上榜原因") or "")
        interpretation = str(row.get("解读") or "")
        for token in interpretation.replace("，", " ").split():
            if token.endswith("家机构买入"):
                item["institution_buy_count"] = max(
                    int(item.get("institution_buy_count") or 0),
                    int(_num(token[:-len("家机构买入")]) or 0),
                )
        count += 1
    return count


def _parse_lhb_institutions(
    records: List[Dict[str, Any]],
    stocks: Dict[str, Dict[str, Any]],
) -> int:
    count = 0
    for row in records:
        code = str(row.get("代码") or "").strip()
        if not code:
            continue
        item = stocks.setdefault(code, _stock_force(code))
        item["name"] = item["name"] or str(row.get("名称") or "")
        item["institution_buy_count"] = int(_num(row.get("买方机构数")) or 0)
        item["institution_sell_count"] = int(_num(row.get("卖方机构数")) or 0)
        item["institution_buy_yi"] = _round((_num(row.get("机构买入总额")) or 0) / 1e8, 3)
        item["institution_sell_yi"] = _round((_num(row.get("机构卖出总额")) or 0) / 1e8, 3)
        item["institution_net_buy_yi"] = _round((_num(row.get("机构买入净额")) or 0) / 1e8, 3)
        count += 1
    return count


def _parse_block_trades(records: List[Dict[str, Any]], stocks: Dict[str, Dict[str, Any]]) -> int:
    count = 0
    for row in records:
        code = str(row.get("证券代码") or "").strip()
        if not code:
            continue
        item = stocks.setdefault(code, _stock_force(code))
        item["name"] = item["name"] or str(row.get("证券简称") or "")
        amount = _num(row.get("成交额"))
        if amount is not None:
            item["block_trade_amount_yi"] = _round(
                (item["block_trade_amount_yi"] or 0.0) + amount / 1e8, 3
            )
        premium = _num(row.get("折溢率"))
        if premium is not None:
            item.setdefault("_block_premiums", []).append(premium * 100.0)
        item["block_trade_count"] = int(item["block_trade_count"] or 0) + 1
        buyer = str(row.get("买方营业部") or "")
        seller = str(row.get("卖方营业部") or "")
        if "机构专用" in buyer or "机构专用" in seller:
            item["block_trade_institution"] = True
        count += 1
    for item in stocks.values():
        premiums = item.pop("_block_premiums", None)
        if premiums:
            item["block_trade_premium_pct"] = _round(_mean(premiums), 3)
    return count


def _parse_margin(records: List[Dict[str, Any]], stocks: Dict[str, Dict[str, Any]]) -> int:
    count = 0
    for row in records:
        code = str(row.get("标的证券代码") or row.get("证券代码") or "").strip()
        if not code:
            continue
        item = stocks.setdefault(code, _stock_force(code))
        item["name"] = item["name"] or str(
            row.get("标的证券简称") or row.get("证券简称") or ""
        )
        balance = _num(row.get("融资余额"))
        buy = _num(row.get("融资买入额"))
        repay = _num(row.get("融资偿还额"))
        short_balance = _num(row.get("融券余额"))
        if balance is not None:
            item["margin_balance_yi"] = _round(balance / 1e8, 3)
        if buy is not None:
            item["margin_buy_yi"] = _round(buy / 1e8, 3)
        if repay is not None:
            item["margin_repay_yi"] = _round(repay / 1e8, 3)
        if buy is not None and repay is not None:
            item["margin_net_buy_yi"] = _round((buy - repay) / 1e8, 3)
        if short_balance is not None:
            item["margin_short_balance_yi"] = _round(short_balance / 1e8, 3)
        count += 1
    return count


def _parse_institutional_holdings(
    records: List[Dict[str, Any]],
    stocks: Dict[str, Dict[str, Any]],
) -> int:
    count = 0
    for row in records:
        code = str(row.get("证券代码") or "").strip()
        if not code:
            continue
        item = stocks.setdefault(code, _stock_force(code))
        item["name"] = item["name"] or str(row.get("证券简称") or "")
        item["institution_count"] = int(_num(row.get("机构数")) or 0)
        item["institution_holding_ratio_pct"] = _round(_num(row.get("持股比例")), 3)
        item["institution_holding_change_pct"] = _round(_num(row.get("持股比例增幅")), 3)
        item["institution_float_ratio_pct"] = _round(_num(row.get("占流通股比例")), 3)
        count += 1
    return count


def _parse_executive_trades(
    records: List[Dict[str, Any]],
    stocks: Dict[str, Dict[str, Any]],
    trade_date: str,
) -> int:
    cutoff = datetime.strptime(trade_date, "%Y-%m-%d") - timedelta(days=180)
    count = 0
    for row in records:
        code = str(row.get("证券代码") or "").strip()
        if not code:
            continue
        announced = str(row.get("公告日期") or row.get("截止日期") or "")[:10]
        try:
            announced_dt = datetime.strptime(announced, "%Y-%m-%d")
        except ValueError:
            continue
        if announced_dt < cutoff:
            continue
        change = _num(row.get("变动数量"))
        price = _num(row.get("成交均价"))
        amount = (change or 0.0) * (price or 0.0) / 1e8
        item = stocks.setdefault(code, _stock_force(code))
        item["name"] = item["name"] or str(row.get("证券简称") or "")
        if change is not None and change > 0:
            item["executive_add_amount_yi"] = _round(
                (item["executive_add_amount_yi"] or 0.0) + amount, 4
            )
        elif change is not None and change < 0:
            item["executive_reduce_amount_yi"] = _round(
                (item["executive_reduce_amount_yi"] or 0.0) + abs(amount), 4
            )
        item["executive_event_count"] = int(item["executive_event_count"] or 0) + 1
        count += 1
    for item in stocks.values():
        add = item.get("executive_add_amount_yi") or 0.0
        reduce = item.get("executive_reduce_amount_yi") or 0.0
        if add or reduce:
            item["executive_net_amount_yi"] = _round(add - reduce, 4)
    return count


def _parse_northbound(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    for row in records:
        if str(row.get("资金方向") or "") != "北向":
            continue
        return {
            "net_buy_yi": _round(_num(row.get("成交净买额")), 3),
            "net_inflow_yi": _round(_num(row.get("资金净流入")), 3),
            "index": str(row.get("相关指数") or ""),
            "index_change_pct": _round(_num(row.get("指数涨跌幅")), 3),
        }
    return {}


def _parse_lhb_branches(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    foreign_markers = (
        "高盛",
        "瑞银",
        "摩根",
        "花旗",
        "汇丰",
        "野村",
        "德意志",
        "法兴",
        "巴黎",
        "瑞信",
        "J.P.",
        "UBS",
        "Goldman",
        "Morgan",
    )
    branches: List[Dict[str, Any]] = []
    for row in records:
        name = str(row.get("营业部名称") or "").strip()
        if not name:
            continue
        kind = "hot_money"
        if "沪股通" in name or "深股通" in name or any(
            marker.lower() in name.lower() for marker in foreign_markers
        ):
            kind = "foreign"
        elif "机构专用" in name:
            kind = "institution"
        branches.append(
            {
                "name": name,
                "kind": kind,
                "buy_stocks": str(row.get("买入股票") or ""),
                "buy_amount_yi": _round((_num(row.get("买入总金额")) or 0) / 1e8, 3),
                "sell_amount_yi": _round((_num(row.get("卖出总金额")) or 0) / 1e8, 3),
                "net_buy_yi": _round((_num(row.get("总买卖净额")) or 0) / 1e8, 3),
            }
        )
    branches.sort(key=lambda item: abs(item.get("net_buy_yi") or 0), reverse=True)
    return branches


def _external_context() -> Dict[str, Any]:
    try:
        from src.services.pre_market_service import PreMarketAnalysisService

        rows = PreMarketAnalysisService().get_latest(1)
        if not rows:
            return {}
        payload = rows[0].get("payload") or {}
        return {
            "record_date": rows[0].get("record_date") or payload.get("record_date"),
            "risk_posture": payload.get("risk_posture") or rows[0].get("risk_posture"),
            "posture_label": payload.get("posture_label"),
            "global_score": payload.get("global_score"),
            "coverage": payload.get("coverage"),
            "summary": payload.get("summary"),
            "index_groups": payload.get("index_groups") or [],
        }
    except Exception as exc:  # noqa: BLE001
        logger.warning("[市场势力图] 外围市场数据不可用：%s", exc)
        return {}


def _industry_buckets(
    industries: List[Dict[str, Any]],
    levels: Iterable[Dict[str, Any]],
    stocks: Dict[str, Dict[str, Any]],
    sources: Dict[str, Any],
) -> Dict[str, Any]:
    level1_members, level2_members, level2_names = _members_by_code(levels)
    maps = _stock_maps(sources)
    sentiment = sources.get("sentiment") or {}
    step3 = sentiment.get("step3_sector_structure") or {}
    hot_sectors = step3.get("hot_sectors") if isinstance(step3, dict) else []
    limit_up_by_name = {}
    for item in hot_sectors or []:
        name = _normalize_sector_name(item.get("sector"))
        if name:
            limit_up_by_name[name] = int(_num(item.get("limit_up_count")) or 0)

    def aggregate(members: set[str]) -> Dict[str, Any]:
        rows = [stocks.get(code) or _stock_force(code) for code in members]
        count = len(rows)
        main_inflow = [
            row.get("main_net_inflow_yi")
            for row in rows
            if row.get("main_net_inflow_yi") is not None
        ]
        margin_balance = [
            row.get("margin_balance_yi")
            for row in rows
            if row.get("margin_balance_yi") is not None
        ]
        margin_net = [
            row.get("margin_net_buy_yi")
            for row in rows
            if row.get("margin_net_buy_yi") is not None
        ]
        block_amount = [
            row.get("block_trade_amount_yi")
            for row in rows
            if row.get("block_trade_amount_yi") is not None
        ]
        lhb_net = [
            row.get("hot_money_net_buy_yi")
            for row in rows
            if row.get("hot_money_net_buy_yi") is not None
        ]
        inst_net = [
            row.get("institution_net_buy_yi")
            for row in rows
            if row.get("institution_net_buy_yi") is not None
        ]
        executive_net = [
            row.get("executive_net_amount_yi")
            for row in rows
            if row.get("executive_net_amount_yi") is not None
        ]
        holding = [
            row.get("institution_holding_ratio_pct")
            for row in rows
            if row.get("institution_holding_ratio_pct") is not None
        ]
        fundamental = [
            row.get("fundamental_score")
            for row in rows
            if row.get("fundamental_score") is not None
        ]
        composite = [
            row.get("composite_score")
            for row in rows
            if row.get("composite_score") is not None
        ]
        change = [
            row.get("change_pct")
            for row in rows
            if row.get("change_pct") is not None
        ]
        probability = [
            row.get("next_day_probability_pct")
            for row in rows
            if row.get("next_day_probability_pct") is not None
        ]
        amount = [
            row.get("amount_yi")
            for row in rows
            if row.get("amount_yi") is not None
        ]
        volume_ratio = [
            row.get("volume_ratio")
            for row in rows
            if row.get("volume_ratio") is not None
        ]
        turnover = [
            row.get("turnover_rate")
            for row in rows
            if row.get("turnover_rate") is not None
        ]
        hot_count = sum(1 for value in change if value is not None and value >= 5.0)
        cold_count = sum(1 for value in change if value is not None and value <= -5.0)
        return {
            "member_count": count,
            "change_pct": _round(_mean(change), 3),
            "amount_yi": _round(sum(amount) if amount else None, 2),
            "volume_ratio": _round(_mean(volume_ratio), 3),
            "turnover_rate": _round(_mean(turnover), 3),
            "hot_count": hot_count,
            "cold_count": cold_count,
            "next_day_probability_pct": _round(_mean(probability), 2),
            "main_net_inflow_yi": _round(sum(main_inflow) if main_inflow else None, 3),
            "main_capital_coverage": len(main_inflow),
            "margin_balance_yi": _round(sum(margin_balance) if margin_balance else None, 2),
            "margin_net_buy_yi": _round(sum(margin_net) if margin_net else None, 3),
            "margin_coverage": len(margin_balance),
            "block_trade_amount_yi": _round(
                sum(block_amount) if block_amount else None, 3
            ),
            "block_trade_count": sum(
                1 for row in rows if row.get("block_trade_count")
            ),
            "hot_money_net_buy_yi": _round(sum(lhb_net) if lhb_net else None, 3),
            "hot_money_count": sum(
                1 for row in rows if row.get("hot_money_on_list")
            ),
            "institution_net_buy_yi": _round(sum(inst_net) if inst_net else None, 3),
            "institution_holding_ratio_pct": _round(_mean(holding), 3),
            "institution_coverage": len(holding),
            "executive_net_amount_yi": _round(
                sum(executive_net) if executive_net else None, 4
            ),
            "executive_event_count": sum(
                1 for row in rows if row.get("executive_event_count")
            ),
            "fundamental_score": _round(_mean(fundamental), 2),
            "fundamental_coverage": len(fundamental),
            "composite_score": _round(_mean(composite), 2),
        }

    for level1 in industries:
        code1 = str(level1.get("code") or "")
        level1_limit = 0
        for child in level1.get("children") or []:
            code2 = str(child.get("code") or "")
            child["metrics"] = aggregate(level2_members.get(code2, set()))
            child["metrics"]["limit_up_count"] = int(
                limit_up_by_name.get(_normalize_sector_name(child.get("name")), 0)
            )
            level1_limit += child["metrics"]["limit_up_count"]
        level1["metrics"] = aggregate(level1_members.get(code1, set()))
        level1["metrics"]["limit_up_count"] = level1_limit
        level1["metrics"]["sub_industry_count"] = len(level1.get("children") or [])

    return {
        "level1_members": level1_members,
        "level2_members": level2_members,
        "level2_names": level2_names,
    }


def _make_edges(
    categories: List[Dict[str, Any]],
    industries: List[Dict[str, Any]],
    stocks: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    edges: List[Dict[str, Any]] = []

    def top_industries(metric: str, limit: int = 6, absolute: bool = False):
        rows = [
            item
            for item in industries
            if (item.get("metrics") or {}).get(metric) is not None
        ]
        rows.sort(
            key=lambda item: (
                abs(item["metrics"].get(metric) or 0)
                if absolute
                else (item["metrics"].get(metric) or 0)
            ),
            reverse=True,
        )
        return rows[:limit]

    mappings = {
        "public_fund": ("institution_holding_ratio_pct", "机构持仓比例（公募/私募合计代理）"),
        "private_fund": ("institution_holding_ratio_pct", "机构持仓比例（私募单独口径待接入）"),
        "executive": ("executive_net_amount_yi", "高管/股东净增减持"),
        "foreign": ("institution_net_buy_yi", "机构/外资净买入（代理）"),
        "hot_money": ("hot_money_net_buy_yi", "龙虎榜净买额"),
        "block_trade": ("block_trade_amount_yi", "大宗交易成交额"),
        "margin": ("margin_balance_yi", "融资余额"),
        "industry_anomaly": ("change_pct", "行业涨跌幅异动"),
        "fundamentals": ("fundamental_score", "基本面综合评分"),
    }
    for category in categories:
        key = category["id"]
        if key not in mappings:
            continue
        metric, label = mappings[key]
        for industry in top_industries(metric):
            value = industry["metrics"].get(metric)
            edges.append(
                {
                    "source": key,
                    "target": industry["code"],
                    "type": category["layer"],
                    "label": label,
                    "value": value,
                    "unit": "亿" if "yi" in metric else "%",
                    "status": category.get("status", "ok"),
                }
            )

    # The external-market node is macro; link it to the largest industries by
    # absolute move so the graph shows the transmission path without claiming
    # a precise per-industry beta.
    for industry in top_industries("change_pct", limit=6, absolute=True):
        edges.append(
            {
                "source": "external",
                "target": industry["code"],
                "type": "anomaly",
                "label": "外围风险偏好传导",
                "value": industry["metrics"].get("change_pct"),
                "unit": "%",
                "status": "proxy",
            }
        )

    return edges[:120]


def build_snapshot(trade_date: str, *, write: bool = True) -> Dict[str, Any]:
    import akshare as ak

    sources = _load_sources(trade_date)
    maps = _stock_maps(sources)
    hierarchy = load_hierarchy()
    if hierarchy is None:
        raise RuntimeError("行业层级词典未就绪")

    stocks: Dict[str, Dict[str, Any]] = {}
    for code, row in maps["market"].items():
        item = stocks.setdefault(code, _stock_force(code))
        item["name"] = str(row.get("name") or "")
        item["change_pct"] = _round(_num(row.get("change_pct")), 3)
        item["amount_yi"] = _round(_num(row.get("amount_yi")), 2)
        item["turnover_rate"] = _round(_num(row.get("turnover_rate")), 3)
        item["volume_ratio"] = _round(_num(row.get("volume_ratio")), 3)
        item["next_day_probability_pct"] = _round(
            _num(row.get("next_day_probability_pct")), 2
        )
        item["expected_return_pct"] = _round(_num(row.get("expected_return_pct")), 3)
        item["trend_score"] = _round(_num(row.get("trend_score")), 2)
        item["support_score"] = _round(_num(row.get("support_score")), 2)
        item["next_day_value_score"] = _round(
            _num(row.get("next_day_value_score")), 2
        )

    for code, flow in maps["capital"].items():
        item = stocks.setdefault(code, _stock_force(code))
        item["main_net_inflow_yi"] = _round(
            (_num(flow.get("main_net_inflow")) or 0.0) / 1e8, 3
        )
        ratio = _num(flow.get("main_net_inflow_ratio"))
        if ratio is not None:
            item["main_net_inflow_ratio_pct"] = _round(
                ratio * 100.0 if abs(ratio) <= 1.0 else ratio, 3
            )

    for code, score in maps["score"].items():
        item = stocks.setdefault(code, _stock_force(code))
        dims = score.get("dimensions") or {}
        fundamental = dims.get("fundamental") if isinstance(dims, dict) else None
        item["fundamental_score"] = _round(
            _num((fundamental or {}).get("score"))
            if isinstance(fundamental, dict)
            else _num(score.get("composite_score")),
            2,
        )
        item["composite_score"] = _round(_num(score.get("composite_score")), 2)
        fundamentals = score.get("fundamentals") or {}
        if isinstance(fundamentals, dict):
            item["pe"] = _round(_num(fundamentals.get("pe")), 2)
            item["pb"] = _round(_num(fundamentals.get("pb")), 2)
            item["roe"] = _round(_num(fundamentals.get("roe")), 2)

    for code, forecast in maps["four"].items():
        item = stocks.setdefault(code, _stock_force(code))
        prev_close = _num(forecast.get("prev_close"))
        open_price = _num(forecast.get("open"))
        close_price = _num(forecast.get("close"))
        if prev_close and prev_close > 0:
            if open_price is not None:
                item["forecast_open_gap_pct"] = _round(
                    (open_price - prev_close) / prev_close * 100.0, 3
                )
            if close_price is not None:
                item["forecast_change_pct"] = _round(
                    (close_price - prev_close) / prev_close * 100.0, 3
                )

    compact = trade_date.replace("-", "")
    provider_status: Dict[str, Any] = {}

    def run(name: str, function, timeout: int = 25):
        frame, error = _safe_call(name, function, timeout=timeout)
        if error:
            provider_status[name] = {"available": False, "error": error, "rows": 0}
            return []
        records = _frame_records(frame)
        provider_status[name] = {"available": True, "rows": len(records)}
        return records

    lhb_detail = run(
        "龙虎榜明细",
        lambda: ak.stock_lhb_detail_em(start_date=compact, end_date=compact),
    )
    lhb_institutions = run(
        "机构龙虎榜",
        lambda: ak.stock_lhb_jgmmtj_em(start_date=compact, end_date=compact),
    )
    lhb_branches = run(
        "游资营业部",
        lambda: ak.stock_lhb_hyyyb_em(start_date=compact, end_date=compact),
    )
    block_trades = run(
        "大宗交易",
        lambda: ak.stock_dzjy_mrmx(
            symbol="A股",
            start_date=compact,
            end_date=compact,
        ),
    )
    margin_sse = run(
        "沪市两融",
        lambda: ak.stock_margin_detail_sse(date=compact),
    )
    margin_szse = run(
        "深市两融",
        lambda: ak.stock_margin_detail_szse(date=compact),
    )
    institutional_holdings = run(
        "机构持仓",
        lambda: ak.stock_institute_hold(symbol="20051"),
        timeout=25,
    )
    executive_add = run(
        "高管增持",
        lambda: ak.stock_hold_management_detail_cninfo(symbol="增持"),
        timeout=25,
    )
    executive_reduce = run(
        "高管减持",
        lambda: ak.stock_hold_management_detail_cninfo(symbol="减持"),
        timeout=25,
    )
    northbound = run(
        "北向资金",
        lambda: ak.stock_hsgt_fund_flow_summary_em(),
        timeout=15,
    )

    parsed_counts = {
        "lhb_detail": _parse_lhb_detail(lhb_detail, stocks),
        "lhb_institutions": _parse_lhb_institutions(lhb_institutions, stocks),
        "block_trades": _parse_block_trades(block_trades, stocks),
        "margin_sse": _parse_margin(margin_sse, stocks),
        "margin_szse": _parse_margin(margin_szse, stocks),
        "institutional_holdings": _parse_institutional_holdings(
            institutional_holdings, stocks
        ),
        "executive_trades": _parse_executive_trades(
            [*executive_add, *executive_reduce],
            stocks,
            trade_date,
        ),
    }
    branches = _parse_lhb_branches(lhb_branches)
    northbound_summary = _parse_northbound(northbound)
    external = _external_context()

    industries = [
        {
            "code": str(level1.get("code") or ""),
            "name": str(level1.get("name") or ""),
            "level": 1,
            "children": [
                {
                    "code": str(level2.get("code") or ""),
                    "name": str(level2.get("name") or ""),
                    "level": 2,
                }
                for level2 in (level1.get("children") or [])
            ],
        }
        for level1 in hierarchy.get("levels") or []
    ]
    bucket_meta = _industry_buckets(industries, hierarchy["levels"], stocks, sources)
    for level1 in industries:
        code1 = str(level1.get("code") or "")
        level1["members"] = sorted(bucket_meta["level1_members"].get(code1, set()))
        for child in level1.get("children") or []:
            code2 = str(child.get("code") or "")
            child["members"] = sorted(bucket_meta["level2_members"].get(code2, set()))
            child["parent_code"] = code1
            child["parent_name"] = level1.get("name")

    categories = [
        {
            "id": "public_fund",
            "label": "公募基金",
            "layer": "participant",
            "status": "partial",
            "note": "机构持仓合计代理；公募单独持仓未拆分",
            "metrics": {
                "coverage": parsed_counts["institutional_holdings"],
            },
        },
        {
            "id": "private_fund",
            "label": "私募基金",
            "layer": "participant",
            "status": "partial",
            "note": "私募单独持仓未拆分；当前用机构持仓代理",
            "metrics": {
                "coverage": parsed_counts["institutional_holdings"],
            },
        },
        {
            "id": "executive",
            "label": "上市公司高管",
            "layer": "participant",
            "status": "ok",
            "note": "近180日公告口径，金额=变动数量×成交均价",
            "metrics": {
                "events": parsed_counts["executive_trades"],
            },
        },
        {
            "id": "foreign",
            "label": "外资机构",
            "layer": "participant",
            "status": "partial",
            "note": "北向汇总 + 沪股通专用营业部 + 机构专用大宗",
            "metrics": {
                "northbound": northbound_summary,
                "foreign_branches": [
                    item for item in branches if item["kind"] == "foreign"
                ][:5],
            },
        },
        {
            "id": "hot_money",
            "label": "游资热钱",
            "layer": "participant",
            "status": "ok",
            "note": "龙虎榜明细 + 活跃营业部",
            "metrics": {
                "on_list": parsed_counts["lhb_detail"],
                "top_branches": [
                    item for item in branches if item["kind"] == "hot_money"
                ][:8],
            },
        },
        {
            "id": "block_trade",
            "label": "大宗交易",
            "layer": "transaction",
            "status": "ok",
            "note": "折溢率、买卖营业部、机构专用标识",
            "metrics": {
                "records": parsed_counts["block_trades"],
            },
        },
        {
            "id": "margin",
            "label": "融资融券",
            "layer": "transaction",
            "status": "partial",
            "note": "沪市明细已接入；深市当日无返回",
            "metrics": {
                "sse": parsed_counts["margin_sse"],
                "szse": parsed_counts["margin_szse"],
            },
        },
        {
            "id": "industry_anomaly",
            "label": "行业量价异动",
            "layer": "anomaly",
            "status": "ok",
            "note": "全市场日线等权涨跌幅 / 成交额 / 量比 / 换手",
            "metrics": {
                "industries": len(industries),
            },
        },
        {
            "id": "external",
            "label": "外围市场联动",
            "layer": "anomaly",
            "status": "ok" if external else "unavailable",
            "note": "隔夜美股/港股/日韩/欧洲 + 风险姿态",
            "metrics": external,
        },
        {
            "id": "fundamentals",
            "label": "个股基本面",
            "layer": "fundamental",
            "status": "partial",
            "note": "重点股基本面/综合评分；非全市场财报",
            "metrics": {
                "coverage": sum(
                    1 for item in stocks.values() if item.get("fundamental_score") is not None
                ),
            },
        },
    ]

    edges = _make_edges(categories, industries, stocks)

    source_status = {
        "market_quant": {
            "available": bool(maps["market"]),
            "coverage": len(maps["market"]),
            "note": "全市场横截面行情/量化排名",
        },
        "stock_main_capital": {
            "available": bool(maps["capital"]),
            "coverage": len(maps["capital"]),
            "note": "重点股主力资金（Sina）",
        },
        "next_day_four_price": {
            "available": bool(maps["four"]),
            "coverage": len(maps["four"]),
            "note": "次日四价预测",
        },
        "fundamentals": {
            "available": bool(maps["score"]),
            "coverage": len(maps["score"]),
            "note": "重点股基本面/综合评分",
        },
        "external_market": {
            "available": bool(external),
            "as_of": external.get("record_date"),
            "note": "盘前外围市场综合研判",
        },
        **provider_status,
    }

    compact_stocks: Dict[str, Dict[str, Any]] = {}
    for code, item in stocks.items():
        compact = {
            key: value
            for key, value in item.items()
            if value not in (None, "", 0, False) and not key.startswith("_")
        }
        if compact:
            compact_stocks[code] = compact

    snapshot = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "trade_date": trade_date,
        "center": {
            "id": "market",
            "label": "A股市场",
            "metrics": {
                "universe": len(stocks),
                "hot_money_stocks": sum(
                    1 for item in stocks.values() if item.get("hot_money_on_list")
                ),
                "block_trade_stocks": sum(
                    1 for item in stocks.values() if item.get("block_trade_count")
                ),
                "margin_stocks": sum(
                    1 for item in stocks.values() if item.get("margin_balance_yi") is not None
                ),
                "executive_stocks": sum(
                    1 for item in stocks.values() if item.get("executive_event_count")
                ),
            },
        },
        "categories": categories,
        "industries": industries,
        "edges": edges,
        "stocks": compact_stocks,
        "market_stats": _market_stats(compact_stocks),
        "data_sources": source_status,
        "market_context": {
            "external": external,
            "northbound": northbound_summary,
            "top_branches": branches[:12],
        },
        "methodology": (
            "参与主体→行业按龙虎榜净买/机构持仓/高管变动/机构龙虎榜聚合；"
            "交易行为→行业按大宗成交额/融资余额聚合；"
            "异动→行业按涨跌幅/成交额/量比；外围→行业为宏观传导代理，不是逐行业贝塔；"
            "公募/私募目前使用机构持仓合计代理，未拆分。"
        ),
    }

    if write:
        OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
        temp_path = OUTPUT_PATH.with_suffix(".json.tmp")
        temp_path.write_text(
            json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
        os.replace(temp_path, OUTPUT_PATH)
    return snapshot


def peek_snapshot() -> Optional[Dict[str, Any]]:
    """只从内存缓存取快照，不做任何文件 IO。

    API 优先调用本函数：命中时不进线程池、不排队，未命中再由调用方决定
    是否放到线程池里读文件。快照 2.3MB，与批量分析等重接口共用线程池时
    排队可达 5-8s，而内存命中本身不到 1ms。
    """
    now = time.monotonic()
    with _cache_lock:
        if _cache and now - _cache[0] < CACHE_TTL_SECONDS:
            return _cache[1]
    return None


def load_snapshot() -> Optional[Dict[str, Any]]:
    global _cache
    now = time.monotonic()
    with _cache_lock:
        if _cache and now - _cache[0] < CACHE_TTL_SECONDS:
            return _cache[1]
    if not OUTPUT_PATH.is_file():
        return None
    try:
        payload = json.loads(OUTPUT_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return None
    if isinstance(payload, dict) and "market_stats" not in payload:
        # 旧快照文件没有该字段：就地补算（首屏瘦身后前端不再遍历 stocks）
        payload["market_stats"] = _market_stats(payload.get("stocks") or {})
    with _cache_lock:
        _cache = (now, payload)
    return payload


def pick_stock_metrics(
    snapshot: Dict[str, Any],
    codes: Iterable[str],
) -> Dict[str, Dict[str, Any]]:
    """从已加载的快照里按代码取个股明细（纯内存，不做 IO）。"""
    stocks = snapshot.get("stocks") or {}
    result: Dict[str, Dict[str, Any]] = {}
    for code in codes:
        item = stocks.get(code)
        if item is None:
            item = stocks.get(str(code).upper())
        if item:
            result[code] = item
    return result


def pick_top_stock_metrics(
    snapshot: Dict[str, Any],
    limit: int = 1000,
) -> Dict[str, Dict[str, Any]]:
    """从已加载的快照里按成交额取前 N 只个股明细（纯内存，不做 IO）。"""
    stocks = snapshot.get("stocks") or {}
    ranked = sorted(
        stocks.items(),
        key=lambda kv: _num(kv[1].get("amount_yi")) or 0.0,
        reverse=True,
    )
    return dict(ranked[: max(0, min(int(limit), 1000))])


def load_stock_metrics(codes: Iterable[str]) -> Dict[str, Dict[str, Any]]:
    """按代码取个股明细（``members`` 只存代码，明细按行业展开时再拉）。

    快照里 ``stocks`` 占整包 ~89%（5800 只 × 20+ 字段），首屏并不需要；
    势力图默认只下发行业层，展开某个二级行业时用本函数取该行业的成员明细。
    """
    return pick_stock_metrics(load_snapshot() or {}, codes)


def load_top_stock_metrics(limit: int = 1000) -> Dict[str, Dict[str, Any]]:
    """按成交额取前 N 只个股明细（因子图谱这类需要全市场视图时按需拉）。"""
    return pick_top_stock_metrics(load_snapshot() or {}, limit)


def peek_payloads(
    include_stocks: bool = True,
) -> Optional[Tuple[str, bytes, bytes, Optional[bytes]]]:
    """只从内存缓存取预压缩响应体，不做 JSON 序列化与压缩。

    返回 ``(ETag, 原始字节, gzip 字节, brotli 字节)``；缓存缺失时返回 ``None``，
    不在事件循环里做文件读取/序列化。API 命中本函数即可同步返回，避开线程池排队。
    """
    try:
        mtime = OUTPUT_PATH.stat().st_mtime
    except OSError:
        return None
    mode = "full" if include_stocks else "slim"
    with _payload_lock:
        hit = _payload_cache.get(mode) if isinstance(_payload_cache, dict) else None
        if hit and abs(hit[0] - mtime) < 1e-6:
            return _snapshot_etag(mtime, mode), hit[1], hit[2], hit[3]
    return None


def load_snapshot_payloads(
    include_stocks: bool = True,
) -> Optional[Tuple[str, bytes, bytes, Optional[bytes]]]:
    """返回 ``(ETag, 原始 JSON, gzip, brotli)``。

    按快照文件 mtime 缓存：文件没变就直接复用上次结果，避免每个 HTTP 请求
    都重复 ``json.dumps`` + gzip/brotli 一遍（4MB 数据在 2 核机器上单次压缩
    就要数百毫秒）。brotli 未安装时第四项为 ``None``。

    ``include_stocks=False`` 时去掉 ``stocks`` 明细（首屏瘦身），改由
    ``load_stock_metrics`` 按行业展开按需补齐；两种形态各缓存一份。
    """
    global _payload_cache
    try:
        mtime = OUTPUT_PATH.stat().st_mtime
    except OSError:
        return None
    mode = "full" if include_stocks else "slim"
    with _payload_lock:
        hit = _payload_cache.get(mode) if isinstance(_payload_cache, dict) else None
        if hit and abs(hit[0] - mtime) < 1e-6:
            return _snapshot_etag(mtime, mode), hit[1], hit[2], hit[3]
    snapshot = load_snapshot()
    if snapshot is None:
        return None
    if include_stocks:
        payload = snapshot
    else:
        payload = {key: value for key, value in snapshot.items() if key != "stocks"}
        payload["stocks"] = {}
        payload["stocks_deferred"] = True
        # 一级行业的 members 是 children[].members 的完全并集（31/31 行业逐条比对一致），
        # 前端只读 children[].members，从不读一级 members；瘦包里去掉可再省 6.1KB br。
        # 这里逐行业浅拷贝，绝不就地修改内存快照（全量包与 /stocks 端点仍要完整数据）。
        payload["industries"] = [
            {key: value for key, value in item.items() if key != "members"}
            if isinstance(item, dict)
            else item
            for item in (snapshot.get("industries") or [])
        ]
    raw = json.dumps(
        {"success": True, "data": payload},
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    gz, br = encode_payloads(
        raw,
        brotli_quality=5 if include_stocks else SLIM_BROTLI_QUALITY,
    )
    with _payload_lock:
        if not isinstance(_payload_cache, dict):
            _payload_cache = {}
        _payload_cache[mode] = (mtime, raw, gz, br)
    return _snapshot_etag(mtime, mode), raw, gz, br


def latest_trade_date() -> str:
    """Return the latest trade date in the local warehouse."""
    import duckdb

    warehouse = DATA_DIR / "warehouse.duckdb"
    con = duckdb.connect(str(warehouse), read_only=True)
    try:
        row = con.execute("select max(trade_date) from daily_bars").fetchone()
        return str(row[0]) if row and row[0] is not None else datetime.now().date().isoformat()
    finally:
        con.close()


def build_snapshot_background(trade_date: str) -> None:
    try:
        build_snapshot(trade_date, write=True)
    except Exception:  # noqa: BLE001
        logger.exception("[市场势力图] 后台刷新失败")
