"""
src/services/kronos/service.py
———————————————————————————————
Kronos K 线预测服务

设计原则：
- 延迟加载（Lazy Loading）：首次调用时才实例化 PyTorch 模型
- 单例复用：同一 model_type 在进程内只加载一次
- 依赖隔离：ML 依赖通过动态 import 隔离，不影响未启用预测功能的部署
- 功能完整：透传 temperature / top_p / sample_count；A 股涨跌停限制；结果摘要统计
"""

import copy
import logging
import os
import threading
import time
from datetime import datetime
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)


def _forecast_cache_session_key() -> str:
    """区分盘前/盘中与收盘后会话，避免收盘后复用当日盘中缓存。"""
    now = datetime.now(ZoneInfo("Asia/Shanghai"))
    session = "postclose" if now.hour >= 15 else "preclose"
    return f"{now.strftime('%Y-%m-%d')}:{session}"


# ─────────────────────────────────────────────────────────────────────────────
# 模型映射：model_type → (tokenizer_id, model_id, max_context)
# ─────────────────────────────────────────────────────────────────────────────
MODEL_REGISTRY: Dict[str, tuple] = {
    "kronos-mini":  ("NeoQuasar/Kronos-Tokenizer-2k",  "NeoQuasar/Kronos-mini",  2048),
    "kronos-small": ("NeoQuasar/Kronos-Tokenizer-base", "NeoQuasar/Kronos-small", 512),
    "kronos-base":  ("NeoQuasar/Kronos-Tokenizer-base", "NeoQuasar/Kronos-base",  512),
}


def _local_model_root() -> str:
    """项目内 models/kronos 目录（离线权重优先于此加载）。

    目录布局：<project>/models/kronos/<ModelName>/{config.json, model.safetensors}
    存在即返回其绝对路径；否则返回空串表示回退到 HuggingFace Hub 在线下载。
    """
    here = os.path.dirname(os.path.abspath(__file__))
    candidate = os.path.abspath(os.path.join(here, "..", "..", "..", "models", "kronos"))
    if os.path.isdir(candidate):
        return candidate
    return ""


def _resolve_model_ref(repo_or_dir: str) -> str:
    """优先返回本地已下载的模型目录，其次回退到原始 HF repo id。"""
    root = os.environ.get("KRONOS_MODEL_DIR", "").strip() or _local_model_root()
    if root:
        local = os.path.join(root, repo_or_dir.split("/")[-1])
        if os.path.isfile(os.path.join(local, "model.safetensors")):
            return local
    return repo_or_dir


# ─────────────────────────────────────────────────────────────────────────────
# A 股涨跌停辅助函数（移植自 Kronos examples/prediction_cn_markets_day.py）
# ─────────────────────────────────────────────────────────────────────────────
def resolve_price_limit_rate(stock_code: str, stock_name: Optional[str] = None) -> Optional[float]:
    """
    根据市场与板块解析 A 股涨跌停限制比例。

    - 港股 / 美股等非 A 股市场：无涨跌停，返回 None（不限制）
    - 北交所（92/43/83/87/88 开头）：±30%
    - 创业板（30 开头）/ 科创板（688/689 开头）：±20%
    - 沪深主板 ST / *ST：±5%（创业板/科创板/北交所的 ST 不因 ST 收窄）
    - A 股主板：±10%

    入参可为裸码或 Tushare 风格带后缀代码（600519.SH / 920748.BJ），后缀会被剥离后再判定。
    """
    try:
        from data_provider.base import is_bse_code, is_kc_cy_stock, is_st_stock
        from src.core.trading_calendar import get_market_for_stock
    except Exception:
        # 数据源层不可用时保守按 A 股主板 10% 处理
        return 0.10

    # 先剥交易所后缀：get_market_for_stock 只认 6 位裸码，带后缀会返回 None 而被误判成
    # 「非 A 股 = 无涨跌停」，导致回测（ts_code 形如 600519.SH）的涨跌停过滤被静默关闭。
    bare = str(stock_code or "").strip().split(".")[0]

    if get_market_for_stock(bare) != "cn":
        return None

    # 板块优先于 ST：创业板/科创板（±20%）与北交所（±30%）不因 ST 收窄，
    # 只有沪深主板 ST 才收窄到 ±5%。与 market_stats_alignment 的板块口径一致。
    if is_bse_code(bare):
        return 0.30
    if is_kc_cy_stock(bare):
        return 0.20
    if is_st_stock(stock_name or ""):
        return 0.05
    return 0.10


def _ewma_volatility(closes: pd.Series, span: int = 20) -> float:
    """
    计算对数收益率的 EWMA（指数加权）日波动率。

    相比等权历史标准差，EWMA 对近期波动更敏感，
    更贴合“预测起点附近的真实波动水平”，默认 span=20。
    """
    try:
        log_returns = np.log(closes / closes.shift(1)).dropna()
        if len(log_returns) < 3:
            return 0.02  # 数据不足时保守默认 2%
        ewma_std = log_returns.ewm(span=span, min_periods=3).std().iloc[-1]
        if not np.isfinite(ewma_std) or ewma_std <= 0:
            return 0.02
        return float(ewma_std)
    except Exception:
        return 0.02


def _apply_price_limit(
    pred_df: pd.DataFrame,
    last_close: float,
    limit_rate: float = 0.1,
    ewma_vol: Optional[float] = None,
) -> pd.DataFrame:
    """
    对预测结果逐行应用涨跌停限制。

    - limit_rate: 板块固定上限（默认 ±10%，符合 A 股规则；ST 5% / 创业板 20% / 北交所 30%）
    - ewma_vol: 可选历史 EWMA 日波动率。传入时采用「波动率自适应」单日上限：
      dynamic = max(ewma_vol * 3.0, 0.03)（约 3σ 正常波动范围），
      实际生效上限 = min(板块固定上限, dynamic)。
      目的：高波动标的（20cm 板）路径发散时不再直接冲到板块极值，
      低波动标的也不会给出不现实的大阳/大阴线；3σ 之外视为噪声裁剪。
    """
    pred_df = pred_df.reset_index(drop=False)  # 保留原有 DatetimeIndex 成一列
    price_cols = ["open", "high", "low", "close"]
    pred_df[price_cols] = pred_df[price_cols].astype("float64")

    effective_limit = limit_rate
    if ewma_vol is not None and np.isfinite(ewma_vol) and ewma_vol > 0:
        dynamic_limit = max(float(ewma_vol) * 3.0, 0.03)
        effective_limit = min(limit_rate, dynamic_limit)

    ref_close = last_close
    for i in range(len(pred_df)):
        upper = ref_close * (1 + effective_limit)
        lower = ref_close * (1 - effective_limit)
        for col in price_cols:
            val = pred_df.at[i, col]
            if pd.notna(val):
                pred_df.at[i, col] = float(max(min(val, upper), lower))
        # 修复 #16 P2：逐列裁剪后校验 OHLC 物理约束，避免产生 high < close 等非物理 K 线
        o = pred_df.at[i, "open"]
        c = pred_df.at[i, "close"]
        h = pred_df.at[i, "high"]
        low_v = pred_df.at[i, "low"]
        pred_df.at[i, "high"]  = float(max(h, o, c))
        pred_df.at[i, "low"]   = float(min(low_v, o, c))
        ref_close = float(pred_df.at[i, "close"])

    # 还原 index
    if "index" in pred_df.columns:
        pred_df = pred_df.set_index("index")
    return pred_df


# A 股 / 港股 / 美股报价最小变动单位（tick size）
_TICK_SIZE_CN = 0.01   # A 股主板/双创/北交所（含 ST）
_TICK_SIZE_HK = 0.001  # 港股低价段
_TICK_SIZE_US = 0.01   # 美股

# 个股区间宽度校正倍数的上限（与 band_calibration.MAX_MULTIPLIER 对齐）
_MAX_BAND_MULTIPLIER = 3.0


def _tick_size_for(stock_code: str) -> float:
    """按市场返回报价最小变动单位（未知市场退回 A 股 0.01 元）。"""
    code = str(stock_code or "").strip().upper()
    if code.endswith(".HK") or code.startswith("HK"):
        return _TICK_SIZE_HK
    if code.endswith((".SZ", ".SH", ".BJ")):
        return _TICK_SIZE_CN
    if "." in code:
        return _TICK_SIZE_US
    return _TICK_SIZE_CN


def _snap_to_tick(price: float, tick: float) -> float:
    """把价格吸附到真实可交易的报价网格（四舍五入到最小变动单位）。"""
    if price is None or not np.isfinite(price) or tick <= 0:
        return float(price)
    return round(round(float(price) / tick) * tick, 10)


