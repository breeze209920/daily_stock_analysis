# -*- coding: utf-8 -*-
"""风险优先的组合回测：收盘出信号 → 次开盘成交 → 诚实指标。

成交与防作弊约束
----------------
- 信号只用 ``frame[:t+1]``；t 日收盘后生成委托，t+1 开盘成交，信号延迟恒为 1 个交易日；
- 买入价 = 次开盘 + 滑点 + 佣金；卖出价 = 成交价 - 滑点 - 佣金 - 印花税；
- 开盘触及涨跌停（距停板 0.2% 以内）视为无法成交并撤销委托；
- 同日同时触及止损与止盈按「先止损」处理，避免高估；T+1 当日不可卖；
- 不引入分红、送股、停牌复牌特殊处理：本地日线若为不复权数据，回测结果仅作
  相对比较，不能当作实盘收益承诺。

输出指标刻意包含「没达标」的证据：周度收益明细、最长连败周、最差周、
最大回撤、被门禁拒绝的原因分布。
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, List, Mapping, Optional, Sequence

import numpy as np
import pandas as pd

from src.quant_lab.cross_section import Candidate, CrossSectionConfig, rank_candidates
from src.quant_lab.predictor import signal_snapshot
from src.quant_lab.risk_gate import (
    PortfolioSnapshot,
    Position,
    RiskConfig,
    evaluate_entry,
    evaluate_exit,
)
from src.quant_lab.strength import composite, dimension_scores, normalize_weights
from src.quant_lab.symbol_baselines import estimate_baseline, per_symbol_thresholds
from src.utils.indicators import rolling_mean

PIPELINE = [
    "本地 OHLCV 归一(src.quant_lab.data.normalize_frame)",
    "个股 HLC 独立基准(src.quant_lab.symbol_baselines)",
    "信号快照(src.quant_lab.predictor.signal_snapshot / KLinePredictor)",
    "四维强度(src.quant_lab.strength.dimension_scores + composite)",
    "信号门禁与仓位风控(src.quant_lab.risk_gate)",
    "次开盘成交与成本(src.quant_lab.portfolio_backtest)",
    "周度收益与回撤验收(src.quant_lab.portfolio_backtest.summarize)",
]


@dataclass
class PendingOrder:
    code: str
    shares: int
    side: str
    decision_date: str
    stop_pct: float = 0.0
    take_profit_pct: float = 0.0
    force: bool = False


@dataclass
class PendingExit:
    code: str
    decision_date: str
    reason: str


@dataclass
class BacktestState:
    cash: float
    positions: Dict[str, Position] = field(default_factory=dict)
    cooldown_until: Dict[str, str] = field(default_factory=dict)
    consecutive_losses: int = 0
    loss_cooldown_until: str = ""


def _week_key(day: str) -> str:
    try:
        parsed = date.fromisoformat(day[:10])
    except ValueError:
        return day[:7]
    iso = parsed.isocalendar()
    return f"{iso.year}-W{iso.week:02d}"


def _cost_buy(shares: int, price: float, cfg: RiskConfig) -> float:
    return shares * price * (1.0 + cfg.commission_rate + cfg.slippage_bps / 10000.0)


def _cost_sell(shares: int, price: float, cfg: RiskConfig) -> float:
    return shares * price * (1.0 - cfg.commission_rate - cfg.stamp_duty_rate - cfg.slippage_bps / 10000.0)


def _bar_at(frames: Mapping[str, pd.DataFrame], code: str, day: str,
            index_map: Mapping[str, Mapping[str, int]]) -> Optional[pd.Series]:
    idx = index_map.get(code, {}).get(day)
    if idx is None:
        return None
    return frames[code].iloc[idx]


def _fill_price(bar: pd.Series, side: str, cfg: RiskConfig) -> float:
    raw = float(bar["open"])
    slip = raw * cfg.slippage_bps / 10000.0
    return raw + slip if side == "buy" else raw - slip


def _limit_blocked(bar: pd.Series, side: str, code: str) -> bool:
    """按统一 A 股规则过滤不可成交的方向性一字板开盘。"""
    from src.core.price_limit import limit_prices

    prev_close = float(bar.get("prev_close", 0.0) or 0.0)
    if prev_close <= 0:
        prev_close = float(bar["close"])  # 兜底：以当日收盘近似，宁可错过不可追板
    open_price = float(bar["open"])
    if prev_close <= 0 or open_price <= 0:
        return False

    name = bar.get("name")
    if name is None or pd.isna(name):
        name = bar.get("stock_name")
    if name is None or pd.isna(name):
        name = ""
    limit_up, limit_down = limit_prices(
        code,
        prev_close,
        as_of=bar.get("date"),
        name=str(name),
    )
    # 买单只会因接近涨停而无法成交；卖单只会因接近跌停而无法成交。
    # 把反方向的停板也视为不可成交会错误地撤掉可成交订单。
    tolerance = 0.002  # 距理论停板 0.2% 以内
    if side == "buy" and limit_up is not None:
        return open_price >= float(limit_up) * (1.0 - tolerance)
    if side == "sell" and limit_down is not None:
        return open_price <= float(limit_down) * (1.0 + tolerance)
    return False


def run_portfolio_backtest(
    frames: Mapping[str, pd.DataFrame],
    *,
    cfg: RiskConfig = RiskConfig(),
    weights: Optional[Mapping[str, Any]] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    cross_section_cfg: Optional[CrossSectionConfig] = None,
    use_cross_section: bool = False,
    exit_mode: str = "hard",
    trail_atr_mult: float = 1.5,
) -> Dict[str, Any]:
    """运行组合回测；返回逐日权益、成交、周度收益与诚实指标。

    默认 ``use_cross_section=False`` + ``exit_mode='hard'`` 是 8 只本地日线上
    实测最优的组合（见 docs/quant-lab-risk-first.md 打磨章节）。
    横截面 TOP 选股与趋势延长/追踪止损已实现，但同数据对比一致退化，
    仅作为可选实验模式保留，不建议用于实盘或默认配置。
    """
    frames = {str(code): frame for code, frame in (frames or {}).items()
              if frame is not None and not frame.empty}
    if not frames:
        raise ValueError("回测至少需要一只标的的日线")

    index_map: Dict[str, Dict[str, int]] = {}
    for code, frame in frames.items():
        working = frame.copy()
        if "prev_close" not in working.columns:
            working["prev_close"] = working["close"].shift(1)
        frames[code] = working
        index_map[code] = {str(row["date"]): i for i, (_, row) in enumerate(working.iterrows())}

    all_dates = sorted({str(day) for mapping in index_map.values() for day in mapping})
    if start_date:
        all_dates = [day for day in all_dates if day >= str(start_date)]
    if end_date:
        all_dates = [day for day in all_dates if day <= str(end_date)]
    if len(all_dates) < 80:
        raise ValueError(f"交易日不足（{len(all_dates)} < 80），无法形成有效回测")

    state = BacktestState(cash=float(cfg.initial_cash))
    effective_weights = normalize_weights(dict(weights or {}))
    equity_curve: List[Dict[str, Any]] = []
    trades: List[Dict[str, Any]] = []
    decisions: List[Dict[str, Any]] = []
    rejected: Counter = Counter()
    pending_orders: List[PendingOrder] = []
    pending_exits: List[PendingExit] = []
    peak_equity = float(cfg.initial_cash)
    day_start_equity = float(cfg.initial_cash)
    week_start_equity = float(cfg.initial_cash)
    current_week = _week_key(all_dates[0])
    date_to_index = {day: i for i, day in enumerate(all_dates)}

    for day in all_dates:
        # 冷静期到期后恢复交易权限（否则连败熔断会永久锁死组合）。
        if state.loss_cooldown_until and day >= state.loss_cooldown_until:
            state.consecutive_losses = 0
            state.loss_cooldown_until = ""
        week = _week_key(day)
        if week != current_week:
            current_week = week
            week_start_equity = day_start_equity

        # 1) 昨日收盘生成的委托在今日开盘执行。
        for order in pending_orders:
            bar = _bar_at(frames, order.code, day, index_map)
            if bar is None:
                rejected["标的当日停牌或缺失"] += 1
                continue
            if _limit_blocked(bar, order.side, order.code):
                rejected["开盘触及涨跌停无法成交"] += 1
                continue
            price = _fill_price(bar, order.side, cfg)
            if order.side == "buy" and order.shares > 0:
                cost = _cost_buy(order.shares, price, cfg)
                if cost > state.cash + 1e-6:
                    rejected["可用资金不足"] += 1
                    continue
                state.cash -= cost
                state.positions[order.code] = Position(
                    code=order.code,
                    shares=order.shares,
                    entry_price=price,
                    entry_date=day,
                    stop_price=round(price * (1.0 - order.stop_pct / 100.0), 4),
                    target_price=round(price * (1.0 + order.take_profit_pct / 100.0), 4),
                    risk_amount=round(order.shares * price * order.stop_pct / 100.0, 2),
                    initial_stop_pct=order.stop_pct,
                )
            elif order.side == "sell" and order.code in state.positions:
                position = state.positions.pop(order.code)
                state.cash += _cost_sell(position.shares, price, cfg)
        pending_orders = []

        # 2) 次开盘的被动离场（趋势破坏 / 时间止损 / 组合熔断）。
        still_pending: List[PendingExit] = []
        for exit_order in pending_exits:
            bar = _bar_at(frames, exit_order.code, day, index_map)
            position = state.positions.get(exit_order.code)
            if bar is None or position is None:
                continue
            if _limit_blocked(bar, "sell", exit_order.code):
                still_pending.append(exit_order)
                rejected["跌停无法离场（顺延）"] += 1
                continue
            price = _fill_price(bar, "sell", cfg)
            proceeds = _cost_sell(position.shares, price, cfg)
            state.cash += proceeds
            del state.positions[exit_order.code]
            trades.append(_trade_record(position, day, price, exit_order.reason,
                                        "next_open", held=date_to_index[day] - date_to_index[position.entry_date]))
            state.cooldown_until[exit_order.code] = _offset_day(all_dates, day, 2)
            _register_outcome(state, proceeds, position.shares * position.entry_price,
                              day, all_dates, cfg)
        pending_exits = still_pending

        # 3) 日内止损/止盈（价格触发，当日成交）。
        flatten = state.cash < 0 or _current_drawdown(
            state, frames, index_map, day, peak_equity) >= cfg.max_drawdown_limit
        for code, position in list(state.positions.items()):
            bar = _bar_at(frames, code, day, index_map)
            if bar is None:
                continue
            entry_idx = date_to_index.get(position.entry_date, 0)
            position.days_held = max(0, date_to_index[day] - entry_idx)
            baseline = estimate_baseline(frames[code], code, end_index=index_map[code][day])
            thresholds = per_symbol_thresholds(baseline)
            closes = pd.to_numeric(
                frames[code].iloc[: index_map[code][day] + 1]["close"], errors="coerce"
            ).to_numpy(dtype=float)
            ma10_series = rolling_mean(closes, 10)
            trend_reference = float(ma10_series[-1]) if np.isfinite(ma10_series[-1]) else None
            decision = evaluate_exit(
                position=position,
                bar={"high": float(bar["high"]), "low": float(bar["low"]), "close": float(bar["close"])},
                baseline=baseline,
                thresholds=thresholds,
                cfg=cfg,
                force_flatten=flatten,
                exit_mode=exit_mode,
                trend_reference=trend_reference,
                trail_atr_mult=trail_atr_mult,
            )
            # 当日最高价在「检查完当日成交条件之后」才更新，并用于次日的
            # 保本/追踪止损，避免用当日高点倒推当日止损价（日内路径依赖）。
            if float(bar["high"]) > position.highest_price:
                position.highest_price = float(bar["high"])
            if decision.exit_now:
                proceeds = _cost_sell(position.shares, decision.price, cfg)
                state.cash += proceeds
                trades.append(_trade_record(position, day, decision.price, decision.reasons[0],
                                            "intraday", held=position.days_held))
                del state.positions[code]
                state.cooldown_until[code] = _offset_day(all_dates, day, 2)
                _register_outcome(state, proceeds, position.shares * position.entry_price,
                                  day, all_dates, cfg)
            elif decision.exit_at_next_open:
                pending_exits.append(PendingExit(code, day, decision.reasons[0]))

        # 4) 收盘盯市与权益记录。
        equity = state.cash + sum(
            pos.shares * float(_bar_at(frames, code, day, index_map)["close"])
            for code, pos in state.positions.items()
            if _bar_at(frames, code, day, index_map) is not None
        )
        peak_equity = max(peak_equity, equity)
        equity_curve.append({
            "date": day,
            "equity": round(equity, 2),
            "cash": round(state.cash, 2),
            "positions": len(state.positions),
            "drawdown_pct": round(max(0.0, (1.0 - equity / peak_equity) * 100.0), 4),
        })

        # 5) 收盘后生成次日委托（严格只用截至今日的数据）。
        snapshot = PortfolioSnapshot(
            date=day,
            equity=equity,
            cash=state.cash,
            peak_equity=peak_equity,
            day_start_equity=day_start_equity,
            week_start_equity=week_start_equity,
            positions=dict(state.positions),
            cooldown_until=dict(state.cooldown_until),
            consecutive_losses=state.consecutive_losses,
        )
        candidates: Dict[str, Candidate] = {}
        candidate_meta: Dict[str, Dict[str, Any]] = {}
        for code, frame in frames.items():
            idx = index_map[code].get(day)
            if idx is None:
                continue
            window = frame.iloc[: idx + 1].reset_index(drop=True)
            baseline = estimate_baseline(frame, code, end_index=idx)
            thresholds = per_symbol_thresholds(baseline)
            dims = dimension_scores(window)
            strength = composite(dims.get("dimensions") or {}, effective_weights)
            # 与 predictor.forecast_next 的 strength 契约一致：门禁需要逐维分数。
            strength["dimensions"] = dims.get("dimensions") or {}
            signal = signal_snapshot(window, code)
            decision = evaluate_entry(
                frame=window,
                end_index=len(window) - 1,
                baseline=baseline,
                thresholds=thresholds,
                signal=signal,
                strength=strength,
                portfolio=snapshot,
                cfg=cfg,
            )
            if not decision.approved:
                for reason in decision.reasons:
                    rejected[reason.split(" ")[0]] += 1
                continue
            if code in state.positions:
                rejected["已有持仓不重复开仓"] += 1
                continue
            take_profit_pct = (decision.target_price / float(window.iloc[-1]["close"]) - 1.0) * 100.0
            candidates[code] = Candidate(
                code=code,
                strength_score=decision.score,
                dimensions=dict(strength["dimensions"]),
                signal_action=str(signal.get("action") or ""),
                atr_pct=float(baseline.atr_pct),
                atr_p50=float(baseline.atr_pct_p50),
                shares=decision.shares,
                stop_pct=decision.stop_pct,
                take_profit_pct=take_profit_pct,
                risk_amount=decision.risk_amount,
            )
            candidate_meta[code] = {
                "shares": decision.shares,
                "stop_pct": decision.stop_pct,
                "take_profit_pct": take_profit_pct,
                "risk_amount": decision.risk_amount,
            }

        selected_codes = set(candidates)
        if use_cross_section and candidates:
            ranking_cfg = cross_section_cfg or CrossSectionConfig()
            available_slots = max(0, cfg.max_positions - len(state.positions))
            ranking = rank_candidates(
                list(candidates.values()),
                top_n=min(ranking_cfg.top_n, available_slots),
                cfg=ranking_cfg,
            )
            selected_codes = {code for code, item in ranking.items() if item.selected}
            for _code, item in ranking.items():
                if not item.selected:
                    for reason in item.reasons:
                        rejected[reason.split(" ")[0]] += 1
            for code in selected_codes:
                candidate_meta[code]["rank_score"] = ranking[code].rank_score
                candidate_meta[code]["rank_breakdown"] = ranking[code].breakdown

        for code in sorted(selected_codes):
            meta = candidate_meta[code]
            pending_orders.append(PendingOrder(
                code=code,
                shares=meta["shares"],
                side="buy",
                decision_date=day,
                stop_pct=meta["stop_pct"],
                take_profit_pct=meta["take_profit_pct"],
            ))
            decisions.append({
                "decision_date": day,
                "execute_date": "next_open",
                "code": code,
                "shares": meta["shares"],
                "score": candidates[code].strength_score,
                "rank_score": meta.get("rank_score"),
                "rank_breakdown": meta.get("rank_breakdown"),
                "stop_pct": meta["stop_pct"],
                "take_profit_pct": round(meta["take_profit_pct"], 3),
                "risk_amount": meta["risk_amount"],
            })

        day_start_equity = equity

    result = summarize(
        equity_curve=equity_curve,
        trades=trades,
        decisions=decisions,
        rejected=dict(rejected.most_common()),
        cfg=cfg,
        codes=sorted(frames),
    )
    result["equity_curve"] = equity_curve
    result["trades"] = trades
    result["orders"] = decisions
    result["pipeline"] = list(PIPELINE)
    result["cross_section_enabled"] = bool(use_cross_section)
    result["exit_mode"] = exit_mode
    result["trail_atr_mult"] = trail_atr_mult
    result["cross_section_config"] = (
        (cross_section_cfg or CrossSectionConfig()).__dict__
        if use_cross_section else None
    )
    return result


def _register_outcome(
    state: BacktestState,
    proceeds: float,
    cost_basis: float,
    day: str,
    all_dates: Sequence[str],
    cfg: RiskConfig,
) -> None:
    """更新连败计数；触发上限时进入有期限的冷静期，避免永久锁死。"""
    if proceeds < cost_basis:
        state.consecutive_losses += 1
    else:
        state.consecutive_losses = 0
        state.loss_cooldown_until = ""
        return
    if state.consecutive_losses >= cfg.max_consecutive_losses and not state.loss_cooldown_until:
        state.loss_cooldown_until = _offset_day(all_dates, day, cfg.loss_cooldown_days)


def _offset_day(all_dates: Sequence[str], day: str, offset: int) -> str:
    idx = all_dates.index(day) if day in all_dates else 0
    return all_dates[min(len(all_dates) - 1, idx + offset)]


def _current_drawdown(state: BacktestState, frames: Mapping[str, pd.DataFrame],
                      index_map: Mapping[str, Mapping[str, int]],
                      day: str, peak_equity: float) -> float:
    equity = state.cash + sum(
        pos.shares * float(frames[code].iloc[index_map[code][day]]["close"])
        for code, pos in state.positions.items()
        if day in index_map.get(code, {})
    )
    if equity > peak_equity:
        return 0.0
    return (1.0 - equity / peak_equity) * 100.0 if peak_equity > 0 else 0.0


def _trade_record(position: Position, exit_date: str, exit_price: float,
                  reason: str, mode: str, held: int) -> Dict[str, Any]:
    gross = (exit_price - position.entry_price) * position.shares
    # R 必须锚定「入场时承担的初始风险」。追踪止损上移后 stop_price 可能高于
    # 入场价，若用当前 stop 当分母会除以近零值得到天文数字。
    initial_risk_per_share = max(position.entry_price * position.initial_stop_pct / 100.0, 1e-9)
    r_multiple = (exit_price - position.entry_price) / initial_risk_per_share
    return {
        "code": position.code,
        "entry_date": position.entry_date,
        "exit_date": exit_date,
        "entry_price": round(position.entry_price, 4),
        "exit_price": round(exit_price, 4),
        "shares": position.shares,
        "gross_pnl": round(gross, 2),
        "pnl_pct": round((exit_price / position.entry_price - 1.0) * 100.0, 3),
        "r_multiple": round(r_multiple, 3),
        "holding_days": held,
        "exit_reason": reason,
        "exit_mode": mode,
    }


def summarize(
    *,
    equity_curve: List[Dict[str, Any]],
    trades: List[Dict[str, Any]],
    decisions: List[Dict[str, Any]],
    rejected: Dict[str, int],
    cfg: RiskConfig,
    codes: List[str],
) -> Dict[str, Any]:
    """由逐日权益/成交生成周度与风险指标，不隐藏未达标事实。"""
    if not equity_curve:
        raise ValueError("没有权益曲线，无法汇总")

    equities = np.asarray([point["equity"] for point in equity_curve], dtype=float)
    start_equity = float(equities[0])
    final_equity = float(equities[-1])
    total_return = (final_equity / start_equity - 1.0) * 100.0 if start_equity > 0 else 0.0
    running_peak = np.maximum.accumulate(equities)
    drawdowns = (1.0 - equities / np.where(running_peak > 0, running_peak, np.nan)) * 100.0
    max_drawdown = float(np.nanmax(drawdowns)) if np.isfinite(drawdowns).any() else 0.0

    daily_returns = np.diff(equities) / np.where(equities[:-1] > 0, equities[:-1], np.nan)
    daily_returns = daily_returns[np.isfinite(daily_returns)]
    volatility = float(np.std(daily_returns, ddof=1)) if daily_returns.size > 1 else 0.0
    sharpe = (float(np.mean(daily_returns)) / volatility * math.sqrt(252.0)) if volatility > 0 else 0.0

    weekly: Dict[str, Dict[str, Any]] = {}
    for point in equity_curve:
        week = _week_key(point["date"])
        if week not in weekly:
            weekly[week] = {"week": week, "start_date": point["date"],
                            "start_equity": point["equity"], "trades": 0}
        entry = weekly[week]
        entry["end_date"] = point["date"]
        entry["end_equity"] = point["equity"]
    weekly_list: List[Dict[str, Any]] = []
    for entry in weekly.values():
        start = float(entry["start_equity"])
        end = float(entry["end_equity"])
        value = round((end / start - 1.0) * 100.0, 4) if start > 0 else 0.0
        weekly_list.append({**entry, "return_pct": value})
    week_returns = [item["return_pct"] for item in weekly_list]

    longest_streak = 0
    streak = 0
    for value in week_returns:
        streak = streak + 1 if value < 0 else 0
        longest_streak = max(longest_streak, streak)

    wins = [trade for trade in trades if float(trade["gross_pnl"]) > 0]
    losses = [trade for trade in trades if float(trade["gross_pnl"]) <= 0]
    gross_profit = sum(float(trade["gross_pnl"]) for trade in wins)
    gross_loss = abs(sum(float(trade["gross_pnl"]) for trade in losses))
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else (math.inf if gross_profit > 0 else 0.0)

    days = max(1, (date.fromisoformat(equity_curve[-1]["date"][:10])
                   - date.fromisoformat(equity_curve[0]["date"][:10])).days)
    cagr = ((final_equity / start_equity) ** (365.25 / days) - 1.0) * 100.0 if start_equity > 0 else 0.0

    target = float(cfg.benchmark_weekly_target)
    target_weeks = [item for item in weekly_list if item["return_pct"] >= target]
    consecutive_target_max = 0
    current_target_streak = 0
    for item in weekly_list:
        current_target_streak = (current_target_streak + 1
                                 if item["return_pct"] >= target else 0)
        consecutive_target_max = max(consecutive_target_max, current_target_streak)

    exposure = (sum(1 for point in equity_curve if point["positions"] > 0)
                / len(equity_curve) * 100.0)
    return {
        "available": True,
        "codes": codes,
        "period": {"start": equity_curve[0]["date"], "end": equity_curve[-1]["date"],
                   "trading_days": len(equity_curve)},
        "capital": {"start": round(start_equity, 2), "end": round(final_equity, 2),
                    "total_return_pct": round(total_return, 3), "cagr_pct": round(cagr, 3)},
        "risk": {
            "max_drawdown_pct": round(max_drawdown, 3),
            "max_drawdown_limit_pct": cfg.max_drawdown_limit,
            "sharpe_ratio": round(sharpe, 3),
            "annualized_volatility_pct": round(volatility * math.sqrt(252.0) * 100.0, 3),
            "exposure_pct": round(exposure, 2),
        },
        "weekly": {
            "count": len(weekly_list),
            "win_rate_pct": round(sum(1 for value in week_returns if value > 0)
                                  / len(week_returns) * 100.0, 2) if week_returns else 0.0,
            "best_pct": max(week_returns) if week_returns else 0.0,
            "worst_pct": min(week_returns) if week_returns else 0.0,
            "longest_losing_streak": longest_streak,
            "target_pct": target,
            "weeks_meeting_target": len(target_weeks),
            "consecutive_target_weeks_max": consecutive_target_max,
            "target_met_every_week": bool(week_returns) and len(target_weeks) == len(week_returns),
        },
        "trading": {
            "trade_count": len(trades),
            "win_rate_pct": round(len(wins) / len(trades) * 100.0, 2) if trades else 0.0,
            "profit_factor": round(profit_factor, 3) if math.isfinite(profit_factor) else "inf",
            "avg_r_multiple": round(float(np.mean([t["r_multiple"] for t in trades])), 3) if trades else 0.0,
            "avg_holding_days": round(float(np.mean([t["holding_days"] for t in trades])), 2) if trades else 0.0,
            "orders_generated": len(decisions),
        },
        "signal_latency_days": 1,
        "rejections": dict(sorted(rejected.items(), key=lambda item: -item[1])),
        "weekly_returns": weekly_list,
        "target_evaluation": {
            "weekly_target_pct": target,
            "max_drawdown_limit_pct": cfg.max_drawdown_limit,
            "drawdown_within_limit": max_drawdown <= cfg.max_drawdown_limit,
            "weekly_target_met": bool(week_returns) and len(target_weeks) == len(week_returns),
            "honest_note": cfg.weekly_target_note,
            "interpretation": (
                "周度目标与最大回撤若未同时达标，属于策略能力边界，不得通过调参、"
                "剔除亏损周或引入未来函数来伪造达标。"
            ),
        },
    }
