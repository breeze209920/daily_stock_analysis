# -*- coding: utf-8 -*-
"""实时动态板块的**接线适配层**：把既有 /live 接口的数据喂给全链路 pipeline。

职责边界（刻意做薄）
    · 只组装输入（行情 / 日线 / 不可量化上下文 / 校验结论）并调用 pipeline；
    · 任何失败都返回 ``None``，由 /live 保持原有输出（绝不因增强层拖垮行情接口）；
    · 日线与校验结论带 TTL 缓存，日内 8 秒热路径不产生重复 IO；
    · 不修改行情、不落业务库、不触发模型推理。

环境变量
    ``INTRADAY_REALTIME_V2``            开关（默认 1；设 0 完全退回旧口径）
    ``INTRADAY_REALTIME_DAILY_TTL``     日线缓存秒数（默认 300）
    ``INTRADAY_MARKET_CONTEXT_JSON``   可选：注入大盘/行业上下文 JSON，供运维接线
    ``INTRADAY_REALTIME_BACKTEST_JSON`` walk-forward 回测结论文件（默认 data/acceptance/intraday_realtime_backtest.json）
"""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from src.services.intraday_realtime_pipeline import (
    RealtimePipelineConfig,
    run_realtime_pipeline,
)

logger = logging.getLogger(__name__)

_DAILY_TTL = 300.0
_daily_lock = threading.Lock()
_daily_cache: Dict[str, tuple] = {}       # code -> (mono_ts, bars, source)
_daily_loading: set = set()
_MAX_DAILY = 256
# 日线装载可能触达本地 sqlite / 上游（首次实测约 1s）。**绝不放在 8 秒级热路径**：
# 缓存未命中时提交后台线程预热，本帧先用日内衍生特征照常出结果（stale-while-revalidate）。
_DAILY_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="intraday-daily")
_summary_lock = threading.Lock()
_summary_cache: Dict[str, Any] = {"ts": 0.0, "value": None}


def is_enabled() -> bool:
    raw = os.getenv("INTRADAY_REALTIME_V2")
    if raw is None or str(raw).strip() == "":
        return True
    return str(raw).strip().lower() not in ("0", "false", "no", "off")


def _project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _load_daily(key: str) -> None:
    """后台装载日线并写缓存；失败只记调试日志，不重试风暴。"""
    try:
        from src.services.capital_accumulation.data import load_daily_bars

        bars, _source = load_daily_bars(
            key, limit=60, include_realtime=False, min_bars=40)
        with _daily_lock:
            if len(_daily_cache) >= _MAX_DAILY:
                _daily_cache.pop(next(iter(_daily_cache)), None)
            _daily_cache[key] = (time.monotonic(), bars or [], "local")
    except Exception as exc:  # noqa: BLE001 - 日线不可用只丢五类日线因子
        logger.debug("[intraday-rt] 日线装载失败 %s: %s", key, exc)
    finally:
        with _daily_lock:
            _daily_loading.discard(key)


def daily_bars_for(code: str) -> List[Dict[str, Any]]:
    """日线序列（**只读缓存 + 后台预热**），热路径恒定 O(1)，不产生 IO。

    首次 / TTL 过期时本帧返回空（或旧值），并异步提交装载任务；下一帧命中缓存后
    五类日线因子自动加入。这样「预测延迟 <1s」不受日线装载耗时影响。
    """
    key = str(code or "").strip().upper()
    if not key:
        return []
    ttl = float(os.getenv("INTRADAY_REALTIME_DAILY_TTL", "300") or 300)
    now = time.monotonic()
    with _daily_lock:
        hit = _daily_cache.get(key)
        fresh = bool(hit and now - hit[0] < ttl)
        cached = hit[1] if hit else []
        need_load = (not fresh) and key not in _daily_loading
        if need_load:
            _daily_loading.add(key)
    if need_load:
        _DAILY_POOL.submit(_load_daily, key)
    return cached


def warm_up(codes: List[str]) -> None:
    """可选：服务启动 / 盯盘列表就绪时预热日线缓存，让首帧就带五类日线因子。"""
    for code in codes or []:
        daily_bars_for(code)


