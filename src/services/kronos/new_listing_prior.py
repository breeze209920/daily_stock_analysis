# -*- coding: utf-8 -*-
"""新股上市初期统计先验（``listing-prior-v1``）
================================================

为什么需要这一层
----------------
A 股新股上市初期日线往往只有几根到十几根：量化引擎（``engine_forecast``）要求 ≥30 根、
最简兜底（``fallback_forecast``）要求 ≥20 根，两者都会失败，全量次日四价因此出现
10 余只「无预测」。本模块用**同板块 × 上市第 N 个交易日**的历史样本次日分布中位数，
在样本外推一个「统计先验四价」，让覆盖审计的 ``degraded``（降级）与 ``failed``（失败）
可区分，而不是把新股一律记成失败。

口径与边界
----------
- 统计产物由 ``scripts/build_new_listing_cohort_stats.py`` 生成
  （``data/new_listing_cohort_stats.json``），本模块只读，不在线重算。
- 样本按 ``board(BJ / KC_CY / MAIN) × age(1..19)`` 分组；生成某只票的先验时**排除自身
  code**（留一法），避免自己统计自己。
- 单格样本 < 30 时依次合并到年龄段（1-2 / 3-5 / 6-10 / 11-19）、再退化到板块级，
  合并层级写进 ``prior_meta.level``，不隐式静默。
- 置信度**封顶 35%**（``min(35, 5 + n/10)``，n 为实际样本量）：这是统计先验，
  不是模型精度承诺，也不得被当作引擎档参与定级或模拟盘信号。

对外入口
--------
  - ``prior_forecast(stock_code, ...)``   返回与引擎档同形状的降级预测结果
  - ``lookup_prior(code, board, age)``    只取统计先验（供诊断/脚本复用）
  - ``in_no_limit_window_by_age(code, age)`` 上市初期无涨跌幅窗口判定
"""
from __future__ import annotations

import json
import logging
import os
import statistics
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

#: 统计口径版本（落到四价来源/台账 engine_tier 上，便于事后分层复核）
SOURCE_TAG = "listing-prior-v1"
#: 台账 / 预测来源档位名（与前端 sourceLabel 对齐）
ENGINE_TIER = "listing-prior"

MIN_AGE = 1
MAX_AGE = 19
#: 单格最小样本量；不足则合并年龄段、再退化到板块级
MIN_SAMPLES = 30

#: 年龄段合并桶（与统计脚本同口径）
AGE_BUCKETS: Tuple[Tuple[str, int, int], ...] = (
    ("1-2", 1, 2),
    ("3-5", 3, 5),
    ("6-10", 6, 10),
    ("11-19", 11, 19),
)

#: 样本字段顺序：与统计脚本写出的紧凑数组一一对应
SAMPLE_FIELDS = ("close_ret", "gap", "high_excess", "low_excess", "amplitude")

#: 置信度上限与基数（0–100 标度，与 ``next_day_confidence`` 一致）
CONFIDENCE_CAP = 35.0
CONFIDENCE_BASE = 5.0
CONFIDENCE_PER_SAMPLE = 0.1  # 每 10 个样本 +1 分


def _root_dir() -> Path:
    return Path(__file__).resolve().parents[3]


def stats_path() -> Path:
    """统计产物路径（可用 ``NEXT_DAY_NEW_LISTING_STATS_PATH`` 指向离线快照）。"""
    raw = os.getenv("NEXT_DAY_NEW_LISTING_STATS_PATH", "")
    path = Path(raw) if raw else _root_dir() / "data" / "new_listing_cohort_stats.json"
    return path if path.is_absolute() else _root_dir() / path


_STATS_CACHE: Dict[str, Any] = {"key": None, "payload": {}}


