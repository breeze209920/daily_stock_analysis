from __future__ import annotations

from datetime import date

from src.analyzer import AnalysisResult
from src.services.call_auction_service import CallAuctionService
from src.services.comprehensive_analysis_service import (
    apply_comprehensive_analysis_guardrail,
    build_comprehensive_analysis,
    format_comprehensive_analysis_prompt_section,
)


def _pre_market_payload() -> dict:
    return {
        "record_date": "2026-09-18",
        "risk_posture": "risk_on",
        "posture_label": "偏多",
        "global_score": 0.85,
        "open_forecast": {
            "expected_open_pct": 0.42,
            "bias": "positive_open",
            "risk_level": "警惕高开分化",
        },
        "transmission_channels": [
            {
                "channel_id": "tech_growth",
                "name": "科技成长通道",
                "score": 0.9,
                "direction": "up",
                "ashare_targets": ["半导体芯片", "AI算力", "消费电子"],
            },
            {
                "channel_id": "bluechip_foreign",
                "name": "核心蓝筹与外资通道",
                "score": 0.4,
                "direction": "up",
                "ashare_targets": ["白酒食品", "银行金融"],
            },
        ],
        "sector_groups": [
            {
                "key": "industry",
                "top": [
                    {
                        "name": "半导体",
                        "standard_name": "电子",
                        "expected_score": 1.1,
                        "bullish_composite_index": 74.0,
                        "bearish_composite_index": 31.0,
                        "resonance_score": 12.0,
                    }
                ],
                "bottom": [],
            }
        ],
    }


def _market_review_payload() -> dict:
    return {
        "record_date": "2026-09-18",
        "report": {
            "market_assessment": {
                "sentiment": {
                    "market_stats": {
                        "up_count": 3200,
                        "down_count": 1700,
                        "limit_up_count": 86,
                        "limit_down_count": 3,
                    }
                }
            },
            "index_review": {
                "indices": [
                    {"code": "000001", "signal_score": 68},
                    {"code": "399001", "signal_score": 65},
                    {"code": "399006", "signal_score": 72},
                ]
            },
        },
    }


def _fundamental_context() -> dict:
    return {
        "belong_boards": [{"name": "半导体", "type": "行业"}],
        "institution": {
            "status": "ok",
            "data": {
                "institution_holding_change": 1.2,
                "top10_holder_change": 0.8,
            },
        },
        "capital_flow": {
            "status": "ok",
            "data": {
                "stock_flow": {
                    "main_net_inflow": 120000000,
                    "inflow_5d": 80000000,
                    "inflow_10d": -20000000,
                },
                "sector_rankings": {
                    "top": [{"name": "半导体", "net_inflow": 900000000}],
                    "bottom": [],
                },
            },
        },
        "dragon_tiger": {
            "status": "ok",
            "data": {"is_on_list": True, "net_buy": 50000000},
        },
    }


