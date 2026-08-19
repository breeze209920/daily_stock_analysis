#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
概率校准（阶段二）：isotonic / Platt + 分桶单调性检验
=====================================================

数据来源：intraday_eval_samples 逐样本台账（walk-forward 回放，无未来函数）。
校准目标：把 IntradayQuantEngine 的 probability_up（置信度映射）校准为接近实测上涨概率。

用法：
  python scripts/calibrate_intraday_probs.py --horizon 5
  python scripts/calibrate_intraday_probs.py --method isotonic --min-samples 200 --codes 600519,300750
  python scripts/calibrate_intraday_probs.py --dry-run            # 只输出诊断，不写校准表
  python scripts/calibrate_intraday_probs.py --regime range       # 只看某市场 regime 的样本（阶段三分层诊断）

产出：data/intraday_prob_calibration.json（enabled=true 后由 prob_calibration.py 自动应用；
旧校准表备份为同目录 .bak）。
样本不足时只输出诊断并保持原校准表不动（fail-safe）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
from sqlalchemy import select  # noqa: E402

from src.config import setup_env  # noqa: E402

setup_env()

from src.storage import DatabaseManager, IntradayEvalSample  # noqa: E402

DEFAULT_OUT = ROOT / "data" / "intraday_prob_calibration.json"
MIN_TRAIN = 50
MIN_TEST = 20

# 评分档单调性检验（与台账 recalibration_advice 口径一致，按 score 而非校准后概率）
SCORE_BANDS = [
    ("0-50", 0.0, 50.0),
    ("50-60", 50.0, 60.0),
    ("60-70", 60.0, 70.0),
    ("70-80", 70.0, 80.0),
    ("80-100", 80.0, 101.0),
]

# range 内部按市场 regime 连续评分（regime_score）细分：下行/中性/上行子阶段。
# 依据：上证近 120 个交易日几乎全程 range（三分类无区分度），但 score 波动
# 有实质区分（+6.6 → -24.1 → +4.5），子桶可分离 range 内不同市场环境。
REGIME_SCORE_BUCKETS = [
    ("range_weak", -100.0, -10.0),
    ("range_neutral", -10.0, 10.0),
    ("range_strong", 10.0, 100.0),
]

LAYER_LABELS = {
    "all": "全部",
    "trend_up": "上行趋势",
    "trend_down": "下行趋势",
    "range_weak": "震荡偏弱",
    "range_neutral": "震荡中性",
    "range_strong": "震荡偏强",
    "unknown": "未标注",
}


