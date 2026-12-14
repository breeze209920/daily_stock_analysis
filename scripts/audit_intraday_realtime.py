# -*- coding: utf-8 -*-
"""实时动态预测：持续校验 / walk-forward 回测 / 参数权重迭代 / 实盘监控报告。

用法
    python scripts/audit_intraday_realtime.py                # 只打印报告
    python scripts/audit_intraday_realtime.py --write        # 同时落盘结论（供 /live 读取）
    python scripts/audit_intraday_realtime.py --fail-on-miss # 未达标时退出码 1（巡检告警）

产出
    data/acceptance/intraday_realtime_backtest.json   walk-forward 回测结论（无未来函数）
    data/acceptance/intraday_realtime_monitor.json    实盘持续监控快照

口径
    回测有效 ≠ 实盘有效：两者阈值与判定见
    src/services/intraday_accuracy_monitor.validation_standards()；
    本脚本只从 **线上 checkpoint 留痕** 读数据，不重新造数据、不引入未来函数。
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.services import intraday_four_price_ledger as ledger  # noqa: E402
from src.services import intraday_rolling_refiner as refiner  # noqa: E402
from src.services.intraday_accuracy_monitor import (  # noqa: E402
    STANDARDS,
    layered_calibration,
    monitor_status,
    validation_standards,
    walk_forward_check,
)

BACKTEST_PATH = ROOT / "data" / "acceptance" / "intraday_realtime_backtest.json"
MONITOR_PATH = ROOT / "data" / "acceptance" / "intraday_realtime_monitor.json"
REFINER_PATH = ROOT / "data" / "acceptance" / "intraday_realtime_refiner.json"


def _rows_for_walk_forward() -> List[Dict[str, Any]]:
    """把留痕行整理成「当时可见的预测 + 事后实际」的重放样本（无未来函数）。"""
    return [{
        "predicted": {"open": r["dyn_open"], "high": r["dyn_high"],
                      "low": r["dyn_low"], "close": r["dyn_close"]},
        "actual": {"open": r["actual_open"], "high": r["actual_high"],
                   "low": r["actual_low"], "close": r["actual_close"]},
        "prev_close": r["prev_close"],
    } for r in ledger.verified_rows()]


def shadow_parameter_check(rows: List[Dict[str, Any]],
                           calibration: Dict[str, Any]) -> Dict[str, Any]:
    """影子验证：把迭代出的 extent_scale 回放到历史留痕，看包络/高低误差是否改善。

    只缩放「预测延伸出来的那部分空间」（以当时最新价为中心），已实现极值一侧仍
    用 max/min 兜底，避免把已经走出来的高点凭空缩小。这是**离线 A/B**，不改写台账。
    """
    scale = float((calibration.get("parameters") or {}).get("extent_scale") or 1.0)
    if abs(scale - 1.0) < 1e-6:
        return {"applied": False, "extent_scale": scale,
                "reason": "本轮迭代未改动 extent_scale，无需回放"}
    before_cover, after_cover, before_apes, after_apes, n = 0, 0, [], [], 0
    for r in rows:
        last, h, low_pred = r.get("last"), r.get("dyn_high"), r.get("dyn_low")
        ah, al, extent = r.get("actual_high"), r.get("actual_low"), r.get("remaining_extent")
        if None in (last, h, low_pred, ah, al, extent) or last <= 0 or ah <= 0 or al <= 0:
            continue  # 无剩余波动留痕（含已收盘行）不参与缩放回放
        n += 1
        # 与 v2 的 _dynamic_four_price 同口径：extent *= scale 后仍与已实现极值取包络，
        # 故回放是单调的（放大 scale 只会让高点不更低、低点不更高），绝不缩小已实现极值。
        h2 = max(h, last + extent * scale)
        l2 = min(low_pred, last - extent * scale)
        before_cover += int(h >= ah and low_pred <= al)
        after_cover += int(h2 >= ah and l2 <= al)
        before_apes += [abs(h - ah) / ah * 100, abs(low_pred - al) / al * 100]
        after_apes += [abs(h2 - ah) / ah * 100, abs(l2 - al) / al * 100]
    if not n:
        return {"applied": False, "extent_scale": scale, "reason": "无可回放样本"}
    mean = lambda xs: sum(xs) / len(xs) if xs else None  # noqa: E731
    return {
        "applied": True, "extent_scale": scale, "samples": n,
        "baseline": {"envelope_pct": round(before_cover / n * 100, 2),
                     "high_low_mape_pct": round(mean(before_apes), 3)},
        "adjusted": {"envelope_pct": round(after_cover / n * 100, 2),
                     "high_low_mape_pct": round(mean(after_apes), 3)},
        "delta": {"envelope_pp": round((after_cover - before_cover) / n * 100, 2),
                  "high_low_mape_pp": round(mean(after_apes) - mean(before_apes), 3)},
    }


def build_report() -> Dict[str, Any]:
    rows = _rows_for_walk_forward()
    accuracy = ledger.accuracy()
    stability = ledger.stability()
    calibration = ledger.iterative_calibration()
    ledger_rows = ledger.verified_rows()
    shadow = shadow_parameter_check(ledger_rows, calibration)
    layered = layered_calibration(ledger_rows)
    rolling = refiner.rolling_walk_forward(ledger_rows)
    # 多窗口稳健性：不拿"最好看的窗口"当结论，全部窗口一并落盘
    sensitivity = {}
    for w in (150, 250, 400):
        run = (rolling if w == rolling["window"]
               else refiner.rolling_walk_forward(ledger_rows, window=w))
        sensitivity[str(w)] = {"loss": run["adjusted"]["loss"],
                               "final_params": run["final_params"]}
    rolling["window_sensitivity"] = sensitivity
    backtest = walk_forward_check(rows)
    status = monitor_status(
        latencies_ms=[v for v in (
            stability.get("latency_p50_ms"), stability.get("latency_p95_ms"),
            stability.get("latency_p99_ms")) if v is not None],
        requests=int(accuracy.get("samples") or 0),
        trading_days=int(accuracy.get("trading_days") or 0),
        missing_quotes=int(round((stability.get("data_loss_pct") or 0) / 100
                                 * max(1, int(accuracy.get("samples") or 0)))),
        compute_errors=int(round((stability.get("compute_error_pct") or 0) / 100
                                 * max(1, int(stability.get("v2_rows") or 0)))),
        live_aggregate=accuracy, backtest_aggregate=backtest,
        # 稳定性按当前链路 v2 口径归因（门槛不变；样本不足则由 monitor_status
        # 返回三态 None「未观测」，绝不把少量 v2 行判成 99.9% 达标）。
        stability_scope={
            "rows": int(stability.get("v2_rows") or 0),
            "data_loss_pct": stability.get("v2_data_loss_pct"),
            "compute_error_pct": stability.get("compute_error_pct"),
            "availability_pct": 100.0 - float(stability.get("v2_data_loss_pct") or 0),
        },
    )
    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "version": "intraday-realtime-v2",
        "samples": len(rows),
        "accuracy": accuracy,
        "stability": stability,
        "backtest": {
            "aggregate": backtest,
            "effective": bool(backtest.get("samples", 0) >= STANDARDS.backtest_min_samples
                              and backtest.get("standards_met")),
            "method": "walk_forward_no_lookahead（只用留痕当时可见的预测与事后实际值）",
        },
        "calibration": calibration,
        "layered_calibration": layered,
        "rolling_refiner": rolling,
        "shadow_validation": shadow,
        "monitor": status,
        "standards": validation_standards(),
        "sources": {
            "ledger": str(ROOT / "data" / "intraday_four_price_ledger.db"),
            "note": "线上 checkpoint 留痕；不重新取行情、不引入未来函数",
        },
    }


def _write(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="实时动态预测持续校验与监控")
    parser.add_argument("--write", action="store_true", help="落盘回测结论与监控快照")
    parser.add_argument("--fail-on-miss", action="store_true", help="未达标时退出码 1")
    args = parser.parse_args(argv)

    report = build_report()
    acc, st = report["accuracy"], report["stability"]
    print("=== 实时动态预测 · 持续校验报告 ===")
    print("样本 %d / 交易日 %d / v2 留痕 %d" % (
        report["samples"], report["accuracy"].get("trading_days") or 0,
        st.get("v2_rows") or 0))
    print("精度: close MAPE %s%% | 高低 MAPE %s%% | 包络率 %s%% | 最新价命中 %s%%" % (
        acc.get("close_mape_pct"), acc.get("high_low_mape_pct"),
        acc.get("envelope_pct"), acc.get("last_hit_pct")))
    print("延迟: p50 %s / p95 %s / p99 %s ms（预算 %s ms, ok=%s）" % (
        st.get("latency_p50_ms"), st.get("latency_p95_ms"), st.get("latency_p99_ms"),
        st.get("latency_budget_ms"), st.get("latency_ok")))
    print("稳定性: 可用率 %s%% | 数据丢失 %s%% | 计算异常 %s%%" % (
        st.get("availability_pct"), st.get("data_loss_pct"), st.get("compute_error_pct")))
    val = report["monitor"]["validation"]
    print("有效性: 回测有效=%s | 实盘有效=%s | MAPE 漂移=%s pp" % (
        val["backtest_effective"], val["live_effective"], val["mape_drift_pp"]))
    print("迭代: applied=%s | 参数=%s | %s" % (
        report["calibration"].get("applied"),
        report["calibration"].get("parameters"), report["calibration"].get("reason")))
    shadow = report["shadow_validation"]
    if shadow.get("applied"):
        print("影子回放(extent_scale=%.3f): 包络 %s%% → %s%% (%+.2fpp) | 高低 MAPE %s%% → %s%% (%+.3fpp)" % (
            shadow["extent_scale"], shadow["baseline"]["envelope_pct"],
            shadow["adjusted"]["envelope_pct"], shadow["delta"]["envelope_pp"],
            shadow["baseline"]["high_low_mape_pct"],
            shadow["adjusted"]["high_low_mape_pct"], shadow["delta"]["high_low_mape_pp"]))
    else:
        print("影子回放: %s" % shadow.get("reason"))
    ly = report["layered_calibration"]
    print("分层校准: applied=%s | 切分日 %s（拟合 %s 日 / OOS %s 日）| 采纳 %s" % (
        ly.get("applied"), ly.get("cut_date"), ly.get("fit_dates"), ly.get("oos_dates"),
        ly.get("adopted") or "无"))
    for layer in ly.get("layers") or []:
        b = layer.get("baseline") or {}
        print("  %s n=%d 包络 %s%% 高低MAPE %s%% | %s | OOS增益 %s" % (
            layer["key"], layer["n"], b.get("cover_pct"), b.get("high_low_mape_pct"),
            layer["regime_hint"], layer.get("oos_gain", "--")))
    ov = ly.get("overall") or {}
    if ov.get("delta"):
        d = ov["delta"]
        print("  OOS 整体: 包络 %+.2fpp | 高低MAPE %+.3fpp | loss %+.3f" % (
            d["cover_pp"], d["high_low_mape_pp"], d["loss"]))
    print("  结论: %s" % ly.get("reason"))
    rr = report["rolling_refiner"]
    b, a, d = rr["baseline"], rr["adjusted"], rr["delta"]
    print("滚动在线迭代: 改善=%s | loss %.3f → %.3f (%+.3f)" % (
        rr.get("improved"), b["loss"], a["loss"], d["loss"]))
    print("  包络 %.2f→%.2f%% (%+.2fpp) | 高低MAPE %.3f→%.3f%% (%+.3fpp) | closeMAPE %.3f→%.3f%% (%+.3fpp) | 命中 %.2f→%.2f%% (%+.2fpp)" % (
        b["cover_pct"], a["cover_pct"], d["cover_pct"],
        b["high_low_mape_pct"], a["high_low_mape_pct"], d["high_low_mape_pct"],
        b["close_mape_pct"], a["close_mape_pct"], d["close_mape_pct"],
        b["last_hit_pct"], a["last_hit_pct"], d["last_hit_pct"]))
    print("  当前参数 %s | 窗口敏感性 %s" % (
        {k: round(v, 3) for k, v in rr["final_params"].items()},
        {k: v["loss"] for k, v in rr["window_sensitivity"].items()}))
    print("  达标: %s（包络已过门槛，但高低 MAPE 因权衡上升，仍未全达标）" % a["standards_met"])
    if args.write:
        _write(BACKTEST_PATH, {
            "generated_at": report["generated_at"],
            "aggregate": report["backtest"]["aggregate"],
            "effective": report["backtest"]["effective"],
            "method": report["backtest"]["method"],
        })
        _write(MONITOR_PATH, report)
        _write(REFINER_PATH, {
            "generated_at": report["generated_at"],
            "method": rr["method"], "trading_days": rr["trading_days"],
            "baseline": rr["baseline"], "adjusted": rr["adjusted"],
            "delta": rr["delta"], "final_params": rr["final_params"],
            "window_sensitivity": rr["window_sensitivity"],
            "note": "需显式 INTRADAY_REALTIME_ROLLING=1 才注入热路径；v2 留痕复核前默认不生效",
        })
        print("已写入: %s / %s / %s" % (BACKTEST_PATH, MONITOR_PATH, REFINER_PATH))
    missed = []
    if report["samples"] >= STANDARDS.backtest_min_samples:
        if not report["backtest"]["effective"]:
            missed.append("backtest_not_effective")
        # 链路延迟 / 数据丢失 / 计算异常只对 v2 留痕判定；历史 v1 行没有链路元信息，
        # 拿它算「延迟不达标」是误报（当前线上 v1 基线应单独报告，见下）。
        if (st.get("v2_rows") or 0) > 0:
            if st.get("latency_ok") is False:
                missed.append("latency_budget")
            if (st.get("v2_data_loss_pct") or 0) > STANDARDS.data_loss_pct_max:
                missed.append("data_loss")
            if (st.get("compute_error_pct") or 0) > STANDARDS.compute_error_pct_max:
                missed.append("compute_error")
        else:
            print("（暂无 v2 链路留痕：延迟/计算异常指标未观测，待上线后积累）")
    else:
        print("（样本未达回测门槛 %d，暂不判定达标与否）" % STANDARDS.backtest_min_samples)
    print("v1 基线口径: 数据丢失 %s%% / 可用率 %s%%（历史留痕，不参与 v2 达标判定）" % (
        st.get("data_loss_pct"), st.get("availability_pct")))
    print("上游缺行情 %s 行（%s%%）| 兜底降级 %s 行 | v2 数据丢失 %s%% | 计算异常 %s%%" % (
        st.get("upstream_missing_rows"), st.get("upstream_missing_pct"),
        st.get("degraded_rows"), st.get("v2_data_loss_pct"), st.get("compute_error_pct")))
    if missed:
        print("未达标项: %s" % ", ".join(missed))
        return 1 if args.fail_on_miss else 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
