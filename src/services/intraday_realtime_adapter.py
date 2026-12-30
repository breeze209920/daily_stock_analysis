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


_REJUDGE_PARAMS_LOCK = threading.Lock()
_REJUDGE_PARAMS_CACHE: Dict[str, Any] = {"path": None, "mtime": None, "value": None}
_RECENT_MAPE_LOCK = threading.Lock()
_RECENT_MAPE_CACHE: Dict[str, tuple] = {}


def rejudge_params() -> Optional[Dict[str, Any]]:
    """读取 9:25 重判的 walk-forward 校准参数（可选；文件缺失返回 None，用冷启动先验）。

    默认路径 ``data/acceptance/ohlc_rejudge_params.json``，可用
    ``OHLC_REJUDGE_PARAMS_JSON`` 覆盖；按 mtime 缓存，改文件即生效、删除即回滚。
    """
    override = os.getenv("OHLC_REJUDGE_PARAMS_JSON")
    path = Path(override) if override else (
        _project_root() / "data" / "acceptance" / "ohlc_rejudge_params.json")
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None
    key = str(path)
    with _REJUDGE_PARAMS_LOCK:
        if _REJUDGE_PARAMS_CACHE["path"] == key and _REJUDGE_PARAMS_CACHE["mtime"] == mtime:
            return _REJUDGE_PARAMS_CACHE["value"]
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
        value = parsed if isinstance(parsed, dict) else None
    except (OSError, ValueError, TypeError):
        value = None
    with _REJUDGE_PARAMS_LOCK:
        _REJUDGE_PARAMS_CACHE.update({"path": key, "mtime": mtime, "value": value})
    return value


def recent_close_mape(code: str, *, ttl: float = 300.0) -> Optional[float]:
    """同标的最近 5 期固定预测收盘 MAPE（只读台账，5 分钟进程内缓存；失败返回 None）。"""
    key = str(code or "").strip().upper()
    if not key:
        return None
    now = time.monotonic()
    with _RECENT_MAPE_LOCK:
        hit = _RECENT_MAPE_CACHE.get(key)
        if hit is not None and now - hit[0] < ttl:
            return hit[1]
    value: Optional[float] = None
    try:
        from src.services.kronos.next_day_ledger import recent_accuracy_by_code

        res = recent_accuracy_by_code([key], periods=5).get(key) or {}
        if int(res.get("verified") or 0) > 0:
            raw = res.get("mape_close_pct")
            value = float(raw) if raw is not None else None
    except Exception as exc:  # noqa: BLE001 - 台账不可用按缺失处理
        logger.debug("[intraday-rt] 最近精度不可用 %s: %s", key, exc)
    with _RECENT_MAPE_LOCK:
        if len(_RECENT_MAPE_CACHE) >= 512:
            _RECENT_MAPE_CACHE.clear()
        _RECENT_MAPE_CACHE[key] = (now, value)
    return value


def _order_book_from_quote(q: Mapping[str, Any]) -> Optional[Dict[str, Any]]:
    bids = q.get("bid_volumes") if q.get("bid_volumes") is not None else q.get("bid_vols")
    asks = q.get("ask_volumes") if q.get("ask_volumes") is not None else q.get("ask_vols")
    if isinstance(bids, (list, tuple)) and isinstance(asks, (list, tuple)) and bids and asks:
        return {"bid_volumes": list(bids), "ask_volumes": list(asks)}
    return None


def _fund_flow_from_sources(
    q: Mapping[str, Any], item: Optional[Mapping[str, Any]],
) -> Optional[Dict[str, Any]]:
    fields = ("main_net_inflow", "main_net_inflow_pct", "net_amount", "net_amount_rate")
    out: Dict[str, Any] = {}
    for src in (item or {}, q):
        if not isinstance(src, Mapping):
            continue
        for field in fields:
            if out.get(field) is None and src.get(field) is not None:
                out[field] = src.get(field)
        nested = src.get("fund_flow")
        if isinstance(nested, Mapping):
            for field in fields:
                if out.get(field) is None and nested.get(field) is not None:
                    out[field] = nested.get(field)
    return out or None