def _snap_pred_frame_to_tick(
    pred_df: pd.DataFrame,
    tick: float,
    last_close: Optional[float] = None,
    limit_rate: Optional[float] = None,
) -> pd.DataFrame:
    """把预测 OHLC 吸附到报价网格，并维持物理约束与涨跌停边界。

    动机：低价股 1 个 tick 即代表可观涨跌幅（2.29 元的 1 分钱 = 0.44%），
    直接输出 4 位小数（如 2.2683）属于不可成交的伪精度——用户看到「精确
    但无法下单」的价格，命中率 / MAPE 口径也被亚分精度污染。
    吸附偏移不超过半个 tick，且吸附后重新校验 OHLC 物理约束。
    """
    if pred_df is None or pred_df.empty or tick <= 0:
        return pred_df

    price_cols = ["open", "high", "low", "close"]
    # 预测 df 的 index 是 DatetimeIndex（下游按 index 生成日期字符串），
    # 因此这里先重置为位置索引写入、最后还原，避免 .at[整数] 触发 KeyError。
    original_index = pred_df.index
    work = pred_df.reset_index(drop=True).copy()
    ref = float(last_close) if last_close else None
    for i in range(len(work)):
        upper_b = lower_b = None
        if limit_rate is not None and ref is not None and ref > 0:
            upper_b = ref * (1 + limit_rate)
            lower_b = ref * (1 - limit_rate)
        for col in price_cols:
            if col not in work.columns:
                continue
            val = work.at[i, col]
            if pd.notna(val):
                snapped = _snap_to_tick(float(val), tick)
                # 吸附最多越限半个 tick：向内取整而非放宽边界
                if upper_b is not None and snapped > upper_b:
                    snapped = float(np.floor(upper_b / tick) * tick)
                if lower_b is not None and snapped < lower_b:
                    snapped = float(np.ceil(lower_b / tick) * tick)
                work.at[i, col] = float(max(snapped, tick))
        if set(price_cols).issubset(work.columns):
            o = work.at[i, "open"]
            c = work.at[i, "close"]
            h = work.at[i, "high"]
            low_v = work.at[i, "low"]
            work.at[i, "high"] = float(max(h, o, c))
            work.at[i, "low"] = float(min(low_v, o, c))
            ref = float(work.at[i, "close"])
    work.index = original_index
    return work


def _calibrate_prediction_path(
    pred_df: pd.DataFrame,
    last_close: float,
    ewma_vol: float,
    historical_closes: pd.Series,
    consensus_score: Optional[float],
) -> tuple[pd.DataFrame, float]:
    """Shrink extreme model paths toward the recent drift when technical consensus is weak.

    Kronos is useful for distribution shape, but on low-consensus samples its median path can
    overshoot.  The calibration keeps direction while reducing magnitude; high-consensus paths
    remain almost unchanged.
    """
    if pred_df is None or pred_df.empty or last_close <= 0:
        return pred_df, 1.0

    consensus = 50.0 if consensus_score is None else max(0.0, min(100.0, float(consensus_score)))
    if consensus >= 60.0:
        factor = 0.9
    elif consensus >= 40.0:
        factor = 0.72
    else:
        factor = 0.55

    recent_daily_drift = 0.0
    closes = pd.to_numeric(historical_closes, errors="coerce").dropna()
    if len(closes) >= 6 and float(closes.iloc[-6]) > 0:
        recent_daily_drift = (float(closes.iloc[-1]) / float(closes.iloc[-6]) - 1.0) / 5.0
    elif len(closes) >= 2 and float(closes.iloc[-2]) > 0:
        recent_daily_drift = float(closes.iloc[-1]) / float(closes.iloc[-2]) - 1.0
    drift_cap = max(0.001, float(ewma_vol or 0.02) * 0.5)
    recent_daily_drift = max(-drift_cap, min(drift_cap, recent_daily_drift))

    calibrated = pred_df.copy()
    price_cols = ["open", "high", "low", "close"]
    calibrated[price_cols] = calibrated[price_cols].astype("float64")
    prev_raw_close = float(last_close)
    prev_calibrated_close = float(last_close)
    close_pos = calibrated.columns.get_loc("close")
    price_positions = {
        col: calibrated.columns.get_loc(col)
        for col in ("open", "high", "low")
    }

    for idx in range(len(calibrated)):
        raw_close = float(calibrated.iat[idx, close_pos])
        if not np.isfinite(raw_close) or raw_close <= 0 or prev_raw_close <= 0:
            continue
        raw_return = raw_close / prev_raw_close - 1.0
        calibrated_return = factor * raw_return + (1.0 - factor) * recent_daily_drift
        calibrated_close = prev_calibrated_close * (1.0 + calibrated_return)
        ratio = calibrated_close / raw_close

        calibrated.iat[idx, close_pos] = calibrated_close
        for col in ("open", "high", "low"):
            col_pos = price_positions[col]
            value = float(calibrated.iat[idx, col_pos])
            if np.isfinite(value):
                calibrated.iat[idx, col_pos] = value * ratio

        open_v = float(calibrated.iat[idx, price_positions["open"]])
        high_v = float(calibrated.iat[idx, price_positions["high"]])
        low_v = float(calibrated.iat[idx, price_positions["low"]])
        calibrated.iat[idx, price_positions["high"]] = max(high_v, open_v, calibrated_close)
        calibrated.iat[idx, price_positions["low"]] = min(low_v, open_v, calibrated_close)
        prev_raw_close = raw_close
        prev_calibrated_close = calibrated_close

    return calibrated, factor


# ─────────────────────────────────────────────────────────────────────────────
# 预测方向与置信度推断
# ─────────────────────────────────────────────────────────────────────────────
def _infer_prediction_direction(
    change_pct: float,
    up_ratio: float,
    dispersion_pct: Optional[float] = None,
) -> tuple[str, float]:
    """
    根据预测涨跌幅与阳线占比推断方向标签与置信度（0-100）。

    direction: up（看涨）/ down（看跌）/ range（震荡）
    confidence: 基于预测幅度与多空一致性给出的 0-100 分数，
                幅度越大、方向越一致时置信度越高；
                传入样本离散度（dispersion_pct）时按离散度衰减，
                样本越发散（分歧越大）置信度越低，避免过度自信。

    方向判定校准（2026-08-16）：
    1. 强方向阈值由 ±0.5% 上调至 ±1%，过滤噪声波动误判；
    2. 样本离散度 >= 10% 时强方向降级为 range（分歧过大，方向不可信），
       避免高波动标的（如 20cm 板）在路径发散时给出误导性看多看空。
    """
    # 分歧过大：不再给出强方向，避免「稳涨变暴跌」式的反向偏离
    if dispersion_pct is not None and dispersion_pct >= 10.0:
        direction = "range"
    elif change_pct >= 1.0:
        direction = "up"
    elif change_pct <= -1.0:
        direction = "down"
    else:
        direction = "range"

    # 多空分歧越小（up_ratio 越接近 0 或 100）置信度越高
    agreement = abs(up_ratio - 50.0) / 50.0  # 0.0 ~ 1.0
    magnitude = min(abs(change_pct) / 10.0, 1.0)  # 10% 以上视为满幅度
    confidence = 40.0 + 40.0 * agreement + 20.0 * magnitude

    # 样本离散度校准：离散度 >= 10% 时置信度最多衰减 50%
    if dispersion_pct is not None and dispersion_pct > 0:
        confidence *= 1.0 - min(dispersion_pct / 10.0, 0.5)

    return direction, round(max(0.0, min(confidence, 100.0)), 1)


# ─────────────────────────────────────────────────────────────────────────────
# 预测摘要统计
# ─────────────────────────────────────────────────────────────────────────────
def _build_summary(
    last_close: float,
    pred_df: pd.DataFrame,
    dispersion_pct: Optional[float] = None,
) -> Dict[str, Any]:
    """从预测 DataFrame 计算摘要统计数据。"""
    closes = pred_df["close"].dropna()
    opens  = pred_df["open"].dropna()

    pred_final = float(closes.iloc[-1]) if len(closes) else last_close
    pred_max   = float(closes.max())    if len(closes) else last_close
    pred_min   = float(closes.min())    if len(closes) else last_close
    change_pct = round((pred_final - last_close) / last_close * 100, 2) if last_close else 0.0

    # 阳线（close >= open）计数
    up_days   = int((pred_df["close"] >= pred_df["open"]).sum())
    down_days = int((pred_df["close"] <  pred_df["open"]).sum())
    total     = up_days + down_days
    up_ratio  = round(up_days / total * 100, 1) if total else 50.0

    # 次日跳空预估及日内最大振幅 (做T核心指标)
    next_day_gap_pct = 0.0
    if len(opens) > 0 and last_close > 0:
        next_day_gap_pct = round((float(opens.iloc[0]) - last_close) / last_close * 100, 2)

    max_intraday_amplitude = 0.0
    if len(pred_df) > 0:
        amplitudes = (pred_df["high"] - pred_df["low"]) / pred_df["open"].replace(0, 1)
        max_intraday_amplitude = round(float(amplitudes.max()) * 100, 2)

    direction, confidence = _infer_prediction_direction(change_pct, up_ratio, dispersion_pct=dispersion_pct)

    return {
        "last_close":       round(last_close, 4),
        "pred_final_close": round(pred_final, 4),
        "pred_change_pct":  change_pct,
        "pred_max_close":   round(pred_max, 4),
        "pred_min_close":   round(pred_min, 4),
        "up_days":          up_days,
        "down_days":        down_days,
        "up_ratio":         up_ratio,
        "next_day_gap_pct": next_day_gap_pct,
        "max_intraday_amplitude_pct": max_intraday_amplitude,
        "direction":        direction,
        "confidence":       confidence,
        "dispersion_pct":   round(dispersion_pct, 3) if dispersion_pct is not None else None,
    }


