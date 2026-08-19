#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ML 模型样本外（OOS）验证报告（阶段二门槛 #3）
==============================================

对 LocalMLEngine（SVM+RF 集成）做扩展窗口 walk-forward 验证：
- 每个评估日 t：仅用 t 及之前的数据训练（min_train 起、扩展窗口），预测 t 的
  「未来 3 天最大收益 > 2%」概率，对照实际标签；
- 无未来函数：训练标签只用 t 之前样本的未来 3 根；预测特征只用截至 t 的数据；
- 产出：方向命中（prob>0.5）、Brier、log-loss、正负样本概率分离、AUC，
  逐代码 + 汇总，与基准（标签基率）对比。

用法：
  python scripts/ml_oos_report.py                       # 默认 INTRADAY_EVAL_CODES
  python scripts/ml_oos_report.py --codes 600519,300750 --days 130 --horizon 3
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.config import setup_env  # noqa: E402

setup_env()

import numpy as np  # noqa: E402
from sklearn.ensemble import RandomForestClassifier  # noqa: E402
from sklearn.preprocessing import StandardScaler  # noqa: E402
from sklearn.svm import SVC  # noqa: E402

from src.services.quant.local_ml_engine import LocalMLEngine  # noqa: E402

DEFAULT_OUT = ROOT / "data" / "ml_oos_report.json"
DEFAULT_CODES = ["600519", "300750", "002594", "002229"]


def _load_daily_df(code: str, days: int) -> Any:
    try:
        import duckdb
        import pandas as pd

        con = duckdb.connect(str(ROOT / "data" / "warehouse.duckdb"), read_only=True)
        try:
            df = con.execute("""
                SELECT trade_date AS date, open, high, low, close, volume,
                       amount, pct_chg, ma5, ma10, ma20, turnover_rate AS turnover
                FROM daily_bars
                WHERE code = ?
                ORDER BY trade_date
            """, [code]).df()
        finally:
            con.close()
        if df is not None and not df.empty:
            df["date"] = pd.to_datetime(df["date"])
            return df.tail(days).reset_index(drop=True)
    except Exception as exc:  # noqa: BLE001 - 回退网络
        print(f"  {code} 数据仓读取失败: {exc}")
    from data_provider.base import DataFetcherManager
    try:
        df, _source = DataFetcherManager().get_daily_data(code, days=days)
        return df
    except Exception as exc:  # noqa: BLE001
        print(f"  {code} 日线获取失败: {exc}")
        return None


def _future_label(df, idx: int, horizon: int, threshold: float = 0.02) -> Optional[int]:
    """idx 之后 horizon 根内最高价相对 idx 收盘的涨幅是否 > threshold。"""
    if idx + horizon >= len(df):
        return None
    try:
        close = float(df["close"].iloc[idx])
        future_high = float(df["high"].iloc[idx + 1: idx + 1 + horizon].max())
        if close <= 0:
            return None
        return 1 if (future_high / close - 1.0) > threshold else 0
    except (KeyError, TypeError, ValueError):
        return None


def _walk_forward_oos(df, horizon: int, min_train: int, step: int) -> Dict[str, Any]:
    """扩展窗口 walk-forward：每步训练新模型并预测，返回逐点记录。"""
    engine = LocalMLEngine()
    points: List[Dict[str, Any]] = []
    if df is None or df.empty or len(df) < min_train + horizon + 2:
        return {"points": [], "n": 0}

    total = len(df)
    for t in range(min_train, total - horizon):
        window = df.iloc[: t + 1]
        feats = engine._extract_features(window)
        if feats is None or len(feats) < min_train - 3:
            continue
        X = feats.iloc[:-3].copy()
        if len(X) < 50:
            continue
        future_high = (window["high"].shift(-3).rolling(horizon).max()
                       if "high" in window.columns else window["close"].shift(-3))
        future_return = (future_high - window["close"]) / (window["close"] + 1e-8)
        y = (future_return > 0.02).astype(int).iloc[:-3]
        X = X.iloc[: len(y)]
        if len(X) < 50 or len(np.unique(y)) < 2:
            continue

        try:
            scaler = StandardScaler()
            X_scaled = scaler.fit_transform(X)
            svm = SVC(probability=True, kernel="rbf", random_state=42, C=1.5)
            svm.fit(X_scaled, y)
            rf = RandomForestClassifier(n_estimators=80, max_depth=6, random_state=42, n_jobs=-1)
            rf.fit(X, y)
            latest = feats.iloc[-1:].copy()
            if len(feats) > 1:
                # 沿用训练 scaler 语义：latest 用训练窗口的 mean/std 标准化
                latest_scaled = (latest.values - scaler.mean_) / (scaler.scale_ + 1e-8)
                svm_prob = svm.predict_proba(latest_scaled)[0][1]
            else:
                svm_prob = 0.5
            rf_prob = rf.predict_proba(latest)[0][1]
        except Exception as exc:  # noqa: BLE001
            print(f"    t={t} 拟合失败: {exc}")
            continue

        prob = float(rf_prob * 0.6 + svm_prob * 0.4)
        label = _future_label(df, t, horizon)
        if label is None:
            continue
        points.append({
            "t": int(t),
            "date": str(window["date"].iloc[-1].date()),
            "prob": round(prob, 4),
            "label": int(label),
        })
    return {"points": points, "n": len(points)}


