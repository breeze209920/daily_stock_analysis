# -*- coding: utf-8 -*-
"""全市场量化雷达服务。

以本地 ``warehouse.duckdb`` 的全市场日线为底座，训练横截面逻辑回归模型，
预测每只股票下一交易日收盘上涨概率，并生成隔日交易价值、涨幅、成交量和振幅榜。

设计目标：
- 全市场数千只股票一次向量化计算，不逐股请求外部行情；
- 结果写入本地 JSON 快照，页面读取快照而不是阻塞在模型计算；
- 开盘前可调度预计算，API 也支持按需刷新和强制重算；
- 仓库不可用时降级到 AkShare 全市场实时快照，保持页面可用。
"""

from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
from collections import Counter
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import numpy as np
import pandas as pd

from src.utils.duckdb_read import open_duckdb_readonly

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_WAREHOUSE_PATH = ROOT / "data" / "warehouse.duckdb"
DEFAULT_SNAPSHOT_DIR = ROOT / "data" / "market_quant"
DEFAULT_STOCK_INDEX_PATH = ROOT / "static" / "stocks.index.json"

MODEL_VERSION = "market-quant-cross-sectional-logit-v1"
DEFAULT_TOP_N = 5
MAX_TOP_N = 20
DEFAULT_RANK_POOL = 80
DEFAULT_TARGET_TOUCH_PCT = 1.0
DATA_STANDARD_VERSION = "market-data-standard-v1"
STRICT_FILTER_DEFAULTS = {
    "min_amount": 100_000_000.0,
    "min_probability": 60.0,
    "min_expected_return": 0.20,
    "min_risk_reward": 1.50,
    "min_market_breadth": 0.35,
    "max_abs_change": 7.0,
    "max_amplitude": 8.0,
    "min_turnover": 0.30,
    "max_turnover": 15.0,
    "min_volume_ratio": 0.60,
    "max_volume_ratio": 3.50,
    "min_quality_score": 80.0,
}

FEATURE_KEYS = (
    "pct_chg",
    "ma5_bias",
    "ma10_bias",
    "ma20_bias",
    "ma5_ma20_spread",
    "volume_ratio",
    "turnover_rate",
    "amplitude_pct",
    "close_position",
    "return_3d",
    "return_5d",
    "volatility_20d",
    "log_amount",
    "market_breadth",
)

FEATURE_LABELS = {
    "pct_chg": "当日涨跌",
    "ma5_bias": "MA5 偏离",
    "ma10_bias": "MA10 偏离",
    "ma20_bias": "MA20 偏离",
    "ma5_ma20_spread": "短均线趋势",
    "volume_ratio": "量比",
    "turnover_rate": "换手率",
    "amplitude_pct": "振幅",
    "close_position": "收盘位置",
    "return_3d": "3 日动量",
    "return_5d": "5 日动量",
    "volatility_20d": "20 日波动",
    "log_amount": "成交额规模",
    "market_breadth": "市场宽度",
}

_CACHE_LOCK = threading.Condition(threading.RLock())
_MEMORY_CACHE: Optional[Dict[str, Any]] = None
_REFRESHING = False
_REFRESH_STAGE = "idle"


def _env_int(name: str, default: int, *, low: int, high: int) -> int:
    try:
        value = int(os.getenv(name, str(default)) or default)
    except (TypeError, ValueError):
        value = default
    return max(low, min(high, value))


def _env_float(name: str, default: float, *, low: float, high: float) -> float:
    try:
        value = float(os.getenv(name, str(default)) or default)
    except (TypeError, ValueError):
        value = default
    return max(low, min(high, value))


def _resolve_path(value: str | Path, default: Path) -> Path:
    raw = os.getenv(str(value), "") if isinstance(value, str) else ""
    path = Path(raw) if raw else default
    return path if path.is_absolute() else ROOT / path


def _snapshot_dir() -> Path:
    return _resolve_path("MARKET_QUANT_SNAPSHOT_DIR", DEFAULT_SNAPSHOT_DIR)


def _warehouse_path() -> Path:
    return _resolve_path("MARKET_QUANT_WAREHOUSE_PATH", DEFAULT_WAREHOUSE_PATH)


def _stock_index_path() -> Path:
    return _resolve_path("MARKET_QUANT_STOCK_INDEX_PATH", DEFAULT_STOCK_INDEX_PATH)


def _safe_float(value: Any, default: float = 0.0) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    return out if math.isfinite(out) else default


def _round(value: Any, digits: int = 4) -> Optional[float]:
    parsed = _safe_float(value, float("nan"))
    if not math.isfinite(parsed):
        return None
    return round(parsed, digits)


@lru_cache(maxsize=4)
def _load_stock_names(index_path: str) -> Dict[str, str]:
    """加载静态 A 股代码名称表；失败时以代码作为名称。"""
    try:
        with open(index_path, "r", encoding="utf-8") as handle:
            rows = json.load(handle)
        names: Dict[str, str] = {}
        for item in rows:
            if not isinstance(item, (list, tuple)) or len(item) < 8:
                continue
            code = str(item[1] or "").strip()
            name = str(item[2] or "").strip()
            # 名称表需同时收录北交所：索引里北交所条目的 market 已是 "BSE"，只看 "CN"
            # 会让北交所名称退化为裸码，进而使名称型 ST/退市过滤（"ST"/"退" 前缀）失效。
            if code and str(item[6]) in ("CN", "BSE") and str(item[7]) == "stock":
                names[code] = name or code
        return names
    except Exception as exc:  # noqa: BLE001 - 名称表失败不影响主链路
        logger.warning("[MarketQuant] 股票名称表加载失败: %s", exc)
        return {}


def _is_a_share_code(code: str) -> bool:
    value = str(code or "").strip()
    if value.endswith((".SH", ".SZ", ".BJ")):
        value = value.split(".", 1)[0]
    return (
        len(value) == 6
        and value.isdigit()
        and value.startswith(("00", "30", "60", "68", "4", "8", "92"))
    )


def _normalize_code(code: str) -> str:
    # 审计 M10：委托数据源层宽松剥离原语。A 股输入域内（'600519'/'600519.SH'/
    # 'SH600519' 等）与原实现输出完全等价（等价性矩阵已实证并固化在
    # tests/test_stock_code_normalization_compare.py），差异仅在 A 股域外的
    # 边缘形态（.SS/JP/KR/TW 尾缀），量化快照输入域不涉及。
    from data_provider.base import normalize_stock_code as _strip_exchange

    return _strip_exchange(str(code or "").strip().upper())


def _next_trading_day(after: date, max_steps: int = 12) -> date:
    try:
        from src.core.trading_calendar import is_market_open

        cursor = after + timedelta(days=1)
        for _ in range(max_steps):
            if is_market_open("cn", cursor):
                return cursor
            cursor += timedelta(days=1)
    except Exception:  # noqa: BLE001 - 日历异常时仅按工作日推算
        cursor = after + timedelta(days=1)
        while cursor.weekday() >= 5:
            cursor += timedelta(days=1)
        return cursor
    return after + timedelta(days=1)


def _sigmoid(values: np.ndarray) -> np.ndarray:
    clipped = np.clip(values, -30.0, 30.0)
    return 1.0 / (1.0 + np.exp(-clipped))


def _fit_logistic(
    features: np.ndarray,
    labels: np.ndarray,
    *,
    epochs: int = 140,
    learning_rate: float = 0.10,
    l2: float = 0.002,
) -> np.ndarray:
    """轻量 L2 逻辑回归；样本量上限由调用方控制。"""
    if features.size == 0 or labels.size == 0:
        return np.zeros(features.shape[1] + 1, dtype=np.float64)
    x = np.column_stack([np.ones(len(features), dtype=np.float64), features])
    weights = np.zeros(x.shape[1], dtype=np.float64)
    count = max(1, len(x))
    for _ in range(epochs):
        probs = _sigmoid(x @ weights)
        gradient = (x.T @ (probs - labels)) / count
        gradient[1:] += l2 * weights[1:]
        weights -= learning_rate * gradient
    return weights


def _fit_ridge(features: np.ndarray, targets: np.ndarray, *, alpha: float = 12.0) -> np.ndarray:
    """闭式岭回归，用于估计次日收盘期望收益。"""
    if features.size == 0 or targets.size == 0:
        return np.zeros(features.shape[1] + 1, dtype=np.float64)
    x = np.column_stack([np.ones(len(features), dtype=np.float64), features])
    identity = np.eye(x.shape[1], dtype=np.float64)
    identity[0, 0] = 0.0
    return np.linalg.solve(x.T @ x + alpha * identity, x.T @ targets)


def _prepare_matrix(
    frame: pd.DataFrame,
    *,
    medians: Optional[pd.Series] = None,
    lower: Optional[pd.Series] = None,
    upper: Optional[pd.Series] = None,
    means: Optional[pd.Series] = None,
    stds: Optional[pd.Series] = None,
) -> Tuple[np.ndarray, Dict[str, Any]]:
    raw = frame.loc[:, FEATURE_KEYS].apply(pd.to_numeric, errors="coerce")
    if medians is None:
        medians = raw.median(numeric_only=True).fillna(0.0)
    if lower is None:
        lower = raw.quantile(0.01).fillna(0.0)
    if upper is None:
        upper = raw.quantile(0.99).fillna(0.0)
    if means is None or stds is None:
        means = raw.mean(numeric_only=True).fillna(0.0)
        stds = raw.std(numeric_only=True).replace(0, 1.0).fillna(1.0)
    clipped = raw.clip(lower=lower, upper=upper, axis=1).fillna(medians)
    scaled = ((clipped - means) / stds.replace(0, 1.0)).fillna(0.0)
    return scaled.to_numpy(dtype=np.float64), {
        "medians": medians,
        "lower": lower,
        "upper": upper,
        "means": means,
        "stds": stds,
    }


