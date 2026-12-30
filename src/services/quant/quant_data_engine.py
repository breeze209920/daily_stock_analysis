import logging
import math
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from src.core.kline_predictor import KLinePredictor
from src.utils.indicators import (
    # 同 kline_predictor：``atr`` / ``macd`` / ``wilder_rsi`` 保留为 canonical 绑定供
    # 守卫测试断言，实际计算走 shared_*（同一条 canonical 路径，按内容共享）。
    atr,  # noqa: F401
    macd,  # noqa: F401
    rolling_max,
    rolling_shift,
    wilder_rsi,  # noqa: F401
)
from src.utils.frame_views import column_views
from src.utils.shared_indicators import (
    shared_atr,
    shared_kdj,
    shared_macd,
    shared_rolling_mean,
    shared_wilder_rsi,
)

from .local_ml_engine import LocalMLEngine, train_and_predict_cached

logger = logging.getLogger(__name__)

#: evaluate_stock 热路径需要按列取数的数值列（末两行字典视图与尾部统计共用）。
_EVAL_VIEW_COLUMNS: Tuple[str, ...] = (
    "open", "close", "low", "high", "volume",
    "MA5", "MA20", "MA60", "MACD_line", "MACD_hist",
    "RSI14", "VolRatio", "Momentum20", "Momentum60", "High20",
)


