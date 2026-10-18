# -*- coding: utf-8 -*-
"""公共池「分析预热」批处理：按需把个股分析结果跑出来写进公共池。

为什么要批处理而不是"点一下全量跑"：
    单只全量分析（取数 + LLM + 组装）实测 20~48 秒；全市场约 5400 只
    → 单线程需 40~70 小时。因此只能**分批、限速、跑在受控进程里**。

「按日期判定是否重算」：
    每行写入 ``analysis_base_date``（该次分析所依据的交易日）。同一交易日内
    已经算过的票不再重算；跨交易日才重算 —— 这就是"按日期计算需要不需要重新分析"。

用法：
    python scripts/pool_analyze_batch.py --limit 200           # 本轮最多算 200 只
    python scripts/pool_analyze_batch.py --limit 50 --sleep 0.5
    python scripts/pool_analyze_batch.py --workers 4            # 4 线程并行 LLM 分析
    python scripts/pool_analyze_batch.py --force                # 忽略交易日缓存，强制重算

建议由独立 systemd 服务/定时器调用（配 CPUQuota + nice），不要占用 API 进程。
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from src.services import stock_pool  # noqa: E402


def _current_trade_date() -> str:
    """当前交易日（简化：按北京时间的日期；休市日由上层调度决定要不要跑）。"""
    return datetime.now(timezone.utc).astimezone().strftime("%Y-%m-%d")


def _run_quote_only(code: str) -> Dict[str, Any]:
    """轻量模式：只抓一次实时行情写池（不做 LLM 分析）。

    为什么够用：**全市场四价预测已由夜间全量任务写进 next_day_forecasts 台账**，
    池的"行情 + 预测对齐"只需要行情这份 payload；预测由 get_stock_snapshot_readonly
    直接读台账。这样全量 5400 只只需几分钟~几十分钟，且完全不占 LLM 额度。
    """
    from src.services.stock_service import StockService

    raw = StockService().get_realtime_quote(code) or {}
    payload = {
        key: raw.get(key)
        for key in (
            "current_price",
            "change",
            "change_percent",
            "open",
            "high",
            "low",
            "prev_close",
            "volume",
            "amount",
            # 量比/换手率：做T四条铁律的门控输入；池优先秒回生效后，这里缺字段会让门控静默失效
            "turnover_rate",
            "volume_ratio",
            "update_time",
        )
    }
    payload = {k: v for k, v in payload.items() if v is not None}
    if not payload.get("current_price"):
        return {}
    # 带上市场阶段/交易日：池内「行情秒回」要靠它判断「这份数据是否已收盘（时效可放宽）」。
    # 此前这里只写价量字段，线上抽样 400 行有 238 行缺 phase，收盘后也吃不到放宽窗口。
    try:
        from src.services.kline_service import market_phase_snapshot

        payload.update({k: v for k, v in market_phase_snapshot(code).items() if v is not None})
    except Exception:  # noqa: BLE001 - 阶段判断失败不影响行情写入（读者会从严处理）
        pass
    return {"code": raw.get("stock_code") or code, "name": raw.get("stock_name"), "payload": payload}


def _run_one(code: str) -> Dict[str, Any]:
    from src.core.pipeline import StockAnalysisPipeline
    from src.enums import ReportType

    pipeline = StockAnalysisPipeline()
    result = pipeline.analyze_stock(
        code, ReportType.SIMPLE, f"pool-batch-{code}", force_refresh=True
    )
    return {
        "code": getattr(result, "code", None) or code,
        "name": getattr(result, "name", None),
        "payload": stock_pool.analysis_payload_from_result(result),
    }


def _pending_codes(limit: int, *, force: bool, db_path: str) -> List[str]:
    """挑本轮要算的票：优先「从未算过」，其次「分析基准日 != 当前交易日」。"""
    stock_pool.ensure_schema(db_path)
    conn = sqlite3.connect(db_path, timeout=10)
    try:
        today = _current_trade_date()
        if force:
            rows = conn.execute(
                "SELECT code FROM stock_pool ORDER BY updated_at ASC LIMIT ?", (limit,)
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT code FROM stock_pool
                WHERE payload_json IS NULL
                   OR COALESCE(analysis_base_date, '') <> ?
                ORDER BY (payload_json IS NOT NULL), updated_at ASC
                LIMIT ?
                """,
                (today, limit),
            ).fetchall()
    except sqlite3.Error as exc:
        print(f"[pool-batch][warn] 选取待算标的失败，本轮跳过：{exc}")
        rows = []
    finally:
        conn.close()
    return [str(r[0]) for r in rows]


