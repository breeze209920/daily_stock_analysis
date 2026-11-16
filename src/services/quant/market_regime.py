# -*- coding: utf-8 -*-
"""市场 regime 单一输出（阶段三 · 第一步）。

把「当前市场处于什么状态」收敛为单一可信来源，供盯盘执行、回放台账、
概率校准按 regime 分层共用——解决阶段二门槛 #1 的根因（校准滞后于 regime 切换）。

- 数据：上证指数日线（akshare，与 market_review_service 同路径）；
- 分类：trend_up / range / trend_down（可解释规则评分，非黑盒）；
- 接口：get_regime(date=None) 支持历史日期（截断到该日的数据分类），
  供回放/回测按日标注，无未来函数。
"""

from __future__ import annotations

import logging
import time
from datetime import date
from typing import Any, Dict, Optional

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

DEFAULT_INDEX_SYMBOL = "sh000001"
DEFAULT_LOOKBACK_DAYS = 120
MIN_BARS = 60  # 最少K线数（ma60 需要）

REGIME_UP = "trend_up"
REGIME_RANGE = "range"
REGIME_DOWN = "trend_down"
REGIME_LABELS = {REGIME_UP: "上行趋势", REGIME_RANGE: "震荡整理", REGIME_DOWN: "下行趋势"}

# 规则阈值（可解释评分）：
# score = pos_ma20*2 + align*2 + slope20*3 + ret20*1.5，clip 到 [-100, 100]
UP_THRESHOLD = 30.0
DOWN_THRESHOLD = -30.0
CONFIDENCE_FULL = 60.0

# 模块级缓存：同一 (symbol, lookback) 一小时内的指数序列复用，避免回放逐样本重复拉取
_cache: Dict[str, Any] = {}


class MarketRegimeService:
    def __init__(self, index_symbol: str = DEFAULT_INDEX_SYMBOL,
                 lookback_days: int = DEFAULT_LOOKBACK_DAYS) -> None:
        self.index_symbol = index_symbol
        self.lookback_days = lookback_days
        self._df: Optional[pd.DataFrame] = None
        self._regime_cache: Dict[str, Dict[str, Any]] = {}

    # ------------------------------------------------------------------
    # 数据
    # ------------------------------------------------------------------
    def _fetch_index_df(self) -> Optional[pd.DataFrame]:
        key = f"{self.index_symbol}:{self.lookback_days}"
        now = time.time()
        cached = _cache.get(key)
        if cached and now - cached["at"] < 3600:
            return cached["df"]
        try:
            from data_provider.akshare_fetcher import fetch_index_daily_sina

            df = fetch_index_daily_sina(self.index_symbol)
            if df is None or df.empty:
                return None
            for col in ("open", "high", "low", "close", "volume"):
                if col in df.columns:
                    df[col] = pd.to_numeric(df[col], errors="coerce")
            df["date"] = pd.to_datetime(df["date"])
            df = df.dropna(subset=["close"]).reset_index(drop=True).tail(self.lookback_days)
            _cache[key] = {"df": df, "at": now}
            return df
        except Exception as exc:  # noqa: BLE001 - fail-open
            logger.warning("[MarketRegime] 指数日线获取失败: %s", exc)
            return None

    def _truncate_to(self, df: pd.DataFrame, d: Optional[date]) -> pd.DataFrame:
        if d is None:
            return df
        out = df.copy()
        out["date"] = pd.to_datetime(out["date"])
        return out[out["date"] <= pd.Timestamp(d)].reset_index(drop=True)

    # ------------------------------------------------------------------
    # 分类（可解释规则）
    # ------------------------------------------------------------------
    @staticmethod
    def classify(df: pd.DataFrame) -> Dict[str, Any]:
        """对截至最后一根的指数序列做 regime 分类。返回评分、置信度与特征证据。"""
        if df is None or df.empty or len(df) < MIN_BARS:
            return {"regime": None, "label": "数据不足", "score": 0.0,
                    "confidence": 0.0, "fallback": True, "features": {}}
        close = pd.to_numeric(df["close"], errors="coerce")
        ma20 = close.rolling(20).mean()
        ma60 = close.rolling(60).mean()
        last = df.iloc[-1]
        c = float(close.iloc[-1])
        m20 = float(ma20.iloc[-1])
        m60 = float(ma60.iloc[-1]) if not np.isnan(ma60.iloc[-1]) else float(c)
        slope20 = float((ma20.iloc[-1] / ma20.iloc[-6] - 1.0) * 100.0) if len(df) >= 26 else 0.0
        ret20 = float((close.iloc[-1] / close.iloc[-21] - 1.0) * 100.0) if len(df) >= 22 else 0.0
        high = pd.to_numeric(df["high"], errors="coerce")
        low = pd.to_numeric(df["low"], errors="coerce")
        # 命名取「振幅」而非 ATR：这里只取 (high-low)，不含真实波幅的 prev_close 两项，
        # 与 src/utils/indicators.atr 不是同一个量（此前误名为 atr_pct）。
        amplitude_pct20 = float(
            ((high - low) / close.replace(0, np.nan)).rolling(20).mean().iloc[-1] * 100.0
        )

        pos_ma20 = (c / m20 - 1.0) * 100.0 if m20 > 0 else 0.0
        align = (m20 / m60 - 1.0) * 100.0 if m60 > 0 else 0.0

        score = float(np.clip(
            pos_ma20 * 2.0 + align * 2.0 + slope20 * 3.0 + ret20 * 1.5, -100.0, 100.0))
        if score >= UP_THRESHOLD:
            regime, label = REGIME_UP, REGIME_LABELS[REGIME_UP]
        elif score <= DOWN_THRESHOLD:
            regime, label = REGIME_DOWN, REGIME_LABELS[REGIME_DOWN]
        else:
            regime, label = REGIME_RANGE, REGIME_LABELS[REGIME_RANGE]
        return {
            "regime": regime,
            "label": label,
            "score": round(score, 2),
            "confidence": round(min(1.0, abs(score) / CONFIDENCE_FULL), 4),
            "fallback": False,
            "index_close": round(c, 2),
            "date": str(last["date"].date()) if hasattr(last["date"], "date") else str(last["date"]),
            "features": {
                "pos_ma20_pct": round(pos_ma20, 3),
                "ma20_ma60_align_pct": round(align, 3),
                "ma20_slope5_pct": round(slope20, 3),
                "ret20_pct": round(ret20, 3),
                "amplitude_pct20": round(amplitude_pct20, 3),
                "ma20": round(m20, 2),
                "ma60": round(m60, 2),
            },
        }

    # ------------------------------------------------------------------
    # 对外接口
    # ------------------------------------------------------------------
    def get_regime(self, d: Optional[date] = None) -> Dict[str, Any]:
        """当前（或历史某日）市场 regime。失败时返回 fallback（不影响调用方）。"""
        key = d.isoformat() if d else "today"
        if key in self._regime_cache:
            return self._regime_cache[key]
        if self._df is None:
            self._df = self._fetch_index_df()
        if self._df is None or self._df.empty:
            return {"regime": None, "label": "数据不足", "score": 0.0,
                    "confidence": 0.0, "fallback": True, "features": {}}
        df = self._truncate_to(self._df, d)
        result = self.classify(df)
        self._regime_cache[key] = result
        return result
