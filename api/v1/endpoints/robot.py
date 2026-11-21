# -*- coding: utf-8 -*-
"""机器人选股页数据接口。

只读取全市场量化扫描的真实缓存（与 /api/v1/recommendation/daily-picks 同源），
不再生成随机推荐、虚构胜率或买卖点。
"""
import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter

router = APIRouter()
logger = logging.getLogger(__name__)

# 扫描结果的三个真实分类（与 market_scan_service 保持一致）
CATEGORIES = {
    "yaogu": "妖股突破",
    "steady": "稳健上涨",
    "dividend": "高股息防守",
}


def _num(value: Any, digits: int = 2) -> Optional[float]:
    """安全转 float，缺失或非法值返回 None。"""
    try:
        result = float(value)
    except (TypeError, ValueError):
        return None
    if result != result or result in (float("inf"), float("-inf")):  # NaN / inf
        return None
    return round(result, digits)


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _pct(value: Optional[float]) -> Optional[str]:
    return f"{value:+.2f}%" if value is not None else None


def _pct_plain(value: Optional[float]) -> Optional[str]:
    """回撤等幅度指标不带正负号，避免被误解为收益。"""
    return f"{value:.2f}%" if value is not None else None


def _build_summary(item: Dict[str, Any]) -> str:
    """根据真实扫描字段生成摘要，不加入未经验证的结论或买卖建议。"""
    lines: List[str] = ["### 量化扫描摘要"]

    labels = [str(x) for x in (item.get("pick_labels") or [])]
    if labels:
        lines.append(f"- **量化标签**：{'、'.join(labels)}")
    if item.get("reason"):
        lines.append(f"- **入选理由**：{item['reason']}")

    metrics = [
        ("综合得分", item.get("score")),
        ("最新价", item.get("price")),
        ("量比", item.get("vol_ratio")),
        ("RSI(14)", item.get("rsi14")),
        ("5 日动量", _pct(item.get("momentum5"))),
        ("20 日动量", _pct(item.get("momentum20"))),
        ("60 日动量", _pct(item.get("momentum60"))),
        ("20 日最大回撤", _pct_plain(item.get("max_drawdown_20"))),
        ("连续上涨天数", item.get("consecutive_up")),
        ("金叉次数", item.get("golden_crosses")),
    ]
    for label, value in metrics:
        if value is None or value == "":
            continue
        lines.append(f"- **{label}**：{value}")

    lines.append("")
    lines.append("> 数据来自全市场量化扫描缓存，仅供参考，不构成投资建议。")
    return "\n".join(lines)


def _build_item(pick: Dict[str, Any], category_name: str) -> Optional[Dict[str, Any]]:
    code = _text(pick.get("code"))
    if not code:
        return None

    item: Dict[str, Any] = {
        "id": code,
        "code": code,
        "name": _text(pick.get("name")) or code,
        "category_name": category_name,
        "reason": _text(pick.get("pick_reason")) or _text(pick.get("reason")),
        "pick_labels": [str(x) for x in (pick.get("pick_labels") or [])],
        "price": _num(pick.get("price")),
        "score": _num(pick.get("score"), 1),
        "vol_ratio": _num(pick.get("vol_ratio")),
        "rsi14": _num(pick.get("rsi14"), 1),
        "momentum5": _num(pick.get("momentum5")),
        "momentum20": _num(pick.get("momentum20")),
        "momentum60": _num(pick.get("momentum60")),
        "max_drawdown_20": _num(pick.get("max_drawdown_20")),
        "consecutive_up": pick.get("consecutive_up"),
        "golden_crosses": pick.get("golden_crosses"),
    }
    item["cot_markdown"] = _build_summary(item)
    return item


def _empty_data() -> Dict[str, List[Dict[str, Any]]]:
    return {key: [] for key in CATEGORIES}


@router.get("/recommendations")
async def get_robot_recommendations() -> Dict[str, Any]:
    """返回真实扫描缓存中的三轨精选；无缓存时返回明确空态。"""
    try:
        from src.services.market_scan_service import get_cached_picks, is_scanning

        scanning = is_scanning()
        cached = get_cached_picks()
    except Exception as exc:  # noqa: BLE001 - 扫描缓存读取失败不阻塞页面
        logger.warning("[robot] 读取扫描缓存失败: %s", exc)
        return {
            "status": "empty",
            "data": _empty_data(),
            "meta": {"date": "", "scanned_at": "", "total_scanned": 0, "total_passed": 0},
            "scanning": False,
            "message": "读取扫描缓存失败，请稍后重试。",
        }

    data = _empty_data()
    for key, category_name in CATEGORIES.items():
        for pick in cached.get(key, []) if cached else []:
            item = _build_item(pick, category_name)
            if item:
                data[key].append(item)

    meta = {
        "date": (cached or {}).get("date", ""),
        "scanned_at": (cached or {}).get("scanned_at", ""),
        "total_scanned": (cached or {}).get("total_scanned", 0),
        "total_passed": (cached or {}).get("total_passed", 0),
    }
    total = sum(len(items) for items in data.values())

    if total > 0:
        message = f"已加载 {meta['date'] or '最近一次'} 全市场扫描结果，共 {total} 只标的。"
        if scanning:
            message += "后台扫描仍在进行，完成后可刷新。"
        return {
            "status": "success",
            "data": data,
            "meta": meta,
            "scanning": scanning,
            "message": message,
        }

    message = "全市场扫描进行中（约 3-5 分钟），完成后会自动刷新。" if scanning else "暂无真实扫描结果，请先启动全市场扫描。"
    return {
        "status": "empty",
        "data": data,
        "meta": meta,
        "scanning": scanning,
        "message": message,
    }
