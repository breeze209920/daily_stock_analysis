# -*- coding: utf-8 -*-
"""模式一：完全程序自动量化操盘。

一次 tick 的流程
    1. 取账户下所有 ``running`` 策略（可按 ``strategy_ids`` 过滤）；
    2. 逐个标的取日线 → 先做风控（止损/止盈），再做策略信号评估；
    3. 按 ``max_position_pct`` 计算目标仓位（A 股按 100 股整手），走同一套
       ``SimOrderService`` 下单（``source='auto'``），因此撮合口径与人工下单完全一致；
    4. 记录策略信号（含指标快照）、更新策略运行时间、落一条净值快照。

设计取舍
    - 下单与记录都复用人工链路，保证「自动 / 人工」可比，避免两套撮合产生口径分歧；
    - 行情取数在事务外完成（网络较慢），只有落库动作在事务内。
"""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Any, Optional

import pandas as pd
from sqlalchemy import select

from src.sim_trading.accounts import compute_equity, get_account_row
from src.sim_trading.auto_logs import SimAutoLogService
from src.sim_trading.database import get_sim_database
from src.sim_trading.entry_timing import evaluate_entry_timing
from src.sim_trading.exit_policy import evaluate_exit_decision
from src.sim_trading.models import SimPosition, SimStrategy, utcnow_naive
from src.sim_trading.orders import SimOrderError, SimOrderService
from src.sim_trading.performance import record_equity_snapshot
from src.sim_trading.prediction_levels import aligned_limit, fetch_levels
from src.sim_trading.pricing import fetch_daily_frame, fetch_quote
from src.sim_trading.strategies import (
    evaluate_signal,
    mark_strategy_run,
    record_signal,
)
from src.sim_trading.t0_auto import intraday_percentile
from src.sim_trading.universe import (
    DEFAULT_UNIVERSE_SIZE,
    four_price_align_enabled,
    risk_limits,
    select_candidates,
    snapshot_meta,
)

logger = logging.getLogger(__name__)

LOT_SIZE = 100
FRAME_DAYS = 180
# 买点时机评分采用的高低点口径：panel=预测面板卡片（默认） / engine=引擎隔日预测
ENTRY_TIMING_PREDICTION = str(os.getenv("SIM_ENTRY_TIMING_PREDICTION", "panel") or "panel").strip().lower()


def _loads(value: str, default: Any) -> Any:
    try:
        parsed = json.loads(value) if value else default
    except (TypeError, ValueError):
        return default
    return parsed if parsed is not None else default


