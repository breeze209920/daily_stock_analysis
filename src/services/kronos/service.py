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
import threading
from typing import Dict, Any, List, Optional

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


# ─────────────────────────────────────────────────────────────────────────────
# A 股涨跌停辅助函数（移植自 Kronos examples/prediction_cn_markets_day.py）
# ─────────────────────────────────────────────────────────────────────────────
def _apply_price_limit(pred_df: pd.DataFrame, last_close: float, limit_rate: float = 0.1) -> pd.DataFrame:
    """
    对预测结果逐行应用 ±limit_rate 涨跌停限制（默认 ±10%，符合 A 股规则）。
    超出范围的价格会被裁剪到上/下限，并将本行收盘价作为下一行的参考基准。
    """
    pred_df = pred_df.reset_index(drop=False)  # 保留原有 DatetimeIndex 成一列
    price_cols = ["open", "high", "low", "close"]
    pred_df[price_cols] = pred_df[price_cols].astype("float64")

    ref_close = last_close
    for i in range(len(pred_df)):
        upper = ref_close * (1 + limit_rate)
        lower = ref_close * (1 - limit_rate)
        for col in price_cols:
            val = pred_df.at[i, col]
            if pd.notna(val):
                pred_df.at[i, col] = float(max(min(val, upper), lower))
        ref_close = float(pred_df.at[i, "close"])

    # 还原 index
    if "index" in pred_df.columns:
        pred_df = pred_df.set_index("index")
    return pred_df


# ─────────────────────────────────────────────────────────────────────────────
# 预测摘要统计
# ─────────────────────────────────────────────────────────────────────────────
def _build_summary(last_close: float, pred_df: pd.DataFrame) -> Dict[str, Any]:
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

    return {
        "last_close":       round(last_close, 4),
        "pred_final_close": round(pred_final, 4),
        "pred_change_pct":  change_pct,
        "pred_max_close":   round(pred_max, 4),
        "pred_min_close":   round(pred_min, 4),
        "up_days":          up_days,
        "down_days":        down_days,
        "up_ratio":         up_ratio,
    }


# ─────────────────────────────────────────────────────────────────────────────
# 交易日时间戳生成（跳过周末，bdate_range）
# ─────────────────────────────────────────────────────────────────────────────
def _make_trading_timestamps(last_date: pd.Timestamp, pred_len: int) -> pd.DatetimeIndex:
    """
    生成未来 pred_len 个工作日时间戳（跳过周末）。
    节假日调整依赖完整日历库，此处保守估算；前端已有免责声明。
    """
    return pd.bdate_range(
        start=last_date + pd.Timedelta(days=1),
        periods=pred_len,
    )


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
                from .model.kronos import Kronos, KronosTokenizer, KronosPredictor  # noqa: PLC0415

                tokenizer = KronosTokenizer.from_pretrained(tokenizer_id)
                model     = Kronos.from_pretrained(model_id)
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
            # 2. 获取历史 K 线 ──────────────────────────────────────────────
            from data_provider.base import DataFetcherManager  # noqa: PLC0415

            manager = DataFetcherManager()
            df, data_source = manager.get_daily_data(stock_code, days=lookback + 60)

            if df is None or df.empty:
                return {
                    "success": False,
                    "stock_code": stock_code,
                    "error": f"无法获取 {stock_code} 的历史数据",
                }

            logger.info("[Kronos] %s 历史数据 %d 行 via %s", stock_code, len(df), data_source)

            # 3. 列名统一 & 类型转换 ────────────────────────────────────────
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

            # ---- 增强数据底座：标准化预处理管线 (Data Preprocessing Pipeline) ----
            try:
                from src.services.data_preprocessing import StandardDataCleaner
                df = StandardDataCleaner.process(df, max_allowed_missing_days=3)
            except Exception as e:
                logger.error(f"[DataCleaner] 数据清洗失败: {e}")
                # 就算清洗失败，不阻断预测流程，继续使用原 DataFrame

            df = df.tail(lookback).reset_index(drop=True)

            if len(df) < 20:
                return {
                    "success": False,
                    "stock_code": stock_code,
                    "error": f"历史数据不足（仅 {len(df)} 条），需要至少 20 条才能预测",
                }

            # 4. 时间戳 ─────────────────────────────────────────────────────
            x_timestamp  = df["timestamps"]
            last_ts      = x_timestamp.iloc[-1]
            y_timestamp  = _make_trading_timestamps(last_ts, pred_len)

            # 5. 构造输入特征 ────────────────────────────────────────────────
            feat_cols = ["open", "high", "low", "close"]
            if "volume" in df.columns:
                feat_cols.append("volume")
            if "amount" in df.columns:
                feat_cols.append("amount")
            x_df = df[feat_cols].copy()

            # 6. 执行预测 (加锁，防止并发导致 PyTorch 缓存崩溃) ───────────────────
            logger.info(
                "[Kronos] 开始推理 %s | lookback=%d pred_len=%d T=%.2f top_p=%.2f sample_count=%d",
                stock_code, len(df), pred_len, temperature, top_p, sample_count,
            )
            with self._lock:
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

            # 7. A 股涨跌停限制 ──────────────────────────────────────────────
            last_close = float(df["close"].iloc[-1])
            if apply_price_limit:
                pred_df = _apply_price_limit(pred_df, last_close, limit_rate=0.1)

            # 8. 格式化历史数据 ──────────────────────────────────────────────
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

            import numpy as np

            # 计算历史波动率 (基于对数收益率的日标准差)
            if len(df) > 1:
                log_returns = np.log(df["close"] / df["close"].shift(1)).dropna()
                daily_volatility = log_returns.std()
            else:
                daily_volatility = 0.02  # 默认 2% 波动率

            # 9. 格式化预测数据并生成理论置信区间 (Confidence Intervals) ──────────────────
            predicted_data: List[Dict[str, Any]] = []
            for idx, (ts, row) in enumerate(pred_df.iterrows()):
                date_str = ts.strftime("%Y-%m-%d") if hasattr(ts, "strftime") else str(ts)
                
                close_price = round(float(row.get("close", 0) or 0), 4)
                
                # 理论置信区间扩展: volatility * sqrt(days) * 1.5 (约86%置信度)
                # 使用 max(idx, 1) 避免第一天边界为 0，或者就用 idx+1
                days_ahead = idx + 1
                margin = close_price * daily_volatility * np.sqrt(days_ahead) * 1.5
                upper_bound = round(close_price + margin, 4)
                lower_bound = round(max(close_price - margin, 0.01), 4) # 避免负数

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
                    }
                )

            # 10. 摘要统计 ───────────────────────────────────────────────────
            summary = _build_summary(last_close, pred_df)

            # 11. 获取股票名称 ────────────────────────────────────────────────
            try:
                stock_name: Optional[str] = manager.get_stock_name(stock_code)
            except Exception:
                stock_name = stock_code

            return {
                "success":         True,
                "stock_code":      stock_code,
                "stock_name":      stock_name or stock_code,
                "model_type":      model_type,
                "historical_data": historical_data,
                "predicted_data":  predicted_data,
                "summary":         summary,
            }

        except Exception as exc:
            logger.error("[Kronos] forecast_klines 异常 %s: %s", stock_code, exc, exc_info=True)
            return {
                "success":    False,
                "stock_code": stock_code,
                "error":      str(exc),
            }


# ── 单例 ──────────────────────────────────────────────────────────────────────
# FastAPI 启动时不会触发模型加载，只有首次 HTTP 预测请求才触发 _lazy_load
forecast_service = ForecastService()
