# -*- coding: utf-8 -*-
"""zzshare 复盘数据适配（可选增强）：涨停池 + 同花顺热股。

定位：既有复盘链路（东财 akshare / tushare）的**降级补充**，不替换主链路。
- 涨停池：`uplimit_stocks` → 映射为东财涨停池的中文列，供 `ShortTermSentimentFetcher`
  在 akshare 为空时兜底；
- 热股：`ths_hot_top` → 映射为 tushare `ths_hot` 字段，供 `DataSourceManager` 兜底。

开关：`ZZSHARE_REVIEW_ENABLED`（默认启用）；SDK 未安装或任意调用失败均静默返回空。
"""

from __future__ import annotations

import logging
import os
import re
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

from .zzshare_fetcher import _get_api, _to_ts_code

logger = logging.getLogger(__name__)

_DISABLED_VALUES = {"0", "false", "no", "off"}
_YI = 1e8
_DESC_PATTERN = re.compile(r"(\d+)\s*天\s*(\d+)\s*板")


def is_enabled() -> bool:
    """是否启用 zzshare 复盘补充源（默认启用，可通过环境变量关闭）。"""
    return (os.getenv("ZZSHARE_REVIEW_ENABLED") or "1").strip().lower() not in _DISABLED_VALUES


def _api():
    if not is_enabled():
        return None
    return _get_api((os.getenv("ZZSHARE_TOKEN") or "").strip())


def _call(fn, *args, **kwargs) -> Any:
    """带超时的守护线程调用，失败返回 None（复盘链路必须 fail-open）。"""
    try:
        from .short_term_sentiment_fetcher import _call_with_deadline

        return _call_with_deadline(fn, *args, **kwargs)
    except Exception as exc:  # noqa: BLE001 - 补充源失败不影响主链路
        logger.info("[zzshare-review] 调用失败: %s", exc)
        return None


def _yi(value: Any) -> Optional[float]:
    """亿 → 元；空值/异常返回 None。"""
    try:
        if value is None or value == "":
            return None
        return round(float(value) * _YI, 2)
    except (TypeError, ValueError):
        return None


def _float(value: Any) -> Optional[float]:
    try:
        if value is None or value == "":
            return None
        return float(value)
    except (TypeError, ValueError):
        return None


def _seal_time(value: Any) -> str:
    """统一为东财风格的 HH:MM（上游已是 09:30 时原样返回）。"""
    text = str(value or "").strip()
    if not text:
        return ""
    if text.isdigit() and len(text) <= 4:
        text = text.zfill(4)
        return f"{text[:2]}:{text[2:]}"
    return text[:5]


def _snapshot_key(rec: Dict[str, Any]) -> Tuple[float, int]:
    """盘中快照新旧排序键：成交额单调递增，其次按自增 id 兜底。"""
    return (_float(rec.get("amount")) or 0.0, int(_float(rec.get("id")) or 0))


def fetch_limit_up_pool(date: str) -> pd.DataFrame:
    """涨停池（zzshare uplimit_stocks）→ 东财涨停池同构 DataFrame。

    上游返回的是**盘中逐条快照**（同一代码重复多条），此处按代码去重只保留
    最新快照（成交额最大），口径与东财涨停池一致（一天一股一条）。

    只输出上游确实提供的列：缺 所属行业 / 涨跌幅 / 炸板次数 时直接省略，
    下游 `ShortTermReviewService` 均按列存在性做保护，不会 KeyError。
    """
    api = _api()
    if api is None:
        return pd.DataFrame()
    records = _call(api.uplimit_stocks, date1=date)
    if not isinstance(records, list) or not records:
        return pd.DataFrame()

    latest: Dict[str, Dict[str, Any]] = {}
    for rec in records:
        code = str(rec.get("stock_code") or "").strip()
        if not code:
            continue
        prev = latest.get(code)
        if prev is None or _snapshot_key(rec) > _snapshot_key(prev):
            latest[code] = rec

    rows: List[Dict[str, Any]] = []
    for code, rec in latest.items():
        seal_amount = _yi(rec.get("fd_close"))
        if seal_amount is None:
            seal_amount = _yi(rec.get("fd_max"))
        desc = str(rec.get("up_limit_desc") or "")
        first_time = _seal_time(rec.get("up_limit_time"))
        rows.append({
            "代码": code.zfill(6),
            "名称": str(rec.get("stock_name") or ""),
            "连板数": int(_float(rec.get("up_limit_keep_times")) or 1),
            "涨停统计": desc,
            "封板资金": seal_amount,
            "流通市值": _yi(rec.get("market_c_c") or rec.get("market_c")),
            "成交额": _yi(rec.get("amount")),
            "首次封板时间": first_time,
            # 上游只有首次封板时间，末封时间同值：不虚构二次回封，炸板次数留空。
            "最后封板时间": first_time,
        })
    if not rows:
        return pd.DataFrame()
    logger.info("[zzshare-review] 涨停池兜底 %d 只（date=%s）", len(rows), date)
    return pd.DataFrame(rows)


def fetch_limit_step(trade_date: str) -> List[Dict[str, Any]]:
    """连板天梯（映射为 tushare limit_step 字段），供热股/连板采集兜底。"""
    frame = fetch_limit_up_pool(trade_date)
    if frame.empty:
        return []
    ordered = frame.sort_values(
        by=["连板数", "封板资金"], ascending=[False, False], na_position="last",
    )
    result: List[Dict[str, Any]] = []
    for idx, (_, row) in enumerate(ordered.iterrows(), start=1):
        match = _DESC_PATTERN.search(str(row.get("涨停统计") or ""))
        m_days_total = int(match.group(1)) if match else None
        m_days = int(match.group(2)) if match else None
        result.append({
            "trade_date": trade_date,
            "ts_code": _to_ts_code(str(row["代码"])),
            "name": str(row.get("名称") or ""),
            "close": None,
            "pct_chg": None,
            "step": int(row.get("连板数") or 1),
            "m_days": m_days,
            "m_days_total": m_days_total,
            "rank": idx,
        })
    return result


def fetch_ths_hot(date: str, top_n: int = 100) -> List[Dict[str, Any]]:
    """同花顺热股（zzshare ths_hot_top）→ tushare ths_hot 字段列表。"""
    api = _api()
    if api is None:
        return []
    records = _call(api.ths_hot_top, date1=date, top_n=int(top_n))
    if not isinstance(records, list) or not records:
        return []

    result: List[Dict[str, Any]] = []
    for rec in records:
        ts_code = _to_ts_code(str(rec.get("symbol_code") or ""))
        if not ts_code:
            continue
        result.append({
            "trade_date": date,
            "ts_code": ts_code,
            "name": str(rec.get("symbol_name") or ""),
            "rank": int(_float(rec.get("rank")) or 0),
            # 上游只提供排名，不提供热度数值：保留 None，避免伪造热度。
            "hot": None,
            "pct_change": _float(rec.get("last_pct")),
            "close": _float(rec.get("last_price")),
        })
    if result:
        logger.info("[zzshare-review] 热股兜底 %d 只（date=%s）", len(result), date)
    return result
