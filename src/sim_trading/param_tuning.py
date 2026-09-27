# -*- coding: utf-8 -*-
"""交易策略参数的自动寻优（有界网格搜索 + 样本外确认 + 可选回写）。

为什么这样设计（避免「自动调参把策略调坏」）
    1. **候选集白名单**：只在该策略允许的参数键与固定候选值中搜索，参数不可能越界；
    2. **复用回测引擎**：目标函数直接用既有 ``SimBacktestService._simulate``，
       与人工回测共用同一套信号、费率、T+1 口径，不引入第二套模拟逻辑；
    3. **样本外确认**：前 70% 样本用于寻优、后 30% 用于样本外校验；
       只有「样本内最优」且「样本外不劣于当前参数」才推荐；
    4. **默认只试算**：``apply=False`` 仅返回对比结果，写回必须显式开启；
    5. **改进阈值**：收益提升未达 ``min_improvement_pct`` 时不推荐，避免噪声驱动频繁换参。
"""

from __future__ import annotations

import itertools
import logging
from typing import Any, Optional

from src.sim_trading.accounts import SimAccountError
from src.sim_trading.backtest import SimBacktestService
from src.sim_trading.database import get_sim_database
from src.sim_trading.pricing import fetch_daily_frame
from src.sim_trading.strategies import STRATEGY_CATALOG, SimStrategyService

logger = logging.getLogger(__name__)

# 每个策略可调参数与候选值（白名单：不在表内的键永不参与寻优）
PARAM_GRIDS: dict[str, dict[str, tuple[Any, ...]]] = {
    "momentum_follow": {"ma_period": (5, 10, 15, 20), "max_gain_pct": (3.0, 6.0, 9.0)},
    "extreme_reversal": {"high_pct": (0.7, 0.8, 0.9), "low_pct": (0.1, 0.2, 0.3)},
    "ma_cross": {"fast": (5, 8), "slow": (20, 30)},
    "rsi_reversal": {"period": (9, 14), "oversold": (25, 30, 35), "overbought": (65, 70, 75)},
    "boll_reversion": {"k": (1.5, 2.0, 2.5)},
    "breakout": {"lookback": (10, 20, 30)},
    "grid": {"step_pct": (2.0, 3.0, 5.0)},
}

MAX_EVALUATIONS = 12          # 单次寻优最多评估的参数组合数（控上游取数与耗时）
DRAWDOWN_PENALTY = 0.5        # 目标函数：收益 - 0.5 × 最大回撤
MIN_IMPROVEMENT_PCT = 2.0     # 样本外收益需较当前提升至少 2 个百分点才推荐
FRAME_DAYS = 180
IN_SAMPLE_RATIO = 0.7


def _grid_combos(strategy_type: str) -> list[dict[str, Any]]:
    """展开候选参数组合（按固定顺序截断到 ``MAX_EVALUATIONS``）。"""
    grid = PARAM_GRIDS.get(strategy_type)
    if not grid:
        return []
    keys = list(grid.keys())
    combos = [
        dict(zip(keys, values))
        for values in itertools.product(*(grid[key] for key in keys))
    ]
    return combos[:MAX_EVALUATIONS]


def _score(metrics: dict[str, Any]) -> float:
    return float(metrics.get("total_return_pct") or 0.0) - DRAWDOWN_PENALTY * float(
        metrics.get("max_drawdown_pct") or 0.0
    )


def _aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """把多标的的样本外指标聚合成一条可比较的结论。"""
    if not rows:
        return {"total_return_pct": 0.0, "max_drawdown_pct": 0.0, "trades": 0, "symbols": 0}
    count = len(rows)
    return {
        "total_return_pct": round(sum(r["total_return_pct"] for r in rows) / count, 4),
        "max_drawdown_pct": round(sum(r["max_drawdown_pct"] for r in rows) / count, 4),
        "trades": int(sum(int(r.get("trades") or 0) for r in rows)),
        "symbols": count,
    }


