# -*- coding: utf-8 -*-
"""
================================================================
多级与同级并行计算调度器 (Batch Engine Parallel Scheduler)
================================================================

职责：
1. 标的级同级并发 (Peer Stock Concurrency)：支持多标的并行异步拉取与计算，故障安全隔离。
2. 多级流水线贯通 (Multi-level Pipeline)：串联 数据 -> 因子 -> 预测 -> 聚合 -> 研报 生成完整本地闭环。
3. 纯本地高性能执行：完全离线化，单标的全流程毫秒级完成。
"""

import concurrent.futures
import logging
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

import pandas as pd

from data_provider.base import DataFetcherManager
from src.core.factors.base import merge_factor_payloads
from src.core.factors.factor_cache import default_factor_cache
from src.core.factors.pattern_recognizer import PatternRecognizer
from src.core.factors.trend_factors import TrendFactorProvider
from src.core.factors.volatility_factors import VolatilityFactorProvider
from src.core.factors.volume_price_factors import VolumePriceFactorProvider
from src.core.kline_predictor import KLinePredictor
from src.reports.local_narrative_generator import LocalNarrativeGenerator
from src.services.grid_strategy import GridStrategyService
from src.services.quant.quant_scoring_aggregator import QuantScoringAggregator
from src.stock_analyzer import StockTrendAnalyzer

logger = logging.getLogger(__name__)


class BatchEngineScheduler:
    """批量量化引擎并发调度器。"""

    def __init__(
        self,
        max_workers: int = 6,
        fetch_days: int = 120,
        enable_narrative: bool = True,
        language: str = "zh",
    ):
        self.max_workers = max_workers
        self.fetch_days = fetch_days
        self.enable_narrative = enable_narrative
        self.language = language

        # 核心引擎组件与缓存
        self.fetcher_manager = DataFetcherManager()
        self.trend_analyzer = StockTrendAnalyzer()
        self.trend_factor_provider = TrendFactorProvider()
        self.volatility_factor_provider = VolatilityFactorProvider()
        self.volume_price_factor_provider = VolumePriceFactorProvider()
        self.pattern_recognizer = PatternRecognizer()
        self.kline_predictor = KLinePredictor()
        self.quant_aggregator = QuantScoringAggregator()
        self.grid_service = GridStrategyService()
        self.narrative_generator = LocalNarrativeGenerator(default_language=language)
        self.factor_cache = default_factor_cache

    def process_single_stock(self, code: str, stock_name: Optional[str] = None) -> Dict[str, Any]:
        """
        单只标的多级流水线处理（单标的异常隔离）。
        """
        t0 = time.perf_counter()
        name = stock_name or code

        try:
            # Level 1: 数据摄取
            df, source_name = self.fetcher_manager.get_daily_data(code, days=self.fetch_days)
            if df is None or df.empty or len(df) < 5:
                return {
                    "stock_code": code,
                    "stock_name": name,
                    "available": False,
                    "error": "Insufficient daily data",
                    "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
                }

            # Level 2: 本地多维因子与形态识别计算（LRU 缓存加速）
            trend_result = self.trend_analyzer.analyze(df, code)
            trend_factors = self.factor_cache.get_or_compute(
                "trend", df, self.trend_factor_provider.compute, stock_code=code
            )
            vol_factors = self.factor_cache.get_or_compute(
                "volatility", df, self.volatility_factor_provider.compute, stock_code=code
            )
            vp_factors = self.factor_cache.get_or_compute(
                "volume_price", df, self.volume_price_factor_provider.compute, stock_code=code
            )
            pattern_factors = self.factor_cache.get_or_compute(
                "pattern", df, self.pattern_recognizer.compute, stock_code=code
            )

            factor_metrics = merge_factor_payloads(
                trend_factors, vol_factors, vp_factors, pattern_factors
            )

            # Level 3: KLinePredictor 预测与三情景外推
            kline_result = self.kline_predictor.evaluate_signal(df)

            # Level 4: 量化打分与风控聚合
            quant_res = self.quant_aggregator.calculate_score(
                code=code,
                trend_result=trend_result,
                daily_df=df,
            )

            # Level 5: 日内做T与网格策略档位生成
            cur_price = float(df["close"].iloc[-1]) if not pd.isna(df["close"].iloc[-1]) else 0.0
            grid_strategy = {}
            if cur_price > 0:
                grid_strategy = self.grid_service.generate_grid_strategy(
                    stock_code=code,
                    df=df,
                    current_price=cur_price,
                    total_investment=50000.0,
                )

            # Level 6: 本地确定性研报生成
            narrative = {}
            if self.enable_narrative:
                narrative = self.narrative_generator.generate_narrative(
                    code=code,
                    name=name,
                    trend_result=trend_result,
                    kline_prediction=kline_result,
                    quant_score=quant_res,
                    factor_metrics=factor_metrics,
                    language=self.language,
                )

            elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)

            return {
                "stock_code": code,
                "stock_name": name,
                "available": True,
                "data_source": source_name,
                "trend_result": trend_result,
                "factors": factor_metrics,
                "kline_prediction": kline_result,
                "quant_score_result": quant_res,
                "grid_strategy": grid_strategy,
                "narrative": narrative,
                "elapsed_ms": elapsed_ms,
            }

        except Exception as exc:
            logger.warning("[BatchEngineScheduler] 标的 %s 计算异常: %s", code, exc, exc_info=True)
            return {
                "stock_code": code,
                "stock_name": name,
                "available": False,
                "error": str(exc),
                "elapsed_ms": round((time.perf_counter() - t0) * 1000, 2),
            }

    def process_batch(
        self,
        stocks: List[Tuple[str, str]],
        progress_callback: Optional[Callable[[int, int], None]] = None,
    ) -> Dict[str, Dict[str, Any]]:
        """
        批量并发执行多标的计算（同级并发）。
        Args:
            stocks: [(code, name), ...]
            progress_callback: (completed, total) -> None
        """
        total = len(stocks)
        results: Dict[str, Dict[str, Any]] = {}
        if total == 0:
            return results

        completed_count = 0
        normalized_stocks = [
            (item[0], item[1]) if isinstance(item, (tuple, list)) else (str(item), str(item))
            for item in stocks
        ]

        with concurrent.futures.ThreadPoolExecutor(max_workers=self.max_workers) as executor:
            future_to_code = {
                executor.submit(self.process_single_stock, code, name): code
                for code, name in normalized_stocks
            }

            for future in concurrent.futures.as_completed(future_to_code):
                code = future_to_code[future]
                try:
                    res = future.result()
                    results[code] = res
                except Exception as exc:
                    logger.error("[BatchEngineScheduler] Worker 未捕获异常 %s: %s", code, exc)
                    results[code] = {"stock_code": code, "available": False, "error": str(exc)}
                finally:
                    completed_count += 1
                    if progress_callback:
                        progress_callback(completed_count, total)

        return results
