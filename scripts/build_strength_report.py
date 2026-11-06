# -*- coding: utf-8 -*-
"""生成「区间 + 概率 + 相对强弱」自包含 HTML 报告（离线、只读）。

报告回答三件事
--------------
1. **区间准不准**：用预测台账逐日核对 80% 收盘区间的实测覆盖率与带宽；
2. **概率偏不偏**：模型收涨概率的 Brier 分数（校准前 vs 校准后）；
3. **强弱是不是板块 beta**：同一批股票的全市场分位 vs 行业中性分位，
   板块普涨时有多少票从「偏强/强势领涨」被降档。

同时把 Top N 个股画成 OHLC K 线：历史日线 + 次日预测四价 + 收盘区间带，
让「算法输出的数字」与「肉眼看到的形状」能互相对照。

参数
----
默认读取 ``data/range_prob_strength_config.json``（见
``src/services/quant/strength_config.py``），命令行可临时覆盖，便于做 A/B：

    .venv/bin/python scripts/build_strength_report.py --top 12 --days 60
    .venv/bin/python scripts/build_strength_report.py --level 0.9 --sigma-scale 2.2
    .venv/bin/python scripts/build_strength_report.py --strength-mode global

产物
----
``reports/strength_report_<目标日>_<时间戳>.html``（单文件，无外部依赖）。
退出码：0 正常；2 全量四价文件缺失（没有可展示的预测）。
"""

from __future__ import annotations

import argparse
import html
import math
import sqlite3
import statistics
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.services.kronos import range_probability as rp  # noqa: E402
from src.services.quant import industry_map  # noqa: E402
from src.services.quant import relative_strength as rs  # noqa: E402
from src.services.quant import strength_config  # noqa: E402

DEFAULT_OUT_DIR = ROOT / "reports"
SWEEP_LEVELS = (0.60, 0.70, 0.80, 0.90)
SWEEP_SCALES = (1.0, 1.2, 1.5, 1.8, 2.2)
BAND_STRONG = {"强势领涨", "偏强"}
BAND_WEAK = {"偏弱", "弱势领跌"}
#: 台账 ``prob_sigma_pct`` 落库时已乘过生产系数（``service._PROB_SIGMA_SCALE``）；
#: 扫描前先还原成「理论单日 σ」，否则配置里的 sigma_scale 会被重复放大一次。
#: 该值只用于报告换算，不改变生产口径。
LEDGER_SIGMA_DESCALE = 1.8


# ── 数据读取 ────────────────────────────────────────────────────────────────
def _num(value: Any) -> Optional[float]:
    return float(value) if isinstance(value, (int, float)) and math.isfinite(float(value)) else None


def _resolve_target_date(items: Dict[str, Dict[str, Any]]) -> Optional[str]:
    """取覆盖最多标的的目标日（同日多批次时以样本量优先，再按日期新到旧）。"""
    counts: Dict[str, int] = {}
    for row in items.values():
        day = str((row or {}).get("target_date") or "")[:10]
        if day:
            counts[day] = counts.get(day, 0) + 1
    if not counts:
        return None
    return max(counts.items(), key=lambda pair: (pair[1], pair[0]))[0]


def load_full_items() -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    from src.services.quant.next_day_four_price_all import load_payload

    payload = load_payload()
    items = payload.get("items") if isinstance(payload, dict) else None
    return (items if isinstance(items, dict) else {}), (payload if isinstance(payload, dict) else {})


def _copy_items(items: Dict[str, Dict[str, Any]], target: Optional[str] = None) -> Dict[str, Dict[str, Any]]:
    """复制并补齐 ``code``（文件以代码为键，行内不一定带 code）。

    传 ``target`` 时只保留该目标日；老文件没有 target_date 的行也保留（按未知日处理）。
    """
    copied: Dict[str, Dict[str, Any]] = {}
    for code, row in (items or {}).items():
        if not isinstance(row, dict):
            continue
        item = dict(row)
        item["code"] = str(item.get("code") or code)
        day = str(item.get("target_date") or "")[:10]
        if target and day and day != target:
            continue
        copied[str(code)] = item
    return copied


def load_history(codes: Sequence[str], days: int) -> Dict[str, List[Dict[str, Any]]]:
    """从本地仓库批量读取近 ``days`` 根日线；失败返回空字典（报告降级为无图）。"""
    codes = [str(code) for code in codes if str(code)]
    if not codes:
        return {}
    try:
        from src.services.kronos.service import _resolve_warehouse_path
        from src.utils.duckdb_read import open_duckdb_readonly

        path = _resolve_warehouse_path()
        if not path.is_file():
            return {}
        placeholders = ",".join("?" for _ in codes)
        conn = open_duckdb_readonly(str(path))
        try:
            frame = conn.execute(
                f"""
                SELECT code, trade_date, open, high, low, close
                  FROM daily_bars
                 WHERE code IN ({placeholders})
                 ORDER BY code, trade_date
                """,
                codes,
            ).df()
        finally:
            conn.close()
    except Exception as exc:  # noqa: BLE001 - 图表是增强项，仓库不可用不应让报告失败
        print(f"[report] 日线仓库读取失败：{exc}", file=sys.stderr)
        return {}

    out: Dict[str, List[Dict[str, Any]]] = {}
    for record in frame.to_dict("records"):
        code = str(record.get("code") or "")
        bar = {
            "date": str(record.get("trade_date") or "")[:10],
            "open": _num(record.get("open")),
            "high": _num(record.get("high")),
            "low": _num(record.get("low")),
            "close": _num(record.get("close")),
        }
        if not all(bar[key] and bar[key] > 0 for key in ("open", "high", "low", "close")):
            continue
        out.setdefault(code, []).append(bar)
    return {code: bars[-int(days):] for code, bars in out.items() if bars}


