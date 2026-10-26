# -*- coding: utf-8 -*-
"""自动做 T（T+0 日内高抛低吸）引擎。

A 股是 T+1，当日买入不可卖，因此做 T 只能围绕**底仓**进行，两种方向都合法：
    - ``sell_first``：先高抛（卖出昨仓）→ 再低吸（买回），当日闭环，持仓数量不变；
    - ``buy_first``：先低吸（买入）→ 再高抛（卖出昨仓），当日闭环，同样不受 T+1 限制。

高低位判定（实时，非事后）
    用当日行情（实时价 / 当日最高 / 当日最低）计算价格在日内区间中的分位：
        ``percentile = (price - low) / (high - low)``
    分位 ≥ ``t0_high_pct`` 视为高位（高抛），≤ ``t0_low_pct`` 视为低位（低吸）。

实时性与纪律
    - 由后台调度在交易时段内按 ``SIM_TRADING_T0_TICK_SECONDS``（默认 60s）驱动；
    - 到 ``t0_settlement_hhmm``（默认 14:40）后不再新开，并对未闭环记录强制平掉；
    - 「对错为实」：``pnl`` / ``result`` 只按两条腿的真实成交价与费用结算，不做事后修正。
"""

from __future__ import annotations

import json
import logging
import os
from datetime import date, datetime
from typing import Any, Optional

from sqlalchemy import select

from src.sim_trading.accounts import (
    actual_buy_cost,
    estimate_buy_cost,
    estimate_fee,
    estimate_sell_tax,
    get_account_row,
    to_float,
    to_money,
)
from src.sim_trading.database import get_sim_database
from src.sim_trading.models import SimStrategy, SimT0Record, iso_utc, utcnow_naive
from src.sim_trading.orders import SimOrderError, SimOrderService
from src.sim_trading.prediction_levels import aligned_limit, fetch_levels
from src.sim_trading.pricing import fetch_quote

logger = logging.getLogger(__name__)

LOT_SIZE = 100
DEFAULT_HIGH_PCT = float(os.getenv("SIM_TRADING_T0_HIGH_PCT", "0.80"))
DEFAULT_LOW_PCT = float(os.getenv("SIM_TRADING_T0_LOW_PCT", "0.20"))
DEFAULT_RATIO = float(os.getenv("SIM_TRADING_T0_RATIO", "0.30"))
DEFAULT_MIN_SPREAD_PCT = float(os.getenv("SIM_TRADING_T0_MIN_SPREAD_PCT", "0.8"))
DEFAULT_SETTLEMENT_HHMM = os.getenv("SIM_TRADING_T0_SETTLEMENT_HHMM", "14:40")
DEFAULT_MAX_ROUNDS = int(os.getenv("SIM_TRADING_T0_MAX_ROUNDS", "1"))

_T0_PARAM_KEYS = ("t0_enabled", "t0_high_pct", "t0_low_pct", "t0_ratio",
                  "t0_min_spread_pct", "t0_settlement_hhmm", "t0_max_rounds")


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _pick(params: dict[str, Any], key: str, default: Any, cast=str) -> Any:
    value = params.get(key)
    if value is None or value == "":
        return default
    try:
        return cast(value)
    except (TypeError, ValueError):
        return default