def _load_warehouse_history(warehouse_path: Path, lookback_days: int) -> Tuple[pd.DataFrame, date]:

    connection = open_duckdb_readonly(str(warehouse_path))
    try:
        recent_coverage = connection.execute(
            """
            SELECT trade_date, COUNT(*) AS row_count
            FROM daily_bars
            WHERE regexp_matches(code, '^(00|30|60|68|4|8|92)')
            GROUP BY trade_date
            ORDER BY trade_date DESC
            LIMIT 30
            """
        ).fetchall()
        if not recent_coverage:
            raise ValueError("warehouse daily_bars 为空")
        max_coverage = max(int(item[1] or 0) for item in recent_coverage)
        coverage_floor = max(1, int(max_coverage * 0.8))
        latest_date = next(
            (
                item[0]
                for item in recent_coverage
                if int(item[1] or 0) >= coverage_floor
            ),
            recent_coverage[0][0],
        )
        start_date = latest_date - timedelta(days=max(90, lookback_days * 2))
        columns = {
            str(row[0])
            for row in connection.execute("DESCRIBE daily_bars").fetchall()
        }
        turnover_expr = "turnover_rate" if "turnover_rate" in columns else "NULL::DOUBLE AS turnover_rate"
        query = f"""
            SELECT code, trade_date, open, high, low, close, volume, amount,
                   pct_chg, ma5, ma10, ma20, volume_ratio, {turnover_expr}
            FROM daily_bars
            WHERE trade_date >= ?
              AND trade_date <= ?
              AND regexp_matches(code, '^(00|30|60|68|4|8|92)')
            ORDER BY code, trade_date
        """
        frame = connection.execute(query, [start_date, latest_date]).df()
    finally:
        connection.close()
    if frame is None or frame.empty:
        raise ValueError("warehouse 无可用 A 股日线")
    return frame, latest_date


def _compute_derived_features(frame: pd.DataFrame) -> pd.DataFrame:
    data = frame.copy()
    data["code"] = data["code"].map(_normalize_code)
    data = data[data["code"].map(_is_a_share_code)]
    data["trade_date"] = pd.to_datetime(data["trade_date"])
    numeric_columns = [
        "open", "high", "low", "close", "volume", "amount", "pct_chg",
        "ma5", "ma10", "ma20", "volume_ratio", "turnover_rate",
    ]
    for column in numeric_columns:
        if column not in data.columns:
            data[column] = np.nan
        data[column] = pd.to_numeric(data[column], errors="coerce")
    data = data.replace([np.inf, -np.inf], np.nan).sort_values(["code", "trade_date"])

    grouped = data.groupby("code", sort=False)
    data["prev_close"] = grouped["close"].shift(1)
    data["next_close"] = grouped["close"].shift(-1)
    data["next_return_pct"] = (data["next_close"] / data["close"] - 1.0) * 100.0
    data["next_high"] = grouped["high"].shift(-1)
    data["next_low"] = grouped["low"].shift(-1)
    data["next_high_return_pct"] = (data["next_high"] / data["close"] - 1.0) * 100.0
    data["next_low_return_pct"] = (data["next_low"] / data["close"] - 1.0) * 100.0
    data["return_1d"] = grouped["close"].pct_change() * 100.0
    data["return_3d"] = (data["close"] / grouped["close"].shift(3) - 1.0) * 100.0
    data["return_5d"] = (data["close"] / grouped["close"].shift(5) - 1.0) * 100.0
    data["volatility_20d"] = (
        grouped["return_1d"].transform(
            lambda series: series.rolling(20, min_periods=10).std() * math.sqrt(252.0)
        )
    )

    data["ma5"] = data["ma5"].where(data["ma5"] > 0)
    data["ma10"] = data["ma10"].where(data["ma10"] > 0)
    data["ma20"] = data["ma20"].where(data["ma20"] > 0)
    data["ma5"] = data["ma5"].fillna(
        grouped["close"].transform(lambda series: series.rolling(5, min_periods=3).mean())
    )
    data["ma10"] = data["ma10"].fillna(
        grouped["close"].transform(lambda series: series.rolling(10, min_periods=5).mean())
    )
    data["ma20"] = data["ma20"].fillna(
        grouped["close"].transform(lambda series: series.rolling(20, min_periods=10).mean())
    )

    calculated_volume_ratio = data["volume"] / grouped["volume"].transform(
        lambda series: series.shift(1).rolling(5, min_periods=3).mean()
    ).replace(0, np.nan)
    data["volume_ratio"] = data["volume_ratio"].where(data["volume_ratio"] > 0)
    data["volume_ratio"] = data["volume_ratio"].fillna(calculated_volume_ratio)
    shifted_turnover = (
        data["turnover_rate"].notna()
        & data["volume_ratio"].notna()
        & np.isclose(data["turnover_rate"], data["volume_ratio"], rtol=0.0, atol=1e-9)
    )
    data.loc[shifted_turnover, "turnover_rate"] = np.nan

    prev_close = data["prev_close"].replace(0, np.nan)
    data["pct_chg"] = data["pct_chg"].where(data["pct_chg"].notna())
    data["pct_chg"] = data["pct_chg"].fillna((data["close"] / prev_close - 1.0) * 100.0)
    data["amplitude_pct"] = ((data["high"] - data["low"]) / prev_close * 100.0).fillna(0.0)
    data["close_position"] = (
        (data["close"] - data["low"]) / (data["high"] - data["low"]).replace(0, np.nan)
    ).fillna(0.5)
    data["ma5_bias"] = (data["close"] / data["ma5"].replace(0, np.nan) - 1.0) * 100.0
    data["ma10_bias"] = (data["close"] / data["ma10"].replace(0, np.nan) - 1.0) * 100.0
    data["ma20_bias"] = (data["close"] / data["ma20"].replace(0, np.nan) - 1.0) * 100.0
    data["ma5_ma20_spread"] = (
        data["ma5"] / data["ma20"].replace(0, np.nan) - 1.0
    ) * 100.0
    data["log_amount"] = np.log10(data["amount"].clip(lower=1.0).fillna(1.0))
    data["history_count"] = grouped["close"].transform("count")

    breadth = (
        data.groupby("trade_date", sort=False)
        .agg(
            breadth_up_count=("pct_chg", lambda values: int((values > 0).sum())),
            breadth_down_count=("pct_chg", lambda values: int((values < 0).sum())),
            breadth_flat_count=("pct_chg", lambda values: int((values == 0).sum())),
            breadth_avg_change_pct=("pct_chg", "mean"),
            breadth_total_amount=("amount", "sum"),
        )
        .reset_index()
    )
    breadth["breadth_up_ratio"] = breadth["breadth_up_count"] / (
        breadth["breadth_up_count"] + breadth["breadth_down_count"]
    ).replace(0, np.nan)
    data = data.merge(
        breadth[["trade_date", "breadth_up_ratio"]],
        on="trade_date",
        how="left",
    )
    data["market_breadth"] = data["breadth_up_ratio"].fillna(0.5)
    return data, breadth


def _prediction_reasons(
    contributions: Dict[str, float],
    *,
    row: pd.Series,
    max_items: int = 3,
) -> List[str]:
    ordered = sorted(contributions.items(), key=lambda item: item[1], reverse=True)
    reasons: List[str] = []
    for key, contribution in ordered:
        if contribution <= 0.02:
            continue
        if key == "ma5_bias":
            text = "股价位于 MA5 上方" if row.get("ma5_bias", 0) >= 0 else "MA5 支撑修复"
        elif key == "ma5_ma20_spread":
            text = "短期均线保持多头" if row.get("ma5_ma20_spread", 0) >= 0 else "均线收敛"
        elif key == "volume_ratio":
            text = f"量比 {row.get('volume_ratio', 0):.2f}"
        elif key == "turnover_rate":
            text = f"换手率 {row.get('turnover_rate', 0):.2f}%"
        elif key == "close_position":
            text = f"收盘位置 {row.get('close_position', 0.5) * 100:.0f}%"
        elif key == "return_3d":
            text = f"3 日动量 {row.get('return_3d', 0):+.2f}%"
        elif key == "return_5d":
            text = f"5 日动量 {row.get('return_5d', 0):+.2f}%"
        elif key == "market_breadth":
            text = f"市场上涨宽度 {row.get('market_breadth', 0) * 100:.0f}%"
        else:
            text = FEATURE_LABELS.get(key, key)
        reasons.append(text)
        if len(reasons) >= max_items:
            break
    if not reasons:
        reasons.append("模型综合评分靠前")
    return reasons


def _risk_level(row: pd.Series, name: str) -> str:
    amount = _safe_float(row.get("amount"), 0.0)
    volatility = _safe_float(row.get("volatility_20d"), 0.0)
    amplitude = _safe_float(row.get("amplitude_pct"), 0.0)
    change = _safe_float(row.get("pct_chg"), 0.0)
    # 涨跌幅 / 振幅阈值按板块日涨跌幅上限等比缩放（主板 12 / 创业板·科创板 18 / 北交所 24，
    # 与 _daily_risk_cap 同源）：否则北交所 ±30% 的正常波动会被固定阈值一律判成高风险。
    scale = _daily_risk_cap(str(row.get("code") or "")) / 12.0
    if (
        name.startswith(("*ST", "ST", "退"))
        or amount < 30_000_000
        or volatility >= 8.0
        or amplitude >= 12.0 * scale
        or change >= 9.5 * scale
    ):
        return "高"
    if amount < 100_000_000 or volatility >= 5.0 or amplitude >= 8.0 * scale:
        return "中"
    return "低"


def _daily_risk_cap(code: str) -> float:
    value = _normalize_code(code)
    if value.startswith(("30", "68")):
        return 18.0
    if value.startswith(("4", "8", "92")):
        return 24.0
    return 12.0


def _strict_filter_config() -> Dict[str, float]:
    """Load the strict opportunity thresholds without mutating global config."""
    return {
        "min_amount": _env_float(
            "MARKET_QUANT_STRICT_MIN_AMOUNT",
            STRICT_FILTER_DEFAULTS["min_amount"],
            low=10_000_000.0,
            high=5_000_000_000.0,
        ),
        "min_probability": _env_float(
            "MARKET_QUANT_STRICT_MIN_PROBABILITY",
            STRICT_FILTER_DEFAULTS["min_probability"],
            low=50.0,
            high=95.0,
        ),
        "min_expected_return": _env_float(
            "MARKET_QUANT_STRICT_MIN_EXPECTED_RETURN",
            STRICT_FILTER_DEFAULTS["min_expected_return"],
            low=-1.0,
            high=5.0,
        ),
        "min_risk_reward": _env_float(
            "MARKET_QUANT_STRICT_MIN_RISK_REWARD",
            STRICT_FILTER_DEFAULTS["min_risk_reward"],
            low=0.5,
            high=5.0,
        ),
        "min_market_breadth": _env_float(
            "MARKET_QUANT_STRICT_MIN_MARKET_BREADTH",
            STRICT_FILTER_DEFAULTS["min_market_breadth"],
            low=0.0,
            high=1.0,
        ),
        "max_abs_change": _env_float(
            "MARKET_QUANT_STRICT_MAX_ABS_CHANGE",
            STRICT_FILTER_DEFAULTS["max_abs_change"],
            low=2.0,
            high=10.0,
        ),
        "max_amplitude": _env_float(
            "MARKET_QUANT_STRICT_MAX_AMPLITUDE",
            STRICT_FILTER_DEFAULTS["max_amplitude"],
            low=2.0,
            high=20.0,
        ),
        "min_turnover": _env_float(
            "MARKET_QUANT_STRICT_MIN_TURNOVER",
            STRICT_FILTER_DEFAULTS["min_turnover"],
            low=0.0,
            high=5.0,
        ),
        "max_turnover": _env_float(
            "MARKET_QUANT_STRICT_MAX_TURNOVER",
            STRICT_FILTER_DEFAULTS["max_turnover"],
            low=3.0,
            high=40.0,
        ),
        "min_volume_ratio": _env_float(
            "MARKET_QUANT_STRICT_MIN_VOLUME_RATIO",
            STRICT_FILTER_DEFAULTS["min_volume_ratio"],
            low=0.1,
            high=2.0,
        ),
        "max_volume_ratio": _env_float(
            "MARKET_QUANT_STRICT_MAX_VOLUME_RATIO",
            STRICT_FILTER_DEFAULTS["max_volume_ratio"],
            low=1.0,
            high=10.0,
        ),
        "min_quality_score": _env_float(
            "MARKET_QUANT_STRICT_MIN_QUALITY_SCORE",
            STRICT_FILTER_DEFAULTS["min_quality_score"],
            low=50.0,
            high=100.0,
        ),
    }