def load_samples(horizon: int, codes: Optional[List[str]], max_days: Optional[int],
                 regimes: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    db = DatabaseManager.get_instance()
    stmt = (
        select(IntradayEvalSample)
        .where(IntradayEvalSample.horizon_bars == horizon)
        .order_by(IntradayEvalSample.record_date, IntradayEvalSample.code, IntradayEvalSample.ts)
    )
    with db.get_session() as session:
        rows = session.execute(stmt).scalars().all()
    out: List[Dict[str, Any]] = []
    cutoff = (date.today() - timedelta(days=max_days)) if max_days else None
    for r in rows:
        if r.future_return is None:
            continue
        if codes and r.code not in codes:
            continue
        if cutoff and r.record_date < cutoff:
            continue
        out.append({
            "prob": float(r.probability_up),
            "score": float(r.score),
            "label": 1 if r.future_return > 0 else 0,
            "ret": float(r.future_return),
            "date": r.record_date,
            "code": r.code,
            "regime": r.regime,
            "regime_score": getattr(r, "regime_score", None),
        })
    if regimes:
        out = [s for s in out if s["regime"] in regimes]
    return out


def bucket_monotonicity(samples: List[Dict[str, Any]]) -> Dict[str, Any]:
    buckets = []
    prev_up: Optional[float] = None
    monotonic = True
    for name, lo, hi in SCORE_BANDS:
        group = [s for s in samples if lo <= s["score"] < hi]
        if not group:
            buckets.append({"band": name, "n": 0, "up_rate": None})
            continue
        up = sum(s["label"] for s in group) / len(group)
        if prev_up is not None and up + 0.01 < prev_up:
            monotonic = False
        prev_up = up
        buckets.append({"band": name, "n": len(group), "up_rate": round(up, 4)})
    return {"buckets": buckets, "monotonic": monotonic}


def _layer_key(s: Dict[str, Any]) -> str:
    """分层键：trend_up/trend_down 独立；range 内按 regime_score 子桶细分。"""
    rg = s.get("regime") or "unknown"
    if rg != "range":
        return rg
    sc = s.get("regime_score")
    if sc is None:
        return "unknown"
    for name, lo, hi in REGIME_SCORE_BUCKETS:
        if lo <= sc < hi:
            return name
    return "range_strong"


def regime_layered_diagnostics(samples: List[Dict[str, Any]]) -> Dict[str, Any]:
    """按市场 regime 分层：各层时间切分 Brier + 分档 train→test 上涨率漂移（Δpp）。

    回答阶段三第二步的核心问题：80-100 档偏差（阶段二 −6.6pp）在单一 regime 内
    是否收敛？若分层后 Δpp 大幅缩小 → 偏差源于 regime 混合/漂移；若仍显著 →
    偏差是引擎评分本身的分档缺陷，与 regime 无关。
    """
    layers: Dict[str, List[Dict[str, Any]]] = {"all": list(samples)}
    for s in samples:
        layers.setdefault(_layer_key(s), []).append(s)
    out: Dict[str, Any] = {"layers": {}, "regimes_seen": []}
    for name in sorted(layers, key=lambda k: (-len(layers[k]), k)):
        layer = layers[name]
        entry: Dict[str, Any] = {"n": len(layer)}
        if len(layer) < MIN_TRAIN + MIN_TEST:
            entry["insufficient"] = True
            out["layers"][name] = entry
            continue
        split = int(len(layer) * 0.7)
        train, test = layer[:split], layer[split:]
        X_tr = np.array([s["prob"] for s in train], dtype=float)
        y_tr = np.array([s["label"] for s in train], dtype=float)
        X_te = np.array([s["prob"] for s in test], dtype=float)
        y_te = np.array([s["label"] for s in test], dtype=float)
        from sklearn.isotonic import IsotonicRegression

        iso = IsotonicRegression(out_of_bounds="clip", y_min=0.01, y_max=0.99)
        iso.fit(X_tr, y_tr)
        entry["brier_raw"] = round(_brier(X_te, y_te), 4)
        entry["brier_iso"] = round(_brier(iso.predict(X_te), y_te), 4)
        drift: Dict[str, Any] = {}
        for band, lo, hi in SCORE_BANDS:
            tr_g = [s for s in train if lo <= s["score"] < hi]
            te_g = [s for s in test if lo <= s["score"] < hi]
            tr_rate = sum(s["label"] for s in tr_g) / len(tr_g) if tr_g else None
            te_rate = sum(s["label"] for s in te_g) / len(te_g) if te_g else None
            delta = None
            if tr_rate is not None and te_rate is not None:
                delta = round((te_rate - tr_rate) * 100.0, 2)
            drift[band] = {
                "n_train": len(tr_g), "n_test": len(te_g),
                "train_up": round(tr_rate, 4) if tr_rate is not None else None,
                "test_up": round(te_rate, 4) if te_rate is not None else None,
                "delta_pp": delta,
            }
        entry["drift"] = drift
        max_delta = max(
            (d["delta_pp"] for d in drift.values() if d["delta_pp"] is not None),
            default=0.0)
        entry["max_drift_pp"] = round(max_delta, 2)
        out["layers"][name] = entry
    out["regimes_seen"] = sorted({s.get("regime") or "unknown" for s in samples})
    return out


def print_layered_diagnostics(diag: Dict[str, Any], horizon: int) -> None:
    print(f"\n按 regime 分层诊断（horizon={horizon}，时间切分 70/30，Brier 越小越好）:")
    for name, layer in diag["layers"].items():
        label = LAYER_LABELS.get(name, name)
        if layer.get("insufficient"):
            print(f"  [{label:<6}] n={layer['n']} 样本不足，跳过")
            continue
        print(f"  [{label:<6}] n={layer['n']:<6} raw Brier={layer['brier_raw']:.4f} "
              f"iso Brier={layer['brier_iso']:.4f} 最大漂移 Δ{layer['max_drift_pp']:+.1f}pp")
        for band, d in layer["drift"].items():
            if d["train_up"] is None or d["test_up"] is None:
                continue
            flag = " ⚠️" if d["delta_pp"] is not None and abs(d["delta_pp"]) > 5.0 else ""
            print(f"      {band:<8} 上涨率 {d['train_up']:.1%} → {d['test_up']:.1%} "
                  f"(Δ{d['delta_pp']:+.1f}pp){flag}")


def _brier(pred: np.ndarray, y: np.ndarray) -> float:
    return float(np.mean((pred - y) ** 2))


def fit_calibration(samples: List[Dict[str, Any]], method: str) -> Optional[Dict[str, Any]]:
    """时间序切分（旧70%训练 / 新30%测试），拟合 isotonic 与 Platt，按测试 Brier 择优。"""
    n = len(samples)
    split = int(n * 0.7)
    train, test = samples[:split], samples[split:]
    if len(train) < MIN_TRAIN or len(test) < MIN_TEST:
        return None

    X_tr = np.array([s["prob"] for s in train], dtype=float)
    y_tr = np.array([s["label"] for s in train], dtype=float)
    X_te = np.array([s["prob"] for s in test], dtype=float)
    y_te = np.array([s["label"] for s in test], dtype=float)

    eps = 1e-6
    logit_tr = np.log(np.clip(X_tr, eps, 1 - eps) / (1 - np.clip(X_tr, eps, 1 - eps)))
    logit_te = np.log(np.clip(X_te, eps, 1 - eps) / (1 - np.clip(X_te, eps, 1 - eps)))

    from sklearn.isotonic import IsotonicRegression
    from sklearn.linear_model import LogisticRegression

    iso = IsotonicRegression(out_of_bounds="clip", y_min=0.01, y_max=0.99)
    iso.fit(X_tr, y_tr)
    iso_pred = iso.predict(X_te)
    iso_brier = _brier(iso_pred, y_te)

    platt = LogisticRegression()
    platt.fit(logit_tr.reshape(-1, 1), y_tr)
    platt_pred = platt.predict_proba(logit_te.reshape(-1, 1))[:, 1]
    platt_brier = _brier(platt_pred, y_te)

    raw_brier = _brier(X_te, y_te)

    # ── 分档校准（band）：按 score 档直接校准展示概率，PAV 保序 + 收缩防过拟合 ──
    band_shrink_k = 20.0
    train_prior = float(np.mean(y_tr))
    band_rates: Dict[str, float] = {}
    for name, lo, hi in SCORE_BANDS:
        g = [s for s in train if lo <= s["score"] < hi]
        if not g:
            continue
        rate = sum(s["label"] for s in g) / len(g)
        shrunk = (len(g) * rate + band_shrink_k * train_prior) / (len(g) + band_shrink_k)
        band_rates[name] = shrunk
    # PAV 保序（score 档序 → 校准概率单调不减）
    order = [name for name, _, _ in SCORE_BANDS if name in band_rates]
    if len(band_rates) >= 2:
        iso_bands = IsotonicRegression(increasing=True, out_of_bounds="clip", y_min=0.01, y_max=0.99)
        iso_bands.fit(np.arange(len(order)), [band_rates[name] for name in order])
        band_rates = {name: float(iso_bands.predict([i])[0]) for i, name in enumerate(order)}
    band_test_probs = np.array([
        band_rates.get(next((nm for nm, lo, hi in SCORE_BANDS if lo <= s["score"] < hi), "0-50"), 0.5)
        for s in test
    ], dtype=float)
    band_brier = _brier(band_test_probs, y_te)
    # 测试集分桶偏差（判据：最大偏差 ≤5pp）
    band_dev = 0.0
    for name, lo, hi in SCORE_BANDS:
        g = [s for s in test if lo <= s["score"] < hi]
        if not g:
            continue
        assigned = band_rates.get(name, 0.5)
        actual = sum(s["label"] for s in g) / len(g)
        band_dev = max(band_dev, abs(assigned - actual))
    band_dev_pp = round(band_dev * 100.0, 2)

    platt_coef = float(platt.coef_[0][0])
    platt_monotonic = platt_coef > 0
    chosen = method
    if chosen == "auto":
        if band_dev_pp <= 5.0:
            # 分档校准在测试集满足「分桶偏差 ≤5pp」判据 → 直接采用（展示概率口径）
            chosen = "band"
        elif iso_brier <= platt_brier or not platt_monotonic:
            chosen = "isotonic"
        else:
            chosen = "platt"
        if chosen != "band" and not platt_monotonic and platt_brier < iso_brier:
            print("platt 拟合为负斜率（非单调，会反转概率语义），拒绝采用，回退 isotonic")
    elif chosen == "platt" and not platt_monotonic:
        print("platt 拟合为负斜率（非单调），回退 isotonic 保证语义正确")
        chosen = "isotonic"
    elif chosen == "band" and band_dev_pp > 5.0:
        print(f"band 测试集分桶偏差 {band_dev_pp}pp > 5pp，拒绝采用，回退 isotonic")
        chosen = "isotonic"

    payload: Dict[str, Any] = {
        "version": 1,
        "enabled": True,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "method": chosen,
        "horizon_bars": None,
        "samples": {"total": n, "train": len(train), "test": len(test)},
        "brier": {"raw": round(raw_brier, 4),
                  "isotonic": round(iso_brier, 4),
                  "platt": round(platt_brier, 4),
                  "band": round(band_brier, 4),
                  "chosen": round(band_brier if chosen == "band"
                                  else iso_brier if chosen == "isotonic" else platt_brier, 4)},
        "monotonic": None,
    }
    if chosen == "isotonic":
        xs = np.unique(X_tr)
        ys = iso.predict(xs)
        # 压缩分段点数，保留单调折线（相邻点过于接近时合并）
        pts = [[float(x), float(y)] for x, y in zip(xs, ys, strict=False)]
        payload["map"] = pts
    elif chosen == "platt":
        payload["coef"] = platt_coef
        payload["intercept"] = float(platt.intercept_[0])
    else:
        payload["bands"] = {k: round(v, 4) for k, v in band_rates.items()}
        payload["band_validation"] = {
            "test_max_dev_pp": band_dev_pp,
            "gate_pp": 5.0,
            "gate_passed": band_dev_pp <= 5.0,
        }
    return payload


def fit_layered_calibration(samples: List[Dict[str, Any]],
                            method: str = "auto") -> Optional[Dict[str, Any]]:
    """逐市场环境层独立拟合，输出 layered 校准表（阶段三 v1.9）。

    层键 = _layer_key（trend_up/trend_down 独立；range 内按 regime_score 子桶）。
    每层按自身 70/30 时间切分择优（isotonic/platt/band），Brier/门控均以层内
    测试集为准；全样本拟合作为 fallback 层，供未标注/无匹配层兜底。
    """
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for s in samples:
        groups.setdefault(_layer_key(s), []).append(s)
    layers: Dict[str, Any] = {}
    brier_summary: Dict[str, Any] = {}
    for key in sorted(groups, key=lambda k: (-len(groups[k]), k)):
        layer = groups[key]
        # 每层独立 70/30 时间切分，auto 择优（含 band ≤5pp 门控）
        payload = fit_calibration(layer, method="auto")
        if payload is None:
            continue
        sub: Dict[str, Any] = {
            "method": payload["method"],
            "brier": payload["brier"]["chosen"],
            "n": len(layer),
        }
        if payload["method"] == "isotonic":
            sub["map"] = payload["map"]
        elif payload["method"] == "platt":
            sub["coef"] = payload["coef"]
            sub["intercept"] = payload["intercept"]
        else:
            sub["bands"] = payload["bands"]
            sub["band_validation"] = payload["band_validation"]
        layers[key] = sub
        brier_summary[key] = {
            "n": len(layer),
            "brier": payload["brier"]["chosen"],
            "method": payload["method"],
        }
    fallback = fit_calibration(samples, method="auto")
    if fallback is None:
        return None
    fb: Dict[str, Any] = {
        "method": fallback["method"],
        "brier": fallback["brier"]["chosen"],
        "n": len(samples),
    }
    if fallback["method"] == "isotonic":
        fb["map"] = fallback["map"]
    elif fallback["method"] == "platt":
        fb["coef"] = fallback["coef"]
        fb["intercept"] = fallback["intercept"]
    else:
        fb["bands"] = fallback["bands"]
        fb["band_validation"] = fallback["band_validation"]
    layers["fallback"] = fb
    return {
        "version": 2,
        "enabled": True,
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "method": "layered",
        "horizon_bars": None,
        "samples": {"total": len(samples)},
        "brier": brier_summary,
        "layers": layers,
        "monotonic": None,
    }


def write_calibration(payload: Dict[str, Any], out: Path) -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    backup = out.with_suffix(".json.bak")
    if out.exists():
        backup.write_text(out.read_text(encoding="utf-8"), encoding="utf-8")
    tmp = out.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, out)


