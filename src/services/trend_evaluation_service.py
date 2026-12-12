# -*- coding: utf-8 -*-
"""趋势信号回测评估服务 (Trend Signal Evaluation Service)

目标：用历史 K 线对 StockTrendAnalyzer 的方向信号做 walk-forward 回放，
产出科学的评估指标体系（命中率 / 平均收益 / 胜率 / 盈亏比 / 盈利因子 /
评分分桶校准），用于持续优化 K 线走势判断与个股分析预测的精准度。

口径（与 docs/质量验收标准.md 对齐）：
- 信号方向 = canonical 评分：>=60 看多、<=39 看空、40-59 中性；
- 命中 = 信号方向与未来 H 个交易日真实涨跌方向一致（收盘价，无未来函数）；
- 分桶校准：统计各评分档（80-100/60-79/40-59/20-39/0-19）实际的上涨概率
  与平均收益，检验「高分是否真的更准」。

CLI：python -m src.services.trend_evaluation_service 600519 000001 ...
"""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

import pandas as pd
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from src.services.pre_market_service import _cn_now, _is_in_window, _normalize_window
from src.stock_analyzer import StockTrendAnalyzer
from src.storage import DatabaseManager, TrendEvalRecord
from src.utils.data_processing import json_default

logger = logging.getLogger(__name__)

# 评估窗口（未来 N 个交易日）
DEFAULT_HORIZONS = (1, 3, 5, 10)
# 最小预热根数：确保 MA60 / MACD / 背离窗口均有足够历史
DEFAULT_WARMUP = 60
# canonical 评分 → 方向
SCORE_BANDS: Tuple[Tuple[int, int, str], ...] = (
    (80, 100, "strong_buy"),
    (60, 79, "buy"),
    (40, 59, "watch"),
    (20, 39, "reduce"),
    (0, 19, "sell"),
)
BAND_LABELS = {
    "strong_buy": "强烈买入",
    "buy": "买入",
    "watch": "观望",
    "reduce": "减仓",
    "sell": "卖出",
}
# 后台调度开关与环境变量（收盘后 15:05 起生成当日台账）
TREND_EVAL_ENABLED_ENV = "TREND_EVAL_ENABLED"
TREND_EVAL_START_TIME_ENV = "TREND_EVAL_START_TIME"
TREND_EVAL_END_TIME_ENV = "TREND_EVAL_END_TIME"
DEFAULT_EVAL_START_TIME = "15:05"
DEFAULT_EVAL_END_TIME = "23:59"
# 单日台账个股池上限（个股栏 + 持仓），控制收盘后批处理耗时
MAX_EVAL_CANDIDATES = 30


