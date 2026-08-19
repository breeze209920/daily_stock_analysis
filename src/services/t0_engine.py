import logging
from typing import Any, Dict, Tuple

import pandas as pd

logger = logging.getLogger(__name__)

# ------------------------------------------------------------------
# T+0 引擎统一阈值（单一事实源）
# 调用方（t0_signal_engine / api 等）应复用本常量，禁止自行内联参数。
# ------------------------------------------------------------------
DEFAULT_PROFIT_TARGET_PCT = 1.5   # 单次做T目标收益（%）
DEFAULT_STOP_LOSS_PCT = -1.0      # 分钟级止损（%）

# 关键价位比例（由 T0SignalEngine 等编排层使用）
ENTRY_BAND_PCT = 0.02       # 低吸/高抛区间：VWAP ±2%
TARGET_PRICE_PCT = 0.05     # 目标价：VWAP +5%
STOP_LOSS_PRICE_PCT = 0.05  # 止损价：VWAP -5%
DEFAULT_SIGNAL_CONFIDENCE = 0.85  # 无概率模型时的信号置信度

# ── 尾盘纪律（与前端 apps/dsa-web/src/utils/t0Shared.ts SETTLEMENT_START 对齐）──
# 单一事实源：盯盘矩阵/分时引擎（14:40 后禁开新 T 仓）与后端执行/回测必须同口径。
SETTLEMENT_START_HOUR = 14
SETTLEMENT_START_MINUTE = 40
SETTLEMENT_START_HHMM = f"{SETTLEMENT_START_HOUR:02d}:{SETTLEMENT_START_MINUTE:02d}"  # "14:40"