def t0_params(params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
    """从策略参数解析做 T 配置（缺省回落环境变量/内置默认）。"""
    params = params or {}
    return {
        "enabled": _truthy(params.get("t0_enabled")),
        "high_pct": _pick(params, "t0_high_pct", DEFAULT_HIGH_PCT, float),
        "low_pct": _pick(params, "t0_low_pct", DEFAULT_LOW_PCT, float),
        "ratio": _pick(params, "t0_ratio", DEFAULT_RATIO, float),
        "min_spread_pct": _pick(params, "t0_min_spread_pct", DEFAULT_MIN_SPREAD_PCT, float),
        "settlement_hhmm": _pick(params, "t0_settlement_hhmm", DEFAULT_SETTLEMENT_HHMM, str),
        "max_rounds": int(_pick(params, "t0_max_rounds", DEFAULT_MAX_ROUNDS, float)),
    }


def _now() -> datetime:
    try:
        from zoneinfo import ZoneInfo

        return datetime.now(ZoneInfo("Asia/Shanghai"))
    except Exception:  # noqa: BLE001 - 时区库缺失时退回本地时间
        return datetime.now()


def _hhmm(moment: Optional[datetime] = None) -> str:
    return (moment or _now()).strftime("%H:%M")


def intraday_percentile(price: Any, high: Any, low: Any) -> Optional[float]:
    """价格在当日区间中的分位（0=最低，1=最高）；区间无效时返回 ``None``。"""
    try:
        p, h, lo = float(price or 0), float(high or 0), float(low or 0)
    except (TypeError, ValueError):
        return None
    if p <= 0 or h <= 0 or lo <= 0 or h <= lo:
        return None
    return max(0.0, min(1.0, (p - lo) / (h - lo)))


def _t0_quantity(base: Any, ratio: Any) -> int:
    """按 100 股整手向下取整计算做 T 数量。"""
    try:
        lots = int((float(base or 0) * float(ratio or 0)) // LOT_SIZE)
    except (TypeError, ValueError):
        return 0
    return max(0, lots) * LOT_SIZE


def serialize_t0_record(row: SimT0Record) -> dict[str, Any]:
    return {
        "id": int(row.id),
        "account_id": int(row.account_id),
        "symbol": row.symbol,
        "name": row.name,
        "trade_date": row.trade_date,
        "direction": row.direction,
        "status": row.status,
        "open_side": row.open_side,
        "open_price": to_float(row.open_price),
        "open_quantity": float(row.open_quantity or 0.0),
        "open_percentile": round(float(row.open_percentile or 0.0), 4),
        "open_order_id": row.open_order_id,
        "opened_at": iso_utc(row.opened_at),
        "close_side": row.close_side,
        "close_price": to_float(row.close_price),
        "close_quantity": float(row.close_quantity or 0.0),
        "close_percentile": round(float(row.close_percentile or 0.0), 4),
        "close_order_id": row.close_order_id,
        "closed_at": iso_utc(row.closed_at),
        "spread_pct": round(float(row.spread_pct or 0.0), 4),
        "fee_total": to_float(row.fee_total),
        "pnl": to_float(row.pnl),
        "result": row.result,
        "note": row.note,
    }


class SimT0Trader:
    def __init__(self, database=None, order_service: Optional[SimOrderService] = None) -> None:
        self._database = database or get_sim_database()
        self._orders = order_service or SimOrderService(self._database)

    # ---- 配置 ----
    def params_for_account(self, account_id: int) -> dict[str, Any]:
        with self._database.transaction() as session:
            row = session.scalar(
                select(SimStrategy)
                .where(
                    SimStrategy.account_id == int(account_id),
                    SimStrategy.auto_trade.is_(True),
                )
                .order_by(SimStrategy.id)
            )
        if row is None:
            return {}
        try:
            return json.loads(row.params_json or "{}")
        except Exception:  # noqa: BLE001
            return {}

    def any_enabled(self) -> bool:
        """是否有任一运行中的自动操盘账户开启了做 T（供调度决定轮询频率）。"""
        with self._database.transaction() as session:
            rows = list(
                session.scalars(
                    select(SimStrategy).where(
                        SimStrategy.auto_trade.is_(True),
                        SimStrategy.status == "running",
                    )
                ).all()
            )
        for row in rows:
            try:
                params = json.loads(row.params_json or "{}")
            except Exception:  # noqa: BLE001
                continue
            if t0_params(params)["enabled"]:
                return True
        return False

    # ---- 查询 ----
    def list_records(
        self,
        *,
        account_id: int,
        user_id: int,
        limit: int = 200,
        trade_date: Optional[str] = None,
        symbol: Optional[str] = None,
        status: Optional[str] = None,
    ) -> list[dict[str, Any]]:
        with self._database.transaction() as session:
            if get_account_row(session, account_id) is None:
                raise SimOrderError("account_not_found", "模拟账户不存在", status_code=404)
            query = select(SimT0Record).where(SimT0Record.account_id == int(account_id))
            if trade_date:
                query = query.where(SimT0Record.trade_date == str(trade_date))
            if symbol:
                query = query.where(SimT0Record.symbol == str(symbol).strip())
            if status:
                query = query.where(SimT0Record.status == str(status))
            rows = list(
                session.scalars(
                    query.order_by(SimT0Record.id.desc()).limit(max(1, int(limit)))
                ).all()
            )
        return [serialize_t0_record(row) for row in rows]

    def stats(self, *, account_id: int, user_id: int) -> dict[str, Any]:
        records = self.list_records(account_id=account_id, user_id=user_id, limit=2000)
        closed = [r for r in records if r["status"] == "closed"]
        success = [r for r in closed if r["result"] == "success"]
        return {
            "rounds": len(records),
            "closed": len(closed),
            "open": len([r for r in records if r["status"] == "open"]),
            "expired": len([r for r in records if r["status"] == "expired"]),
            "success": len(success),
            "success_rate_pct": round(len(success) / len(closed) * 100, 1) if closed else 0.0,
            "total_pnl": round(sum(float(r["pnl"] or 0.0) for r in records), 2),
        }

    # ---- 执行 ----
    def run_for_account_id(self, *, account_id: int) -> dict[str, Any]:
        with self._database.transaction() as session:
            account = get_account_row(session, account_id)
            if account is None:
                raise SimOrderError("account_not_found", "模拟账户不存在", status_code=404)
            user_id = int(account.user_id or 0)
        return self.run_for_account(account_id=int(account_id), user_id=user_id)

    def run_for_account(self, *, account_id: int, user_id: int) -> dict[str, Any]:
        conf = t0_params(self.params_for_account(account_id))
        if not conf["enabled"]:
            return {"enabled": False, "opened": 0, "closed": 0, "errors": [], "summary": "未开启"}

        today = date.today().isoformat()
        self._expire_stale(today=today, account_id=account_id)

        positions = self._orders.list_positions(account_id=account_id, user_id=user_id)
        account_row = self._cash_of(account_id)
        cash = to_money(account_row)

        now_hhmm = _hhmm()
        forced = now_hhmm >= str(conf["settlement_hhmm"])
        opened = closed = 0
        errors: list[dict[str, Any]] = []

        for position in positions:
            if float(position.get("quantity") or 0.0) <= 0:
                continue
            try:
                action, cash = self._process_symbol(
                    account_id=account_id, user_id=user_id, position=position,
                    conf=conf, today=today, forced=forced, cash=cash,
                )
            except SimOrderError as exc:
                errors.append({"symbol": position.get("symbol"), "error": exc.message})
                continue
            except Exception as exc:  # noqa: BLE001 - 单标的失败不影响其他标的
                logger.warning("[sim_t0] %s 做T失败: %s", position.get("symbol"), exc)
                errors.append({"symbol": position.get("symbol"), "error": str(exc)[:120]})
                continue
            opened += 1 if action == "opened" else 0
            closed += 1 if action == "closed" else 0

        summary = (
            f"做T 开 {opened} / 平 {closed}"
            + (f"，失败 {len(errors)}" if errors else "")
            + ("（已过尾盘纪律时间，仅平不新开）" if forced else "")
        )
        return {"enabled": True, "opened": opened, "closed": closed, "errors": errors, "summary": summary}

    # ---- 单标的处理 ----
    def _process_symbol(
        self, *, account_id: int, user_id: int, position: dict[str, Any],
        conf: dict[str, Any], today: str, forced: bool, cash,
    ) -> tuple[str, Any]:
        code = str(position["symbol"])
        record = self._open_record(account_id=account_id, symbol=code, today=today)

        quote = fetch_quote(code)
        if quote is None or not quote.is_valid:
            return "skip", cash
        percentile = intraday_percentile(quote.price, quote.high, quote.low)

        # 做 T 的买卖严格以「该股下一交易日预测的最高/最低」为准：
        #   触及预测最高附近 → 高抛；触及预测最低附近 → 低吸。
        # 预测取不到（或降级）时不新开仓，只保留尾盘纪律强平。
        levels = fetch_levels(code)
        target_date = str((levels or {}).get("target_date") or "").strip()
        if target_date and target_date != today:
            return "skip", cash
        high_limit = aligned_limit("sell", levels)
        low_limit = aligned_limit("buy", levels)
        price = float(quote.price)

        if record is None:
            if forced or percentile is None:
                return "skip", cash
            if self._rounds_today(account_id=account_id, symbol=code, today=today) >= conf["max_rounds"]:
                return "skip", cash
            if high_limit is None or low_limit is None:
                return "skip", cash
            if price >= high_limit:
                return self._open(account_id=account_id, user_id=user_id, position=position,
                                  code=code, quote=quote, percentile=percentile, cash=cash,
                                  direction="sell_first", today=today, conf=conf, levels=levels)
            if price <= low_limit:
                return self._open(account_id=account_id, user_id=user_id, position=position,
                                  code=code, quote=quote, percentile=percentile, cash=cash,
                                  direction="buy_first", today=today, conf=conf, levels=levels)
            return "skip", cash

        return self._close(account_id=account_id, user_id=user_id, position=position,
                           record=record, quote=quote, percentile=percentile,
                           conf=conf, forced=forced, cash=cash, levels=levels)

    def _open(
        self, *, account_id: int, user_id: int, position: dict[str, Any], code: str,
        quote, percentile: float, cash, direction: str, today: str, conf: dict[str, Any],
        levels: Optional[dict[str, Any]] = None,
    ) -> tuple[str, Any]:
        price = float(quote.price)
        if direction == "sell_first":
            side, base = "sell", float(position.get("available_quantity") or 0.0)
        else:
            side, base = "buy", float(position.get("quantity") or 0.0)
        qty = _t0_quantity(base, conf["ratio"])
        if qty <= 0:
            return "skip", cash

        # 价差空间需覆盖双边费用，否则不做（避免做出「必亏的 T」）
        round_trip_fee = estimate_fee(price, qty) + estimate_sell_tax(price, qty) + estimate_fee(price, qty)
        expected_profit = to_money(price * qty * float(conf["min_spread_pct"]) / 100.0)
        if expected_profit <= round_trip_fee:
            return "skip", cash
        if side == "buy":
            need = estimate_buy_cost(price, qty)
            if to_money(cash) < need:
                return "skip", cash

        label = "高抛" if side == "sell" else "低吸"
        # 限价 = 预测最高×(1−tol) / 预测最低×(1+tol)：触发时价格已在区间内，故立即成交，
        # 同时给成交价加了一道「不优于预测值」的硬约束。
        limit_price = aligned_limit(side, levels) or 0.0
        level_text = ""
        if levels:
            level_text = (
                f"，预测 {levels.get('low'):.2f}~{levels.get('high'):.2f}"
                if isinstance(levels.get("low"), (int, float))
                and isinstance(levels.get("high"), (int, float))
                else ""
            )
        order = self._orders.place_order(
            account_id=account_id, user_id=user_id, symbol=code, side=side, quantity=qty,
            order_type="limit" if limit_price > 0 else "market", limit_price=limit_price,
            effective_date=today,
            source="auto",
            reason=f"自动做T {label}（预测价位{level_text or '—'}）",
        )
        if order.get("status") != "filled":
            return "skip", cash
        filled = float(order.get("quantity_filled") or 0.0)
        if filled <= 0:
            return "skip", cash
        fill_price = float(order.get("avg_fill_price") or price)
        fee = to_money(order.get("fee") or 0)

        if side == "buy":
            _, cost_fee = actual_buy_cost(fill_price, filled)
            cash = to_money(cash) - to_money(to_money(fill_price) * to_money(filled)) - cost_fee

        self._create_record(
            account_id=account_id, code=code, name=str(position.get("name") or ""), today=today,
            direction=direction, open_side=side, open_price=fill_price, open_quantity=filled,
            open_order_id=int(order["id"]), open_percentile=percentile, fee_total=fee,
        )
        return "opened", cash

    def _close(
        self, *, account_id: int, user_id: int, position: dict[str, Any], record: SimT0Record,
        quote, percentile: Optional[float], conf: dict[str, Any], forced: bool, cash,
        levels: Optional[dict[str, Any]] = None,
    ) -> tuple[str, Any]:
        price = float(quote.price)
        min_spread = float(conf["min_spread_pct"])
        open_price = to_float(record.open_price)

        if record.direction == "sell_first":
            # 高抛后等回落到预测最低附近再回补；保底：已让出目标价差
            buy_limit = aligned_limit("buy", levels)
            target = buy_limit is not None and price <= buy_limit
            target = target or price <= open_price * (1 - min_spread / 100.0)
            close_side = "buy"
        else:
            # 低吸后等冲到预测最高附近再平掉；保底：已让出目标价差
            sell_limit = aligned_limit("sell", levels)
            target = sell_limit is not None and price >= sell_limit
            target = target or price >= open_price * (1 + min_spread / 100.0)
            close_side = "sell"

        if not (target or forced):
            return "skip", cash

        qty = int(float(record.open_quantity or 0.0))
        if close_side == "sell":
            qty = min(qty, int(float(position.get("available_quantity") or 0.0)))
        if qty <= 0:
            return "skip", cash
        if close_side == "buy" and to_money(cash) < estimate_buy_cost(price, qty):
            return "skip", cash

        label = "低吸回补" if close_side == "buy" else "高抛平仓"
        why = "尾盘纪律强平" if forced and not target else "触及目标位"
        # 非纪律强平一律走「对齐预测价位」的限价单；尾盘强平走市价，保证当日闭环。
        close_limit = 0.0 if (forced and not target) else (aligned_limit(close_side, levels) or 0.0)
        order = self._orders.place_order(
            account_id=account_id, user_id=user_id, symbol=record.symbol, side=close_side,
            quantity=qty, order_type="limit" if close_limit > 0 else "market",
            limit_price=close_limit, effective_date=str(record.trade_date or ""), source="auto",
            reason=f"自动做T {label}（{why}）",
        )
        if order.get("status") != "filled":
            return "skip", cash
        filled = float(order.get("quantity_filled") or 0.0)
        if filled <= 0:
            return "skip", cash
        fill_price = float(order.get("avg_fill_price") or price)
        close_fee = to_money(order.get("fee") or 0)
        if close_side == "buy":
            _, cost_fee = actual_buy_cost(fill_price, filled)
            cash = to_money(cash) - to_money(to_money(fill_price) * to_money(filled)) - cost_fee

        # 做 T 盈亏：仅按两条腿真实成交价与费用结算（对错为实）
        if record.open_side == "sell":
            sell_price, buy_price = open_price, fill_price
        else:
            sell_price, buy_price = fill_price, open_price
        fee_total = to_money(record.fee_total) + close_fee
        gross = to_money((sell_price - buy_price) * filled)
        pnl = to_money(gross - fee_total)
        spread_pct = round((sell_price - buy_price) / buy_price * 100, 4) if buy_price > 0 else 0.0
        result = "success" if pnl > 0 else ("fail" if pnl < 0 else "flat")

        with self._database.transaction(immediate=True) as session:
            row = session.get(SimT0Record, int(record.id))
            if row is None or row.status != "open":
                return "skip", cash
            row.status = "closed"
            row.close_side = close_side
            row.close_price = to_money(fill_price)
            row.close_quantity = filled
            row.close_order_id = int(order["id"])
            row.close_percentile = float(percentile or 0.0)
            row.closed_at = utcnow_naive()
            row.spread_pct = spread_pct
            row.fee_total = fee_total
            row.pnl = pnl
            row.result = result
            row.note = why
            row.updated_at = utcnow_naive()
        return "closed", cash

    # ---- 记录维护 ----
    def _create_record(
        self, *, account_id: int, code: str, name: str, today: str, direction: str,
        open_side: str, open_price: float, open_quantity: float, open_order_id: int,
        open_percentile: float, fee_total,
    ) -> None:
        with self._database.transaction(immediate=True) as session:
            session.add(
                SimT0Record(
                    account_id=int(account_id),
                    symbol=code,
                    name=name[:64],
                    trade_date=today,
                    direction=direction,
                    status="open",
                    open_side=open_side,
                    open_price=to_money(open_price),
                    open_quantity=float(open_quantity),
                    open_order_id=int(open_order_id),
                    open_percentile=float(open_percentile or 0.0),
                    opened_at=utcnow_naive(),
                    fee_total=to_money(fee_total),
                    created_at=utcnow_naive(),
                    updated_at=utcnow_naive(),
                )
            )

    def _expire_stale(self, *, today: str, account_id: int) -> None:
        """把历史遗留的未闭环记录标记为 expired（隔日不再强平，按实际持仓处理）。"""
        with self._database.transaction(immediate=True) as session:
            rows = list(
                session.scalars(
                    select(SimT0Record).where(
                        SimT0Record.account_id == int(account_id),
                        SimT0Record.status == "open",
                        SimT0Record.trade_date != str(today),
                    )
                ).all()
            )
            for row in rows:
                row.status = "expired"
                row.note = (row.note or "尾盘未能闭环").strip()[:255]
                row.updated_at = utcnow_naive()

    def _open_record(self, *, account_id: int, symbol: str, today: str) -> Optional[SimT0Record]:
        with self._database.transaction() as session:
            return session.scalar(
                select(SimT0Record).where(
                    SimT0Record.account_id == int(account_id),
                    SimT0Record.symbol == str(symbol),
                    SimT0Record.trade_date == str(today),
                    SimT0Record.status == "open",
                ).order_by(SimT0Record.id)
            )

    def _rounds_today(self, *, account_id: int, symbol: str, today: str) -> int:
        with self._database.transaction() as session:
            rows = list(
                session.scalars(
                    select(SimT0Record.id).where(
                        SimT0Record.account_id == int(account_id),
                        SimT0Record.symbol == str(symbol),
                        SimT0Record.trade_date == str(today),
                    )
                ).all()
            )
        return len(rows)

    def _cash_of(self, account_id: int) -> Any:
        with self._database.transaction() as session:
            account = get_account_row(session, account_id)
            return to_money(getattr(account, "cash_available", 0)) if account else to_money(0)

    def update_summary(self, account_id: int, summary: str) -> None:
        with self._database.transaction(immediate=True) as session:
            account = get_account_row(session, account_id)
            if account is not None:
                account.auto_last_summary = (summary or "")[:255]
