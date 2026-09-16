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

import logging
import os
import threading
from typing import Any, Dict, List, Optional

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)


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
    - A 股 ST / *ST：±5%
    - 北交所（92/43/83/87/88 开头）：±30%
    - 创业板（30 开头）/ 科创板（688 开头）：±20%
    - A 股主板：±10%
    """
    try:
        from data_provider.base import is_bse_code, is_kc_cy_stock, is_st_stock
        from src.core.trading_calendar import get_market_for_stock
    except Exception:
        # 数据源层不可用时保守按 A 股主板 10% 处理
        return 0.10

    if get_market_for_stock(stock_code) != "cn":
        return None

    if is_st_stock(stock_name or ""):
        return 0.05
    if is_bse_code(stock_code):
        return 0.30
    if is_kc_cy_stock(stock_code):
        return 0.20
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

    df, data_source = manager.get_daily_data(stock_code, days=lookback + 60)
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
def _build_confidence_bands(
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
            return (
                max(upper, point_close),
                max(min(lower, point_close), 0.01),
                max(upper_95, point_close),
                max(min(lower_95, point_close), 0.01),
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
            apply_price_limit: 是否对 A 股预测结果应用 ±10% 涨跌停限制

        Returns:
            dict: success / stock_code / stock_name / model_type /
                  historical_data / predicted_data / summary / error
        """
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
            from data_provider.base import DataFetcherManager  # noqa: PLC0415

            manager = DataFetcherManager()
            df, data_source = _prepare_history_df(stock_code, lookback=lookback, manager=manager)

            if df is None or df.empty:
                return {
                    "success": False,
                    "stock_code": stock_code,
                    "error": f"无法获取 {stock_code} 的历史数据",
                }
            if len(df) < 20:
                return {
                    "success": False,
                    "stock_code": stock_code,
                    "error": f"历史数据不足（仅 {len(df)} 条），需要至少 20 条才能预测",
                }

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

            # 6. 股票名称与 A 股涨跌停限制（按板块/市场自适应）──────────────
            last_close = float(df["close"].iloc[-1])
            try:
                stock_name: Optional[str] = manager.get_stock_name(stock_code)
            except Exception:
                stock_name = None
            ewma_volatility = _ewma_volatility(df["close"])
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
                )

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
            return {
                "success":         True,
                "stock_code":      stock_code,
                "stock_name":      stock_name or stock_code,
                "model_type":      model_type,
                "historical_data": historical_data,
                "predicted_data":  predicted_data,
                "summary":         summary,
                "quality":         quality,
                "scenario":        scenario,
                "next_trading_date": (
                    y_timestamp[0].strftime("%Y-%m-%d") if len(y_timestamp) > 0 else None
                ),
            }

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
