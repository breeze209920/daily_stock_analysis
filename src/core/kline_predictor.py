import hashlib
import logging
import os
from typing import Any, Dict, List, Optional, Tuple
import pandas as pd
import numpy as np

logger = logging.getLogger(__name__)

# ── climax 阈值（env 可调，支撑台账滚动再校准落地）────────────────────────
# 默认与 v3.3 实证校准一致：3 日涨幅>3%、%B>0.9、贴 20 日高点 2% 内。
# 当 recalibration_advice 的 climax_threshold 给出调整建议时，
# 可直接通过环境变量覆盖，无需改代码：
#   KLINE_CLIMAX_RET3_THRESHOLD / KLINE_CLIMAX_PCTB_THRESHOLD / KLINE_CLIMAX_NEAR_HIGH_PCT
DEFAULT_CLIMAX_RET3_THRESHOLD = 3.0
DEFAULT_CLIMAX_PCTB_THRESHOLD = 0.9
DEFAULT_CLIMAX_NEAR_HIGH_PCT = 0.98


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, ""))
    except (TypeError, ValueError):
        return default


# 操作信号 → 方向漂移锚定（%/日）：引擎价格外推的方向基准
_ACTION_DRIFT_PCT = {
    "strong_buy": 0.45,
    "buy": 0.28,
    "hold": 0.08,
    "watch": -0.18,
    "reduce": -0.35,
    "sell": -0.45,
    "strong_sell": -0.60,
}

# 动作中文名（用于可解释文案）
_ACTION_CN = {
    "strong_buy": "强买",
    "buy": "买入",
    "hold": "持有",
    "watch": "观望",
    "reduce": "减仓",
    "sell": "卖出",
    "strong_sell": "强卖",
}


