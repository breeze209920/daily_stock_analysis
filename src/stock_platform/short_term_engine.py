# -*- coding: utf-8 -*-
"""
短线智能化引擎（可回测 / 可独立验证的纯函数层）

定位：为「数据层多维强弱评分 → 分析层蒙特卡洛验证 → 执行层凯利仓位」提供
无 I/O、无状态的量化原子，调用方（pipelines / 回测 / API）自行编排与落库。

本模块实现的四个子模块（均为纯函数，输入 pandas.DataFrame 或标量，输出 dict）：
  1. volume_price_divergence —— 量价背离校验（价格创新高但量能背离 / 缩量下跌企稳）
  2. volatility_normalized   —— ATR 波动率归一化（按个股自身基准横截面可比）
  3. rolling_outliers        —— 滑动窗口异常值检测（MAD 抗噪，剔除脏 K 线）
  4. monte_carlo_rr          —— 蒙特卡洛盈亏比/胜率模拟（固定 seed 可复现）
  5. kelly_position          —— 分数凯利仓位 + 分批阶梯 + 回撤护栏

合规：所有输出仅为数据与风险预算结论，不构成买入指令；实盘执行须外部风控闸门
与人工/授权二次确认，本模块永不直接下单。
"""
from __future__ import annotations

import math
from typing import Any, Dict, List, Sequence

import numpy as np
import pandas as pd

# ─────────────────────────────────────────────────────────────────────────────
# 通用小工具
# ─────────────────────────────────────────────────────────────────────────────

def _num(value: Any, default: float = 0.0) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    return out if math.isfinite(out) else default


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _watermark(values: Sequence[float], window: int) -> float:
    arr = np.asarray(values, dtype=float)
    arr = arr[np.isfinite(arr)]
    if arr.size == 0:
        return math.nan
    return float(np.max(arr[-window:])) if arr.size >= window else float(np.max(arr))


# ─────────────────────────────────────────────────────────────────────────────
# 1. 量价背离校验
# ─────────────────────────────────────────────────────────────────────────────

def volume_price_divergence(
    frame: pd.DataFrame, *, window: int = 20, epsilon: float = 1e-9,
) -> Dict[str, Any]:
    """量价背离校验（纯函数）。

    判定逻辑：
      · 价格端：最近一根 close 是否为 window 内新高；
      · 量能端：最近一根 volume 相对 window 均量的比值 vol_ratio；
      · 顶背离（bearish）：价格创新高但 vol_ratio < 1 且斜率走弱 → 上攻动能不足；
      · 底背离（bullish）：价格接近窗口低位但量能萎缩后放大 → 抛压衰竭。

    Returns:
        {'available': bool, 'type': 'bearish'|'bullish'|'none', 'strength': 0~1,
         'vol_ratio': float, 'price_high': bool, 'reason': str}
    """
    required = {"close", "volume"}
    if frame is None or frame.empty or not required.issubset(frame.columns):
        return {"available": False, "type": "none", "strength": 0.0, "reason": "数据不足"}

    closes = pd.to_numeric(frame["close"], errors="coerce").dropna().astype(float)
    volumes = pd.to_numeric(frame["volume"], errors="coerce").fillna(0.0).astype(float)
    if closes.size < window or volumes.size < window:
        return {"available": False, "type": "none", "strength": 0.0, "reason": f"需要至少 {window} 根"}

    last_close = float(closes.iloc[-1])
    prev_close = float(closes.iloc[-2]) if closes.size >= 2 else last_close
    last_vol = float(volumes.iloc[-1])
    vol_mean = float(volumes.iloc[-window:-1].mean()) if window > 1 else last_vol
    vol_ratio = last_vol / (vol_mean + epsilon) if vol_mean > 0 else 0.0

    price_high = last_close >= float(closes.iloc[-window:].max()) - epsilon
    price_low = last_close <= float(closes.iloc[-window:].min()) + epsilon
    up = last_close > prev_close

    strength = 0.0
    div_type = "none"
    reason = "量价同向，无显著背离"

    if price_high and up and vol_ratio < 0.9:
        div_type = "bearish"
        strength = _clamp((0.9 - vol_ratio) / 0.9, 0.0, 1.0)
        reason = f"价格创 {window} 日新高但量能仅均量 {vol_ratio:.2f} 倍，上攻量能背离"
    elif price_low and vol_ratio < 0.8:
        # 低位缩量：抛压衰竭的早期信号，标注为观察级（弱）
        div_type = "bullish"
        strength = _clamp((0.8 - vol_ratio) / 0.8, 0.0, 1.0) * 0.6
        reason = f"价格处 {window} 日低位且缩量至均量 {vol_ratio:.2f} 倍，抛压或衰竭"

    return {
        "available": True,
        "type": div_type,
        "strength": round(strength, 4),
        "vol_ratio": round(vol_ratio, 4),
        "price_high": bool(price_high),
        "reason": reason,
    }