def _amount_yi(quote: Mapping[str, Any]) -> Optional[float]:
    amount = quote.get("amount")
    try:
        value = float(amount)
    except (TypeError, ValueError):
        return None
    if value <= 0:
        return None
    # 行情源 amount 通常为「元」；异常量级（>1e12）按「万元」口径兜底不猜，直接置空
    return round(value / 1e8, 4) if value < 1e12 else None


def build_context(
    quote: Mapping[str, Any], item: Optional[Mapping[str, Any]] = None,
) -> Dict[str, Any]:
    """组装不可量化因子上下文（基本面 / 消息面 / 流动性 / 大盘 / 行业）。

    只使用**调用方已有**的数据：行情快照字段、评分快照条目、可选运维注入的
    大盘 JSON。缺的维度显式留空（``market_adaptation`` 会标记 ``*_missing``），
    不为了"填满"去发新请求——那会毁掉 <1s 延迟目标。
    """
    injected: Dict[str, Any] = {}
    raw = os.getenv("INTRADAY_MARKET_CONTEXT_JSON")
    if raw:
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, dict):
                injected = parsed
        except (ValueError, TypeError):
            pass
    snap = dict(item or {})
    market = dict(injected.get("market") or {})
    industry = dict(injected.get("industry") or {})
    # 评分快照里若已带市场/行业读数，优先用同源数据
    for key in ("market_context", "market"):
        src = snap.get(key)
        if isinstance(src, dict):
            for field in ("index_change_pct", "up_ratio_pct", "regime", "label", "sentiment_score"):
                if src.get(field) is not None and market.get(field) is None:
                    market[field] = src.get(field)
    for key in ("industry_context", "industry"):
        src = snap.get(key)
        if isinstance(src, dict):
            for field in ("change_pct", "relative_strength_pct", "level1_name"):
                if src.get(field) is not None and industry.get(field) is None:
                    industry[field] = src.get(field)
    # 行情自带的大盘联动字段（若数据源提供）
    if quote.get("index_change_pct") is not None and market.get("index_change_pct") is None:
        market["index_change_pct"] = quote.get("index_change_pct")

    liquidity: Dict[str, Any] = {}
    amount_yi = _amount_yi(quote)
    if amount_yi is not None:
        liquidity["amount_yi"] = amount_yi
    for field in ("turnover_rate", "bid_ask_spread_pct"):
        if quote.get(field) is not None:
            liquidity[field] = quote.get(field)
    if snap.get("turnover_rate") is not None and liquidity.get("turnover_rate") is None:
        liquidity["turnover_rate"] = snap.get("turnover_rate")

    fundamental: Dict[str, Any] = {}
    for field in ("pe_ttm", "market_cap_yi"):
        if snap.get(field) is not None:
            fundamental[field] = snap.get(field)
    if snap.get("st_risk") or snap.get("delisting_risk"):
        fundamental["st_risk"] = True

    news: Dict[str, Any] = {}
    injected_news = injected.get("news") if isinstance(injected.get("news"), dict) else {}
    for field in ("has_announcement", "has_earnings", "sentiment", "headline_count"):
        if (injected_news or {}).get(field) is not None:
            news[field] = injected_news[field]
    if snap.get("has_announcement"):
        news["has_announcement"] = True
    return {
        "market": market, "industry": industry, "fundamental": fundamental,
        "news": news, "liquidity": liquidity,
    }