class KLinePredictor:
    """
    高精度 K 线量化预测引擎 v3.3
    ─────────────────────────────
    v3.3（本轮）核心增强：
    1. 情绪高潮(climax)修正（分桶校准驱动）：80-100 强共振档内若叠加
       「MACD 柱加速 / 贴近 20 日高点 / 3 日急涨 / 布林高位」高潮旗标，
       说明强共振出现在情绪顶部——1 旗标 -8 分、2 旗标降级中性（50）、
       3+ 旗标转偏空（32）；动作同步降级（2 旗标强买→买入、3+ 旗标→观望）。
       校准依据：4 只蓝筹 1080 样本 80-100 档内 0/1 旗标 3 日上涨概率
       50.0%/52.4%，2/3/4 旗标骤降至 42.1%/41.3%/25.7%（4 旗标 3 日均收益
       -1.25%，情绪顶部特征）；修正后整体 3 日方向命中率 51.2% → 54.4%。

    v3.2（上一轮）相比 v3.1 的核心增强：
    1. 乖离修正（分桶校准驱动）：价格远离 MA20（乖离 >8%）扣 6 分、强买降级，
       修复「高位追涨 → 80+ 高分但实际收益为负」的过度自信；深跌负乖离小幅加分
    v3.1 核心增强：
    1. 多周期共振：新增周线维度（W-FRI 重采样）——12 周均线趋势 + 周线 MACD
       作为日线信号的确认/压制因子（周线多头加分、空头压制买点）
    2. 三情景外推同步周线修正：周线多头抬升日漂移下限、空头压低上限

    v3.0 核心能力：
    1. 对称多空：补齐空头判定（sell / strong_sell），不再只做多头
    2. 多日确认：MACD 连续翻色、连续站上/跌破 MA20 作为信号确认窗口
    3. 综合评分：输出 0-100 score / confidence / bias，供下游量化使用
    4. 支撑压力：输出关键价位列表，供止损/目标/外推锚定
    5. 三情景外推：project_paths 生成基准/乐观/悲观路径（均值回归+支撑压力锚定）
    """

    def __init__(
        self,
        rr_threshold: float = 1.5,
        climax_ret3_threshold: Optional[float] = None,
        climax_pctb_threshold: Optional[float] = None,
        climax_near_high_pct: Optional[float] = None,
        weight_adjustments: Optional[Dict[str, int]] = None,
    ):
        self.rr_threshold = rr_threshold
        # 滚动窗口权重校准（长期路线图）：构造参数 > 已落地状态文件（短期 1 日口径）> 无
        self.weight_adjustments = (
            {str(k): int(v) for k, v in (weight_adjustments or {}).items()}
            if weight_adjustments is not None
            else self._load_weight_adjustments()
        )
        # climax 阈值：构造参数 > 环境变量 > 实证校准默认值（供台账再校准落地）
        self.climax_ret3_threshold = (
            climax_ret3_threshold
            if climax_ret3_threshold is not None
            else _env_float("KLINE_CLIMAX_RET3_THRESHOLD", DEFAULT_CLIMAX_RET3_THRESHOLD)
        )
        self.climax_pctb_threshold = (
            climax_pctb_threshold
            if climax_pctb_threshold is not None
            else _env_float("KLINE_CLIMAX_PCTB_THRESHOLD", DEFAULT_CLIMAX_PCTB_THRESHOLD)
        )
        self.climax_near_high_pct = (
            climax_near_high_pct
            if climax_near_high_pct is not None
            else _env_float("KLINE_CLIMAX_NEAR_HIGH_PCT", DEFAULT_CLIMAX_NEAR_HIGH_PCT)
        )

    @staticmethod
    def _load_weight_adjustments() -> Dict[str, int]:
        """读取已落地的滚动窗口权重校准（短期 1 日口径）；无文件/失败返回空。

        有界应用设计：无状态文件时行为与历史完全一致；调整仅限
        candle_bias / weekly / macd2d 三个台账可量化维度，步进 ±2 封顶。
        """
        try:
            from src.services.weight_calibration_service import load_calibration

            cal = load_calibration()
            return dict(cal.get("1d") or {})
        except Exception as exc:  # noqa: BLE001 - 校准读取失败不影响引擎
            logger.debug("[KLinePredictor] 权重校准读取失败: %s", exc)
            return {}

    # ────────────────────────────────────────────────────────────────────────
    # 情绪高潮(climax)纯函数（v3.3，可独立单测）
    # ────────────────────────────────────────────────────────────────────────
    @staticmethod
    def compute_climax_flags(
        macd_hist: float,
        macd_hist_prev3: float,
        close: float,
        high_20: float,
        ret3_pct: float,
        pct_b: float,
        ret3_threshold: float = DEFAULT_CLIMAX_RET3_THRESHOLD,
        pctb_threshold: float = DEFAULT_CLIMAX_PCTB_THRESHOLD,
        near_high_pct: float = DEFAULT_CLIMAX_NEAR_HIGH_PCT,
    ) -> int:
        """计算情绪高潮旗标数（0-4）：
        - accel   MACD 柱较 3 根前放大（动量加速=赶顶）
        - near_hi 收盘价距 20 日高点 near_high_pct（默认 2%）以内（追高盘拥挤）
        - ret3    3 日涨幅 >ret3_threshold（默认 3%，短期急涨）
        - b_high  布林 %B >pctb_threshold（默认 0.9，轨道上沿）
        阈值均取严格大于/小于，边界值不触发（3.0% 与 0.9 不触发）。
        """
        flags = 0
        if macd_hist > macd_hist_prev3:
            flags += 1
        if high_20 > 0 and close >= high_20 * near_high_pct:
            flags += 1
        if ret3_pct > ret3_threshold:
            flags += 1
        if pct_b > pctb_threshold:
            flags += 1
        return flags

    @staticmethod
    def apply_climax_correction(
        score: float,
        climax_flags: int,
        detail: List[str],
    ) -> float:
        """强共振档（score>=80）情绪高潮降级：
        1 旗标 -8 分；2 旗标降级中性（50）；3+ 旗标转偏空（32）。
        非强共振档（<80）不受影响，避免误伤 60-79 正常买点。
        """
        if score < 80 or climax_flags <= 0:
            return score
        if climax_flags == 1:
            detail.append("强共振但情绪升温(1旗标)，评分略降")
            return score - 8.0
        if climax_flags == 2:
            detail.append("强共振遇情绪高潮(2旗标)，降级中性等回踩")
            return 50.0
        detail.append(f"强共振深度情绪高潮({climax_flags}旗标)，转偏空防回调")
        return 32.0

    # ────────────────────────────────────────────────────────────────────────
    # 指标计算（与 v2.0 一致）
    # ────────────────────────────────────────────────────────────────────────
    def _compute_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        df = df.copy()
        if len(df) < 20:
            return df

        close, high, low, vol = df['close'], df['high'], df['low'], df['volume']

        # 1. MA20 & Slope
        df['ma20'] = close.rolling(20).mean()
        df['ma20_slope'] = df['ma20'].diff(3)

        # 2. Bollinger Bands
        boll_std = close.rolling(20).std()
        df['boll_upper'] = df['ma20'] + 2 * boll_std
        df['boll_lower'] = df['ma20'] - 2 * boll_std
        boll_range = df['boll_upper'] - df['boll_lower']
        df['boll_pct_b'] = np.where(boll_range == 0, 0.5, (close - df['boll_lower']) / boll_range)

        # 3. ATR (14)
        tr1 = high - low
        tr2 = (high - df['close'].shift(1)).abs()
        tr3 = (low - df['close'].shift(1)).abs()
        tr = pd.DataFrame({'tr1': tr1, 'tr2': tr2, 'tr3': tr3}).max(axis=1)
        df['atr14'] = tr.rolling(14).mean()

        # 4. MACD
        exp1 = close.ewm(span=12, adjust=False).mean()
        exp2 = close.ewm(span=26, adjust=False).mean()
        macd = exp1 - exp2
        macd_signal = macd.ewm(span=9, adjust=False).mean()
        df['macd_dif'] = macd
        df['macd_dea'] = macd_signal
        df['macd_hist'] = macd - macd_signal

        # 5. KDJ
        low_min = low.rolling(window=9, min_periods=1).min()
        high_max = high.rolling(window=9, min_periods=1).max()
        rsv = np.where((high_max - low_min) == 0, 0, 100 * (close - low_min) / (high_max - low_min))
        rsv_s = pd.Series(rsv, index=close.index)
        df['kdj_k'] = rsv_s.ewm(com=2, adjust=False).mean()
        df['kdj_d'] = df['kdj_k'].ewm(com=2, adjust=False).mean()
        df['kdj_j'] = 3 * df['kdj_k'] - 2 * df['kdj_d']

        # 6. Vol Ratio
        vol_ma5_prev = vol.shift(1).rolling(5).mean()
        df['vol_ratio'] = np.where(vol_ma5_prev == 0, 1.0, vol / vol_ma5_prev)

        return df

    # ────────────────────────────────────────────────────────────────────────
    # K 线形态（与 v2.0 一致）
    # ────────────────────────────────────────────────────────────────────────
    def _detect_pattern(self, df: pd.DataFrame) -> Tuple[str, str]:
        if len(df) < 3:
            return "", "中性"

        o, h, l, c = df['open'].iloc[-1], df['high'].iloc[-1], df['low'].iloc[-1], df['close'].iloc[-1]
        o1, c1 = df['open'].iloc[-2], df['close'].iloc[-2]
        o2, c2 = df['open'].iloc[-3], df['close'].iloc[-3]

        body = abs(c - o)
        body1 = abs(c1 - o1)
        body2 = abs(c2 - o2)
        rng = h - l

        if rng <= 0:
            return "", "中性"

        upper_shadow = h - max(o, c)
        lower_shadow = min(o, c) - l

        if c > o and c2 < o2 and body1 <= 0.5 * max(body2, 1e-9) and c > (o2 + c2) / 2:
            return "早晨之星", "看涨"
        if c < o and c2 > o2 and body1 <= 0.5 * max(body2, 1e-9) and c < (o2 + c2) / 2:
            return "黄昏之星", "看跌"
        if c > o and c1 < o1 and c >= max(o1, c1) and o <= min(o1, c1) and body > body1:
            return "看涨吞没", "看涨"
        if c < o and c1 > o1 and c <= min(o1, c1) and o >= max(o1, c1) and body > body1:
            return "看跌吞没", "看跌"
        if body > 0:
            if lower_shadow >= 2 * body and upper_shadow <= body:
                return "锤头线", "看涨"
            if upper_shadow >= 2 * body and lower_shadow <= body:
                return "射击之星", "看跌"
        if body <= 0.1 * rng:
            return "十字星", "中性"
        return "", "中性"

    # ────────────────────────────────────────────────────────────────────────
    # 多周期共振：日线 → 周线（W-FRI）指标
    # ────────────────────────────────────────────────────────────────────────
    def _compute_weekly(self, df: pd.DataFrame) -> Optional[Dict[str, Any]]:
        """
        将日线重采样为周线（W-FRI，以周五收盘为一周），返回最新周线状态。

        - 周线趋势：收盘 vs 12 周均线（≈60 交易日）与均线斜率 → up/down/flat
        - 周线 MACD（12/26/9，按周线周期）：需 ≥30 根周线（≈半年），
          不足时对应维度不输出，不影响日线主流程
        """
        try:
            if df is None or len(df) < 30:
                return None
            ts_col = "timestamps" if "timestamps" in df.columns else "date"
            if ts_col not in df.columns:
                return None
            tmp = df.copy()
            tmp[ts_col] = pd.to_datetime(tmp[ts_col])
            weekly = tmp.set_index(ts_col).resample("W-FRI").agg({
                "open": "first",
                "high": "max",
                "low": "min",
                "close": "last",
                "volume": "sum",
            }).dropna(subset=["close"])
            if len(weekly) < 8:
                return None

            last_close = float(weekly["close"].iloc[-1])
            ma12 = weekly["close"].rolling(12).mean()
            ma12_slope = ma12.diff(3)
            last_ma12 = float(ma12.iloc[-1]) if not pd.isna(ma12.iloc[-1]) else None
            last_slope = float(ma12_slope.iloc[-1]) if not pd.isna(ma12_slope.iloc[-1]) else None

            state: Dict[str, Any] = {
                "available": True,
                "weeks": len(weekly),
                "close": round(last_close, 4),
                "ma12": round(last_ma12, 4) if last_ma12 is not None else None,
            }
            if last_ma12 is not None and last_close > last_ma12 and last_slope is not None and last_slope > 0:
                state["trend"] = "up"
            elif last_ma12 is not None and last_close < last_ma12 and last_slope is not None and last_slope < 0:
                state["trend"] = "down"
            else:
                state["trend"] = "flat"

            if len(weekly) >= 30:
                exp1 = weekly["close"].ewm(span=12, adjust=False).mean()
                exp2 = weekly["close"].ewm(span=26, adjust=False).mean()
                dif = exp1 - exp2
                dea = dif.ewm(span=9, adjust=False).mean()
                hist = dif - dea
                state["macd_dif"] = round(float(dif.iloc[-1]), 4)
                state["macd_dea"] = round(float(dea.iloc[-1]), 4)
                state["macd_hist"] = round(float(hist.iloc[-1]), 4)
                state["macd_bullish"] = bool(dif.iloc[-1] > dea.iloc[-1] and hist.iloc[-1] > 0)
                state["macd_bearish"] = bool(dif.iloc[-1] < dea.iloc[-1] and hist.iloc[-1] < 0)
            return state
        except Exception as exc:
            logger.debug("[KLinePredictor] 周线指标计算失败: %s", exc)
            return None

    # ────────────────────────────────────────────────────────────────────────
    # 信号评估 v3.1（对称多空 + 多日确认 + 评分/置信度 + 多周期共振）
    # ────────────────────────────────────────────────────────────────────────
    def evaluate_signal(self, df: pd.DataFrame) -> Dict[str, Any]:
        result: Dict[str, Any] = {
            "action": "hold",
            "reason": "数据不足或无明显信号",
            "stop_loss": None,
            "target_price": None,
            "rr_ratio": None,
            "metrics": {},
            # v3.0 新增字段
            "score": 50.0,
            "confidence": 0.0,
            "bias": "中性",
            "support_levels": [],
            "resistance_levels": [],
            "signal_detail": [],
        }

        if df is None or len(df) < 30:
            return result

        df_ind = self._compute_indicators(df)
        last = df_ind.iloc[-1]

        close = float(last.get('close', 0) or 0)
        ma20 = float(last.get('ma20', 0) or 0)
        ma20_slope = float(last.get('ma20_slope', 0) or 0)
        macd_dif = float(last.get('macd_dif', 0) or 0)
        macd_dea = float(last.get('macd_dea', 0) or 0)
        macd_hist = float(last.get('macd_hist', 0) or 0)
        kdj_j = float(last.get('kdj_j', 0) or 0)
        kdj_k = float(last.get('kdj_k', 0) or 0)
        atr14 = float(last.get('atr14', 0) or 0)
        vol_ratio = float(last.get('vol_ratio', 1.0) or 1.0)
        pct_b = float(last.get('boll_pct_b', 0.5) or 0.5)
        boll_upper = float(last.get('boll_upper', 0) or 0)
        boll_lower = float(last.get('boll_lower', 0) or 0)

        pattern_name, pattern_bias = self._detect_pattern(df_ind)

        # ── 多周期共振：周线趋势与周线 MACD（v3.1）────────────────────────
        weekly = self._compute_weekly(df)
        weekly_state = weekly if weekly is not None else {"available": False}
        weekly_trend = weekly_state.get("trend")

        # ── 多日确认窗口 ────────────────────────────────────────────────────
        macd_hist_series = df_ind['macd_hist'].dropna()
        macd_bull_2d = bool((macd_hist_series.tail(2) > 0).all())
        macd_bear_2d = bool((macd_hist_series.tail(2) < 0).all())
        close_vs_ma20 = (df_ind['close'] - df_ind['ma20']).dropna()
        above_ma20_days = int((close_vs_ma20.tail(3) > 0).sum())
        below_ma20_days = int((close_vs_ma20.tail(3) < 0).sum())

        # ── 支撑 / 压力位（局部极值 + MA20 + 布林轨道）─────────────────────
        support_set: set = {round(ma20, 2)} if ma20 > 0 else set()
        resistance_set: set = {round(ma20, 2)} if ma20 > 0 else set()
        if boll_lower > 0:
            support_set.add(round(boll_lower, 2))
        if boll_upper > 0:
            resistance_set.add(round(boll_upper, 2))
        support_set.add(round(float(df_ind['low'].tail(20).min()), 2))
        resistance_set.add(round(float(df_ind['high'].tail(20).max()), 2))
        support_levels = sorted(support_set)
        resistance_levels = sorted(resistance_set)

        result["metrics"] = {
            "close": close, "ma20": ma20, "atr14": atr14,
            "macd_dif": macd_dif, "macd_dea": macd_dea,
            "macd_hist": macd_hist, "kdj_j": kdj_j, "kdj_k": kdj_k,
            "vol_ratio": vol_ratio, "boll_pct_b": pct_b,
            "candle_pattern": pattern_name, "candle_bias": pattern_bias,
            "macd_bull_2d": macd_bull_2d, "macd_bear_2d": macd_bear_2d,
            "above_ma20_days": above_ma20_days, "below_ma20_days": below_ma20_days,
            "weekly_trend": weekly_trend,
            "weekly_macd_bullish": bool(weekly_state.get("macd_bullish")),
            "weekly_macd_bearish": bool(weekly_state.get("macd_bearish")),
        }
        result["support_levels"] = support_levels[-3:]
        result["resistance_levels"] = resistance_levels[:3]
        result["weekly"] = weekly_state

        if pd.isna(ma20) or pd.isna(atr14) or atr14 <= 0 or close <= 0:
            return result

        # ── 复合止损：局部极小值 与 ATR（与 v2.0 一致）────────────────────
        local_min_20 = float(df_ind['low'].tail(20).min())
        abs_stop = close - 2 * atr14
        morph_stop = local_min_20 - 0.5 * atr14
        stop_loss = max(abs_stop, morph_stop)
        if close - stop_loss < atr14:
            stop_loss = abs_stop
        target_price = close + 3 * atr14

        risk = close - stop_loss
        reward = target_price - close
        rr = reward / risk if risk > 0 else 0

        result["stop_loss"] = round(stop_loss, 2)
        result["target_price"] = round(target_price, 2)
        result["rr_ratio"] = round(rr, 2)

        # ── 综合评分（0-100，50 中性）─────────────────────────────────────
        score = 50.0
        detail: List[str] = []
        if close > ma20:
            score += 12
            detail.append("价格站上MA20")
        else:
            score -= 12
            detail.append("价格跌破MA20")
        if ma20_slope > 0:
            score += 10
            detail.append("MA20向上")
        else:
            score -= 10
            detail.append("MA20向下")
        if macd_dif > macd_dea:
            score += 8
            detail.append("MACD多头")
        else:
            score -= 8
            detail.append("MACD空头")
        _adj_macd2d = self.weight_adjustments.get("macd2d", 0)
        if macd_bull_2d:
            score += 6 + _adj_macd2d
            detail.append("MACD连续翻红" + (f"（权重校准{_adj_macd2d:+d}）" if _adj_macd2d else ""))
        elif macd_bear_2d:
            score -= 6 + _adj_macd2d
            detail.append("MACD连续翻绿" + (f"（权重校准{_adj_macd2d:+d}）" if _adj_macd2d else ""))
        if kdj_j > kdj_k:
            score += 4
            detail.append("KDJ金叉")
        else:
            score -= 4
            detail.append("KDJ死叉")
        if vol_ratio > 1.5:
            score += 4
            detail.append("放量确认")
        elif vol_ratio < 0.8 and close > ma20:
            score += 3
            detail.append("缩量回调")
        _adj_candle = self.weight_adjustments.get("candle_bias", 0)
        if pattern_bias == "看涨":
            score += 6 + _adj_candle
            detail.append(f"形态({pattern_name})看涨" + (f"（权重校准{_adj_candle:+d}）" if _adj_candle else ""))
        elif pattern_bias == "看跌":
            score -= 6 + _adj_candle
            detail.append(f"形态({pattern_name})看跌" + (f"（权重校准{_adj_candle:+d}）" if _adj_candle else ""))
        if rr >= self.rr_threshold:
            score += 4
            detail.append("盈亏比达标")
        # 乖离修正（v3.2，数据驱动校准）：价格远离 MA20 过大时扣分，
        # 避免「高位追涨 → 80+ 高分但实际收益为负」的过度自信（分桶校准发现）
        bias_pct = (close - ma20) / ma20 * 100.0 if ma20 > 0 else 0.0
        if bias_pct > 8.0:
            score -= 6
            detail.append(f"乖离过大({bias_pct:.1f}%)，追高风险")
        elif bias_pct < -8.0:
            score += 3
            detail.append(f"负乖离({bias_pct:.1f}%)，超卖反弹观察")

        # 多周期共振：周线趋势与周线 MACD（v3.1）
        _adj_weekly = self.weight_adjustments.get("weekly", 0)
        if weekly_trend == "up":
            score += 8 + _adj_weekly
            detail.append("周线多头共振" + (f"（权重校准{_adj_weekly:+d}）" if _adj_weekly else ""))
        elif weekly_trend == "down":
            score -= 8 + _adj_weekly
            detail.append("周线空头压制" + (f"（权重校准{_adj_weekly:+d}）" if _adj_weekly else ""))
        if weekly_state.get("macd_bullish"):
            score += 4
            detail.append("周线MACD多头")
        elif weekly_state.get("macd_bearish"):
            score -= 4
            detail.append("周线MACD空头")

        # ── 情绪高潮(climax)修正（v3.3，分桶校准驱动）──────────────────
        # 数据依据：80-100 强共振档内 0/1 个高潮旗标的样本 3 日上涨概率
        # 50.0%/52.4%（有效多头），2/3/4 个旗标骤降至 42.1%/41.3%/25.7%，
        # 即「全因子共振 + 情绪升温 = 阶段顶部」（蓝筹均值回归特征）。
        macd_hist_prev3 = float(df_ind['macd_hist'].iloc[-4]) if len(df_ind) >= 4 else macd_hist
        accel = bool(macd_hist > macd_hist_prev3)
        near_hi = bool(close >= float(df_ind['high'].tail(20).max()) * self.climax_near_high_pct)
        ret3_pct = (close / float(df_ind['close'].iloc[-4]) - 1.0) * 100.0 if len(df_ind) >= 4 else 0.0
        climax_flags = self.compute_climax_flags(
            macd_hist=macd_hist,
            macd_hist_prev3=macd_hist_prev3,
            close=close,
            high_20=float(df_ind['high'].tail(20).max()),
            ret3_pct=ret3_pct,
            pct_b=pct_b,
            ret3_threshold=self.climax_ret3_threshold,
            pctb_threshold=self.climax_pctb_threshold,
            near_high_pct=self.climax_near_high_pct,
        )
        result["metrics"]["climax_flags"] = climax_flags
        result["metrics"]["climax_accel"] = accel
        result["metrics"]["climax_near_high"] = near_hi
        result["metrics"]["climax_ret3_pct"] = round(ret3_pct, 2)
        result["metrics"]["climax_ret3"] = bool(ret3_pct > self.climax_ret3_threshold)
        # 当前生效阈值透传：台账记录可追溯本次样本用哪套阈值，避免混合口径
        result["metrics"]["climax_ret3_threshold"] = self.climax_ret3_threshold
        result["metrics"]["climax_pctb_threshold"] = self.climax_pctb_threshold
        result["metrics"]["climax_near_high_pct"] = self.climax_near_high_pct
        result["metrics"]["climax_pctb"] = bool(pct_b > self.climax_pctb_threshold)
        result["metrics"]["climax_pctb_val"] = round(float(pct_b), 3)
        # 修正前评分：供台账区分「强共振人群（>=80 触发修正）」与修正后档位，
        # 支撑 climax:N 台账按旗标/阈值做滚动再校准
        result["metrics"]["climax_pre_score"] = round(float(np.clip(score, 0.0, 100.0)), 1)
        result["metrics"]["weight_adjustments"] = dict(self.weight_adjustments)
        score = self.apply_climax_correction(score, climax_flags, detail)

        score = round(float(np.clip(score, 0.0, 100.0)), 1)
        result["score"] = score
        result["signal_detail"] = detail

        # ── 置信度：基于信号共振度（越一致越高）───────────────────────────
        confidence = 40.0 + min(abs(score - 50.0) * 1.2, 60.0)
        result["confidence"] = round(confidence, 1)
        if score >= 62:
            result["bias"] = "看多"
        elif score <= 38:
            result["bias"] = "看空"
        else:
            result["bias"] = "中性"

        # ── 动作判定（对称多空）────────────────────────────────────────────
        # 1) 空头区间：跌破 MA20 或均线向下
        if (close < ma20) or (ma20_slope < 0):
            if macd_bear_2d and below_ma20_days >= 2:
                if pattern_bias == "看跌":
                    result["action"] = "strong_sell"
                    result["reason"] = (
                        f"空头确认：连续{below_ma20_days}日跌破MA20 + MACD连续翻绿，"
                        f"且形态({pattern_name})看跌(RR={rr:.1f})"
                    )
                else:
                    result["action"] = "sell"
                    result["reason"] = (
                        f"空头确认：连续{below_ma20_days}日跌破MA20 + MACD连续翻绿(RR={rr:.1f})"
                    )
            else:
                result["action"] = "watch"
                if weekly_trend == "up":
                    result["reason"] = "跌破MA20或均线向下，左侧观望（周线仍多头，关注回踩支撑）"
                else:
                    result["reason"] = "跌破MA20或均线向下，左侧观望"
            return result

        # 2) 布林带超买拦截
        if pct_b > 0.95:
            result["action"] = "reduce"
            result["reason"] = f"布林带极度超买(%B={pct_b:.2f})，警惕回落"
            return result

        # 3) 形态警告拦截
        if pattern_bias == "看跌":
            result["action"] = "reduce"
            result["reason"] = f"上升趋势中出现看跌形态({pattern_name})，建议减仓或观望"
            return result

        # 4) 多头动能（与 v2.0 一致）
        is_macd_bullish = (macd_dif > macd_dea) and (macd_hist > 0)
        is_ma20_support = bool((df_ind['low'].iloc[-3:].min() <= ma20 * 1.02))
        is_kdj_reversal = (kdj_j > kdj_k) and bool((df_ind['kdj_j'].iloc[-3:].min() < 20))
        is_vol_valid = (vol_ratio > 1.5) or (vol_ratio < 0.8 and is_ma20_support)

        if is_macd_bullish and (is_ma20_support or is_kdj_reversal) and is_vol_valid:
            if rr < self.rr_threshold:
                result["action"] = "hold"
                result["reason"] = f"买点成立但盈亏比偏低(RR={rr:.1f}<{self.rr_threshold})"
                return result
            if weekly_trend == "down":
                result["action"] = "hold"
                result["reason"] = f"日线买点但周线空头压制，等待周线修复(RR={rr:.1f})"
                return result
            if pattern_bias == "看涨" or weekly_trend == "up":
                if bias_pct > 10.0:
                    result["action"] = "buy"
                    result["reason"] = (
                        f"买点成立但乖离过大({bias_pct:.1f}%)，避免追高，回踩再介入(RR={rr:.1f})"
                    )
                elif climax_flags >= 3:
                    result["action"] = "hold"
                    result["reason"] = (
                        f"买点成立但深度情绪高潮({climax_flags}旗标)，等待回踩企稳(RR={rr:.1f})"
                    )
                elif climax_flags == 2:
                    result["action"] = "buy"
                    result["reason"] = (
                        f"买点成立但情绪高潮({climax_flags}旗标)，避免追高，回踩再介入(RR={rr:.1f})"
                    )
                else:
                    result["action"] = "strong_buy"
                    result["reason"] = (
                        f"K线形态({pattern_name})与指标共振" if pattern_bias == "看涨"
                        else f"日线买点 + 周线多头共振"
                    ) + f"，强力看多(RR={rr:.1f})"
            else:
                result["action"] = "buy"
                result["reason"] = f"多头趋势确认(量比{vol_ratio:.1f}, 支撑有效)，RR={rr:.1f}"
        else:
            result["action"] = "hold"
            result["reason"] = "处于多头区间但缺乏共振买点"

        return result

    # ────────────────────────────────────────────────────────────────────────
    # 三情景价格外推 v3.0（均值回归 + 支撑压力锚定 + ATR 噪声）
    # ────────────────────────────────────────────────────────────────────────
    def project_paths(
        self,
        df: pd.DataFrame,
        pred_len: int = 5,
        apply_price_limit: bool = True,
        stock_code: str = "",
        stock_name: Optional[str] = None,
        seed: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        基于信号与指标生成基准/乐观/悲观三条价格路径。

        - 基准路径：日漂移（MA20 斜率 × 动作锚定）+ 布林 %B 均值回归
                  + 支撑/压力锚定（贴近支撑反弹、贴近压力回落）+ ATR 噪声
        - 乐观/悲观：漂移强度 × 1.4 / × 0.6，噪声同源
        - 确定性随机种子（默认由股票代码派生），同一标的可复现

        返回 {"base": DataFrame, "optimistic": DataFrame, "pessimistic": DataFrame,
              "signal": evaluate_signal 结果, "drift_pct": 日漂移%}
        """
        signal = self.evaluate_signal(df)
        ind = self._compute_indicators(df)
        last = ind.iloc[-1]

        last_close = float(df["close"].iloc[-1]) if len(df) and not pd.isna(df["close"].iloc[-1]) else 0.0
        if last_close <= 0 or len(df) < 30:
            return {
                "base": pd.DataFrame(),
                "optimistic": pd.DataFrame(),
                "pessimistic": pd.DataFrame(),
                "signal": signal,
                "drift_pct": 0.0,
            }

        ma20 = float(last.get("ma20", last_close) or last_close)
        ma20_slope = float(last.get("ma20_slope", 0.0) or 0.0)
        atr14 = float(last.get("atr14", last_close * 0.02) or last_close * 0.02)
        pct_b = float(last.get("boll_pct_b", 0.5) or 0.5)

        # 日漂移：MA20 斜率（3 日差分折单日）与动作锚定 1:1 加权
        slope_pct = (ma20_slope / ma20 * 100.0) / 3.0 if ma20 > 0 else 0.0
        action_anchor = _ACTION_DRIFT_PCT.get(signal.get("action") or "hold", 0.08)
        daily_drift = 0.5 * slope_pct + 0.5 * action_anchor
        daily_drift = max(-1.2, min(1.2, daily_drift))

        # 多周期共振（v3.1）：周线多头抬升漂移下限，周线空头压低漂移上限
        weekly_trend = (signal.get("weekly") or {}).get("trend")
        if weekly_trend == "up":
            daily_drift = max(daily_drift, 0.05)
        elif weekly_trend == "down":
            daily_drift = min(daily_drift, -0.05)

        # 均值回归：%B 偏离 0.5 越远回归越强（超买回落 / 超卖反弹）
        mr_strength = (0.5 - pct_b) * 0.9

        # 支撑/压力锚定：距最近支撑/压力小于 2.5% 时附加反向偏置
        supports = [s for s in signal.get("support_levels") or [] if s < last_close]
        resistances = [r for r in signal.get("resistance_levels") or [] if r > last_close]
        nearest_support = max(supports) if supports else None
        nearest_resistance = min(resistances) if resistances else None
        anchor_bias = 0.0
        if nearest_support is not None:
            dist_support = (last_close - nearest_support) / last_close * 100.0
            if dist_support < 2.5:
                anchor_bias += 0.25 * (1.0 - dist_support / 2.5)
        if nearest_resistance is not None:
            dist_resistance = (nearest_resistance - last_close) / last_close * 100.0
            if dist_resistance < 2.5:
                anchor_bias -= 0.25 * (1.0 - dist_resistance / 2.5)

        # 涨跌停限制
        limit_rate = None
        if apply_price_limit:
            try:
                from src.services.kronos.service import resolve_price_limit_rate
                limit_rate = resolve_price_limit_rate(stock_code, stock_name)
            except Exception:
                limit_rate = None
        daily_max_pct = limit_rate if limit_rate is not None else 30.0

        noise_pct = max(atr14 / last_close * 50.0, 0.3)
        if seed is None:
            seed = _seed_for(stock_code)
        rng = np.random.default_rng(seed)
        last_vol = float(df["volume"].iloc[-1]) if "volume" in df.columns and not pd.isna(df["volume"].iloc[-1]) else 0.0

        paths: Dict[str, pd.DataFrame] = {}
        for key, scale in (("base", 1.0), ("optimistic", 1.4), ("pessimistic", 0.6)):
            paths[key] = self._project_single_path(
                last_close=last_close,
                pred_len=pred_len,
                daily_drift=daily_drift * scale,
                mr_strength=mr_strength * (0.6 + 0.4 * scale),
                anchor_bias=anchor_bias * scale,
                noise_pct=noise_pct,
                daily_max_pct=daily_max_pct,
                last_vol=last_vol,
                rng=rng,
            )

        return {
            "base": paths["base"],
            "optimistic": paths["optimistic"],
            "pessimistic": paths["pessimistic"],
            "signal": signal,
            "drift_pct": round(daily_drift, 4),
        }

    @staticmethod
    def _project_single_path(
        last_close: float,
        pred_len: int,
        daily_drift: float,
        mr_strength: float,
        anchor_bias: float,
        noise_pct: float,
        daily_max_pct: float,
        last_vol: float,
        rng: np.random.Generator,
    ) -> pd.DataFrame:
        """单条路径生成：每根 K 线 = 漂移 + 均值回归 + 锚定偏置 + 噪声。"""
        opens: List[float] = []
        highs: List[float] = []
        lows: List[float] = []
        closes: List[float] = []
        volumes: List[float] = []

        prev_close = last_close
        for i in range(pred_len):
            # 均值回归随距离衰减：越远回归修正越强
            mr = mr_strength * (0.5 + 0.5 * (i / max(pred_len, 1)))
            ret_pct = daily_drift + mr + anchor_bias + float(rng.normal(0.0, noise_pct))
            ret_pct = max(-daily_max_pct, min(daily_max_pct, ret_pct))
            close = prev_close * (1.0 + ret_pct / 100.0)

            gap_pct = float(rng.normal(0.0, noise_pct * 0.3))
            open_price = prev_close * (1.0 + gap_pct / 100.0)

            wiggle = abs(float(rng.normal(0.0, noise_pct * 0.35)))
            high = max(open_price, close) * (1.0 + wiggle / 100.0)
            low = min(open_price, close) * (1.0 - wiggle / 100.0)

            volume = last_vol * (0.85 + 0.3 * float(rng.random())) if last_vol > 0 else 0.0

            opens.append(round(open_price, 4))
            highs.append(round(high, 4))
            lows.append(round(max(low, 0.01), 4))
            closes.append(round(close, 4))
            volumes.append(round(volume, 2))
            prev_close = close

        return pd.DataFrame(
            {"open": opens, "high": highs, "low": lows, "close": closes, "volume": volumes}
        )


def _seed_for(stock_code: str) -> int:
    """根据股票代码生成稳定随机种子，保证同一标的重复请求结果可复现。"""
    digest = hashlib.md5((stock_code or "unknown").encode("utf-8")).hexdigest()
    return int(digest[:8], 16)
