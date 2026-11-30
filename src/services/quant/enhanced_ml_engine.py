import logging
import time
from pathlib import Path
from typing import Any, Dict, Tuple

import numpy as np
import pandas as pd

from src.services.quant.local_ml_engine import MODEL_DIR, MODEL_TTL_SECONDS, LocalMLEngine
from src.utils.indicators import macd as calc_macd

try:
    import joblib
    _JOBLIB_AVAILABLE = True
except ImportError:
    _JOBLIB_AVAILABLE = False


def _load_xgboost():
    """按需导入 xgboost：它会在导入期连带拉起 sklearn（合计约 2s），
    而本模块只被量化路由引用、模型要到真正训练时才需要。"""
    try:
        import xgboost
    except ImportError:
        return None
    return xgboost


def _load_lightgbm():
    try:
        import lightgbm
    except ImportError:
        return None
    return lightgbm

logger = logging.getLogger(__name__)


class EnhancedMLEngine:
    """
    增强版本地ML引擎 (v3.1)

    三模融合架构：
    ┌─────────────────────────────────────────┐
    │  base_engine  (SVM+RF)   40% → 自适应   │
    │  xgb_model   (XGBoost)   35% → 自适应   │
    │  lgb_model   (LightGBM)  25% → 自适应   │
    └─────────────────────────────────────────┘
    权重自适应：基于每个模型最近 30 次预测的「校准准确率」动态调整权重，
    高准确率模型获得更多话语权。

    适用条件：历史数据 > 150 天。不足则降级到 base_engine。
    """

    MIN_TRAINING_BARS = 150
    WEIGHT_CALIBRATION_WINDOW = 30   # 用于权重校准的历史预测窗口

    def __init__(self):
        self.base_engine = LocalMLEngine()

        # 惰性导入 xgboost / lightgbm（合计约 2s+，且 xgboost 会连带 sklearn）
        self._xgb = _load_xgboost()
        self._lgb = _load_lightgbm()

        # XGBoost 分类器
        self.xgb_model = self._xgb.XGBClassifier(
            n_estimators=150, max_depth=5, learning_rate=0.05,
            subsample=0.8, colsample_bytree=0.8,
            use_label_encoder=False, eval_metric='logloss',
            random_state=42, verbosity=0
        ) if self._xgb is not None else None

        # LightGBM 分类器
        self.lgb_model = self._lgb.LGBMClassifier(
            n_estimators=150, max_depth=5, learning_rate=0.05,
            subsample=0.8, colsample_bytree=0.8,
            random_state=42, verbose=-1
        ) if self._lgb is not None else None

        self.is_enhanced_trained = False
        self._trained_at: float = 0.0
        self._feature_cols: list = []

        # 自适应权重（初始默认值）
        self._weights: Dict[str, float] = {
            "base": 0.40,
            "xgb": 0.35,
            "lgb": 0.25,
        }
        # 校准历史：每个模型最近 N 次预测 (predicted_prob, actual_label)
        self._calibration_history: Dict[str, list] = {"base": [], "xgb": [], "lgb": []}

    # ------------------------------------------------------------------
    # 特征工程（20 维完整版）
    # ------------------------------------------------------------------

    def _extract_features(self, df: pd.DataFrame) -> pd.DataFrame:
        if df.empty or len(df) < self.MIN_TRAINING_BARS:
            return pd.DataFrame()

        close = pd.to_numeric(df['close'], errors='coerce')
        high  = pd.to_numeric(df.get('high', close), errors='coerce')
        low   = pd.to_numeric(df.get('low', close), errors='coerce')
        volume = pd.to_numeric(df.get('volume', pd.Series(1.0, index=df.index)), errors='coerce')

        feat = pd.DataFrame(index=df.index)

        # 动量
        for p in [3, 5, 10, 20]:
            feat[f'mom_{p}'] = close.pct_change(p)

        # 均线偏离
        for ma in [5, 10, 20, 60]:
            key = f'MA{ma}'
            ma_v = df[key] if key in df.columns else close.rolling(ma).mean()
            feat[f'bias_{ma}'] = (close - ma_v) / (ma_v + 1e-8)

        # 量比 + 机构代理
        vol_ma5 = volume.rolling(5).mean()
        feat['vol_ratio'] = volume / vol_ma5.replace(0, np.nan)
        price_chg = close.pct_change()
        feat['inst_buy'] = np.where(
            (feat['vol_ratio'] > 1.5) & (price_chg > 0.03), 1.0,
            np.where(feat['vol_ratio'] < 0.8, -0.5, 0.0)
        )

        # 波动率
        feat['volatility_10'] = price_chg.rolling(10).std()

        # MACD / RSI
        if 'MACD_hist' in df.columns:
            macd = pd.to_numeric(df['MACD_hist'], errors='coerce')
            feat['macd_hist'] = macd
            feat['macd_accel'] = macd.diff(3)
        if 'RSI14' in df.columns:
            feat['rsi'] = pd.to_numeric(df['RSI14'], errors='coerce')

        # 周线 MACD 方向
        try:
            wc = close.resample('W-FRI').last().reindex(close.index, method='ffill')
            # 口径见 src.utils.indicators.macd；此处只判 DIF 与 DEA 的相对位置，
            # 柱的缩放因子不影响该判定。本函数内已有局部变量 `macd`，故用别名。
            w_dif, w_dea, _ = calc_macd(wc)
            feat['weekly_macd_bull'] = (w_dif > w_dea).astype(float)
        except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.debug("特征计算失败（按默认 0.5）")
            feat['weekly_macd_bull'] = 0.5

        # 5日大单净买
        big_buy = ((feat['vol_ratio'] > 1.8) & (price_chg > 0.02)).astype(float)
        feat['big_buy_5d'] = big_buy.rolling(5).sum()

        # 换手率 Z-score
        if 'turnover' in df.columns:
            t = pd.to_numeric(df['turnover'], errors='coerce')
            feat['turnover_z'] = (t - t.rolling(20).mean()) / (t.rolling(20).std() + 1e-8)
        else:
            feat['turnover_z'] = 0.0

        # 量价背离
        feat['pv_div'] = price_chg - volume.pct_change().clip(-1, 1)

        # 布林带宽度变化
        bb_w = (2 * close.rolling(20).std()) / (close.rolling(20).mean() + 1e-8)
        feat['bb_width_chg'] = bb_w.pct_change(5)

        # 20日高低点距离
        feat['dist_hi20'] = (close - close.rolling(20).max()) / (close.rolling(20).max() + 1e-8)
        feat['dist_lo20'] = (close - close.rolling(20).min()) / (close.rolling(20).min() + 1e-8)

        # 日内振幅
        feat['intraday_range'] = (high - low) / (close + 1e-8)

        return feat.ffill().bfill().fillna(0)

    # ------------------------------------------------------------------
    # 机构资金 Online Fit
    # ------------------------------------------------------------------

    def fit_institutional_flow(self, df: pd.DataFrame) -> Dict[str, Any]:
        """机构资金流拟合：委托给 LocalMLEngine 的唯一实现。

        此处原先与 LocalMLEngine.online_fit_fund_flow 各有一份 OLS（窗口 60/80、
        信号定义与 dominance 系数均不同），现已收敛为一处，避免口径分叉。
        """
        return self.base_engine.online_fit_fund_flow(df)

    # ------------------------------------------------------------------
    # 自适应权重
    # ------------------------------------------------------------------

    def _update_adaptive_weights(self) -> None:
        """
        基于最近 WEIGHT_CALIBRATION_WINDOW 次预测的 Brier Score 动态调整权重。
        Brier Score 越低 → 准确率越高 → 权重越大。
        """
        scores = {}
        for name, hist in self._calibration_history.items():
            if len(hist) < 5:
                scores[name] = 0.5  # 不足5次则给中性分
                continue
            recent = hist[-self.WEIGHT_CALIBRATION_WINDOW:]
            # Brier Score = mean( (prob - actual)^2 )，越小越好
            bs = np.mean([(p - a) ** 2 for p, a in recent])
            # 转换为"准确度"：1 - brier（越大越好）
            scores[name] = max(0.01, 1.0 - bs)

        total = sum(scores.values())
        if total > 0:
            self._weights = {k: v / total for k, v in scores.items()}
            logger.debug(f"[EnhancedML] adaptive weights updated: {self._weights}")

    def record_calibration(self, model_name: str, predicted_prob: float, actual_label: int) -> None:
        """
        记录一次预测结果，用于权重校准。
        在持仓结果已知（如3天后）后调用。
        """
        if model_name in self._calibration_history:
            self._calibration_history[model_name].append((predicted_prob, actual_label))
            # 超出窗口则裁剪
            if len(self._calibration_history[model_name]) > self.WEIGHT_CALIBRATION_WINDOW * 2:
                self._calibration_history[model_name] = \
                    self._calibration_history[model_name][-self.WEIGHT_CALIBRATION_WINDOW:]
            self._update_adaptive_weights()

    # ------------------------------------------------------------------
    # 训练与持久化
    # ------------------------------------------------------------------

    def _model_path(self, code: str) -> Path:
        MODEL_DIR.mkdir(parents=True, exist_ok=True)
        return MODEL_DIR / f"{code}_enhanced_v2.pkl"

    def _try_load(self, code: str) -> bool:
        if not _JOBLIB_AVAILABLE:
            return False
        path = self._model_path(code)
        if not path.exists():
            return False
        try:
            payload = joblib.load(path)
            if time.time() - payload.get("trained_at", 0) > MODEL_TTL_SECONDS:
                return False
            self.xgb_model = payload.get("xgb_model", self.xgb_model)
            self.lgb_model = payload.get("lgb_model", self.lgb_model)
            self._feature_cols = payload.get("feature_cols", [])
            self._weights = payload.get("weights", self._weights)
            self._calibration_history = payload.get("cal_history", self._calibration_history)
            self._trained_at = payload["trained_at"]
            self.is_enhanced_trained = True
            return True
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning(f"[EnhancedML] load failed: {e}")
            return False

    def _save(self, code: str) -> None:
        if not _JOBLIB_AVAILABLE:
            return
        try:
            joblib.dump({
                "xgb_model": self.xgb_model,
                "lgb_model": self.lgb_model,
                "feature_cols": self._feature_cols,
                "weights": self._weights,
                "cal_history": self._calibration_history,
                "trained_at": self._trained_at,
            }, self._model_path(code))
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning(f"[EnhancedML] save failed: {e}")

    def _build_labels(self, df: pd.DataFrame) -> pd.Series:
        future_high = df['high'].shift(-3).rolling(3).max() if 'high' in df.columns else df['close'].shift(-3)
        return (((future_high - df['close']) / (df['close'] + 1e-8)) > 0.02).astype(int)

    def _train_enhanced(self, code: str, df: pd.DataFrame) -> bool:
        try:
            features = self._extract_features(df)
            if features.empty or len(features) < self.MIN_TRAINING_BARS:
                return False

            y = self._build_labels(df)
            X = features.iloc[:-3]
            y = y.iloc[:-3]

            if len(X) < 100 or len(y.unique()) < 2:
                return False

            self._feature_cols = list(X.columns)

            if self._xgb is not None and self.xgb_model is not None:
                self.xgb_model.fit(X, y)

            if self._lgb is not None and self.lgb_model is not None:
                self.lgb_model.fit(X, y)

            self.is_enhanced_trained = True
            self._trained_at = time.time()
            self._save(code)
            return True
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.error(f"[EnhancedML] training failed: {e}")
            return False

    def load_or_train(self, code: str, df: pd.DataFrame) -> bool:
        base_ok = self.base_engine.load_or_train(code, df)
        if len(df) < self.MIN_TRAINING_BARS:
            return base_ok
        if self._try_load(code):
            return True
        return self._train_enhanced(code, df) or base_ok

    # ------------------------------------------------------------------
    # 三模融合预测（自适应权重）
    # ------------------------------------------------------------------

    def predict_future_trend(self, df: pd.DataFrame) -> Tuple[float, Dict[str, Any]]:
        """
        三模融合预测：base(SVM+RF) + XGBoost + LightGBM，权重自适应调整。
        """
        base_win_rate, base_details = self.base_engine.predict_future_trend(df)
        base_prob = base_win_rate / 100.0

        if not self.is_enhanced_trained:
            base_details["mode"] = "base_only"
            return base_win_rate, base_details

        try:
            features = self._extract_features(df)
            if features.empty:
                base_details["mode"] = "base_only"
                return base_win_rate, base_details

            latest = features.iloc[-1:]
            for col in self._feature_cols:
                if col not in latest.columns:
                    latest[col] = 0.0
            latest = latest[self._feature_cols]

            probs: Dict[str, float] = {"base": base_prob}

            if self._xgb is not None and self.xgb_model is not None:
                try:
                    probs["xgb"] = float(self.xgb_model.predict_proba(latest)[0][1])
                except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                    logger.debug("xgb 推理失败（回退 base_prob）")
                    probs["xgb"] = base_prob

            if self._lgb is not None and self.lgb_model is not None:
                try:
                    probs["lgb"] = float(self.lgb_model.predict_proba(latest)[0][1])
                except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                    logger.debug("lgb 推理失败（回退 base_prob）")
                    probs["lgb"] = base_prob

            # 仅对有值的模型做融合
            active = {k: v for k, v in self._weights.items() if k in probs}
            total_w = sum(active.values())
            ensemble_prob = sum(probs[k] * w for k, w in active.items()) / (total_w + 1e-9)
            win_rate = float(ensemble_prob * 100)

            flow_info = self.fit_institutional_flow(df)

            details = {
                **base_details,
                "xgb_prob": round(probs.get("xgb", base_prob), 4),
                "lgb_prob": round(probs.get("lgb", base_prob), 4),
                "ensemble_win_rate": round(win_rate, 2),
                "adaptive_weights": {k: round(v, 3) for k, v in self._weights.items()},
                "mode": "triple_model",
                **flow_info,
            }
            return win_rate, details

        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.error(f"[EnhancedML] predict failed, fallback to base: {e}")
            base_details["mode"] = "base_fallback"
            return base_win_rate, base_details
