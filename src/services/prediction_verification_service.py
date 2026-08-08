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
from src.storage import DatabaseManager, MarketReviewAnalysis, StockPredictionRecord

logger = logging.getLogger(__name__)

# 验证窗口（未来第 N 个交易日收盘 vs 预测基准收盘）
VERIFY_HORIZONS = (1, 3, 5, 10)
# 短期预测代表窗口 / 中期预测代表窗口（对齐 market_review 的 1-3 日、1-2 周口径）
SHORT_VERIFY_HORIZON = 3
MEDIUM_VERIFY_HORIZON = 10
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
        fwd_return: float,
    ) -> Optional[bool]:
        """P2 改进版方向命中判定。

        变更：
        1. 加入摩擦成本门槛（印花税+佣金约 0.15%），涨幅仅 0.01% 不再算命中
        2. 震荡方向（看震荡）不再返回 None 剔除，而是按区间命中判定
           避免剔除震荡样本造成存活者偏差和虚高胜率统计
        """
        # 印花税 + 佣金 + 滑点约 0.15%（双向成本 0.3%，单边用 0.15%）
        FRICTION_COST_PCT = 0.0015

        if horizon >= MEDIUM_VERIFY_HORIZON:
            direction = row.medium_direction
        else:
            direction = row.short_direction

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
        from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError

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
                    if actual and actual > 0:
                        verify[str(h)] = {
                            "fwd_return": round(actual / base - 1, 4),
                            "actual_close": round(actual, 2),
                        }
            if not verify:
                continue
            # 仅在全部验证窗口数据齐备时标记已验证；否则保留部分结果等待后续补验
            complete = (idx0 + max(self.horizons)) < len(dates)
            for h, v in verify.items():
                v["hit"] = self._is_hit(row, int(h), v["fwd_return"])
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
        """聚合单窗口指标：方向命中率 / 平均收益 / 样本数。"""
        hits, directional, returns = 0, 0, []
        for row in rows:
            verify = {}
            try:
                verify = json.loads(row.verify_horizons) if row.verify_horizons else {}
            except (TypeError, ValueError):
                verify = {}
            v = verify.get(str(horizon))
            if not v or "fwd_return" not in v:
                continue
            returns.append(float(v["fwd_return"]))
            if v.get("hit") is not None:
                directional += 1
                if v["hit"]:
                    hits += 1
        return {
            "samples": len(returns),
            "directional": directional,
            "hit_rate": round(hits / directional * 100, 1) if directional else None,
            "avg_return": round(sum(returns) / len(returns), 4) if returns else None,
        }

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