def load_stats() -> Dict[str, Any]:
    """读取统计产物（按文件签名缓存）；缺失/损坏返回空字典，调用方按「无先验」处理。"""
    path = stats_path()
    try:
        stat = path.stat()
        key = (str(path), stat.st_mtime_ns, stat.st_size)
    except OSError:
        return {}
    if _STATS_CACHE.get("key") == key and isinstance(_STATS_CACHE.get("payload"), dict):
        return _STATS_CACHE["payload"]
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - 产物损坏按无先验处理
        logger.warning("[NewListingPrior] 统计产物读取失败: %s", exc)
        return {}
    if not isinstance(payload, dict):
        return {}
    _STATS_CACHE["key"] = key
    _STATS_CACHE["payload"] = payload
    return payload


def board_of(code: str) -> str:
    """按代码判定板块：``BJ``（北交所）/ ``KC_CY``（创业板·科创板）/ ``MAIN``（沪深主板）。"""
    from data_provider.base import is_bse_code, is_kc_cy_stock

    bare = str(code or "").strip().split(".")[0]
    if is_bse_code(bare):
        return "BJ"
    if is_kc_cy_stock(bare):
        return "KC_CY"
    return "MAIN"


def _board_label(board: str) -> str:
    return {"BJ": "北交所", "KC_CY": "创业板/科创板", "MAIN": "沪深主板"}.get(board, board)


def _bucket_for_age(age: int) -> Optional[Tuple[str, int, int]]:
    for name, low, high in AGE_BUCKETS:
        if low <= age <= high:
            return name, low, high
    return None


def _samples(cell: Any) -> List[List[Any]]:
    """单元格样本数组（形如 ``[[code, ...5 个比值], ...]``）；结构异常时返回空表。"""
    return [s for s in (cell or []) if isinstance(s, (list, tuple)) and len(s) >= 6]


def _median(values: Sequence[float]) -> Optional[float]:
    data = [float(v) for v in values]
    return statistics.median(data) if data else None


def _summarize(samples: List[List[Any]]) -> Dict[str, Optional[float]]:
    """按样本数组算 5 个中位数（LOO 后的实际口径）。"""
    return {
        field: _median([s[idx + 1] for s in samples])
        for idx, field in enumerate(SAMPLE_FIELDS)
    }


def lookup_prior(
    code: str,
    board: str,
    age: int,
    *,
    stats: Optional[Dict[str, Any]] = None,
) -> Optional[Dict[str, Any]]:
    """取该票的统计先验（排除自身 code）；样本不足且无任何可用层级时返回 None。

    返回 ``{board, age, level, n, medians, window}``；``level`` 为
    ``age``（精确格）/``bucket``（年龄段）/``board``（板块级）三级之一。
    """
    payload = stats if stats is not None else load_stats()
    raw = (payload or {}).get("samples") or {}
    if not isinstance(raw, dict):
        return None
    bare = str(code or "").strip().split(".")[0]

    def _filter(cell_key: str) -> List[List[Any]]:
        return [s for s in _samples(raw.get(cell_key)) if str(s[0]).split(".")[0] != bare]

    level = ""
    chosen: List[List[Any]] = []
    exact = _filter(f"{board}:{age}")
    if len(exact) >= MIN_SAMPLES:
        level, chosen = "age", exact
    else:
        bucket = _bucket_for_age(age)
        merged: List[List[Any]] = []
        if bucket is not None:
            _name, low, high = bucket
            for candidate in range(low, high + 1):
                merged.extend(_filter(f"{board}:{candidate}"))
        if len(merged) >= MIN_SAMPLES:
            level, chosen = "bucket", merged
        else:
            board_level: List[List[Any]] = []
            for key in raw:
                parts = str(key).split(":")
                if len(parts) == 2 and parts[0] == board:
                    board_level.extend(_filter(key))
            if not board_level:
                return None
            level, chosen = "board", board_level

    medians = _summarize(chosen)
    if any(medians.get(field) is None for field in SAMPLE_FIELDS):
        return None
    return {
        "board": board,
        "age": int(age),
        "level": level,
        "n": len(chosen),
        "medians": medians,
        "window": (payload or {}).get("window") or {},
    }


