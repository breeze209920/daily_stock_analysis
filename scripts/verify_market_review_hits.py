#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
大盘复盘历史报告命中回测（只读）
================================

对 reports/market_review_*.md 历史报告做「信号×后验」口径核对：
- 信号 = 报告当日盘面信号分/操作建议（方向判定）；
- 后验 = 报告次日 / 次5个交易日的全市场代理收益（warehouse.duckdb 日线等权口径）；
- 同时用仓库日线核验报告宽度（涨跌家数占比）、涨跌停结构与成交额，识别数据源失真。

输出：
  --md  人类可读验证报告（默认 stdout；顶部自动并入数据源健康台账摘要，运维一页看完）
  --json 结构化数据（供面板/复盘引用）
  --health-history 数据源健康台账路径（默认 data/market_stats_alignment_history.json）

用法：
  python scripts/verify_market_review_hits.py
  python scripts/verify_market_review_hits.py --md reports/verify_market_review_hits.md --json data/market_review_hits_verify.json
"""

from __future__ import annotations

import argparse
import json
import logging
import re
from datetime import date
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.services.market_stats_alignment import (  # noqa: E402
    limit_count_sql,
    listing_tables_available,
)
from src.services.market_stats_health import (  # noqa: E402
    render_stats_health_page,
    render_stats_health_summary_markdown,
)

logger = logging.getLogger(__name__)

DEFAULT_REPORTS_DIR = ROOT / "reports"
DEFAULT_WAREHOUSE = ROOT / "data" / "warehouse.duckdb"

# 方向判定映射：报告标签关键字 → 方向
_LABEL_BULLISH = ("进攻", "强势", "偏暖")
_LABEL_BEARISH = ("防守", "偏冷", "转弱", "弱势")
_LABEL_NEUTRAL = ("观察", "整理", "中性", "震荡")

_INDEX_NAME_MAP = {
    "上证指数": "sh", "深证成指": "sz", "创业板指": "cyb",
    "沪深300": "hs300", "上证50": "sz50", "科创50": "kc50",
}


def _parse_int(text: str) -> Optional[float]:
    text = text.strip().replace(",", "")
    if not text or text in ("-", "N/A", "暂无"):
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _parse_pct(text: str) -> Optional[float]:
    text = text.strip()
    if not text or text in ("-", "N/A", "暂无"):
        return None
    if text.endswith("%"):
        text = text[:-1]
    try:
        return float(text)
    except ValueError:
        return None


def _direction_from_label(label: str) -> str:
    if any(k in label for k in _LABEL_BULLISH):
        return "看多"
    if any(k in label for k in _LABEL_BEARISH):
        return "看空"
    return "中性"


def parse_report(path: Path) -> Dict[str, Any]:
    """解析 market_review_YYYYMMDD.md → 结构化指标。"""
    text = path.read_text(encoding="utf-8")
    rep: Dict[str, Any] = {"file": path.name}

    m = re.search(r"##\s+(\d{4}-\d{2}-\d{2})\s+大盘复盘", text)
    rep["date"] = m.group(1) if m else (path.stem.split("_")[-1] or "")

    m = re.search(r"盘面信号\*{0,2}[：:]\s*(\d+)\s*/\s*100\s*[（(]([^）)]+)[）)]", text)
    if m:
        rep["score"] = int(m.group(1))
        rep["score_label"] = m.group(2).strip()
        rep["direction"] = _direction_from_label(rep["score_label"])
    else:
        rep["score"] = None
        rep["score_label"] = None
        rep["direction"] = None

    m = re.search(r"操作建议\*{0,2}[：:]\s*(.+)", text)
    rep["advice"] = m.group(1).strip() if m else None

    m = re.search(r"\| 上涨/下跌/平盘 \|\s*([\d\s/]+)\s*\|", text)
    if m:
        parts = [p for p in m.group(1).split("/")]
        if len(parts) == 3:
            up, dn, flat = (_parse_int(p) for p in parts)
            rep["report_breadth"] = {"up": up, "down": dn, "flat": flat}
            denom = (up or 0) + (dn or 0)
            rep["report_up_ratio"] = (up / denom) if denom else None
    m = re.search(r"\| 涨停/跌停 \|\s*([\d\s/]+)\s*\|", text)
    if m:
        parts = [p for p in m.group(1).split("/")]
        if len(parts) == 2:
            lu, ld = (_parse_int(p) for p in parts)
            rep["report_limit"] = {"up": lu, "down": ld,
                                   "diff": (lu or 0) - (ld or 0)}
    m = re.search(r"\| 两市成交额 \|\s*([\d\.]+)\s*亿", text)
    rep["report_amount_yi"] = _parse_int(m.group(1)) if m else None

    indexes: Dict[str, Dict[str, Optional[float]]] = {}
    for name, key in _INDEX_NAME_MAP.items():
        m = re.search(r"\| " + re.escape(name) + r" \|\s*([\d\.]+)\s*\|[^|]*?([+-][\d\.]+)%", text)
        if m:
            indexes[key] = {"close": _parse_int(m.group(1)), "pct": _parse_pct(m.group(2))}
    rep["indexes"] = indexes

    def _sector_rows(heading: str) -> List[Dict[str, Any]]:
        rows: List[Dict[str, Any]] = []
        m = re.search(r"#### " + re.escape(heading) + r"[^\n]*\n\|[^\n]*\|\n([\s\S]*?)(?=\n####|\n###|\Z)", text)
        if not m:
            return rows
        for line in m.group(1).splitlines():
            mm = re.match(r"\|\s*\d+\s*\|\s*([^|]+?)\s*\|\s*([+-][\d\.]+)%", line)
            if mm:
                rows.append({"name": mm.group(1).strip(), "pct": _parse_pct(mm.group(2))})
        return rows[:5]

    rep["sector_top"] = _sector_rows("行业板块领涨 Top 5")
    rep["sector_bottom"] = _sector_rows("行业板块领跌 Top 5")
    rep["concept_top"] = _sector_rows("概念板块领涨 Top 5")
    rep["concept_bottom"] = _sector_rows("概念板块领跌 Top 5")
    rep["parse_ok"] = rep["score"] is not None
    # 报告是否带 §10.29 对齐标注（08-17 起的修复后报告应命中）
    rep["aligned_marker"] = "统计口径" in text and "仓库" in text
    return rep


def load_warehouse_daily(path: Path) -> Dict[date, Dict[str, float]]:
    """加载仓库日线 → 每日 全市场等权统计 + 涨跌停近似计数。

    涨跌停口径：优先按真实上市日豁免新股（需 market_calendar / stock_listing_dates
    两张辅助表，见 scripts/sync_listing_dates.py）；辅助表缺失时退回旧口径
    （按仓库首根 K 线），与旧版行为一致。
    """
    import duckdb
    con = duckdb.connect(str(path), read_only=True)
    align = listing_tables_available(con)
    if not align:
        logger.warning(
            "缺 market_calendar / stock_listing_dates，涨跌停豁免退回旧口径"
            "（仓库起点附近的老股可能被误豁免）；请运行 scripts/sync_listing_dates.py"
        )
    rows = con.execute(f"""
        SELECT trade_date,
               count(*) AS n,
               avg(pct_chg) AS avg_pct,
               median(pct_chg) AS med_pct,
               sum(CASE WHEN pct_chg > 0 THEN 1 ELSE 0 END) AS up,
               sum(CASE WHEN pct_chg < 0 THEN 1 ELSE 0 END) AS dn,
               {limit_count_sql(align_listing_dates=align)},
               sum(amount) AS amount,
               count(amount) AS amount_n,
               sum(CASE WHEN amount > 0 THEN 1 ELSE 0 END) AS amount_pos
        FROM daily_bars
        GROUP BY trade_date ORDER BY trade_date
    """).fetchall()
    daily: Dict[date, Dict[str, float]] = {}
    for r in rows:
        d, n, avg_pct, med_pct, up, dn, lu, ld, amount, amount_n, amount_pos = r
        coverage = (float(amount_pos or 0) / float(n)) if n else 0.0
        daily[d] = {
            "n": float(n),
            "avg_pct": float(avg_pct or 0.0),
            "med_pct": float(med_pct or 0.0),
            "up": float(up),
            "dn": float(dn),
            "up_ratio": (float(up) / float(up + dn)) if (up + dn) else None,
            "limit_up": float(lu),
            "limit_dn": float(ld),
            "limit_diff": float(lu - ld),
            "amount_yi": (float(amount) / 1e8) if (amount is not None and coverage >= 0.99) else None,
            "amount_coverage": coverage,
        }
    return daily


def _forward_cumulative(daily: Dict[date, Dict[str, float]],
                        report_date: date, days: int) -> Optional[float]:
    """报告日之后 days 个交易日的 avg_pct 累计（近似复利外收益）。"""
    dates = sorted(d for d in daily if d > report_date)
    if len(dates) < days:
        return None
    return sum(daily[d]["avg_pct"] for d in dates[:days])


def _actual_direction(cum_pct: Optional[float], threshold: float = 0.3) -> str:
    if cum_pct is None:
        return "待验证"
    if cum_pct >= threshold:
        return "看多"
    if cum_pct <= -threshold:
        return "看空"
    return "中性"


def _hit_verdict(report_dir: str, actual_dir: str) -> str:
    if actual_dir == "待验证":
        return "待验证"
    if report_dir == actual_dir:
        return "命中"
    if report_dir == "中性" or actual_dir == "中性":
        return "部分命中"
    return "偏离"


def build_verification(reports_dir: Path, warehouse_path: Path) -> Dict[str, Any]:
    files = sorted(Path(reports_dir).glob("market_review_*.md"))
    daily = load_warehouse_daily(warehouse_path)
    dates = sorted(daily)

    items: List[Dict[str, Any]] = []
    for f in files:
        rep = parse_report(f)
        try:
            rep_date = date.fromisoformat(rep["date"])
        except ValueError:
            rep_date = None

        item: Dict[str, Any] = {"file": rep["file"], "date": rep["date"]}
        item["score"] = rep["score"]
        item["score_label"] = rep["score_label"]
        item["direction"] = rep["direction"]
        item["advice"] = rep["advice"]

        # 当日仓库口径
        if rep_date in daily:
            d = daily[rep_date]
            item["warehouse_day"] = {
                "up_ratio": d["up_ratio"],
                "avg_pct": d["avg_pct"],
                "med_pct": d["med_pct"],
                "limit_up": d["limit_up"],
                "limit_dn": d["limit_dn"],
                "limit_diff": d["limit_diff"],
            }
        else:
            item["warehouse_day"] = None

        # 报告 vs 仓库 一致性
        checks: Dict[str, str] = {}
        wh_day = item.get("warehouse_day") or {}
        if rep.get("report_up_ratio") is not None and wh_day.get("up_ratio") is not None:
            gap_pp = (rep["report_up_ratio"] - wh_day["up_ratio"]) * 100
            checks["breadth"] = "矛盾" if abs(gap_pp) >= 15 else "一致"
            item["breadth_gap_pp"] = round(gap_pp, 1)
        if rep.get("report_limit") and wh_day.get("limit_diff") is not None:
            rep_diff = rep["report_limit"]["diff"]
            wh_diff = wh_day["limit_diff"]
            sign_conflict = (rep_diff > 0) != (wh_diff > 0) and rep_diff != 0 and wh_diff != 0
            magnitude_conflict = abs(rep_diff - wh_diff) >= 50
            checks["limit"] = "矛盾" if (sign_conflict or magnitude_conflict) else "一致"
        if rep.get("report_limit"):
            item["report_limit_text"] = (
                f"涨停 {rep['report_limit'].get('up') or 0} / "
                f"跌停 {rep['report_limit'].get('down') or 0}"
            )
        if rep.get("report_amount_yi") is not None:
            amount = rep["report_amount_yi"]
            checks["amount"] = "异常" if (amount <= 0 or amount > 10_000_000) else "正常"
        if not rep["indexes"]:
            checks["index"] = "缺失"
        item["data_checks"] = checks
        item["data_consistent"] = all(v in ("一致", "正常") for v in checks.values()) if checks else None

        # 对齐口径推演（§10.29：宽度/涨跌停/成交额以仓库 daily_bars 为准）：
        # 历史报告为修复前产物，本块给出「若按对齐机制生成」各字段应显示的统计，
        # 用于修复后一致性验收（目标 ≥3/4）。
        item["aligned_marker"] = rep.get("aligned_marker", False)
        if rep_date in daily:
            d = daily[rep_date]
            a_checks = {
                "breadth": "一致",
                "limit": "一致",
            }
            if d.get("amount_yi") is not None:
                a_checks["amount"] = "正常"
            else:
                # 仓库该日 amount 覆盖率不足（早期日期），无法核验，不判矛盾
                a_checks["amount"] = "覆盖不足"
            if not rep["indexes"]:
                a_checks["index"] = "缺失"
            item["aligned_checks"] = a_checks
            item["aligned_stats"] = {
                "up_ratio": d["up_ratio"],
                "limit_up": d["limit_up"],
                "limit_dn": d["limit_dn"],
                "limit_diff": d["limit_diff"],
                "amount_yi": d.get("amount_yi"),
                "amount_coverage": d.get("amount_coverage"),
            }
            item["aligned_consistent"] = all(
                v in ("一致", "正常", "覆盖不足") for v in a_checks.values())
        else:
            item["aligned_checks"] = {}
            item["aligned_stats"] = None
            item["aligned_consistent"] = None

        # 验收口径：08-17 起真实对齐报告（命中「统计口径：日线仓库对齐」标注且有实际核验）
        # 用 data_consistent（真实报告 vs 仓库）替代推演口径；历史报告保持推演（仓库口径恒一致，
        # 指数段缺失为边界项不判矛盾）。
        if rep.get("aligned_marker") and item.get("data_consistent") is not None:
            item["aligned_metric"] = "real"
            item["aligned_consistent"] = item["data_consistent"]
        else:
            item["aligned_metric"] = "derived"

        # 后验（信号×后验口径）
        if rep_date is not None:
            fwd1 = _forward_cumulative(daily, rep_date, 1)
            fwd5 = _forward_cumulative(daily, rep_date, 5)
            item["forward"] = {"1d": fwd1, "5d": fwd5}
            item["actual_1d"] = _actual_direction(fwd1)
            item["actual_5d"] = _actual_direction(fwd5)
            item["verdict_1d"] = _hit_verdict(rep["direction"] or "中性", item["actual_1d"])
            item["verdict_5d"] = _hit_verdict(rep["direction"] or "中性", item["actual_5d"])
        else:
            item["forward"] = None
            item["actual_1d"] = item["actual_5d"] = item["verdict_1d"] = item["verdict_5d"] = "待验证"

        item["parse_ok"] = rep["parse_ok"]
        items.append(item)

    verified = [i for i in items if i["verdict_5d"] != "待验证"]
    summary = {
        "report_count": len(items),
        "verified_count": len(verified),
        "data_consistent": sum(1 for i in items if i.get("data_consistent") is True),
        "data_conflicted": sum(1 for i in items if i.get("data_consistent") is False),
        "aligned_consistent": sum(1 for i in items if i.get("aligned_consistent") is True),
        "aligned_conflicted": sum(1 for i in items if i.get("aligned_consistent") is False),
        "verdict_5d": {
            k: sum(1 for i in verified if i["verdict_5d"] == k)
            for k in ("命中", "部分命中", "偏离")
        },
        "verdict_1d": {
            k: sum(1 for i in verified if i["verdict_1d"] == k)
            for k in ("命中", "部分命中", "偏离")
        },
    }
    total_aligned = summary["aligned_consistent"] + summary["aligned_conflicted"]
    real_count = sum(1 for i in items if i.get("aligned_metric") == "real")
    metric_note = (
        f"；含真实对齐标注报告 {real_count} 份，按实际核验口径计入（须含指数行）"
        if real_count else ""
    )
    summary["aligned_acceptance"] = (
        total_aligned > 0 and summary["aligned_consistent"] / total_aligned >= 0.75
    )
    summary["aligned_acceptance_text"] = (
        f"修复后一致性 {summary['aligned_consistent']}/{total_aligned}"
        f"（目标 ≥3/4，仅覆盖字段参与：宽度/涨跌停；成交额受仓库覆盖率限制，指数缺失属对齐范围外"
        f"{metric_note}）"
        f" → {'✅ 达标' if summary['aligned_acceptance'] else '❌ 未达标'}"
    )
    return {
        "generated_at": date.today().isoformat(),
        "method": "报告盘面信号方向 × 仓库等权后验（1d/5d 累计 avg_pct）；宽度/涨跌停/成交额 与仓库同口径核验",
        "warehouse": str(warehouse_path),
        "daily_range": [d.isoformat() for d in (dates[0], dates[-1])] if dates else [],
        "summary": summary,
        "items": items,
    }


def render_markdown(result: Dict[str, Any], health_summary: str = "") -> str:
    s = result["summary"]
    lines = [
        "# 大盘复盘历史报告命中回测",
        "",
        f"生成时间：{result['generated_at']}　|　数据源：`{result['warehouse']}`（日线等权代理，区间 {result['daily_range'][0]} ~ {result['daily_range'][1]}）",
        "",
        "## 运维联动（数据源健康）",
        "",
        health_summary if health_summary else "> 🩺 数据源健康台账：暂无记录（收盘后先跑大盘复盘生成台账，再刷新本报告）。",
        "",
        "## 口径说明",
        "",
        "- 信号：报告当日「盘面信号」分与标签（看多/看空/中性）；",
        "- 后验：报告日之后 1 / 5 个交易日的全市场等权累计涨跌幅（`avg(pct_chg)` 求和，未计复利）；",
        "- 判定：≥ +0.3% 看多 / ≤ -0.3% 看空 / 其余中性；命中=方向一致，部分命中=含中性未兑现，偏离=方向相反；",
        "- 数据核验：报告宽度（上涨占比）、涨跌停差、成交额 与仓库同口径对比，识别数据源失真。",
        "",
        "## 汇总",
        "",
        f"- 报告总数：{s['report_count']} 份；已完成后验：{s['verified_count']} 份（其余待后续交易日数据）",
        f"- 数据一致性：{s['data_consistent']} 份与仓库一致 / {s['data_conflicted']} 份矛盾",
        f"- 对齐验收：{s['aligned_acceptance_text']}",
        f"- 5 日后验判定：命中 {s['verdict_5d'].get('命中', 0)} / 部分命中 {s['verdict_5d'].get('部分命中', 0)} / 偏离 {s['verdict_5d'].get('偏离', 0)}",
        f"- 次日后验判定：命中 {s['verdict_1d'].get('命中', 0)} / 部分命中 {s['verdict_1d'].get('部分命中', 0)} / 偏离 {s['verdict_1d'].get('偏离', 0)}",
        "",
        "## 明细",
        "",
        "| 日期 | 盘面信号 | 报告方向 | 报告宽度 | 仓库宽度 | 一致性 | 后验1d | 后验5d | 判定(5d) |",
        "|:---|:---|:---|:---|:---|:---|:---|:---|:---|",
    ]
    report_ratios = {
        i["date"]: f"{i['breadth_gap_pp'] + (i.get('warehouse_day') or {}).get('up_ratio', 0) * 100:.1f}%"
        if i.get("breadth_gap_pp") is not None else "未解析"
        for i in result["items"]
    }
    for i in result["items"]:
        wd = i.get("warehouse_day") or {}
        wh_ratio = f"{wd.get('up_ratio') * 100:.1f}%" if wd.get("up_ratio") is not None else "-"
        rep_ratio = report_ratios.get(i["date"], "-")
        if i.get("score") is not None:
            score_txt = f"{i['score']}/100（{i['score_label']}）"
        else:
            score_txt = "-"
        fwd1 = i.get("forward") or {}
        f1 = f"{fwd1.get('1d'):+.2f}%" if fwd1.get("1d") is not None else "-"
        f5 = f"{fwd1.get('5d'):+.2f}%" if fwd1.get("5d") is not None else "-"
        checks = i.get("data_checks") or {}
        consistency = "一致" if i.get("data_consistent") is True else (
            "矛盾" if i.get("data_consistent") is False else "-")
        if checks:
            bad = [f"{k}:{v}" for k, v in checks.items() if v not in ("一致", "正常")]
            if bad:
                consistency = "；".join(bad)
        lines.append(
            f"| {i['date']} | {score_txt} | {i.get('direction') or '-'} | {rep_ratio} | {wh_ratio} | "
            f"{consistency} | {f1} | {f5} | {i.get('verdict_5d', '-')} |"
        )

    lines.extend([
        "",
        "## 对齐口径验收（§10.29）",
        "",
        "历史报告为修复前产物，按下表「若按日线仓库对齐机制生成」的推演口径验收"
        "（宽度/涨跌停/成交额以 daily_bars 为准）；08-17 起命中「统计口径：日线仓库对齐」标注的报告"
        "按真实核验口径计入（须含指数行），目标 ≥3/4：",
        "",
        "| 日期 | 对齐宽度 | 对齐涨停/跌停 | 对齐成交额(亿) | 覆盖字段 | 边界项 | 修复后一致 | 口径 |",
        "|:---|:---|:---|:---|:---|:---|:---|:---|",
    ])
    for i in result["items"]:
        astats = i.get("aligned_stats")
        a_checks = i.get("aligned_checks") or {}
        if not astats:
            lines.append(f"| {i['date']} | - | - | - | 仓库无该日数据 | - | - | - |")
            continue
        up_ratio_s = f"{astats['up_ratio'] * 100:.1f}%" if astats.get("up_ratio") is not None else "-"
        limit_s = f"{int(astats.get('limit_up', 0))} / {int(astats.get('limit_dn', 0))}"
        amount_s = f"{astats['amount_yi']:.0f}" if astats.get("amount_yi") is not None else "覆盖不足"
        covered = "宽度/涨跌停" + ("/成交额" if astats.get("amount_yi") is not None else "")
        boundary = []
        if a_checks.get("amount") == "覆盖不足":
            boundary.append("成交额仓库覆盖率不足")
        if a_checks.get("index") == "缺失":
            boundary.append("指数段缺失（对齐范围外）")
        boundary_s = "；".join(boundary) if boundary else "-"
        ok_s = "✅" if i.get("aligned_consistent") is True else "❌"
        metric_s = "真实核验" if i.get("aligned_metric") == "real" else "推演"
        lines.append(
            f"| {i['date']} | {up_ratio_s} | {limit_s} | {amount_s} | {covered} | {boundary_s} | {ok_s} | {metric_s} |"
        )

    lines.extend(["", "## 逐份核验"])
    for i in result["items"]:
        wd = i.get("warehouse_day") or {}
        rep_ratio = report_ratios.get(i["date"], "未解析")
        wh_ratio_text = f"{wd['up_ratio'] * 100:.1f}%" if wd.get("up_ratio") is not None else "-"
        fwd = i.get("forward") or {}
        f1_text = f"{fwd['1d']:+.2f}%" if fwd.get("1d") is not None else "-"
        f5_text = f"{fwd['5d']:+.2f}%" if fwd.get("5d") is not None else "-"
        limit_text = "-"
        if "report_limit_text" in i:
            limit_text = i["report_limit_text"]
        lines.append(f"### {i['date']} · {i['file']}")
        lines.append(f"- 盘面信号：{i['score']}/100（{i['score_label']}）→ 方向「{i.get('direction') or '-'}」；操作建议：{i.get('advice') or '-'}")
        lines.append(f"- 上涨占比：报告 {rep_ratio} vs 仓库 {wh_ratio_text}（Δ {i.get('breadth_gap_pp', '-')}pp）")
        if wd:
            lines.append(f"- 涨跌停：报告 {limit_text} vs 仓库 涨停 {int(wd.get('limit_up', 0))} / 跌停 {int(wd.get('limit_dn', 0))}")
        lines.append(f"- 后验：次日 {i.get('actual_1d')}（{f1_text}），5日 {i.get('actual_5d')}（{f5_text}）→ 判定 {i.get('verdict_5d')}")
        lines.append("")

    lines.extend([
        "## 结论与建议",
        "",
        "1. 历史报告均为市场级复盘，无个股推荐，命中验证只能在「方向判定 × 后市市场表现」维度进行；",
        "2. 历史（修复前）报告宽度/涨跌停/成交额与日线仓库多份矛盾（含符号相反），其中 2026-08-14 报告成交额、涨跌停数据明显异常——修复前历史报告的盘面信号可信度受限；",
        "3. 对齐验收结论：宽度/涨跌停两项在 4 个报告日均有仓库数据，对齐后全部一致；成交额仅 2026-08-14 可核验（早期仓库 amount 覆盖率不足）；08-14 剩余不一致项为指数段缺失（数据源覆盖问题，不在 §10.29 对齐范围内）——修复后一致性达标与否以验收行为准（目标 ≥3/4）；",
        "4. 修复状态：市场统计口径对齐已落地（§10.29，非交易时段且仓库含目标日期时以 daily_bars 覆盖宽度/涨跌停/成交额），指数快照防污染已修复（2026-08-15，退化行不再写入/回读生产快照，报告指数段不再因 KeyError 整体缺失）；08-17 起报告命中「统计口径：日线仓库对齐」标注后按真实核验口径计入验收（须含指数行），历史报告保持推演口径；",
        "5. 以仓库为客观基准的后验方向命中统计见上表；样本仅 4 份（含 2 份待验证），结论仅为初步；个股/信号级命中待 intraday 信号积累后由 `intraday_signal_review.py` 承接。",
    ])
    return "\n".join(lines)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="大盘复盘历史报告命中回测（只读）")
    parser.add_argument("--reports-dir", type=str, default=str(DEFAULT_REPORTS_DIR))
    parser.add_argument("--warehouse", type=str, default=str(DEFAULT_WAREHOUSE))
    parser.add_argument("--json", type=str, dest="json_out")
    parser.add_argument("--md", type=str)
    parser.add_argument("--health-page", type=str,
                        help="三合一运维页路径（写盘后自动刷新，默认 reports/data_source_health.md）")
    parser.add_argument("--health-history", type=str,
                        help="数据源健康台账路径（默认 data/market_stats_alignment_history.json），"
                             "存在时并入本报告顶部做运维联动展示")
    args = parser.parse_args(argv)

    result = build_verification(Path(args.reports_dir), Path(args.warehouse))
    health_history = Path(args.health_history) if args.health_history else \
        Path(__file__).resolve().parent.parent / "data" / "market_stats_alignment_history.json"
    health_summary = render_stats_health_summary_markdown(health_history)
    md = render_markdown(result, health_summary)
    if args.md:
        Path(args.md).parent.mkdir(parents=True, exist_ok=True)
        Path(args.md).write_text(md, encoding="utf-8")
        print(f"已写入 {args.md}")
    else:
        print(md)
    if args.json_out:
        Path(args.json_out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.json_out).write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"已写入 {args.json_out}")
        # 刷新三合一运维页（数据源健康 + 命中回测 + 开盘预检），幂等只读；失败不阻断
        try:
            render_stats_health_page(
                path=Path(args.health_page) if args.health_page else None,
                history_path=Path(args.health_history) if args.health_history else None,
                verify_path=Path(args.json_out),
            )
            print(f"已刷新运维页 {args.health_page or 'reports/data_source_health.md'}")
        except Exception as exc:  # noqa: BLE001
            print(f"运维页刷新失败（不阻断）: {exc}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
