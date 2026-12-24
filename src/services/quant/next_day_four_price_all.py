# -*- coding: utf-8 -*-
"""全量个股次日四价预测（确定性引擎，独立进程预生成，API 侧只读）。

为什么独立：
    全量 ~5359 只 × 0.21s ≈ 18.5 分钟，放在 API 进程里会拖死在线服务
    （2026-10-10 事故教训）。因此由 cron 独立进程预生成
    ``data/next_day_four_price_all.json``，API 侧只读该文件做兜底展示。

Kronos 面板只覆盖候选池；未入选的股票用确定性引擎给出四价，保证「任意个股
都能看到次日四价预测（口径标注 engine）」。

⚠️ 重要（勿删）：本模块是「全量四价」的唯一数据入口，只做采集与缓存，不做评分。
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger("NextDayFourPriceAll")

#: 同批预取分块大小：每块一次仓库查询（500 只实测 ~0.4s，内存增量 ~50MB）。
#: 置 0 关闭预取，回退为「每只一次 DuckDB 查询」的原路径。
PRELOAD_CHUNK = int(os.getenv("SIM_FOURPRICE_PRELOAD_CHUNK", "500") or 0)

#: 方案 B 横截面分位采样只数：全市场约 5.4k，600 只足以稳定 p10~p90 且耗时可控。
#: 置 0 关闭采样（等价于分位映射永不生效，动作回到固定阈值口径）。
ACTION_QUANTILE_SAMPLE = int(os.getenv("KLINE_ACTION_QUANTILE_SAMPLE", "600") or 0)

#: 方案 E-1 横截面采样只数：用于构建 4 个核心因子的经验分布断点，置 0 关闭。
COMPOSITE_SAMPLE = int(os.getenv("KLINE_COMPOSITE_SAMPLE", "600") or 0)


#: 全量四价的预测档位改由系统设置 ``FORECAST_ENGINE_MODE`` 单选决定：
#: ``kronos`` → panel、``engine`` → engine、``random`` → random，且严格不降级。
#: 未显式配置新键时，兼容旧的 ``KRONOS_NEXT_DAY_FOURPRICE_TIER=engine`` 回滚开关。
def _resolve_fourprice_tier() -> str:
    if not str(os.getenv("FORECAST_ENGINE_MODE") or "").strip():
        legacy = str(os.getenv("KRONOS_NEXT_DAY_FOURPRICE_TIER", "panel") or "panel").strip().lower()
        return "engine" if legacy == "engine" else "panel"
    from src.services.kronos.forecast_mode import resolve_forecast_tier

    return resolve_forecast_tier()


def _fourprice_predict_tier() -> str:
    """传给 ``predict_ohlc`` 的档位：默认按设置（``auto``，严格单选）。

    仅在旧回滚键显式设为 ``engine`` 且新键未配置时保留旧版引擎档行为。
    """
    if str(os.getenv("FORECAST_ENGINE_MODE") or "").strip():
        return "auto"
    legacy = str(os.getenv("KRONOS_NEXT_DAY_FOURPRICE_TIER") or "").strip().lower()
    return "engine" if legacy == "engine" else "auto"


def _collect_action_quantiles(code_list: List[str]) -> Optional[Dict[str, float]]:
    """采样统计当日全市场 ``action_score`` 分位边界（方案 B）。

    为什么需要两阶段：``evaluate_signal`` 是单标的接口，线上有 20+ 个调用方
    （API / 服务层 / 测试），不可能要求它们各自提供全市场截面。因此由全量构建
    入口先采样算一次当日分位，注入 ``kline_predictor`` 模块级状态，主循环再正常
    逐只预测即可拿到「按当日排名」的动作档位。

    返回 ``{"n", "p10", "p25", "p45", "p70", "p90"}``；``KLINE_ACTION_MODE`` 不是
    ``quantile``、采样关闭或有效样本不足 ``ACTION_QUANTILE_MIN_SAMPLES`` 时返回
    ``None``（调用方保持固定阈值口径，不阻断构建）。
    """
    if str(os.getenv("KLINE_ACTION_MODE", "composite")).strip().lower() != "quantile":
        return None
    if ACTION_QUANTILE_SAMPLE <= 0 or not code_list:
        return None

    step = max(1, len(code_list) // ACTION_QUANTILE_SAMPLE)
    sample = code_list[::step][:ACTION_QUANTILE_SAMPLE]
    if not sample:
        return None

    import numpy as np

    from src.core.kline_predictor import (
        ACTION_QUANTILE_MIN_SAMPLES,
        KLinePredictor,
    )
    from src.services.kronos.service import load_warehouse_history_bulk

    predictor = KLinePredictor()
    scores: List[float] = []
    chunk_size = max(1, PRELOAD_CHUNK or 500)
    started = time.time()
    for start in range(0, len(sample), chunk_size):
        chunk = sample[start:start + chunk_size]
        frames = load_warehouse_history_bulk(chunk)
        for code in chunk:
            df = frames.get(code)
            if df is None or len(df) < 30:
                continue
            try:
                res = predictor.evaluate_signal(df)
            except Exception as exc:  # noqa: BLE001 - 单只失败不影响分位统计
                logger.debug("[FourPriceAll] 分位采样单只失败 %s: %s", code, exc)
                continue
            value = res.get("action_score")
            if value is not None:
                scores.append(float(value))

    if len(scores) < ACTION_QUANTILE_MIN_SAMPLES:
        logger.warning(
            "[FourPriceAll] 横截面分位样本不足（%d < %d），动作回退固定阈值",
            len(scores), ACTION_QUANTILE_MIN_SAMPLES,
        )
        return None

    p10, p25, p45, p70, p90 = np.percentile(
        np.asarray(scores, dtype=float), [10, 25, 45, 70, 90]
    )
    bounds = {
        "n": float(len(scores)),
        "p10": round(float(p10), 2),
        "p25": round(float(p25), 2),
        "p45": round(float(p45), 2),
        "p70": round(float(p70), 2),
        "p90": round(float(p90), 2),
    }
    logger.info(
        "[FourPriceAll] 横截面分位就绪 n=%d p10=%.1f p25=%.1f p45=%.1f p70=%.1f p90=%.1f（%.1fs）",
        len(scores), bounds["p10"], bounds["p25"], bounds["p45"], bounds["p70"],
        bounds["p90"], time.time() - started,
    )
    return bounds


def _collect_composite_tables(
    code_list: List[str],
) -> Tuple[Optional[Dict[str, Any]], Optional[Dict[str, float]]]:
    """采样统计当日 4 个核心因子的经验分布断点与合成看多分的六档边界（方案 E-1）。

    返回 ``(tables, bounds)``：

    - ``tables``：``{"n": 采样数, "<因子>": [101 个升序断点]}``，供
      ``kline_predictor.composite_from_factor_values`` 把任意个股的因子值换算成
      横截面百分位；
    - ``bounds``：合成看多分（0~100，越高越看多）的 p10/p25/p45/p70/p90，
      直接复用方案 B 的注入通道。

    ``KLINE_ACTION_MODE`` 不是 ``composite``、采样关闭或有效样本不足时返回
    ``(None, None)``（调用方保持固定阈值口径，不阻断构建）。
    """
    if str(os.getenv("KLINE_ACTION_MODE", "composite")).strip().lower() != "composite":
        return None, None
    if COMPOSITE_SAMPLE <= 0 or not code_list:
        return None, None

    step = max(1, len(code_list) // COMPOSITE_SAMPLE)
    sample = code_list[::step][:COMPOSITE_SAMPLE]
    if not sample:
        return None, None

    import numpy as np

    from src.core.kline_predictor import (
        _COMPOSITE_TABLE_POINTS,
        COMPOSITE_FACTORS,
        COMPOSITE_TABLE_MIN_SAMPLES,
        composite_from_factor_values,
        compute_composite_factors,
    )
    from src.services.kronos.service import load_warehouse_history_bulk

    rows: List[Dict[str, float]] = []
    chunk_size = max(1, PRELOAD_CHUNK or 500)
    started = time.time()
    for start in range(0, len(sample), chunk_size):
        chunk = sample[start:start + chunk_size]
        frames = load_warehouse_history_bulk(chunk)
        for code in chunk:
            df = frames.get(code)
            if df is None:
                continue
            values = compute_composite_factors(df)
            if values:
                rows.append(values)

    if len(rows) < COMPOSITE_TABLE_MIN_SAMPLES:
        logger.warning(
            "[FourPriceAll] E-1 合成因子样本不足（%d < %d），动作回退固定阈值",
            len(rows), COMPOSITE_TABLE_MIN_SAMPLES,
        )
        return None, None

    tables: Dict[str, Any] = {"n": float(len(rows))}
    for name in COMPOSITE_FACTORS:
        values = np.asarray([row[name] for row in rows], dtype=float)
        tables[name] = np.percentile(
            values, np.linspace(0.0, 100.0, _COMPOSITE_TABLE_POINTS)
        ).tolist()

    composites = [
        score for score in (composite_from_factor_values(row, tables) for row in rows)
        if score is not None
    ]
    if len(composites) < COMPOSITE_TABLE_MIN_SAMPLES:
        return None, None
    p10, p25, p45, p70, p90 = np.percentile(
        np.asarray(composites, dtype=float), [10, 25, 45, 70, 90]
    )
    bounds = {
        "n": float(len(composites)),
        "p10": round(float(p10), 2),
        "p25": round(float(p25), 2),
        "p45": round(float(p45), 2),
        "p70": round(float(p70), 2),
        "p90": round(float(p90), 2),
    }
    logger.info(
        "[FourPriceAll] E-1 合成因子断点就绪 n=%d p10=%.1f p25=%.1f p45=%.1f p70=%.1f p90=%.1f（%.1fs）",
        len(composites), bounds["p10"], bounds["p25"], bounds["p45"], bounds["p70"],
        bounds["p90"], time.time() - started,
    )
    return tables, bounds


def data_path() -> Path:
    """全量四价文件的落地路径（公开给只读消费方做缓存签名，避免各自拼路径）。"""
    return _path()


_DEFAULT_ARTIFACT_PATH = (
    Path(__file__).resolve().parents[3] / "data" / "next_day_four_price_all.json"
)


def _path() -> Path:
    override = os.getenv("NEXT_DAY_FOUR_PRICE_ALL_PATH")
    if override:
        return Path(override)
    return _DEFAULT_ARTIFACT_PATH


#: 缓存键 = (文件路径, mtime)：只用 mtime 时，不同路径但时间戳相同会串数据
#: （测试里用临时文件覆盖 ``NEXT_DAY_FOUR_PRICE_ALL_PATH`` 时就会踩到）。
_CACHE: Dict[str, Any] = {"key": None, "payload": {}}


def load_payload() -> Dict[str, Any]:
    """读取全量四价文件的完整 payload（含 ``generated_at`` / ``coverage``）；缺失/损坏返回空。"""
    path = _path()
    try:
        key = (str(path), path.stat().st_mtime)
    except OSError:
        return {}
    if _CACHE["key"] == key and isinstance(_CACHE["payload"], dict):
        return _CACHE["payload"]
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("[FourPriceAll] 读取失败: %s", exc)
        return {}
    if not isinstance(payload, dict):
        return {}
    _CACHE["key"] = key
    _CACHE["payload"] = payload
    return payload


def load_all() -> Dict[str, Dict[str, Any]]:
    """读取全量四价文件的 ``items``（按文件签名缓存）；缺失/损坏返回空。"""
    items = load_payload().get("items")
    return items if isinstance(items, dict) else {}


def _ledger_write_window_ok(now: Optional[datetime] = None) -> bool:
    """当前是否处于「可以写次日预测台账」的时段（收盘后 ~ 次日开盘前）。

    为什么必须这道闸：台账对 ``(code, target_date)`` 是**幂等**的（``INSERT OR IGNORE``，
    只留第一次）。所以盘中拿**未收盘**的锚点跑一次全量，写进去的次日四价就会挡住当天收盘后
    那份正确的值——当晚 20:30 的 cron 再算也盖不回去。夜间任务天然落在窗口内；
    盘中的手动全量跑会被拦下，只写文件、不写台账（确需强写就显式 ``record_ledger=True``）。
    """
    from datetime import timezone as _tz

    try:
        from zoneinfo import ZoneInfo

        ref = now or datetime.now(ZoneInfo("Asia/Shanghai"))
    except Exception:  # noqa: BLE001 - 缺 tzdata 时退化为固定 +8
        from datetime import timedelta

        ref = now or datetime.now(_tz(timedelta(hours=8)))
    if ref.weekday() >= 5:
        return True                      # 周末本就不在交易时段
    minutes = ref.hour * 60 + ref.minute
    return not (9 * 60 + 15 <= minutes < 15 * 60 + 5)


#: 产物关键字段（构建后自检用）：缺失通常意味着旧进程/旧产物或上游数据未就绪。
_AUDIT_FIELDS = (
    "range_low", "range_high", "prob_up",
    "rel_strength_pct", "rel_strength_industry_pct", "rel_strength_industry_name",
)


def _field_coverage(items: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """构建后自检：关键字段的非空只数与占比。

    目的不是校验业务正确性，而是让「代码写了但没落盘」的静默缺失可见：
    例如旧进程/旧产物只带四价、不带 L3/L4 字段时，``coverage.fields`` 会直接暴露。
    """
    total = len(items)
    out: Dict[str, Dict[str, Any]] = {}
    for key in _AUDIT_FIELDS:
        n = sum(1 for it in items.values() if it.get(key) is not None)
        out[key] = {"n": n, "pct": round(n / total * 100.0, 2) if total else 0.0}
    return out


def record_items_to_ledger(
    items: Dict[str, Dict[str, Any]],
    *,
    verify_on_record: bool = False,
) -> Dict[str, int]:
    """把全量四价写进「次日预测台账」（每只一行，按 code+target_date 幂等）。

    为什么值得写：公共池的 ``get_stock_snapshot_readonly()`` 取的就是「池内行情 + 最近一次
    次日预测四价」，读的正是这张台账；而此前只有候选池/面板跑过的票才有台账行
    （2026-10-16 线上实测：目标日 10-16 只覆盖 2495/5360），于是「任意个股的下一交易日四价」
    在池快照里是空的、只能走文件兜底。这里把全量引擎的四价补齐，让每一只都有一行可审计的记录
    （口径 ``engine``，来源与目标日都可追）。

    诚实口径：引擎给出的四价**就是展示值本身**，因此显式把 ``next_day_raw_*`` 写成同一组数，
    不让台账按收缩系数反推一个从未存在过的「模型原始价」；``model_raw_*`` 只用四价里真实带出来的那个。

    注：``verify_on_record=False``（默认）——全市场逐只触发「锚点日回填」会白白拖慢整轮，
    盘后回测服务（18:40/18:50 的 ledger 任务）本来就会统一补齐。
    """
    from src.services.kronos.next_day_ledger import record_forecast

    written = skipped = 0
    for code, item in (items or {}).items():
        open_px, high_px = item.get("open"), item.get("high")
        low_px, close_px = item.get("low"), item.get("close")
        summary = {
            "last_close": item.get("prev_close"),
            "next_day_open": open_px,
            "next_day_high": high_px,
            "next_day_low": low_px,
            "next_day_close": close_px,
            # 显式 raw：与展示值同源（见 docstring 的诚实口径）
            "next_day_raw_open": open_px,
            "next_day_raw_high": high_px,
            "next_day_raw_low": low_px,
            "next_day_raw_close": close_px,
            "next_day_model_raw_close": item.get("model_raw_close"),
            # L3 / L4 口径：区间只考核覆盖率、概率只考核 Brier，与四价点估计分离。
            "next_day_range_low": item.get("range_low"),
            "next_day_range_high": item.get("range_high"),
            "next_day_prob_up": item.get("prob_up"),
            "next_day_prob_raw": item.get("prob_raw"),
            "next_day_prob_up_source": item.get("prob_source"),
            "next_day_prob_sigma_pct": item.get("prob_sigma_pct"),
            # 带宽口径留痕：加宽前宽度与生效加宽表（未加宽的档位为空）。
            "next_day_band_mode": item.get("band_mode"),
            "next_day_band_width_pre_pct": item.get("band_width_pre_pct"),
        }
        ok = record_forecast(
            stock_code=code,
            stock_name=item.get("name") or None,
            as_of_date=item.get("as_of_date"),
            target_date=item.get("target_date"),
            summary=summary,
            market="cn",
            engine_tier=str(item.get("source") or "engine"),
            verify_on_record=verify_on_record,
            model_version=str(item.get("source") or "engine"),
            source_path="fourprice-all",
        )
        if ok:
            written += 1
        else:
            skipped += 1
    return {"written": written, "skipped": skipped, "total": len(items or {})}


def build_all(
    codes: Optional[Iterable[str]] = None,
    *,
    limit: int = 0,
    out_path: Optional[str] = None,
    record_ledger: Optional[bool] = None,
    assessment: Optional[Dict[str, Any]] = None,
    enforce_assessment: Optional[bool] = None,
) -> Dict[str, Any]:
    """为全量（或指定）个股生成次日四价；独立进程调用。

    ``record_ledger``：是否把结果写进次日预测台账（``next_day_forecasts``）。
    ``None`` = 只在**全量运行**（既没传 codes 也没限定 limit）时写——避免盘中的小样本
    冒烟跑在未收盘的锚点上写出台账行；显式传 True/False 可覆盖。

    ``assessment`` / ``enforce_assessment``：前置类目影响评估。生产入口默认开启闸门
    （``NEXT_DAY_CATEGORY_ASSESSMENT_GATE``），外盘整体快照缺失时不生成任何四价；
    显式传入 ``enforce_assessment=False`` 可只做离线预览。
    """
    from src.services.quant.category_impact_assessment import (
        ensure_assessment,
        gate_enabled,
        summarize_consistency,
    )
    from src.services.quant.jiayi_composite_score import (
        _load_quant_universe,
        predict_ohlc,
    )

    if enforce_assessment is None:
        enforce_assessment = gate_enabled()
    if enforce_assessment and not assessment:
        assessment, gate_error = ensure_assessment()
        if assessment is None:
            logger.error(
                "[FourPriceAll] 前置类目影响评估缺失，阻断全量四价生成: %s", gate_error
            )
            # 不写产物、不写台账：未完成前置评估不得启动 OHLC 生成流程。
            return {
                "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
                "status": "blocked",
                "blocked_reason": f"pre_assessment_missing: {gate_error}",
                "elapsed_seconds": 0.0,
                "count": 0,
                "ledger": {},
                "assessment": {"status": "missing", "reason": gate_error},
                "consistency": {"status": "skipped", "reason": "assessment_missing"},
                "coverage": {
                    "universe": 0,
                    "requested": 0,
                    "succeeded": 0,
                    "fresh": 0,
                    "degraded": 0,
                    "degraded_codes": [],
                    "failed": 0,
                    "coverage_pct": 0.0,
                    "target_dates": {},
                    "as_of_dates": {},
                    "expected_target_date": None,
                    "stale_anchor": 0,
                    "failed_codes": [],
                },
                "items": {},
            }

    quant_universe = _load_quant_universe()
    if codes is None:
        code_list: List[str] = list(quant_universe.keys())
    else:
        code_list = [str(c).strip() for c in codes if str(c).strip()]
    if limit and limit > 0:
        code_list = code_list[:limit]

    items: Dict[str, Dict[str, Any]] = {}
    failed: List[Dict[str, str]] = []
    contract_rejected: List[Dict[str, Any]] = []
    from src.services.kronos.next_day_ledger import validate_forecast_contract
    started = time.time()

    # ── 方案 B / E-1：横截面动作映射（KLINE_ACTION_MODE=quantile|composite 生效）──
    # 顺序：先清空上一轮可能残留的边界（异常退出不会执行清理），再按当日样本注入；
    # 主循环结束后清理，避免长期存活的进程（API / serve）把当日分位沿用到下一交易日。
    # 任何一步失败都只告警，动作回退固定阈值，不阻断四价构建。
    quantile_bounds: Optional[Dict[str, float]] = None
    composite_info: Optional[Dict[str, float]] = None
    try:
        from src.core.kline_predictor import (
            clear_action_quantile_bounds,
            clear_composite_factor_tables,
            get_action_quantile_bounds,
            get_composite_factor_tables,
            set_action_quantile_bounds,
            set_composite_factor_tables,
        )

        clear_action_quantile_bounds()
        clear_composite_factor_tables()
        if str(os.getenv("KLINE_ACTION_MODE", "composite")).strip().lower() == "composite":
            # 方案 E-1：先注入因子经验分布断点，再注入合成分的六档边界
            composite_tables, composite_bounds = _collect_composite_tables(code_list)
            if composite_tables and composite_bounds:
                set_composite_factor_tables(composite_tables)
                set_action_quantile_bounds(composite_bounds)
                # 回读校验：setter 会对样本量/单调性/有限值做守卫，被拒绝时必须让
                # 产物字段为空，否则会留下「声称已注入、实际仍在用固定阈值」的假证据。
                if get_composite_factor_tables() is not None and get_action_quantile_bounds() is not None:
                    composite_info = dict(composite_bounds)
                else:
                    logger.warning("[FourPriceAll] E-1 断点/边界注入被拒绝，动作回退固定阈值")
        else:
            quantile_bounds = _collect_action_quantiles(code_list)
            if quantile_bounds:
                set_action_quantile_bounds(quantile_bounds)
                if get_action_quantile_bounds() is None:
                    logger.warning("[FourPriceAll] 横截面分位边界注入被拒绝，动作回退固定阈值")
                    quantile_bounds = None
    except Exception as exc:  # noqa: BLE001 - 分位失败不阻断四价构建
        logger.warning("[FourPriceAll] 横截面动作注入失败，动作沿用固定阈值: %s", exc)
        quantile_bounds = None
        composite_info = None

    # 盘后批量：按块从仓库一次预取日线，省掉每只一次 DuckDB 查询（线上 45–93ms/只）。
    # 交易时段不启用——那边锚点要靠实时行情注入，静态预取会绕过该分支。
    preload_enabled = PRELOAD_CHUNK > 0 and _ledger_write_window_ok()
    chunk_size = PRELOAD_CHUNK if preload_enabled else max(1, len(code_list))
    preloaded_total = 0
    for start in range(0, len(code_list), chunk_size):
        chunk = code_list[start:start + chunk_size]
        frames: Dict[str, Any] = {}
        if preload_enabled and chunk:
            from src.services.kronos.service import load_warehouse_history_bulk

            chunk_started = time.time()
            frames = load_warehouse_history_bulk(chunk)
            preloaded_total += len(frames)
            logger.info(
                "[FourPriceAll] 预取日线 %d/%d 只（chunk=%d，%.2fs）",
                len(frames), len(chunk), len(chunk), time.time() - chunk_started,
            )
        for code in chunk:
            preset = frames.get(code)
            # 失败原因出参：``predict_ohlc`` 返回 None 时把「取到几根日线 / 引擎门槛 /
            # 数据源告警」写回这里，落进 ``failed_codes``，避免只剩统一的
            # ``prediction_unavailable`` 而看不出到底卡在哪。
            reason_box: Dict[str, Any] = {}
            try:
                # ``assessment`` 是前置评估产物，必须透传给定价逻辑；``preset_df`` 只在
                # 真正拿到预取帧时传，省掉一次仓库查询。
                pred = (
                    predict_ohlc(
                        code,
                        tier=_fourprice_predict_tier(),
                        preset_df=preset,
                        error_out=reason_box,
                        assessment=assessment,
                    )
                    if preset is not None
                    else predict_ohlc(
                        code,
                        tier=_fourprice_predict_tier(),
                        error_out=reason_box,
                        assessment=assessment,
                    )
                )
            except Exception as exc:  # noqa: BLE001
                failed.append({"code": code, "reason": f"{type(exc).__name__}: {exc}"[:300]})
                continue
            if not pred:
                failed.append({
                    "code": code,
                    "reason": str(reason_box.get("reason") or "prediction_unavailable")[:300],
                })
                continue
            # 口径闸门：锚点日/目标日/未收盘快照不自洽的行不进产物（也不进台账）。
            # 2026-11-10 跨午夜构建曾出现 4146 行 as_of 错位一天，污染产物与回测。
            contract = validate_forecast_contract(
                stock_code=code,
                as_of_date=pred.get("as_of_date"),
                target_date=pred.get("target_date"),
            )
            if not contract["ok"]:
                contract_rejected.append({
                    "code": code,
                    "issues": contract["issues"][:4],
                    "as_of_date": pred.get("as_of_date"),
                    "expected_target": contract.get("expected_target"),
                })
                continue
            row = quant_universe.get(code) or {}
            # 台账/榜单口径归一：predict_ohlc 的 panel 档即 Kronos 模型档，统一记 ``kronos``，
            # 与 next_day_ledger 的 engine_tier 词表（kronos / engine / random / listing-prior）一致。
            source = str(pred.get("source") or "engine")
            if source == "panel":
                source = "kronos"
            item: Dict[str, Any] = {
                "code": code,
                "name": row.get("name") or "",
                "open": pred.get("open"),
                "high": pred.get("high"),
                "low": pred.get("low"),
                "close": pred.get("close"),
                "prev_close": pred.get("prev_close"),
                "model_raw_close": pred.get("model_raw_close"),
                "source": source,
                "as_of_date": pred.get("as_of_date"),
                "target_date": pred.get("target_date"),
                "regime": pred.get("regime"),
                # 前置类目影响评估留痕：类目方向/权重/实际偏置 + 方向一致性。
                # 生成后校验与台账门禁直接消费这些字段，避免再从价格反推。
                "change_pct": pred.get("change_pct"),
                # L3 区间 / L4 概率：此前全量文件不落这两组字段，导致榜单与详情
                # 只能看到四价、看不到覆盖率与概率口径，是「区间长期为空」的直接原因。
                "range_low": pred.get("range_low"),
                "range_high": pred.get("range_high"),
                "range_level": pred.get("range_level"),
                "range_source": pred.get("range_source"),
                "prob_up": pred.get("prob_up"),
                "prob_raw": pred.get("prob_raw"),
                "prob_source": pred.get("prob_source"),
                "prob_calibration": pred.get("prob_calibration"),
                "prob_sigma_pct": pred.get("prob_sigma_pct"),
                "category_code": pred.get("category_code"),
                "category_name": pred.get("category_name"),
                "category_impact": pred.get("category_impact"),
                "category_consistency": pred.get("category_consistency"),
                "assessment_id": pred.get("assessment_id"),
                # 带宽口径留痕（供台账 walk-forward 复核，不再从最终四价多解反推）
                "band_mode": pred.get("band_mode"),
                "band_width_pre_pct": pred.get("band_width_pre_pct"),
                # 预测低点可成交概率（0~1）：给依赖"买在最低点"的信号打折。
                "fill_prob": pred.get("fill_prob"),
            }
            # 降级（新股统计先验）才带这两个字段，正常档位保持原有形状，避免给下游
            # 每个消费方都塞一份空 prior_meta。
            if pred.get("degraded"):
                item["degraded"] = True
                item["prior_meta"] = pred.get("prior_meta")
            items[code] = item
    # 当日分位/因子断点只对本批有效：无论本批是否注入成功都清理一次
    # （注入中途异常可能留下半套状态），避免后续单只调用沿用过期边界。
    try:
        from src.core.kline_predictor import (
            clear_action_quantile_bounds,
            clear_composite_factor_tables,
        )

        clear_action_quantile_bounds()
        clear_composite_factor_tables()
    except Exception as exc:  # noqa: BLE001 - 清理失败只告警
        logger.warning("[FourPriceAll] 横截面动作清理失败: %s", exc)
    if preload_enabled:
        logger.info("[FourPriceAll] 同批预取完成：%d 只命中仓库快照", preloaded_total)

    # ── L4 相对强弱：横截面排名（追加字段，不改动四价）──────────────────────
    # 必须在整批 items 组装完成后才算，单只预测本身没有「相对」信息。
    try:
        from src.services.quant.industry_map import industry_of
        from src.services.quant.relative_strength import attach_relative_strength
        from src.services.quant.strength_config import bands_of, load_config

        config = load_config()
        strength_cfg = config["strength"]
        relative_strength = attach_relative_strength(
            items,
            # 行业中性：组内分位与全市场分位同时落盘（追加字段）。
            industry_of=industry_of if strength_cfg.get("mode") == "industry" else None,
            min_industry_size=int(strength_cfg.get("min_industry_size") or 5),
            min_samples=int(strength_cfg.get("min_samples") or 20),
            bands=bands_of(config),
        )
    except Exception as exc:  # noqa: BLE001 - 截面失败不阻断四价产物
        logger.warning("[FourPriceAll] 相对强弱计算失败: %s", exc)
        relative_strength = {"n": 0, "applied": False}

    # 生成后一致性校验：预测方向必须与前置类目评估方向匹配，匹配率不达标时
    # 不写台账（台账是交易侧消费的最终产物），产物本身保留并标记 validation_failed。
    consistency = summarize_consistency(items) if assessment else {
        "status": "skipped",
        "reason": "no_assessment",
    }
    validation_failed = consistency.get("status") == "failed"
    if validation_failed:
        logger.error(
            "[FourPriceAll] 四价与类目评估方向一致性不足（%.2f%% < %.2f%%），本次不写台账",
            float(consistency.get("ratio") or 0.0) * 100.0,
            float(consistency.get("threshold") or 0.0) * 100.0,
        )

    path = Path(out_path) if out_path else _path()
    path.parent.mkdir(parents=True, exist_ok=True)
    full_run = codes is None and not limit
    auto = record_ledger is None
    if record_ledger is None:
        record_ledger = full_run
    ledger_stats: Dict[str, int] = {}
    ledger_blocked_reason = ""
    if record_ledger and items:
        if validation_failed:
            ledger_blocked_reason = "category_consistency_failed"
        elif auto and not _ledger_write_window_ok():
            logger.warning(
                "[FourPriceAll] 当前在交易时段内（锚点未收盘），跳过台账写入 %d 只："
                "写进去会因 (code,target_date) 幂等挡住收盘后的正确预测。",
                len(items))
        else:
            ledger_stats = record_items_to_ledger(items)
            logger.info(
                "[FourPriceAll] 已写入次日预测台账：written=%s skipped=%s total=%s",
                ledger_stats.get("written"), ledger_stats.get("skipped"), ledger_stats.get("total"))
    target_dates: Dict[str, int] = {}
    as_of_dates: Dict[str, int] = {}
    for item in items.values():
        day = str(item.get("target_date") or "")
        target_dates[day] = target_dates.get(day, 0) + 1
        anchor = str(item.get("as_of_date") or "")
        as_of_dates[anchor] = as_of_dates.get(anchor, 0) + 1
    # 「陈旧锚点」：目标日落在**最新锚点**对应的目标日之前，说明这只票的日线没跟上最新交易日
    # （仓库缺最近几天的 bar）。预测逻辑本身跑通了，但它的四价是给更早的交易日算的，
    # 不能与最新目标日混在一张榜上排名——所以这里单独计数，让覆盖审计能区分
    # 「没跑」和「跑了但数据滞后」。
    latest_as_of = max((d for d in as_of_dates if d), default="")
    expected_target = next(
        (
            str(it.get("target_date") or "")
            for it in items.values()
            if str(it.get("as_of_date") or "") == latest_as_of
        ),
        "",
    )
    stale_anchor = sum(
        1
        for it in items.values()
        if expected_target and str(it.get("target_date") or "") < expected_target
    )
    requested = len(code_list)
    # 覆盖审计三段式（2026-10-28）：``fresh`` 引擎/面板正常档、``degraded`` 新股统计先验
    # （上市 1~19 个交易日，引擎/兜底门槛都过不了）、``failed`` 真正算不出来（n=0 或取数失败）。
    # 只写 succeeded/failed 时，「用统计先验兜住了」会与「引擎算出来的」混成一个数字，
    # 既无法验收覆盖率，也让下游误以为先验是引擎预测。
    degraded_items = [
        it for it in items.values() if str(it.get("source") or "") == "listing-prior"
    ]
    degraded_codes = [
        {
            "code": it.get("code"),
            "board": (it.get("prior_meta") or {}).get("board"),
            "age": (it.get("prior_meta") or {}).get("age"),
            "sample": (it.get("prior_meta") or {}).get("sample"),
        }
        for it in degraded_items
    ]
    coverage = {
        # 覆盖审计：请求（universe / 指定 codes）多少只、成功多少、失败清单与目标日分布。
        # 只写 ``count`` 时，"全量跑了一半"和"全量成功"在产物里长得一样，无法验收。
        "universe": len(quant_universe),
        "requested": requested,
        "succeeded": len(items),
        "fresh": len(items) - len(degraded_items),
        "degraded": len(degraded_items),
        "degraded_codes": degraded_codes[:200],
        "failed": len(failed),
        "contract_rejected": len(contract_rejected),
        "contract_rejected_codes": contract_rejected[:200],
        "coverage_pct": round(len(items) / requested * 100.0, 2) if requested else 0.0,
        "target_dates": target_dates,
        # 锚点日分布 + 其中「没跟上最新交易日」的只数（数据滞后，不是预测失败）
        "as_of_dates": as_of_dates,
        "expected_target_date": expected_target or None,
        "stale_anchor": stale_anchor,
        "failed_codes": failed[:200],
        "fields": _field_coverage(items),
    }
    for _key in ("range_low", "prob_up"):
        _pct = coverage["fields"][_key]["pct"]
        if items and _pct < 95.0:
            logger.warning(
                "[FourPriceAll] 关键字段 %s 完整率偏低: %.2f%%（count=%d）",
                _key, _pct, len(items),
            )
    payload = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "status": "validation_failed" if validation_failed else "ready",
        "elapsed_seconds": round(time.time() - started, 2),
        "count": len(items),
        "ledger": ledger_stats,
        "ledger_blocked_reason": ledger_blocked_reason,
        # 前置评估报告摘要 + 生成后一致性校验结果：两者都随产物落盘，便于复核
        # 「为什么加了这个偏置」「哪些股票方向没对上」。
        "assessment": {
            "assessment_id": (assessment or {}).get("assessment_id"),
            "status": (assessment or {}).get("status", "skipped"),
            "as_of_date": (assessment or {}).get("as_of_date"),
            "target_date": (assessment or {}).get("target_date"),
            "report": (assessment or {}).get("report"),
            "categories": (assessment or {}).get("categories"),
        }
        if assessment
        else {"status": "skipped", "reason": "no_assessment"},
        "consistency": consistency,
        "coverage": coverage,
        # 方案 B 当日横截面分位边界（KLINE_ACTION_MODE=quantile 且样本足够时才有值）：
        # 落盘后可直接复核「为什么同一分数在不同日子映射成了不同动作」。
        "action_quantile": quantile_bounds,
        # 方案 E-1 合成看多分的六档边界（KLINE_ACTION_MODE=composite 时才有值）。
        "action_composite": composite_info,
        # 横截面相对强弱的样本范围与口径（不 applied 时 items 里不会出现 rel_* 字段）。
        "relative_strength": relative_strength,
        "items": items,
    }
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    if validation_failed:
        # 一致性未通过不覆盖正式产物：先落 rejected 候选文件供排查，
        # 正式文件保持上一版，避免不一致的四价进入下游。
        rejected = path.with_name(f"{path.stem}.rejected{path.suffix}")
        tmp.replace(rejected)
        payload["rejected_path"] = str(rejected)
    else:
        tmp.replace(path)
    return payload


def _main() -> int:
    # 单实例锁：既是并发保护（避免两个批处理同时写台账/产物），也是验收侧的
    # 「批处理运行中」信号（acceptance.checks 通过尝试获取同名锁判断 running 态）。
    from src.utils.single_instance import SingleInstanceLock

    job_lock = SingleInstanceLock("next_day_four_price_all")
    if not job_lock.acquire():
        owner = job_lock.owner_pid() or "?"
        logger.warning("[FourPriceAll] 已有全量四价批处理在运行（PID %s），本次拒绝重复启动", owner)
        print(json.dumps(
            {"status": "busy", "owner_pid": owner, "reason": "another four_price_all build is running"},
            ensure_ascii=False,
        ))
        return 4

    ap = argparse.ArgumentParser(description="全量个股次日四价（口径由系统设置 FORECAST_ENGINE_MODE 单选；旧键 KRONOS_NEXT_DAY_FOURPRICE_TIER 仍兼容）")
    ap.add_argument("--codes", default="", help="逗号分隔；缺省全量")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--out", default="")
    ap.add_argument("--no-ledger", action="store_true",
                    help="只写文件、不写次日预测台账（回滚用；缺省全量运行会写台账）")
    ap.add_argument("--record-ledger", action="store_true",
                    help="强制写台账（冒烟/局部补写用；与 --no-ledger 同时给出时以 --no-ledger 为准）")
    ap.add_argument("--no-assessment-gate", action="store_true",
                    help="离线预览用：跳过前置类目影响评估闸门（生产环境不要使用）")
    args = ap.parse_args()
    codes = [c.strip() for c in args.codes.split(",") if c.strip()] or None
    record_ledger: Optional[bool] = None
    if args.record_ledger:
        record_ledger = True
    if args.no_ledger:
        record_ledger = False
    payload = build_all(codes, limit=args.limit, out_path=args.out or None,
                        record_ledger=record_ledger,
                        enforce_assessment=False if args.no_assessment_gate else None)
    print(json.dumps(
        {"status": payload.get("status"), "count": payload["count"],
         "tier": _resolve_fourprice_tier(),
         "elapsed_seconds": payload["elapsed_seconds"],
         "coverage": payload.get("coverage"), "ledger": payload.get("ledger"),
         "consistency": payload.get("consistency"),
         "blocked_reason": payload.get("blocked_reason"),
         "rejected_path": payload.get("rejected_path")},
        ensure_ascii=False,
    ))
    if payload.get("status") == "blocked":
        return 2
    if payload.get("status") == "validation_failed":
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(_main())