class TrendEvaluationService:
    """趋势信号 walk-forward 回测与评估。

    支持两种信号引擎（engine 参数）：
    - "stock_trend"（默认）：StockTrendAnalyzer（canonical 评分 + 趋势兜底）
    - "kline"：KLinePredictor v3.x（0-100 对称评分 + 多周期共振），
      用于校验本系统 K 线引擎评分分桶的实际上涨概率（数据驱动再校准）
    """

    def __init__(
        self,
        horizons: Sequence[int] = DEFAULT_HORIZONS,
        warmup: int = DEFAULT_WARMUP,
        db_manager: Optional[DatabaseManager] = None,
        engine: str = "stock_trend",
    ):
        self.horizons = tuple(int(h) for h in horizons)
        self.warmup = int(warmup)
        self.engine = engine
        self.analyzer = StockTrendAnalyzer()
        self.kline_predictor = None
        if engine == "kline":
            from src.core.kline_predictor import KLinePredictor

            self.kline_predictor = KLinePredictor(rr_threshold=1.5)
        self.db = db_manager or DatabaseManager.get_instance()
        # 滚动窗口权重校准自动落地游标（每周最多一次，避免频繁改写状态文件）
        self._auto_applied_week: Optional[Tuple[int, int]] = None

    # ------------------------------------------------------------------
    # 信号与样本
    # ------------------------------------------------------------------
    @staticmethod
    def signal_for_score(score: float) -> str:
        """canonical 评分 → 方向信号：>=60 看多，<=39 看空，否则中性。"""
        if score >= 60:
            return "up"
        if score <= 39:
            return "down"
        return "neutral"

    def _signal_for_result(self, result: Any) -> str:
        """评估用方向信号：评分表达多头，趋势状态兜底空头。

        StockTrendAnalyzer 为严进型（偏重买点识别），下跌趋势评分多在 40-59
        （观望），仅靠评分无法表达看空；因此以「空头排列/强势空头」趋势状态
        兜底判定看空，避免看空样本缺失导致评估失真。
        """
        score = int(getattr(result, "signal_score", 50))
        if score >= 60:
            return "up"
        if score <= 39:
            return "down"
        trend = getattr(result, "trend_status", None)
        if trend is not None and trend.value in ("空头排列", "强势空头"):
            return "down"
        return "neutral"

    @classmethod
    def band_for_score(cls, score: float) -> Tuple[int, int, str]:
        for lo, hi, key in SCORE_BANDS:
            if lo <= score <= hi:
                return lo, hi, key
        return SCORE_BANDS[-1]

    def _collect_samples(self, df: pd.DataFrame, code: str) -> List[Dict[str, Any]]:
        """逐根 K 线回放：用截止当日的历史生成信号，记录未来 H 日真实收益。"""
        if df is None or len(df) < self.warmup + 2:
            return []
        df = df.reset_index(drop=True)
        closes = pd.to_numeric(df["close"], errors="coerce")
        max_h = max(self.horizons)
        samples: List[Dict[str, Any]] = []
        for i in range(self.warmup, len(df) - max_h):
            hist = df.iloc[: i + 1]
            signal_row = self._analyze_signal(hist, code)
            if signal_row is None:
                continue
            anchor = float(closes.iloc[i])
            if not anchor or anchor <= 0:
                continue
            row: Dict[str, Any] = {
                "index": i,
                "date": str(hist["date"].iloc[-1]) if "date" in hist.columns else "",
                "close": round(anchor, 3),
                **signal_row,
            }
            for h in self.horizons:
                fwd = float(closes.iloc[i + h]) / anchor - 1.0
                row[f"fwd_{h}"] = round(fwd * 100, 3)
            samples.append(row)
        return samples

    def _analyze_signal(self, hist: pd.DataFrame, code: str) -> Optional[Dict[str, Any]]:
        """按引擎策略生成信号，归一化为 sample 公共字段（None 表示该点跳过）。"""
        if self.engine == "kline":
            try:
                result = self.kline_predictor.evaluate_signal(hist)
            except Exception as exc:  # noqa: BLE001 - 单点失败跳过
                logger.debug("[TrendEval] %s @kline 分析失败: %s", code, exc)
                return None
            score = float(result.get("score", 50.0))
            metrics = result.get("metrics") or {}
            weekly = result.get("weekly") or {}
            if metrics.get("macd_bull_2d"):
                macd_2d = "bull"
            elif metrics.get("macd_bear_2d"):
                macd_2d = "bear"
            else:
                macd_2d = "none"
            return {
                "score": round(score, 1),
                "signal": self._signal_for_engine(score),
                "trend": result.get("bias", "中性"),
                "pattern": metrics.get("candle_pattern", ""),
                "candle_bias": metrics.get("candle_bias", ""),
                "divergence": "",
                "weekly_trend": weekly.get("trend", ""),
                "macd_2d": macd_2d,
                "climax_flags": int(metrics.get("climax_flags") or 0),
                # 逐旗标明细 + 修正前评分：支撑 climax 阈值滚动再校准
                "climax_pre_score": float(metrics.get("climax_pre_score") or score),
                "climax_accel": bool(metrics.get("climax_accel") or False),
                "climax_near_high": bool(metrics.get("climax_near_high") or False),
                "climax_ret3": bool(
                    (metrics.get("climax_ret3_pct") or 0.0)
                    > float(metrics.get("climax_ret3_threshold") or 3.0)
                ),
                "climax_pctb": bool(metrics.get("climax_pctb") or False),
                "climax_ret3_pct": float(metrics.get("climax_ret3_pct") or 0.0),
                "climax_pctb_val": float(metrics.get("climax_pctb_val") or 0.0),
                # 本次样本生效阈值（env/构造器可调，记录口径可追溯）
                "climax_ret3_threshold": float(metrics.get("climax_ret3_threshold") or 3.0),
                "climax_pctb_threshold": float(metrics.get("climax_pctb_threshold") or 0.9),
            }
        try:
            result = self.analyzer.analyze(hist, code)
        except Exception as exc:  # noqa: BLE001 - 单点失败跳过
            logger.debug("[TrendEval] %s @%d 分析失败: %s", code, 0, exc)
            return None
        return {
            "score": int(result.signal_score),
            "signal": self._signal_for_result(result),
            "trend": getattr(result, "trend_status", None).value if getattr(result, "trend_status", None) else "",
            "pattern": result.candle_pattern,
            "divergence": "、".join(
                d for d in (result.macd_divergence, result.rsi_divergence) if d
            ),
        }

    @staticmethod
    def _signal_for_engine(score: float) -> str:
        """KLinePredictor 引擎评分（0-100 对称）→ 方向信号。"""
        if score >= 60:
            return "up"
        if score <= 39:
            return "down"
        return "neutral"

    # ------------------------------------------------------------------
    # 指标计算
    # ------------------------------------------------------------------
    @staticmethod
    def _horizon_metrics(samples: List[Dict[str, Any]], h: int) -> Dict[str, Any]:
        """单窗口指标：方向命中率 / 平均收益 / 胜率 / 盈亏比 / 盈利因子。"""
        directional = [s for s in samples if s["signal"] in ("up", "down")]
        wins = [s for s in directional if (s["signal"] == "up" and s[f"fwd_{h}"] > 0) or (s["signal"] == "down" and s[f"fwd_{h}"] < 0)]
        losses = [s for s in directional if s not in wins]
        up_returns = [s[f"fwd_{h}"] for s in samples if s[f"fwd_{h}"] > 0]
        gross_win = sum(abs(s[f"fwd_{h}"]) for s in wins)
        gross_loss = sum(abs(s[f"fwd_{h}"]) for s in losses)
        avg_win = gross_win / len(wins) if wins else 0.0
        avg_loss = gross_loss / len(losses) if losses else 0.0

        return {
            "samples": len(samples),
            "directional": len(directional),
            "neutral": len(samples) - len(directional),
            "hit": len(wins),
            "miss": len(losses),
            "hit_rate": round(len(wins) / len(directional) * 100, 1) if directional else None,
            "avg_return": round(sum(s[f"fwd_{h}"] for s in samples) / len(samples), 3) if samples else 0.0,
            "win_rate": round(len(up_returns) / len(samples) * 100, 1) if samples else 0.0,
            "avg_win": round(avg_win, 3),
            "avg_loss": round(avg_loss, 3),
            "win_loss_ratio": round(avg_win / avg_loss, 3) if avg_loss > 0 else None,
            "profit_factor": round(gross_win / gross_loss, 3) if gross_loss > 0 else None,
        }

    @staticmethod
    def _bucket_calibration(samples: List[Dict[str, Any]], h: int) -> List[Dict[str, Any]]:
        """评分分桶校准：各 canonical 档位的样本数 / 实际上涨概率 / 平均收益。"""
        buckets: List[Dict[str, Any]] = []
        for lo, hi, key in SCORE_BANDS:
            bucket = [s for s in samples if lo <= s["score"] <= hi]
            up_count = sum(1 for s in bucket if s[f"fwd_{h}"] > 0)
            buckets.append({
                "band": f"{lo}-{hi}",
                "label": BAND_LABELS.get(key, key),
                "samples": len(bucket),
                "up_rate": round(up_count / len(bucket) * 100, 1) if bucket else None,
                "avg_return": round(sum(s[f"fwd_{h}"] for s in bucket) / len(bucket), 3) if bucket else None,
            })
        return buckets

    # ------------------------------------------------------------------
    # 对外入口
    # ------------------------------------------------------------------
    def evaluate_series(self, df: pd.DataFrame, code: str) -> Dict[str, Any]:
        """评估单只股票的历史 K 线，返回分窗口指标、分桶校准与子信号拆解。"""
        samples = self._collect_samples(df, code)
        primary_h = self.horizons[1] if len(self.horizons) > 1 else self.horizons[0]
        return {
            "code": code,
            "engine": self.engine,
            "bars": int(len(df)) if df is not None else 0,
            "evaluations": len(samples),
            "horizons": {str(h): self._horizon_metrics(samples, h) for h in self.horizons},
            "score_buckets": self._bucket_calibration(samples, primary_h),
            "sub_signals": self._sub_signal_breakdown(samples),
            "recent": samples[-3:] if samples else [],
        }

    @staticmethod
    def _sub_signal_breakdown(samples: List[Dict[str, Any]]) -> Dict[str, Any]:
        """子信号拆解：按趋势状态 / K线形态 / 背离类型统计方向命中与收益。

        用于数据驱动再校准：定位真正有区分度的信号维度（如底背离、大阳线）。
        """
        groups: Dict[str, Dict[str, Any]] = {}

        def _merge(key: str, sample: Dict[str, Any]) -> None:
            g = groups.setdefault(key, {
                "samples": 0, "directional": 0, "hit_1d": 0, "hit_5d": 0,
                "avg_return_5d": 0.0,
            })
            g["samples"] += 1
            signal = sample["signal"]
            fwd_1 = sample.get("fwd_1", 0.0)
            fwd_5 = sample.get("fwd_5", 0.0)
            if signal in ("up", "down"):
                g["directional"] += 1
                if (signal == "up" and fwd_1 > 0) or (signal == "down" and fwd_1 < 0):
                    g["hit_1d"] += 1
                if (signal == "up" and fwd_5 > 0) or (signal == "down" and fwd_5 < 0):
                    g["hit_5d"] += 1
            g["avg_return_5d"] += fwd_5

        for sample in samples:
            _merge("trend:" + (sample.get("trend") or "无"), sample)
            _merge("pattern:" + (sample.get("pattern") or "无"), sample)
            _merge("divergence:" + (sample.get("divergence") or "无"), sample)
            # KLinePredictor 引擎子信号（多周期共振 / MACD 连续翻色 / 形态偏置）
            if "weekly_trend" in sample:
                _merge("weekly:" + (sample.get("weekly_trend") or "无"), sample)
                _merge("macd2d:" + (sample.get("macd_2d") or "none"), sample)
                _merge("candle_bias:" + (sample.get("candle_bias") or "无"), sample)
            if "climax_flags" in sample:
                _merge("climax:" + str(sample.get("climax_flags") or "none"), sample)
            # climax 阈值滚动再校准（强共振人群：修正前评分 >=80，即触发修正的样本池）：
            # 逐旗标命中差异 + ret3/%B 分段敏感度，供 advice 判断 3% / 0.9 阈值是否需调整
            if float(sample.get("climax_pre_score") or 0.0) >= 80.0:
                _merge("cstrong:all", sample)
                if int(sample.get("climax_flags") or 0) == 0:
                    _merge("cstrong:base", sample)
                for flag_key in ("climax_accel", "climax_near_high", "climax_ret3", "climax_pctb"):
                    if sample.get(flag_key):
                        _merge("cflag:" + flag_key[len("climax_"):], sample)
                ret3 = float(sample.get("climax_ret3_pct") or 0.0)
                if ret3 <= 2.0:
                    _merge("cret3:le2", sample)
                elif ret3 <= 3.0:
                    _merge("cret3:2-3", sample)
                elif ret3 <= 4.0:
                    _merge("cret3:3-4", sample)
                else:
                    _merge("cret3:gt4", sample)
                pb = float(sample.get("climax_pctb_val") or 0.0)
                if pb <= 0.85:
                    _merge("cpb:le85", sample)
                elif pb <= 0.9:
                    _merge("cpb:85-90", sample)
                elif pb <= 0.95:
                    _merge("cpb:90-95", sample)
                else:
                    _merge("cpb:gt95", sample)

        result: Dict[str, Dict[str, Any]] = {}
        for key, g in groups.items():
            result[key] = {
                "samples": g["samples"],
                "directional": g["directional"],
                "hit_rate_1d": round(g["hit_1d"] / g["directional"] * 100, 1) if g["directional"] else None,
                "hit_rate_5d": round(g["hit_5d"] / g["directional"] * 100, 1) if g["directional"] else None,
                "avg_return_5d": round(g["avg_return_5d"] / g["samples"], 3),
            }
        return result

    # 单只数据拉取超时（秒）：多源故障切换较慢，避免单只拖垮整批
    FETCH_TIMEOUT_SECONDS = 60.0

    def run_backtest(
        self,
        codes: Optional[Sequence[str]] = None,
        limit: int = 10,
        days: int = 250,
    ) -> Dict[str, Any]:
        """拉取真实历史 K 线并批量评估（DataFetcherManager 多源故障切换）。"""
        from concurrent.futures import ThreadPoolExecutor
        from concurrent.futures import TimeoutError as FuturesTimeoutError

        from data_provider.base import DataFetcherManager

        manager = DataFetcherManager()
        if not codes:
            codes = []
        results: List[Dict[str, Any]] = []

        def _fetch(code: str):
            return manager.get_daily_data(code, days=days)

        for code in codes[:limit]:
            # 不用 `with ThreadPoolExecutor(...) as pool`：退出时 shutdown(wait=True) 会 join
            # 工作线程，使 future.result(timeout) 无法真正限时——逐只串行会放大成 N×超时。
            pool = ThreadPoolExecutor(max_workers=1)
            try:
                future = pool.submit(_fetch, code)
                try:
                    df, _source = future.result(timeout=self.FETCH_TIMEOUT_SECONDS)
                except FuturesTimeoutError:
                    logger.warning("[TrendEval] %s 数据拉取超时（>%ss），跳过", code, self.FETCH_TIMEOUT_SECONDS)
                    continue
            except Exception as exc:  # noqa: BLE001 - 单只失败不影响整体
                logger.warning("[TrendEval] %s 数据获取失败: %s", code, exc)
                continue
            finally:
                pool.shutdown(wait=False)
            if df is None or len(df) < self.warmup + 2:
                logger.warning("[TrendEval] %s 历史数据不足（%s 根）", code, 0 if df is None else len(df))
                continue
            results.append(self.evaluate_series(df, code))
        aggregated = self.aggregate(results)
        aggregated["engine"] = self.engine
        return aggregated

    # ------------------------------------------------------------------
    # 每日台账（个股池回放 → 落库）
    # ------------------------------------------------------------------
    def _platform_user_ids(self) -> List[int]:
        """平台用户 id 列表（无用户上下文的定时任务用，取各自自选的并集）。"""
        try:
            from src.stock_platform.models import PlatformUser

            with self.db.get_session() as session:
                rows = session.execute(
                    select(PlatformUser.id).where(PlatformUser.status == "active")
                ).scalars().all()
            return [int(r) for r in rows]
        except Exception as exc:  # noqa: BLE001 - 枚举失败时退回旧表兜底
            logger.warning("[TrendEval] 枚举平台用户失败: %s", exc)
            return []

    def _collect_candidates(self, user_id: Optional[int] = None) -> List[Dict[str, str]]:
        """个股池：平台用户自选（与前端「自选持仓」同一数据源）+ 个股栏（TrackedPrediction）+ 持仓（LockedStock），去重排序。

        user_id 是首选来源：多用户平台下自选存在用户专属库（data/stock_platform_users/user_<id>.db），
        而 TrackedPrediction / LockedStock 这两张旧表在本部署里一直是空的，只作兜底，避免老环境行为变化。
        """
        seen: Dict[str, str] = {}

        def _add(code: str, name: str) -> None:
            code = (code or "").strip()
            if code and code not in seen:
                seen[code] = name or ""

        # 有用户上下文（前端点「生成」）= 该用户自选；无上下文（收盘后的定时任务）= 所有平台用户自选并集。
        # 台账按 code+date 全局存储，取并集才不会漏掉其它用户自选里的票。
        for uid in ([int(user_id)] if user_id is not None else self._platform_user_ids()):
            try:
                from src.stock_platform.user_watchlist import PlatformUserWatchlistService

                for row in PlatformUserWatchlistService().list_all(int(uid)):
                    item = row if isinstance(row, dict) else {}
                    _add(str(item.get("symbol") or item.get("code") or ""), str(item.get("name") or ""))
            except Exception as exc:  # noqa: BLE001 - 读取失败不阻塞批处理
                logger.debug("[TrendEval] 读取平台自选失败(user_id=%s): %s", uid, exc)

        try:
            from src.storage import TrackedPrediction

            with self.db.get_session() as session:
                tracked = session.execute(
                    select(TrackedPrediction).order_by(TrackedPrediction.created_at.desc()).limit(60)
                ).scalars().all()
                for r in tracked:
                    _add(getattr(r, "code", ""), getattr(r, "name", ""))
        except Exception as exc:  # noqa: BLE001 - 读取失败不阻塞批处理
            logger.debug("[TrendEval] 读取个股栏失败: %s", exc)

        try:
            from src.storage import LockedStock

            with self.db.get_session() as session:
                locked = session.execute(select(LockedStock)).scalars().all()
                for r in locked:
                    _add(getattr(r, "code", ""), getattr(r, "name", ""))
        except Exception as exc:  # noqa: BLE001 - 读取失败不阻塞批处理
            logger.debug("[TrendEval] 读取持仓失败: %s", exc)

        return [{"code": c, "name": n} for c, n in seen.items()][:MAX_EVAL_CANDIDATES]

    def _has_records_for_date(self, record_date: date) -> bool:
        """当日是否已存在台账记录（用于同日去重）。"""
        try:
            with self.db.get_session() as session:
                return (
                    session.execute(
                        select(TrendEvalRecord.id).where(
                            TrendEvalRecord.record_date == record_date
                        ).limit(1)
                    ).first() is not None
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[TrendEval] 查询 %s 台账失败: %s", record_date, exc)
            return False

    def _load_records_by_date(self, record_date: date) -> List[TrendEvalRecord]:
        try:
            with self.db.get_session() as session:
                return list(
                    session.execute(
                        select(TrendEvalRecord).where(TrendEvalRecord.record_date == record_date)
                    ).scalars().all()
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[TrendEval] 读取 %s 台账失败: %s", record_date, exc)
            return []

    @classmethod
    def _summarize_records(
        cls,
        records: Sequence[Any],
        target_date: Optional[date] = None,
    ) -> Dict[str, Any]:
        """把若干台账记录聚合为日/周汇总（复用池化口径）。"""
        results = [r.to_dict() if hasattr(r, "to_dict") else r for r in records]
        agg = cls.aggregate(results)
        agg["record_date"] = (target_date or date.today()).isoformat()
        agg["stocks"] = len(results)
        agg["total_evaluations"] = sum(int(r.get("evaluations") or 0) for r in results)
        return agg

    def save_records(
        self,
        results: Sequence[Dict[str, Any]],
        record_date: Optional[date] = None,
        force: bool = False,
    ) -> List[Dict[str, Any]]:
        """持久化单只评估结果到台账（code + record_date 唯一；force 允许覆盖）。"""
        from src.services.pre_market_service import today_cn

        target_date = record_date or today_cn()
        saved: List[Dict[str, Any]] = []
        try:
            with self.db.get_session() as session:
                for r in results:
                    code = str(r.get("code") or "").strip()
                    if not code:
                        continue
                    h1 = (r.get("horizons") or {}).get("1") or {}
                    payload = json.dumps(r, ensure_ascii=False, default=json_default)
                    existing = session.execute(
                        select(TrendEvalRecord).where(
                            TrendEvalRecord.code == code,
                            TrendEvalRecord.record_date == target_date,
                        )
                    ).scalar_one_or_none()
                    if existing is not None:
                        if not force:
                            saved.append(existing.to_dict())
                            continue
                        existing.bars = int(r.get("bars") or 0)
                        existing.evaluations = int(r.get("evaluations") or 0)
                        existing.hit_rate_1d = h1.get("hit_rate")
                        existing.avg_return_1d = h1.get("avg_return")
                        existing.payload = payload
                        session.commit()
                        session.refresh(existing)
                        saved.append(existing.to_dict())
                        continue
                    row = TrendEvalRecord(
                        code=code,
                        record_date=target_date,
                        bars=int(r.get("bars") or 0),
                        evaluations=int(r.get("evaluations") or 0),
                        hit_rate_1d=h1.get("hit_rate"),
                        avg_return_1d=h1.get("avg_return"),
                        payload=payload,
                    )
                    session.add(row)
                    session.commit()
                    session.refresh(row)
                    saved.append(row.to_dict())
        except IntegrityError:
            # 多进程并发写入冲突：已有记录视为已保存
            logger.warning("[TrendEval] %s 台账保存发生唯一键冲突，按已存在处理", target_date)
            saved = [r.to_dict() for r in self._load_records_by_date(target_date)]
        except Exception as exc:  # noqa: BLE001 - 单日保存失败不应影响后续
            logger.warning("[TrendEval] %s 台账保存失败: %s", target_date, exc)
        logger.info("[TrendEval] %s 台账落库完成：%d 只", target_date, len(saved))
        return saved

    def run_daily(
        self,
        record_date: Optional[date] = None,
        force: bool = False,
        days: int = 250,
        limit: Optional[int] = None,
        user_id: Optional[int] = None,
    ) -> Dict[str, Any]:
        """每日批量回放：个股池逐只拉取 → walk-forward 回放 → 落台账。

        同日去重：非 force 且当日已有台账时直接返回缓存汇总。
        user_id：平台用户自选作为首选股票池（手动触发时由接口传入当前登录用户）。
        """
        from concurrent.futures import ThreadPoolExecutor
        from concurrent.futures import TimeoutError as FuturesTimeoutError

        from data_provider.base import DataFetcherManager
        from src.services.pre_market_service import today_cn

        target_date = record_date or today_cn()
        if not force and self._has_records_for_date(target_date):
            existing = self._load_records_by_date(target_date)
            summary = self._summarize_records(existing, target_date)
            summary["cached"] = True
            return summary

        candidates = self._collect_candidates(user_id)
        if limit:
            candidates = candidates[: int(limit)]
        if not candidates:
            logger.warning("[TrendEval] %s 个股池为空，跳过台账生成", target_date)
            return {
                "record_date": target_date.isoformat(),
                "stocks": 0,
                "total_evaluations": 0,
                "cached": False,
                "skipped": "empty_pool",
            }

        manager = DataFetcherManager()
        results: List[Dict[str, Any]] = []
        for cand in candidates:
            code = cand.get("code", "")
            # 同上：不用 `with ThreadPoolExecutor(...)`，否则超时无法真正限时。
            pool = ThreadPoolExecutor(max_workers=1)
            try:
                future = pool.submit(lambda c=code: manager.get_daily_data(c, days=days))
                try:
                    df, _source = future.result(timeout=self.FETCH_TIMEOUT_SECONDS)
                except FuturesTimeoutError:
                    logger.warning("[TrendEval] %s 数据拉取超时（>%ss），跳过", code, self.FETCH_TIMEOUT_SECONDS)
                    continue
            except Exception as exc:  # noqa: BLE001 - 单只失败不影响整体
                logger.warning("[TrendEval] %s 数据获取失败: %s", code, exc)
                continue
            finally:
                pool.shutdown(wait=False)
            if df is None or len(df) < self.warmup + 2:
                logger.warning("[TrendEval] %s 历史数据不足（%s 根），跳过", code, 0 if df is None else len(df))
                continue
            result = self.evaluate_series(df, code)
            if result.get("evaluations", 0) > 0:
                results.append(result)

        saved = self.save_records(results, target_date, force=force)
        summary = self._summarize_records(saved, target_date)
        summary["cached"] = False
        return summary

    # ------------------------------------------------------------------
    # 周汇总台账
    # ------------------------------------------------------------------
    def compute_weekly_summary(
        self,
        until: Optional[date] = None,
        weeks: int = 4,
    ) -> List[Dict[str, Any]]:
        """按自然周聚合台账（默认最近 4 周，新的在前）。"""
        from src.services.pre_market_service import today_cn

        until_date = until or today_cn()
        start = until_date - timedelta(days=int(weeks) * 7)
        try:
            with self.db.get_session() as session:
                rows = list(
                    session.execute(
                        select(TrendEvalRecord).where(
                            TrendEvalRecord.record_date >= start,
                            TrendEvalRecord.record_date <= until_date,
                        ).order_by(TrendEvalRecord.record_date)
                    ).scalars().all()
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[TrendEval] 周汇总查询失败: %s", exc)
            return []

        by_week: Dict[Tuple[int, int], List[TrendEvalRecord]] = {}
        for row in rows:
            iso = row.record_date.isocalendar()
            by_week.setdefault((iso[0], iso[1]), []).append(row)

        weekly: List[Dict[str, Any]] = []
        for (year, week), recs in sorted(by_week.items()):
            agg = self._summarize_records(recs)
            weekly.append({
                "year": year,
                "week": week,
                "week_key": f"{year}-W{week:02d}",
                "stock_days": len(recs),
                "total_evaluations": agg["total_evaluations"],
                "horizons": agg["horizons"],
                "score_buckets": agg["score_buckets"],
            })
        return list(reversed(weekly))

    # ------------------------------------------------------------------
    # 数据驱动再校准建议
    # ------------------------------------------------------------------
    def recalibration_advice(
        self,
        until: Optional[date] = None,
        weeks: int = 4,
        min_bucket_samples: int = 30,
        min_signal_samples: int = 5,
    ) -> Dict[str, Any]:
        """基于台账给出再校准建议：分桶单调性 + 子信号区分度。

        判断逻辑：
        - 分桶单调性：按 canonical 档位（强烈买入→卖出）统计代表窗口（默认 3 日）
          实际上涨概率，
          若高价值档位实际并不优于低档位，说明评分校准性弱，需要调整权重；
        - 子信号区分度：池化各趋势/形态/背离子信号的 1 日方向命中率，
          与整体基线对比，筛出真正有区分度的信号与失效信号。
        """
        from src.services.pre_market_service import today_cn

        until_date = until or today_cn()
        start = until_date - timedelta(days=int(weeks) * 7)
        try:
            with self.db.get_session() as session:
                rows = list(
                    session.execute(
                        select(TrendEvalRecord).where(
                            TrendEvalRecord.record_date >= start,
                            TrendEvalRecord.record_date <= until_date,
                        )
                    ).scalars().all()
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[TrendEval] 再校准数据查询失败: %s", exc)
            return {
                "advice": [],
                "top_signals": [],
                "weak_signals": [],
                "weight_proposal": ["当前样本未形成显著权重调整提案，保持现有权重，继续积累台账"],
                "weight_calibration": {},
            }

        bucket_agg, sub_signal_agg, total_directional, total_hit = self._pool_recalibration_rows(rows)
        baseline_1d, buckets, valid_buckets = self._build_recalibration_buckets(
            bucket_agg, total_directional, total_hit, min_bucket_samples,
        )
        advice: List[str] = []
        self._check_bucket_monotonicity(valid_buckets, baseline_1d, advice)
        signals, top_signals, weak_signals = self._rank_signal_distinctness(
            sub_signal_agg, baseline_1d, min_signal_samples,
        )
        short_coverage, short_ratio = self._compute_short_coverage(sub_signal_agg)
        self._append_summary_advice(advice, top_signals, weak_signals, signals, short_ratio)
        climax_monitor = self._monitor_climax_downgrade(sub_signal_agg, advice)
        climax_threshold = self._recalibrate_climax_threshold(
            rows, sub_signal_agg, min_signal_samples, advice,
        )
        weight_calibration, weight_proposal = self._build_weight_proposal(
            weeks, until_date, min_signal_samples,
        )

        return {
            "until": until_date.isoformat(),
            "weeks": weeks,
            "baseline_1d": baseline_1d,
            "buckets": buckets,
            "strong_bucket": next((b for b in buckets if b["band"] == "80-100"), None),
            "advice": advice,
            "top_signals": top_signals,
            "weak_signals": weak_signals,
            "short_coverage": short_coverage,
            "climax_monitor": climax_monitor,
            "climax_threshold": climax_threshold,
            "weight_proposal": weight_proposal,
            "weight_calibration": weight_calibration,
        }

    def _pool_recalibration_rows(self, rows) -> tuple:
        # 分桶池化（1 日）
        bucket_agg: Dict[str, Dict[str, Any]] = {}
        sub_signal_agg: Dict[str, Dict[str, Any]] = {}
        total_directional = 0
        total_hit = 0
        for row in rows:
            payload = row.to_dict().get("payload") or {}
            for b in payload.get("score_buckets") or []:
                band = b["band"]
                agg = bucket_agg.setdefault(band, {
                    "band": band,
                    "label": b["label"],
                    "samples": 0,
                    "up_samples": 0,
                })
                if b.get("samples"):
                    agg["samples"] += int(b["samples"])
                if b.get("up_rate") is not None and b.get("samples"):
                    agg["up_samples"] += round(int(b["samples"]) * float(b["up_rate"]) / 100)
            for key, g in (payload.get("sub_signals") or {}).items():
                sig = sub_signal_agg.setdefault(key, {
                    "samples": 0,
                    "directional": 0,
                    "hit_1d": 0,
                })
                sig["samples"] += int(g.get("samples") or 0)
                sig["directional"] += int(g.get("directional") or 0)
                if g.get("hit_rate_1d") is not None and g.get("directional"):
                    sig["hit_1d"] += round(int(g["directional"]) * float(g["hit_rate_1d"]) / 100)
            for h_key, m in (payload.get("horizons") or {}).items():
                if h_key != "1":
                    continue
                total_directional += int(m.get("directional") or 0)
                total_hit += int(m.get("hit") or 0)

        return bucket_agg, sub_signal_agg, total_directional, total_hit

    def _build_recalibration_buckets(self, bucket_agg, total_directional, total_hit, min_bucket_samples) -> tuple:
        baseline_1d = round(total_hit / total_directional * 100, 1) if total_directional else None
        buckets = [
            {
                "band": v["band"],
                "label": v["label"],
                "samples": v["samples"],
                "up_rate": round(v["up_samples"] / v["samples"] * 100, 1) if v["samples"] else None,
            }
            for v in (
                bucket_agg.get(band, {
                    "band": band,
                    "label": BAND_LABELS.get(key, band),
                    "samples": 0,
                    "up_samples": 0,
                })
                for band, key in ((f"{lo}-{hi}", k) for lo, hi, k in SCORE_BANDS)
            )
        ]
        valid_buckets = [b for b in buckets if (b["samples"] or 0) >= min_bucket_samples and b["up_rate"] is not None]

        return baseline_1d, buckets, valid_buckets

    def _check_bucket_monotonicity(self, valid_buckets, baseline_1d, advice) -> None:
        # 分桶单调性：看多档应不劣于看空档；记录反转点
        if len(valid_buckets) >= 2 and baseline_1d is not None:
            strong = next((b for b in valid_buckets if b["band"] == "80-100"), None)
            buy_bucket = next((b for b in valid_buckets if b["band"] == "60-79"), None)
            watch = next((b for b in valid_buckets if b["band"] == "40-59"), None)
            if strong and buy_bucket and strong["up_rate"] < buy_bucket["up_rate"]:
                # 强共振档监控阈值（§6 路线图）：80-100 档应不劣于 60-79 档
                advice.append(
                    f"⚠ 强烈买入档校准失效：80-100 档实际上涨概率 {strong['up_rate']}% "
                    f"低于买入档 {buy_bucket['up_rate']}%，强共振档过度自信复发，"
                    f"建议复查情绪高潮(climax)/乖离修正是否仍在生效"
                )
            elif strong and strong["up_rate"] < 50.0:
                advice.append(
                    f"强烈买入档({strong['up_rate']}%)低于 50% 中性线，强共振信号方向性不足，"
                    f"建议检查加分项权重或继续积累样本复核"
                )
            elif strong and watch and strong["up_rate"] < watch["up_rate"]:
                advice.append(
                    f"评分校准性弱：强烈买入档实际上涨概率 {strong['up_rate']}% "
                    f"低于观望档 {watch['up_rate']}%，建议调高趋势强度/形态确认在评分中的权重"
                )
            for i in range(len(valid_buckets) - 1):
                if valid_buckets[i]["up_rate"] < valid_buckets[i + 1]["up_rate"]:
                    advice.append(
                        f"分桶单调性反转：{valid_buckets[i]['label']}({valid_buckets[i]['up_rate']}%) "
                        f"低于 {valid_buckets[i + 1]['label']}({valid_buckets[i + 1]['up_rate']}%)"
                    )

    def _rank_signal_distinctness(self, sub_signal_agg, baseline_1d, min_signal_samples) -> tuple:
        # 子信号区分度（相对基线 ≥5pp 提升/衰减；climax 相关维度单独监控，不进权重提案）
        _monitor_prefixes = ("climax:", "cflag:", "cret3:", "cpb:", "cstrong:")
        signals = [
            {
                "key": key,
                "samples": g["samples"],
                "directional": g["directional"],
                "hit_rate_1d": round(g["hit_1d"] / g["directional"] * 100, 1) if g["directional"] else None,
                "delta_pp": (
                    round(g["hit_1d"] / g["directional"] * 100 - baseline_1d, 1)
                    if g["directional"] and baseline_1d is not None else None
                ),
            }
            for key, g in sub_signal_agg.items()
            if g["samples"] >= min_signal_samples and g["directional"] >= min_signal_samples
            and not key.startswith(_monitor_prefixes)
        ]
        signals.sort(key=lambda s: (s["delta_pp"] if s["delta_pp"] is not None else -999), reverse=True)
        top_signals = [s for s in signals if (s["delta_pp"] or 0) >= 5.0][:5]
        weak_signals = [s for s in signals if (s["delta_pp"] or 0) <= -5.0][:5]

        return signals, top_signals, weak_signals

    def _compute_short_coverage(self, sub_signal_agg) -> tuple:
        # 空头样本覆盖率（趋势兜底口径）：看空样本过少时提示结合仓位管理使用
        trend_groups = {k: v for k, v in sub_signal_agg.items() if k.startswith("trend:")}
        short_count = sum(
            v["directional"]
            for k, v in trend_groups.items()
            if k in ("trend:空头排列", "trend:强势空头")
        )
        trend_directional = sum(v["directional"] for v in trend_groups.values())
        short_ratio = round(short_count / trend_directional * 100, 1) if trend_directional else None
        short_coverage = {
            "short_samples": short_count,
            "trend_directional": trend_directional,
            "short_ratio": short_ratio,
        }

        return short_coverage, short_ratio

    def _append_summary_advice(self, advice, top_signals, weak_signals, signals, short_ratio) -> None:
        if not advice and top_signals:
            advice.append("评分整体校准良好，可保持当前权重；关注高区分度子信号的放大应用")
        if not top_signals and not weak_signals and signals:
            advice.append("暂无显著区分度的子信号，建议回测期不足或信号质量下降，谨慎依赖形态/背离单点信号")
        if short_ratio is not None and short_ratio < 20:
            advice.append(
                f"看空样本占比仅 {short_ratio}%（趋势兜底口径），空头结论宜配合仓位管理使用，不宜作为独立卖点信号"
            )

    def _monitor_climax_downgrade(self, sub_signal_agg, advice) -> dict:
        # ── 情绪高潮(climax)降级有效性监控（v3.3 校准的持续验证）─────────
        # 台账 sub_signals 含 climax:N（N=高潮旗标数 0-4）；健康强共振(≤1 旗标)
        # 应显著优于情绪高潮(≥2 旗标)——若反超说明 v3.3 降级过度，需放宽阈值。
        climax_groups = {k: v for k, v in sub_signal_agg.items() if k.startswith("climax:")}
        climax_monitor: Dict[str, Any] = {
            "healthy_rate_1d": None,
            "climax_rate_1d": None,
            "climax_share_2plus": None,
        }
        if climax_groups:
            def _agg_climax(keys: List[str]) -> Tuple[int, Optional[float]]:
                directional = 0
                hit = 0
                for k in keys:
                    g = climax_groups.get(k)
                    if not g:
                        continue
                    directional += int(g.get("directional") or 0)
                    hit += int(g.get("hit_1d") or 0)
                return directional, (round(hit / directional * 100, 1) if directional else None)

            # 0 旗标在拆解中标记为 climax:none（`or "none"` 兜底），与 climax:0/1 同属健康强共振
            _healthy_dir, healthy_rate = _agg_climax(["climax:none", "climax:0", "climax:1"])
            _climax_dir, climax_rate = _agg_climax(["climax:2", "climax:3", "climax:4"])
            high_samples = sum(
                int(climax_groups.get(f"climax:{n}", {}).get("samples") or 0) for n in (2, 3, 4)
            )
            total_samples = sum(int(g.get("samples") or 0) for g in climax_groups.values())
            climax_monitor = {
                "healthy_rate_1d": healthy_rate,
                "climax_rate_1d": climax_rate,
                "climax_share_2plus": round(high_samples / total_samples * 100, 1) if total_samples else None,
            }
            if healthy_rate is not None and climax_rate is not None:
                if climax_rate < healthy_rate - 5.0:
                    advice.append(
                        f"情绪高潮(≥2旗标)样本 1 日命中 {climax_rate}%，低于健康强共振(≤1旗标) "
                        f"{healthy_rate}%，climax 降级方向正确，保持当前规则并继续积累台账"
                    )
                elif climax_rate > healthy_rate + 5.0:
                    advice.append(
                        f"情绪高潮(≥2旗标)样本 1 日命中 {climax_rate}% 反超健康强共振 "
                        f"{healthy_rate}%，climax 降级可能过度，建议放宽阈值"
                    )
            if (climax_monitor["climax_share_2plus"] or 0) > 50.0:
                advice.append(
                    f"情绪高潮(≥2旗标)样本占比 {climax_monitor['climax_share_2plus']}%，"
                    f"强共振档多数被高潮覆盖，加分项可能过度激进，建议复核"
                )

        return climax_monitor

    def _recalibrate_climax_threshold(self, rows, sub_signal_agg, min_signal_samples, advice) -> dict:
        # ── climax 阈值滚动再校准（v3.3 阈值 3% / 0.9 的台账验证）──────────
        # 在强共振人群（修正前评分>=80）内：逐旗标对比 0 旗标基线命中率；
        # ret3/%B 分段命中率定位衰减起点，输出阈值调整建议（仅提示、不自动改权）。
        climax_threshold: Dict[str, Any] = {
            "base_rate_1d": None,
            "strong_samples": 0,
            "flags": {},
            "ret3_buckets": [],
            "pctb_buckets": [],
            # 当前生效阈值（来自台账样本记录）与机器可读的建议阈值（None=维持）
            "current_ret3_threshold": None,
            "current_pctb_threshold": None,
            "suggested_ret3_threshold": None,
            "suggested_pctb_threshold": None,
        }

        # 从台账 recent 样本中提取本次窗口实际生效的阈值（env/构造器可调）
        current_ret3_threshold: Optional[float] = None
        current_pctb_threshold: Optional[float] = None
        for row in rows:
            payload = row.to_dict().get("payload") or {}
            for smp in payload.get("recent") or []:
                if smp.get("climax_ret3_threshold") is not None:
                    current_ret3_threshold = float(smp["climax_ret3_threshold"])
                if smp.get("climax_pctb_threshold") is not None:
                    current_pctb_threshold = float(smp["climax_pctb_threshold"])
        climax_threshold["current_ret3_threshold"] = current_ret3_threshold
        climax_threshold["current_pctb_threshold"] = current_pctb_threshold

        def _group_rate(g: Optional[Dict[str, Any]]) -> Optional[float]:
            if not g:
                return None
            d = int(g.get("directional") or 0)
            if not d:
                return None
            return round(int(g.get("hit_1d") or 0) / d * 100, 1)

        _strong_all = sub_signal_agg.get("cstrong:all")
        _strong_base = sub_signal_agg.get("cstrong:base")
        if _strong_all and int(_strong_all.get("directional") or 0) >= min_signal_samples:
            base_rate = _group_rate(_strong_base)
            climax_threshold["strong_samples"] = int(_strong_all.get("samples") or 0)
            climax_threshold["base_rate_1d"] = base_rate
            for flag in ("accel", "near_high", "ret3", "pctb"):
                g = sub_signal_agg.get(f"cflag:{flag}")
                if not g or int(g.get("directional") or 0) < min_signal_samples:
                    continue
                rate = _group_rate(g)
                delta = round(rate - base_rate, 1) if (rate is not None and base_rate is not None) else None
                climax_threshold["flags"][flag] = {
                    "samples": int(g.get("samples") or 0),
                    "directional": int(g.get("directional") or 0),
                    "hit_rate_1d": rate,
                    "delta_pp": delta,
                }
                if base_rate is not None and rate is not None and rate >= base_rate - 5.0:
                    advice.append(
                        f"climax 旗标「{flag}」1 日命中 {rate}% 未显著劣于 0 旗标基线 "
                        f"{base_rate}%，该旗标阈值可能过严或已失效，建议放宽/复核（不自动改权）"
                    )

            def _bucket_rates(prefix: str, labels: Sequence[str]) -> List[Dict[str, Any]]:
                out: List[Dict[str, Any]] = []
                for lab in labels:
                    g = sub_signal_agg.get(f"{prefix}:{lab}")
                    if not g:
                        continue
                    rate = _group_rate(g)
                    out.append({
                        "bucket": lab,
                        "samples": int(g.get("samples") or 0),
                        "directional": int(g.get("directional") or 0),
                        "hit_rate_1d": rate,
                        "delta_pp": round(rate - base_rate, 1) if (rate is not None and base_rate is not None) else None,
                    })
                return out

            ret3_buckets = _bucket_rates("cret3", ["le2", "2-3", "3-4", "gt4"])
            pctb_buckets = _bucket_rates("cpb", ["le85", "85-90", "90-95", "gt95"])
            climax_threshold["ret3_buckets"] = ret3_buckets
            climax_threshold["pctb_buckets"] = pctb_buckets

            # 定位首个相对基线衰减 >=5pp 的分段 → 阈值调整建议
            # 语义：衰减起点即危险区下沿。起点在阈值之下 → 阈值应下调（更敏感）；
            # 起点在阈值所在段 → 当前阈值合适；仅最高段衰减 → 阈值可上调（更保守）。
            def _suggest_cut(
                buckets: List[Dict[str, Any]],
                name: str,
                labels: Sequence[str],
                edges: Sequence[float],
                current: float,
                unit: str,
            ) -> Optional[float]:
                """输出机器可读的建议阈值（None=维持现状）；同时追加可读建议。"""
                valid = [b for b in buckets if b["delta_pp"] is not None]
                drop = next((b for b in valid if b["delta_pp"] <= -5.0), None)
                if drop is None:
                    advice.append(
                        f"climax {name} 各分段均无显著衰减，维持当前阈值 {current} 继续积累台账"
                    )
                    return None
                drop_idx = labels.index(drop["bucket"])
                if drop_idx == 0:
                    advice.append(
                        f"climax {name} 最低段 {drop['bucket']} 命中 {drop['hit_rate_1d']}% 已显著衰减，"
                        f"该阈值维度区分度弱，建议复核旗标定义"
                    )
                    return None
                if drop_idx >= len(labels) - 1:
                    advice.append(
                        f"climax {name} 仅最高段 {drop['bucket']} 命中 {drop['hit_rate_1d']}% "
                        f"相对基线 {base_rate}% 衰减 {drop['delta_pp']:+}pp，危险区收窄，"
                        f"阈值可从 {current} 上调至 {edges[drop_idx]}{unit}（更保守）"
                    )
                    return float(edges[drop_idx])
                if edges[drop_idx] < current:
                    advice.append(
                        f"climax {name} 衰减起点在 {drop['bucket']}（命中 {drop['hit_rate_1d']}%，"
                        f"相对基线 {drop['delta_pp']:+}pp），危险区下沿低于当前阈值，"
                        f"建议将阈值从 {current} 下调至 {edges[drop_idx]}{unit}"
                    )
                    return float(edges[drop_idx])
                advice.append(
                    f"climax {name} 衰减起点在 {drop['bucket']}（命中 {drop['hit_rate_1d']}%），"
                    f"当前阈值 {current} 已覆盖危险区，维持并继续积累台账"
                )
                return None

            suggested_ret3 = _suggest_cut(
                ret3_buckets, "ret3(3日涨幅)", ["le2", "2-3", "3-4", "gt4"],
                [2.0, 2.0, 3.0, 4.0],
                current_ret3_threshold if current_ret3_threshold is not None else 3.0,
                "%",
            )
            suggested_pctb = _suggest_cut(
                pctb_buckets, "pctb(%B)", ["le85", "85-90", "90-95", "gt95"],
                [0.85, 0.85, 0.9, 0.95],
                current_pctb_threshold if current_pctb_threshold is not None else 0.9,
                "",
            )
            climax_threshold["suggested_ret3_threshold"] = suggested_ret3
            climax_threshold["suggested_pctb_threshold"] = suggested_pctb

        return climax_threshold

    def _build_weight_proposal(self, weeks, until_date, min_signal_samples) -> tuple:
        # ── 滚动窗口权重微调（§5.9 长期路线图）：结构化校准 + 统一口径文案 ──
        # weight_proposal 与 weight_calibration 同源：由滚动台账窗口（weeks*7 自然日）
        # 的维度命中差异驱动，可解释、有界（±1/±2、合计封顶 ±6）、不自动改权。
        try:
            from src.services.weight_calibration_service import WeightCalibrationService

            weight_calibration = WeightCalibrationService(db_manager=self.db).calibrate(
                window_days=int(weeks) * 7,
                until=until_date,
                min_samples=max(int(min_signal_samples) * 8, 20),
            )
            weight_proposal: List[str] = list(weight_calibration.get("weight_proposal") or [])
        except Exception as exc:  # noqa: BLE001 - 校准失败不阻断再校准建议
            logger.warning("[TrendEval] 滚动窗口权重校准失败: %s", exc)
            weight_calibration = {}
            weight_proposal = ["当前样本未形成显著权重调整提案，保持现有权重，继续积累台账"]
        if not weight_proposal:
            weight_proposal = ["当前样本未形成显著权重调整提案，保持现有权重，继续积累台账"]

        return weight_calibration, weight_proposal

    # ------------------------------------------------------------------
    # 后台定时调度（交易日收盘后 15:05-23:59 生成当日台账）
    # ------------------------------------------------------------------
    @staticmethod
    def is_enabled() -> bool:
        return os.getenv(TREND_EVAL_ENABLED_ENV, "true").strip().lower() not in {
            "0", "false", "no", "off",
        }

    def should_run_now(self, now: Optional[datetime] = None) -> Tuple[bool, str]:
        from src.core.trading_calendar import is_market_open

        now = now or _cn_now()
        today = now.date()
        if not self.is_enabled():
            return False, "disabled"
        try:
            if not is_market_open("cn", today):
                return False, "not_trading_day"
        except Exception as exc:  # noqa: BLE001 - 交易日历异常时 fail-open 继续
            logger.warning("[TrendEval] 交易日判断失败，按交易日处理: %s", exc)
        start = _normalize_window(os.getenv(TREND_EVAL_START_TIME_ENV, ""), DEFAULT_EVAL_START_TIME)
        end = _normalize_window(os.getenv(TREND_EVAL_END_TIME_ENV, ""), DEFAULT_EVAL_END_TIME)
        if not _is_in_window(now, start, end):
            return False, "outside_window"
        if self._has_records_for_date(today):
            return False, "already_done"
        return True, "ready"

    def _maybe_auto_apply_weight_calibration(self) -> Optional[str]:
        """滚动窗口权重校准自动落地：每周最多一次（env 开关 + 样本/稳定性门槛内置于服务）。

        在台账生成完成后调用；返回落地文件路径（未落地返回 None）。
        """
        today = _cn_now().date()
        week = today.isocalendar()[:2]
        if self._auto_applied_week == week:
            return None
        self._auto_applied_week = week
        try:
            from src.services.weight_calibration_service import WeightCalibrationService

            path = WeightCalibrationService(db_manager=self.db).maybe_auto_apply()
            if path:
                logger.info("[TrendEval] 滚动窗口权重校准已自动落地 -> %s", path)
            return path
        except Exception as exc:  # noqa: BLE001 - 自动落地失败不影响台账调度
            logger.warning("[TrendEval] 滚动窗口权重校准自动落地失败: %s", exc)
            return None

    def start_background_scheduler(self, interval_seconds: int = 300) -> threading.Thread:
        """启动背景守护线程：收盘后窗口内每 5 分钟检查一次，同日只执行一次。"""
        def _loop() -> None:
            # 2026-10-14 ???????????????????????????????? API/??
            try:
                import os as _os
                _os.setpriority(_os.PRIO_PROCESS, 0, 19)
            except (AttributeError, OSError, ValueError):
                pass
            logger.info("[TrendEval] 趋势评估台账调度线程已启动，窗口 %s-%s（交易日）",
                        DEFAULT_EVAL_START_TIME, DEFAULT_EVAL_END_TIME)
            while True:
                try:
                    ok, reason = self.should_run_now()
                    if ok:
                        logger.info("[TrendEval] 到达台账生成窗口，开始批量回放")
                        try:
                            started = time.time()
                            summary = self.run_daily()
                            logger.info(
                                "[TrendEval] 台账生成完成 股票=%d 样本=%d 1日命中率=%s 耗时=%.0fs",
                                summary.get("stocks"),
                                summary.get("total_evaluations"),
                                (summary.get("horizons") or {}).get("1", {}).get("hit_rate"),
                                time.time() - started,
                            )
                            self._maybe_auto_apply_weight_calibration()
                        except Exception as exc:  # noqa: BLE001
                            logger.exception("[TrendEval] 台账生成失败: %s", exc)
                    elif reason not in ("outside_window", "already_done"):
                        logger.debug("[TrendEval] 本轮跳过，原因=%s", reason)
                except Exception:  # noqa: BLE001 - 调度循环永不退出
                    logger.exception("[TrendEval] 调度检查异常")
                time.sleep(interval_seconds)

        thread = threading.Thread(target=_loop, daemon=True, name="trend-eval-scheduler")
        thread.start()
        return thread

    @staticmethod
    def aggregate(results: List[Dict[str, Any]]) -> Dict[str, Any]:
        """多股票汇总：分窗口方向命中率（样本池化）+ 分桶校准（按桶聚合）。"""
        aggregated: Dict[str, Any] = {
            "stocks": len(results),
            "engine": (results[0]["engine"] if results else "stock_trend"),
            "total_evaluations": sum(r["evaluations"] for r in results),
            "horizons": {},
        }
        # 分窗口池化（按实际评估窗口，避免硬编码 DEFAULT_HORIZONS 导致空窗口）
        horizon_keys = sorted(
            {k for r in results for k in (r.get("horizons") or {}).keys()},
            key=lambda x: int(x),
        )
        for key in horizon_keys:
            metric_rows = [r["horizons"].get(key) for r in results if r["horizons"].get(key)]
            directional = sum(m["directional"] for m in metric_rows)
            hit = sum(m["hit"] for m in metric_rows)
            samples_total = sum(m["samples"] for m in metric_rows)
            weighted_avg_return = (
                sum(m["avg_return"] * m["samples"] for m in metric_rows) / samples_total
                if samples_total else 0.0
            )
            aggregated["horizons"][key] = {
                "samples": samples_total,
                "directional": directional,
                "hit": hit,
                "hit_rate": round(hit / directional * 100, 1) if directional else None,
                "avg_return": round(weighted_avg_return, 3),
            }
        # 分桶校准聚合（按 canonical 档位合并各股票样本统计）
        bucket_agg: Dict[str, Dict[str, Any]] = {}
        for r in results:
            for b in r.get("score_buckets") or []:
                band = b["band"]
                agg = bucket_agg.setdefault(band, {
                    "band": band,
                    "label": b["label"],
                    "samples": 0,
                    "up_samples": 0,
                    "return_sum": 0.0,
                })
                agg["samples"] += b["samples"]
                if b.get("up_rate") is not None and b.get("avg_return") is not None:
                    agg["up_samples"] += round(b["samples"] * b["up_rate"] / 100)
                    agg["return_sum"] += b["avg_return"] * b["samples"]
        aggregated["score_buckets"] = [
            {
                "band": v["band"],
                "label": v["label"],
                "samples": v["samples"],
                "up_rate": round(v["up_samples"] / v["samples"] * 100, 1) if v["samples"] else None,
                "avg_return": round(v["return_sum"] / v["samples"], 3) if v["samples"] else None,
            }
            for v in bucket_agg.values()
        ]
        return aggregated

    # ------------------------------------------------------------------
    # 报告
    # ------------------------------------------------------------------
    @staticmethod
    def build_report(result: Dict[str, Any]) -> str:
        """生成可读评估报告文本。"""
        lines = [
            "=" * 60,
            "趋势信号回测评估报告",
            "=" * 60,
            f"信号引擎: {result.get('engine', 'stock_trend')}   "
            f"评估股票数: {result.get('stocks', 0)}   总样本数: {result.get('total_evaluations', 0)}",
            "",
            "【分窗口方向命中率 / 收益】",
        ]
        for key, m in (result.get("horizons") or {}).items():
            lines.append(
                f"  {key:>2}日: 样本 {m['samples']:<5} 方向 {m['directional']:<5} "
                f"命中 {m['hit']:<4} 命中率 {m['hit_rate']}%  平均收益 {m['avg_return']}%"
            )
        lines.append("")
        lines.append("【评分分桶校准】")
        for r in result.get("score_buckets") or []:
            lines.append(
                f"  {r['label']}({r['band']}): 样本 {r['samples']:<5} "
                f"上涨概率 {r['up_rate']}%  平均收益 {r['avg_return']}%"
            )
        return "\n".join(lines)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    args = sys.argv[1:]
    engine = "stock_trend"
    if "--engine" in args:
        idx = args.index("--engine")
        if idx + 1 < len(args):
            engine = args[idx + 1]
    service = TrendEvaluationService(engine=engine)
    if "--daily" in args:
        force = "--force" in args
        limit = None
        for i, arg in enumerate(args):
            if arg == "--limit" and i + 1 < len(args):
                limit = int(args[i + 1])
        summary = service.run_daily(force=force, limit=limit)
        print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
    elif "--weekly" in args:
        weeks = 4
        for i, arg in enumerate(args):
            if arg == "--weeks" and i + 1 < len(args):
                weeks = int(args[i + 1])
        weekly = service.compute_weekly_summary(weeks=weeks)
        for w in weekly:
            h1 = (w.get("horizons") or {}).get("1", {})
            print(
                f"{w['week_key']}: 股票日 {w['stock_days']:<4} 样本 {w['total_evaluations']:<6} "
                f"1日命中率 {h1.get('hit_rate')}%  平均收益 {h1.get('avg_return')}%"
            )
    elif "--advice" in args:
        print(json.dumps(service.recalibration_advice(), ensure_ascii=False, indent=2, default=str))
    else:
        codes = [a for a in args if not a.startswith("--")]
        report = service.run_backtest(codes=codes or None, limit=20)
        print(service.build_report(report))
