# -*- coding: utf-8 -*-
"""信号门禁与组合风控：把「看多信号」变成「可执行的、风险有界的委托」。

三条硬原则
----------
1. 信号不是委托。任何看多信号都必须通过个股基准门禁（不追高、不追过热、
   不接异常跳空）与组合层风控（仓位、并发、回撤熔断、冷却期）。
2. 仓位由风险反推：先定「这笔亏得起多少钱」，再定股数；不是先定股数再补止损。
3. A 股 T+1：买入当天不可卖出；所有「非价格触发」的离场一律顺延到次开盘。

本模块只做纯计算，不读文件、不联网、不下单。
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Mapping, Optional

import numpy as np
import pandas as pd

from src.quant_lab.symbol_baselines import SymbolBaseline, SymbolThresholds
from src.utils.indicators import atr, rolling_mean

BUY_ACTIONS = frozenset({"buy", "strong_buy"})
SELL_ACTIONS = frozenset({"sell", "strong_sell", "reduce"})


@dataclass(frozen=True)
class RiskConfig:
    """组合层风险预算（全系统统一，不随个股变化；个股参数由基准推导）。"""

    initial_cash: float = 1_000_000.0
    risk_per_trade: float = 0.005        # 单笔目标风险 = 权益的 0.5%
    max_trade_risk_frac: float = 0.01    # 整手取整容忍上限：单笔风险硬顶 1%
    max_position_frac: float = 0.25      # 单股最大占总权益
    max_cash_usage: float = 0.95
    max_positions: int = 3
    daily_loss_limit: float = 0.02       # 当日权益回撤达 2% 停止开新仓
    weekly_loss_limit: float = 0.06      # 本周权益回撤达 6% 停止开新仓
    max_consecutive_losses: int = 3
    loss_cooldown_days: int = 10         # 连败熔断后冷静期（交易日），到期恢复小仓位
    max_drawdown_limit: float = 10.0     # 权益自峰值回撤达 10% 全面降风险
    commission_rate: float = 0.0003      # 佣金（双边）
    stamp_duty_rate: float = 0.0005      # 印花税（卖出）
    slippage_bps: float = 5.0            # 单边滑点（万分之五）
    lot_size: int = 100
    benchmark_weekly_target: float = 10.0
    weekly_target_note: str = "周 10% 为观测目标而非承诺；真实回测结果如实披露"


@dataclass
class Position:
    code: str
    shares: int
    entry_price: float
    entry_date: str
    stop_price: float
    target_price: float
    risk_amount: float
    initial_stop_pct: float
    highest_price: float = 0.0
    days_held: int = 0

    def __post_init__(self) -> None:
        if self.highest_price <= 0:
            self.highest_price = float(self.entry_price)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class PortfolioSnapshot:
    """开仓决策所需的组合状态（由回测引擎在收盘后构造）。"""

    date: str
    equity: float
    cash: float
    peak_equity: float
    day_start_equity: float
    week_start_equity: float
    positions: Mapping[str, Position]
    cooldown_until: Mapping[str, str]
    consecutive_losses: int = 0

    def drawdown_pct(self) -> float:
        if self.peak_equity <= 0:
            return 0.0
        return max(0.0, (1.0 - self.equity / self.peak_equity) * 100.0)


@dataclass
class EntryDecision:
    approved: bool
    reasons: List[str]
    score: float = 0.0
    stop_price: float = 0.0
    target_price: float = 0.0
    stop_pct: float = 0.0
    shares: int = 0
    estimated_cost: float = 0.0
    risk_amount: float = 0.0

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class ExitDecision:
    exit_now: bool
    price: float = 0.0
    exit_at_next_open: bool = False
    reasons: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _cycle_breakers(portfolio: PortfolioSnapshot, cfg: RiskConfig) -> List[str]:
    """组合层一票否决：任一熔断器触发就不开新仓。"""
    reasons: List[str] = []
    if len(portfolio.positions) >= cfg.max_positions:
        reasons.append(f"并发持仓已达上限 {cfg.max_positions}")
    if portfolio.day_start_equity > 0:
        day_dd = (1.0 - portfolio.equity / portfolio.day_start_equity) * 100.0
        if day_dd >= cfg.daily_loss_limit * 100.0:
            reasons.append(f"当日回撤 {day_dd:.2f}% 触及熔断")
    if portfolio.week_start_equity > 0:
        week_dd = (1.0 - portfolio.equity / portfolio.week_start_equity) * 100.0
        if week_dd >= cfg.weekly_loss_limit * 100.0:
            reasons.append(f"本周回撤 {week_dd:.2f}% 触及熔断")
    if portfolio.consecutive_losses >= cfg.max_consecutive_losses:
        reasons.append(f"连续 {portfolio.consecutive_losses} 笔止损，进入冷静期")
    if portfolio.drawdown_pct() >= cfg.max_drawdown_limit:
        reasons.append("权益回撤触及全局上限，仅允许减仓")
    return reasons


def evaluate_entry(
    *,
    frame: pd.DataFrame,
    end_index: int,
    baseline: SymbolBaseline,
    thresholds: SymbolThresholds,
    signal: Mapping[str, Any],
    strength: Mapping[str, Any],
    portfolio: PortfolioSnapshot,
    cfg: RiskConfig = RiskConfig(),
) -> EntryDecision:
    """收盘后评估下一开盘的买入申请。

    ``end_index`` 是产生信号的最后一根 K 线；本函数不得访问其后续数据。
    """
    reasons: List[str] = []
    if not baseline.available:
        reasons.append("个股基准不可用")
    if end_index < 59 or end_index >= len(frame):
        reasons.append("历史窗口不足 60 根")
    if reasons:
        return EntryDecision(False, reasons)

    window = frame.iloc[: end_index + 1]
    bar = window.iloc[-1]
    prev = window.iloc[-2]
    close = float(bar["close"])
    open_ = float(bar["open"])
    high = float(bar["high"])
    low = float(bar["low"])
    if not all(np.isfinite(v) and v > 0 for v in (close, open_, high, low)):
        return EntryDecision(False, ["当日 OHLC 不可用"])
    prev_close = float(prev["close"])
    if not np.isfinite(prev_close) or prev_close <= 0:
        return EntryDecision(False, ["前收不可用"])

    reasons.extend(_cycle_breakers(portfolio, cfg))
    code = baseline.code
    if portfolio.date <= portfolio.cooldown_until.get(code, ""):
        reasons.append("标的处于止损冷却期")

    action = str(signal.get("action") or "").lower()
    if action not in BUY_ACTIONS:
        reasons.append(f"信号档位不支持开仓（{action or '无'}）")

    score = float(strength.get("score") or 0.0)
    if not np.isfinite(score) or score < thresholds.min_strength_score:
        reasons.append(f"强度 {score:.1f} 低于该股门槛 {thresholds.min_strength_score:.1f}")

    dims = strength.get("dimensions") or {}
    trend_score = float(dims.get("trend", 50.0) or 50.0)
    if trend_score < 58.0:
        reasons.append(f"趋势结构分 {trend_score:.1f} 不足（要求 >=58）")

    atr_pct = float(baseline.atr_pct)
    if atr_pct < thresholds.atr_pct_floor:
        reasons.append(f"波动过低 ATR% {atr_pct:.2f} < {thresholds.atr_pct_floor:.2f}")
    if atr_pct > thresholds.atr_pct_ceiling:
        reasons.append(f"波动过热 ATR% {atr_pct:.2f} > {thresholds.atr_pct_ceiling:.2f}")

    with np.errstate(divide="ignore", invalid="ignore"):
        close_position = float((close - low) / (high - low)) if high > low else 0.5
        gap_pct = abs(open_ / prev_close - 1.0) * 100.0
        ret5_pct = abs(close / float(window.iloc[-6]["close"]) - 1.0) * 100.0 if len(window) >= 6 else 0.0

    if close_position > thresholds.max_close_position:
        reasons.append(f"收盘位于当日振幅 {close_position:.0%}，追高风险")
    if gap_pct > thresholds.max_gap_pct:
        reasons.append(f"跳空 {gap_pct:.2f}% 超过该股上限 {thresholds.max_gap_pct:.2f}%")
    if ret5_pct > thresholds.max_ret5_pct:
        reasons.append(f"5 日涨幅 {ret5_pct:.2f}% 超过该股上限 {thresholds.max_ret5_pct:.2f}%")

    closes = pd.to_numeric(window["close"], errors="coerce").to_numpy(dtype=float)
    ma20 = float(rolling_mean(closes, 20)[-1]) if np.isfinite(rolling_mean(closes, 20)[-1]) else close
    atr_series = atr(pd.Series(window["high"]), pd.Series(window["low"]), pd.Series(closes), 14)
    atr_abs = float(np.asarray(atr_series, dtype=float)[-1])
    if np.isfinite(atr_abs) and atr_abs > 0 and close > ma20:
        extension = (close - ma20) / atr_abs
        if extension > thresholds.max_extension_atr:
            reasons.append(f"偏离 MA20 达 {extension:.2f}×ATR，不追高")

    up_streak = 0
    for i in range(max(1, len(closes) - 6), len(closes)):
        if np.isfinite(closes[i]) and np.isfinite(closes[i - 1]) and closes[i] > closes[i - 1]:
            up_streak += 1
        else:
            up_streak = 0
    if up_streak >= 4:
        reasons.append(f"连阳 {up_streak} 日，短线过热")

    volume = pd.to_numeric(window.get("volume", 0.0), errors="coerce").to_numpy(dtype=float)
    if volume.size >= 20 and np.nanmax(volume) > 0:
        vol_ma20 = float(np.nanmean(volume[-20:]))
        if vol_ma20 > 0 and float(volume[-1]) < 0.5 * vol_ma20:
            reasons.append("成交量不足 20 日均量一半，流动性风险")

    # 回撤越深，单笔风险预算越小；这是「本金安全优先」的直接体现。
    dd = portfolio.drawdown_pct()
    risk_factor = _clamp(1.0 - dd / max(cfg.max_drawdown_limit, 1e-6), 0.25, 1.0)
    risk_amount = portfolio.equity * cfg.risk_per_trade * risk_factor
    stop_pct = thresholds.stop_pct / 100.0
    raw_shares = risk_amount / (close * stop_pct) if close > 0 and stop_pct > 0 else 0.0
    lot = max(1, int(cfg.lot_size))
    shares = int(math.floor(raw_shares / lot) * lot)
    # 高价股按 0.5% 风险预算算不足一手时，允许取整到一手，但风险硬顶 1%，
    # 且必须同时满足单股仓位与可用资金上限；这是整手市场的必要兼容，不是放宽风控。
    if shares == 0 and close > 0 and stop_pct > 0:
        hard_cap_shares = (portfolio.equity * cfg.max_trade_risk_frac) / (close * stop_pct)
        if hard_cap_shares >= 1.0:
            shares = lot
    max_by_position = (portfolio.equity * cfg.max_position_frac) / close if close > 0 else 0.0
    max_by_cash = (portfolio.cash * cfg.max_cash_usage) / close if close > 0 else 0.0
    shares = min(shares, int(max_by_position // lot) * lot, int(max_by_cash // lot) * lot)
    if shares <= 0:
        reasons.append("风险预算或可用资金不足一手")

    base_cost = shares * close * (1.0 + cfg.commission_rate + cfg.slippage_bps / 10000.0)
    decision = EntryDecision(
        approved=not reasons,
        reasons=reasons,
        score=float(score),
        stop_price=round(close * (1.0 - thresholds.stop_pct / 100.0), 4),
        target_price=round(close * (1.0 + thresholds.take_profit_pct / 100.0), 4),
        stop_pct=thresholds.stop_pct,
        shares=shares,
        estimated_cost=round(base_cost, 2),
        risk_amount=round(min(portfolio.equity * cfg.max_trade_risk_frac,
                              shares * close * stop_pct), 2),
    )
    return decision


def evaluate_exit(
    *,
    position: Position,
    bar: Mapping[str, float],
    baseline: SymbolBaseline,
    thresholds: SymbolThresholds,
    cfg: RiskConfig = RiskConfig(),
    force_flatten: bool = False,
    exit_mode: str = "trend_extend",
    trend_reference: Optional[float] = None,
    trail_atr_mult: float = 1.5,
) -> ExitDecision:
    """日内价格触发立即可成交；时间/趋势/波动触发顺延到次开盘。

    ``exit_mode='hard'`` 保留打磨前的硬性时间止损；默认 ``'trend_extend'`` 在
    趋势未破且仍有浮盈时延长持有，并用 ATR 追踪止损锁定利润。
    """
    reasons: List[str] = []
    high = float(bar.get("high", 0.0))
    low = float(bar.get("low", 0.0))
    close = float(bar.get("close", 0.0))
    if not all(np.isfinite(v) and v > 0 for v in (high, low, close)):
        return ExitDecision(False, reasons=["行情不可用"])

    if position.days_held <= 0:
        return ExitDecision(False, reasons=["T+1：买入当日不可卖出"])

    if low <= position.stop_price:
        # 同日同时触及止盈止损时保守假设先打止损，避免高估收益。
        return ExitDecision(True, price=position.stop_price, reasons=["触发止损"])
    if high >= position.target_price:
        return ExitDecision(True, price=position.target_price, reasons=["触发止盈"])

    entry = position.entry_price
    risk_per_share = max(entry - position.stop_price, 1e-9)
    if position.highest_price >= entry + risk_per_share * thresholds.breakeven_after_r:
        position.stop_price = max(position.stop_price, round(entry, 4))
    if position.highest_price >= entry + risk_per_share * 1.5:
        position.stop_price = max(position.stop_price, round(entry + 0.5 * risk_per_share, 4))

    # 趋势参考通常是 MA10；仅在数值有效时参与判断，缺失时退化为原时间止损。
    trend_broken = (trend_reference is not None and np.isfinite(trend_reference)
                    and trend_reference > 0 and close < float(trend_reference))
    trailing_applied = False
    if exit_mode == "trend_extend" and position.highest_price >= entry + risk_per_share:
        # 追踪止损只在收盘后上移，次日才生效，避免用当日低点倒推当日止损价。
        atr_abs = (float(baseline.atr_pct) / 100.0) * close if np.isfinite(baseline.atr_pct) else 0.0
        if atr_abs > 0:
            trail_stop = position.highest_price - trail_atr_mult * atr_abs
            if trail_stop > position.stop_price:
                position.stop_price = round(trail_stop, 4)
                trailing_applied = True

    if force_flatten:
        reasons.append("组合层熔断，强制离场")
    if trend_broken:
        reasons.append(f"收盘 {close:.2f} 跌破趋势线 {float(trend_reference):.2f}")
    if exit_mode == "hard":
        if position.days_held >= thresholds.max_hold_days:
            reasons.append(f"持有 {position.days_held} 日超过该股上限 {thresholds.max_hold_days} 日")
    else:
        # 趋势未破且仍有浮盈时允许延长到 2 倍上限；浮亏则按原上限离场。
        extended_limit = thresholds.max_hold_days * 2
        if position.days_held >= extended_limit:
            reasons.append(f"持有 {position.days_held} 日超过延长上限 {extended_limit} 日")
        elif (position.days_held >= thresholds.max_hold_days
              and close <= position.entry_price and not trailing_applied):
            reasons.append(f"持有 {position.days_held} 日且未脱离成本，时间止损")
    if np.isfinite(baseline.atr_pct) and baseline.atr_pct > thresholds.atr_pct_ceiling * 1.2:
        reasons.append("波动突破该股历史上界")
    return ExitDecision(False, exit_at_next_open=bool(reasons), reasons=reasons)