def _num(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return float(default)


def _lot_quantity(budget: float, price: float) -> int:
    """按 A 股 100 股整手向下取整。"""
    if price <= 0 or budget <= 0:
        return 0
    return int(budget // (price * LOT_SIZE)) * LOT_SIZE


def _intraday_stop_breach(
    frame: Optional[pd.DataFrame], *, avg_cost: float, stop_loss_pct: float
) -> Optional[str]:
    """当日盘中是否已击穿止损位；命中返回原因文案，否则 None。

    与 ``evaluate_exit_decision`` 按「当前实时价」判定的区别：这里用**当日已走出的
    最低价**（以及开盘价是否存在跳空）判定，避免急跌日在两次 tick 之间跌穿止损位
    却被漏判（2026-10-14 复盘：4% 止损实测成交在 -6.35%/-8.12%）。
    只有在最后一根 bar 就是**今天**时才启用，避免用历史 bar 误触发。
    """
    stop = _num(stop_loss_pct)
    cost = _num(avg_cost)
    if stop <= 0 or cost <= 0 or frame is None or frame.empty:
        return None
    if "low" not in frame.columns or "date" not in frame.columns:
        return None
    try:
        from datetime import date as _date

        last = frame.iloc[-1]
        last_day = last["date"]
        if hasattr(last_day, "date"):
            last_day = last_day.date()
        if str(last_day) != _date.today().isoformat():
            return None
        stop_level = cost * (1.0 - stop)
        open_px = _num(last.get("open"))
        low_px = _num(last.get("low"))
        if open_px > 0 and open_px <= stop_level:
            return (
                f"跳空跌破止损位 {stop_level:.2f}（开盘 {open_px:.2f}），立即市价出"
            )
        if low_px > 0 and low_px <= stop_level:
            return (
                f"盘中最低 {low_px:.2f} 已击穿止损位 {stop_level:.2f}（介于两次评估之间）"
            )
    except Exception:  # noqa: BLE001 - 判定失败不影响原有出场逻辑
        return None
    return None


def _load_market_entry_context() -> dict[str, Any]:
    """Load the system-level market conditions shared by all strategy entries."""
    context: dict[str, Any] = {}
    try:
        from src.services.quant.market_sentiment import MarketSentimentService

        context["sentiment"] = MarketSentimentService().get_sentiment(timeout_seconds=5.0)
    except Exception as exc:  # noqa: BLE001 - quote/strategy flow remains fail-open
        logger.warning("[sim_auto] market sentiment unavailable: %s", exc)
        context["sentiment"] = {
            "level": "unavailable",
            "label": "市场情绪数据不可用",
            # 取不到情绪 ≠ 市场恐慌：只标注不可用，不封锁新开仓
            # （2026-10-12 盘中整段没有成交的根因之一）。
            "block": False,
            "unavailable": True,
            "stale": True,
            "fallback": True,
            "fallback_reason": "exception",
        }
    try:
        from src.services.quant.market_regime import MarketRegimeService

        context["regime"] = MarketRegimeService().get_regime()
    except Exception as exc:  # noqa: BLE001 - quote/strategy flow remains fail-open
        logger.warning("[sim_auto] market regime unavailable: %s", exc)
    return context


def _flag(value: Any, default: bool = False) -> bool:
    """宽松布尔解析（params 的值可能来自 JSON 布尔、字符串或 1/0）。"""
    if isinstance(value, bool):
        return value
    if value is None:
        return default
    return str(value).strip().lower() in ("1", "true", "yes", "on")


def _prediction_entry_blocked(code: str) -> tuple[bool, Optional[dict[str, Any]]]:
    """读取当日预测偏差告警；critical 时返回 ``(True, alert)``。

    告警由 ``src.services.prediction_deviation_guard`` 在盘中定时写入（预测 OHLC
    与实时行情的开盘/现价/高低点偏差）。这里只读缓存，不在 tick 内现算；
    任何异常都 fail-open，避免闸门自身把交易主流程打挂。
    """
    try:
        from src.services.prediction_deviation_guard import entry_block

        return entry_block(code)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[AutoTrader] 预测偏差闸门读取失败（按未阻断处理）%s: %s", code, exc)
        return False, None


def _composite_gate(params: dict, code: str) -> dict:
    """甲乙综合评分门禁：读取批量预计算快照（**只读**，绝不触发重算）。

    默认关闭（``composite_gate_enabled`` 缺省为 false），开启后三条判定：
      · ``composite_require_prediction``（默认 true）且无预测四价 → 不开新仓
      · ``composite_min_score``（默认 58）之下 → 不开新仓
      · ``composite_min_prediction_confidence`` > 0 且预测置信度低于它 → 不开新仓

    判定过程整体写入信号 ``indicators.composite_gate``，满足「采纳可追溯」。
    评分快照未覆盖该标的时**放行**（不因缺数据阻断交易），并在 detail 中说明原因。
    """
    decision: dict[str, Any] = {
        "enabled": _flag(params.get("composite_gate_enabled"), False),
        "code": code,
        "min_score": _num(params.get("composite_min_score"), 58.0),
        "min_confidence": _num(params.get("composite_min_prediction_confidence"), 0.0),
        "require_prediction": _flag(params.get("composite_require_prediction"), True),
        "score": None,
        "rating": "",
        "rating_label": "",
        "confidence": None,
        "prediction_source": None,
        "passed": True,
        "blockers": [],
        "detail": "未启用",
    }
    if not decision["enabled"]:
        return decision
    try:
        from src.services.quant.jiayi_composite_score import lookup_scores

        item = lookup_scores([code]).get(code)
    except Exception as exc:  # noqa: BLE001 - 评分模块异常不得阻断交易
        decision["detail"] = f"评分模块不可用，放行：{exc}"
        return decision
    if not item:
        decision["detail"] = "评分快照未覆盖该标的，放行"
        return decision

    pred = item.get("prediction") or {}
    score = item.get("composite_score")
    confidence = pred.get("confidence")
    decision.update(
        score=score,
        rating=item.get("rating") or "",
        rating_label=item.get("rating_label") or "",
        confidence=confidence,
        prediction_source=pred.get("source"),
    )
    blockers: list[str] = []
    if decision["require_prediction"] and not pred.get("close"):
        blockers.append("无预测四价")
    if isinstance(score, (int, float)) and score < decision["min_score"]:
        blockers.append(f"综合评分 {score} < 阈值 {decision['min_score']}")
    if (
        decision["min_confidence"] > 0
        and isinstance(confidence, (int, float))
        and confidence < decision["min_confidence"]
    ):
        blockers.append(f"预测置信度 {confidence} < 阈值 {decision['min_confidence']}")
    decision["blockers"] = blockers
    decision["passed"] = not blockers
    decision["detail"] = "通过" if not blockers else "；".join(blockers)
    return decision


class SimAutoTrader:
    def __init__(self, database=None, order_service: Optional[SimOrderService] = None) -> None:
        self._database = database or get_sim_database()
        self._orders = order_service or SimOrderService(self._database)
        self._logs = SimAutoLogService(self._database)

    def run_tick(
        self,
        *,
        account_id: int,
        user_id: int,
        strategy_ids: Optional[list[int]] = None,
        trigger: str = "manual",
    ) -> dict[str, Any]:
        started_at = utcnow_naive()
        started = time.perf_counter()
        try:
            result = self._run_tick_impl(
                account_id=account_id,
                user_id=user_id,
                strategy_ids=strategy_ids,
            )
        except Exception as exc:
            self._logs.record_failure(
                account_id=int(account_id),
                user_id=int(user_id),
                trigger=trigger,
                started_at=started_at,
                duration_ms=int((time.perf_counter() - started) * 1000),
                error=str(exc),
            )
            raise
        log_context = result.pop("_log_context", {})
        self._logs.record_success(
            account_id=int(account_id),
            user_id=int(user_id),
            trigger=trigger,
            started_at=started_at,
            duration_ms=int((time.perf_counter() - started) * 1000),
            result=result,
            log_context=log_context,
        )
        return result

    def _run_tick_impl(
        self,
        *,
        account_id: int,
        user_id: int,
        strategy_ids: Optional[list[int]] = None,
    ) -> dict[str, Any]:
        context = self._load_context(account_id=account_id, user_id=user_id, strategy_ids=strategy_ids)
        if context is None:
            raise SimOrderError("account_not_found", "模拟账户不存在", status_code=404)

        frames_cache: dict[str, pd.DataFrame] = {}
        quotes_cache: dict[str, Any] = {}
        pred_cache: dict[str, Optional[dict[str, Any]]] = {}
        levels_cache: dict[str, Optional[dict[str, Any]]] = {}
        executed: list[dict[str, Any]] = []
        signals: list[dict[str, Any]] = []
        errors: list[dict[str, Any]] = []
        order_map: dict[tuple[int, str], int] = {}
        auto_selected: list[dict[str, Any]] = []
        market_context = _load_market_entry_context()
        held_codes = sorted(context["positions"].keys())
        allocation_state = {
            "used": sum(
                float(item.get("quantity") or 0.0)
                * float(item.get("last_price") or item.get("avg_cost") or 0.0)
                for item in context["positions"].values()
            )
        }

        for strategy in context["strategies"]:
            symbols, picked = self._resolve_symbols(strategy, held_codes)
            if picked:
                auto_selected.extend(picked)
            symbol_meta = {str(item.get("code")): item for item in picked}
            placements = self._plan_strategy(
                strategy=strategy,
                symbols=symbols,
                equity=context["equity"],
                positions=context["positions"],
                frames_cache=frames_cache,
                quotes_cache=quotes_cache,
                symbol_meta=symbol_meta,
                market_context=market_context,
                allocation_state=allocation_state,
                pred_cache=pred_cache,
                levels_cache=levels_cache,
            )
            for placement in placements:
                if placement.get("action") == "hold":
                    signals.append(placement["signal"])
                    continue
                try:
                    order = self._orders.place_order(
                        account_id=account_id,
                        user_id=user_id,
                        symbol=placement["symbol"],
                        side=placement["side"],
                        quantity=placement["quantity"],
                        order_type=placement.get("order_type", "market"),
                        limit_price=placement.get("limit_price", 0),
                        effective_date=placement.get("effective_date", ""),
                        source="auto",
                        strategy_id=strategy["id"],
                        reason=placement["reason"],
                    )
                except SimOrderError as exc:
                    errors.append(
                        {"strategy_id": strategy["id"], "symbol": placement["symbol"],
                         "side": placement["side"], "error": exc.message}
                    )
                    continue
                signals.append(placement["signal"])
                executed.append(order)
                if order.get("id"):
                    order_map[(strategy["id"], placement["symbol"])] = int(order["id"])
            self._commit_strategy_run(
                strategy_id=strategy["id"],
                last_signal="; ".join(
                    s["action"] for s in signals if s["strategy_id"] == strategy["id"]
                )[:64],
                signals=[s for s in signals if s["strategy_id"] == strategy["id"]],
                order_map=order_map,
            )

        summary = (
            f"盯盘 {len(context['strategies'])} 策略 / {len(held_codes)} 持仓；"
            f"信号 {len(signals)} 条，成交 {len(executed)} 笔"
            + (f"，自动选股 {len(auto_selected)} 只" if auto_selected else "")
            + (f"，失败 {len(errors)} 条" if errors else "")
        )
        snapshot = self._settle(account_id=account_id, user_id=user_id, summary=summary)
        return {
            "account_id": int(account_id),
            "executed": executed,
            "signals": signals,
            "errors": errors,
            "auto_selected": auto_selected,
            "summary": summary,
            "equity": snapshot,
            "_log_context": {
                "strategies": context["strategies"],
                "held_codes": held_codes,
                "snapshot": snapshot_meta(),
            },
        }

    def run_account_tick(self, *, account_id: int, trigger: str = "scheduler") -> dict[str, Any]:
        """后台调度专用：按账户自身归属执行一次自动操盘（无用户会话）。"""
        with self._database.transaction() as session:
            account = get_account_row(session, account_id)
            if account is None:
                raise SimOrderError("account_not_found", "模拟账户不存在", status_code=404)
            user_id = int(account.user_id or 0)
        return self.run_tick(
            account_id=int(account_id),
            user_id=user_id,
            trigger=trigger,
        )

    # ---- 自动选股 ----
    def _resolve_symbols(
        self, strategy: dict[str, Any], held_codes: list[str]
    ) -> tuple[list[str], list[dict[str, Any]]]:
        """确定本次评估的标的：手工指定则用之；留空则按量化快照自动选股。

        无论哪种模式都会把当前持仓并入，确保持仓能被信号/风控正常卖出（T+1 由撮合层把关）。
        """
        configured = [str(code) for code in (strategy.get("symbols") or []) if str(code)]
        picked: list[dict[str, Any]] = []
        if configured:
            codes = list(dict.fromkeys(configured + held_codes))
            return codes, picked

        limit = int(_num(strategy.get("params", {}).get("universe_size"), DEFAULT_UNIVERSE_SIZE))
        params = strategy.get("params") or {}
        # 选股基准与「四价强弱榜」对齐（策略参数 four_price_align 可关，默认开）：
        # 真实下单链路必须和首页榜单同源，否则榜上推的票和模拟盘买的票会各说各话。
        picked = select_candidates(
            limit=max(1, limit),
            four_price_align=four_price_align_enabled(params),
            **risk_limits(params),
        )
        codes = [item["code"] for item in picked]
        codes = list(dict.fromkeys(codes + held_codes))
        return codes, picked

    # ---- 上下文 ----
    def _load_context(
        self, *, account_id: int, user_id: int, strategy_ids: Optional[list[int]]
    ) -> Optional[dict[str, Any]]:
        with self._database.transaction() as session:
            account = get_account_row(session, account_id)
            if account is None or int(account.user_id or 0) != int(user_id):
                return None
            query = select(SimStrategy).where(
                SimStrategy.account_id == int(account_id),
                SimStrategy.status == "running",
                SimStrategy.auto_trade.is_(True),
            )
            if strategy_ids:
                query = query.where(SimStrategy.id.in_([int(i) for i in strategy_ids]))
            rows = list(session.scalars(query.order_by(SimStrategy.id)).all())
            strategies = [
                {
                    "id": int(row.id),
                    "name": row.name,
                    "strategy_type": row.strategy_type,
                    "symbols": _loads(row.symbols_json, []),
                    "params": _loads(row.params_json, {}),
                    "max_position_pct": float(row.max_position_pct or 0.0),
                    "stop_loss_pct": float(row.stop_loss_pct or 0.0),
                    "take_profit_pct": float(row.take_profit_pct or 0.0),
                }
                for row in rows
            ]
            positions = {
                row.symbol: {
                    "quantity": float(row.quantity or 0.0),
                    "available_quantity": float(row.available_quantity or 0.0),
                    "avg_cost": float(row.avg_cost or 0.0),
                    "last_price": float(row.last_price or 0.0),
                }
                for row in session.scalars(
                    select(SimPosition).where(SimPosition.account_id == int(account_id))
                ).all()
            }
            equity = compute_equity(session, account)
        return {"strategies": strategies, "positions": positions, "equity": equity}

    # ---- 信号 + 风控 + 下单计划 ----
    def _next_day_prediction(self, symbol: str, frame: Optional[pd.DataFrame]) -> Optional[dict[str, Any]]:
        """用 KLinePredictor 生成隔日预测参考：悲观路径低点（低位吸筹）与乐观路径高点（目标位出货）。

        失败或数据不足返回 None（fail-open，不影响原策略流程）。帧要求含 open/high/low/close/volume。
        """
        if frame is None or not isinstance(frame, pd.DataFrame) or len(frame) < 60:
            return None
        if not {"open", "high", "low", "close", "volume"}.issubset(frame.columns):
            return None
        try:
            from src.core.kline_predictor import KLinePredictor

            res = KLinePredictor(rr_threshold=1.5).project_paths(
                frame.reset_index(drop=True),
                pred_len=1,
                stock_code=str(symbol or ""),
            )
            pess = res.get("pessimistic")
            opt = res.get("optimistic")
            base = res.get("base")
            if (
                pess is None or opt is None or base is None
                or pess.empty or opt.empty or base.empty
            ):
                return None
            low = float(pess["low"].iloc[0])
            high = float(opt["high"].iloc[0])
            base_close = float(base["close"].iloc[0])
            if low <= 0 or high <= 0 or high < low:
                return None
            from src.sim_trading.prediction_levels import next_trading_date

            anchor_date = pd.Timestamp(frame.iloc[-1]["date"]).date()
            return {
                "open": round(float(base["open"].iloc[0]), 3),
                "low": round(low, 3),
                "high": round(high, 3),
                "close": round(base_close, 3) if base_close and base_close > 0 else None,
                "base_close": round(base_close, 3) if base_close and base_close > 0 else None,
                "target_date": next_trading_date(anchor_date),
                "as_of_date": anchor_date.isoformat(),
            }
        except Exception as exc:  # noqa: BLE001 - 预测失败不阻断自动操盘
            logger.debug("[sim_auto] 隔日预测失败 %s: %s", symbol, exc)
            return None

    def _plan_strategy(
        self,
        *,
        strategy: dict[str, Any],
        symbols: list[str],
        equity: dict[str, float],
        positions: dict[str, dict[str, float]],
        frames_cache: dict[str, pd.DataFrame],
        quotes_cache: dict[str, Any],
        symbol_meta: Optional[dict[str, dict[str, Any]]] = None,
        market_context: Optional[dict[str, Any]] = None,
        allocation_state: Optional[dict[str, float]] = None,
        pred_cache: Optional[dict[str, Optional[dict[str, Any]]]] = None,
        levels_cache: Optional[dict[str, Optional[dict[str, Any]]]] = None,
    ) -> list[dict[str, Any]]:
        symbol_meta = symbol_meta or {}
        allocation_state = allocation_state if allocation_state is not None else {"used": 0.0}
        pred_cache = pred_cache if pred_cache is not None else {}
        levels_cache = levels_cache if levels_cache is not None else {}
        plan: list[dict[str, Any]] = []
        for symbol in symbols:
            frame = frames_cache.get(symbol)
            if frame is None:
                frame = fetch_daily_frame(symbol, days=FRAME_DAYS)
                frames_cache[symbol] = frame
            # 当日涨幅与日内分位取实时口径：日线末根可能是与上一交易日等值重复的占位 bar，
            # 会让涨幅/分位失真；同一 tick 内按标的缓存，避免重复取数。
            if symbol not in quotes_cache:
                quotes_cache[symbol] = fetch_quote(symbol)
            quote = quotes_cache[symbol]
            day_gain_pct = None
            percentile = None
            prev_close = None
            if quote is not None and quote.is_valid:
                if float(quote.prev_close) > 0:
                    price_from_quote = float(quote.price)
                    day_gain_pct = (price_from_quote / float(quote.prev_close) - 1) * 100
                    prev_close = float(quote.prev_close)
                percentile = intraday_percentile(quote.price, quote.high, quote.low)
            meta = symbol_meta.get(symbol) or {}
            # 选股时记录的预测高低点（universe.select_candidates 的候选元数据）：
            # pred_low=低位吸筹参考、pred_high=目标位出货参考。**买入限价与止盈目标位都直接
            # 采用这里记录的值**，使「选股看到的价位」与「实际下单/止盈的价位」严格同值，
            # 不受后续重新取数时的采样差异影响（缺失时才回退本 tick 取的面板/引擎预测）。
            selected_pred_low = _num(meta.get("pred_low"), 0.0)
            selected_pred_high = _num(meta.get("pred_high"), 0.0)
            selected_pred_target = str(
                meta.get("pred_target_date") or meta.get("target_date") or ""
            ).strip()
            pred = pred_cache.get(symbol)
            if pred is None:
                pred = self._next_day_prediction(symbol, frame)
                pred_cache[symbol] = pred

            # 买点时机评分的高低点口径：panel = 「预测面板」卡片同源的预测高低点（默认），
            # engine = 原引擎隔日预测（乐观路径高点 / 悲观路径低点）。
            # 面板口径与用户看到的卡片一致，但每只标的要走一次预测链路（有缓存）；
            # 若嫌盯盘一轮过慢，把 SIM_ENTRY_TIMING_PREDICTION 设为 engine 即可回退。
            levels = levels_cache.get(symbol)
            if levels is None:
                levels = fetch_levels(symbol)
                levels_cache[symbol] = levels
            panel_usable = bool(levels) and not levels.get("degraded")
            if ENTRY_TIMING_PREDICTION == "panel" and panel_usable:
                meta = {
                    **meta,
                    "pred_low": levels["low"],
                    "pred_high": levels["high"],
                    "pred_open": levels.get("open"),
                    "pred_close": levels.get("close"),
                    "pred_base_close": levels.get("base_close"),
                    "pred_target_date": levels.get("target_date"),
                    "pred_as_of_date": levels.get("as_of_date"),
                    "prediction_source": "panel",
                }
            elif pred:
                meta = {
                    **meta,
                    "pred_low": pred["low"],
                    "pred_high": pred["high"],
                    "pred_open": pred.get("open"),
                    "pred_close": pred.get("close"),
                    "pred_base_close": pred.get("base_close"),
                    "pred_target_date": pred.get("target_date"),
                    "pred_as_of_date": pred.get("as_of_date"),
                    "prediction_source": "engine",
                }
            prediction_target = str(
                selected_pred_target
                or meta.get("pred_target_date")
                or meta.get("target_date")
                or ""
            ).strip()
            try:
                from src.core.trading_calendar import get_market_now

                execution_day = get_market_now("cn").date().isoformat()
            except Exception:  # noqa: BLE001
                from datetime import date

                execution_day = date.today().isoformat()
            prediction_active = bool(
                prediction_target and prediction_target == execution_day
            )
            from src.sim_trading.ohlc_quality import analyze_ohlc

            latest_bar = frame.iloc[-1] if not frame.empty else {}
            ohlc_quality = analyze_ohlc(
                {
                    "open": latest_bar.get("open"),
                    "high": latest_bar.get("high"),
                    "low": latest_bar.get("low"),
                    "close": latest_bar.get("close"),
                    "prev_close": meta.get("prev_close") or meta.get("pre_close"),
                    "pred_low": meta.get("pred_low"),
                    "pred_high": meta.get("pred_high"),
                    "pred_base_close": meta.get("pred_base_close"),
                    "amplitude_pct": meta.get("amplitude_pct"),
                    "turnover_rate": meta.get("turnover_rate"),
                    "amount_yi": meta.get("amount_yi"),
                }
            )
            extreme_context = {
                "percentile": percentile,
                "prev_close": prev_close,
                "expected_upside_pct": meta.get("expected_upside_pct"),
                "expected_downside_pct": meta.get("expected_downside_pct"),
            }
            position = positions.get(symbol)
            signal = evaluate_signal(
                strategy_type=strategy["strategy_type"],
                params=strategy["params"],
                frame=frame,
                avg_cost=position["avg_cost"] if position else 0.0,
                has_position=bool(position and position["quantity"] > 0),
                day_gain_pct=day_gain_pct,
                extreme_context=extreme_context,
            )
            price = (
                float(quote.price)
                if quote is not None and quote.is_valid and float(quote.price) > 0
                else float(frame["close"].iloc[-1]) if not frame.empty else 0.0
            )

            entry_decision = evaluate_entry_timing(
                frame=frame,
                params=strategy["params"],
                candidate=meta,
                day_gain_pct=day_gain_pct,
                percentile=percentile,
                market_context=market_context,
            )

            side = signal["action"]
            reason = signal["reason"]
            quantity = 0.0
            risk_exit = False

            # 风控优先：固定止损、固定止盈、盈利回撤止盈。
            if position and position["quantity"] > 0 and position["avg_cost"] > 0 and price > 0:
                exit_params = dict(strategy["params"] or {})
                # 目标位止盈的取值优先级：
                #   ① 选股时记录的 pred_high（严格同值，选股看到的目标位就是止盈位）
                #   ② 本 tick 取的面板预测最高（持仓不在本次候选内，或选股时预测缺失）
                #   ③ 引擎预测高点（面板不可用时的兜底）
                if prediction_active and selected_pred_high > 0:
                    exit_params["pred_high"] = selected_pred_high
                    exit_params["pred_high_source"] = "selection"
                elif prediction_active and panel_usable:
                    exit_params["pred_high"] = levels["high"]
                    exit_params["pred_high_source"] = "panel"
                elif prediction_active and pred:
                    exit_params["pred_high"] = pred["high"]
                    exit_params["pred_high_source"] = "engine"
                exit_decision = evaluate_exit_decision(
                    frame=frame,
                    avg_cost=position["avg_cost"],
                    current_price=price,
                    stop_loss_pct=strategy["stop_loss_pct"],
                    take_profit_pct=strategy["take_profit_pct"],
                    params=exit_params,
                )
                # 盘中穿透保护（2026-10-14 复盘）：止损不只看「本 tick 的实时价」。
                # 实测 300450 设 4% 止损却成交在 -6.35%/-8.12%：急跌日在两次 tick 之间
                # 已跌穿止损位，本 tick 看到的价格远低于止损价。这里改为：只要**当日**的
                # 最低价已击穿止损位（或开盘即跳空跌破），即视为止损已触发，不漏判。
                if not exit_decision.get("triggered"):
                    breach = _intraday_stop_breach(
                        frame,
                        avg_cost=position["avg_cost"],
                        stop_loss_pct=strategy["stop_loss_pct"],
                    )
                    if breach:
                        pnl_pct = (price / float(position["avg_cost"]) - 1.0) * 100.0
                        exit_decision = {
                            "triggered": True,
                            "condition": "stop_loss_intraday",
                            "reason": breach,
                            "pnl_pct": round(pnl_pct, 4),
                        }
                if exit_decision.get("triggered"):
                    side, quantity = "sell", position["available_quantity"]
                    risk_exit = True
                    reason = str(exit_decision.get("reason") or "触发风控卖出")
            else:
                exit_decision = {"triggered": False}

            if side == "buy" and not entry_decision["passed"]:
                side = "hold"
                detail = "；".join(entry_decision.get("blockers") or entry_decision.get("reasons") or [])
                reason = (
                    f"等待低位买点（时机分 {entry_decision['entry_score']:.1f}）"
                    + (f"：{detail}" if detail else "")
                )

            if (
                side == "buy"
                and not ohlc_quality.get("execution_eligible")
            ):
                side = "hold"
                reason = (
                    "实际 OHLC 质量未通过，暂停低吸："
                    f"{ohlc_quality.get('execution_reason') or '执行资格不足'}"
                )

            if side == "buy" and not prediction_target:
                side = "hold"
                reason = f"{reason}；预测目标交易日缺失，拒绝使用无法定位生效日的价位"
            elif side == "buy" and prediction_target < execution_day:
                side = "hold"
                reason = f"{reason}；预测目标日 {prediction_target} 已过期，拒绝补用历史价位"

            # ---- 预测偏差闸门（critical 暂停开仓）----
            # 与盘中执行服务共用同一份告警库：预测 OHLC 与实时行情出现 critical 级偏离
            # 时，预测价位已不可信，继续按 pred_low 挂限价就是"炒到山腰"的来源。
            # 失败按 fail-open 处理——闸门本身异常不得拖垮交易主流程。
            if side == "buy":
                blocked, dev_alert = _prediction_entry_blocked(symbol)
                if blocked:
                    side = "hold"
                    reasons_text = "；".join(
                        str(x) for x in ((dev_alert or {}).get("trigger_reasons") or [])
                    )
                    reason = (
                        "预测偏差超阈值（critical），暂停开仓"
                        + (f"：{reasons_text[:180]}" if reasons_text else "")
                    )

            # ---- 甲乙综合评分门禁（默认关闭；开启后按综合评分/预测置信度拦截开新仓）----
            # 只读后台预计算的评分快照，不在 tick 里现算；判定结果随信号落库，可追溯。
            composite_gate = _composite_gate(strategy["params"], symbol)
            if side == "buy" and composite_gate["enabled"] and not composite_gate["passed"]:
                side = "hold"
                reason = (
                    f"综合评分门禁拦截（评分 {composite_gate['score']}，"
                    f"要求 ≥{composite_gate['min_score']}）：{composite_gate['detail']}"
                )

            # ---- 成交价严格对齐该股「下一交易日」预测的最高/最低（限价单）----
            # 面板卡片就是这套价：买在预测最低附近、卖在预测最高附近，只有价格走到预测值
            # 附近才成交，不再是市价随行就市。限价按 SIM_PRED_TOL_PCT（默认 0.3%）向可成交
            # 侧内缩，避免正好压在预测值上而永远等不到成交。
            # · 无可用预测（或预测降级）→ 不开新仓；风控类卖出仍走市价，保证能出。
            order_type = "market"
            limit_price = 0.0
            limit_price_source: Optional[str] = None
            trade_levels: Optional[dict[str, Any]] = None
            if side in ("buy", "sell"):
                trade_levels = levels
                # 买入限价固定成「选股时记录的低点」、卖出限价固定成「选股时记录的高点」：
                # 选股看到的那两条线就是实际下单/止盈用的线，不受后续重新取数的采样差异影响。
                # 候选里没有（固定标的策略、或选股时预测缺失）才回退本 tick 取的面板/引擎预测。
                if side == "buy" and selected_pred_low > 0:
                    planned_limit = aligned_limit("buy", {"low": selected_pred_low})
                    limit_price_source = "selection"
                elif side == "sell" and selected_pred_high > 0:
                    planned_limit = aligned_limit("sell", {"high": selected_pred_high})
                    limit_price_source = "selection"
                else:
                    planned_limit = aligned_limit(side, trade_levels)
                    if planned_limit is not None:
                        limit_price_source = "panel" if panel_usable else "engine"
                if side == "buy":
                    if planned_limit is None:
                        side = "hold"
                        reason = f"{reason}；无可用隔日预测（或预测降级），不开新仓"
                    else:
                        order_type, limit_price = "limit", planned_limit
                elif planned_limit is not None and not risk_exit:
                    order_type, limit_price = "limit", planned_limit

            if side == "buy" and quantity == 0.0:
                # max_position_pct 是「单标的仓位上限」，不按候选数量摊薄：
                # 总仓位由可用资金自然约束，自动选股时不会因标的变多而买不起一手。
                budget = equity["equity"] * strategy["max_position_pct"]
                held_value = (position["quantity"] * price) if position else 0.0
                total_limit = max(
                    strategy["max_position_pct"],
                    min(1.0, _num(strategy["params"].get("max_total_position_pct"), 0.8)),
                )
                portfolio_remaining = max(
                    0.0,
                    equity["equity"] * total_limit - float(allocation_state.get("used") or 0.0),
                )
                target = max(0.0, min(budget - held_value, portfolio_remaining))
                quantity = float(_lot_quantity(target, price))
                if quantity <= 0:
                    side = "hold"
                    reason = f"{reason}；单票或总仓位上限已满足，跳过"
                else:
                    allocation_state["used"] = float(allocation_state.get("used") or 0.0) + quantity * price
            elif side == "sell" and quantity == 0.0:
                if position and position["available_quantity"] > 0:
                    quantity = position["available_quantity"]
                else:
                    side = "hold"
                    reason = f"{reason}；无可卖持仓（T+1 限制或空仓）"

            effective_date = (
                prediction_target
                if side == "buy" or (side == "sell" and not risk_exit)
                else ""
            )
            plan.append(
                {
                    "symbol": symbol,
                    "side": side,
                    "quantity": quantity,
                    "reason": reason,
                    "action": "hold" if side == "hold" else side,
                    "order_type": order_type,
                    "limit_price": limit_price,
                    "effective_date": effective_date,
                    "signal": {
                        "strategy_id": strategy["id"],
                        "symbol": symbol,
                        "action": side,
                        "quantity": quantity,
                        "price": price,
                        "reason": reason,
                        "indicators": {
                            **(signal.get("indicators") or {}),
                            "entry_timing": entry_decision,
                            "exit_decision": exit_decision,
                            "composite_gate": composite_gate,
                            "prediction": pred,
                            "prediction_levels": trade_levels,
                            "prediction_target_date": prediction_target or None,
                            "prediction_active": prediction_active,
                            "ohlc_quality": ohlc_quality,
                            "order_type": order_type,
                            "limit_price": round(limit_price, 4) if limit_price else None,
                            "limit_price_source": limit_price_source,
                            "selected_pred_low": selected_pred_low or None,
                            "selected_pred_high": selected_pred_high or None,
                            "decision_price": round(price, 4),
                            "effective_date": effective_date or None,
                        },
                    },
                }
            )
        return plan

    # ---- 落库 ----
    def _commit_strategy_run(
        self,
        *,
        strategy_id: int,
        last_signal: str,
        signals: list[dict[str, Any]],
        order_map: dict[tuple[int, str], int],
    ) -> None:
        with self._database.transaction(immediate=True) as session:
            strategy = session.scalar(
                select(SimStrategy).where(SimStrategy.id == int(strategy_id))
            )
            if strategy is None:
                return
            for signal in signals:
                record_signal(
                    session,
                    strategy_id=strategy_id,
                    account_id=int(strategy.account_id),
                    symbol=signal["symbol"],
                    action=signal["action"],
                    quantity=float(signal.get("quantity") or 0.0),
                    price=float(signal.get("price") or 0.0),
                    reason=signal["reason"],
                    indicators=signal.get("indicators") or {},
                    executed_order_id=order_map.get((int(strategy_id), signal["symbol"])),
                )
            mark_strategy_run(session, strategy, signal=last_signal)

    def _settle(self, *, account_id: int, user_id: int, summary: str = "") -> dict[str, Any]:
        self._orders.settle_pending_orders(account_id=account_id, user_id=user_id)
        self._orders.refresh_position_prices(account_id=account_id, user_id=user_id)
        with self._database.transaction(immediate=True) as session:
            account = get_account_row(session, account_id)
            if account is None:
                return {}
            account.auto_last_tick_at = utcnow_naive()
            if summary:
                account.auto_last_summary = summary[:255]
            record_equity_snapshot(session, account)
            return compute_equity(session, account)