def _ledger_monitoring() -> Dict[str, Any]:
    """从盘中留痕台账汇总实盘精度与稳定性输入（60s 缓存，避免高频读库）。"""
    now = time.monotonic()
    with _summary_lock:
        cached = _summary_cache
        if cached["value"] is not None and now - cached["ts"] < 60.0:
            return cached["value"]
    result: Dict[str, Any] = {"latencies_ms": [], "requests": 0, "trading_days": 0,
                             "live_aggregate": None}
    try:
        from src.services import intraday_four_price_ledger as ledger

        acc = ledger.accuracy()       # 逐价位偏差 + 完整门槛判定（唯一口径）
        st = ledger.stability()       # 延迟分位 / 数据丢失 / 计算异常
        result["live_aggregate"] = acc if acc.get("samples") else None
        result["requests"] = int(acc.get("samples") or 0)
        result["trading_days"] = int(acc.get("trading_days") or 0)
        # 延迟分布用台账分位点近似（真实逐帧延迟在 pipeline.latency_ms 中，二者交叉核对）
        result["latencies_ms"] = [v for v in (
            st.get("latency_p50_ms"), st.get("latency_p95_ms"), st.get("latency_p99_ms")
        ) if v is not None]
        result["latency_source"] = "ledger_stability_quantiles"
        n = result["requests"]
        if n:
            result["missing_quotes"] = int(round((st.get("data_loss_pct") or 0) / 100 * n))
            result["compute_errors"] = int(round((st.get("compute_error_pct") or 0) / 100 * n))
    except Exception as exc:  # noqa: BLE001
        logger.debug("[intraday-rt] 台账汇总不可用: %s", exc)
    with _summary_lock:
        _summary_cache["ts"] = now
        _summary_cache["value"] = result
    return result


def _backtest_aggregate() -> Optional[Dict[str, Any]]:
    """读取 walk-forward 离线校验结论（由 scripts/audit_intraday_realtime.py 产出）。"""
    override = os.getenv("INTRADAY_REALTIME_BACKTEST_JSON")
    path = Path(override) if override else (
        _project_root() / "data" / "acceptance" / "intraday_realtime_backtest.json")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        return None
    agg = data.get("aggregate") if isinstance(data, dict) else None
    return agg if isinstance(agg, dict) else None


def build_realtime_result(
    *, stock_code: str, quote: Mapping[str, Any],
    prediction: Optional[Mapping[str, Any]] = None,
    item: Optional[Mapping[str, Any]] = None,
    progress: Optional[float] = None,
    quote_age_ms: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    """给 /live 的每只标的跑一次全链路；失败返回 None（旧口径照常展示）。"""
    if not is_enabled():
        return None
    try:
        from src.services.next_day_live_monitor import quote_stale_seconds, session_progress

        q = dict(quote or {})
        # 统一字段别名（行情模型 dump 后是 price / open / high / low ...）
        if q.get("last") is None:
            q["last"] = q.get("price")
        # 进度 / 新鲜度与 build_live_monitor 同源（唯一真源，不另写一套）
        q["progress"] = progress if progress is not None else session_progress()
        stale = quote_stale_seconds(q.get("updated_at"))
        q["quote_age_ms"] = (quote_age_ms if quote_age_ms is not None
                             else (stale * 1000.0 if stale is not None else None))
        mon = _ledger_monitoring()
        rolling = None
        if os.getenv("INTRADAY_REALTIME_ROLLING") == "1":
            from src.services.intraday_rolling_refiner import current_params

            rolling = current_params()
        cfg = RealtimePipelineConfig(
            factor_weights={},  # 校准层迭代后可从配置注入（当前保守用默认权重）
            rolling_params=rolling,
            # 仅当滚动注入真正生效时放宽收盘漂移上限，使热路径与离线回放同口径；
            # 默认 ±0.8% 不变，未开启时行为与迭代前完全一致。
            max_close_drift_pct=(float(os.getenv("INTRADAY_REALTIME_MAX_DRIFT", "2.0"))
                                 if rolling else 0.8),
        )
        return run_realtime_pipeline(
            quote=q, prediction=prediction or None,
            daily_bars=daily_bars_for(stock_code),
            context=build_context(q, item),
            config=cfg, stock_code=stock_code,
            monitoring=mon,
            backtest_aggregate=_backtest_aggregate(),
            live_aggregate=mon.get("live_aggregate"),
        )
    except Exception as exc:  # noqa: BLE001 - 增强层绝不拖垮行情接口
        logger.warning("[intraday-rt] 链路降级 %s: %s", stock_code, exc)
        return None