def _build_next_day_forecast(
    last_close: float,
    pred_df: pd.DataFrame,
    samples_close: Optional[np.ndarray],
    ewma_vol: float,
    dispersion_pct: Optional[float],
    consensus_score: Optional[float],
    data_quality_score: Optional[float],
    regime_risk_level: Optional[str],
    tick_size: float = 0.01,
    width_multiplier: float = 1.0,
    stock_code: str = "",
    volatility_pct: Optional[float] = None,
) -> Dict[str, Any]:
    """Build a next-trading-day recommendation from the first predicted bar and sample distribution."""
    if pred_df is None or pred_df.empty or last_close <= 0:
        return {}

    first = pred_df.iloc[0]
    next_open = float(first.get("open", last_close) or last_close)
    next_high = float(first.get("high", next_open) or next_open)
    next_low = float(first.get("low", next_open) or next_open)
    next_close = float(first.get("close", last_close) or last_close)
    change_pct = (next_close - last_close) / last_close * 100.0

    sample_count = 0
    raw_prob_up = 0.5
    if samples_close is not None:
        arr = np.asarray(samples_close, dtype=float)
        if arr.ndim == 2 and arr.shape[1] > 0:
            first_closes = arr[:, 0]
            finite = first_closes[np.isfinite(first_closes) & (first_closes > 0)]
            sample_count = len(finite)
            if sample_count:
                raw_prob_up = float(np.mean(finite >= last_close))

    # Laplace smoothing avoids 0/100% confidence from only three identical samples.
    prob_up = (raw_prob_up * sample_count + 1.5) / (sample_count + 3.0)
    prob_up = max(0.05, min(0.95, prob_up))

    ewma_pct = max(0.2, float(ewma_vol or 0.02) * 100.0)
    agreement = abs(prob_up - 0.5) * 2.0
    magnitude = min(abs(change_pct) / max(ewma_pct * 1.5, 0.75), 1.0)
    consensus = 50.0 if consensus_score is None else max(0.0, min(100.0, float(consensus_score)))
    quality = 100.0 if data_quality_score is None else max(0.0, min(100.0, float(data_quality_score)))
    raw_confidence = 35.0 + 40.0 * agreement + 15.0 * magnitude
    confidence_components: Dict[str, Any] = {}
    try:
        from src.services.kronos.horizon_intelligence import calibrate_confidence

        confidence, confidence_components = calibrate_confidence(
            raw_confidence=raw_confidence,
            pred_len=1,
            up_ratio=prob_up * 100.0,
            dispersion_pct=dispersion_pct,
            sample_count=sample_count,
            consensus_score=consensus,
            data_quality_score=quality,
            direction="up" if change_pct >= 0 else "down",
            stock_code=stock_code,
            volatility_pct=volatility_pct,
        )
        if regime_risk_level == "high":
            confidence = round(confidence * 0.90, 1)
        elif regime_risk_level == "elevated":
            confidence = round(confidence * 0.96, 1)
    except Exception:
        confidence = raw_confidence
        confidence *= 0.8 + 0.2 * (quality / 100.0)
        if consensus < 40.0:
            confidence *= 0.72
        elif consensus < 55.0:
            confidence *= 0.86
        if regime_risk_level == "high":
            confidence *= 0.85
        elif regime_risk_level == "elevated":
            confidence *= 0.94
        if sample_count < 3:
            confidence = min(confidence, 65.0)
        confidence = round(max(0.0, min(confidence, 100.0)), 1)

    neutral_band_pct = max(0.25, min(0.65, ewma_pct * 0.45))
    if change_pct >= neutral_band_pct and prob_up >= 0.56:
        direction = "up"
    elif change_pct <= -neutral_band_pct and prob_up <= 0.44:
        direction = "down"
    else:
        direction = "range"

    can_trade = confidence >= 58.0 and consensus >= 50.0 and regime_risk_level not in ("high", "crash")
    if direction == "up" and prob_up >= 0.60 and can_trade:
        action, action_label = "buy", "逢低买入"
        action_reason = (
            f"预计下一交易日 {change_pct:+.2f}%，上涨概率 {prob_up * 100:.0f}%，"
            f"技术共识 {consensus:.0f} 分"
        )
    elif direction == "down" and prob_up <= 0.40 and can_trade:
        action, action_label = "sell", "逢高抛出"
        action_reason = (
            f"预计下一交易日 {change_pct:+.2f}%，上涨概率 {prob_up * 100:.0f}%，"
            f"技术共识 {consensus:.0f} 分"
        )
    else:
        action, action_label = "hold", "震荡观望"
        if direction == "down":
            action_reason = (
                f"模型偏弱，预计 {change_pct:+.2f}%，但技术共识仅 {consensus:.0f} 分，"
                "暂不追空，等待方向确认"
            )
        elif direction == "up":
            action_reason = (
                f"模型偏强，预计 {change_pct:+.2f}%，但技术共识仅 {consensus:.0f} 分，"
                "暂不追高，等待回踩确认"
            )
        else:
            action_reason = (
                f"预计下一交易日 {change_pct:+.2f}%，上涨概率 {prob_up * 100:.0f}%，"
                f"技术共识 {consensus:.0f} 分，方向不明"
            )

    upper, lower, _upper95, _lower95 = _build_confidence_bands(
        point_close=next_close,
        days_ahead=1,
        ewma_vol=ewma_vol,
        samples_close=(samples_close[:, 0] if sample_count else None),
        width_multiplier=width_multiplier,
    )

    # 次日价位吸附到报价网格，并用吸附后的收盘价重算涨跌幅，
    # 保证「展示价」与「展示涨跌幅」自洽。
    s_open = _snap_to_tick(max(next_open, tick_size), tick_size)
    s_high = _snap_to_tick(max(next_high, next_open, next_close), tick_size)
    s_low = _snap_to_tick(min(next_low, next_open, next_close), tick_size)
    s_close = _snap_to_tick(max(next_close, tick_size), tick_size)
    s_high = max(s_high, s_open, s_close)
    s_low = min(s_low, s_open, s_close)
    s_low = max(s_low, tick_size)
    s_range_low = min(max(_snap_to_tick(lower, tick_size), tick_size), s_close)
    s_range_high = max(_snap_to_tick(upper, tick_size), s_close)
    change_pct = (s_close - last_close) / last_close * 100.0

    return {
        "next_day_open": s_open,
        "next_day_high": s_high,
        "next_day_low": s_low,
        "next_day_close": s_close,
        "next_day_change_pct": round(change_pct, 2),
        "next_day_prob_up": round(prob_up * 100.0, 1),
        "next_day_direction": direction,
        "next_day_confidence": confidence,
        "next_day_confidence_components": confidence_components,
        "next_day_action": action,
        "next_day_action_label": action_label,
        "next_day_action_reason": action_reason,
        "next_day_range_low": s_range_low,
        "next_day_range_high": s_range_high,
        "next_day_consensus_score": round(consensus, 1),
        "next_day_data_quality_score": round(quality, 1),
    }


# ─────────────────────────────────────────────────────────────────────────────
# 交易日时间戳生成（跳过周末与节假日）
# ─────────────────────────────────────────────────────────────────────────────
def _make_trading_timestamps(last_date: pd.Timestamp, pred_len: int, market: str = "cn") -> pd.DatetimeIndex:
    """
    生成未来 pred_len 个交易日时间戳。

    优先使用 exchange-calendars 交易日历跳过节假日（与全库交易日口径一致）；
    日历不可用时回退到 bdate_range（仅跳过周末）。
    """
    try:
        from src.core.trading_calendar import is_market_open

        out: List[pd.Timestamp] = []
        cur = last_date.normalize() + pd.Timedelta(days=1)
        while len(out) < pred_len:
            if is_market_open(market, cur.date()):
                out.append(cur)
            cur += pd.Timedelta(days=1)
        return pd.DatetimeIndex(out)
    except Exception:
        return pd.bdate_range(
            start=last_date + pd.Timedelta(days=1),
            periods=pred_len,
        )


