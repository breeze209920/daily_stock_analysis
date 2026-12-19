# -*- coding: utf-8 -*-
"""模拟撮合与订单服务：下单、撮合、持仓维护、T+1、成交记录。

撮合口径
    - 成交价：市价单按最新参考价；限价单需价格可达（买：参考价 ≤ 限价；卖：参考价 ≥ 限价），
      成交价取参考价（不优于委托价）；
    - 涨跌停/停牌：复用 ``src/core/price_limit.py`` + ``src/stock_platform/trading_rules.py``
      的板块口径；一字板买不进/卖不出、停牌当日不成交 → 委托置为挂单等待下一根 bar；
      价格越界 → 直接拒单；
    - 费用：复用 ``src/core/trading_costs.py``（佣金双向、印花税仅卖出、最低佣金）；
    - T+1：买入当日不可卖，``available_quantity`` 在下一个交易日开盘前由 ``roll_t_plus_one`` 解开。
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import select

from src.sim_trading.accounts import (
    ZERO,
    SimAccountError,
    compute_equity,
    freeze_cash,
    get_account_row,
    settle_buy,
    settle_sell,
    to_float,
    to_money,
)
from src.sim_trading.constants import (
    MANUAL_UNDO_WINDOW_SECONDS,
    ORDER_SIDES,
    ORDER_TYPES,
)
from src.sim_trading.database import get_sim_database
from src.sim_trading.models import (
    SimAccount,
    SimCashLedger,
    SimIntervention,
    SimOrder,
    SimPosition,
    SimTrade,
    iso_utc,
    utcnow_naive,
)
from src.sim_trading.pricing import fetch_reference_bar, resolve_market, resolve_name

# 一字板/停牌 → 挂单等待；越界 → 拒单
_RETRY_BLOCK_REASONS = frozenset({"limit_up_sealed", "limit_down_sealed", "suspended"})


class SimOrderError(SimAccountError):
    pass


def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


def _manual_undo_fields(row: SimOrder) -> dict[str, Any]:
    """人工买入建仓单的「撤销窗口」只读字段（供前端渲染倒计时）。

    只对 ``source=manual`` + ``side=buy`` + ``status=filled`` 的单给出真实值，
    其余单一律返回 空值，避免影响既有订单展示。
    """
    blank = {
        "manual_undo_eligible": False,
        "manual_undo_deadline": None,
        "manual_undo_remaining_seconds": None,
    }
    if row.source != "manual" or row.side != "buy" or row.status != "filled":
        return blank
    if row.filled_at is None:
        return blank
    deadline = row.filled_at + timedelta(seconds=MANUAL_UNDO_WINDOW_SECONDS)
    remaining = (deadline - utcnow_naive()).total_seconds()
    return {
        "manual_undo_eligible": remaining > 0,
        "manual_undo_deadline": iso_utc(deadline),
        "manual_undo_remaining_seconds": max(0, int(remaining)),
    }


def serialize_order(row: SimOrder, *, reverted: bool = False) -> dict[str, Any]:
    """序列化委托。``reverted=True`` 表示该单是被「10 分钟内撤销建仓」回滚过的单。"""
    payload = {
        "id": int(row.id),
        "account_id": int(row.account_id),
        "symbol": row.symbol,
        "name": row.name,
        "market": row.market,
        "side": row.side,
        "order_type": row.order_type,
        "quantity": float(row.quantity or 0.0),
        "limit_price": to_float(row.limit_price),
        "reference_price": to_float(row.reference_price),
        "effective_date": str(row.effective_date or ""),
        "reference_source": str(row.reference_source or ""),
        "quantity_filled": float(row.quantity_filled or 0.0),
        "avg_fill_price": to_float(row.avg_fill_price),
        "fee": to_float(row.fee),
        "realized_pnl": to_float(row.realized_pnl),
        "status": row.status,
        "source": row.source,
        "strategy_id": row.strategy_id,
        "reason": row.reason,
        "error_message": row.error_message,
        "created_at": iso_utc(row.created_at),
        "updated_at": iso_utc(row.updated_at),
        "filled_at": iso_utc(row.filled_at),
    }
    payload.update(_manual_undo_fields(row))
    # 撤销留痕：撤销原因写在 error_message 里，这里显式告知前端这是「撤销建仓」而非普通撤单
    payload["undo_reverted"] = bool(reverted)
    payload["undo_detail"] = row.error_message if reverted else None
    return payload


def serialize_trade(row: SimTrade) -> dict[str, Any]:
    return {
        "id": int(row.id),
        "account_id": int(row.account_id),
        "order_id": row.order_id,
        "symbol": row.symbol,
        "name": row.name,
        "side": row.side,
        "price": to_float(row.price),
        "quantity": float(row.quantity or 0.0),
        "notional": to_float(row.notional),
        "fee": to_float(row.fee),
        "realized_pnl": to_float(row.realized_pnl),
        "source": row.source,
        "strategy_id": row.strategy_id,
        "created_at": iso_utc(row.created_at),
    }


def serialize_position(row: SimPosition) -> dict[str, Any]:
    quantity = float(row.quantity or 0.0)
    last_price = to_float(row.last_price)
    cost = to_float(row.avg_cost)
    market_value = to_money(Decimal(str(last_price)) * Decimal(str(quantity)))
    cost_value = to_money(Decimal(str(cost)) * Decimal(str(quantity)))
    return {
        "id": int(row.id),
        "account_id": int(row.account_id),
        "symbol": row.symbol,
        "name": row.name,
        "market": row.market,
        "quantity": quantity,
        "available_quantity": float(row.available_quantity or 0.0),
        "frozen_quantity": float(row.frozen_quantity or 0.0),
        "avg_cost": cost,
        "last_price": last_price,
        "market_value": to_float(market_value),
        "unrealized_pnl": to_float(market_value - cost_value),
        "pnl_pct": (round((last_price / cost - 1) * 100, 2) if cost > 0 else 0.0),
        "realized_pnl": to_float(row.realized_pnl),
        "updated_at": iso_utc(row.updated_at),
    }


def roll_t_plus_one(session, account: SimAccount, *, today: Optional[date] = None) -> bool:
    """把持仓的当日不可卖数量解冻（T+1）。同一交易日只执行一次。"""
    trade_day = (today or date.today()).isoformat()
    if (account.last_roll_date or "") == trade_day:
        return False
    for position in session.scalars(
        select(SimPosition).where(SimPosition.account_id == int(account.id))
    ).all():
        # 保留挂单卖出的冻结数量，避免 T+1 解冻把冻结一起抹掉
        position.available_quantity = max(
            0.0, float(position.quantity or 0.0) - float(position.frozen_quantity or 0.0)
        )
    account.last_roll_date = trade_day
    return True


class SimOrderService:
    def __init__(self, database=None) -> None:
        self._database = database or get_sim_database()

    # ---- 查询 ----
    def list_orders(
        self,
        *,
        account_id: int,
        user_id: int,
        status: Optional[str] = None,
        source: Optional[str] = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        with self._database.transaction() as session:
            self._require_account(session, account_id=account_id, user_id=user_id)
            query = select(SimOrder).where(SimOrder.account_id == int(account_id))
            if status:
                query = query.where(SimOrder.status == status)
            if source:
                query = query.where(SimOrder.source == source)
            rows = list(
                session.scalars(
                    query.order_by(SimOrder.id.desc()).limit(max(1, min(int(limit), 1000)))
                ).all()
            )
            reverted_ids = self._reverted_order_ids(session, [row.id for row in rows])
            return [
                serialize_order(row, reverted=row.id in reverted_ids)
                for row in rows
            ]

    def _reverted_order_ids(self, session, order_ids: list[int]) -> set[int]:
        """哪些委托是被「撤销建仓」回滚过的（以资金流水 ``undo_buy`` 为准，不依赖文案）。"""
        ids = [int(i) for i in order_ids if i is not None]
        if not ids:
            return set()
        rows = session.scalars(
            select(SimCashLedger.ref_id).where(
                SimCashLedger.event_type == "undo_buy",
                SimCashLedger.ref_type == "order",
                SimCashLedger.ref_id.in_(ids),
            )
        ).all()
        return {int(value) for value in rows if value is not None}

    def list_trades(
        self, *, account_id: int, user_id: int, limit: int = 200
    ) -> list[dict[str, Any]]:
        with self._database.transaction() as session:
            self._require_account(session, account_id=account_id, user_id=user_id)
            rows = list(
                session.scalars(
                    select(SimTrade)
                    .where(SimTrade.account_id == int(account_id))
                    .order_by(SimTrade.id.desc())
                    .limit(max(1, min(int(limit), 2000)))
                ).all()
            )
            return [serialize_trade(row) for row in rows]

    def list_positions(self, *, account_id: int, user_id: int) -> list[dict[str, Any]]:
        with self._database.transaction() as session:
            self._require_account(session, account_id=account_id, user_id=user_id)
            rows = list(
                session.scalars(
                    select(SimPosition)
                    .where(SimPosition.account_id == int(account_id))
                    .order_by(SimPosition.symbol)
                ).all()
            )
            return [serialize_position(row) for row in rows]

    def list_interventions(
        self, *, account_id: int, user_id: int, limit: int = 200
    ) -> list[dict[str, Any]]:
        with self._database.transaction() as session:
            self._require_account(session, account_id=account_id, user_id=user_id)
            rows = list(
                session.scalars(
                    select(SimIntervention)
                    .where(SimIntervention.account_id == int(account_id))
                    .order_by(SimIntervention.id.desc())
                    .limit(max(1, min(int(limit), 1000)))
                ).all()
            )
            return [
                {
                    "id": int(row.id),
                    "account_id": int(row.account_id),
                    "strategy_id": row.strategy_id,
                    "order_id": row.order_id,
                    "actor": row.actor,
                    "action": row.action,
                    "detail_json": row.detail_json,
                    "note": row.note,
                    "created_at": iso_utc(row.created_at),
                }
                for row in rows
            ]

    # ---- 下单 ----
    def place_order(
        self,
        *,
        account_id: int,
        user_id: int,
        symbol: str,
        side: str,
        quantity: Any,
        order_type: str = "market",
        limit_price: Any = 0,
        effective_date: str = "",
        source: str = "manual",
        strategy_id: Optional[int] = None,
        reason: str = "",
        note: str = "",
        name: str = "",
    ) -> dict[str, Any]:
        clean_side = str(side or "").strip().lower()
        clean_type = str(order_type or "market").strip().lower()
        if clean_side not in ORDER_SIDES:
            raise SimOrderError("invalid_side", f"不支持的买卖方向：{side}")
        if clean_type not in ORDER_TYPES:
            raise SimOrderError("invalid_order_type", f"不支持的委托类型：{order_type}")

        qty = float(quantity or 0)
        if qty <= 0:
            raise SimOrderError("invalid_quantity", "委托数量必须大于 0")

        effective = str(effective_date or "").strip()
        if effective:
            try:
                effective = date.fromisoformat(effective).isoformat()
            except ValueError as exc:
                raise SimOrderError(
                    "invalid_effective_date",
                    "预测委托的生效日期必须是 YYYY-MM-DD",
                ) from exc

        code = str(symbol or "").strip()
        if not code:
            raise SimOrderError("invalid_symbol", "标的代码不能为空")
        resolved_name = (name or "").strip() or resolve_name(code)

        reference = fetch_reference_bar(code)
        price = float(reference.get("price") or 0.0)
        if price <= 0:
            raise SimOrderError(
                "no_market_data", f"{code} 取不到行情，无法下单（可稍后重试）", status_code=503
            )

        limit = to_money(limit_price)
        with self._database.transaction(immediate=True) as session:
            account = self._require_account(session, account_id=account_id, user_id=user_id)
            if roll_t_plus_one(session, account):
                # 新交易日的第一笔操作：清掉上一日未成交的自动买单（挂单不跨日）
                self._expire_stale_buy_orders(session, account)

            order = SimOrder(
                account_id=account.id,
                user_id=int(user_id),
                symbol=code,
                name=resolved_name,
                market=resolve_market(code),
                side=clean_side,
                order_type=clean_type,
                quantity=qty,
                limit_price=limit,
                reference_price=to_money(price),
                effective_date=effective,
                reference_source=str(reference.get("source") or ""),
                status="pending",
                # auto=自动操盘 / manual=人工 / follow=跟随清单（三者共用同一撮合链路）
                source=source if source in {"auto", "manual", "follow"} else "manual",
                strategy_id=strategy_id,
                reason=(reason or "")[:255],
            )
            session.add(order)
            session.flush()

            # 冻结：买入冻资金，卖出冻数量
            if clean_side == "buy":
                reserved = self._estimate_reserved(clean_type, price, limit, qty)
                if to_money(account.cash_available) < reserved:
                    raise SimOrderError(
                        "insufficient_cash",
                        f"可用资金不足：需冻结约 {to_float(reserved)}，可用 {to_float(account.cash_available)}",
                    )
                freeze_cash(session, account, reserved, ref_id=order.id)
                session.flush()
            else:
                position = self._require_position(session, account.id, code)
                available = float(position.available_quantity or 0.0)
                if available < qty:
                    raise SimOrderError(
                        "insufficient_position",
                        f"可卖数量不足：需 {qty}，可卖 {available}（T+1 当日买入不可卖）",
                    )
                position.available_quantity = available - qty
                position.frozen_quantity = float(position.frozen_quantity or 0.0) + qty
                session.flush()

            self._try_fill(session, account, order, reference)
            session.flush()
            if order.status == "filled":
                # 人工成交同样落一条净值快照，保证净值曲线覆盖自动与人工两条链路
                from src.sim_trading.performance import record_equity_snapshot

                record_equity_snapshot(session, account)

            if order.source == "manual":
                self._record_intervention(
                    session,
                    account_id=account.id,
                    order=order,
                    actor="human",
                    note=note,
                )

            result = serialize_order(order)
            if order.status == "pending":
                result["pending_hint"] = order.error_message
            return result

    # ---- 撤单 ----
    def cancel_order(self, *, account_id: int, user_id: int, order_id: int, note: str = "") -> dict[str, Any]:
        with self._database.transaction(immediate=True) as session:
            account = self._require_account(session, account_id=account_id, user_id=user_id)
            order = session.scalar(
                select(SimOrder).where(
                    SimOrder.id == int(order_id),
                    SimOrder.account_id == account.id,
                )
            )
            if order is None:
                raise SimOrderError("order_not_found", "委托不存在", status_code=404)
            # 新增能力：人工买入建仓单在成交窗口内「撤销建仓」（回滚持仓与资金）。
            # 不在窗口内 / 非人工买入的已成交单一律落到下面的既有分支 → 拒绝撤单。
            if self._is_undoable_manual_buy(order):
                return self._revert_filled_manual_buy(session, account, order, note=note)
            if self._is_manual_buy_past_undo_window(order):
                # 人工买入已成交但超出窗口：给出可操作的说明，而不是含糊的「当前状态不可撤单」
                raise SimOrderError(
                    "undo_window_expired",
                    f"已超过 {MANUAL_UNDO_WINDOW_SECONDS // 60} 分钟撤销窗口，无法撤销建仓",
                )
            if order.status not in {"pending", "partially_filled"}:
                raise SimOrderError("order_not_cancellable", f"当前状态不可撤单：{order.status}")
            self._release_frozen(session, account, order)
            order.status = "cancelled"
            order.updated_at = utcnow_naive()
            if note:
                order.error_message = note[:255]
            session.flush()
            if order.source == "manual":
                self._record_intervention(
                    session, account_id=account.id, order=order, actor="human", note=note or "人工撤单"
                )
            return serialize_order(order)

    @staticmethod
    def _is_undoable_manual_buy(order: SimOrder) -> bool:
        """撤销窗口命中条件：人工（``manual``）已成交（``filled``）买单，且距成交时间不超过窗口。"""
        if order.source != "manual" or order.side != "buy" or order.status != "filled":
            return False
        if order.filled_at is None:
            return False
        return (utcnow_naive() - order.filled_at).total_seconds() <= MANUAL_UNDO_WINDOW_SECONDS

    @staticmethod
    def _is_manual_buy_past_undo_window(order: SimOrder) -> bool:
        """人工已成交买单、但已超出撤销窗口（只用于给出更清晰的拒绝原因）。"""
        if order.source != "manual" or order.side != "buy" or order.status != "filled":
            return False
        if order.filled_at is None:
            return False
        return (utcnow_naive() - order.filled_at).total_seconds() > MANUAL_UNDO_WINDOW_SECONDS

    def _revert_filled_manual_buy(
        self, session, account: SimAccount, order: SimOrder, *, note: str = ""
    ) -> dict[str, Any]:
        """撤销已成交的人工买入建仓单：**尽力回滚**（能撤多少撤多少），订单保留并标记为已撤销。

        回滚口径（与下单/成交严格对称，避免数量为负或成本失真）：
            - 可回滚上限 = ``min(成交量, 持仓数量 - 挂卖冻结数量)``：不动挂卖冻结的部分，
              也不允许把持仓扣成负数；持仓已不存在/已被清仓时回滚量为 0（不报错）。
            - 持仓：先扣可用数量、再扣当日锁定（T+1）部分，``frozen_quantity`` 保持不变；
            - 成本：以本次**成交价**为出库成本反算加权成本，数量归零时删除持仓行；
            - 资金：按回滚比例退回「买入成本 + 对应手续费」，落一条 ``undo_buy`` 流水；
            - 撮合成交记录 ``sim_trades`` **保留不删不改**：它是历史事实；但其副作用是
              业绩统计仍把这笔买入计入成交额/费用（资金与持仓已回滚，属留痕带来的口径毛刺）。
        """
        from src.sim_trading.accounts import _apply_cash_delta  # noqa: PLC0415

        qty_total = float(order.quantity_filled or 0.0)
        if qty_total <= 0:
            raise SimOrderError("undo_no_filled_quantity", "该委托没有可撤销的成交数量")

        position = session.scalar(
            select(SimPosition).where(
                SimPosition.account_id == int(account.id),
                SimPosition.symbol == order.symbol,
            )
        )
        held = float(position.quantity or 0.0) if position is not None else 0.0
        frozen = float(position.frozen_quantity or 0.0) if position is not None else 0.0
        # 可回滚上限：不能动挂卖冻结的部分，也不允许把持仓扣成负数
        revert_qty = min(qty_total, max(0.0, held - frozen))

        if revert_qty > 0:
            available = float(position.available_quantity or 0.0)
            from_available = min(revert_qty, available)
            new_qty = held - revert_qty
            # 以成交价为出库成本反算剩余持仓的加权成本
            old_total_cost = to_money(position.avg_cost) * Decimal(str(held))
            out_cost = to_money(
                Decimal(str(order.avg_fill_price)) * Decimal(str(revert_qty))
            )
            new_total_cost = old_total_cost - out_cost
            position.quantity = new_qty
            position.available_quantity = available - from_available
            # frozen_quantity 不变；last_price 保持原值
            if new_qty <= 1e-9:
                session.delete(position)
            else:
                position.avg_cost = to_money(
                    max(ZERO, new_total_cost) / Decimal(str(new_qty))
                )

            ratio = revert_qty / qty_total
            notional_refund = to_money(
                Decimal(str(order.avg_fill_price)) * Decimal(str(revert_qty))
            )
            fee_refund = to_money(to_money(order.fee) * Decimal(str(ratio)))
            refund = to_money(notional_refund + fee_refund)
            _apply_cash_delta(
                session,
                account,
                event_type="undo_buy",
                amount=refund,
                ref_type="order",
                ref_id=order.id,
                note="10 分钟内撤销建仓",
            )

            detail = f"10 分钟内撤销建仓：回滚 {revert_qty:g}/{qty_total:g} 股"
            diff = qty_total - revert_qty
            if diff > 1e-9:
                detail += f"；差额 {diff:g} 股在窗口内已被卖出，不回滚"
        else:
            detail = "10 分钟内撤销建仓：持仓已不存在（窗口内已被卖出/清仓），资金不回滚"

        # 订单保留（不删行），标记为已撤销
        order.status = "cancelled"
        order.quantity_filled = 0.0
        order.avg_fill_price = to_money(0)
        order.fee = to_money(0)
        order.realized_pnl = to_money(0)
        order.filled_at = None
        order.updated_at = utcnow_naive()
        order.error_message = detail[:255]
        session.flush()

        from src.sim_trading.performance import record_equity_snapshot  # noqa: PLC0415

        record_equity_snapshot(session, account)
        self._record_intervention(
            session,
            account_id=account.id,
            order=order,
            actor="human",
            action="buy:undo",
            note=(note or detail),
            extra_detail={
                "revert_qty": float(revert_qty),
                "qty_total": float(qty_total),
                "order_id": int(order.id),
            },
        )

        result = serialize_order(order, reverted=True)
        result["reverted_quantity"] = float(revert_qty)
        result["revert_partial"] = bool(revert_qty + 1e-9 < qty_total)
        return result

    # ---- 挂单撮合（供自动操盘 tick 调用）----
    def settle_pending_orders(self, *, account_id: int, user_id: int) -> dict[str, Any]:
        filled: list[dict[str, Any]] = []
        with self._database.transaction(immediate=True) as session:
            account = self._require_account(session, account_id=account_id, user_id=user_id)
            roll_t_plus_one(session, account)
            # 不只在日切首轮清理：服务重启、时钟漂移或补偿轮询时也必须执行同一约束。
            self._expire_stale_buy_orders(session, account)
            session.flush()
            orders = list(
                session.scalars(
                    select(SimOrder).where(
                        SimOrder.account_id == account.id,
                        SimOrder.status.in_(("pending", "partially_filled")),
                    ).order_by(SimOrder.id)
                ).all()
            )
            for order in orders:
                reference = fetch_reference_bar(order.symbol)
                self._try_fill(session, account, order, reference)
                if order.status == "filled":
                    filled.append(serialize_order(order))
            session.flush()
            if filled:
                from src.sim_trading.performance import record_equity_snapshot

                record_equity_snapshot(session, account)
        return {"filled": filled, "filled_count": len(filled)}

    def refresh_position_prices(self, *, account_id: int, user_id: int) -> list[dict[str, Any]]:
        """用最新行情刷新持仓最新价（供净值与浮盈计算）。"""
        with self._database.transaction(immediate=True) as session:
            account = self._require_account(session, account_id=account_id, user_id=user_id)
            positions = list(
                session.scalars(
                    select(SimPosition).where(SimPosition.account_id == account.id)
                ).all()
            )
            for position in positions:
                reference = fetch_reference_bar(position.symbol)
                price = float(reference.get("price") or 0.0)
                if price > 0:
                    position.last_price = to_money(price)
            session.flush()
            return [serialize_position(row) for row in positions]

    def account_snapshot(self, *, account_id: int, user_id: int) -> dict[str, Any]:
        from src.sim_trading.accounts import serialize_account

        with self._database.transaction() as session:
            account = self._require_account(session, account_id=account_id, user_id=user_id)
            return serialize_account(account, compute_equity(session, account))

    # ---- 内部 ----
    def _require_account(self, session, *, account_id: int, user_id: int) -> SimAccount:
        account = get_account_row(session, account_id)
        if account is None or int(account.user_id or 0) != int(user_id):
            raise SimOrderError("account_not_found", "模拟账户不存在", status_code=404)
        return account

    def _require_position(self, session, account_id: int, symbol: str) -> SimPosition:
        position = session.scalar(
            select(SimPosition).where(
                SimPosition.account_id == int(account_id),
                SimPosition.symbol == str(symbol),
            )
        )
        if position is None:
            raise SimOrderError("insufficient_position", f"当前无 {symbol} 持仓，无法卖出")
        return position

    @staticmethod
    def _estimate_reserved(order_type: str, price: float, limit: Decimal, qty: float) -> Decimal:
        from src.sim_trading.accounts import estimate_buy_cost

        if order_type == "limit" and limit > 0:
            return estimate_buy_cost(limit, qty)
        return estimate_buy_cost(price, qty)

    def _try_fill(
        self,
        session,
        account: SimAccount,
        order: SimOrder,
        reference: dict[str, Any],
    ) -> None:
        ref_price = float(reference.get("price") or 0.0)
        if ref_price <= 0:
            order.status = "pending"
            order.error_message = "行情不可用，待重试"
            return

        order.reference_source = str(reference.get("source") or "")
        window_block = self._execution_window_block(order, reference)
        if window_block is not None:
            order.status = "pending"
            order.error_message = window_block
            return

        fill_price = self._resolve_fill_price(order, ref_price)
        if fill_price is None:
            order.status = "pending"
            order.error_message = (
                f"限价未达（参考价 {ref_price:.2f}）" if order.order_type == "limit" else "等待成交"
            )
            return

        block = self._block_reason(order, fill_price, reference)
        if block is not None:
            if block in _RETRY_BLOCK_REASONS:
                order.status = "pending"
                order.error_message = f"暂不可成交（{block}），等待下一根 bar"
                return
            order.status = "rejected"
            order.error_message = f"撮合拦截：{block}"
            self._release_frozen(session, account, order)
            return

        # 单票仓位上限：**在成交这一刻**复核（下单时的预算校验无法覆盖跨日挂单叠加）
        cap_block = self._position_cap_block(session, account, order, fill_price)
        if cap_block is not None:
            order.status = "rejected"
            order.error_message = f"撮合拦截：{cap_block}"
            self._release_frozen(session, account, order)
            return

        self._apply_fill(session, account, order, fill_price)

    @staticmethod
    def _execution_window_block(
        order: SimOrder, reference: dict[str, Any], *, today: Optional[date] = None
    ) -> Optional[str]:
        """Reject after-the-fact daily bars and orders outside their target session."""
        source = str(reference.get("source") or "").strip().lower()
        if source in {"daily", "unavailable"}:
            return f"参考数据为 {source}，不能作为实时成交价"
        if reference.get("is_stale") is True:
            return "实时行情已过期，拒绝按旧价成交"
        if reference.get("market_open") is False:
            return "当前不在连续交易时段，订单保留待盘中撮合"

        effective = str(order.effective_date or "").strip()
        if effective:
            current = today
            if current is None:
                try:
                    current = date.fromisoformat(str(reference.get("bar_date") or "")[:10])
                except ValueError:
                    current = date.today()
            try:
                target = date.fromisoformat(effective)
            except ValueError:
                return f"生效日期无效：{effective}"
            if current < target:
                return f"尚未到预测目标交易日 {effective}"
            if current > target:
                return f"预测目标交易日 {effective} 已过，不能补成交"
        return None

    def _expire_stale_buy_orders(self, session, account: SimAccount) -> int:
        """日切时作废「上一交易日及更早」未成交的自动买单（挂单不跨日）。

        2026-10-14 复盘：10-13 挂出的 9,300 股买单在 10-14 才成交，与当日新挂的
        9,300 股叠加，使账户 1 的单票仓位从 15% 上限涨到 30.4%。买单当日不成交即失效，
        可消除这类「跨日隐藏暴露」。卖单不受影响（卖出必须持续挂到能出为止）。
        """
        today = date.today().isoformat()
        expired = 0
        rows = list(
            session.scalars(
                select(SimOrder).where(
                    SimOrder.account_id == int(account.id),
                    SimOrder.side == "buy",
                    SimOrder.source.in_(("auto", "follow")),
                    SimOrder.status.in_(("pending", "partially_filled")),
                )
            ).all()
        )
        for order in rows:
            basis = str(order.effective_date or "").strip()
            if basis:
                target_day = basis
            else:
                created = order.created_at or utcnow_naive()
                target_day = created.date().isoformat()
            if target_day >= today:
                continue
            order.status = "cancelled"
            order.error_message = "当日未成交，日终失效（自动买单不跨日）"
            self._release_frozen(session, account, order)
            expired += 1
        return expired

    @staticmethod
    def _position_cap_block(
        session, account: SimAccount, order: SimOrder, fill_price: float
    ) -> Optional[str]:
        """单票仓位上限复核：持仓 + 同标的在挂买单 + 本单 > 上限 → 返回拦截原因。

        上限取自该委托所属策略的 ``max_position_pct``；人工/跟随单没有策略归属，
        不参与本项（其额度由用户与跟随清单自身约束）。
        """
        if order.side != "buy" or not order.strategy_id or fill_price <= 0:
            return None
        from src.sim_trading.models import SimStrategy  # noqa: PLC0415

        strategy = session.scalar(
            select(SimStrategy).where(SimStrategy.id == int(order.strategy_id))
        )
        if strategy is None:
            return None
        cap = float(strategy.max_position_pct or 0.0)
        if cap <= 0:
            return None
        qty = float(order.quantity or 0.0) - float(order.quantity_filled or 0.0)
        if qty <= 0:
            return None
        total = float(compute_equity(session, account).get("equity") or 0.0)
        if total <= 0:
            return None
        position = session.scalar(
            select(SimPosition).where(
                SimPosition.account_id == int(account.id),
                SimPosition.symbol == order.symbol,
            )
        )
        held_price = float(to_float(position.last_price) or fill_price) if position else 0.0
        held = float(position.quantity or 0.0) * held_price if position else 0.0
        pending = 0.0
        for other in session.scalars(
            select(SimOrder).where(
                SimOrder.account_id == int(account.id),
                SimOrder.symbol == order.symbol,
                SimOrder.side == "buy",
                SimOrder.status.in_(("pending", "partially_filled")),
                SimOrder.id != order.id,
            )
        ).all():
            remaining = float(other.quantity or 0.0) - float(other.quantity_filled or 0.0)
            price = float(to_float(other.limit_price)) or fill_price
            pending += max(0.0, remaining) * price
        notional = qty * fill_price
        allowed = cap * total
        if held + pending + notional > allowed + 1e-6:
            return (
                "单票仓位上限 %.0f%%（%s）将被突破：持仓 %.0f + 在挂 %.0f + 本单 %.0f > 上限 %.0f"
                % (cap * 100, order.symbol, held, pending, notional, allowed)
            )
        return None

    @staticmethod
    def _resolve_fill_price(order: SimOrder, ref_price: float) -> Optional[float]:
        if order.order_type != "limit":
            return ref_price
        limit = float(to_money(order.limit_price))
        if limit <= 0:
            return ref_price
        if order.side == "buy":
            return ref_price if ref_price <= limit + 1e-6 else None
        return ref_price if ref_price >= limit - 1e-6 else None

    @staticmethod
    def _block_reason(order: SimOrder, fill_price: float, reference: dict[str, float]) -> Optional[str]:
        from src.stock_platform.trading_rules import block_reason, resolve_limits

        up_limit, down_limit = resolve_limits(
            market=order.market,
            symbol=order.symbol,
            prev_close=reference.get("prev_close"),
            name=order.name,
        )
        return block_reason(
            side=order.side,
            reference_price=fill_price,
            up_limit=up_limit,
            down_limit=down_limit,
            high=reference.get("high"),
            low=reference.get("low"),
            volume=reference.get("volume"),
        )

    def _apply_fill(
        self, session, account: SimAccount, order: SimOrder, fill_price: float
    ) -> None:
        qty = float(order.quantity or 0.0) - float(order.quantity_filled or 0.0)
        if qty <= 0:
            return
        realized = ZERO
        if order.side == "buy":
            # 释放的冻结额必须与下单时冻结的金额同基准：冻结发生在 place_order，
            # 用的是 order.reference_price（下单参考价）。若这里改用 fill_price，
            # 跨 bar 成交价格变动时 reserved 与冻结额不等，会导致 cash_frozen 变负、
            # cash_available 多退（凭空造钱）或少退（资金卡死）。_release_frozen 撤单
            # 路径同样以 reference_price 为基准，两路口径必须一致。
            reserved = self._estimate_reserved(
                order.order_type,
                to_float(order.reference_price),
                to_money(order.limit_price),
                qty,
            )
            fee = settle_buy(
                session, account, reserved=reserved, price=fill_price, quantity=qty,
                ref_id=order.id,
            )
            self._apply_buy_position(session, account.id, order, fill_price, qty)
            notional = to_money(Decimal(str(fill_price)) * Decimal(str(qty)))
        else:
            position = self._require_position(session, account.id, order.symbol)
            avg_cost = to_float(position.avg_cost)
            fee, proceeds = settle_sell(
                session, account, price=fill_price, quantity=qty, ref_id=order.id
            )
            notional = to_money(Decimal(str(fill_price)) * Decimal(str(qty)))
            realized = to_money(
                Decimal(str(fill_price - avg_cost)) * Decimal(str(qty)) - fee
            )
            self._apply_sell_position(session, position, fill_price, qty, realized)

        order.quantity_filled = float(order.quantity_filled or 0.0) + qty
        order.avg_fill_price = to_money(fill_price)
        order.fee = to_money(order.fee + fee)
        if realized != ZERO:
            order.realized_pnl = to_money(order.realized_pnl + realized)
            account.realized_pnl = to_money(account.realized_pnl + realized)
        order.status = "filled"
        order.filled_at = utcnow_naive()
        order.error_message = ""

        session.add(
            SimTrade(
                account_id=account.id,
                order_id=order.id,
                symbol=order.symbol,
                name=order.name,
                side=order.side,
                price=to_money(fill_price),
                quantity=qty,
                notional=notional,
                fee=fee,
                realized_pnl=realized,
                source=order.source,
                strategy_id=order.strategy_id,
            )
        )

    def _apply_buy_position(
        self, session, account_id: int, order: SimOrder, fill_price: float, qty: float
    ) -> None:
        position = session.scalar(
            select(SimPosition).where(
                SimPosition.account_id == int(account_id),
                SimPosition.symbol == order.symbol,
            )
        )
        if position is None:
            position = SimPosition(
                account_id=int(account_id),
                symbol=order.symbol,
                name=order.name,
                market=order.market,
                quantity=0.0,
                available_quantity=0.0,  # T+1：当日买入不可卖
                frozen_quantity=0.0,
                avg_cost=ZERO,
                last_price=to_money(fill_price),
            )
            session.add(position)
        old_qty = float(position.quantity or 0.0)
        new_qty = old_qty + qty
        old_cost = to_money(position.avg_cost) * Decimal(str(old_qty))
        position.avg_cost = to_money(
            (old_cost + to_money(Decimal(str(fill_price)) * Decimal(str(qty))))
            / Decimal(str(new_qty))
        )
        position.quantity = new_qty
        position.last_price = to_money(fill_price)
        if not position.name:
            position.name = order.name

    def _apply_sell_position(
        self,
        session,
        position: SimPosition,
        fill_price: float,
        qty: float,
        realized: Decimal,
    ) -> None:
        position.quantity = float(position.quantity or 0.0) - qty
        position.frozen_quantity = max(0.0, float(position.frozen_quantity or 0.0) - qty)
        position.last_price = to_money(fill_price)
        position.realized_pnl = to_money(position.realized_pnl + realized)
        if position.quantity <= 1e-9:
            session.delete(position)

    def _release_frozen(self, session, account: SimAccount, order: SimOrder) -> None:
        from src.sim_trading.accounts import _apply_cash_delta  # noqa: PLC0415

        if order.side == "buy":
            reserved = self._estimate_reserved(
                order.order_type,
                to_float(order.reference_price),
                to_money(order.limit_price),
                float(order.quantity or 0.0),
            )
            _apply_cash_delta(
                session, account, event_type="unfreeze", amount=reserved,
                frozen_delta=-reserved, ref_type="order", ref_id=order.id,
                note="撤单/拒单解冻资金",
            )
        else:
            position = session.scalar(
                select(SimPosition).where(
                    SimPosition.account_id == int(account.id),
                    SimPosition.symbol == order.symbol,
                )
            )
            if position is not None:
                qty = float(order.quantity or 0.0) - float(order.quantity_filled or 0.0)
                position.frozen_quantity = max(0.0, float(position.frozen_quantity or 0.0) - qty)
                position.available_quantity = float(position.available_quantity or 0.0) + max(qty, 0.0)

    @staticmethod
    def _record_intervention(
        session,
        *,
        account_id: int,
        order: SimOrder,
        actor: str,
        note: str = "",
        action: Optional[str] = None,
        extra_detail: Optional[dict[str, Any]] = None,
    ) -> None:
        detail = {
            "symbol": order.symbol,
            "side": order.side,
            "quantity": float(order.quantity or 0.0),
            "status": order.status,
            "source": order.source,
        }
        if extra_detail:
            detail.update(extra_detail)
        session.add(
            SimIntervention(
                account_id=int(account_id),
                strategy_id=order.strategy_id,
                order_id=order.id,
                actor=actor,
                action=action or f"{order.side}:{order.status}",
                detail_json=_json_dumps(detail),
                note=(note or "")[:255],
            )
        )
