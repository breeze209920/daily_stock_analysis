# -*- coding: utf-8 -*-
"""融合预测验证服务 (Prediction Verification Service)

目标：对开盘前综合研判（market_review）输出的个股分析预测
（短期 1-3 日 / 中期 1-2 周方向），用未来真实收盘价做方向命中验证，
形成「技术 × 资讯 × 价值」融合预测的独立命中率台账，
与 trend_eval_records（纯技术信号 walk-forward 回放）互补对照。

口径（与 docs/个股预测与K线精准度研究.md 对齐）：
- 预测方向 = market_review.stock_section.stocks[].short_term / medium_term.direction；
- 验证窗口：短期用 3 个交易日后收盘、中期用 10 个交易日后收盘（1/5 日作参考）；
- 命中 = 方向与真实涨跌一致（看多 → fwd>0、看空 → fwd<0、震荡不计方向命中）；
- code + record_date 唯一：同一交易日每只股票只保留一份预测快照。

CLI：python -m src.services.prediction_verification_service --daily/--sync/--verify/--summary
"""

from __future__ import annotations

import json
from src.utils.data_processing import safe_json_loads
import logging
import os
import re
import sys
import threading
import time
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Sequence, Tuple

import pandas as pd
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from src.services.pre_market_service import _cn_now, _is_in_window, _normalize_window
from src.storage import DatabaseManager, MarketReviewAnalysis, StockPredictionRecord

logger = logging.getLogger(__name__)

# 验证窗口（未来第 N 个交易日收盘 vs 预测基准收盘）
VERIFY_HORIZONS = (1, 3, 5, 10)
# 短期预测代表窗口 / 中期预测代表窗口（对齐 market_review 的 1-3 日、1-2 周口径）
SHORT_VERIFY_HORIZON = 3
MEDIUM_VERIFY_HORIZON = 10
# 反向偏离判定阈值：预测方向与真实走势显著相反（%）时计入「反向偏离」，
# 用于门禁监控（反向偏离率较基线上升 >2pp 即判定劣化）
REVERSE_DEVIATION_PCT = 3.0
# 调度配置
PRED_VERIFY_ENABLED_ENV = "PRED_VERIFY_ENABLED"
PRED_VERIFY_START_TIME_ENV = "PRED_VERIFY_START_TIME"
PRED_VERIFY_END_TIME_ENV = "PRED_VERIFY_END_TIME"
DEFAULT_VERIFY_START_TIME = "15:05"
DEFAULT_VERIFY_END_TIME = "23:59"


def _json_default(obj: Any) -> Any:
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    return str(obj)


