# -*- coding: utf-8 -*-
"""
市场统计数据源健康台账
======================

大盘复盘每次运行时把「live 口径 vs 日线仓库口径」的交叉核验结果持久化为
每日台账（data/market_stats_alignment_history.json），并渲染人类可读的
运维页（reports/data_source_health.md）。

用途：
- 长期追踪实时数据源与日线仓库的宽度/涨跌停/成交额偏差，即使未配置
  market_stats 告警渠道，历史记录也不丢失；
- 周一盘中实测（docs/intraday-live-runbook.md）收盘验证的数据源健康产物，
  与 market_stats 告警互为对照；
- 为后续自动化命中回测（§10.28 同类）提供机器可读的历史一致性基线。

判定规则与 src/core/market_review._collect_stats_alignment_conflicts 一致：
- conflict：仓库对齐生效（stats_source=warehouse）且 |宽度 Δpp| ≥ 15，
  或涨跌停差符号相反（双方均非零）；
- aligned：仓库对齐生效且无冲突；
- live_only：未对齐（盘中或仓库缺当日），仅记录状态，无交叉核验数据。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_HISTORY_PATH = ROOT / "data" / "market_stats_alignment_history.json"
DEFAULT_PAGE_PATH = ROOT / "reports" / "data_source_health.md"

# 台账最多保留的条目数（按日期倒序，超出丢弃最旧）
MAX_HISTORY_ENTRIES = 90

# 开盘前预检产物（scripts/pre_market_check.py / pre_market_check_runner.py 落盘）
DEFAULT_PRE_CHECK_PATH = ROOT / "data" / "cache" / "pre_market_check_latest.json"

# 大盘复盘命中回测产物（scripts/verify_market_review_hits.py --json 落盘）
DEFAULT_VERIFY_PATH = ROOT / "data" / "market_review_hits_verify.json"

# 信号统计与调参跟踪台账（scripts/update_signal_stats.py 落盘）
DEFAULT_SIGNAL_STATS_PATH = ROOT / "data" / "intraday_signal_stats.json"

_CONFLICT_GAP_PP = 15.0


def _limit_diff_conflict(live_diff: Any, wh_diff: Any) -> bool:
    """涨跌停差符号相反且双方均非零 → 冲突。"""
    if live_diff is None or wh_diff is None:
        return False
    if live_diff == 0 or wh_diff == 0:
        return False
    return (live_diff > 0) != (wh_diff > 0)


def _region_breadth(payload: Dict[str, Any]):
    """从复盘 payload 提取 (region, breadth) 序列（单市场/多市场均支持）。"""
    markets = payload.get("markets")
    if isinstance(markets, dict):
        for mkt, market_payload in markets.items():
            if isinstance(market_payload, dict):
                yield mkt, market_payload.get("breadth")
    else:
        yield payload.get("region") or "cn", payload.get("breadth")


def collect_stats_health_records(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
    """从复盘 payload 提取各市场的对齐健康记录（含未对齐的 live_only）。"""
    records: List[Dict[str, Any]] = []
    for region, breadth in _region_breadth(payload):
        if not isinstance(breadth, dict):
            continue
        cc = breadth.get("stats_cross_check") or {}
        source = breadth.get("stats_source") or "live"
        record: Dict[str, Any] = {
            "date": cc.get("date") or datetime.now().strftime("%Y-%m-%d"),
            "region": region,
            "stats_source": source,
            "stats_consistency": breadth.get("stats_consistency") or "",
        }
        if source == "warehouse" and cc:
            gap_pp = cc.get("breadth_gap_pp")
            live_diff = cc.get("live_limit_diff")
            wh_diff = cc.get("warehouse_limit_diff")
            if cc.get("comparable", True) is False:
                # 周末/补数据日：live 快照与仓库最后交易日不对应，仅记录状态不判冲突
                record["verdict"] = "off_session"
            else:
                is_conflict = (
                    (gap_pp is not None and abs(gap_pp) >= _CONFLICT_GAP_PP)
                    or _limit_diff_conflict(live_diff, wh_diff)
                )
                record.update({
                    "verdict": "conflict" if is_conflict else "aligned",
                    "live_up_ratio": cc.get("live_up_ratio"),
                    "warehouse_up_ratio": cc.get("warehouse_up_ratio"),
                    "breadth_gap_pp": gap_pp,
                    "live_limit_diff": live_diff,
                    "warehouse_limit_diff": wh_diff,
                })
        else:
            record["verdict"] = "live_only"
        record["run_at"] = datetime.now().isoformat(timespec="seconds")
        records.append(record)
    return records


def load_stats_health(path: Optional[Path] = None) -> List[Dict[str, Any]]:
    """读取历史台账（损坏/缺失返回空列表，不抛出）。"""
    history_path = Path(path) if path is not None else DEFAULT_HISTORY_PATH
    if not history_path.is_file():
        return []
    try:
        data = json.loads(history_path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return [item for item in data if isinstance(item, dict)]
    except Exception as exc:  # noqa: BLE001
        logger.warning("[MarketStatsHealth] load history failed: %s", exc)
    return []


def record_stats_health(
    records: List[Dict[str, Any]],
    path: Optional[Path] = None,
    max_entries: int = MAX_HISTORY_ENTRIES,
) -> List[Dict[str, Any]]:
    """按 (date, region) 去重写入台账，保持日期倒序，超出上限丢弃最旧。"""
    history_path = Path(path) if path is not None else DEFAULT_HISTORY_PATH
    history = load_stats_health(history_path)
    merged: Dict[tuple, Dict[str, Any]] = {
        (item.get("date"), item.get("region")): item for item in history
    }
    for record in records:
        merged[(record.get("date"), record.get("region"))] = record
    ordered = sorted(
        merged.values(),
        key=lambda item: str(item.get("date", "")),
        reverse=True,
    )
    if len(ordered) > max_entries:
        ordered = ordered[:max_entries]
    try:
        history_path.parent.mkdir(parents=True, exist_ok=True)
        history_path.write_text(
            json.dumps(ordered, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("[MarketStatsHealth] save history failed: %s", exc)
    return ordered


def render_stats_health_summary_markdown(history_path: Optional[Path] = None) -> str:
    """渲染健康台账摘要小段（大盘复盘推送尾部追加用；无记录返回空串）。"""
    history = load_stats_health(history_path)
    if not history:
        return ""
    total = len(history)
    conflicts = sum(1 for item in history if item.get("verdict") == "conflict")
    off_session = sum(1 for item in history if item.get("verdict") == "off_session")
    latest = history[0]
    latest_s = f"{latest.get('date')} {latest.get('region')} 状态 {latest.get('verdict') or '-'}"
    return (
        f"> 🩺 数据源健康台账：共 {total} 条，conflict {conflicts} 条，"
        f"off_session（非交易日） {off_session} 条；最新 {latest_s}"
        "（详见 `reports/data_source_health.md`）"
    )


def render_pre_check_summary_markdown(pre_check_path: Optional[Path] = None) -> str:
    """渲染开盘前预检摘要小段（大盘复盘推送尾部追加用；无记录/损坏返回空串）。

    预检产物由 scripts/pre_market_check.py（--json）或 pre_market_check_runner 落盘，
    结构为 {generated_at, counts, need_alert, checks, text}。
    """
    pre_path = Path(pre_check_path) if pre_check_path is not None else DEFAULT_PRE_CHECK_PATH
    if not pre_path.is_file():
        return ""
    try:
        data = json.loads(pre_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""
    if not isinstance(data, dict):
        return ""
    counts = data.get("counts") or {}
    warn = int(counts.get("warn", 0) or 0)
    fail = int(counts.get("fail", 0) or 0)
    generated = str(data.get("generated_at", ""))[:10]
    if fail:
        status = f"⚠️ {fail} 项阻断"
    elif warn:
        status = f"⚠️ {warn} 项警告"
    else:
        status = "全绿"
    ok_n = int(counts.get("ok", 0) or 0)
    total = ok_n + warn + fail
    return (
        f"> 🌅 开盘前预检：{generated} {total} 项检查 {status}"
        "（详见 `reports/data_source_health.md`）"
    )


def render_verify_summary_markdown(verify_path: Optional[Path] = None) -> str:
    """渲染大盘复盘命中回测摘要行（健康页小节用；无产物/损坏返回空串）。

    产物由 scripts/verify_market_review_hits.py --json 落盘，结构为
    {generated_at, summary: {report_count, verified_count, data_consistent,
    data_conflicted, aligned_consistent, aligned_conflicted, aligned_acceptance, ...}, items}.
    """
    vp = Path(verify_path) if verify_path is not None else DEFAULT_VERIFY_PATH
    if not vp.is_file():
        return ""
    try:
        data = json.loads(vp.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""
    summary = data.get("summary") or {}
    if not summary:
        return ""
    generated = str(data.get("generated_at", ""))[:10]
    acceptance = "✅ 达标" if summary.get("aligned_acceptance") else "❌ 未达标"
    return (
        f"> 🎯 大盘复盘命中回测：{generated} 报告 {summary.get('report_count', 0)} 份，"
        f"已完成后验 {summary.get('verified_count', 0)} 份；"
        f"数据一致性 {summary.get('data_consistent', 0)} 一致 / "
        f"{summary.get('data_conflicted', 0)} 矛盾；对齐验收 {acceptance}"
    )


def render_signal_stats_summary_markdown(signal_stats_path: Optional[Path] = None) -> str:
    """渲染信号统计与调参跟踪摘要行（健康页小节用；无产物/损坏返回空串）。

    产物由 scripts/update_signal_stats.py 落盘，结构含 window / signals_total /
    evaluated / totals / advisory / tuning_track。
    """
    sp = Path(signal_stats_path) if signal_stats_path is not None else DEFAULT_SIGNAL_STATS_PATH
    if not sp.is_file():
        return ""
    try:
        data = json.loads(sp.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""
    if not isinstance(data, dict):
        return ""
    generated = str(data.get("generated_at", ""))[:16].replace("T", " ")
    window = data.get("window") or {}
    total = int(data.get("signals_total", 0) or 0)
    evaluated = int(data.get("evaluated", 0) or 0)
    totals5 = (data.get("totals") or {}).get("5") or {}
    n5 = int(totals5.get("directional", 0) or 0)
    hr5 = totals5.get("hit_rate")
    hr_s = f"{hr5 * 100:.1f}%" if hr5 is not None else "-"
    track = data.get("tuning_track") or {}
    comparisons = track.get("comparisons") or []
    track_s = ""
    if comparisons:
        parts = []
        for c in comparisons:
            delta = c.get("delta_pp")
            label = c.get("side", "?")
            if delta is not None:
                parts.append(f"{label} {c.get('verdict', '持平')} {delta:+.1f}pp")
            else:
                parts.append(f"{label} {c.get('verdict', '持平')}")
        track_s = "；调参 " + "、".join(parts)
    return (
        f"> 📊 信号统计与调参跟踪：{generated} 窗口 {window.get('day_from', '?')}~"
        f"{window.get('day_to', '?')} 信号 {total} 条（已评估 {evaluated}），"
        f"h5 方向样本 {n5} 命中率 {hr_s}{track_s}"
    )


def render_stats_health_page(
    path: Optional[Path] = None,
    history_path: Optional[Path] = None,
    pre_check_path: Optional[Path] = None,
    verify_path: Optional[Path] = None,
    signal_stats_path: Optional[Path] = None,
) -> str:
    """从台账渲染 reports/data_source_health.md 并写盘，返回渲染后的正文。"""
    page_path = Path(path) if path is not None else DEFAULT_PAGE_PATH
    history = load_stats_health(history_path)
    total = len(history)
    conflicts = sum(1 for item in history if item.get("verdict") == "conflict")
    live_only = sum(1 for item in history if item.get("verdict") == "live_only")
    off_session = sum(1 for item in history if item.get("verdict") == "off_session")

    lines = [
        "# 🩺 市场统计数据源健康台账",
        "",
        "> 每日大盘复盘自动记录「live 实时口径 vs 日线仓库口径」交叉核验结果；",
        "> 判定规则：|宽度 Δpp| ≥ 15 或涨跌停差符号相反 → conflict（已自动修正为仓库口径并告警）。",
        "",
        f"- 共 {total} 条记录：**aligned** {total - conflicts - live_only - off_session} 条，"
        f"**conflict** {conflicts} 条，**off_session（非交易日）** {off_session} 条，"
        f"**live_only（未对齐）** {live_only} 条。",
        "",
        "| 日期 | 市场 | 状态 | live 宽度 | 仓库宽度 | Δpp | live 涨跌停差 | 仓库涨跌停差 | 记录时间 |",
        "|:---|:---|:---|:---|:---|:---|:---|:---|:---|",
    ]
    for item in history:
        verdict = item.get("verdict") or "live_only"
        status = {
            "aligned": "✅ aligned",
            "conflict": "⚠️ conflict",
            "off_session": "🔶 off_session",
        }.get(verdict, "➖ live_only")
        live_ratio = item.get("live_up_ratio")
        wh_ratio = item.get("warehouse_up_ratio")
        gap = item.get("breadth_gap_pp")
        live_s = f"{live_ratio * 100:.1f}%" if live_ratio is not None else "-"
        wh_s = f"{wh_ratio * 100:.1f}%" if wh_ratio is not None else "-"
        gap_s = f"{gap:+.1f}pp" if gap is not None else "-"
        ldiff = item.get("live_limit_diff")
        wdiff = item.get("warehouse_limit_diff")
        ldiff_s = f"{int(ldiff):+d}" if ldiff is not None else "-"
        wdiff_s = f"{int(wdiff):+d}" if wdiff is not None else "-"
        run_at = str(item.get("run_at") or "")[:16].replace("T", " ")
        lines.append(
            f"| {item.get('date') or '-'} | {item.get('region') or '-'} | {status} "
            f"| {live_s} | {wh_s} | {gap_s} | {ldiff_s} | {wdiff_s} | {run_at} |"
        )
    if not history:
        lines.append("| - | - | ➖ 暂无记录 | - | - | - | - | - | - |")
    lines.extend(["", "> 台账文件：`data/market_stats_alignment_history.json`（按 日期+市场 去重，最多保留 90 条）"])

    verify_note = render_verify_summary_markdown(verify_path)
    if verify_note:
        lines.append("")
        lines.append("## 大盘复盘命中回测")
        lines.append("")
        lines.append(verify_note)
        vp = Path(verify_path) if verify_path is not None else DEFAULT_VERIFY_PATH
        try:
            vdata = json.loads(vp.read_text(encoding="utf-8"))
            items = vdata.get("items") or []
            if items:
                lines.append("")
                lines.append("| 日期 | 方向 | 后验5d | 判定(5d) | 口径 |")
                lines.append("|:---|:---|:---|:---|:---|")
                for item in items:
                    fwd = str(item.get("actual_5d") or "-")
                    lines.append(
                        f"| {item.get('date') or '-'} | {item.get('direction') or '-'} "
                        f"| {fwd} | {item.get('verdict_5d') or '-'} "
                        f"| {item.get('aligned_metric') or '-'} |"
                    )
        except (OSError, json.JSONDecodeError, AttributeError):
            pass

    pre_check_note = render_pre_check_summary_markdown(pre_check_path)
    if pre_check_note:
        lines.append("")
        lines.append("## 开盘前预检")
        lines.append("")
        lines.append(pre_check_note)
        pre_path = Path(pre_check_path) if pre_check_path is not None else DEFAULT_PRE_CHECK_PATH
        try:
            pre_data = json.loads(pre_path.read_text(encoding="utf-8"))
            for item in pre_data.get("checks", []):
                mark = {
                    "ok": "✅", "warn": "⚠️", "fail": "❌",
                }.get(item.get("status"), "➖")
                lines.append(f"- {mark} {item.get('name', '?')}：{item.get('detail', '')}")
        except (OSError, json.JSONDecodeError, AttributeError):
            pass

    signal_note = render_signal_stats_summary_markdown(signal_stats_path)
    if signal_note:
        lines.append("")
        lines.append("## 信号统计与调参跟踪")
        lines.append("")
        lines.append(signal_note)
        sp = Path(signal_stats_path) if signal_stats_path is not None else DEFAULT_SIGNAL_STATS_PATH
        try:
            sdata = json.loads(sp.read_text(encoding="utf-8"))
            comparisons = (sdata.get("tuning_track") or {}).get("comparisons") or []
            if comparisons:
                lines.append("")
                lines.append("| 方向 | 基线 | 当前 | Δpp | 判定 | 应用时间 |")
                lines.append("|:---|:---|:---|:---|:---|:---|")
                for comp in comparisons:
                    before = comp.get("before")
                    now = comp.get("now")
                    before_s = f"{before * 100:.1f}%" if before is not None else "-"
                    now_s = f"{now * 100:.1f}%" if now is not None else "-"
                    delta = comp.get("delta_pp")
                    delta_s = f"{delta:+.1f}pp" if delta is not None else "-"
                    lines.append(
                        f"| {comp.get('side', '?')} | {before_s} | {now_s} | {delta_s} "
                        f"| {comp.get('verdict', '持平')} | {comp.get('applied_at') or '-'} |"
                    )
        except (OSError, json.JSONDecodeError, AttributeError):
            pass

    page = "\n".join(lines) + "\n"
    try:
        page_path.parent.mkdir(parents=True, exist_ok=True)
        page_path.write_text(page, encoding="utf-8")
    except Exception as exc:  # noqa: BLE001
        logger.warning("[MarketStatsHealth] save page failed: %s", exc)
    return page
