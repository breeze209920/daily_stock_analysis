# -*- coding: utf-8 -*-
"""用真实 A 股日线验证 Quant Lab 强度权重的收敛性与样本外表现。

两步验证：

1. **收敛性**：固定同一批预测样本，反复执行 ``propose_weights``，
   观察权重向量与目标的最大偏差 ``max|Δw|`` 是否单调收敛到阈值以下；
2. **分块样本外**：按时间把样本切成若干折，只用较早的折训练权重，
   在紧随其后的折上比较「默认权重 vs 训练权重」的强度 IC、头部/尾部收益差与方向命中。

样例：

    python scripts/run_quant_lab_convergence.py
    python scripts/run_quant_lab_convergence.py --refresh --max-steps 400 --rounds 20
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.quant_lab.data import load_bars, normalize_frame  # noqa: E402
from src.quant_lab.feedback import propose_weights, rank_ic  # noqa: E402
from src.quant_lab.strength import (  # noqa: E402
    DEFAULT_WEIGHTS,
    DIMENSIONS,
    composite,
    save_weights,
)
from src.quant_lab.walkforward import run_walkforward  # noqa: E402

DEFAULT_CODES = "600519,000001,300750,601318,002594,600036,000858,601899"


def _fetch_or_load(
    code: str, cache_dir: Path, start: str, end: str, refresh: bool
) -> Tuple[pd.DataFrame, str]:
    path = cache_dir / f"{code}.csv"
    if path.exists() and not refresh:
        return load_bars(path), "cache"
    from data_provider import DataFetcherManager

    frame, source = DataFetcherManager().get_daily_data(
        code, start_date=start, end_date=end, days=900
    )
    normalized = normalize_frame(frame[["date", "open", "high", "low", "close", "volume"]])
    cache_dir.mkdir(parents=True, exist_ok=True)
    normalized.to_csv(path, index=False, encoding="utf-8-sig")
    return normalized, source


def build_samples(
    codes: Sequence[str],
    cache_dir: Path,
    start: str,
    end: str,
    refresh: bool,
    min_history: int,
    max_steps: Optional[int],
) -> Dict[str, Any]:
    samples: List[Dict[str, Any]] = []
    per_stock: List[Dict[str, Any]] = []
    for code in codes:
        try:
            frame, source = _fetch_or_load(code, cache_dir, start, end, refresh)
        except Exception as exc:  # noqa: BLE001 - 单标的失败不阻断整体验证
            per_stock.append({"code": code, "error": f"{type(exc).__name__}: {exc}"})
            continue
        result = run_walkforward(
            frame, code=code, min_history=min_history, max_steps=max_steps
        )
        summary = result.get("summary") or {}
        per_stock.append(
            {
                "code": code,
                "source": source,
                "bars": len(frame),
                "steps": result.get("steps", 0),
                "start_date": result.get("start_date"),
                "end_date": result.get("end_date"),
                "mape_mean_pct": summary.get("mape_mean_pct"),
                "direction_hit_rate_pct": summary.get("direction_hit_rate_pct"),
                "close_hit_1pct": ((summary.get("fields") or {}).get("close") or {}).get("hit_1pct_rate"),
                "available": result.get("available", False),
                "reason": result.get("reason"),
            }
        )
        for record in result.get("records") or []:
            if record.get("next_return_pct") is None:
                continue
            sample = {
                "code": code,
                "date": record.get("date"),
                "next_date": record.get("next_date"),
                "scores": (record.get("strength") or {}).get("dimensions") or {},
                "next_return_pct": record.get("next_return_pct"),
            }
            if sample["scores"]:
                samples.append(sample)
    return {"samples": samples, "per_stock": per_stock}


def strength_metrics(
    samples: Sequence[Dict[str, Any]], weights: Dict[str, float]
) -> Dict[str, Any]:
    if not samples:
        return {"samples": 0}
    composites: List[float] = []
    returns: List[float] = []
    hits = 0
    directional = 0
    for sample in samples:
        score = composite(sample["scores"], weights)["score"]
        ret = float(sample["next_return_pct"])
        composites.append(score)
        returns.append(ret)
        if abs(score - 50.0) >= 5.0:
            directional += 1
            if (score > 50.0 and ret > 0) or (score < 50.0 and ret < 0):
                hits += 1

    order = np.argsort(np.array(composites))
    tail = max(1, len(order) // 5)
    returns_array = np.array(returns)
    bottom = float(np.mean(returns_array[order[:tail]]))
    top = float(np.mean(returns_array[order[-tail:]]))
    return {
        "samples": len(samples),
        "rank_ic": rank_ic(composites, returns),
        "direction_hit_rate_pct": round(hits / directional * 100.0, 2) if directional else None,
        "top_minus_bottom_pct": round(top - bottom, 4),
        "top_mean_pct": round(top, 4),
        "bottom_mean_pct": round(bottom, 4),
    }


def converge(
    samples: Sequence[Dict[str, Any]],
    rounds: int,
    learning_rate: float,
    tolerance: float,
) -> Dict[str, Any]:
    weights = dict(DEFAULT_WEIGHTS)
    history: List[Dict[str, Any]] = []
    stable = 0
    for index in range(1, rounds + 1):
        proposal = propose_weights(samples, weights, learning_rate=learning_rate)
        updated = proposal["after"]
        max_delta = max(abs(updated[name] - weights[name]) for name in DIMENSIONS)
        history.append(
            {
                "round": index,
                "weights": updated,
                "target": proposal.get("target"),
                "evidence": proposal.get("dimensions"),
                "max_delta": round(max_delta, 6),
                "metrics": strength_metrics(samples, updated),
            }
        )
        weights = updated
        stable = stable + 1 if max_delta < tolerance else 0
        if stable >= 2:
            break
    last = history[-1]
    return {
        "weights": weights,
        "target": last.get("target"),
        "rounds": len(history),
        "converged": stable >= 2,
        "max_delta": last["max_delta"],
        "evidence": last.get("evidence"),
        "history": history,
    }


def fold_validate(
    samples: Sequence[Dict[str, Any]],
    folds: int,
    rounds: int,
    learning_rate: float,
    tolerance: float,
) -> List[Dict[str, Any]]:
    if not samples or folds < 2:
        return []
    dates = sorted({str(sample["date"]) for sample in samples})
    fold_size = max(1, len(dates) // folds)
    fold_of = {
        date: min(folds - 1, index // fold_size) for index, date in enumerate(dates)
    }
    rows: List[Dict[str, Any]] = []
    for fold in range(1, folds):
        train = [sample for sample in samples if fold_of[str(sample["date"])] < fold]
        test = [sample for sample in samples if fold_of[str(sample["date"])] == fold]
        if len(train) < 100 or len(test) < 20:
            continue
        trained = converge(train, rounds, learning_rate, tolerance)
        rows.append(
            {
                "fold": fold,
                "train_samples": len(train),
                "test_samples": len(test),
                "test_start": min(str(sample["date"]) for sample in test),
                "test_end": max(str(sample["date"]) for sample in test),
                "train_rounds": trained["rounds"],
                "train_converged": trained["converged"],
                "weights": trained["weights"],
                "default": strength_metrics(test, DEFAULT_WEIGHTS),
                "trained": strength_metrics(test, trained["weights"]),
            }
        )
    return rows


def _fmt_pct(value: Any, digits: int = 2) -> str:
    return "—" if value is None else f"{float(value):.{digits}f}%"


def _fmt_num(value: Any, digits: int = 3) -> str:
    return "—" if value is None else f"{float(value):.{digits}f}"


def build_html(payload: Dict[str, Any]) -> str:
    stock_rows = "\n".join(
        "<tr>"
        f"<td>{item.get('code')}</td><td>{item.get('bars', '—')}</td><td>{item.get('steps', '—')}</td>"
        f"<td>{item.get('start_date') or '—'}</td><td>{item.get('end_date') or '—'}</td>"
        f"<td>{_fmt_pct(item.get('mape_mean_pct'))}</td>"
        f"<td>{_fmt_pct(item.get('close_hit_1pct'))}</td>"
        f"<td>{_fmt_pct(item.get('direction_hit_rate_pct'))}</td>"
        "</tr>"
        for item in payload["per_stock"]
    )
    history_rows = "\n".join(
        "<tr>"
        f"<td>{item['round']}</td>"
        + "".join(f"<td>{_fmt_num(item['weights'].get(name))}</td>" for name in DIMENSIONS)
        + f"<td>{_fmt_num(item['max_delta'], 6)}</td>"
        f"<td>{_fmt_num((item['metrics'] or {}).get('rank_ic'), 4)}</td>"
        f"<td>{_fmt_pct((item['metrics'] or {}).get('direction_hit_rate_pct'))}</td>"
        f"<td>{_fmt_num((item['metrics'] or {}).get('top_minus_bottom_pct'), 3)}</td>"
        "</tr>"
        for item in payload["convergence"]["history"]
    )
    fold_rows = "\n".join(
        "<tr>"
        f"<td>{row['fold']}</td><td>{row['test_start']} → {row['test_end']}</td>"
        f"<td>{row['train_samples']}</td><td>{row['test_samples']}</td>"
        f"<td>{_fmt_num((row['default'] or {}).get('rank_ic'), 4)}</td>"
        f"<td>{_fmt_num((row['trained'] or {}).get('rank_ic'), 4)}</td>"
        f"<td>{_fmt_num((row['default'] or {}).get('top_minus_bottom_pct'), 3)}</td>"
        f"<td>{_fmt_num((row['trained'] or {}).get('top_minus_bottom_pct'), 3)}</td>"
        f"<td>{_fmt_pct((row['default'] or {}).get('direction_hit_rate_pct'))}</td>"
        f"<td>{_fmt_pct((row['trained'] or {}).get('direction_hit_rate_pct'))}</td>"
        "</tr>"
        for row in payload["folds"]
    )
    rate_rows = "\n".join(
        "<tr>"
        f"<td>{item['learning_rate']}</td><td>{item['rounds']}</td>"
        f"<td>{'是' if item['converged'] else '否'}</td>"
        f"<td>{_fmt_num(item['max_delta'], 6)}</td>"
        + "".join(f"<td>{_fmt_num(item['weights'].get(name), 4)}</td>" for name in DIMENSIONS)
        + "</tr>"
        for item in payload["convergence_by_rate"]
    )
    evidence = payload["convergence"].get("evidence") or {}
    evidence_rows = "\n".join(
        "<tr>"
        f"<td>{name}</td>"
        f"<td>{evidence.get(name, {}).get('directional', '—')}</td>"
        f"<td>{_fmt_pct(evidence.get(name, {}).get('hit_rate_pct'))}</td>"
        f"<td>{_fmt_num(evidence.get(name, {}).get('rank_ic'), 4)}</td>"
        f"<td>{_fmt_num(evidence.get(name, {}).get('gain'), 4)}</td>"
        f"<td>{_fmt_num(evidence.get(name, {}).get('target_weight'), 4)}</td>"
        "</tr>"
        for name in DIMENSIONS
    )
    head = "".join(f"<th>{name}</th>" for name in DIMENSIONS)
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8" />
<title>Quant Lab 收敛性验证</title>
<style>
 body{{margin:0;padding:32px;background:#0f1115;color:#e6e8ee;font-family:ui-sans-serif,system-ui,"Microsoft YaHei",sans-serif}}
 h1{{font-size:22px;margin:0 0 4px}} .sub{{color:#8b93a7;font-size:13px;margin-bottom:24px}}
 h2{{font-size:15px;margin:26px 0 10px;color:#c8cede}}
 table{{width:100%;border-collapse:collapse;font-size:12.5px;font-variant-numeric:tabular-nums}}
 th,td{{padding:7px 8px;border-bottom:1px solid #232833;text-align:left}}
 th{{color:#8b93a7;font-weight:500}} tr:hover td{{background:#151922}}
 .note{{color:#8b93a7;font-size:12px;margin-top:8px;line-height:1.6}}
</style></head><body>
<h1>Quant Lab 收敛性验证</h1>
<div class="sub">{payload['config']['start']} → {payload['config']['end']} ·
 {len(payload['per_stock'])} 只标的 · 生成于 {payload['generated_at']}</div>
<h2>真实行情前推表现</h2>
<table><tr><th>代码</th><th>日线</th><th>步数</th><th>起始</th><th>结束</th><th>收盘 MAPE</th><th>1% 命中</th><th>方向命中</th></tr>
{stock_rows}</table>
<h2>权重收敛轨迹</h2>
<table><tr><th>轮次</th>{head}<th>max|Δw|</th><th>强度 IC</th><th>方向命中</th><th>头尾收益差</th></tr>
{history_rows}</table>
<div class="note">收敛判定：连续 2 轮 max|Δw| &lt; {payload['config']['tolerance']}；最终 converged =
 {payload['convergence']['converged']}，共 {payload['convergence']['rounds']} 轮。</div>
<h2>分维度证据</h2>
<table><tr><th>维度</th><th>方向样本</th><th>方向命中</th><th>秩相关 IC</th><th>gain</th><th>目标权重</th></tr>
{evidence_rows}</table>
<div class="note">命中率接近 50%、IC 接近 0 表示该维度在这批样本上没有稳定方向性，
其目标权重会回落到先验附近；这是模型无增量时的正常表现，不是调参失败。</div>
<h2>多学习率固定点</h2>
<table><tr><th>学习率</th><th>轮次</th><th>收敛</th><th>max|Δw|</th>{head}</tr>
{rate_rows}</table>
<div class="note">不同学习率应收敛到同一目标权重，只影响所需轮次。</div>
<h2>分块样本外对比</h2>
<table><tr><th>折</th><th>测试区间</th><th>训练样本</th><th>测试样本</th>
<th>IC(默认)</th><th>IC(训练)</th><th>头尾差(默认)</th><th>头尾差(训练)</th>
<th>命中(默认)</th><th>命中(训练)</th></tr>
{fold_rows}</table>
<div class="note">训练权重只使用测试折之前的样本；IC 为强度总分与次日收益的 Spearman 相关。
真实市场结果若与默认权重无显著差异，说明当前四维信号尚未提供稳定增量，不应据此加仓。</div>
</body></html>
"""


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Quant Lab 真实 A 股收敛性验证")
    parser.add_argument("--codes", default=DEFAULT_CODES)
    parser.add_argument("--start", default="2024-01-01")
    parser.add_argument("--end", default=datetime.now().strftime("%Y-%m-%d"))
    parser.add_argument("--cache-dir", default="data/quant_lab/bars")
    parser.add_argument("--out", default="reports/quant_lab_convergence")
    parser.add_argument("--min-history", type=int, default=180)
    parser.add_argument("--max-steps", type=int, default=300)
    parser.add_argument("--rounds", type=int, default=15)
    parser.add_argument("--learning-rate", type=float, default=0.35)
    parser.add_argument("--learning-rates", default="0.15,0.35,0.7", help="附加对比的学习率列表")
    parser.add_argument("--tolerance", type=float, default=0.002)
    parser.add_argument("--folds", type=int, default=4)
    parser.add_argument("--refresh", action="store_true", help="忽略缓存，重新抓取真实行情")
    args = parser.parse_args(argv)

    codes = [code.strip() for code in args.codes.split(",") if code.strip()]
    cache_dir = Path(args.cache_dir)
    built = build_samples(
        codes, cache_dir, args.start, args.end, args.refresh, args.min_history, args.max_steps
    )
    samples = built["samples"]
    if not samples:
        print("[convergence] 没有可用样本", file=sys.stderr)
        return 2

    rates = {
        round(float(item), 4)
        for item in args.learning_rates.split(",")
        if item.strip()
    }
    rates.add(round(args.learning_rate, 4))
    convergence_by_rate = {
        rate: converge(samples, args.rounds, rate, args.tolerance) for rate in sorted(rates)
    }
    convergence = convergence_by_rate[round(args.learning_rate, 4)]
    folds = fold_validate(samples, args.folds, args.rounds, args.learning_rate, args.tolerance)

    payload = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "config": {
            "codes": codes,
            "start": args.start,
            "end": args.end,
            "min_history": args.min_history,
            "max_steps": args.max_steps,
            "rounds": args.rounds,
            "learning_rate": args.learning_rate,
            "tolerance": args.tolerance,
            "folds": args.folds,
        },
        "per_stock": built["per_stock"],
        "total_samples": len(samples),
        "default_metrics": strength_metrics(samples, DEFAULT_WEIGHTS),
        "final_metrics": strength_metrics(samples, convergence["weights"]),
        "convergence": convergence,
        "convergence_by_rate": [
            {
                "learning_rate": rate,
                "rounds": item["rounds"],
                "converged": item["converged"],
                "max_delta": item["max_delta"],
                "weights": item["weights"],
            }
            for rate, item in convergence_by_rate.items()
        ],
        "folds": folds,
    }

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = out_dir / f"convergence_{stamp}.json"
    html_path = out_dir / f"convergence_{stamp}.html"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    html_path.write_text(build_html(payload), encoding="utf-8")
    save_weights(
        convergence["weights"], out_dir / "state", meta={"source": "convergence_validation", "samples": len(samples)}
    )

    print(f"[convergence] 样本 {len(samples)} 条，标的 {len([s for s in built['per_stock'] if s.get('available')])} 只")
    print(f"  收敛: {convergence['converged']}  轮次 {convergence['rounds']}  max|Δw|={convergence['max_delta']}")
    print("  最终权重: " + "  ".join(f"{name} {convergence['weights'][name]:.4f}" for name in DIMENSIONS))
    for item in payload["convergence_by_rate"]:
        print(f"    lr={item['learning_rate']}: 轮次={item['rounds']} 收敛={item['converged']} "
              f"max|Δw|={item['max_delta']}")
    evidence = convergence.get("evidence") or {}
    for name in DIMENSIONS:
        detail = evidence.get(name) or {}
        print(f"    {name}: 命中={detail.get('hit_rate_pct')}% IC={detail.get('rank_ic')} "
              f"gain={detail.get('gain')} target={detail.get('target_weight')}")
    default_m = payload["default_metrics"]
    final_m = payload["final_metrics"]
    print(f"  默认权重: IC={default_m.get('rank_ic')}  头尾差={default_m.get('top_minus_bottom_pct')}%  "
          f"命中={default_m.get('direction_hit_rate_pct')}%")
    print(f"  收敛权重: IC={final_m.get('rank_ic')}  头尾差={final_m.get('top_minus_bottom_pct')}%  "
          f"命中={final_m.get('direction_hit_rate_pct')}%")
    for row in folds:
        print(f"  折 {row['fold']} {row['test_start']}~{row['test_end']}: "
              f"IC {row['default'].get('rank_ic')}→{row['trained'].get('rank_ic')}  "
              f"头尾差 {row['default'].get('top_minus_bottom_pct')}→{row['trained'].get('top_minus_bottom_pct')}  "
              f"命中 {row['default'].get('direction_hit_rate_pct')}→{row['trained'].get('direction_hit_rate_pct')}")
    print(f"  报告: {json_path}")
    print(f"        {html_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
