# -*- coding: utf-8 -*-
"""开盘后预测偏差校验的真实盘口联调脚本。

为什么要单独联调（不是重复单测）
    单测证明「给定输入算得对」，但这条链路真正会出问题的地方都在运行时：
    固定预测台账当天到底有没有这只票、实时行情字段是否齐全且自洽、
    二次推演的剩余序列是否真的覆盖到 15:00、告警落库后交易模块能否读到。
    这些只有拿真实行情跑一遍才能确认。

检查项（每只标的）
    1. 能取到当日固定预测（``forecast_for_day``，目标日默认今天）；
    2. 实时行情可获取，字段齐全，``high >= low``、``low <= price <= high``；
    3. 行情交易日与目标日一致（不一致只记 warn：多半是周末/停牌快照）；
    4. ``evaluate_deviation`` 的契约自洽：触发 ⇔ 有原因且级别不是 normal；
    5. 二次推演（触发标的默认执行，``--secondary-all`` 强制全部执行）：
       四价自洽、受涨跌停边界钳制、剩余检查点时间递增且以 15:00 收口。

``--run-guard`` 额外做一次端到端：走 ``run_guard(force=True)``，
默认写入临时 SQLite（不污染正式库），再回读 ``recent_alerts`` / ``status`` /
``active_alert_for``，确认「落库 → 面板接口 → 交易模块」三段都能对上。

用法::

    # 只读联调：自动取当日有预测的前 5 只，打印偏差对照
    python scripts/e2e_prediction_deviation_guard.py

    # 指定标的，并强制为所有标的生成二次推演
    python scripts/e2e_prediction_deviation_guard.py --codes 600519,000001 --secondary-all

    # 端到端：跑一轮 run_guard（临时库、不推送），并校验回读结果
    python scripts/e2e_prediction_deviation_guard.py --run-guard --codes 600519

    # 机器可读 + 落盘
    python scripts/e2e_prediction_deviation_guard.py --json --report .claude/reviews/pdg-e2e.json

退出码：0 = 无异常；1 = 有 warn；2 = 有 error（供 cron / 人工判断）。
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

CN_TZ = timezone(timedelta(hours=8))
#: 单次实时行情取数超过该秒数记 warn（冷启动会略高）
FETCH_WARN_SECONDS = 5.0
#: 默认自动圈定标的数量，避免联调时一次打太多数据源
DEFAULT_LIMIT = 5
#: 二次推演剩余序列必须收口的检查点
FINAL_CHECKPOINT = "15:00"


def _now() -> datetime:
    return datetime.now(CN_TZ)


def _num(value: Any) -> Optional[float]:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if out != out or out <= 0:  # NaN / 非正数
        return None
    return out


def _quote_dict(quote: Any) -> Dict[str, Any]:
    if quote is None:
        return {}
    if hasattr(quote, "to_dict"):
        data = quote.to_dict()
    elif hasattr(quote, "model_dump"):
        data = quote.model_dump()
    elif isinstance(quote, dict):
        data = quote
    else:
        return {}
    return data if isinstance(data, dict) else {}


def _add_issue(record: Dict[str, Any], level: str, check: str, text: str) -> None:
    record["issues"].append({"level": level, "check": check, "text": text})


def _fetch_live(code: str, record: Dict[str, Any]) -> Dict[str, Any]:
    """走应用内统一行情入口，拿到与生产同口径的 live 字典（含 open/prev_close/trade_date）。"""
    from src.services.kline_service import fetch_realtime_quote

    started = time.time()
    try:
        live = _quote_dict(fetch_realtime_quote(code, force=True))
    except Exception as exc:  # noqa: BLE001 - 联调脚本要如实记录失败
        _add_issue(record, "error", "quote_fetch", "实时行情获取失败: %s" % exc)
        return {}
    elapsed = time.time() - started
    record["fetch_seconds"] = round(elapsed, 3)
    if elapsed > FETCH_WARN_SECONDS:
        _add_issue(record, "warn", "fetch_latency",
                   "实时行情取数耗时 %.2fs（阈值 %.1fs）" % (elapsed, FETCH_WARN_SECONDS))
    return live


def check_quote(live: Dict[str, Any], target_date: str, record: Dict[str, Any]) -> None:
    """行情字段完整性 / 自洽性 / 交易日一致性。"""
    open_ = _num(live.get("open"))
    high = _num(live.get("high"))
    low = _num(live.get("low"))
    price = _num(live.get("price")) or _num(live.get("close"))
    prev_close = _num(live.get("prev_close"))

    missing = [name for name, value in (
        ("open", open_), ("high", high), ("low", low), ("price", price),
        ("prev_close", prev_close),
    ) if value is None]
    if missing:
        _add_issue(record, "error", "quote_fields", "行情缺字段: %s" % ", ".join(missing))
        return
    if high < low:
        _add_issue(record, "error", "quote_consistency", "最高 %.3f < 最低 %.3f" % (high, low))
    if not (low * 0.999 <= price <= high * 1.001):
        _add_issue(record, "error", "quote_consistency",
                   "现价 %.3f 不在 [%.3f, %.3f] 区间" % (price, low, high))

    trade_date = str(live.get("trade_date") or "")[:10]
    if not trade_date:
        _add_issue(record, "warn", "quote_trade_date", "行情未返回 trade_date")
    elif trade_date != target_date:
        _add_issue(record, "warn", "quote_trade_date",
                   "行情交易日 %s 与目标日 %s 不一致（非当日快照，偏差结论仅验证字段）"
                   % (trade_date, target_date))


def check_evaluation(
    evaluation: Dict[str, Any], record: Dict[str, Any],
) -> None:
    """evaluate_deviation 契约自洽：触发 ⇔ 有原因且级别非 normal。"""
    severity = evaluation.get("severity")
    reasons = evaluation.get("reasons") or []
    triggered = bool(evaluation.get("triggered"))
    if triggered and not reasons:
        _add_issue(record, "error", "evaluation_contract", "已触发但未返回触发原因")
    if triggered and severity == "normal":
        _add_issue(record, "error", "evaluation_contract", "已触发但级别仍为 normal")
    if not triggered and reasons:
        _add_issue(record, "error", "evaluation_contract", "未触发却返回了触发原因")
    if severity not in ("normal", "warn", "critical"):
        _add_issue(record, "error", "evaluation_contract", "非法级别: %s" % severity)


def check_secondary(
    secondary: Dict[str, Any],
    *,
    code: str,
    prev_close: Optional[float],
    expect_series: bool,
    record: Dict[str, Any],
) -> None:
    """二次推演四价自洽、涨跌停钳制、剩余检查点覆盖到 15:00。"""
    from src.core.price_limit import limit_prices

    if not secondary:
        if expect_series:
            _add_issue(record, "error", "secondary_missing", "应生成二次推演但结果为空")
        return

    open_ = _num(secondary.get("open"))
    high = _num(secondary.get("high"))
    low = _num(secondary.get("low"))
    close = _num(secondary.get("close"))
    if None in (open_, high, low, close):
        _add_issue(record, "error", "secondary_fields",
                   "二次推演四价不全: open=%s high=%s low=%s close=%s"
                   % (open_, high, low, close))
        return
    if high < max(open_, close) or high < low:
        _add_issue(record, "error", "secondary_consistency", "二次高点未包住开/收或低于低点")
    if low > min(open_, close):
        _add_issue(record, "error", "secondary_consistency", "二次低点未包住开/收")

    limit_up, limit_down = limit_prices(code, prev_close)
    if limit_up is not None and high > float(limit_up) + 1e-6:
        _add_issue(record, "error", "secondary_limit", "高点 %.3f 超过涨停价 %.3f" % (high, limit_up))
    if limit_down is not None and low < float(limit_down) - 1e-6:
        _add_issue(record, "error", "secondary_limit",
                   "低点 %.3f 低于跌停价 %.3f" % (low, limit_down))

    progress = float(secondary.get("progress") or 0.0)
    remaining = secondary.get("remaining") or []
    if not remaining:
        if progress >= 0.999:
            record["notes"].append("已收盘（进度 %.2f），剩余检查点为空" % progress)
        elif expect_series:
            _add_issue(record, "error", "secondary_series", "进度 %.2f 但剩余检查点为空" % progress)
        return

    last_minute = -1
    for point in remaining:
        label = str(point.get("time") or "")
        try:
            hour, minute = (int(part) for part in label.split(":"))
        except (ValueError, TypeError):
            _add_issue(record, "error", "secondary_series", "检查点时间非法: %s" % label)
            continue
        total = hour * 60 + minute
        if total <= last_minute:
            _add_issue(record, "error", "secondary_series", "检查点时间未递增: %s" % label)
        if total > 15 * 60:
            _add_issue(record, "error", "secondary_series", "检查点越过 15:00: %s" % label)
        last_minute = total

        p_open = _num(point.get("open"))
        p_high = _num(point.get("high"))
        p_low = _num(point.get("low"))
        p_close = _num(point.get("close"))
        if None in (p_open, p_high, p_low, p_close):
            _add_issue(record, "error", "secondary_series", "%s 四价不全" % label)
            continue
        if p_high < max(p_open, p_close) or p_low > min(p_open, p_close):
            _add_issue(record, "error", "secondary_series", "%s 四价不自洽" % label)
        if limit_up is not None and p_high > float(limit_up) + 1e-6:
            _add_issue(record, "error", "secondary_series", "%s 高点越过涨停价" % label)
        if limit_down is not None and p_low < float(limit_down) - 1e-6:
            _add_issue(record, "error", "secondary_series", "%s 低点越过跌停价" % label)

    if str(remaining[-1].get("time") or "") != FINAL_CHECKPOINT:
        _add_issue(record, "error", "secondary_series",
                   "剩余检查点未收口到 %s，实际止于 %s"
                   % (FINAL_CHECKPOINT, remaining[-1].get("time")))


def _minute_df(fetcher: Any, code: str, record: Dict[str, Any]) -> Any:
    try:
        result = fetcher.get_minute_data(code, days=1, interval="1m")
        return result[0] if isinstance(result, tuple) else result
    except Exception as exc:  # noqa: BLE001 - 分钟K缺失不阻断推演
        _add_issue(record, "warn", "minute_kline", "分钟K拉取失败: %s" % exc)
        return None


def _capital_flow(fetcher: Any, code: str, record: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    try:
        return fetcher.get_capital_flow_context(code, budget_seconds=8)
    except Exception as exc:  # noqa: BLE001 - 资金流缺失不阻断推演
        _add_issue(record, "warn", "capital_flow", "资金流不可用: %s" % exc)
        return None


def inspect_code(
    fetcher: Any,
    code: str,
    target_date: str,
    *,
    force_secondary: bool,
) -> Dict[str, Any]:
    """只读联调一只标的：预测 → 真实行情 → 偏差判定 → （按需）二次推演。"""
    from src.services.kronos.next_day_ledger import forecast_for_day
    from src.services.prediction_deviation_guard import (
        build_secondary_forecast,
        evaluate_deviation,
    )

    record: Dict[str, Any] = {
        "code": code,
        "target_date": target_date,
        "issues": [],
        "notes": [],
        "prediction": None,
        "live": None,
        "evaluation": None,
        "secondary": None,
    }

    prediction = forecast_for_day(code, target_date)
    if not prediction:
        _add_issue(record, "error", "prediction_missing",
                   "台账中没有 %s 的 %s 固定预测（无法联调）" % (code, target_date))
        return record
    record["prediction"] = prediction

    live = _fetch_live(code, record)
    if not live:
        _add_issue(record, "error", "quote_missing", "实时行情不可用")
        return record
    record["live"] = live
    check_quote(live, target_date, record)
    if any(i["level"] == "error" for i in record["issues"]):
        return record

    evaluation = evaluate_deviation(prediction, live)
    record["evaluation"] = evaluation
    check_evaluation(evaluation, record)

    need_secondary = force_secondary or bool(evaluation.get("triggered"))
    if need_secondary:
        minute_df = _minute_df(fetcher, code, record)
        capital_flow = _capital_flow(fetcher, code, record)
        secondary = build_secondary_forecast(
            stock_code=code,
            prediction=prediction,
            live=live,
            now=_now(),
            minute_df=minute_df,
            capital_flow=capital_flow,
        )
        record["secondary"] = secondary
        prev_close = _num(live.get("prev_close")) or _num(prediction.get("prev_close"))
        expect_series = bool(evaluation.get("triggered")) or force_secondary
        check_secondary(
            secondary,
            code=code,
            prev_close=prev_close,
            expect_series=expect_series,
            record=record,
        )
    return record


def run_guard_e2e(
    codes: List[str],
    *,
    notify: bool,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """端到端跑一轮 run_guard（默认临时库），并回读面板/交易模块所读的同一份数据。"""
    from src.services.prediction_deviation_guard import (
        active_alert_for,
        recent_alerts,
        run_if_due,
        run_guard,
        status,
    )

    started = time.time()
    result = run_guard(codes, notify=notify, force=True)
    issues: List[Dict[str, Any]] = []
    trace: List[Dict[str, Any]] = []

    today = str(result.get("trade_date") or "")
    if not today:
        issues.append({"level": "error", "check": "run_guard",
                       "text": "run_guard 未返回 trade_date"})
        return result, issues, trace

    stored = recent_alerts(trade_date=today, limit=200)
    alert_codes = {str(item.get("stock_code") or "").upper() for item in result.get("items") or []}
    stored_codes = {str(item.get("stock_code") or "").upper() for item in stored}
    if alert_codes and not alert_codes <= stored_codes:
        issues.append({"level": "error", "check": "alert_persist",
                       "text": "告警未全部落库，缺失: %s" % sorted(alert_codes - stored_codes)})

    state = status()
    if str(state.get("last_run_date") or "") != today:
        issues.append({"level": "error", "check": "guard_meta",
                       "text": "guard_meta.last_run_date 未更新为 %s（实际 %s）"
                       % (today, state.get("last_run_date"))})
    if int(state.get("today_alerts") or 0) < int(result.get("alerts") or 0):
        issues.append({"level": "error", "check": "status_counts",
                       "text": "status 今日告警数 %s 少于本轮 %s"
                       % (state.get("today_alerts"), result.get("alerts"))})

    for item in result.get("items") or []:
        code = str(item.get("stock_code") or "")
        in_memory = active_alert_for(code)
        if not in_memory:
            # 进程内缓存未命中时会回查 DB；两边都没有才算断链
            issues.append({"level": "error", "check": "trade_module_link",
                           "text": "%s 告警未进入交易模块读取缓存" % code})
            continue
        trace.append({
            "code": code,
            "severity": in_memory.get("severity"),
            "reasons": len(in_memory.get("reasons") or []),
            "primary_blocked": in_memory.get("severity") == "critical",
        })

    # 生产入口是 run_if_due（固定 09:55 任务与 60s 轮询共用），这里用它验证当日幂等，
    # 而不是只测 run_guard 的 force 分支。窗口外/非交易日返回对应原因同样属正常。
    again = run_if_due(notify=False)
    acceptable = {
        "already_ran_today", "outside_trigger_window",
        "not_trading_day", "already_running",
    }
    if again.get("skipped_reason") not in acceptable:
        issues.append({"level": "error", "check": "run_idempotency",
                       "text": "当日重复执行未命中 already_ran_today，实际 %s"
                       % again.get("skipped_reason")})

    result["e2e_duration_ms"] = int((time.time() - started) * 1000)
    return result, issues, trace


def _fmt(value: Optional[float], digits: int = 3) -> str:
    return "--" if value is None else ("%.*f" % (digits, value))


def _fmt_pct(value: Optional[float]) -> str:
    return "--" if value is None else "%+.2f%%" % value


def _print_record(record: Dict[str, Any]) -> None:
    code = record["code"]
    prediction = record.get("prediction") or {}
    live = record.get("live") or {}
    evaluation = record.get("evaluation") or {}
    secondary = record.get("secondary") or {}
    name = prediction.get("stock_name") or ""
    print("[%s %s]" % (code, name) if name else "[%s]" % code)
    if prediction:
        print("  固定预测 开/高/低/收  %s / %s / %s / %s" % (
            _fmt(_num(prediction.get("open"))), _fmt(_num(prediction.get("high"))),
            _fmt(_num(prediction.get("low"))), _fmt(_num(prediction.get("close")))))
    if live:
        print("  实际盘口 开/高/低/现  %s / %s / %s / %s  (trade_date=%s)" % (
            _fmt(_num(live.get("open"))), _fmt(_num(live.get("high"))),
            _fmt(_num(live.get("low"))),
            _fmt(_num(live.get("price")) or _num(live.get("close"))),
            str(live.get("trade_date") or "")[:10] or "--"))
    if evaluation:
        deviations = evaluation.get("deviations") or {}
        print("  偏差 开 %s / 高 %s / 低 %s / 收 %s  级别 %s%s" % (
            _fmt_pct(deviations.get("open")), _fmt_pct(deviations.get("high")),
            _fmt_pct(deviations.get("low")), _fmt_pct(deviations.get("close")),
            evaluation.get("severity"),
            "（未触发）" if not evaluation.get("triggered") else "（已触发）"))
        for reason in evaluation.get("reasons") or []:
            print("    · %s" % reason)
    if secondary:
        remaining = secondary.get("remaining") or []
        print("  二次推演 收盘 %s / 区间 %s~%s / 进度 %.0f%% / 检查点 %d 个（至 %s）" % (
            _fmt(_num(secondary.get("close"))),
            _fmt(_num(secondary.get("low"))), _fmt(_num(secondary.get("high"))),
            float(secondary.get("progress") or 0.0) * 100.0,
            len(remaining),
            remaining[-1].get("time") if remaining else "--"))
        for point in remaining:
            print("    %s  O %s  H %s  L %s  C %s" % (
                point.get("time"), _fmt(_num(point.get("open"))),
                _fmt(_num(point.get("high"))), _fmt(_num(point.get("low"))),
                _fmt(_num(point.get("close")))))
    for note in record.get("notes") or []:
        print("  提示: %s" % note)
    errors = [i for i in record["issues"] if i["level"] == "error"]
    warns = [i for i in record["issues"] if i["level"] == "warn"]
    print("  断言: error %d / warn %d" % (len(errors), len(warns)))
    for issue in record["issues"]:
        print("    - [%s][%s] %s" % (issue["level"], issue["check"], issue["text"]))
    print()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="预测偏差校验真实盘口联调（只读对照 + 可选端到端）")
    parser.add_argument("--codes", default="", help="逗号分隔标的；缺省取当日有预测的前 N 只")
    parser.add_argument("--limit", type=int, default=DEFAULT_LIMIT, help="自动圈定标的数量")
    parser.add_argument("--date", default="", help="目标交易日 YYYY-MM-DD（默认今天）")
    parser.add_argument("--secondary-all", action="store_true",
                        help="对未触发标的也强制生成二次推演（会多拉分钟K/资金流）")
    parser.add_argument("--run-guard", action="store_true",
                        help="端到端执行 run_guard(force=True)，默认写临时库")
    parser.add_argument("--notify", action="store_true", help="端到端时允许真实推送（默认关闭）")
    parser.add_argument("--use-production-db", action="store_true",
                        help="端到端写入 PREDICTION_DEVIATION_GUARD_DB（默认临时库，用完即删）")
    parser.add_argument("--json", action="store_true", help="输出 JSON 摘要")
    parser.add_argument("--report", default="", help="把完整结果写入指定 JSON 文件")
    args = parser.parse_args()

    from src.services.kronos.next_day_ledger import codes_for_day
    from src.services.prediction_deviation_guard import (
        in_trigger_window,
        is_enabled,
        trigger_time_label,
    )

    now = _now()
    target_date = args.date or now.date().isoformat()
    codes = [c.strip().upper() for c in args.codes.split(",") if c.strip()]
    if not codes:
        codes = codes_for_day(target_date, limit=max(1, args.limit))
    if not codes:
        print("目标日 %s 没有可用固定预测标的：先跑收盘后的次日预测，或显式传 --codes。" % target_date)
        return 2

    warnings: List[str] = []
    if not is_enabled():
        warnings.append("PREDICTION_DEVIATION_GUARD_ENABLED=false（校验已停用，仅验证本地逻辑）")
    if not in_trigger_window(now):
        warnings.append("当前 %s 不在 %s-14:50 校验窗口，结果为盘口快照，不能替代 %s 结论"
                        % (now.strftime("%H:%M"), trigger_time_label(), trigger_time_label()))
    print("联调时间 %s | 目标日 %s | 标的 %d 只 | 数据源=实时行情"
          % (now.strftime("%Y-%m-%d %H:%M:%S"), target_date, len(codes)))
    for line in warnings:
        print("提示: %s" % line)
    print()

    try:
        from data_provider.base import DataFetcherManager

        fetcher = DataFetcherManager()
    except Exception as exc:  # noqa: BLE001
        print("数据源初始化失败: %s" % exc)
        return 2

    records = [
        inspect_code(fetcher, code, target_date, force_secondary=args.secondary_all)
        for code in codes
    ]

    e2e: Dict[str, Any] = {}
    e2e_trace: List[Dict[str, Any]] = []
    if args.run_guard:
        temp_dir = ""
        restore_db = os.environ.get("PREDICTION_DEVIATION_GUARD_DB")
        if not args.use_production_db:
            temp_dir = tempfile.mkdtemp(prefix="pdg-e2e-")
            os.environ["PREDICTION_DEVIATION_GUARD_DB"] = str(Path(temp_dir) / "guard.db")
        try:
            print("== 端到端 run_guard%s ==" % (
                "" if args.use_production_db else "（临时库：%s）" % os.environ["PREDICTION_DEVIATION_GUARD_DB"]))
            if args.use_production_db:
                print("注意: 写正式库会把 guard_meta.last_run_date 置为今日，"
                      "09:55 定时校验将按 already_ran_today 跳过；请勿在盘中首次校验前执行。")
            result, e2e_issues, e2e_trace = run_guard_e2e(codes, notify=args.notify)
            e2e = {"result": result, "issues": e2e_issues, "trace": e2e_trace}
            print("校验 %s 只 / 告警 %s（critical %s / warn %s）/ 跳过 %s / 耗时 %sms / 推送 %s" % (
                result.get("codes_checked"), result.get("alerts"), result.get("critical"),
                result.get("warn"), result.get("skipped"), result.get("duration_ms"),
                result.get("notified")))
            for item in e2e_trace:
                print("  交易模块读取 %s → %s（%d 条原因）%s" % (
                    item["code"], item["severity"], item["reasons"],
                    "，当日禁止新开仓" if item["primary_blocked"] else ""))
            print("  端到端断言: error %d" % len(e2e_issues))
            for issue in e2e_issues:
                print("    - [%s][%s] %s" % (issue["level"], issue["check"], issue["text"]))
            print()
        finally:
            if restore_db is None:
                os.environ.pop("PREDICTION_DEVIATION_GUARD_DB", None)
            else:
                os.environ["PREDICTION_DEVIATION_GUARD_DB"] = restore_db
            if temp_dir:
                shutil.rmtree(temp_dir, ignore_errors=True)

    for record in records:
        _print_record(record)

    all_issues = [i for r in records for i in r["issues"]]
    all_issues += (e2e.get("issues") or [])
    errors = [i for i in all_issues if i["level"] == "error"]
    warns = [i for i in all_issues if i["level"] == "warn"]
    print("汇总: %d 只标的，error %d 条，warn %d 条" % (len(records), len(errors), len(warns)))
    if errors:
        print("首个错误: %s" % errors[0]["text"])

    if args.json:
        summary = {
            "checked_at": now.isoformat(timespec="seconds"),
            "target_date": target_date,
            "codes": codes,
            "records": [
                {
                    "code": r["code"],
                    "severity": (r.get("evaluation") or {}).get("severity"),
                    "triggered": (r.get("evaluation") or {}).get("triggered"),
                    "deviations": (r.get("evaluation") or {}).get("deviations"),
                    "secondary_progress": (r.get("secondary") or {}).get("progress"),
                    "secondary_points": len((r.get("secondary") or {}).get("remaining") or []),
                    "issues": r["issues"],
                }
                for r in records
            ],
            "e2e": e2e,
            "errors": errors,
            "warnings": warns,
        }
        print(json.dumps(summary, ensure_ascii=False, indent=2))

    if args.report:
        path = Path(args.report)
        if not path.is_absolute():
            path = REPO / path
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "checked_at": now.isoformat(timespec="seconds"),
            "target_date": target_date,
            "records": records,
            "e2e": e2e,
            "errors": errors,
            "warnings": warns,
        }
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print("报告已写入：%s" % path)

    if errors:
        return 2
    if warns:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
