#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""「下一交易日预测 × 模拟盘」合并冒烟（只读，不下单）。

为什么要合起来测：这两块是两个模块，但真实链路是**一条**——
    次日预测（KLinePredictor 三路径） → 注入候选 meta（pred_low/pred_high）
    → 模拟盘选股/开仓评分（rank_candidate_timing / evaluate_entry_timing）
两个模块各自的单测都绿，不代表这条缝还在；本脚本专门盯这条缝。

覆盖四段（全部只读：不写模拟盘库、不下单、不改任何状态）：
  A 预测链路
    A1 `KLinePredictor.project_paths(pred_len=1)` 契约：三条路径齐备、物理约束成立、
       `signal` 字段齐全；
    A2 生产接缝 `SimAutoTrader._next_day_prediction()` 与 A1 逐值一致
       （low = pessimistic.low、high = optimistic.high、base_close = base.close）。
  B 预测进入模拟盘决策
    B1 `rank_candidate_timing`：带/不带 `pred_low|pred_high` 的分数差，必须与
       entry_timing 里按「区间内相对位置 pos」划的四档严格一致（阈值从模块 import，
       当前为 +10/+6/-5/-12 四档，互斥）；
    B2 `evaluate_entry_timing`：同一帧同一候选，带预测后 `entry_score` 的变动与 B1 完全相等
       （即预测只计一次，修正前会被计成 2×）；
    B3 `prediction_band_adjustment`：档位互斥（理由+拦截合计最多一条），
       并顺带报出该样本在旧口径下是否必然重叠（高/低 <= 1.2）。
  C 模拟盘账户一致性（真实账户，只读）
    C1 每个账户跑生产对账 `SimAccountService.verify_invariant`（台账合计 == 可用现金）；
    C2 数量/现金非负；`equity == 现金 + 持仓市值`，且市值能用「数量 × 最新价」独立复算；
  D（可选）UI 侧 Kronos 次日 OHLC 抽样 1 只，确认两条预测链路都能产出且物理约束成立。
  E 汇总 PASS/FAIL + JSON 落盘。

用法：
    python3 scripts/smoke_next_day_sim.py                      # 默认 5 只 + Kronos 1 只
    python3 scripts/smoke_next_day_sim.py --n 8 --no-kronos
    python3 scripts/smoke_next_day_sim.py --codes 600593,000001
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

DEFAULT_WAREHOUSE = str(ROOT / "data" / "warehouse.duckdb")
FRAME_DAYS = 120
EQUITY_TOL = 0.02  # 金额复算容差（元）

CHECKS: List[Dict[str, Any]] = []


def record(name: str, ok: bool, detail: str = "") -> bool:
    CHECKS.append({"check": name, "ok": bool(ok), "detail": detail})
    print("  [%s] %s%s" % ("PASS" if ok else "FAIL", name, ("  " + detail) if detail else ""), flush=True)
    return bool(ok)


def info(name: str, detail: str) -> None:
    CHECKS.append({"check": name, "ok": None, "detail": detail})
    print("  [INFO] %s  %s" % (name, detail), flush=True)


