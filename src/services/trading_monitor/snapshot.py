# -*- coding: utf-8 -*-
"""全市场实时快照：复用仓库既有的腾讯多标的行情接口。

为什么不用「逐只 ``get_realtime_quote``」：全市场 5000+ 只逐只外呼，1 秒内根本跑不完，
还会把数据源限流打满。腾讯接口本身支持一次带多个 symbol（``q=sh600519,sz000001``），
这里按分片并发拉取，并对每个分片做独立超时 —— 单个分片失败只丢该分片，
不影响其余分片，也不会让监控线程异常退出。

字段映射直接复用 ``data_provider/akshare_fetcher.py`` 里的 ``_build_tencent_realtime_quote``，
避免监控侧再写一套解析口径（两套口径漂移是这类行情模块最常见的坑）。
"""

from __future__ import annotations

import logging
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional

logger = logging.getLogger(__name__)


@dataclass
class MarketSnapshot:
    quotes: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    fetched_at: float = 0.0
    elapsed_ms: float = 0.0
    chunks: int = 0
    failed_chunks: int = 0
    error: Optional[str] = None

    @property
    def ok(self) -> bool:
        return bool(self.quotes) and self.error is None

    def age_ms(self, now: Optional[float] = None) -> Optional[float]:
        if not self.fetched_at:
            return None
        # 不能用 `now or time.time()`：显式传入的 now=0.0 会被误判为缺失并替换成
        # 当前时间，算出的年龄完全错误。只有 None 才代表「调用方未给时间」。
        base = time.time() if now is None else now
        return max(0.0, (base - self.fetched_at) * 1000.0)


class TencentSnapshotProvider:
    """腾讯多标的批量行情 → 全市场快照。"""

    ENDPOINT = "qt.gtimg.cn/q"

    def __init__(
        self,
        *,
        chunk_size: int = 300,
        max_workers: int = 6,
        timeout_s: float = 2.5,
    ) -> None:
        self.chunk_size = max(1, int(chunk_size))
        self.max_workers = max(1, int(max_workers))
        self.timeout_s = max(0.2, float(timeout_s))
        # 每线程复用一条 HTTP 长连接：全市场 5000+ 只 = 18 个分片，1s 一轮；
        # 逐片新建 TCP 连接（requests.get 默认一次性 Session）会白白多付握手时间。
        self._local = threading.local()

    def _session(self):
        session = getattr(self._local, "session", None)
        if session is None:
            import requests

            session = requests.Session()
            session.headers.update({"Referer": "http://finance.qq.com"})
            self._local.session = session
        return session

    def fetch(self, codes: Iterable[str]) -> MarketSnapshot:
        started = time.time()
        ordered = [str(code).strip() for code in codes if str(code).strip()]
        snapshot = MarketSnapshot()
        if not ordered:
            snapshot.error = "empty_universe"
            snapshot.elapsed_ms = (time.time() - started) * 1000.0
            return snapshot

        chunks = [
            ordered[index:index + self.chunk_size]
            for index in range(0, len(ordered), self.chunk_size)
        ]
        snapshot.chunks = len(chunks)
        first_error: Optional[str] = None

        workers = min(self.max_workers, len(chunks))
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="tm-snapshot") as pool:
            results = pool.map(self._fetch_chunk, chunks)

        for quotes, error in results:
            if quotes:
                snapshot.quotes.update(quotes)
            else:
                snapshot.failed_chunks += 1
                if first_error is None and error:
                    first_error = error

        snapshot.fetched_at = time.time()
        snapshot.elapsed_ms = (snapshot.fetched_at - started) * 1000.0
        if not snapshot.quotes:
            snapshot.error = first_error or "snapshot_empty"
        elif snapshot.failed_chunks:
            # 部分分片失败：保留成功部分，但把失败事实透出，避免被当成「全市场都平」
            snapshot.error = None
            logger.warning(
                "[TradingMonitor] 快照分片部分失败：%d/%d 片，首条错误=%s",
                snapshot.failed_chunks,
                len(chunks),
                first_error,
            )
        return snapshot

    def _fetch_chunk(self, codes: List[str]) -> tuple:
        from data_provider.akshare_fetcher import (
            USER_AGENTS,
            _build_tencent_realtime_quote,
            _to_sina_tx_symbol,
        )

        symbol_to_code = {_to_sina_tx_symbol(code): code for code in codes}
        url = f"http://{self.ENDPOINT}={','.join(symbol_to_code)}"
        try:
            headers = {"User-Agent": random.choice(USER_AGENTS)}
            response = self._session().get(url, headers=headers, timeout=self.timeout_s)
            response.encoding = "gbk"
            if response.status_code != 200:
                return {}, f"http_{response.status_code}"
            content = (response.text or "").strip()
            if not content:
                return {}, "empty_response"
        except Exception as exc:  # noqa: BLE001 - 单分片失败不阻断其余分片
            return {}, f"{type(exc).__name__}: {exc}"

        quotes: Dict[str, Dict[str, Any]] = {}
        for segment in content.replace("\n", ";").split(";"):
            segment = segment.strip()
            if not segment.startswith("v_") or '="' not in segment:
                continue
            symbol, _, payload = segment.partition("=")
            data_str = payload.strip().strip('"')
            if not data_str:
                continue
            fields = data_str.split("~")
            if len(fields) < 45:
                continue
            code = symbol_to_code.get(symbol[2:])
            if code is None:
                continue
            quote = _build_tencent_realtime_quote(code, data_str)
            if quote is None or quote.price is None:
                continue
            quotes[code] = {
                "name": quote.name or "",
                "open": quote.open_price,
                "high": quote.high,
                "low": quote.low,
                "price": quote.price,
                "pre_close": quote.pre_close,
                "change_pct": quote.change_pct,
                "quote_time": fields[30] if len(fields) > 30 else "",
            }
        return quotes, None
