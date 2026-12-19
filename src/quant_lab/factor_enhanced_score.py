# -*- coding: utf-8 -*-
"""因子增强评分（Factor-Enhanced Score）——提升"分数本身的预测力"。

背景与动机
----------
前几轮证明：在现有四维**规则打分**上微调权重比例，影子 A/B 全部落在噪声内
（``factor_shadow_verdict`` 判 no-go）。根因不是权重比例，而是四维分本身是粗粒度
离散规则（``score += 12 if close>ma20 else -12``），信息粒度太粗、真实 IC 弱。

``factor_miner`` 挖出的 usable 因子是**连续值**，其中 ``volatility_60d`` 的 RankIC
高达 0.20（t≈-4.6）。本模块把有效因子的连续值做横截面 rank 标准化后等权合成一个
"增强分"，与现有四维分做**同口径真实收益对照**，并用时间外切分验证不是过拟合。

设计红线（与 quant_lab 护栏一致）
--------------------------------
- **纯计算、零 I/O**：只消费注入的面板数据与因子榜，不取数、不落库、不写文件、不注册路由。
- **不改生产**：不 import ``save_weights``、不提供 apply 入口、不碰 ``strength_weights.json``、
  不改决策信号 score/action；产出仅作研究与人工审阅。
- **防过拟合**：因子榜来自 ``factor_miner``（自身含训练/验证切分纪律，只收 usable 因子）；
  对照额外做时间外切分，训练/验证 RankIC 同号才算稳定。
- **方向对齐**：按因子声明方向把连续值翻成"越大越好"，再取横截面 rank，让不同量纲可比。
- **诚实降级**：因子值缺失/榜单为空/样本不足一律返回不可用，绝不臆造 IC。

参考：Kakushadze (2015) Alpha101；横截面 rank 标准化是因子合成的常规做法。
"""
from __future__ import annotations

from typing import Any, Dict, List, Mapping, Optional, Sequence

import numpy as np
import pandas as pd

from src.quant_lab.feedback import rank_ic
from src.quant_lab.factor_miner import _build_close_panel, _factor_long_frame

# 裁决阈值：增强分 IC 需显著高于四维分，且时间外方向一致。
MIN_IC_GAIN = 0.05
MIN_RANK_IC = 0.10
MIN_SAMPLES = 100


def build_enhanced_scores(
    panels_by_code: Mapping[str, pd.DataFrame],
    board: Sequence[Mapping[str, Any]],
    *,
    library: Optional[Any] = None,
    max_factors: int = 20,
) -> Dict[str, Any]:
    """用因子榜的 usable 因子构造横截面 rank 增强分。

    Args:
        panels_by_code: 逐股票 OHLCV 面板（index=date，列含 close 及因子所需字段）。
            注意：因子库按 ``vol`` 命名成交量，调用方需保证列名匹配（见 ``_factor_long_frame``）。
        board: ``top_factors(..., usable_only=True)`` 返回的因子字典列表，
            每项含 ``name`` / ``direction``。
        library: 可注入的因子库（默认 FactorLibrary），便于测试隔离。
        max_factors: 最多参与合成的因子数。

    Returns:
        dict: ``available`` / ``scores``（长表 DataFrame: trade_date, ts_code, enhanced）/
        ``factors``（实际参与合成的因子名）/ ``reason``。
    """
    if library is None:
        from src.nodes.backtest_engine.factor_selection.factor_library import FactorLibrary

        library = FactorLibrary

    frames: List[pd.DataFrame] = []
    used: List[str] = []
    for item in board or []:
        if len(used) >= max(1, int(max_factors)):
            break
        if not isinstance(item, Mapping):
            continue
        name = str(item.get("name") or "")
        direction = str(item.get("direction") or "asc")
        if not name:
            continue
        definition = library.get(name) if hasattr(library, "get") else None
        if definition is None:
            continue
        required = list(getattr(definition, "required_fields", []) or [])
        compute = getattr(definition, "compute_func", None)
        if compute is None:
            continue
        long = _factor_long_frame(name, direction, panels_by_code, required, compute)
        if long.empty:
            continue
        long = long.copy()
        long["trade_date"] = long["trade_date"].astype(str)
        rank_col = "r_" + name
        # 先按声明方向对齐整列（desc 取负），再按交易日做横截面 rank(pct)。
        sign = -1.0 if str(direction).lower() == "desc" else 1.0
        aligned = pd.to_numeric(long["factor"], errors="coerce").replace(
            [np.inf, -np.inf], np.nan
        ) * sign
        long[rank_col] = aligned.groupby(long["trade_date"]).rank(pct=True)
        frames.append(long[["trade_date", "ts_code", rank_col]].dropna(subset=[rank_col]))
        used.append(name)

    if not frames:
        return {
            "available": False,
            "scores": pd.DataFrame(columns=["trade_date", "ts_code", "enhanced"]),
            "factors": [],
            "reason": "没有可用因子的因子值",
        }

    merged = frames[0]
    for frame in frames[1:]:
        merged = pd.merge(merged, frame, on=["trade_date", "ts_code"], how="inner")
    rank_cols = [c for c in merged.columns if c.startswith("r_")]
    merged["enhanced"] = merged[rank_cols].mean(axis=1)
    result = merged[["trade_date", "ts_code", "enhanced"]].dropna(subset=["enhanced"]).copy()
    if result.empty:
        return {
            "available": False,
            "scores": result,
            "factors": used,
            "reason": "合成后无有效样本",
        }
    return {
        "available": True,
        "scores": result.reset_index(drop=True),
        "factors": used,
        "reason": "",
    }