def _attach_data_quality(
    latest: pd.DataFrame,
    *,
    latest_date: date,
    min_history_days: int,
) -> pd.DataFrame:
    """Attach a field-level quality score and explicit missing-field list."""
    data = latest.copy()
    turnover = pd.to_numeric(data.get("turnover_rate"), errors="coerce")
    volume_ratio = pd.to_numeric(data.get("volume_ratio"), errors="coerce")
    shifted_turnover = (
        turnover.notna()
        & volume_ratio.notna()
        & np.isclose(turnover, volume_ratio, rtol=0.0, atol=1e-9)
    )
    data.loc[shifted_turnover, "turnover_rate"] = np.nan
    quality_scores: List[float] = []
    quality_statuses: List[str] = []
    missing_fields: List[List[str]] = []
    for _, row in data.iterrows():
        score = 0.0
        missing: List[str] = []
        parsed_row_date = pd.to_datetime(row.get("trade_date"), errors="coerce")
        row_date = latest_date if pd.isna(parsed_row_date) else parsed_row_date.date()
        row_lag_days = max(0, (latest_date - row_date).days)

        price_fields = ("open", "high", "low", "close")
        if all(_safe_float(row.get(field), float("nan")) > 0 for field in price_fields):
            score += 20.0
        else:
            missing.extend(field for field in price_fields if _safe_float(row.get(field)) <= 0)

        if _safe_float(row.get("volume")) > 0 and _safe_float(row.get("amount")) > 0:
            score += 20.0
        else:
            missing.extend(field for field in ("volume", "amount") if _safe_float(row.get(field)) <= 0)

        trading_fields = ("turnover_rate", "volume_ratio")
        present_trading = [field for field in trading_fields if _safe_float(row.get(field), float("nan")) > 0]
        score += lenscore if (lenscore := 5.0 * len(present_trading)) else 0.0
        missing.extend(field for field in trading_fields if field not in present_trading)

        ma_fields = ("ma5", "ma10", "ma20")
        present_ma = [field for field in ma_fields if _safe_float(row.get(field), float("nan")) > 0]
        score += 5.0 * len(present_ma)
        missing.extend(field for field in ma_fields if field not in present_ma)

        history_count = int(_safe_float(row.get("history_count"), 0.0))
        if history_count >= max(60, min_history_days):
            score += 15.0
        elif history_count >= min_history_days:
            score += 8.0
        else:
            missing.append("history_count")

        freshness_days = max(0, (date.today() - latest_date).days) + row_lag_days
        if freshness_days <= 1:
            score += 15.0
        elif freshness_days <= 3:
            score += 9.0
        else:
            missing.append("freshness")

        quality_scores.append(round(score, 1))
        quality_statuses.append(
            "fail"
            if row_lag_days > 0
            else "pass"
            if score >= 80.0
            else "watch"
            if score >= 65.0
            else "fail"
        )
        missing_fields.append(sorted(set(missing)))

    data["data_quality_score"] = quality_scores
    data["data_quality_status"] = quality_statuses
    data["missing_fields"] = missing_fields
    return data


def _apply_opportunity_standard(
    latest: pd.DataFrame,
    *,
    latest_date: date,
    min_history_days: int,
    filters: Optional[Dict[str, float]] = None,
) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    """Apply the shared strict opportunity and data-quality standard."""
    config = dict(STRICT_FILTER_DEFAULTS)
    config.update(filters or {})
    data = _attach_data_quality(
        latest,
        latest_date=latest_date,
        min_history_days=min_history_days,
    )

    series = lambda name, default=0.0: pd.to_numeric(  # noqa: E731
        data.get(name, pd.Series(default, index=data.index)),
        errors="coerce",
    ).fillna(default)
    names = data.get("name", pd.Series("", index=data.index)).fillna("").astype(str)
    amount = series("amount")
    probability = series("next_day_probability")
    expected_return = series("expected_return_pct")
    risk_reward = series("risk_reward_ratio")
    market_breadth = series("market_breadth", 0.5)
    change = series("pct_chg").abs()
    amplitude = series("amplitude_pct")
    turnover = series("turnover_rate")
    volume_ratio = series("volume_ratio")
    quality = series("data_quality_score")
    trend_score = series("trend_score", 50.0)
    support_score = series("support_score", 50.0)
    history = series("history_count")
    trade_dates = pd.to_datetime(
        data.get("trade_date", pd.Series(latest_date, index=data.index)),
        errors="coerce",
    )
    row_lag_days = (pd.Timestamp(latest_date) - trade_dates).dt.days
    row_lag_days = row_lag_days.where(row_lag_days > 0, 0).fillna(0)

    checks = {
        "名称异常": names.str.startswith(("N", "C", "ST", "*ST", "退")),
        "成交额不足": amount < config["min_amount"],
        "历史样本不足": history < max(60, min_history_days),
        "概率不足": probability < config["min_probability"],
        "期望收益不足": expected_return < config["min_expected_return"],
        "盈亏比不足": risk_reward < config["min_risk_reward"],
        "市场宽度不足": market_breadth < config["min_market_breadth"],
        "当日波动过大": change > config["max_abs_change"],
        "振幅过大": amplitude > config["max_amplitude"],
        "换手率过低": turnover < config["min_turnover"],
        "换手率过高": turnover > config["max_turnover"],
        "量比过低": volume_ratio < config["min_volume_ratio"],
        "量比过高": volume_ratio > config["max_volume_ratio"],
        "数据质量不足": quality < config["min_quality_score"],
        "趋势评分不足": trend_score < 50.0,
        "支撑评分不足": support_score < 45.0,
        "数据过期": row_lag_days > 0,
    }
    strict_mask = pd.Series(True, index=data.index)
    for failed in checks.values():
        strict_mask &= ~failed.fillna(True)

    watch_mask = (
        ~names.str.startswith(("N", "C", "ST", "*ST", "退"))
        & (amount >= max(30_000_000.0, config["min_amount"] * 0.5))
        & (quality >= 65.0)
        & (probability >= max(52.0, config["min_probability"] - 8.0))
        & (expected_return >= config["min_expected_return"] - 0.5)
        & (risk_reward >= max(0.8, config["min_risk_reward"] - 0.3))
    )

    hard_filter_reasons: List[List[str]] = []
    entry_conditions: List[str] = []
    for index in data.index:
        reasons = [label for label, failed in checks.items() if bool(failed.get(index, False))]
        hard_filter_reasons.append(reasons)
        if bool(strict_mask.get(index, False)):
            entry_conditions.append("回踩 MA5 或核心支撑附近，分 2-3 批入场")
        elif bool(watch_mask.get(index, False)):
            entry_conditions.append("等待放量站稳 MA5，并确认资金流不再转弱")
        else:
            entry_conditions.append("不满足严格机会条件，继续观察")

    data["strict_opportunity"] = strict_mask
    data["opportunity_grade"] = np.select(
        [strict_mask, watch_mask],
        ["A严格机会", "B备选观察"],
        default="C不入选",
    )
    data["hard_filter_reasons"] = hard_filter_reasons
    data["entry_ready"] = strict_mask
    data["entry_condition"] = entry_conditions
    data["holding_horizon"] = "1-3个交易日"
    data["action"] = np.select(
        [strict_mask, watch_mask],
        ["严格入选", "备选观察"],
        default="不入选",
    )

    rejected = Counter(
        reason
        for reasons in hard_filter_reasons
        for reason in reasons
    )
    quality_pass = int((data["data_quality_status"] == "pass").sum())
    strict_count = int(strict_mask.sum())
    return data, {
        "version": DATA_STANDARD_VERSION,
        "as_of": latest_date.strftime("%Y-%m-%d"),
        "freshness_days": max(0, (date.today() - latest_date).days),
        "universe_size": int(len(data)),
        "quality_pass_count": quality_pass,
        "quality_pass_ratio_pct": round(quality_pass / max(1, len(data)) * 100.0, 2),
        "strict_opportunity_count": strict_count,
        "strict_opportunity_ratio_pct": round(strict_count / max(1, len(data)) * 100.0, 3),
        "rejected_reasons": dict(rejected.most_common()),
        "required_fields": [
            "open", "high", "low", "close", "volume", "amount",
            "turnover_rate", "volume_ratio", "ma5", "ma10", "ma20",
        ],
        "filters": {key: round(float(value), 4) for key, value in config.items()},
    }


