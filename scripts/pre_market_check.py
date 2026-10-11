#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
开盘前预检脚本
==============

每日开盘前跑一遍，核对盯盘全链路前置条件（对应
`docs/intraday-live-runbook.md` 第 0 节），输出可读 checklist。

检查项：
  1. 日线仓库就绪（daily_bars 最新交易日）；
  2. 台账文件（signal_stats 存在；tuning_history 缺失容错）；
  3. 盯盘池（锁仓 active + INTRADAY_WATCH_CODES，自动加载 .env）；
  4. 指数快照（72h 内 + 有效行，与 data_provider 同校验口径）；
  5. 端口占用（默认 8000，serve 用）；
  6. 信号表列（turnover_cross 等迁移列）；
  7. 报告文件最近日期（信息性）；
  8. （可选 --review）信号复盘空跑一次。

用法：
  python scripts/pre_market_check.py
  python scripts/pre_market_check.py --json /tmp/pre_check.json
  python scripts/pre_market_check.py --review

退出码：0 = 无阻断项（警告可接受）；1 = 存在阻断项（库/快照不可用等）。
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
from datetime import date, datetime
from pathlib import Path
from typing import Any, List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

try:
    from dotenv import load_dotenv  # noqa: E402
except Exception:  # noqa: BLE001 - dotenv 缺失不影响其余检查
    load_dotenv = None

DEFAULT_DB = ROOT / "data" / "stock_analysis.db"
DEFAULT_WAREHOUSE = ROOT / "data" / "warehouse.duckdb"
DEFAULT_SNAPSHOT = ROOT / "data" / "cache" / "main_indices_snapshot.json"
DEFAULT_STATS = ROOT / "data" / "intraday_signal_stats.json"
DEFAULT_TUNING = ROOT / "data" / "intraday_tuning_history.json"
DEFAULT_REPORTS_DIR = ROOT / "reports"
DEFAULT_PORT = 8000
SNAPSHOT_MAX_AGE_HOURS = 72.0

# 信号表迁移后应有的关键列（幂等迁移由 src/storage.py 启动时自动补列）
SIGNAL_TABLE_REQUIRED_COLUMNS = (
    "turnover_cross", "regime", "regime_score", "sentiment_level",
    "vol_ratio", "position_pct",
)

_STATUS_TEXT = {"ok": "[OK]  ", "warn": "[WARN]", "fail": "[FAIL]"}


class Check:
    """单条预检结果：status ∈ ok / warn / fail。"""

    def __init__(self, name: str, status: str, detail: str) -> None:
        self.name = name
        self.status = status  # ok / warn / fail
        self.detail = detail

    def render(self) -> str:
        return f"{_STATUS_TEXT.get(self.status, '[??]  ')} {self.name}：{self.detail}"


def check_warehouse(
    path: Path,
    today: date,
    *,
    now: Optional[datetime] = None,
) -> Check:
    """日线仓库：文件存在 + 完整覆盖最新已完成交易日。"""
    name = "日线仓库"
    if not path.exists():
        return Check(name, "fail", f"缺失（{path}）")
    try:
        import duckdb
        con = duckdb.connect(str(path), read_only=True)
        try:
            row = con.execute(
                "SELECT max(trade_date), count(*) FROM daily_bars"
            ).fetchone()
            coverage_rows = con.execute(
                """
                SELECT trade_date, COUNT(*) AS row_count
                FROM daily_bars
                GROUP BY trade_date
                ORDER BY trade_date DESC
                LIMIT 30
                """
            ).fetchall()
        finally:
            con.close()
    except Exception as exc:  # noqa: BLE001
        return Check(name, "fail", f"读取失败（{type(exc).__name__}: {str(exc)[:100]}）")
    if not row or row[0] is None:
        return Check(name, "warn", "daily_bars 无数据（待首次仓库刷新）")
    max_coverage = max(int(item[1] or 0) for item in coverage_rows) if coverage_rows else 0
    coverage_floor = max(1, int(max_coverage * 0.8))
    last_day = next(
        (
            trade_date
            for trade_date, row_count in coverage_rows
            if int(row_count or 0) >= coverage_floor
        ),
        None,
    )
    if last_day is None:
        return Check(
            name,
            "fail",
            f"daily_bars 无完整覆盖交易日（全局最大 {row[0]}，共 {row[1]} 行）",
        )
    try:
        from src.core.trading_calendar import get_effective_trading_date

        # A pre-market check must not require today's completed daily bar before
        # the market has closed. Use the current clock (caller-injectable in
        # tests) so the expected date advances only after the close.
        current_time = now or datetime.combine(today, datetime.now().time())
        expected = get_effective_trading_date(
            "cn",
            current_time=current_time,
        )
    except Exception:  # noqa: BLE001 - 日历不可用时退化为传入日期
        expected = today
    note = (
        f"最新完整交易日 {last_day}（{coverage_floor}+ 只覆盖；共 {row[1]} 行）"
    )
    if last_day < expected:
        return Check(name, "fail", f"{note}，落后目标交易日 {expected}")
    if last_day > expected:
        return Check(name, "fail", f"{note}，超过目标交易日 {expected}")
    if row[0] != last_day:
        note += f"，全局最大日期 {row[0]} 仅少量样本"
    return Check(name, "ok", note)