def main() -> int:
    ap = argparse.ArgumentParser(description="公共池分析预热批处理")
    ap.add_argument("--limit", type=int, default=200)
    ap.add_argument("--sleep", type=float, default=0.2)
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--quote-only", action="store_true",
                    help="只抓实时行情写池，不做 LLM 分析")
    ap.add_argument("--workers", type=int, default=1,
                    help="并行 worker 数（>1 时用 ThreadPoolExecutor 并行分析）")
    args = ap.parse_args()

    db_path = os.getenv("DATABASE_PATH", "./data/stock_analysis.db")
    codes = _pending_codes(args.limit, force=args.force, db_path=db_path)
    if not codes:
        print("[pool-batch] 本轮无需重算（全部已按当前交易日算过）")
        return 0

    today = _current_trade_date()
    ok = failed = skipped = 0

    def _process(code: str) -> tuple[str, str, Optional[Dict[str, Any]]]:
        """处理单只标的，返回 (code, status, outcome)。

        status: "ok" | "skipped" | "failed"
        outcome: 成功时的分析结果，其余为 None。
        """
        try:
            outcome = _run_quote_only(code) if args.quote_only else _run_one(code)
            if outcome.get("payload"):
                return (code, "ok", outcome)
            # 无数据返回（可转债/指数/数据源失败）：记 skipped 并标记 base_date，当日不再重排
            return (code, "skipped", None)
        except Exception as exc:  # noqa: BLE001 - 单只失败不影响整批
            if _looks_like_missing_upstream_data(str(exc)):
                # 上游本就没有这只票的数据：记为 skipped，当日不再重排（避免拖慢整批）
                return (code, "skipped", None)
            print(f"  [warn] {code}: {exc}")
            return (code, "failed", None)

    def _write_result(code: str, status: str, outcome: Optional[Dict[str, Any]]) -> None:
        """把处理结果写回数据库（主线程串行写，避免 SQLite 并发写冲突）。"""
        if status == "ok" and outcome:
            stock_pool.upsert_stock(
                outcome["code"],
                name=outcome.get("name"),
                payload=outcome["payload"],
                data_ts=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                analysis_status="idle",
                source="pool_batch",
                db_path=db_path,
            )
            _mark_base_date(outcome["code"], today, db_path)
        elif status == "skipped":
            _mark_base_date(code, today, db_path)
            _mark_status(code, "skipped", db_path)

    if args.workers > 1:
        # 并行模式：worker 线程只跑分析，写库回主线程
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = {pool.submit(_process, code): code for code in codes}
            for idx, future in enumerate(as_completed(futures), 1):
                code, status, outcome = future.result()
                _write_result(code, status, outcome)
                if status == "ok":
                    ok += 1
                elif status == "skipped":
                    skipped += 1
                else:
                    failed += 1
                if idx % 10 == 0:
                    print(f"[pool-batch] {idx}/{len(codes)} ok={ok} skipped={skipped} failed={failed}")
                time.sleep(max(0.0, args.sleep))
    else:
        # 串行模式（保持原有行为）
        for idx, code in enumerate(codes, 1):
            code, status, outcome = _process(code)
            _write_result(code, status, outcome)
            if status == "ok":
                ok += 1
            elif status == "skipped":
                skipped += 1
            else:
                failed += 1
            if idx % 10 == 0:
                print(f"[pool-batch] {idx}/{len(codes)} ok={ok} skipped={skipped} failed={failed}")
            time.sleep(max(0.0, args.sleep))

    print(f"[pool-batch] 完成：ok={ok} skipped={skipped} failed={failed}（基准日 {today}）")
    return 0


MISSING_DATA_MARKERS = (
    "no data",
    "not found",
    "未找到",
    "无法获取",
    "无法获取历史",
    "timed out",
    "read timeout",
    "too many requests",
    "429",
)


def _looks_like_missing_upstream_data(message: str) -> bool:
    """上游缺数据/被限流 ≠ 真失败：这类票当日跳过即可，不该反复重试拖慢批处理。"""
    text = (message or "").lower()
    return any(marker in text for marker in MISSING_DATA_MARKERS)


def _mark_status(code: str, status: str, db_path: Optional[str]) -> None:
    try:
        conn = sqlite3.connect(db_path or os.getenv("DATABASE_PATH", "./data/stock_analysis.db"), timeout=5)
        conn.execute("UPDATE stock_pool SET analysis_status = ? WHERE code = ?", (status, code))
        conn.commit()
    except sqlite3.Error:
        pass
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


def _mark_base_date(code: str, base_date: str, db_path: Optional[str]) -> None:
    """记录该票这次分析依据的交易日（用于"按日期"判断是否需要重算）。"""
    try:
        conn = sqlite3.connect(db_path or os.getenv("DATABASE_PATH", "./data/stock_analysis.db"), timeout=5)
        conn.execute(
            "ALTER TABLE stock_pool ADD COLUMN analysis_base_date TEXT"
        )
        conn.commit()
    except sqlite3.Error:
        pass  # 列已存在
    try:
        conn = sqlite3.connect(db_path or os.getenv("DATABASE_PATH", "./data/stock_analysis.db"), timeout=5)
        conn.execute(
            "UPDATE stock_pool SET analysis_base_date = ? WHERE code = ?", (base_date, code)
        )
        conn.commit()
    except sqlite3.Error:
        pass
    finally:
        try:
            conn.close()
        except Exception:  # noqa: BLE001
            pass


if __name__ == "__main__":
    raise SystemExit(main())