class QuantDataEngine:
    """
    量化硬过滤引擎 (Quant Engine)
    负责在 LLM 大模型软研判之前，使用 Pandas 对初筛股票池进行严格的技术指标和量价计算。
    支持灰度评分、异常值过滤、真伪突破验证。
    """

    # 科学默认权重（基于A股实证研究，均线趋势为最强结构信号）
    # 各项合计 = 100，对应 tech_score 完整映射到满分区间
    _DEFAULT_FACTOR_WEIGHTS: Dict[str, int] = {
        "momentum20":   20,  # 20日动量：捕捉短期趋势延续性
        "momentum60":   15,  # 60日动量：中期趋势方向确认
        "maTrend":      25,  # 均线多头排列：最强结构性信号
        "macdStrength": 20,  # MACD强度：动能质量过滤器
        "rsiStatus":    10,  # RSI状态：超买/超卖区间保护
        "volRatio":     10,  # 量比：成交量对价格信号的确认
    }

    def __init__(self, config_payload: Dict[str, Any]):
        self.config = config_payload or {}
        self.trend_cfg = self.config.get("trend", {})
        self.momentum_cfg = self.config.get("momentum", {})
        self.osc_cfg = self.config.get("oscillators", {})
        # 优先使用 MongoDB 配置，缺失时 fallback 到科学默认值
        raw_weights = self.config.get("factorWeights", {})
        self.weights = raw_weights if raw_weights else self._DEFAULT_FACTOR_WEIGHTS
        # 默认最低及格线
        self.pass_threshold = 60.0

    def _calculate_indicators(self, df: pd.DataFrame) -> pd.DataFrame:
        """为单只股票的日K线 df 计算技术指标，并进行异常数据清洗。

        全市场扫描热路径（每只候选股都要过这里）。原实现逐列 ``df[col] = ...`` 插入
        16 个指标列、并调用 pandas ``rolling``/``ewm``：单股实测 ~8.3ms，其中一半是
        pandas 的固定调用开销（Window 构造、BlockManager 插入、索引对齐），算术本身只有
        几十微秒。这里改为「numpy 滚动原语（``src.utils.indicators``，与 KLinePredictor
        同一份实现）+ 一次 DataFrame 组装」：单股 ~1.4ms（5.7×），数值与原实现逐列等价
        （40 只真实标的 + 边界用例比对，容差 1e-12 内 0 差异）。
        """
        if len(df) == 0:
            return df.copy()

        # 确保按日期升序：已是 datetime64 且单调递增时跳过解析/排序（省 ~0.5ms/股）。
        # 不再无条件 df.copy()：只有需要改写 date 列时才拷贝（其余分支 sort/ffill 都会返回新帧），
        # 扫描热路径的帧已是 datetime64 + 升序，省掉一次整帧拷贝。
        if "date" in df.columns:
            date_col = df["date"]
            if date_col.dtype.kind != "M":
                date_col = pd.to_datetime(date_col)
                df = df.copy()
                df["date"] = date_col
            if not date_col.is_monotonic_increasing:
                df = df.sort_values("date").reset_index(drop=True)
            elif not df.index.equals(pd.RangeIndex(len(df))):
                df = df.reset_index(drop=True)

        _views = column_views(df)

        def _float_array(name: str) -> np.ndarray:
            values = _views.get(name) if _views is not None else None
            if values is not None and values.dtype.kind in "biuf":
                return np.asarray(values, dtype=np.float64)
            series = df[name]
            dtype = series.dtype
            if dtype == np.float64:
                return series.to_numpy(copy=False)
            if dtype.kind in "iu":
                return series.to_numpy(dtype=np.float64)
            return pd.to_numeric(series, errors="coerce").to_numpy(dtype=np.float64)

        # ---- 数据异常值与除权断层清洗 (Outlier Removal) ----
        # 口径同 pandas pct_change()：NaN 传播（pandas 3 默认 fill_method=None）。
        # close 在 ffill 之前取：保持原实现「close 用原始序列、high/low/volume 用 ffill 后」的口径。
        close = _float_array("close")
        n = close.shape[0]
        if n > 1:
            with np.errstate(divide="ignore", invalid="ignore"):
                pct_chg = close[1:] / close[:-1] - 1.0
            # 数据源已强制使用前复权(qfq)，若出现 >25% 的断层跌幅，说明存在数据质量异常（如长时间停牌后复牌补跌，或底层未正确复权），直接过滤。
            if (pct_chg[-20:] < -0.25).any():
                logger.debug("Data anomaly detected (unadjusted split/dividend or extreme gap in last 20 days).")
                return pd.DataFrame()  # 抛弃这只股票

        # 缺失值填充 (不超过3天，否则认为长期停牌)
        df = df.ffill(limit=3)
        # ffill 后块已变，重取视图（~8µs）；用 numpy 判定最后 20 根是否仍有缺口
        _views = column_views(df)
        close_ff = _float_array("close")
        if pd.isna(close_ff[-20:]).any():
            logger.debug("Data anomaly detected (prolonged suspension in last 20 days).")
            return pd.DataFrame()

        high = _float_array("high")
        low = _float_array("low")
        volume = _float_array("volume")

        columns: Dict[str, np.ndarray] = {}

        # 1. 均线 (MA)
        # 走 shared_*：与 KLinePredictor.evaluate_signal / _score_single_df 尾部 /
        # _count_golden_crosses 按内容共享，同一标的的 MA/MACD/RSI 整条链路只算一次。
        for ma_period in (5, 10, 20, 60):
            columns[f"MA{ma_period}"] = shared_rolling_mean(close, ma_period)

        # 2. MACD (10, 20, 7)，口径见 src.utils.indicators.macd（柱为 ×2 的国内软件口径）
        dif, dea, hist = shared_macd(close)
        columns["MACD_line"] = dif
        columns["MACD_signal"] = dea
        columns["MACD_hist"] = hist

        # 3. KDJ (9, 3, 3)：9 日滚动极值 min_periods=9（与 pandas rolling(9) 默认一致，前 8 根为 NaN）
        # 走 shared_kdj：与 market_scan_service._count_golden_crosses 按内容共享（同一 high/low/close
        # 只算一次），公式收敛在 src.utils.indicators.kdj_arrays。
        kdj_k, kdj_d, kdj_j, rsv = shared_kdj(high, low, close)
        columns["RSV"] = rsv
        columns["K"] = kdj_k
        columns["D"] = kdj_d
        columns["J"] = kdj_j

        # 4. RSI (14)
        columns["RSI14"] = shared_wilder_rsi(close, 14)

        # 5. 动量 (Momentum 20 & 60)
        for label, period in (("Momentum20", 20), ("Momentum60", 60)):
            momentum = np.full(n, np.nan, dtype=float)
            if n > period:
                with np.errstate(divide="ignore", invalid="ignore"):
                    momentum[period:] = (close[period:] / close[:-period] - 1.0) * 100.0
            columns[label] = momentum

        # 6. 量比估算 (5日均量)
        vol_ma5 = rolling_shift(shared_rolling_mean(volume, 5), 1)
        with np.errstate(invalid="ignore"):
            columns["VolRatio"] = volume / (vol_ma5 + 1e-8)

        # 7. N日新高
        columns["High20"] = rolling_max(high, 20, min_periods=20)

        # 一次组装：避免 16 次 df[col] = ... 的 BlockManager 插入开销。
        # 用 2D 矩阵构造单个 Block 再 concat（16 列逐列构造 ~246µs → ~173µs），列序/ dtype 不变。
        names = list(columns)
        return pd.concat(
            [df, pd.DataFrame(
                np.column_stack([columns[name] for name in names]),
                columns=names,
                index=df.index,
            )],
            axis=1,
        )



    def evaluate_stock(
        self,
        code: str,
        name: str,
        df: pd.DataFrame,
    ) -> Tuple[bool, float, List[str], str]:
        """
        对单只股票进行量价指标研判。
        返回 (是否通过, 综合打分, 亮眼特征列表, 淘汰原因)
        通过的股票其 features 列表末尾会追加 quant_anchor 字符串，
        格式为 "quant_anchor:atr14=X.XX,ma20=X.XX,ma5_bias=X.XX%"
        供下游 pipeline 解析并注入 context_snapshot。
        """
        if df is None or len(df) < 60:
            return False, 0.0, [], "FAIL_DATA_INCOMPLETE"

        df = self._calculate_indicators(df)
        if len(df) < 60:
            return False, 0.0, [], "FAIL_DATA_ANOMALY"

        # 一次取数值列数组视图 + 末两行字典视图：
        # 原 df.iloc[-1]/[-2] 在含 Arrow 字符串列的帧上 ~0.1ms/次，后续还有 40+ 次 Series.get；
        # 字典 + 列数组视图让尾部统计（min/mean/std）直接走 numpy，输出逐值一致。
        _views = column_views(df)
        if _views is not None and all(name in _views for name in _EVAL_VIEW_COLUMNS):
            latest = {name: values[-1] for name, values in _views.items()}
            prev = {name: values[-2] for name, values in _views.items()}

            def _col(name: str) -> np.ndarray:
                values = _views.get(name)
                if values is not None:
                    return values
                return df[name].to_numpy(dtype=float, copy=False)
        else:
            latest = df.iloc[-1]
            prev = df.iloc[-2]

            def _col(name: str) -> np.ndarray:
                return df[name].to_numpy(dtype=float, copy=False)

        features = []
        c = latest["close"]
        low_v = latest["low"]
        
        # === 高精度 K线引擎评估 ===
        try:
            predictor = KLinePredictor(rr_threshold=1.5)
            pred_result = predictor.evaluate_signal(df)
            kline_action = pred_result.get("action", "hold")
            kline_rr = pred_result.get("rr_ratio", 0)
        except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.debug("K线信号计算失败（默认 hold）")
            kline_action = "hold"
            kline_rr = 0

        # 基础分
        base_score = 70.0
        fail_reason = ""
        is_passed = True
        
        # 强制右侧交易过滤（用户确认的严格策略）
        if kline_action == "watch":
            is_passed = False
            fail_reason = "FAIL_TREND_KLINE_WATCH"
            return False, 0.0, [], fail_reason

        # ==========================================
        # 4. K 线量化引擎共振加分 (v2.0 适配)
        # ==========================================
        if kline_action == "strong_buy":
            base_score += 25
            features.append(f"🔥 K线形态强共振买点(RR={kline_rr:.1f}x)")
        elif kline_action == "buy":
            base_score += 15
            features.append(f"K线引擎确认买点(RR={kline_rr:.1f}x)")
        elif kline_action == "reduce":
            base_score -= 15
            features.append("⚠️ K线引擎提示减仓/观望")
        elif kline_action == "sell":
            base_score -= 20
            features.append(f"K线引擎空头确认(RR={kline_rr:.1f}x)，规避")
        elif kline_action == "strong_sell":
            base_score -= 25
            features.append("K线引擎强空信号，直接淘汰")

        # 极低分拦截（综合得分低于50直接淘汰，宁缺毋滥）
        if base_score < 50:
            is_passed = False
            fail_reason = "FAIL_SCORE_TOO_LOW"
            return False, 0.0, [], fail_reason

        # ==========================================
        # 1. 基础软性过滤 (灰度评分替代一票否决)
        # ==========================================

        # 跌破 MA20 扣分逻辑
        if self.trend_cfg.get("closeAboveMa20") and pd.notna(latest.get("MA20")):
            if c < latest["MA20"]:
                dist = (latest["MA20"] - c) / latest["MA20"]
                if dist > 0.03:
                    # 跌破过多，直接淘汰
                    is_passed = False
                    fail_reason = "FAIL_TREND_BROKEN_MA20"
                else:
                    # 跌破在 3% 以内，仅扣分
                    base_score -= 15

        if self.trend_cfg.get("ma20AboveMa60") and pd.notna(latest.get("MA20")) and pd.notna(latest.get("MA60")):
            if latest["MA20"] < latest["MA60"]:
                base_score -= 20
                if latest["MA20"] < latest["MA60"] * 0.95:
                    is_passed = False
                    fail_reason = "FAIL_TREND_BEARISH_MA20_60"

        vol_ratio_cfg = self.momentum_cfg.get("volRatio", {})
        if vol_ratio_cfg.get("enabled"):
            min_ratio = vol_ratio_cfg.get("min", 1.5)
            if pd.notna(latest.get("VolRatio")):
                if latest["VolRatio"] < min_ratio:
                    base_score -= 10
                else:
                    features.append(f"放量明显(量比>{min_ratio})")
                    base_score += 5

        if self.momentum_cfg.get("momentum20And60Positive"):
            if pd.notna(latest.get("Momentum20")) and latest["Momentum20"] <= 0:
                base_score -= 10
            if pd.notna(latest.get("Momentum60")) and latest["Momentum60"] <= 0:
                base_score -= 10

        if self.osc_cfg.get("macdAboveZero"):
            if pd.notna(latest.get("MACD_line")) and latest["MACD_line"] < 0:
                base_score -= 15

        if self.osc_cfg.get("macdHistPositive"):
            if pd.notna(latest.get("MACD_hist")) and latest["MACD_hist"] < 0:
                base_score -= 10

        rsi_cfg = self.osc_cfg.get("rsiRange", {})
        if rsi_cfg.get("enabled") and pd.notna(latest.get("RSI14")):
            if latest["RSI14"] < rsi_cfg.get("min", 0) or latest["RSI14"] > rsi_cfg.get("max", 100):
                base_score -= 15

        # P0-B: MA5 偏离度惩罚（防止在跌破/偏离 MA5 时给出做多信号）
        if pd.notna(latest.get("MA5")) and latest["MA5"] > 0:
            ma5 = latest["MA5"]
            bias_pct = (c - ma5) / ma5 * 100  # 正=高于MA5，负=低于MA5
            if bias_pct < -5.0:
                # 跌破 MA5 超 5%：重度扣分并写入 context 供门禁使用
                base_score -= 20
                features.append(f"跌破MA5偏离{bias_pct:.1f}%_重度减分")
            elif bias_pct < -3.0:
                # 跌破 MA5 3-5%：轻度扣分
                base_score -= 10
                features.append(f"跌破MA5偏离{bias_pct:.1f}%_减分")
            elif bias_pct > 8.0:
                # 偏离 MA5 上方超 8%（追高风险）
                base_score -= 10
                features.append(f"偏离MA5上方{bias_pct:.1f}%_追高减分")

        if not is_passed:
            return False, 0.0, [], fail_reason

        # ==========================================
        # 1.5 本地 ML 引擎研判 (SVM + Random Forest)
        # ==========================================
        try:
            # 内容寻址缓存：同一批日线重复评估（同日重复扫描 / 多选股入口）直接复用
            # 确定性训练结果，与现场重训逐值一致；数据变化时指纹变化自动重训。
            ml_result = train_and_predict_cached(code, df)
            if ml_result is not None:
                win_rate, ml_details = ml_result
                if win_rate > 60:
                    base_score += 15
                    features.append(f"🤖 ML看涨(胜率{win_rate:.1f}%)")
                elif win_rate < 40:
                    base_score -= 15
                    features.append(f"⚠️ ML提示风险(胜率{win_rate:.1f}%)")
                
                # 机构资金替代特征
                inst_proxy = ml_details.get("inst_buying_proxy", 0)
                if inst_proxy > 0:
                    features.append("💼 机构显著流入")
                    base_score += 10
                elif inst_proxy < 0:
                    features.append("散户主导(机构流出)")
                    base_score -= 5
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning(f"ML引擎预测失败: {e}")

        # ==========================================
        # 2. 特征形态 (OR 逻辑，一旦命中不仅加分且通过)
        # ==========================================
        pattern_requires = 0
        pattern_matched = 0

        # 突破20日新高 (要求收盘价突破且涨幅>2%才算有效突破)
        if self.trend_cfg.get("break20DayHigh"):
            pattern_requires += 1
            if pd.notna(prev.get("High20")) and c > prev["High20"]:
                pct_chg = (c - prev["close"]) / prev["close"]
                if pct_chg >= 0.02:
                    pattern_matched += 1
                    features.append("有效突破20日新高")
                    base_score += 15
                else:
                    base_score -= 5 # 假突破惩罚

        # 缩量回踩 MA
        pullback_cfg = self.trend_cfg.get("pullbackToMa", {})
        if pullback_cfg.get("enabled"):
            pattern_requires += 1
            target_ma = pullback_cfg.get("targetMa", 20)
            ma_val = latest.get(f"MA{target_ma}")
            if pd.notna(ma_val):
                dist = (low_v - ma_val) / ma_val
                # 价格靠近 MA 且不能放巨量
                if 0 <= dist <= 0.02 and latest.get("VolRatio", 1.0) < 1.2:
                    pattern_matched += 1
                    features.append(f"缩量精准回踩 MA{target_ma}")
                    base_score += 10

        # 量价底背离
        if self.trend_cfg.get("volumePriceDivergence"):
            pattern_requires += 1
            min_close_20 = float(np.nanmin(_col("close")[-20:]))
            if c <= min_close_20 * 1.03: # 放宽到底部 3% 区间
                min_macd_20 = float(np.nanmin(_col("MACD_hist")[-20:]))
                if latest["MACD_hist"] > min_macd_20:
                    pattern_matched += 1
                    features.append("量价底背离迹象")
                    base_score += 15

        # 极致缩量
        shrink_cfg = self.momentum_cfg.get("volumeShrink", {})
        if shrink_cfg.get("enabled"):
            pattern_requires += 1
            last_days = shrink_cfg.get("lastDays", 3)
            prev_days = shrink_cfg.get("prevDays", 5)
            shrink_pct = shrink_cfg.get("shrinkPercent", 20)

            if len(df) > (last_days + prev_days):
                _vol = _col("volume")
                last_vol_avg = float(np.nanmean(_vol[-last_days:]))
                prev_vol_avg = float(np.nanmean(_vol[-(last_days+prev_days):-last_days]))

                if prev_vol_avg > 0 and (last_vol_avg / prev_vol_avg) <= (1 - shrink_pct / 100):
                    pattern_matched += 1
                    features.append("极致缩量")
                    base_score += 10

                    if shrink_cfg.get("withLongLowerShadow"):
                        body = abs(c - latest["open"])
                        lower_shadow = min(c, latest["open"]) - low_v
                        if lower_shadow > body * 2: # 更严格的下影线判定
                            features.append("长下影线探底")
                            base_score += 10

        # MACD 金叉
        if self.osc_cfg.get("macdGoldenCross"):
            pattern_requires += 1
            if pd.notna(prev.get("MACD_hist")) and pd.notna(latest.get("MACD_hist")):
                if prev["MACD_hist"] <= 0 and latest["MACD_hist"] > 0:
                    pattern_matched += 1
                    features.append("MACD金叉")
                    base_score += 10

        if pattern_requires > 0 and pattern_matched == 0:
            return False, 0.0, [], "FAIL_PATTERN_NOT_MATCHED"

        # ---------------- 最终评分系统 ----------------
        try:
            w_m20  = float(self.weights.get("momentum20",   self._DEFAULT_FACTOR_WEIGHTS["momentum20"]))   / 100.0
            w_m60  = float(self.weights.get("momentum60",   self._DEFAULT_FACTOR_WEIGHTS["momentum60"]))   / 100.0
            w_macd = float(self.weights.get("macdStrength", self._DEFAULT_FACTOR_WEIGHTS["macdStrength"])) / 100.0
            w_trend= float(self.weights.get("maTrend",      self._DEFAULT_FACTOR_WEIGHTS["maTrend"]))      / 100.0
            w_rsi  = float(self.weights.get("rsiStatus",    self._DEFAULT_FACTOR_WEIGHTS["rsiStatus"]))    / 100.0
            w_vol  = float(self.weights.get("volRatio",     self._DEFAULT_FACTOR_WEIGHTS["volRatio"]))     / 100.0

            # ---- 动量分（线性映射，Momentum20±25% 对应0-100分）----
            s_m20 = max(0, min(100, 50 + latest.get("Momentum20", 0) * 2))
            s_m60 = max(0, min(100, 50 + latest.get("Momentum60", 0) * 1.5))

            # ---- MACD分（tanh归一化：基于近20日MACD_hist标准差，消除绝对值差异）----
            macd_val = latest.get("MACD_hist", 0)
            s_macd = 50
            if pd.notna(macd_val) and "MACD_hist" in df.columns:
                macd_std = float(np.nanstd(_col("MACD_hist")[-20:], ddof=1) or 0)
                if macd_std > 1e-8:
                    macd_normalized = macd_val / macd_std
                    # tanh 映射: [-inf,+inf] -> [-1,+1] -> [0,100]
                    s_macd = int((math.tanh(macd_normalized) + 1.0) * 50)
                else:
                    # 标准差为0（价格无波动），给中性分
                    s_macd = 50

            # ---- 均线趋势分（多头排列阶梯加分）----
            s_trend = 50
            if pd.notna(latest.get("MA5")) and pd.notna(latest.get("MA20")):
                if latest["MA5"] > latest["MA20"]:
                    s_trend = 80
                if pd.notna(latest.get("MA60")) and latest["MA20"] > latest["MA60"]:
                    s_trend = 100

            # ---- RSI分（非对称评分：目标55，超买>70重度惩罚，适配A股动量特征）----
            rsi = latest.get("RSI14", 50)
            if pd.notna(rsi):
                if 46.38 <= rsi <= 60.11:
                    # 最佳区间：宽容评分，目标55
                    s_rsi = int(100 - abs(rsi - 52.92) * 2.12)
                elif rsi > 60.11:
                    # 超买区：距离55越远惩罚越重（RSI=70得70分，RSI=80得40分）
                    s_rsi = int(max(0, 100 - (rsi - 52.92) * 4.23))
                else:
                    # 超卖区（<45）：温和惩罚
                    s_rsi = int(max(0, 100 - (52.92 - rsi) * 2.82))
                s_rsi = max(0, min(100, s_rsi))
            else:
                s_rsi = 50

            # ---- 量比分（量比=3.33得满分，低于1.0扣分）----
            vr = latest.get("VolRatio", 1.0)
            if pd.notna(vr):
                s_vol = min(100, int(vr * 30))
            else:
                s_vol = 30

            tech_score = (
                s_m20  * w_m20  +
                s_m60  * w_m60  +
                s_macd * w_macd +
                s_trend* w_trend +
                s_rsi  * w_rsi  +
                s_vol  * w_vol
            )

            # 综合基本分(60%) + 技术动能分(40%)
            final_score = base_score * 0.6 + tech_score * 0.4
            final_score = max(0, min(100, final_score))

        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.warning(f"[QuantEngine] Scoring error: {e}")
            final_score = base_score

        if final_score < self.pass_threshold:
            return False, final_score, features, f"FAIL_SCORE_LOW({final_score:.1f})"

        # ---- 注入量化锚点（供 pipeline 提取并传给 LLM context）----
        try:
            atr14: Optional[float] = None
            if "ATR14" in df.columns:
                _atr_col = _col("ATR14")
                atr14 = float(_atr_col[-1]) if pd.notna(_atr_col[-1]) else None
            if atr14 is None:
                # 兜底：真实波幅的 Wilder ATR。此前只取 (high-low) 均值，缺 prev_close
                # 两项，跳空/涨跌停日会系统性低估真实波幅。
                # 走 shared_atr：evaluate_signal 刚按同一 high/low/close 算过（内容寻址命中），
                # 省掉一次 ATR 现算与 Series 构造；取最后一个非 NaN 值，与 .dropna().iloc[-1] 等价。
                if {"high", "low", "close"}.issubset(df.columns):
                    _atr_arr = shared_atr(_col("high"), _col("low"), _col("close"), 14)
                    _atr_valid = _atr_arr[~np.isnan(_atr_arr)]
                    if _atr_valid.size:
                        atr14 = float(_atr_valid[-1])
            ma20_val = float(latest["MA20"]) if pd.notna(latest.get("MA20")) else None
            ma5_val  = float(latest["MA5"])  if pd.notna(latest.get("MA5"))  else None
            bias_pct_anchor = (
                round((c - ma5_val) / ma5_val * 100, 2)
                if ma5_val and ma5_val > 0 else None
            )
            anchor_parts = []
            if atr14 is not None:
                anchor_parts.append(f"atr14={atr14:.4f}")
            if ma20_val is not None:
                anchor_parts.append(f"ma20={ma20_val:.4f}")
            if bias_pct_anchor is not None:
                anchor_parts.append(f"ma5_bias={bias_pct_anchor:.2f}%")
            
            # --- 注入 K线2.0 信号 ---
            try:
                # kline_action / kline_rr are defined at the start of evaluate_stock
                anchor_parts.append(f"kline_action={kline_action}")
                if pred_result.get("stop_loss"):
                    anchor_parts.append(f"kline_stop={pred_result['stop_loss']:.2f}")
                if pred_result.get("target_price"):
                    anchor_parts.append(f"kline_target={pred_result['target_price']:.2f}")
                anchor_parts.append(f"kline_rr={kline_rr:.2f}")
            except Exception as e_kline:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                logger.debug(f"[QuantEngine] KLine info inject err: {e_kline}")

            if anchor_parts:
                features.append("quant_anchor:" + ",".join(anchor_parts))
        except Exception as _e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.debug("[QuantEngine] anchor extraction error: %s", _e)

        return True, round(final_score, 1), features, "PASS"
