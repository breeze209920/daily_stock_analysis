# -*- coding: utf-8 -*-
"""因子自动挖掘与兑现（Factor Miner）—— 把已有因子器官接成一条流水线。

背景
----
本仓库已具备三块高质量但彼此孤立的能力：

* ``FactorLibrary`` / ``alpha101_factors``：注册了 30+ 个横截面因子，但**没人系统评估**
  它们在本系统真实数据上到底有没有预测力；
* ``factor_evaluation``：成熟的 IC / RankIC / 分层回测 / 多空单调性评估器，但此前只被
  ``auto_factor`` 的测试调用，从未作用于已注册因子全集；
* ``predictive_selection``：训练/验证切分、剔除最强日等**防过拟合纪律**，但只服务于单一评分。

本模块把三者接成一条可复用流水线：**对注册因子全集逐个计算 → IC/RankIC 评估 →
按预测力排序 → 用时间切分验证稳定性 → 诚实标注可用/不可用**，产出一份可审计的
"因子有效性榜"。这正是"器官齐全、神经未接通"里缺的那根神经。

设计红线（与仓库 ``quant_lab`` 护栏一致）
------------------------------------------
- **纯计算、零 I/O**：只消费注入的面板数据，不取数、不落库、不写文件、不注册任何路由。
- **不改生产**：不 import ``save_weights``、不提供 apply 入口、不碰 ``strength_weights.json``、
  不改决策信号 score/action；产出仅用于研究与人工审阅。
- **诚实降级**：单因子计算/评估异常一律跳过并记录原因，绝不臆造 IC；空输入返回空榜。
- **防过拟合**：默认按 ``split_date`` 做训练/验证切分，只有方向一致且达阈值的因子才判 ``usable``；
  训练段与验证段 RankIC 反号的因子即使均值高也不采纳。
- **方向对齐**：``FactorDefinition.direction`` 为 ``asc``（越大越好）的因子，正 RankIC 才算有效；
  ``desc`` 因子取负号对齐，让不同方向的因子可在同一尺度比较（``aligned_rank_ic``）。

数据契约
--------
``panels_by_code``: ``Mapping[str, pd.DataFrame]``
    每只股票的 OHLCV 时序，index=trade_date（可排序），列至少含 ``close``；
    因子按需读取 ``open/high/low/close/vol/amount`` 等列。
``close_panel`` 由 ``panels_by_code`` 内部推导，交给 ``compute_forward_returns`` 构造前瞻收益
（**仅事后评估**，与 ``factor_evaluation`` 边界声明一致，不得作为交易信号）。

参考：alphalens (MIT/BSD-3)、qlib (MIT)、Kakushadze (2015) Alpha101。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

from src.core.factors.factor_evaluation import compute_forward_returns, evaluate_factor
from src.nodes.backtest_engine.factor_selection.factor_library import FactorLibrary

# 评估所必需的时间列（evaluate_factor 的 REQUIRED_COLUMNS）。
_REQUIRED = ("trade_date", "ts_code")


@dataclass
class FactorMetric:
    """单个因子在单个前瞻周期上的评估结果。"""

    name: str
    period: int
    direction: str = "asc"
    ic_mean: float = 0.0
    rank_ic_mean: float = 0.0
    icir: float = 0.0
    t_stat: float = 0.0
    positive_ratio: float = 0.0
    n_periods: int = 0
    long_short: float = 0.0
    monotonic: bool = False
    # 方向对齐后的 RankIC：asc 取正、desc 取负；>0 表示因子按声明方向有效。
    aligned_rank_ic: float = 0.0
    # 训练/验证切分诊断（未切分时 train==valid==全样本）。
    train_rank_ic: float = 0.0
    valid_rank_ic: float = 0.0
    stable: bool = False
    # 裁决：usable / weak / insufficient / error。
    verdict: str = "insufficient"
    reason: str = ""

    @property
    def strength(self) -> float:
        """排序强度：方向对齐后的 RankIC × 符号稳定性，越正越强。"""
        if self.verdict == "error" or self.verdict == "insufficient":
            return -np.inf
        return self.aligned_rank_ic * (1.0 if self.stable else 0.5)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "period": self.period,
            "direction": self.direction,
            "ic_mean": round(self.ic_mean, 6),
            "rank_ic_mean": round(self.rank_ic_mean, 6),
            "icir": round(self.icir, 6),
            "t_stat": round(self.t_stat, 6),
            "positive_ratio": round(self.positive_ratio, 6),
            "n_periods": self.n_periods,
            "long_short": round(self.long_short, 6),
            "monotonic": self.monotonic,
            "aligned_rank_ic": round(self.aligned_rank_ic, 6),
            "train_rank_ic": round(self.train_rank_ic, 6),
            "valid_rank_ic": round(self.valid_rank_ic, 6),
            "stable": self.stable,
            "verdict": self.verdict,
            "reason": self.reason,
        }


@dataclass
class MiningReport:
    """一次因子全集挖掘的完整结果。"""

    metrics: List[FactorMetric] = field(default_factory=list)
    factors_evaluated: int = 0
    factors_skipped: int = 0
    codes: int = 0
    bars: int = 0
    periods: Tuple[int, ...] = ()
    split_date: str = ""
    errors: List[str] = field(default_factory=list)

    def leaderboard(self, *, top_k: Optional[int] = None, usable_only: bool = False) -> List[FactorMetric]:
        """按 strength 降序返回榜单；默认剔除 error/insufficient。"""
        rows = [m for m in self.metrics if m.verdict not in {"error", "insufficient"}]
        if usable_only:
            rows = [m for m in rows if m.verdict == "usable"]
        rows.sort(key=lambda m: m.strength, reverse=True)
        return rows[:top_k] if top_k is not None else rows

    def summary(self) -> Dict[str, Any]:
        board = self.leaderboard()
        usable = [m for m in board if m.verdict == "usable"]
        return {
            "factors_evaluated": self.factors_evaluated,
            "factors_skipped": self.factors_skipped,
            "codes": self.codes,
            "bars": self.bars,
            "periods": list(self.periods),
            "split_date": self.split_date,
            "ranked": len(board),
            "usable": len(usable),
            "top": [m.to_dict() for m in board[:5]],
            "errors": list(self.errors),
            "readonly": True,
            "production_weights_untouched": True,
        }


def _build_close_panel(panels_by_code: Mapping[str, pd.DataFrame]) -> pd.DataFrame:
    """从逐股票 OHLCV 推导 wide close 面板（index=trade_date, columns=code）。"""
    series: Dict[str, pd.Series] = {}
    for code, frame in panels_by_code.items():
        if frame is None or "close" not in getattr(frame, "columns", []):
            continue
        s = frame["close"].astype(float)
        s.index = pd.Index(frame.index, name="trade_date")
        series[str(code)] = s
    if not series:
        return pd.DataFrame()
    panel = pd.DataFrame(series)
    panel.index.name = "trade_date"
    return panel.sort_index()


def _factor_long_frame(
    name: str,
    direction: str,
    panels_by_code: Mapping[str, pd.DataFrame],
    required_fields: Sequence[str],
    compute_func: Any,
) -> pd.DataFrame:
    """对注册因子逐股票计算因子值，组装 long-format [trade_date, ts_code, factor]。"""
    rows: List[pd.DataFrame] = []
    for code, frame in panels_by_code.items():
        if frame is None or "close" not in getattr(frame, "columns", []):
            continue
        present = set(frame.columns)
        if any(field not in present for field in required_fields):
            continue
        try:
            raw = compute_func(frame)
        except Exception:  # noqa: BLE001 - 单因子异常降级为跳过，不击穿全集
            continue
        if not isinstance(raw, pd.Series):
            try:
                raw = pd.Series(raw, index=frame.index)
            except Exception:  # noqa: BLE001
                continue
        values = pd.to_numeric(raw, errors="coerce").replace([np.inf, -np.inf], np.nan)
        rows.append(
            pd.DataFrame(
                {
                    "trade_date": pd.Index(frame.index, name="trade_date"),
                    "ts_code": str(code),
                    "factor": values.to_numpy(),
                }
            ).dropna(subset=["factor"])
        )
    if not rows:
        return pd.DataFrame(columns=[*_REQUIRED, "factor"])
    return pd.concat(rows, ignore_index=True)


def _split_ic(
    factor_long: pd.DataFrame,
    fwd_long: pd.DataFrame,
    split_date: str,
) -> Tuple[float, float]:
    """分别计算训练段/验证段 RankIC 均值（按 factorevaluation 口径），未切分返回 (nan, nan)。"""
    if not split_date:
        return (float("nan"), float("nan"))
    merged = factor_long.merge(fwd_long, on=["trade_date", "ts_code"], how="inner")
    if merged.empty:
        return (float("nan"), float("nan"))
    train = merged[merged["trade_date"].astype(str) < str(split_date)]
    valid = merged[merged["trade_date"].astype(str) >= str(split_date)]
    from src.core.factors.factor_evaluation import compute_ic_series

    def _mean_rank(df: pd.DataFrame) -> float:
        if df.empty:
            return float("nan")
        s = compute_ic_series(df, "factor", "fwd_return", method="spearman")
        return float(s.mean()) if not s.empty else float("nan")

    return (_mean_rank(train), _mean_rank(valid))


def _judge(
    metric: FactorMetric,
    *,
    min_ic: float,
    min_periods: int,
    split_date: str,
) -> None:
    """就地裁决 metric.verdict / reason / stable。"""
    if metric.n_periods < min_periods:
        metric.verdict = "insufficient"
        metric.reason = f"有效截面期数 {metric.n_periods} < {min_periods}"
        return
    if not np.isfinite(metric.rank_ic_mean) or abs(metric.rank_ic_mean) < min_ic:
        metric.verdict = "weak"
        metric.reason = f"RankIC {metric.rank_ic_mean:+.4f} 未达阈值 {min_ic}"
        return
    if metric.aligned_rank_ic <= 0:
        metric.verdict = "weak"
        metric.reason = "RankIC 与因子声明方向相反"
        return

    # 时间切分稳定性：只有训练/验证 RankIC 同号（且均对齐方向）才判 stable。
    if split_date:
        tr, va = metric.train_rank_ic, metric.valid_rank_ic
        if np.isfinite(tr) and np.isfinite(va):
            sign = 1.0 if metric.direction == "asc" else -1.0
            metric.stable = bool(sign * tr > 0 and sign * va > 0)
            if not metric.stable:
                metric.reason = f"切分不稳定 train={tr:+.4f} valid={va:+.4f}"
        else:
            metric.reason = "切分后某段样本不足，稳定性未确认"
    else:
        metric.stable = True

    metric.verdict = "usable" if metric.stable else "weak"
    if not metric.reason:
        metric.reason = "方向一致且达阈值"


def mine_factors(
    panels_by_code: Mapping[str, pd.DataFrame],
    *,
    periods: Sequence[int] = (1, 5),
    min_ic: float = 0.02,
    min_periods: int = 20,
    min_cross_section: int = 5,
    split_date: str = "",
    library: Optional[Any] = None,
    factor_names: Optional[Sequence[str]] = None,
) -> MiningReport:
    """对注册因子全集做 IC 挖掘并排序。

    Args:
        panels_by_code: 逐股票 OHLCV 时序（index=trade_date）。
        periods: 前瞻收益周期集合（交易日）。
        min_ic: RankIC 绝对值阈值，低于此值判 weak。
        min_periods: 最少有效截面期数，低于此值判 insufficient。
        min_cross_section: 单截面最少股票数（透传给 evaluate_factor 的分组过滤）。
        split_date: 训练/验证切分日期；非空时启用稳定性判定。
        library: 可注入的因子库（默认 ``FactorLibrary``），便于测试隔离。
        factor_names: 限定只评估这些因子名；None 表示全部 cross-section 因子。

    Returns:
        :class:`MiningReport`：含全部因子×周期的评估、榜单与诚实汇总。纯内存，零写入。
    """
    report = MiningReport(split_date=str(split_date or ""))
    periods_tuple = tuple(int(p) for p in periods if int(p) > 0)
    report.periods = periods_tuple
    if not periods_tuple:
        report.errors.append("无有效前瞻周期")
        return report

    close_panel = _build_close_panel(panels_by_code)
    if close_panel.empty or close_panel.shape[1] < 2:
        report.errors.append("close 面板不足（需 ≥2 只股票的 close 序列）")
        return report

    report.codes = int(close_panel.shape[1])
    report.bars = int(close_panel.shape[0])

    try:
        fwd_all = compute_forward_returns(close_panel, periods=periods_tuple)
    except Exception as exc:  # noqa: BLE001
        report.errors.append(f"前瞻收益构造失败: {type(exc).__name__}: {exc}")
        return report

    lib = library or FactorLibrary
    definitions = lib.all()
    if factor_names is not None:
        wanted = set(factor_names)
        definitions = [d for d in definitions if d.name in wanted]

    evaluated = 0
    for definition in definitions:
        # 只评估日线因子：daily_basic/fina 需要本模块未注入的字段。
        if getattr(definition, "data_source", "daily") != "daily":
            report.factors_skipped += 1
            continue
        factor_long = _factor_long_frame(
            definition.name,
            definition.direction,
            panels_by_code,
            tuple(getattr(definition, "required_fields", ("close",))),
            definition.compute_func,
        )
        if factor_long.empty:
            report.factors_skipped += 1
            report.errors.append(f"{definition.name}: 无可用因子值（字段缺失或计算异常）")
            continue

        sign = 1.0 if definition.direction == "asc" else -1.0
        for period in periods_tuple:
            fwd = fwd_all[fwd_all["period"] == period][[* _REQUIRED, "fwd_return"]]
            merged = factor_long.merge(fwd, on=["trade_date", "ts_code"], how="inner")
            metric = FactorMetric(
                name=definition.name,
                period=period,
                direction=definition.direction,
            )
            if merged.empty or merged["trade_date"].nunique() < min_cross_section:
                metric.verdict = "insufficient"
                metric.reason = "与前瞻收益无足够交集"
                report.metrics.append(metric)
                continue
            try:
                res = evaluate_factor(
                    merged,
                    "factor",
                    "fwd_return",
                    n_layers=5,
                )
            except Exception as exc:  # noqa: BLE001
                metric.verdict = "error"
                metric.reason = f"评估异常: {type(exc).__name__}: {exc}"
                report.errors.append(f"{definition.name}/p{period}: {metric.reason}")
                report.metrics.append(metric)
                continue

            ic = res["ic"]
            ric = res["rank_ic"]
            metric.ic_mean = float(ic["ic_mean"])
            metric.rank_ic_mean = float(ric["ic_mean"])
            metric.icir = float(ric["icir"])
            metric.t_stat = float(ric["t_stat"])
            metric.positive_ratio = float(ric["positive_ratio"])
            metric.n_periods = int(ric["n_periods"])
            metric.long_short = float(res["long_short"])
            metric.monotonic = bool(res["monotonic"])
            metric.aligned_rank_ic = sign * metric.rank_ic_mean
            if split_date:
                metric.train_rank_ic, metric.valid_rank_ic = _split_ic(factor_long, fwd, split_date)
            _judge(metric, min_ic=min_ic, min_periods=min_periods, split_date=split_date)
            report.metrics.append(metric)
        evaluated += 1

    report.factors_evaluated = evaluated
    return report


def top_factors(report: MiningReport, *, top_k: int = 5, usable_only: bool = True) -> List[Dict[str, Any]]:
    """返回可直接阅读的 Top 因子字典列表（只读摘要，供报告/人工审阅）。"""
    return [m.to_dict() for m in report.leaderboard(top_k=top_k, usable_only=usable_only)]


__all__ = [
    "FactorMetric",
    "MiningReport",
    "mine_factors",
    "top_factors",
]
