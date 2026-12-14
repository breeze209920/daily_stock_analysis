# -*- coding: utf-8 -*-
"""
===================================
K线引擎信号批量服务（盯盘/做T卡片）
===================================

职责：
1. 批量计算 KLinePredictor v3.x 引擎评分（score/action/bias/confidence/支撑压力）
2. 内存 TTL 缓存（10 分钟），避免盯盘轮询打爆数据源
3. 单只失败返回 available=False，不阻断整批

调用方：GET /api/v1/stocks/engine-signals（做T/盯盘卡片引擎评分列）
"""

import concurrent.futures
import logging
import os
import threading
import time
from datetime import datetime
from threading import RLock
from typing import Any, Dict, List, Optional, Tuple

from src.services.batch_singleflight import BatchSingleFlight

logger = logging.getLogger(__name__)

# 引擎评分缓存 TTL（秒）：与前端盯盘卡片刷新节奏对齐
CACHE_TTL_SECONDS = 600.0
CACHE_MAX_ENTRIES = 500
# 日线获取自然日跨度：KLinePredictor 需 ≥30 根日线，120 自然日覆盖节假日停牌
DAILY_FETCH_DAYS = 120
# 批量计算并发度：K线拉取为 I/O 密集（HTTP），适度并发显著降低冷缓存延迟
BATCH_MAX_WORKERS = 6
# 单次批量请求的墙钟预算：到点先返回已完成部分，其余标 pending（见 get_signals）。
BATCH_TIMEOUT_SECONDS = float(os.getenv("STOCK_BATCH_ENRICH_TIMEOUT", "8") or 8)

_ACTION_LABELS = {
    "strong_buy": "强买",
    "buy": "买入",
    "hold": "持有",
    "watch": "观望",
    "reduce": "减仓",
    "sell": "卖出",
    "strong_sell": "强卖",
}