def _build_latest_records(
    data: pd.DataFrame,
    breadth: pd.DataFrame,
    *,
    min_history_days: int,
    max_training_samples: int,
    stock_names: Dict[str, str],
    target_touch_pct: float,
) -> Tuple[pd.DataFrame, Dict[str, Any]]:
    latest_rows = (
        data[data["history_count"] >= min_history_days]
        .sort_values(["code", "trade_date"])
        .groupby("code", as_index=False)
        .tail(1)
        .copy()
    )
    if latest_rows.empty:
        raise ValueError("没有满足最小历史长度的股票")

    training = data[data["next_high_return_pct"].notna()].copy()
    training = training[
        training["history_count"] >= min_history_days
    ].replace([np.inf, -np.inf], np.nan)
    training = training.dropna(subset=["next_high_return_pct", "next_low_return_pct"])
    if len(training) > max_training_samples:
        training = training.sample(n=max_training_samples, random_state=42)
    if len(training) < 500:
        raise ValueError("可用于训练的历史样本不足")

    matrix, scaler = _prepare_matrix(training)
    labels = (
        training["next_high_return_pct"].to_numpy(dtype=np.float64) >= target_touch_pct
    ).astype(np.float64)
    weights = _fit_logistic(matrix, labels)
    upside_ridge = _fit_ridge(
        matrix,
        training["next_high_return_pct"].clip(0.0, 15.0).to_numpy(dtype=np.float64),
    )
    downside_ridge = _fit_ridge(
        matrix,
        training["next_low_return_pct"].clip(-15.0, 0.0).to_numpy(dtype=np.float64),
    )

    evaluation: Dict[str, Any] = {
        "samples": int(len(training)),
        "hit_accuracy": None,
        "brier_score": None,
    }
    unique_dates = np.sort(training["trade_date"].unique())
    if len(unique_dates) >= 30:
        holdout_start = unique_dates[-10]
        eval_fit = training[training["trade_date"] < holdout_start]
        eval_holdout = training[training["trade_date"] >= holdout_start]
        if len(eval_fit) >= 500 and len(eval_holdout) >= 100:
            eval_matrix, _ = _prepare_matrix(eval_fit)
            eval_weights = _fit_logistic(
                eval_matrix,
                (
                    eval_fit["next_high_return_pct"].to_numpy(dtype=np.float64)
                    >= target_touch_pct
                ).astype(np.float64),
            )
            holdout_matrix, _ = _prepare_matrix(
                eval_holdout,
                medians=scaler["medians"],
                lower=scaler["lower"],
                upper=scaler["upper"],
                means=scaler["means"],
                stds=scaler["stds"],
            )
            holdout_logits = np.column_stack(
                [np.ones(len(holdout_matrix)), holdout_matrix]
            ) @ eval_weights
            holdout_probs = _sigmoid(holdout_logits)
            holdout_labels = (
                eval_holdout["next_high_return_pct"].to_numpy(dtype=np.float64)
                >= target_touch_pct
            ).astype(np.float64)
            evaluation.update(
                {
                    "holdout_samples": int(len(eval_holdout)),
                    "hit_accuracy": round(
                        float(np.mean((holdout_probs >= 0.5) == (holdout_labels >= 0.5))),
                        4,
                    ),
                    "brier_score": round(
                        float(np.mean((holdout_probs - holdout_labels) ** 2)),
                        4,
                    ),
                    "holdout_positive_rate": round(float(holdout_labels.mean()), 4),
                }
            )

    latest_matrix, _ = _prepare_matrix(
        latest_rows,
        medians=scaler["medians"],
        lower=scaler["lower"],
        upper=scaler["upper"],
        means=scaler["means"],
        stds=scaler["stds"],
    )
    latest_augmented = np.column_stack([np.ones(len(latest_matrix)), latest_matrix])
    probabilities = np.clip(_sigmoid(latest_augmented @ weights), 0.02, 0.98)
    expected_upside = np.clip(latest_augmented @ upside_ridge, 0.0, 15.0)
    expected_downside = np.clip(-(latest_augmented @ downside_ridge), 0.0, 15.0)
    contributions = latest_matrix * weights[1:]

    latest_rows["next_day_probability"] = probabilities * 100.0
    latest_rows["confidence"] = np.clip(50.0 + np.abs(probabilities - 0.5) * 90.0, 50.0, 92.0)
    latest_rows["name"] = latest_rows["code"].map(lambda code: stock_names.get(code, code))

    amount_rank = latest_rows["amount"].rank(pct=True).fillna(0.5)
    probability_series = pd.Series(probabilities * 100.0, index=latest_rows.index)
    expected_upside_series = pd.Series(expected_upside, index=latest_rows.index)
    expected_downside_series = pd.Series(expected_downside, index=latest_rows.index)
    risk_caps = latest_rows["code"].map(_daily_risk_cap).astype(float)
    latest_rows["expected_upside_pct"] = np.clip(expected_upside_series, 0.3, risk_caps)
    latest_rows["expected_downside_pct"] = np.clip(expected_downside_series, 0.5, risk_caps)
    latest_rows["risk_reward_ratio"] = (
        latest_rows["expected_upside_pct"]
        / latest_rows["expected_downside_pct"].replace(0, np.nan)
    ).fillna(0.0)
    latest_rows["expected_return_pct"] = (
        probabilities * expected_upside_series
        - (1.0 - probabilities) * expected_downside_series
    )
    latest_rows["trend_score"] = np.clip(
        50.0
        + np.where(latest_rows["ma5_ma20_spread"] > 0, 12.0, -8.0)
        + np.where(latest_rows["ma5_bias"] > 0, 10.0, -6.0)
        + np.where(latest_rows["return_3d"] > 0, 8.0, -5.0),
        0.0,
        100.0,
    )
    latest_rows["support_score"] = np.clip(
        45.0
        + latest_rows["close_position"] * 35.0
        + np.where(latest_rows["ma5_bias"].between(-2.0, 3.0), 12.0, 0.0)
        - np.where(latest_rows["ma20_bias"] > 8.0, 15.0, 0.0),
        0.0,
        100.0,
    )
    liquidity_score = amount_rank * 100.0
    return_score = np.clip(50.0 + latest_rows["expected_return_pct"] * 24.0, 0.0, 100.0)
    rr_score = np.clip((latest_rows["risk_reward_ratio"] - 0.7) * 55.0, 0.0, 100.0)
    risk_penalty = (
        np.maximum(latest_rows["amplitude_pct"] - 7.0, 0.0) * 1.8
        + np.maximum(latest_rows["pct_chg"] - 7.0, 0.0) * 3.0
        + np.where(latest_rows["amount"] < 50_000_000, 8.0, 0.0)
        + np.where(latest_rows["name"].str.startswith(("*ST", "ST", "退")), 10.0, 0.0)
    )
    latest_rows["next_day_value_score"] = np.clip(
        probability_series * 0.45
        + return_score * 0.20
        + liquidity_score * 0.12
        + latest_rows["trend_score"] * 0.12
        + latest_rows["support_score"] * 0.07
        + rr_score * 0.04
        - risk_penalty,
        0.0,
        100.0,
    )
    latest_rows["risk_level"] = [
        _risk_level(row, str(row.get("name") or row.get("code") or ""))
        for _, row in latest_rows.iterrows()
    ]
    latest_rows["action"] = np.select(
        [
            (latest_rows["next_day_value_score"] >= 75.0)
            & (latest_rows["next_day_probability"] >= 58.0),
            latest_rows["next_day_value_score"] >= 65.0,
        ],
        ["重点候选", "关注"],
        default="观察",
    )
    latest_rows["reasons"] = [
        _prediction_reasons(
            {
                key: float(contributions[position, index])
                for index, key in enumerate(FEATURE_KEYS)
            },
            row=row,
        )
        for position, (_, row) in enumerate(latest_rows.iterrows())
    ]

    model_meta = {
        "version": MODEL_VERSION,
        "training_samples": int(len(training)),
        "feature_count": len(FEATURE_KEYS),
        "features": list(FEATURE_KEYS),
        "target": f"next_day_high_return_pct>={target_touch_pct:.2f}%",
        "target_touch_pct": round(float(target_touch_pct), 2),
        "evaluation": evaluation,
        "probability_baseline_pct": round(float(labels.mean() * 100.0), 2),
    }
    return latest_rows, model_meta


def _history_for_codes(data: pd.DataFrame, codes: Iterable[str], bars: int = 30) -> Dict[str, List[Dict[str, Any]]]:
    selected = data[data["code"].isin(set(codes))].sort_values(["code", "trade_date"])
    result: Dict[str, List[Dict[str, Any]]] = {}
    for code, group in selected.groupby("code", sort=False):
        tail = group.tail(bars)
        result[str(code)] = [
            {
                "date": row["trade_date"].strftime("%Y-%m-%d"),
                "open": _round(row.get("open")),
                "high": _round(row.get("high")),
                "low": _round(row.get("low")),
                "close": _round(row.get("close")),
                "volume": _round(row.get("volume"), 2),
                "amount": _round(row.get("amount"), 2),
                "change_pct": _round(row.get("pct_chg"), 2),
            }
            for _, row in tail.iterrows()
        ]
    return result


def _row_to_record(row: pd.Series, histories: Dict[str, List[Dict[str, Any]]]) -> Dict[str, Any]:
    code = str(row.get("code") or "")
    return {
        "code": code,
        "name": str(row.get("name") or code),
        "trade_date": row["trade_date"].strftime("%Y-%m-%d"),
        "open": _round(row.get("open")),
        "high": _round(row.get("high")),
        "low": _round(row.get("low")),
        "close": _round(row.get("close")),
        "prev_close": _round(row.get("prev_close")),
        "change_pct": _round(row.get("pct_chg"), 2),
        "amplitude_pct": _round(row.get("amplitude_pct"), 2),
        "volume": _round(row.get("volume"), 2),
        "amount": _round(row.get("amount"), 2),
        "amount_yi": _round(_safe_float(row.get("amount")) / 1e8, 3),
        "turnover_rate": _round(row.get("turnover_rate"), 2),
        "volume_ratio": _round(row.get("volume_ratio"), 2),
        "history_count": int(_safe_float(row.get("history_count"), 0.0)),
        "ma5": _round(row.get("ma5")),
        "ma10": _round(row.get("ma10")),
        "ma20": _round(row.get("ma20")),
        "next_day_probability_pct": _round(row.get("next_day_probability"), 2),
        "expected_return_pct": _round(row.get("expected_return_pct"), 2),
        "expected_upside_pct": _round(row.get("expected_upside_pct"), 2),
        "expected_downside_pct": _round(row.get("expected_downside_pct"), 2),
        "risk_reward_ratio": _round(row.get("risk_reward_ratio"), 2),
        "confidence": _round(row.get("confidence"), 1),
        "next_day_value_score": _round(row.get("next_day_value_score"), 1),
        "trend_score": _round(row.get("trend_score"), 1),
        "support_score": _round(row.get("support_score"), 1),
        "risk_level": str(row.get("risk_level") or "中"),
        "action": str(row.get("action") or "观察"),
        "strict_opportunity": bool(row.get("strict_opportunity")),
        "opportunity_grade": str(row.get("opportunity_grade") or "C不入选"),
        "entry_ready": bool(row.get("entry_ready")),
        "entry_condition": str(row.get("entry_condition") or "不满足严格机会条件，继续观察"),
        "holding_horizon": str(row.get("holding_horizon") or "1-3个交易日"),
        "data_quality_score": _round(row.get("data_quality_score"), 1),
        "data_quality_status": str(row.get("data_quality_status") or "fail"),
        "missing_fields": list(row.get("missing_fields") or []),
        "hard_filter_reasons": list(row.get("hard_filter_reasons") or []),
        "reasons": list(row.get("reasons") or []),
        "price_history": histories.get(code, []),
    }