# ─────────────────────────────────────────────────────────────────────────────
# 历史数据准备（预测与自评估共用）
# ─────────────────────────────────────────────────────────────────────────────
def resolve_market_for_timestamps(stock_code: str) -> str:
    """解析股票所属市场，用于生成与市场一致的未来交易日时间戳。"""
    try:
        from src.core.trading_calendar import get_market_for_stock

        return get_market_for_stock(stock_code) or "cn"
    except Exception:
        return "cn"


def _load_warehouse_history(stock_code: str) -> Optional[pd.DataFrame]:
    """Load one stock's daily history from the local full-market warehouse."""
    try:
        from pathlib import Path

        from data_provider.base import normalize_stock_code

        warehouse_path = Path(__file__).resolve().parents[3] / "data" / "warehouse.duckdb"
        if not warehouse_path.is_file():
            return None

        import duckdb

        code = normalize_stock_code(stock_code)
        connection = duckdb.connect(str(warehouse_path), read_only=True)
        try:
            frame = connection.execute(
                """
                SELECT trade_date AS date, open, high, low, close, volume, amount, pct_chg,
                       ma5, ma10, ma20, volume_ratio, turnover_rate
                FROM daily_bars
                WHERE code = ?
                ORDER BY trade_date
                """,
                [code],
            ).df()
        finally:
            connection.close()
        return frame if frame is not None and not frame.empty else None
    except Exception as exc:  # noqa: BLE001 - warehouse is an optional local fallback
        logger.warning("[Kronos] 仓库历史补齐失败 %s: %s", stock_code, exc)
        return None


def _warehouse_history_is_fresh(
    frame: Optional[pd.DataFrame],
    *,
    stock_code: str,
    min_rows: int = 20,
) -> bool:
    """Return whether warehouse history covers the latest reusable trading day."""
    if frame is None or frame.empty or len(frame) < min_rows:
        return False
    try:
        dates = pd.to_datetime(frame["date"], errors="coerce").dropna()
        if dates.empty:
            return False
        from src.core.trading_calendar import get_effective_trading_date

        market = resolve_market_for_timestamps(stock_code)
        effective_date = get_effective_trading_date(market)
        return dates.max().date() >= effective_date
    except Exception as exc:  # noqa: BLE001 - fail back to network
        logger.debug("[Kronos] warehouse freshness check failed for %s: %s", stock_code, exc)
        return False