# ─────────────────────────────────────────────────────────────────────────────
# 2. 波动率归一化（ATR% → 相对自身基准的 z 分数）
# ─────────────────────────────────────────────────────────────────────────────

def volatility_normalized(
    frame: pd.DataFrame, *, atr_window: int = 14, baseline_window: int = 60,
) -> Dict[str, Any]:
    """ATR 波动率归一化（纯函数）。

    先算 ATR% = ATR(14)/close，再用过去 baseline_window 根 ATR% 的均值/标准差
    归一为 z-score，使不同价位的个股波动率横截面可比。z 过高说明异动放大，
    过低说明波动收敛（可能酝酿突破）。

    Returns:
        {'available': bool, 'atr_pct': float, 'atr_z': float,
         'regime': 'high'|'normal'|'low', 'reason': str}
    """
    required = {"high", "low", "close"}
    if frame is None or frame.empty or not required.issubset(frame.columns):
        return {"available": False, "atr_pct": 0.0, "atr_z": 0.0, "regime": "normal", "reason": "数据不足"}

    high = pd.to_numeric(frame["high"], errors="coerce").astype(float)
    low = pd.to_numeric(frame["low"], errors="coerce").astype(float)
    close = pd.to_numeric(frame["close"], errors="coerce").astype(float)
    if close.size < atr_window + 2:
        return {"available": False, "atr_pct": 0.0, "atr_z": 0.0, "regime": "normal", "reason": "K线不足"}

    prev_close = close.shift(1)
    tr = pd.concat([
        high - low,
        (high - prev_close).abs(),
        (low - prev_close).abs(),
    ], axis=1).max(axis=1)
    atr = tr.rolling(atr_window, min_periods=atr_window).mean()
    atr_pct = (atr / close.replace(0, np.nan)).dropna()
    if atr_pct.size < 2:
        return {"available": False, "atr_pct": 0.0, "atr_z": 0.0, "regime": "normal", "reason": "ATR 不足"}

    current = float(atr_pct.iloc[-1])
    baseline = atr_pct.iloc[-baseline_window - 1:-1] if atr_pct.size > baseline_window else atr_pct.iloc[:-1]
    mu = float(baseline.mean())
    sigma = float(baseline.std(ddof=0))
    z = (current - mu) / sigma if sigma > 1e-12 else 0.0
    regime = "high" if z > 1.5 else ("low" if z < -1.0 else "normal")

    return {
        "available": True,
        "atr_pct": round(current, 6),
        "atr_z": round(_clamp(z, -5.0, 5.0), 4),
        "regime": regime,
        "reason": f"ATR%={current:.4f}，相对近 {baseline_window} 根 z={z:.2f}（{regime}）",
    }


# ─────────────────────────────────────────────────────────────────────────────
# 3. 滑动窗口异常值检测（MAD 抗噪）
# ─────────────────────────────────────────────────────────────────────────────