def _market_summary(breadth: pd.DataFrame, latest_date: date) -> Dict[str, Any]:
    latest = breadth[breadth["trade_date"] == pd.Timestamp(latest_date)]
    if latest.empty:
        latest = breadth.tail(1)
    row = latest.iloc[-1] if not latest.empty else pd.Series(dtype="float64")
    up = int(row.get("breadth_up_count", 0) or 0)
    down = int(row.get("breadth_down_count", 0) or 0)
    flat = int(row.get("breadth_flat_count", 0) or 0)
    up_ratio = _safe_float(row.get("breadth_up_ratio"), 0.5)
    avg_change = _safe_float(row.get("breadth_avg_change_pct"), 0.0)
    total_amount = _safe_float(row.get("breadth_total_amount"), 0.0)
    score = 50.0 + (up_ratio - 0.5) * 90.0 + max(-18.0, min(18.0, avg_change * 9.0))
    score = max(0.0, min(100.0, score))
    if score >= 70:
        label = "情绪偏强"
    elif score >= 58:
        label = "情绪偏暖"
    elif score >= 45:
        label = "情绪中性"
    elif score >= 32:
        label = "情绪偏弱"
    else:
        label = "情绪低迷"

    series = []
    for _, item in breadth.tail(20).iterrows():
        series.append(
            {
                "date": item["trade_date"].strftime("%Y-%m-%d"),
                "up_count": int(item.get("breadth_up_count", 0) or 0),
                "down_count": int(item.get("breadth_down_count", 0) or 0),
                "up_ratio_pct": _round(_safe_float(item.get("breadth_up_ratio")) * 100.0, 2),
                "avg_change_pct": _round(item.get("breadth_avg_change_pct"), 2),
                "total_amount_yi": _round(_safe_float(item.get("breadth_total_amount")) / 1e8, 2),
            }
        )
    return {
        "trade_date": latest_date.strftime("%Y-%m-%d"),
        "up_count": up,
        "down_count": down,
        "flat_count": flat,
        "up_ratio_pct": _round(up_ratio * 100.0, 2),
        "avg_change_pct": _round(avg_change, 2),
        "total_amount_yi": _round(total_amount / 1e8, 2),
        "sentiment_score": _round(score, 1),
        "sentiment_label": label,
        "breadth_series": series,
    }


def _rank(
    latest: pd.DataFrame,
    history: pd.DataFrame,
    sort_column: str,
    *,
    ascending: bool = False,
    limit: int,
) -> List[Dict[str, Any]]:
    ordered = latest.sort_values(
        [sort_column, "amount"],
        ascending=[ascending, False],
        na_position="last",
    ).head(limit)
    histories = _history_for_codes(history, ordered["code"].tolist())
    return [_row_to_record(row, histories) for _, row in ordered.iterrows()]


def _prediction_eligible(latest: pd.DataFrame) -> pd.DataFrame:
    names = latest.get("name", pd.Series("", index=latest.index)).fillna("").astype(str)
    amount = pd.to_numeric(latest.get("amount"), errors="coerce").fillna(0.0)
    close = pd.to_numeric(latest.get("close"), errors="coerce").fillna(0.0)
    mask = (
        ~names.str.startswith(("N", "C", "ST", "*ST", "退"))
        & (amount >= 10_000_000)
        & (close > 0)
    )
    eligible = latest.loc[mask].copy()
    return eligible if not eligible.empty else latest


def _build_snapshot_from_warehouse(
    *,
    warehouse_path: Path,
    rank_pool: int,
    min_history_days: int,
    max_training_samples: int,
    lookback_days: int,
    target_touch_pct: float,
) -> Dict[str, Any]:
    frame, latest_date = _load_warehouse_history(warehouse_path, lookback_days)
    data, breadth = _compute_derived_features(frame)
    names = _load_stock_names(str(_stock_index_path()))
    latest, model_meta = _build_latest_records(
        data,
        breadth,
        min_history_days=min_history_days,
        max_training_samples=max_training_samples,
        stock_names=names,
        target_touch_pct=target_touch_pct,
    )
    latest, data_standard = _apply_opportunity_standard(
        latest,
        latest_date=latest_date,
        min_history_days=min_history_days,
        filters=_strict_filter_config(),
    )
    strict_latest = latest[latest["strict_opportunity"]].copy()
    rankings = {
        "strict_opportunity": _rank(
            strict_latest,
            data,
            "next_day_value_score",
            limit=rank_pool,
        ),
        "overnight_value": _rank(
            _prediction_eligible(latest),
            data,
            "next_day_value_score",
            limit=rank_pool,
        ),
        "next_day_probability": _rank(
            _prediction_eligible(latest),
            data,
            "next_day_probability",
            limit=rank_pool,
        ),
        "pct_change": _rank(latest, data, "pct_chg", limit=rank_pool),
        "volume": _rank(latest, data, "volume", limit=rank_pool),
        "amplitude": _rank(latest, data, "amplitude_pct", limit=rank_pool),
    }
    universe = [
        _row_to_record(row, {})
        for _, row in latest.sort_values("code").iterrows()
    ]
    return {
        "success": True,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "trade_date": latest_date.strftime("%Y-%m-%d"),
        "target_trade_date": _next_trading_day(latest_date).strftime("%Y-%m-%d"),
        "data_source": "warehouse.duckdb",
        "data_stale_days": max(0, (date.today() - latest_date).days),
        "universe_size": int(len(latest)),
        "model": model_meta,
        "data_standard": data_standard,
        "market": _market_summary(breadth, latest_date),
        "rankings": rankings,
        "universe": universe,
    }


def _fetch_with_timeout(fetcher: Any, timeout_seconds: float) -> Tuple[Optional[pd.DataFrame], Optional[str]]:
    result: Dict[str, Any] = {}
    finished = threading.Event()

    def worker() -> None:
        try:
            result["frame"] = fetcher()
        except Exception as exc:  # noqa: BLE001
            result["error"] = str(exc)
        finally:
            finished.set()

    thread = threading.Thread(target=worker, daemon=True, name="market-quant-live-fetch")
    thread.start()
    if not finished.wait(timeout=max(5.0, timeout_seconds)):
        return None, f"timeout>{timeout_seconds:.0f}s"
    if result.get("error"):
        return None, str(result["error"])
    frame = result.get("frame")
    if not isinstance(frame, pd.DataFrame):
        return None, "invalid_response"
    return frame, None


def _load_previous_complete_snapshot() -> Optional[Dict[str, Any]]:
    """Load the latest warehouse-backed snapshot before the live fallback."""
    today = date.today().isoformat()
    candidates = sorted(
        (
            path
            for path in _snapshot_dir().glob("*.json")
            if path.name != "latest.json" and path.stem < today
        ),
        reverse=True,
    )
    for path in candidates:
        try:
            snapshot = json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        if (
            snapshot.get("success")
            and snapshot.get("data_source") == "warehouse.duckdb"
            and snapshot.get("universe")
        ):
            return snapshot
    return None


def _load_warehouse_latest_metrics() -> Dict[str, Dict[str, float]]:
    """Load per-code history length and recent volume metrics without refreshing the warehouse."""
    path = _warehouse_path()
    if not path.is_file():
        return {}
    try:
        import duckdb  # noqa: F401 - probe only; open_duckdb_readonly performs the real import
    except ImportError:
        return {}

    connection = None
    try:
        connection = open_duckdb_readonly(str(path))
        rows = connection.execute(
            """
            WITH ranked AS (
                SELECT
                    code,
                    volume,
                    turnover_rate,
                    ROW_NUMBER() OVER (
                        PARTITION BY code
                        ORDER BY trade_date DESC
                    ) AS row_number
                FROM daily_bars
            )
            SELECT
                code,
                COUNT(*) AS history_count,
                AVG(
                    CASE
                        WHEN row_number <= 5 AND volume > 0 THEN volume
                    END
                ) AS avg_volume_5,
                MAX(
                    CASE
                        WHEN row_number = 1 THEN turnover_rate
                    END
                ) AS last_turnover_rate,
                MAX(
                    CASE
                        WHEN row_number = 1 THEN volume
                    END
                ) AS last_volume
            FROM ranked
            GROUP BY code
            """
        ).fetchall()
    except Exception as exc:  # noqa: BLE001 - quick snapshot must degrade gracefully
        logger.warning("[MarketQuant] 读取仓库快照辅助指标失败: %s", exc)
        return {}
    finally:
        if connection is not None:
            connection.close()

    return {
        _normalize_code(str(row[0])): {
            "history_count": int(row[1] or 0),
            "avg_volume_5": _safe_float(row[2]),
            "last_turnover_rate": _safe_float(row[3]),
            "last_volume": _safe_float(row[4]),
        }
        for row in rows
        if row and row[0]
    }


