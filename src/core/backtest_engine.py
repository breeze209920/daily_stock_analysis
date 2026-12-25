# -*- coding: utf-8 -*-
"""Backtesting evaluation engine (pure logic).

This module is intentionally DB-agnostic: it operates on plain values or
objects that look like daily OHLC bars.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date
from typing import Any, Dict, Iterable, List, Optional, Protocol, Sequence

from src.core.price_limit import limit_prices
from src.core.trading_costs import (
    COMMISSION_RATE,
    DEFAULT_INITIAL_CASH,
    DEFAULT_SLIPPAGE,
    MIN_COMMISSION,
    ROUND_TRIP_FEE_RATE,
    STAMP_DUTY_RATE,
)

OVERALL_SENTINEL_CODE = "__overall__"


class DailyBarLike(Protocol):
    """Protocol for objects representing a daily OHLC bar."""

    date: date
    open: Optional[float]
    high: Optional[float]
    low: Optional[float]
    close: Optional[float]
    volume: Optional[float]
    amount: Optional[float]

class QuantEvaluator(Protocol):
    """Base protocol for quantitative evaluation and factor parsing."""
    def parse_factor_expression(self, expression: str) -> Any:
        ...
    def evaluate(self, factor_data: Dict[str, Any]) -> float:
        ...

class BacktestResultLike(Protocol):
    """Protocol for objects that behave like a stored BacktestResult."""

    eval_status: str
    position_recommendation: Optional[str]
    outcome: Optional[str]
    direction_correct: Optional[bool]
    stock_return_pct: Optional[float]
    simulated_return_pct: Optional[float]
    hit_stop_loss: Optional[bool]
    hit_take_profit: Optional[bool]
    first_hit: Optional[str]
    first_hit_trading_days: Optional[int]
    operation_advice: Optional[str]


@dataclass(frozen=True)
class TransactionCostModel:
    # 费率真源：src/core/trading_costs.py
    commission_rate: float = COMMISSION_RATE  # 0.03% per trade
    stamp_duty: float = STAMP_DUTY_RATE       # 0.1% on sell
    min_commission: float = MIN_COMMISSION    # minimum 5 RMB
    capital_assumed: float = DEFAULT_INITIAL_CASH  # assumed capital per trade to calculate min commission impact

@dataclass(frozen=True)
class SlippageModel:
    slippage_pct: float = DEFAULT_SLIPPAGE   # 0.1% default slippage

@dataclass(frozen=True)
class EvaluationConfig:
    eval_window_days: int
    neutral_band_pct: float = 2.0
    engine_version: str = "v1"
    transaction_cost: TransactionCostModel = TransactionCostModel()
    slippage: SlippageModel = SlippageModel()
    trailing_stop_pct: Optional[float] = None  # NEW: 追踪止损，例如 0.08 表示最高点回撤 8% 止损
    atr_stop_multiplier: Optional[float] = None # NEW: 留作 ATR 止损扩展


class BacktestEngine:
    """Long-only daily-bar backtesting engine."""

    # Operation advice keywords (Chinese + English)
    _BULLISH_KEYWORDS = (
        "买入",
        "加仓",
        "强烈买入",
        "增持",
        "建仓",
        "strong buy",
        "buy",
        "add",
    )
    _BEARISH_KEYWORDS = (
        "卖出",
        "减仓",
        "强烈卖出",
        "清仓",
        "strong sell",
        "sell",
        "reduce",
    )
    _HOLD_KEYWORDS = (
        "持有",
        "震荡观望",
        "洗盘观察",
        "持有观察",
        "hold",
        "range-bound watch",
        "shakeout watch",
        "hold and watch",
    )
    _WAIT_KEYWORDS = (
        "观望",
        "等待",
        "wait",
    )

    # Negation prefixes (trailing spaces stripped for suffix-matching against prefix text).
    # English patterns include trailing space in their canonical form; rstrip is
    # applied during matching so "do not" matches prefix "do not " or "do not".
    _NEGATION_PATTERNS = (
        "not", "don't", "do not", "no", "never", "avoid",  # English
        "不要", "不", "别", "勿", "没有",  # Chinese
    )

    _NEGATION_CONNECTOR_WORDS = (
        "建议",
        "应",
        "应当",
        "宜",
        "先",
        "再",
        "暂",
        "不必",
        "必须",
        "无需",
    )

    @classmethod
    def infer_direction_expected(cls, operation_advice: Optional[str]) -> str:
        """Infer expected direction: up/down/not_down/flat."""
        text = cls._normalize_text(operation_advice)
        if cls._matches_intent(text, cls._BEARISH_KEYWORDS):
            return "down"
        if cls._first_intent_position(text, cls._WAIT_KEYWORDS) is not None:
            wait_pos = cls._first_intent_position(text, cls._WAIT_KEYWORDS)
            bullish_pos = cls._first_intent_position(text, cls._BULLISH_KEYWORDS)
            hold_pos = cls._first_intent_position(text, cls._HOLD_KEYWORDS)
            if (bullish_pos is None or wait_pos < bullish_pos) and (
                hold_pos is None or wait_pos < hold_pos
            ):
                return "flat"
        if cls._matches_intent(text, cls._BULLISH_KEYWORDS):
            return "up"
        if cls._matches_intent(text, cls._HOLD_KEYWORDS):
            return "not_down"
        if cls._matches_intent(text, cls._WAIT_KEYWORDS):
            return "flat"
        return "flat"

    @classmethod
    def infer_position_recommendation(cls, operation_advice: Optional[str]) -> str:
        """Infer recommended position: long/cash (long-only system).

        Priority: bearish/wait -> cash, bullish/hold -> long, unrecognized -> cash.
        """
        text = cls._normalize_text(operation_advice)
        if cls._matches_intent(text, cls._BEARISH_KEYWORDS):
            return "cash"
        wait_pos = cls._first_intent_position(text, cls._WAIT_KEYWORDS)
        if wait_pos is not None:
            bullish_pos = cls._first_intent_position(text, cls._BULLISH_KEYWORDS)
            hold_pos = cls._first_intent_position(text, cls._HOLD_KEYWORDS)
            if (bullish_pos is None or wait_pos < bullish_pos) and (
                hold_pos is None or wait_pos < hold_pos
            ):
                return "cash"
        if cls._matches_intent(text, cls._BULLISH_KEYWORDS) or cls._matches_intent(text, cls._HOLD_KEYWORDS):
            return "long"
        if cls._matches_intent(text, cls._WAIT_KEYWORDS):
            return "cash"
        return "cash"

    @classmethod
    def evaluate_single(
        cls,
        *,
        operation_advice: Optional[str],
        analysis_date: date,
        start_price: float,
        forward_bars: Sequence[DailyBarLike],
        stop_loss: Optional[float],
        take_profit: Optional[float],
        config: EvaluationConfig,
        stock_code: Optional[str] = None,
        stock_name: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Evaluate one historical analysis against forward daily bars.

        Notes:
        - Daily bars cannot determine intraday ordering. If stop-loss and
          take-profit are both touched in the same bar, we record
          first_hit="ambiguous" and assume stop-loss first for simulated exit.
        """

        if start_price is None or start_price <= 0:
            return {
                "analysis_date": analysis_date,
                "operation_advice": operation_advice,
                "position_recommendation": cls.infer_position_recommendation(operation_advice),
                "direction_expected": cls.infer_direction_expected(operation_advice),
                "eval_status": "error",
            }

        eval_days = int(config.eval_window_days)
        if eval_days <= 0:
            raise ValueError("eval_window_days must be positive")

        if len(forward_bars) < eval_days:
            return {
                "analysis_date": analysis_date,
                "operation_advice": operation_advice,
                "position_recommendation": cls.infer_position_recommendation(operation_advice),
                "direction_expected": cls.infer_direction_expected(operation_advice),
                "eval_status": "insufficient_data",
                "eval_window_days": eval_days,
            }

        window_bars = list(forward_bars[:eval_days])
        end_close = window_bars[-1].close
        highs = [b.high for b in window_bars if b.high is not None]
        lows = [b.low for b in window_bars if b.low is not None]
        max_high = max(highs) if highs else None
        min_low = min(lows) if lows else None

        stock_return_pct: Optional[float]
        if end_close is None:
            stock_return_pct = None
        else:
            stock_return_pct = (end_close - start_price) / start_price * 100

        direction_expected = cls.infer_direction_expected(operation_advice)
        position = cls.infer_position_recommendation(operation_advice)

        outcome, direction_correct = cls._classify_outcome(
            stock_return_pct=stock_return_pct,
            direction_expected=direction_expected,
            neutral_band_pct=config.neutral_band_pct,
        )

        (
            hit_stop_loss,
            hit_take_profit,
            first_hit,
            first_hit_date,
            first_hit_days,
            simulated_exit_price,
            simulated_exit_reason,
        ) = cls._evaluate_targets(
            position=position,
            stop_loss=stop_loss,
            take_profit=take_profit,
            window_bars=window_bars,
            end_close=end_close,
            trailing_stop_pct=config.trailing_stop_pct,
            start_price=start_price
        )

        # T+1 入场逻辑与涨停板过滤
        simulated_entry_price = None
        if position == "long" and window_bars:
            first_bar = window_bars[0]
            # 优先使用 T+1 的开盘价，如果没有则降级使用 start_price (T日收盘价)
            simulated_entry_price = first_bar.open if getattr(first_bar, "open", None) is not None else start_price

            # 涨停板限制：按该股板块真实涨跌幅上限判定，T+1 入场日若仍在上市初期无涨跌幅
            # 窗口内则不做限制。此前固定用「昨收 × 1.098」，对创业板/科创板（±20%）与
            # 北交所（±30%）会把远未涨停的开盘误判成「一字涨停买不进」——当日池内 43.2%
            # 的标的涨跌幅上限 > 10%，且创业板新股第 6 个交易日转 ±20% 后行为与窗口内完全相同。
            entry_day = getattr(first_bar, "date", None) or analysis_date
            up_limit, _down_limit = limit_prices(
                stock_code or "",
                start_price,
                as_of=entry_day,
                name=stock_name,
            )
            if up_limit is not None and simulated_entry_price >= up_limit - 1e-6:
                simulated_entry_price = None
        simulated_return_pct: Optional[float]
        if position != "long":
            simulated_return_pct = 0.0
        elif simulated_exit_price is None or simulated_entry_price is None:
            simulated_return_pct = None
        else:
            # Apply dynamic slippage
            entry_price_with_slippage = simulated_entry_price * (1 + config.slippage.slippage_pct)
            exit_price_with_slippage = simulated_exit_price * (1 - config.slippage.slippage_pct)

            # Apply tiered commission and stamp duty
            capital = config.transaction_cost.capital_assumed
            buy_shares = capital / entry_price_with_slippage

            buy_commission = max(config.transaction_cost.min_commission, capital * config.transaction_cost.commission_rate)
            gross_exit_capital = buy_shares * exit_price_with_slippage
            sell_commission = max(config.transaction_cost.min_commission, gross_exit_capital * config.transaction_cost.commission_rate)
            sell_stamp_duty = gross_exit_capital * config.transaction_cost.stamp_duty

            net_exit_capital = gross_exit_capital - sell_commission - sell_stamp_duty - buy_commission
            simulated_return_pct = ((net_exit_capital - capital) / capital) * 100

        return {
            "analysis_date": analysis_date,
            "eval_window_days": eval_days,
            "engine_version": config.engine_version,
            "eval_status": "completed",
            "operation_advice": operation_advice,
            "position_recommendation": position,
            "start_price": start_price,
            "end_close": end_close,
            "max_high": max_high,
            "min_low": min_low,
            "stock_return_pct": stock_return_pct,
            "direction_expected": direction_expected,
            "direction_correct": direction_correct,
            "outcome": outcome,
            "stop_loss": stop_loss,
            "take_profit": take_profit,
            "hit_stop_loss": hit_stop_loss,
            "hit_take_profit": hit_take_profit,
            "first_hit": first_hit,
            "first_hit_date": first_hit_date,
            "first_hit_trading_days": first_hit_days,
            "simulated_entry_price": simulated_entry_price,
            "simulated_exit_price": simulated_exit_price,
            "simulated_exit_reason": simulated_exit_reason,
            "simulated_return_pct": simulated_return_pct,
        }

    @classmethod
    def evaluate_decision_signal(
        cls,
        *,
        direction_expected: str,
        anchor_date: date,
        start_price: float,
        forward_bars: Sequence[DailyBarLike],
        config: EvaluationConfig,
    ) -> Dict[str, Any]:
        """Evaluate a structured DecisionSignal action without text inference."""

        start_price_value = cls._finite_optional_float(start_price)
        if start_price_value is None or start_price_value <= 0:
            return {
                "anchor_date": anchor_date,
                "direction_expected": direction_expected,
                "eval_status": "unable",
                "unable_reason": "invalid_anchor_price",
            }

        eval_days = int(config.eval_window_days)
        if eval_days <= 0:
            raise ValueError("eval_window_days must be positive")

        if len(forward_bars) < eval_days:
            return {
                "anchor_date": anchor_date,
                "eval_window_days": eval_days,
                "engine_version": config.engine_version,
                "direction_expected": direction_expected,
                "eval_status": "unable",
                "unable_reason": "insufficient_forward_bars",
            }

        window_bars = list(forward_bars[:eval_days])
        raw_end_close = window_bars[-1].close
        end_close = cls._finite_optional_float(raw_end_close)
        highs: List[float] = []
        lows: List[float] = []
        for bar in window_bars:
            high = cls._finite_optional_float(bar.high)
            low = cls._finite_optional_float(bar.low)
            if high is not None:
                highs.append(high)
            if low is not None:
                lows.append(low)
        max_high = max(highs) if highs else None
        min_low = min(lows) if lows else None

        stock_return_pct: Optional[float]
        if end_close is None:
            stock_return_pct = None
        else:
            stock_return_pct = (end_close - start_price_value) / start_price_value * 100

        outcome, direction_correct = cls._classify_signal_outcome(
            stock_return_pct=stock_return_pct,
            direction_expected=direction_expected,
            neutral_band_pct=config.neutral_band_pct,
        )

        if stock_return_pct is None:
            return {
                "anchor_date": anchor_date,
                "eval_window_days": eval_days,
                "engine_version": config.engine_version,
                "direction_expected": direction_expected,
                "eval_status": "unable",
                "unable_reason": "missing_end_close" if raw_end_close is None else "invalid_end_close",
                "start_price": start_price_value,
                "end_close": end_close,
                "max_high": max_high,
                "min_low": min_low,
            }

        return {
            "anchor_date": anchor_date,
            "eval_window_days": eval_days,
            "engine_version": config.engine_version,
            "eval_status": "completed",
            "direction_expected": direction_expected,
            "direction_correct": direction_correct,
            "outcome": outcome,
            "start_price": start_price_value,
            "end_close": end_close,
            "max_high": max_high,
            "min_low": min_low,
            "stock_return_pct": stock_return_pct,
        }

    @classmethod
    def compute_summary(
        cls,
        *,
        results: Iterable[BacktestResultLike],
        scope: str,
        code: Optional[str],
        eval_window_days: int,
        engine_version: str,
    ) -> Dict[str, Any]:
        """Aggregate BacktestResult rows into summary metrics."""
        results_list = list(results)

        total = len(results_list)
        completed = [r for r in results_list if (r.eval_status or "") == "completed"]
        insufficient_count = sum(1 for r in results_list if (r.eval_status or "") == "insufficient_data")

        long_count = sum(1 for r in completed if (r.position_recommendation or "") == "long")
        cash_count = sum(1 for r in completed if (r.position_recommendation or "") == "cash")

        win_count = sum(1 for r in completed if (r.outcome or "") == "win")
        loss_count = sum(1 for r in completed if (r.outcome or "") == "loss")
        neutral_count = sum(1 for r in completed if (r.outcome or "") == "neutral")

        direction_denominator = sum(1 for r in completed if r.direction_correct is not None)
        direction_numerator = sum(1 for r in completed if r.direction_correct is True)
        direction_accuracy_pct = (
            round(direction_numerator / direction_denominator * 100, 2) if direction_denominator else None
        )

        win_loss_denominator = win_count + loss_count
        win_rate_pct = round(win_count / win_loss_denominator * 100, 2) if win_loss_denominator else None
        neutral_rate_pct = round(neutral_count / len(completed) * 100, 2) if completed else None

        avg_stock_return_pct = cls._average([r.stock_return_pct for r in completed])
        avg_simulated_return_pct = cls._average([r.simulated_return_pct for r in completed])

        stop_applicable = [
            r
            for r in completed
            if (r.position_recommendation or "") == "long" and r.hit_stop_loss is not None
        ]
        stop_loss_trigger_rate = (
            round(sum(1 for r in stop_applicable if r.hit_stop_loss is True) / len(stop_applicable) * 100, 2)
            if stop_applicable
            else None
        )

        take_profit_applicable = [
            r
            for r in completed
            if (r.position_recommendation or "") == "long" and r.hit_take_profit is not None
        ]
        take_profit_trigger_rate = (
            round(
                sum(1 for r in take_profit_applicable if r.hit_take_profit is True) / len(take_profit_applicable) * 100,
                2,
            )
            if take_profit_applicable
            else None
        )

        any_target_applicable = [
            r
            for r in completed
            if (r.position_recommendation or "") == "long"
            and (r.hit_stop_loss is not None or r.hit_take_profit is not None)
        ]
        ambiguous_rate = (
            round(
                sum(1 for r in any_target_applicable if (r.first_hit or "") == "ambiguous")
                / len(any_target_applicable)
                * 100,
                2,
            )
            if any_target_applicable
            else None
        )
        avg_days_to_first_hit = cls._average(
            [
                float(r.first_hit_trading_days)
                for r in any_target_applicable
                if r.first_hit_trading_days is not None and (r.first_hit or "") in ("stop_loss", "take_profit", "ambiguous")
            ]
        )

        advice_breakdown = cls._compute_advice_breakdown(completed)
        diagnostics = cls._compute_diagnostics(results_list)

        return {
            "scope": scope,
            "code": code,
            "eval_window_days": int(eval_window_days),
            "engine_version": engine_version,
            "total_evaluations": total,
            "completed_count": len(completed),
            "insufficient_count": insufficient_count,
            "long_count": long_count,
            "cash_count": cash_count,
            "win_count": win_count,
            "loss_count": loss_count,
            "neutral_count": neutral_count,
            "direction_accuracy_pct": direction_accuracy_pct,
            "win_rate_pct": win_rate_pct,
            "neutral_rate_pct": neutral_rate_pct,
            "avg_stock_return_pct": avg_stock_return_pct,
            "avg_simulated_return_pct": avg_simulated_return_pct,
            "stop_loss_trigger_rate": stop_loss_trigger_rate,
            "take_profit_trigger_rate": take_profit_trigger_rate,
            "ambiguous_rate": ambiguous_rate,
            "avg_days_to_first_hit": avg_days_to_first_hit,
            "advice_breakdown": advice_breakdown,
            "diagnostics": diagnostics,
        }

    @staticmethod
    def _normalize_text(value: Optional[str]) -> str:
        return str(value or "").strip().lower()

    @classmethod
    def _matches_intent(cls, text: str, keywords: Sequence[str]) -> bool:
        """Check if text expresses the intent of any keyword, accounting for negation.

        Tier 1: exact match (covers clean labels like "买入", "hold").
        Tier 2: substring match with negation guard.
        Keywords are assumed to be lowercase (matching _normalize_text output).
        """
        return cls._first_intent_position(text, keywords) is not None

    @classmethod
    def _first_intent_position(cls, text: str, keywords: Sequence[str]) -> Optional[int]:
        """Return the earliest match position for intent keywords, or None."""
        if not text:
            return None

        best_pos: Optional[int] = None

        for kw in keywords:
            if not kw:
                continue
            if text == kw:
                return 0

            keyword = kw.lower().strip()
            if not keyword:
                continue

            # Use word-boundary matching for ASCII keywords to avoid
            # false positives such as "watch" matching "wait".
            if bool(re.search(r"[a-z]", keyword)):
                for match in re.finditer(
                    rf"(?<![a-zA-Z0-9_]){re.escape(keyword)}(?![a-zA-Z0-9_])",
                    text,
                ):
                    if not cls._is_negated(text[: match.start()], keyword):
                        pos = match.start()
                        if best_pos is None or pos < best_pos:
                            best_pos = pos
                            break
                    continue

            # For non-ASCII terms (Chinese), use substring matching to keep
            # natural language phrasings like "建议买入" effective.
            if re.search(r"[\u4e00-\u9fff]", keyword):
                start = 0
                while True:
                    match_idx = text.find(keyword, start)
                    if match_idx < 0:
                        break
                    if not cls._is_negated(text[:match_idx], keyword):
                        if best_pos is None or match_idx < best_pos:
                            best_pos = match_idx
                        break
                    start = match_idx + len(keyword)
                continue

        return best_pos

    @classmethod
    def _is_negated(cls, prefix: str, keyword: str) -> bool:
        """Check if the prefix text indicates negation for a candidate intent."""
        stripped = prefix.rstrip()
        target = (keyword or "").lower().strip()
        if not target:
            return False

        if any(stripped.endswith(neg) for neg in cls._NEGATION_PATTERNS):
            return True

        # 限定“否定 + 动作动词”匹配，避免将“条件位否定”误伤核心建议意图。
        lookback = stripped[-12:]
        for neg in cls._NEGATION_PATTERNS:
            if not neg:
                continue
            neg_idx = lookback.rfind(neg)
            if neg_idx < 0:
                continue

            suffix_gap = lookback[neg_idx + len(neg):].strip()
            if not suffix_gap:
                return True
            if any(ch in suffix_gap for ch in "，,。；;:!?！？"):
                continue

            if cls._contains_keyword(suffix_gap, target):
                return True

            # Keep English short-gap behavior where negation words are followed by
            # connector words such as "to" (e.g. "not to sell").
            if not any(ch >= "\u4e00" and ch <= "\u9fff" for ch in suffix_gap):
                if len(suffix_gap) <= 6:
                    return True
                continue

            if cls._is_negation_connector_gap(suffix_gap):
                return True

        return False

    @classmethod
    def _contains_keyword(cls, text: str, keyword: str) -> bool:
        """Check whether *keyword* exists in text with intent-aware boundaries."""
        if not text or not keyword:
            return False
        if bool(re.search(r"[a-z]", keyword)):
            return bool(re.search(rf"(?<![a-zA-Z0-9_]){re.escape(keyword)}(?![a-zA-Z0-9_])", text))
        return keyword in text

    @classmethod
    def _is_negation_connector_gap(cls, gap: str) -> bool:
        """Whether a short Chinese negation gap is still a valid negation bridge."""
        compact = re.sub(r"[\s,，。；;:!?！？]", "", gap).strip()
        if not compact:
            return True
        return compact in cls._NEGATION_CONNECTOR_WORDS

    @classmethod
    def _classify_outcome(
        cls,
        *,
        stock_return_pct: Optional[float],
        direction_expected: str,
        neutral_band_pct: float,
    ) -> tuple[Optional[str], Optional[bool]]:
        if stock_return_pct is None:
            return None, None

        band = abs(float(neutral_band_pct))
        r = float(stock_return_pct)

        if direction_expected == "up":
            if r >= band:
                return "win", True
            if r <= -band:
                return "loss", False
            return "neutral", None

        if direction_expected == "down":
            if r <= -band:
                return "win", True
            if r >= band:
                return "loss", False
            return "neutral", None

        if direction_expected == "not_down":
            if r >= 0:
                return "win", True
            if r <= -band:
                return "loss", False
            return "neutral", None

        # flat
        if abs(r) <= band:
            return "win", True
        return "loss", False

    @classmethod
    def _classify_signal_outcome(
        cls,
        *,
        stock_return_pct: Optional[float],
        direction_expected: str,
        neutral_band_pct: float,
    ) -> tuple[Optional[str], Optional[bool]]:
        if stock_return_pct is None:
            return None, None

        band = abs(float(neutral_band_pct))
        r = float(stock_return_pct)

        if direction_expected == "up":
            if r >= band:
                return "hit", True
            if r <= -band:
                return "miss", False
            return "neutral", None

        if direction_expected == "not_down":
            if r >= 0:
                return "hit", True
            if r <= -band:
                return "miss", False
            return "neutral", None

        if direction_expected == "not_up":
            if r <= band:
                return "hit", True
            return "miss", False

        return None, None

    @staticmethod
    def _finite_optional_float(value: Any) -> Optional[float]:
        if value is None:
            return None
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        return number if math.isfinite(number) else None

    @classmethod
    def _evaluate_targets(
        cls,
        *,
        position: str,
        stop_loss: Optional[float],
        take_profit: Optional[float],
        window_bars: List[DailyBarLike],
        end_close: Optional[float],
        trailing_stop_pct: Optional[float] = None,
        start_price: Optional[float] = None
    ) -> tuple[
        Optional[bool],
        Optional[bool],
        str,
        Optional[date],
        Optional[int],
        Optional[float],
        str,
    ]:
        if position != "long":
            return (
                None,
                None,
                "not_applicable",
                None,
                None,
                None,
                "cash",
            )

        has_any_target = (
            stop_loss is not None
            or take_profit is not None
            or trailing_stop_pct is not None
        )
        if not has_any_target:
            return (
                None,
                None,
                "neither",
                None,
                None,
                end_close,
                "window_end",
            )

        hit_sl: Optional[bool] = None if (stop_loss is None and trailing_stop_pct is None) else False
        hit_tp: Optional[bool] = None if take_profit is None else False
        first_hit = "neither"
        first_hit_date: Optional[date] = None
        first_hit_days: Optional[int] = None
        exit_price: Optional[float] = end_close
        exit_reason = "window_end"

        highest_seen = start_price if start_price is not None else 0.0

        for idx, bar in enumerate(window_bars, start=1):
            low = bar.low
            high = bar.high

            # Daily OHLC does not reveal whether today's high came before its low.
            # Use only the trailing level known before this bar; today's high can
            # tighten the stop for the next bar, never retroactively for this one.
            current_stop_loss = stop_loss
            if trailing_stop_pct is not None and highest_seen > 0:
                ts_level = highest_seen * (1.0 - trailing_stop_pct)
                if current_stop_loss is None or ts_level > current_stop_loss:
                    current_stop_loss = ts_level

            stop_hit = current_stop_loss is not None and low is not None and low <= current_stop_loss
            tp_hit = take_profit is not None and high is not None and high >= take_profit

            if stop_hit:
                hit_sl = True
            if tp_hit:
                hit_tp = True

            if not stop_hit and not tp_hit:
                if high is not None and high > highest_seen:
                    highest_seen = high
                continue

            first_hit_date = bar.date
            first_hit_days = idx

            if stop_hit and tp_hit:
                first_hit = "ambiguous"
                exit_price = current_stop_loss
                exit_reason = "ambiguous_stop_loss"
                break

            if stop_hit:
                first_hit = "stop_loss"
                exit_price = current_stop_loss
                exit_reason = "trailing_stop_loss" if trailing_stop_pct is not None and current_stop_loss != stop_loss else "stop_loss"
                break

            first_hit = "take_profit"
            exit_price = take_profit
            exit_reason = "take_profit"
            break

        return (
            hit_sl,
            hit_tp,
            first_hit,
            first_hit_date,
            first_hit_days,
            exit_price,
            exit_reason,
        )

    @staticmethod
    def _average(values: Iterable[Optional[float]]) -> Optional[float]:
        items = [float(v) for v in values if v is not None]
        if not items:
            return None
        return round(sum(items) / len(items), 4)

    @staticmethod
    def _compute_advice_breakdown(results: List[BacktestResultLike]) -> Dict[str, Any]:
        breakdown: Dict[str, Dict[str, int]] = {}
        for row in results:
            raw_advice = row.operation_advice
            advice = (raw_advice if isinstance(raw_advice, str) else str(raw_advice or "")).strip() or "(unknown)"
            bucket = breakdown.setdefault(advice, {"total": 0, "win": 0, "loss": 0, "neutral": 0})
            bucket["total"] += 1
            outcome = (row.outcome or "").strip()
            if outcome in ("win", "loss", "neutral"):
                bucket[outcome] += 1

        enriched: Dict[str, Any] = {}
        for advice, bucket in breakdown.items():
            win = bucket["win"]
            loss = bucket["loss"]
            denom = win + loss
            win_rate = round(win / denom * 100, 2) if denom else None
            enriched[advice] = {**bucket, "win_rate_pct": win_rate}
        return enriched

    @staticmethod
    def _compute_diagnostics(results: List[BacktestResultLike]) -> Dict[str, Any]:
        status_counts: Dict[str, int] = {}
        first_hit_counts: Dict[str, int] = {}
        for row in results:
            status = (row.eval_status or "").strip() or "(unknown)"
            status_counts[status] = status_counts.get(status, 0) + 1
            first_hit = (row.first_hit or "").strip() or "(none)"
            first_hit_counts[first_hit] = first_hit_counts.get(first_hit, 0) + 1
        return {
            "eval_status": status_counts,
            "first_hit": first_hit_counts,
        }