class EngineSignalService:
    """批量引擎信号计算服务（带内存 TTL 缓存）。"""

    def __init__(self, cache_ttl: float = CACHE_TTL_SECONDS):
        self.cache_ttl = cache_ttl
        self._cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
        self._lock = RLock()
        self._inflight: Dict[str, Any] = {}
        self._predictor = None
        self._medium_predictor = None
        self._batch_flight = BatchSingleFlight("EngineSignal")

    def _get_predictor(self) -> Any:
        """延迟加载 KLinePredictor，避免无谓 import 开销。"""
        if self._predictor is None:
            from src.core.kline_predictor import KLinePredictor

            self._predictor = KLinePredictor(rr_threshold=1.5)
        return self._predictor

    def _get_medium_predictor(self) -> Any:
        """中期（5 日口径）预测器：叠加滚动窗口权重校准的 5d 步进。

        无校准落地时 5d 调整为 {} → 与短期评分一致；有落地时仅
        candle_bias / weekly / macd2d 三维度有界叠加，可解释、可回滚。
        """
        if self._medium_predictor is None:
            from src.core.kline_predictor import KLinePredictor
            from src.services.weight_calibration_service import load_calibration

            self._medium_predictor = KLinePredictor(
                rr_threshold=1.5,
                weight_adjustments=dict(load_calibration().get("5d") or {}),
            )
        return self._medium_predictor

    @staticmethod
    def _fetch_daily_df(code: str) -> Tuple[Any, str]:
        """通过 DataFetcherManager 获取日线 DataFrame 与数据源名。"""
        from data_provider.base import DataFetcherManager

        manager = DataFetcherManager()
        return manager.get_daily_data(code, days=DAILY_FETCH_DAYS)

    @staticmethod
    def _to_item(code: str, result: Dict[str, Any], medium_result: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """将 evaluate_signal 结果映射为对外信号项（camel/snake 对齐前端）。"""
        action = str(result.get("action") or "hold")
        weekly = result.get("weekly") or {}
        medium = medium_result or {}
        metrics = result.get("metrics") or {}
        score = result.get("score")
        medium_score = medium.get("score")
        if medium_score is None:
            medium_score = score
        return {
            "stock_code": code,
            "available": True,
            "score": round(float(score if score is not None else 50.0), 1),
            "confidence": round(float(result.get("confidence") or 0.0), 1),
            "bias": result.get("bias") or "中性",
            "action": action,
            "action_label": _ACTION_LABELS.get(action, "持有"),
            "reason": result.get("reason") or "",
            "price": round(float(metrics.get("close")), 2) if metrics.get("close") is not None else None,
            "stop_loss": result.get("stop_loss"),
            "target_price": result.get("target_price"),
            "rr_ratio": result.get("rr_ratio"),
            "support_levels": [float(x) for x in (result.get("support_levels") or [])],
            "resistance_levels": [float(x) for x in (result.get("resistance_levels") or [])],
            "weekly_trend": weekly.get("trend"),
            # 中期（5 日口径）：同一引擎叠加 5d 校准步进重算，无落地时与短期一致
            "medium_score": round(float(medium_score if medium_score is not None else 50.0), 1),
            "medium_bias": medium.get("bias") or result.get("bias") or "中性",
            "medium_adjustments": dict((medium.get("metrics") or {}).get("weight_adjustments") or {}),
            "error": None,
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }

    @staticmethod
    def _empty_item(code: str, error: str) -> Dict[str, Any]:
        return {
            "stock_code": code,
            "available": False,
            "score": None,
            "confidence": None,
            "bias": None,
            "action": None,
            "action_label": None,
            "reason": None,
            "price": None,
            "stop_loss": None,
            "target_price": None,
            "rr_ratio": None,
            "support_levels": [],
            "resistance_levels": [],
            "weekly_trend": None,
            "medium_score": None,
            "medium_bias": None,
            "medium_adjustments": {},
            "error": error[:160],
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }

    def _store(self, code: str, item: Dict[str, Any]) -> None:
        with self._lock:
            if len(self._cache) >= CACHE_MAX_ENTRIES:
                # 淘汰最旧一半以控制内存
                sorted_keys = sorted(self._cache.keys(), key=lambda k: self._cache[k][0])
                for k in sorted_keys[: max(1, len(sorted_keys) // 2)]:
                    del self._cache[k]
            self._cache[code] = (time.time(), dict(item))

    def _compute_signal(self, code: str) -> Dict[str, Any]:
        """真实计算（不含缓存与并发合并，由 get_signal 单飞保护）。"""
        try:
            df, _source = self._fetch_daily_df(code)
            if df is None or len(df) < 30:
                raise ValueError("日线样本不足（<30 根），无法计算引擎信号")
            result = self._get_predictor().evaluate_signal(df)
            medium_result = self._get_medium_predictor().evaluate_signal(df)
            item = self._to_item(code, result, medium_result)
        except Exception as exc:  # noqa: BLE001 - 单只失败不阻断整批
            logger.warning("[EngineSignal] %s 引擎信号计算失败: %s", code, exc)
            item = self._empty_item(code, str(exc))
        self._store(code, item)
        return dict(item)

    def get_signal(self, code: str) -> Dict[str, Any]:
        """计算单只引擎信号（命中缓存直接返回；同一代码并发请求合并为一次计算）。"""
        while True:
            with self._lock:
                entry = self._cache.get(code)
                if entry and time.time() - entry[0] < self.cache_ttl:
                    return dict(entry[1])
                inflight_event = self._inflight.get(code)
                if inflight_event is None:
                    event = threading.Event()
                    self._inflight[code] = event
                    break
            # 已有线程正在计算同一代码：等待其完成，避免重复拉取上游数据
            inflight_event.wait(timeout=60.0)
            with self._lock:
                entry = self._cache.get(code)
                if entry and time.time() - entry[0] < self.cache_ttl:
                    return dict(entry[1])
                # 等待超时或计算失败未写缓存：接管重算（仅当仍指向同一事件，避免误删新接管者）
                if self._inflight.get(code) is inflight_event:
                    self._inflight.pop(code, None)
        try:
            return self._compute_signal(code)
        finally:
            with self._lock:
                if self._inflight.get(code) is event:
                    self._inflight.pop(code, None)
                event.set()

    def get_signals(self, codes: List[str]) -> List[Dict[str, Any]]:
        """批量计算（并发拉取+计算，单只失败自动降级为 available=False）。

        相同批次的并发请求（前端 pending 重试）合并为一次计算：只有首个请求开启
        executor，其余等待并复用同一结果，避免重试风暴重复拉取同一批日线。
        """
        if len(codes) <= 1:
            return [self.get_signal(c) for c in codes]
        # 预热预测器：并发首轮避免重复构建（构建较重，且非线程安全）
        self._get_predictor()
        self._get_medium_predictor()
        unique_codes = list(dict.fromkeys(c.strip() for c in codes if c.strip()))
        if not unique_codes:
            return []
        computed = self._batch_flight.run(
            tuple(unique_codes),
            lambda: self._compute_signals(unique_codes),
            timeout=BATCH_TIMEOUT_SECONDS + 5,
        )
        # 保持原契约：返回长度与顺序逐条对齐入参（含重复代码）。
        by_code = dict(zip(unique_codes, computed, strict=False))
        return [by_code.get(str(c).strip()) or self._empty_item(c, "计算失败") for c in codes]

    def _compute_signals(self, codes: List[str]) -> List[Dict[str, Any]]:
        workers = min(BATCH_MAX_WORKERS, max(1, len(codes)))
        # 显式 executor + 墙钟预算：到点先返回已完成部分，其余标 pending。
        # 原先 pool.map 会一直等到最慢的一只，实测可到 35s，占满同步线程槽位。
        executor = concurrent.futures.ThreadPoolExecutor(max_workers=workers)
        future_to_code = {executor.submit(self.get_signal, code): code for code in codes}
        results: Dict[str, Dict[str, Any]] = {}
        pending_codes = set(codes)
        try:
            deadline = time.monotonic() + BATCH_TIMEOUT_SECONDS
            try:
                for future in concurrent.futures.as_completed(
                    future_to_code, timeout=max(0.1, deadline - time.monotonic())
                ):
                    code = future_to_code[future]
                    pending_codes.discard(code)
                    try:
                        results[code] = future.result()
                    except Exception as exc:  # noqa: BLE001 - 单只失败不阻断整批
                        logger.warning("[EngineSignal] %s 计算失败: %s", code, exc)
                        results[code] = self._empty_item(code, str(exc))
            except concurrent.futures.TimeoutError:
                logger.info(
                    "[EngineSignal] 批量 %.1fs 预算用尽，先返回已完成 %d/%d，其余标 pending",
                    BATCH_TIMEOUT_SECONDS,
                    len(codes) - len(pending_codes),
                    len(codes),
                )
            for code in pending_codes:
                item = self._empty_item(code, "计算中，稍后自动刷新")
                item["pending"] = True
                results[code] = item
        finally:
            executor.shutdown(wait=False)
        return [results.get(code) or self._empty_item(code, "计算失败") for code in codes]

    def invalidate(self, code: Optional[str] = None) -> None:
        """清除缓存（code=None 时全清）。"""
        with self._lock:
            if code is None:
                self._cache.clear()
            else:
                self._cache.pop(code, None)


_instance: Optional[EngineSignalService] = None


def get_instance() -> EngineSignalService:
    """模块级单例：缓存与预测器跨请求复用，避免每次轮询冷缓存重建。"""
    global _instance
    if _instance is None:
        _instance = EngineSignalService()
    return _instance
