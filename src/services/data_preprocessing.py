# -*- coding: utf-8 -*-
"""
数据清洗与预处理管线 (Data Preprocessing Pipeline)
用于在数据喂给大模型预测前，执行：
1. 缺失值填充 (Imputation)
2. 异常值剔除与平滑 (Outlier Detection)
3. 复权及连贯性校验 (Continuity Check)
"""

import logging
from datetime import date, timedelta
from typing import Optional

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

# 同一时间断层组合在一次进程内只告警一次，避免批量清洗时同类日志刷屏；
# 后续重复命中降级为 debug，仍保留可追溯信息。
_warned_gap_keys: set = set()


class StandardDataCleaner:
    """标准化的数据清洗管线"""

    @classmethod
    def process(
        cls,
        df: pd.DataFrame,
        max_allowed_missing_days: int = 3,
        *,
        market: Optional[str] = None,
        symbol: Optional[str] = None,
    ) -> pd.DataFrame:
        """
        核心清洗入口

        Args:
            df: 原始 K 线 DataFrame，必须包含 open, high, low, close, volume 列
            max_allowed_missing_days: 允许的最大缺失交易日数量（超过只告警，不中断流程）
            market: 所属市场（'cn'/'hk'/'us'…），用于按交易所日历识别节假日断层
            symbol: 股票代码，仅用于日志定位

        Returns:
            清洗后的 DataFrame
        """
        if df.empty:
            return df

        clean_df = df.copy()

        # 1. 连续性校验 (检测时间断层)
        if "timestamps" in clean_df.columns:
            cls._check_continuity(
                clean_df,
                max_allowed_missing_days,
                market=market,
                symbol=symbol,
            )

        # 2. 缺失值插值 (Forward Fill for Prices, 0 for Volumes)
        clean_df = cls._fill_missing(clean_df)

        # 3. 极值与毛刺处理 (Outlier Smoothing)
        clean_df = cls._remove_outliers(clean_df, symbol=symbol)

        # 4. 数据类型与范围约束
        clean_df = cls._enforce_constraints(clean_df)

        return clean_df

    @classmethod
    def _check_continuity(
        cls,
        df: pd.DataFrame,
        max_gap_days: int,
        market: Optional[str] = None,
        symbol: Optional[str] = None,
    ):
        """检查相邻 K 线之间缺失的**交易日**数量。

        判定口径是“缺失交易日”而不是自然日：周末、法定节假日、交易所休市都不算
        断层。提供 ``market`` 时按 exchange-calendars 的官方日历精确统计；拿不到
        市场信息时退化为只排除周末，长假仍可能被误报。断层只告警，不阻断后续处理。
        """
        if "timestamps" not in df.columns or len(df) < 2:
            return
        try:
            ts = (
                pd.to_datetime(df["timestamps"], errors="coerce")
                .dropna()
                .sort_values()
                .drop_duplicates()
                .reset_index(drop=True)
            )
            if len(ts) < 2:
                return

            # 先用自然日跨度粗筛：跨度不超过「阈值 + 周末」的组合不可能缺够交易日，
            # 避免对每只股票的每根 K 线都去查交易日历。
            day_diffs = ts.diff().dt.days
            candidates = day_diffs[day_diffs > max_gap_days + 1]

            gaps = []
            for idx in candidates.index:
                prev_day = ts.iloc[idx - 1].date()
                curr_day = ts.iloc[idx].date()
                missing = cls._count_missing_trading_days(prev_day, curr_day, market)
                if missing > max_gap_days:
                    gaps.append((prev_day, curr_day, missing))

            if not gaps:
                return

            key = (market, tuple((str(start), str(end)) for start, end, _ in gaps))
            level = logging.WARNING if key not in _warned_gap_keys else logging.DEBUG
            _warned_gap_keys.add(key)
            spans = "、".join(f"{start}→{end}" for start, end, _ in gaps[:3])
            logger.log(
                level,
                "[DataCleaner] %s检测到 %d 处时间断层（最多缺失 %d 个交易日，阈值 %d 个交易日）：%s",
                f"{symbol} " if symbol else "",
                len(gaps),
                max(missing for _, _, missing in gaps),
                max_gap_days,
                spans,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[DataCleaner] 连续性检查失败（不影响流程）: %s", exc)

    @staticmethod
    def _count_missing_trading_days(
        prev_day: date,
        curr_day: date,
        market: Optional[str],
    ) -> int:
        """统计两根相邻 K 线之间（不含首尾）缺失的交易日数量。"""
        start = prev_day + timedelta(days=1)
        end = curr_day - timedelta(days=1)
        if end < start:
            return 0
        if market:
            try:
                from src.core.trading_calendar import count_trading_days

                return count_trading_days(market, start, end)
            except Exception as exc:  # noqa: BLE001
                logger.debug("[DataCleaner] 交易日历不可用，退化为只排除周末: %s", exc)
        return len(pd.bdate_range(start, end))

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
    def _remove_outliers(cls, df: pd.DataFrame, symbol: Optional[str] = None) -> pd.DataFrame:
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
            # 平滑是清洗管线的常规动作而非异常告警，降到 info 并带上代码与日期，
            # 便于逐条定位具体是哪几根 K 线被压缩。
            spike_dates: list = []
            if "timestamps" in df.columns:
                spike_dates = (
                    pd.to_datetime(df.loc[outlier_mask, "timestamps"], errors="coerce")
                    .dropna()
                    .dt.strftime("%Y-%m-%d")
                    .tolist()
                )
            if not spike_dates:
                spike_dates = [str(idx) for idx in df.index[outlier_mask]]
            detail = "、".join(spike_dates[:5])
            if outlier_count > 5:
                detail += " 等"
            logger.info(
                "[DataCleaner] %s检测到 %d 处异常毛刺数据，已压缩至前值 ±3σ 区间：%s",
                f"{symbol} " if symbol else "",
                outlier_count,
                detail,
            )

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