def build_rejudge_inputs(
    *, stock_code: str, quote: Mapping[str, Any],
    item: Optional[Mapping[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """组装 9:25 盘面重判的输入（竞价 / 吸筹 / 盘口 / 资金 / 市场 / 量能 / 精度 / 校准参数）。

    只复用调用方已有的行情与**缓存**日线（``daily_bars_for`` 不产生 IO）；盘中把实时
    行情并入日线副本后重算吸筹并标记 ``provisional``（临时日线），任何子项失败只丢
    该子项；整体失败返回 None，由 ``build_live_monitor`` 保持旧口径。
    """
    if not is_enabled():
        return None
    try:
        from src.services.ohlc_rejudge import (
            accumulation_evidence_from_analysis,
            atr_pct_from_bars,
            auction_evidence_from_service,
            prev_amplitude_pct_from_bars,
        )

        q = dict(quote or {})
        code = str(stock_code or "").strip().upper()
        bars = [dict(b) for b in (daily_bars_for(code) or [])]
        atr = atr_pct_from_bars(bars) if bars else None
        prev_amp = prev_amplitude_pct_from_bars(bars) if bars else None

        # 吸筹：盘中把实时行情并入日线副本重算，并标注「临时日线」
        accumulation: Optional[Dict[str, Any]] = None
        if bars:
            try:
                from src.services.capital_accumulation.engine import detect

                merged = [dict(b) for b in bars]
                provisional = False
                trade_date = str(q.get("trade_date") or "")[:10]
                try:
                    from src.services.stock_market_data_service import (
                        merge_realtime_bar,
                        realtime_bar_from_quote,
                    )

                    rt_bar = realtime_bar_from_quote(q)
                    if rt_bar is not None and merge_realtime_bar(merged, rt_bar, append_missing=True):
                        provisional = bool(trade_date and str(rt_bar.get("date") or "")[:10] == trade_date)
                except Exception as exc:  # noqa: BLE001 - 合并失败退回纯日线
                    logger.debug("[intraday-rt] 实时日线合并失败 %s: %s", code, exc)
                accumulation = accumulation_evidence_from_analysis(
                    detect(merged), provisional=provisional,
                    as_of=trade_date or None, as_of_fresh=True)
            except Exception as exc:  # noqa: BLE001 - 吸筹不可用只丢该证据
                logger.debug("[intraday-rt] 吸筹证据不可用 %s: %s", code, exc)

        auction: Optional[Dict[str, Any]] = None
        try:
            from src.services.call_auction_service import CallAuctionService

            auction = auction_evidence_from_service(
                CallAuctionService().evaluate_auction(code, quote_data=q))
        except Exception as exc:  # noqa: BLE001 - 竞价不可用只丢该证据
            logger.debug("[intraday-rt] 竞价证据不可用 %s: %s", code, exc)

        market: Dict[str, Any] = {}
        try:
            ctx = build_context(q, item)
            mk = ctx.get("market") or {}
            ind = ctx.get("industry") or {}
            if mk.get("index_change_pct") is not None:
                market["index_change_pct"] = mk.get("index_change_pct")
            if ind.get("change_pct") is not None:
                market["change_pct"] = ind.get("change_pct")
        except Exception:  # noqa: BLE001 - 市场上下文不可用按缺失处理
            market = {}

        # 隔夜外盘（盘前层显式特征）：只读缓存评估，不触发重建；失败按缺失处理
        overnight_ctx: Optional[Dict[str, Any]] = None
        try:
            from src.services.overnight_context import (
                apply_overnight_market,
                build_overnight_context,
            )

            overnight_ctx = build_overnight_context(stock_code=code)
            overnight_patch = apply_overnight_market(overnight_ctx)
            if overnight_patch:
                market.update(overnight_patch)
        except Exception as exc:  # noqa: BLE001 - 隔夜特征不可用不影响重判
            logger.debug("[intraday-rt] 隔夜特征不可用 %s: %s", code, exc)
            overnight_ctx = None

        # 量能与路径证据（现价相对均价、量比、换手、涨跌幅）
        quote_profile: Dict[str, Any] = {}
        try:
            from src.services.next_day_live_monitor import _vwap_from_quote, quote_stale_seconds

            def _f(key: str) -> Optional[float]:
                raw = q.get(key)
                try:
                    out = float(raw)
                except (TypeError, ValueError):
                    return None
                return out if out == out else None

            vwap = _vwap_from_quote(_f("volume"), _f("amount"), _f("low"), _f("high"))
            quote_profile = {
                "last": q.get("price") if q.get("price") is not None else q.get("last"),
                "vwap": vwap,
                "volume_ratio": q.get("volume_ratio"),
                "turnover_rate": q.get("turnover_rate"),
                "change_pct": q.get("change_pct"),
            }
            if not any(v is not None for v in quote_profile.values()):
                quote_profile = {}
        except Exception:  # noqa: BLE001 - 量能证据不可用按缺失处理
            quote_profile = {}
            from src.services.next_day_live_monitor import quote_stale_seconds

        stale = quote_stale_seconds(q.get("updated_at"))
        order_book = _order_book_from_quote(q)
        fund_flow = _fund_flow_from_sources(q, item)
        recent_mape = recent_close_mape(code)
        data_quality = {
            "quote_fresh": (stale is None or stale <= 60.0),
            "auction_real": bool(auction and not auction.get("is_fallback")),
            "bid_ask_available": order_book is not None,
            "fund_flow_available": fund_flow is not None,
            "overnight_available": market.get("overnight_score") is not None,
        }
        return {
            "atr_pct": atr,
            "prev_amplitude_pct": prev_amp,
            "recent_mape_pct": recent_mape,
            "auction": auction,
            "accumulation": accumulation,
            "market": market or None,
            "overnight": overnight_ctx,
            "order_book": order_book,
            "fund_flow": fund_flow,
            "quote_profile": quote_profile or None,
            "params": rejudge_params(),
            "data_quality": data_quality,
        }
    except Exception as exc:  # noqa: BLE001 - 重判输入组装失败保持旧口径
        logger.warning("[intraday-rt] 重判输入组装降级 %s: %s", stock_code, exc)
        return None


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
        from src.services.kline_service import _get_trade_date

        return run_realtime_pipeline(
            quote=q, prediction=prediction or None,
            expected_trade_date=_get_trade_date(),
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