def check_ledger(stats_path: Path, tuning_path: Path) -> Check:
    """台账文件：signal_stats 应有；tuning_history 缺失容错。"""
    name = "台账文件"
    parts: List[str] = []
    if stats_path.exists():
        try:
            stats = json.loads(stats_path.read_text(encoding="utf-8"))
            window = stats.get("window") or {}
            parts.append(
                f"signal_stats 存在（生成 {stats.get('generated_at', '?')[:16]}，"
                f"窗口至 {window.get('day_to', '?')}）"
            )
        except (OSError, json.JSONDecodeError):
            parts.append("signal_stats 损坏（JSON 解析失败）")
    else:
        parts.append("signal_stats 缺失（运行 update_signal_stats.py 后生成）")
    if tuning_path.exists():
        parts.append("tuning_history 存在")
    else:
        parts.append("tuning_history 缺失（首次调参自动创建，容错）")
    return Check(name, "ok", "；".join(parts))


def check_watch_pool(db_path: Path) -> Check:
    """盯盘池：锁仓 active + INTRADAY_WATCH_CODES（.env 已加载）。"""
    import os
    name = "盯盘池"
    codes = (os.environ.get("INTRADAY_WATCH_CODES") or "").strip()
    active = 0
    if db_path.exists():
        try:
            import sqlite3
            con = sqlite3.connect(str(db_path))
            try:
                row = con.execute(
                    "SELECT count(*) FROM locked_stocks WHERE status='active'"
                ).fetchone()
                active = int(row[0]) if row else 0
            finally:
                con.close()
        except Exception:  # noqa: BLE001 - 表缺失等按 0 处理
            active = 0
    n_codes = len([c for c in codes.split(",") if c.strip()])
    detail = f"env codes {n_codes} 只 + 锁仓 active {active} 只"
    if n_codes == 0 and active == 0:
        return Check(
            name, "warn",
            detail + " → 开盘前必须传 codes 或设 INTRADAY_WATCH_CODES / 锁仓 active",
        )
    return Check(name, "ok", detail)


def check_index_snapshot(path: Path, now: datetime) -> Check:
    """指数快照：存在 + 72h 内 + 有效行（name + current 可解析）。"""
    name = "指数快照"
    if not path.exists():
        return Check(name, "fail", f"缺失（{path}）→ live 全源失败时无兜底")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        fetched_at = data.get("fetched_at") or data.get("saved_at")
        regions = data.get("regions") or {}
        rows: List[Any] = []
        for region_rows in regions.values():
            if isinstance(region_rows, list):
                rows.extend(region_rows)
    except (OSError, json.JSONDecodeError) as exc:
        return Check(name, "fail", f"JSON 损坏（{str(exc)[:80]}）")
    valid = [
        r for r in rows
        if isinstance(r, dict) and r.get("name")
        and _parse_float(r.get("current")) is not None
    ]
    if fetched_at:
        try:
            age_h = (now - datetime.fromisoformat(fetched_at)).total_seconds() / 3600.0
        except (TypeError, ValueError):
            age_h = None
        if age_h is not None and age_h > SNAPSHOT_MAX_AGE_HOURS:
            return Check(
                name, "fail",
                f"超龄 {age_h:.1f}h（> {SNAPSHOT_MAX_AGE_HOURS:.0f}h 失效，需刷新）",
            )
    if not valid:
        return Check(name, "fail", "无有效指数行（快照被退化行污染，见 §10.29 防污染修复）")
    return Check(name, "ok", f"{len(valid)} 条有效指数行（fetched_at={fetched_at or '?'}）")


def _parse_float(value: Any) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def check_port(port: int) -> Check:
    """端口占用：serve 默认 8000。"""
    name = f"端口 {port}"
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(1.0)
    try:
        result = s.connect_ex(("127.0.0.1", port))
    except OSError:
        result = 1
    finally:
        s.close()
    if result == 0:
        return Check(name, "warn", "被占用（停旧进程或 serve 换 --port 8001）")
    return Check(name, "ok", "空闲")


