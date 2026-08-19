# -*- coding: utf-8 -*-
"""
分钟级动态预测量化引擎 (Intraday Quant Engine) v1.0
====================================================

核心目标：基于 1m/5m 分钟K线的「K线形态 + 技术指标 + 换手率 + 成交量」多维特征，
对未来 horizon_bars 根K线（默认 5 根，1m 即约 5 分钟）的价格涨跌趋势做动态预测，
并输出可执行的操盘信号（入场/离场/止损/止盈），配合执行服务（intraday_execution_service）
构成「秒级-分钟级」盯盘执行链路。

设计原则（与仓库既有 KLinePredictor 一致）：
- 确定性规则 + 可解释融合，无黑盒；
- 每个输出都带 features 归因，可追溯；
- 防追高（climax）与盈亏比（RR）硬门槛优先于信号强度；
- 预测概率为「模型置信度」，非实测胜率，须由台账回放校准（见 docs/intraday-quant-standard.md）。

数据输入约定（与 data_provider 统一口径）：
    df 列：date, open, high, low, close, volume[, amount, turnover]
    索引可为 RangeIndex 或 DatetimeIndex，按 date 升序。

阈值全部支持构造器参数 / 环境变量覆盖，便于滚动窗口再校准落地。
"""

from __future__ import annotations

import logging
import os
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from src.utils.data_processing import env_float, env_int

logger = logging.getLogger(__name__)

# ── 默认阈值（环境变量可覆盖）───────────────────────────────────────────
DEFAULT_HORIZON_BARS = 5            # 预测未来 K 线根数（1m 默认 ≈5 分钟）
DEFAULT_RR_THRESHOLD = 1.5          # 入场/离场最低盈亏比
DEFAULT_BIG_BAR_PCT = 0.3           # 大阳/大阴线实体占收盘价比例（%）
DEFAULT_VOL_RATIO_HOT = 1.8         # 放量确认阈值（量/前5根均量）
DEFAULT_VOL_RATIO_SHRINK = 0.7      # 缩量阈值
DEFAULT_VOL_UP_SCORE = 5.0          # 放量上攻加分（原 +10；归因显示追涨负边际，保守下调，可经环境变量回退）
DEFAULT_RSI_OVERBOUGHT = 70.0       # RSI 超买
DEFAULT_RSI_OVERSOLD = 30.0         # RSI 超卖
DEFAULT_BIAS_EXTREME_PCT = 1.5      # VWAP 偏离极端阈值（%）
DEFAULT_CLIMAX_RET3_PCT = 1.2       # 3 根K线急涨阈值（%，防追高）
DEFAULT_STOP_ATR_MULT = 1.5         # 止损 ATR 倍数
DEFAULT_TARGET_ATR_MULT = 2.5       # 目标 ATR 倍数
DEFAULT_MIN_BARS = 30               # 最少K线数
MAX_SCORE = 100.0
NEUTRAL_SCORE = 50.0