def sample_codes(n: int, warehouse: str) -> Tuple[List[str], str]:
    import duckdb

    con = duckdb.connect(warehouse, read_only=True)
    try:
        day = str(con.execute("select max(trade_date) from daily_bars").fetchone()[0])
        codes = [r[0] for r in con.execute(
            "select distinct code from daily_bars where trade_date = ? order by code", [day]).fetchall()]
    finally:
        con.close()
    step = max(1, len(codes) // n)
    return codes[::step][:n], day


def warehouse_frame(code: str, days: int, warehouse: str):
    """仓库兜底帧（列名与 pricing.normalize_daily_frame 对齐）。"""
    import duckdb
    import pandas as pd

    con = duckdb.connect(warehouse, read_only=True)
    try:
        rows = con.execute(
            "select trade_date, open, high, low, close, volume from daily_bars "
            "where code = ? order by trade_date desc limit ?", [code, days]).fetchall()
    finally:
        con.close()
    if not rows:
        return pd.DataFrame(columns=["date", "open", "high", "low", "close", "volume"])
    return pd.DataFrame(
        [{"date": str(r[0]), "open": float(r[1]), "high": float(r[2]),
          "low": float(r[3]), "close": float(r[4]), "volume": float(r[5] or 0)} for r in reversed(rows)]
    )


def load_frame(code: str, warehouse: str) -> Tuple[Any, str]:
    """优先走模拟盘自己的取数口（pricing.fetch_daily_frame = 生产路径），失败/为空退回仓库。"""
    try:
        from src.sim_trading.pricing import fetch_daily_frame

        frame = fetch_daily_frame(code, days=FRAME_DAYS)
        if frame is not None and not frame.empty:
            return frame, "sim.pricing"
    except Exception as exc:  # noqa: BLE001
        print("    (取数口异常 %s: %s)" % (code, exc), flush=True)
    return warehouse_frame(code, FRAME_DAYS, warehouse), "warehouse-fallback"


def part_a(codes: List[str], warehouse: str) -> Tuple[Dict[str, Dict[str, Any]], Dict[str, Any]]:
    """A 段：预测链路 + 生产接缝。返回 (preds, frames)。"""
    print("\n== A 预测链路（引擎侧 KLinePredictor） ==", flush=True)
    from src.core.kline_predictor import KLinePredictor
    from src.sim_trading.auto_trader import SimAutoTrader

    trader = SimAutoTrader()
    preds: Dict[str, Dict[str, Any]] = {}
    frames: Dict[str, Any] = {}
    for code in codes:
        frame, source = load_frame(code, warehouse)
        if frame is None or frame.empty or len(frame) < 60:
            record("A1 %s 帧可用" % code, False,
                   "行数 %s（来源 %s，需 >= 60）" % (0 if frame is None else len(frame), source))
            continue
        frames[code] = frame
        res = KLinePredictor(rr_threshold=1.5).project_paths(
            frame.reset_index(drop=True), pred_len=1, stock_code=code)
        base, opt, pess = res.get("base"), res.get("optimistic"), res.get("pessimistic")
        if not record("A1 %s 三路径齐备" % code,
                      all(x is not None and not x.empty for x in (base, opt, pess)),
                      "来源 %s 帧 %d 行" % (source, len(frame))):
            continue
        lo_p, hi_p, mid = float(pess["low"].iloc[0]), float(opt["high"].iloc[0]), float(base["close"].iloc[0])
        record("A1 %s 路径物理约束" % code, lo_p > 0 and hi_p >= lo_p and lo_p <= mid <= hi_p,
               "悲观低 %.3f <= 基准收 %.3f <= 乐观高 %.3f" % (lo_p, mid, hi_p))
        signal = res.get("signal")
        if not record("A1 %s signal 字段齐全" % code, isinstance(signal, dict) and bool(signal),
                      "键 %s" % (list(signal.keys())[:6] if isinstance(signal, dict) else signal,)):
            continue

        seam = trader._next_day_prediction(code, frame)
        same = bool(seam) and abs(seam["low"] - round(lo_p, 3)) < 1e-6 and abs(seam["high"] - round(hi_p, 3)) < 1e-6
        record("A2 %s 接缝预测与引擎一致" % code, same,
               "sim=(%s, %s) 引擎=(%.3f, %.3f)" % (
                   None if not seam else seam["low"], None if not seam else seam["high"], lo_p, hi_p))
        if seam:
            last_close = float(frame["close"].iloc[-1])
            preds[code] = {**seam, "last_close": last_close,
                           "swing_pct": (seam["high"] / seam["low"] - 1) * 100 if seam["low"] > 0 else None}
    return preds, frames


def part_b(preds: Dict[str, Dict[str, Any]], frames: Dict[str, Any]) -> None:
    """B 段：预测进入模拟盘决策（这条缝是本脚本的核心）。

    口径（2026-10-08 起，务必按这个写断言，否则会误报）：
    1. 预测加扣分按「现价在预测次日区间内的相对位置 pos」划档，四档互斥：
       pos<=PRED_POS_NEAR_LOW → +10；<=PRED_POS_NEAR_LOW_WEAK → +6；
       >=PRED_POS_NEAR_HIGH_WEAK → -5；>=PRED_POS_NEAR_HIGH → -12（同时进拦截）；
       其余 0。阈值**从 entry_timing 直接 import**，调档后本脚本自动跟随，不再手抄。
       修正前是「现价<=低×1.08」与「现价>=高×0.90」两个独立 if，在 高/低<=1.2
       （次日预测振幅通常 2%~6%，几乎总能满足）时同一现价会同时命中、互相抵消。
    2. `evaluate_entry_timing` 起分前会剥掉 pred_low/pred_high 再调
       `rank_candidate_timing`，随后自己计一次 → 预测净权重 1×，与选股分相等
       （修正前是 2×）。
    """
    print("\n== B 预测进入模拟盘决策 ==", flush=True)
    from src.sim_trading.entry_timing import (
        PRED_POS_NEAR_HIGH,
        PRED_POS_NEAR_HIGH_WEAK,
        PRED_POS_NEAR_LOW,
        PRED_POS_NEAR_LOW_WEAK,
        evaluate_entry_timing,
        prediction_band_adjustment,
        rank_candidate_timing,
    )
    print("  档位阈值：pos<=%.2f→+10；<=%.2f→+6；>=%.2f→-5；>=%.2f→-12（硬拦截）" % (
        PRED_POS_NEAR_LOW, PRED_POS_NEAR_LOW_WEAK, PRED_POS_NEAR_HIGH_WEAK, PRED_POS_NEAR_HIGH), flush=True)

    if not preds:
        record("B0 有可用预测样本", False, "A 段没有产出预测")
        return

    for code, pred in preds.items():
        low, high, close = pred["low"], pred["high"], pred["last_close"]
        row_base = {"close": close, "next_day_probability_pct": 62.0, "risk_reward_ratio": 1.6}
        row_pred = {**row_base, "pred_low": low, "pred_high": high}

        pos = min(max((close - low) / (high - low), 0.0), 1.0) if high > low else (0.0 if close <= low else 1.0)
        if pos <= PRED_POS_NEAR_LOW:
            expect, band = 10.0, "贴近预测低位"
        elif pos <= PRED_POS_NEAR_LOW_WEAK:
            expect, band = 6.0, "靠近预测低位"
        elif pos >= PRED_POS_NEAR_HIGH:
            expect, band = -12.0, "已接近预测高位（拦截）"
        elif pos >= PRED_POS_NEAR_HIGH_WEAK:
            expect, band = -5.0, "距预测高位较近"
        else:
            expect, band = 0.0, "区间中段（不加不减）"

        rank_base = rank_candidate_timing(row_base)["entry_score"]
        rank_pred = rank_candidate_timing(row_pred)["entry_score"]
        rank_delta = round(rank_pred - rank_base, 1)
        record("B1 %s 预测按档位进入选股分" % code, abs(rank_delta - expect) < 0.05,
               "Δ=%+.1f（期望 %+.1f）pos=%.2f 档=%s；现价 %.2f 预测[%.2f, %.2f]" % (
                   rank_delta, expect, pos, band, close, low, high))

        frame = frames.get(code)
        e_base = evaluate_entry_timing(frame=frame, candidate=row_base)
        e_pred = evaluate_entry_timing(frame=frame, candidate=row_pred)
        entry_delta = round(e_pred["entry_score"] - e_base["entry_score"], 1)
        record("B2 %s 预测在开仓评分里只计一次" % code, abs(entry_delta - expect) < 0.05,
               "entry Δ=%+.1f（= rank Δ %+.1f）；entry_score %s→%s  blocked=%s" % (
                   entry_delta, expect, e_base["entry_score"], e_pred["entry_score"],
                   bool(e_pred.get("blockers"))))

        # 档位互斥是本次修正的核心性质：直接调纯函数验证。
        # 命中档位数按 max(理由, 拦截) 计 —— -12 档把同一条说明同时写进理由与拦截。
        delta, reasons, blockers = prediction_band_adjustment(close, low, high)
        old_overlap = high <= low * 1.2  # 旧口径下两档必然重叠的条件
        record("B3 %s 预测档位互斥" % code,
               delta == expect and max(len(reasons), len(blockers)) <= 1,
               "pos=%.2f 档=%s 命中=%s；旧口径重叠=%s（高/低=%.3f）" % (
                   pos, band, (reasons + blockers) or "无", "是" if old_overlap else "否",
                   high / low if low else 0.0))
        print("    %s 悲观低 %.3f / 乐观高 %.3f / 基准收 %s / 前收 %.3f" % (
            code, low, high, pred.get("base_close"), close), flush=True)


def part_c(warehouse: str) -> None:
    """C 段：模拟盘账户一致性（真实账户，只读）。"""
    print("\n== C 模拟盘账户一致性（真实账户，只读） ==", flush=True)
    from src.sim_trading.accounts import SimAccountService, compute_equity, to_float
    from src.sim_trading.database import get_sim_database
    from src.sim_trading.models import SimAccount, SimPosition

    db = get_sim_database()
    with db.session() as session:
        accounts = session.query(SimAccount).order_by(SimAccount.id).all()
        rows = [(a.id, a.user_id, a.name, to_float(a.cash_frozen)) for a in accounts]

    if not record("C0 存在模拟账户", bool(rows), "账户数 %d" % len(rows)):
        return

    service = SimAccountService()
    for aid, uid, name, frozen in rows:
        try:
            inv = service.verify_invariant(account_id=aid, user_id=uid)
            record("C1 账户 %s 台账对账" % aid, bool(inv.get("consistent")),
                   "台账合计 %.2f / 可用 %.2f（%s）" % (
                       inv.get("ledger_sum", 0.0), inv.get("cash_available", 0.0), name))
        except Exception as exc:  # noqa: BLE001
            record("C1 账户 %s 台账对账" % aid, False, "%s: %s" % (type(exc).__name__, exc))

        with db.session() as session:
            account = session.query(SimAccount).filter(SimAccount.id == aid).one()
            positions = session.query(SimPosition).filter(SimPosition.account_id == aid).all()
            equity = compute_equity(session, account)
            pos_rows = [{
                "symbol": p.symbol, "quantity": to_float(p.quantity),
                "available": to_float(p.available_quantity),
                "frozen": to_float(p.frozen_quantity),
                "avg_cost": to_float(p.avg_cost), "last_price": to_float(p.last_price),
            } for p in positions]

        record("C2 账户 %s 数量/现金非负" % aid,
               frozen >= 0 and all(p["quantity"] >= 0 and p["available"] >= 0 and p["frozen"] >= 0
                                   for p in pos_rows),
               "冻结现金 %.2f 持仓 %d 只" % (frozen, len(pos_rows)))

        # 权益自洽：equity == 现金合计 + 持仓市值；市值再用「数量×最新价」独立复算一遍
        market_value = sum(p["quantity"] * p["last_price"] for p in pos_rows)
        equity_calc = equity["cash_total"] + market_value
        consistent = (abs(equity["equity"] - equity_calc) <= EQUITY_TOL
                      and abs(equity["market_value"] - market_value) <= EQUITY_TOL)
        record("C2 账户 %s 权益自洽" % aid, consistent,
               "equity %.2f = 现金 %.2f + 市值 %.2f（独立复算 %.2f）；浮盈 %.2f 总收益 %s%%" % (
                   equity["equity"], equity["cash_total"], equity["market_value"], market_value,
                   equity["unrealized_pnl"], equity["total_return_pct"]))

        for p in pos_rows[:5]:
            info("C3 账户 %s 持仓 %s" % (aid, p["symbol"]),
                 "数量 %.0f 可用 %.0f 成本 %.3f 最新价 %.3f" % (
                     p["quantity"], p["available"], p["avg_cost"], p["last_price"]))


def part_kronos(code: str) -> None:
    """D 段（可选）：UI 侧「下一交易日预测 OHLC」。"""
    print("\n== D Kronos 次日预测（UI 侧，抽样 %s） ==" % code, flush=True)
    try:
        from src.services.kronos.service import forecast_service

        t0 = time.time()
        res = forecast_service.forecast_klines(stock_code=code, lookback=120, pred_len=3, sample_count=3)
        summary = (res or {}).get("summary") or {}
        need = ("next_day_open", "next_day_high", "next_day_low", "next_day_close")
        if not record("D1 %s Kronos 次日 OHLC 齐备" % code,
                      all(isinstance(summary.get(k), (int, float)) for k in need),
                      "开 %s 高 %s 低 %s 收 %s（%.1fs）" % tuple(
                          [summary.get(k) for k in need] + [time.time() - t0])):
            return
        record("D1 %s OHLC 物理约束" % code,
               summary["next_day_low"] <= min(summary["next_day_open"], summary["next_day_close"])
               and summary["next_day_high"] >= max(summary["next_day_open"], summary["next_day_close"]),
               "区间风险 %s  振幅比值 %s" % (summary.get("next_day_range_risk"),
                                             summary.get("next_day_amplitude_ratio")))
    except Exception as exc:  # noqa: BLE001
        record("D1 %s Kronos 预测" % code, False, "%s: %s" % (type(exc).__name__, exc))


def main() -> int:
    ap = argparse.ArgumentParser(description="下一交易日预测 × 模拟盘 合并冒烟（只读）")
    ap.add_argument("--n", type=int, default=5)
    ap.add_argument("--codes", default="")
    ap.add_argument("--warehouse", default=os.environ.get("MARKET_QUANT_WAREHOUSE_PATH", DEFAULT_WAREHOUSE))
    ap.add_argument("--no-kronos", action="store_true")
    ap.add_argument("--out", default="/tmp/smoke_next_day_sim.json")
    args = ap.parse_args()

    if args.codes.strip():
        codes = [c.strip() for c in args.codes.split(",") if c.strip()]
        market_date = "n/a(manual)"
    else:
        codes, market_date = sample_codes(args.n, args.warehouse)
    loadavg = open("/proc/loadavg").read().strip() if os.path.exists("/proc/loadavg") else "n/a"
    print("样本 %d 只（数据日 %s）：%s" % (len(codes), market_date, codes), flush=True)
    print("loadavg: %s" % loadavg, flush=True)

    t0 = time.time()
    preds, frames = part_a(codes, args.warehouse)
    part_b(preds, frames)
    part_c(args.warehouse)
    if not args.no_kronos and codes:
        part_kronos(codes[0])

    hard = [c for c in CHECKS if c["ok"] is not None]
    failed = [c for c in hard if not c["ok"]]
    print("\n" + "=" * 78, flush=True)
    print("合并冒烟：判定项 %d，通过 %d，失败 %d，耗时 %.1fs（loadavg %s）" % (
        len(hard), len(hard) - len(failed), len(failed), time.time() - t0, loadavg), flush=True)
    for c in failed:
        print("  FAIL %s  %s" % (c["check"], c["detail"]), flush=True)
    if not failed:
        print("  结论：下一交易日预测 → 模拟盘决策链路可用；账户对账与权益自洽。", flush=True)
    print("=" * 78, flush=True)

    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump({
            "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "market_date": market_date,
            "loadavg": loadavg,
            "codes": codes,
            "preds": preds,
            "checks": CHECKS,
            "failed": [c["check"] for c in failed],
        }, fh, ensure_ascii=False, indent=2, default=str)
    print("落盘 %s" % args.out, flush=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
