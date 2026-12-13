# -*- coding: utf-8 -*-
"""Quant Lab 结果输出：JSON 快照 + 自包含 HTML 报告（无外部依赖）。"""

from __future__ import annotations

import html
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional


def _safe_name(text: str) -> str:
    keep = [char if char.isalnum() or char in ("-", "_", ".") else "_" for char in str(text)]
    return "".join(keep).strip("_") or "quant_lab"


def _pct(value: Any, digits: int = 2) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):.{digits}f}%"
    except (TypeError, ValueError):
        return "—"


def _num(value: Any, digits: int = 2) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return "—"


def _grades_text(grades: Optional[Dict[str, Any]]) -> str:
    if not grades:
        return "—"
    order = ("精准", "标准", "偏离", "错误")
    parts = [f"{name} {int(grades.get(name, 0))}" for name in order if grades.get(name)]
    others = [f"{name} {count}" for name, count in grades.items() if name not in order]
    return " / ".join(parts + others) or "—"


def _rows(items: Iterable[Dict[str, Any]], limit: int = 20) -> str:
    cells: List[str] = []
    for record in list(items)[-limit:][::-1]:
        deviation = record.get("deviation") or {}
        predicted = record.get("predicted") or {}
        actual = record.get("actual") or {}
        cells.append(
            "<tr>"
            f"<td>{html.escape(str(record.get('date') or ''))}</td>"
            f"<td>{html.escape(str(record.get('next_date') or ''))}</td>"
            f"<td>{_num(predicted.get('open'))} / {_num(predicted.get('high'))} / "
            f"{_num(predicted.get('low'))} / {_num(predicted.get('close'))}</td>"
            f"<td>{_num(actual.get('open'))} / {_num(actual.get('high'))} / "
            f"{_num(actual.get('low'))} / {_num(actual.get('close'))}</td>"
            f"<td>{_pct(deviation.get('max_dev_pct'))}</td>"
            f"<td>{html.escape(str(deviation.get('grade') or '—'))}</td>"
            f"<td>{'命中' if deviation.get('direction_ok') else ('未命中' if deviation.get('direction_ok') is False else '—')}</td>"
            f"<td>{_num(record.get('next_return_pct'))}%</td>"
            "</tr>"
        )
    return "\n".join(cells)


def _weights_rows(proposal: Dict[str, Any]) -> str:
    before = proposal.get("before") or {}
    after = proposal.get("after") or {}
    details = proposal.get("dimensions") or {}
    rows: List[str] = []
    for name in ("trend", "momentum", "volume", "volatility"):
        detail = details.get(name) or {}
        rows.append(
            "<tr>"
            f"<td>{name}</td>"
            f"<td>{_num(before.get(name), 3)}</td>"
            f"<td>{_num(after.get(name), 3)}</td>"
            f"<td>{_pct(detail.get('hit_rate_pct'))}</td>"
            f"<td>{_num(detail.get('rank_ic'), 3)}</td>"
            f"<td>{_num(detail.get('delta'), 3)}</td>"
            "</tr>"
        )
    return "\n".join(rows)