def check_signal_table(db_path: Path) -> Check:
    """信号表：存在 + 迁移列齐（缺列重启服务自动补）。"""
    name = "信号表"
    if not db_path.exists():
        return Check(name, "fail", f"数据库缺失（{db_path}）")
    try:
        import sqlite3
        con = sqlite3.connect(str(db_path))
        try:
            tables = {
                r[0] for r in con.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if "intraday_execution_signals" not in tables:
                return Check(name, "fail", "intraday_execution_signals 表缺失")
            cols = {
                r[1] for r in con.execute(
                    "PRAGMA table_info(intraday_execution_signals)"
                ).fetchall()
            }
            missing = [c for c in SIGNAL_TABLE_REQUIRED_COLUMNS if c not in cols]
            count = con.execute(
                "SELECT count(*) FROM intraday_execution_signals"
            ).fetchone()[0]
        finally:
            con.close()
    except Exception as exc:  # noqa: BLE001
        return Check(name, "fail", f"读取失败（{str(exc)[:100]}）")
    if missing:
        return Check(
            name, "warn",
            f"缺迁移列 {missing}（重启服务触发幂等迁移自动补列）",
        )
    return Check(name, "ok", f"迁移列齐备，现有信号 {count} 条")


def check_reports(reports_dir: Path) -> Check:
    """最近一份大盘复盘报告日期（信息性）。"""
    name = "复盘报告"
    files = sorted(reports_dir.glob("market_review_*.md")) if reports_dir.exists() else []
    if not files:
        return Check(name, "warn", "无历史报告（首次运行属正常）")
    latest = files[-1]
    date_part = latest.name.replace("market_review_", "").replace(".md", "")
    return Check(name, "ok", f"最新 {latest.name}（{date_part}）")


def run_signal_review(script: Path, timeout: int = 120) -> Check:
    """可选：跑一次信号复盘空跑（0 信号属正常）。"""
    name = "信号复盘"
    if not script.exists():
        return Check(name, "warn", f"脚本缺失（{script}）")
    try:
        proc = subprocess.run(
            [sys.executable, str(script), "--days", "1"],
            capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return Check(name, "warn", "超时（120s），跳过（不影响其余检查）")
    if proc.returncode != 0:
        return Check(
            name, "warn",
            f"退出码 {proc.returncode}（{proc.stderr.strip()[:100] or proc.stdout.strip()[:100]}）",
        )
    return Check(name, "ok", "空跑正常（0 信号输出空复盘符合预期）")


def run_all(db: Path, warehouse: Path, snapshot: Path, stats: Path,
            tuning: Path, reports_dir: Path, port: int,
            with_review: bool = False) -> List[Check]:
    today = date.today()
    now = datetime.now()
    checks = [
        check_warehouse(warehouse, today, now=now),
        check_ledger(stats, tuning),
        check_watch_pool(db),
        check_index_snapshot(snapshot, now),
        check_port(port),
        check_signal_table(db),
        check_reports(reports_dir),
    ]
    if with_review:
        checks.append(run_signal_review(ROOT / "scripts" / "intraday_signal_review.py"))
    return checks


def render_text(checks: List[Check]) -> str:
    lines = [
        "# 开盘前预检",
        f"时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        "",
    ]
    lines += [c.render() for c in checks]
    counts = {"ok": 0, "warn": 0, "fail": 0}
    for c in checks:
        counts[c.status] = counts.get(c.status, 0) + 1
    lines += [
        "",
        f"汇总：{counts['ok']} 通过 / {counts['warn']} 警告 / {counts['fail']} 阻断",
        "结论：" + ("存在阻断项，开盘前需处理。" if counts["fail"] else "可开盘。"),
    ]
    return "\n".join(lines)


def main(argv: Optional[List[str]] = None) -> int:
    # 仅作为脚本执行时加载根 .env；被测试/其他模块 import 时不产生
    # 写入 os.environ 的副作用（会把整个测试会话污染为真实配置）。
    # 显式尊重 ENV_FILE（测试隔离），未设置时回退到项目根 .env。
    if load_dotenv is not None:
        env_file = os.getenv("ENV_FILE") or (ROOT / ".env")
        load_dotenv(dotenv_path=env_file, override=False)
    parser = argparse.ArgumentParser(description="开盘前预检（runbook 第 0 节）")
    parser.add_argument("--db", default=str(DEFAULT_DB))
    parser.add_argument("--warehouse", default=str(DEFAULT_WAREHOUSE))
    parser.add_argument("--snapshot", default=str(DEFAULT_SNAPSHOT))
    parser.add_argument("--stats", default=str(DEFAULT_STATS))
    parser.add_argument("--tuning", default=str(DEFAULT_TUNING))
    parser.add_argument("--reports-dir", default=str(DEFAULT_REPORTS_DIR))
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--review", action="store_true", help="额外跑一次信号复盘空跑")
    parser.add_argument("--json", type=str, help="把结果写入 JSON 文件")
    args = parser.parse_args(argv)

    checks = run_all(
        Path(args.db), Path(args.warehouse), Path(args.snapshot),
        Path(args.stats), Path(args.tuning), Path(args.reports_dir),
        args.port, with_review=args.review,
    )
    text = render_text(checks)
    print(text)
    if args.json:
        out_path = Path(args.json)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        counts = {"ok": 0, "warn": 0, "fail": 0}
        for c in checks:
            counts[c.status] = counts.get(c.status, 0) + 1
        out_path.write_text(
            json.dumps({
                "generated_at": datetime.now().isoformat(timespec="seconds"),
                "counts": counts,
                "need_alert": counts.get("warn", 0) > 0 or counts.get("fail", 0) > 0,
                "checks": [
                    {"name": c.name, "status": c.status, "detail": c.detail}
                    for c in checks
                ],
                "text": text,
            }, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"已写入 {args.json}")
    return 1 if any(c.status == "fail" for c in checks) else 0


if __name__ == "__main__":
    raise SystemExit(main())
