# -*- coding: utf-8 -*-
"""跟随交易清单：把系统预设的「低位买入 / 次日抛出」个股计划固化成可一键跟随的清单。

用户视角（对应需求）
    1. 清单里每只标的都带**明确且完整**的交易参数：标的、低位买入价、买入数量、
       次日抛出价、参考防守位、交易逻辑与风险提示 —— 全部由服务端在同一套链路里算好，
       前端只负责展示与确认；
    2. 跟随前弹出完整明细（前端表单），确认后一键执行；
    3. 执行时服务端**重算并冻结**这份参数（写入 sim_follow_plans.snapshot_json），
       再以限价委托进既有撮合链路，事后可逐项核对「当时到底给了什么」；
    4. 买入成交后，调度线程在**次一交易日**自动挂出卖单，由既有撮合按价格触发成交。

口径（与自动操盘完全同源，避免同一只票两套数字）
    候选：sim_trading.universe.select_candidates（量化快照 → 隔日预测精排 → 买点时机）
    价位：买入限价 = 预测最低 ×(1+tol)，卖出限价 = 预测最高 ×(1−tol)，tol 默认 0.3%
          （与 prediction_levels 同一规则：向可成交侧内缩，避免限价压在极值上不成交）
    预测：优先「预测面板」，缺失或盘中降级时回退引擎 v3.9；两者都取不到 → 不进清单

状态机（sim_follow_plans.status）
    following → holding → selling → closed
                       ↘（未触及买入价，当日收盘后失效）cancelled
"""
from __future__ import annotations

import json
import logging
import os
from datetime import date, datetime, timedelta
from typing import Any, Optional

from sqlalchemy import select

from src.sim_trading.accounts import compute_equity, get_account_row, to_money
from src.sim_trading.database import get_sim_database
from src.sim_trading.models import SimFollowPlan, SimOrder, iso_utc, utcnow_naive
from src.sim_trading.orders import SimOrderError, SimOrderService
from src.sim_trading.prediction_levels import (
    DEFAULT_BUY_TOL_PCT,
    DEFAULT_SELL_TOL_PCT,
    _round_tick,
)
from src.sim_trading.price_trigger import resolve_buy_price
from src.sim_trading.universe import (
    risk_limits,
    select_candidates_cached,
    snapshot_meta,
)

logger = logging.getLogger(__name__)

#: 清单长度（默认 8 只，与自动选股同一套候选池）
DEFAULT_PLAN_LIMIT = int(os.getenv("SIM_FOLLOW_PLAN_LIMIT", "8") or 8)
#: 单笔预算占总权益的比例（再与可用资金取小）
DEFAULT_BUDGET_PCT = float(os.getenv("SIM_FOLLOW_BUDGET_PCT", "0.12") or 0.12)
#: 参考防守位：买入价下方 N%（仅作风险参考，不自动止损）
STOP_LOSS_PCT = float(os.getenv("SIM_FOLLOW_STOP_PCT", "2.0") or 2.0)
#: A 股整手
LOT_SIZE = 100.0
#: 与自动操盘一致的限价缓冲（买/卖非对称，见 prediction_levels 的台账证据）
TOL_PCT = DEFAULT_BUY_TOL_PCT
SELL_TOL_PCT = DEFAULT_SELL_TOL_PCT

ACTIVE_STATUSES = ("following", "holding", "selling")
STATUS_LABEL = {
    "following": "等待买入成交",
    "holding": "已买入 · 待次日卖出",
    "selling": "卖出挂单中",
    "closed": "已完成",
    "cancelled": "已取消",
}


def _num(value: Any, default: float = 0.0) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError):
        return float(default)
    if result != result:  # NaN
        return float(default)
    return result


