# -*- coding: utf-8 -*-
"""
======================================================
纯本地量化智能研报与逻辑解释生成器 (Local Narrative Generator)
======================================================

职责：
1. 完全脱离外部 LLM API，基于本地确定性量化特征、形态识别与三情景外推生成专业研报。
2. 聚合 StockTrendAnalyzer、KLinePredictor、QuantScoringAggregator、筹码与基本面数据。
3. 产出结构化决策仪表盘与高度可读、逻辑自洽的投资研报文本。
4. 保证在 API AI 欠费、断网或关停时系统 100% 独立闭环运行。
"""

import logging
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

# 是否在研报正文中输出 Kronos 次日「上涨概率」。
# 2026-10-07 置 False：1 日回测（100 只 / 792 条）显示 next_day_prob_up 与实际上涨几乎零相关
# （r ≈ -0.02，且高概率档实际上涨率反而更低），故不再对外展示该数值。
# 采用开关而非删除以保留回滚能力；置 True 即可恢复原输出。
INCLUDE_NEXT_DAY_PROB_IN_NARRATIVE = False

# 是否在本地研报正文中输出可执行交易建议（【分批买入】/【逢高减仓】/【持股待涨】等 op_advice）。
# 2026-10-07 置 False：1 日回测显示次日方向 / 动作无预测力，故正文不再输出交易建议。
# 注意：结构化字段 operation_advice 仍按原规则返回（供既有 schema 与前端消费），本次仅中性化正文文案。
# 采用开关而非删除以保留回滚能力；置 True 即可恢复「建议操作为【X】」「可执行【X】策略」等原文案。
INCLUDE_OPERATION_ADVICE_IN_NARRATIVE = False

# 是否在本地研报正文中输出趋势判定（看多 / 看空 / 区间震荡）。
# 2026-10-07 置 False：与「次日方向无预测力」口径对齐，正文不再给出方向性判定。
# 注意：结构化字段 trend_prediction 仍按原规则返回（report_schema 与 analyzer 依赖），本次仅中性化正文文案；
# analyzer.py 的 LLM 输出契约（trend_prediction 枚举）属另一工作流，未在本开关范围内。
# 采用开关而非删除以保留回滚能力；置 True 即可恢复原「判定【X】」文案。
INCLUDE_TREND_PREDICTION_IN_NARRATIVE = False