def main() -> int:
    parser = argparse.ArgumentParser(description="分钟级预测概率校准（isotonic/Platt）")
    parser.add_argument("--horizon", type=int, default=5, help="回放 horizon_bars（默认5）")
    parser.add_argument("--method", choices=["auto", "isotonic", "platt", "band", "layered"], default="auto")
    parser.add_argument("--min-samples", type=int, default=200, help="最小样本门槛（默认200）")
    parser.add_argument("--codes", default="", help="限定代码（逗号分隔，默认全部）")
    parser.add_argument("--max-days", type=int, default=0, help="只看最近 N 天（0=全部）")
    parser.add_argument("--regime", default="", help="限定市场 regime（逗号分隔，如 range,trend_up；默认全部）")
    parser.add_argument("--layer", default="",
                        help="只对单个分层拟合校准（all/trend_up/trend_down/range_weak/range_neutral/range_strong/unknown）；"
                             "用于验证按子桶独立校准是否达标")
    parser.add_argument("--dry-run", action="store_true", help="只输出诊断，不写校准表")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="校准表输出路径")
    args = parser.parse_args()

    samples = load_samples(
        horizon=args.horizon,
        codes=[c.strip() for c in args.codes.split(",") if c.strip()] or None,
        max_days=args.max_days or None,
        regimes=[r.strip() for r in args.regime.split(",") if r.strip()] or None,
    )
    if args.layer:
        if args.layer != "all":
            samples = [s for s in samples if _layer_key(s) == args.layer]
        print(f"分层拟合模式: 仅 {args.layer} 层")
    print(f"样本数: {len(samples)}（horizon={args.horizon}，min_required={args.min_samples}）")
    if not samples:
        print("无可用样本：请先运行 `python -m src.services.intraday_verification_service <codes>` 生成逐样本台账")
        return 0

    mon = bucket_monotonicity(samples)
    print("分桶单调性（原始概率 → 实测上涨率）:")
    for b in mon["buckets"]:
        rate = f"{b['up_rate']:.1%}" if b["up_rate"] is not None else "  -"
        print(f"  {b['band']:<8} n={b['n']:<6} 上涨率={rate}")
    print(f"单调性: {'通过' if mon['monotonic'] else '不通过（高分未必更准，建议先调引擎评分权重）'}")

    diag = regime_layered_diagnostics(samples)
    print_layered_diagnostics(diag, args.horizon)

    if len(samples) < args.min_samples:
        print(f"样本不足（{len(samples)} < {args.min_samples}），跳过拟合，校准表保持不变")
        return 0

    payload = (fit_layered_calibration(samples, method=args.method)
               if args.method == "layered" else fit_calibration(samples, method=args.method))
    if payload is None:
        print("训练/测试切分后样本不足，跳过拟合，校准表保持不变")
        return 0
    payload["horizon_bars"] = args.horizon
    payload["monotonic"] = mon

    if payload["method"] == "layered":
        print("分层校准（每层独立时间切分择优）:")
        for key, info in payload["brier"].items():
            print(f"  {key:<13} n={info['n']:<6} Brier={info['brier']:.4f} 方法={info['method']}")
    else:
        br = payload["brier"]
        print(
            f"Brier(越小越好) 原始={br['raw']:.4f} isotonic={br['isotonic']:.4f} "
            f"platt={br['platt']:.4f} band={br['band']:.4f} → 采用 {payload['method']}（{br['chosen']:.4f}）"
        )
    if payload["method"] == "band":
        bv = payload["band_validation"]
        print(f"分档校准验证（测试集）: 最大分桶偏差 {bv['test_max_dev_pp']}pp"
              f"（判据 ≤{bv['gate_pp']:.0f}pp）→ {'✅ 达标' if bv['gate_passed'] else '❌ 未达标'}")
        print("分档映射:", payload["bands"])
    if args.dry_run:
        print("dry-run 模式，不写入校准表")
        return 0
    write_calibration(payload, Path(args.out))
    print(f"校准表已写入: {args.out}（旧表备份为 .json.bak）")
    print("生效方式: prob_calibration.calibrate_probability() 自动读取（引擎 predict 与回放台账共用）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
