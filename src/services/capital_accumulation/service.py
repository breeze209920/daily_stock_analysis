# -*- coding: utf-8 -*-
"""主力吸筹监测服务：数据装载 → 识别 → 进程内缓存。

服务是只读的，不做后台轮询；前端按需拉取并对同股同步轮询即可获得盘中增量。
"""

from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from typing import Any, Callable, Dict, Optional, Tuple

from src.services.capital_accumulation.config import AccumulationConfig, load_config
from src.services.capital_accumulation.data import load_daily_bars
from src.services.capital_accumulation.engine import detect

logger = logging.getLogger(__name__)

_SERVICE: Optional["CapitalAccumulationService"] = None
_SERVICE_LOCK = threading.Lock()

Loader = Callable[..., Tuple[list, str]]


def _iso_now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


class CapitalAccumulationService:
    def __init__(
        self,
        config: Optional[AccumulationConfig] = None,
        *,
        loader: Optional[Loader] = None,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.config = config or load_config()
        self.loader = loader or load_daily_bars
        self.clock = clock
        self._cache: Dict[Tuple[str, int, bool], Tuple[float, Dict[str, Any]]] = {}
        self._lock = threading.RLock()

    def analyze(
        self,
        stock_code: str,
        *,
        limit: Optional[int] = None,
        include_realtime: Optional[bool] = None,
        refresh: bool = False,
    ) -> Dict[str, Any]:
        from data_provider.base import canonical_stock_code

        code = canonical_stock_code(stock_code)
        bars_limit = int(limit or self.config.lookback_bars)
        realtime = self.config.merge_realtime if include_realtime is None else include_realtime
        key = (code, bars_limit, bool(realtime))

        now = self.clock()
        if not refresh:
            with self._lock:
                entry = self._cache.get(key)
                if entry and now - entry[0] <= self.config.cache_ttl_s:
                    return entry[1]

        bars, source = self.loader(
            code,
            limit=bars_limit,
            include_realtime=bool(realtime),
            min_bars=self.config.min_bars,
        )
        result = detect(bars, self.config)
        payload: Dict[str, Any] = {
            "stock_code": code,
            "generated_at": _iso_now(),
            "data_source": source,
            "bars_used": result.get("bars_used", 0),
            "latest_date": result.get("latest_date"),
            "data_quality": result.get("data_quality"),
            "zones": result.get("zones", []),
            "active_zone": result.get("active_zone"),
            "early_signal": result.get("early_signal"),
            "stats": result.get("stats", {}),
            "config": {
                "enter_score": self.config.enter_score,
                "exit_score": self.config.exit_score,
                "min_duration": self.config.min_duration,
                "forward_bars": self.config.forward_bars,
            },
        }
        with self._lock:
            if len(self._cache) >= 256:
                self._cache.clear()
            self._cache[key] = (now, payload)
        return payload

    def clear_cache(self) -> None:
        with self._lock:
            self._cache.clear()


def get_service() -> CapitalAccumulationService:
    global _SERVICE
    if _SERVICE is None:
        with _SERVICE_LOCK:
            if _SERVICE is None:
                _SERVICE = CapitalAccumulationService()
    return _SERVICE


def reset_service_for_tests(service: Optional[CapitalAccumulationService] = None) -> None:
    global _SERVICE
    with _SERVICE_LOCK:
        _SERVICE = service