class T0Engine:
    """
    高频 T+0 做 T 引擎 (v2.1)
    
    基于分钟级 K 线数据，利用 VWAP、分钟级 MACD 和 RSI 实现日内高频交易信号的研判。
    遵循核心理念：追求稳健获利，单次做 T 预期收益 1-2%，达到即触发离场信号（见好就收、落袋为安）。
    """
    
    def __init__(
        self,
        profit_target_pct: float = DEFAULT_PROFIT_TARGET_PCT,
        stop_loss_pct: float = DEFAULT_STOP_LOSS_PCT,
    ):
        self.profit_target_pct = profit_target_pct / 100.0
        self.stop_loss_pct = stop_loss_pct / 100.0
        
    def _calculate_minute_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        """为分钟线计算高频指标"""
        df = df.copy()
        if 'close' not in df.columns or 'volume' not in df.columns or 'high' not in df.columns or 'low' not in df.columns:
            return df
            
        close = pd.to_numeric(df['close'], errors='coerce')
        high = pd.to_numeric(df['high'], errors='coerce')
        low = pd.to_numeric(df['low'], errors='coerce')
        volume = pd.to_numeric(df['volume'], errors='coerce')
        
        # 1. VWAP (Volume-Weighted Average Price) 均价线
        # 在日内交易中，VWAP 必须从每日开盘开始累计
        typical_price = (high + low + close) / 3
        
        # 确定日期分组依据
        if 'datetime' in df.columns:
            date_group = pd.to_datetime(df['datetime']).dt.date
        elif 'date' in df.columns:
            date_group = pd.to_datetime(df['date']).dt.date
        elif isinstance(df.index, pd.DatetimeIndex):
            date_group = df.index.date
        else:
            # Fallback
            date_group = pd.Series(0, index=df.index)

        vol_price = typical_price * volume
        df['cum_vp'] = vol_price.groupby(date_group).cumsum()
        df['cum_v'] = volume.groupby(date_group).cumsum()
        df['VWAP'] = df['cum_vp'] / (df['cum_v'] + 1e-8)
        
        # 2. 分钟级 MACD (12, 26, 9)
        exp1 = close.ewm(span=12, adjust=False).mean()
        exp2 = close.ewm(span=26, adjust=False).mean()
        df['MACD_line'] = exp1 - exp2
        df['MACD_signal'] = df['MACD_line'].ewm(span=9, adjust=False).mean()
        df['MACD_hist'] = (df['MACD_line'] - df['MACD_signal']) * 2
        
        # 3. 分钟级 RSI (14)
        delta = close.diff()
        gain = delta.clip(lower=0)
        loss = -delta.clip(upper=0)
        avg_gain = gain.rolling(window=14).mean()
        avg_loss = loss.rolling(window=14).mean()
        rs = avg_gain / (avg_loss + 1e-8)
        df['RSI14'] = 100 - (100 / (1 + rs))
        
        # 4. VWAP 偏离度及标准差通道
        df['VWAP_Bias'] = (close - df['VWAP']) / df['VWAP']
        # 计算价格到 VWAP 的标准差 (基于 60 周期窗口)
        vwap_std = close.rolling(window=60, min_periods=1).std()
        df['VWAP_Upper_1.5'] = df['VWAP'] + 1.5 * vwap_std
        df['VWAP_Lower_1.5'] = df['VWAP'] - 1.5 * vwap_std
        df['VWAP_Upper_2.0'] = df['VWAP'] + 2.0 * vwap_std
        df['VWAP_Lower_2.0'] = df['VWAP'] - 2.0 * vwap_std
        
        # VWAP_Bias 可能因 VWAP=0 而为 inf/nan，先用前向填充，再用 0 入居其中
        df = df.infer_objects().ffill().fillna(0)
        return df
        
    def analyze_t0_signal(
        self,
        df_1m: pd.DataFrame,
        current_position_price: float = None,
        daily_support: float = None,
        daily_resistance: float = None,
        is_unwinding_mode: bool = False,
    ) -> Tuple[str, Dict[str, Any]]:
        """
        基于 1 分钟/5 分钟 K 线分析 T+0 信号。

        Args:
            df_1m: 分钟级 K 线数据
            current_position_price: 持仓均价，用于落袋为安逻辑
            daily_support: 日线级别支撑位（KLinePredictor 提取）
            daily_resistance: 日线级别压力位（KLinePredictor 提取）
            is_unwinding_mode: 解套模式。亏损>5%时启用，放宽买入门槛以寻找低风险做T机会：
                - RSI 超卖阈值：30 → 40
                - VWAP 下轨：1.5σ → 1.0σ（即 VWAP 本身附近即可触发）

        Returns:
            (信号名称, 信号详情)
            信号名称: 'T0_BUY' | 'T0_SELL' | 'T0_STOP' | 'HOLD'
        """
        if df_1m is None or len(df_1m) < 30:
            return "HOLD", {"reason": "分钟级数据不足"}

        df = self._calculate_minute_indicators(df_1m)
        latest = df.iloc[-1]
        prev = df.iloc[-2]

        c = latest['close']
        vwap = latest['VWAP']
        rsi = latest['RSI14']
        macd_hist = latest['MACD_hist']
        macd_hist_prev = prev['MACD_hist']

        signal = "HOLD"
        reason = []

        # -----------------------------------
        # 1. 离场逻辑：落袋为安 / 止损退出
        # -----------------------------------
        if current_position_price is not None and current_position_price > 0:
            unrealized_profit = (c - current_position_price) / current_position_price

            # 落袋为安（解套模式下收益目标降低到 0.8% 即触发）
            profit_target = self.profit_target_pct * 0.5 if is_unwinding_mode else self.profit_target_pct
            if unrealized_profit >= profit_target:
                if macd_hist < macd_hist_prev or rsi > 70:
                    return "T0_SELL", {
                        "reason": f"达到目标收益({unrealized_profit*100:.1f}%)且上涨动能减弱，见好就收落袋为安",
                        "price": c,
                        "profit_pct": unrealized_profit * 100,
                        "mode": "unwinding" if is_unwinding_mode else "normal"
                    }
                else:
                    reason.append(f"收益达标({unrealized_profit*100:.1f}%)，动能强劲可持单观察。")

            # 止损
            if unrealized_profit <= self.stop_loss_pct:
                return "T0_STOP", {
                    "reason": f"触碰分钟级止损线({unrealized_profit*100:.1f}%)，立即控制风险",
                    "price": c,
                    "profit_pct": unrealized_profit * 100
                }

        try:
            vwap_upper_1_5 = float(latest['VWAP_Upper_1.5'])
            vwap_lower_1_5 = float(latest['VWAP_Lower_1.5'])
        except (KeyError, TypeError, ValueError):
            vwap_upper_1_5 = vwap * 1.03
            vwap_lower_1_5 = vwap * 0.97

        # -----------------------------------
        # 2. 高抛逻辑
        # -----------------------------------
        is_above_upper = c > vwap_upper_1_5
        is_near_resistance = daily_resistance and (daily_resistance * 0.99 <= c <= daily_resistance * 1.01)

        if (is_above_upper or is_near_resistance) and rsi > 75:
            reason_str = f"严重超买(RSI={rsi:.1f})，突破上轨({vwap_upper_1_5:.2f})"
            if is_near_resistance:
                reason_str += f"且逼近日线压力位({daily_resistance:.2f})"
            return "T0_SELL", {"reason": reason_str + "，提示高抛止盈", "price": c}

        # -----------------------------------
        # 3. 低吸逻辑（解套模式放宽门槛）
        # -----------------------------------
        # 普通模式：RSI < 30 + 触及 1.5σ 下轨 + MACD 底背离
        # 解套模式：RSI < 40 + 触及 VWAP 本身（1.0σ 以内）+ MACD 绿柱缩短即可
        rsi_oversold_threshold = 40 if is_unwinding_mode else 30
        is_oversold = rsi < rsi_oversold_threshold

        if is_unwinding_mode:
            # 解套模式：只要触及 VWAP 下方附近即视为低点
            is_below_lower = c <= vwap * 1.005  # 允许略高于 VWAP
        else:
            is_below_lower = c < vwap_lower_1_5

        is_macd_reversing = macd_hist < 0 and macd_hist > macd_hist_prev  # 绿柱缩短
        is_near_support = daily_support and (daily_support * 0.99 <= c <= daily_support * 1.01)

        if (is_below_lower or is_near_support) and is_oversold and is_macd_reversing:
            reason_str = f"{'解套' if is_unwinding_mode else ''}低吸点(RSI={rsi:.1f})"
            if is_near_support:
                reason_str += f"，处于日线支撑位({daily_support:.2f})"
            reason_str += "，MACD底背离结构形成"
            return "T0_BUY", {
                "reason": reason_str,
                "price": c,
                "mode": "unwinding" if is_unwinding_mode else "normal"
            }

        if not reason:
            reason.append("震荡区间，暂无操作信号")

        return signal, {"reason": "; ".join(reason), "price": c, "vwap": vwap}
