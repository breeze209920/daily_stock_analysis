import hashlib
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import numpy as np
import pandas as pd

from src.services.batch_singleflight import BatchSingleFlight

try:
    import joblib
    _JOBLIB_AVAILABLE = True
except ImportError:
    _JOBLIB_AVAILABLE = False

HORIZON = 3
MODEL_VERSION = 'barrier-v7'
_FLIGHT = BatchSingleFlight('local-ml')


def training_labels(df: pd.DataFrame) -> pd.Series:
    """T+1..T+3 最高价严格突破 T 收盘价的 102%；不完整窗口不是负例。"""
    close = pd.to_numeric(df['close'], errors='coerce')
    high = pd.to_numeric(df['high'], errors='coerce')
    target = high.rolling(HORIZON).max().shift(-HORIZON)
    return (target > close * 1.02).astype(float).where(target.notna() & close.notna())


def validate_bars(df: pd.DataFrame) -> None:
    if not df.columns.is_unique or not {'high', 'close'} <= set(df.columns):
        raise ValueError('Missing or ambiguous high/close')
    dates = df['date'] if 'date' in df else df.index
    if 'date' in df or isinstance(dates, pd.DatetimeIndex):
        if pd.api.types.is_numeric_dtype(dates):
            dates = dates.astype(str)
        days = pd.DatetimeIndex(pd.to_datetime(dates, errors='coerce')).normalize()
        if days.hasnans or not days.is_monotonic_increasing or not days.is_unique:
            raise ValueError('Expected unique increasing daily timestamps')
    cols = {c: pd.to_numeric(df[c], errors='coerce').to_numpy(dtype=float, na_value=np.nan)
            for c in ('close', 'high', 'low', 'volume') if c in df}
    for name, values in cols.items():
        if not np.isfinite(values).all() or (values < 0).any() or (name != 'volume' and (values == 0).any()):
            raise ValueError(f'Invalid {name}')
    if (cols['high'] < cols['close']).any() or (cols.get('low', cols['close']) > cols['close']).any():
        raise ValueError('Inconsistent price range')


def add_range_features(features, close, high, low):
    """Alpha158 风格收盘分位、上行占比、区间内移动效率；仅使用当时已知数据。"""
    change = close.diff()
    width = high.rolling(20).max() - low.rolling(20).min()
    features['rsv20'] = (close - low.rolling(20).min()) / width.replace(0, np.nan)
    features['up_fraction20'] = change.gt(0).rolling(20).mean()
    features['efficiency20'] = close.diff(20) / change.abs().rolling(20).sum().replace(0, np.nan)
    return features.replace([np.inf, -np.inf], np.nan).fillna(0.0)


def model_fingerprint(df: pd.DataFrame) -> str:
    """Model-versioned digest of every numeric column actually available to features."""
    if df is None or len(df) == 0:
        return ''
    cols = [c for c in ('open', 'high', 'low', 'close', 'volume', 'turnover', 'MACD_hist', 'RSI14',
                        'MA5', 'MA10', 'MA20', 'MA60', 'date') if c in df.columns]
    digest = hashlib.blake2b(digest_size=16)
    digest.update(MODEL_VERSION.encode())
    for col in cols:
        digest.update(col.encode())
        values = df[col]
        if col == 'date':
            data = values.astype(str).to_numpy().astype('S')
        else:
            data = np.ascontiguousarray(pd.to_numeric(values, errors='coerce').to_numpy(dtype='float64', na_value=np.nan))
        digest.update(data.tobytes())
    return digest.hexdigest()


def save_artifact(payload, path):
    tmp = path.with_name(f'{path.name}.{os.getpid()}.{threading.get_ident()}.tmp')
    try:
        joblib.dump(payload, tmp)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)

logger = logging.getLogger(__name__)

