# -*- coding: utf-8 -*-
"""zzshare 实时行情批量适配（可选增强数据源）。

定位：A 股批量快照的**增量**来源，不替代既有腾讯多 symbol 链路。
- 通过 `REALTIME_SOURCE_PRIORITY` 中包含 `zzshare` 启用；缺省不启用，行为与旧版一致。
- SDK 未安装、未配置可用额度、限频或网络失败时返回空映射，由调用方回退既有链路。
- `ZZSHARE_TOKEN` 可选：匿名 rt_k 约 1 次/分钟，配 Token 后频率更高（官网免费申请）。

批量语义与 `AkshareFetcher.get_realtime_quotes_batch` 对齐：
返回 ``{规范化代码: UnifiedRealtimeQuote}``，缺失代码由调用方逐只/他源兜底，本模块不抛异常。
"""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Dict, List, Optional

from .realtime_types import RealtimeSource, UnifiedRealtimeQuote, safe_float, safe_int

logger = logging.getLogger(__name__)

# 单次批量合并的代码数上限：rt_k 支持逗号多代码，控制 URL 长度与响应体积。
_BATCH_CHUNK_SIZE = 200
# 匿名 rt_k 限频约 1 次/分钟：无 Token 时本地自限频，避免无效外呼触发远端 429。
_ANON_MIN_INTERVAL_SECONDS = 61.0

_api_lock = threading.Lock()
_api_instance = None
_last_anonymous_call = 0.0


def _to_ts_code(code: str) -> Optional[str]:
    """规范化代码（600519 / SH600519）→ zzshare ts_code（600519.SH）。"""
    raw = (code or "").strip().upper()
    if not raw:
        return None
    if raw.endswith((".SH", ".SZ", ".BJ")):
        return raw
    prefix = raw[:2] if raw[:2] in {"SH", "SZ", "BJ"} else ""
    digits = raw[2:] if prefix else raw
    if not (digits.isdigit() and len(digits) == 6):
        return None
    if prefix:
        return f"{digits}.{prefix}"
    if digits.startswith("6"):
        return f"{digits}.SH"
    if digits.startswith(("0", "3")):
        return f"{digits}.SZ"
    if digits.startswith(("4", "8", "92")):
        return f"{digits}.BJ"
    return f"{digits}.SH"


def _get_api(token: str):
    """复用 DataApi 实例（连接池），进程内单例；构造失败返回 None。"""
    global _api_instance
    with _api_lock:
        if _api_instance is not None:
            return _api_instance
        try:
            from zzshare.client import DataApi

            _api_instance = DataApi(token=token or None)
        except ImportError:
            logger.debug("[zzshare] SDK 未安装，跳过批量快照（pip install zzshare 可启用）")
            return None
        except Exception as exc:  # noqa: BLE001 - 初始化失败按不可用处理
            logger.debug("[zzshare] DataApi 初始化失败: %s", exc)
            return None
        return _api_instance


def get_realtime_quotes_batch(stock_codes: List[str]) -> Dict[str, UnifiedRealtimeQuote]:
    """zzshare rt_k 批量快照：一次请求合并多只 A 股，失败静默返回已解析子集。"""
    result: Dict[str, UnifiedRealtimeQuote] = {}
    code_map: Dict[str, str] = {}
    for raw in stock_codes or []:
        ts_code = _to_ts_code(raw)
        if ts_code:
            code_map[ts_code] = raw.strip()
    if not code_map:
        return result

    token = (os.getenv("ZZSHARE_TOKEN") or "").strip()
    api = _get_api(token)
    if api is None:
        return result

    global _last_anonymous_call
    ts_codes = sorted(code_map)
    for start in range(0, len(ts_codes), _BATCH_CHUNK_SIZE):
        chunk = ts_codes[start:start + _BATCH_CHUNK_SIZE]
        if not token:
            # 匿名额度稀缺：距上次调用不足一个限频窗口时直接跳过，交由其他源兜底。
            elapsed = time.monotonic() - _last_anonymous_call
            if elapsed < _ANON_MIN_INTERVAL_SECONDS:
                logger.debug("[zzshare] 匿名单批限频自约束，跳过本次批量（%.0fs 后可重试）",
                             _ANON_MIN_INTERVAL_SECONDS - elapsed)
                break
        try:
            frame = api.rt_k(ts_code=",".join(chunk))
        except Exception as exc:  # noqa: BLE001 - 限频/网络失败均回退既有链路
            logger.info("[zzshare] 批量快照失败（%d 只）: %s", len(chunk), exc)
            continue
        finally:
            if not token:
                _last_anonymous_call = time.monotonic()

        records = [] if frame is None else frame.to_dict("records")
        for record in records:
            ts_code = str(record.get("ts_code") or "").upper()
            code = code_map.get(ts_code)
            if not code:
                continue
            price = safe_float(record.get("close"))
            pre_close = safe_float(record.get("pre_close"))
            if price is None or price <= 0:
                continue
            change_pct = None
            change_amount = None
            if pre_close and pre_close > 0:
                change_amount = round(price - pre_close, 4)
                change_pct = round(change_amount / pre_close * 100.0, 4)
            result[code] = UnifiedRealtimeQuote(
                code=code,
                name=str(record.get("name") or ""),
                source=RealtimeSource.ZZSHARE,
                price=price,
                change_pct=change_pct,
                change_amount=change_amount,
                volume=safe_int(record.get("vol")),
                amount=safe_float(record.get("amount")),
                open_price=safe_float(record.get("open")),
                high=safe_float(record.get("high")),
                low=safe_float(record.get("low")),
                pre_close=pre_close,
                market="cn",
                currency="CNY",
            )
        logger.info("[zzshare] 批量快照 %d 只，解析成功累计 %d", len(chunk), len(result))
    return result
