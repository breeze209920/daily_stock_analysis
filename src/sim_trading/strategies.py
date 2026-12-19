# -*- coding: utf-8 -*-
"""预设量化策略库与策略配置服务。

策略评估是**纯函数**（输入日线 DataFrame + 当前持仓成本 → 输出信号），
因此模式一（自动操盘）与回测可复用同一份逻辑，保证「回测口径 = 实盘口径」。
"""

from __future__ import annotations

import json
from typing import Any, Optional

import pandas as pd
from sqlalchemy import select

from src.sim_trading.accounts import SimAccountError, to_float
from src.sim_trading.database import get_sim_database
from src.sim_trading.models import SimStrategy, SimStrategySignal, iso_utc, utcnow_naive

DEFAULT_EXECUTION_PARAMS: dict[str, Any] = {
    # 1/0 以兼容前端统一按数值参数渲染；后端布尔解析同时接受 bool 与 1/0。
    "entry_timing_enabled": 1,
    "entry_min_score": 55.0,
    "entry_max_day_gain_pct": 4.0,
    "entry_max_percentile": 0.65,
    "trailing_take_profit_enabled": 1,
    # 2026-12-19 收紧默认：与 exit_policy 新默认一致（5% 触发 / 2.5% 回撤）。
    "trailing_take_profit_trigger_pct": 0.05,
    "trailing_take_profit_drawdown_pct": 0.025,
    "max_position_pct": 1.0,
}

STRATEGY_CATALOG: dict[str, dict[str, Any]] = {
    "ma_cross": {
        "label": "均线金叉/死叉",
        "description": "快线上穿慢线买入，下穿卖出。趋势跟随，适合单边行情。",
        "defaults": {"fast": 5, "slow": 20},
    },
    "rsi_reversal": {
        "label": "RSI 超买超卖反转",
        "description": "RSI 低于超卖线买入、高于超买线卖出。震荡市均值回归。",
        "defaults": {"period": 14, "oversold": 30, "overbought": 70},
    },
    "breakout": {
        "label": "区间突破",
        "description": "收盘创 N 日新高买入，跌破 N 日新低卖出。动量突破。",
        "defaults": {"lookback": 20},
    },
    "boll_reversion": {
        "label": "布林带回归",
        "description": "跌破下轨买入，突破上轨卖出。波动率回归。",
        "defaults": {"period": 20, "k": 2.0},
    },
    "grid": {
        "label": "网格交易",
        "description": "相对持仓成本每下跌一格加仓、每上涨一格减仓。适合区间震荡。",
        "defaults": {"step_pct": 3.0, "max_grids": 5},
    },
    "momentum_follow": {
        "label": "入选跟随（自动选股专用）",
        "description": "对自动选出的强势标的直接建仓；跌破防守均线或触发止损止盈时卖出；当日涨幅过大不追高。",
        "defaults": {"ma_period": 10, "max_gain_pct": 6.0},
    },
    "extreme_reversal": {
        "label": "极值反转（低位吸 / 高位抛）",
        "description": (
            "以「相对位置」定义最低/最高点，不预测绝对极值："
            "价格在当日区间中的分位达到低位阈值即吸入、达到高位阈值即抛出；"
            "参考带（前收 ± 幅度）优先取模型预测区间上下沿，缺失时用 ATR 推导，两者任一触发即成立。"
        ),
        "defaults": {"high_pct": 0.8, "low_pct": 0.2, "atr_period": 14, "atr_grid_mult": 1.0},
    },
}


def catalog_payload() -> list[dict[str, Any]]:
    return [
        {"type": key, "label": meta["label"], "description": meta["description"],
         "defaults": {**DEFAULT_EXECUTION_PARAMS, **meta["defaults"]}}
        for key, meta in STRATEGY_CATALOG.items()
    ]


def _merged_params(strategy_type: str, params: Optional[dict[str, Any]]) -> dict[str, Any]:
    defaults = dict(DEFAULT_EXECUTION_PARAMS)
    defaults.update(STRATEGY_CATALOG.get(strategy_type, {}).get("defaults") or {})
    for key, value in (params or {}).items():
        defaults[key] = value
    return defaults


def _num(params: dict[str, Any], key: str, default: float) -> float:
    try:
        return float(params.get(key, default))
    except (TypeError, ValueError):
        return float(default)