@dataclass
class Position:
    symbol: str
    entry_price: float
    volume: float
    entry_date: date
    stop_loss: Optional[float] = None
    take_profit: Optional[float] = None


class PortfolioBacktestEngine:
    """Event-driven portfolio backtest engine supporting capital sizing and risk limits."""

    def __init__(
        self,
        initial_capital: float = DEFAULT_INITIAL_CASH,
        commission_rate: float = ROUND_TRIP_FEE_RATE,
    ):
        self.initial_capital = initial_capital
        self.cash = initial_capital
        self.positions: Dict[str, Position] = {}
        self.commission_rate = commission_rate
        self.trade_history: List[Dict[str, Any]] = []
        self.max_drawdown = 0.0
        self.peak_equity = initial_capital

    def update_equity(self, current_date: date, current_prices: Dict[str, float]) -> float:
        """Calculate total equity and update max drawdown."""
        equity = self.cash
        for sym, pos in self.positions.items():
            price = current_prices.get(sym, pos.entry_price)
            equity += pos.volume * price

        if equity > self.peak_equity:
            self.peak_equity = equity
        else:
            drawdown = (self.peak_equity - equity) / self.peak_equity
            if drawdown > self.max_drawdown:
                self.max_drawdown = drawdown

        return equity

    def process_bar(self, sym: str, bar: DailyBarLike) -> None:
        """Process OHLC bar to trigger stop-loss or take-profit."""
        if sym not in self.positions:
            return

        pos = self.positions[sym]

        if pos.stop_loss and bar.low is not None and bar.low <= pos.stop_loss:
            exit_price = min(pos.stop_loss, bar.open) if bar.open else pos.stop_loss
            self._close_position(sym, exit_price, bar.date, reason="StopLoss")
            return

        if pos.take_profit and bar.high is not None and bar.high >= pos.take_profit:
            exit_price = max(pos.take_profit, bar.open) if bar.open else pos.take_profit
            self._close_position(sym, exit_price, bar.date, reason="TakeProfit")
            return

    def execute_signal(self, sym: str, signal: str, price: float, dt: date,
                      target_weight: float = 0.0,
                      stop_loss: Optional[float] = None,
                      take_profit: Optional[float] = None) -> None:
        """Execute trading signal based on target portfolio weight (0-1)."""
        if signal in ("buy", "long", "strong_buy"):
            if sym not in self.positions:
                equity = self.update_equity(dt, {sym: price})
                target_capital = equity * target_weight
                alloc_capital = min(target_capital, self.cash)
                if alloc_capital > price * 100:
                    volume = (alloc_capital // (price * 100)) * 100
                    cost = volume * price * (1 + self.commission_rate)
                    if self.cash >= cost:
                        self.cash -= cost
                        self.positions[sym] = Position(
                            symbol=sym, entry_price=price, volume=volume, entry_date=dt,
                            stop_loss=stop_loss, take_profit=take_profit
                        )
                        self.trade_history.append({
                            "date": dt, "symbol": sym, "action": "BUY",
                            "price": price, "volume": volume, "cost": cost
                        })
        elif signal in ("sell", "cash", "strong_sell"):
            if sym in self.positions:
                self._close_position(sym, price, dt, reason="SignalExit")

    def _close_position(self, sym: str, exit_price: float, dt: date, reason: str):
        pos = self.positions.pop(sym)
        revenue = pos.volume * exit_price * (1 - self.commission_rate)
        self.cash += revenue
        pnl = revenue - (pos.volume * pos.entry_price * (1 + self.commission_rate))
        self.trade_history.append({
            "date": dt, "symbol": sym, "action": "SELL", "reason": reason,
            "price": exit_price, "volume": pos.volume, "pnl": pnl,
            "return_pct": pnl / (pos.volume * pos.entry_price) * 100
        })

    def get_summary(self) -> Dict[str, Any]:
        equity = self.cash
        for pos in self.positions.values():
            equity += pos.volume * pos.entry_price

        return {
            "initial_capital": self.initial_capital,
            "final_equity": equity,
            "total_return_pct": (equity - self.initial_capital) / self.initial_capital * 100,
            "max_drawdown_pct": self.max_drawdown * 100,
            "trades_count": len(self.trade_history) // 2
        }
