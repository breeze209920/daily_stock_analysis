"""个股估值（市盈率 TTM）按需查询。

数据源：东方财富 push2 单股行情接口。字段口径经真值对齐校验（2026-11-05）：
  · ``f164`` 市盈率(TTM/滚动) —— 科翔股份 300903 = 279.41，与行情终端「市盈(TTM) 279.42」一致
  · ``f163`` 市盈率(静态)     —— 300903 = -133.38（上年报亏损），**不能当作 TTM**
  · ``f162`` 市盈率(动态)
  · ``f167`` 市净率

「亏损」只由 TTM 为负触发；静态/动态为负不代表 TTM 亏损（300903 即静态亏损、TTM 盈利）。

只支持 6 位 A 股代码（沪深京）；港股/美股等市场该接口口径不统一，直接返回 ``None``。
查询结果进程内缓存 5 分钟，避免中控台切换个股时重复打上游；上游失败不抛异常，
返回全空字段，由前端自行隐藏。
"""

from __future__ import annotations

import json
import logging
import threading
import time
import urllib.request
from datetime import datetime
from typing import Any, Dict, Optional

from data_provider.base import normalize_stock_code

logger = logging.getLogger(__name__)

CACHE_TTL_SECONDS = 300.0
_cache: Dict[str, tuple[float, Dict[str, Any]]] = {}
_cache_lock = threading.Lock()


def _secid(code: str) -> Optional[str]:
    """6 位 A 股代码 → 东财 secid；非 A 股返回 ``None``。"""
    if len(code) != 6 or not code.isdigit():
        return None
    # 920 段属于北交所，必须放在 ``9`` 之前，否则会被误判为沪市 B 股
    if code.startswith("920"):
        return f"0.{code}"
    if code.startswith(("6", "9")):
        return f"1.{code}"
    if code.startswith(("0", "2", "3", "4", "8")):
        return f"0.{code}"
    return None


def _num(value: Any) -> Optional[float]:
    if value is None or value == "" or value == "-":
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed == parsed else None  # 排除 NaN


def _parse_payload(code: str, payload: Any) -> Dict[str, Any]:
    data = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(data, dict):
        data = {}
    pe_ttm = _num(data.get("f164"))
    return {
        "stock_code": code,
        "pe_ttm": pe_ttm,
        "pe_static": _num(data.get("f163")),
        "pe_dynamic": _num(data.get("f162")),
        "pb": _num(data.get("f167")),
        # 亏损判定只看 TTM：静态 PE 为负不能推断 TTM 亏损
        "is_loss": pe_ttm is not None and pe_ttm < 0,
        "source": "eastmoney",
        "as_of": datetime.now().astimezone().isoformat(timespec="seconds"),
    }


def fetch_valuation(stock_code: str) -> Optional[Dict[str, Any]]:
    """按代码取个股估值；不支持的代码返回 ``None``，上游失败返回全空字段。"""
    code = normalize_stock_code(stock_code or "")
    secid = _secid(code)
    if secid is None:
        return None

    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get(code)
        if hit is not None and now - hit[0] < CACHE_TTL_SECONDS:
            return dict(hit[1])

    url = (
        "https://push2.eastmoney.com/api/qt/stock/get"
        f"?secid={secid}&ut=fa5fd1943c7b386f172d6893dbfba10b&invt=2&fltt=2"
        "&fields=f162,f163,f164,f167"
    )
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        raw = urllib.request.urlopen(request, timeout=6).read().decode("utf-8", "ignore")
        payload = json.loads(raw)
    except Exception as exc:  # noqa: BLE001 - 估值为可选增强，失败如实留空
        logger.info("[StockValuation] 东财估值查询失败 %s: %s", code, exc)
        payload = {}

    result = _parse_payload(code, payload)
    with _cache_lock:
        _cache[code] = (time.monotonic(), dict(result))
        if len(_cache) > 2000:
            for key in list(_cache.keys())[:400]:
                _cache.pop(key, None)
    return result