def test_build_comprehensive_analysis_aligns_all_dimensions() -> None:
    result = build_comprehensive_analysis(
        stock_code="688981",
        stock_name="中芯国际",
        market="cn",
        realtime_quote={
            "price": 102.5,
            "change_pct": 2.1,
            "source": "tencent",
        },
        trend_result={"signal_score": 72},
        quant_score_result={
            "score": 76,
            "win_rate": "64%",
            "decision": "buy",
        },
        fundamental_context=_fundamental_context(),
        market_phase_context={"phase": "premarket", "session_date": "2026-09-18"},
        pre_market_analysis=_pre_market_payload(),
        pre_market_history=[_pre_market_payload()],
        market_review_analysis=_market_review_payload(),
        call_auction_evaluation={
            "pattern_type": "bullish",
            "pattern_name": "量能稳增形态",
            "auction_score": 18,
            "data_source": "realtime_quote",
            "is_fallback": False,
            "is_live_auction": True,
        },
        youzi_item={
            "score": 73,
            "direction": "偏多",
            "consensus": True,
            "divergence": False,
            "holdings": [],
        },
        news_context="公司获得政策支持并公告中标重大项目，国产替代进度突破。",
        target_date=date(2026, 9, 18),
    )

    assert result["overall"]["score"] is not None
    assert result["overall"]["direction"] == "bullish"
    assert result["overall"]["available_dimensions"] == 6
    assert result["dimensions"]["industry"]["raw"]["matched"]["standard_name"] == "电子"
    assert result["dimensions"]["global_transmission"]["raw"]["matched_channels"]
    assert result["dimensions"]["institutional_capital"]["direction"] == "bullish"
    assert result["recommendation"]["action"] in {"buy", "add"}
    assert "pre_market.transmission_channels" in result["data_alignment"]["sources"]
    assert "youzi_public_dataset" in result["dimensions"]["institutional_capital"]["sources"]

    prompt = format_comprehensive_analysis_prompt_section(result, report_language="zh")
    assert "多维综合研判" in prompt
    assert "科技成长通道" not in prompt or "外围传导" in prompt
    assert "系统操作基准" in prompt


def test_comprehensive_guardrail_softens_buy_when_hard_veto_exists() -> None:
    result = AnalysisResult(
        code="600519",
        name="贵州茅台",
        sentiment_score=78,
        trend_prediction="强烈看多",
        operation_advice="立即买入",
        decision_type="buy",
        confidence_level="高",
    )

    adjustments = apply_comprehensive_analysis_guardrail(
        result,
        comprehensive_analysis={
            "recommendation": {
                "action": "avoid",
                "hard_vetoes": ["集合竞价存在抛压或诱多风险"],
            }
        },
        report_language="zh",
    )

    assert "comprehensive_hard_risk_buy_softened" in adjustments
    assert result.decision_type == "hold"
    assert "等待风险解除" in result.operation_advice
    assert result.sentiment_score <= 45


def test_high_confidence_requires_complete_dimension_coverage() -> None:
    result = build_comprehensive_analysis(
        stock_code="603663",
        stock_name="三祥新材",
        market="cn",
        realtime_quote={"price": 49.82, "change_pct": 10.0, "source": "tencent"},
        trend_result={"signal_score": 63, "trend_status": "强势多头"},
        quant_score_result={"score": 55, "win_rate": "50%", "decision": "hold"},
        fundamental_context={"belong_boards": [{"name": "半导体", "type": "行业"}]},
        market_phase_context={"phase": "intraday", "session_date": "2026-09-21"},
        pre_market_analysis=_pre_market_payload(),
        pre_market_history=[_pre_market_payload()],
        market_review_analysis=_market_review_payload(),
        call_auction_evaluation={
            "pattern_type": "neutral",
            "pattern_name": "常规均衡竞价",
            "auction_score": 0,
            "data_source": "realtime_quote",
            "is_fallback": False,
            "is_live_auction": True,
        },
        youzi_item=None,
        news_context="公司公告正常，无新增重大事项。",
        target_date=date(2026, 9, 21),
    )

    assert result["overall"]["available_dimensions"] == 5
    assert result["overall"]["coverage"] < 0.85
    assert result["overall"]["confidence"] == "medium"


def test_call_auction_evaluate_stock_uses_real_quote() -> None:
    class _Fetcher:
        def get_realtime_quote(self, *_args, **_kwargs):
            return {
                "price": 12.5,
                "open_price": 12.2,
                "pre_close": 12.0,
                "volume": 2_000_000,
                "volume_ratio": 1.8,
                "turnover_rate": 0.9,
                "source": "mock-live",
            }

    result = CallAuctionService().evaluate_stock(
        "600519",
        fetcher_manager=_Fetcher(),
    )

    assert result["data_source"] == "mock-live"
    assert result["is_fallback"] is False
    assert result["matched_volume"] > 0
