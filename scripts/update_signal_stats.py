#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
信号统计台账（只读）
====================

把近 N 个交易日的执行信号按 信号类型×action×horizon 聚合命中率，落盘
JSON 台账（data/intraday_signal_stats.json），供面板展示与执行门槛调优参考：
命中率明显低于 50%（方向样本口径）的信号类型将被标注，提示收紧对应执行规则。

口径与 scripts/intraday_signal_review.py 完全一致（触发bar/收益/hit 语义），
复用其 load_signals/build_review，仅做持久化与建议标注。

用法：
  python scripts/update_signal_stats.py                    # 默认近10个交易日
  python scripts/update_signal_stats.py --days 20 --out data/intraday_signal_stats.json
  python scripts/update_signal_stats.py --threshold 0.55   # 建议阈值（默认 0.50）
  python scripts/update_signal_stats.py --apply --yes      # 应用调参草案到 .env（写回滚点）
  python scripts/update_signal_stats.py --rollback         # 回滚最近一次调参
  python scripts/update_signal_stats.py --notify           # 有建议收紧/调参草案时发送提醒
  python scripts/update_signal_stats.py --daemon           # 盘后窗口自动生成 + 提醒（每日一次）
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import sys
import time
from datetime import timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.services.intraday_execution_service import (  # noqa: E402
    DEFAULT_ENTRY_MIN_SCORE,
    DEFAULT_TAKE_PROFIT_PCT,
    _cn_now,  # noqa: E402
)
from src.utils.data_processing import safe_json_loads

_REVIEW_PATH = ROOT / "scripts" / "intraday_signal_review.py"
_SPEC = importlib.util.spec_from_file_location("intraday_signal_review", _REVIEW_PATH)
assert _SPEC and _SPEC.loader is not None
_REVIEW = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_REVIEW)

DEFAULT_OUT = ROOT / "data" / "intraday_signal_stats.json"
DEFAULT_ENV = ROOT / ".env"
DEFAULT_HISTORY = ROOT / "data" / "intraday_tuning_history.json"
DEFAULT_LAST_RUN = ROOT / "data" / "intraday_stats_last_run.txt"


def _group_stats(by_type: Dict[str, Any], keys: tuple):
    """返回 (加权命中率, 方向样本数)（h5 口径）。"""
    n = hits = 0
    for b in by_type.values():
        if b["signal_type"] in keys:
            hb = b["horizons"].get("5") or {}
            n += hb.get("directional", 0)
            hits += hb.get("hits", 0)
    return ((hits / n) if n else None, n)


