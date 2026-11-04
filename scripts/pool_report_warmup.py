# -*- coding: utf-8 -*-
"""公共池报告预热（**独立进程**）：把"池里没有 / 已过期"的票按优先级跑深度分析。

为什么独立成进程（2026-10-17 用户诉求 ①）：
  · 线上 ``.env: MAX_WORKERS=1``，API 内那套"空场才借 worker 的预热"天花板很低 ——
    池任务一跑就占掉唯一的 worker，用户点开就得排队，所以只能挑真空期爬；
  · 把这活挪出 API 进程后：内存/CPU 交给 systemd 限住（Nice + CPUQuota + MemoryMax），
    池子能持续爬坡，而**用户点开的分析永远不会排在池任务后面**。
  · 复用与 API 完全相同的入口（``AnalysisService.analyze_stock``）与同一条写回钩子
    （``save_analysis_history`` → ``pool_analysis_cache``），产物与"用户在页面上点分析"一致。

用法：
    python scripts/pool_report_warmup.py --budget-seconds 1000     # 按时间预算跑满这一跳
    python scripts/pool_report_warmup.py --limit 2                 # 只按条数
    python scripts/pool_report_warmup.py --codes 600000,000001     # 指定代码
    python scripts/pool_report_warmup.py --gaps-only --limit 0     # 一次性全市场回填（只补池内缺口）
    python scripts/pool_report_warmup.py --gaps-only --limit 0 --risk-bypass
                                       # 同上，且风控 REJECT（低市值/停牌）也出报告并标记 risk_blocked

全市场口径（2026-10-31 用户诉求：全市场，而非小部分）：
    候选分母走 ``pool.warmup_priority_codes()``，其台账部分已改为与「四价强弱榜」同一条
    「全市场覆盖优先」解析（跳过盘中监控小批次）。``--gaps-only`` 只补「池里完全没有」的票，
    配合 ``--limit 0``（不限条数）就是一次性全市场回填；之后不带 ``--gaps-only`` 的常规
    定时任务负责滚动刷新过期报告。

为什么用"时间预算"而不是拍一个条数（2026-10-17 用户诉求 ①）：
    实测单只深度分析 147s~418s（差距很大，取决于数据缓存命中），固定 `--limit 2` 有时
    十几分钟才跑完、有时早早收工。``--budget-seconds`` 让脚本"跑到预算快用完就停"，
    剩下的留给下一跳 —— 定时器周期被吃满，又不会撞上下一次触发（撞上 systemd 会跳过这一跳）。
    `--limit` 退化成硬上限（控 LLM 花费），不再需要人去猜该填 2 还是 3。
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))


def _risk_blocked_codes() -> set:
    """风控会永久拒绝的标的（名称含 ST / 退），预热时直接跳过，不占每轮名额。

    这些票走 ``AnalysisService`` 一定会被 ``RiskControlService`` 拦下（ST 风险 / 退市股），
    但池里永远没有报告 → 每轮都被判为 stale 反复入选。实测 *ST卓然(688121) 每轮必失败，
    在 ``--limit 12`` 下等于稳定浪费 8% 吞吐。
    """
    from sqlalchemy import text

    from src.storage import DatabaseManager, pool_code_key

    blocked = set()
    try:
        with DatabaseManager.get_global_instance().get_session() as session:
            rows = session.execute(
                text("SELECT code, name FROM stock_pool WHERE name LIKE '%ST%' OR name LIKE '%退%'")
            ).fetchall()
        for code, _name in rows:
            key = pool_code_key(code)
            if key:
                blocked.add(key)
    except Exception as exc:  # noqa: BLE001 - 过滤失败不影响预热主流程
        print(f"[pool-ext] ST/退市过滤不可用（忽略）：{exc}", flush=True)
    return blocked


def _candidates(
    limit: int,
    codes: List[str],
    max_age_hours: float,
    *,
    gaps_only: bool = False,
) -> List[str]:
    """候选：显式代码按给定顺序；否则走与 API 同一条优先级（最近点开过 → 榜单 → 选股 → 自选 → 台账）。

    ``limit <= 0`` 表示不限条数（一次性全市场回填用）；``gaps_only`` 只补池内缺口，
    跳过「已过期待刷新」的票。
    """
    from src.services import pool_analysis_cache as pool
    from src.storage import DatabaseManager, pool_code_key

    explicit = [c.strip().upper() for c in codes if c and c.strip()]
    universe = explicit or pool.warmup_priority_codes()
    if not universe:
        print("[pool-ext] 候选池为空（台账不可用？）")
        return []
    stale = DatabaseManager.get_global_instance().pool_analysis_stale_codes(universe, max_age_hours)
    if not explicit:
        blocked = _risk_blocked_codes()
        if blocked:
            kept = [c for c in stale if pool_code_key(c) not in blocked]
            if len(kept) != len(stale):
                print(f"[pool-ext] 跳过风控永久拒绝标的 {len(stale) - len(kept)} 只（ST/退市）", flush=True)
            stale = kept
        # 先填「池里完全没有」的票，再回头刷新已过期的票。
        # 全量样本 5000+ 只，过期条目与缺口混在同一条 stale 列表里，
        # 每轮都会分出一部分名额去重跑老报告，覆盖率会长期在低位来回爬。
        try:
            pooled = set(DatabaseManager.get_global_instance().pool_analysis_code_keys())
        except Exception as exc:  # noqa: BLE001 - 读不到池键时退回原顺序
            print(f"[pool-ext] 读取池内代码失败（保持原顺序）：{exc}", flush=True)
            pooled = set()
        if pooled:
            missing = [c for c in stale if pool_code_key(c) not in pooled]
            present = [c for c in stale if pool_code_key(c) in pooled]
            if missing:
                print(
                    f"[pool-ext] 缺口优先：待补 {len(missing)} 只 / 待刷新 {len(present)} 只",
                    flush=True,
                )
            stale = missing if gaps_only else missing + present
        elif gaps_only:
            print("[pool-ext] 池内代码读不到，--gaps-only 无法区分缺口，按全量 stale 继续", flush=True)
    if int(limit) <= 0:
        return stale
    return stale[: max(1, int(limit))]


def _print_coverage(tag: str) -> None:
    """打印池内覆盖：分母是全市场口径（与四价强弱榜同一条目标日解析）。"""
    from src.services import pool_analysis_cache as pool

    try:
        snap = pool._coverage_snapshot()
    except Exception as exc:  # noqa: BLE001 - 覆盖率打不出来不该中断预热
        print(f"[pool-ext] {tag}：覆盖率不可用（{exc}）", flush=True)
        return
    print(
        f"[pool-ext] {tag}：池内 {snap['matched_total']}/{snap['universe_size']}"
        f"（{snap['coverage_pct']}%）",
        flush=True,
    )


def _analyze_one(code: str, *, query_source: str, risk_bypass: bool = False) -> bool:
    """跑一只票的深度分析（与 API 队列里那一步同一个入口）。"""
    from src.services.analysis_service import AnalysisService

    service = AnalysisService()
    result = service.analyze_stock(
        stock_code=code,
        report_type="detailed",
        force_refresh=True,
        query_id=f"pool-ext-{code}-{int(time.time())}",
        trace_id=f"pool-ext-{code}",
        send_notification=False,
        analysis_phase="auto",
        query_source=query_source,
        risk_bypass=risk_bypass,
    )
    return bool(result)


def main() -> int:
    ap = argparse.ArgumentParser(description="公共池报告预热（独立进程）")
    ap.add_argument(
        "--limit",
        type=int,
        default=2,
        help="本轮最多跑几只（硬上限）；0=不限条数（配合 --gaps-only 做一次性全市场回填）",
    )
    ap.add_argument(
        "--gaps-only",
        action="store_true",
        help="只补「池里完全没有」的票，跳过已过期的刷新（一次性全市场回填用）",
    )
    ap.add_argument(
        "--budget-seconds",
        type=float,
        default=0.0,
        help="本跳时间预算（秒）：下一只跑不完就收工，剩下的留给下一跳；0=只用 --limit",
    )
    ap.add_argument("--sleep", type=float, default=1.0, help="每只之间歇多久（秒）")
    ap.add_argument("--workers", type=int, default=1, help="并行 worker 数（>1 时用 ThreadPoolExecutor 并行分析）")
    ap.add_argument("--codes", type=str, default="", help="显式代码，逗号分隔")
    ap.add_argument(
        "--max-age-hours",
        type=float,
        default=float(os.getenv("POOL_ANALYSIS_MAX_AGE_HOURS", "12") or 12),
        help="池里报告超过多久算过期、需要重跑",
    )
    ap.add_argument("--query-source", type=str, default="pool_warmup_ext")
    ap.add_argument(
        "--risk-bypass",
        action="store_true",
        help=(
            "风控 REJECT（市值过低/疑似停牌等）时不短路，继续生成报告并标记 risk_blocked；"
            "ST/退市仍在候选阶段被跳过。仅用于公共池预热，不影响 API 用户触发的分析。"
        ),
    )
    args = ap.parse_args()

    from src.services import pool_analysis_cache as pool

    _print_coverage("开始前")
    codes = _candidates(
        args.limit,
        [c for c in args.codes.split(",") if c],
        args.max_age_hours,
        gaps_only=bool(args.gaps_only),
    )
    if not codes:
        print("[pool-ext] 无需预热（候选都还新鲜）")
        return 0
    # 顺手把"优先级头"落盘：列表接口可以用它做"按榜单/价值优先级取 N"（用户诉求 ④）
    try:
        head = pool.save_priority_head(pool.warmup_priority_codes(), limit=200)
        print(f"[pool-ext] 优先级头已刷新：{head.get('count')} 只", flush=True)
    except Exception as exc:  # noqa: BLE001 - 落盘失败不影响预热
        print(f"[pool-ext] 优先级头落盘失败（忽略）：{exc}", flush=True)

    budget = max(0.0, float(args.budget_seconds or 0))
    first_estimate = float(os.getenv("POOL_WARMUP_TASK_ESTIMATE_SECONDS", "360") or 360)
    workers = max(1, int(args.workers))
    print(f"[pool-ext] 开始：候选 {len(codes)} 只 {codes}（预算 {budget:.0f}s, workers={workers}）", flush=True)
    ok = failed = missing = 0
    started = time.time()
    durations: List[float] = []
    planned = 0

    def _run_and_verify(code: str) -> tuple[str, bool, bool, float]:
        """跑单只分析并验证写回，返回 (code, done, written, elapsed)。"""
        t0 = time.time()
        try:
            done = _analyze_one(
                code,
                query_source=args.query_source,
                risk_bypass=bool(args.risk_bypass),
            )
        except Exception as exc:  # noqa: BLE001 - 单只失败不影响整批
            done = False
            print(f"  [warn] {code}: {exc}", flush=True)
        written = pool.get_pool_report(code) is not None
        elapsed = time.time() - t0
        return (code, done, written, elapsed)

    def _record(code: str, done: bool, written: bool) -> None:
        nonlocal ok, failed, missing
        if done and written:
            ok += 1
        else:
            failed += 1
            if done and not written:
                missing += 1
                pool.record_writeback_failure(reason="worker_postcheck_missing", code=code)

    if workers > 1:
        # 并行模式：worker 线程只跑分析，写库验证回主线程
        budget_lock = threading.Lock()
        budget_exceeded = threading.Event()

        def _budget_check() -> bool:
            if budget <= 0:
                return True
            estimate = sorted(durations)[len(durations) // 2] if durations else first_estimate
            spent = time.time() - started
            if spent + estimate > budget:
                return False
            return True

        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures: Dict[Any, str] = {}
            code_iter = iter(enumerate(codes, 1))
            active = 0
            completed = 0

            def _submit_next() -> bool:
                nonlocal active
                try:
                    idx, code = next(code_iter)
                except StopIteration:
                    return False
                if budget > 0 and not _budget_check():
                    estimate = sorted(durations)[len(durations) // 2] if durations else first_estimate
                    spent = time.time() - started
                    print(
                        f"[pool-ext] 预算用满（已用 {spent:.0f}s + 下一只约 {estimate:.0f}s > {budget:.0f}s），"
                        f"剩余 {len(codes) - idx + 1} 只留给下一跳",
                        flush=True,
                    )
                    budget_exceeded.set()
                    return False
                future = executor.submit(_run_and_verify, code)
                futures[future] = code
                active += 1
                return True

            # 先填满 worker 池
            for _ in range(min(workers, len(codes))):
                if not _submit_next():
                    break

            while futures:
                done_futures = [f for f in futures if f.done()]
                if not done_futures:
                    time.sleep(0.5)
                    continue
                for future in done_futures:
                    code, done, written, elapsed = future.result()
                    futures.pop(future)
                    active -= 1
                    completed += 1
                    _record(code, done, written)
                    durations.append(elapsed)
                    print(
                        f"[pool-ext] {completed}/{len(codes)} {code} analyzed={done} pooled={written} "
                        f"{elapsed:.0f}s",
                        flush=True,
                    )
                    if not budget_exceeded.is_set():
                        _submit_next()
                planned = completed
    else:
        # 串行模式（保持原有行为）
        for idx, code in enumerate(codes, 1):
            if budget > 0:
                estimate = sorted(durations)[len(durations) // 2] if durations else first_estimate
                spent = time.time() - started
                if spent + estimate > budget:
                    print(
                        f"[pool-ext] 预算用满（已用 {spent:.0f}s + 下一只约 {estimate:.0f}s > {budget:.0f}s），"
                        f"剩余 {len(codes) - idx + 1} 只留给下一跳",
                        flush=True,
                    )
                    break
            code, done, written, elapsed = _run_and_verify(code)
            _record(code, done, written)
            print(
                f"[pool-ext] {idx}/{len(codes)} {code} analyzed={done} pooled={written} "
                f"{elapsed:.0f}s",
                flush=True,
            )
            planned += 1
            durations.append(elapsed)
            if idx < len(codes):
                time.sleep(max(0.0, args.sleep))

    summary: Dict[str, Any] = {
        "candidates": len(codes),
        "planned": planned,
        "ok": ok,
        "failed": failed,
        "pooled_missing": missing,
        "elapsed_s": round(time.time() - started, 1),
        "avg_task_s": round(sum(durations) / len(durations), 1) if durations else None,
    }
    _print_coverage("完成后")
    # 带上时间戳：巡检脚本要靠它判断"独立预热还活着吗"（stdout 直写日志文件，没有行前缀）
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    print(f"[pool-ext] {stamp} 完成：{summary}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