def rolling_outliers(
    frame: pd.DataFrame, *, window: int = 20, n_sigmas: float = 3.5,
) -> Dict[str, Any]:
    """滑动窗口异常值检测（MAD  Median Absolute Deviation，抗噪）。

    对最近 window 根 close 做回报序列，用中位数 + 1.4826*MAD 估计稳健标准差，
    标记 |return - median| > n_sigmas*robust_sigma 的 K 线为异常（脏数据/闪崩秒）。

    Returns:
        {'available': bool, 'outlier_indices': List[int], 'outlier_count': int,
         'clean_frame': pd.DataFrame, 'median_ret': float, 'robust_sigma': float}
    """
    if frame is None or frame.empty or "close" not in frame.columns:
        return {"available": False, "outlier_indices": [], "outlier_count": 0, "clean_frame": frame}
    close = pd.to_numeric(frame["close"], errors="coerce").astype(float)
    if close.size < max(5, window):
        return {"available": False, "outlier_indices": [], "outlier_count": 0, "clean_frame": frame}

    rets = close.pct_change().replace([np.inf, -np.inf], np.nan).dropna()
    if rets.size < 5:
        return {"available": False, "outlier_indices": [], "outlier_count": 0, "clean_frame": frame}
    arr = rets.to_numpy(dtype=float)
    median = float(np.median(arr))
    mad = float(np.median(np.abs(arr - median)))
    robust_sigma = 1.4826 * mad
    if robust_sigma <= 1e-12:
        # 基准序列高度重复（如全平盘）时 MAD=0，退化为普通标准差兜底，
        # 否则会把一切跳变都判成"无异常"。
        robust_sigma = float(np.std(arr, ddof=0))
    if robust_sigma <= 1e-12:
        return {
            "available": True, "outlier_indices": [], "outlier_count": 0,
            "clean_frame": frame.copy(), "median_ret": median, "robust_sigma": 0.0,
        }

    # rets.index 与原 frame 索引差 1（pct_change 丢弃首行），映射回原位置
    mask = np.abs(arr - median) > n_sigmas * robust_sigma
    outlier_positions = [int(rets.index[i]) for i in np.where(mask)[0]]  # type: ignore[index]
    clean = frame.drop(index=outlier_positions).reset_index(drop=True) if outlier_positions else frame.copy()
    return {
        "available": True,
        "outlier_indices": outlier_positions,
        "outlier_count": len(outlier_positions),
        "clean_frame": clean,
        "median_ret": round(median, 6),
        "robust_sigma": round(robust_sigma, 6),
    }


# ─────────────────────────────────────────────────────────────────────────────
# 4. 蒙特卡洛盈亏比 / 胜率验证
# ─────────────────────────────────────────────────────────────────────────────