def load_ledger_rows(days: int) -> List[Dict[str, Any]]:
    """读取已核对台账行（只读）；库缺失/老库缺列时返回空列表。"""
    from src.services.kronos.next_day_ledger import ledger_db_path

    path = Path(ledger_db_path())
    if not path.is_file():
        return []
    cutoff = (date.today() - timedelta(days=max(1, int(days)))).isoformat()
    try:
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)
    except sqlite3.Error:
        return []
    try:
        conn.row_factory = sqlite3.Row
        columns = {row[1] for row in conn.execute("PRAGMA table_info(next_day_forecasts)")}
        wanted = (
            "target_date", "anchor_close", "actual_close", "pred_close",
            "prob_up", "prob_raw", "prob_sigma_pct", "range_low", "range_high",
            "engine_tier", "actual_quality_reason",
        )
        select = ", ".join(col if col in columns else f"NULL AS {col}" for col in wanted)
        sql = (
            f"SELECT {select} FROM next_day_forecasts "
            "WHERE actual_close IS NOT NULL AND anchor_close > 0 AND target_date >= ? "
            "ORDER BY target_date"
        )
        return [dict(row) for row in conn.execute(sql, (cutoff,)).fetchall()]
    except sqlite3.Error:
        return []
    finally:
        conn.close()


# ── 指标计算 ────────────────────────────────────────────────────────────────
def _sigma_from_bars(bars: Sequence[Dict[str, Any]], window: int = 20) -> Optional[float]:
    """单日相对 σ（%）：近 N 日收盘对数收益标准差；样本不足返回 None。"""
    closes = [float(bar["close"]) for bar in bars if _num(bar.get("close"))]
    if len(closes) < 3:
        return None
    tail = closes[-(int(window) + 1):]
    returns = [math.log(tail[idx] / tail[idx - 1]) for idx in range(1, len(tail)) if tail[idx - 1] > 0]
    if len(returns) < 2:
        return None
    value = statistics.pstdev(returns) * 100.0
    return value if math.isfinite(value) and value > 0 else None