class PredictionVerificationService:
    """开盘前综合研判个股预测的方向验证与命中率台账。"""

    FETCH_TIMEOUT_SECONDS = 60.0

    def __init__(
        self,
        horizons: Sequence[int] = VERIFY_HORIZONS,
        db_manager: Optional[DatabaseManager] = None,
    ):
        self.horizons = tuple(int(h) for h in horizons)
        self.db = db_manager or DatabaseManager.get_instance()
        self._ensure_prediction_columns()

    @staticmethod
    def _ensure_prediction_columns() -> None:
        """轻量迁移：stock_prediction_records 缺列时 ALTER 补齐（stop_loss）。"""
        try:
            db = DatabaseManager.get_instance()
            with db.get_session() as session:
                from sqlalchemy import text

                cols = [r[1] for r in session.execute(
                    text("PRAGMA table_info(stock_prediction_records)")).fetchall()]
                if "stop_loss" not in cols:
                    session.execute(text(
                        "ALTER TABLE stock_prediction_records ADD COLUMN stop_loss FLOAT"))
                    logger.info("[PredVerify] stock_prediction_records 已补充 stop_loss 列")
                session.commit()
        except Exception as exc:  # noqa: BLE001 - 表不存在等场景不阻断
            logger.debug("[PredVerify] 预测表列迁移跳过: %s", exc)

    # ------------------------------------------------------------------
    # 预测快照同步（从 market_review 报告）
    # ------------------------------------------------------------------
    def _get_market_review_by_date(self, record_date: date) -> Optional[MarketReviewAnalysis]:
        try:
            with self.db.get_session() as session:
                return session.execute(
                    select(MarketReviewAnalysis).where(MarketReviewAnalysis.record_date == record_date)
                ).scalar_one_or_none()
        except Exception as exc:  # noqa: BLE001
            logger.warning("[PredVerify] 查询 %s 综合研判失败: %s", record_date, exc)
            return None

    def _get_latest_market_review(self) -> Optional[MarketReviewAnalysis]:
        try:
            with self.db.get_session() as session:
                return session.execute(
                    select(MarketReviewAnalysis).order_by(MarketReviewAnalysis.record_date.desc()).limit(1)
                ).scalar_one_or_none()
        except Exception as exc:  # noqa: BLE001
            logger.warning("[PredVerify] 查询最近综合研判失败: %s", exc)
            return None

    def _extract_forecasts(self, analysis: MarketReviewAnalysis, record_date: date) -> List[Dict[str, Any]]:
        """从综合研判报告提取个股预测快照（不含 technical/news 冗余明细）。"""
        payload = analysis.to_dict().get("payload") or {}
        report = payload.get("report") or {}
        stocks = (report.get("stock_section") or {}).get("stocks") or []
        records: List[Dict[str, Any]] = []
        for s in stocks:
            code = str(s.get("code") or "").strip()
            if not code:
                continue
            short_term = s.get("short_term") or {}
            medium_term = s.get("medium_term") or {}
            records.append({
                "code": code,
                "name": s.get("name") or "",
                "close": s.get("close"),
                "short_direction": short_term.get("direction"),
                "short_score": short_term.get("score"),
                "medium_direction": medium_term.get("direction"),
                "medium_score": medium_term.get("score"),
                "tech_score": s.get("tech_score"),
                "news_count": s.get("news_count"),
                "news_impact": s.get("news_impact"),
                "value_rating": s.get("value_rating"),
                "support_levels": s.get("support_levels") or [],
                "resistance_levels": s.get("resistance_levels") or [],
                "stop_loss": s.get("stop_loss"),
                "explanation": s.get("explanation", ""),
                "record_date": record_date.isoformat(),
            })
        return records

    def save_records(
        self,
        records: Sequence[Dict[str, Any]],
        record_date: date,
        force: bool = False,
    ) -> List[Dict[str, Any]]:
        """持久化预测快照（code + record_date 唯一；force 允许覆盖）。"""
        saved: List[Dict[str, Any]] = []
        try:
            with self.db.get_session() as session:
                for r in records:
                    code = str(r.get("code") or "").strip()
                    if not code:
                        continue
                    payload = json.dumps(r, ensure_ascii=False, default=_json_default)
                    existing = session.execute(
                        select(StockPredictionRecord).where(
                            StockPredictionRecord.code == code,
                            StockPredictionRecord.record_date == record_date,
                        )
                    ).scalar_one_or_none()
                    if existing is not None:
                        if not force:
                            saved.append(existing.to_dict())
                            continue
                        existing.name = r.get("name")
                        existing.close = r.get("close")
                        existing.short_direction = r.get("short_direction")
                        existing.short_score = r.get("short_score")
                        existing.medium_direction = r.get("medium_direction")
                        existing.medium_score = r.get("medium_score")
                        existing.payload = payload
                        # force 重跑：重置验证状态，等待重新验证
                        existing.verify_horizons = None
                        existing.verified_at = None
                        session.commit()
                        session.refresh(existing)
                        saved.append(existing.to_dict())
                        continue
                    row = StockPredictionRecord(
                        code=code,
                        record_date=record_date,
                        name=r.get("name"),
                        close=r.get("close"),
                        short_direction=r.get("short_direction"),
                        short_score=r.get("short_score"),
                        medium_direction=r.get("medium_direction"),
                        medium_score=r.get("medium_score"),
                        payload=payload,
                    )
                    session.add(row)
                    session.commit()
                    session.refresh(row)
                    saved.append(row.to_dict())
        except IntegrityError:
            logger.warning("[PredVerify] %s 预测快照保存唯一键冲突，按已存在处理", record_date)
            saved = [r.to_dict() for r in self._load_by_date(record_date)]
        except Exception as exc:  # noqa: BLE001
            logger.warning("[PredVerify] %s 预测快照保存失败: %s", record_date, exc)
        return saved

    def sync_from_market_review(
        self,
        record_date: Optional[date] = None,
        force: bool = False,
    ) -> Dict[str, Any]:
        """同步综合研判个股预测到验证台账（优先指定日，缺省取最近报告）。"""
        from src.services.pre_market_service import today_cn

        target = record_date or today_cn()
        analysis = self._get_market_review_by_date(target) or self._get_latest_market_review()
        if analysis is None:
            logger.warning("[PredVerify] 暂无综合研判报告可同步")
            return {"record_date": target.isoformat(), "synced": 0, "source_date": None}
        source_date = analysis.record_date
        records = self._extract_forecasts(analysis, source_date)
        saved = self.save_records(records, source_date, force=force)
        logger.info("[PredVerify] 同步 %s 综合研判预测 %d 条", source_date, len(saved))
        return {
            "record_date": target.isoformat(),
            "source_date": source_date.isoformat() if source_date else None,
            "synced": len(saved),
        }

    # ------------------------------------------------------------------
    # 方向验证
    # ------------------------------------------------------------------
    def _load_pending(self, limit: Optional[int] = None) -> List[StockPredictionRecord]:
        try:
            with self.db.get_session() as session:
                query = (
                    select(StockPredictionRecord)
                    .where(StockPredictionRecord.verified_at.is_(None))
                    .order_by(StockPredictionRecord.record_date)
                )
                if limit:
                    query = query.limit(int(limit))
                return list(session.execute(query).scalars().all())
        except Exception as exc:  # noqa: BLE001
            logger.warning("[PredVerify] 查询待验证记录失败: %s", exc)
            return []

    def _load_by_date(self, record_date: date) -> List[StockPredictionRecord]:
        try:
            with self.db.get_session() as session:
                return list(
                    session.execute(
                        select(StockPredictionRecord).where(StockPredictionRecord.record_date == record_date)
                    ).scalars().all()
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[PredVerify] 读取 %s 快照失败: %s", record_date, exc)
            return []

    def _count_pending(self) -> int:
        try:
            with self.db.get_session() as session:
                return len(
                    session.execute(
                        select(StockPredictionRecord.id).where(StockPredictionRecord.verified_at.is_(None))
                    ).scalars().all()
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[PredVerify] 统计待验证失败: %s", exc)
            return 0

    def _has_records_for_date(self, record_date: date) -> bool:
        try:
            with self.db.get_session() as session:
                return (
                    session.execute(
                        select(StockPredictionRecord.id).where(
                            StockPredictionRecord.record_date == record_date
                        ).limit(1)
                    ).first() is not None
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[PredVerify] 查询 %s 快照失败: %s", record_date, exc)
            return False

    @staticmethod
    def _is_hit(
        row: "StockPredictionRecord",
        horizon: int,
        verify_data: Dict[str, Any],
    ) -> Optional[bool]:
        """P2 改进版方向命中判定（引入路径依赖与止损熔断）。

        变更：
        1. 引入 MAE（最大不利偏移），如果盘中跌破止损线，则判定为止损出局（False），修复幸存者偏差。
        2. 加入摩擦成本门槛（印花税+佣金约 0.15%），涨幅仅 0.01% 不再算命中。
        """
        FRICTION_COST_PCT = 0.0015

        if isinstance(verify_data, (int, float)):
            # 兼容旧契约：直接传入未来收益率（测试/外部调用）
            fwd_return = float(verify_data)
            mae = 0.0
        else:
            fwd_return = verify_data.get("fwd_return", 0.0)
            mae = verify_data.get("mae", 0.0)

        # 获取止损线（默认 5% 止损）
        stop_loss_pct = -0.05
        if row.stop_loss and row.stop_loss > 0 and row.close and row.close > 0:
            # 如果有具体止损价，计算跌幅
            calc_stop_pct = (row.stop_loss - row.close) / row.close
            if calc_stop_pct < 0:
                stop_loss_pct = calc_stop_pct

        if horizon >= MEDIUM_VERIFY_HORIZON:
            direction = row.medium_direction
        else:
            direction = row.short_direction

        # 如果看多且期间最低价跌破了止损线，无论最终收盘价如何，都算作止损出局（失败）
        if direction == "看多" and mae <= stop_loss_pct:
            return False

        if direction == "看多":
            # 必须超过摩擦成本才算真正命中
            return fwd_return > FRICTION_COST_PCT
        if direction == "看空":
            return fwd_return < -FRICTION_COST_PCT
        if direction in ("看震荡", "震荡", "横盘"):
            # 震荡命中：绝对收益率在 ±1% 以内
            return abs(fwd_return) <= 0.01
        # 无法识别的方向标签，剔除
        return None


    def _verify_records_for_code(
        self,
        code: str,
        rows: List[StockPredictionRecord],
    ) -> Tuple[int, int]:
        """用该代码日线验证全部待验证记录（按 code 一次拉取，省请求）。"""
        from concurrent.futures import ThreadPoolExecutor
        from concurrent.futures import TimeoutError as FuturesTimeoutError

        from data_provider.base import DataFetcherManager

        try:
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(lambda: DataFetcherManager().get_daily_data(code, days=160))
                df, _source = future.result(timeout=self.FETCH_TIMEOUT_SECONDS)
        except FuturesTimeoutError:
            logger.warning("[PredVerify] %s 日线拉取超时（>%ss），跳过验证", code, self.FETCH_TIMEOUT_SECONDS)
            return 0, 0
        except Exception as exc:  # noqa: BLE001
            logger.warning("[PredVerify] %s 日线获取失败: %s", code, exc)
            return 0, 0
        if df is None or len(df) < 3:
            return 0, 0

        df = df.reset_index(drop=True)
        if "date" not in df.columns:
            return 0, 0
        df["date"] = pd.to_datetime(df["date"]).dt.date
        df = df.sort_values("date").reset_index(drop=True)
        closes = pd.to_numeric(df["close"], errors="coerce")
        highs = pd.to_numeric(df["high"], errors="coerce")
        lows = pd.to_numeric(df["low"], errors="coerce")
        dates = list(df["date"])

        verified = 0
        completed = 0
        for row in rows:
            base = row.close
            if not base or base <= 0:
                continue
            idx0: Optional[int] = None
            for i, d in enumerate(dates):
                if d <= row.record_date:
                    idx0 = i
                else:
                    break
            if idx0 is None:
                continue
            verify: Dict[str, Dict[str, Any]] = {}
            for h in self.horizons:
                fwd_idx = idx0 + int(h)
                if fwd_idx < len(dates):
                    actual = float(closes.iloc[fwd_idx])
                    
                    if fwd_idx > idx0:
                        period_highs = highs.iloc[idx0 + 1 : fwd_idx + 1]
                        period_lows = lows.iloc[idx0 + 1 : fwd_idx + 1]
                        highest = float(period_highs.max())
                        lowest = float(period_lows.min())
                    else:
                        highest = actual
                        lowest = actual
                        
                    if actual and actual > 0:
                        verify[str(h)] = {
                            "fwd_return": round(actual / base - 1, 4),
                            "actual_close": round(actual, 2),
                            "mfe": round(highest / base - 1, 4) if highest > 0 else 0,
                            "mae": round(lowest / base - 1, 4) if lowest > 0 else 0,
                        }
            if not verify:
                continue
            # 仅在全部验证窗口数据齐备时标记已验证；否则保留部分结果等待后续补验
            complete = (idx0 + max(self.horizons)) < len(dates)
            for h, v in verify.items():
                v["hit"] = self._is_hit(row, int(h), v)
            try:
                with self.db.get_session() as session:
                    obj = session.execute(
                        select(StockPredictionRecord).where(StockPredictionRecord.id == row.id)
                    ).scalar_one_or_none()
                    if obj is None:
                        continue
                    obj.verify_horizons = json.dumps(verify, ensure_ascii=False)
                    if complete:
                        obj.verified_at = _cn_now()
                    session.commit()
                verified += 1
                if complete:
                    completed += 1
            except Exception as exc:  # noqa: BLE001
                logger.warning("[PredVerify] %s @%s 验证落库失败: %s", code, row.record_date, exc)
        return verified, completed

    def verify_pending(self, limit: Optional[int] = None) -> Dict[str, Any]:
        """验证全部待验证预测（按代码分组拉取日线）。"""
        pending = self._load_pending(limit)
        by_code: Dict[str, List[StockPredictionRecord]] = {}
        for row in pending:
            by_code.setdefault(row.code, []).append(row)
        verified = 0
        completed = 0
        for code, rows in by_code.items():
            processed, done = self._verify_records_for_code(code, rows)
            verified += processed
            completed += done
        logger.info("[PredVerify] 待验证 %d 条，处理 %d 条（全部窗口完成 %d 条）", len(pending), verified, completed)
        return {"pending_before": len(pending), "verified": verified, "completed": completed}

    # ------------------------------------------------------------------
    # 命中率汇总（周 + 累计）
    # ------------------------------------------------------------------
    @staticmethod
    def _pool_metrics(
        rows: Sequence[StockPredictionRecord],
        horizon: int,
    ) -> Dict[str, Any]:
        """聚合单窗口指标：方向命中率 / 反向偏离率 / 平均收益 / 样本数。

        反向偏离率口径：仅统计有明确方向（看多/看空）且已产出未来收益的样本，
        真实走势与预测方向显著相反（看多却跌超 3%，看空却涨超 3%）即计入反向偏离。
        """
        hits, directional, returns = 0, 0, []
        reverse_dev, directional_samples = 0, 0
        reverse_threshold = REVERSE_DEVIATION_PCT / 100.0
        for row in rows:
            verify = safe_json_loads(row.verify_horizons, {})
            v = verify.get(str(horizon))
            if not v or "fwd_return" not in v:
                continue
            fwd_return = float(v["fwd_return"])
            returns.append(fwd_return)
            if v.get("hit") is not None:
                directional += 1
                if v["hit"]:
                    hits += 1
            direction = row.medium_direction if horizon >= MEDIUM_VERIFY_HORIZON else row.short_direction
            if direction in ("看多", "看空"):
                directional_samples += 1
                if (direction == "看多" and fwd_return <= -reverse_threshold) or (
                    direction == "看空" and fwd_return >= reverse_threshold
                ):
                    reverse_dev += 1
        return {
            "samples": len(returns),
            "directional": directional,
            "hit_rate": round(hits / directional * 100, 1) if directional else None,
            "reverse_deviation_rate": (
                round(reverse_dev / directional_samples * 100, 1) if directional_samples else None
            ),
            "avg_return": round(sum(returns) / len(returns), 4) if returns else None,
        }

    def _pool_metrics_by_direction(
        self,
        rows: Sequence[StockPredictionRecord],
        horizon: int,
    ) -> Dict[str, Dict[str, Any]]:
        """按预测方向聚合命中率（看多/看空/震荡），供前端展示方向可信度。

        与 _pool_metrics 同口径（friction cost / 止损熔断由 _is_hit 判定），
        仅按 short_direction / medium_direction 分组输出。
        """
        groups: Dict[str, Dict[str, Any]] = {}
        for row in rows:
            direction = row.short_direction if horizon < MEDIUM_VERIFY_HORIZON else row.medium_direction
            direction = direction or "未知"
            verify = safe_json_loads(row.verify_horizons, {})
            v = verify.get(str(horizon))
            if not v or "fwd_return" not in v:
                continue
            g = groups.setdefault(
                direction,
                {"samples": 0, "directional": 0, "hit_rate": None, "avg_return": None, "returns": []},
            )
            g["samples"] += 1
            g["returns"].append(float(v["fwd_return"]))
            if v.get("hit") is not None:
                g["directional"] += 1
                if v["hit"]:
                    g.setdefault("hits", 0)
                    g["hits"] += 1
        out: Dict[str, Dict[str, Any]] = {}
        for direction, g in groups.items():
            returns = g.pop("returns", [])
            hits = g.pop("hits", 0)
            out[direction] = {
                "samples": g["samples"],
                "directional": g["directional"],
                "hit_rate": round(hits / g["directional"] * 100, 1) if g["directional"] else None,
                "avg_return": round(sum(returns) / len(returns), 4) if returns else None,
            }
        return out

    def get_stock_history_stats(
        self,
        code: str,
        months: int = 3,
    ) -> Dict[str, Any]:
        """查询特定股票过去 N 个月的预测命中统计。"""
        from src.services.pre_market_service import today_cn

        start = today_cn() - timedelta(days=int(months) * 30)
        try:
            with self.db.get_session() as session:
                rows = list(
                    session.execute(
                        select(StockPredictionRecord).where(
                            StockPredictionRecord.code == code,
                            StockPredictionRecord.record_date >= start,
                            StockPredictionRecord.verified_at.is_not(None),
                        )
                    ).scalars().all()
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[PredVerify] 股票查询失败: %s", exc)
            return {"verified": 0, "hit_rate": None}

        if not rows:
            return {"verified": 0, "hit_rate": None}

        # 根据短期/中期计算整体命中率（合并计算）
        hits = 0
        total_valid = 0
        for row in rows:
            if row.short_hit is not None:
                total_valid += 1
                if row.short_hit:
                    hits += 1
            if row.medium_hit is not None:
                total_valid += 1
                if row.medium_hit:
                    hits += 1

        hit_rate = (hits / total_valid) if total_valid > 0 else None
        return {
            "verified": len(rows),
            "valid_samples": total_valid,
            "hits": hits,
            "hit_rate": hit_rate,
        }

    def compute_summary(
        self,
        until: Optional[date] = None,
        weeks: int = 4,
    ) -> Dict[str, Any]:
        """按自然周聚合已验证预测（默认最近 4 周），并给出累计口径。"""
        from src.services.pre_market_service import today_cn

        until_date = until or today_cn()
        start = until_date - timedelta(days=int(weeks) * 7)
        try:
            with self.db.get_session() as session:
                rows = list(
                    session.execute(
                        select(StockPredictionRecord).where(
                            StockPredictionRecord.record_date >= start,
                            StockPredictionRecord.record_date <= until_date,
                            StockPredictionRecord.verified_at.is_not(None),
                        )
                    ).scalars().all()
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[PredVerify] 汇总查询失败: %s", exc)
            return {"weekly": [], "cumulative": {}, "verified": 0, "pending": 0}

        by_week: Dict[Tuple[int, int], List[StockPredictionRecord]] = {}
        for row in rows:
            iso = row.record_date.isocalendar()
            by_week.setdefault((iso[0], iso[1]), []).append(row)

        weekly: List[Dict[str, Any]] = []
        for (year, week), recs in sorted(by_week.items()):
            weekly.append({
                "year": year,
                "week": week,
                "week_key": f"{year}-W{week:02d}",
                "verified": len(recs),
                "short_term": self._pool_metrics(recs, SHORT_VERIFY_HORIZON),
                "medium_term": self._pool_metrics(recs, MEDIUM_VERIFY_HORIZON),
            })
        return {
            "until": until_date.isoformat(),
            "weeks": weeks,
            "weekly": list(reversed(weekly)),
            "cumulative": {
                "short_term": self._pool_metrics(rows, SHORT_VERIFY_HORIZON),
                "medium_term": self._pool_metrics(rows, MEDIUM_VERIFY_HORIZON),
                "by_direction": {
                    "short_term": self._pool_metrics_by_direction(rows, SHORT_VERIFY_HORIZON),
                    "medium_term": self._pool_metrics_by_direction(rows, MEDIUM_VERIFY_HORIZON),
                },
            },
            "verified": len(rows),
            "pending": self._count_pending(),
        }

    # ------------------------------------------------------------------
    # 对外入口与调度
    # ------------------------------------------------------------------
    def run_daily(
        self,
        record_date: Optional[date] = None,
        force: bool = False,
        verify_limit: Optional[int] = 100,
    ) -> Dict[str, Any]:
        """每日收盘后例行：同步当日预测 → 验证待验证记录 → 汇总。"""
        sync = self.sync_from_market_review(record_date, force)
        verify = self.verify_pending(limit=verify_limit)
        summary = self.compute_summary()
        summary.update({"sync": sync, "verify": verify})
        return summary

    @staticmethod
    def is_enabled() -> bool:
        return os.getenv(PRED_VERIFY_ENABLED_ENV, "true").strip().lower() not in {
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
            logger.warning("[PredVerify] 交易日判断失败，按交易日处理: %s", exc)
        start = _normalize_window(os.getenv(PRED_VERIFY_START_TIME_ENV, ""), DEFAULT_VERIFY_START_TIME)
        end = _normalize_window(os.getenv(PRED_VERIFY_END_TIME_ENV, ""), DEFAULT_VERIFY_END_TIME)
        if not _is_in_window(now, start, end):
            return False, "outside_window"
        # 当日已同步且无待验证 → 已完成；仍有待验证（如昨日前日拉数失败）则继续补验
        if self._has_records_for_date(today) and self._count_pending() == 0:
            return False, "already_done"
        return True, "ready"

    def start_background_scheduler(self, interval_seconds: int = 300) -> threading.Thread:
        """启动背景守护线程：收盘后窗口内每 5 分钟检查一次。"""
        def _loop() -> None:
            logger.info("[PredVerify] 融合预测验证调度线程已启动，窗口 %s-%s（交易日）",
                        DEFAULT_VERIFY_START_TIME, DEFAULT_VERIFY_END_TIME)
            while True:
                try:
                    ok, reason = self.should_run_now()
                    if ok:
                        logger.info("[PredVerify] 到达预测验证窗口，开始同步与验证")
                        try:
                            started = time.time()
                            result = self.run_daily()
                            logger.info(
                                "[PredVerify] 完成 同步=%d 验证=%d 已验证累计=%d 短期命中=%s 中期命中=%s 耗时=%.0fs",
                                result.get("sync", {}).get("synced", 0),
                                result.get("verify", {}).get("verified", 0),
                                result.get("verified"),
                                (result.get("cumulative") or {}).get("short_term", {}).get("hit_rate"),
                                (result.get("cumulative") or {}).get("medium_term", {}).get("hit_rate"),
                                time.time() - started,
                            )
                        except Exception as exc:  # noqa: BLE001
                            logger.exception("[PredVerify] 预测验证执行失败: %s", exc)
                    elif reason not in ("outside_window", "already_done"):
                        logger.debug("[PredVerify] 本轮跳过，原因=%s", reason)
                except Exception:  # noqa: BLE001 - 调度循环永不退出
                    logger.exception("[PredVerify] 调度检查异常")
                time.sleep(interval_seconds)

        thread = threading.Thread(target=_loop, daemon=True, name="pred-verify-scheduler")
        thread.start()
        return thread

    def get_stock_hit_rate(
        self,
        code: str,
        horizon: int = 3,
        window_days: int = 30,
    ) -> Optional[float]:
        """查询个股在近 window_days 自然日内的历史命中率（0.0-1.0）。

        用于 RecommendationService 以实测命中率替代评分线性缩放作为 acc_rate。
        - horizon: 验证窗口（天数），默认 3 日
        - window_days: 回望自然日数，默认 30 天
        - 返回：0.0-1.0 的命中率，样本不足（< 5）时返回 None
        """
        try:
            from datetime import date as _date, timedelta
            start = _date.today() - timedelta(days=window_days)
            with self.db.get_session() as session:
                rows = list(
                    session.execute(
                        select(StockPredictionRecord).where(
                            StockPredictionRecord.code == code,
                            StockPredictionRecord.record_date >= start,
                            StockPredictionRecord.verify_horizons.isnot(None),
                        )
                    ).scalars().all()
                )
            if len(rows) < 5:
                return None  # 样本不足，不给出命中率（降级为模型置信度）

            horizon_key = str(horizon)
            hit = 0
            total = 0
            for row in rows:
                vh = row.verify_horizons
                if isinstance(vh, str):
                    import json as _json
                    try:
                        vh = _json.loads(vh)
                    except Exception:
                        continue
                if not isinstance(vh, dict):
                    continue
                entry = vh.get(horizon_key) or vh.get(f"{horizon}d")
                if not entry:
                    continue
                outcome = entry.get("outcome") if isinstance(entry, dict) else entry
                if outcome in ("hit", "miss"):
                    total += 1
                    if outcome == "hit":
                        hit += 1

            if total < 5:
                return None
            return round(hit / total, 3)
        except Exception as exc:  # noqa: BLE001
            logger.debug("[PredVerify] get_stock_hit_rate %s 失败: %s", code, exc)
            return None


# ------------------------------------------------------------------
# 跟踪预测验证（自由文本方向判定 / 固定阈值分类 / 统计）
# 原 src/services/prediction_verification.py 迁入，统一预测验证口径。
# ------------------------------------------------------------------

# 预测方向关键词（使用多字短语，避免单字“涨/跌”命中“不涨/不跌”造成误判）
_BULLISH_HINTS = (
    "看涨", "看多", "看高", "上涨", "上行", "反弹", "上升", "拉升", "大涨",
    "回升", "走强", "转强", "突破", "强势", "做多", "加仓", "买入", "bullish", "up",
)
_BEARISH_HINTS = (
    "看跌", "看空", "下跌", "下行", "回落", "走弱", "转弱", "跌破", "大跌",
    "下探", "下挫", "弱势", "做空", "减仓", "卖出", "bearish", "down",
)
_RANGE_HINTS = (
    "震荡", "横盘", "盘整", "整理", "区间", "磨底", "拉锯", "反复", "range", "sideways",
)
# 判定参数
_DEFAULT_THRESHOLD_PCT = 1.0  # 方向命中所需的最小幅度（%）
_DEFAULT_NEUTRAL_BAND_PCT = 0.5  # 幅度在该区间内视为未达标（pending）
_MIN_VERIFY_DAYS = 1  # 至少经过 1 个交易日才允许判定
_NEGATION_CHARS = frozenset("不未难无别非")
_NEGATION_PHRASES = (
    "不会", "难以", "无法", "未能", "并未", "不宜", "不太", "不易", "没有",
    "别想", "休想", "不大", "不易于", "概率较低", "概率低", "可能性小",
    "不会很", "不太可能", "难差很多", "问题不大",
)
# 否定上下文扫描窗口（字数）
_NEGATION_WINDOW = 5


# 后置否定短语：出现在方向词之后，使方向词含义反转
# 例如：下跌[概率较低] → bearish 被否定
_POST_NEGATION_PHRASES = (
    "概率较低", "概率低", "可能性小", "概率不大", "难以成立",
    "暂不支持", "难以为继", "风险较小", "可能性不大",
)
# 后置否定词的扫描窗口（字数）
_POST_NEGATION_WINDOW = 6


def _scan_polarity(text: str, hints: Tuple[str, ...]) -> float:
    """扫描方向词出现次数；前后方的否定标记将权重折半并反转。

    修复 #4：
    - 前置否定：方向词前 _NEGATION_WINDOW 字内出现否定词，权重 -1.0
    - 后置否定：方向词后 _POST_NEGATION_WINDOW 字内出现否定短语，权重 -1.0
    避免"下跌概率较低"被误判为 bearish，"难以上涨"被误判为 bullish。
    """
    score = 0.0
    for hint in hints:
        # 修复 #4：对于纯英文词汇，使用单词边界防止如 drawdown, support 被误判为 down / up
        is_english_word = bool(re.match(r"^[a-zA-Z]+$", hint))
        pattern = rf"\b{re.escape(hint)}\b" if is_english_word else re.escape(hint)

        for match in re.finditer(pattern, text, re.IGNORECASE):
            pos = match.start()
            # 前置否定：在 hint 前 _NEGATION_WINDOW 字符内搜索否定线索
            window_start = max(0, pos - _NEGATION_WINDOW)
            pre_window = text[window_start:pos]
            prev_char = text[pos - 1] if pos > 0 else ""
            pre_negated = (
                prev_char in _NEGATION_CHARS
                or any(pre_window.endswith(phrase) or phrase in pre_window for phrase in _NEGATION_PHRASES)
            )
            # 后置否定：在 hint 后 _POST_NEGATION_WINDOW 字符内搜索否定语境
            hint_end = match.end()
            post_window = text[hint_end:hint_end + _POST_NEGATION_WINDOW]
            post_negated = any(post_window.startswith(phrase) or phrase in post_window for phrase in _POST_NEGATION_PHRASES)

            negated = pre_negated or post_negated
            score += -1.0 if negated else 1.0
    return score


def infer_prediction_direction(text: Optional[str]) -> Optional[str]:
    """从预测文本推断方向：up / down / range；无法推断返回 None。"""
    if not text:
        return None
    lowered = text.lower()
    bull = _scan_polarity(lowered, _BULLISH_HINTS)
    bear = _scan_polarity(lowered, _BEARISH_HINTS)

    score = bull - bear
    if bull != 0 or bear != 0:
        # 净方向得分 >= 1 判多、<= -1 判空；其余（多空并存或被否定）判震荡
        if score >= 1.0:
            return "up"
        if score <= -1.0:
            return "down"
        return "range"

    if any(h in lowered for h in _RANGE_HINTS):
        return "range"
    return None


def classify_prediction_outcome(
    *,
    prediction_date: date,
    anchor_price: float,
    verify_price: float,
    direction: Optional[str] = None,
    threshold_pct: float = _DEFAULT_THRESHOLD_PCT,
    neutral_band_pct: float = _DEFAULT_NEUTRAL_BAND_PCT,
    verify_date: Optional[date] = None,
    min_verify_days: int = _MIN_VERIFY_DAYS,
    use_trading_days: bool = False,
    market: Optional[str] = None,
) -> str:
    """
    判定预测是否命中（hit / miss / pending）。

    Args:
        prediction_date: 预测创建日期
        anchor_price: 预测时的锚点价格（创建预测时的现价）
        verify_price: 验证基准价（建议使用验证日收盘价）
        direction: 预测方向（up/down/range；None 表示无法推断方向）
        threshold_pct: 方向命中所需最小涨跌幅（%）
        neutral_band_pct: 幅度落在该区间内视为未达标
        verify_date: 验证日期（默认今天）
        min_verify_days: 至少经过的天数（自然日或交易日，见 use_trading_days）
        use_trading_days: 为 True 时按交易日计数（节假日不计），需提供 market
        market: 股票所属市场（cn/hk/us/...），仅 use_trading_days=True 时使用

    Returns:
        'hit' / 'miss' / 'pending'
    """
    if not anchor_price or anchor_price <= 0:
        return "pending"
    if not verify_price or verify_price <= 0:
        return "pending"

    verify_date = verify_date or date.today()

    if use_trading_days:
        if _trading_days_after(prediction_date, verify_date, market or "cn") < min_verify_days:
            return "pending"
    elif (verify_date - prediction_date).days < min_verify_days:
        return "pending"

    change_pct = (verify_price - anchor_price) / anchor_price * 100

    # 震荡方向：落在窄幅区间内为命中，越出阈值区间为未命中
    if direction == "range":
        if abs(change_pct) <= neutral_band_pct:
            return "hit"
        if abs(change_pct) >= threshold_pct:
            return "miss"
        return "pending"

    # 无方向信息时：只做幅度达标的“方向中立”判定（上涨即 hit，下跌即 miss）
    if direction is None:
        if change_pct >= threshold_pct:
            return "hit"
        if change_pct <= -threshold_pct:
            return "miss"
        return "pending"

    if direction == "up":
        if change_pct >= threshold_pct:
            return "hit"
        if change_pct <= -neutral_band_pct:
            return "miss"
        return "pending"

    if direction == "down":
        if change_pct <= -threshold_pct:
            return "hit"
        if change_pct >= neutral_band_pct:
            return "miss"
        return "pending"

    return "pending"


def _trading_days_after(prediction_date: date, verify_date: date, market: str) -> int:
    """统计 (prediction_date, verify_date] 之间的交易日数。"""
    try:
        from src.core.trading_calendar import is_market_open
    except Exception:  # noqa: BLE001
        return (verify_date - prediction_date).days

    count = 0
    cur = prediction_date + timedelta(days=1)
    while cur <= verify_date:
        if is_market_open(market, cur):
            count += 1
        cur += timedelta(days=1)
    return count


def compute_prediction_stats(
    outcomes: Sequence[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    汇总预测验证统计，作为预测性能反馈：

    - total / verified / pending
    - hit / miss 数量
    - hit_rate（已验证预测中命中占比）
    - directional_hit_rate（仅统计 up/down 预测的命中率）
    - range_hit_rate（单独统计 range 预测的命中率）
    - direction_accuracy（有方向预测中的方向准确率）

    修复 #13：将 range 预测与有方向预测分离统计。
    range 的 hit 定义（≤±0.5%）过于宽泛，如果与 up/down 混入升会虚高整体胜率。
    """
    total = len(outcomes)
    verified = [o for o in outcomes if o.get("hit_status") in ("hit", "miss")]
    hits = [o for o in verified if o.get("hit_status") == "hit"]
    misses = [o for o in verified if o.get("hit_status") == "miss"]
    pending = [o for o in outcomes if o.get("hit_status") == "pending"]

    # 按方向类型分组
    directional_verified = [o for o in verified if o.get("direction") in ("up", "down")]
    range_verified = [o for o in verified if o.get("direction") == "range"]
    directional_hits = [o for o in directional_verified if o.get("hit_status") == "hit"]
    range_hits = [o for o in range_verified if o.get("hit_status") == "hit"]

    direction_correct = [
        o for o in verified
        if o.get("direction") is not None
        and o.get("direction_correct") is True
    ]
    direction_total = [
        o for o in verified
        if o.get("direction") is not None
    ]

    return {
        "total": total,
        "verified": len(verified),
        "pending": len(pending),
        "hit": len(hits),
        "miss": len(misses),
        "hit_rate": round(len(hits) / len(verified) * 100, 1) if verified else 0.0,
        # 修复 #13：分离统计 up/down 与 range 的命中率
        "directional_hit_rate": (
            round(len(directional_hits) / len(directional_verified) * 100, 1)
            if directional_verified else None
        ),
        "range_hit_rate": (
            round(len(range_hits) / len(range_verified) * 100, 1)
            if range_verified else None
        ),
        "direction_accuracy": (
            round(len(direction_correct) / len(direction_total) * 100, 1)
            if direction_total
            else None
        ),
    }


def _as_date(value: Any) -> Optional[date]:
    """兼容字符串 / datetime / date 的日期解析。"""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        try:
            cleaned = value.replace("Z", "+00:00")
            dt = datetime.fromisoformat(cleaned)
            return dt.date()
        except Exception:
            return None
    return None


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    args = sys.argv[1:]
    service = PredictionVerificationService()
    if "--daily" in args:
        print(json.dumps(service.run_daily(), ensure_ascii=False, indent=2, default=str))
    elif "--sync" in args:
        force = "--force" in args
        print(json.dumps(service.sync_from_market_review(force=force), ensure_ascii=False, indent=2, default=str))
    elif "--verify" in args:
        print(json.dumps(service.verify_pending(), ensure_ascii=False, indent=2, default=str))
    else:
        print(json.dumps(service.compute_summary(), ensure_ascii=False, indent=2, default=str))