# 仓库根目录：data 目录一律相对仓库根解析，避免线程/进程 CWD 变化时写到别处。
ROOT = Path(__file__).resolve().parents[3]
MODEL_DIR = ROOT / "data" / "models"
MODEL_TTL_SECONDS = 86400  # 24 小时有效期
# 训练+预测结果的精确记忆化目录（按数据内容哈希寻址，命中即与重训逐值一致）
PREDICT_CACHE_DIR = MODEL_DIR / "predict_cache"
_PREDICT_CACHE: Dict[str, Tuple[str, float, Dict[str, Any]]] = {}
_PREDICT_CACHE_LOCK = threading.Lock()
_PREDICT_CACHE_MAX = 8192


class LocalMLEngine:
    """
    三交易日触及概率模型。训练、校准、变换器按同一数据快照持久化。
    """

    def __init__(self):
        # sklearn 导入约 1.5s：本模块会被 API 启动链（量化路由）导入，
        # 但模型只有在真正训练/推理时才需要，故把导入推迟到实例化时。
        from sklearn.ensemble import RandomForestClassifier
        from sklearn.preprocessing import StandardScaler
        from sklearn.svm import LinearSVC

        self.scaler = StandardScaler()
        self.svm_model = LinearSVC(random_state=42, C=1.5, max_iter=2000)
        self.calibrator = None
        self.prior = 0.5
        self._training_key = ''
        self.rf_model = RandomForestClassifier(n_estimators=32, min_samples_leaf=5, max_depth=5,
                                               random_state=42, n_jobs=1)
        self.is_trained = False
        self.flow_coef: Optional[np.ndarray] = None  # 资金流向拟合系数 [slope, intercept]
        self._trained_at: float = 0.0
        # 单帧缓存：同一次「训练 → 预测」会对同一 df 重复抽特征 / 拟合资金流，
        # 这里按帧指纹复用，结果与重算逐位一致（指纹不同则自动失效）。
        self._frame_key: Optional[Tuple[Any, ...]] = None
        self._frame_features: Optional[pd.DataFrame] = None
        self._frame_flow: Optional[Tuple[Dict[str, Any], Optional[np.ndarray]]] = None

    # ------------------------------------------------------------------
    # 特征工程（v3.0 扩展版）
    # ------------------------------------------------------------------

    @staticmethod
    def _frame_fingerprint(df: pd.DataFrame) -> Tuple[Any, ...]:
        digest = frame_content_hash(df)
        return (digest,) if digest else ()

    def _features_for(self, df: pd.DataFrame) -> pd.DataFrame:
        key = self._frame_fingerprint(df)
        if key and key == self._frame_key and self._frame_features is not None:
            return self._frame_features
        features = self._extract_features(df)
        if key:
            self._frame_key = key
            self._frame_features = features
            self._frame_flow = None
        return features

    def _extract_features(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        特征工程 v3.0：在 v2.0 8维基础上新增 5 维高价值特征。
        """
        if df.empty or len(df) < 20:
            return pd.DataFrame()

        features = pd.DataFrame(index=df.index)
        close = pd.to_numeric(df['close'], errors='coerce')
        high = pd.to_numeric(df.get('high', close), errors='coerce')
        low = pd.to_numeric(df.get('low', close), errors='coerce')
        volume = pd.to_numeric(df.get('volume', pd.Series(1.0, index=df.index)), errors='coerce')

        # === 原有特征（动量、均线偏离、量比、波动率）===
        features['mom_3'] = close.pct_change(3)
        features['mom_5'] = close.pct_change(5)
        features['mom_10'] = close.pct_change(10)

        for ma in [5, 10, 20]:
            ma_col = f'MA{ma}'
            ma_vals = df[ma_col] if ma_col in df.columns else close.rolling(ma).mean()
            features[f'bias_{ma}'] = (close - ma_vals) / (ma_vals + 1e-8)

        vol_ma5 = volume.rolling(5).mean()
        features['vol_ratio'] = volume / vol_ma5.replace(0, np.nan)

        # 机构买入近似（大阳线+放量=机构，阴线缩量=散户）
        features['inst_buying_proxy'] = np.where(
            (features['vol_ratio'] > 1.5) & (close.pct_change() > 0.03), 1.0,
            np.where((features['vol_ratio'] < 0.8), -0.5, 0.0)
        )

        features['volatility_10'] = close.pct_change().rolling(10).std()

        if 'MACD_hist' in df.columns:
            features['macd_hist'] = pd.to_numeric(df['MACD_hist'], errors='coerce')
        if 'RSI14' in df.columns:
            features['rsi'] = pd.to_numeric(df['RSI14'], errors='coerce')

        # === 新增特征 v3.0 ===

        # 1. 换手率 Z-score（需要 turnover 列，无则跳过）
        if 'turnover' in df.columns:
            turn = pd.to_numeric(df['turnover'], errors='coerce')
            turn_mean = turn.rolling(20).mean()
            turn_std = turn.rolling(20).std()
            features['turnover_zscore'] = (turn - turn_mean) / (turn_std + 1e-8)
        else:
            features['turnover_zscore'] = 0.0

        # 2. 量价背离指数（价涨量缩 → 分歧扩大 → 负值）
        price_chg = close.pct_change()
        vol_chg = volume.pct_change()
        features['price_vol_divergence'] = price_chg - vol_chg.clip(-1, 1)

        # 3. 20日新高距离（越接近新高 → 正值，越偏离 → 负值）
        high_20 = close.rolling(20).max()
        features['dist_from_high20'] = (close - high_20) / (high_20 + 1e-8)

        # 4. 20日新低距离
        low_20 = close.rolling(20).min()
        features['dist_from_low20'] = (close - low_20) / (low_20 + 1e-8)

        # 5. 日内振幅（高低价差/收盘价）
        features['intraday_range'] = (high - low) / (close + 1e-8)

        return add_range_features(features, close, high, low)

    # ------------------------------------------------------------------
    # 机构资金流向 Online Fit
    # ------------------------------------------------------------------

    # 资金流拟合的唯一实现（LocalMLEngine 与 EnhancedMLEngine 共用）。
    # 历史上两处各有一份 OLS：窗口 60/80、信号定义与 dominance 系数均不同，
    # 输出键也不一致（predicted_3d_return vs predicted_3d_return_pct），
    # 导致 QuantScoringAggregator 的白名单静默丢弃 LocalMLEngine 的预测收益。
    FLOW_FIT_WINDOW = 80
    FLOW_MIN_SAMPLES = 20

    def online_fit_fund_flow(self, df: pd.DataFrame) -> Dict[str, Any]:
        """机构主力资金近似模型（Online Fit）。

        以滑动窗口 OLS 把「资金流代理信号」回归到「未来 3 日收益」，
        动态更新拟合系数，反映当前市场主力行为模式。

        返回键统一为 inst_dominance / smart_money_flow /
        predicted_3d_return_pct（百分数量纲）/ flow_trend。
        """
        neutral: Dict[str, Any] = {
            "inst_dominance": 0.5,
            "smart_money_flow": 0.0,
            "predicted_3d_return_pct": 0.0,
            "flow_trend": "neutral",
        }
        frame_key = self._frame_fingerprint(df)
        if frame_key and frame_key == self._frame_key and self._frame_flow is not None:
            cached_info, cached_coef = self._frame_flow
            self.flow_coef = cached_coef
            return dict(cached_info)
        try:
            close = pd.to_numeric(df['close'], errors='coerce')
            volume = pd.to_numeric(df.get('volume', pd.Series(1.0, index=df.index)), errors='coerce')

            vol_ratio = (volume / volume.rolling(5).mean().replace(0, np.nan)).fillna(1.0)
            price_chg = close.pct_change().fillna(0)

            # 资金流代理信号（正=流入，负=流出）：
            # 放量上攻 / 高位放量滞涨 / 缩量整理 / 缩量下跌
            flow_signal = pd.Series(np.where(
                (vol_ratio > 2.0) & (price_chg > 0.03), vol_ratio * price_chg * 5,
                np.where(
                    (vol_ratio > 1.8) & (close > close.rolling(20).mean()) & (price_chg.abs() < 0.005),
                    -vol_ratio * 0.3,
                    np.where((vol_ratio < 0.7) & (price_chg > -0.01), 0.4,
                             np.where((vol_ratio < 0.8) & (price_chg < -0.015), -0.3, 0.0))
                )
            ), index=df.index).rolling(5).mean().fillna(0)

            future_ret = close.shift(-HORIZON) / close - 1
            mature = slice(-self.FLOW_FIT_WINDOW - HORIZON, -HORIZON)
            X = flow_signal.iloc[mature].values
            y = future_ret.iloc[mature].values
            valid = ~(np.isnan(X) | np.isnan(y) | np.isinf(X) | np.isinf(y))

            # 数值守卫：资金流信号退化（全同值/近常数）时 polyfit 的 SVD 不收敛，
            # 产出 NaN 系数会污染下游判断；此时保持零斜率（等价中性）。
            coef = np.array([0.0, 0.0])
            if valid.sum() >= self.FLOW_MIN_SAMPLES and np.ptp(X[valid]) >= 1e-9:
                try:
                    coef = np.polyfit(X[valid], y[valid], 1)
                except Exception:  # noqa: BLE001 - 数值退化时按无斜率处理
                    coef = np.array([0.0, 0.0])
                if not np.all(np.isfinite(coef)):
                    coef = np.array([0.0, 0.0])

            self.flow_coef = coef

            latest_flow = float(flow_signal.iloc[-1])
            predicted_return = float(np.polyval(coef, latest_flow))
            if not np.isfinite(predicted_return):
                predicted_return = 0.0
            inst_dominance = min(1.0, max(0.0, 0.5 + latest_flow * 0.5))
            flow_trend = "inflow" if latest_flow > 0.05 else "outflow" if latest_flow < -0.05 else "neutral"

            result = {
                "inst_dominance": round(inst_dominance, 3),
                "smart_money_flow": round(latest_flow, 4),
                "predicted_3d_return_pct": round(predicted_return * 100, 2),
                "flow_trend": flow_trend,
            }
            if frame_key and frame_key == self._frame_key:
                self._frame_flow = (dict(result), self.flow_coef)
            return result
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning(f"[LocalMLEngine] 资金流拟合失败: {e}")
            return neutral

    # ------------------------------------------------------------------
    # 模型持久化
    # ------------------------------------------------------------------

    def _model_path(self, code: str) -> Path:
        MODEL_DIR.mkdir(parents=True, exist_ok=True)
        return MODEL_DIR / f"{code}_ml.pkl"

    def save_model(self, code: str) -> None:
        if not _JOBLIB_AVAILABLE or not self.is_trained:
            return
        try:
            payload = {
                "training_key": self._training_key,
                "calibrator": self.calibrator,
                "prior": self.prior,
                "svm_model": self.svm_model,
                "rf_model": self.rf_model,
                "scaler": self.scaler,
                "flow_coef": self.flow_coef,
                "trained_at": self._trained_at,
                "version": MODEL_VERSION,
            }
            save_artifact(payload, self._model_path(code))
            logger.debug(f"[LocalMLEngine] 模型已持久化: {code}")
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning(f"[LocalMLEngine] 模型保存失败: {e}")

    def _load_model(self, code: str) -> bool:
        if not _JOBLIB_AVAILABLE:
            return False
        path = self._model_path(code)
        if not path.exists():
            return False
        try:
            payload = joblib.load(path)
            trained_at = payload.get("trained_at", 0.0)
            if time.time() - trained_at > MODEL_TTL_SECONDS:
                logger.debug(f"[LocalMLEngine] 模型过期，将重新训练: {code}")
                return False
            if payload.get("version") != MODEL_VERSION:
                return False
            self.svm_model = payload["svm_model"]
            self.calibrator = payload.get("calibrator")
            self.prior = float(payload.get("prior", 0.5))
            self._training_key = str(payload.get("training_key") or "")
            self.rf_model = payload["rf_model"]
            self.scaler = payload["scaler"]
            self.flow_coef = payload.get("flow_coef")
            self._trained_at = trained_at
            self.is_trained = True
            return True
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning(f"[LocalMLEngine] 模型加载失败: {e}")
            return False

    # ------------------------------------------------------------------
    # 训练接口（v3.0：load_or_train 优先加载磁盘缓存）
    # ------------------------------------------------------------------

    def load_or_train(self, code: str, df: pd.DataFrame) -> bool:
        """
        优先从磁盘加载（若有效），否则重新训练并持久化。
        """
        return _FLIGHT.run((code, model_fingerprint(df)), lambda: self._load_or_train(code, df))

    def _load_or_train(self, code: str, df: pd.DataFrame) -> bool:
        validate_bars(df)
        if self._load_model(code):
            return True
        success = self.train_on_history(df)
        if success:
            self.save_model(code)
        return success

    def train_on_history(self, df: pd.DataFrame) -> bool:
        """纯样本内拟合；概率校准只在 predict 前的时序折内完成。"""
        try:
            validate_bars(df)
            features = self._features_for(df)
            if features.empty or len(features) < 80:
                return False
            labels = training_labels(df)
            y_all = labels.to_numpy(dtype=float, copy=True)
            y_all[np.isnan(y_all)] = 0.0
            y_all = y_all.astype(int)
            X = features.iloc[:-HORIZON]
            y = y_all[:-HORIZON]
            if len(X) < 60 or np.unique(y).size < 2:
                return False

            self.prior = float(y.mean())
            self._training_key = model_fingerprint(df)
            self.scaler.fit(X)
            self.svm_model.fit(self.scaler.transform(X), y)
            self.rf_model.fit(X, y)
            self._calibrator_on_training_features(X, y)
            self.is_trained = True
            self._trained_at = time.time()
            self.online_fit_fund_flow(df)
            return True
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.error(f"[LocalMLEngine] 训练失败: {e}")
            return False

    def _calibrator_on_training_features(self, X, y):
        from sklearn.linear_model import LogisticRegression
        from sklearn.model_selection import TimeSeriesSplit
        from sklearn.svm import LinearSVC

        margins = np.zeros(len(X), dtype=float)
        for train, valid in TimeSeriesSplit(n_splits=2, gap=HORIZON).split(X):
            if np.unique(y[train]).size < 2:
                continue
            scaler = self.scaler.__class__().fit(X.iloc[train])
            model = LinearSVC(C=1.5, max_iter=2000).fit(scaler.transform(X.iloc[train]), y[train])
            margins[valid] = model.decision_function(scaler.transform(X.iloc[valid]))
        used = margins != 0.0
        self.calibrator = (LogisticRegression(C=0.2).fit(margins[used, None], y[used])
                           if used.sum() >= 20 and np.unique(y[used]).size >= 2 else None)

    def online_update(self, code: str, df: pd.DataFrame) -> None:
        """
        增量更新：用最新数据重新校准 scaler（不重训模型，避免过拟合新数据）。
        异步执行，不阻塞主流程。
        """
        def _update():
            try:
                if not self.is_trained:
                    return
                features = self._extract_features(df)
                if features.empty:
                    return
                if self._training_key and self._training_key != model_fingerprint(df):
                    self.is_trained = False
                    return
                # 更新资金流拟合
                self.online_fit_fund_flow(df)
                self.save_model(code)
                logger.debug(f"[LocalMLEngine] 在线更新完成: {code}")
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                logger.warning(f"[LocalMLEngine] 在线更新失败: {e}")

        threading.Thread(target=_update, daemon=True).start()

    # ------------------------------------------------------------------
    # 预测接口
    # ------------------------------------------------------------------

    def predict_future_trend(self, df: pd.DataFrame) -> Tuple[float, Dict[str, Any]]:
        """
        预测最新一天的上涨概率。
        返回: (胜率 0~100, 详情字典)
        """
        if not self.is_trained or df.empty:
            return 50.0, {"error": "Model not trained"}

        try:
            features = self._features_for(df)
            if features.empty:
                return 50.0, {"error": "Feature extraction failed"}

            if self._training_key and self._training_key != model_fingerprint(df):
                return 50.0, {"error": "Model/data mismatch", "model_version": MODEL_VERSION}
            latest_feature = features.iloc[-1:]
            svm_prob = self._calibrated_prob(latest_feature)
            rf_prob = float(self.rf_model.predict_proba(latest_feature)[0][1])

            # Fixed, audited shrinkage weights: tree 60%, margin 40%.
            ensemble_prob = (rf_prob * 0.6) + (svm_prob * 0.4)
            win_rate = float(ensemble_prob * 100)

            # 资金流信息：始终按当前 df 重新拟合，保证 details 与最新数据一致。
            # 旧实现在 self.flow_coef 已有值（即训练之后的常态）时返回中性占位字典，
            # 该占位字典还缺少 predicted_3d_return_pct，导致资金流结论永远到不了下游。
            flow_info = self.online_fit_fund_flow(df)

            details = {
                "model_version": MODEL_VERSION,
                "svm_prob": round(float(svm_prob), 4),
                "rf_prob": round(float(rf_prob), 4),
                "inst_buying_proxy": float(latest_feature['inst_buying_proxy'].iloc[0]),
                "vol_ratio": float(latest_feature['vol_ratio'].iloc[0]),
                "dist_from_high20": float(latest_feature['dist_from_high20'].iloc[0]),
                **flow_info
            }

            return win_rate, details

        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.error(f"[LocalMLEngine] 预测失败: {e}")
            return 50.0, {"error": str(e)}


    def _calibrated_prob(self, X):
        margin = self.svm_model.decision_function(self.scaler.transform(X))
        if self.calibrator is not None:
            p = float(self.calibrator.predict_proba(np.asarray(margin)[:, None])[0][1])
            return min(0.95, max(0.05, 0.8 * p + 0.2 * self.prior))
        return float(1.0 / (1.0 + np.exp(-np.clip(margin, -8, 8))))


# ----------------------------------------------------------------------
# 内容寻址的「训练 + 预测」精确记忆化（全市场扫描热路径）
# ----------------------------------------------------------------------
# 背景：全市场扫描（market_scan_service / screening_service）对每只候选股都新建
# LocalMLEngine 并现场训练 RandomForest(80 树)+SVC，单只约 100ms；1961 只候选
# 在 GIL 下实测 ~240s，且同日重复扫描、多个选股入口对同一批日线会重复训练。
# 训练与预测都是确定性函数（固定 random_state、无随机采样依赖），因此按
# 「标的 + 日线数值内容哈希」缓存 (win_rate, details) 与重训结果逐值一致；
# 内容变化（新交易日 / 复权修正 / 盘中更新）时哈希变化自动失效，不引入陈旧模型。


def frame_content_hash(df: pd.DataFrame) -> str:
    """日线数值内容哈希：覆盖所有数值列（含 MA/MACD/RSI/turnover 等特征依赖列）。

    逐列 ``is_numeric_dtype(df[c])`` 会为每列构造一次 Series（14 列 ~0.47ms）；直接看
    ``df.dtypes.kind`` 判定数值列（bool/int/uint/float/complex，与 ``is_numeric_dtype``
    同口径）并整块取 float64 字节。取列用 ``iloc[:, 位置数组]``（~0.16ms）而不是
    ``df[列名列表]``（~0.42ms，标签索引走 ``_get_indexer_strict``），摘要与原实现逐位一致。

    快路径：日线帧的数值列都在 NumpyBlock（float64/int/bool）里（指标帧是「原始数值块 +
    指标数值块」两块），直接按列位顺序拼出矩阵，跳过 ``df.dtypes``（构造 Series ~0.1ms）
    与 ``df.iloc[:, pos]``（~0.3ms）；其它布局/混合 dtype 走原路径，两条路径摘要逐位一致。
    """
    if df is None or len(df) == 0:
        return ""
    try:
        pieces = []
        for block in df._mgr.blocks:
            kind = block.dtype.kind
            if kind not in "biuf":
                if kind == "c":
                    pieces = None
                    break
                continue
            values = block.values
            if getattr(values, "ndim", None) != 2:
                pieces = None
                break
            locs = block.mgr_locs.as_array
            for j, col_pos in enumerate(locs):
                pieces.append((int(col_pos), values[j]))
        if pieces is not None:
            if not pieces:
                return ""
            pieces.sort(key=lambda item: item[0])
            columns = df.columns.take([col_pos for col_pos, _ in pieces])
            rows = np.empty((len(pieces), len(df)), dtype=np.float64)
            for j, (_, values) in enumerate(pieces):
                rows[j] = values
            digest = hashlib.blake2b(digest_size=16)
            digest.update(str(len(df)).encode("utf-8"))
            digest.update("\x1f".join(map(str, columns)).encode("utf-8"))
            digest.update(np.ascontiguousarray(rows.T).tobytes())
            return digest.hexdigest()
        pos = np.flatnonzero([dtype.kind in "biufc" for dtype in df.dtypes.to_numpy()])
        if pos.size == 0:
            return ""
        columns = df.columns.take(pos)
        matrix = df.iloc[:, pos].to_numpy(dtype="float64", copy=False)
    except Exception:  # noqa: BLE001 - 无法哈希时退化为不缓存
        return ""
    digest = hashlib.blake2b(digest_size=16)
    digest.update(str(len(df)).encode("utf-8"))
    digest.update("\x1f".join(map(str, columns)).encode("utf-8"))
    digest.update(np.ascontiguousarray(matrix).tobytes())
    return digest.hexdigest()


def _predict_cache_path(code: str) -> Path:
    safe = "".join(ch for ch in str(code) if ch.isalnum() or ch in "-_.")
    return PREDICT_CACHE_DIR / f"{safe}.json"


def _read_predict_cache(code: str) -> Optional[Dict[str, Any]]:
    # 直接 open 并捕获 FileNotFoundError：省掉一次 Path.exists() 的 stat
    # （全市场扫描冷启动要对 ~2000 只候选各读一次，Windows 上 stat ~0.1ms/次）。
    try:
        with open(_predict_cache_path(code), encoding="utf-8") as handle:
            payload = json.load(handle)
        return payload if isinstance(payload, dict) else None
    except (OSError, ValueError):
        return None


def _write_predict_cache(code: str, fingerprint: str, win_rate: float, details: Dict[str, Any]) -> None:
    try:
        PREDICT_CACHE_DIR.mkdir(parents=True, exist_ok=True)
        target = _predict_cache_path(code)
        tmp = target.with_name(f"{target.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        payload = {"fingerprint": fingerprint, "win_rate": win_rate, "details": details}
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False)
        os.replace(tmp, target)
    except Exception as exc:  # noqa: BLE001 - 缓存写失败不影响主流程
        logger.debug(f"[LocalMLEngine] 预测缓存写入失败: {exc}")


def train_and_predict_cached(code: str, df: pd.DataFrame) -> Optional[Tuple[float, Dict[str, Any]]]:
    """训练并预测（带内容寻址记忆化）；训练失败返回 None（与旧链路一致）。"""
    fingerprint = frame_content_hash(df) if code else ""
    if fingerprint:
        with _PREDICT_CACHE_LOCK:
            hit = _PREDICT_CACHE.get(code)
        if hit and hit[0] == fingerprint:
            return hit[1], dict(hit[2])
        disk = _read_predict_cache(code)
        if disk and disk.get("fingerprint") == fingerprint:
            try:
                win_rate = float(disk["win_rate"])
                details = dict(disk.get("details") or {})
            except (KeyError, TypeError, ValueError):
                win_rate, details = None, None
            if win_rate is not None and details is not None:
                with _PREDICT_CACHE_LOCK:
                    if len(_PREDICT_CACHE) >= _PREDICT_CACHE_MAX:
                        _PREDICT_CACHE.clear()
                    _PREDICT_CACHE[code] = (fingerprint, win_rate, details)
                return win_rate, dict(details)

    engine = LocalMLEngine()
    if not engine.train_on_history(df):
        return None
    win_rate, details = engine.predict_future_trend(df)
    if fingerprint and isinstance(details, dict) and "error" not in details:
        with _PREDICT_CACHE_LOCK:
            if len(_PREDICT_CACHE) >= _PREDICT_CACHE_MAX:
                _PREDICT_CACHE.clear()
            _PREDICT_CACHE[code] = (fingerprint, win_rate, dict(details))
        _write_predict_cache(code, fingerprint, win_rate, details)
    return win_rate, details
