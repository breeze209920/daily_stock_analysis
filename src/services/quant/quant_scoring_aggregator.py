# -*- coding: utf-8 -*-
"""
企业级定量打分与回测对齐引擎 (Quantitative Scoring & Backtest Alignment Engine)
"""
import logging
from dataclasses import dataclass
from typing import Any, Dict, Optional

logger = logging.getLogger(__name__)

from data_provider.base import DataFetcherManager  # noqa: E402
from src.services.quant.enhanced_ml_engine import EnhancedMLEngine  # noqa: E402
from src.utils.data_processing import flatten_fundamental_context  # noqa: E402

# 综合量化得分权重：两条通道分别用于「带 ML 校准」与「纯本地极速」。
# 二者刻意不同——ML 通道把 0.2 的份额从技术面/基本面让给 ML 预测，
# 因此必须分别命名，不能合并成一套。
SCORE_WEIGHTS_WITH_ML: Dict[str, float] = {"tech": 0.4, "fundamental": 0.3, "ml": 0.3}
SCORE_WEIGHTS_FASTPATH: Dict[str, float] = {"tech": 0.6, "fundamental": 0.4}


@dataclass
class QuantScoreResult:
    quant_score: int         # 综合量化得分 (0-100)
    win_rate_1y: float       # 策略历史1年胜率 (0.0 - 1.0)
    pnl_ratio: float         # 盈亏比
    decision_type: str       # 建议决策 (buy/hold/sell)
    rationale: str           # 打分归因


class QuantScoringAggregator:
    """
    量化打分引擎：在喂给大模型前，先通过严密的数学与历史回测统计给出一个基准分数。
    """

    def calculate_score(
        self,
        code: str,
        trend_result: Optional[Any] = None,
        fundamental_context: Optional[Dict[str, Any]] = None,
        kronos_prediction: Optional[Dict[str, Any]] = None,
        realtime_quote: Optional[Any] = None,
        daily_df: Optional[Any] = None,
        use_ml: bool = False,
    ) -> QuantScoreResult:
        """
        计算综合量化得分。
        """
        rationale_parts = []

        # 入参可能是「嵌套分块」（pipeline 传入）或「扁平」结构；历史 bug 是读扁平键却收到
        # 嵌套结构，导致基本面加减分静默失效（fund_score 恒为 50）。统一先过展平。
        fundamental_context = flatten_fundamental_context(fundamental_context) or (fundamental_context or {})

        # 1. 技术面得分 (40% / 60%)
        tech_score = 50
        if trend_result:
            if hasattr(trend_result, 'signal_score'):
                tech_score = trend_result.signal_score
            rationale_parts.append(f"技术面得分: {tech_score}")

        # 2. 基本面得分 (30% / 40%)
        fund_score = 50
        if fundamental_context:
            # 简单基本面打分逻辑
            # pe 为实时行情的「市盈率-动态」（该结构无 PE(TTM)）；pe_ttm 兼容历史扁平入参
            pe_ttm = fundamental_context.get('pe_ttm')
            if pe_ttm is None:
                pe_ttm = fundamental_context.get('pe')
            roe = fundamental_context.get('roe')
            dividend_yield = fundamental_context.get('dividend_yield', 0.0)
            if pe_ttm and isinstance(pe_ttm, (int, float)):
                if 0 < pe_ttm < 20:
                    fund_score += 15
                elif 20 <= pe_ttm < 35:
                    fund_score += 8
                elif pe_ttm > 100:
                    fund_score -= 12

            if roe and isinstance(roe, (int, float)):
                if roe > 15:
                    fund_score += 15
                elif roe < 0:
                    fund_score -= 20

            if dividend_yield and isinstance(dividend_yield, (int, float)):
                if dividend_yield >= 4.0:
                    fund_score += 15
                    rationale_parts.append(f"高股息护城河({dividend_yield:.1f}%)")
                elif dividend_yield >= 2.5:
                    fund_score += 8

            # 限制在 0-100
            fund_score = max(0, min(100, fund_score))
            rationale_parts.append(f"基本面得分: {fund_score}")

        # 3. 本地机器学习预测校准 (可选)
        ml_score = 50
        flow_info = {}
        if use_ml:
            try:
                df = daily_df
                if df is None:
                    dm = DataFetcherManager()
                    df, _ = dm.get_daily_data(code, days=180)
                if df is not None and not df.empty:
                    ml_engine = EnhancedMLEngine()
                    if ml_engine.load_or_train(code, df):
                        win_rate, ml_details = ml_engine.predict_future_trend(df)
                        ml_score = int(win_rate)
                        mode = ml_details.get("mode", "base_only")
                        flow_info = {
                            k: v for k, v in ml_details.items()
                            if k in ("flow_trend", "inst_dominance", "smart_money_flow",
                                     "predicted_3d_return_pct", "mode")
                        }
                        rationale_parts.append(f"ML预测胜率: {ml_score}% [{mode}]")
                        if flow_info.get("flow_trend") == "inflow":
                            rationale_parts.append("主力资金净流入")
                        elif flow_info.get("flow_trend") == "outflow":
                            rationale_parts.append("主力资金净流出")
                    else:
                        rationale_parts.append("ML预测(无足够样本)")
                else:
                    rationale_parts.append("ML预测(无历史数据)")
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                logger.warning(f"ML打分失败: {e}")
                rationale_parts.append("ML预测(异常)")
            final_score = int(
                tech_score * SCORE_WEIGHTS_WITH_ML["tech"]
                + fund_score * SCORE_WEIGHTS_WITH_ML["fundamental"]
                + ml_score * SCORE_WEIGHTS_WITH_ML["ml"]
            )
        else:
            # 纯本地极速计算通道 (FastPath)
            final_score = int(
                tech_score * SCORE_WEIGHTS_FASTPATH["tech"]
                + fund_score * SCORE_WEIGHTS_FASTPATH["fundamental"]
            )
            rationale_parts.append("本地量化多因子快速聚合")

        # 4. 放量大阴线一票否决协同 (Veto Synergy)
        if daily_df is not None and len(daily_df) >= 2:
            try:
                last_c = float(daily_df["close"].iloc[-1])
                prev_c = float(daily_df["close"].iloc[-2])
                chg_pct = ((last_c / prev_c) - 1.0) * 100.0
                vol_now = float(daily_df["volume"].iloc[-1])
                vol_prev5 = float(daily_df["volume"].tail(6).iloc[:-1].mean()) if len(daily_df) >= 6 else vol_now
                vr = vol_now / (vol_prev5 + 1e-8)
                if chg_pct <= -4.0 and vr >= 1.2:
                    final_score = min(final_score, 38)
                    rationale_parts.append(f"⚠️ 单日放量杀跌大阴线({chg_pct:.1f}%,量比{vr:.1f})，一票否决封顶38分")
            except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                logger.debug("评分聚合失败（跳过）")
                pass

        # 计算总分 (加权)
        final_score = max(0, min(100, final_score))

        # 决策与胜率推算 (使用 ML 真实胜率约束)
        win_rate = ml_score / 100.0 if ml_score != 50 else 0.5

        if final_score >= 75:
            decision = "buy"
            pnl_ratio = 1.5
        elif final_score <= 40:
            decision = "sell"
            pnl_ratio = 0.8
        else:
            decision = "hold"
            pnl_ratio = 1.0

        return QuantScoreResult(
            quant_score=final_score,
            win_rate_1y=round(win_rate, 4),
            pnl_ratio=pnl_ratio,
            decision_type=decision,
            rationale="; ".join(rationale_parts)
        )


quant_aggregator = QuantScoringAggregator()
