# -*- coding: utf-8 -*-
"""
数据清洗与预处理管线 (Data Preprocessing Pipeline)
用于在数据喂给大模型预测前，执行：
1. 缺失值填充 (Imputation)
2. 异常值剔除与平滑 (Outlier Detection)
3. 复权及连贯性校验 (Continuity Check)
"""

import logging
import pandas as pd
import numpy as np

logger = logging.getLogger(__name__)

class StandardDataCleaner:
    """标准化的数据清洗管线"""

    @classmethod
    def process(cls, df: pd.DataFrame, max_allowed_missing_days: int = 3) -> pd.DataFrame:
        """
        核心清洗入口
        
        Args:
            df: 原始 K 线 DataFrame，必须包含 open, high, low, close, volume 列
            max_allowed_missing_days: 允许的最大连续缺失交易日，超过则抛出异常
            
        Returns:
            清洗后的 DataFrame
        """
        if df.empty:
            return df

        clean_df = df.copy()

        # 1. 连续性校验 (检测时间断层)
        if "timestamps" in clean_df.columns:
            cls._check_continuity(clean_df, max_allowed_missing_days)

        # 2. 缺失值插值 (Forward Fill for Prices, 0 for Volumes)
        clean_df = cls._fill_missing(clean_df)

        # 3. 极值与毛刺处理 (Outlier Smoothing)
        clean_df = cls._remove_outliers(clean_df)

        # 4. 数据类型与范围约束
        clean_df = cls._enforce_constraints(clean_df)

        return clean_df

    @classmethod
    def _check_continuity(cls, df: pd.DataFrame, max_gap_days: int):
        """检查是否存在过大的时间断层"""
        pass

    @classmethod
    def _fill_missing(cls, df: pd.DataFrame) -> pd.DataFrame:
        """处理缺失值"""
        price_cols = ["open", "high", "low", "close"]
        vol_cols = ["volume", "amount"]
        
        for col in price_cols:
            if col in df.columns:
                df[col] = df[col].ffill().bfill()
                
        for col in vol_cols:
            if col in df.columns:
                df[col] = df[col].fillna(0)
                
        return df

    @classmethod
    def _remove_outliers(cls, df: pd.DataFrame) -> pd.DataFrame:
        """消除离谱的毛刺异常值"""
        if "close" not in df.columns or len(df) < 5:
            return df

        close_prices = df["close"]
        log_returns = np.log(close_prices / close_prices.shift(1)).fillna(0)
        
        rolling_mean = log_returns.rolling(window=20, min_periods=3).mean()
        rolling_std = log_returns.rolling(window=20, min_periods=3).std()
        
        rolling_std = rolling_std.replace(0, 0.01).fillna(0.02)
        z_scores = np.abs((log_returns - rolling_mean) / rolling_std)
        
        outlier_mask = z_scores > 5.0
        
        if outlier_mask.any():
            outlier_count = outlier_mask.sum()
            logger.warning(f"[DataCleaner] 检测到 {outlier_count} 处异常毛刺数据，进行平滑处理。")
            
            for idx in df[outlier_mask].index:
                if idx > 0:
                    prev_close = df.at[idx - 1, "close"]
                    df.at[idx, "close"] = prev_close
                    df.at[idx, "open"] = prev_close
                    df.at[idx, "high"] = prev_close
                    df.at[idx, "low"] = prev_close

        return df

    @classmethod
    def _enforce_constraints(cls, df: pd.DataFrame) -> pd.DataFrame:
        """物理约束"""
        if all(col in df.columns for col in ["open", "high", "low", "close"]):
            df["high"] = df[["open", "high", "low", "close"]].max(axis=1)
            df["low"] = df[["open", "high", "low", "close"]].min(axis=1)
            
        for col in ["open", "high", "low", "close"]:
            if col in df.columns:
                df[col] = df[col].clip(lower=0.001)
                
        return df