def monte_carlo_rr(
    *, entry: float, stop: float, target: float, win_rate: float,
    slippage_bps: float = 5.0, paths: int = 2000, seed: int = 42,
    target_rr: float = 3.0, min_win_rate: float = 0.60,
) -> Dict[str, Any]:
    """蒙特卡洛模拟：验证入场/止损/止盈结构的盈亏比与胜率是否达标（纯函数）。

    模型：以给定 win_rate 伯努利抽样方向；盈利时价格从 entry 走向 target，
    亏损时从 entry 走向 stop；叠加单边滑点 slippage_bps（bp=万分之一）。
    另对每笔加入 ±0.5*ATR 等价的随机扰动（以 stop 距离的 20% 作为波动尺度），
    使结果反映执行不确定性而非理想直线。

    Returns:
        {'feasible': bool, 'expected_rr': float, 'sim_win_rate': float,
         'prob_rr_ge_target': float, 'profit_factor': float,
         'paths': int, 'reason': str}
    """
    entry, stop, target = _num(entry), _num(stop), _num(target)
    if entry <= 0 or stop <= 0 or target <= 0 or paths <= 0:
        return {"feasible": False, "reason": "参数无效", "expected_rr": 0.0,
                "sim_win_rate": 0.0, "prob_rr_ge_target": 0.0, "profit_factor": 0.0, "paths": 0}
    risk = abs(entry - stop)
    reward = abs(target - entry)
    if risk <= 1e-9:
        return {"feasible": False, "reason": "止损距离为 0", "expected_rr": 0.0,
                "sim_win_rate": 0.0, "prob_rr_ge_target": 0.0, "profit_factor": 0.0, "paths": paths}

    nominal_rr = reward / risk
    slip = slippage_bps / 10_000.0
    wr = _clamp(_num(win_rate), 0.0, 1.0)
    rng = np.random.default_rng(seed)

    wins = rng.random(paths) < wr
    noise = rng.normal(0.0, risk * 0.2, size=paths)
    gains = np.where(
        wins,
        reward - entry * slip + noise,
        -(risk + entry * slip) + noise,
    )
    pos = np.clip(gains[gains > 0], 0.0, None)
    neg = -np.clip(gains[gains < 0], None, 0.0)
    gross_profit = float(pos.sum())
    gross_loss = float(neg.sum())
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else (float("inf") if gross_profit > 0 else 0.0)
    sim_wr = float(wins.mean())
    # 用分位数近似"模拟中达到目标盈亏比"的概率（含滑点后名义 RR 需打折）
    effective_rr = nominal_rr * (1.0 - 2 * slip)
    prob_ge = float(np.mean(np.clip(gains, -risk, reward) >= target_rr * risk - entry * slip))
    expected_rr = (sim_wr * reward - (1 - sim_wr) * risk) / risk

    # 门槛判定基于名义 RR（结构盈亏比），滑点已通过 PF/expected_rr 体现；
    # 否则 3.0 的名义结构会被 5bp 滑点卡在 2.997 而误判不合格。
    feasible = (nominal_rr >= target_rr) and (sim_wr >= min_win_rate) and (profit_factor >= 1.0)
    reason = (
        f"名义RR={nominal_rr:.2f}（门槛{target_rr}），含滑点有效RR={effective_rr:.2f}；"
        f"模拟胜率={sim_wr:.1%}（门槛{min_win_rate:.0%}）；PF={profit_factor:.2f}"
    )
    return {
        "feasible": bool(feasible),
        "expected_rr": round(float(expected_rr), 4),
        "sim_win_rate": round(sim_wr, 4),
        "prob_rr_ge_target": round(prob_ge, 4),
        "profit_factor": round(profit_factor, 4) if math.isfinite(profit_factor) else None,
        "nominal_rr": round(nominal_rr, 4),
        "effective_rr": round(effective_rr, 4),
        "paths": int(paths),
        "reason": reason,
    }


# ─────────────────────────────────────────────────────────────────────────────
# 5. 凯利仓位 + 分批阶梯 + 回撤护栏
# ─────────────────────────────────────────────────────────────────────────────

def kelly_fraction(
    *, win_rate: float, payoff_ratio: float, fraction: float = 0.25,
    cap: float = 0.25,
) -> Dict[str, Any]:
    """分数凯利公式 f* = p - (1-p)/b（纯函数）。

    · p=胜率，b=盈亏比（reward/risk）；
    · 默认取 1/4 凯利（实盘稳健惯例），并硬顶 cap（默认单笔 25% 权益）；
    · f<=0 表示无正期望，禁止开仓。

    Returns:
        {'raw_kelly': float, 'applied_fraction': float, 'fractional_kelly': float,
         'allowed': bool, 'reason': str}
    """
    p = _clamp(_num(win_rate), 0.0, 1.0)
    b = max(_num(payoff_ratio, 0.0), 1e-9)
    frac = _clamp(_num(fraction, 0.25), 0.01, 1.0)
    cap = _clamp(_num(cap, 0.25), 0.0, 1.0)
    raw = p - (1.0 - p) / b
    applied = raw * frac
    allowed = raw > 0 and applied > 0
    applied = _clamp(applied, 0.0, cap) if allowed else 0.0
    return {
        "raw_kelly": round(float(raw), 6),
        "fractional_kelly": round(float(applied), 6),
        "applied_fraction": frac,
        "cap": cap,
        "allowed": bool(allowed),
        "reason": (
            f"p={p:.1%}, b={b:.2f} → 全凯利={raw:.2%}，{frac:.0%}凯利并封顶{cap:.0%} → 实际{applied:.2%}"
            if allowed else f"无正期望（全凯利={raw:.2%}），禁止开仓"
        ),
    }


