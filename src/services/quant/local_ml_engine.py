import logging
import threading
import time
import warnings
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import numpy as np
import pandas as pd

try:
    import joblib
    _JOBLIB_AVAILABLE = True
except ImportError:
    _JOBLIB_AVAILABLE = False

warnings.filterwarnings("ignore", category=UserWarning)

logger = logging.getLogger(__name__)

# 仓库根目录：data 目录一律相对仓库根解析，避免线程/进程 CWD 变化时写到别处。
ROOT = Path(__file__).resolve().parents[3]
MODEL_DIR = ROOT / "data" / "models"
MODEL_TTL_SECONDS = 86400  # 24 小时有效期


class LocalMLEngine:
    """
    本地机器学习预测引擎 (v3.0)

    升级内容（vs v2.0）：
    1. 模型磁盘持久化：训练结果写入 data/models/{code}_ml.pkl，重启免重训
    2. 24h TTL 校验：过期自动重训，无过期则直接加载
    3. 增量 online_update：每日新数据触发轻量更新（仅更新特征分布）
    4. 扩展特征集：新增换手率Z-score、量价背离指数、20日高低点距离
    5. 机构资金代理 Online Fit：通过滑动窗口 OLS 拟合主力买入规律
    """

    def __init__(self):
        # sklearn 导入约 1.5s：本模块会被 API 启动链（量化路由）导入，
        # 但模型只有在真正训练/推理时才需要，故把导入推迟到实例化时。
        from sklearn.ensemble import RandomForestClassifier
        from sklearn.preprocessing import StandardScaler
        from sklearn.svm import SVC

        self.scaler = StandardScaler()
        self.svm_model = SVC(probability=True, kernel='rbf', random_state=42, C=1.5)
        self.rf_model = RandomForestClassifier(n_estimators=80, max_depth=6, random_state=42, n_jobs=-1)
        self.is_trained = False
        self.flow_coef: Optional[np.ndarray] = None  # 资金流向拟合系数 [slope, intercept]
        self._trained_at: float = 0.0

    # ------------------------------------------------------------------
    # 特征工程（v3.0 扩展版）
    # ------------------------------------------------------------------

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

        features = features.ffill().bfill().fillna(0)
        return features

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

            future_ret = close.pct_change(3).shift(-3).fillna(0)

            X = flow_signal.iloc[-self.FLOW_FIT_WINDOW:].values
            y = future_ret.iloc[-self.FLOW_FIT_WINDOW:].values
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

            return {
                "inst_dominance": round(inst_dominance, 3),
                "smart_money_flow": round(latest_flow, 4),
                "predicted_3d_return_pct": round(predicted_return * 100, 2),
                "flow_trend": flow_trend,
            }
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
                "svm_model": self.svm_model,
                "rf_model": self.rf_model,
                "scaler": self.scaler,
                "flow_coef": self.flow_coef,
                "trained_at": self._trained_at,
            }
            joblib.dump(payload, self._model_path(code))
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
            self.svm_model = payload["svm_model"]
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
        if self._load_model(code):
            return True
        success = self.train_on_history(df)
        if success:
            self.save_model(code)
        return success

    def train_on_history(self, df: pd.DataFrame) -> bool:
        """基于历史数据训练模型（标签：未来3天最高收益 > 2%）"""
        try:
            features = self._extract_features(df)
            if features.empty or len(features) < 60:
                return False

            future_high = df['high'].shift(-3).rolling(3).max() if 'high' in df.columns else df['close'].shift(-3)
            future_return = (future_high - df['close']) / (df['close'] + 1e-8)
            y = (future_return > 0.02).astype(int)

            X = features.iloc[:-3]
            y = y.iloc[:-3]

            if len(X) < 50 or len(y.unique()) < 2:
                return False

            X_scaled = self.scaler.fit_transform(X)
            self.svm_model.fit(X_scaled, y)
            self.rf_model.fit(X, y)
            self.is_trained = True
            self._trained_at = time.time()

            # 同步更新资金流拟合
            self.online_fit_fund_flow(df)

            return True
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.error(f"[LocalMLEngine] 训练失败: {e}")
            return False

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
                # 重新拟合 scaler 分布（不改变模型权重）
                self.scaler.fit(features)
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
            features = self._extract_features(df)
            if features.empty:
                return 50.0, {"error": "Feature extraction failed"}

            latest_feature = features.iloc[-1:]
            svm_prob = self.svm_model.predict_proba(self.scaler.transform(latest_feature))[0][1]
            rf_prob = self.rf_model.predict_proba(latest_feature)[0][1]

            # 融合：RF 60%, SVM 40%
            ensemble_prob = (rf_prob * 0.6) + (svm_prob * 0.4)
            win_rate = float(ensemble_prob * 100)

            # 资金流信息：始终按当前 df 重新拟合，保证 details 与最新数据一致。
            # 旧实现在 self.flow_coef 已有值（即训练之后的常态）时返回中性占位字典，
            # 该占位字典还缺少 predicted_3d_return_pct，导致资金流结论永远到不了下游。
            flow_info = self.online_fit_fund_flow(df)

            details = {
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