def _lot_quantity(budget: float, price: float) -> int:
    """按 A 股 100 股整手向下取整。"""
    if price <= 0 or budget <= 0:
        return 0
    return int(budget // (price * LOT_SIZE)) * int(LOT_SIZE)


def _buy_limit(low: float) -> Optional[float]:
    """买入限价：预测最低**上方**留缓冲（预测最低几乎必然低于实际最低，压在上面会永不成交）。"""
    if low <= 0:
        return None
    return _round_tick(low * (1.0 + max(0.0, TOL_PCT) / 100.0))


def _sell_limit(high: float) -> Optional[float]:
    """卖出限价：预测最高**下方**留缓冲（预测最高几乎必然低于实际最高，压在上面会卖不出）。"""
    if high <= 0:
        return None
    return _round_tick(high * (1.0 - max(0.0, SELL_TOL_PCT) / 100.0))


def next_trading_day(day: date, market: str = "cn") -> date:
    """下一个交易日（拿不到交易日历就跳过周末兜底）。"""
    for offset in range(1, 11):
        candidate = day + timedelta(days=offset)
        try:
            from src.core.trading_calendar import is_market_open

            if bool(is_market_open(market, candidate)):
                return candidate
        except Exception:  # noqa: BLE001 - 日历不可用时按工作日兜底
            if candidate.weekday() < 5:
                return candidate
        else:
            continue
    return day + timedelta(days=1)


def _buy_target_date(market: str = "cn", now: Optional[datetime] = None) -> str:
    """买入目标日：盘中/盘前算当天（交易日），收盘后与休市日算下一个交易日。"""
    moment = now or datetime.now()
    today = moment.date()
    try:
        from src.core.trading_calendar import infer_market_phase, is_market_open

        if not bool(is_market_open(market, today)):
            return next_trading_day(today, market).isoformat()
        phase = infer_market_phase(market, moment)
        token = str(getattr(phase, "value", phase) or "").strip().lower()
        if token in {"postmarket", "closed", "holiday", "weekend"}:
            return next_trading_day(today, market).isoformat()
        return today.isoformat()
    except Exception:  # noqa: BLE001 - 日历不可用时按时间兜底
        return today.isoformat() if moment.hour < 15 else next_trading_day(today, market).isoformat()


def _source_label(source: str) -> str:
    return "Kronos 面板" if str(source or "").strip().lower() == "panel" else "本地引擎"


def _plan_budget(overview: dict[str, Any]) -> float:
    """单笔预算 = min(可用资金, 总权益 × 单笔比例)。

    清单展示与跟随执行必须用同一条公式，否则确认弹窗里的数量与服务端重算的结果会对不上。
    """
    return min(
        _num(overview.get("cash_available")),
        max(0.0, _num(overview.get("equity"))) * DEFAULT_BUDGET_PCT,
    )


def _require_predicted_up() -> bool:
    """???????????????????? > ????????

    2026-10-15 ?????????? / ?????? / ?????????????
    ???? OHLC??????????????????????????????
    """
    return str(os.getenv("QUANT_REQUIRE_PREDICTED_UP", "true")).strip().lower() in {"1", "true", "yes", "on"}


def _drop_predicted_down(candidates):
    """??????????/????????? (????, ???)?"""
    if not _require_predicted_up():
        return list(candidates), 0
    from src.services.stock_pool import is_predicted_up_day as _up

    kept = [c for c in candidates if _up(str(c.get("code") or "")) is True]
    return kept, len(candidates) - len(kept)


def build_preset(
    candidate: dict[str, Any], *, budget: float, generated_at: str = ""
) -> Optional[dict[str, Any]]:
    """把一条候选换算成完整的跟随计划参数；参数不完整（缺预测/买不起一手）返回 None。"""
    symbol = str(candidate.get("code") or "").strip()
    close = _num(candidate.get("close"))
    low = _num(candidate.get("pred_low"))
    high = _num(candidate.get("pred_high"))
    if not symbol or close <= 0 or low <= 0 or high <= 0 or high < low:
        return None
    buy_price = _buy_limit(low)
    sell_price = _sell_limit(high)
    if not buy_price or not sell_price or sell_price <= buy_price:
        return None
    quantity = _lot_quantity(budget, buy_price)
    if quantity <= 0:
        return None

    buy_amount = round(buy_price * quantity, 2)
    sell_amount = round(sell_price * quantity, 2)
    stop_price = _round_tick(buy_price * (1.0 - max(0.0, STOP_LOSS_PCT) / 100.0))
    source = str(candidate.get("pred_source") or "").strip().lower() or "engine"
    target_date = str(
        candidate.get("pred_target_date") or candidate.get("target_date") or ""
    ).strip()
    if not target_date:
        target_date = _buy_target_date(str(candidate.get("market") or "cn"))
    quality = candidate.get("ohlc_quality") or {}
    if "ohlc_quality" in candidate and not quality.get("execution_eligible"):
        return None
    entry_label = str(candidate.get("entry_label") or "").strip() or "时机中性"
    entry_score = _num(candidate.get("entry_score"))
    amplitude = _num(candidate.get("amplitude_pct"))
    turnover = _num(candidate.get("turnover_rate"))
    change_pct = _num(candidate.get("change_pct"))
    reason = str(candidate.get("reason") or "").strip() or "量化快照综合优选"

    logic = (
        f"候选依据：{reason}；买点时机 {entry_label}（{entry_score:.0f} 分）。"
        f"预测口径 {_source_label(source)}：最低 {low:.2f} / 最高 {high:.2f}（现价 {close:.2f}）。"
        f"计划在 {buy_price:.2f} 挂低价买入限价（含 {TOL_PCT:g}% 容差），"
        f"成交后在次日 {sell_price:.2f} 挂卖出限价。"
    )
    risk = (
        f"振幅 {amplitude:.1f}%、换手 {turnover:.1f}%、当日 {change_pct:+.2f}%，"
        f"属短线高波动标的；模型对次日方向与幅度信息量有限，不构成收益承诺。"
        f"价格始终不触及 {buy_price:.2f} 则当日收盘后自动失效（不成交）；"
        f"次日未触及 {sell_price:.2f} 会继续挂单等待。模拟盘按涨跌停 / 停牌规则与 T+1 撮合，"
        f"参考防守位 {stop_price:.2f}（跌破视为计划失效，需人工处置）。"
    )

    return {
        "symbol": symbol,
        "name": str(candidate.get("name") or ""),
        "close": round(close, 2),
        "buy_price": buy_price,
        "buy_quantity": float(quantity),
        "buy_amount": buy_amount,
        "sell_price": sell_price,
        "sell_amount": sell_amount,
        "expected_profit_amount": round(sell_amount - buy_amount, 2),
        "expected_profit_pct": round((sell_price / buy_price - 1.0) * 100.0, 2),
        "stop_price": stop_price,
        "pred_low": round(low, 2),
        "pred_high": round(high, 2),
        "pred_source": source,
        "pred_source_label": _source_label(source),
        "pred_target_date": target_date,
        "ohlc_quality": quality if isinstance(quality, dict) else {},
        "score": round(_num(candidate.get("score")), 2),
        "entry_score": round(entry_score, 1),
        "entry_label": entry_label,
        "entry_reasons": [str(item) for item in (candidate.get("entry_reasons") or [])],
        "probability_pct": round(_num(candidate.get("probability_pct")), 2),
        "risk_reward_ratio": round(_num(candidate.get("risk_reward_ratio")), 2),
        "trend_score": round(_num(candidate.get("trend_score")), 2),
        "amplitude_pct": round(amplitude, 2),
        "turnover_rate": round(turnover, 2),
        "change_pct": round(change_pct, 2),
        "grade": str(candidate.get("grade") or ""),
        "logic": logic,
        "risk": risk,
        "lot_size": int(LOT_SIZE),
        "budget": round(budget, 2),
        "generated_at": generated_at,
    }


def serialize_plan(row: SimFollowPlan) -> dict[str, Any]:
    """把跟随记录序列化成前端要用的结构（含跟随那一刻冻结的预设参数）。"""
    raw = str(row.snapshot_json or "").strip()
    try:
        preset = json.loads(raw) if raw else {}
    except Exception:  # noqa: BLE001 - 损坏的快照不能让整页报错
        preset = {}
    if not isinstance(preset, dict):
        preset = {}
    status = str(row.status or "")
    return {
        "id": int(row.id),
        "account_id": int(row.account_id),
        "symbol": row.symbol,
        "name": row.name,
        "status": status,
        "status_label": STATUS_LABEL.get(status, status),
        "buy_price": to_money(row.buy_price),
        "buy_quantity": float(row.buy_quantity or 0.0),
        "sell_price": to_money(row.sell_price),
        "stop_price": to_money(row.stop_price),
        "buy_target_date": row.buy_target_date,
        "sell_target_date": row.sell_target_date,
        "source": row.source,
        "source_label": _source_label(row.source),
        "buy_order_id": row.buy_order_id,
        "sell_order_id": row.sell_order_id,
        "filled_buy_price": to_money(row.filled_buy_price),
        "filled_sell_price": to_money(row.filled_sell_price),
        "realized_pnl": to_money(row.realized_pnl),
        "closed_at": iso_utc(row.closed_at),
        "note": row.note,
        "created_at": iso_utc(row.created_at),
        "updated_at": iso_utc(row.updated_at),
        "preset": preset,
    }


class FollowPlanService:
    """跟随清单的读 / 跟随 / 取消 / 自动卖出。"""

    def __init__(self, *, database=None, orders: Optional[SimOrderService] = None) -> None:
        self._database = database or get_sim_database()
        # 买卖委托必须与跟随记录落在同一个库上（测试里注入临时库时尤其关键）
        self._orders = orders or SimOrderService(self._database)

    # ---- 查询 ----
    def list_plans(
        self, *, account_id: int, user_id: int, limit: int = DEFAULT_PLAN_LIMIT
    ) -> dict[str, Any]:
        """预设清单 + 我的跟随记录（读之前顺手推进一次本地状态，保证展示及时）。"""
        overview = self._overview(account_id=account_id, user_id=user_id)
        # 只做本地状态推进与到期挂卖单，不在读接口里结算撮合，避免被行情取数拖慢
        self.sweep(account_id=account_id, user_id=user_id, settle=False)

        snapshot = snapshot_meta()
        generated_at = str(snapshot.get("generated_at") or "")
        budget = _plan_budget(overview)
        # ⚠️ 只读缓存：候选冷启动要跑一遍隔日预测（24~46 秒），绝不能放在请求路径上
        # （2026-10-13 线上事故：同步算导致单次接口 51~249 秒，整站请求排队超时）。
        candidates = select_candidates_cached(limit=max(1, int(limit)), **risk_limits(None))
        candidates, _dropped = _drop_predicted_down(candidates)
        if _dropped:
            logger.info("[follow_plans] ???????? %s ???? %s?", _dropped, len(candidates))

        followed: list[dict[str, Any]] = []
        by_symbol: dict[str, dict[str, Any]] = {}
        for row in self._followed_rows(account_id=account_id, user_id=user_id):
            item = serialize_plan(row)
            followed.append(item)
            by_symbol.setdefault(str(row.symbol), item)

        plans: list[dict[str, Any]] = []
        for candidate in candidates:
            preset = build_preset(candidate, budget=budget, generated_at=generated_at)
            if preset is None:
                continue
            tracked = by_symbol.get(preset["symbol"]) or None
            plans.append(
                {
                    **preset,
                    "budget_pct": round(DEFAULT_BUDGET_PCT * 100, 2),
                    "followed": tracked,
                    "followed_status": (tracked or {}).get("status"),
                    "followed_status_label": (tracked or {}).get("status_label"),
                }
            )

        return {
            "account_id": int(account_id),
            "generated_at": generated_at,
            "trade_date": str(snapshot.get("trade_date") or ""),
            "data_source": str(snapshot.get("data_source") or ""),
            "budget_per_plan": round(budget, 2),
            "budget_pct": round(DEFAULT_BUDGET_PCT * 100, 2),
            "lot_size": int(LOT_SIZE),
            "stop_loss_pct": STOP_LOSS_PCT,
            "tolerance_pct": TOL_PCT,
            "sell_tolerance_pct": SELL_TOL_PCT,
            "equity": overview,
            "candidates_ready": bool(candidates),
            "plans": plans,
            "followed": followed,
        }

    # ---- 跟随 ----
    def follow(
        self,
        *,
        account_id: int,
        user_id: int,
        symbol: str,
        quantity: Optional[float] = None,
    ) -> dict[str, Any]:
        """按预设参数一键跟随：服务端重算并冻结参数 → 下买入限价单 → 落跟随记录。"""
        code = str(symbol or "").strip()
        if not code:
            raise SimOrderError("invalid_symbol", "标的代码不能为空")
        overview = self._overview(account_id=account_id, user_id=user_id)
        cash = _num(overview.get("cash_available"))
        budget = _plan_budget(overview)
        candidates = select_candidates_cached(limit=max(1, DEFAULT_PLAN_LIMIT), **risk_limits(None))
        candidate = next((item for item in candidates if str(item.get("code")) == code), None)
        if candidate is None:
            raise SimOrderError(
                "plan_unavailable",
                f"{code} 不在当前跟随清单（候选池每轮刷新；首次生成约需 1 分钟），请稍后刷新重试",
                status_code=409,
            )
        preset = build_preset(candidate, budget=budget, generated_at="")
        if preset is None:
            raise SimOrderError(
                "plan_unavailable",
                f"{code} 缺少可用的预测价位或可用资金不足，暂不能跟随",
                status_code=409,
            )

        buy_price = _num(preset["buy_price"])
        decision = resolve_buy_price(buy_price, _num(preset.get("close")))
        execution_price = decision.executed_price
        if decision.adjusted:
            logger.info(
                "跟随计划价格下调 symbol=%s 计划价=%.2f 触发现价=%.2f 执行价=%.2f 偏离=%.2f%%",
                code,
                decision.planned_price,
                decision.market_price,
                decision.executed_price,
                decision.deviation_pct,
            )
        elif decision.guarded:
            logger.warning(
                "跟随计划异常低价保护 symbol=%s 计划价=%.2f 触发现价=%.2f 偏离=%.2f%% 执行价=%.2f",
                code,
                decision.planned_price,
                decision.market_price,
                decision.deviation_pct,
                decision.executed_price,
            )
        default_qty = float(preset["buy_quantity"])
        wanted = default_qty if quantity is None else _num(quantity, default_qty)
        lots = max(0, int(wanted // LOT_SIZE))
        if lots <= 0:
            raise SimOrderError("invalid_quantity", "跟随数量至少 1 手（100 股）")
        affordable = _lot_quantity(cash, execution_price)
        if affordable <= 0:
            raise SimOrderError(
                "insufficient_funds", "可用资金不足，买不到 1 手（100 股）", status_code=409
            )
        final_qty = float(min(lots * int(LOT_SIZE), affordable))

        buy_target = str(preset.get("pred_target_date") or "").strip()
        market = str(candidate.get("market") or "cn")
        if not buy_target:
            buy_target = _buy_target_date(market)
        if buy_target < _buy_target_date(market):
            raise SimOrderError(
                "prediction_expired",
                f"{code} 的预测目标日 {buy_target} 已过期，不能补用历史价位",
                status_code=409,
            )
        existing = self._existing_row(
            account_id=account_id, user_id=user_id, symbol=code, buy_target_date=buy_target
        )
        if existing is not None and str(existing.status) in ACTIVE_STATUSES:
            raise SimOrderError(
                "already_followed",
                f"{code} 今天已经跟随过（{STATUS_LABEL.get(str(existing.status), existing.status)}）",
                status_code=409,
            )

        sell_price = _num(preset["sell_price"])
        preset = {
            **preset,
            "planned_buy_price": round(buy_price, 2),
            "execution_price": round(execution_price, 2),
            "price_adjustment": decision.as_dict(),
            "buy_quantity": final_qty,
            "buy_amount": round(execution_price * final_qty, 2),
            "sell_amount": round(sell_price * final_qty, 2),
        }
        order = self._orders.place_order(
            account_id=account_id,
            user_id=user_id,
            symbol=code,
            side="buy",
            quantity=final_qty,
            order_type="limit",
            limit_price=execution_price,
            effective_date=buy_target,
            source="follow",
            reason=(
                f"跟随计划：{execution_price:.2f} 买入"
                f"（计划价 {buy_price:.2f}），次日 {sell_price:.2f} 抛出"
            ),
            name=str(preset.get("name") or ""),
        )
        saved = self._save(
            account_id=account_id,
            user_id=user_id,
            preset=preset,
            market=str(candidate.get("market") or "cn"),
            buy_price=execution_price,
            buy_quantity=final_qty,
            sell_price=sell_price,
            stop_price=_num(preset["stop_price"]),
            buy_target_date=buy_target,
            sell_target_date=next_trading_day(date.fromisoformat(buy_target)).isoformat(),
            source=str(preset.get("pred_source") or ""),
            buy_order_id=int(order.get("id") or 0),
            note=decision.reason if decision.adjusted or decision.guarded else "",
        )
        return {"plan": serialize_plan(saved), "order": order, "price_adjustment": decision.as_dict()}

    def cancel(self, *, account_id: int, user_id: int, plan_id: int) -> dict[str, Any]:
        """取消跟随：撤掉还没成交的挂单，并把计划标记为已取消。"""
        with self._database.transaction() as session:
            row = self._require_row(session, account_id=account_id, user_id=user_id, plan_id=plan_id)
            if str(row.status) not in ACTIVE_STATUSES:
                raise SimOrderError("plan_not_active", "该计划已结束，无需取消", status_code=409)
            order_id = int(row.sell_order_id or row.buy_order_id or 0)
        if order_id:
            try:
                self._orders.cancel_order(
                    account_id=account_id, user_id=user_id, order_id=order_id
                )
            except SimOrderError as exc:
                # 已成交 / 已结束的挂单不能撤：仍然把计划标记为取消，避免卡在中间态
                logger.info("[follow_plans] 取消挂单跳过 %s: %s", order_id, exc)
        with self._database.transaction(immediate=True) as session:
            row = self._require_row(session, account_id=account_id, user_id=user_id, plan_id=plan_id)
            row.status = "cancelled"
            row.note = "用户取消跟随"
            session.flush()
            return serialize_plan(row)

    def delete(self, *, account_id: int, user_id: int, plan_id: int) -> dict[str, Any]:
        """删除一条**已结束**的跟随记录（进行中的计划必须先取消）。

        只删 ``sim_follow_plans`` 里的展示记录，历史委托与成交保留在 ``sim_orders`` /
        ``sim_trades``，因此删除不会篡改账户资金、持仓和绩效台账。
        """
        with self._database.transaction(immediate=True) as session:
            row = self._require_row(session, account_id=account_id, user_id=user_id, plan_id=plan_id)
            if str(row.status) in ACTIVE_STATUSES:
                raise SimOrderError(
                    "plan_active", "进行中的跟随计划请先取消，再删除记录", status_code=409
                )
            session.delete(row)
        return {"deleted": 1, "plan_id": int(plan_id)}

    def clear(self, *, account_id: int, user_id: int) -> dict[str, Any]:
        """清除本账户所有**已结束**（已完成 / 已取消）的跟随记录，进行中的计划保留。"""
        with self._database.transaction(immediate=True) as session:
            rows = list(
                session.scalars(
                    select(SimFollowPlan).where(
                        SimFollowPlan.account_id == int(account_id),
                        SimFollowPlan.user_id == int(user_id),
                        ~SimFollowPlan.status.in_(ACTIVE_STATUSES),
                    )
                ).all()
            )
            for row in rows:
                session.delete(row)
        return {"deleted": len(rows)}

    # ---- 自动卖出 ----
    def sweep(
        self,
        *,
        account_id: Optional[int] = None,
        user_id: Optional[int] = None,
        settle: bool = True,
        today: Optional[date] = None,
    ) -> dict[str, Any]:
        """推进所有进行中的跟随计划：同步成交状态、到点挂卖单、过期作废。

        ``settle=True`` 时会顺带结算这些账户的挂单（撮合要行情，调度线程每轮用）；
        读接口用 ``settle=False``，只做本地状态推进与「该挂卖单了」的处理。
        """
        day = today or date.today()
        with self._database.transaction() as session:
            query = select(SimFollowPlan).where(SimFollowPlan.status.in_(ACTIVE_STATUSES))
            if account_id is not None:
                query = query.where(SimFollowPlan.account_id == int(account_id))
            if user_id is not None:
                query = query.where(SimFollowPlan.user_id == int(user_id))
            plan_ids = [int(row.id) for row in session.scalars(query.order_by(SimFollowPlan.id)).all()]
        if not plan_ids:
            return {"checked": 0, "sold": 0, "expired": 0, "closed": 0}

        for plan_id in plan_ids:
            self._sync_from_orders(plan_id=plan_id, day=day)
        scopes = self._scopes(plan_ids)
        if settle:
            self._settle_scopes(scopes)
            for plan_id in plan_ids:
                self._sync_from_orders(plan_id=plan_id, day=day)

        sold = expired = closed = 0
        for plan_id in plan_ids:
            outcome = self._advance(plan_id=plan_id, day=day)
            sold += int(outcome == "selling")
            expired += int(outcome == "expired")
            closed += int(outcome == "closed")
        if settle and sold:
            self._settle_scopes(scopes)
            for plan_id in plan_ids:
                closed += int(self._sync_from_orders(plan_id=plan_id, day=day) == "closed")
        return {"checked": len(plan_ids), "sold": sold, "expired": expired, "closed": closed}

    # ---- 内部 ----
    def _settle_scopes(self, scopes: list[tuple[int, int]]) -> None:
        for scope_account, scope_user in scopes:
            try:
                self._orders.settle_pending_orders(
                    account_id=scope_account, user_id=scope_user
                )
            except Exception as exc:  # noqa: BLE001 - 结算失败不影响下一轮
                logger.warning("[follow_plans] 结算挂单失败 %s: %s", scope_account, exc)

    def _overview(self, *, account_id: int, user_id: int) -> dict[str, float]:
        with self._database.transaction() as session:
            account = self._require_account(session, account_id=account_id, user_id=user_id)
            return compute_equity(session, account)

    def _require_account(self, session, *, account_id: int, user_id: int):
        account = get_account_row(session, account_id)
        if account is None or int(account.user_id or 0) != int(user_id):
            raise SimOrderError("account_not_found", "模拟账户不存在", status_code=404)
        return account

    def _require_row(
        self, session, *, account_id: int, user_id: int, plan_id: int
    ) -> SimFollowPlan:
        row = session.scalar(select(SimFollowPlan).where(SimFollowPlan.id == int(plan_id)))
        if row is None or int(row.account_id) != int(account_id) or int(row.user_id) != int(user_id):
            raise SimOrderError("plan_not_found", "跟随计划不存在", status_code=404)
        return row

    def _existing_row(
        self, *, account_id: int, user_id: int, symbol: str, buy_target_date: str
    ) -> Optional[SimFollowPlan]:
        with self._database.transaction() as session:
            return session.scalar(
                select(SimFollowPlan).where(
                    SimFollowPlan.account_id == int(account_id),
                    SimFollowPlan.user_id == int(user_id),
                    SimFollowPlan.symbol == str(symbol),
                    SimFollowPlan.buy_target_date == str(buy_target_date),
                )
            )

    def _followed_rows(
        self, *, account_id: int, user_id: int, limit: int = 50
    ) -> list[SimFollowPlan]:
        with self._database.transaction() as session:
            return list(
                session.scalars(
                    select(SimFollowPlan)
                    .where(
                        SimFollowPlan.account_id == int(account_id),
                        SimFollowPlan.user_id == int(user_id),
                    )
                    .order_by(
                        SimFollowPlan.status.in_(ACTIVE_STATUSES).desc(),
                        SimFollowPlan.id.desc(),
                    )
                    .limit(max(1, int(limit)))
                ).all()
            )

    def _save(
        self,
        *,
        account_id: int,
        user_id: int,
        preset: dict[str, Any],
        market: str,
        buy_price: float,
        buy_quantity: float,
        sell_price: float,
        stop_price: float,
        buy_target_date: str,
        sell_target_date: str,
        source: str,
        buy_order_id: int,
        status: str = "following",
        note: str = "",
    ) -> SimFollowPlan:
        with self._database.transaction(immediate=True) as session:
            row = SimFollowPlan(
                account_id=int(account_id),
                user_id=int(user_id),
                symbol=str(preset.get("symbol") or ""),
                name=str(preset.get("name") or ""),
                market=str(market or "cn"),
                status=status,
                buy_price=to_money(buy_price),
                buy_quantity=float(buy_quantity),
                sell_price=to_money(sell_price),
                stop_price=to_money(stop_price),
                buy_target_date=str(buy_target_date or ""),
                sell_target_date=str(sell_target_date or ""),
                source=str(source or ""),
                snapshot_json=json.dumps(preset, ensure_ascii=False),
                buy_order_id=int(buy_order_id or 0) or None,
                note=note,
            )
            session.add(row)
            session.flush()
            return row

    def _scopes(self, plan_ids: list[int]) -> list[tuple[int, int]]:
        with self._database.transaction() as session:
            rows = session.scalars(
                select(SimFollowPlan).where(SimFollowPlan.id.in_(plan_ids))
            ).all()
            seen = {(int(r.account_id), int(r.user_id)) for r in rows}
        return sorted(seen)

    def _order(self, session, order_id: Optional[int]) -> Optional[SimOrder]:
        if not order_id:
            return None
        return session.scalar(select(SimOrder).where(SimOrder.id == int(order_id)))

    def _sync_from_orders(self, *, plan_id: int, day: date) -> Optional[str]:
        """把挂单的成交结果同步回计划（买入成交 / 卖出成交 / 挂单被拒）。"""
        with self._database.transaction(immediate=True) as session:
            row = session.scalar(select(SimFollowPlan).where(SimFollowPlan.id == int(plan_id)))
            if row is None:
                return None
            status = str(row.status)
            buy = self._order(session, row.buy_order_id)
            sell = self._order(session, row.sell_order_id)
            if status == "following" and buy is not None:
                if str(buy.status) == "filled":
                    row.status = "holding"
                    row.filled_buy_price = to_money(buy.avg_fill_price)
                    row.sell_target_date = next_trading_day(
                        (buy.filled_at.date() if buy.filled_at else day)
                    ).isoformat()
                    row.note = f"买入已成交 {float(buy.avg_fill_price or 0):.2f}，等待次日卖出"
                elif str(buy.status) in {"rejected", "cancelled"}:
                    row.status = "cancelled"
                    row.note = f"买入委托未成交（{buy.error_message or buy.status}）"
            elif status == "selling" and sell is not None:
                if str(sell.status) == "filled":
                    row.status = "closed"
                    row.filled_sell_price = to_money(sell.avg_fill_price)
                    row.realized_pnl = to_money(sell.realized_pnl)
                    row.closed_at = utcnow_naive()
                    row.note = f"次日卖出已成交 {float(sell.avg_fill_price or 0):.2f}"
                elif str(sell.status) in {"rejected", "cancelled"}:
                    row.status = "holding"
                    row.sell_order_id = None
                    row.note = f"卖出委托被拒（{sell.error_message or sell.status}），下一轮重试"
            session.flush()
            return str(row.status)

    def _advance(self, *, plan_id: int, day: date) -> Optional[str]:
        """到期动作：买入过期作废；已买到的在次一交易日挂出卖单。"""
        with self._database.transaction() as session:
            row = session.scalar(select(SimFollowPlan).where(SimFollowPlan.id == int(plan_id)))
            if row is None:
                return None
            status = str(row.status)
            payload = {
                "account_id": int(row.account_id),
                "user_id": int(row.user_id),
                "symbol": str(row.symbol),
                "name": str(row.name or ""),
                "buy_target": str(row.buy_target_date or ""),
                "sell_target": str(row.sell_target_date or ""),
                "sell_price": float(to_money(row.sell_price)),
                "quantity": float(row.buy_quantity or 0.0),
                "buy_order_id": row.buy_order_id,
            }

        if status == "following":
            if payload["buy_target"] and payload["buy_target"] < day.isoformat() and payload["buy_order_id"]:
                try:
                    self._orders.cancel_order(
                        account_id=payload["account_id"],
                        user_id=payload["user_id"],
                        order_id=int(payload["buy_order_id"]),
                    )
                except SimOrderError as exc:
                    logger.info("[follow_plans] 过期撤单跳过 %s: %s", payload["buy_order_id"], exc)
                with self._database.transaction(immediate=True) as session:
                    row = session.scalar(select(SimFollowPlan).where(SimFollowPlan.id == int(plan_id)))
                    if row is not None and str(row.status) == "following":
                        row.status = "cancelled"
                        row.note = "未触及买入价，计划已失效"
                return "expired"
            return None

        if status == "holding" and (not payload["sell_target"] or payload["sell_target"] <= day.isoformat()):
            try:
                order = self._orders.place_order(
                    account_id=payload["account_id"],
                    user_id=payload["user_id"],
                    symbol=payload["symbol"],
                    side="sell",
                    quantity=payload["quantity"],
                    order_type="limit",
                    limit_price=payload["sell_price"],
                    effective_date=payload["sell_target"],
                    source="follow",
                    reason=f"跟随计划：次日 {payload['sell_price']:.2f} 抛出",
                    name=payload["name"],
                )
            except SimOrderError as exc:
                # 例如 T+1 未解冻、无可用持仓：保持 holding，下一轮再挂
                logger.info("[follow_plans] %s 卖出挂单暂缓: %s", payload["symbol"], exc)
                with self._database.transaction(immediate=True) as session:
                    row = session.scalar(select(SimFollowPlan).where(SimFollowPlan.id == int(plan_id)))
                    if row is not None:
                        row.note = f"卖出挂单待重试（{exc}）"
                return None
            with self._database.transaction(immediate=True) as session:
                row = session.scalar(select(SimFollowPlan).where(SimFollowPlan.id == int(plan_id)))
                if row is not None:
                    row.status = "selling"
                    row.sell_order_id = int(order.get("id") or 0) or None
                    row.note = f"已挂卖出限价 {payload['sell_price']:.2f}，等待价格触及"
            return "selling"
        return None


def prewarm_follow_candidates() -> dict[str, Any]:
    """调度线程入口：预热跟随候选缓存，避免请求路径冷启动（约 24~46 秒）。

    只读缓存、不落库；失败仅返回错误信息，由调度线程记录日志后重试。
    """
    try:
        candidates = select_candidates_cached(
            limit=max(1, DEFAULT_PLAN_LIMIT), **risk_limits(None)
        )
    except Exception as exc:  # noqa: BLE001 - 后台预热失败不能打断调度线程
        logger.warning("[follow_plans] prewarm failed: %s", exc)
        return {"ok": False, "count": 0, "error": str(exc)}
    return {"ok": True, "count": len(candidates)}


def sweep_due_sells() -> dict[str, Any]:
    """调度线程入口：推进所有进行中的跟随计划（含撮合结算）。"""
    try:
        return FollowPlanService().sweep(settle=True)
    except Exception as exc:  # noqa: BLE001 - 调度线程必须自愈
        logger.warning("[follow_plans] sweep failed: %s", exc)
        return {"checked": 0, "sold": 0, "expired": 0, "closed": 0, "error": str(exc)}