def build_four_dimension_scores(
    panels_by_code: Mapping[str, pd.DataFrame],
    weights: Optional[Mapping[str, float]] = None,
    *,
    step: int = 2,
    horizon: int = 5,
) -> pd.DataFrame:
    """用现有四维分构造同口径对照长表（trade_date, ts_code, four_dim）。

    复用 ``strength.dimension_scores`` + ``composite``；纯计算，不改生产权重。
    """
    from src.quant_lab.strength import composite, dimension_scores, load_weights

    effective = dict(weights) if weights is not None else load_weights()
    rows: List[Dict[str, Any]] = []
    for code, raw_frame in panels_by_code.items():
        # dimension_scores 读 "volume" 列；因子面板可能按 Alpha101 口径命名为 "vol"。
        frame = raw_frame
        if "volume" not in frame.columns and "vol" in frame.columns:
            frame = frame.rename(columns={"vol": "volume"})
        close = pd.to_numeric(frame["close"], errors="coerce")
        for i in range(30, len(frame) - horizon, max(1, int(step))):
            scores = dimension_scores(frame.iloc[: i + 1])
            if not scores.get("available"):
                continue
            base = float(close.iloc[i])
            if not np.isfinite(base) or base <= 0:
                continue
            total = composite(scores["dimensions"], effective)["score"]
            rows.append(
                {
                    "trade_date": str(frame.index[i]),
                    "ts_code": str(code),
                    "four_dim": float(total),
                }
            )
    return pd.DataFrame(rows)


def _forward_returns(
    panels_by_code: Mapping[str, pd.DataFrame], period: int
) -> pd.DataFrame:
    """复用 factor_evaluation 的前瞻收益构造（仅事后评估）。"""
    from src.core.factors.factor_evaluation import compute_forward_returns

    close_panel = _build_close_panel(panels_by_code)
    fwd = compute_forward_returns(close_panel, periods=(int(period),))
    out = fwd[fwd["period"] == int(period)][["trade_date", "ts_code", "fwd_return"]].copy()
    out["trade_date"] = out["trade_date"].astype(str)
    return out


