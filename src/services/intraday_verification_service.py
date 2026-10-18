# -*- coding: utf-8 -*-
"""分钟级预测回放评估服务 (Intraday Verification Service) v1.0

对 IntradayQuantEngine 的分钟级方向预测做 walk-forward 回放评估，产出
命中率 / 平均收益 / 评分分桶校准 / 动作类统计，用于持续校准分钟级引擎阈值。

口径（与 docs/intraday-quant-standard.md §六 对齐）：
- 样本：分钟K线每个可用位置（带预热窗口 + 未来 horizon_bars 有真实收益）；
- 方向命中：预测 bias（看涨/看跌）与未来 horizon_bars 真实收益方向一致，
  中性样本不计入方向命中率（单独统计）；
- 分桶校准：按引擎动作档（strong_buy 80+ … strong_sell <25）统计实际上涨
  概率与平均收益，检验「高分更准」单调性；
- 无未来函数：只用 t 时刻及之前的数据预测，对照 t+1..t+horizon 真实收益。

CLI：
    python -m src.services.intraday_verification_service 600519 000001
    python -m src.services.intraday_verification_service --weekly
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import threading
import time
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Sequence, Tuple

import pandas as pd
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from src.services.intraday_execution_service import _cn_now
from src.services.pre_market_service import _is_in_window, _normalize_window
from src.services.quant.intraday_quant_engine import IntradayQuantEngine
from src.storage import DatabaseManager, IntradayEvalRecord, IntradayEvalSample
from src.utils.data_processing import env_int, json_default, safe_json_loads

logger = logging.getLogger(__name__)

# 评估 horizon（未来K线根数：1m 粒度下 1/3/5/10 ≈ 1/3/5/10 分钟）
DEFAULT_HORIZONS: Tuple[int, ...] = (1, 3, 5, 10)
# 最小预热根数（EMA20/布林/ATR 等指标稳定所需）
DEFAULT_WARMUP = 30
# 回放采样上限（控制批处理耗时；超过则按等距步长抽样）
DEFAULT_MAX_EVAL_POINTS = 500
# 回放历史窗口（天）
DEFAULT_LOOKBACK_DAYS = 10
# 后台调度开关与环境变量（收盘后窗口生成当日台账）
INTRADAY_EVAL_ENABLED_ENV = "INTRADAY_EVAL_ENABLED"
INTRADAY_EVAL_START_TIME_ENV = "INTRADAY_EVAL_START_TIME"
INTRADAY_EVAL_END_TIME_ENV = "INTRADAY_EVAL_END_TIME"
INTRADAY_EVAL_LOOKBACK_DAYS_ENV = "INTRADAY_EVAL_LOOKBACK_DAYS"
INTRADAY_EVAL_CODES_ENV = "INTRADAY_EVAL_CODES"
DEFAULT_EVAL_START_TIME = "15:05"
DEFAULT_EVAL_END_TIME = "23:59"

# 引擎动作档（与 intraday_quant_engine._action_for_score 保持一致）
SCORE_BANDS: Tuple[Tuple[int, int, str], ...] = (
    (80, 100, "strong_buy"),
    (66, 79, "buy"),
    (52, 65, "hold_up"),
    (48, 51, "hold_neutral"),
    (35, 47, "watch"),
    (25, 34, "sell"),
    (0, 24, "strong_sell"),
)


class IntradayVerificationService:
    """分钟级预测 walk-forward 回放评估服务。"""

    def __init__(
        self,
        horizons: Sequence[int] = DEFAULT_HORIZONS,
        warmup: int = DEFAULT_WARMUP,
        max_eval_points: int = DEFAULT_MAX_EVAL_POINTS,
        lookback_days: Optional[int] = None,
        db_manager: Optional[DatabaseManager] = None,
        fetcher: Any = None,
        engine: Any = None,
        use_history: bool = True,
    ) -> None:
        self.horizons = tuple(int(h) for h in horizons)
        self.warmup = int(warmup)
        self.max_eval_points = int(max_eval_points)
        self.lookback_days = lookback_days or env_int(INTRADAY_EVAL_LOOKBACK_DAYS_ENV, DEFAULT_LOOKBACK_DAYS)
        self.db = db_manager or DatabaseManager.get_instance()
        self._fetcher = fetcher
        self.engine = engine or IntradayQuantEngine()
        # 台账默认验证「规则分 + 个股历史画像」融合后的生产路径（历史证据为主，
        # 规则/台账兜底）：与盯盘执行使用同一预测逻辑，保证台账口径真实。
        self.use_history = use_history
        self._history_engine = None
        self._regime_service = None
        self.kline_interval = os.environ.get("INTRADAY_KLINE_INTERVAL", "1m") or "1m"

    # ------------------------------------------------------------------
    # 开关与调度
    # ------------------------------------------------------------------
    @staticmethod
    def is_enabled() -> bool:
        return os.environ.get(INTRADAY_EVAL_ENABLED_ENV, "false").lower() == "true"

    def should_run_now(self, now: Optional[datetime] = None) -> Tuple[bool, str]:
        from src.core.trading_calendar import is_market_open

        now = now or _cn_now()
        if not self.is_enabled():
            return False, "disabled"
        try:
            if not is_market_open("cn", now.date()):
                return False, "not_trading_day"
        except Exception as exc:  # noqa: BLE001 - 日历异常 fail-open
            logger.warning("[IntradayEval] 交易日判断失败，按交易日处理: %s", exc)
        start = _normalize_window(os.getenv(INTRADAY_EVAL_START_TIME_ENV, ""), DEFAULT_EVAL_START_TIME)
        end = _normalize_window(os.getenv(INTRADAY_EVAL_END_TIME_ENV, ""), DEFAULT_EVAL_END_TIME)
        if not _is_in_window(now, start, end):
            return False, "outside_window"
        if self._has_records_for_date(now.date()):
            return False, "already_done"
        return True, "ready"

    def _has_records_for_date(self, day: date) -> bool:
        try:
            with self.db.get_session() as session:
                count = session.execute(
                    select(IntradayEvalRecord).where(IntradayEvalRecord.record_date == day)
                ).scalars().first()
                return count is not None
        except Exception as exc:  # noqa: BLE001
            logger.warning("[IntradayEval] 台账去重检查失败: %s", exc)
            return False

    def start_background_scheduler(self, interval_seconds: int = 300) -> threading.Thread:
        def _loop() -> None:
            logger.info("[IntradayEval] 分钟级回放台账调度线程已启动，窗口 %s-%s（交易日）",
                        DEFAULT_EVAL_START_TIME, DEFAULT_EVAL_END_TIME)
            while True:
                try:
                    ok, reason = self.should_run_now()
                    if ok:
                        try:
                            started = time.time()
                            summary = self.run_daily()
                            logger.info(
                                "[IntradayEval] 台账生成完成 stocks=%d horizons=%s 耗时=%.0fs",
                                summary.get("stocks"), summary.get("horizons"), time.time() - started)
                        except Exception as exc:  # noqa: BLE001
                            logger.exception("[IntradayEval] 台账生成失败: %s", exc)
                    elif reason not in ("outside_window", "already_done"):
                        logger.debug("[IntradayEval] 本轮跳过，原因=%s", reason)
                except Exception:  # noqa: BLE001 - 调度循环永不退出
                    logger.exception("[IntradayEval] 调度检查异常")
                time.sleep(interval_seconds)

        thread = threading.Thread(target=_loop, daemon=True, name="intraday-eval-scheduler")
        thread.start()
        return thread

    # ------------------------------------------------------------------
    # 回放核心
    # ------------------------------------------------------------------
    def _resolve_codes(self, codes: Optional[List[str]] = None) -> List[Dict[str, str]]:
        if codes:
            return [{"code": c, "name": ""} for c in codes]
        pool: Dict[str, Dict[str, str]] = {}
        try:
            from src.repositories.locked_stock_repo import LockedStockRepository

            for ls in LockedStockRepository(self.db).list_locked_stocks(status="active"):
                pool[ls.code] = {"code": ls.code, "name": ls.name}
        except Exception as exc:  # noqa: BLE001
            logger.warning("[IntradayEval] 读取锁仓失败: %s", exc)
        extra = os.environ.get(INTRADAY_EVAL_CODES_ENV, "")
        for raw in [c.strip() for c in extra.split(",") if c.strip()]:
            code = raw.split(":")[0].strip()
            name = raw.split(":")[1].strip() if ":" in raw else ""
            pool[code] = {"code": code, "name": name}
        return list(pool.values())

    def _fetch_minute_df(self, code: str) -> Any:
        try:
            fetcher = self._fetcher or __import__(
                "data_provider.base", fromlist=["DataFetcherManager"]).DataFetcherManager()
            df, _ = fetcher.get_minute_data(code, days=self.lookback_days, interval=self.kline_interval)
            return df
        except Exception as exc:  # noqa: BLE001 - 单标的失败不阻断整轮
            logger.warning("[IntradayEval] %s 分钟数据拉取失败: %s", code, exc)
            return None

    @staticmethod
    def _forward_return(df: pd.DataFrame, idx: int, horizon: int) -> Optional[float]:
        """t 时刻收盘到 t+horizon 收盘的收益率（%），未来bar不足返回 None。"""
        if idx + horizon >= len(df):
            return None
        try:
            now_close = float(df["close"].iloc[idx])
            future_close = float(df["close"].iloc[idx + horizon])
            if now_close <= 0:
                return None
            return (future_close / now_close - 1.0) * 100.0
        except (KeyError, TypeError, ValueError):
            return None

    def _get_history_engine(self):
        if self._history_engine is None:
            from src.services.quant.stock_history_pattern_engine import StockHistoryPatternEngine
            self._history_engine = StockHistoryPatternEngine()
        return self._history_engine

    @staticmethod
    def _ensure_sample_columns() -> None:
        """轻量迁移：老库 intraday_eval_samples 缺列时 ALTER 补齐（features/bar_date/regime/regime_score）。"""
        try:
            db = DatabaseManager.get_instance()
            with db.get_session() as session:
                from sqlalchemy import text
                cols = [r[1] for r in session.execute(
                    text("PRAGMA table_info(intraday_eval_samples)")).fetchall()]
                if "features" not in cols:
                    session.execute(text(
                        "ALTER TABLE intraday_eval_samples ADD COLUMN features TEXT DEFAULT '[]'"))
                    logger.info("[IntradayEval] intraday_eval_samples 已补充 features 列")
                if "bar_date" not in cols:
                    session.execute(text("ALTER TABLE intraday_eval_samples ADD COLUMN bar_date DATE"))
                    logger.info("[IntradayEval] intraday_eval_samples 已补充 bar_date 列")
                if "regime" not in cols:
                    session.execute(text("ALTER TABLE intraday_eval_samples ADD COLUMN regime VARCHAR(16)"))
                    logger.info("[IntradayEval] intraday_eval_samples 已补充 regime 列")
                if "regime_score" not in cols:
                    session.execute(text("ALTER TABLE intraday_eval_samples ADD COLUMN regime_score FLOAT"))
                    logger.info("[IntradayEval] intraday_eval_samples 已补充 regime_score 列")
                session.commit()
        except Exception as exc:  # noqa: BLE001 - 表不存在等场景不阻断
            logger.debug("[IntradayEval] 台账列迁移跳过: %s", exc)

    def _get_regime_service(self):
        if self._regime_service is None:
            from src.services.quant.market_regime import MarketRegimeService

            self._regime_service = MarketRegimeService()
        return self._regime_service

    def _regime_for_date(self, bar_date) -> Optional[Dict[str, Any]]:
        """评估点所在交易日的市场 regime + 连续评分（失败返回 None，不影响台账主体）。"""
        try:
            d = bar_date.date() if hasattr(bar_date, "date") else bar_date
            result = self._get_regime_service().get_regime(d)
            return {"regime": result.get("regime"), "score": result.get("score")}
        except Exception as exc:  # noqa: BLE001 - regime 缺失不阻断
            logger.debug("[IntradayEval] regime 标注失败 %s: %s", bar_date, exc)
            return None

    def _predict(self, prefix: pd.DataFrame, horizon_bars: int,
                 regime: Optional[str] = None,
                 regime_score: Optional[float] = None,
                 history_features: Optional[pd.DataFrame] = None,
                 history_query_index: Optional[int] = None,
                 engine_indicators: Optional[pd.DataFrame] = None) -> Dict[str, Any]:
        """生产路径预测 = 规则引擎 + 个股历史画像融合（样本不足/证据弱时兜底规则）。"""
        pred = self.engine.predict(
            prefix,
            horizon=horizon_bars,
            regime=regime,
            regime_score=regime_score,
            precomputed_indicators=engine_indicators,
        )
        if not pred.get("ok") or not self.use_history:
            return pred
        try:
            history_engine = self._get_history_engine()
            evidence = history_engine.query(
                prefix,
                horizon=horizon_bars,
                features=history_features,
                query_index=history_query_index,
            )
            score, applied, _detail = history_engine.blend(float(pred.get("score", 50.0)), evidence)
            if applied:
                pred = dict(pred)
                pred["score"] = round(score, 1)
                pred["action"] = self.engine._action_for_score(score)
                pred["bias"] = IntradayQuantEngine.bias_for_score(score)
                pred["history_evidence"] = evidence
        except Exception as exc:  # noqa: BLE001 - 历史画像失败兜底规则分
            logger.warning("[IntradayEval] 历史画像融合失败，兜底规则分: %s", exc)
        return pred

    def walk_forward_replay(self, df: pd.DataFrame, horizon_bars: int) -> Dict[str, Any]:
        """对单只股票的分钟K线做 walk-forward 回放，返回该 horizon 的评估结果。

        评估点从 warmup 到 len-horizon-1，等距抽样不超过 max_eval_points。
        """
        result: Dict[str, Any] = {
            "horizon_bars": horizon_bars,
            "bars": 0, "evaluations": 0,
            "directional_samples": 0, "hit_rate": None, "avg_return": None,
            "win_rate": None, "buckets": {}, "actions": {},
            "samples": [],
        }
        if df is None or df.empty or len(df) < self.warmup + horizon_bars + 2:
            return result

        total = len(df)
        result["bars"] = total
        first = self.warmup
        last = total - horizon_bars - 1  # 保证 idx+horizon 有效
        if last <= first:
            return result
        count = last - first + 1
        stride = max(1, count // self.max_eval_points)

        bucket_stats: Dict[str, Dict[str, Any]] = {}
        action_stats: Dict[str, Dict[str, Any]] = {}
        samples: List[Dict[str, Any]] = []
        directional_hit = 0
        directional_n = 0
        total_return = 0.0
        total_n = 0
        win_n = 0
        history_features: Optional[pd.DataFrame] = None
        engine_indicators: Optional[pd.DataFrame] = None
        try:
            engine_indicators = self.engine._compute_indicators(df)
        except Exception as exc:  # noqa: BLE001 - 指标失败时退回逐窗口计算
            logger.warning("[IntradayEval] 指标批量预计算失败，回放降级: %s", exc)
        if self.use_history:
            try:
                history_features = self._get_history_engine().compute_features(df)
            except Exception as exc:  # noqa: BLE001 - 特征失败仍可做规则回放
                logger.warning("[IntradayEval] 批量特征预计算失败，回放降级: %s", exc)

        for idx in range(first, last + 1, stride):
            prefix = df.iloc[: idx + 1]
            _reg = self._regime_for_date(df["date"].iloc[idx]) if "date" in df.columns else None
            pred = self._predict(prefix, horizon_bars,
                                 regime=_reg["regime"] if _reg else None,
                                 regime_score=_reg["score"] if _reg else None,
                                 history_features=history_features,
                                 history_query_index=idx,
                                 engine_indicators=engine_indicators)
            if not pred.get("ok"):
                continue
            fut_ret = self._forward_return(df, idx, horizon_bars)
            if fut_ret is None:
                continue

            score = float(pred.get("score", 50.0))
            bias = pred.get("bias", "中性")
            action = pred.get("action", "hold")
            bucket = self._bucket_for_score(score)

            prob_up = float(pred.get("probability_up", 0.5))
            hit_flag: Optional[int] = None
            if bias == "看涨":
                hit_flag = 1 if fut_ret > 0 else 0
            elif bias == "看跌":
                hit_flag = 1 if fut_ret < 0 else 0
            samples.append({
                "ts": idx,
                "score": round(score, 2),
                "probability_up": round(prob_up, 4),
                "bias": bias,
                "action": action,
                "future_return": round(fut_ret, 4),
                "hit": hit_flag,
                "features": pred.get("features") or [],
                "bar_date": pd.to_datetime(df["date"].iloc[idx]).date() if "date" in df.columns else None,
                "regime": _reg["regime"] if _reg else None,
                "regime_score": _reg["score"] if _reg else None,
            })

            b = bucket_stats.setdefault(bucket, {"n": 0, "up": 0, "ret_sum": 0.0, "hit": 0, "dir_n": 0})
            b["n"] += 1
            b["ret_sum"] += fut_ret
            if fut_ret > 0:
                b["up"] += 1
            a = action_stats.setdefault(action, {"n": 0, "ret_sum": 0.0, "up": 0})
            a["n"] += 1
            a["ret_sum"] += fut_ret
            if fut_ret > 0:
                a["up"] += 1

            total_return += fut_ret
            total_n += 1
            if fut_ret > 0:
                win_n += 1

            if bias == "看涨":
                directional_n += 1
                b["dir_n"] += 1
                if fut_ret > 0:
                    directional_hit += 1
                    b["hit"] += 1
            elif bias == "看跌":
                directional_n += 1
                b["dir_n"] += 1
                if fut_ret < 0:
                    directional_hit += 1
                    b["hit"] += 1

        if total_n == 0:
            return result

        buckets_out = {}
        for name, s in bucket_stats.items():
            buckets_out[name] = {
                "n": s["n"],
                "up_probability": round(s["up"] / s["n"], 4),
                "avg_return": round(s["ret_sum"] / s["n"], 4),
                "directional_n": s["dir_n"],
                "directional_hit_rate": round(s["hit"] / s["dir_n"], 4) if s["dir_n"] else None,
            }
        actions_out = {
            name: {
                "n": s["n"],
                "up_probability": round(s["up"] / s["n"], 4),
                "avg_return": round(s["ret_sum"] / s["n"], 4),
            }
            for name, s in action_stats.items()
        }
        result.update({
            "evaluations": total_n,
            "directional_samples": directional_n,
            "hit_rate": round(directional_hit / directional_n, 4) if directional_n else None,
            "avg_return": round(total_return / total_n, 4),
            "win_rate": round(win_n / total_n, 4),
            "buckets": buckets_out,
            "actions": actions_out,
            "samples": samples[: self.max_eval_points],
        })
        return result

    def _bucket_for_score(self, score: float) -> str:
        for lo, hi, name in SCORE_BANDS:
            if lo <= score <= hi:
                return name
        return "hold_neutral"

    # ------------------------------------------------------------------
    # 台账生成与持久化
    # ------------------------------------------------------------------
    def run_daily(self, codes: Optional[List[str]] = None) -> Dict[str, Any]:
        """生成当日台账：pool 内每只股票、每个 horizon 一条回放记录。"""
        now = _cn_now()
        eval_date = now.date()
        pool = self._resolve_codes(codes)
        if not pool:
            return {"stocks": 0, "records": 0, "horizons": list(self.horizons)}

        self._ensure_sample_columns()
        created = 0
        for item in pool:
            code = item["code"]
            df = self._fetch_minute_df(code)
            if df is None or df.empty:
                continue
            for horizon in self.horizons:
                eval_result = self.walk_forward_replay(df, horizon)
                if eval_result.get("evaluations", 0) == 0:
                    continue
                try:
                    self._save_record(code, item.get("name") or "", eval_date, eval_result)
                    created += 1
                except IntegrityError:
                    # 同日同 code/horizon 已存在 → 更新覆盖
                    self._save_record(code, item.get("name") or "", eval_date, eval_result, upsert=True)
                    created += 1
                except Exception as exc:  # noqa: BLE001
                    logger.warning("[IntradayEval] %s/%s 台账写入失败: %s", code, horizon, exc)
        return {"stocks": len(pool), "records": created, "horizons": list(self.horizons)}

    def _save_record(
        self,
        code: str,
        name: str,
        record_date: date,
        eval_result: Dict[str, Any],
        upsert: bool = False,
    ) -> None:
        payload = {k: v for k, v in eval_result.items() if k not in ("buckets", "actions")}
        payload["buckets"] = eval_result.get("buckets", {})
        payload["actions"] = eval_result.get("actions", {})
        payload["code"] = code
        payload["name"] = name
        payload["record_date"] = record_date.isoformat()

        with self.db.get_session() as session:
            row = None
            if upsert:
                row = session.execute(
                    select(IntradayEvalRecord).where(
                        IntradayEvalRecord.code == code,
                        IntradayEvalRecord.record_date == record_date,
                        IntradayEvalRecord.horizon_bars == eval_result["horizon_bars"],
                        IntradayEvalRecord.kline_interval == self.kline_interval,
                    )
                ).scalar_one_or_none()
            if row is None:
                row = IntradayEvalRecord(
                    code=code,
                    record_date=record_date,
                    horizon_bars=eval_result["horizon_bars"],
                    kline_interval=self.kline_interval,
                )
                session.add(row)
            row.bars = eval_result.get("bars", 0)
            row.evaluations = eval_result.get("evaluations", 0)
            row.hit_rate = eval_result.get("hit_rate")
            row.avg_return = eval_result.get("avg_return")
            row.win_rate = eval_result.get("win_rate")
            row.bucket_calibration = json.dumps(eval_result.get("buckets", {}), ensure_ascii=False)
            row.signal_stats = json.dumps(eval_result.get("actions", {}), ensure_ascii=False)
            row.payload = json.dumps(payload, ensure_ascii=False, default=json_default)
            session.commit()

            # 逐样本台账（校准用）：同 (code,date,horizon,interval) 先删后插保持幂等
            session.execute(
                IntradayEvalSample.__table__.delete().where(
                    IntradayEvalSample.code == code,
                    IntradayEvalSample.record_date == record_date,
                    IntradayEvalSample.horizon_bars == eval_result["horizon_bars"],
                    IntradayEvalSample.kline_interval == self.kline_interval,
                )
            )
            for smp in eval_result.get("samples", []):
                session.add(IntradayEvalSample(
                    code=code,
                    record_date=record_date,
                    horizon_bars=eval_result["horizon_bars"],
                    kline_interval=self.kline_interval,
                    ts=int(smp.get("ts", 0)),
                    score=float(smp.get("score", 50.0)),
                    probability_up=float(smp.get("probability_up", 0.5)),
                    bias=str(smp.get("bias", "中性")),
                    action=str(smp.get("action", "hold")),
                    future_return=smp.get("future_return"),
                    hit=smp.get("hit"),
                    features=json.dumps(smp.get("features") or [], ensure_ascii=False),
                    bar_date=smp.get("bar_date"),
                    regime=smp.get("regime"),
                    regime_score=smp.get("regime_score"),
                ))
            session.commit()

    # ------------------------------------------------------------------
    # 汇总与再校准建议
    # ------------------------------------------------------------------
    def aggregate_weekly(self) -> Dict[str, Any]:
        """按自然周聚合台账：样本池化口径（与 trend_eval 周台账一致）。"""
        with self.db.get_session() as session:
            rows = session.execute(
                select(IntradayEvalRecord).order_by(IntradayEvalRecord.record_date.desc())
            ).scalars().all()
        if not rows:
            return {"weeks": 0, "records": 0, "horizons": {}}

        weeks: Dict[str, Dict[str, Any]] = {}
        for row in rows:
            iso = row.record_date.isocalendar()
            week_key = f"{iso[0]}-W{iso[1]:02d}"
            week = weeks.setdefault(week_key, {"stock_days": set(), "horizons": {}})
            week["stock_days"].add(f"{row.code}:{row.record_date}")
            h = row.horizon_bars
            agg = week["horizons"].setdefault(h, {"n": 0, "hit_n": 0, "dir_n": 0, "ret_sum": 0.0})
            agg["n"] += row.evaluations
            # 用原始 payload 中的方向样本口径重新池化，避免聚合偏误
            payload = safe_json_loads(row.payload or "{}", {})
            dir_n = payload.get("directional_samples", 0)
            hit = int(round(dir_n * (row.hit_rate or 0.0))) if row.hit_rate is not None else 0
            agg["dir_n"] += dir_n
            agg["hit_n"] += hit
            if row.avg_return is not None:
                agg["ret_sum"] += row.avg_return * row.evaluations

        out: Dict[str, Any] = {}
        for week_key, week in sorted(weeks.items()):
            horizons_out = {}
            for h, agg in sorted(week["horizons"].items()):
                horizons_out[str(h)] = {
                    "evaluations": agg["n"],
                    "directional_samples": agg["dir_n"],
                    "hit_rate": round(agg["hit_n"] / agg["dir_n"], 4) if agg["dir_n"] else None,
                    "avg_return": round(agg["ret_sum"] / agg["n"], 4) if agg["n"] else None,
                }
            out[week_key] = {"stock_days": len(week["stock_days"]), "horizons": horizons_out}
        return {"weeks": len(out), "records": len(rows), "weekly": out}

    def recalibration_advice(self) -> List[Dict[str, Any]]:
        """基于近 N 天台账给出分桶再校准建议（机器可读，落地需人工/后续自动路径）。"""
        advice: List[Dict[str, Any]] = []
        with self.db.get_session() as session:
            rows = session.execute(
                select(IntradayEvalRecord).order_by(IntradayEvalRecord.record_date.desc()).limit(500)
            ).scalars().all()
        if not rows:
            return advice

        horizon_data: Dict[int, List[Dict[str, Any]]] = {}
        for row in rows:
            buckets = safe_json_loads(row.bucket_calibration or "{}", {})
            for band, stat in buckets.items():
                if stat.get("n", 0) >= 20:
                    horizon_data.setdefault(row.horizon_bars, []).append(
                        {"band": band, "n": stat["n"], "up": stat["up_probability"],
                         "avg_ret": stat["avg_return"]})

        for horizon, samples in sorted(horizon_data.items()):
            top = [s for s in samples if s["band"] == "strong_buy"]
            second = [s for s in samples if s["band"] == "buy"]
            if top and second:
                top_n = sum(s["n"] for s in top)
                second_n = sum(s["n"] for s in second)
                top_up = sum(s["up"] * s["n"] for s in top) / top_n
                second_up = sum(s["up"] * s["n"] for s in second) / second_n
                if top_up < second_up - 0.02 and top_n >= 20:
                    advice.append({
                        "horizon_bars": horizon,
                        "issue": "strong_buy_bucket_underperforms",
                        "detail": (
                            f"80+ 档实际上涨概率 {top_up:.1%} < 66-79 档 {second_up:.1%}，"
                            f"高分不更准，建议下调 climax 拦截强度或评分权重"),
                        "evidence": {"strong_buy_n": top_n, "strong_buy_up": round(top_up, 4),
                                     "buy_n": second_n, "buy_up": round(second_up, 4)},
                        "action": "manual",
                    })
        return advice


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description="分钟级 walk-forward 回放台账生成与周汇总")
    parser.add_argument("codes", nargs="*", help="限定股票代码（默认环境变量 INTRADAY_EVAL_CODES）")
    parser.add_argument("--weekly", action="store_true", help="输出周汇总（不生成台账）")
    parser.add_argument("--lookback-days", type=int, default=0,
                        help="回放历史窗口（天），0=用环境变量默认（INTRADAY_EVAL_LOOKBACK_DAYS=10）")
    parser.add_argument("--max-eval-points", type=int, default=0,
                        help="每 record 回放评估点采样上限，0=默认500")
    args = parser.parse_args()
    kwargs: Dict[str, Any] = {}
    if args.lookback_days > 0:
        kwargs["lookback_days"] = args.lookback_days
    if args.max_eval_points > 0:
        kwargs["max_eval_points"] = args.max_eval_points
    service = IntradayVerificationService(**kwargs)
    if args.weekly:
        report = service.aggregate_weekly()
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return
    summary = service.run_daily(codes=args.codes or None)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    advice = service.recalibration_advice()
    if advice:
        print("\n[再校准建议]")
        print(json.dumps(advice, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
