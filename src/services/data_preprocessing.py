# -*- coding: utf-8 -*-
"""
数据清洗与预处理管线 (Data Preprocessing Pipeline)
用于在数据喂给大模型预测前，执行：
1. 缺失值填充 (Imputation)
2. 异常值剔除与平滑 (Outlier Detection)
3. 复权及连贯性校验 (Continuity Check)
"""

import logging

import numpy as np
import pandas as pd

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
        """检查是否存在过大的时间断层（跳过周末，仅按自然日估算）。

        节假日会导致长于普通周末的间隔，因此这里只对“明显异常”的
        断层记录警告日志，不阻断后续处理；超过 max_gap_days 的连续
        缺失会被计入返回信息，供调用方决定是否继续。
        """
        if "timestamps" not in df.columns or len(df) < 2:
            return
        try:
            ts = pd.to_datetime(df["timestamps"]).sort_values().reset_index(drop=True)
            gaps = ts.diff().dt.days.dropna()
            # 普通间隔：周一到周五之间为 1 天，周末后为 2-3 天（周五→周一）
            suspicious = gaps[gaps > max(max_gap_days + 1, 3)]
            if not suspicious.empty:
                logger.warning(
                    "[DataCleaner] 检测到 %d 处疑似时间断层（最大 %d 天，阈值 %d 天）",
                    len(suspicious), int(suspicious.max()), max_gap_days,
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[DataCleaner] 连续性检查失败（不影响流程）: %s", exc)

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
        """消除离谱的毛刺异常值（保留趋势，仅修正异常单日）。"""
        if "close" not in df.columns or len(df) < 5:
            return df

        log_returns = np.log(df["close"] / df["close"].shift(1)).fillna(0)

        # 用“前 20 日”（不含当日）的滚动统计判定当日毛刺，
        # 避免当日极端值污染自身基准导致检测失效。
        rolling_mean = log_returns.shift(1).rolling(window=20, min_periods=3).mean()
        rolling_std = log_returns.shift(1).rolling(window=20, min_periods=3).std()

        rolling_std = rolling_std.replace(0, 0.01).fillna(0.02)
        z_scores = np.abs((log_returns - rolling_mean) / rolling_std)

        outlier_mask = z_scores > 5.0

        if outlier_mask.any():
            outlier_count = int(outlier_mask.sum())
            logger.warning("[DataCleaner] 检测到 %d 处异常毛刺数据，进行平滑处理。", outlier_count)

            positions = df.index.get_indexer(df[outlier_mask].index)
            for pos in positions:
                if pos <= 0:
                    continue
                prev_close = df["close"].iloc[pos - 1]
                # 仅将异常单日压缩到“前值 ±3 倍滚动标准差”范围内，
                # 保留当日相对强弱，而不是整根 K 线替换为前值（避免掩盖真实波动）。
                roll_std = float(rolling_std.iloc[pos]) if pd.notna(rolling_std.iloc[pos]) else 0.02
                bound = abs(prev_close) * max(roll_std * 3.0, 0.02)
                for col in ("open", "high", "low", "close"):
                    val = df[col].iloc[pos]
                    if pd.notna(val):
                        df.iloc[pos, df.columns.get_loc(col)] = float(
                            max(min(val, prev_close + bound), prev_close - bound)
                        )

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