class SimParamTuner:
    """基于历史回测的策略参数寻优器（默认只试算，不写回）。"""

    def __init__(self, database=None, backtest_service: Optional[SimBacktestService] = None) -> None:
        self._database = database or get_sim_database()
        self._backtests = backtest_service or SimBacktestService(self._database)

    # ---- 主体 ----
    def tune(
        self,
        *,
        account_id: int,
        user_id: int,
        strategy_id: int,
        apply: bool = False,
        symbols: Optional[list[str]] = None,
        min_improvement_pct: float = MIN_IMPROVEMENT_PCT,
    ) -> dict[str, Any]:
        strategy = self._load_strategy(account_id=account_id, user_id=user_id, strategy_id=strategy_id)
        strategy_type = strategy["strategy_type"]
        current_params = dict(strategy.get("params") or {})

        combos = _grid_combos(strategy_type)
        if not combos:
            raise SimAccountError(
                "tuning_not_supported",
                f"策略「{STRATEGY_CATALOG.get(strategy_type, {}).get('label', strategy_type)}」暂无可寻优参数",
            )

        codes = self._resolve_symbols(strategy, symbols)
        frames: dict[str, Any] = {}
        for code in codes:
            frame = fetch_daily_frame(code, days=FRAME_DAYS)
            if not frame.empty and len(frame) >= 60:
                frames[code] = frame
        if not frames:
            raise SimAccountError("insufficient_data", "可用日线不足（需至少 60 根），无法寻优", status_code=422)

        # 报告口径：各标的寻优区间长度的最小值（保守）
        split = min(max(40, int(len(frame) * IN_SAMPLE_RATIO)) for frame in frames.values())

        def evaluate(params: dict[str, Any], *, out_of_sample: bool) -> list[dict[str, Any]]:
            rows: list[dict[str, Any]] = []
            for frame in frames.values():
                # 每个标的按自身长度比例切分（长度不一致时不能用同一个下标）
                cut = max(40, int(len(frame) * IN_SAMPLE_RATIO))
                window = frame.iloc[cut:] if out_of_sample else frame.iloc[:cut]
                if len(window) < 40:
                    continue
                try:
                    result = self._backtests._simulate(
                        frame=window,
                        strategy_type=strategy_type,
                        params=params,
                        initial_capital=float(strategy.get("initial_capital") or 100000.0),
                        stop_loss_pct=float(strategy.get("stop_loss_pct") or 0.0),
                        take_profit_pct=float(strategy.get("take_profit_pct") or 0.0),
                    )
                except Exception as exc:  # noqa: BLE001 - 单个组合失败不阻断寻优
                    logger.warning("[sim_tuning] 回测失败 params=%s: %s", params, exc)
                    continue
                metrics = result.get("metrics") or {}
                rows.append(
                    {
                        "total_return_pct": float(metrics.get("total_return_pct") or 0.0),
                        "max_drawdown_pct": float(metrics.get("max_drawdown_pct") or 0.0),
                        "trades": int(metrics.get("trade_count") or metrics.get("closed_count") or 0),
                    }
                )
            return rows

        baseline_in = _aggregate(evaluate(current_params, out_of_sample=False))
        baseline_out = _aggregate(evaluate(current_params, out_of_sample=True))

        search: list[dict[str, Any]] = []
        for params in combos:
            merged = {**current_params, **params}
            in_sample = _aggregate(evaluate(merged, out_of_sample=False))
            search.append({"params": params, "in_sample": in_sample, "score": round(_score(in_sample), 4)})
        search.sort(key=lambda item: item["score"], reverse=True)

        best = search[0] if search else None
        recommended: Optional[dict[str, Any]] = None
        applied = False
        reason = "无可评估的组合"

        if best is not None:
            best_out = _aggregate(evaluate({**current_params, **best["params"]}, out_of_sample=True))
            improvement = round(best_out["total_return_pct"] - baseline_out["total_return_pct"], 4)
            best.update({"out_of_sample": best_out, "improvement_pct": improvement})
            if improvement >= float(min_improvement_pct):
                recommended = best
            else:
                reason = (
                    f"样本外收益提升 {improvement:.2f} 个百分点，未达阈值 {float(min_improvement_pct):.2f}，"
                    "维持当前参数"
                )

        if recommended is not None:
            reason = (
                f"样本外收益较当前 +{recommended['improvement_pct']:.2f} 个百分点，"
                f"且样本内得分最高，建议采用"
            )
            if apply:
                merged_params = {**current_params, **recommended["params"]}
                SimStrategyService().update_strategy(
                    account_id=account_id, user_id=user_id, strategy_id=strategy_id,
                    params=merged_params,
                )
                applied = True
                reason += "（已写回）"

        return {
            "strategy_id": strategy_id,
            "strategy_type": strategy_type,
            "applied": applied,
            "reason": reason,
            "symbols": sorted(frames.keys()),
            "in_sample_bars": split,
            "evaluated": len(search),
            "current": {"params": current_params, "in_sample": baseline_in, "out_of_sample": baseline_out},
            "best": best,
            "recommended": recommended,
            "candidates": search,
        }

    # ---- 辅助 ----
    def _load_strategy(self, *, account_id: int, user_id: int, strategy_id: int) -> dict[str, Any]:
        rows = SimStrategyService().list_strategies(account_id=account_id, user_id=user_id)
        for row in rows:
            if int(row["id"]) == int(strategy_id):
                return row
        raise SimAccountError("strategy_not_found", "策略不存在", status_code=404)

    def _resolve_symbols(self, strategy: dict[str, Any], symbols: Optional[list[str]]) -> list[str]:
        explicit = [str(code).strip() for code in (symbols or strategy.get("symbols") or []) if str(code).strip()]
        if explicit:
            return explicit[:8]
        # 自动选股策略：用最近一次落盘的候选（含持仓）作为寻优样本
        from src.sim_trading.auto_trader import SimAutoTrader
        from src.sim_trading.universe import DEFAULT_UNIVERSE_SIZE, risk_limits, select_candidates

        params = strategy.get("params") or {}
        limit = int(params.get("universe_size") or DEFAULT_UNIVERSE_SIZE)
        picked = select_candidates(limit=max(1, min(limit, 8)), **risk_limits(params))
        codes = [str(item["code"]) for item in picked]
        if not codes:
            raise SimAccountError(
                "no_symbols", "该策略为自动选股且当前无候选标的，无法寻优（可指定标的）", status_code=422
            )
        return codes