class IntradayQuantEngine:
    """分钟级动态预测量化引擎。"""

    def __init__(
        self,
        horizon_bars: Optional[int] = None,
        rr_threshold: Optional[float] = None,
        big_bar_pct: Optional[float] = None,
        vol_ratio_hot: Optional[float] = None,
        vol_ratio_shrink: Optional[float] = None,
        vol_up_score: Optional[float] = None,
        rsi_overbought: Optional[float] = None,
        rsi_oversold: Optional[float] = None,
        bias_extreme_pct: Optional[float] = None,
        climax_ret3_pct: Optional[float] = None,
        stop_atr_mult: Optional[float] = None,
        target_atr_mult: Optional[float] = None,
        min_bars: Optional[int] = None,
    ) -> None:
        self.horizon_bars = horizon_bars if horizon_bars is not None else env_int(
            "INTRADAY_HORIZON_BARS", DEFAULT_HORIZON_BARS)
        self.rr_threshold = rr_threshold if rr_threshold is not None else env_float(
            "INTRADAY_RR_THRESHOLD", DEFAULT_RR_THRESHOLD)
        self.big_bar_pct = big_bar_pct if big_bar_pct is not None else env_float(
            "INTRADAY_BIG_BAR_PCT", DEFAULT_BIG_BAR_PCT)
        self.vol_ratio_hot = vol_ratio_hot if vol_ratio_hot is not None else env_float(
            "INTRADAY_VOL_RATIO_HOT", DEFAULT_VOL_RATIO_HOT)
        self.vol_ratio_shrink = vol_ratio_shrink if vol_ratio_shrink is not None else env_float(
            "INTRADAY_VOL_RATIO_SHRINK", DEFAULT_VOL_RATIO_SHRINK)
        self.vol_up_score = vol_up_score if vol_up_score is not None else env_float(
            "INTRADAY_VOL_UP_SCORE", DEFAULT_VOL_UP_SCORE)
        self.rsi_overbought = rsi_overbought if rsi_overbought is not None else env_float(
            "INTRADAY_RSI_OVERBOUGHT", DEFAULT_RSI_OVERBOUGHT)
        self.rsi_oversold = rsi_oversold if rsi_oversold is not None else env_float(
            "INTRADAY_RSI_OVERSOLD", DEFAULT_RSI_OVERSOLD)
        self.bias_extreme_pct = bias_extreme_pct if bias_extreme_pct is not None else env_float(
            "INTRADAY_BIAS_EXTREME_PCT", DEFAULT_BIAS_EXTREME_PCT)
        self.climax_ret3_pct = climax_ret3_pct if climax_ret3_pct is not None else env_float(
            "INTRADAY_CLIMAX_RET3_PCT", DEFAULT_CLIMAX_RET3_PCT)
        self.stop_atr_mult = stop_atr_mult if stop_atr_mult is not None else env_float(
            "INTRADAY_STOP_ATR_MULT", DEFAULT_STOP_ATR_MULT)
        self.target_atr_mult = target_atr_mult if target_atr_mult is not None else env_float(
            "INTRADAY_TARGET_ATR_MULT", DEFAULT_TARGET_ATR_MULT)
        self.min_bars = min_bars if min_bars is not None else env_int(
            "INTRADAY_MIN_BARS", DEFAULT_MIN_BARS)
        # 阶段二归因微调（默认开启，可回退）：
        # - RSI 超买 + 弱看多(50-60) → 压至中性偏空（归因：后5根上涨率 28.1% vs 桶基准 41.1%）
        # - MACD 柱加速/减速方向反转（5m 粒度：加速=动能耗尽回落，减速=收敛反弹）
        self.rsi_suppress_overbought = os.environ.get(
            "INTRADAY_RSI_SUPPRESS_OVB", "true").strip().lower() != "false"
        self.macd_accel_reversed = os.environ.get(
            "INTRADAY_MACD_ACCEL_REVERSED", "true").strip().lower() != "false"

    # ------------------------------------------------------------------
    # 指标计算
    # ------------------------------------------------------------------
    def _compute_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        df = df.copy()
        if df.empty:
            return df

        close = pd.to_numeric(df["close"], errors="coerce")
        high = pd.to_numeric(df.get("high", close), errors="coerce")
        low = pd.to_numeric(df.get("low", close), errors="coerce")
        volume = pd.to_numeric(df.get("volume", pd.Series(1.0, index=df.index)), errors="coerce").fillna(0.0)

        # EMA 短周期
        df["ema5"] = close.ewm(span=5, adjust=False).mean()
        df["ema10"] = close.ewm(span=10, adjust=False).mean()
        df["ema20"] = close.ewm(span=20, adjust=False).mean()
        df["ema20_slope"] = df["ema20"].diff(3)

        # VWAP（按日分组计算，交易日无 date 时退化为全量累积）
        ts_col = "timestamps" if "timestamps" in df.columns else "date"
        if ts_col in df.columns and pd.api.types.is_datetime64_any_dtype(pd.to_datetime(df[ts_col], errors="coerce")):
            df["_dt"] = pd.to_datetime(df[ts_col], errors="coerce")
        else:
            df["_dt"] = pd.to_datetime(df.index if isinstance(df.index, pd.DatetimeIndex) else df.index, errors="coerce")
        df["_day"] = df["_dt"].dt.date if df["_dt"].notna().any() else pd.Series([None] * len(df), index=df.index)
        typical = (high + low + close) / 3.0
        cum_vol = volume.groupby(df["_day"].fillna("__all__")).cumsum()
        cum_tp_vol = (typical * volume).groupby(df["_day"].fillna("__all__")).cumsum()
        df["vwap"] = np.where(cum_vol > 0, cum_tp_vol / cum_vol.replace(0, np.nan), close)
        df["vwap_bias_pct"] = (close - df["vwap"]) / df["vwap"].replace(0, np.nan) * 100.0

        # RSI(6) Wilder
        delta = close.diff()
        gain = delta.clip(lower=0)
        loss = -delta.clip(upper=0)
        avg_gain = gain.ewm(alpha=1 / 6, adjust=False).mean()
        avg_loss = loss.ewm(alpha=1 / 6, adjust=False).mean()
        rs = avg_gain / avg_loss.replace(0, np.nan)
        df["rsi6"] = (100 - 100 / (1 + rs)).fillna(50.0)

        # MACD(12,26,9)
        exp1 = close.ewm(span=12, adjust=False).mean()
        exp2 = close.ewm(span=26, adjust=False).mean()
        dif = exp1 - exp2
        dea = dif.ewm(span=9, adjust=False).mean()
        df["macd_dif"] = dif
        df["macd_dea"] = dea
        df["macd_hist"] = dif - dea

        # 布林带 %B（20 根）
        boll_std = close.rolling(20).std()
        df["boll_pct_b"] = np.where(
            (2 * boll_std).replace(0, np.nan) == 0,
            0.5,
            (close - (df["ema20"] - 2 * boll_std)) / (4 * boll_std + 1e-9),
        )

        # 量比（最新量 / 前 5 根均量）与量能趋势
        vol_ma5_prev = volume.shift(1).rolling(5).mean()
        df["vol_ratio"] = np.where(vol_ma5_prev.replace(0, np.nan) > 0, volume / vol_ma5_prev.replace(0, np.nan), 1.0)
        df["vol_trend_3"] = volume.rolling(3).mean() / (volume.shift(1).rolling(5).mean().replace(0, np.nan) + 1e-9)

        # 动量
        df["ret1"] = close.pct_change()
        df["ret3"] = close.pct_change(3)
        df["ret5"] = close.pct_change(5)

        # ATR(14)
        tr1 = high - low
        tr2 = (high - close.shift(1)).abs()
        tr3 = (low - close.shift(1)).abs()
        tr = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1)
        df["atr"] = tr.ewm(alpha=1 / 14, adjust=False).mean()
        df["atr_pct"] = df["atr"] / close.replace(0, np.nan) * 100.0

        # 换手率（若数据源提供 turnover）
        if "turnover" in df.columns:
            turn = pd.to_numeric(df["turnover"], errors="coerce")
            df["turnover"] = turn
            df["turnover_z"] = (turn - turn.rolling(20).mean()) / (turn.rolling(20).std() + 1e-8)
        else:
            df["turnover"] = np.nan
            df["turnover_z"] = 0.0

        # 结构支撑/压力（近 10 根）
        df["support_10"] = low.rolling(10).min()
        df["resistance_10"] = high.rolling(10).max()
        return df.replace([np.inf, -np.inf], np.nan).ffill().bfill()

    # ------------------------------------------------------------------
    # K线形态识别（分钟级）
    # ------------------------------------------------------------------
    def _detect_pattern(self, df: pd.DataFrame) -> Tuple[str, str]:
        """返回 (pattern_name, bias)；bias ∈ {看涨, 看跌, 中性}。"""
        if df is None or len(df) < 3:
            return "数据不足", "中性"
        last, prev = df.iloc[-1], df.iloc[-2]
        try:
            o, c, h, low_v = float(last["open"]), float(last["close"]), float(last["high"]), float(last["low"])
            po, pc = float(prev["open"]), float(prev["close"])
        except (KeyError, TypeError, ValueError):
            return "数据不足", "中性"
        if c <= 0 or h <= 0:
            return "数据不足", "中性"

        body = abs(c - o)
        rng = max(h - low_v, 1e-9)
        body_pct = body / c * 100.0
        upper_shadow = h - max(o, c)
        lower_shadow = min(o, c) - low_v
        big_bar = body_pct >= self.big_bar_pct

        # 大阳/大阴
        if big_bar:
            if c > o:
                return "大阳线", "看涨"
            return "大阴线", "看跌"
        # 锤头线（下影线长）
        if lower_shadow > 2 * body + 1e-9 and upper_shadow < 0.3 * body + 1e-9:
            return "锤头线", "看涨"
        # 射击之星
        if upper_shadow > 2 * body + 1e-9 and lower_shadow < 0.3 * body + 1e-9:
            return "射击之星", "看跌"
        # 十字星
        if body < 0.05 * rng:
            near_support = low_v <= float(df["support_10"].iloc[-1]) * 1.002
            near_resistance = h >= float(df["resistance_10"].iloc[-1]) * 0.998
            if near_support:
                return "低位十字星", "看涨"
            if near_resistance:
                return "高位十字星", "看跌"
            return "十字星", "中性"
        # 看涨/看跌吞没（两根K线）
        if len(df) >= 2 and po is not None and pc is not None:
            prev_bear = pc < po
            prev_bull = pc > po
            if prev_bear and c > o and c >= po and o <= pc:
                return "看涨吞没", "看涨"
            if prev_bull and c < o and c <= po and o >= pc:
                return "看跌吞没", "看跌"
        # 三连阳/三连阴
        if len(df) >= 3:
            closes = df["close"].iloc[-3:]
            opens = df["open"].iloc[-3:]
            if all(c_row > o_row for c_row, o_row in zip(closes, opens, strict=False)):
                return "三连阳", "看涨"
            if all(c_row < o_row for c_row, o_row in zip(closes, opens, strict=False)):
                return "三连阴", "看跌"
        return "普通K线", "中性"

    # ------------------------------------------------------------------
    # 评分与动作映射
    # ------------------------------------------------------------------
    @staticmethod
    def _action_tilt(score: float) -> str:
        """动作语义细分（文档口径）：52-65 偏多(bull)、48-51 中性(neutral)、其余偏空(bear)。

        action 保持 hold 兼容外部，tilt 提供偏多/中性区分，供执行层与台账分桶使用。
        """
        if score >= 52:
            return "bull"
        if score >= 48:
            return "neutral"
        return "bear"

    def _action_for_score(self, score: float) -> str:
        if score >= 80:
            return "strong_buy"
        if score >= 66:
            return "buy"
        if score >= 52:
            return "hold"
        if score >= 48:
            return "hold"
        if score >= 35:
            return "watch"
        if score >= 25:
            return "sell"
        return "strong_sell"

    def predict(self, df: pd.DataFrame, horizon: Optional[int] = None,
                regime: Optional[str] = None,
                regime_score: Optional[float] = None) -> Dict[str, Any]:
        """
        对未来 horizon_bars 根K线的方向进行动态预测。

        Returns:
            dict: score/bias/action/confidence/probability_up/expected_move_pct
                  stop_loss/target_price/levels/features/pattern 等（全字段可解释）。
        """
        result: Dict[str, Any] = {
            "ok": False,
            "reason": "数据不足或无法预测",
            "score": NEUTRAL_SCORE,
            "bias": "中性",
            "action": "hold",
            "confidence": 0.0,
            "probability_up": 0.5,
            "expected_move_pct": 0.0,
            "stop_loss": None,
            "target_price": None,
            "rr_ratio": None,
            "levels": {},
            "features": [],
            "pattern": "数据不足",
            "horizon_bars": horizon or self.horizon_bars,
        }
        if df is None or df.empty or len(df) < self.min_bars:
            result["reason"] = f"K线数量不足（need>={self.min_bars}, got={0 if df is None else len(df)}）"
            return result

        df_ind = self._compute_indicators(df)
        if len(df_ind) < self.min_bars:
            result["reason"] = f"指标计算后K线数量不足（need>={self.min_bars}）"
            return result

        last = df_ind.iloc[-1]
        close = float(last.get("close", 0) or 0)
        vwap = float(last.get("vwap", 0) or 0)
        bias_pct = float(last.get("vwap_bias_pct", 0) or 0)
        rsi = float(last.get("rsi6", 50) or 50)
        atr = float(last.get("atr", 0) or 0)
        atr_pct = float(last.get("atr_pct", 0) or 0)
        vol_ratio = float(last.get("vol_ratio", 1.0) or 1.0)
        ret1 = float(last.get("ret1", 0) or 0) * 100.0
        ret3 = float(last.get("ret3", 0) or 0) * 100.0
        ret5 = float(last.get("ret5", 0) or 0) * 100.0
        macd_hist = float(last.get("macd_hist", 0) or 0)
        ema20 = float(last.get("ema20", close) or close)
        ema20_slope = float(last.get("ema20_slope", 0) or 0)
        pct_b = float(last.get("boll_pct_b", 0.5) or 0.5)
        turnover_z = float(last.get("turnover_z", 0) or 0)
        support_10 = float(last.get("support_10", close) or close)
        resistance_10 = float(last.get("resistance_10", close) or close)

        pattern_name, pattern_bias = self._detect_pattern(df_ind)

        score = NEUTRAL_SCORE
        features: List[str] = []

        # 1) 趋势：EMA20 位置与斜率
        if close > ema20:
            score += 8
            features.append("价格站上EMA20(+8)")
        else:
            score -= 8
            features.append("价格跌破EMA20(-8)")
        if ema20_slope > 0:
            score += 4
            features.append("EMA20斜率向上(+4)")
        elif ema20_slope < 0:
            score -= 4
            features.append("EMA20斜率向下(-4)")

        # 2) MACD 动能
        if macd_hist > 0:
            score += 6
            features.append("MACD柱为正(+6)")
        else:
            score -= 6
            features.append("MACD柱为负(-6)")
        if len(df_ind) >= 2:
            hist_prev = float(df_ind["macd_hist"].iloc[-2] or 0)
            if macd_hist > 0 > hist_prev:
                score += 5
                features.append("MACD金叉(+5)")
            elif macd_hist < 0 < hist_prev:
                score -= 5
                features.append("MACD死叉(-5)")
        if len(df_ind) >= 4:
            hist_accel = macd_hist - float(df_ind["macd_hist"].iloc[-4] or 0)
            if self.macd_accel_reversed:
                # 阶段二归因反转：5m 粒度下加速多现于短线冲顶（动能耗尽），减速/收敛预示均值回归
                if hist_accel > 0:
                    score -= 3
                    features.append("MACD柱加速(动能耗尽)(-3)")
                elif hist_accel < 0:
                    score += 3
                    features.append("MACD柱减速(收敛反弹)(+3)")
            else:
                if hist_accel > 0:
                    score += 3
                    features.append("MACD柱加速(+3)")
                elif hist_accel < 0:
                    score -= 3
                    features.append("MACD柱减速(-3)")

        # 3) RSI 超买超卖
        if rsi <= self.rsi_oversold and ret1 > 0:
            score += 8
            features.append(f"RSI超卖反弹({rsi:.0f})(+8)")
        elif rsi >= self.rsi_overbought:
            score -= 8
            features.append(f"RSI超买({rsi:.0f})(-8)")

        # 4) VWAP 位置与极端偏离
        if vwap > 0:
            if close > vwap:
                score += 5
                features.append("价格位于VWAP上方(+5)")
            else:
                score -= 5
                features.append("价格位于VWAP下方(-5)")
            if bias_pct > self.bias_extreme_pct:
                score -= 6
                features.append(f"向上偏离VWAP过高({bias_pct:.2f}%)(-6)")
            elif bias_pct < -self.bias_extreme_pct:
                score += 4
                features.append(f"深度偏离VWAP下方({bias_pct:.2f}%)，观察承接(+4)")

        # 4b) VWAP 真假突破量价质量检测 (v1.1 精准识别)
        breakout_quality = "none"
        if not np.isnan(vwap) and vwap > 0 and len(df_ind) >= 3:
            prev_close = float(df_ind["close"].iloc[-2])
            prev_vwap = float(df_ind["vwap"].iloc[-2]) if "vwap" in df_ind else vwap
            is_crossing_above = (prev_close <= prev_vwap) and (close > vwap)
            if is_crossing_above:
                if vol_ratio >= 1.4 and ret1 > 0:
                    breakout_quality = "true_breakout"
                    score += 8.0
                    features.append(f"🔥 放量真突破VWAP均价线(量比{vol_ratio:.1f})(+8)")
                elif vol_ratio < 1.1:
                    breakout_quality = "bull_trap"
                    score -= 6.0
                    features.append(f"⚠️ 缩量无承接假突破VWAP(量比{vol_ratio:.1f})，防诱多回落(-6)")

        # 5) 量能配合（核心：量价验证）
        if vol_ratio >= self.vol_ratio_hot and ret1 > 0:
            score += self.vol_up_score
            features.append(f"放量上攻(量比{vol_ratio:.1f})(+{self.vol_up_score:g})")
        elif vol_ratio >= self.vol_ratio_hot and ret1 < 0:
            score -= 10
            features.append(f"放量下跌(量比{vol_ratio:.1f})(-10)")
        elif vol_ratio <= self.vol_ratio_shrink and ret1 < 0:
            score += 5
            features.append(f"缩量回调(量比{vol_ratio:.2f})，抛压有限(+5)")
        elif vol_ratio >= self.vol_ratio_hot and abs(ret1) < 0.05:
            score -= 6
            features.append("放量滞涨，警惕分歧(-6)")
        if not np.isnan(turnover_z):
            if turnover_z > 1.5 and ret1 < 0:
                score -= 4
                features.append(f"换手率骤增但下跌({turnover_z:.1f}σ)(-4)")
            elif turnover_z > 1.5 and ret1 > 0:
                score += 3
                features.append(f"换手率活跃配合上涨({turnover_z:.1f}σ)(+3)")

        # 5b) 分时订单流主动多空力量探测 (Orderflow Momentum Gauge)
        if len(df_ind) >= 3:
            recent_3 = df_ind.iloc[-3:]
            bull_strengths = []
            for _, r in recent_3.iterrows():
                h, l, o_p, c_p = float(r.get("high", 0)), float(r.get("low", 0)), float(r.get("open", 0)), float(r.get("close", 0))
                span = (h - l) if (h - l) > 1e-4 else 1e-4
                bs = ((c_p - l) + (c_p - o_p)) / (2.0 * span)
                bull_strengths.append(bs)
            avg_bs = float(np.mean(bull_strengths))
            if avg_bs >= 0.70 and vol_ratio >= 1.2:
                score += 6.0
                features.append(f"💪 分时主力主动通吃买盘(强度{avg_bs:.2f})(+6)")
            elif avg_bs <= 0.25 and ret1 < 0:
                score -= 6.0
                features.append(f"🔻 分时主动抛压涌出(强度{avg_bs:.2f})(-6)")

        # 6) K线形态
        pattern_score = {
            "大阳线": 12, "看涨吞没": 10, "锤头线": 10, "三连阳": 8, "低位十字星": 5,
            "大阴线": -12, "看跌吞没": -10, "射击之星": -10, "三连阴": -8, "高位十字星": -5,
        }.get(pattern_name, 0)
        if pattern_score:
            score += pattern_score
            features.append(f"形态[{pattern_name}]({pattern_score:+d})")

        # 7) 动量一致性
        if ret1 > 0 and ret3 > 0 and ret5 > 0:
            score += 6
            features.append("短中动量一致向上(+6)")
        elif ret1 < 0 and ret3 < 0 and ret5 < 0:
            score -= 6
            features.append("短中动量一致向下(-6)")

        # 8) 防追高（climax 拦截）：急涨+超买+高偏离 → 强信号降级
        climax_flags = 0
        if ret3 > self.climax_ret3_pct:
            climax_flags += 1
        if rsi >= self.rsi_overbought:
            climax_flags += 1
        if bias_pct > self.bias_extreme_pct:
            climax_flags += 1
        if pct_b > 0.95:
            climax_flags += 1
        if climax_flags >= 2 and score >= 66:
            score = min(score, 62.0)
            features.append(f"情绪高潮拦截({climax_flags}旗标)，强买降级为观望")
        elif climax_flags >= 3:
            score -= 10
            features.append(f"深度情绪高潮({climax_flags}旗标)，转防御(-10)")

        # 8b) 归因压制（阶段二）：弱看多区间(50-60) + RSI 超买 → 压至中性偏空
        if self.rsi_suppress_overbought and 50 <= score < 60 and rsi >= self.rsi_overbought:
            score = 48.0
            features.append(f"⚠️ 归因压制:RSI超买({rsi:.0f})+弱动量，压至中性偏空")

        score = float(np.clip(score, 0, MAX_SCORE))
        bias = self.bias_for_score(score)
        tilt = self._action_tilt(score)
        action = self._action_for_score(score)

        # 9) 盈亏比门槛与分级止盈/止损网格
        stop_loss = None
        target_price = None
        target_tier1 = None
        target_tier2 = None
        trailing_stop_trigger = None
        rr_ratio = None
        if atr > 0 and close > 0:
            if action in ("sell", "strong_sell"):
                stop_loss = round(close + self.stop_atr_mult * atr, 2)
                target_price = round(close - self.target_atr_mult * atr, 2)
                target_tier1 = round(close - 1.2 * atr, 2)
                target_tier2 = round(close - 2.5 * atr, 2)
                risk = stop_loss - close
                reward = close - target_price
            else:
                stop_loss = round(max(close - self.stop_atr_mult * atr, support_10 - 0.3 * atr), 2)
                target_price = round(close + self.target_atr_mult * atr, 2)
                target_tier1 = round(close + max(close * 0.025, 1.2 * atr), 2)
                target_tier2 = round(close + max(close * 0.05, 2.5 * atr), 2)
                trailing_stop_trigger = round(close * 0.985, 2)
                risk = close - stop_loss
                reward = target_price - close
            rr_ratio = round(reward / risk, 2) if risk > 0 else 0.0
            if action in ("strong_buy", "buy") and rr_ratio < self.rr_threshold:
                action = "hold"
                features.append(f"盈亏比不足(RR={rr_ratio:.2f}<{self.rr_threshold})，降级观望")
            elif action in ("sell", "strong_sell") and rr_ratio < self.rr_threshold:
                action = "watch"
                features.append(f"空头盈亏比不足(RR={rr_ratio:.2f})，降级观望")

        # 10) 置信度
        agreeing = sum(1 for f in features if ("+" in f and score >= NEUTRAL_SCORE) or ("-" in f and score < NEUTRAL_SCORE))
        confidence = round(agreeing / max(len(features), 1) * 100.0, 1)

        # 11) 方向概率
        probability_up = float(np.clip(0.5 + (score - NEUTRAL_SCORE) / 100.0 * 0.8, 0.05, 0.95))

        # 12) 预期波动
        if len(df_ind) >= 4:
            recent_moves = df_ind["ret1"].iloc[-3:].abs().mean() * 100.0
        else:
            recent_moves = 0.0
        expected_move_pct = round(
            max(atr_pct * 0.5, min(recent_moves * 1.2, 1.0)) if atr_pct > 0 else min(recent_moves * 1.2, 1.0), 4)

        result.update({
            "ok": True,
            "reason": "预测完成",
            "score": round(score, 1),
            "bias": bias,
            "tilt": tilt,
            "action": action,
            "confidence": confidence,
            "probability_up": round(probability_up, 3),
            "expected_move_pct": expected_move_pct,
            "stop_loss": stop_loss,
            "target_price": target_price,
            "target_tier1": target_tier1,
            "target_tier2": target_tier2,
            "trailing_stop_trigger": trailing_stop_trigger,
            "breakout_quality": breakout_quality,
            "rr_ratio": rr_ratio,
            "levels": {
                "vwap": round(vwap, 3) if vwap else None,
                "vwap_bias_pct": round(bias_pct, 3),
                "support_10": round(support_10, 3),
                "resistance_10": round(resistance_10, 3),
            },
            "features": features,
            "pattern": pattern_name,
        })
        # 概率校准（未生成校准表时为恒等映射）：probability_up → 接近实测概率
        if result.get("ok"):
            from src.services.quant.prob_calibration import calibrate_probability
            result["probability_up"] = round(calibrate_probability(
                float(result["probability_up"]), score=float(score),
                regime=regime, regime_score=regime_score), 4)
        return result

    @staticmethod
    def bias_for_score(score: float) -> str:
        """方向语义与评分阈值统一口径（融合/展示共用，避免两处漂移）。"""
        return "看涨" if score >= 55 else "看跌" if score <= 45 else "中性"

    def predict_intraday(self, df: pd.DataFrame, horizon: Optional[int] = None, **kwargs) -> Dict[str, Any]:
        """predict 的别名方法"""
        return self.predict(df, horizon=horizon, **kwargs)

    def project_paths(self, df: pd.DataFrame, pred_len: Optional[int] = None) -> Dict[str, Any]:
        """
        三情景价格外推（基准/乐观/悲观），用于执行系统设定分批止盈与防守位。
        """
        base = self.predict(df, horizon=pred_len)
        if not base.get("ok"):
            return {"ok": False, "reason": base.get("reason", "数据不足")}
        length = pred_len or self.horizon_bars
        close = float(df.iloc[-1]["close"])
        move = float(base["expected_move_pct"]) / 100.0
        direction = 1.0 if base["score"] >= NEUTRAL_SCORE else -1.0
        baseline = round(close * (1 + direction * move * length / self.horizon_bars), 3)
        return {
            "ok": True,
            "last_close": round(close, 3),
            "horizon_bars": length,
            "baseline": baseline,
            "optimistic": round(close * (1 + direction * move * 1.8 * length / self.horizon_bars), 3),
            "pessimistic": round(close * (1 - direction * move * 1.2 * length / self.horizon_bars), 3),
            "bias": base.get("bias"),
            "action": base.get("action"),
        }
