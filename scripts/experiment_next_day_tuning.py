# -*- coding: utf-8 -*-
"""Kronos 次日四价「调优实验」自动化脚本。

做什么
    把 docs/agent-dashboard/kronos-ohlc-accuracy-tuning.md 里的 P1/P2 实验固化成一条命令：
    从台账读已核对样本 → 以「向锚点收缩」为统一后处理假设做网格 → 早/晚双向切换做样本外验证
    → 输出建议系数、验收门槛对照与 JSON 结果。**只读台账，不写数据库、不改代码/环境变量。**

口径
    - 样本：``list_recent()`` 的基准四价（面板优先，``base_*``），只保留实际四价齐全的行；
      默认剔除 ``actual_quality_reason`` 非空（除权/价格连续性异常）的样本，避免污染系数。
    - 变换：``p' = anchor + k * (p - anchor)``，即高/低校准（``*_SHRINK``）与「低置信度退回锚点」
      同一种语义；变换后强制 OHLC 关系（high ≥ max(open, close, low)，low ≤ min(...)）。
    - 目标：收盘看 MAPE/≤1%/≤2.5%；高/低看包住率，并对 MAPE 退化设上限；区间看覆盖率与带宽比。
    - 防过拟合：切分日把样本分早/晚两段，双向各拟合一次、在另一段验证；只有两段都改善且
      系数差 ≤ 容差时才给出「可固化」建议，否则只报数字、不建议落地。
    - 开关 A/B（2026-10-29 增补）：把已落地的 D1（``CLOSE_MODE``）/ D2（``*_FLOOR_PCT``）/
      D3（``LOW_SHRINK``）以「台账 overlay」方式作用在基准四价上逐组对比，输出与 .env 开关
      取值一一对应。overlay 只做「在现有基准价之上再作用一次」：D1 anchor、D2 高低地板对
      ``base_*`` 是精确等价的（地板为 max/min，天然幂等）；D3 再收缩属于近似（生产是先收缩
      后加宽，台账已是加宽后值）。D4（``BAND_MODE``）**不做 A/B**：台账 pred_* 已是加宽后
      结果，engine 档 raw_* 又按诚实口径写成与展示同源，无法还原加宽前输入；这里只给
      「按实际振幅分档的带宽诊断」，供 D4 决策参考，不产出虚假的 v2 指标。

用法
    python scripts/experiment_next_day_tuning.py
    python scripts/experiment_next_day_tuning.py --days 30 --tier engine
    python scripts/experiment_next_day_tuning.py --split 2026-10-14 --no-write

退出码：0 = 跑通；1 = 样本不足；2 = 台账不存在。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys
from datetime import datetime
from functools import partial
from pathlib import Path
from statistics import mean
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

DEFAULT_LEDGER = REPO / "data" / "kronos_next_day_ledger.db"
DEFAULT_OUT = REPO / "data" / "kronos_tuning" / "experiment_latest.json"

FIELDS = ("open", "high", "low", "close")
DEV_THRESHOLD_PCT = 0.2  # 方向判定忽略 ±0.2% 内震荡，与台账 grade_row 一致
FLAT_THRESHOLD_PCT = 0.05  # 预测收盘与昨收差小于该值时不做方向判断（与 grade_row 共用口径）
GRADE_EXACT, GRADE_NORMAL, GRADE_DEVIATED = 1.0, 2.5, 5.0

#: 验收线（与调优文档第 7 节一致）
GATE = {
    "close_mape_max_pct": 1.0,
    "close_hit_1pct_min": 60.0,
    "close_hit_25pct_min": 90.0,
    "range_coverage_min_pct": 85.0,
    "both_contained_min_pct": 80.0,
    # 样本量准入：至少 60 条已核对样本、覆盖 20 个目标日，单日达标不算通过
    "min_samples": 60,
    "min_target_dates": 20,
}

#: 短期验收线（调优文档 5.2 D6）：后处理可达的阶段性目标，不含最终线。
GATE_SHORT = {
    "close_mape_max_pct": 2.3,
    "close_hit_1pct_min": 37.0,
    "close_hit_25pct_min": 70.0,
    "both_contained_min_pct": 45.0,
    "width_ratio_max": 1.9,
    "min_samples": 60,
    "min_target_dates": 20,
}

GATES = {"final": GATE, "short": GATE_SHORT}


# ── 样本装载 ──────────────────────────────────────────────────────────────────

def load_samples(db_path: Path, *, days: int, limit: int, tier: str,
                 keep_anomaly: bool) -> Tuple[List[Dict[str, Any]], Dict[str, int]]:
    """读台账并转成实验样本；返回 (samples, 过滤计数)。

    ``db_path`` 必须真正决定读哪个库。``list_recent`` 走 ``next_day_ledger._connect()``，
    后者只认 ``KRONOS_NEXT_DAY_LEDGER_PATH`` 环境变量或默认 ``data/kronos_next_day_ledger.db``；
    此前 ``--ledger`` 只做存在性检查，换库时仍静默读默认库（2026-11-01 复算踩到：
    指定 33MB 生产副本却读到本地 4.7MB 旧库，样本从 62,152 掉到 6,710）。这里显式注入，
    结束后恢复原值，避免污染调用方。
    """
    from src.services.kronos.next_day_ledger import list_recent

    previous = os.environ.get("KRONOS_NEXT_DAY_LEDGER_PATH")
    os.environ["KRONOS_NEXT_DAY_LEDGER_PATH"] = str(db_path)
    try:
        rows = list_recent(days=days, limit=limit)
    finally:
        if previous is None:
            os.environ.pop("KRONOS_NEXT_DAY_LEDGER_PATH", None)
        else:
            os.environ["KRONOS_NEXT_DAY_LEDGER_PATH"] = previous
    counts = {"rows": len(rows), "incomplete": 0, "anomaly": 0, "tier": 0, "kept": 0}
    samples: List[Dict[str, Any]] = []
    for r in rows:
        if not r.get("anchor_close"):
            counts["incomplete"] += 1
            continue
        prices = {k: r.get(f"base_{k}") for k in FIELDS}
        actual = {k: r.get(f"actual_{k}") for k in FIELDS}
        if any(v is None for v in prices.values()) or any(v is None for v in actual.values()):
            counts["incomplete"] += 1
            continue
        if r.get("unavailable_reason"):
            counts["incomplete"] += 1
            continue
        if not keep_anomaly and str(r.get("actual_quality_reason") or "").strip():
            counts["anomaly"] += 1
            continue
        if tier and str(r.get("engine_tier") or "") != tier:
            counts["tier"] += 1
            continue
        samples.append({
            "code": r.get("stock_code"),
            "target": str(r.get("target_date"))[:10],
            "tier": str(r.get("engine_tier") or "kronos"),
            "anchor": float(r["anchor_close"]),
            "p": {k: float(prices[k]) for k in FIELDS},
            "actual": {k: float(actual[k]) for k in FIELDS},
        })
    counts["kept"] = len(samples)
    return samples, counts


# ── 变换与指标 ────────────────────────────────────────────────────────────────

def shrink(anchor: float, value: float, k: float) -> float:
    return anchor + k * (value - anchor)


def transformed(sample: Dict[str, Any], ks: Dict[str, float],
                keys: Sequence[str] = FIELDS) -> Dict[str, float]:
    """按 k 向锚点收缩，并强制 OHLC 大小关系（避免实验网格产出非法四价）。"""
    anchor = sample["anchor"]
    out = {key: shrink(anchor, sample["p"][key], ks.get(key, 1.0)) for key in keys}
    out["high"] = max(out["high"], out["open"], out["close"], out["low"])
    out["low"] = min(out["low"], out["open"], out["close"], out["high"])
    return out


def grade(anchor: float, pred_close: float, actual_close: float) -> Optional[Tuple[str, Optional[bool]]]:
    """与台账 grade_row 同口径：方向反转直接判「错误」，其余按 |偏离| 分档。

    方向判定带中性死区：预测收盘与昨收差 < ``FLAT_THRESHOLD_PCT`` 时不做方向判断，
    因此「锚点优先」（k=0）产生的持平预测不会被真实单边日误判成方向反转。
    """
    move = (actual_close - anchor) / anchor * 100.0
    pred_move = abs(pred_close - anchor) / anchor * 100.0
    direction_ok: Optional[bool] = None
    if abs(move) >= DEV_THRESHOLD_PCT and pred_move >= FLAT_THRESHOLD_PCT:
        direction_ok = (pred_close > anchor) == (actual_close > anchor)
    if direction_ok is False:
        return "错误", False
    mag = abs((pred_close - actual_close) / actual_close * 100.0)
    if mag <= GRADE_EXACT:
        return "精准", direction_ok
    if mag <= GRADE_NORMAL:
        return "标准", direction_ok
    if mag <= GRADE_DEVIATED:
        return "偏离", direction_ok
    return "错误", direction_ok


def evaluate(samples: List[Dict[str, Any]], ks: Dict[str, float],
             apply_fn: Optional[Callable[[Dict[str, Any]], Dict[str, float]]] = None) -> Dict[str, Any]:
    """给定系数，产出与面板同构的指标块（MAPE / 达标率 / 包住率 / 带宽比 / 定级）。

    ``apply_fn`` 用于「开关 A/B」：传入后按它给出的四价评估，``ks`` 只作为兜底默认。
    """
    def _prices(sample: Dict[str, Any]) -> Dict[str, float]:
        return apply_fn(sample) if apply_fn else transformed(sample, ks)

    fields: Dict[str, Any] = {}
    for key in FIELDS:
        ape: List[float] = []
        contained: List[bool] = []
        dir_n = dir_ok = 0
        for s in samples:
            pred = _prices(s)[key]
            act = s["actual"][key]
            ape.append(abs(pred - act) / act * 100.0)
            if key in ("high", "low"):
                contained.append(pred >= act if key == "high" else pred <= act)
            anchor = s["anchor"]
            if key in ("open", "close") and abs((act - anchor) / anchor * 100.0) >= DEV_THRESHOLD_PCT:
                if abs((pred - anchor) / anchor * 100.0) < FLAT_THRESHOLD_PCT:
                    continue  # 预测持平：不构成方向判断（与 grade_row 一致）
                dir_n += 1
                dir_ok += (pred > anchor) == (act > anchor)
        entry: Dict[str, Any] = {
            "n": len(ape),
            "mape_pct": round(mean(ape), 3) if ape else None,
            "hit_1pct": round(sum(x <= 1.0 for x in ape) / len(ape) * 100.0, 2) if ape else None,
            "hit_25pct": round(sum(x <= 2.5 for x in ape) / len(ape) * 100.0, 2) if ape else None,
            "direction_hit_rate_pct": round(dir_ok / dir_n * 100.0, 1) if dir_n else None,
        }
        if contained:
            entry["containment_pct"] = round(sum(contained) / len(contained) * 100.0, 1)
        fields[key] = entry

    widths_pred: List[float] = []
    widths_actual: List[float] = []
    both = 0
    grades: Dict[str, int] = {"精准": 0, "标准": 0, "偏离": 0, "错误": 0}
    reversals = 0
    for s in samples:
        pred = _prices(s)
        widths_pred.append((pred["high"] - pred["low"]) / s["anchor"] * 100.0)
        widths_actual.append((s["actual"]["high"] - s["actual"]["low"]) / s["anchor"] * 100.0)
        if pred["high"] >= s["actual"]["high"] and pred["low"] <= s["actual"]["low"]:
            both += 1
        label, direction_ok = grade(s["anchor"], pred["close"], s["actual"]["close"])
        if label:
            grades[label] += 1
            if direction_ok is False:
                reversals += 1

    n = len(samples)
    pred_mean = mean(widths_pred) if widths_pred else 0.0
    act_mean = mean(widths_actual) if widths_actual else 0.0
    return {
        "n": n,
        "fields": fields,
        "band": {
            "pred_width_mean_pct": round(pred_mean, 3),
            "actual_width_mean_pct": round(act_mean, 3),
            "width_ratio": round(pred_mean / act_mean, 3) if act_mean else None,
            "both_contained_pct": round(both / n * 100.0, 1) if n else None,
        },
        "range_coverage_pct": round(both / n * 100.0, 1) if n else None,
        "grades": grades,
        "direction_reversals": reversals,
        "close": fields["close"],
    }


def anchor_baseline(samples: List[Dict[str, Any]]) -> Dict[str, Any]:
    """参照线：收盘直接取锚点（昨收），用来判断模型是否真的带来增益。"""
    return evaluate(samples, dict.fromkeys(FIELDS, 0.0))


# ── D1~D3 开关 A/B（台账 overlay 口径）────────────────────────────────────────

#: 候选开关组合：键名对应 .env 开关，值即 A/B 建议值。第一项必须是无任何改动的现状。
SWITCH_CONFIGS: List[Tuple[str, Dict[str, Any]]] = [
    ("现状（model/floor0/low0.6）", {}),
    ("D1 CLOSE_MODE=anchor", {"close_mode": "anchor"}),
    ("D1 CLOSE_MODE=blend", {"close_mode": "blend"}),
    ("D2 floor 2.0/1.5", {"high_floor": 2.0, "low_floor": 1.5}),
    ("D2 floor 1.5/1.0", {"high_floor": 1.5, "low_floor": 1.0}),
    ("D3 LOW_SHRINK=0.5", {"low_shrink": 0.5}),
    ("D1+D2", {"close_mode": "anchor", "high_floor": 2.0, "low_floor": 1.5}),
    ("D1+D2+D3", {"close_mode": "anchor", "high_floor": 2.0, "low_floor": 1.5, "low_shrink": 0.5}),
]


def _switch_prices(sample: Dict[str, Any], cfg: Dict[str, Any]) -> Dict[str, float]:
    """把 D1/D2/D3 开关作用到台账基准四价上，复刻 ``_finalize_display_prices`` 的语义。

    顺序与生产一致：收盘口径 → 低点收缩 → 高低地板 → OHLC 包络；tick 吸附与 ceil/floor
    也复用生产同一套函数，保证 D1 anchor 与 D2 地板对 ``base_*`` 是精确等价（地板天然幂等）。
    """
    from src.services.kronos.service import _snap_to_tick, _tick_size_for

    anchor = sample["anchor"]
    tick = _tick_size_for(sample["code"])
    open_, high, low, close = (sample["p"][k] for k in FIELDS)

    mode = cfg.get("close_mode")
    if mode == "anchor":
        close = _snap_to_tick(anchor, tick)
    elif mode == "blend":
        close = _snap_to_tick(anchor + 0.5 * (close - anchor), tick)

    low_k = cfg.get("low_shrink")
    if low_k is not None:
        low = _snap_to_tick(anchor + low_k * (low - anchor), tick)

    high_floor = float(cfg.get("high_floor") or 0.0)
    low_floor = float(cfg.get("low_floor") or 0.0)
    if high_floor > 0:
        high = max(high, math.ceil(anchor * (1.0 + high_floor / 100.0) / tick - 1e-9) * tick)
    if low_floor > 0:
        low = min(low, math.floor(anchor * (1.0 - low_floor / 100.0) / tick + 1e-9) * tick)

    high = max(high, open_, close, low)
    low = min(low, open_, close, high)
    return {"open": open_, "high": high, "low": low, "close": close}


def bandwidth_diagnostic(samples: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """D4 决策依据：按**实际振幅**分档看现状带宽比与全包率（不模拟 v2，只给诊断）。"""
    edges = (2.0, 4.0, 6.0, float("inf"))
    labels = ("<2%", "2~4%", "4~6%", ">6%")
    out: List[Dict[str, Any]] = []
    prev = 0.0
    for edge, label in zip(edges, labels, strict=True):
        rows = []
        for s in samples:
            amp = abs(s["actual"]["high"] - s["actual"]["low"]) / s["anchor"] * 100.0
            if prev <= amp < edge:
                rows.append(s)
        prev = edge
        m = evaluate(rows, dict.fromkeys(FIELDS, 1.0)) if rows else None
        out.append({
            "bucket": label,
            "n": len(rows),
            "width_ratio": (m or {}).get("band", {}).get("width_ratio"),
            "both_contained_pct": (m or {}).get("band", {}).get("both_contained_pct"),
        })
    return out


def run_switch_ab(samples: List[Dict[str, Any]], baseline: Dict[str, Any]) -> List[Dict[str, Any]]:
    """逐组跑开关 A/B，返回每组指标 + 与现状的差值。"""
    results: List[Dict[str, Any]] = []
    for name, cfg in SWITCH_CONFIGS:
        m = evaluate(samples, dict.fromkeys(FIELDS, 1.0), apply_fn=partial(_switch_prices, cfg=cfg))
        results.append({
            "name": name,
            "config": cfg,
            "metrics": m,
            "delta": {
                "close_mape_pp": round((m["close"]["mape_pct"] or 0.0)
                                       - (baseline["close"]["mape_pct"] or 0.0), 3),
                "close_hit_1pct_pp": round((m["close"]["hit_1pct"] or 0.0)
                                           - (baseline["close"]["hit_1pct"] or 0.0), 2),
                "both_contained_pp": round((m["band"]["both_contained_pct"] or 0.0)
                                           - (baseline["band"]["both_contained_pct"] or 0.0), 2),
                "width_ratio": m["band"]["width_ratio"],
            },
            "gate_short": gate_of(m, len(samples), len({s["target"] for s in samples}), "short"),
        })
    return results


def print_switch_ab(results: List[Dict[str, Any]]) -> None:
    print("== D1~D3 开关 A/B（台账 overlay；第一行=现状）==")
    print("%-26s %8s %7s %7s %7s %7s %7s %7s %6s" % (
        "组合", "收MAPE", "≤1%", "≤2.5%", "高包住", "低包住", "全包", "带宽比", "短期线"))
    for item in results:
        m = item["metrics"]
        f = m["fields"]
        print("%-26s %7.3f%% %6.1f%% %6.1f%% %6.1f%% %6.1f%% %6.1f%% %6.2fx %3d/%-2d" % (
            item["name"], m["close"]["mape_pct"] or 0.0, m["close"]["hit_1pct"] or 0.0,
            m["close"]["hit_25pct"] or 0.0, f["high"]["containment_pct"] or 0.0,
            f["low"]["containment_pct"] or 0.0, m["band"]["both_contained_pct"] or 0.0,
            m["band"]["width_ratio"] or 0.0, item["gate_short"]["passed"],
            item["gate_short"]["total"]))
    print("")
    print("注：D3 再收缩是近似（生产先收缩后加宽，台账已是加宽后值）；D1 anchor / D2 地板精确等价。")
    print("")


def print_bandwidth_diagnostic(diag: List[Dict[str, Any]]) -> None:
    print("== D4 诊断：按实际振幅分档的带宽（v2 未做 A/B，见脚本 docstring）==")
    for item in diag:
        print("振幅 %-5s n=%-4d 带宽比 %.2fx 全包 %.1f%%" % (
            item["bucket"], item["n"], item["width_ratio"] or 0.0,
            item["both_contained_pct"] or 0.0))
    print("")


# ── 网格与择优 ────────────────────────────────────────────────────────────────

def grid(lo: float, hi: float, step: float) -> List[float]:
    count = int(round((hi - lo) / step)) + 1
    return [round(lo + i * step, 3) for i in range(max(count, 1))]


def _choose_close(samples: List[Dict[str, Any]], base_ks: Dict[str, float],
                  values: List[float]) -> Tuple[float, Dict[str, Any]]:
    """收盘：MAPE 最小；MAPE 持平（±0.02pp）时优先 ≤1% 更高。"""
    scored = []
    for k in values:
        m = evaluate(samples, {**base_ks, "close": k})["close"]
        scored.append((m["mape_pct"], -(m["hit_1pct"] or 0.0), k, m))
    _, _, k, m = min(scored, key=lambda x: (x[0], x[1], x[2]))
    return k, m


def _choose_band(samples: List[Dict[str, Any]], base_ks: Dict[str, float], field: str,
                 values: List[float]) -> Tuple[float, Dict[str, Any]]:
    """高/低：包住率优先，但 MAPE 相对 k=1 退化不得超过 0.30pp。"""
    baseline = evaluate(samples, {**base_ks, field: 1.0})["fields"][field]
    base_mape = baseline["mape_pct"] or 0.0
    scored = []
    for k in values:
        entry = evaluate(samples, {**base_ks, field: k})["fields"][field]
        ok = (entry["mape_pct"] is not None) and entry["mape_pct"] <= base_mape + 0.30
        scored.append((ok, entry.get("containment_pct") or 0.0, -(entry["mape_pct"] or 0.0), k, entry))
    _, _, _, k, entry = max(scored, key=lambda x: (x[0], x[1], x[2], x[3]))
    return k, entry


def fit(samples: List[Dict[str, Any]], close_grid: List[float],
        band_grid: List[float]) -> Dict[str, Any]:
    """逐字段坐标下降：先收盘（决定区间中心），再高、再低（受 OHLC 约束影响）。"""
    ks = dict.fromkeys(FIELDS, 1.0)
    k_close, close_entry = _choose_close(samples, ks, close_grid)
    ks["close"] = k_close
    k_high, high_entry = _choose_band(samples, ks, "high", band_grid)
    ks["high"] = k_high
    k_low, low_entry = _choose_band(samples, ks, "low", band_grid)
    ks["low"] = k_low
    return {"ks": ks, "entries": {"close": close_entry, "high": high_entry, "low": low_entry}}


# ── 双向样本外验证 ────────────────────────────────────────────────────────────

def split_samples(samples: List[Dict[str, Any]], split: str) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    early = [s for s in samples if s["target"] < split]
    late = [s for s in samples if s["target"] >= split]
    return early, late


def walk_forward(samples: List[Dict[str, Any]], args) -> Dict[str, Any]:
    """早段拟合→晚段验证，再反向；返回两折的系数与样本外指标。"""
    days = sorted({s["target"] for s in samples})
    split = args.split or days[len(days) // 2]
    early, late = split_samples(samples, split)
    result: Dict[str, Any] = {"split": split, "early_n": len(early), "late_n": len(late)}
    if len(early) < args.min_samples or len(late) < args.min_samples:
        result["skipped"] = "样本不足（每段至少 %d 条）" % args.min_samples
        return result

    folds = []
    for name, fit_rows, hold_rows in (("early_to_late", early, late), ("late_to_early", late, early)):
        fitted = fit(fit_rows, args.close_grid, args.band_grid)
        baseline = evaluate(hold_rows, dict.fromkeys(FIELDS, 1.0))
        hold = evaluate(hold_rows, fitted["ks"])
        folds.append({
            "fold": name,
            "fit_n": len(fit_rows),
            "holdout_n": len(hold_rows),
            "holdout_dates": len({s["target"] for s in hold_rows}),
            "ks": fitted["ks"],
            "baseline": baseline,
            "holdout": hold,
            "delta": {
                "close_mape_pp": round((hold["close"]["mape_pct"] or 0.0) - (baseline["close"]["mape_pct"] or 0.0), 3),
                "close_hit_1pct_pp": round((hold["close"]["hit_1pct"] or 0.0) - (baseline["close"]["hit_1pct"] or 0.0), 2),
                "high_containment_pp": round((hold["fields"]["high"]["containment_pct"] or 0.0)
                                             - (baseline["fields"]["high"]["containment_pct"] or 0.0), 2),
                "low_containment_pp": round((hold["fields"]["low"]["containment_pct"] or 0.0)
                                            - (baseline["fields"]["low"]["containment_pct"] or 0.0), 2),
                "range_coverage_pp": round((hold["range_coverage_pct"] or 0.0)
                                           - (baseline["range_coverage_pct"] or 0.0), 2),
                "width_ratio": hold["band"]["width_ratio"],
            },
        })
    result["folds"] = folds
    return result


def recommend(full_fit: Dict[str, Any], wf: Dict[str, Any]) -> Dict[str, Any]:
    """只有「双向样本外都改善 + 两折系数差在容差内」才建议固化。"""
    if "folds" not in wf:
        return {"stable": False, "ks": None, "reason": wf.get("skipped", "无样本外结果")}
    a, b = wf["folds"][0]["ks"], wf["folds"][1]["ks"]
    tolerance = {"close": 0.10, "high": 0.15, "low": 0.15}
    stable = all(abs(a[f] - b[f]) <= tolerance[f] for f in ("close", "high", "low"))
    improved = []
    for fold in wf["folds"]:
        d = fold["delta"]
        hold = fold["holdout"]["fields"]
        # 已达验收线（≥80%）的字段允许 0 提升；未达线则至少 +1pp
        high_ok = d["high_containment_pp"] >= 1.0 or (hold["high"]["containment_pct"] or 0.0) >= 80.0
        low_ok = d["low_containment_pp"] >= 1.0 or (hold["low"]["containment_pct"] or 0.0) >= 80.0
        improved.append(
            d["close_mape_pp"] <= -0.05
            and high_ok
            and low_ok
            and d["close_hit_1pct_pp"] >= 0.0
        )
    reasons = []
    if not stable:
        reasons.append("两折系数差超出容差（close≤0.10 / high·low≤0.15），存在按日过拟合风险")
    if not all(improved):
        reasons.append("至少一折的样本外指标未同时改善（收盘 MAPE / 高低包住率 / ≤1%）")
    return {
        "stable": stable and all(improved),
        "ks": (a if stable and all(improved) else None),
        "full_sample_ks": full_fit["ks"],
        "fold_ks": [a, b],
        "reason": "；".join(reasons) if reasons else "双向样本外均改善且系数稳定",
    }


# ── 输出 ──────────────────────────────────────────────────────────────────────

def gate_of(metrics: Dict[str, Any], n: int, n_dates: int, line: str = "final") -> Dict[str, Any]:
    """按验收线打分：``final`` = 最终线（文档第 7 节），``short`` = D6 短期线。"""
    gate = GATES.get(line, GATE)
    close = metrics["close"]
    checks = {
        "样本量≥60": n >= gate["min_samples"],
        "目标日≥20": n_dates >= gate["min_target_dates"],
        "收盘MAPE≤%.1f%%" % gate["close_mape_max_pct"]:
            (close["mape_pct"] or 999.0) <= gate["close_mape_max_pct"],
        "≤1%%≥%.0f%%" % gate["close_hit_1pct_min"]:
            (close["hit_1pct"] or 0.0) >= gate["close_hit_1pct_min"],
        "≤2.5%%≥%.0f%%" % gate["close_hit_25pct_min"]:
            (close["hit_25pct"] or 0.0) >= gate["close_hit_25pct_min"],
        "高低全包≥%.0f%%" % gate["both_contained_min_pct"]:
            (metrics["band"]["both_contained_pct"] or 0.0) >= gate["both_contained_min_pct"],
    }
    if "range_coverage_min_pct" in gate:
        checks["区间覆盖≥%.0f%%" % gate["range_coverage_min_pct"]] = (
            (metrics["range_coverage_pct"] or 0.0) >= gate["range_coverage_min_pct"]
        )
    if "width_ratio_max" in gate:
        checks["带宽比≤%.1fx" % gate["width_ratio_max"]] = (
            (metrics["band"]["width_ratio"] or 999.0) <= gate["width_ratio_max"]
        )
    return {"line": line, "checks": checks, "passed": sum(checks.values()),
            "total": len(checks), "all_passed": all(checks.values())}


def print_metrics(title: str, m: Dict[str, Any]) -> None:
    print("== %s ==" % title)
    print("%-6s %5s %9s %8s %8s %10s" % ("字段", "n", "MAPE", "≤1%", "≤2.5%", "包住率"))
    for key, label in (("open", "开盘"), ("high", "最高"), ("low", "最低"), ("close", "收盘")):
        f = m["fields"][key]
        print("%-6s %5d %8.3f%% %7.1f%% %7.1f%% %9s" % (
            label, f["n"], f["mape_pct"] or 0.0, f["hit_1pct"] or 0.0, f["hit_25pct"] or 0.0,
            ("%.1f%%" % f["containment_pct"]) if "containment_pct" in f else "—"))
    b = m["band"]
    print("带宽比 %.2fx（预测 %.2f%% / 实际 %.2f%%）· 区间覆盖 %.1f%% · 高低全包 %.1f%%" % (
        b["width_ratio"] or 0.0, b["pred_width_mean_pct"], b["actual_width_mean_pct"],
        m["range_coverage_pct"] or 0.0, b["both_contained_pct"] or 0.0))
    g = m["grades"]
    print("定级：精准 %d / 标准 %d / 偏离 %d / 错误 %d（方向反转 %d）" % (
        g["精准"], g["标准"], g["偏离"], g["错误"], m["direction_reversals"]))
    print("")


def print_gate(title: str, gate: Dict[str, Any]) -> None:
    print("-- %s：%d/%d 通过 --" % (title, gate["passed"], gate["total"]))
    for name, ok in gate["checks"].items():
        print("   %s %s" % ("PASS" if ok else "FAIL", name))
    print("")


def build_payload(args, samples: List[Dict[str, Any]], counts: Dict[str, int],
                  baseline: Dict[str, Any], anchor: Dict[str, Any],
                  full_fit: Dict[str, Any], tuned: Dict[str, Any],
                  wf: Dict[str, Any], rec: Dict[str, Any]) -> Dict[str, Any]:
    dates = sorted({s["target"] for s in samples})
    tiers: Dict[str, int] = {}
    for s in samples:
        tiers[s["tier"] or "(未标注)"] = tiers.get(s["tier"] or "(未标注)", 0) + 1
    tier_metrics = {}
    for tier, cnt in tiers.items():
        rows = [s for s in samples if (s["tier"] or "(未标注)") == tier]
        tier_metrics[tier] = {"n": cnt, "baseline": evaluate(rows, dict.fromkeys(FIELDS, 1.0))}
    return {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "ledger": str(args.ledger),
        "window_days": args.days,
        "filter": {"tier": args.tier or "", "keep_anomaly": args.keep_anomaly,
                   "counts": counts},
        "sample": {"n": len(samples), "target_dates": len(dates),
                   "date_span": [dates[0], dates[-1]] if dates else [],
                   "by_tier": tiers},
        "baseline": baseline,
        "anchor_baseline": anchor,
        "full_sample_fit": full_fit,
        "full_sample_tuned": tuned,
        "walk_forward": wf,
        "recommendation": rec,
        "gate": {
            "full_sample": {
                line: gate_of(tuned, len(samples), len(dates), line) for line in GATES
            },
            "holdout": [
                {
                    "fold": f["fold"],
                    "gates": {
                        line: gate_of(f["holdout"], f["holdout_n"],
                                      f.get("holdout_dates", 0), line)
                        for line in GATES
                    },
                }
                for f in wf.get("folds", [])
            ],
        },
        "tiers": tier_metrics,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Kronos 次日四价调优实验（只读台账，不改配置）")
    parser.add_argument("--ledger", default=str(DEFAULT_LEDGER))
    parser.add_argument("--days", type=int, default=30, help="台账窗口天数（默认 30）")
    parser.add_argument("--limit", type=int, default=20000,
                        help="最多读取的台账行数（按目标日倒序；要覆盖已核对样本需足够大）")
    parser.add_argument("--tier", default="", help="只统计某个来源层级（engine / kronos / panel）")
    parser.add_argument("--split", default="", help="切分日（默认按目标日中位日）")
    parser.add_argument("--min-samples", type=int, default=30, help="每折最少样本数")
    parser.add_argument("--close-range", nargs=2, type=float, default=[0.0, 1.05],
                        help="收盘收缩网格（0 = 完全退回昨收，用来检验模型是否优于锚点）")
    parser.add_argument("--band-range", nargs=2, type=float, default=[0.60, 1.60],
                        help="高/低收缩网格（>1 = 放宽，仅用于诊断；现有 _band_shrink 上限为 1）")
    parser.add_argument("--step", type=float, default=0.05)
    parser.add_argument("--keep-anomaly", action="store_true", help="保留除权/连续性异常样本")
    parser.add_argument("--no-switch-ab", dest="switch_ab", action="store_false",
                        help="跳过 D1~D3 开关 A/B（默认执行）")
    parser.add_argument("--out", default=str(DEFAULT_OUT))
    parser.add_argument("--no-write", action="store_true")
    args = parser.parse_args()

    db_path = Path(args.ledger)
    if not db_path.is_file():
        print("台账不存在：%s" % db_path)
        return 2

    args.close_grid = grid(args.close_range[0], args.close_range[1], args.step)
    args.band_grid = grid(args.band_range[0], args.band_range[1], args.step)

    samples, counts = load_samples(db_path, days=args.days, limit=args.limit,
                                   tier=args.tier, keep_anomaly=args.keep_anomaly)
    print("读取 %d 行；有效样本 %d 条（剔除 待核对/缺价 %d / 异常 %d / 非目标档 %d）" % (
        counts["rows"], counts["kept"], counts["incomplete"], counts["anomaly"], counts["tier"]))
    if len(samples) < args.min_samples:
        print("样本不足（%d < %d），先运行 backtest 回填实际四价。" % (len(samples), args.min_samples))
        return 1
    days = sorted({s["target"] for s in samples})
    print("目标日 %s（%d 天）" % (days, len(days)))
    print("")

    baseline = evaluate(samples, dict.fromkeys(FIELDS, 1.0))
    anchor = anchor_baseline(samples)
    print_metrics("基线（k=1，现状）", baseline)
    print("锚点参照（收盘=昨收）：MAPE %.3f%% / ≤1%% %.1f%%" % (
        anchor["close"]["mape_pct"] or 0.0, anchor["close"]["hit_1pct"] or 0.0))
    print("")

    full_fit = fit(samples, args.close_grid, args.band_grid)
    tuned = evaluate(samples, full_fit["ks"])
    print("全样本最优：close=%.2f high=%.2f low=%.2f" % (
        full_fit["ks"]["close"], full_fit["ks"]["high"], full_fit["ks"]["low"]))
    print_metrics("全样本最优（参考，非样本外）", tuned)
    delta_mape = (tuned["close"]["mape_pct"] or 0.0) - (baseline["close"]["mape_pct"] or 0.0)
    delta_hit = (tuned["close"]["hit_1pct"] or 0.0) - (baseline["close"]["hit_1pct"] or 0.0)
    print("相对基线：收盘 MAPE %+.3fpp / ≤1%% %+.1fpp" % (delta_mape, delta_hit))
    print("")

    wf = walk_forward(samples, args)
    if "folds" in wf:
        print("== 双向样本外验证（切分日 %s）==" % wf["split"])
        for f in wf["folds"]:
            d = f["delta"]
            print("%-14s ks(close/high/low)=%.2f/%.2f/%.2f → 样本外 MAPE %+.3fpp，≤1%% %+.1fpp，"
                  "高/低包住 %+.1fpp / %+.1fpp，覆盖 %+.1fpp，带宽比 %.2fx" % (
                      f["fold"], f["ks"]["close"], f["ks"]["high"], f["ks"]["low"],
                      d["close_mape_pp"], d["close_hit_1pct_pp"], d["high_containment_pp"],
                      d["low_containment_pp"], d["range_coverage_pp"], d["width_ratio"] or 0.0))
        print("")

    rec = recommend(full_fit, wf)
    print("== 建议 ==")
    if rec["stable"]:
        ks = rec["ks"]
        print("可固化：close=%.2f high=%.2f low=%.2f（双向样本外均改善）" % (
            ks["close"], ks["high"], ks["low"]))
        print("落地时：收盘锚点优先用 `KRONOS_NEXT_DAY_CLOSE_MODE=anchor`（k=0 即 anchor 模式），"
              "high/low 对应 KRONOS_NEXT_DAY_HIGH_SHRINK / LOW_SHRINK。")
    else:
        print("暂不建议固化：%s" % rec["reason"])
        print("参考：全样本最优 close=%.2f high=%.2f low=%.2f（仅作诊断，不写入配置）" % (
            rec["full_sample_ks"]["close"], rec["full_sample_ks"]["high"], rec["full_sample_ks"]["low"]))
    print("")

    print_gate("全样本（建议系数）· 最终线", gate_of(tuned, len(samples), len(days), "final"))
    print_gate("全样本（建议系数）· 短期线", gate_of(tuned, len(samples), len(days), "short"))
    payload = build_payload(args, samples, counts, baseline, anchor, full_fit, tuned, wf, rec)
    switch_results: List[Dict[str, Any]] = []
    if args.switch_ab:
        switch_results = run_switch_ab(samples, baseline)
        print_switch_ab(switch_results)
        band_diag = bandwidth_diagnostic(samples)
        print_bandwidth_diagnostic(band_diag)
        payload["switch_ab"] = switch_results
        payload["bandwidth_diagnostic"] = band_diag
    for item in payload["gate"]["holdout"]:
        for line, title in (("final", "最终线"), ("short", "短期线")):
            print_gate("样本外 %s · %s" % (item["fold"], title), item["gates"][line])

    print("== 分来源基线（k=1）==")
    for tier, cnt in sorted({s["tier"]: sum(1 for x in samples if x["tier"] == s["tier"])
                             for s in samples}.items()):
        rows = [s for s in samples if s["tier"] == tier]
        m = evaluate(rows, dict.fromkeys(FIELDS, 1.0))
        print("%-8s n=%-4d 收盘 MAPE %.3f%% / ≤1%% %.1f%% / 带宽比 %.2fx / 全包 %.1f%%" % (
            tier, cnt, m["close"]["mape_pct"] or 0.0, m["close"]["hit_1pct"] or 0.0,
            m["band"]["width_ratio"] or 0.0, m["band"]["both_contained_pct"] or 0.0))
    print("")

    if not args.no_write:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print("结果已写入 %s" % out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
