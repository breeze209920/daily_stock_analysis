# -*- coding: utf-8 -*-
"""日内实时预测**全链路**编排：数据源 → 特征 → 预测 → 打分 → 回测校验 → 风控 → 信号/预警。

链路（每阶段都记 ``latency_ms`` 与状态，用于 <1s 延迟验收与排障）
    1. ingest      数据源接入：字段校验、OHLC 自洽、新鲜度、去重、异常值过滤
    2. features    特征实时计算：五大类日线因子缓存 + 日内衍生特征增量更新（O(1)）
    3. predict     规则模型 / ML 预测：规则给出有界 adjustment；ML 为**可插拔钩子**，
                  只有 OOS 达标且权重 ≤ cap 时参与漂移融合，默认关闭
    4. score       信号打分：技术 / 量能 / 日内路径 / 证据链加权成 [-1,1]
    5. validation  回测校验：注入无未来函数 walk-forward 结论，标注回测/实盘有效
    6. risk        风控过滤：置信度、消息面、流动性、涨跌停、延迟预算、ML 门禁
    7. emit        交易信号 / 预警输出（「关注」级，不产生下单指令）

设计纪律
    · 纯编排层：不取数、不落库、不触发模型推理；行情与日线由调用方传入；
    · 任何单阶段异常都降级为 ``status=degraded`` 并继续，绝不抛到行情接口；
    · 引擎按代码复用（``engine_for``），日内热路径零全序列重算；
    · 输出 ``adjustment`` 供 ``next_day_live_monitor._dynamic_four_price`` 消费，
      不传 pipeline 结果时原预测口径完全不变（向后兼容）。
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from src.services.intraday_accuracy_monitor import (
    STANDARDS,
    ValidationStandards,
    monitor_status,
    validation_standards,
)
from src.services.intraday_realtime_factors import (
    IntradayFactorEngine,
    build_forecast_context,
    build_technical_context,
    compute_intraday_factors,
)
from src.utils.numbers import finite_float as _num

MLScoreFn = Callable[[Mapping[str, Any], Mapping[str, Any]], Optional[float]]


@dataclass
class RealtimePipelineConfig:
    latency_budget_ms: float = 1000.0
    max_quote_age_ms: float = 120000.0      # 与 next_day_live_monitor 的滞后口径一致
    outlier_pct: float = 8.0
    factor_weights: Dict[str, float] = field(default_factory=dict)
    # 滚动 walk-forward 在线迭代产出的参数；默认 None（需显式开关注入，见 adapter）
    rolling_params: Optional[Dict[str, float]] = None
    # 收盘漂移上限：默认与既有链路一致（±0.8%）；仅开启滚动迭代注入时由适配层放宽，
    # 使热路径与离线 walk-forward 回放口径一致，默认路径行为完全不变。
    max_close_drift_pct: float = 0.8
    # ML 纪律：默认关闭；仅当 OOS AUC 达标且显式提供 score_fn 才以极小权重参与
    ml_weight_cap: float = 0.15
    ml_oos_auc_threshold: float = 0.60
    ml_oos_auc: float = 0.0
    min_confidence: float = 0.35
    signal_threshold: float = 0.35
    max_extent_scale: float = 1.60
    enable_signal_on_news: bool = False
    standards: ValidationStandards = STANDARDS


# 引擎注册表：按标的代码复用增量状态（日内热路径不重建）
_engine_lock = threading.Lock()
_engines: Dict[str, IntradayFactorEngine] = {}
_MAX_ENGINES = 512


def engine_for(code: str) -> IntradayFactorEngine:
    key = str(code or "").strip().upper()
    with _engine_lock:
        engine = _engines.get(key)
        if engine is None:
            engine = IntradayFactorEngine()
            if len(_engines) >= _MAX_ENGINES:
                _engines.pop(next(iter(_engines)), None)
            _engines[key] = engine
        return engine


def reset_engines() -> None:
    with _engine_lock:
        _engines.clear()


def _pos(value: Any) -> Optional[float]:
    out = _num(value)
    return out if (out is not None and out > 0) else None


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def _stage(key: str, label: str, started: float, status: str, detail: str) -> Dict[str, Any]:
    return {"key": key, "label": label, "status": status,
            "latency_ms": round((time.perf_counter() - started) * 1000.0, 3),
            "detail": detail}


# ---------------------------------------------------------------------------
# 各阶段实现
# ---------------------------------------------------------------------------

def _ingest(quote: Mapping[str, Any], config: RealtimePipelineConfig,
            *, now_ms: Optional[float] = None,
            expected_trade_date: Optional[str] = None) -> Tuple[bool, List[Dict[str, str]], str]:
    """数据源接入：校验 / 自洽 / 新鲜度 / 去重键 / 异常过滤。返回 (ok, alerts, dedup_key)。"""
    alerts: List[Dict[str, str]] = []
    # 归属交易日一致性（2026-12-30 盘前事故）：错日快照的 OHLC 自洽检查必然通过，
    # 必须在接入层直接拦截，否则错日数据会驱动特征、因子与信号。
    q_date = str(quote.get("trade_date") or "")[:10]
    exp_date = str(expected_trade_date or "")[:10]
    if q_date and exp_date and q_date != exp_date:
        alerts.append({"level": "warn", "code": "quote_date_mismatch",
                       "text": "行情归属日 %s 与目标交易日 %s 不一致，信号已抑制" % (q_date, exp_date)})
        return False, alerts, ""
    last = _pos(quote.get("last")) or _pos(quote.get("price"))
    if last is None:
        return False, [{"level": "info", "code": "quote_missing", "text": "实时行情无有效最新价，沿用既有口径"}], ""
    high, low = _pos(quote.get("high")), _pos(quote.get("low"))
    ohlc_ok = True
    if high is not None and low is not None and high < low:
        ohlc_ok = False
    if high is not None and last > high * 1.02:
        ohlc_ok = False
    if low is not None and last < low * 0.98:
        ohlc_ok = False
    if not ohlc_ok:
        alerts.append({"level": "warn", "code": "ohlc_inconsistent",
                       "text": "行情 OHLC 自洽性异常，因子按可用字段降级计算"})
    # 新鲜度：updated_at 为真实行情时间（Asia/Shanghai），不再被上游改写成 now；
    # 与 adapter 传入的 quote_age_ms 取较大者，避免「伪新鲜」绕过陈旧检查。
    stale_ms = _num(quote.get("quote_age_ms"))
    if quote.get("updated_at"):
        try:
            from src.services.next_day_live_monitor import quote_stale_seconds

            sec = quote_stale_seconds(quote.get("updated_at"))
            if sec is not None:
                stale_ms = sec * 1000.0 if stale_ms is None else max(stale_ms, sec * 1000.0)
        except Exception:  # noqa: BLE001 - 新鲜度解析失败沿用 quote_age_ms
            pass
    if stale_ms is not None and stale_ms > config.max_quote_age_ms:
        alerts.append({"level": "warn", "code": "quote_stale",
                       "text": "行情时间戳偏旧，预测置信度下调"})
    # 去重键：同一 (交易日, 更新时间, 最新价) 的重复帧不重复驱动信号
    dedup = "%s|%s|%.4f" % (str(quote.get("trade_date") or ""),
                            str(quote.get("updated_at") or ""), last)
    return True, alerts, dedup


def _signal_score(snapshot: Mapping[str, Any], quote: Mapping[str, Any],
                  config: RealtimePipelineConfig) -> Dict[str, Any]:
    """信号打分：技术 / 量能 / 日内路径 / 证据链 / 均值回归，统一到 [-1,1]。"""
    intra = snapshot.get("intraday") or {}
    bias = snapshot.get("bias") or {}
    trend, vol, boll = (intra.get(k) or {} for k in ("trend", "volume", "bollinger"))
    adaptation = snapshot.get("market_adaptation") or {}
    reasons: List[str] = []
    parts: List[Tuple[str, float, float]] = []   # (name, value[-1,1], weight)

    mom = _num(trend.get("momentum_from_open_pct"))
    if mom is not None:
        parts.append(("日内动量", _clamp(mom / 3.0, -1, 1), 0.30))
        if abs(mom) >= 1.0:
            reasons.append("开盘→现价 %s%.2f%%" % ("+" if mom > 0 else "", mom))
    pressure = _num(vol.get("vwap_pressure_pct"))
    if pressure is not None:
        parts.append(("均价压力", _clamp(pressure / 1.5, -1, 1), 0.20))
    ratio = _num(vol.get("projected_ratio_5d"))
    if ratio is not None:
        # 放量只放大既有方向的确定性，本身不产生方向
        direction = sum(v * w for _n, v, w in parts) or 0.0
        parts.append(("量能确认", _clamp((ratio - 1.0), -1, 1) * (1 if direction >= 0 else -1), 0.10))
        if ratio >= 1.5:
            reasons.append("折算全天量比 %.2f（放量）" % ratio)
        elif ratio <= 0.7:
            reasons.append("折算全天量比 %.2f（缩量）" % ratio)
    drift = _num(bias.get("close_drift_pct")) or 0.0
    parts.append(("因子漂移", _clamp(drift / 0.8, -1, 1), 0.25))
    dpos = _num(boll.get("day_range_position"))
    if dpos is not None:
        # 区间极端的反向拉力（避免追在最高/最低点）
        parts.append(("位置回归", _clamp(-(dpos - 0.5) * 2, -1, 1), 0.10))
    if (vol.get("divergence") or "none") != "none":
        parts.append(("量价背离", -0.3, 0.05))
        reasons.append("量价背离，信号打折")
    score = sum(v * w for _n, v, w in parts)
    score = _clamp(score, -1.0, 1.0)
    discount = _num(adaptation.get("confidence_discount")) or 0.0
    delta = _num(bias.get("confidence_delta")) or 0.0
    confidence = _clamp(0.55 + delta - discount - 0.15 * abs(score), 0.05, 0.95)
    if abs(score) < 0.1:
        reasons.append("多维信号分歧，维持观察")
    return {
        "score": round(score, 4), "confidence": round(confidence, 3),
        "components": [{"name": n, "value": round(v, 3), "weight": w,
                        "contribution": round(v * w, 4)} for n, v, w in parts],
        "reasons": reasons[:6],
    }


def _risk_filter(snapshot: Mapping[str, Any], signal: Mapping[str, Any],
                 config: RealtimePipelineConfig, stages: Sequence[Mapping[str, Any]],
                 *, ml_active: bool, ingest_ok: bool = True) -> Dict[str, Any]:
    """风控过滤：任一硬门槛不过即抑制信号（只影响信号/预警，不影响行情展示）。"""
    adaptation = snapshot.get("market_adaptation") or {}
    switches = adaptation.get("risk_switches") or {}
    bias = snapshot.get("bias") or {}
    latency_ms = sum(float(s.get("latency_ms") or 0) for s in stages)
    checks: List[Dict[str, Any]] = []

    def check(key: str, passed: bool, detail: str) -> None:
        checks.append({"key": key, "passed": bool(passed), "detail": detail})

    check("quote_ingest", ingest_ok and all(s.get("status") != "failed" for s in stages),
          "行情接入与字段自洽")
    check("confidence_floor", signal.get("confidence", 0) >= config.min_confidence,
          "信号置信度 ≥ %.2f（当前 %.2f）" % (config.min_confidence, signal.get("confidence", 0)))
    check("latency_budget", latency_ms <= config.latency_budget_ms,
          "链路耗时 %.1fms ≤ %.0fms" % (latency_ms, config.latency_budget_ms))
    check("extent_bounds", (_num(bias.get("extent_scale")) or 1.0) <= config.max_extent_scale,
          "剩余波动缩放有界")
    check("liquidity", not switches.get("suppress_signal"),
          "流动性 / 基本面风险开关未触发")
    check("news_window", config.enable_signal_on_news or "news_event_window" not in (adaptation.get("flags") or []),
          "公告/财报窗口抑制信号（可配置放开，默认关闭）")
    check("ml_gate", (not ml_active) or config.ml_oos_auc >= config.ml_oos_auc_threshold,
          "ML 门禁：OOS AUC 不达标不得参与")
    blocked = [c["key"] for c in checks if not c["passed"]]
    return {"passed": not blocked, "checks": checks, "blocked_by": blocked}


def _emit(signal: Mapping[str, Any], risk: Mapping[str, Any],
          snapshot: Mapping[str, Any], quote: Mapping[str, Any],
          config: RealtimePipelineConfig) -> Tuple[Dict[str, Any], List[Dict[str, str]]]:
    """交易信号 / 预警输出：只给「关注」级信号，不产生下单指令。"""
    score = float(signal.get("score") or 0)
    conf = float(signal.get("confidence") or 0)
    if not risk.get("passed") or abs(score) < config.signal_threshold or conf < config.min_confidence:
        action = "observe"
    elif score > 0:
        action = "watch_long"
    else:
        action = "watch_short"
    label = {"watch_long": "偏多关注", "watch_short": "偏空预警", "observe": "观察"}[action]
    alerts: List[Dict[str, str]] = []
    adaptation = snapshot.get("market_adaptation") or {}
    for flag in (adaptation.get("flags") or []):
        if flag in ("news_event_window", "liquidity_thin", "market_extreme_move",
                    "fundamental_risk_warning", "liquidity_wide_spread"):
            alerts.append({"level": "warn", "code": flag,
                           "text": "不可量化风险：%s（信号已被风控过滤）" % flag})
    if action != "observe":
        alerts.append({"level": "info", "code": "signal_emitted",
                       "text": "%s（打分 %+.2f / 置信 %d%%）" % (label, score, round(conf * 100))})
    out = {
        "action": action, "label": label,
        "score": round(score, 4), "confidence": round(conf, 3),
        "price_ref": _pos(quote.get("last")) or _pos(quote.get("price")),
        "reasons": signal.get("reasons") or [],
        "suppressed": action == "observe",
        "suppressed_by": risk.get("blocked_by") if action == "observe" else [],
        "is_order_instruction": False,
    }
    return out, alerts


# ---------------------------------------------------------------------------
# 主入口
# ---------------------------------------------------------------------------

def run_realtime_pipeline(
    *, quote: Mapping[str, Any], prediction: Optional[Mapping[str, Any]] = None,
    daily_bars: Optional[Sequence[Any]] = None,
    daily_factors: Optional[Mapping[str, Any]] = None,
    context: Optional[Mapping[str, Any]] = None,
    config: Optional[RealtimePipelineConfig] = None,
    stock_code: str = "",
    engine: Optional[IntradayFactorEngine] = None,
    ml_score_fn: Optional[MLScoreFn] = None,
    backtest_aggregate: Optional[Mapping[str, Any]] = None,
    live_aggregate: Optional[Mapping[str, Any]] = None,
    monitoring: Optional[Mapping[str, Any]] = None,
    expected_trade_date: Optional[str] = None,
) -> Dict[str, Any]:
    """执行一次全链路实时处理，返回 adjustment / 信号 / 预警 / 校验 / 分段延迟。

    ``expected_trade_date`` 是实时快照**应归属的当前交易日**（由调用方按交易日历给出），
    不能拿 ``prediction["target_date"]`` 代替：固定预测的目标日通常是**下一交易日**，
    与之不等只代表「不同会话」（见 build_live_monitor 的 different_session），并非错日。
    """
    cfg = config or RealtimePipelineConfig()
    started_all = time.perf_counter()
    stages: List[Dict[str, Any]] = []
    alerts: List[Dict[str, str]] = []
    q = dict(quote or {})

    # 1) 数据源接入 ---------------------------------------------------------
    t = time.perf_counter()
    ok, ingest_alerts, dedup = _ingest(
        q, cfg, expected_trade_date=expected_trade_date)
    alerts.extend(ingest_alerts)
    stages.append(_stage("ingest", "数据源接入", t, "ok" if ok else "failed",
                         "字段校验 / OHLC 自洽 / 新鲜度 / 去重键"))

    # 2) 特征实时计算（增量） -----------------------------------------------
    t = time.perf_counter()
    eng = engine or engine_for(stock_code)
    try:
        if daily_bars is not None:
            eng.set_daily_bars(daily_bars, str(q.get("trade_date") or ""))
        elif daily_factors:
            # 调用方已有缓存的日线因子：直接复用，避免重算
            eng._daily = dict(daily_factors)  # noqa: SLF001 - 同包内约定，避免重算
        eng.set_context(context)
        if cfg.factor_weights:
            eng.set_weights(cfg.factor_weights)
        accepted = eng.update(q)
        progress = _clamp(_num(q.get("progress")) or _num(q.get("session_progress")) or 0.0, 0.0, 1.0)
        snap = eng.snapshot(q, progress=progress)
        feature_status = "ok" if accepted else "degraded"
        feature_detail = "五类日线因子缓存 + 日内衍生特征增量 O(1)（%d 桶 / %d 拒绝）" % (
            snap.get("engine", {}).get("buckets", 0), snap.get("engine", {}).get("rejected_ticks", 0))
    except Exception as exc:  # noqa: BLE001 - 特征层降级不阻断行情
        snap = compute_intraday_factors(q)
        feature_status, feature_detail = "degraded", "特征降级为一次性计算：%s" % str(exc)[:120]
        alerts.append({"level": "warn", "code": "features_degraded", "text": feature_detail})
    stages.append(_stage("features", "特征实时计算", t, feature_status, feature_detail))

    # 3) 规则模型 / ML 预测 --------------------------------------------------
    t = time.perf_counter()
    bias = dict(snap.get("bias") or {})
    rolling_detail = "滚动迭代未启用（INTRADAY_REALTIME_ROLLING=1 开启）"
    if cfg.rolling_params:
        # 可选注入：参数来自按交易日滚动的 walk-forward 在线迭代（无未来函数）。
        # 只叠加可解释的波动缩放与收盘漂移，且沿用既有 clamp 与风控边界。
        try:
            from src.services.intraday_rolling_refiner import to_adjustment

            extra = to_adjustment(cfg.rolling_params, q, prediction)
            bias["extent_scale"] = _clamp(
                (_num(bias.get("extent_scale")) or 1.0) * extra["extent_scale"],
                0.70, cfg.max_extent_scale)
            bias["close_drift_pct"] = _clamp(
                (_num(bias.get("close_drift_pct")) or 0.0) + extra["close_drift_pct"],
                -cfg.max_close_drift_pct, cfg.max_close_drift_pct)
            snap["bias"] = bias   # 让风控 extent_bounds 检查看到注入后的最终值
            rolling_detail = "滚动迭代注入 (scale=%.3f, drift=%+.3f%%)" % (
                extra["extent_scale"], extra["close_drift_pct"])
        except Exception as exc:  # noqa: BLE001 - 注入失败只降级，不影响主链路
            rolling_detail = "滚动迭代注入降级：%s" % str(exc)[:80]
    ml_active = False
    ml_detail = "ML 未启用（规则模型主导）"
    if ml_score_fn is not None and cfg.ml_oos_auc >= cfg.ml_oos_auc_threshold:
        try:
            ml_score = _num(ml_score_fn(snap, q))
            if ml_score is not None:
                weight = min(cfg.ml_weight_cap, 0.15)
                adjusted = (_num(bias.get("close_drift_pct")) or 0.0) + \
                    _clamp(ml_score, -1, 1) * weight * 0.8
                bias["close_drift_pct"] = round(_clamp(adjusted, -0.8, 0.8), 4)
                ml_active = True
                ml_detail = "ML 钩子参与（权重 %.2f，OOS AUC %.2f）" % (weight, cfg.ml_oos_auc)
        except Exception as exc:  # noqa: BLE001
            ml_detail = "ML 钩子异常已降级：%s" % str(exc)[:100]
    adjustment = {
        "extent_scale": _clamp(_num(bias.get("extent_scale")) or 1.0, 0.70, cfg.max_extent_scale),
        "close_drift_pct": _clamp(_num(bias.get("close_drift_pct")) or 0.0,
                                  -cfg.max_close_drift_pct, cfg.max_close_drift_pct),
        "confidence_delta": _num(bias.get("confidence_delta")) or 0.0,
        "support": bias.get("support"), "resistance": bias.get("resistance"),
        "schema_version": snap.get("schema_version"),
        "factor_derived": True,
    }
    if not ok:
        # 接入校验失败（错日 / 缺价 / OHLC 严重不一致）：禁止用问题行情驱动因子修正，
        # 保持中性 adjustment，并由风控 quote_ingest 门禁抑制信号（C-03）。
        adjustment = {**adjustment, "extent_scale": 1.0, "close_drift_pct": 0.0,
                      "confidence_delta": 0.0, "factor_derived": False}
    stages.append(_stage("predict", "规则/ML 预测", t, "ok" if ok else "guarded",
                         "规则给出有界 adjustment（extent_scale=%.3f, drift=%+.3f%%）；%s；%s%s" % (
                             adjustment["extent_scale"], adjustment["close_drift_pct"],
                             ml_detail, rolling_detail,
                             "；接入失败，已退回中性修正" if not ok else "")))

    # 4) 信号打分 -----------------------------------------------------------
    t = time.perf_counter()
    score_obj = _signal_score(snap, q, cfg)
    stages.append(_stage("score", "信号打分", t, "ok",
                         "技术/量能/路径/证据链加权 → %+.3f" % score_obj["score"]))

    # 5) 回测校验 -----------------------------------------------------------
    t = time.perf_counter()
    mon = dict(monitoring or {})
    try:
        status = monitor_status(
            latencies_ms=mon.get("latencies_ms") or [],
            requests=int(mon.get("requests") or 0),
            failures=int(mon.get("failures") or 0),
            missing_quotes=int(mon.get("missing_quotes") or 0),
            compute_errors=int(mon.get("compute_errors") or 0),
            trading_days=int(mon.get("trading_days") or 0),
            live_aggregate=live_aggregate, backtest_aggregate=backtest_aggregate,
            standards=cfg.standards,
        )
    except Exception as exc:  # noqa: BLE001
        status = {"validation": {"backtest_effective": False, "live_effective": False},
                  "error": str(exc)[:120]}
    validation = {
        "mode": "live",
        "backtest_effective": status.get("validation", {}).get("backtest_effective", False),
        "live_effective": status.get("validation", {}).get("live_effective", False),
        "standards": validation_standards(cfg.standards),
        "monitor": status,
        "note": "回测有效 ≠ 实盘有效；两者判定标准见 standards",
    }
    stages.append(_stage("validation", "回测校验", t, "ok",
                         "walk-forward 结论注入（回测有效=%s / 实盘有效=%s）" % (
                             validation["backtest_effective"], validation["live_effective"])))

    # 6) 风控过滤 -----------------------------------------------------------
    t = time.perf_counter()
    risk = _risk_filter(snap, score_obj, cfg, stages, ml_active=ml_active, ingest_ok=ok)
    stages.append(_stage("risk", "风控过滤", t, "ok" if risk["passed"] else "guarded",
                         "通过" if risk["passed"] else "拦截：%s" % ",".join(risk["blocked_by"])))

    # 7) 交易信号 / 预警输出 -------------------------------------------------
    t = time.perf_counter()
    signal, emitted = _emit(score_obj, risk, snap, q, cfg)
    alerts.extend(emitted)
    stages.append(_stage("emit", "信号/预警输出", t, "ok",
                         "%s（%s）" % (signal["label"], signal["action"])))

    total_ms = (time.perf_counter() - started_all) * 1000.0
    return {
        "success": True,
        "ingest_ok": ok,
        "stock_code": str(stock_code or ""),
        "dedup_key": dedup,
        "latency_ms": round(total_ms, 3),
        "budget_ms": cfg.latency_budget_ms,
        "budget_ok": total_ms <= cfg.latency_budget_ms,
        "stages": stages,
        "adjustment": adjustment,
        "factors": {
            "available": snap.get("available"),
            "schema_version": snap.get("schema_version"),
            "intraday": snap.get("intraday") or {},
            "bias": bias,
            "contributions": snap.get("contributions") or [],
            "dimension_hints": snap.get("dimension_hints") or {},
            "market_adaptation": snap.get("market_adaptation") or {},
            "categories": snap.get("categories") or {},
        },
        "technical_context": build_technical_context(snap),
        "forecast_context": build_forecast_context(snap, prediction=prediction),
        "engine": {
            **({} if not isinstance(snap.get("engine"), dict) else snap["engine"]),
            "version": "intraday-realtime-v2",
            "pipeline_latency_ms": round(total_ms, 3),
            "outlier_filter": "jump>%.1f%%" % cfg.outlier_pct,
            "ml_active": ml_active,
            "incremental": True,
        },
        "signal": signal,
        "risk": risk,
        "validation": validation,
        "alerts": alerts,
    }