def _confidence_for(n: int) -> float:
    """统计先验置信度（0–100）：样本越多略高，但封顶 35，绝不冒充模型精度。"""
    return round(min(CONFIDENCE_CAP, CONFIDENCE_BASE + max(0, int(n)) * CONFIDENCE_PER_SAMPLE), 1)


def in_no_limit_window_by_age(code: str, age: Optional[int]) -> bool:
    """按「已知交易日数」判定是否处于上市初期无涨跌幅窗口（窗口内不做涨跌停裁剪）。

    与 ``src.core.price_limit.in_no_limit_window`` 同一套板块规则，但**不依赖上市日辅助表**：
    新股的 ``age`` 就是它上市以来的交易日数，仓库缺上市日表时也能正确判定。
    """
    if age is None:
        return False
    try:
        from src.core.price_limit import no_limit_window_days

        _board, window = no_limit_window_days(code)
        return 0 < int(age) <= int(window)
    except Exception:  # noqa: BLE001 - 板块未知时按常规涨跌幅处理（宁可少豁免）
        return False


def _preset_anchor_frame(preset_df: Any, stock_code: str) -> Optional[Any]:
    """盘后同批预取的「1~19 根」日线可直接当先验锚点，省掉一次联网取数。

    先验只用最后一根收盘价与交易日，不参与引擎/面板的幅度校准；因此不套用「至少 20 根」
    的 freshness 门槛，但仍要求预取帧覆盖仓库最新交易日，避免把隔夜锚点当次日预测。
    预取帧不可用时返回 None，调用方回退常规取数（行为与未传 ``preset_df`` 一致）。
    """
    if preset_df is None or getattr(preset_df, "empty", True):
        return None
    try:
        import pandas as pd

        from src.services.kronos.service import _warehouse_history_is_fresh

        frame = preset_df.copy()
        if "date" not in frame.columns and "timestamps" in frame.columns:
            frame = frame.rename(columns={"timestamps": "date"})
        if "date" not in frame.columns:
            return None
        if not _warehouse_history_is_fresh(frame, stock_code=stock_code, min_rows=1):
            return None
        frame["timestamps"] = pd.to_datetime(frame["date"], errors="coerce")
        frame["close"] = pd.to_numeric(frame["close"], errors="coerce")
        frame = (
            frame.dropna(subset=["timestamps", "close"])
            .sort_values("timestamps")
            .reset_index(drop=True)
        )
        if MIN_AGE <= len(frame) <= MAX_AGE:
            return frame
    except Exception as exc:  # noqa: BLE001 - 预取帧不可用时回退常规取数
        logger.debug("[NewListingPrior] 预取帧不可用，回退常规取数: %s", exc)
    return None


