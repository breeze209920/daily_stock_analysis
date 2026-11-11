# -*- coding: utf-8 -*-
"""
静研堂 (Sanctum) 数据访问层
===================================

职责：
1. 封装静研堂全部模块的 SQLite 数据库操作
2. 座位/预约/投研工作台/在线消息/合规日志 的增删改查
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, date
from typing import Any, Dict, List, Optional

from sqlalchemy import and_, delete, select

from src.storage import (
    Base,
    DatabaseManager,
    SanctumComplianceLog,
    SanctumHolding,
    SanctumMessage,
    SanctumOnlinePresence,
    SanctumReservation,
    SanctumReviewLog,
    SanctumSeat,
    SanctumStockNote,
    SanctumUserWorkspace,
)

logger = logging.getLogger(__name__)

#: 在线心跳过期阈值（秒），超过视为离线
ONLINE_HEARTBEAT_TTL_SEC = 120


class SanctumRepository:
    """静研堂统一 Repo。"""

    def __init__(self, db_manager: Optional[DatabaseManager] = None):
        self.db = db_manager or DatabaseManager.get_instance()

    # ------------------------------------------------------------------ #
    # 座位 / 区域                                                         #
    # ------------------------------------------------------------------ #

    def list_seats(self, zone: Optional[str] = None, only_active: bool = True) -> List[Dict[str, Any]]:
        with self.db.get_session() as session:
            stmt = select(SanctumSeat)
            if zone:
                stmt = stmt.where(SanctumSeat.zone == zone)
            if only_active:
                stmt = stmt.where(SanctumSeat.status == 'active')
            stmt = stmt.order_by(SanctumSeat.zone, SanctumSeat.seat_code)
            rows = session.execute(stmt).scalars().all()
            return [_row_to_dict(r) for r in rows]

    def get_seat(self, seat_code: str) -> Optional[Dict[str, Any]]:
        with self.db.get_session() as session:
            row = session.execute(
                select(SanctumSeat).where(SanctumSeat.seat_code == seat_code)
            ).scalar_one_or_none()
            return _row_to_dict(row) if row else None

    def create_seat(self, **kwargs) -> Dict[str, Any]:
        with self.db.get_session() as session:
            obj = SanctumSeat(**kwargs)
            session.add(obj)
            session.commit()
            session.refresh(obj)
            return _row_to_dict(obj)

    # ------------------------------------------------------------------ #
    # 预约                                                                #
    # ------------------------------------------------------------------ #

    def create_reservation(self, **kwargs) -> Dict[str, Any]:
        with self.db.get_session() as session:
            obj = SanctumReservation(**kwargs)
            session.add(obj)
            session.commit()
            session.refresh(obj)
            return _row_to_dict(obj)

    def list_user_reservations(self, user_id: str, status: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        with self.db.get_session() as session:
            stmt = select(SanctumReservation).where(SanctumReservation.user_id == user_id)
            if status:
                stmt = stmt.where(SanctumReservation.status == status)
            stmt = stmt.order_by(SanctumReservation.start_time.desc()).limit(limit)
            rows = session.execute(stmt).scalars().all()
            return [_row_to_dict(r) for r in rows]

    def update_reservation_status(self, reservation_id: int, status: str, **extra) -> bool:
        with self.db.get_session() as session:
            row = session.get(SanctumReservation, reservation_id)
            if not row:
                return False
            row.status = status
            for k, v in extra.items():
                setattr(row, k, v)
            session.commit()
            return True

    def seat_is_booked(self, seat_id: int, start_time: datetime, end_time: datetime) -> bool:
        with self.db.get_session() as session:
            stmt = select(SanctumReservation).where(
                SanctumReservation.seat_id == seat_id,
                SanctumReservation.status.in_(['reserved', 'checked_in']),
                # 时间段重叠
                and_(
                    SanctumReservation.start_time < end_time,
                    SanctumReservation.end_time > start_time,
                ),
            )
            return session.execute(stmt).scalar_one_or_none() is not None

    # ------------------------------------------------------------------ #
    # 投研工作台 —— 自选股池                                             #
    # ------------------------------------------------------------------ #

    def list_workspace(self, user_id: str, group_name: Optional[str] = None) -> List[Dict[str, Any]]:
        with self.db.get_session() as session:
            stmt = select(SanctumUserWorkspace).where(SanctumUserWorkspace.user_id == user_id)
            if group_name:
                stmt = stmt.where(SanctumUserWorkspace.group_name == group_name)
            stmt = stmt.order_by(SanctumUserWorkspace.priority.desc(), SanctumUserWorkspace.code)
            rows = session.execute(stmt).scalars().all()
            return [_row_to_dict(r) for r in rows]

    def upsert_workspace(self, user_id: str, group_name: str, code: str, **kwargs) -> Dict[str, Any]:
        with self.db.get_session() as session:
            row = session.execute(
                select(SanctumUserWorkspace).where(
                    SanctumUserWorkspace.user_id == user_id,
                    SanctumUserWorkspace.group_name == group_name,
                    SanctumUserWorkspace.code == code,
                )
            ).scalar_one_or_none()
            if row:
                for k, v in kwargs.items():
                    if v is not None:
                        setattr(row, k, v)
                session.commit()
                session.refresh(row)
                return _row_to_dict(row)
            obj = SanctumUserWorkspace(
                user_id=user_id, group_name=group_name, code=code, **kwargs
            )
            session.add(obj)
            session.commit()
            session.refresh(obj)
            return _row_to_dict(obj)

    def delete_workspace(self, user_id: str, group_name: str, code: str) -> bool:
        with self.db.get_session() as session:
            result = session.execute(
                delete(SanctumUserWorkspace).where(
                    SanctumUserWorkspace.user_id == user_id,
                    SanctumUserWorkspace.group_name == group_name,
                    SanctumUserWorkspace.code == code,
                )
            )
            session.commit()
            return result.rowcount > 0

    def list_workspace_groups(self, user_id: str) -> List[str]:
        with self.db.get_session() as session:
            from sqlalchemy import distinct
            rows = session.execute(
                select(distinct(SanctumUserWorkspace.group_name)).where(
                    SanctumUserWorkspace.user_id == user_id
                )
            ).all()
            return [r[0] for r in rows if r[0]]

    # ------------------------------------------------------------------ #
    # 持仓                                                                #
    # ------------------------------------------------------------------ #

    def list_holdings(self, user_id: str) -> List[Dict[str, Any]]:
        with self.db.get_session() as session:
            rows = session.execute(
                select(SanctumHolding).where(SanctumHolding.user_id == user_id)
                .order_by(SanctumHolding.code)
            ).scalars().all()
            return [_row_to_dict(r) for r in rows]

    def upsert_holding(self, user_id: str, code: str, **kwargs) -> Dict[str, Any]:
        with self.db.get_session() as session:
            row = session.execute(
                select(SanctumHolding).where(
                    SanctumHolding.user_id == user_id, SanctumHolding.code == code
                )
            ).scalar_one_or_none()
            if row:
                for k, v in kwargs.items():
                    if v is not None:
                        setattr(row, k, v)
                session.commit()
                session.refresh(row)
                return _row_to_dict(row)
            obj = SanctumHolding(user_id=user_id, code=code, **kwargs)
            session.add(obj)
            session.commit()
            session.refresh(obj)
            return _row_to_dict(obj)

    def delete_holding(self, user_id: str, code: str) -> bool:
        with self.db.get_session() as session:
            result = session.execute(
                delete(SanctumHolding).where(
                    SanctumHolding.user_id == user_id, SanctumHolding.code == code
                )
            )
            session.commit()
            return result.rowcount > 0

    # ------------------------------------------------------------------ #
    # 个股研报笔记                                                        #
    # ------------------------------------------------------------------ #

    def list_stock_notes(self, user_id: str, code: Optional[str] = None, limit: int = 100) -> List[Dict[str, Any]]:
        with self.db.get_session() as session:
            stmt = select(SanctumStockNote).where(SanctumStockNote.user_id == user_id)
            if code:
                stmt = stmt.where(SanctumStockNote.code == code)
            stmt = stmt.order_by(SanctumStockNote.created_at.desc()).limit(limit)
            rows = session.execute(stmt).scalars().all()
            return [_row_to_dict(r) for r in rows]

    def get_stock_note(self, note_id: int) -> Optional[Dict[str, Any]]:
        with self.db.get_session() as session:
            row = session.get(SanctumStockNote, note_id)
            return _row_to_dict(row) if row else None

    def create_stock_note(self, **kwargs) -> Dict[str, Any]:
        with self.db.get_session() as session:
            obj = SanctumStockNote(**kwargs)
            session.add(obj)
            session.commit()
            session.refresh(obj)
            return _row_to_dict(obj)

    def update_stock_note(self, note_id: int, **kwargs) -> Optional[Dict[str, Any]]:
        with self.db.get_session() as session:
            row = session.get(SanctumStockNote, note_id)
            if not row:
                return None
            for k, v in kwargs.items():
                if v is not None:
                    setattr(row, k, v)
            session.commit()
            session.refresh(row)
            return _row_to_dict(row)

    def delete_stock_note(self, note_id: int) -> bool:
        with self.db.get_session() as session:
            row = session.get(SanctumStockNote, note_id)
            if not row:
                return False
            session.delete(row)
            session.commit()
            return True

    # ------------------------------------------------------------------ #
    # 复盘日志                                                            #
    # ------------------------------------------------------------------ #

    def get_review_log(self, user_id: str, log_date: date) -> Optional[Dict[str, Any]]:
        with self.db.get_session() as session:
            row = session.execute(
                select(SanctumReviewLog).where(
                    SanctumReviewLog.user_id == user_id, SanctumReviewLog.log_date == log_date
                )
            ).scalar_one_or_none()
            return _row_to_dict(row) if row else None

    def list_review_logs(self, user_id: str, limit: int = 30) -> List[Dict[str, Any]]:
        with self.db.get_session() as session:
            rows = session.execute(
                select(SanctumReviewLog).where(SanctumReviewLog.user_id == user_id)
                .order_by(SanctumReviewLog.log_date.desc())
                .limit(limit)
            ).scalars().all()
            return [_row_to_dict(r) for r in rows]

    def upsert_review_log(self, user_id: str, log_date: date, **kwargs) -> Dict[str, Any]:
        with self.db.get_session() as session:
            row = session.execute(
                select(SanctumReviewLog).where(
                    SanctumReviewLog.user_id == user_id, SanctumReviewLog.log_date == log_date
                )
            ).scalar_one_or_none()
            if row:
                for k, v in kwargs.items():
                    if v is not None:
                        setattr(row, k, v)
                session.commit()
                session.refresh(row)
                return _row_to_dict(row)
            obj = SanctumReviewLog(user_id=user_id, log_date=log_date, **kwargs)
            session.add(obj)
            session.commit()
            session.refresh(obj)
            return _row_to_dict(obj)

    def delete_review_log(self, user_id: str, log_date: date) -> bool:
        with self.db.get_session() as session:
            result = session.execute(
                delete(SanctumReviewLog).where(
                    SanctumReviewLog.user_id == user_id, SanctumReviewLog.log_date == log_date
                )
            )
            session.commit()
            return result.rowcount > 0

    # ------------------------------------------------------------------ #
    # 在线 Presence                                                       #
    # ------------------------------------------------------------------ #

    def heartbeat(
        self,
        user_id: str,
        user_name: Optional[str] = None,
        zone: Optional[str] = None,
        status_message: Optional[str] = None,
        allow_contact: Optional[bool] = None,
        avatar: Optional[str] = None,
    ) -> None:
        with self.db.get_session() as session:
            row = session.execute(
                select(SanctumOnlinePresence).where(SanctumOnlinePresence.user_id == user_id)
            ).scalar_one_or_none()
            now = datetime.now()
            if row:
                row.last_heartbeat = now
                if user_name is not None:
                    row.user_name = user_name
                if zone is not None:
                    row.zone = zone
                if status_message is not None:
                    row.status_message = status_message
                if allow_contact is not None:
                    row.allow_contact = allow_contact
                if avatar is not None:
                    row.avatar = avatar
            else:
                obj = SanctumOnlinePresence(
                    user_id=user_id,
                    user_name=user_name or user_id,
                    zone=zone or 'online',
                    status_message=status_message or '',
                    allow_contact=True if allow_contact is None else allow_contact,
                    avatar=avatar,
                    last_heartbeat=now,
                    joined_at=now,
                )
                session.add(obj)
            session.commit()

    def list_online_users(self, zone: Optional[str] = None) -> List[Dict[str, Any]]:
        cutoff = datetime.now() - timedelta(seconds=ONLINE_HEARTBEAT_TTL_SEC)
        with self.db.get_session() as session:
            stmt = select(SanctumOnlinePresence).where(
                SanctumOnlinePresence.last_heartbeat >= cutoff
            )
            if zone:
                stmt = stmt.where(SanctumOnlinePresence.zone == zone)
            stmt = stmt.order_by(SanctumOnlinePresence.last_heartbeat.desc())
            rows = session.execute(stmt).scalars().all()
            return [_row_to_dict(r) for r in rows]

    def user_offline(self, user_id: str) -> None:
        with self.db.get_session() as session:
            session.execute(
                delete(SanctumOnlinePresence).where(SanctumOnlinePresence.user_id == user_id)
            )
            session.commit()

    def set_allow_contact(self, user_id: str, allow: bool) -> None:
        with self.db.get_session() as session:
            row = session.execute(
                select(SanctumOnlinePresence).where(SanctumOnlinePresence.user_id == user_id)
            ).scalar_one_or_none()
            if row:
                row.allow_contact = allow
                session.commit()

    # ------------------------------------------------------------------ #
    # 消息                                                                #
    # ------------------------------------------------------------------ #

    def send_message(
        self,
        sender_id: str,
        sender_name: str,
        receiver_id: str,
        session_id: str,
        content: str,
        msg_type: str = 'text',
        seat_booth_code: Optional[str] = None,
        risk_check: str = 'pass',
    ) -> Dict[str, Any]:
        with self.db.get_session() as session:
            obj = SanctumMessage(
                sender_id=sender_id,
                sender_name=sender_name,
                receiver_id=receiver_id,
                session_id=session_id,
                content=content,
                msg_type=msg_type,
                seat_booth_code=seat_booth_code,
                risk_check=risk_check,
            )
            session.add(obj)
            session.commit()
            session.refresh(obj)
            return _row_to_dict(obj)

    def list_session_messages(self, session_id: str, limit: int = 200) -> List[Dict[str, Any]]:
        with self.db.get_session() as session:
            rows = session.execute(
                select(SanctumMessage).where(SanctumMessage.session_id == session_id)
                .order_by(SanctumMessage.created_at.desc())
                .limit(limit)
            ).scalars().all()
            return list(reversed([_row_to_dict(r) for r in rows]))

    def list_conversations(self, user_id: str) -> List[Dict[str, Any]]:
        """列出用户的所有会话（基于 session_id 最新一条消息）。"""
        with self.db.get_session() as session:
            from sqlalchemy import func
            # 取每个 session_id 的最新消息
            subq = (
                select(
                    SanctumMessage.session_id,
                    func.max(SanctumMessage.created_at).label('latest_at'),
                )
                .where(
                    (SanctumMessage.sender_id == user_id) | (SanctumMessage.receiver_id == user_id)
                )
                .group_by(SanctumMessage.session_id)
                .subquery()
            )
            rows = session.execute(
                select(SanctumMessage).join(
                    subq,
                    and_(
                        SanctumMessage.session_id == subq.c.session_id,
                        SanctumMessage.created_at == subq.c.latest_at,
                    ),
                ).order_by(subq.c.latest_at.desc())
            ).scalars().all()
            return [_row_to_dict(r) for r in rows]

    def mark_session_read(self, user_id: str, session_id: str) -> int:
        with self.db.get_session() as session:
            result = session.execute(
                select(SanctumMessage).where(
                    SanctumMessage.session_id == session_id,
                    SanctumMessage.receiver_id == user_id,
                    SanctumMessage.is_read == False,  # noqa: E712
                )
            ).scalars().all()
            count = len(result)
            for row in result:
                row.is_read = True
            session.commit()
            return count

    def count_unread(self, user_id: str) -> int:
        with self.db.get_session() as session:
            from sqlalchemy import func
            return session.execute(
                select(func.count()).where(
                    SanctumMessage.receiver_id == user_id,
                    SanctumMessage.is_read == False,  # noqa: E712
                )
            ).scalar_one() or 0

    # ------------------------------------------------------------------ #
    # 风控合规                                                            #
    # ------------------------------------------------------------------ #

    def log_compliance(self, **kwargs) -> None:
        with self.db.get_session() as session:
            obj = SanctumComplianceLog(**kwargs)
            session.add(obj)
            session.commit()


# ------------------------------------------------------------------ #
# 工具函数                                                             #
# ------------------------------------------------------------------ #

def _row_to_dict(row: Any) -> Dict[str, Any]:
    """把 SQLAlchemy ORM row 转成可序列化 dict（含 datetime 处理）。"""
    if row is None:
        return {}
    out: Dict[str, Any] = {}
    for col in row.__table__.columns:
        val = getattr(row, col.name, None)
        if isinstance(val, (datetime, date)):
            val = val.isoformat()
        out[col.name] = val
    return out


def make_private_session_id(a: str, b: str) -> str:
    """私聊 session_id：双方 user_id 排序拼接，确保一致。"""
    parts = sorted([a, b])
    return f"priv:{parts[0]}:{parts[1]}"


# 避免 lint 报 Base 未使用（Base 确保 metadata 注册）
assert Base is not None