def _load_live_spot_snapshot(
    *,
    base_snapshot: Optional[Dict[str, Any]] = None,
) -> pd.DataFrame:
    import akshare as ak

    timeout_seconds = _env_float(
        "MARKET_QUANT_LIVE_FETCH_TIMEOUT_SECONDS",
        110.0,
        low=10.0,
        high=300.0,
    )
    source_map = {
        "akshare_em": ("stock_zh_a_spot_em", getattr(ak, "stock_zh_a_spot_em", None), 25.0),
        "akshare_sina": ("stock_zh_a_spot", getattr(ak, "stock_zh_a_spot", None), timeout_seconds),
    }
    source_order = [
        item.strip().lower()
        for item in os.getenv(
            "MARKET_QUANT_LIVE_SOURCE_ORDER",
            "akshare_sina,akshare_em",
        ).split(",")
        if item.strip()
    ]
    frame = None
    errors: List[str] = []
    for source_name in source_order:
        source = source_map.get(source_name)
        if source is None:
            continue
        label, fetcher, source_timeout = source
        if not callable(fetcher):
            continue
        candidate, error = _fetch_with_timeout(fetcher, source_timeout)
        if candidate is not None and not candidate.empty:
            frame = candidate
            break
        errors.append(f"{label}: {error or 'empty'}")
    if frame is None or frame.empty:
        raise ValueError("AkShare 全市场实时行情为空；" + " | ".join(errors))
    mapping = {
        "代码": "code",
        "名称": "name",
        "最新价": "close",
        "今开": "open",
        "最高": "high",
        "最低": "low",
        "昨收": "prev_close",
        "涨跌幅": "pct_chg",
        "成交量": "volume",
        "成交额": "amount",
        "换手率": "turnover_rate",
        "量比": "volume_ratio",
    }
    data = frame.rename(columns=mapping).copy()
    for column in mapping.values():
        if column not in data.columns:
            data[column] = np.nan
    data["code"] = data["code"].map(_normalize_code)
    data = data[data["code"].map(_is_a_share_code)]
    for column in ("open", "high", "low", "close", "prev_close", "pct_chg", "volume", "amount", "turnover_rate", "volume_ratio"):
        data[column] = pd.to_numeric(data[column], errors="coerce")
    data["prev_close"] = data["prev_close"].where(
        data["prev_close"] > 0,
        data["close"] / (1.0 + data["pct_chg"] / 100.0),
    )
    data["amplitude_pct"] = (
        (data["high"] - data["low"]) / data["prev_close"].replace(0, np.nan) * 100.0
    ).fillna(0.0)
    data["close_position"] = (
        (data["close"] - data["low"]) / (data["high"] - data["low"]).replace(0, np.nan)
    ).fillna(0.5)
    base_by_code: Dict[str, Dict[str, Any]] = {}
    if base_snapshot:
        base_by_code = {
            _normalize_code(str(item.get("code") or "")): item
            for item in base_snapshot.get("universe") or []
            if isinstance(item, dict) and item.get("code")
        }
    warehouse_metrics = _load_warehouse_latest_metrics() if base_by_code else {}

    merged_rows: List[Dict[str, Any]] = []
    for row in data.to_dict("records"):
        code = _normalize_code(str(row.get("code") or ""))
        old = base_by_code.get(code) or {}
        warehouse = warehouse_metrics.get(code) or {}
        close = _safe_float(row.get("close"))
        prev_close = _safe_float(row.get("prev_close"))
        volume = _safe_float(row.get("volume"))
        history = list(old.get("price_history") or [])

        def roll_ma(
            value: Any,
            window: int,
            close_value: float = close,
            prev_close_value: float = prev_close,
        ) -> float:
            previous_ma = _safe_float(value)
            if previous_ma <= 0 or close_value <= 0 or prev_close_value <= 0:
                return 0.0
            return (
                previous_ma * window
                - prev_close_value
                + close_value
            ) / window

        row["ma5"] = roll_ma(old.get("ma5"), 5)
        row["ma10"] = roll_ma(old.get("ma10"), 10)
        row["ma20"] = roll_ma(old.get("ma20"), 20)
        row["ma5_bias"] = ((close / row["ma5"] - 1.0) * 100.0) if row["ma5"] > 0 else 0.0
        row["ma10_bias"] = ((close / row["ma10"] - 1.0) * 100.0) if row["ma10"] > 0 else 0.0
        row["ma20_bias"] = ((close / row["ma20"] - 1.0) * 100.0) if row["ma20"] > 0 else 0.0
        row["ma5_ma20_spread"] = (
            ((row["ma5"] / row["ma20"] - 1.0) * 100.0)
            if row["ma5"] > 0 and row["ma20"] > 0
            else 0.0
        )
        historical_closes = [
            _safe_float(item.get("close"))
            for item in history
            if isinstance(item, dict) and _safe_float(item.get("close")) > 0
        ]
        row["return_3d"] = (
            (close / historical_closes[-3] - 1.0) * 100.0
            if close > 0 and len(historical_closes) >= 3
            else _safe_float(row.get("pct_chg"))
        )
        row["return_5d"] = (
            (close / historical_closes[-5] - 1.0) * 100.0
            if close > 0 and len(historical_closes) >= 5
            else _safe_float(row.get("pct_chg"))
        )
        if len(historical_closes) >= 3 and close > 0:
            close_series = np.asarray([*historical_closes[-20:], close], dtype=np.float64)
            returns = np.diff(close_series) / close_series[:-1]
            row["volatility_20d"] = float(np.std(returns) * 100.0)
        else:
            row["volatility_20d"] = float(row.get("amplitude_pct") or 0.0) * 0.35
        row["log_amount"] = math.log10(max(_safe_float(row.get("amount")), 1.0))
        row["history_count"] = max(
            int(_safe_float(old.get("history_count"), 0.0)),
            int(_safe_float(warehouse.get("history_count"), 0.0)),
            len(history),
        )

        # Sina's full-market spot endpoint omits turnover and volume ratio.
        # Reconstruct them from yesterday's complete snapshot and recent warehouse volume.
        if _safe_float(row.get("turnover_rate")) <= 0 and volume > 0:
            old_turnover = _safe_float(old.get("turnover_rate"))
            old_volume = _safe_float(old.get("volume"))
            warehouse_turnover = _safe_float(warehouse.get("last_turnover_rate"))
            warehouse_volume = _safe_float(warehouse.get("last_volume"))
            if old_turnover > 0 and old_volume > 0:
                row["turnover_rate"] = old_turnover * volume / old_volume
            elif warehouse_turnover > 0 and warehouse_volume > 0:
                row["turnover_rate"] = warehouse_turnover * volume / warehouse_volume
        if _safe_float(row.get("volume_ratio")) <= 0 and volume > 0:
            avg_volume_5 = _safe_float(warehouse.get("avg_volume_5"))
            if avg_volume_5 > 0:
                row["volume_ratio"] = volume / avg_volume_5

        row["_base_probability"] = old.get("next_day_probability_pct")
        row["_base_value_score"] = old.get("next_day_value_score")
        row["_base_expected_return"] = old.get("expected_return_pct")
        row["_base_upside"] = old.get("expected_upside_pct")
        row["_base_downside"] = old.get("expected_downside_pct")
        row["name"] = str(old.get("name") or row.get("name") or code)
        if close > 0:
            history.append(
                {
                    "date": date.today().isoformat(),
                    "open": _round(row.get("open")),
                    "high": _round(row.get("high")),
                    "low": _round(row.get("low")),
                    "close": _round(close),
                    "volume": _round(row.get("volume"), 2),
                    "amount": _round(row.get("amount"), 2),
                    "change_pct": _round(row.get("pct_chg"), 2),
                }
            )
        row["price_history"] = history[-30:]
        merged_rows.append(row)
    data = pd.DataFrame(merged_rows)
    breadth = 0.5
    data["market_breadth"] = breadth
    data["trade_date"] = pd.Timestamp(date.today())
    return data


def _build_snapshot_from_live_spot(*, rank_pool: int) -> Dict[str, Any]:
    base_snapshot = _load_previous_complete_snapshot()
    latest = _load_live_spot_snapshot(base_snapshot=base_snapshot)
    up_ratio = float((latest["pct_chg"] > 0).mean())
    latest["market_breadth"] = up_ratio
    logits = (
        -0.25
        + latest["pct_chg"].fillna(0.0) * 0.035
        + (latest["volume_ratio"].fillna(1.0) - 1.0) * 0.18
        + (latest["close_position"].fillna(0.5) - 0.5) * 1.3
        - latest["amplitude_pct"].fillna(0.0) * 0.015
        + (up_ratio - 0.5) * 0.8
    )
    latest["next_day_probability"] = _sigmoid(logits.to_numpy(dtype=np.float64)) * 100.0
    base_probability = pd.to_numeric(latest.get("_base_probability"), errors="coerce")
    latest["next_day_probability"] = np.where(
        base_probability.notna(),
        base_probability * 0.65 + latest["next_day_probability"] * 0.35,
        latest["next_day_probability"],
    )
    latest["expected_return_pct"] = (
        latest["pct_chg"].fillna(0.0) * 0.12
        + (latest["close_position"].fillna(0.5) - 0.5) * 1.1
    ).clip(-9.5, 9.5)
    latest["confidence"] = np.clip(
        50.0 + np.abs(latest["next_day_probability"] - 50.0) * 1.1,
        50.0,
        88.0,
    )
    latest["trend_score"] = np.clip(50.0 + latest["pct_chg"] * 3.0, 0.0, 100.0)
    latest["support_score"] = np.clip(35.0 + latest["close_position"] * 50.0, 0.0, 100.0)
    latest["expected_downside_pct"] = latest["amplitude_pct"] * 0.45
    latest["expected_upside_pct"] = np.maximum(
        latest["amplitude_pct"] * 0.55 + latest["pct_chg"].fillna(0.0) * 0.12,
        0.25,
    )
    latest["expected_return_pct"] = (
        latest["next_day_probability"] / 100.0 * latest["expected_upside_pct"]
        - (1.0 - latest["next_day_probability"] / 100.0) * latest["expected_downside_pct"]
    )
    base_return = pd.to_numeric(latest.get("_base_expected_return"), errors="coerce")
    latest["expected_return_pct"] = np.where(
        base_return.notna(),
        base_return * 0.65 + latest["expected_return_pct"] * 0.35,
        latest["expected_return_pct"],
    )
    base_upside = pd.to_numeric(latest.get("_base_upside"), errors="coerce")
    latest["expected_upside_pct"] = np.where(
        base_upside.notna(),
        base_upside * 0.65 + latest["expected_upside_pct"] * 0.35,
        latest["expected_upside_pct"],
    )
    base_downside = pd.to_numeric(latest.get("_base_downside"), errors="coerce")
    latest["expected_downside_pct"] = np.where(
        base_downside.notna(),
        base_downside * 0.65 + latest["expected_downside_pct"] * 0.35,
        latest["expected_downside_pct"],
    )
    latest["risk_reward_ratio"] = (
        latest["expected_upside_pct"] / latest["expected_downside_pct"].replace(0, np.nan)
    ).fillna(0.0)
    latest["next_day_value_score"] = np.clip(
        latest["next_day_probability"] * 0.50
        + np.clip(50.0 + latest["expected_return_pct"] * 20.0, 0.0, 100.0) * 0.25
        + latest["trend_score"] * 0.15
        + latest["support_score"] * 0.10
        - np.maximum(latest["amplitude_pct"] - 7.0, 0.0) * 1.5,
        0.0,
        100.0,
    )
    base_value = pd.to_numeric(latest.get("_base_value_score"), errors="coerce")
    latest["next_day_value_score"] = np.where(
        base_value.notna(),
        base_value * 0.65 + latest["next_day_value_score"] * 0.35,
        latest["next_day_value_score"],
    )
    latest["risk_level"] = [
        _risk_level(row, str(row.get("name") or row.get("code") or ""))
        for _, row in latest.iterrows()
    ]
    latest["action"] = np.select(
        [latest["next_day_value_score"] >= 72.0, latest["next_day_value_score"] >= 62.0],
        ["重点候选", "关注"],
        default="观察",
    )
    live_trade_date = date.today()
    latest, data_standard = _apply_opportunity_standard(
        latest,
        latest_date=live_trade_date,
        min_history_days=20,
        filters=_strict_filter_config(),
    )
    latest["reasons"] = [
        [
            f"当日涨跌 {_safe_float(row.get('pct_chg')):+.2f}%",
            f"收盘位置 {_safe_float(row.get('close_position'), 0.5) * 100:.0f}%",
            f"市场宽度 {up_ratio * 100:.0f}%",
            *list(row.get("hard_filter_reasons") or []),
        ]
        for _, row in latest.iterrows()
    ]
    market_row = {
        "trade_date": date.today().strftime("%Y-%m-%d"),
        "up_count": int((latest["pct_chg"] > 0).sum()),
        "down_count": int((latest["pct_chg"] < 0).sum()),
        "flat_count": int((latest["pct_chg"] == 0).sum()),
        "up_ratio_pct": round(up_ratio * 100.0, 2),
        "avg_change_pct": round(float(latest["pct_chg"].mean()), 2),
        "total_amount_yi": round(float(latest["amount"].sum()) / 1e8, 2),
        "sentiment_score": round(50.0 + (up_ratio - 0.5) * 90.0, 1),
        "sentiment_label": "情绪偏强" if up_ratio >= 0.58 else "情绪偏弱" if up_ratio < 0.42 else "情绪中性",
        "breadth_series": [],
    }
    return {
        "success": True,
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "trade_date": date.today().strftime("%Y-%m-%d"),
        "target_trade_date": _next_trading_day(date.today()).strftime("%Y-%m-%d"),
        "data_source": "akshare.live_spot",
        "data_stale_days": 0,
        "universe_size": int(len(latest)),
        "model": {
            "version": "market-quant-live-spot-heuristic-v1",
            "training_samples": 0,
            "feature_count": 6,
            "target": "next_day_high_return_pct>=1.00%",
            "target_touch_pct": 1.0,
            "features": ["pct_chg", "volume_ratio", "close_position", "amplitude_pct", "market_breadth"],
            "evaluation": {"hit_accuracy": None, "brier_score": None},
            "probability_baseline_pct": None,
        },
        "data_standard": data_standard,
        "market": market_row,
        "rankings": {
            "strict_opportunity": _rank(
                latest[latest["strict_opportunity"]].copy(),
                latest,
                "next_day_value_score",
                limit=rank_pool,
            ),
            "overnight_value": _rank(
                _prediction_eligible(latest),
                latest,
                "next_day_value_score",
                limit=rank_pool,
            ),
            "next_day_probability": _rank(
                _prediction_eligible(latest),
                latest,
                "next_day_probability",
                limit=rank_pool,
            ),
            "pct_change": _rank(latest, latest, "pct_chg", limit=rank_pool),
            "volume": _rank(latest, latest, "volume", limit=rank_pool),
            "amplitude": _rank(latest, latest, "amplitude_pct", limit=rank_pool),
        },
        "universe": [
            _row_to_record(row, {})
            for _, row in latest.sort_values("code").iterrows()
        ],
    }


