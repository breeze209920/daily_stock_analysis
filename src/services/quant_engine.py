import logging
import math
import pandas as pd
from typing import List, Dict, Any, Optional, Tuple
from src.core.kline_predictor import KLinePredictor

logger = logging.getLogger(__name__)

class QuantEngineService:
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
        """为单只股票的日K线 df 计算技术指标，并进行异常数据清洗"""
        df = df.copy()
        if len(df) == 0:
            return df

        # 确保按日期升序
        if "date" in df.columns:
            df["date"] = pd.to_datetime(df["date"])
            df = df.sort_values("date").reset_index(drop=True)

        # ---- 数据异常值与除权断层清洗 (Outlier Removal) ----
        close_series = pd.to_numeric(df["close"], errors="coerce")
        pct_chg = close_series.pct_change()
        volume_series = pd.to_numeric(df.get("volume", pd.Series(dtype=float)), errors="coerce")

        # 检查是否发生极端未复权断层 (单日跌幅超过25%)，且发生在最近 20 个交易日内
        # 修复 #8：豁免疑似除权日，避免误杀优质分红股
        if (pct_chg.tail(20) < -0.25).any():
            if not self._is_likely_exdividend_day(pct_chg.tail(20), volume_series.tail(20)):
                logger.debug("Data anomaly detected (unadjusted split/dividend in last 20 days).")
                return pd.DataFrame()  # 抛弃这只股票
            else:
                logger.debug("Suspected ex-dividend day detected, skipping gap filter.")

        # 缺失值填充 (不超过3天，否则认为长期停牌)
        df = df.ffill(limit=3)
        if df["close"].tail(20).isnull().any():
            logger.debug("Data anomaly detected (prolonged suspension in last 20 days).")
            return pd.DataFrame()

        close = close_series
        high = pd.to_numeric(df["high"], errors="coerce")
        low = pd.to_numeric(df["low"], errors="coerce")
        volume = pd.to_numeric(df["volume"], errors="coerce")

        # 1. 均线 (MA)
        for ma_period in [5, 10, 20, 60]:
            df[f"MA{ma_period}"] = close.rolling(window=ma_period).mean()

        # 2. MACD (12, 26, 9)
        exp1 = close.ewm(span=12, adjust=False).mean()
        exp2 = close.ewm(span=26, adjust=False).mean()
        df["MACD_line"] = exp1 - exp2
        df["MACD_signal"] = df["MACD_line"].ewm(span=9, adjust=False).mean()
        df["MACD_hist"] = (df["MACD_line"] - df["MACD_signal"]) * 2

        # 3. KDJ (9, 3, 3)
        low_min = low.rolling(window=9).min()
        high_max = high.rolling(window=9).max()
        df["RSV"] = 100 * (close - low_min) / (high_max - low_min + 1e-8)
        df["K"] = df["RSV"].ewm(com=2, adjust=False).mean()
        df["D"] = df["K"].ewm(com=2, adjust=False).mean()
        df["J"] = 3 * df["K"] - 2 * df["D"]

        # 4. RSI (14)
        delta = close.diff()
        gain = delta.clip(lower=0)
        loss = -delta.clip(upper=0)
        avg_gain = gain.rolling(window=14).mean()
        avg_loss = loss.rolling(window=14).mean()
        rs = avg_gain / (avg_loss + 1e-8)
        df["RSI14"] = 100 - (100 / (1 + rs))

        # 5. 动量 (Momentum 20 & 60)
        df["Momentum20"] = close.pct_change(periods=20) * 100
        df["Momentum60"] = close.pct_change(periods=60) * 100

        # 6. 量比估算 (5日均量)
        vol_ma5 = volume.rolling(window=5).mean().shift(1)
        df["VolRatio"] = volume / (vol_ma5 + 1e-8)

        # 7. N日新高
        df["High20"] = high.rolling(window=20).max()

        return df

    @staticmethod
    def _is_likely_exdividend_day(
        pct_chg_tail: "pd.Series",
        volume_tail: "pd.Series",
    ) -> bool:
        """判断局极跳空是否来自除权除息事件而非比较普通的价格崩溧。

        除权日特征：成交量往往大幅萎缩（投资者按除权价买入意愿低）。
        若断层当日的成交量 < 前 5 日均量的 50%，认为符合除权除息特征。
        """
        try:
            # 找到跳空日索引
            gap_idx = pct_chg_tail[pct_chg_tail < -0.25].index
            if len(gap_idx) == 0 or len(volume_tail) < 6:
                return False
            # 取第一个跳空日的相对位置
            rel_pos = pct_chg_tail.index.get_loc(gap_idx[0])
            if rel_pos < 1:
                return False
            gap_vol = float(volume_tail.iloc[rel_pos])
            # 取跳空日前 5 个交易日的均量作为基准
            prev_start = max(0, rel_pos - 5)
            prev_vols = volume_tail.iloc[prev_start:rel_pos]
            if prev_vols.empty or prev_vols.mean() <= 0:
                return False
            vol_ratio = gap_vol / prev_vols.mean()
            # 如果跳空日成交量 < 前 5 日均量的 50%，认为符合除权除息特征
            return vol_ratio < 0.5
        except Exception:  # noqa: BLE001
            return False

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

        latest = df.iloc[-1]
        prev = df.iloc[-2]

        features = []
        c = latest["close"]
        h = latest["high"]
        l = latest["low"]
        
        # === 高精度 K线引擎评估 ===
        try:
            predictor = KLinePredictor(rr_threshold=1.5)
            pred_result = predictor.evaluate_signal(df)
            kline_action = pred_result.get("action", "hold")
            kline_rr = pred_result.get("rr_ratio", 0)
        except Exception:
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
            features.append(f"⚠️ K线引擎提示减仓/观望")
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
                dist = (l - ma_val) / ma_val
                # 价格靠近 MA 且不能放巨量
                if 0 <= dist <= 0.02 and latest.get("VolRatio", 1.0) < 1.2:
                    pattern_matched += 1
                    features.append(f"缩量精准回踩 MA{target_ma}")
                    base_score += 10

        # 量价底背离
        if self.trend_cfg.get("volumePriceDivergence"):
            pattern_requires += 1
            min_close_20 = df["close"].tail(20).min()
            if c <= min_close_20 * 1.03: # 放宽到底部 3% 区间
                min_macd_20 = df["MACD_hist"].tail(20).min()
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
                last_vol_avg = df["volume"].tail(last_days).mean()
                prev_vol_avg = df["volume"].iloc[-(last_days+prev_days):-last_days].mean()

                if prev_vol_avg > 0 and (last_vol_avg / prev_vol_avg) <= (1 - shrink_pct / 100):
                    pattern_matched += 1
                    features.append("极致缩量")
                    base_score += 10

                    if shrink_cfg.get("withLongLowerShadow"):
                        body = abs(c - latest["open"])
                        lower_shadow = min(c, latest["open"]) - l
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
                macd_std = float(df["MACD_hist"].tail(20).std() or 0)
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
                if latest["MA5"] > latest["MA20"]: s_trend = 80
                if pd.notna(latest.get("MA60")) and latest["MA20"] > latest["MA60"]: s_trend = 100

            # ---- RSI分（非对称评分：目标55，超买>70重度惩罚，适配A股动量特征）----
            rsi = latest.get("RSI14", 50)
            if pd.notna(rsi):
                if 45 <= rsi <= 65:
                    # 最佳区间：宽容评分，目标55
                    s_rsi = int(100 - abs(rsi - 55) * 1.5)
                elif rsi > 65:
                    # 超买区：距离55越远惩罚越重（RSI=70得70分，RSI=80得40分）
                    s_rsi = int(max(0, 100 - (rsi - 55) * 3.0))
                else:
                    # 超卖区（<45）：温和惩罚
                    s_rsi = int(max(0, 100 - (55 - rsi) * 2.0))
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

        except Exception as e:
            logger.warning(f"[QuantEngine] Scoring error: {e}")
            final_score = base_score

        if final_score < self.pass_threshold:
            return False, final_score, features, f"FAIL_SCORE_LOW({final_score:.1f})"

        # ---- 注入量化锚点（供 pipeline 提取并传给 LLM context）----
        try:
            atr14: Optional[float] = None
            if "ATR14" in df.columns:
                atr14 = float(df["ATR14"].iloc[-1]) if pd.notna(df["ATR14"].iloc[-1]) else None
            if atr14 is None:
                # 简单估算 ATR14：最近14日 (high-low) 均值
                if "high" in df.columns and "low" in df.columns:
                    atr14 = float((df["high"] - df["low"]).tail(14).mean())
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
            except Exception as e_kline:
                logger.debug(f"[QuantEngine] KLine info inject err: {e_kline}")

            if anchor_parts:
                features.append("quant_anchor:" + ",".join(anchor_parts))
        except Exception as _e:
            logger.debug("[QuantEngine] anchor extraction error: %s", _e)

        return True, round(final_score, 1), features, "PASS"