def _metrics(points: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not points:
        return {"n": 0}
    probs = np.array([p["prob"] for p in points], dtype=float)
    labels = np.array([p["label"] for p in points], dtype=int)
    preds = (probs > 0.5).astype(int)
    n = len(points)
    base_rate = float(labels.mean())
    hit_rate = float((preds == labels).mean())
    brier = float(np.mean((probs - labels) ** 2))
    eps = 1e-9
    log_loss = float(-np.mean(labels * np.log(np.clip(probs, eps, 1 - eps))
                              + (1 - labels) * np.log(np.clip(1 - probs, eps, 1 - eps))))
    sep = float(probs[labels == 1].mean() - probs[labels == 0].mean()) if len(np.unique(labels)) > 1 else 0.0
    auc = None
    try:
        from sklearn.metrics import roc_auc_score
        if len(np.unique(labels)) > 1:
            auc = float(roc_auc_score(labels, probs))
    except Exception:  # noqa: BLE001
        auc = None
    return {
        "n": n,
        "base_rate": round(base_rate, 4),
        "hit_rate": round(hit_rate, 4),
        "brier": round(brier, 4),
        "log_loss": round(log_loss, 4),
        "prob_separation": round(sep, 4),
        "auc": round(auc, 4) if auc is not None else None,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="ML 模型样本外（OOS）验证报告（阶段二门槛#3）")
    parser.add_argument("--codes", default="", help="逗号分隔，默认 4 只评估池")
    parser.add_argument("--days", type=int, default=130, help="日线回溯天数")
    parser.add_argument("--horizon", type=int, default=3, help="未来 N 日最高收益标签")
    parser.add_argument("--min-train", type=int, default=60, help="最小训练窗口（扩展起点）")
    parser.add_argument("--step", type=int, default=1, help="评估日步长")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="JSON 输出路径")
    args = parser.parse_args()

    codes = [c.strip() for c in args.codes.split(",") if c.strip()] or DEFAULT_CODES
    report: Dict[str, Any] = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "model": "LocalMLEngine 集成（RF 60% + SVM 40%）",
        "label": f"未来{args.horizon}日最高收益 > 2%",
        "validation": "扩展窗口 walk-forward（无未来函数）",
        "codes": codes,
        "horizon": args.horizon,
        "min_train": args.min_train,
        "per_code": {},
        "overall": None,
    }
    all_points: List[Dict[str, Any]] = []
    print(f"ML OOS walk-forward：{len(codes)} 只 × {args.days} 日，标签=未来{args.horizon}日最高收益>2%")
    for code in codes:
        df = _load_daily_df(code, args.days)
        if df is None or df.empty:
            print(f"  {code} 无数据，跳过")
            continue
        res = _walk_forward_oos(df, args.horizon, args.min_train, args.step)
        m = _metrics(res["points"])
        report["per_code"][code] = m
        all_points.extend(res["points"])
        if m["n"]:
            print(f"  {code}: n={m['n']:<3} 基率={m['base_rate']:.1%} 命中={m['hit_rate']:.1%} "
                  f"Brier={m['brier']:.4f} AUC={m['auc']}")
    report["overall"] = _metrics(all_points)
    m = report["overall"]
    print("\n===== ML OOS 汇总（阶段二门槛 #3） =====")
    print(f"样本 n={m['n']} | 标签基率={m['base_rate']:.1%} | 方向命中={m['hit_rate']:.1%} | "
          f"Brier={m['brier']:.4f} | log-loss={m['log_loss']:.4f} | 概率分离={m['prob_separation']:+.3f} | "
          f"AUC={m['auc']}")
    if m["n"]:
        print(f"对照：无信息基线 Brier = 基率×(1-基率) = {m['base_rate'] * (1 - m['base_rate']):.4f}；"
              f"永远押基率方向的命中 = {max(m['base_rate'], 1 - m['base_rate']):.1%}")
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n机器可读输出: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