class LocalNarrativeGenerator:
    """本地确定性量化研报生成器。"""

    def __init__(self, default_language: str = "zh"):
        self.default_language = default_language

    def generate_narrative(
        self,
        code: str,
        name: str,
        trend_result: Optional[Any] = None,
        kline_prediction: Optional[Dict[str, Any]] = None,
        kronos_prediction: Optional[Dict[str, Any]] = None,
        quant_score: Optional[Any] = None,
        chip_data: Optional[Any] = None,
        fundamental_context: Optional[Dict[str, Any]] = None,
        realtime_quote: Optional[Dict[str, Any]] = None,
        market_phase_context: Optional[Dict[str, Any]] = None,
        factor_metrics: Optional[Dict[str, Any]] = None,
        language: str = "zh",
    ) -> Dict[str, Any]:
        """
        生成完整的本地研报与决策仪表盘。
        """
        lang = language or self.default_language
        is_en = (lang == "en")
        factor_data = factor_metrics or {}

        # 1. 提取基础行情
        cur_price = None
        change_pct = None
        if realtime_quote:
            cur_price = realtime_quote.get("price") or realtime_quote.get("current_price")
            change_pct = realtime_quote.get("change_pct") or realtime_quote.get("change_percent")
        if cur_price is None and trend_result and hasattr(trend_result, "current_price"):
            cur_price = trend_result.current_price
        if change_pct is None and trend_result and hasattr(trend_result, "change_pct"):
            change_pct = trend_result.change_pct

        price_str = f"{float(cur_price):.2f}" if cur_price is not None else "--"
        pct_str = f"{float(change_pct):+.2f}%" if change_pct is not None else "--"

        prediction = kline_prediction or kronos_prediction or {}

        # 2. 提取打分与信号
        score = 50
        confidence = "中"
        action = "hold"
        decision_type = "hold"

        quant_score_value: Optional[int] = None
        if isinstance(quant_score, dict):
            quant_score_value = quant_score.get("score")
        elif quant_score is not None:
            quant_score_value = getattr(quant_score, "quant_score", None)

        # 优先使用 KLinePredictor/Kronos 评分与动作；缺失时使用量化聚合分。
        if prediction:
            prediction_score = prediction.get("score")
            if prediction_score is None:
                prediction_score = quant_score_value
            score = int(prediction_score if prediction_score is not None else score)
            action = str(prediction.get("action") or action).lower()
            conf_val = float(prediction.get("confidence") or 0.5)
            if conf_val >= 0.7:
                confidence = "高" if not is_en else "High"
            elif conf_val >= 0.4:
                confidence = "中" if not is_en else "Medium"
            else:
                confidence = "低" if not is_en else "Low"
        elif quant_score_value is not None:
            score = int(quant_score_value)
            action = str(
                quant_score.get("decision")
                if isinstance(quant_score, dict)
                else getattr(quant_score, "decision_type", "hold")
            ).lower()
        elif trend_result and hasattr(trend_result, "signal_score"):
            score = int(trend_result.signal_score)
            if score >= 75:
                action = "buy"
            elif score <= 35:
                action = "sell"

        # 归一化 decision_type
        if action in ("strong_buy", "buy", "add"):
            decision_type = "buy"
            trend_prediction = "强烈看多" if score >= 80 else "看多"
            op_advice = "强烈推荐买入" if score >= 80 else "分批买入"
        elif action in ("strong_sell", "sell", "reduce"):
            decision_type = "sell"
            trend_prediction = "强烈看空" if score <= 20 else "看空"
            op_advice = "清仓规避" if score <= 20 else "逢高减仓"
        elif action == "watch":
            decision_type = "hold"
            trend_prediction = "震荡观望"
            op_advice = "多看少动"
        else:
            decision_type = "hold"
            trend_prediction = "区间震荡"
            op_advice = "持股待涨"

        if is_en:
            trend_map = {"强烈看多": "Strongly Bullish", "看多": "Bullish", "震荡观望": "Consolidating", "区间震荡": "Range-bound", "看空": "Bearish", "强烈看空": "Strongly Bearish"}
            advice_map = {"强烈推荐买入": "Strong Buy", "分批买入": "Buy in Tranches", "多看少动": "Watch & Wait", "持股待涨": "Hold", "逢高减仓": "Reduce", "清仓规避": "Sell Out"}
            trend_prediction = trend_map.get(trend_prediction, trend_prediction)
            op_advice = advice_map.get(op_advice, op_advice)

        # 3. 提取支撑阻力与三情景路径
        supports: List[float] = []
        resistances: List[float] = []
        projected_paths: Dict[str, Any] = {}
        if prediction:
            supports = prediction.get("support_levels") or []
            resistances = prediction.get("resistance_levels") or []
            projected_paths = prediction.get("projected_paths") or {}
        if trend_result:
            trend_supports = getattr(trend_result, "support_levels", None) or []
            trend_resistances = getattr(trend_result, "resistance_levels", None) or []
            if not supports:
                supports = trend_supports
            if not resistances:
                resistances = trend_resistances
            if not supports and getattr(trend_result, "ma20", 0):
                supports = [float(trend_result.ma20)]

        def _valid_levels(values: Any) -> List[float]:
            result: List[float] = []
            for value in values or []:
                try:
                    number = float(value)
                except (TypeError, ValueError):
                    continue
                if number > 0:
                    result.append(number)
            return result

        supports = _valid_levels(supports)
        resistances = _valid_levels(resistances)
        if cur_price is not None:
            supports = sorted((level for level in supports if level <= float(cur_price) * 1.01), reverse=True)
            resistances = sorted(level for level in resistances if level >= float(cur_price) * 0.99)

        support_text = " / ".join(f"{s:.2f}" for s in supports[:2]) if supports else ("MA20附近" if not is_en else "Near MA20")
        resist_text = " / ".join(f"{r:.2f}" for r in resistances[:2]) if resistances else ("近期前高" if not is_en else "Recent High")

        # 4. 提取技术指标特征
        ma_status_str = "均线交织震荡"
        vol_status_str = "量能平稳"
        macd_status_str = "指标中性"
        bias_str = "均线偏离适中"

        if trend_result:
            if hasattr(trend_result, "trend_status") and trend_result.trend_status:
                ma_status_str = getattr(trend_result.trend_status, "value", str(trend_result.trend_status))
            if hasattr(trend_result, "volume_status") and trend_result.volume_status:
                vol_status_str = getattr(trend_result.volume_status, "value", str(trend_result.volume_status))
            if hasattr(trend_result, "macd_status") and trend_result.macd_status:
                macd_status_str = getattr(trend_result.macd_status, "value", str(trend_result.macd_status))
            if hasattr(trend_result, "bias_ma5") and trend_result.bias_ma5 is not None:
                bias_str = f"MA5乖离率 {trend_result.bias_ma5:+.2f}%"

        kronos_summary = (kronos_prediction or {}).get("summary") or {}

        def _num(value: Any) -> Optional[float]:
            try:
                number = float(value)
            except (TypeError, ValueError):
                return None
            return number

        momentum_5 = _num(getattr(trend_result, "momentum_5", None)) if trend_result else None
        momentum_20 = _num(getattr(trend_result, "momentum_20", None)) if trend_result else None
        price_position_20 = _num(getattr(trend_result, "price_position_20", None)) if trend_result else None
        rsi_value = _num(
            getattr(trend_result, "rsi_12", None) or getattr(trend_result, "rsi_6", None)
        ) if trend_result else None
        volume_ratio_5d = _num(getattr(trend_result, "volume_ratio_5d", None)) if trend_result else None
        next_day_open = _num(kronos_summary.get("next_day_open"))
        next_day_high = _num(kronos_summary.get("next_day_high"))
        next_day_low = _num(kronos_summary.get("next_day_low"))
        next_day_close = _num(kronos_summary.get("next_day_close"))
        next_day_change = _num(kronos_summary.get("next_day_change_pct"))
        next_day_prob = _num(kronos_summary.get("next_day_prob_up"))
        next_day_conf = _num(kronos_summary.get("next_day_confidence"))

        # 5. 组装走势形态与技术分析
        if not is_en:
            # 趋势判定已于 2026-10-07 从正文下线（见 INCLUDE_TREND_PREDICTION_IN_NARRATIVE）
            trend_stage_text = (
                f"短期均线系统与通道结构显示市场目前处于{trend_prediction}阶段。"
                if INCLUDE_TREND_PREDICTION_IN_NARRATIVE
                else "短期均线系统与通道结构已完成量化扫描，方向性判定已下线。"
            )
            trend_phrase = (
                f"，判定【{trend_prediction}】" if INCLUDE_TREND_PREDICTION_IN_NARRATIVE else ""
            )
            trend_analysis = (
                f"当前价格 {price_str}（{pct_str}）。形态格局呈现【{ma_status_str}】，"
                f"下方关键支撑位于 {support_text}，上方阻力位锚定在 {resist_text}。"
                f"{trend_stage_text}"
            )

            # 短期与中期展望（三情景外推）
            if projected_paths:
                base_target = projected_paths.get("base", {}).get("target", price_str)
                bull_target = projected_paths.get("bull", {}).get("target", resist_text)
                bear_target = projected_paths.get("bear", {}).get("target", support_text)
                short_term_outlook = (
                    f"【基准情景】：在支撑位 {support_text} 获得承接，中枢预计指向 {base_target}；\n"
                    f"【乐观情景】：若放量突破 {resist_text}，有望冲击上轨目标位 {bull_target}；\n"
                    f"【防御情景】：若跌破下轨支撑 {support_text}，止损防御点下移至 {bear_target}。"
                )
            else:
                short_term_outlook = f"预计未来1-3日维持在 [{support_text}, {resist_text}] 区间内运行，观察回踩支撑力度与突破量能。"

            medium_term_outlook = "中期（1-2周）需重点关注量能持续性与多周期共振状态，若维持在多头通道内可沿趋势持股。"

            # 融入多维因子特征
            pattern_list = factor_data.get("patterns") or []
            pattern_desc = "，".join(pattern_list) if pattern_list else "K线形态结构完整"
            squeeze_desc = factor_data.get("squeeze_state_cn", "")
            obv_desc = factor_data.get("obv_trend_cn", "")
            mfi_desc = factor_data.get("mfi_status_cn", "")

            technical_analysis = (
                f"技术指标综合研判：{macd_status_str}，{vol_status_str}，{bias_str}。"
                + (f" 资金面状态：{obv_desc}，{mfi_desc}。" if obv_desc else "")
                + (f" 波动率特征：{squeeze_desc}。" if squeeze_desc else "")
            )
            ma_analysis = f"均线系统处于【{ma_status_str}】阶段，短期MA5与MA10提供动态攻防参考。"
            volume_analysis = (
                f"量能呈现【{vol_status_str}】"
                + (f"，{obv_desc}" if obv_desc else "")
                + "，反映场内资金换手节奏与博弈意愿。"
            )
            pattern_analysis = (
                f"形态研判：{pattern_desc}。"
                f"下方关键支撑位 {support_text} 具备较强技术防守意义。"
            )
            turnover_analysis = "换手率维持正常活跃水平，筹码未出现极端过热或恐慌出逃特征。"

            # 可执行交易建议已于 2026-10-07 从正文下线（见 INCLUDE_OPERATION_ADVICE_IN_NARRATIVE）
            op_advice_inline = (
                f"，建议操作为【{op_advice}】" if INCLUDE_OPERATION_ADVICE_IN_NARRATIVE else ""
            )
            op_advice_short = (
                f"，建议【{op_advice}】" if INCLUDE_OPERATION_ADVICE_IN_NARRATIVE else ""
            )
            op_advice_sentence = (
                f"在依托关键防守位 {support_text} 的前提下，可执行【{op_advice}】策略。"
                if INCLUDE_OPERATION_ADVICE_IN_NARRATIVE
                else ""
            )

            # 核心看点与买入/卖出理由
            key_points = (
                f"1. 本地量化综合评分 {score}/100{op_advice_inline}（置信度：{confidence}）；\n"
                f"2. 下方关键支撑区间：{support_text}，上方阻力区间：{resist_text}；\n"
                f"3. 核心形态与特征：{pattern_desc}；\n"
                f"4. 均线与指标共振状态：{ma_status_str}，{macd_status_str}，量能状态：{vol_status_str}。"
            )
            buy_reason = (
                f"依据本地量化引擎规则：综合得分 {score}，风险收益比处于合意区间。"
                + (f"形态确认（{pattern_desc}）。" if pattern_list else "")
                + op_advice_sentence
            )
            risk_warning = (
                f"1. 若有效跌破止损防守位 {support_text}，需严格执行纪律减仓；\n"
                f"2. 注意市场整体情绪与大盘环境波动对个股的传导压制；\n"
                f"3. 严格控制单票仓位上限，避免极端追高。"
            )
            dynamic_facts: List[str] = []
            if momentum_5 is not None:
                dynamic_facts.append(f"5日动量 {momentum_5:+.2f}%")
            if momentum_20 is not None:
                dynamic_facts.append(f"20日动量 {momentum_20:+.2f}%")
            if price_position_20 is not None:
                dynamic_facts.append(f"20日价格位置 {price_position_20 * 100:.0f}%")
            if rsi_value is not None:
                dynamic_facts.append(f"RSI {rsi_value:.1f}")
            if volume_ratio_5d is not None:
                dynamic_facts.append(f"量比 {volume_ratio_5d:.2f}")
            kronos_fact = ""
            if None not in (next_day_open, next_day_high, next_day_low, next_day_close):
                change_text = f"{next_day_change:+.2f}%" if next_day_change is not None else "--"
                kronos_fact = (
                    f" Kronos次日预测：开{next_day_open:.2f}/高{next_day_high:.2f}/"
                    f"低{next_day_low:.2f}/收{next_day_close:.2f}（{change_text}"
                    + (f"，上涨概率{next_day_prob:.0f}%" if (INCLUDE_NEXT_DAY_PROB_IN_NARRATIVE and next_day_prob is not None) else "")
                    + (f"，置信度{next_day_conf:.0f}%" if next_day_conf is not None else "")
                    + "）。"
                )
            analysis_summary = (
                f"【本地量化引擎评级】{name}({code}) 现价 {price_str}（{pct_str}），"
                f"综合得分 {score} 分{trend_phrase}{op_advice_short}。"
                f"核心支撑 {support_text}，上方压力 {resist_text}。"
                + (f" 技术特征：{'；'.join(dynamic_facts)}。" if dynamic_facts else "")
                + kronos_fact
                + (f" 形态：{pattern_desc}。" if pattern_list else "")
                + " 本报告由本地核心引擎完全离线计算生成。"
            )
        else:
            # 英文版本
            pattern_list = factor_data.get("patterns") or []
            pattern_desc = ", ".join(pattern_list) if pattern_list else "Price action adheres to key support"
            trend_analysis = (
                f"Current price is {price_str} ({pct_str}). Moving averages display '{ma_status_str}'. "
                f"Key support is anchored at {support_text}, with resistance at {resist_text}."
            )
            short_term_outlook = f"Expected to oscillate within [{support_text}, {resist_text}] over 1-3 sessions."
            medium_term_outlook = "Watch for volume persistence and multi-timeframe trend alignment over 1-2 weeks."
            technical_analysis = f"Technical indicators: {macd_status_str}, {vol_status_str}, {bias_str}."
            ma_analysis = f"Moving averages are in '{ma_status_str}' structure."
            volume_analysis = f"Volume demonstrates '{vol_status_str}' characteristics."
            pattern_analysis = f"Pattern analysis: {pattern_desc}."
            turnover_analysis = "Turnover remains within an active and healthy trading bracket."
            # 可执行交易建议已于 2026-10-07 从正文下线（见 INCLUDE_OPERATION_ADVICE_IN_NARRATIVE）
            en_advice_inline = (
                f", Advice: {op_advice}" if INCLUDE_OPERATION_ADVICE_IN_NARRATIVE else ""
            )
            key_points = (
                f"1. Local Quantitative Score: {score}/100{en_advice_inline} (Confidence: {confidence});\n"
                f"2. Support level: {support_text}, Resistance level: {resist_text};\n"
                f"3. Patterns: {pattern_desc};\n"
                f"4. Technical status: {ma_status_str}, {macd_status_str}."
            )
            buy_reason = f"Based on local quantitative rules: score is {score}. Operable with strict risk control at {support_text}."
            risk_warning = f"Strictly enforce stop-loss if price drops below {support_text}. Control position size."
            # 趋势判定已于 2026-10-07 从正文下线（见 INCLUDE_TREND_PREDICTION_IN_NARRATIVE）
            en_trend_phrase = (
                f". Trend: {trend_prediction}" if INCLUDE_TREND_PREDICTION_IN_NARRATIVE else ""
            )
            analysis_summary = (
                f"[Local Engine Rating] {name} ({code}) scored {score}/100"
                + en_trend_phrase
                + en_advice_inline
                + f". Support: {support_text}, Resistance: {resist_text}."
            )

        # 6. 构建标准化决策仪表盘字典
        dashboard = {
            "version": "4.0_local_engine",
            "score": score,
            "action": action,
            "decision_type": decision_type,
            "confidence": confidence,
            "support_levels": supports,
            "resistance_levels": resistances,
            "projected_paths": projected_paths,
            "factors": factor_data,
            "key_metrics": {
                "price": cur_price,
                "change_pct": change_pct,
                "trend_status": ma_status_str,
                "volume_status": vol_status_str,
                "macd_status": macd_status_str,
                "bias_str": bias_str,
            },
            "risk_level": "中等" if 40 <= score <= 70 else ("低风险" if score > 70 else "高风险"),
        }

        return {
            "sentiment_score": score,
            "trend_prediction": trend_prediction,
            "operation_advice": op_advice,
            "decision_type": decision_type,
            "confidence_level": confidence,
            "action": action,
            "dashboard": dashboard,
            "trend_analysis": trend_analysis,
            "short_term_outlook": short_term_outlook,
            "medium_term_outlook": medium_term_outlook,
            "technical_analysis": technical_analysis,
            "ma_analysis": ma_analysis,
            "volume_analysis": volume_analysis,
            "pattern_analysis": pattern_analysis,
            "turnover_analysis": turnover_analysis,
            "key_points": key_points,
            "buy_reason": buy_reason,
            "risk_warning": risk_warning,
            "analysis_summary": analysis_summary,
            "model_used": "local_engine/v4.1_quant",
            "success": True,
        }
