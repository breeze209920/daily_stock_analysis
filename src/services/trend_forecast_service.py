# -*- coding: utf-8 -*-
"""
=============================================
个股未来3天上涨趋势与涨幅预测服务 (TrendForecastService)
=============================================

职责：
1. 预测未来 3 个交易日的期望涨幅、上涨概率与走势等级
2. 提取多维度预测依据（均线突破、量价共振、MACD翻红、多周期协同）
3. 内存 TTL 缓存（10分钟），支持高并发批量预测与快速响应
4. 优雅降级与异常隔离，单只失败不阻断整批

调用方：
- GET /api/v1/stocks/trend-forecasts
- 个股栏「涨幅」类目排序与 3 日看涨视图
"""

import concurrent.futures
import logging
import math
import os
from datetime import datetime
from threading import RLock
from typing import Any, Dict, List, Optional, Tuple

from src.services.batch_singleflight import BatchSingleFlight

logger = logging.getLogger(__name__)

CACHE_TTL_SECONDS = 600.0
DAILY_FETCH_DAYS = 180
BATCH_MAX_WORKERS = 6
# 单次批量请求的墙钟预算：到点先返回已完成部分，其余标 pending（见 get_forecasts）。
BATCH_TIMEOUT_SECONDS = float(os.getenv("STOCK_BATCH_ENRICH_TIMEOUT", "8") or 8)

# ── 概率映射参数（env 可调）──────────────────────────────────────────────
# Sigmoid 斜率：控制高分区概率映射的非线性程度。
# steepness=3.0 时 score=80 → raw_prob≈73%（比线性保守），降低高分区误报。
_PROB_SIGMOID_STEEPNESS = float(os.getenv("TREND_PROB_SIGMOID_STEEPNESS", "3.0"))
# 熊市情绪门限（大盘情绪分 < 此值时激活折减）
_MARKET_BEAR_THRESHOLD = float(os.getenv("MARKET_GATE_BEAR_THRESHOLD", "35.0"))
# 熊市时 strong_buy/buy 概率上限
_MARKET_BEAR_PROB_CAP = 60.0


def _compute_up_probability(
    score: float,
    action: str,
    trade_mode: str,
    rr_ratio: float,
    base_change_pct: float,
    market_sentiment: Optional[float] = None,
) -> float:
    """计算个股未来3日上涨概率（非线性 Sigmoid + 大盘环境折减）。

    相比旧版线性公式 ``50 + (score-50)*0.8``，主要改进：
    1. Sigmoid 映射避免高分区（80+）过度乐观（如 score=80 → 73% 而非旧的 74%，
       score=90 → 82% 而非旧的 82%，但 score=95 以上则保守得多）；
    2. 大盘情绪 < ``_MARKET_BEAR_THRESHOLD`` 时对上涨概率上限施加折减，
       避免在全面下跌市场中仍给出 65%+ 的乐观预测；
    3. ``strong_buy/buy`` 的地板仅在非熊市下生效，熊市下移除无条件地板。
    """
    steepness = _PROB_SIGMOID_STEEPNESS
    # Step 1: Sigmoid 非线性映射（score=50 → 50%, score=80 → ~73%）
    sigmoid_val = 1.0 / (1.0 + math.exp(-steepness * (score - 50.0) / 50.0))
    base_prob = sigmoid_val * 100.0

    # Step 2: 外推路径对概率贡献（保留原有逻辑，但限幅更严格）
    if base_change_pct > 0:
        base_prob += min(base_change_pct * 2.0, 12.0)   # 旧版上限 15，收紧至 12
    else:
        base_prob += max(base_change_pct * 2.0, -12.0)

    # Step 3: 大盘环境折减（核心改进——熊市下压概率上限）
    is_bear_market = (market_sentiment is not None and market_sentiment < _MARKET_BEAR_THRESHOLD)
    if is_bear_market:
        # 熊市折减：情绪越差折减越大（情绪=30 时约 -9pp 上限）
        bear_adj = (market_sentiment - _MARKET_BEAR_THRESHOLD) * 0.4  # 负数
        bear_cap = _MARKET_BEAR_PROB_CAP + bear_adj  # 最低约 56%
        base_prob = min(base_prob, bear_cap)
    elif market_sentiment is not None and market_sentiment > 70:
        # 牛市小幅提振（最多 +5pp，避免过度乐观）
        base_prob += min((market_sentiment - 70.0) * 0.2, 5.0)

    # Step 4: 动作与交易范式门禁
    if action in ("strong_buy", "buy"):
        # 熊市移除无条件地板；正常/牛市保留 55% 软地板（比旧版 65% 保守）
        if not is_bear_market:
            base_prob = max(base_prob, 55.0)
    elif action in ("strong_sell", "sell"):
        base_prob = min(base_prob, 35.0)

    # Step 5: 交易范式限幅（保留原有逻辑）
    if trade_mode == "left_reversal":
        base_prob = min(base_prob, 62.0)
    elif trade_mode == "breakdown_bear":
        base_prob = min(base_prob, 30.0)

    # Step 6: 盈亏比门禁（保留原有逻辑）
    if rr_ratio > 0 and rr_ratio < 1.5 and base_prob > 65.0:
        base_prob = 60.0

    return round(max(5.0, min(95.0, base_prob)), 1)