def ledger_kpi(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """台账 KPI：MAPE / 方向命中 / 区间覆盖率 / Brier（校准前后）。"""
    usable = [row for row in rows if not str(row.get("actual_quality_reason") or "").strip()]
    mape_values: List[float] = []
    anchor_values: List[float] = []
    direction_n = direction_ok = 0
    coverage_n = coverage_ok = 0
    brier_pairs: List[Tuple[float, int]] = []
    raw_pairs: List[Tuple[float, int]] = []
    for row in usable:
        anchor = _num(row.get("anchor_close"))
        actual = _num(row.get("actual_close"))
        pred = _num(row.get("pred_close"))
        if not (anchor and actual):
            continue
        if pred:
            mape_values.append(abs(pred - actual) / actual * 100.0)
            anchor_values.append(abs(anchor - actual) / actual * 100.0)
        move = (actual - anchor) / anchor * 100.0
        # 预测价与锚点相同说明模型没给方向，不计入方向命中（否则会被当成看跌）。
        if pred and abs(pred - anchor) > 1e-9 and abs(move) >= 0.2:
            direction_n += 1
            direction_ok += int((pred - anchor > 0) == (actual - anchor > 0))
        low, high = _num(row.get("range_low")), _num(row.get("range_high"))
        if low is not None and high is not None:
            coverage_n += 1
            coverage_ok += int(low <= actual <= high)
        label = 1 if actual > anchor else 0
        prob = _num(row.get("prob_up"))
        if prob is not None:
            brier_pairs.append((max(0.0, min(1.0, prob / 100.0)), label))
        raw = _num(row.get("prob_raw"))
        if raw is not None:
            raw_pairs.append((max(0.0, min(1.0, raw / 100.0)), label))

    def _brier(pairs: Sequence[Tuple[float, int]]) -> Optional[float]:
        return round(sum((p - y) ** 2 for p, y in pairs) / len(pairs), 4) if pairs else None

    return {
        "verified": len(usable),
        "mape_pct": round(sum(mape_values) / len(mape_values), 3) if mape_values else None,
        "anchor_mape_pct": (
            round(sum(anchor_values) / len(anchor_values), 3) if anchor_values else None
        ),
        "direction_hit_pct": (
            round(direction_ok / direction_n * 100.0, 2) if direction_n else None
        ),
        "direction_n": direction_n,
        "coverage_pct": round(coverage_ok / coverage_n * 100.0, 2) if coverage_n else None,
        "coverage_n": coverage_n,
        "brier": _brier(brier_pairs),
        "brier_n": len(brier_pairs),
        "brier_raw": _brier(raw_pairs),
        "brier_raw_n": len(raw_pairs),
    }


def range_sweep(rows: Sequence[Dict[str, Any]]) -> Dict[str, Any]:
    """参数 → 指标：σ 放大系数 × 覆盖目标的实测覆盖率与平均带宽。

    只使用台账里带 ``prob_sigma_pct`` 的行（该列后加，历史覆盖有限），
    因此结果会标注样本量；样本不足时只展示、不自动改配置。
    """
    samples = []
    for row in rows:
        if str(row.get("actual_quality_reason") or "").strip():
            continue
        anchor = _num(row.get("anchor_close"))
        actual = _num(row.get("actual_close"))
        sigma = _num(row.get("prob_sigma_pct"))
        if anchor and actual and sigma and sigma > 0:
            samples.append((anchor, actual, sigma / 100.0 / LEDGER_SIGMA_DESCALE))
    cells: List[Dict[str, Any]] = []
    for level in SWEEP_LEVELS:
        z = rp.level_z(level)
        row_cells = []
        for scale in SWEEP_SCALES:
            covered = 0
            widths = []
            for anchor, actual, sigma in samples:
                half = z * sigma * scale
                low, high = anchor * (1 - half), anchor * (1 + half)
                covered += int(low <= actual <= high)
                widths.append(half * 200.0)
            n = len(samples)
            coverage = round(covered / n * 100.0, 1) if n else None
            row_cells.append(
                {
                    "scale": scale,
                    "coverage_pct": coverage,
                    "width_pct": round(sum(widths) / len(widths), 2) if widths else None,
                    "gap": round(abs(coverage - level * 100.0), 1) if coverage is not None else None,
                    "best": False,
                }
            )
        valid = [cell for cell in row_cells if cell["gap"] is not None]
        if valid:
            min(valid, key=lambda cell: (cell["gap"], cell["width_pct"] or 0))["best"] = True
        cells.append({"level": level, "cells": row_cells})
    return {"n": len(samples), "levels": list(SWEEP_LEVELS), "scales": list(SWEEP_SCALES), "rows": cells}


def strength_bias(items: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """量化「板块普涨」偏差：全市场强势票里，有多少在组内并不强。"""
    global_bands: Dict[str, int] = {}
    industry_bands: Dict[str, int] = {}
    industries: Dict[str, Dict[str, Any]] = {}
    demoted_total = 0
    mapped = 0
    for code, item in items.items():
        global_band = str(item.get("rel_strength_band") or "")
        if global_band:
            global_bands[global_band] = global_bands.get(global_band, 0) + 1
        industry_band = str(item.get("rel_strength_industry_band") or "")
        name = str(item.get("rel_strength_industry_name") or "")
        if industry_band:
            industry_bands[industry_band] = industry_bands.get(industry_band, 0) + 1
        if not name:
            continue
        mapped += 1
        bucket = industries.setdefault(
            name, {"name": name, "n": 0, "global_strong": 0, "industry_strong": 0, "sum_pct": 0.0}
        )
        bucket["n"] += 1
        value = _num(item.get("rel_strength_return_pct"))
        if value is not None:
            bucket["sum_pct"] += value
        if global_band in BAND_STRONG:
            bucket["global_strong"] += 1
        if industry_band in BAND_STRONG:
            bucket["industry_strong"] += 1
        if global_band in BAND_STRONG and industry_band and industry_band not in BAND_STRONG:
            demoted_total += 1
    groups = []
    for bucket in industries.values():
        item = {
            "name": bucket["name"],
            "n": bucket["n"],
            "avg_pct": round(bucket["sum_pct"] / bucket["n"], 2) if bucket["n"] else None,
            "global_strong": bucket["global_strong"],
            "industry_strong": bucket["industry_strong"],
            "demoted": bucket["global_strong"] - bucket["industry_strong"],
        }
        groups.append(item)
    groups.sort(key=lambda row: (-row["demoted"], -row["n"]))
    return {
        "mapped": mapped,
        "demoted_total": demoted_total,
        "global_bands": global_bands,
        "industry_bands": industry_bands,
        "groups": groups,
    }


# ── 报告数据组装 ────────────────────────────────────────────────────────────
def _chart_payload(
    bars: Sequence[Dict[str, Any]],
    item: Dict[str, Any],
    sigma_pct: Optional[float],
    config: Dict[str, Any],
) -> Dict[str, Any]:
    close = _num(item.get("close"))
    anchor = _num(item.get("prev_close")) or (float(bars[-1]["close"]) if bars else None)
    change_pct = rs._return_pct(item)
    level = float(config["range"]["level"])
    scale = float(config["range"]["sigma_scale"])
    range_low = _num(item.get("range_low"))
    range_high = _num(item.get("range_high"))
    range_source = "file"
    if anchor and sigma_pct:
        # 报告口径：按当前配置重算，保证「参数 → 展示」一致；文件值只作对照。
        calc_low, calc_high, _, calc_source = rp.canonical_close_range(
            anchor, sigma_pct / 100.0, level=level, sigma_scale_override=scale
        )
        range_low, range_high, range_source = calc_low, calc_high, calc_source
    prob = _num(item.get("prob_up"))
    prob_source = str(item.get("prob_source") or "file")
    if not config["probability"]["calibration_enabled"]:
        raw = _num(item.get("prob_raw"))
        if raw is not None:
            prob, prob_source = raw, "raw（未校准）"
    if prob is None and change_pct is not None and sigma_pct:
        prob = rp.prob_up_from_expected(change_pct, sigma_pct)
        prob_source = "report:normal-cdf"
    return {
        "bars": list(bars),
        "pred": {
            "open": _num(item.get("open")),
            "high": _num(item.get("high")),
            "low": _num(item.get("low")),
            "close": close,
        },
        "anchor": anchor,
        "change_pct": change_pct,
        "sigma_pct": round(sigma_pct, 2) if sigma_pct else None,
        "range_low": range_low,
        "range_high": range_high,
        "range_level": level,
        "range_source": range_source,
        "range_file_low": _num(item.get("range_low")),
        "range_file_high": _num(item.get("range_high")),
        "prob_up": prob,
        "prob_source": prob_source,
        "prob_raw": _num(item.get("prob_raw")),
        "target_date": str(item.get("target_date") or "")[:10],
        "as_of_date": str(item.get("as_of_date") or "")[:10],
    }


def assemble(
    items: Dict[str, Dict[str, Any]],
    config: Dict[str, Any],
    *,
    history: Optional[Dict[str, List[Dict[str, Any]]]] = None,
    ledger_rows: Optional[Sequence[Dict[str, Any]]] = None,
    target_date: Optional[str] = None,
    industry_lookup: Optional[rs.IndustryOf] = None,
    top_n: Optional[int] = None,
) -> Dict[str, Any]:
    """把全量四价 + 日线 + 台账组装成报告数据（纯计算，便于测试）。"""
    history = history or {}
    ledger_rows = list(ledger_rows or [])
    resolved = target_date or _resolve_target_date(items or {})
    copied = _copy_items(items, resolved)

    lookup = industry_lookup or industry_map.industry_of
    bands = strength_config.bands_of(config)
    strength_meta = rs.attach_relative_strength(
        copied,
        industry_of=lookup if config["strength"]["mode"] == "industry" else None,
        min_industry_size=int(config["strength"]["min_industry_size"]),
        min_samples=int(config["strength"]["min_samples"]),
        bands=bands,
    )

    top_n = int(top_n or config["report"]["top_n"])
    effective_field = (
        "rel_strength_industry_pct"
        if strength_meta.get("industry", {}).get("applied")
        else "rel_strength_pct"
    )
    rankable = [row for row in copied.values() if _num(row.get(effective_field)) is not None]
    rankable.sort(
        key=lambda row: (
            float(row.get(effective_field) or 0.0),
            _num(row.get("rel_strength_return_pct")) or -1e9,
        ),
        reverse=True,
    )
    selected = rankable[:top_n]

    cards = []
    for row in selected:
        code = str(row.get("code") or "")
        bars = list(history.get(code) or [])
        sigma = _sigma_from_bars(bars) if bars else None
        chart = _chart_payload(bars, row, sigma, config)
        cards.append(
            {
                "code": code,
                "name": row.get("name") or code,
                "industry": row.get("rel_strength_industry_name") or "—",
                "global_pct": _num(row.get("rel_strength_pct")),
                "global_band": row.get("rel_strength_band"),
                "industry_pct": _num(row.get("rel_strength_industry_pct")),
                "industry_band": row.get("rel_strength_industry_band"),
                "industry_n": _num(row.get("rel_strength_industry_n")),
                "source": row.get("source") or "engine",
                "rank_return_pct": _num(row.get("rel_strength_return_pct")),
                "rank_basis": row.get("rel_strength_return_basis"),
                "chart": chart,
            }
        )

    return {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "target_date": resolved,
        "as_of_date": next(
            (str(row.get("as_of_date") or "")[:10] for row in copied.values() if row.get("as_of_date")),
            None,
        ),
        "universe": len(copied),
        "config": config,
        "config_echo": strength_config.describe(config),
        "strength_meta": strength_meta,
        "effective_field": effective_field,
        "cards": cards,
        "kpi": ledger_kpi(ledger_rows),
        "sweep": range_sweep(ledger_rows),
        "bias": strength_bias(copied),
        "industries": industry_map.describe(),
    }


# ── HTML 渲染 ───────────────────────────────────────────────────────────────
def _fmt(value: Optional[float], digits: int = 2, suffix: str = "") -> str:
    if value is None or (isinstance(value, float) and not math.isfinite(value)):
        return "—"
    return f"{value:.{digits}f}{suffix}"


def _svg_chart(chart: Dict[str, Any], title: str) -> str:
    bars = chart.get("bars") or []
    pred = chart.get("pred") or {}
    if not bars:
        # 只有预测值、没有历史 K 线时不画「孤立蜡烛」，避免读成真实走势。
        return f'<div class="chart-empty">{html.escape(title)}：无日线数据</div>'
    width, height = 660, 250
    left, right, top, bottom = 10, 66, 16, 30
    plot_w, plot_h = width - left - right, height - top - bottom
    prices: List[float] = []
    for bar in bars:
        prices.extend([bar["low"], bar["high"]])
    for key in ("low", "high", "open", "close"):
        value = _num(pred.get(key))
        if value:
            prices.append(value)
    for key in ("range_low", "range_high"):
        value = _num(chart.get(key))
        if value:
            prices.append(value)
    if not prices:
        return f'<div class="chart-empty">{html.escape(title)}：无日线数据</div>'
    lo, hi = min(prices), max(prices)
    if hi <= lo:
        hi = lo + 0.01

    def y(price: float) -> float:
        return top + (hi - price) / (hi - lo) * plot_h

    slots = len(bars) + 1
    step = plot_w / max(1, slots)
    body_w = max(2.0, step * 0.58)
    parts: List[str] = [
        f'<svg class="kline" viewBox="0 0 {width} {height}" role="img" aria-label="{html.escape(title)}">',
        f'<rect x="0" y="0" width="{width}" height="{height}" fill="#ffffff"/>',
    ]
    for idx in range(5):
        price = lo + (hi - lo) * idx / 4
        yy = y(price)
        parts.append(
            f'<line x1="{left}" y1="{yy:.1f}" x2="{left + plot_w}" y2="{yy:.1f}" '
            'stroke="#eef1f5" stroke-width="1"/>'
        )
        parts.append(
            f'<text x="{left + plot_w + 6}" y="{yy + 3:.1f}" fill="#8a94a6" font-size="10">'
            f'{price:.2f}</text>'
        )
    # 收盘区间带（只覆盖预测那一格，避免误读成历史区间）
    range_low, range_high = _num(chart.get("range_low")), _num(chart.get("range_high"))
    pred_x = left + (len(bars) + 0.5) * step
    if range_low and range_high:
        y_low, y_high = y(range_low), y(range_high)
        band_x = max(left, pred_x - step * 0.85)
        parts.append(
            f'<rect x="{band_x:.1f}" y="{min(y_low, y_high):.1f}" '
            f'width="{min(step * 1.7, left + plot_w - band_x):.1f}" '
            f'height="{abs(y_low - y_high):.1f}" fill="#4a7cff" fill-opacity="0.10" '
            f'stroke="#4a7cff" stroke-opacity="0.35" stroke-dasharray="3 3"/>'
        )
        parts.append(
            f'<text x="{band_x + 2:.1f}" y="{min(y_low, y_high) - 3:.1f}" fill="#4a7cff" '
            f'font-size="9">{int(chart.get("range_level", 0.8) * 100)}% 区间</text>'
        )
    # 历史 K 线
    closes = []
    for idx, bar in enumerate(bars):
        cx = left + (idx + 0.5) * step
        up = bar["close"] >= bar["open"]
        color = "#d94a4a" if up else "#2f9e63"
        parts.append(
            f'<line x1="{cx:.1f}" y1="{y(bar["high"]):.1f}" x2="{cx:.1f}" '
            f'y2="{y(bar["low"]):.1f}" stroke="{color}" stroke-width="1"/>'
        )
        y_open, y_close = y(bar["open"]), y(bar["close"])
        body_x = cx - body_w / 2
        body_y = min(y_open, y_close)
        parts.append(
            f'<rect x="{body_x:.1f}" y="{body_y:.1f}" width="{body_w:.1f}" '
            f'height="{max(1.0, abs(y_open - y_close)):.1f}" fill="{color}" fill-opacity="0.85"/>'
        )
        closes.append((cx, y(bar["close"])))
    if len(closes) > 1:
        points = " ".join(f"{x:.1f},{yy:.1f}" for x, yy in closes)
        parts.append(
            f'<polyline points="{points}" fill="none" stroke="#8a94a6" stroke-width="1" '
            'stroke-opacity="0.45"/>'
        )
    # 次日预测 K 线（虚线描边，和真实 K 线区分）
    if all(_num(pred.get(key)) for key in ("open", "high", "low", "close")):
        color = "#4a7cff"
        parts.append(
            f'<line x1="{pred_x:.1f}" y1="{y(pred["high"]):.1f}" x2="{pred_x:.1f}" '
            f'y2="{y(pred["low"]):.1f}" stroke="{color}" stroke-width="1.4" '
            'stroke-dasharray="3 2"/>'
        )
        y_open, y_close = y(pred["open"]), y(pred["close"])
        parts.append(
            f'<rect x="{pred_x - body_w / 2:.1f}" y="{min(y_open, y_close):.1f}" '
            f'width="{body_w:.1f}" height="{max(1.5, abs(y_open - y_close)):.1f}" '
            f'fill="#ffffff" stroke="{color}" stroke-width="1.4"/>'
        )
        parts.append(
            f'<text x="{pred_x + body_w / 2 + 3:.1f}" y="{y(pred["close"]) + 3:.1f}" '
            f'fill="{color}" font-size="10">预测 {pred["close"]:.2f}</text>'
        )
    # 轴标签：左侧起点、右侧终点，目标日单独放右上角，避免三个日期挤在一行。
    if bars:
        parts.append(
            f'<text x="{left}" y="{height - 8}" fill="#8a94a6" font-size="10">{bars[0]["date"]}</text>'
        )
        parts.append(
            f'<text x="{left + plot_w}" y="{height - 8}" fill="#8a94a6" font-size="10" '
            f'text-anchor="end">{bars[-1]["date"]}</text>'
        )
    target = str(chart.get("target_date") or "")
    if target:
        parts.append(
            f'<text x="{left + plot_w}" y="{top + 10}" fill="#4a7cff" font-size="10" '
            f'text-anchor="end">目标日 {target}</text>'
        )
    parts.append("</svg>")
    return "".join(parts)


def _kpi_card(label: str, value: str, sub: str = "") -> str:
    return (
        '<div class="kpi"><div class="kpi-label">'
        + html.escape(label)
        + '</div><div class="kpi-value">'
        + html.escape(value)
        + "</div>"
        + (f'<div class="kpi-sub">{html.escape(sub)}</div>' if sub else "")
        + "</div>"
    )


def _band_pill(band: Optional[str]) -> str:
    if not band:
        return '<span class="pill muted">—</span>'
    cls = "strong" if band in BAND_STRONG else ("weak" if band in BAND_WEAK else "neutral")
    return f'<span class="pill {cls}">{html.escape(band)}</span>'


def render_html(data: Dict[str, Any]) -> str:
    cfg = data["config"]
    kpi = data["kpi"]
    sweep = data["sweep"]
    bias = data["bias"]
    cards = data["cards"]
    echo = data["config_echo"]

    kpi_html = "".join(
        [
            _kpi_card("已核对样本", f"{kpi['verified']}", f"近 {echo['ledger_days']} 天"),
            _kpi_card(
                "收盘 MAPE",
                _fmt(kpi["mape_pct"], 2, "%"),
                f"锚点基线 {_fmt(kpi['anchor_mape_pct'], 2, '%')}",
            ),
            _kpi_card(
                "方向命中",
                _fmt(kpi["direction_hit_pct"], 1, "%"),
                f"n={kpi['direction_n']}",
            ),
            _kpi_card(
                "区间覆盖率",
                _fmt(kpi["coverage_pct"], 1, "%"),
                f"n={kpi['coverage_n']}（目标 {int(cfg['range']['level'] * 100)}%）",
            ),
            _kpi_card(
                "Brier（校准后）",
                _fmt(kpi["brier"], 3),
                f"n={kpi['brier_n']}｜校准前 {_fmt(kpi['brier_raw'], 3)}",
            ),
        ]
    )

    sweep_head = "".join(
        f"<th>σ × {scale:g}</th>" for scale in sweep["scales"]
    )
    sweep_rows = []
    for row in sweep["rows"]:
        cells = []
        for cell in row["cells"]:
            cls = "best" if cell["best"] else ""
            coverage = _fmt(cell["coverage_pct"], 1, "%")
            width = _fmt(cell["width_pct"], 2, "%")
            cells.append(
                f'<td class="{cls}"><strong>{coverage}</strong><span>带宽 {width}</span></td>'
            )
        sweep_rows.append(
            f"<tr><th>{int(row['level'] * 100)}%</th>{''.join(cells)}</tr>"
        )
    sweep_note = (
        f"样本 n={sweep['n']}（仅台账中带单日 σ 的行，已还原为理论 σ，避免重复放大）。"
        if sweep["n"] >= 20
        else f"样本 n={sweep['n']}，低于 20，结果仅供参考，不自动改配置。"
    )

    global_bands = bias["global_bands"]
    industry_bands = bias["industry_bands"]
    band_order = [label for _, label in strength_config.DEFAULT_BANDS]
    band_rows = []
    for label in band_order:
        band_rows.append(
            f"<tr><td>{html.escape(label)}</td><td>{global_bands.get(label, 0)}</td>"
            f"<td>{industry_bands.get(label, 0)}</td></tr>"
        )

    industry_rows = []
    for group in bias["groups"][:12]:
        industry_rows.append(
            "<tr>"
            f"<td>{html.escape(group['name'])}</td>"
            f"<td>{group['n']}</td>"
            f"<td>{_fmt(group['avg_pct'], 2, '%')}</td>"
            f"<td>{group['global_strong']}</td>"
            f"<td>{group['industry_strong']}</td>"
            f"<td class=\"{'warn' if group['demoted'] > 0 else ''}\">{group['demoted']}</td>"
            "</tr>"
        )

    card_html = []
    for card in cards:
        chart = card["chart"]
        card_html.append(
            '<section class="stock">'
            '<div class="stock-head">'
            f'<div><span class="code">{html.escape(card["code"])}</span>'
            f'<span class="name">{html.escape(str(card["name"]))}</span></div>'
            f'<span class="industry">{html.escape(str(card["industry"]))}</span>'
            "</div>"
            f"{_svg_chart(chart, str(card['name']))}"
            '<div class="stock-meta">'
            f'<span>全市场 {_fmt(card["global_pct"], 1)} 分位 {_band_pill(card["global_band"])}</span>'
            f'<span>行业中性 {_fmt(card["industry_pct"], 1)} 分位 {_band_pill(card["industry_band"])}'
            f'（n={int(card["industry_n"]) if card["industry_n"] else "—"}）</span>'
            f'<span>收涨概率 {_fmt(chart["prob_up"], 1, "%")}</span>'
            f'<span>σ {_fmt(chart["sigma_pct"], 2, "%")}</span>'
            f'<span>截面收益 {_fmt(card["rank_return_pct"], 2, "%")}'
            f'（{html.escape(str(card["rank_basis"] or "—"))}）</span>'
            "</div>"
            '<div class="stock-meta muted">'
            f'<span>预测四价 O {_fmt(chart["pred"]["open"])} / H {_fmt(chart["pred"]["high"])}'
            f' / L {_fmt(chart["pred"]["low"])} / C {_fmt(chart["pred"]["close"])}</span>'
            f'<span>区间 {_fmt(chart["range_low"])} ~ {_fmt(chart["range_high"])}'
            f'（{chart["range_source"]}）</span>'
            "</div>"
            "</section>"
        )

    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>区间 · 概率 · 相对强弱报告 {html.escape(str(data['target_date'] or ''))}</title>
<style>
  :root {{ --ink:#1b2430; --muted:#6b7686; --line:#e7ebf1; --card:#ffffff; --bg:#f5f7fa;
           --blue:#4a7cff; --up:#d94a4a; --down:#2f9e63; --warn:#c2410c; }}
  * {{ box-sizing: border-box; }}
  body {{ margin:0; background:var(--bg); color:var(--ink);
          font:14px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",sans-serif; }}
  .wrap {{ max-width:1180px; margin:0 auto; padding:28px 20px 60px; }}
  header h1 {{ font-size:22px; margin:0 0 6px; letter-spacing:.2px; }}
  .sub {{ color:var(--muted); font-size:13px; }}
  .chips {{ margin-top:14px; display:flex; flex-wrap:wrap; gap:8px; }}
  .chip {{ background:#fff; border:1px solid var(--line); border-radius:999px;
           padding:5px 12px; font-size:12px; color:#3d4654; }}
  .chip b {{ color:var(--blue); font-weight:600; }}
  section.panel {{ background:var(--card); border:1px solid var(--line); border-radius:14px;
                   padding:18px 20px; margin-top:18px; }}
  section.panel h2 {{ font-size:15px; margin:0 0 4px; }}
  .hint {{ color:var(--muted); font-size:12px; margin:0 0 14px; }}
  .kpis {{ display:grid; grid-template-columns:repeat(5,1fr); gap:10px; }}
  .kpi {{ background:#fafbfd; border:1px solid var(--line); border-radius:10px; padding:12px; }}
  .kpi-label {{ color:var(--muted); font-size:12px; }}
  .kpi-value {{ font-size:22px; font-weight:650; margin-top:2px; font-variant-numeric:tabular-nums; }}
  .kpi-sub {{ color:var(--muted); font-size:11px; margin-top:2px; }}
  table {{ width:100%; border-collapse:collapse; font-size:13px; }}
  th, td {{ text-align:right; padding:8px 8px; border-bottom:1px solid var(--line); }}
  th:first-child, td:first-child {{ text-align:left; }}
  thead th {{ color:var(--muted); font-weight:500; font-size:12px; }}
  td span {{ display:block; color:var(--muted); font-size:11px; }}
  td.best {{ background:#eef4ff; color:var(--blue); }}
  td.warn {{ color:var(--warn); font-weight:600; }}
  .split {{ display:grid; grid-template-columns:1fr 1fr; gap:18px; }}
  .stock-grid {{ display:grid; grid-template-columns:1fr 1fr; gap:14px; }}
  .stock {{ background:#fff; border:1px solid var(--line); border-radius:12px; padding:12px 14px; }}
  .stock-head {{ display:flex; justify-content:space-between; align-items:center; gap:8px; }}
  .code {{ font-weight:650; margin-right:8px; }}
  .name {{ color:#3d4654; }}
  .industry {{ color:var(--muted); font-size:12px; }}
  .stock-meta {{ display:flex; flex-wrap:wrap; gap:8px 14px; font-size:12px; margin-top:6px; }}
  .stock-meta.muted {{ color:var(--muted); }}
  .pill {{ display:inline-block; padding:1px 8px; border-radius:999px; font-size:11px;
           border:1px solid var(--line); }}
  .pill.strong {{ color:var(--up); background:#fdf0f0; border-color:#f6d5d5; }}
  .pill.weak {{ color:var(--down); background:#eef8f2; border-color:#cfe9db; }}
  .pill.neutral, .pill.muted {{ color:var(--muted); background:#f6f8fb; }}
  .kline {{ width:100%; height:auto; margin-top:8px; }}
  .chart-empty {{ color:var(--muted); font-size:12px; padding:30px 0; text-align:center;
                  border:1px dashed var(--line); border-radius:10px; margin-top:8px; }}
  .note {{ color:var(--muted); font-size:12px; margin-top:12px; }}
  footer {{ color:var(--muted); font-size:12px; margin-top:22px; line-height:1.8; }}
  @media (max-width: 900px) {{
    .kpis {{ grid-template-columns:repeat(2,1fr); }}
    .split, .stock-grid {{ grid-template-columns:1fr; }}
  }}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <h1>区间 · 概率 · 相对强弱</h1>
    <div class="sub">预测目标日 {html.escape(str(data['target_date'] or '—'))}
      ｜ 锚点日 {html.escape(str(data['as_of_date'] or '—'))}
      ｜ 样本 {data['universe']} 只 ｜ 生成于 {html.escape(data['generated_at'])}</div>
    <div class="chips">
      <span class="chip">区间目标 <b>{int(echo['level'] * 100)}%</b></span>
      <span class="chip">σ 放大 <b>{echo['sigma_scale']:g}</b></span>
      <span class="chip">强弱口径 <b>{'行业中性' if echo['strength_mode'] == 'industry' else '全市场'}</b></span>
      <span class="chip">行业内最小样本 <b>{echo['min_industry_size']}</b></span>
      <span class="chip">配置 <b>{html.escape(str(echo['version']))}</b>{'' if echo['found'] else '（默认值）'}</span>
    </div>
  </header>

  <section class="panel">
    <h2>台账闭环指标</h2>
    <p class="hint">只用已核对样本；区间覆盖率按台账实际落库的 range_low/high 统计，概率 Brier 越低越好。</p>
    <div class="kpis">{kpi_html}</div>
    <p class="note">Brier 口径：prob_up 与「次日是否收涨」的均方误差；样本集中在少数批次时只作方向性参考。</p>
  </section>

  <section class="panel">
    <h2>参数 → 指标（区间扫描）</h2>
    <p class="hint">同一批历史样本上重算不同 σ 放大倍数与覆盖目标，蓝色为该档覆盖率最接近目标值。
      {html.escape(sweep_note)}</p>
    <table>
      <thead><tr><th>覆盖目标</th>{sweep_head}</tr></thead>
      <tbody>{''.join(sweep_rows)}</tbody>
    </table>
    <p class="note">带宽 = 区间上下沿相对锚点收盘的平均宽度；覆盖率与带宽必须同时看，单纯加宽没有意义。</p>
  </section>

  <section class="panel">
    <h2>行业中性：板块普涨偏差</h2>
    <p class="hint">全市场分位会把「板块整体上涨」误读成个股强势；组内分位只在同行业内比较。
      被降档 {bias['demoted_total']} 只（全市场偏强 → 组内不偏强），已映射行业 {bias['mapped']} 只。</p>
    <div class="split">
      <div>
        <table>
          <thead><tr><th>档位</th><th>全市场</th><th>行业中性</th></tr></thead>
          <tbody>{''.join(band_rows)}</tbody>
        </table>
      </div>
      <div>
        <table>
          <thead><tr><th>行业（降档最多）</th><th>样本</th><th>平均预测</th><th>全市场强</th><th>组内强</th><th>降档</th></tr></thead>
          <tbody>{''.join(industry_rows) or '<tr><td colspan="6">行业映射不可用</td></tr>'}</tbody>
        </table>
      </div>
    </div>
    <p class="note">行业映射：{html.escape(str(data['industries']['level']))}，
      {data['industries']['codes']} 只 / {data['industries']['industries']} 个行业；
      未映射或组内样本不足的股票不输出组内档位（退回全市场口径）。</p>
  </section>

  <section class="panel">
    <h2>Top {len(cards)}：四价与区间</h2>
    <p class="hint">排序依据：{ '行业中性分位' if data['effective_field'].endswith('industry_pct') else '全市场分位' }；
      收益口径：{html.escape(str(data['strength_meta'].get('basis') or '—'))}。
      实线为历史 OHLC，虚线为次日预测四价，浅蓝带为 {int(cfg['range']['level'] * 100)}% 收盘区间。</p>
    <div class="stock-grid">{''.join(card_html)}</div>
  </section>

  <footer>
    口径：L2 四价点估计只考核 MAPE / 方向；L3 收盘区间只考核覆盖率；L4 概率只考核 Brier；
    相对强弱只描述当日横截面排名，不承诺绝对方向。<br/>
    数据：全量四价 {html.escape(str(data['target_date'] or '—'))}（本地文件）｜日线仓库 daily_bars｜
    次日预测台账（只读）。报告为离线快照，不构成交易建议。
  </footer>
</div>
</body>
</html>"""


# ── CLI ─────────────────────────────────────────────────────────────────────
def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="生成「区间 + 概率 + 相对强弱」HTML 报告")
    parser.add_argument("--config", type=str, default=None, help="配置文件路径（默认 data/range_prob_strength_config.json）")
    parser.add_argument("--out", type=str, default=None, help="输出 HTML 路径")
    parser.add_argument("--target-date", type=str, default=None, help="指定目标交易日（默认取样本最多的日期）")
    parser.add_argument("--top", type=int, default=None, help="展示的个股数量")
    parser.add_argument("--days", type=int, default=None, help="K 线窗口（交易日）")
    parser.add_argument("--level", type=float, default=None, help="区间覆盖目标（如 0.8）")
    parser.add_argument("--sigma-scale", type=float, default=None, help="σ 放大系数（如 1.8）")
    parser.add_argument("--strength-mode", choices=("industry", "global"), default=None)
    parser.add_argument("--min-industry-size", type=int, default=None)
    parser.add_argument("--ledger-days", type=int, default=None, help="台账回看天数")
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse_args(argv)
    config = strength_config.load_config(Path(args.config) if args.config else None)
    config = strength_config.with_overrides(
        config,
        level=args.level,
        sigma_scale=args.sigma_scale,
        strength_mode=args.strength_mode,
        min_industry_size=args.min_industry_size,
        top_n=args.top,
        chart_days=args.days,
        ledger_days=args.ledger_days,
    )
    items, payload = load_full_items()
    if not items:
        print("[report] 全量四价文件不存在或为空，先生成 data/next_day_four_price_all.json", file=sys.stderr)
        return 2

    target = args.target_date or _resolve_target_date(items)
    top_n = int(config["report"]["top_n"])
    chart_days = int(config["report"]["chart_days"])
    ledger_days = int(config["report"]["ledger_days"])
    # 先选票再取日线：只查 Top N 的历史，避免全市场 5000 只的 IO。
    preview = _copy_items(items, target)
    rs.attach_relative_strength(
        preview,
        industry_of=industry_map.industry_of if config["strength"]["mode"] == "industry" else None,
        min_industry_size=int(config["strength"]["min_industry_size"]),
        min_samples=int(config["strength"]["min_samples"]),
        bands=strength_config.bands_of(config),
    )
    field = (
        "rel_strength_industry_pct"
        if any("rel_strength_industry_pct" in row for row in preview.values())
        else "rel_strength_pct"
    )
    ranked = sorted(
        (row for row in preview.values() if _num(row.get(field)) is not None),
        key=lambda row: (
            float(row.get(field) or 0.0),
            _num(row.get("rel_strength_return_pct")) or -1e9,
        ),
        reverse=True,
    )[:top_n]
    codes = [str(row.get("code")) for row in ranked if row.get("code")]
    history = load_history(codes, chart_days)
    ledger_rows = load_ledger_rows(ledger_days)

    data = assemble(
        items,
        config,
        history=history,
        ledger_rows=ledger_rows,
        target_date=target,
        industry_lookup=industry_map.industry_of,
        top_n=top_n,
    )
    data["payload_generated_at"] = payload.get("generated_at")
    html_text = render_html(data)

    out = Path(args.out) if args.out else (
        DEFAULT_OUT_DIR
        / f"strength_report_{str(target or 'latest').replace('-', '')}_{datetime.now():%Y%m%d-%H%M}.html"
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html_text, encoding="utf-8")
    print(f"[report] 已生成 {out}")
    print(
        f"[report] 目标日 {target}｜样本 {data['universe']} 只｜配置 level="
        f"{config['range']['level']} sigma_scale={config['range']['sigma_scale']} "
        f"mode={config['strength']['mode']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