def prior_forecast(
    stock_code: str,
    *,
    lookback: int = 180,
    preset_df: Any = None,
) -> Dict[str, Any]:
    """按统计先验生成次日四价（仅限上市 1..19 个交易日的标的）。

    返回结构与 ``deterministic_forecast`` 对齐（``success`` / ``summary`` /
    ``as_of_date`` / ``next_trading_date``），额外给出 ``prior_meta`` 供上层标注来源。
    日线缺失、已够 20 根（应走兜底/引擎）、或统计产物缺失时返回 ``success=False``，
    由调用方保留原有失败原因，**不臆造价格**。
    """
    from src.services.kronos.deterministic import _load_service_helpers, _prepare_inputs

    try:
        helpers = _load_service_helpers()
    except Exception as exc:  # noqa: BLE001 - 依赖层异常按失败处理
        return {"success": False, "stock_code": stock_code, "error": str(exc)}

    preset_frame = _preset_anchor_frame(preset_df, stock_code)
    if preset_frame is not None:
        df, data_source, stock_name = preset_frame, "warehouse.duckdb", None
    else:
        df, data_source, stock_name = _prepare_inputs(
            stock_code, lookback, helpers, preset_df=preset_df
        )
    if df is None or df.empty:
        return {
            "success": False,
            "stock_code": stock_code,
            "error": f"无法获取 {stock_code} 的历史数据（新股统计先验）",
        }
    age = int(len(df))
    if age < MIN_AGE or age > MAX_AGE:
        return {
            "success": False,
            "stock_code": stock_code,
            "error": (
                f"该股已有 {age} 个交易日日线，不在新股统计先验适用范围"
                f"（{MIN_AGE}~{MAX_AGE} 根）"
            ),
        }

    board = board_of(stock_code)
    prior = lookup_prior(stock_code, board, age)
    if not prior:
        return {
            "success": False,
            "stock_code": stock_code,
            "error": "新股统计先验产物缺失或该板块没有任何样本（请先运行 scripts/build_new_listing_cohort_stats.py）",
        }

    anchor_close = float(df["close"].iloc[-1])
    if anchor_close <= 0:
        return {"success": False, "stock_code": stock_code, "error": "锚点收盘价非法，无法生成先验"}

    med = prior["medians"]
    open_px = anchor_close * (1.0 + float(med["gap"]))
    close_px = anchor_close * (1.0 + float(med["close_ret"]))
    body_high = max(open_px, close_px)
    body_low = min(open_px, close_px)
    high_px = body_high * (1.0 + float(med["high_excess"]))
    low_px = body_low * (1.0 - float(med["low_excess"]))
    if min(open_px, high_px, low_px, close_px) <= 0:
        return {"success": False, "stock_code": stock_code, "error": "先验四价出现非正价格，已拒绝输出"}

    confidence = _confidence_for(prior["n"])
    reason = (
        f"上市第 {age} 个交易日（不足 30 日），按 {_board_label(board)} 同阶段 {prior['n']} 个"
        f"历史样本的次日分布中位数外推（层级 {prior['level']}）；仅供观察，不构成交易依据。"
    )
    summary: Dict[str, Any] = {
        "last_close": round(anchor_close, 4),
        "next_day_open": round(open_px, 4),
        "next_day_high": round(high_px, 4),
        "next_day_low": round(low_px, 4),
        "next_day_close": round(close_px, 4),
        # 诚实口径：先验值就是展示值本身，不存在「模型原始价」，两者同源。
        "next_day_raw_open": round(open_px, 4),
        "next_day_raw_high": round(high_px, 4),
        "next_day_raw_low": round(low_px, 4),
        "next_day_raw_close": round(close_px, 4),
        "next_day_change_pct": round((close_px / anchor_close - 1.0) * 100.0, 2),
        "next_day_range_low": round(low_px, 4),
        "next_day_range_high": round(high_px, 4),
        "next_day_confidence": confidence,
        "next_day_direction": "range",
        "next_day_action": "watch",
        "next_day_action_label": "仅观察",
        "next_day_action_reason": reason,
        "next_day_prior_sample": prior["n"],
        "data_source": data_source,
    }

    anchor_ts = df["timestamps"].iloc[-1]
    market = helpers["market"](stock_code)
    timestamps = helpers["timestamps"](anchor_ts, 1, market=market)
    target = (
        timestamps[0].strftime("%Y-%m-%d")
        if len(timestamps) > 0 and hasattr(timestamps[0], "strftime")
        else None
    )
    return {
        "success": True,
        "stock_code": stock_code,
        "stock_name": stock_name or stock_code,
        "model_type": SOURCE_TAG,
        "engine_tier": ENGINE_TIER,
        "degraded_reason": reason,
        "summary": summary,
        "as_of_date": anchor_ts.strftime("%Y-%m-%d") if hasattr(anchor_ts, "strftime") else str(anchor_ts)[:10],
        "next_trading_date": target,
        "prior_meta": {
            "board": board,
            "age": age,
            "sample": prior["n"],
            "level": prior["level"],
            "window": prior.get("window") or {},
            "version": SOURCE_TAG,
        },
    }
