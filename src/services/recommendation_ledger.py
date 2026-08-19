# -*- coding: utf-8 -*-
"""
每日推荐-命中台账（Recommendation Ledger）v1.0
================================================

定位：把「推荐」与「真实走势」对上账，让推荐命中率可验证、可迭代
（docs/system-evaluation-20260814.md §3.1 阶段一目标）。

职责：
1. persist_recommendations()：推荐生成时落库（code+record_date 幂等，避免重复）；
2. backfill_recommendation_outcomes()：到期（record_date + horizon_days）后按真实
   日K结算 3/5 交易日收益，判定 hit/miss，供命中率/分桶统计；
3. recommendation_summary()：输出按日/总体的方向命中率与平均收益。

数据来源：DataFetcherManager.get_daily_data（多源 fallback），无未来函数——
只用 record_date 之后实际已发生的收盘价。
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, timedelta
from typing import Any, Dict, Optional

import pandas as pd
from sqlalchemy import select

from data_provider.base import DataFetcherManager
from src.storage import DatabaseManager, RecommendationRecord

logger = logging.getLogger(__name__)

HORIZON_3D = 3
HORIZON_5D = 5


def persist_recommendations(result: Dict[str, Any]) -> int:
    """把 generate_daily_recommendation 的结果落库（幂等）。返回新增行数。"""
    stocks = result.get("stocks") or []
    if not stocks:
        return 0
    today = date.today()
    db = DatabaseManager.get_instance()
    inserted = 0
    with db.get_session() as session:
        for s in stocks:
            code = str(s.get("code", "")).strip()
            if not code:
                continue
            exists = session.execute(
                select(RecommendationRecord.id).where(
                    RecommendationRecord.code == code,
                    RecommendationRecord.record_date == today,
                )
            ).first()
            if exists:
                continue
            rec = RecommendationRecord(
                code=code,
                name=s.get("name"),
                record_date=today,
                direction="up",  # 当前推荐均为看多
                score=float(s.get("accuracy_rate") or 0.5) * 100.0,
                price=float(s.get("current_price") or 0.0),
                predicted_3d_up_prob=float(s.get("predicted_3d_up_prob") or 0.5),
                predicted_5d_up_prob=float(s.get("predicted_5d_up_prob") or 0.5),
                horizon_days=HORIZON_5D,
                is_top_pick=bool(s.get("is_top_pick")),
                status="pending",
                payload=json.dumps({
                    "predicted_3d_increase": s.get("predicted_3d_increase"),
                    "predicted_5d_increase": s.get("predicted_5d_increase"),
                    "reason": s.get("reason"),
                }, ensure_ascii=False),
            )
            session.add(rec)
            inserted += 1
        session.commit()
    if inserted:
        logger.info("[RecommendationLedger] 落库推荐 %d 条（%s）", inserted, today)
    return inserted


def _future_close(
    dm: DataFetcherManager, code: str, record_date: date, n_bars: int
) -> Optional[float]:
    """取 record_date 后第 n_bars 个交易日收盘价；交易日不足返回 None。"""
    try:
        df, _ = dm.get_daily_data(
            code, start_date=(record_date - timedelta(days=2)).strftime("%Y-%m-%d"), days=30
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("[RecommendationLedger] %s 拉取失败: %s", code, exc)
        return None
    if df is None or df.empty or "date" not in df.columns:
        return None
    d = df.copy()
    d["date"] = pd.to_datetime(d["date"]).dt.date
    d = d.sort_values("date").reset_index(drop=True)
    # 从 record_date 当日（含）之后找 n_bars 个交易日
    after = d.loc[d["date"] >= record_date]
    if len(after) <= n_bars:
        return None
    return float(after.iloc[n_bars]["close"])


def backfill_recommendation_outcomes(days_back: int = 30) -> Dict[str, Any]:
    """结算到期推荐。返回 {evaluated, hit_3d, hit_5d, updated} 统计。"""
    db = DatabaseManager.get_instance()
    dm = DataFetcherManager()
    cutoff = date.today() - timedelta(days=days_back)
    stats = {"evaluated": 0, "hit_3d": 0, "hit_5d": 0, "updated": 0, "skipped": 0}
    with db.get_session() as session:
        rows = session.execute(
            select(RecommendationRecord).where(
                RecommendationRecord.status == "pending",
                RecommendationRecord.record_date <= date.today(),
                RecommendationRecord.record_date >= cutoff,
            )
        ).scalars().all()
        for rec in rows:
            if rec.record_date + timedelta(days=rec.horizon_days or HORIZON_5D) > date.today():
                stats["skipped"] += 1
                continue
            c3 = _future_close(dm, rec.code, rec.record_date, HORIZON_3D)
            c5 = _future_close(dm, rec.code, rec.record_date, HORIZON_5D)
            base = rec.price or 0.0
            if base <= 0 or c5 is None:
                stats["skipped"] += 1
                continue
            if c3 is not None:
                r3 = (c3 / base - 1.0) * 100.0
                rec.actual_return_3d = round(r3, 4)
                rec.hit_3d = bool(r3 > 0)
                if rec.hit_3d:
                    stats["hit_3d"] += 1
            r5 = (c5 / base - 1.0) * 100.0
            rec.actual_return_5d = round(r5, 4)
            rec.hit_5d = bool(r5 > 0)
            rec.status = "hit" if rec.hit_5d else "miss"
            rec.evaluated_at = datetime.now()
            stats["evaluated"] += 1
            if rec.hit_5d:
                stats["hit_5d"] += 1
            stats["updated"] += 1
        session.commit()
    if stats["evaluated"]:
        logger.info("[RecommendationLedger] 结算 %d 条：3日命中 %d / 5日命中 %d",
                    stats["evaluated"], stats["hit_3d"], stats["hit_5d"])
    return stats


def recommendation_summary(days_back: int = 30) -> Dict[str, Any]:
    """输出推荐命中率摘要（供日报/评估使用）。"""
    db = DatabaseManager.get_instance()
    since = date.today() - timedelta(days=days_back)
    with db.get_session() as session:
        rows = session.execute(
            select(RecommendationRecord).where(RecommendationRecord.record_date >= since)
        ).scalars().all()
    total = len(rows)
    evaluated = [r for r in rows if r.status != "pending"]
    hit3 = [r for r in evaluated if r.hit_3d]
    hit5 = [r for r in evaluated if r.hit_5d]
    ret5 = [r.actual_return_5d for r in evaluated if r.actual_return_5d is not None]
    return {
        "days_back": days_back,
        "total": total,
        "pending": total - len(evaluated),
        "evaluated": len(evaluated),
        "hit_rate_3d": round(len(hit3) / len(evaluated), 3) if evaluated else None,
        "hit_rate_5d": round(len(hit5) / len(evaluated), 3) if evaluated else None,
        "avg_return_5d": round(sum(ret5) / len(ret5), 4) if ret5 else None,
    }


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="推荐-命中台账")
    parser.add_argument("--backfill", action="store_true", help="结算到期推荐")
    parser.add_argument("--summary", action="store_true", help="输出命中率摘要")
    parser.add_argument("--days", type=int, default=30)
    args = parser.parse_args()

    if args.backfill or not args.summary:
        print("backfill:", backfill_recommendation_outcomes(days_back=args.days))
    if args.summary:
        print("summary:", json.dumps(recommendation_summary(days_back=args.days), ensure_ascii=False))
