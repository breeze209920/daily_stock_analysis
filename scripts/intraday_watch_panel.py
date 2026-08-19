#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
盯盘快照面板（只读展示）
========================

读取 watch_snapshot 脚本落盘的 latest.json，渲染为终端表格或自包含 HTML，
供人工盯盘/大屏展示使用。不触碰行情与执行服务（信号回看仅读库，fail-open）。

用法：
  python scripts/intraday_watch_panel.py                      # 默认 data/watch/latest.json
  python scripts/intraday_watch_panel.py path/to/latest.json
  python scripts/intraday_watch_panel.py --html panel.html --refresh 15
        # 输出带自动刷新的 HTML：内嵌 JS 每 15 秒 fetch 同目录 latest.json
        # 配极简静态服务：python3 -m http.server 8000 -d data/watch 后开 http://localhost:8000/panel.html
  python scripts/intraday_watch_panel.py --signals 20
        # 追加展示当日已触发的执行信号（entry_buy/reduce/exit_stop/exit_take_profit/exit_signal）
  python scripts/intraday_watch_panel.py --signals 20 --review
        # 追加信号复盘：当日信号 × 1m/5m 后验命中率（需要拉取分钟K线）
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_STATS_PATH = ROOT / "data" / "intraday_signal_stats.json"


SIGNAL_LABELS = {
    "entry_buy": "买入",
    "reduce": "减仓",
    "exit_stop": "止损",
    "exit_take_profit": "止盈",
    "exit_signal": "趋势离场",
    "hold": "观望",
}


def _review_module():
    spec = importlib.util.spec_from_file_location(
        "intraday_signal_review", ROOT / "scripts" / "intraday_signal_review.py")
    assert spec and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_review(signals: Optional[List[Dict[str, Any]]],
                df_provider: Optional[Any] = None) -> Optional[Dict[str, Any]]:
    """信号复盘（信号 × 1m/5m 后验命中率）；失败返回 None 不阻断面板。"""
    if not signals:
        return {"signals_total": 0, "evaluated": 0, "by_type": {}, "totals": {}}
    try:
        module = _review_module()
        if df_provider is None:
            from data_provider.base import DataFetcherManager
            dm = DataFetcherManager()

            def df_provider(code, days):
                return dm.get_minute_data(code, days=days, interval="1m")[0]

        return module.build_review(signals, df_provider)
    except Exception as exc:  # noqa: BLE001 - 复盘失败不阻断面板
        print(f"信号复盘计算失败（已跳过）: {exc}", file=sys.stderr)
        return None


