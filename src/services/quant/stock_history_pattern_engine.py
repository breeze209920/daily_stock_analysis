# -*- coding: utf-8 -*-
"""
个股历史K线模式画像引擎 (Stock History Pattern Engine) v1.0
===========================================================

核心思路：**以个股自身历史K线数据为主要分析依据**——
把当前K线技术状态与「该股历史上相似状态」做匹配，统计相似状态之后
的真实走势（未来 N 根K线），得到经验概率 / 期望收益 / 收益分布，
用于动态预测当前时刻后的价格涨跌；规则评分作为基线，台账作为兜底验证。

原理（"历史相似K线" / KNN on technical state）：
1. 对每根历史K线提取**尺度不变**技术特征（动量 / 均线偏离 / 量比 / RSI /
   ATR / 区间位置 / K线形态比例），消除个股价位与股本差异；
2. 以当前最后一根K线的特征向量为查询，在该股历史库中找 top-K 最相似时刻；
3. 聚合这些时刻的「未来 N 根K线收益」→ 经验上涨概率、平均收益、分位数分布；
4. 样本不足 / 证据弱时 **兜底回退** 到规则评分（由台账回放持续校准）。

防未来函数：相似样本的未来窗口必须完全落在查询时刻之前（t+horizon <= T），
绝不用查询时刻之后的数据充当样本未来。

输入：任意周期K线 DataFrame（date/open/high/low/close/volume[, turnover]），
日线/分钟线通用，horizon 单位与K线周期一致。
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from src.utils.data_processing import env_float, env_int
from src.utils.indicators import atr, wilder_rsi

logger = logging.getLogger(__name__)

# 尺度不变特征列（全部为比值/位置类，跨个股、跨价位可比）
FEATURE_COLS: Tuple[str, ...] = (
    "mom1", "mom3", "mom5", "mom10",       # 动量
    "bias_ma5", "bias_ma10", "bias_ma20",  # 均线偏离
    "vol_ratio",                            # 量比
    "rsi6",                                 # 超买超卖
    "atr_pct",                              # 波动率（ATR/收盘）
    "pos_20",                               # 20周期区间位置 0-1
    "body_ratio", "upper_shadow", "lower_shadow",  # K线形态比例
)

DEFAULT_TOP_K = 20
DEFAULT_MIN_SAMPLES = 8
DEFAULT_WARMUP = 30
DEFAULT_EXCLUDE_RECENT = 10      # 查询点附近最近 N 根不参与匹配（避免自相关偏置）
DEFAULT_EVIDENCE_WEAK_GAP = 0.06  # |prob-0.5| 低于该值视为证据弱 → 兜底
DEFAULT_MAX_SCORE_DELTA = 10.0    # 历史证据对规则分的最大调整幅度（±）


class StockHistoryPatternEngine:
    """个股历史K线模式画像引擎。"""

    def __init__(
        self,
        top_k: Optional[int] = None,
        min_samples: Optional[int] = None,
        warmup: Optional[int] = None,
        exclude_recent: Optional[int] = None,
        evidence_weak_gap: Optional[float] = None,
        max_score_delta: Optional[float] = None,
    ) -> None:
        self.top_k = top_k if top_k is not None else env_int("HISTORY_PATTERN_TOP_K", DEFAULT_TOP_K)
        self.min_samples = min_samples if min_samples is not None else env_int(
            "HISTORY_PATTERN_MIN_SAMPLES", DEFAULT_MIN_SAMPLES)
        self.warmup = warmup if warmup is not None else env_int(
            "HISTORY_PATTERN_WARMUP", DEFAULT_WARMUP)
        self.exclude_recent = exclude_recent if exclude_recent is not None else env_int(
            "HISTORY_PATTERN_EXCLUDE_RECENT", DEFAULT_EXCLUDE_RECENT)
        self.evidence_weak_gap = evidence_weak_gap if evidence_weak_gap is not None else env_float(
            "HISTORY_PATTERN_WEAK_GAP", DEFAULT_EVIDENCE_WEAK_GAP)
        self.max_score_delta = max_score_delta if max_score_delta is not None else env_float(
            "HISTORY_PATTERN_MAX_SCORE_DELTA", DEFAULT_MAX_SCORE_DELTA)

    # ------------------------------------------------------------------
    # 特征工程（尺度不变）
    # ------------------------------------------------------------------
    def compute_features(self, df: pd.DataFrame) -> pd.DataFrame:
        if df is None or df.empty:
            return pd.DataFrame()
        close = pd.to_numeric(df["close"], errors="coerce")
        high = pd.to_numeric(df.get("high", close), errors="coerce")
        low = pd.to_numeric(df.get("low", close), errors="coerce")
        volume = pd.to_numeric(df.get("volume", pd.Series(1.0, index=df.index)), errors="coerce").fillna(0.0)

        out = pd.DataFrame(index=df.index)
        for p, name in ((1, "mom1"), (3, "mom3"), (5, "mom5"), (10, "mom10")):
            out[name] = close.pct_change(p) * 100.0
        for ma, name in ((5, "bias_ma5"), (10, "bias_ma10"), (20, "bias_ma20")):
            ma_v = close.rolling(ma).mean()
            out[name] = (close - ma_v) / ma_v.replace(0, np.nan) * 100.0
        vol_ma5_prev = volume.shift(1).rolling(5).mean()
        out["vol_ratio"] = volume / vol_ma5_prev.replace(0, np.nan)
        # Wilder 口径，除零兜底由 canonical 实现承担（上涨无下跌→100，横盘→50）
        out["rsi6"] = wilder_rsi(close, 6)
        # ATR(14)，口径见 src.utils.indicators.atr（Wilder 平滑）
        out["atr_pct"] = atr(high, low, close, 14) / close.replace(0, np.nan) * 100.0
        rng_20 = close.rolling(20).max() - close.rolling(20).min()
        out["pos_20"] = (close - close.rolling(20).min()) / rng_20.replace(0, np.nan)
        body = (close - df["open"]).abs()
        rng = (high - low).replace(0, np.nan)
        out["body_ratio"] = body / rng
        out["upper_shadow"] = (high - pd.concat([df["open"], close], axis=1).max(axis=1)) / rng
        out["lower_shadow"] = (pd.concat([df["open"], close], axis=1).min(axis=1) - low) / rng
        return out.replace([np.inf, -np.inf], np.nan)

    # ------------------------------------------------------------------
    # 模式库构建与查询
    # ------------------------------------------------------------------
    def build_library(
        self,
        df: pd.DataFrame,
        horizon: int,
        *,
        features: Optional[pd.DataFrame] = None,
        max_sample_index: Optional[int] = None,
    ) -> Dict[str, Any]:
        """构建可查询的模式库。

        样本 = 历史K线中「未来 horizon 根K线收益已知且完全落在查询时刻之前」的K线。
        """
        result: Dict[str, Any] = {
            "ok": False, "reason": "数据不足", "features": None,
            "forward": None, "dates": None, "indexes": None,
        }
        if df is None or df.empty or len(df) < self.warmup + horizon + 2:
            return result
        feats = features if features is not None else self.compute_features(df)
        if feats.empty:
            return result

        close = pd.to_numeric(df["close"], errors="coerce")
        # 样本 t 需满足 t + horizon <= len-1（未来窗口不越过查询点）
        query_index = len(df) - 1 if max_sample_index is None else int(max_sample_index) + horizon
        last_sample = query_index - horizon
        if last_sample < self.warmup:
            return result
        idx = np.arange(self.warmup, last_sample + 1)
        feats_valid = feats.iloc[idx]
        feats_valid = feats_valid[list(FEATURE_COLS)].astype(float)
        feats_valid = feats_valid.replace([np.inf, -np.inf], np.nan).dropna()
        if len(feats_valid) < self.min_samples:
            return result

        lib_idx = feats_valid.index.to_numpy()
        forward = (close.iloc[lib_idx + horizon].to_numpy() / close.iloc[lib_idx].to_numpy() - 1.0) * 100.0
        dates = self._date_list(df, lib_idx)
        result.update({
            "ok": True,
            "reason": "ok",
            "features": feats_valid.to_numpy(dtype=float),
            "forward": np.asarray(forward, dtype=float),
            "dates": dates,
            "indexes": lib_idx,
        })
        return result

    @staticmethod
    def _date_list(df: pd.DataFrame, idx: np.ndarray) -> List[str]:
        ts_col = "timestamps" if "timestamps" in df.columns else "date"
        if ts_col in df.columns:
            try:
                return [str(df[ts_col].iloc[i])[:10] for i in idx]
            except Exception:  # noqa: BLE001
                return []
        return []

    def query(
        self,
        df: pd.DataFrame,
        horizon: int,
        *,
        features: Optional[pd.DataFrame] = None,
        query_index: Optional[int] = None,
    ) -> Dict[str, Any]:
        """用最后一根K线的技术状态匹配历史相似形态，返回经验统计。"""
        result: Dict[str, Any] = {
            "ok": False, "fallback": True, "reason": "数据不足",
            "n": 0, "prob_up": None, "avg_return": None, "median": None,
            "p25": None, "p75": None, "worst": None, "best": None,
            "mean_distance": None, "matched": [],
        }
        query_idx = len(df) - 1 if query_index is None else int(query_index)
        if query_idx < 0 or query_idx >= len(df):
            result["reason"] = "查询索引无效"
            return result
        feats = features if features is not None else self.compute_features(df)
        lib = self.build_library(
            df,
            horizon,
            features=feats,
            max_sample_index=query_idx - horizon,
        )
        if not lib["ok"]:
            result["reason"] = lib["reason"]
            return result

        if feats.empty or len(feats) < self.warmup:
            result["reason"] = "特征不足"
            return result
        query_vec = feats.iloc[query_idx][list(FEATURE_COLS)].astype(float)
        query_vec = query_vec.replace([np.inf, -np.inf], np.nan)
        if query_vec.isna().any():
            result["reason"] = "查询特征缺失"
            return result

        lib_feats = lib["features"]
        mean = lib_feats.mean(axis=0)
        std = lib_feats.std(axis=0) + 1e-9
        lib_norm = (lib_feats - mean) / std
        query_norm = ((query_vec.to_numpy() - mean) / std).astype(float)

        dists = np.sqrt(((lib_norm - query_norm) ** 2).sum(axis=1))
        # 排除查询点附近最近 N 根（避免自相关偏置）
        near_mask = np.abs(lib["indexes"] - query_idx) <= self.exclude_recent
        candidates = np.where(~near_mask)[0]
        if len(candidates) < self.min_samples:
            result["reason"] = f"排除近期样本后不足 {self.min_samples} 个"
            return result

        k = min(self.top_k, len(candidates))
        order = candidates[np.argsort(dists[candidates])[:k]]
        fwd = lib["forward"][order]
        d = dists[order]

        n = int(len(fwd))
        prob_up = float((fwd > 0).mean())
        avg_return = float(fwd.mean())
        median = float(np.median(fwd))
        p25, p75 = float(np.percentile(fwd, 25)), float(np.percentile(fwd, 75))
        matched = []
        for i, pos in enumerate(order):
            matched.append({
                "date": lib["dates"][pos] if pos < len(lib["dates"]) else "",
                "forward_return": round(float(fwd[i]), 4),
            })

        result.update({
            "ok": True,
            "fallback": False,
            "reason": "ok",
            "n": n,
            "prob_up": prob_up,
            "avg_return": round(avg_return, 4),
            "median": round(median, 4),
            "p25": round(p25, 4),
            "p75": round(p75, 4),
            "worst": round(float(fwd.min()), 4),
            "best": round(float(fwd.max()), 4),
            "mean_distance": round(float(d.mean()), 4),
            "matched": matched[:5],
        })
        return result

    # ------------------------------------------------------------------
    # 与规则评分融合
    # ------------------------------------------------------------------
    def blend(
        self,
        rule_score: float,
        evidence: Dict[str, Any],
    ) -> Tuple[float, bool, Dict[str, Any]]:
        """把历史证据融合进规则分。

        Returns:
            (blended_score, applied, detail)
            - applied=False 表示证据不足/证据弱 → 兜底使用规则分（由台账验证）
        """
        detail: Dict[str, Any] = {"applied": False, "delta": 0.0, "reason": "fallback"}
        if not evidence.get("ok") or evidence.get("fallback", True):
            return float(rule_score), False, detail
        n = int(evidence.get("n", 0))
        prob_up = float(evidence.get("prob_up", 0.5))
        if n < self.min_samples or abs(prob_up - 0.5) < self.evidence_weak_gap:
            detail["reason"] = "evidence_weak" if n >= self.min_samples else "insufficient_samples"
            return float(rule_score), False, detail

        sample_ramp = min(1.0, n / self.min_samples)
        strength = (prob_up - 0.5) * 2.0  # [-1, 1]
        delta = float(np.clip(strength * self.max_score_delta * sample_ramp,
                              -self.max_score_delta, self.max_score_delta))
        blended = float(np.clip(rule_score + delta, 0.0, 100.0))
        detail.update({
            "applied": True,
            "delta": round(delta, 2),
            "n": n,
            "prob_up": prob_up,
            "avg_return": evidence.get("avg_return"),
            "sample_ramp": round(sample_ramp, 2),
        })
        return blended, True, detail


def summarize_evidence(evidence: Dict[str, Any], label: str) -> str:
    """把证据对象压缩为可展示的一句话（用于盯盘信号/通知）。"""
    if not evidence.get("ok") or evidence.get("fallback", True):
        return f"{label}：无有效历史样本（兜底规则）"
    dates = [m["date"] for m in evidence.get("matched", []) if m.get("date")]
    return (
        f"{label}：{evidence['n']}次相似形态，未来上涨概率{evidence['prob_up']:.0%}"
        f"（平均{evidence['avg_return']:+.2f}%，中位{evidence['median']:+.2f}%）"
        + (f"，相似日 {'/'.join(dates[:3])}" if dates else "")
    )
