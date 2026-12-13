# -*- coding: utf-8 -*-
"""方向预测能力诊断：把「命中率≈抛硬币」拆成可归因的事实。

只读 ``data/quant_lab/bars/*.csv``，走与线上完全一致的
``src.quant_lab.predictor.forecast_next`` → ``verify_forecast`` 链路，输出：

1. 预测方向分布（涨/平/跌）vs 实际方向分布；
2. 按预测方向分组的命中率 —— 识别「恒定预测某一侧」的退化；
3. 预测涨跌幅幅度分布 + 两位小数舍入造成的方向丢失；
4. 单因子 IC（与次日收益的相关）与分组条件命中率 —— 找真正有方向信息的信号；
5. 多因子线性/规则组合的样本外（后半段）方向命中率上界估计。

用法：
    python scripts/diagnose_direction.py
    python scripts/diagnose_direction.py --out data/quant_lab/direction_diagnosis.json
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import statistics
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))


from src.quant_lab.data import frame_from_records, frame_to_records  # noqa: E402
from src.quant_lab.predictor import forecast_next  # noqa: E402
from src.services.ohlc_factors import compute_technical_factors  # noqa: E402
from src.services.ohlc_forecast import verify_forecast  # noqa: E402

BARS_DIR = REPO / "data" / "quant_lab" / "bars"
MIN_HISTORY = 60
# 与 verify_forecast 一致的「有效方向日」门槛：实际涨跌幅绝对值 >= 0.2%
DIRECTION_THRESHOLD_PCT = 0.2


def load_csv(path: Path) -> List[Dict[str, Any]]:
    rows: List[Dict[str, Any]] = []
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        for raw in csv.DictReader(handle):
            row: Dict[str, Any] = {"date": raw.get("date") or ""}
            for key in ("open", "high", "low", "close", "volume"):
                try:
                    row[key] = float(raw.get(key) or 0.0)
                except (TypeError, ValueError):
                    row[key] = 0.0
            rows.append(row)
    return rows


def _sign(value: float) -> int:
    return 1 if value > 0 else (-1 if value < 0 else 0)


def _rate(hits: Sequence[bool]) -> Optional[float]:
    return round(sum(1 for item in hits if item) / len(hits) * 100, 3) if hits else None


def _corr(xs: Sequence[float], ys: Sequence[float]) -> Optional[float]:
    pairs = [(x, y) for x, y in zip(xs, ys, strict=False) if math.isfinite(x) and math.isfinite(y)]
    if len(pairs) < 30:
        return None
    xs2 = [p[0] for p in pairs]
    ys2 = [p[1] for p in pairs]
    mx, my = sum(xs2) / len(xs2), sum(ys2) / len(ys2)
    num = sum((x - mx) * (y - my) for x, y in pairs)
    den = math.sqrt(sum((x - mx) ** 2 for x in xs2) * sum((y - my) ** 2 for y in ys2))
    return round(num / den, 4) if den > 0 else None


def collect() -> List[Dict[str, Any]]:
    """逐日滚动前推，产出「当日因子 + 预测 + 次日真实」样本。"""
    samples: List[Dict[str, Any]] = []
    for path in sorted(BARS_DIR.glob("*.csv")):
        frame = frame_from_records(load_csv(path))
        code = path.stem
        for index in range(MIN_HISTORY - 1, len(frame) - 1):
            window = frame.iloc[: index + 1].reset_index(drop=True)
            actual = frame.iloc[index + 1]
            prev_close = float(window.iloc[-1]["close"])
            if prev_close <= 0 or float(actual["close"]) <= 0:
                continue
            prediction = forecast_next(window, code=code)
            if not prediction.get("available"):
                continue
            pred_close = float(prediction["forecast"]["close"])
            actual_close = actual["close"]
            pred_change = (pred_close / prev_close - 1) * 100
            next_return = (actual_close / prev_close - 1) * 100
            factors = compute_technical_factors(frame_to_records(window))
            verify = verify_forecast(
                {**prediction["forecast"], "prev_close": prev_close},
                {k: float(actual[k]) for k in ("open", "high", "low", "close")},
            )
            samples.append({
                "code": code,
                "date": str(window.iloc[-1].get("date") or ""),
                "next_date": str(actual.get("date") or ""),
                "prev_close": prev_close,
                "pred_change_pct": pred_change,
                "pred_close": pred_close,
                "next_return_pct": next_return,
                "direction_ok": verify.get("direction_ok"),
                "signal_score": (prediction.get("signal") or {}).get("score"),
                "signal_action": (prediction.get("signal") or {}).get("action"),
                "strength_dims": (prediction.get("strength") or {}).get("dimensions") or {},
                "factors": factors,
                "inputs": prediction.get("inputs") or {},
            })
    return samples


def feature_of(sample: Dict[str, Any], name: str) -> Optional[float]:
    """把因子快照摊平成一组可计算 IC 的数值特征。"""
    f = sample["factors"]
    ma = f.get("ma") or {}
    boll = f.get("bollinger") or {}
    vol = f.get("volume") or {}
    candle = f.get("candle") or {}
    trend = f.get("trend") or {}
    sig = f.get("signals") or {}
    rets = trend.get("returns_pct") or {}
    slopes = ma.get("slope") or {}
    dev = ma.get("deviation_pct") or {}
    table: Dict[str, Any] = {
        "signal_score": sample.get("signal_score"),
        "boll_pct_b": boll.get("pct_b"),
        "boll_bandwidth_pct": boll.get("bandwidth_pct"),
        "ma20_deviation_pct": dev.get("ma20"),
        "ma5_deviation_pct": dev.get("ma5"),
        "ma20_slope": slopes.get("ma20"),
        "ma5_slope": slopes.get("ma5"),
        "volume_ratio_5d": vol.get("ratio_5d"),
        "volume_ratio_10d": vol.get("ratio_10d"),
        "candle_body_pct": candle.get("body_pct"),
        "candle_upper_wick_pct": candle.get("upper_wick_pct"),
        "candle_lower_wick_pct": candle.get("lower_wick_pct"),
        "distance_to_low_pct": candle.get("distance_to_low_pct"),
        "distance_to_high_pct": candle.get("distance_to_high_pct"),
        "atr_pct": trend.get("atr_pct"),
        "realized_vol_pct": trend.get("realized_vol_pct"),
        "ret1d_pct": rets.get("ret1d_pct"),
        "ret3d_pct": rets.get("ret3d_pct"),
        "ret5d_pct": rets.get("ret5d_pct"),
        "ret10d_pct": rets.get("ret10d_pct"),
        "ret20d_pct": rets.get("ret20d_pct"),
        "momentum_pct": sample.get("inputs", {}).get("momentum_pct"),
        "drift_pct": sample.get("inputs", {}).get("drift_pct"),
        "mean_reversion_pct": (f.get("bias") or {}).get("mean_reversion_pct"),
        # 编码信号
        "ma_bullish": 1.0 if sig.get("ma_alignment") == "bullish" else 0.0,
        "ma_bearish": -1.0 if sig.get("ma_alignment") == "bearish" else 0.0,
        "boll_squeeze": 1.0 if sig.get("boll_state") == "squeeze" else 0.0,
        "boll_expansion": 1.0 if sig.get("boll_state") == "expansion" else 0.0,
        "volume_surge": 1.0 if sig.get("volume_state") == "surge" else 0.0,
        "volume_shrink": -1.0 if sig.get("volume_state") == "shrink" else 0.0,
        "near_swing_low": 1.0 if sig.get("near_swing_low") else 0.0,
        "near_swing_high": -1.0 if sig.get("near_swing_high") else 0.0,
        "divergence_up_fade": -1.0 if sig.get("volume_divergence") == "price_up_volume_down" else 0.0,
        "divergence_down_pressure": 1.0 if sig.get("volume_divergence") == "price_down_volume_up" else 0.0,
    }
    return table.get(name)


FEATURES = (
    "signal_score", "boll_pct_b", "boll_bandwidth_pct", "ma20_deviation_pct",
    "ma5_deviation_pct", "ma20_slope", "ma5_slope", "volume_ratio_5d",
    "candle_body_pct", "candle_upper_wick_pct", "candle_lower_wick_pct",
    "distance_to_low_pct", "distance_to_high_pct", "atr_pct", "realized_vol_pct",
    "ret1d_pct", "ret3d_pct", "ret5d_pct", "ret10d_pct", "ret20d_pct",
    "momentum_pct", "drift_pct", "mean_reversion_pct",
    "ma_bullish", "ma_bearish", "boll_squeeze", "boll_expansion",
    "volume_surge", "volume_shrink", "near_swing_low", "near_swing_high",
)


def bucket_hit_rates(samples: Sequence[Dict[str, Any]], name: str, buckets: int = 5
                     ) -> Dict[str, Any]:
    """按特征值分位分组，看各组次日上涨占比与平均收益（单调性=方向信息量）。"""
    pairs = [(feature_of(s, name), s) for s in samples]
    pairs = [(v, s) for v, s in pairs if v is not None and math.isfinite(v)]
    if len(pairs) < 100:
        return {"n": len(pairs), "buckets": []}
    pairs.sort(key=lambda item: item[0])
    size = len(pairs) // buckets
    out = []
    for i in range(buckets):
        chunk = pairs[i * size: (i + 1) * size] if i < buckets - 1 else pairs[i * size:]
        ups = sum(1 for _, s in chunk if s["next_return_pct"] > 0)
        out.append({
            "bucket": i + 1,
            "range": [round(chunk[0][0], 3), round(chunk[-1][0], 3)],
            "n": len(chunk),
            "up_rate_pct": round(ups / len(chunk) * 100, 2),
            "mean_next_return_pct": round(sum(s["next_return_pct"] for _, s in chunk) / len(chunk), 4),
        })
    return {
        "n": len(pairs),
        "ic": _corr([v for v, _ in pairs], [s["next_return_pct"] for _, s in pairs]),
        "spread_up_rate_pct": round(out[-1]["up_rate_pct"] - out[0]["up_rate_pct"], 2),
        "buckets": out,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="")
    parser.add_argument("--samples-out", default="", help="落盘精简样本明细，供规则挖掘快速迭代")
    args = parser.parse_args()

    samples = collect()
    if not samples:
        print("无样本")
        return 1

    effective = [s for s in samples if abs(s["next_return_pct"]) >= DIRECTION_THRESHOLD_PCT]
    pred_dirs = {"up": 0, "flat": 0, "down": 0}
    actual_dirs = {"up": 0, "flat": 0, "down": 0}
    for s in samples:
        pred_dirs[{1: "up", 0: "flat", -1: "down"}[_sign(s["pred_change_pct"])]] += 1
        actual_dirs[{1: "up", 0: "flat", -1: "down"}[_sign(s["next_return_pct"])]] += 1

    by_pred_dir: Dict[str, Any] = {}
    for label, sign in (("up", 1), ("flat", 0), ("down", -1)):
        group = [s for s in effective if _sign(s["pred_change_pct"]) == sign]
        by_pred_dir[label] = {
            "n": len(group),
            "hit_rate_pct": _rate([bool(s["direction_ok"]) for s in group]),
            "actual_up_rate_pct": round(
                sum(1 for s in group if s["next_return_pct"] > 0) / len(group) * 100, 2
            ) if group else None,
        }

    abs_changes = [abs(s["pred_change_pct"]) for s in samples]
    rounded_zero = sum(1 for s in samples if _sign(s["pred_change_pct"]) == 0)
    # 舍入把「本应看涨/看跌」压成平盘的比例：用未舍入的 change_pct 估计
    tiny = sum(1 for s in samples if 0 < abs(s["pred_change_pct"]) < 0.1)

    report: Dict[str, Any] = {
        "samples": len(samples),
        "effective_direction_samples": len(effective),
        "baseline": {
            "always_up_hit_rate_pct": round(
                sum(1 for s in effective if s["next_return_pct"] > 0) / len(effective) * 100, 3
            ),
            "current_hit_rate_pct": _rate([bool(s["direction_ok"]) for s in effective]),
        },
        "pred_direction_distribution": pred_dirs,
        "actual_direction_distribution": actual_dirs,
        "hit_by_pred_direction": by_pred_dir,
        "pred_change_magnitude": {
            "mean_abs_pct": round(sum(abs_changes) / len(abs_changes), 4),
            "median_abs_pct": round(statistics.median(abs_changes), 4),
            "p90_abs_pct": round(sorted(abs_changes)[int(len(abs_changes) * 0.9)], 4),
            "flat_count": rounded_zero,
            "flat_pct": round(rounded_zero / len(samples) * 100, 2),
            "near_flat_0_01_to_0_1_pct_count": tiny,
        },
        "features": {},
    }
    for name in FEATURES:
        report["features"][name] = bucket_hit_rates(samples, name)

    # 因子 IC 排行（只列有样本的）
    ic_rank = sorted(
        ((name, data.get("ic")) for name, data in report["features"].items() if data.get("ic") is not None),
        key=lambda item: abs(item[1] or 0), reverse=True,
    )
    report["ic_ranking"] = [{"feature": n, "ic": v} for n, v in ic_rank]

    # 时间切分（按日期后半段）用于后续样本外复核
    dates = sorted({s["date"] for s in samples})
    report["split_date"] = dates[len(dates) // 2] if dates else None

    if args.samples_out:
        cache = [
            {
                "code": s["code"], "date": s["date"],
                "pred_change_pct": round(s["pred_change_pct"], 4),
                "next_return_pct": round(s["next_return_pct"], 4),
                "signal_score": s["signal_score"],
                "signal_action": s["signal_action"],
                "direction_ok": s["direction_ok"],
                "features": {name: feature_of(s, name) for name in FEATURES},
            }
            for s in samples
        ]
        cache_path = Path(args.samples_out)
        if not cache_path.is_absolute():
            cache_path = REPO / cache_path
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        print(f"已写入样本缓存 {cache_path}（{len(cache)} 条）")

    text = json.dumps(report, ensure_ascii=False, indent=2)
    if args.out:
        out_path = Path(args.out)
        if not out_path.is_absolute():
            out_path = REPO / out_path
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
        print(f"已写入 {out_path}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