def _prepare_history_df(
    stock_code: str,
    lookback: int,
    manager: Optional[Any] = None,
) -> tuple[Optional[pd.DataFrame], str]:
    """
    获取并预处理历史日 K 线，返回 (清洗后的 DataFrame, 数据源名)。

    与自评估（evaluate_stock）共用同一管线，确保预测与验证的数据口径一致：
    1. 拉取 lookback+60 天原始数据
    2. 列名统一 / 类型转换 / amount 补全
    3. StandardDataCleaner 标准化清洗（缺失插值、毛刺平滑、物理约束）
    4. 截取最近 lookback 根
    """
    if manager is None:
        from data_provider.base import DataFetcherManager  # noqa: PLC0415

        manager = DataFetcherManager()

    warehouse_df = _load_warehouse_history(stock_code)
    if _warehouse_history_is_fresh(warehouse_df, stock_code=stock_code, min_rows=20):
        df = warehouse_df
        data_source = "warehouse.duckdb"
    else:
        df = None
        data_source = ""
        try:
            df, data_source = manager.get_daily_data(stock_code, days=lookback + 60, min_rows=20)
        except Exception as exc:  # noqa: BLE001 - warehouse fallback remains available
            logger.warning("[Kronos] 网络历史获取失败 %s: %s", stock_code, exc)

        if (df is None or df.empty or len(df) < 20) and warehouse_df is not None and not warehouse_df.empty:
            if df is not None and not df.empty:
                network_df = df.copy()
                if "date" not in network_df.columns and "timestamps" in network_df.columns:
                    network_df = network_df.rename(columns={"timestamps": "date"})
                combined = pd.concat([warehouse_df, network_df], ignore_index=True, sort=False)
                combined["date"] = pd.to_datetime(combined["date"], errors="coerce")
                combined = (
                    combined.dropna(subset=["date"])
                    .sort_values("date")
                    .drop_duplicates(subset=["date"], keep="last")
                    .reset_index(drop=True)
                )
                df = combined
                data_source = f"{data_source}+warehouse.duckdb" if data_source else "warehouse.duckdb"
            else:
                df = warehouse_df
                data_source = "warehouse.duckdb"

    if df is None or df.empty:
        return None, data_source

    df = df.copy()
    if "date" in df.columns:
        df = df.rename(columns={"date": "timestamps"})
    df["timestamps"] = pd.to_datetime(df["timestamps"])
    df = df.sort_values("timestamps").reset_index(drop=True)

    for col in ["open", "high", "low", "close"]:
        df[col] = pd.to_numeric(df[col], errors="coerce")
    for col in ("volume", "amount"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")

    # 补全 amount 列（Kronos 内部需要；如无则用 close * volume 近似）
    if "amount" not in df.columns or df["amount"].isna().all():
        df["amount"] = df["close"] * df.get("volume", pd.Series(0, index=df.index)).fillna(0)

    df = df.dropna(subset=["open", "high", "low", "close"])

    try:
        from src.services.data_preprocessing import StandardDataCleaner

        df = StandardDataCleaner.process(df, max_allowed_missing_days=3)
    except Exception as e:
        logger.error("[DataCleaner] 数据清洗失败: %s", e)
        # 清洗失败不阻断预测流程，继续使用原 DataFrame

    return df.tail(lookback).reset_index(drop=True), data_source


# ─────────────────────────────────────────────────────────────────────────────
# 置信区间构建（经验分位数优先，理论合成兜底）
# ─────────────────────────────────────────────────────────────────────────────
def _build_confidence_bands_raw(
    point_close: float,
    days_ahead: int,
    ewma_vol: float,
    sample_std_pct: Optional[float] = None,
    samples_close: Optional[np.ndarray] = None,
) -> tuple[float, float, float, float]:
    """
    计算单日预测价的置信区间，返回 (upper_86, lower_86, upper_95, lower_95)。

    策略：
    1. samples_close 样本数 >= 3 时，直接用样本经验分位数
       （16%/84% ≈ 主边界，2.5%/97.5% ≈ 95% 宽边界），
       反映模型对未来的真实不确定程度；
    2. 否则用“历史 EWMA 波动率 + 样本离散度”的平方合成标准差：
       σ_total = sqrt((close * ewma_vol * sqrt(days))^2 + (close * sample_std_pct)^2)，
       再按 1.5σ / 1.96σ 扩展。
    """
    ewma_vol = ewma_vol if ewma_vol and np.isfinite(ewma_vol) and ewma_vol > 0 else 0.02

    if samples_close is not None and len(samples_close) >= 3:
        finite = samples_close[np.isfinite(samples_close)]
        if len(finite) >= 3:
            upper = round(float(np.percentile(finite, 84)), 4)
            lower = round(float(np.percentile(finite, 16)), 4)
            upper_95 = round(float(np.percentile(finite, 97.5)), 4)
            lower_95 = round(float(np.percentile(finite, 2.5)), 4)
            # 区间退化修复（预测精准性专项）：
            # 点估计来自「共识校准后的路径」，样本分位来自「原始采样」，两者口径
            # 不同；且 sample_count=3 时 16/84 分位几乎等于极值，统计意义很弱。
            # 原实现用 max(upper, point_close) 强行把点估计并进区间，当样本分位
            # 整体低于点估计时区间会塌缩成「上限 = 预测价」的单边形态
            #（实测名义 86% 区间实际覆盖率低至 0%）。
            # 现改为与「历史 EWMA √t 理论区间」取并集，宽度取二者更宽者。
            _sqrt_h = float(np.sqrt(max(1, days_ahead)))
            theo_half = abs(point_close) * ewma_vol * _sqrt_h * 1.5
            theo_half_wide = abs(point_close) * ewma_vol * _sqrt_h * 1.96
            return (
                max(upper, point_close + theo_half),
                max(min(lower, point_close - theo_half), 0.01),
                max(upper_95, upper, point_close + theo_half_wide),
                max(min(lower_95, lower, point_close - theo_half_wide), 0.01),
            )

    # 理论合成边界（EWMA 路径波动 + 样本离散度）
    vol_std = ewma_vol * np.sqrt(days_ahead)
    disp_std = sample_std_pct if sample_std_pct is not None and np.isfinite(sample_std_pct) else 0.0
    combined_std = float(np.sqrt(vol_std ** 2 + disp_std ** 2))

    margin = point_close * combined_std * 1.5
    margin_wide = point_close * combined_std * 1.96
    upper_bound = round(point_close + margin, 4)
    lower_bound = round(max(point_close - margin, 0.01), 4)
    upper_bound_95 = round(point_close + margin_wide, 4)
    lower_bound_95 = round(max(point_close - margin_wide, 0.01), 4)
    return upper_bound, lower_bound, upper_bound_95, lower_bound_95


def _build_confidence_bands(
    point_close: float,
    days_ahead: int,
    ewma_vol: float,
    sample_std_pct: Optional[float] = None,
    samples_close: Optional[np.ndarray] = None,
    width_multiplier: float = 1.0,
) -> tuple[float, float, float, float]:
    """置信区间入口：先算原始区间，再按「个股标定倍数」缩放半宽。

    width_multiplier 来自离线标定表（src/services/kronos/band_calibration.py 的
    get_multiplier），用于修复个股层面的区间欠覆盖——实测 80 只票中约 24% 的
    高波动标的覆盖率明显低于名义 86%。取默认值 1.0（无标定 / 文件失效）时，
    输出与原实现完全一致。

    性能约定：调用方应在「每次请求取一次」该倍数后透传进来，
    不要放进逐根 K 线的循环里重复取（那会放大成 pred_len 次查表）。
    """
    upper, lower, upper_95, lower_95 = _build_confidence_bands_raw(
        point_close, days_ahead, ewma_vol, sample_std_pct, samples_close
    )
    return _scale_band_width(point_close, upper, lower, upper_95, lower_95, width_multiplier)


def _scale_band_width(
    point_close: float,
    upper: float,
    lower: float,
    upper_95: float,
    lower_95: float,
    width_multiplier: float,
) -> tuple[float, float, float, float]:
    """按倍数缩放区间半宽，并保持 95% 界 ⊇ 86% 界 ⊇ 点估计 ⊇ 下界。

    只放宽不收窄（k 被钳制到 >= 1.0）：留出验证表明「收窄」是主要伤害来源
    （训练期残差偏小 → 收窄 → 测试期欠覆盖，对称模式曾导致 33/80 只恶化），
    而放宽仅牺牲区间紧凑度，属于更安全的偏向。
    """
    try:
        k = float(width_multiplier)
    except (TypeError, ValueError):
        return upper, lower, upper_95, lower_95
    if not np.isfinite(k) or k <= 0 or abs(k - 1.0) < 1e-9:
        return upper, lower, upper_95, lower_95

    k = max(1.0, min(k, _MAX_BAND_MULTIPLIER))
    up_half = max(0.0, float(upper) - point_close) * k
    lo_half = max(0.0, point_close - float(lower)) * k
    up_half_95 = max(max(0.0, float(upper_95) - point_close), float(upper) - point_close) * k
    lo_half_95 = max(max(0.0, point_close - float(lower_95)), point_close - float(lower)) * k

    return (
        point_close + up_half,
        max(point_close - lo_half, 0.01),
        point_close + up_half_95,
        max(point_close - lo_half_95, 0.01),
    )


# ─────────────────────────────────────────────────────────────────────────────
# 预测路径增强（拐点 / 上行概率 / 期望盈亏比）
# ─────────────────────────────────────────────────────────────────────────────
def _detect_turn_points(
    closes: np.ndarray,
    last_close: float,
    min_move_pct: float = 0.3,
) -> List[Optional[str]]:
    """
    检测预测中点路径的局部高低点（拐点）。

    返回与 closes 等长的列表：'peak'（局部高点）/ 'trough'（局部低点）/ None。
    要求与相邻点偏离 ≥ min_move_pct 才算有效极值，避免噪音标注。
    """
    n = len(closes)
    out: List[Optional[str]] = [None] * n
    if n < 3:
        return out
    arr = np.asarray(closes, dtype=float)
    for i in range(n):
        left = arr[i - 1] if i > 0 else last_close
        if left is None or left <= 0:
            continue
        move_pct = abs(arr[i] - left) / left * 100
        if move_pct < min_move_pct:
            continue
        if i < n - 1:
            right = arr[i + 1]
            if arr[i] > left and arr[i] >= right:
                out[i] = "peak"
            elif arr[i] < left and arr[i] <= right:
                out[i] = "trough"
        else:
            # 末端：与左邻及预测段起点比较，确认趋势延续极值
            if arr[i] > left and arr[i] > arr[0]:
                out[i] = "peak"
            elif arr[i] < left and arr[i] < arr[0]:
                out[i] = "trough"
    return out


def _prob_up_series(
    samples_close: Optional[np.ndarray],
    pred_closes: np.ndarray,
    last_close: float,
    up_ratio: float,
) -> List[float]:
    """
    逐根上行概率（0~1）：
    - 有集成采样样本时，用样本中“收盘高于前一根样本收盘”的频率；
    - 单次采样时，用整体阳线占比与点路径局部方向的 1:1 混合。
    """
    n = len(pred_closes)
    if n == 0:
        return []
    if samples_close is not None and samples_close.shape[0] >= 2:
        arr = np.asarray(samples_close, dtype=float)
        out: List[float] = []
        for i in range(n):
            base = arr[:, i - 1] if i > 0 else np.full(arr.shape[0], last_close)
            out.append(round(float(np.mean(arr[:, i] > base)), 4))
        return out
    base_prob = float(up_ratio or 50.0) / 100.0
    out = []
    for i, c in enumerate(pred_closes):
        prev = pred_closes[i - 1] if i > 0 else last_close
        local = 0.62 if c > prev else (0.38 if c < prev else 0.5)
        out.append(round(0.5 * base_prob + 0.5 * local, 4))
    return out


def _expected_profit_ratio(pred_closes: np.ndarray, last_close: float) -> float:
    """预测期期望盈亏比：潜在上行空间 / 潜在下行空间（%）。"""
    if last_close is None or last_close <= 0 or len(pred_closes) == 0:
        return 0.0
    peak = float(np.max(pred_closes))
    trough = float(np.min(pred_closes))
    upside = (peak - last_close) / last_close * 100
    downside = (last_close - trough) / last_close * 100
    downside = max(downside, 0.3)  # 防除零：下行空间至少按 0.3% 计
    return round(upside / downside, 2)


# ─────────────────────────────────────────────────────────────────────────────
# ForecastService
# ─────────────────────────────────────────────────────────────────────────────
class ForecastService:
    """
    Kronos K 线预测服务（单例）。
    使用 threading.Lock 保护大模型推理，防止并发导致 PyTorch 缓存错乱或崩溃。
    """

    def __init__(self) -> None:
        self._tokenizer = None
        self._model = None
        self._predictor: Optional[Any] = None
        self._loaded_model_type: Optional[str] = None
        self._lock = threading.Lock()
        self._cache_lock = threading.Lock()
        self._result_cache: Dict[tuple, tuple[float, Dict[str, Any]]] = {}
        self._manager: Optional[Any] = None

    # ── 内部：模型加载 ────────────────────────────────────────────────────────

    def _lazy_load(self, model_type: str) -> bool:
        """延迟加载 Kronos 模型；同类型已加载则直接返回 True。

        整个检查+加载流程在同一把锁内完成，消除并发请求时
        "检查后释放锁再加载"的竞态窗口，防止模型被重复实例化。
        """
        if model_type not in MODEL_REGISTRY:
            logger.error("[Kronos] 未知模型类型: %s，可选: %s", model_type, list(MODEL_REGISTRY))
            return False

        with self._lock:
            # 在锁内二次检查，防止等锁期间已被其他线程加载完毕
            if self._loaded_model_type == model_type and self._predictor is not None:
                return True

            tokenizer_id, model_id, max_context = MODEL_REGISTRY[model_type]
            logger.info("[Kronos] 加载模型 %s | tokenizer=%s model=%s", model_type, tokenizer_id, model_id)

            try:
                try:
                    import torch

                    configured_threads = int(os.getenv("KRONOS_TORCH_THREADS", "0") or 0)
                    desired_threads = configured_threads or min(2, max(1, os.cpu_count() or 1))
                    torch.set_num_threads(max(1, min(desired_threads, 8)))
                    try:
                        torch.set_num_interop_threads(1)
                    except Exception:
                        pass
                except Exception as exc:
                    logger.debug("[Kronos] PyTorch 线程配置跳过: %s", exc)

                from .model.kronos import Kronos, KronosPredictor, KronosTokenizer  # noqa: PLC0415

                tokenizer = KronosTokenizer.from_pretrained(_resolve_model_ref(tokenizer_id))
                model     = Kronos.from_pretrained(_resolve_model_ref(model_id))
                # KronosPredictor 内部会自动检测 CUDA / MPS / CPU
                predictor = KronosPredictor(model, tokenizer, max_context=max_context)

                self._tokenizer = tokenizer
                self._model     = model
                self._predictor = predictor
                self._loaded_model_type = model_type

                logger.info("[Kronos] 模型 %s 加载完毕（device=%s）", model_type, predictor.device)
                return True

            except ImportError as exc:
                logger.error("[Kronos] 缺少 ML 依赖，请安装 requirements-ml.txt: %s", exc)
                return False
            except Exception as exc:
                logger.error("[Kronos] 模型加载失败: %s", exc, exc_info=True)
                return False

    def _cache_ttl_seconds(self) -> float:
        try:
            return max(0.0, float(os.getenv("KRONOS_FORECAST_CACHE_TTL_SECONDS", "300")))
        except ValueError:
            return 300.0

    def _get_cached_result(self, cache_key: tuple) -> Optional[Dict[str, Any]]:
        ttl = self._cache_ttl_seconds()
        if ttl <= 0:
            return None
        now = time.monotonic()
        with self._cache_lock:
            cached = self._result_cache.get(cache_key)
            if cached is None:
                return None
            expires_at, result = cached
            if expires_at <= now:
                self._result_cache.pop(cache_key, None)
                return None
            return copy.deepcopy(result)

    def _store_cached_result(self, cache_key: tuple, result: Dict[str, Any]) -> Dict[str, Any]:
        ttl = self._cache_ttl_seconds()
        if ttl <= 0:
            return result
        with self._cache_lock:
            self._result_cache[cache_key] = (time.monotonic() + ttl, copy.deepcopy(result))
            if len(self._result_cache) > 128:
                oldest = sorted(self._result_cache.items(), key=lambda item: item[1][0])[:32]
                for key, _value in oldest:
                    self._result_cache.pop(key, None)
        return result

    def _get_manager(self) -> Any:
        from data_provider.base import DataFetcherManager  # noqa: PLC0415

        with self._cache_lock:
            if self._manager is None:
                self._manager = DataFetcherManager()
            return self._manager

    # ── 公开：模型状态 ────────────────────────────────────────────────────────

    def get_status(self) -> Dict[str, Any]:
        """返回当前模型加载状态，供 API 查询。"""
        if self._predictor is not None:
            return {
                "loaded": True,
                "model_type": self._loaded_model_type,
                "device": str(getattr(self._predictor, "device", "unknown")),
                "available_models": list(MODEL_REGISTRY.keys()),
            }
        return {
            "loaded": False,
            "model_type": None,
            "device": None,
            "available_models": list(MODEL_REGISTRY.keys()),
        }

    # ── 公开：K 线预测 ────────────────────────────────────────────────────────

    def forecast_klines(
        self,
        stock_code: str,
        lookback: int = 400,
        pred_len: int = 120,
        model_type: str = "kronos-mini",
        temperature: float = 1.0,
        top_p: float = 0.9,
        sample_count: int = 1,
        apply_price_limit: bool = True,
    ) -> Dict[str, Any]:
        """
        使用 Kronos 大模型预测未来 K 线序列。

        Args:
            stock_code:        股票代码（支持 A 股 / 港股 / 美股）
            lookback:          历史上下文 K 线根数，默认 400
            pred_len:          预测输出 K 线根数，默认 120
            model_type:        模型规格
            temperature:       采样温度（1.0 为默认；< 1.0 更保守；> 1.0 更发散）
            top_p:             核采样阈值，默认 0.9
            sample_count:      多次采样取均值，默认 1（多次更稳定，但更慢）
            apply_price_limit: 是否对 A 股预测结果应用涨跌停限制（按板块：主板 ±10% / 创业板·科创板 ±20% / 北交所 ±30% / 主板 ST ±5%）

        Returns:
            dict: success / stock_code / stock_name / model_type /
                  historical_data / predicted_data / summary / error
        """
        cache_key = (
            str(stock_code).upper(),
            int(lookback),
            int(pred_len),
            str(model_type),
            round(float(temperature), 4),
            round(float(top_p), 4),
            int(sample_count),
            bool(apply_price_limit),
            _forecast_cache_session_key(),
        )
        cached_result = self._get_cached_result(cache_key)
        if cached_result is not None:
            logger.info("[Kronos] 预测命中短时缓存 %s", stock_code)
            return cached_result

        request_started = time.perf_counter()
        # 1. 懒加载模型 ──────────────────────────────────────────────────────
        if not self._lazy_load(model_type):
            return {
                "success": False,
                "stock_code": stock_code,
                "error": (
                    "Kronos 模型依赖未满足。"
                    "请先安装 requirements-ml.txt（torch >= 2.0, einops 等）。"
                ),
            }

        try:
            # 2. 获取历史 K 线（统一预处理管线，与自评估共用同一数据底座）
            manager = self._get_manager()
            data_started = time.perf_counter()
            df, data_source = _prepare_history_df(stock_code, lookback=lookback, manager=manager)
            data_seconds = time.perf_counter() - data_started

            if df is None or df.empty:
                return {
                    "success": False,
                    "stock_code": stock_code,
                    "error": f"无法获取 {stock_code} 的历史数据",
                }
            if len(df) < 3:
                from src.services.kronos.messages import insufficient_history_message

                return {
                    "success": False,
                    "stock_code": stock_code,
                    "error": insufficient_history_message(stock_code, len(df), 3),
                }
            limited_history = len(df) < 20
            if limited_history:
                logger.warning(
                    "[Kronos] %s 历史数据仅 %d 条，启用有限历史降级预测",
                    stock_code,
                    len(df),
                )

            logger.info("[Kronos] %s 历史数据 %d 行 via %s", stock_code, len(df), data_source)

            # 3. 时间戳（跳过周末与节假日）────────────────────────────────
            market = resolve_market_for_timestamps(stock_code)
            x_timestamp  = df["timestamps"]
            last_ts      = x_timestamp.iloc[-1]
            y_timestamp  = _make_trading_timestamps(last_ts, pred_len, market=market)

            # 4. 构造输入特征 ────────────────────────────────────────────────
            feat_cols = ["open", "high", "low", "close"]
            if "volume" in df.columns:
                feat_cols.append("volume")
            if "amount" in df.columns:
                feat_cols.append("amount")
            x_df = df[feat_cols].copy()

            # 5. 执行预测 (加锁，防止并发导致 PyTorch 缓存崩溃) ───────────────────
            logger.info(
                "[Kronos] 开始推理 %s | lookback=%d pred_len=%d T=%.2f top_p=%.2f sample_count=%d",
                stock_code, len(df), pred_len, temperature, top_p, sample_count,
            )
            inference_started = time.perf_counter()
            samples_close: Optional[np.ndarray] = None
            sample_std_pct_series: Optional[pd.Series] = None
            with self._lock:
                if sample_count > 1:
                    # 集成采样：中位数路径作为点预测，同时获得经验不确定性
                    uncertainty = self._predictor.predict_with_uncertainty(
                        df=x_df,
                        x_timestamp=x_timestamp,
                        y_timestamp=pd.Series(y_timestamp),
                        pred_len=pred_len,
                        T=temperature,
                        top_p=top_p,
                        sample_count=sample_count,
                        verbose=False,
                    )
                    pred_df = uncertainty["point"].copy()
                    std_df = uncertainty["std"]
                    samples_arr = uncertainty["samples"]  # (S, pred_len, feat)
                    closes = samples_arr[:, :, 3]  # close 列
                    samples_close = closes
                    point_closes = pred_df["close"].replace(0, np.nan)
                    sample_std_pct_series = (std_df["close"] / point_closes).replace([np.inf, -np.inf], np.nan)
                else:
                    pred_df = self._predictor.predict(
                        df=x_df,
                        x_timestamp=x_timestamp,
                        y_timestamp=pd.Series(y_timestamp),
                        pred_len=pred_len,
                        T=temperature,
                        top_p=top_p,
                        sample_count=sample_count,
                        verbose=False,
                    )
            logger.info("[Kronos] 推理完成 %s，预测 %d 行", stock_code, len(pred_df))
            inference_seconds = time.perf_counter() - inference_started

            # 6. 股票名称与 A 股涨跌停限制（按板块/市场自适应）──────────────
            last_close = float(df["close"].iloc[-1])
            try:
                stock_name: Optional[str] = manager.get_stock_name(stock_code)
            except Exception:
                stock_name = None
            ewma_volatility = _ewma_volatility(df["close"])
            limit_rate: Optional[float] = None

            # 6.1 个股区间宽度校正（离线标定，fail-open：无标定 / 文件失效时恒为 1.0）。
            # 每次请求只取一次并向下透传，避免在逐根 K 线循环里重复查表。
            band_multiplier = 1.0
            try:
                from src.services.kronos.band_calibration import get_multiplier

                band_multiplier = float(get_multiplier(stock_code))
            except Exception as _calib_exc:  # noqa: BLE001
                logger.debug("[Kronos] 区间标定读取失败，按中性值处理: %s", _calib_exc)
            if apply_price_limit:
                limit_rate = resolve_price_limit_rate(stock_code, stock_name)
                if limit_rate is not None:
                    pred_df = _apply_price_limit(
                        pred_df, last_close, limit_rate=limit_rate, ewma_vol=ewma_volatility
                    )

            # 7. 格式化历史数据 ──────────────────────────────────────────────
            historical_data: List[Dict[str, Any]] = [
                {
                    "date":   row["timestamps"].strftime("%Y-%m-%d"),
                    "open":   round(float(row["open"]),   4),
                    "high":   round(float(row["high"]),   4),
                    "low":    round(float(row["low"]),    4),
                    "close":  round(float(row["close"]),  4),
                    "volume": round(float(row.get("volume") or 0), 2),
                }
                for _, row in df.iterrows()
            ]

            # 8. 样本离散度与预测质量校验（提前执行，供 K 线标注可靠期限）───
            dispersion_pct = None
            if sample_std_pct_series is not None and not sample_std_pct_series.dropna().empty:
                dispersion_pct = float(sample_std_pct_series.dropna().mean() * 100)
            elif ewma_volatility > 0:
                # sampleCount=1 时无真实离散度；用 EWMA 历史波动率的一半作为保守估计，
                # 避免单次采样因 dispersion_pct=None 而跳过扣分，出现置信度"倒挂"现象。
                dispersion_pct = ewma_volatility * 100 * 0.5
            summary = _build_summary(last_close, pred_df, dispersion_pct=dispersion_pct)
            quality = None
            reliable_horizon = pred_len
            quality_report = None
            try:
                from src.services.kronos.quality import analyze_prediction_quality

                quality_report = analyze_prediction_quality(
                    df=df,
                    kronos_direction=summary.get("direction", "range"),
                    kronos_confidence=summary.get("confidence", 50),
                    pred_len=pred_len,
                    dispersion_pct=dispersion_pct,
                    ewma_vol=ewma_volatility,
                )
                quality = {
                    "consensus_score": quality_report.consensus_score,
                    "consensus_detail": quality_report.consensus_detail,
                    "market_regime": quality_report.market_regime,
                    "regime_risk_level": quality_report.regime_risk_level,
                    "data_anomalies": quality_report.data_anomalies,
                    "data_quality_score": quality_report.data_quality_score,
                    "reliable_horizon": quality_report.reliable_horizon,
                    "adjusted_confidence": quality_report.adjusted_confidence,
                }
                reliable_horizon = max(1, int(quality_report.reliable_horizon or pred_len))
                quality["data_source"] = data_source
            except Exception as e:
                logger.warning("[Kronos] 预测质量校验失败: %s", e)

            try:
                from src.services.kronos.horizon_intelligence import adaptive_band_scale

                band_multiplier *= adaptive_band_scale(
                    pred_len=pred_len,
                    confidence=float(summary.get("confidence") or 50.0),
                    dispersion_pct=dispersion_pct,
                    consensus_score=(quality or {}).get("consensus_score"),
                    stock_code=stock_code,
                    volatility_pct=ewma_volatility * 100.0,
                    trend=str(summary.get("direction") or "range"),
                )
            except Exception as _horizon_exc:  # noqa: BLE001
                logger.debug("[Kronos] 周期区间缩放读取失败，按中性值处理: %s", _horizon_exc)

            pred_df, path_calibration_factor = _calibrate_prediction_path(
                pred_df=pred_df,
                last_close=last_close,
                ewma_vol=ewma_volatility,
                historical_closes=df["close"],
                consensus_score=(quality or {}).get("consensus_score"),
            )

            # 8.4 报价网格吸附（预测精准性专项）：所有对外输出的预测价必须是
            # 真实可成交价格。放在路径校准之后，确保下面的 summary / 次日建议 /
            # 置信区间 / predicted_data 全部基于吸附后的同一套价格。
            pred_df = _snap_pred_frame_to_tick(
                pred_df,
                tick=_tick_size_for(stock_code),
                last_close=last_close,
                limit_rate=limit_rate,
            )

            summary = _build_summary(last_close, pred_df, dispersion_pct=dispersion_pct)
            summary["path_calibrated"] = path_calibration_factor < 0.999
            summary["path_calibration_factor"] = round(path_calibration_factor, 3)
            try:
                from src.services.kronos.horizon_intelligence import enrich_summary

                summary = enrich_summary(
                    summary=summary,
                    pred_df=pred_df,
                    last_close=last_close,
                    samples_close=samples_close,
                    sample_count=sample_count,
                    quality=quality,
                    as_of_date=last_ts,
                    market=market,
                    stock_code=stock_code,
                    volatility_pct=ewma_volatility * 100.0,
                )
                if quality is not None:
                    quality["raw_adjusted_confidence"] = quality.get("adjusted_confidence")
                    quality["adjusted_confidence"] = summary.get("confidence")
                    quality["confidence_components"] = summary.get("confidence_components")
            except Exception as _enrich_exc:  # noqa: BLE001
                logger.warning("[Kronos] 周期智能增强失败: %s", _enrich_exc)

            # Next-day recommendation is based on the first predicted trading day,
            # not the multi-day endpoint or a discretized candle-win ratio.
            next_day_summary = _build_next_day_forecast(
                last_close=last_close,
                pred_df=pred_df,
                samples_close=samples_close,
                ewma_vol=ewma_volatility,
                dispersion_pct=dispersion_pct,
                consensus_score=(quality or {}).get("consensus_score"),
                data_quality_score=(quality or {}).get("data_quality_score"),
                regime_risk_level=(quality or {}).get("regime_risk_level"),
                tick_size=_tick_size_for(stock_code),
                width_multiplier=band_multiplier,
                stock_code=stock_code,
                volatility_pct=ewma_volatility * 100.0,
            )
            summary.update(next_day_summary)

            # Reuse the already-prepared daily history for the independent engine
            # signal. This removes a second 120-day market-data fetch from the
            # request path and lets the signal travel with the 5-minute result cache.
            try:
                from src.services.kronos.deterministic import engine_signal_from_df

                engine_signal = engine_signal_from_df(df)
            except Exception as exc:
                logger.debug("[Kronos] 引擎信号快照失败: %s", exc)
                engine_signal = None

            # 8.5 方向共识校准（预测精准性专项）：技术面背离 / 低置信 → 降级观望 ──
            # 将「方向标签」与多因子技术面共振绑定：强方向必须获得技术面支持，
            # 否则降级 range，从源头消除「预测稳涨 → 实际大跌」式的反向偏离。
            direction_revised = False
            direction_revise_reason: Optional[str] = None
            if quality is not None:
                try:
                    from src.services.kronos.quality import calibrate_direction

                    calibrated_dir, calibrated_revised, calibrated_reason = calibrate_direction(
                        direction=summary.get("direction", "range"),
                        confidence=float(quality.get("adjusted_confidence") or summary.get("confidence", 50)),
                        consensus_score=float(quality.get("consensus_score") or 50),
                        regime_risk_level=str(quality.get("regime_risk_level") or "normal"),
                        data_quality_score=float(quality.get("data_quality_score") or 100),
                    )
                    if calibrated_revised:
                        summary["direction"] = calibrated_dir
                        summary["confidence"] = round(float(quality["adjusted_confidence"]), 1)
                        direction_revised = True
                        direction_revise_reason = calibrated_reason

                    # 次日方向共用同一道共识门控：主方向降级为 range 时，
                    # 若次日仍保留 up/down 强方向，同一次响应内会出现
                    # 「区间震荡」与「次日看跌」自相矛盾（实测共识 25 分仍给出
                    # 次日 down + 39.8 置信度）。规则与 calibrate_direction 对齐：
                    # 共识 < 40 或 次日置信 < 45 → 次日降级为震荡观望。
                    next_dir = summary.get("next_day_direction")
                    next_conf = float(summary.get("next_day_confidence") or 0.0)
                    consensus_now = float(quality.get("consensus_score") or 50.0)
                    if next_dir in ("up", "down") and (consensus_now < 40.0 or next_conf < 45.0):
                        summary["next_day_direction"] = "range"
                        summary["next_day_action"] = "hold"
                        summary["next_day_action_label"] = "震荡观望"
                        summary["next_day_action_reason"] = (
                            f"技术面共识 {consensus_now:.0f} 分、次日置信度 {next_conf:.1f}，"
                            "未达强方向门槛，次日方向降级观望"
                        )
                        direction_revised = True
                        if not direction_revise_reason:
                            direction_revise_reason = (
                                f"次日强方向因技术面共识不足（{consensus_now:.0f} 分）降级观望"
                            )
                except Exception as e:
                    logger.warning("[Kronos] 方向共识校准失败（忽略，沿用原方向）: %s", e)
            summary["direction_revised"] = direction_revised
            summary["direction_revise_reason"] = direction_revise_reason

            # 9. 格式化预测数据并生成置信区间 + 路径增强（拐点/概率/可靠期限）
            # 置信区间优先使用“模型样本经验分位数”（sample_count >= 3 时），
            # 否则退回“历史 EWMA 波动率 + 样本离散度”的理论合成边界。
            pred_closes_arr = pred_df["close"].replace(0, np.nan).to_numpy(dtype=float)
            turn_points = _detect_turn_points(pred_closes_arr, last_close)
            prob_up_list = _prob_up_series(
                samples_close, pred_closes_arr, last_close, up_ratio=float(summary.get("up_ratio", 50.0))
            )

            predicted_data: List[Dict[str, Any]] = []
            for idx, (ts, row) in enumerate(pred_df.iterrows()):
                date_str = ts.strftime("%Y-%m-%d") if hasattr(ts, "strftime") else str(ts)

                close_price = round(float(row.get("close", 0) or 0), 4)

                sample_std_pct = None
                if sample_std_pct_series is not None and idx < len(sample_std_pct_series):
                    val = sample_std_pct_series.iloc[idx]
                    sample_std_pct = float(val) if pd.notna(val) else None

                samples_close_at_h = (
                    samples_close[:, idx]
                    if samples_close is not None and idx < samples_close.shape[1]
                    else None
                )
                upper_bound, lower_bound, upper_bound_95, lower_bound_95 = _build_confidence_bands(
                    point_close=close_price,
                    days_ahead=idx + 1,
                    ewma_vol=ewma_volatility,
                    sample_std_pct=sample_std_pct,
                    samples_close=samples_close_at_h,
                    width_multiplier=band_multiplier,
                )
                # 区间同样吸附到报价网格，并把吸附后的包含关系重新固定为
                # 95% 界 ⊇ 86% 界 ⊇ 点估计 ⊇ 下界，避免吸附造成跨界。
                _tick = _tick_size_for(stock_code)
                upper_bound = _snap_to_tick(upper_bound, _tick)
                lower_bound = _snap_to_tick(lower_bound, _tick)
                upper_bound_95 = _snap_to_tick(upper_bound_95, _tick)
                lower_bound_95 = _snap_to_tick(lower_bound_95, _tick)
                upper_bound = max(upper_bound, close_price)
                upper_bound_95 = max(upper_bound_95, upper_bound)
                lower_bound = min(max(lower_bound, _tick), close_price)
                lower_bound_95 = min(max(lower_bound_95, _tick), lower_bound)

                predicted_data.append(
                    {
                        "date":   date_str,
                        "open":   round(float(row.get("open",   0) or 0), 4),
                        "high":   round(float(row.get("high",   0) or 0), 4),
                        "low":    round(float(row.get("low",    0) or 0), 4),
                        "close":  close_price,
                        "volume": round(float(row.get("volume", 0) or 0), 2),
                        "upper_bound": upper_bound,
                        "lower_bound": lower_bound,
                        "upper_bound_95": upper_bound_95,
                        "lower_bound_95": lower_bound_95,
                        "sample_std_pct": round(sample_std_pct * 100, 3) if sample_std_pct is not None else None,
                        "prob_up": prob_up_list[idx] if idx < len(prob_up_list) else None,
                        "turn_point": turn_points[idx] if idx < len(turn_points) else None,
                        "reliable_horizon": idx < reliable_horizon,
                    }
                )

            # 10. 摘要扩展：预测极值位置 / 可靠期限 / 期望盈亏比 ─────────────
            pred_closes_arr = pred_df["close"].to_numpy(dtype=float)
            if len(pred_closes_arr) > 0:
                summary["pred_max_idx"] = int(np.nanargmax(pred_closes_arr))
                summary["pred_min_idx"] = int(np.nanargmin(pred_closes_arr))
                summary["expected_profit_ratio"] = _expected_profit_ratio(pred_closes_arr, last_close)
            summary["reliable_horizon"] = reliable_horizon
            summary["data_source"] = data_source
            summary["history_bars"] = len(df)
            summary["limited_history"] = limited_history
            if limited_history:
                summary["confidence"] = min(float(summary.get("confidence") or 0.0), 35.0)
                # 用户可读的降级说明：写清「只有 N 个交易日（少于 20 个）」与对结果的影响，
                # 避免只报原始行数、也不让用户以为预测照常可用。
                summary["degraded_reason"] = (
                    f"历史数据仅 {len(df)} 个交易日（少于 20 个），本次预测已降级为有限历史模式，"
                    "置信度上限 35%，结果仅供参考"
                )
            summary["performance"] = {
                "data_seconds": round(data_seconds, 3),
                "inference_seconds": round(inference_seconds, 3),
                "total_seconds": 0.0,
                "cache_ttl_seconds": self._cache_ttl_seconds(),
            }

            # 11. 多维度预测剧本（三情景 + 关键价位 + 操作倾向）─────────────
            scenario = None
            try:
                from src.services.kronos.scenario import build_prediction_scenario

                scenario = build_prediction_scenario(
                    df=df,
                    predicted_data=predicted_data,
                    summary=summary,
                    quality=quality,
                )
            except Exception as e:
                logger.warning("[Kronos] 预测剧本构建失败: %s", e)

            # 12. 组装返回结果（stock_name 已在步骤 6 获取）─────────────────
            result = {
                "success":         True,
                "stock_code":      stock_code,
                "stock_name":      stock_name or stock_code,
                "model_type":      model_type,
                "historical_data": historical_data,
                "predicted_data":  predicted_data,
                "summary":         summary,
                "quality":         quality,
                "scenario":        scenario,
                "engine_signal":   engine_signal,
                "as_of_date":      last_ts.strftime("%Y-%m-%d"),
                "generated_at":    datetime.now().astimezone().isoformat(timespec="seconds"),
                "next_trading_date": (
                    y_timestamp[0].strftime("%Y-%m-%d") if len(y_timestamp) > 0 else None
                ),
                "data_freshness": summary.get("data_freshness"),
            }
            result["summary"]["performance"]["total_seconds"] = round(
                time.perf_counter() - request_started, 3
            )
            return self._store_cached_result(cache_key, result)

        except Exception as exc:
            logger.error("[Kronos] forecast_klines 异常 %s: %s", stock_code, exc, exc_info=True)
            return {
                "success":    False,
                "stock_code": stock_code,
                "error":      str(exc),
            }


    # ── 公开：走查式自评估 ───────────────────────────────────────────────────

    def evaluate_stock(
        self,
        stock_code: str,
        lookback: int = 120,
        pred_len: int = 5,
        model_type: str = "kronos-mini",
        temperature: float = 0.5,
        top_p: float = 0.9,
        sample_count: int = 3,
        max_steps: int = 10,
        eval_stride: int = 2,
        use_cache: bool = True,
    ) -> Dict[str, Any]:
        """
        对单只股票做滚动走查式自评估，量化模型/参数在该标的上的预测能力。

        内部复用与 :meth:`forecast_klines` 完全一致的数据预处理与推理路径，
        逐点预测并与真实走势对比，产出方向准确率、逐 horizon MAPE、
        次日命中率与置信区间覆盖率等指标；结果带 TTL 内存缓存。

        Returns:
            dict: success / metrics / horizons / steps / error
        """
        if not self._lazy_load(model_type):
            return {
                "success": False,
                "stock_code": stock_code,
                "error": (
                    "Kronos 模型依赖未满足。"
                    "请先安装 requirements-ml.txt（torch >= 2.0, einops 等）。"
                ),
            }

        from src.services.kronos.evaluation import evaluate_forecast_history

        try:
            return evaluate_forecast_history(
                stock_code=stock_code,
                lookback=lookback,
                pred_len=pred_len,
                model_type=model_type,
                temperature=temperature,
                top_p=top_p,
                sample_count=sample_count,
                max_steps=max_steps,
                eval_stride=eval_stride,
                use_cache=use_cache,
            )
        except Exception as exc:
            logger.error("[Kronos] evaluate_stock 异常 %s: %s", stock_code, exc, exc_info=True)
            return {
                "success": False,
                "stock_code": stock_code,
                "error": str(exc),
            }


# ── 单例 ──────────────────────────────────────────────────────────────────────
# FastAPI 启动时不会触发模型加载，只有首次 HTTP 预测请求才触发 _lazy_load
forecast_service = ForecastService()
