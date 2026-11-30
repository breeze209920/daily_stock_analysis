# -*- coding: utf-8 -*-
"""
Kronos 预测区间宽度离线标定（方案 B）

背景
    个股层面的区间覆盖率离散极大：实测 20 只票覆盖 70.8%~100%，而名义值应为 86%。
    该离散无法用波动率充分解释（拟合 R² 仅 0.693），强行按波动率调倍数会在
    另一端造成伤害，因此需要「个股级」的宽度校正。

方法与关键教训（务必保留此说明）
    上一轮曾按「理论项倍数 k」标定，忽略了实际实现是
        width = max(样本经验分位, 理论兜底 × k)
    收窄理论项去精确匹配分位数，反而拆掉了它对 sample_count=3 时样本分位过窄的
    保护作用，导致 6 只低波动标的覆盖率下降（最差 -16.7pp），方案被实测否决。

    本脚本改为直接标定【最终区间半宽】的校正倍数，与「区间怎么算」正交：
        need       = |actual_close − pred_close|      达成覆盖所需的半宽
        have       = upper_bound − pred_close          当前实现给出的半宽
        correction = quantile(need / have, 86)
    区间乘以 correction 后，约 86% 的观测满足 need ≤ have × correction，
    即覆盖率对齐名义值；即便后续区间算法变更，该倍数依然有效。

实测结论（2026-09，20 只票 / 900 观测，同一批观测对比两种模式）
    in-sample 上两种模式都能把偏差从 5.26 压到 2.23 —— 但这只是过拟合的表象。
    时间外推留出验证（用较早走查点标定 → 在较新走查点验证，与线上真实用法一致）：
        对称模式（可放宽可收窄）  mean_cov86 85.5% → 85.0%，偏差 8.33 → 9.16，2 改善 / 4 恶化 → 未通过
        非对称模式（只放宽不收窄）mean_cov86 85.5% → 86.9%，偏差 8.33 → 7.79，2 改善 / 0 恶化 → 通过
    关键教训：① 任何「自适应」都必须做时间外推验证，in-sample 指标会系统性高估；
              ② 残差分布在时间上非平稳，收窄是主要伤害来源，故默认采用非对称模式。

安全措施
    - 最小样本门槛 MIN_SAMPLES：不足则退回 1.0（等价于不校正）
    - 向 1.0 收缩（SHRINKAGE）：抑制小样本过拟合
    - 限幅 CLIP：避免极端倍数把区间拉爆
    - 非对称（默认）：只放宽不收窄，规避欠覆盖
    - 双重留出验证：时间外推（主）+ 跨股票（补充）
    - 默认 dry-run 只打印报告，必须显式 --write 才会落盘
    - 落盘使用 tmp + os.replace 原子替换（照 weight_calibration_service 的既有范式）

用法
    python scripts/calibrate_kronos_bands.py                          # 默认池，dry-run
    python scripts/calibrate_kronos_bands.py --codes 000980,600519    # 指定标的
    python scripts/calibrate_kronos_bands.py --max-steps 15 --holdout # 含双重留出验证
    python scripts/calibrate_kronos_bands.py --holdout --write        # 验证通过后落盘
    python scripts/calibrate_kronos_bands.py --symmetric              # 对照：对称模式（不推荐）
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import time
from typing import Any, Dict, List, Optional, Sequence

import numpy as np
import pandas as pd

# 允许以 `python scripts/xxx.py` 直接运行时找到 src 包
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from src.services.kronos.service import (  # noqa: E402
    _build_confidence_bands,
    _calibrate_prediction_path,
    _ewma_volatility,
    _infer_prediction_direction,
    _make_trading_timestamps,
    _prepare_history_df,
    forecast_service,
    resolve_market_for_timestamps,
)

try:  # 质量校验为可选依赖，缺失时共识度退化为中性 50
    from src.services.kronos.quality import analyze_prediction_quality
except Exception:  # pragma: no cover  # noqa: BLE001 - CLI/CI 脚本有意 print 或探测降级（审计 H3 第九批）
    analyze_prediction_quality = None  # type: ignore[assignment]


# ── 标定参数 ────────────────────────────────────────────────────────────────
NOMINAL_86 = 86.0        # 名义覆盖率（%），标定目标
MIN_SAMPLES = 12         # 单只股票最少观测数，不足则退回 1.0
SHRINKAGE = 12.0         # 向 1.0 收缩的强度：k = 1 + (raw-1)*n/(n+SHRINKAGE)
CLIP_LOW, CLIP_HIGH = 0.6, 3.0
DEFAULT_OUT = "data/kronos_band_calibration.json"
CALIB_VERSION = 1
# 非对称模式（默认开启）：只允许放宽（k >= 1.0）不允许收窄。
# 依据（2026-09 实测，20 只票 / 900 观测，同一批观测对比）：
#   对称模式  时间外推 mean_cov86 85.5% → 85.0%，偏差 8.33 → 9.16，2 改善 / 4 恶化 → 未通过
#   非对称模式 时间外推 mean_cov86 85.5% → 86.9%，偏差 8.33 → 7.79，2 改善 / 0 恶化 → 通过
# 原因：收窄是主要伤害来源（训练期残差偏小 → 收窄 → 测试期欠覆盖）；放宽仅牺牲区间紧凑度。
# 另注：非对称下「跨股票」验证会自然退化为恒等映射（训练集整体偏保守 → k<1 被钳到 1.0），
# 因此不可能因迁移而恶化，这是刻意的安全设计。
ASYMMETRIC = True

# 严格门槛（可选，默认关闭）：仅当某标的自身的 86% 区间覆盖率「显著低于」名义值
# 时才允许放宽它的区间。设为 0 表示关闭（逐股一律标定）。
#
# 实测结论（2026-09，150 只等间隔样本 / 6750 观测，时间外推验证）：
#   非对称 + 无门槛  delta +0.5pp，12 改善 / 0 恶化，improved=false
#   非对称 + 门槛78  delta +0.3pp， 8 改善 / 0 恶化，improved=false
# 门槛把影响面从 51 只压缩到 13 只，收益反而更小，因此默认关闭。
# 更本质的发现：当样本基线覆盖率已过覆盖（该次为 87.9% > 名义 86%）时，
# 任何「单向放宽」的校正都不可能在平均绝对偏差上取得改善——这是逻辑必然，
# 而非参数问题。三次大样本基线在 85.7%~87.9% 间波动，故本方案属于
# 「低收益、低风险」的定向修复，不宜期待整体精度提升。
DEFAULT_GATE_COV86 = 0.0

# 默认股票池：覆盖大盘蓝筹 / 创业板 / 科创板 / 低价股 / 中小盘
DEFAULT_CODES = [
    "000980", "300750", "300124", "300059", "601899", "688981", "688111",
    "002714", "002230", "002415", "002594", "600030", "600276", "000001",
    "600519", "000858", "601318", "600036", "601880", "000825",
]


# ── 走查观测采集 ────────────────────────────────────────────────────────────

def collect_observations(
    code: str,
    *,
    lookback: int,
    pred_len: int,
    max_steps: int,
    stride: int,
    model_type: str,
    temperature: float,
    top_p: float,
    sample_count: int,
    verbose: bool = False,
) -> List[Dict[str, Any]]:
    """对单只股票做走查，返回逐 (走查点 × horizon) 的区间观测。

    完全复刻线上 forecast_klines 的区间生成口径：
      推理 → 路径共识校准 → 逐根 _build_confidence_bands（用该 horizon 的样本列）
    """
    df, _src = _prepare_history_df(code, lookback=lookback + pred_len * max_steps + 60)
    if df is None or df.empty or len(df) < 40:
        return []

    market = resolve_market_for_timestamps(code)
    if not forecast_service._lazy_load(model_type):
        raise RuntimeError("Kronos 依赖未满足（需 torch），无法执行离线标定")

    observations: List[Dict[str, Any]] = []

    for step in range(max_steps):
        cut = len(df) - pred_len - step * stride
        if cut < 20:
            break
        history = df.iloc[max(0, cut - lookback):cut].reset_index(drop=True)
        actual = df.iloc[cut:cut + pred_len].reset_index(drop=True)
        if len(actual) < pred_len or len(history) < 20:
            continue

        last_close = float(history["close"].iloc[-1])
        if not np.isfinite(last_close) or last_close <= 0:
            continue
        y_ts = _make_trading_timestamps(
            pd.Timestamp(history["timestamps"].iloc[-1]), pred_len, market=market
        )

        feat_cols = ["open", "high", "low", "close"]
        if "volume" in history.columns:
            feat_cols.append("volume")
        try:
            with forecast_service._lock:
                unc = forecast_service._predictor.predict_with_uncertainty(
                    df=history[feat_cols].copy(),
                    x_timestamp=history["timestamps"],
                    y_timestamp=pd.Series(y_ts),
                    pred_len=len(y_ts),
                    T=temperature,
                    top_p=top_p,
                    sample_count=sample_count,
                    verbose=False,
                )
            raw = unc["point"].copy()
            samples = unc["samples"]
        except Exception as exc:  # noqa: BLE001
            if verbose:
                print(f"    [warn] {code} step{step} 推理失败: {exc}")
            break

        ewma = float(_ewma_volatility(history["close"]))
        if not np.isfinite(ewma) or ewma <= 0:
            continue

        # 路径共识校准（与线上一致：先校准点估计，再基于校准后价格生成区间）
        raw_closes = raw["close"].to_numpy(dtype=float)
        change_pct = (raw_closes[-1] / last_close - 1.0) * 100.0
        up_ratio = float((raw["close"].to_numpy() >= raw["open"].to_numpy()).mean() * 100.0)
        direction, confidence = _infer_prediction_direction(change_pct, up_ratio, None)
        consensus = 50.0
        if analyze_prediction_quality is not None:
            try:
                q = analyze_prediction_quality(
                    df=history, kronos_direction=direction, kronos_confidence=confidence,
                    pred_len=pred_len, dispersion_pct=None, ewma_vol=ewma,
                )
                consensus = float(getattr(q, "consensus_score", 50.0) or 50.0)
            except Exception:  # noqa: BLE001
                pass

        cal, _factor = _calibrate_prediction_path(
            pred_df=raw, last_close=last_close, ewma_vol=ewma,
            historical_closes=history["close"], consensus_score=consensus,
        )
        cal_closes = cal["close"].to_numpy(dtype=float)
        actual_closes = actual["close"].to_numpy(dtype=float)

        for h in range(pred_len):
            point = float(cal_closes[h])
            act = float(actual_closes[h])
            if not (np.isfinite(point) and np.isfinite(act)) or point <= 0:
                continue
            sc = samples[:, h, 3] if h < samples.shape[1] else None
            try:
                upper, _lower, _u95, _l95 = _build_confidence_bands(
                    point_close=point, days_ahead=h + 1, ewma_vol=ewma,
                    sample_std_pct=None, samples_close=sc,
                )
            except Exception:  # noqa: BLE001
                continue
            have = float(upper) - point
            need = abs(act - point)
            if not np.isfinite(have) or have <= 0:
                continue
            observations.append({
                "code": code, "step": step, "horizon": h + 1, "ewma": ewma,
                "point": point, "actual": act, "have": have, "need": need,
                "consensus": consensus,
            })

    return observations


# ── 标定与评估 ──────────────────────────────────────────────────────────────

def raw_correction(obs: Sequence[Dict[str, Any]], nominal: float = NOMINAL_86) -> Optional[float]:
    """原始校正倍数 = quantile(need / have, nominal)。样本不足返回 None。"""
    ratios = [o["need"] / o["have"] for o in obs if o["have"] > 0]
    if len(ratios) < MIN_SAMPLES:
        return None
    return float(np.percentile(np.asarray(ratios, dtype=float), nominal))


def finalize_correction(raw: Optional[float], n: int, asymmetric: Optional[bool] = None) -> float:
    """收缩 + 限幅，得到可落盘的最终倍数。

    非对称模式（k >= 1.0）只放宽不收窄：留出验证表明收窄会带来欠覆盖风险，
    而放宽仅牺牲区间紧凑度，属于更安全的偏向。
    ``asymmetric`` 缺省时取全局 ASYMMETRIC。
    """
    if raw is None:
        return 1.0
    asym = ASYMMETRIC if asymmetric is None else bool(asymmetric)
    shrunk = 1.0 + (raw - 1.0) * (n / (n + SHRINKAGE))
    k = float(max(CLIP_LOW, min(CLIP_HIGH, shrunk)))
    if asym:
        k = max(1.0, k)
    return k


def coverage(obs: Sequence[Dict[str, Any]], k: float) -> float:
    """给定校正倍数下的 86% 区间实际覆盖率（%）。"""
    if not obs:
        return float("nan")
    hit = sum(1 for o in obs if o["need"] <= o["have"] * k)
    return 100.0 * hit / len(obs)


def estimate_for(obs: Sequence[Dict[str, Any]], gate_cov86: Optional[float] = None) -> Dict[str, Any]:
    """对单只股票的观测做标定（含严格门槛）。

    门槛语义：只有当该股自身的 86% 区间覆盖率低于 gate_cov86 时才放宽，
    否则写回 1.0（不校正）。用于过滤「边缘欠覆盖」标的——它们的欠覆盖幅度小、
    在时间外推中容易反转，放宽后反而把区间推成过覆盖。
    """
    n = len(obs)
    cov_before = coverage(obs, 1.0)
    raw = raw_correction(obs)
    gate = DEFAULT_GATE_COV86 if gate_cov86 is None else float(gate_cov86)

    gated = False
    if raw is not None and gate > 0 and cov_before >= gate:
        gated = True
        raw = None

    k = finalize_correction(raw, n)
    return {
        "samples": n,
        "raw_correction": round(raw, 3) if raw is not None else None,
        "k_correction": round(k, 3),
        "cov86_before": round(cov_before, 1),
        "cov86_after": round(coverage(obs, k), 1),
        "ewma_median_pct": round(float(np.median([o["ewma"] for o in obs])) * 100, 2) if n else None,
        "gated": gated,
    }


def temporal_holdout(
    obs_by_code: Dict[str, List[Dict[str, Any]]],
    train_ratio: float = 0.6,
    asymmetric: Optional[bool] = None,
    gate_cov86: Optional[float] = None,
) -> Dict[str, Any]:
    """时间外推留出验证（主验证）：用较早的走查点标定，在较新的走查点上验证。

    这是与真实使用场景一致的验证方式——线上只能拿「截止昨日」的历史标定倍数，
    再用于「明日之后」的预测。若此处不改善，说明该倍数不能外推，不应上线。

    走查点 step=0 最新、step 越大越久远，因此按 step 降序排列即时间升序。
    """
    rows: List[Dict[str, Any]] = []
    for code, obs in obs_by_code.items():
        ordered = sorted(obs, key=lambda o: -int(o.get("step", 0)))
        n = len(ordered)
        if n < MIN_SAMPLES * 2:
            continue
        split = max(MIN_SAMPLES, int(n * train_ratio))
        if split >= n:
            continue
        train, test = ordered[:split], ordered[split:]
        k_raw = raw_correction(train)
        gate = DEFAULT_GATE_COV86 if gate_cov86 is None else float(gate_cov86)
        if k_raw is not None and gate > 0 and coverage(train, 1.0) >= gate:
            k_raw = None   # 门槛拦下：训练期覆盖未显著不足
        k = finalize_correction(k_raw, len(train), asymmetric)
        before = coverage(test, 1.0)
        after = coverage(test, k)
        rows.append({
            "code": code, "train": len(train), "test": len(test),
            "k": round(k, 3), "before": round(before, 1), "after": round(after, 1),
            "delta_pp": round(after - before, 1),
        })

    if not rows:
        return {"stocks": 0, "note": "样本不足以执行时间留出验证（需每只 >= 2×MIN_SAMPLES 观测）"}

    dev_before = float(np.mean([abs(r["before"] - NOMINAL_86) for r in rows]))
    dev_after = float(np.mean([abs(r["after"] - NOMINAL_86) for r in rows]))
    deltas = [r["delta_pp"] for r in rows]
    return {
        "stocks": len(rows),
        "mean_cov86_before": round(float(np.mean([r["before"] for r in rows])), 1),
        "mean_cov86_after": round(float(np.mean([r["after"] for r in rows])), 1),
        "mean_abs_dev_before": round(dev_before, 2),
        "mean_abs_dev_after": round(dev_after, 2),
        "improved_stocks": sum(1 for d in deltas if d > 0),
        "worsened_stocks": sum(1 for d in deltas if d < 0),
        "mean_delta_pp": round(float(np.mean(deltas)), 1),
        "improved": bool(dev_after < dev_before),
        "per_stock": rows,
    }


def cross_stock_holdout(
    obs_by_code: Dict[str, List[Dict[str, Any]]],
    asymmetric: Optional[bool] = None,
    gate_cov86: Optional[float] = None,
) -> Dict[str, Any]:
    """跨股票留出验证（补充）：按波动率分层奇偶分组，测「倍数能否迁移到别的标的」。

    注意：本方案的线上用法是「每只股票用自己历史的倍数」，并不要求跨股票迁移，
    因此该验证失败不构成否决理由，仅作为稳健性参考。
    """
    ranked = sorted(
        obs_by_code.items(),
        key=lambda kv: float(np.median([o["ewma"] for o in kv[1]])) if kv[1] else 0.0,
    )
    group_a = [kv for i, kv in enumerate(ranked) if i % 2 == 0]
    group_b = [kv for i, kv in enumerate(ranked) if i % 2 == 1]

    def flat(group):
        out = []
        for _code, obs in group:
            out.extend(obs)
        return out

    def run(train, test, label):
        train_flat, test_flat = flat(train), flat(test)
        if not train_flat or not test_flat:
            return {"direction": label, "improved": False, "note": "样本不足"}
        k_raw = raw_correction(train_flat)
        gate = DEFAULT_GATE_COV86 if gate_cov86 is None else float(gate_cov86)
        if k_raw is not None and gate > 0 and coverage(train_flat, 1.0) >= gate:
            k_raw = None
        k = finalize_correction(k_raw, len(train_flat), asymmetric)
        before = coverage(test_flat, 1.0)
        after = coverage(test_flat, k)
        return {
            "direction": label,
            "train_stocks": len(train), "test_stocks": len(test),
            "k_from_train": round(k, 3),
            "test_cov86_before": round(before, 1),
            "test_cov86_after": round(after, 1),
            "delta_pp": round(after - before, 1),
            "improved": bool(after > before),
        }

    ab = run(group_a, group_b, "A→B")
    ba = run(group_b, group_a, "B→A")
    return {"AB": ab, "BA": ba, "both_improved": bool(ab.get("improved") and ba.get("improved"))}


def write_atomic(path: str, payload: Dict[str, Any]) -> None:
    """原子写文件：tmp + os.replace（照 weight_calibration_service 范式）。"""
    directory = os.path.dirname(os.path.abspath(path)) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".kronos_band_cal.", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(payload, fh, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


# ── 入口 ────────────────────────────────────────────────────────────────────

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Kronos 预测区间宽度离线标定（方案 B）")
    p.add_argument("--codes", type=str, default="", help="逗号分隔的股票代码；缺省用内置代表池")
    p.add_argument("--lookback", type=int, default=120, help="单次预测的历史窗口根数")
    p.add_argument("--pred-len", type=int, default=3, help="预测根数（与线上常用值一致）")
    p.add_argument("--max-steps", type=int, default=8, help="每只股票的走查点数")
    p.add_argument("--stride", type=int, default=2, help="走查步长（根）")
    p.add_argument("--model-type", type=str, default="kronos-mini")
    p.add_argument("--temperature", type=float, default=0.3, help="与前端默认参数一致")
    p.add_argument("--top-p", type=float, default=0.9)
    p.add_argument("--sample-count", type=int, default=3)
    p.add_argument("--out", type=str, default=DEFAULT_OUT, help="标定文件输出路径")
    p.add_argument("--holdout", action="store_true", help="执行留出验证（推荐开启）")
    p.add_argument("--gate-cov86", type=float, default=DEFAULT_GATE_COV86,
                   help="严格门槛：仅当该股覆盖率低于此值才放宽；0 表示关闭门槛")
    p.add_argument("--symmetric", action="store_true",
                   help="回退到对称模式（可放宽也可收窄）；默认是非对称，实测对称模式未通过时间外推验证")
    p.add_argument("--write", action="store_true", help="真正落盘；缺省仅打印报告")
    p.add_argument("--quiet", action="store_true", help="只在最后打印汇总")
    return p


def main(argv: Optional[Sequence[str]] = None) -> int:
    global ASYMMETRIC
    args = build_parser().parse_args(argv)
    ASYMMETRIC = not bool(args.symmetric)
    codes = [c.strip() for c in args.codes.split(",") if c.strip()] or DEFAULT_CODES

    started = time.time()
    obs_by_code: Dict[str, List[Dict[str, Any]]] = {}
    failed: List[str] = []

    print(f"[标定] 股票池 {len(codes)} 只 | lookback={args.lookback} pred_len={args.pred_len} "
          f"steps={args.max_steps} stride={args.stride} T={args.temperature} samples={args.sample_count}")

    for code in codes:
        t0 = time.time()
        try:
            obs = collect_observations(
                code, lookback=args.lookback, pred_len=args.pred_len,
                max_steps=args.max_steps, stride=args.stride,
                model_type=args.model_type, temperature=args.temperature,
                top_p=args.top_p, sample_count=args.sample_count, verbose=not args.quiet,
            )
        except Exception as exc:  # noqa: BLE001
            print(f"  [skip] {code}: {exc}")
            failed.append(code)
            continue
        if not obs:
            print(f"  [skip] {code}: 无有效观测")
            failed.append(code)
            continue
        obs_by_code[code] = obs
        info = estimate_for(obs, args.gate_cov86)
        print(f"  {code}  n={info['samples']:>3}  ewma={info['ewma_median_pct']}%  "
              f"k={info['k_correction']:.2f}  cov86 {info['cov86_before']}% → {info['cov86_after']}%  "
              f"({time.time() - t0:.1f}s)")

    if not obs_by_code:
        print("没有可用观测，退出")
        return 2

    # 汇总
    stocks = {code: estimate_for(obs, args.gate_cov86) for code, obs in obs_by_code.items()}
    all_obs = [o for obs in obs_by_code.values() for o in obs]
    pooled_before = coverage(all_obs, 1.0)
    # 按各股自己的 k 汇总（与线上「逐股取倍数」的行为一致）
    pooled_after = float(np.mean([
        coverage(obs, stocks[code]["k_correction"]) for code, obs in obs_by_code.items()
    ]))

    dev_before = float(np.mean([abs(v["cov86_before"] - NOMINAL_86) for v in stocks.values()]))
    dev_after = float(np.mean([abs(v["cov86_after"] - NOMINAL_86) for v in stocks.values()]))

    summary = {
        "stocks": len(stocks),
        "observations": len(all_obs),
        "pooled_cov86_before": round(pooled_before, 1),
        "pooled_cov86_after": round(pooled_after, 1),
        "mean_stock_cov86_before": round(float(np.mean([v["cov86_before"] for v in stocks.values()])), 1),
        "mean_stock_cov86_after": round(float(np.mean([v["cov86_after"] for v in stocks.values()])), 1),
        "mean_abs_dev_from_nominal_before": round(dev_before, 2),
        "mean_abs_dev_from_nominal_after": round(dev_after, 2),
        "k_median": round(float(np.median([v["k_correction"] for v in stocks.values()])), 3),
        "k_min": round(float(np.min([v["k_correction"] for v in stocks.values()])), 3),
        "k_max": round(float(np.max([v["k_correction"] for v in stocks.values()])), 3),
        "adjusted_stocks": sum(1 for v in stocks.values() if abs(v["k_correction"] - 1.0) > 0.02),
        "gate_cov86": args.gate_cov86,
        "gated_stocks": sum(1 for v in stocks.values() if v.get("gated")),
        "failed_codes": failed,
        "elapsed_s": round(time.time() - started, 1),
    }

    payload: Dict[str, Any] = {
        "meta": {
            "version": CALIB_VERSION,
            "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "method": "final_half_width_ratio_p86",
            "nominal_coverage": NOMINAL_86,
            "params": {
                "lookback": args.lookback, "pred_len": args.pred_len,
                "max_steps": args.max_steps, "stride": args.stride,
                "model_type": args.model_type, "temperature": args.temperature,
                "top_p": args.top_p, "sample_count": args.sample_count,
            },
            "safety": {"min_samples": MIN_SAMPLES, "shrinkage": SHRINKAGE,
                       "clip": [CLIP_LOW, CLIP_HIGH], "asymmetric": ASYMMETRIC,
                       "gate_cov86": args.gate_cov86},
        },
        "summary": summary,
        "stocks": {code: {"k": v["k_correction"], "n": v["samples"]} for code, v in stocks.items()},
    }
    if args.holdout:
        # 同一批观测上并行评估「非对称/对称 × 有门槛/无门槛」4 种组合。
        # 观测（含推理）只采集一次，因此四个变体的差异完全来自标定策略本身，
        # 不受多次运行之间的采样噪声干扰。
        variants = {
            "asym_gated":   {"asymmetric": True,  "gate_cov86": args.gate_cov86},
            "asym_no_gate": {"asymmetric": True,  "gate_cov86": 0.0},
            "sym_gated":    {"asymmetric": False, "gate_cov86": args.gate_cov86},
            "sym_no_gate":  {"asymmetric": False, "gate_cov86": 0.0},
        }
        payload["holdout"] = {}
        for name, cfg in variants.items():
            payload["holdout"][name] = {
                "temporal": temporal_holdout(obs_by_code, **cfg),
                "cross_stock": cross_stock_holdout(obs_by_code, **cfg),
            }
            summary["temporal_improved_" + name] = payload["holdout"][name]["temporal"].get("improved")
            summary["temporal_delta_pp_" + name] = payload["holdout"][name]["temporal"].get("mean_delta_pp")

    print("\n=== 汇总 ===")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    if args.holdout:
        labels = {
            "asym_gated":   "非对称 + 门槛（推荐）",
            "asym_no_gate": "非对称 + 无门槛",
            "sym_gated":    "对称 + 门槛",
            "sym_no_gate":  "对称 + 无门槛",
        }
        for name, label in labels.items():
            hv = payload["holdout"].get(name)
            if not hv:
                continue
            print("\n=== 时间外推留出验证（主）· " + label + " ===")
            print(json.dumps({k: v for k, v in hv["temporal"].items() if k != "per_stock"},
                             ensure_ascii=False, indent=2))
            print("- - - 跨股票留出验证（补充）· " + label + " - - -")
            print(json.dumps(hv["cross_stock"], ensure_ascii=False, indent=2))

    if args.write:
        write_atomic(args.out, payload)
        print(f"\n已写出标定文件: {args.out}")
    else:
        print("\n[dry-run] 未写文件；确认无误后加 --write")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
