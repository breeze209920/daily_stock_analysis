# -*- coding: utf-8 -*-
"""
===================================
新股识别与提醒数据访问层 (New Stock Repository)
===================================

职责：
1. 封装 new_stock_registry / new_stock_notices / new_stock_review_logs /
   new_stock_accuracy_snapshots 四张表的读写
2. 提供台账 upsert、提醒去重写入与准确率聚合接口
"""

from __future__ import annotations

import logging
from datetime import date, datetime
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, select

from src.storage import (
    DatabaseManager,
    NewStockAccuracySnapshot,
    NewStockNotice,
    NewStockRegistry,
    NewStockReviewLog,
)

logger = logging.getLogger(__name__)


class NewStockRepository:
    """新股识别台账数据访问层"""

    def __init__(self, db_manager: Optional[DatabaseManager] = None):
        self.db = db_manager or DatabaseManager.get_instance()

    # ------------------------------------------------------------------
    # 1. 台账主表 (NewStockRegistry)
    # ------------------------------------------------------------------
    def get_by_code(self, code: str) -> Optional[NewStockRegistry]:
        """按股票代码获取新股台账记录"""
        try:
            with self.db.get_session() as session:
                return session.execute(
                    select(NewStockRegistry).where(NewStockRegistry.code == code).limit(1)
                ).scalar_one_or_none()
        except Exception as e:  # noqa: BLE001 - DB 边界降级（审计 H3 第二批）
            logger.error(f"获取新股台账 {code} 失败: {e}", exc_info=True)
            return None

    def list_registry(self, limit: int = 100) -> List[NewStockRegistry]:
        """按上市首个交易日倒序返回台账记录"""
        try:
            with self.db.get_session() as session:
                rows = session.execute(
                    select(NewStockRegistry)
                    .order_by(
                        NewStockRegistry.first_trading_date.desc(),
                        NewStockRegistry.code.asc(),
                    )
                    .limit(max(1, int(limit)))
                ).scalars().all()
                return list(rows)
        except Exception as e:  # noqa: BLE001 - DB 边界降级（审计 H3 第二批）
            logger.error(f"查询新股台账列表失败: {e}", exc_info=True)
            return []

    def upsert_registry(
        self, code: str, fields: Dict[str, Any]
    ) -> Tuple[Optional[NewStockRegistry], bool]:
        """插入或更新单只新股台账，返回 (记录, 是否新建)"""
        try:
            with self.db.get_session() as session:
                row = session.execute(
                    select(NewStockRegistry).where(NewStockRegistry.code == code).limit(1)
                ).scalar_one_or_none()
                created = row is None
                if created:
                    row = NewStockRegistry(code=code, created_at=datetime.now())
                    session.add(row)
                for key, value in fields.items():
                    setattr(row, key, value)
                row.updated_at = datetime.now()
                session.commit()
                session.refresh(row)
                return row, created
        except Exception as e:
            logger.error(f"写入新股台账 {code} 失败: {e}", exc_info=True)
            return None, False

    def count_by_flags(self) -> Dict[str, int]:
        """聚合台账的验证/冲突/复核状态计数"""
        result = {
            "total": 0,
            "verified": 0,
            "conflicts": 0,
            "unverified": 0,
            "reviewed": 0,
        }
        try:
            with self.db.get_session() as session:
                result["total"] = int(
                    session.execute(select(func.count(NewStockRegistry.id))).scalar() or 0
                )
                result["verified"] = int(
                    session.execute(
                        select(func.count(NewStockRegistry.id)).where(
                            NewStockRegistry.verified.is_(True)
                        )
                    ).scalar()
                    or 0
                )
                result["conflicts"] = int(
                    session.execute(
                        select(func.count(NewStockRegistry.id)).where(
                            NewStockRegistry.conflict.is_(True)
                        )
                    ).scalar()
                    or 0
                )
                result["unverified"] = int(
                    session.execute(
                        select(func.count(NewStockRegistry.id)).where(
                            NewStockRegistry.verified.is_(False),
                            NewStockRegistry.conflict.is_(False),
                        )
                    ).scalar()
                    or 0
                )
                # 本地日线仓库没有对应行情（first_bar_date 为空）的台账数，
                # 用于区分「仓库股票池未覆盖」与其它未验证原因。
                result["warehouse_uncovered"] = int(
                    session.execute(
                        select(func.count(NewStockRegistry.id)).where(
                            NewStockRegistry.first_bar_date.is_(None)
                        )
                    ).scalar()
                    or 0
                )
                result["reviewed"] = int(
                    session.execute(
                        select(func.count(NewStockRegistry.id)).where(
                            NewStockRegistry.review_status.in_(("confirmed", "rejected"))
                        )
                    ).scalar()
                    or 0
                )
        except Exception as e:  # noqa: BLE001 - DB 边界降级（审计 H3 第二批）
            logger.error(f"聚合新股台账状态失败: {e}", exc_info=True)
        return result

    # ------------------------------------------------------------------
    # 2. 提醒台账 (NewStockNotice)
    # ------------------------------------------------------------------
    def create_notice_if_absent(
        self, fields: Dict[str, Any]
    ) -> Tuple[Optional[NewStockNotice], bool]:
        """按 (code, notice_type, trading_date) 去重写入提醒，返回 (记录, 是否新建)"""
        try:
            with self.db.get_session() as session:
                existing = session.execute(
                    select(NewStockNotice)
                    .where(
                        NewStockNotice.code == fields.get("code"),
                        NewStockNotice.notice_type == fields.get("notice_type"),
                        NewStockNotice.trading_date == fields.get("trading_date"),
                    )
                    .limit(1)
                ).scalar_one_or_none()
                if existing is not None:
                    return existing, False
                row = NewStockNotice(**fields)
                session.add(row)
                session.commit()
                session.refresh(row)
                return row, True
        except Exception as e:
            logger.error(f"写入新股提醒失败: {e}", exc_info=True)
            return None, False

    def list_notices(self, trading_date: date) -> List[NewStockNotice]:
        """获取指定交易日的提醒列表"""
        try:
            with self.db.get_session() as session:
                rows = session.execute(
                    select(NewStockNotice)
                    .where(NewStockNotice.trading_date == trading_date)
                    .order_by(NewStockNotice.id.asc())
                ).scalars().all()
                return list(rows)
        except Exception as e:  # noqa: BLE001 - DB 边界降级（审计 H3 第二批）
            logger.error(f"查询新股提醒失败: {e}", exc_info=True)
            return []

    # ------------------------------------------------------------------
    # 3. 复核日志 (NewStockReviewLog)
    # ------------------------------------------------------------------
    def add_review_log(self, fields: Dict[str, Any]) -> Optional[NewStockReviewLog]:
        """写入一条人工复核日志"""
        try:
            with self.db.get_session() as session:
                row = NewStockReviewLog(**fields)
                session.add(row)
                session.commit()
                session.refresh(row)
                return row
        except Exception as e:
            logger.error(f"写入新股复核日志失败: {e}", exc_info=True)
            return None

    def count_corrections(self) -> int:
        """统计被人工纠正过的股票数量（按代码去重）"""
        try:
            with self.db.get_session() as session:
                return int(
                    session.execute(
                        select(func.count(func.distinct(NewStockReviewLog.code))).where(
                            NewStockReviewLog.decision == "correct"
                        )
                    ).scalar()
                    or 0
                )
        except Exception as e:  # noqa: BLE001 - DB 边界降级（审计 H3 第二批）
            logger.error(f"统计新股纠正数失败: {e}", exc_info=True)
            return 0

    # ------------------------------------------------------------------
    # 4. 准确率快照 (NewStockAccuracySnapshot)
    # ------------------------------------------------------------------
    def upsert_snapshot(
        self, snapshot_date: date, fields: Dict[str, Any]
    ) -> Optional[NewStockAccuracySnapshot]:
        """按 snapshot_date 唯一 upsert 当日准确率快照"""
        try:
            with self.db.get_session() as session:
                row = session.execute(
                    select(NewStockAccuracySnapshot)
                    .where(NewStockAccuracySnapshot.snapshot_date == snapshot_date)
                    .limit(1)
                ).scalar_one_or_none()
                if row is None:
                    row = NewStockAccuracySnapshot(
                        snapshot_date=snapshot_date, created_at=datetime.now()
                    )
                    session.add(row)
                for key, value in fields.items():
                    setattr(row, key, value)
                session.commit()
                session.refresh(row)
                return row
        except Exception as e:
            logger.error(f"写入新股准确率快照失败: {e}", exc_info=True)
            return None
