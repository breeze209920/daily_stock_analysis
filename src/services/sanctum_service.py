# -*- coding: utf-8 -*-
"""
静研堂 (Sanctum) 业务服务层
===================================

职责：
1. 封装静研堂全部业务逻辑，供 API 和后台调用
2. 风控关键词检测（禁止荐股/承诺收益等）
3. 与现有系统个股数据做松耦合集成
"""

from __future__ import annotations

import logging
import os
import re
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional

from src.repositories.sanctum_repo import SanctumRepository, make_private_session_id

logger = logging.getLogger(__name__)


# ------------------------------------------------------------------ #
# Feature flag — SANCTUM_ENABLED                                       #
# ------------------------------------------------------------------ #
def _env_flag(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name, "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off", ""):
        return default if raw == "" else False
    return default


def sanctum_enabled() -> bool:
    """静研堂整体开关；默认 false，由 .env SANCTUM_ENABLED 控制。"""
    return _env_flag("SANCTUM_ENABLED", default=False)


def _require_sanctum_enabled() -> None:
    """FastAPI endpoint 门控：未启用时 raise HTTPException(503)。"""
    from fastapi import HTTPException
    if not sanctum_enabled():
        raise HTTPException(status_code=503, detail="静研堂功能未启用（SANCTUM_ENABLED=false）")

# ------------------------------------------------------------------ #
# 风控关键词 —— 严禁荐股/喊单/收益承诺                                  #
# ------------------------------------------------------------------ #
# 命中即警告，严重即阻断发送
RISK_KEYWORDS_BLOCKED = [
    # 收益承诺/荐股话术
    r"稳赚", r"必赚", r"包赚", r"百分百", r"保证收益", r"保本",
    r"今天必涨", r"明天必涨", r"一周翻倍",
    # 喊单/指令式荐股
    r"满仓", r"梭哈", r"全仓买入", r"立刻买入", r"马上买入",
    r"喊单", r"带单",
    # 拉群/代操盘
    r"代操盘", r"代客理财", r"拉群", r"私信.*领",
]

# 轻度警告词（标记但不阻断）
RISK_KEYWORDS_WARN = [
    r"目标价", r"目标位", r"压力位", r"支撑位",
    r"买入点位", r"卖出点位", r"抄底", r"逃顶",
]