def _snapshot_path(name: str = "latest.json") -> Path:
    return _snapshot_dir() / name


def _save_snapshot(snapshot: Dict[str, Any]) -> None:
    try:
        target_dir = _snapshot_dir()
        target_dir.mkdir(parents=True, exist_ok=True)
        text = json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"))
        latest_path = target_dir / "latest.json"
        latest_path.write_text(text, encoding="utf-8")
        trade_date = str(snapshot.get("trade_date") or date.today().isoformat())
        (target_dir / f"{trade_date}.json").write_text(text, encoding="utf-8")
    except Exception as exc:  # noqa: BLE001 - 快照失败不影响内存结果
        logger.warning("[MarketQuant] 快照写入失败: %s", exc)


def _load_snapshot() -> Optional[Dict[str, Any]]:
    path = _snapshot_path()
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("[MarketQuant] 快照读取失败: %s", exc)
        return None


def _snapshot_is_fresh(snapshot: Dict[str, Any], ttl_seconds: int) -> bool:
    if not snapshot or not snapshot.get("success"):
        return False
    generated_at = str(snapshot.get("generated_at") or "")
    try:
        generated = datetime.fromisoformat(generated_at)
    except ValueError:
        return False
    return (datetime.now() - generated).total_seconds() <= ttl_seconds


def _set_refresh_stage(stage: str) -> None:
    global _REFRESH_STAGE
    with _CACHE_LOCK:
        _REFRESH_STAGE = str(stage or "idle")


def _refresh_warehouse_if_needed() -> Dict[str, Any]:
    """Advance the shared daily warehouse before recomputing the quant model."""
    from scripts.build_daily_warehouse import (  # noqa: PLC0415
        INCREMENTAL_DAYS,
        run_incremental_refresh,
        warehouse_status,
    )

    before = warehouse_status()
    if not before.get("refresh_required"):
        return {
            "attempted": False,
            "success": True,
            "before": before,
            "after": before,
        }

    _set_refresh_stage("refreshing_warehouse")
    workers = _env_int("MARKET_QUANT_WAREHOUSE_WORKERS", 16, low=1, high=32)
    retry_attempts = _env_int("MARKET_QUANT_WAREHOUSE_RETRY_ATTEMPTS", 2, low=0, high=5)
    retry_delay = _env_float("MARKET_QUANT_WAREHOUSE_RETRY_DELAY", 5.0, low=0.0, high=60.0)
    result = run_incremental_refresh(
        days=INCREMENTAL_DAYS,
        workers=workers,
        retry_attempts=retry_attempts,
        retry_base_delay=retry_delay,
    )
    after = result.get("warehouse") or warehouse_status()
    return {
        "attempted": True,
        "success": not bool(after.get("refresh_required")),
        "before": before,
        "after": after,
        "target_date": result.get("target_date"),
        "days": result.get("days"),
        "ok": result.get("ok"),
        "fail": result.get("fail"),
    }


def _publish_interim_live_snapshot(*, rank_pool: int) -> Dict[str, Any]:
    """Publish today's live close snapshot while the full warehouse refresh runs."""
    snapshot = _build_snapshot_from_live_spot(rank_pool=rank_pool)
    snapshot["warehouse_refresh"] = {
        "attempted": True,
        "success": False,
        "pending": True,
    }
    snapshot["degraded_reason"] = (
        "全市场日线仓库正在后台更新，当前先展示收盘实时快照；"
        "完成后将自动替换为历史训练模型结果。"
    )
    _save_snapshot(snapshot)
    global _MEMORY_CACHE
    with _CACHE_LOCK:
        _MEMORY_CACHE = snapshot
    return snapshot


def _prepare_interim_snapshot(*, rank_pool: int) -> Optional[Dict[str, Any]]:
    try:
        from scripts.build_daily_warehouse import warehouse_status  # noqa: PLC0415

        status = warehouse_status()
        if not status.get("refresh_required"):
            return None
        return _publish_interim_live_snapshot(rank_pool=rank_pool)
    except Exception as exc:  # noqa: BLE001 - interim failure must not block final refresh
        logger.warning("[MarketQuant] 收盘快速快照生成失败: %s", exc)
        return None