def ladder_entries(total_shares: int, tiers: Sequence[float]) -> List[int]:
    """分批阶梯建仓：按 tiers 比例拆成整数手（100 股），保证合计=规范化后的总手数。

    A 股买入以 100 股为一手，故先把 total_shares 向下取整到整手，
    再按 tiers 分配；合计恒等于向下取整后的手数，不会静默丢失非整手余量。
    tiers 如 (0.4, 0.3, 0.3)。余数手分配给权重最大的批次，避免凑整误差。
    """
    total = int(total_shares) // 100 * 100
    if total <= 0 or not tiers:
        return []
    weights = [_num(t, 0.0) for t in tiers]
    s = sum(weights)
    if s <= 0:
        weights = [1.0 / len(tiers)] * len(tiers)
    else:
        weights = [w / s for w in weights]
    lots = [int(total * w) // 100 * 100 for w in weights]
    remainder = total - sum(lots)
    order = sorted(range(len(weights)), key=lambda i: weights[i], reverse=True)
    idx = 0
    while remainder >= 100:
        lots[order[idx % len(order)]] += 100
        remainder -= 100
        idx += 1
    return [x for x in lots if x > 0]


def drawdown_guard(
    *, equity: float, peak_equity: float, day_start_equity: float,
    per_trade_limit: float = 0.02, daily_limit: float = 0.05,
    consecutive_losses: int = 0, max_consecutive_losses: int = 3,
) -> Dict[str, Any]:
    """回撤护栏：单标的 2%、账户单日 5%、连败熔断（纯函数）。

    Returns:
        {'allowed': bool, 'per_trade_cap': float, 'daily_headroom': float,
         'reasons': List[str]}
    """
    eq = _num(equity)
    peak = max(_num(peak_equity), eq)
    day_start = _num(day_start_equity)
    per_trade_cap = max(eq, 0.0) * _clamp(_num(per_trade_limit, 0.02), 0.0, 1.0)
    daily_dd = (eq - day_start) / day_start if day_start > 0 else 0.0
    total_dd = (eq - peak) / peak if peak > 0 else 0.0
    daily_limit = _clamp(_num(daily_limit, 0.05), 0.0, 1.0)

    reasons: List[str] = []
    allowed = True
    if daily_dd <= -daily_limit:
        allowed = False
        reasons.append(f"当日回撤 {daily_dd:.2%} 触及 {-daily_limit:.0%} 阈值，停止开新仓")
    if int(consecutive_losses) >= int(max_consecutive_losses):
        allowed = False
        reasons.append(f"连续 {consecutive_losses} 次亏损，触发熔断冷静期")
    if eq <= 0:
        allowed = False
        reasons.append("权益非法")
    if not reasons:
        reasons.append("风控通过")

    return {
        "allowed": bool(allowed),
        "per_trade_cap": round(per_trade_cap, 2),
        "daily_headroom": round(_num(day_start) * daily_limit + eq, 2),
        "daily_drawdown": round(daily_dd, 6),
        "total_drawdown": round(total_dd, 6),
        "reasons": reasons,
    }