def compare_scores(
    enhanced: pd.DataFrame,
    four_dim: pd.DataFrame,
    fwd: pd.DataFrame,
    *,
    split_date: str = "",
    min_samples: int = MIN_SAMPLES,
) -> Dict[str, Any]:
    """同口径对照增强分与四维分的真实收益 RankIC，并做时间外切分验证。

    三者都是长表：enhanced[trade_date,ts_code,enhanced]、
    four_dim[trade_date,ts_code,four_dim]、fwd[trade_date,ts_code,fwd_return]。
    """
    result: Dict[str, Any] = {
        "available": False,
        "enhanced_ic": None,
        "four_dim_ic": None,
        "ic_gain": None,
        "samples": 0,
        "split_date": str(split_date or ""),
        "train": {},
        "valid": {},
        "reason": "",
    }
    if enhanced is None or enhanced.empty or four_dim is None or four_dim.empty:
        result["reason"] = "增强分或四维分为空"
        return result

    merged = pd.merge(enhanced, four_dim, on=["trade_date", "ts_code"], how="inner")
    merged = pd.merge(merged, fwd, on=["trade_date", "ts_code"], how="inner")
    merged = merged.dropna(subset=["enhanced", "four_dim", "fwd_return"])
    n = len(merged)
    result["samples"] = n
    if n < max(3, int(min_samples)):
        result["reason"] = f"共同样本 {n} < {min_samples}"
        return result

    eic = rank_ic(merged["enhanced"].tolist(), merged["fwd_return"].tolist())
    fic = rank_ic(merged["four_dim"].tolist(), merged["fwd_return"].tolist())
    if eic is None or fic is None:
        result["reason"] = "RankIC 无法计算（常量输入或样本不足）"
        return result

    result["enhanced_ic"] = round(float(eic), 4)
    result["four_dim_ic"] = round(float(fic), 4)
    result["ic_gain"] = round(float(eic - fic), 4)
    result["available"] = True

    if split_date:
        for label, mask in (
            ("train", merged["trade_date"] < str(split_date)),
            ("valid", merged["trade_date"] >= str(split_date)),
        ):
            sub = merged[mask]
            e = rank_ic(sub["enhanced"].tolist(), sub["fwd_return"].tolist())
            f = rank_ic(sub["four_dim"].tolist(), sub["fwd_return"].tolist())
            result[label] = {
                "samples": int(len(sub)),
                "enhanced_ic": round(float(e), 4) if e is not None else None,
                "four_dim_ic": round(float(f), 4) if f is not None else None,
            }
    return result


def enhanced_score_verdict(
    comparison: Mapping[str, Any],
    *,
    min_ic_gain: float = MIN_IC_GAIN,
    min_rank_ic: float = MIN_RANK_IC,
) -> Dict[str, Any]:
    """把对照结果翻译成治理三档：go / watch / no-go。

    - go    : 增强分 IC 达门槛、相对四维分增益达门槛、且时间外方向一致；
    - watch : 增益不足或样本不够，但方向未明确反向；
    - no-go : 增强分 IC 不达门槛或时间外方向反号。
    """
    if not comparison.get("available"):
        level = "watch"
        reasons = [str(comparison.get("reason") or "对照不可用")]
    else:
        eic = float(comparison.get("enhanced_ic") or 0.0)
        gain = float(comparison.get("ic_gain") or 0.0)
        train = comparison.get("train") or {}
        valid = comparison.get("valid") or {}
        tr = train.get("enhanced_ic")
        va = valid.get("enhanced_ic")
        sign_ok = (
            tr is not None
            and va is not None
            and float(tr) > 0
            and float(va) > 0
        )
        reasons = [
            f"增强分 RankIC={eic:+.4f}（门槛 {min_rank_ic}）",
            f"相对四维分增益={gain:+.4f}（门槛 {min_ic_gain}）",
        ]
        if tr is not None and va is not None:
            reasons.append(f"时间外 train={float(tr):+.4f} valid={float(va):+.4f}")
        # 时间外反号是一票否决（无论整体 IC 多高）——这是防过拟合的核心纪律。
        out_of_sample_flip = (
            tr is not None and va is not None and float(tr) * float(va) <= 0
        )
        if out_of_sample_flip:
            reasons.append("时间外训练/验证反号，判定不稳定")
        if out_of_sample_flip or eic < 0 or (gain < 0 and eic < min_rank_ic):
            level = "no-go"
        elif eic >= min_rank_ic and gain >= min_ic_gain and sign_ok:
            level = "go"
        else:
            level = "watch"
    return {
        "level": level,
        "reasons": reasons,
        "weights_written": False,
        "production_weights_untouched": True,
        "readonly": True,
        "note": "增强分仅为研究候选，是否替换生产评分须人工治理决策；本模块无 apply 入口。",
    }


__all__ = [
    "build_enhanced_scores",
    "build_four_dimension_scores",
    "compare_scores",
    "enhanced_score_verdict",
]