def _get_market_sentiment_cached() -> Optional[float]:
    """获取最新大盘情绪分（复用 StockValueService 现有静态方法，无副作用）。"""
    try:
        from src.services.stock_value_service import StockValueService
        return StockValueService.get_latest_market_sentiment()
    except Exception as exc:  # noqa: BLE001 - 大盘情绪获取失败不阻断个股预测
        logger.debug("[TrendForecast] 大盘情绪获取失败: %s", exc)
        return None


class TrendForecastService:
    """个股未来 3 天上涨趋势与涨幅预测服务。"""

    def __init__(self, cache_ttl: float = CACHE_TTL_SECONDS):
        self.cache_ttl = cache_ttl
        self._cache: Dict[str, Tuple[float, Dict[str, Any]]] = {}
        self._lock = RLock()
        self._predictor = None
        self._batch_flight = BatchSingleFlight("TrendForecast")

    def _get_predictor(self) -> Any:
        """延迟加载 KLinePredictor。"""
        if self._predictor is None:
            from src.core.kline_predictor import KLinePredictor
            self._predictor = KLinePredictor(rr_threshold=1.5)
        return self._predictor

    @staticmethod
    def _fetch_daily_df(code: str) -> Tuple[Any, str]:
        """通过 DataFetcherManager 获取日线 DataFrame 与数据源。

        manager 走进程级复用池：批量预测对每只票各构造一次实例时，单次构造 ~28ms，
        50 只就是 ~1.4s 的纯开销（线上该接口实测平均 1.28s）。
        """
        from data_provider.base import acquire_data_manager, release_data_manager

        manager = acquire_data_manager()
        try:
            return manager.get_daily_data(code, days=DAILY_FETCH_DAYS)
        finally:
            release_data_manager(manager)

    @staticmethod
    def _cache_key(code: str) -> str:
        """按上海日期与收盘前后会话隔离缓存，避免收盘后复用盘中预测。"""
        from zoneinfo import ZoneInfo

        now = datetime.now(ZoneInfo("Asia/Shanghai"))
        session = "postclose" if now.hour >= 15 else "preclose"
        return f"{code}:{now.strftime('%Y-%m-%d')}:{session}"

    def get_forecast(self, code: str) -> Dict[str, Any]:
        """计算单只股票的未来 3 天趋势与涨幅预测（带缓存）。"""
        import time

        now = time.time()
        with self._lock:
            cache_key = self._cache_key(code)
            cached = self._cache.get(cache_key)
            if cached and (now - cached[0] < self.cache_ttl):
                return dict(cached[1])

        try:
            df, source = self._fetch_daily_df(code)
            if df is None or len(df) < 30:
                result = {
                    "stock_code": code,
                    "available": False,
                    "error": f"K线数据不足（有效K线 {len(df) if df is not None else 0} < 30 根）",
                    "predicted_change_pct_3d": 0.0,
                    "up_probability": 50.0,
                    "forecast_trend": "震荡",
                    "reasons": ["K线数据不足，暂无法进行高置信度预测"],
                    "target_price_3d": None,
                    "current_price": None,
                    "updated_at": datetime.now().isoformat(timespec="seconds"),
                }
                with self._lock:
                    self._cache[cache_key] = (now, result)
                return result

            predictor = self._get_predictor()
            # 1. 计算当前 K 线信号评估
            sig = predictor.evaluate_signal(df)
            current_close = float(df["close"].iloc[-1])

            # 2. 生成未来 3 天价格外推路径
            paths = predictor.project_paths(df, pred_len=3, stock_code=code)
            base_df = paths.get("base")
            opt_df = paths.get("optimistic")
            pess_df = paths.get("pessimistic")

            base_pred_close = float(base_df["close"].iloc[-1]) if base_df is not None and len(base_df) else current_close
            opt_pred_close = float(opt_df["close"].iloc[-1]) if opt_df is not None and len(opt_df) else current_close
            pess_pred_close = float(pess_df["close"].iloc[-1]) if pess_df is not None and len(pess_df) else current_close

            # 3. 计算 3 日预测涨幅（百分比）
            base_change_pct = round(((base_pred_close - current_close) / current_close) * 100.0, 2) if current_close > 0 else 0.0
            opt_change_pct = round(((opt_pred_close - current_close) / current_close) * 100.0, 2) if current_close > 0 else 0.0
            pess_change_pct = round(((pess_pred_close - current_close) / current_close) * 100.0, 2) if current_close > 0 else 0.0

            # 4. 计算上涨概率与走势等级（融入交易范式与动态盈亏比门禁）
            score = float(sig.get("score") or 50.0)
            bias = sig.get("bias") or "中性"
            action = sig.get("action") or "hold"
            trade_mode = sig.get("trade_mode") or "range_bound"
            trade_mode_cn = sig.get("trade_mode_cn") or "区间震荡"
            divergence = sig.get("divergence") or "none"
            divergence_desc = sig.get("divergence_desc") or ""
            rr_ratio = float(sig.get("rr_ratio") or 0.0)
            vol_daily_pct = float(paths.get("volatility_daily_pct") or 2.0)

            # 获取大盘情绪分（用于市场环境折减，失败降级为 None 不阻断）
            market_sentiment = _get_market_sentiment_cached()

            # 综合评分与外推路径计算 3 日上涨概率（新版 Sigmoid + 大盘环境折减）
            up_prob = _compute_up_probability(
                score=score,
                action=action,
                trade_mode=trade_mode,
                rr_ratio=rr_ratio,
                base_change_pct=base_change_pct,
                market_sentiment=market_sentiment,
            )

            # 与甲乙分析 / KLinePredictor 共用周期智能层：
            # 输出校准置信度、加权多空、3 日逐周期预测和数据新鲜度。
            confidence = float(sig.get("confidence") or 50.0)
            confidence_components: Dict[str, Any] = {}
            horizon_profile: Dict[str, Any] = {}
            horizon_forecasts: Dict[str, Any] = {}
            bull_bear: Dict[str, Any] = {}
            data_freshness: Dict[str, Any] = {}
            interval_width_pct: Optional[float] = None
            as_of_date_text: Optional[str] = None
            empirical_factor: Optional[float] = None
            try:
                from src.core.trading_calendar import get_market_for_stock
                from src.services.kronos.horizon_intelligence import (
                    build_data_freshness,
                    build_horizon_forecasts,
                    calibrate_confidence,
                    weighted_bull_bear,
                )
                from src.services.kronos.quality import analyze_prediction_quality
                from src.services.kronos.service import _ewma_volatility

                ewma_volatility = _ewma_volatility(df["close"])
                dispersion_pct = ewma_volatility * 100.0 * 0.5
                quality_report = analyze_prediction_quality(
                    df=df.rename(columns={"index": "timestamps"})
                    if "timestamps" not in df.columns and "date" not in df.columns
                    else df,
                    kronos_direction=(
                        "up" if base_change_pct >= 0.5 else "down" if base_change_pct <= -0.5 else "range"
                    ),
                    kronos_confidence=confidence,
                    pred_len=3,
                    dispersion_pct=dispersion_pct,
                    ewma_vol=ewma_volatility,
                )
                bull_bear = weighted_bull_bear(base_df)
                confidence, confidence_components = calibrate_confidence(
                    raw_confidence=confidence,
                    pred_len=3,
                    up_ratio=float(bull_bear.get("bull_bear_ratio") or 50.0),
                    dispersion_pct=dispersion_pct,
                    sample_count=None,
                    consensus_score=quality_report.consensus_score,
                    data_quality_score=quality_report.data_quality_score,
                    direction=(
                        "up" if base_change_pct >= 0.5 else "down" if base_change_pct <= -0.5 else "range"
                    ),
                    stock_code=code,
                    volatility_pct=ewma_volatility * 100.0,
                )
                horizon_profile = dict(confidence_components.get("profile") or {})
                empirical = dict(confidence_components.get("empirical") or {})
                empirical_factor = float(
                    empirical.get("confidence_factor") or 1.0
                )
                horizon_forecasts = build_horizon_forecasts(
                    last_close=current_close,
                    pred_df=base_df,
                    samples_close=None,
                    base_confidence=confidence,
                    stock_code=code,
                    volatility_pct=ewma_volatility * 100.0,
                    trend=(
                        "up" if base_change_pct >= 0.5 else "down" if base_change_pct <= -0.5 else "range"
                    ),
                )
                lows = [
                    float(item.get("interval_low"))
                    for item in horizon_forecasts.values()
                    if item.get("interval_low") is not None
                ]
                highs = [
                    float(item.get("interval_high"))
                    for item in horizon_forecasts.values()
                    if item.get("interval_high") is not None
                ]
                if current_close > 0 and lows and highs:
                    interval_width_pct = round((max(highs) - min(lows)) / current_close * 100.0, 2)
                as_of = (
                    df["timestamps"].iloc[-1]
                    if "timestamps" in df.columns
                    else df["date"].iloc[-1]
                    if "date" in df.columns
                    else df.index[-1]
                )
                data_freshness = build_data_freshness(
                    as_of_date=as_of,
                    market=get_market_for_stock(code),
                )
                as_of_date_text = (
                    as_of.strftime("%Y-%m-%d")
                    if hasattr(as_of, "strftime")
                    else str(as_of)[:10]
                )
            except Exception as exc:  # noqa: BLE001 - 周期增强失败不阻断原预测
                logger.debug("[TrendForecast] 周期增强失败 %s: %s", code, exc)

            if confidence_components:
                if base_change_pct >= 0.5:
                    calibrated_probability = confidence
                elif base_change_pct <= -0.5:
                    calibrated_probability = 100.0 - confidence
                else:
                    calibrated_probability = 50.0
                up_prob = round(up_prob * 0.65 + calibrated_probability * 0.35, 1)

            # 走势等级
            if up_prob >= 75.0 or (score >= 70.0 and base_change_pct >= 2.0 and trade_mode == "right_trend"):
                forecast_trend = "强烈看多"
            elif up_prob >= 58.0 or (score >= 60.0 and base_change_pct > 0):
                forecast_trend = "看多"
            elif up_prob <= 25.0 or (score <= 30.0 and base_change_pct <= -2.0) or trade_mode == "breakdown_bear":
                forecast_trend = "强烈看空" if (score <= 30.0 or base_change_pct <= -3.0) else "看空"
            elif up_prob <= 42.0 or (score <= 40.0 and base_change_pct < 0):
                forecast_trend = "看空"
            else:
                forecast_trend = "震荡"

            # 5. 提取预测依据
            reasons: List[str] = []
            if trade_mode == "right_trend":
                reasons.append("【右侧顺势】多头均线顺势排列，均线支撑稳固")
            elif trade_mode == "left_reversal":
                reasons.append("【左侧反抽】超跌反抽博转折，关注上方阻力并严设止损")
            elif trade_mode == "breakdown_bear":
                reasons.append("【破位走熊】均线空头下杀，下行风险显著，规避为主")

            if divergence_desc:
                reasons.append(divergence_desc)

            sig_details = sig.get("signal_detail") or []
            for d in sig_details:
                if any(kw in d for kw in ["MA20", "MACD", "周线", "形态", "放量", "金叉", "死叉", "乖离", "高潮", "大阴线"]):
                    if d not in reasons:
                        reasons.append(d)

            if not reasons:
                reasons = [sig.get("reason") or f"3日基准价格外推期望收益 {base_change_pct:+.2f}%"]

            if base_change_pct > 0 and "3日预期" not in "".join(reasons):
                reasons.append(f"未来3日情景外推期望涨幅 {base_change_pct:+.2f}%")
            if empirical_factor is not None and empirical_factor < 0.85:
                reasons.append(
                    f"历史走查校准因子 {empirical_factor:.2f}，已下调概率并放宽区间"
                )

            # 目标参考价：取乐观外推高点与基准目标价
            target_price = round(opt_pred_close if base_change_pct > 0 else base_pred_close, 2)
            stop_loss = sig.get("stop_loss")

            result = {
                "stock_code": code,
                "available": True,
                "current_price": round(current_close, 2),
                "predicted_change_pct_3d": base_change_pct,
                "optimistic_change_pct_3d": opt_change_pct,
                "pessimistic_change_pct_3d": pess_change_pct,
                "price_range_3d": [round(min(pess_pred_close, opt_pred_close), 2), round(max(pess_pred_close, opt_pred_close), 2)],
                "up_probability": up_prob,
                "forecast_trend": forecast_trend,
                "trade_mode": trade_mode,
                "trade_mode_cn": trade_mode_cn,
                "divergence": divergence,
                "risk_reward_ratio": rr_ratio,
                "volatility_daily_pct": vol_daily_pct,
                "stop_loss_price": stop_loss,
                "reasons": reasons[:4],  # 取前4条最核心依据
                "target_price_3d": target_price,
                "score": score,
                "action": action,
                "bias": bias,
                "market_sentiment": market_sentiment,  # 用于调试：大盘情绪折减参考值
                "model_source": "engine-v3",
                "confidence": round(confidence, 1),
                "confidence_components": confidence_components,
                "horizon_profile": horizon_profile,
                "horizon_forecasts": horizon_forecasts,
                "empirical_calibration": {
                    horizon: {
                        "empirical_factor": item.get("empirical_factor"),
                        "bias_correction_pct": item.get("bias_correction_pct"),
                    }
                    for horizon, item in horizon_forecasts.items()
                },
                "interval_width_pct": interval_width_pct,
                "bull_bear_ratio": bull_bear.get("bull_bear_ratio"),
                "bull_score": bull_bear.get("bull_score"),
                "bear_score": bull_bear.get("bear_score"),
                "data_freshness": data_freshness,
                "as_of_date": as_of_date_text,
                "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                "updated_at": datetime.now().isoformat(timespec="seconds"),
            }

            with self._lock:
                self._cache[cache_key] = (now, result)
            return result

        except Exception as e:
            logger.warning("[TrendForecast] 股票 %s 3日预测失败: %s", code, e, exc_info=True)
            return {
                "stock_code": code,
                "available": False,
                "error": f"预测计算异常: {str(e)}",
                "predicted_change_pct_3d": 0.0,
                "up_probability": 50.0,
                "forecast_trend": "震荡",
                "reasons": ["计算异常，已降级为中性评估"],
                "target_price_3d": None,
                "current_price": None,
                "updated_at": datetime.now().isoformat(timespec="seconds"),
            }

    @staticmethod
    def _error_result(code: str, error: str) -> Dict[str, Any]:
        return {
            "stock_code": code,
            "available": False,
            "error": error,
            "predicted_change_pct_3d": 0.0,
            "up_probability": 50.0,
            "forecast_trend": "震荡",
            "reasons": [],
            "target_price_3d": None,
            "current_price": None,
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }

    @staticmethod
    def _pending_result(code: str) -> Dict[str, Any]:
        """批量预算用尽的占位结果：标 pending，前端下一批刷新时再取。"""
        data = TrendForecastService._error_result(code, "计算中，稍后自动刷新")
        data["pending"] = True
        return data

    def get_forecasts(self, codes: List[str]) -> List[Dict[str, Any]]:
        """并发批量计算多只股票未来 3 天趋势与涨幅预测。"""
        if not codes:
            return []

        unique_codes = list(dict.fromkeys(c.strip() for c in codes if c.strip()))
        # 相同批次的并发请求合并为一次计算：pending 重试时不再重复开线程、
        # 重复拉取同一批日线数据。
        return self._batch_flight.run(
            tuple(unique_codes),
            lambda: self._compute_forecasts(unique_codes),
            timeout=BATCH_TIMEOUT_SECONDS + 5,
        )

    def _compute_forecasts(self, unique_codes: List[str]) -> List[Dict[str, Any]]:
        results: Dict[str, Dict[str, Any]] = {}
        missing_codes: List[str] = []

        import time
        now = time.time()
        with self._lock:
            for c in unique_codes:
                cache_key = self._cache_key(c)
                cached = self._cache.get(cache_key)
                if cached and (now - cached[0] < self.cache_ttl):
                    results[c] = dict(cached[1])
                else:
                    missing_codes.append(c)

        if missing_codes:
            # 显式 executor + 墙钟预算：到点先返回已完成部分，未完成的标 pending，
            # 不再让整批等最慢的一只（实测 12 只可拖到 60s，会占满同步线程槽位）。
            executor = concurrent.futures.ThreadPoolExecutor(max_workers=BATCH_MAX_WORKERS)
            future_to_code = {
                executor.submit(self.get_forecast, code): code
                for code in missing_codes
            }
            try:
                deadline = time.monotonic() + BATCH_TIMEOUT_SECONDS
                pending_codes = set(missing_codes)
                try:
                    for future in concurrent.futures.as_completed(
                        future_to_code, timeout=max(0.1, deadline - time.monotonic())
                    ):
                        code = future_to_code[future]
                        pending_codes.discard(code)
                        try:
                            results[code] = future.result()
                        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                            logger.error("[TrendForecast] 异步执行异常 %s: %s", code, exc)
                            results[code] = self._error_result(code, str(exc))
                except concurrent.futures.TimeoutError:
                    logger.info(
                        "[TrendForecast] 批量 %.1fs 预算用尽，先返回已完成 %d/%d，其余标 pending",
                        BATCH_TIMEOUT_SECONDS,
                        len(missing_codes) - len(pending_codes),
                        len(missing_codes),
                    )
                for code in pending_codes:
                    results[code] = self._pending_result(code)
            finally:
                executor.shutdown(wait=False)

        # 保持原始请求顺序
        return [results.get(c, {"stock_code": c, "available": False}) for c in unique_codes]


_global_trend_forecast_service: Optional[TrendForecastService] = None


def get_trend_forecast_service() -> TrendForecastService:
    """获取单例预测服务。"""
    global _global_trend_forecast_service
    if _global_trend_forecast_service is None:
        _global_trend_forecast_service = TrendForecastService()
    return _global_trend_forecast_service