def _compute_snapshot(*, warehouse_refresh: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    started = time.perf_counter()
    rank_pool = _env_int("MARKET_QUANT_RANK_POOL", DEFAULT_RANK_POOL, low=20, high=200)
    min_history_days = _env_int("MARKET_QUANT_MIN_HISTORY_DAYS", 30, low=20, high=120)
    max_training_samples = _env_int("MARKET_QUANT_MAX_TRAINING_SAMPLES", 160_000, low=5_000, high=500_000)
    lookback_days = _env_int("MARKET_QUANT_LOOKBACK_DAYS", 150, low=60, high=400)
    target_touch_pct = _env_float("MARKET_QUANT_TARGET_TOUCH_PCT", DEFAULT_TARGET_TOUCH_PCT, low=0.3, high=5.0)
    max_stale_days = _env_int("MARKET_QUANT_MAX_STALE_DAYS", 5, low=1, high=30)
    snapshot: Optional[Dict[str, Any]] = None
    try:
        snapshot = _build_snapshot_from_warehouse(
            warehouse_path=_warehouse_path(),
            rank_pool=rank_pool,
            min_history_days=min_history_days,
            max_training_samples=max_training_samples,
            lookback_days=lookback_days,
            target_touch_pct=target_touch_pct,
        )
    except Exception as exc:  # noqa: BLE001 - 降级到实时全市场快照
        logger.warning("[MarketQuant] DuckDB 计算失败，降级实时快照: %s", exc)
        snapshot = _build_snapshot_from_live_spot(rank_pool=rank_pool)
        snapshot["degraded_reason"] = str(exc)
    else:
        if int(snapshot.get("data_stale_days") or 0) > max_stale_days:
            try:
                live_snapshot = _build_snapshot_from_live_spot(rank_pool=rank_pool)
                live_snapshot["degraded_reason"] = (
                    f"仓库最新完整交易日 {snapshot.get('trade_date')} 距今超过 {max_stale_days} 天，"
                    "已切换实时全市场快照"
                )
                snapshot = live_snapshot
            except Exception as exc:  # noqa: BLE001
                logger.warning("[MarketQuant] 实时快照降级失败，保留仓库快照: %s", exc)
                snapshot["degraded_reason"] = f"仓库数据过期且实时快照不可用: {exc}"
    snapshot["elapsed_seconds"] = round(time.perf_counter() - started, 3)
    if warehouse_refresh is not None:
        snapshot["warehouse_refresh"] = warehouse_refresh
    _save_snapshot(snapshot)
    return snapshot


def refresh_market_quant_snapshot(
    *,
    force: bool = True,
    async_refresh: bool = False,
    refresh_warehouse: bool = False,
) -> Dict[str, Any]:
    """刷新并返回全市场量化快照。

    ``async_refresh=True`` 时仅启动后台线程并立即返回当前缓存状态。
    """
    global _MEMORY_CACHE, _REFRESHING
    ttl_seconds = _env_int("MARKET_QUANT_CACHE_TTL_SECONDS", 21_600, low=60, high=86_400)
    with _CACHE_LOCK:
        current = _MEMORY_CACHE or _load_snapshot() or {}
        if not force and _snapshot_is_fresh(current, ttl_seconds):
            _MEMORY_CACHE = current
            return dict(current)
        if _REFRESHING:
            if async_refresh:
                return dict(_MEMORY_CACHE or {"success": False, "status": "refreshing"})
            while _REFRESHING:
                _CACHE_LOCK.wait(timeout=0.5)
            return dict(_MEMORY_CACHE or {})
        _REFRESHING = True

    if async_refresh:
        def worker() -> None:
            try:
                warehouse_refresh = None
                if refresh_warehouse:
                    _set_refresh_stage("checking_warehouse")
                    _prepare_interim_snapshot(
                        rank_pool=_env_int(
                            "MARKET_QUANT_RANK_POOL",
                            DEFAULT_RANK_POOL,
                            low=20,
                            high=200,
                        )
                    )
                    try:
                        warehouse_refresh = _refresh_warehouse_if_needed()
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("[MarketQuant] 日线仓库刷新失败，使用现有仓库: %s", exc)
                        warehouse_refresh = {
                            "attempted": True,
                            "success": False,
                            "error": str(exc),
                        }
                    _set_refresh_stage("computing_quant")
                snapshot = _compute_snapshot(warehouse_refresh=warehouse_refresh)
                with _CACHE_LOCK:
                    _MEMORY_CACHE = snapshot
            except Exception as exc:  # noqa: BLE001
                logger.exception("[MarketQuant] 后台刷新失败")
                with _CACHE_LOCK:
                    _MEMORY_CACHE = {
                        "success": False,
                        "generated_at": datetime.now().isoformat(timespec="seconds"),
                        "error": str(exc),
                    }
            finally:
                with _CACHE_LOCK:
                    _REFRESHING = False
                    _REFRESH_STAGE = "idle"
                    _CACHE_LOCK.notify_all()

        threading.Thread(target=worker, daemon=True, name="market-quant-refresh").start()
        return dict(_MEMORY_CACHE or {"success": False, "status": "refreshing"})

    try:
        warehouse_refresh = None
        if refresh_warehouse:
            _set_refresh_stage("checking_warehouse")
            _prepare_interim_snapshot(
                rank_pool=_env_int(
                    "MARKET_QUANT_RANK_POOL",
                    DEFAULT_RANK_POOL,
                    low=20,
                    high=200,
                )
            )
            try:
                warehouse_refresh = _refresh_warehouse_if_needed()
            except Exception as exc:  # noqa: BLE001
                logger.warning("[MarketQuant] 日线仓库刷新失败，使用现有仓库: %s", exc)
                warehouse_refresh = {
                    "attempted": True,
                    "success": False,
                    "error": str(exc),
                }
            _set_refresh_stage("computing_quant")
        snapshot = _compute_snapshot(warehouse_refresh=warehouse_refresh)
        with _CACHE_LOCK:
            _MEMORY_CACHE = snapshot
        return dict(snapshot)
    finally:
        with _CACHE_LOCK:
            _REFRESHING = False
            _REFRESH_STAGE = "idle"
            _CACHE_LOCK.notify_all()


def get_market_quant_snapshot(*, force: bool = False) -> Dict[str, Any]:
    """读取内存或磁盘快照；缺失或过期时同步计算。"""
    global _MEMORY_CACHE
    ttl_seconds = _env_int("MARKET_QUANT_CACHE_TTL_SECONDS", 21_600, low=60, high=86_400)
    with _CACHE_LOCK:
        if not force and _snapshot_is_fresh(_MEMORY_CACHE or {}, ttl_seconds):
            return dict(_MEMORY_CACHE or {})
        if not force:
            disk = _load_snapshot()
            if _snapshot_is_fresh(disk or {}, ttl_seconds):
                _MEMORY_CACHE = disk
                return dict(disk or {})
    return refresh_market_quant_snapshot(force=force, async_refresh=False)


def _normalize_price_bounds(
    min_price: Optional[float],
    max_price: Optional[float],
) -> Tuple[float, Optional[float]]:
    minimum = max(0.0, float(min_price or 0.0))
    maximum = None if max_price is None else max(0.0, float(max_price))
    if maximum is not None and minimum > maximum:
        minimum, maximum = maximum, minimum
    return minimum, maximum


def _record_prediction_eligible(record: Dict[str, Any]) -> bool:
    name = str(record.get("name") or "")
    amount = _safe_float(record.get("amount"), 0.0)
    if amount <= 0:
        amount = _safe_float(record.get("amount_yi"), 0.0) * 1e8
    close = _safe_float(record.get("close"), 0.0)
    return (
        not name.startswith(("N", "C", "ST", "*ST", "退"))
        and amount >= 10_000_000
        and close > 0
    )


def slice_market_quant_snapshot(
    snapshot: Dict[str, Any],
    *,
    top_n: int,
    min_price: Optional[float] = None,
    max_price: Optional[float] = None,
) -> Dict[str, Any]:
    """按价格区间从全市场记录中重新生成榜单，再截取 Top N。"""
    limit = max(1, min(MAX_TOP_N, int(top_n)))
    minimum, maximum = _normalize_price_bounds(min_price, max_price)
    result = dict(snapshot)
    result.pop("universe", None)
    existing_rankings = snapshot.get("rankings") or {}
    history_by_code: Dict[str, List[Dict[str, Any]]] = {}
    for values in existing_rankings.values():
        for record in values or []:
            code = _normalize_code(str(record.get("code") or ""))
            if code and record.get("price_history"):
                history_by_code[code] = list(record.get("price_history") or [])

    universe = list(snapshot.get("universe") or [])
    if not universe:
        deduplicated: Dict[str, Dict[str, Any]] = {}
        for values in existing_rankings.values():
            for record in values or []:
                code = _normalize_code(str(record.get("code") or ""))
                if code:
                    deduplicated[code] = record
        universe = list(deduplicated.values())

    filtered: List[Dict[str, Any]] = []
    for record in universe:
        close = _safe_float(record.get("close"), 0.0)
        if close <= 0 or close < minimum:
            continue
        if maximum is not None and close > maximum:
            continue
        item = dict(record)
        code = _normalize_code(str(item.get("code") or ""))
        if code in history_by_code:
            item["price_history"] = history_by_code[code]
        filtered.append(item)

    sort_specs = {
        "strict_opportunity": ("next_day_value_score", False),
        "overnight_value": ("next_day_value_score", True),
        "next_day_probability": ("next_day_probability_pct", True),
        "pct_change": ("change_pct", True),
        "volume": ("volume", True),
        "amplitude": ("amplitude_pct", True),
    }
    result["rankings"] = {}
    for key, (field, prediction_only) in sort_specs.items():
        if key == "strict_opportunity":
            candidates = [
                record for record in filtered
                if bool(record.get("strict_opportunity"))
            ]
        else:
            candidates = [
                record
                for record in filtered
                if not prediction_only or _record_prediction_eligible(record)
            ]
        candidates.sort(
            key=lambda record: (
                _safe_float(record.get(field), float("-inf")),
                _safe_float(record.get("amount"), 0.0),
            ),
            reverse=True,
        )
        result["rankings"][key] = candidates[:limit]

    result["top_n"] = limit
    result["price_filter"] = {
        "min_price": round(minimum, 3),
        "max_price": round(maximum, 3) if maximum is not None else None,
        "matched": len(filtered),
    }
    return result


def _stock_price_history_from_warehouse(code: str, bars: int = 60) -> List[Dict[str, Any]]:
    try:

        connection = open_duckdb_readonly(str(_warehouse_path()))
        try:
            frame = connection.execute(
                """
                SELECT trade_date, open, high, low, close, volume, amount, pct_chg
                FROM daily_bars
                WHERE code = ?
                ORDER BY trade_date DESC
                LIMIT ?
                """,
                [_normalize_code(code), max(5, min(240, int(bars)))],
            ).df()
        finally:
            connection.close()
        if frame is None or frame.empty:
            return []
        frame = frame.sort_values("trade_date")
        return [
            {
                "date": pd.Timestamp(row["trade_date"]).strftime("%Y-%m-%d"),
                "open": _round(row.get("open")),
                "high": _round(row.get("high")),
                "low": _round(row.get("low")),
                "close": _round(row.get("close")),
                "volume": _round(row.get("volume"), 2),
                "amount": _round(row.get("amount"), 2),
                "change_pct": _round(row.get("pct_chg"), 2),
            }
            for _, row in frame.iterrows()
        ]
    except Exception as exc:  # noqa: BLE001
        logger.debug("[MarketQuant] %s 价格历史读取失败: %s", code, exc)
        return []


def get_market_quant_stock(code: str) -> Dict[str, Any]:
    """返回单只股票在全市场快照中的预测记录和关键价位走势。"""
    target = _normalize_code(code)
    snapshot = get_market_quant_snapshot(force=False)
    if not snapshot.get("success"):
        return {"success": False, "code": target, "error": "全市场量化快照暂不可用"}
    record = next(
        (
            item
            for item in snapshot.get("universe") or []
            if _normalize_code(str(item.get("code") or "")) == target
        ),
        None,
    )
    if record is None:
        return {"success": False, "code": target, "error": "该股票不在最新全市场快照中"}
    history = _stock_price_history_from_warehouse(target)
    if not history:
        history = list(record.get("price_history") or [])
    return {
        "success": True,
        "code": target,
        "trade_date": snapshot.get("trade_date"),
        "target_trade_date": snapshot.get("target_trade_date"),
        "data_source": snapshot.get("data_source"),
        "model": snapshot.get("model"),
        "market": snapshot.get("market"),
        "stock": {**record, "price_history": history},
    }


def market_quant_status() -> Dict[str, Any]:
    with _CACHE_LOCK:
        snapshot = _MEMORY_CACHE or _load_snapshot() or {}
        return {
            "refreshing": _REFRESHING,
            "stage": _REFRESH_STAGE,
            "available": bool(snapshot.get("success")),
            "trade_date": snapshot.get("trade_date"),
            "generated_at": snapshot.get("generated_at"),
            "data_source": snapshot.get("data_source"),
            "data_standard": snapshot.get("data_standard"),
        }


def _reset_market_quant_cache_for_tests() -> None:
    global _MEMORY_CACHE, _REFRESHING, _REFRESH_STAGE
    with _CACHE_LOCK:
        _MEMORY_CACHE = None
        _REFRESHING = False
        _REFRESH_STAGE = "idle"
        _CACHE_LOCK.notify_all()