def load_today_signals(limit: int = 20) -> List[Dict[str, Any]]:
    """当日执行信号回看（只读，失败返回空列表）。"""
    from src.services.intraday_execution_service import _cn_now
    from src.storage import DatabaseManager, IntradayExecutionSignalRecord
    db = DatabaseManager.get_instance()
    with db.get_session() as session:
        rows = (
            session.query(IntradayExecutionSignalRecord)
            .filter(IntradayExecutionSignalRecord.trade_date == _cn_now().date())
            .order_by(IntradayExecutionSignalRecord.created_at.desc())
            .limit(int(limit))
            .all()
        )
        return [
            {
                "code": r.code,
                "name": r.name or "",
                "signal_type": r.signal_type,
                "label": SIGNAL_LABELS.get(r.signal_type, r.signal_type),
                "action": r.action,
                "score": r.score,
                "current_price": r.current_price,
                "stop_loss": r.stop_loss,
                "target_price": r.target_price,
                "vol_ratio": r.vol_ratio,
                "regime": r.regime,
                "regime_score": r.regime_score,
                "sentiment_level": r.sentiment_level,
                "position_pct": r.position_pct,
                "turnover_cross": getattr(r, "turnover_cross", None),
                "reason": r.reason,
                "created_at": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]


def _market_lines(market: Dict[str, Any]) -> list:
    rg, st = market.get("regime") or {}, market.get("sentiment") or {}
    return [
        f"市场环境：{rg.get('label') or rg.get('regime') or '-'}"
        f"（评分 {rg.get('score')}，置信 {rg.get('confidence')}）",
        f"市场情绪：{st.get('label') or st.get('level') or '-'}"
        f"（涨跌比 {st.get('advance_ratio')}，禁止开仓 {bool(st.get('block'))}"
        f"{'，统计：仓库对齐' if st.get('stats_source') == 'warehouse' else ''}）",
    ]


def _signal_rows(signals: Optional[List[Dict[str, Any]]]) -> list:
    rows = []
    for s in signals or []:
        cross = s.get("turnover_cross")
        reason = str(s.get("reason") or "-")
        if cross:
            reason = f"{reason}（换手×量比：{cross}）"
        rows.append(" | ".join([
            str(s.get("code") or "-"),
            str(s.get("name") or "-"),
            str(s.get("label") or s.get("signal_type") or "-"),
            _fmt(s.get("score")),
            _fmt(s.get("current_price")),
            _fmt(s.get("stop_loss")),
            _fmt(s.get("target_price")),
            _fmt(s.get("vol_ratio")),
            _fmt(s.get("position_pct")),
            str(s.get("sentiment_level") or "-"),
            str((s.get("created_at") or "-"))[11:19] or "-",
            reason,
        ]))
    return rows


def _rate_cell(hb) -> str:
    if not hb or not hb["directional"]:
        return "—"
    return f"{hb['directional']} 个 / {hb['hits'] / hb['directional'] * 100:.1f}%"


def render_terminal(snapshot: Dict[str, Any],
                    signals: Optional[List[Dict[str, Any]]] = None,
                    review: Optional[Dict[str, Any]] = None) -> str:
    """终端表格渲染（只读展示）。"""
    out: list[str] = []
    out.append(f"盯盘快照 @ {snapshot.get('generated_at')}")
    out.extend(_market_lines(snapshot.get("market") or {}))
    out.append("")
    header = ("代码", "名称", "现价", "分数", "方向", "动作", "涨概率", "量比", "门槛", "量能", "可入场", "仓位", "备注")
    out.append(" | ".join(header))
    out.append("-" * 110)
    for s in snapshot.get("stocks") or []:
        if "error" in s:
            out.append(f"{s.get('code') or '-'} | 读取失败: {s['error']}")
            continue
        entry = s.get("entry") or {}
        notes = "；".join(entry.get("notes") or []) or "-"
        out.append(" | ".join([
            str(s.get("code") or "-"),
            str(s.get("name") or "-"),
            _fmt(s.get("price")),
            _fmt(s.get("score")),
            str(s.get("bias") or "-"),
            str(s.get("action") or "-"),
            _pct(s.get("probability_up")),
            _fmt(s.get("vol_ratio")),
            _fmt(entry.get("env_floor")),
            _fmt(entry.get("vol_floor")),
            "是" if entry.get("eligible") else "否",
            _fmt(entry.get("position_pct")),
            notes,
        ]))
    if signals is not None:
        out.append("")
        out.append(f"当日信号（{len(signals)} 条）")
        sig_header = ("代码", "名称", "信号", "分数", "现价", "止损", "目标", "量比", "仓位", "情绪", "时间")
        out.append(" | ".join(sig_header))
        out.append("-" * 90)
        out.extend(_signal_rows(signals) or ["（当日暂无信号）"])
    if review is not None:
        out.append("")
        out.append(f"信号复盘（{review.get('evaluated')} 条后验对齐）")
        rev_header = ("信号类型", "条数", "h1 方向n/命中率", "h5 方向n/命中率")
        out.append(" | ".join(rev_header))
        out.append("-" * 70)
        for b in sorted(review.get("by_type") or {}, key=lambda k: -review["by_type"][k]["count"]):
            bucket = review["by_type"][b]
            out.append(" | ".join([
                str(bucket.get("signal_type") or b),
                str(bucket["count"]),
                _rate_cell(bucket["horizons"].get("1")),
                _rate_cell(bucket["horizons"].get("5")),
            ]))
        if not review.get("by_type"):
            out.append("（暂无复盘样本）")
        if review.get("by_date"):
            out.append("")
            out.append("命中率走势（按日）:")
            trend_header = ("日期", "h1 方向n/命中率", "h5 方向n/命中率")
            out.append(" | ".join(trend_header))
            out.append("-" * 60)
            for day in review["by_date"]:
                d = review["by_date"][day]
                out.append(" | ".join([str(day), _rate_cell(d.get("1")), _rate_cell(d.get("5"))]))
        if (review.get("advisory") or {}).get("notes"):
            out.append("")
            out.append("台账建议:")
            for note in review["advisory"]["notes"]:
                out.append(f"  {note}")
        if (review.get("tuning_track") or {}).get("comparisons"):
            out.append("")
            out.append("调参跟踪（最近应用后对比）:")
            for c in review["tuning_track"]["comparisons"]:
                icon = "▲" if c["verdict"] == "改善" else ("▼" if c["verdict"] == "恶化" else "―")
                out.append(f"  {c['side']}侧 h5：{c['before'] * 100:.1f}% → {c['now'] * 100:.1f}%"
                           f"（{c['delta_pp']:+.1f}pp {icon}，应用时间 {(c.get('applied_at') or '')[:16]}）")
    return "\n".join(out)


_JS = r"""
const REFRESH_SECONDS = __REFRESH_SECONDS__;
const INITIAL = __INITIAL__;
const INITIAL_SIGNALS = __INITIAL_SIGNALS__;
const INITIAL_REVIEW = __INITIAL_REVIEW__;

function esc(v) {
  return String(v == null ? "" : v)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}
function fmt(v) { return v == null ? "-" : (typeof v === "number" ? v.toFixed(2) : v); }
function pct(v) { return v == null ? "-" : (v * 100).toFixed(1) + "%"; }
function marketLine(m) {
  const rg = (m && m.regime) || {}, st = (m && m.sentiment) || {};
  const srcTag = st.stats_source === "warehouse" ? "，统计：仓库对齐" : "";
  return "市场环境：" + esc(rg.label || rg.regime || "-") + "（评分 " + esc(rg.score) + "，置信 " + esc(rg.confidence) + "）　|　市场情绪：" + esc(st.label || st.level || "-") + "（涨跌比 " + esc(st.advance_ratio) + "，禁止开仓 " + Boolean(st.block) + srcTag + "）";
}
function render(data) {
  document.getElementById("market").textContent = marketLine(data.market);
  const rows = (data.stocks || []).map(function (s) {
    if (s.error) {
      return "<tr class='err'><td colspan='13'>" + esc(s.code) + ": " + esc(s.error) + "</td></tr>";
    }
    const e = s.entry || {};
    const cls = (s.score || 0) >= 70 ? "up" : "flat";
    return "<tr><td class='code'>" + esc(s.code) + "</td><td>" + esc(s.name) + "</td><td>" + fmt(s.price) +
      "</td><td class='" + cls + "'>" + fmt(s.score) + "</td><td>" + esc(s.bias) + "</td><td>" + esc(s.action) +
      "</td><td>" + pct(s.probability_up) + "</td><td>" + fmt(s.vol_ratio) + "</td><td>" + fmt(e.env_floor) +
      "</td><td>" + fmt(e.vol_floor) + "</td><td>" + (e.eligible ? "✅" : "—") + "</td><td>" + fmt(e.position_pct) +
      "</td><td>" + esc((e.notes || []).join("；") || "-") + "</td></tr>";
  });
  document.getElementById("rows").innerHTML = rows.join("") || "<tr><td colspan='13'>无盯盘标的</td></tr>";
}
function renderSignals(signals) {
  const rows = (signals || []).map(function (s) {
    const cross = s.turnover_cross ? ("（换手×量比：" + s.turnover_cross + "）") : "";
    return "<tr><td class='code'>" + esc(s.code) + "</td><td>" + esc(s.name) + "</td><td>" + esc(s.label || s.signal_type) +
      "</td><td>" + fmt(s.score) + "</td><td>" + fmt(s.current_price) + "</td><td>" + fmt(s.stop_loss) +
      "</td><td>" + fmt(s.target_price) + "</td><td>" + fmt(s.vol_ratio) + "</td><td>" + fmt(s.position_pct) +
      "</td><td>" + esc(s.sentiment_level || "-") + "</td><td>" + esc((s.created_at || "").slice(11, 19) || "-") +
      "</td><td>" + esc((s.reason || "-") + cross) + "</td></tr>";
  });
  document.getElementById("signal_rows").innerHTML = rows.join("") || "<tr><td colspan='12'>当日暂无信号</td></tr>";
}
function renderReview(review) {
  if (review == null) { return; }
  const rows = Object.keys(review.by_type || {}).map(function (k) {
    const b = review.by_type[k];
    const h1 = (b.horizons || {})["1"], h5 = (b.horizons || {})["5"];
    const cell = function (hb) { return hb && hb.directional ? hb.directional + " 个 / " + (hb.hits / hb.directional * 100).toFixed(1) + "%" : "—"; };
    return "<tr><td>" + esc(b.signal_type || k) + "</td><td>" + b.count +
      "</td><td>" + cell(h1) + "</td><td>" + cell(h5) + "</td></tr>";
  });
  document.getElementById("review_rows").innerHTML = rows.join("") || "<tr><td colspan='4'>暂无复盘样本</td></tr>";
  const trend = review.by_date || {};
  const trendRows = Object.keys(trend).map(function (day) {
    const d = trend[day];
    const cell = function (hb) { return hb && hb.directional ? hb.directional + " 个 / " + (hb.hits / hb.directional * 100).toFixed(1) + "%" : "—"; };
    return "<tr><td>" + esc(day) + "</td><td>" + cell(d["1"]) + "</td><td>" + cell(d["5"]) + "</td></tr>";
  });
  document.getElementById("review_trend_rows").innerHTML = trendRows.join("");
  const trendEl = document.getElementById("review_trend");
  if (trendEl) { trendEl.style.display = trendRows.length ? "" : "none"; }
}
function renderTuningTrack(review) {
  if (review == null) { return; }
  const rows = ((review.tuning_track || {}).comparisons || []).map(function (c) {
    const cls = c.verdict === "改善" ? "good" : (c.verdict === "恶化" ? "err" : "flat");
    const icon = c.verdict === "改善" ? "▲" : (c.verdict === "恶化" ? "▼" : "―");
    const delta = (c.delta_pp >= 0 ? "+" : "") + c.delta_pp.toFixed(1);
    const sideName = c.side === "entry" ? "买入" : (c.side === "exit" ? "卖出" : esc(c.side));
    return "<tr><td>" + sideName + "</td><td>" + (c.before * 100).toFixed(1) + "%</td><td>" +
      (c.now * 100).toFixed(1) + "%</td><td class='" + cls + "'>" + delta + "pp " + icon +
      "</td><td>" + esc(c.verdict) + "</td><td>" + esc((c.applied_at || "").slice(0, 16)) + "</td></tr>";
  });
  const el = document.getElementById("tuning_track_rows");
  if (el) { el.innerHTML = rows.join("") || "<tr><td colspan='6'>暂无调参对比样本</td></tr>"; }
}
async function refresh() {
  try {
    const r = await fetch("latest.json", { cache: "no-store" });
    if (r.ok) { render(await r.json()); }
  } catch (e) {
    document.getElementById("status").textContent = "离线模式：无法自动刷新（用 python3 -m http.server 服务本目录可启用实时刷新）";
  }
}
render(INITIAL);
renderSignals(INITIAL_SIGNALS);
renderReview(INITIAL_REVIEW);
renderTuningTrack(INITIAL_REVIEW);
if (REFRESH_SECONDS > 0) { setInterval(refresh, REFRESH_SECONDS * 1000); }
"""


def render_html(snapshot: Dict[str, Any],
                signals: Optional[List[Dict[str, Any]]] = None,
                review: Optional[Dict[str, Any]] = None,
                refresh_seconds: int = 15) -> str:
    """自包含 HTML：初始数据内嵌（file:// 可离线看），带 JS 定时 fetch 刷新 + 当日信号表。"""
    def _safe(obj) -> str:
        return json.dumps(obj, ensure_ascii=False).replace("<", "\\u003c")
    js = (_JS
          .replace("__REFRESH_SECONDS__", str(max(0, int(refresh_seconds))))
          .replace("__INITIAL__", _safe(snapshot))
          .replace("__INITIAL_SIGNALS__", _safe(signals or []))
          .replace("__INITIAL_REVIEW__", _safe(review)))
    signals_block = "" if signals is None else """
<h2 style="font-size:16px;margin-top:28px;">当日信号 <span class="muted" id="signal_count">（%d 条）</span></h2>
<table id="signals"><thead><tr><th>代码</th><th>名称</th><th>信号</th><th>分数</th><th>现价</th><th>止损</th><th>目标</th><th>量比</th><th>仓位</th><th>情绪</th><th>时间</th><th>原因</th></tr></thead>
<tbody id="signal_rows"></tbody></table>""" % max(0, len(signals or []))
    review_block = "" if review is None else """
<h2 style="font-size:16px;margin-top:28px;">信号复盘 <span class="muted">（%d 条后验对齐）</span></h2>
<table id="review"><thead><tr><th>信号类型</th><th>条数</th><th>h1 方向n/命中率</th><th>h5 方向n/命中率</th></tr></thead>
<tbody id="review_rows"></tbody></table>""" % max(0, review.get("evaluated", 0))
    review_trend_block = "" if not (review or {}).get("by_date") else """
<h2 style="font-size:16px;margin-top:28px;" id="review_trend">命中率走势 <span class="muted">（按日）</span></h2>
<table id="review_trend_table"><thead><tr><th>日期</th><th>h1 方向n/命中率</th><th>h5 方向n/命中率</th></tr></thead>
<tbody id="review_trend_rows"></tbody></table>"""
    tuning_track_block = "" if not ((review or {}).get("tuning_track") or {}).get("comparisons") else """
<h2 style="font-size:16px;margin-top:28px;">调参跟踪 <span class="muted">（最近应用后对比）</span></h2>
<table id="tuning_track_table"><thead><tr><th>方向</th><th>基线命中率</th><th>当前命中率</th><th>Δpp</th><th>判定</th><th>应用时间</th></tr></thead>
<tbody id="tuning_track_rows"></tbody></table>"""
    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>盯盘面板</title>
<style>
 body {{ background:#0f1419; color:#e6e6e6; font-family:-apple-system,Segoe UI,Microsoft YaHei,sans-serif; margin:24px; }}
 h1 {{ font-size:20px; }} h2 {{ color:#e6e6e6; }} .muted {{ color:#9aa4af; font-size:13px; }}
 table {{ border-collapse:collapse; width:100%; margin-top:12px; font-size:13px; }}
 th,td {{ border-bottom:1px solid #2a3038; padding:8px 10px; text-align:left; white-space:nowrap; }}
 th {{ color:#9aa4af; font-weight:500; }} .up {{ color:#ef5350; }} .flat {{ color:#e6e6e6; }} .err {{ color:#ffb74d; }}
 .good {{ color:#4caf50; }}
 .code {{ color:#64b5f6; }}
</style></head><body>
<h1>盯盘面板 <span class="muted">@ <span id="generated_at">{_esc(snapshot.get('generated_at'))}</span></span></h1>
<p class="muted" id="market">{_esc("　|　".join(_market_lines(snapshot.get("market") or {})))}</p>
<table><thead><tr><th>代码</th><th>名称</th><th>现价</th><th>分数</th><th>方向</th><th>动作</th><th>涨概率</th><th>量比</th><th>门槛</th><th>量能</th><th>可入场</th><th>仓位</th><th>备注</th></tr></thead>
<tbody id="rows"></tbody></table>
{signals_block}
{review_block}
{review_trend_block}
{tuning_track_block}
<p class="muted" id="status">自动刷新：每 {max(0, int(refresh_seconds))} 秒（需 HTTP 服务同目录）</p>
<script>{js}</script>
</body></html>"""


def _fmt(v) -> str:
    if v is None:
        return "-"
    return f"{v:.2f}" if isinstance(v, float) else str(v)


def _pct(v) -> str:
    return "-" if v is None else f"{v * 100:.1f}%"


def _esc(v) -> str:
    return ("" if v is None else str(v)).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def main(argv: Optional[list] = None, df_provider: Optional[Any] = None) -> int:
    parser = argparse.ArgumentParser(description="盯盘快照面板（只读展示）")
    parser.add_argument("path", nargs="?", default="data/watch/latest.json", help="快照 JSON 路径")
    parser.add_argument("--html", default=None, help="输出 HTML 文件路径（可选）")
    parser.add_argument("--refresh", type=int, default=15, help="HTML 自动刷新秒数（0=禁用）")
    parser.add_argument("--signals", type=int, default=0,
                        help="追加当日执行信号回看条数（>0 启用；读库失败自动降级为空）")
    parser.add_argument("--review", action="store_true",
                        help="追加信号复盘（信号 × 1m/5m 后验命中率；需拉取分钟K线）")
    parser.add_argument("--stats", nargs="?", const=str(DEFAULT_STATS_PATH),
                        default=None, help="指定信号统计台账 JSON（存在即自动带出，默认 data/intraday_signal_stats.json）")
    parser.add_argument("--no-stats", action="store_true", help="禁用自动带出盘后台账")
    args = parser.parse_args(argv)

    src = Path(args.path)
    if not src.is_file():
        print(f"未找到快照文件: {src}（先运行 scripts/intraday_watch_snapshot.py --out-dir data/watch）", file=sys.stderr)
        return 1
    try:
        snapshot = json.loads(src.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"快照 JSON 解析失败: {exc}", file=sys.stderr)
        return 1

    signals = None
    review = None
    if args.signals and args.signals > 0:
        try:
            signals = load_today_signals(limit=args.signals)
        except Exception as exc:  # noqa: BLE001 - 信号回看失败不阻断面板
            print(f"信号回看读取失败（已降级为空）: {exc}", file=sys.stderr)
            signals = []
    if args.review:
        if signals is None:
            try:
                signals = load_today_signals(limit=args.signals or 20)
            except Exception as exc:  # noqa: BLE001
                print(f"信号回看读取失败（已降级为空）: {exc}", file=sys.stderr)
                signals = []
        review = load_review(signals, df_provider=df_provider)
    stats_path = Path(args.stats) if args.stats is not None else DEFAULT_STATS_PATH
    if not args.no_stats and review is None:
        try:
            stats = json.loads(stats_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            stats = None
        if stats is not None and review is None:
            review = stats

    print(render_terminal(snapshot, signals=signals, review=review))
    if args.html:
        out = Path(args.html)
        out.write_text(render_html(snapshot, signals=signals, review=review,
                                   refresh_seconds=args.refresh), encoding="utf-8")
        print(f"\nHTML 已输出: {out}（自动刷新 {args.refresh}s）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