class SanctumService:
    """静研堂统一 Service 门面。"""

    def __init__(self, repo: Optional[SanctumRepository] = None):
        self.repo = repo or SanctumRepository()

    # ============================================================== #
    # 风控检测                                                         #
    # ============================================================== #

    def risk_scan(self, text: str) -> Dict[str, Any]:
        """扫描消息是否违规。返回 { risk: 'pass'|'warn'|'block', hits: [...] }。"""
        if not text:
            return {"risk": "pass", "hits": []}
        lower = text.lower()
        hits_blocked = [p for p in RISK_KEYWORDS_BLOCKED if re.search(p, text, re.IGNORECASE)]
        hits_warn = [p for p in RISK_KEYWORDS_WARN if re.search(p, text, re.IGNORECASE)]
        risk = "pass"
        if hits_blocked:
            risk = "block"
        elif hits_warn:
            risk = "warn"
        return {"risk": risk, "hits": hits_blocked + hits_warn}

    # ============================================================== #
    # 座位 / 区域                                                      #
    # ============================================================== #

    def list_seats(self, zone: Optional[str] = None) -> List[Dict[str, Any]]:
        return self.repo.list_seats(zone=zone)

    def get_seat(self, seat_code: str) -> Optional[Dict[str, Any]]:
        return self.repo.get_seat(seat_code)

    def admin_create_seat(self, **kwargs) -> Dict[str, Any]:
        return self.repo.create_seat(**kwargs)

    # ============================================================== #
    # 预约                                                             #
    # ============================================================== #

    def reserve_seat(
        self,
        user_id: str,
        user_name: str,
        seat_code: str,
        start_time: datetime,
        end_time: datetime,
        notes: Optional[str] = None,
    ) -> Dict[str, Any]:
        seat = self.repo.get_seat(seat_code)
        if not seat:
            raise ValueError(f"座位 {seat_code} 不存在")
        if seat.get("status") != "active":
            raise ValueError(f"座位 {seat_code} 已停用")
        seat_id = seat["id"]
        if self.repo.seat_is_booked(seat_id, start_time, end_time):
            raise ValueError(f"座位 {seat_code} 该时段已被预约")
        total = seat.get("hourly_rate", 0.0) * max(
            0.5, (end_time - start_time).total_seconds() / 3600
        )
        return self.repo.create_reservation(
            seat_id=seat_id,
            seat_code=seat_code,
            user_id=user_id,
            user_name=user_name,
            start_time=start_time,
            end_time=end_time,
            notes=notes,
            total_amount=round(total, 2),
        )

    def list_user_reservations(
        self, user_id: str, status: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        return self.repo.list_user_reservations(user_id=user_id, status=status)

    def cancel_reservation(self, reservation_id: int, user_id: str) -> bool:
        # 简单权限校验：只有本人可取消
        reservations = self.repo.list_user_reservations(user_id=user_id)
        target = next((r for r in reservations if r["id"] == reservation_id), None)
        if not target or target.get("status") in ("checked_in", "completed"):
            return False
        return self.repo.update_reservation_status(reservation_id, "cancelled")

    def check_in(self, reservation_id: int) -> bool:
        return self.repo.update_reservation_status(
            reservation_id, "checked_in", check_in_at=datetime.now()
        )

    def check_out(self, reservation_id: int) -> bool:
        return self.repo.update_reservation_status(
            reservation_id, "completed", check_out_at=datetime.now()
        )

    # ============================================================== #
    # 投研工作台                                                       #
    # ============================================================== #

    def get_workspace_groups(self, user_id: str) -> List[str]:
        return self.repo.list_workspace_groups(user_id)

    def get_workspace(self, user_id: str, group_name: Optional[str] = None) -> List[Dict[str, Any]]:
        return self.repo.list_workspace(user_id=user_id, group_name=group_name)

    def add_to_workspace(
        self, user_id: str, group_name: str, code: str, name: Optional[str] = None,
        market: Optional[str] = None, tags: Optional[str] = None,
        notes: Optional[str] = None, source: str = "sanctum",
    ) -> Dict[str, Any]:
        return self.repo.upsert_workspace(
            user_id=user_id, group_name=group_name, code=code,
            name=name, market=market, tags=tags, notes=notes, source=source,
        )

    def remove_from_workspace(self, user_id: str, group_name: str, code: str) -> bool:
        return self.repo.delete_workspace(user_id=user_id, group_name=group_name, code=code)

    # --- 与系统 watchlist 集成 ---

    def sync_from_system_watchlist(self, user_id: str, group_name: str = "系统自选") -> int:
        """从系统 watchlist 同步到静研堂工作区，source='system'。"""
        try:
            from src.services.watchlist_service import WatchlistService
            items = WatchlistService().list_all()
        except Exception as exc:  # noqa: BLE001
            logger.warning("从系统 watchlist 同步失败: %s", exc)
            return 0
        count = 0
        for item in items:
            symbol = item.get("symbol") or ""
            if not symbol:
                continue
            self.repo.upsert_workspace(
                user_id=user_id,
                group_name=group_name,
                code=symbol.upper(),
                name=item.get("name"),
                market=item.get("market"),
                notes=item.get("note") or item.get("n1_info") or item.get("n2_info"),
                source="system",
            )
            count += 1
        return count

    # --- 持仓 ---

    def list_holdings(self, user_id: str) -> List[Dict[str, Any]]:
        return self.repo.list_holdings(user_id)

    def upsert_holding(
        self, user_id: str, code: str, name: Optional[str] = None,
        market: Optional[str] = None, notes: Optional[str] = None,
        tags: Optional[str] = None,
    ) -> Dict[str, Any]:
        return self.repo.upsert_holding(
            user_id=user_id, code=code, name=name, market=market,
            notes=notes, tags=tags,
        )

    def remove_holding(self, user_id: str, code: str) -> bool:
        return self.repo.delete_holding(user_id, code)

    # --- 个股研报笔记 ---

    def list_stock_notes(
        self, user_id: str, code: Optional[str] = None, limit: int = 100
    ) -> List[Dict[str, Any]]:
        return self.repo.list_stock_notes(user_id, code=code, limit=limit)

    def get_stock_note(self, note_id: int) -> Optional[Dict[str, Any]]:
        return self.repo.get_stock_note(note_id)

    def create_stock_note(
        self, user_id: str, code: str, title: str, content: str,
        name: Optional[str] = None, category: str = "研报摘要",
        tags: Optional[str] = None, image_refs: Optional[str] = None,
    ) -> Dict[str, Any]:
        return self.repo.create_stock_note(
            user_id=user_id, code=code, name=name, title=title,
            category=category, content=content, tags=tags, image_refs=image_refs,
        )

    def update_stock_note(self, note_id: int, **kwargs) -> Optional[Dict[str, Any]]:
        return self.repo.update_stock_note(note_id, **kwargs)

    def delete_stock_note(self, note_id: int) -> bool:
        return self.repo.delete_stock_note(note_id)

    # --- 复盘日志 ---

    def get_review_log(self, user_id: str, log_date: date) -> Optional[Dict[str, Any]]:
        return self.repo.get_review_log(user_id, log_date)

    def list_review_logs(self, user_id: str, limit: int = 30) -> List[Dict[str, Any]]:
        return self.repo.list_review_logs(user_id, limit=limit)

    def save_review_log(
        self, user_id: str, log_date: date,
        mood: Optional[str] = None,
        market_observation: Optional[str] = None,
        trades_summary: Optional[str] = None,
        lessons: Optional[str] = None,
        gratitude: Optional[str] = None,
        stocks_focused: Optional[str] = None,
    ) -> Dict[str, Any]:
        return self.repo.upsert_review_log(
            user_id=user_id, log_date=log_date,
            mood=mood, market_observation=market_observation,
            trades_summary=trades_summary, lessons=lessons,
            gratitude=gratitude, stocks_focused=stocks_focused,
        )

    def delete_review_log(self, user_id: str, log_date: date) -> bool:
        return self.repo.delete_review_log(user_id, log_date)

    # ============================================================== #
    # 在线 Presence & 消息                                              #
    # ============================================================== #

    def heartbeat(
        self,
        user_id: str,
        user_name: Optional[str] = None,
        zone: Optional[str] = None,
        status_message: Optional[str] = None,
        allow_contact: Optional[bool] = None,
        avatar: Optional[str] = None,
    ) -> None:
        self.repo.heartbeat(
            user_id=user_id, user_name=user_name, zone=zone,
            status_message=status_message, allow_contact=allow_contact,
            avatar=avatar,
        )

    def mark_offline(self, user_id: str) -> None:
        self.repo.user_offline(user_id)

    def list_online_users(self, zone: Optional[str] = None, exclude_user_id: Optional[str] = None) -> List[Dict[str, Any]]:
        users = self.repo.list_online_users(zone=zone)
        if exclude_user_id:
            users = [u for u in users if u.get("user_id") != exclude_user_id]
        # 不返回 allow_contact=False 的用户的敏感信息（实际仍返回，由客户端决定是否展示）
        return users

    def set_allow_contact(self, user_id: str, allow: bool) -> None:
        self.repo.set_allow_contact(user_id, allow)

    def check_online_user_contactable(self, target_user_id: str) -> bool:
        """目标用户是否允许他人联系。"""
        online = self.repo.list_online_users()
        for u in online:
            if u.get("user_id") == target_user_id:
                return bool(u.get("allow_contact", True))
        return False  # 不在线不允许发

    def send_private_message(
        self, sender_id: str, sender_name: str, receiver_id: str, content: str,
        seat_booth_code: Optional[str] = None,
    ) -> Dict[str, Any]:
        # 先风控
        scan = self.risk_scan(content)
        risk_check = scan["risk"]
        session_id = make_private_session_id(sender_id, receiver_id)
        # 记录风险命中
        if scan["hits"]:
            self.repo.log_compliance(
                user_id=sender_id,
                actor_id="system",
                action="message_scan",
                target=session_id,
                reason=f"risk={risk_check}, hits={scan['hits']}",
            )
        if risk_check == "block":
            raise PermissionError("消息涉嫌违规（荐股/喊单/收益承诺），已被阻断")
        # 检查目标是否允许联系
        if receiver_id != sender_id and not self.check_online_user_contactable(receiver_id):
            raise PermissionError("对方暂时不接受新的沟通请求")
        return self.repo.send_message(
            sender_id=sender_id,
            sender_name=sender_name,
            receiver_id=receiver_id,
            session_id=session_id,
            content=content,
            risk_check=risk_check,
            seat_booth_code=seat_booth_code,
        )

    def list_session_messages(self, session_id: str, limit: int = 200) -> List[Dict[str, Any]]:
        return self.repo.list_session_messages(session_id, limit=limit)

    def list_conversations(self, user_id: str) -> List[Dict[str, Any]]:
        return self.repo.list_conversations(user_id)

    def mark_session_read(self, user_id: str, session_id: str) -> int:
        return self.repo.mark_session_read(user_id, session_id)

    def count_unread(self, user_id: str) -> int:
        return self.repo.count_unread(user_id)

    def build_private_session_id(self, a: str, b: str) -> str:
        return make_private_session_id(a, b)