def build_tuning(entry_rate, entry_n, exit_rate, exit_n,
                 threshold: float = 0.50, min_samples: int = 5) -> Dict[str, Any]:
    """调参草案：命中率持续低于阈值时给出可执行参数建议（仅供人工审核，不自动应用）。"""
    tuning: Dict[str, Any] = {"entry": None, "exit": None, "notes": []}
    if entry_rate is not None and entry_n >= min_samples and entry_rate < threshold:
        gap_pp = (threshold - entry_rate) * 100
        bump = min(5 + int(gap_pp // 10) * 5, 15)
        current = float(os.environ.get("INTRADAY_ENTRY_MIN_SCORE", DEFAULT_ENTRY_MIN_SCORE))
        tuning["entry"] = {
            "action": "raise_min_score",
            "param": "INTRADAY_ENTRY_MIN_SCORE",
            "current": current,
            "suggested": round(current + bump, 1),
            "bump": bump,
            "n": entry_n,
            "reason": f"买入侧 h5 命中率 {entry_rate * 100:.1f}% 低于阈值 {threshold * 100:.0f}%"
                      f"（{entry_n} 个方向样本）——建议上调入场评分门槛",
        }
    if exit_rate is not None and exit_n >= min_samples and exit_rate < threshold:
        current = float(os.environ.get("INTRADAY_TAKE_PROFIT_PCT", DEFAULT_TAKE_PROFIT_PCT))
        tuning["exit"] = {
            "action": "hold_longer",
            "param": "INTRADAY_TAKE_PROFIT_PCT",
            "current": current,
            "suggested": round(current + 0.3, 1),
            "bump": 0.3,
            "n": exit_n,
            "reason": f"离场侧 h5 命中率 {exit_rate * 100:.1f}% 低于阈值（{exit_n} 个方向样本）"
                      f"——离场偏早，建议提高止盈目标或增加离场确认",
        }
    if not tuning["entry"] and not tuning["exit"]:
        tuning["notes"].append("样本不足或命中率达标，无需调参")
    return tuning


def build_tuning_track(stats: Dict[str, Any],
                       history_path: Optional[Path]) -> Dict[str, Any]:
    """调参生效跟踪：对比最近一次应用前的基线命中率与当前命中率。"""
    empty = {"baseline": None, "comparisons": []}
    if not history_path or not Path(history_path).is_file():
        return empty
    try:
        history = json.loads(Path(history_path).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return empty
    if not history:
        return empty
    last = history[-1]
    base = last.get("baseline") or {}
    entry_now = (stats.get("advisory") or {}).get("entry_h5_rate")
    exit_now = (stats.get("advisory") or {}).get("exit_h5_rate")
    comparisons = []
    for side, key, now in (("entry", "entry_h5_rate", entry_now),
                           ("exit", "exit_h5_rate", exit_now)):
        before = base.get(key)
        if before is None or now is None:
            continue
        delta_pp = (now - before) * 100
        verdict = "改善" if delta_pp > 1 else ("恶化" if delta_pp < -1 else "持平")
        comparisons.append({
            "side": side,
            "before": before,
            "now": now,
            "delta_pp": round(delta_pp, 1),
            "verdict": verdict,
            "applied_at": last.get("applied_at"),
        })
    return {"baseline": base, "comparisons": comparisons}


def build_stats(review: Dict[str, Any], day_from, day_to,
                threshold: float = 0.50,
                history_path: Optional[Path] = None) -> Dict[str, Any]:
    """从复盘结果构建台账：命中率补齐 + 按类型/方向聚合 + 建议标注。"""
    by_type: Dict[str, Any] = {}
    for key, b in (review.get("by_type") or {}).items():
        horizons = {}
        for h, hb in (b.get("horizons") or {}).items():
            rate = (hb["hits"] / hb["directional"]) if hb["directional"] else None
            horizons[h] = {**hb, "hit_rate": round(rate, 4) if rate is not None else None}
        by_type[key] = {
            "signal_type": b.get("signal_type"),
            "action": b.get("action"),
            "count": b["count"],
            "horizons": horizons,
        }

    totals: Dict[str, Any] = {}
    for h, t in (review.get("totals") or {}).items():
        rate = (t["hits"] / t["directional"]) if t["directional"] else None
        totals[h] = {**t, "hit_rate": round(rate, 4) if rate is not None else None}

    entry_rate, entry_n = _group_stats(by_type, ("entry_buy", "buy"))
    exit_rate, exit_n = _group_stats(by_type, ("exit_stop", "exit_signal", "exit_take_profit", "reduce", "sell", "strong_sell"))

    def _status(rate: Optional[float], label: str) -> str:
        if rate is None:
            return "无样本"
        if rate >= threshold + 0.05:
            return "达标"
        if rate >= threshold:
            return "观察"
        return "建议收紧"

    notes = []
    if entry_rate is not None:
        notes.append(f"买入侧 h5 命中率 {entry_rate * 100:.1f}%（阈值 {threshold * 100:.0f}%）：{_status(entry_rate, '买入')}")
    if exit_rate is not None:
        notes.append(f"离场侧 h5 命中率 {exit_rate * 100:.1f}%（阈值 {threshold * 100:.0f}%）：{_status(exit_rate, '离场')}")
    tuning = build_tuning(entry_rate, entry_n, exit_rate, exit_n, threshold=threshold)
    for side in ("entry", "exit"):
        if tuning[side]:
            notes.append(f"调参草案：{tuning[side]['param']} "
                         f"{tuning[side]['current']} → {tuning[side]['suggested']}"
                         f"（{tuning[side]['reason']}）")
    track = build_tuning_track({"advisory": {"entry_h5_rate": entry_rate,
                                             "exit_h5_rate": exit_rate}},
                               history_path)
    for comp in track["comparisons"]:
        notes.append(f"调参跟踪：{comp['side']}侧 h5 命中率 "
                     f"{comp['before'] * 100:.1f}% → {comp['now'] * 100:.1f}%"
                     f"（{comp['delta_pp']:+.1f}pp，{comp['verdict']}，应用于 {comp['applied_at']}）")

    return {
        "generated_at": _cn_now().isoformat(),
        "window": {"days": None, "day_from": str(day_from), "day_to": str(day_to)},
        "signals_total": review.get("signals_total", 0),
        "evaluated": review.get("evaluated", 0),
        "threshold": threshold,
        "by_type": by_type,
        "by_date": review.get("by_date") or {},
        "totals": totals,
        "advisory": {
            "entry_h5_rate": entry_rate, "entry_h5_n": entry_n,
            "exit_h5_rate": exit_rate, "exit_h5_n": exit_n,
            "notes": notes,
        },
        "tuning": tuning,
        "tuning_track": track,
    }


def apply_tuning(tuning: Dict[str, Any], env_path: Path, history_path: Path,
                 baseline: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """把调参草案写入 .env（python-dotenv 保留注释/格式），并记录回滚点。"""
    from dotenv import dotenv_values, set_key

    changes = []
    for side in ("entry", "exit"):
        rec = tuning.get(side)
        if not rec:
            continue
        param, suggested = rec["param"], rec["suggested"]
        old = dotenv_values(env_path).get(param)
        if old is None:
            old = os.environ.get(param)
        new_value = int(suggested) if float(suggested).is_integer() else suggested
        set_key(str(env_path), param, str(new_value))
        changes.append({
            "param": param,
            "before": old,
            "after": new_value,
            "action": rec["action"],
            "reason": rec["reason"],
        })
    if not changes:
        return {"applied": False, "changes": []}
    record = {
        "applied_at": _cn_now().isoformat(),
        "changes": changes,
        "baseline": baseline or {},
    }
    history = []
    if history_path.is_file():
        history = safe_json_loads(history_path.read_text(encoding="utf-8"), [])
    history.append(record)
    history_path.parent.mkdir(parents=True, exist_ok=True)
    history_path.write_text(
        json.dumps(history, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return {"applied": True, "record": record}


def rollback_tuning(env_path: Path, history_path: Path) -> Dict[str, Any]:
    """回滚最近一次调参：恢复 before 值并移除历史记录。"""
    from dotenv import set_key

    if not history_path.is_file():
        return {"rolled_back": False, "reason": "无历史记录"}
    try:
        history = json.loads(history_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"rolled_back": False, "reason": "历史文件损坏"}
    if not history:
        return {"rolled_back": False, "reason": "无历史记录"}
    record = history.pop()
    restored = []
    for ch in record.get("changes", []):
        if ch.get("before") is not None:
            set_key(str(env_path), ch["param"], str(ch["before"]))
        restored.append({"param": ch["param"], "restored": ch.get("before")})
    history_path.write_text(
        json.dumps(history, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return {"rolled_back": True, "restored": restored}


def build_notification(stats: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """有「建议收紧/调参草案」时构造提醒内容，否则返回 None。"""
    notes = (stats.get("advisory") or {}).get("notes") or []
    tuning = stats.get("tuning") or {}
    if not any("建议收紧" in n or "调参草案" in n for n in notes):
        return None
    lines = [
        "📋 **盘后信号台账 · 调参提醒**",
        "",
        f"窗口：{stats.get('window', {}).get('day_from')} ~ {stats.get('window', {}).get('day_to')}",
        f"信号 {stats.get('signals_total')} 条 / 后验对齐 {stats.get('evaluated')} 条",
        "",
    ]
    lines += [f"- {n}" for n in notes]
    for side in ("entry", "exit"):
        rec = tuning.get(side)
        if isinstance(rec, dict):
            lines.append(f"- 草案：{rec['param']} {rec['current']} → {rec['suggested']}"
                         f"（确认后运行 --apply --yes，反悔用 --rollback）")
    return {"title": f"Intraday 信号台账 | {stats.get('window', {}).get('day_to')}",
            "content": "\n".join(lines), "alert_type": "warning"}


def send_notification(stats: Dict[str, Any]) -> bool:
    """有提醒内容时走通知渠道（route_type=intraday）；返回是否发送。"""
    payload = build_notification(stats)
    if payload is None:
        return False
    from src.notification import NotificationBuilder, NotificationService
    content = NotificationBuilder.build_simple_alert(
        title=payload["title"], content=payload["content"], alert_type=payload["alert_type"])
    NotificationService().send_with_results(content, route_type="intraday")
    return True


def should_run_after_close(now=None) -> bool:
    """盘后窗口：交易日 15:05-23:59。"""
    now = now or _cn_now()
    if now.weekday() >= 5:
        return False
    try:
        from src.core.trading_calendar import is_market_open
        if not bool(is_market_open("cn", now.date())):
            return False
    except Exception:  # noqa: BLE001 - 日历不可用时按交易日处理
        pass
    hm = now.hour * 100 + now.minute
    return 1505 <= hm <= 2359


def main(argv: Optional[List[str]] = None,
         df_provider: Optional[Any] = None) -> int:
    parser = argparse.ArgumentParser(description="信号统计台账（只读）")
    parser.add_argument("--days", type=int, default=10, help="复盘交易日窗口（默认 10）")
    parser.add_argument("--codes", nargs="*", default=None, help="限定股票代码")
    parser.add_argument("--limit", type=int, default=1000, help="信号读取上限")
    parser.add_argument("--threshold", type=float, default=0.50, help="建议阈值（默认 0.50）")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="台账 JSON 路径")
    parser.add_argument("--env", default=str(DEFAULT_ENV), help="环境变量文件（默认 .env）")
    parser.add_argument("--history", default=str(DEFAULT_HISTORY), help="调参回滚历史 JSON 路径")
    parser.add_argument("--apply", action="store_true", help="应用调参草案到 .env（需 --yes 确认）")
    parser.add_argument("--yes", action="store_true", help="确认应用（二次确认）")
    parser.add_argument("--rollback", action="store_true", help="回滚最近一次调参")
    parser.add_argument("--notify", action="store_true", help="有建议收紧/调参草案时发送提醒")
    parser.add_argument("--daemon", action="store_true", help="盘后窗口循环：每日自动生成台账+提醒")
    parser.add_argument("--interval", type=int, default=300, help="daemon 轮询间隔秒数（默认 300）")
    parser.add_argument("--last-run", default=str(DEFAULT_LAST_RUN), help="daemon 每日去重标记文件")
    args = parser.parse_args(argv)

    env_path, history_path = Path(args.env), Path(args.history)
    if args.rollback:
        result = rollback_tuning(env_path, history_path)
        if not result["rolled_back"]:
            print(f"回滚失败: {result['reason']}", file=sys.stderr)
            return 1
        for item in result["restored"]:
            print(f"已回滚 {item['param']} -> {item['restored']}")
        return 0

    if args.daemon:
        last_run = Path(args.last_run)
        while True:
            try:
                today = _cn_now().date()
                if should_run_after_close():
                    already = last_run.is_file() and last_run.read_text(
                        encoding="utf-8").strip() == str(today)
                    if not already:
                        _run_stats_job(args, df_provider)
                        last_run.parent.mkdir(parents=True, exist_ok=True)
                        last_run.write_text(str(today), encoding="utf-8")
                        print(f"今日台账已生成（{today}），等待下一交易日")
                    else:
                        print("今日台账已生成，等待…", flush=True)
                else:
                    print("非盘后窗口，等待…", flush=True)
                time.sleep(args.interval)
            except KeyboardInterrupt:
                print("\n台账守护进程已退出")
                return 0

    stats = _run_stats_job(args, df_provider)
    if args.apply:
        suggestions = [s for s in (stats.get("tuning") or {}).values() if isinstance(s, dict)]
        if not suggestions:
            print("无调参建议，跳过应用")
            return 0
        if not args.yes:
            print("检测到调参草案，需追加 --yes 二次确认后才会写入 .env", file=sys.stderr)
            for s in suggestions:
                print(f"  待应用: {s['param']} {s['current']} -> {s['suggested']}", file=sys.stderr)
            return 2
        baseline = {
            "entry_h5_rate": stats.get("advisory", {}).get("entry_h5_rate"),
            "entry_h5_n": stats.get("advisory", {}).get("entry_h5_n"),
            "exit_h5_rate": stats.get("advisory", {}).get("exit_h5_rate"),
            "exit_h5_n": stats.get("advisory", {}).get("exit_h5_n"),
            "generated_at": stats.get("generated_at"),
            "window": stats.get("window"),
        }
        result = apply_tuning(stats.get("tuning") or {}, env_path, history_path,
                              baseline=baseline)
        if result["applied"]:
            for ch in result["record"]["changes"]:
                print(f"已应用 {ch['param']} {ch['before']} -> {ch['after']}"
                      f"（重启服务后生效；回滚点已记录）")
        else:
            print("无调参建议，跳过应用")
    return 0


def _run_stats_job(args, df_provider=None) -> Dict[str, Any]:
    """生成台账（+可选通知），返回 stats。"""
    day_to = _cn_now().date()
    day_from = day_to - timedelta(days=max(1, args.days) * 2)
    signals = _REVIEW.load_signals(day_from, day_to, codes=args.codes, limit=args.limit)
    if df_provider is None:
        from data_provider.base import DataFetcherManager
        dm = DataFetcherManager()

        def df_provider(code, days):
            return dm.get_minute_data(code, days=days, interval="1m")[0]

    review = _REVIEW.build_review(signals, df_provider)
    stats = build_stats(review, day_from, day_to, threshold=args.threshold)
    stats["window"]["days"] = args.days

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(stats, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(f"信号统计台账已写入: {out}")
    print(f"  信号 {stats['signals_total']} 条 / 后验对齐 {stats['evaluated']} 条")
    for note in stats["advisory"]["notes"]:
        print(f"  {note}")
    if not stats["advisory"]["notes"]:
        print("  暂无足够方向样本，未生成建议")
    if getattr(args, "notify", False):
        sent = send_notification(stats)
        print(f"  提醒：{'已发送' if sent else '无收紧/草案内容，无需提醒'}")
    return stats


if __name__ == "__main__":
    sys.exit(main())