def _rsi(close: pd.Series, period: int) -> pd.Series:
    delta = close.diff()
    gain = delta.clip(lower=0).ewm(alpha=1 / period, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1 / period, adjust=False).mean()
    rs = gain / loss.replace(0, pd.NA)
    return (100 - 100 / (1 + rs)).fillna(50.0)


def _atr_pct(close: pd.Series, high: pd.Series, low: pd.Series, period: int) -> float:
    """ATR 占收盘价的百分比（用于极值反转的网格阈值）；数据不足时返回 0。"""
    if len(close) < period + 1:
        return 0.0
    prev_close = close.shift(1)
    true_range = pd.concat(
        [(high - low), (high - prev_close).abs(), (low - prev_close).abs()], axis=1
    ).max(axis=1)
    atr = float(true_range.rolling(period).mean().iloc[-1])
    last = float(close.iloc[-1])
    if atr != atr or last <= 0:  # NaN / 非法价
        return 0.0
    return atr / last * 100


def evaluate_signal(
    *,
    strategy_type: str,
    params: Optional[dict[str, Any]],
    frame: pd.DataFrame,
    avg_cost: float = 0.0,
    has_position: bool = False,
    day_gain_pct: Optional[float] = None,
    extreme_context: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """返回 ``{action, reason, indicators}``；数据不足时 action='hold'。

    ``day_gain_pct``：调用方已知的「当日涨幅」（实时口径）。日线数据的末两根可能因上游
    补出一根与上一交易日**等值重复**的当日占位 bar，使涨幅被算成 0，进而让「不追高」
    闸门失效；实时决策链路应显式传入，回测不传、按 frame 自行推算（避免引入未来数据）。
    """
    resolved = _merged_params(strategy_type, params)
    if frame is None or frame.empty or len(frame) < 2:
        return {"action": "hold", "reason": "K线数据不足", "indicators": {}}

    close = pd.to_numeric(frame["close"], errors="coerce")
    high = pd.to_numeric(frame["high"], errors="coerce")
    low = pd.to_numeric(frame["low"], errors="coerce")
    last_close = float(close.iloc[-1])

    if strategy_type == "ma_cross":
        fast = max(1, int(_num(resolved, "fast", 5)))
        slow = max(2, int(_num(resolved, "slow", 20)))
        if len(close) < slow + 1:
            return {"action": "hold", "reason": f"需要至少 {slow + 1} 根K线", "indicators": {}}
        fast_ma = close.rolling(fast).mean()
        slow_ma = close.rolling(slow).mean()
        crossed_up = fast_ma.iloc[-2] <= slow_ma.iloc[-2] and fast_ma.iloc[-1] > slow_ma.iloc[-1]
        crossed_down = fast_ma.iloc[-2] >= slow_ma.iloc[-2] and fast_ma.iloc[-1] < slow_ma.iloc[-1]
        indicators = {"ma_fast": round(float(fast_ma.iloc[-1]), 3), "ma_slow": round(float(slow_ma.iloc[-1]), 3)}
        if crossed_up:
            return {"action": "buy", "reason": f"MA{fast} 上穿 MA{slow}（金叉）", "indicators": indicators}
        if crossed_down:
            return {"action": "sell", "reason": f"MA{fast} 下穿 MA{slow}（死叉）", "indicators": indicators}
        return {"action": "hold", "reason": "均线未交叉", "indicators": indicators}

    if strategy_type == "rsi_reversal":
        period = max(2, int(_num(resolved, "period", 14)))
        oversold = _num(resolved, "oversold", 30)
        overbought = _num(resolved, "overbought", 70)
        if len(close) < period + 2:
            return {"action": "hold", "reason": f"需要至少 {period + 2} 根K线", "indicators": {}}
        rsi = _rsi(close, period)
        value = float(rsi.iloc[-1])
        indicators = {"rsi": round(value, 2)}
        if value <= oversold:
            return {"action": "buy", "reason": f"RSI={value:.1f} 低于超卖线 {oversold:g}", "indicators": indicators}
        if value >= overbought:
            return {"action": "sell", "reason": f"RSI={value:.1f} 高于超买线 {overbought:g}", "indicators": indicators}
        return {"action": "hold", "reason": "RSI 位于中性区间", "indicators": indicators}

    if strategy_type == "breakout":
        lookback = max(2, int(_num(resolved, "lookback", 20)))
        if len(frame) < lookback + 1:
            return {"action": "hold", "reason": f"需要至少 {lookback + 1} 根K线", "indicators": {}}
        prior_high = float(high.iloc[-lookback - 1:-1].max())
        prior_low = float(low.iloc[-lookback - 1:-1].min())
        indicators = {"prior_high": round(prior_high, 3), "prior_low": round(prior_low, 3)}
        if last_close > prior_high:
            return {"action": "buy", "reason": f"收盘 {last_close:.2f} 突破 {lookback} 日高点 {prior_high:.2f}", "indicators": indicators}
        if last_close < prior_low:
            return {"action": "sell", "reason": f"收盘 {last_close:.2f} 跌破 {lookback} 日低点 {prior_low:.2f}", "indicators": indicators}
        return {"action": "hold", "reason": "未突破区间", "indicators": indicators}

    if strategy_type == "boll_reversion":
        period = max(2, int(_num(resolved, "period", 20)))
        k = _num(resolved, "k", 2.0)
        if len(close) < period + 1:
            return {"action": "hold", "reason": f"需要至少 {period + 1} 根K线", "indicators": {}}
        mid = close.rolling(period).mean()
        std = close.rolling(period).std()
        upper = float(mid.iloc[-1] + k * std.iloc[-1])
        lower = float(mid.iloc[-1] - k * std.iloc[-1])
        indicators = {"upper": round(upper, 3), "mid": round(float(mid.iloc[-1]), 3), "lower": round(lower, 3)}
        if last_close < lower:
            return {"action": "buy", "reason": f"收盘 {last_close:.2f} 跌破布林下轨 {lower:.2f}", "indicators": indicators}
        if last_close > upper:
            return {"action": "sell", "reason": f"收盘 {last_close:.2f} 突破布林上轨 {upper:.2f}", "indicators": indicators}
        return {"action": "hold", "reason": "价格位于布林带内", "indicators": indicators}

    if strategy_type == "grid":
        step_pct = max(0.2, _num(resolved, "step_pct", 3.0)) / 100.0
        max_grids = max(1, int(_num(resolved, "max_grids", 5)))
        indicators = {"step_pct": round(step_pct * 100, 2), "max_grids": max_grids}
        if not has_position or avg_cost <= 0:
            return {"action": "buy", "reason": "空仓建底仓", "indicators": indicators}
        ratio = last_close / avg_cost - 1
        if ratio <= -step_pct:
            return {"action": "buy", "reason": f"较成本下跌 {ratio * 100:.2f}%，触发加仓", "indicators": indicators}
        if ratio >= step_pct:
            return {"action": "sell", "reason": f"较成本上涨 {ratio * 100:.2f}%，触发减仓", "indicators": indicators}
        return {"action": "hold", "reason": "网格内波动，不触发", "indicators": indicators}

    if strategy_type == "momentum_follow":
        period = max(2, int(_num(resolved, "ma_period", 10)))
        max_gain = _num(resolved, "max_gain_pct", 6.0)
        if len(close) < period + 2:
            return {"action": "hold", "reason": f"需要至少 {period + 2} 根K线", "indicators": {}}
        ma_defense = float(close.rolling(period).mean().iloc[-1])
        prev_close = float(close.iloc[-2])
        frame_gain = ((last_close / prev_close - 1) * 100) if prev_close > 0 else 0.0
        # 实时链路传入的涨幅优先；日线口径仅作回退（其末根可能是等值重复的占位 bar）
        day_gain = float(day_gain_pct) if day_gain_pct is not None else frame_gain
        indicators = {
            "ma_defense": round(ma_defense, 3),
            "day_gain_pct": round(day_gain, 2),
            "day_gain_source": "realtime" if day_gain_pct is not None else "daily_frame",
        }
        if has_position:
            if last_close < ma_defense:
                return {
                    "action": "sell",
                    "reason": f"收盘 {last_close:.2f} 跌破防守线 MA{period} {ma_defense:.2f}",
                    "indicators": indicators,
                }
            return {"action": "hold", "reason": f"持仓中且守住 MA{period} 防守线", "indicators": indicators}
        if day_gain > max_gain:
            return {
                "action": "hold",
                "reason": f"当日涨幅 {day_gain:.2f}% 超过 {max_gain:g}%，不追高",
                "indicators": indicators,
            }
        return {
            "action": "buy",
            "reason": f"入选标的且未追高（当日 {day_gain:.2f}%），按计划建仓",
            "indicators": indicators,
        }

    if strategy_type == "extreme_reversal":
        # 「最低点吸入 / 最高位抛出」按**相对位置**定义（不预测绝对极值）：
        #   1) 价格在当日区间中的分位（日内实时优先，缺失时用末根日线的高低位作 EOD 代理）
        #   2) 模型预测区间上下沿（以前收为锚，避免与当日涨跌互证）
        #   3) 两者都缺失时，退化用 ATR 网格阈值（相对持仓成本）
        ctx = extreme_context or {}
        high_pct = _num(resolved, "high_pct", 0.8)
        low_pct = _num(resolved, "low_pct", 0.2)
        atr_period = max(2, int(_num(resolved, "atr_period", 14)))
        grid_mult = _num(resolved, "atr_grid_mult", 1.0)

        live_percentile = ctx.get("percentile")
        day_high = float(high.iloc[-1])
        day_low = float(low.iloc[-1])
        eod_percentile = (
            (last_close - day_low) / (day_high - day_low) if day_high > day_low else None
        )
        percentile = float(live_percentile) if live_percentile is not None else eod_percentile

        atr_pct = _atr_pct(close, high, low, atr_period)
        upside = ctx.get("expected_upside_pct")
        downside = ctx.get("expected_downside_pct")
        anchor = ctx.get("prev_close") or (float(close.iloc[-2]) if len(close) >= 2 else last_close)
        atr_band_pct = max(0.5, atr_pct * grid_mult)
        # 参考带优先用模型预测区间；缺失时用 ATR 推导（ATR 网格在这里真正参与判定）
        if upside:
            band_high, band_high_source = anchor * (1 + float(upside) / 100), "model"
        elif atr_pct > 0:
            band_high, band_high_source = anchor * (1 + atr_band_pct / 100), "atr"
        else:
            band_high, band_high_source = None, None
        if downside:
            band_low, band_low_source = anchor * (1 - float(downside) / 100), "model"
        elif atr_pct > 0:
            band_low, band_low_source = anchor * (1 - atr_band_pct / 100), "atr"
        else:
            band_low, band_low_source = None, None

        indicators = {
            "percentile": round(percentile, 4) if percentile is not None else None,
            "percentile_source": (
                "realtime" if live_percentile is not None
                else ("eod_frame" if eod_percentile is not None else "unavailable")
            ),
            "atr_pct": round(atr_pct, 2),
            "atr_band_pct": round(atr_band_pct, 2) if atr_pct > 0 else None,
            "band_high": round(band_high, 2) if band_high else None,
            "band_high_source": band_high_source,
            "band_low": round(band_low, 2) if band_low else None,
            "band_low_source": band_low_source,
            "expected_upside_pct": upside,
            "expected_downside_pct": downside,
            "high_pct": high_pct,
            "low_pct": low_pct,
        }

        at_high = percentile is not None and percentile >= high_pct
        at_low = percentile is not None and percentile <= low_pct
        if band_high is not None:
            at_high = at_high or last_close >= band_high
        if band_low is not None:
            at_low = at_low or last_close <= band_low

        if percentile is None and band_high is None and band_low is None:
            return {
                "action": "hold",
                "reason": "当日区间与参考带均不可用（数据不足），无法判定相对高低位",
                "indicators": indicators,
            }

        pos_text = f"分位 {percentile:.0%}" if percentile is not None else "分位不可用"
        if at_high:
            if has_position:
                return {
                    "action": "sell",
                    "reason": f"相对高位：{pos_text}，执行高位抛出",
                    "indicators": indicators,
                }
            return {
                "action": "hold",
                "reason": f"相对高位（{pos_text}）且空仓，不追高",
                "indicators": indicators,
            }
        if at_low:
            return {
                "action": "buy",
                "reason": f"相对低位：{pos_text}，执行低位吸入",
                "indicators": indicators,
            }
        return {
            "action": "hold",
            "reason": f"处于中间区域（{pos_text}），等待极值区间",
            "indicators": indicators,
        }

    return {"action": "hold", "reason": f"未知策略类型：{strategy_type}", "indicators": {}}


def serialize_strategy(row: SimStrategy) -> dict[str, Any]:
    return {
        "id": int(row.id),
        "account_id": int(row.account_id),
        "name": row.name,
        "strategy_type": row.strategy_type,
        "strategy_label": STRATEGY_CATALOG.get(row.strategy_type, {}).get("label", row.strategy_type),
        "symbols": _loads(row.symbols_json, []),
        "params": _loads(row.params_json, {}),
        "status": row.status,
        "auto_trade": bool(row.auto_trade),
        "max_position_pct": float(row.max_position_pct or 0.0),
        "stop_loss_pct": float(row.stop_loss_pct or 0.0),
        "take_profit_pct": float(row.take_profit_pct or 0.0),
        "last_run_at": iso_utc(row.last_run_at),
        "last_signal": row.last_signal,
        "error_message": row.error_message,
        "created_at": iso_utc(row.created_at),
    }


def serialize_signal(row: SimStrategySignal) -> dict[str, Any]:
    return {
        "id": int(row.id),
        "strategy_id": int(row.strategy_id),
        "account_id": int(row.account_id),
        "symbol": row.symbol,
        "action": row.action,
        "quantity": float(row.quantity or 0.0),
        "price": to_float(row.price),
        "reason": row.reason,
        "indicators": _loads(row.indicators_json, {}),
        "executed_order_id": row.executed_order_id,
        "created_at": iso_utc(row.created_at),
    }


def _loads(value: str, default: Any) -> Any:
    try:
        parsed = json.loads(value) if value else default
    except (TypeError, ValueError):
        return default
    return parsed if parsed is not None else default


class SimStrategyService:
    def __init__(self, database=None) -> None:
        self._database = database or get_sim_database()

    def list_strategies(self, *, account_id: int, user_id: int) -> list[dict[str, Any]]:
        with self._database.transaction() as session:
            self._require_account(session, account_id, user_id)
            rows = list(
                session.scalars(
                    select(SimStrategy)
                    .where(SimStrategy.account_id == int(account_id))
                    .order_by(SimStrategy.id.desc())
                ).all()
            )
            return [serialize_strategy(row) for row in rows]

    def create_strategy(
        self,
        *,
        account_id: int,
        user_id: int,
        name: str,
        strategy_type: str,
        symbols: list[str],
        params: Optional[dict[str, Any]] = None,
        auto_trade: bool = True,
        max_position_pct: float = 0.2,
        stop_loss_pct: float = 0.08,
        take_profit_pct: float = 0.2,
    ) -> dict[str, Any]:
        if strategy_type not in STRATEGY_CATALOG:
            raise SimAccountError("invalid_strategy_type", f"不支持的策略类型：{strategy_type}")
        # 允许空标的 = 全自动选股（由 universe 模块按量化快照挑选候选）
        clean_symbols = [str(s).strip() for s in (symbols or []) if str(s).strip()]
        with self._database.transaction(immediate=True) as session:
            self._require_account(session, account_id, user_id)
            row = SimStrategy(
                account_id=int(account_id),
                user_id=int(user_id),
                name=(name or STRATEGY_CATALOG[strategy_type]["label"])[:128],
                strategy_type=strategy_type,
                symbols_json=json.dumps(clean_symbols, ensure_ascii=False),
                params_json=json.dumps(_merged_params(strategy_type, params), ensure_ascii=False),
                status="stopped",
                auto_trade=bool(auto_trade),
                max_position_pct=float(max_position_pct),
                stop_loss_pct=float(stop_loss_pct),
                take_profit_pct=float(take_profit_pct),
            )
            session.add(row)
            session.flush()
            return serialize_strategy(row)

    def duplicate_strategy(
        self, *, account_id: int, user_id: int, strategy_id: int
    ) -> dict[str, Any]:
        """复制策略：沿用原策略类型 / 标的 / 参数与风控比例，名称追加「-副本」。

        复用 ``create_strategy`` 落库（自动补齐默认参数），副本初始即为未运行状态
        （``status='stopped'``、``auto_trade=False``），不会影响原策略的运行状态。
        """
        with self._database.transaction() as session:
            row = self._require_strategy(session, account_id, user_id, strategy_id)
            source = serialize_strategy(row)
        base_name = source["name"] or STRATEGY_CATALOG.get(
            source["strategy_type"], {}
        ).get("label", source["strategy_type"])
        return self.create_strategy(
            account_id=account_id,
            user_id=user_id,
            name=f"{base_name}-副本",
            strategy_type=source["strategy_type"],
            symbols=source["symbols"],
            params=source["params"],
            auto_trade=False,
            max_position_pct=source["max_position_pct"],
            stop_loss_pct=source["stop_loss_pct"],
            take_profit_pct=source["take_profit_pct"],
        )

    def update_strategy(
        self,
        *,
        account_id: int,
        user_id: int,
        strategy_id: int,
        name: Optional[str] = None,
        symbols: Optional[list[str]] = None,
        params: Optional[dict[str, Any]] = None,
        auto_trade: Optional[bool] = None,
        max_position_pct: Optional[float] = None,
        stop_loss_pct: Optional[float] = None,
        take_profit_pct: Optional[float] = None,
    ) -> dict[str, Any]:
        with self._database.transaction(immediate=True) as session:
            row = self._require_strategy(session, account_id, user_id, strategy_id)
            if name is not None:
                row.name = (name or "").strip()[:128] or row.name
            if symbols is not None:
                clean = [str(s).strip() for s in symbols if str(s).strip()]
                row.symbols_json = json.dumps(clean, ensure_ascii=False)
            if params is not None:
                row.params_json = json.dumps(
                    _merged_params(row.strategy_type, params), ensure_ascii=False
                )
            if auto_trade is not None:
                row.auto_trade = bool(auto_trade)
            for attr, value in (
                ("max_position_pct", max_position_pct),
                ("stop_loss_pct", stop_loss_pct),
                ("take_profit_pct", take_profit_pct),
            ):
                if value is not None:
                    setattr(row, attr, float(value))
            session.flush()
            return serialize_strategy(row)

    def set_status(
        self, *, account_id: int, user_id: int, strategy_id: int, status: str
    ) -> dict[str, Any]:
        if status not in {"running", "stopped"}:
            raise SimAccountError("invalid_status", f"不支持的策略状态：{status}")
        with self._database.transaction(immediate=True) as session:
            row = self._require_strategy(session, account_id, user_id, strategy_id)
            row.status = status
            row.error_message = ""
            session.flush()
            return serialize_strategy(row)

    def delete_strategy(self, *, account_id: int, user_id: int, strategy_id: int) -> None:
        with self._database.transaction(immediate=True) as session:
            row = self._require_strategy(session, account_id, user_id, strategy_id)
            session.delete(row)

    def list_signals(
        self, *, account_id: int, user_id: int, strategy_id: Optional[int] = None, limit: int = 100
    ) -> list[dict[str, Any]]:
        with self._database.transaction() as session:
            self._require_account(session, account_id, user_id)
            query = select(SimStrategySignal).where(
                SimStrategySignal.account_id == int(account_id)
            )
            if strategy_id is not None:
                query = query.where(SimStrategySignal.strategy_id == int(strategy_id))
            rows = list(
                session.scalars(
                    query.order_by(SimStrategySignal.id.desc())
                    .limit(max(1, min(int(limit), 500)))
                ).all()
            )
            return [serialize_signal(row) for row in rows]

    # ---- 内部 ----
    @staticmethod
    def _require_account(session, account_id: int, user_id: int):
        from src.sim_trading.accounts import get_account_row

        account = get_account_row(session, account_id)
        if account is None or int(account.user_id or 0) != int(user_id):
            raise SimAccountError("account_not_found", "模拟账户不存在", status_code=404)
        return account

    @staticmethod
    def _require_strategy(session, account_id: int, user_id: int, strategy_id: int) -> SimStrategy:
        SimStrategyService._require_account(session, account_id, user_id)
        row = session.scalar(
            select(SimStrategy).where(
                SimStrategy.id == int(strategy_id),
                SimStrategy.account_id == int(account_id),
            )
        )
        if row is None:
            raise SimAccountError("strategy_not_found", "策略不存在", status_code=404)
        return row


def record_signal(
    session,
    *,
    strategy_id: int,
    account_id: int,
    symbol: str,
    action: str,
    quantity: float,
    price: float,
    reason: str,
    indicators: dict[str, Any],
    executed_order_id: Optional[int] = None,
) -> SimStrategySignal:
    row = SimStrategySignal(
        strategy_id=int(strategy_id),
        account_id=int(account_id),
        symbol=str(symbol),
        action=str(action),
        quantity=float(quantity or 0.0),
        price=price,
        reason=(reason or "")[:255],
        indicators_json=json.dumps(indicators or {}, ensure_ascii=False, default=str),
        executed_order_id=executed_order_id,
    )
    session.add(row)
    return row


def mark_strategy_run(session, strategy: SimStrategy, *, signal: str = "", error: str = "") -> None:
    strategy.last_run_at = utcnow_naive()
    strategy.last_signal = (signal or "")[:64]
    strategy.error_message = (error or "")[:255]