def build_html(payload: Dict[str, Any]) -> str:
    summary = payload.get("summary") or {}
    naive = payload.get("naive_summary") or {}
    fields = summary.get("fields") or {}
    close_field = fields.get("close") or {}
    proposal = payload.get("weights") or {}
    latest = payload.get("latest_forecast") or {}
    latest_forecast = latest.get("forecast") or {}

    cards = [
        ("前推步数", str(payload.get("steps") or 0)),
        ("收盘 MAPE", _pct(summary.get("mape_mean_pct"))),
        ("收盘 1% 命中", _pct(close_field.get("hit_1pct_rate"))),
        ("方向命中", _pct(summary.get("direction_hit_rate_pct"))),
        # 单一命中率会掩盖「方向能力弱」，把覆盖率与恒定基线并排给出便于正确解读
        ("方向覆盖", _pct((summary.get("direction_diagnostics") or {}).get("coverage_pct"))),
        ("恒定看跌基线", _pct((summary.get("direction_diagnostics") or {}).get("always_down_hit_rate_pct"))),
        ("定级分布", _grades_text(summary.get("grades"))),
        ("朴素基线 MAPE", _pct(naive.get("mape_mean_pct"))),
    ]
    cards_html = "\n".join(
        f"<div class='card'><div class='k'>{html.escape(k)}</div><div class='v'>{html.escape(v)}</div></div>"
        for k, v in cards
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>Quant Lab · {html.escape(str(payload.get('code') or 'OHLC'))}</title>
<style>
  :root {{ color-scheme: light dark; }}
  body {{ margin:0; padding:32px; font-family: ui-sans-serif, system-ui, "Segoe UI", "Microsoft YaHei", sans-serif;
         background:#0f1115; color:#e6e8ee; }}
  h1 {{ font-size:22px; margin:0 0 4px; }}
  .sub {{ color:#8b93a7; font-size:13px; margin-bottom:24px; }}
  .cards {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(160px,1fr)); gap:12px; margin-bottom:28px; }}
  .card {{ background:#171a21; border:1px solid #262b36; border-radius:10px; padding:14px 16px; }}
  .card .k {{ color:#8b93a7; font-size:12px; margin-bottom:6px; }}
  .card .v {{ font-size:20px; font-weight:600; font-variant-numeric:tabular-nums; }}
  h2 {{ font-size:15px; margin:28px 0 10px; color:#c8cede; }}
  table {{ width:100%; border-collapse:collapse; font-size:12.5px; font-variant-numeric:tabular-nums; }}
  th, td {{ text-align:left; padding:7px 8px; border-bottom:1px solid #232833; }}
  th {{ color:#8b93a7; font-weight:500; }}
  tr:hover td {{ background:#151922; }}
  .note {{ color:#8b93a7; font-size:12px; line-height:1.6; margin-top:8px; }}
</style>
</head>
<body>
  <h1>Quant Lab · {html.escape(str(payload.get('code') or 'OHLC'))}</h1>
  <div class="sub">
    {html.escape(str(payload.get('start_date') or ''))} → {html.escape(str(payload.get('end_date') or ''))}
    · 总日线 {payload.get('bars') or 0} 根 · 生成于 {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}
  </div>
  <div class="cards">{cards_html}</div>

  <h2>下一交易日预测</h2>
  <table>
    <tr><th>开</th><th>高</th><th>低</th><th>收</th><th>涨跌幅</th><th>强度</th><th>信号动作</th></tr>
    <tr>
      <td>{_num(latest_forecast.get('open'))}</td>
      <td>{_num(latest_forecast.get('high'))}</td>
      <td>{_num(latest_forecast.get('low'))}</td>
      <td>{_num(latest_forecast.get('close'))}</td>
      <td>{_pct(latest.get('change_pct'))}</td>
      <td>{_num((latest.get('strength') or {}).get('score'))} · {html.escape(str((latest.get('strength') or {}).get('band') or '—'))}</td>
      <td>{html.escape(str((latest.get('signal') or {}).get('action') or '—'))}</td>
    </tr>
  </table>

  <h2>强度权重迭代</h2>
  <table>
    <tr><th>维度</th><th>原权重</th><th>新权重</th><th>方向命中</th><th>秩相关 IC</th><th>步进</th></tr>
    {_weights_rows(proposal)}
  </table>
  <div class="note">{html.escape(str(proposal.get('reason') or ''))}</div>

  <h2>最近验证明细</h2>
  <table>
    <tr><th>预测日</th><th>验证日</th><th>预测 OHLC</th><th>实际 OHLC</th><th>最大偏差</th><th>定级</th><th>方向</th><th>次日收益</th></tr>
    {_rows(payload.get('records') or [])}
  </table>
  <div class="note">
    定级口径：最大字段偏差 ≤1% 精准 / ≤2.5% 标准 / ≤5% 偏离 / &gt;5% 或方向反转错误。
    预测仅基于历史 OHLCV 与技术信号，不构成投资建议。
  </div>
</body>
</html>
"""


def write_outputs(
    payload: Dict[str, Any],
    out_dir: str | Path,
    *,
    name: Optional[str] = None,
    write_html: bool = True,
) -> Dict[str, str]:
    """写出 JSON 快照与 HTML 报告，返回路径表。"""
    target_dir = Path(out_dir).expanduser()
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    base = _safe_name(name or payload.get("code") or "quant_lab")

    json_path = target_dir / f"{base}_{stamp}.json"
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    paths = {"json": str(json_path)}

    if write_html:
        html_path = target_dir / f"{base}_{stamp}.html"
        html_path.write_text(build_html(payload), encoding="utf-8")
        paths["html"] = str(html_path)
    return paths
