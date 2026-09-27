# -*- coding: utf-8 -*-
"""
================================================================================
集合竞价量化分析与早盘入场决策 API Pydantic Schema
================================================================================
"""

from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field


class CallAuctionEvaluationItem(BaseModel):
    stock_code: str = Field(..., description="股票代码")
    pattern_code: str = Field(..., description="竞价形态代码")
    pattern_name: str = Field(..., description="形态名称")
    pattern_label: str = Field(..., description="形态直观标签（如 🔥 涨停抢筹竞价）")
    pattern_type: str = Field(..., description="形态性质：bullish/bearish/neutral")
    auction_score: float = Field(..., description="早盘入场加减分（-30.0 ~ +25.0）")
    entry_weight: float = Field(..., description="综合入场置信度（0.0 ~ 1.0）")
    entry_recommendation: str = Field(..., description="推荐入场姿态")
    recommendation_label: str = Field(..., description="推荐操作中文标签")
    is_risk_alert: bool = Field(False, description="是否触发早盘风控严禁入场预警")
    matched_volume: int = Field(..., description="下排已匹配总成交量（股）")
    unmatched_buy_volume: int = Field(..., description="上排未匹配买单量（股，红柱）")
    unmatched_sell_volume: int = Field(..., description="上排未匹配卖单量（股，绿柱）")
    phase2_ratio: float = Field(..., description="9:20~9:25后五分钟真实挂单量占比")
    buy_pressure_ratio: float = Field(..., description="买盘力量占比")
    auction_turnover_rate: float = Field(..., description="竞价换手率(%)")
    reason: str = Field(..., description="量化研判理由与盘口依据")
    evaluated_at: str = Field(..., description="评估时间")
    data_source: str = Field("unavailable", description="实际使用的行情或竞价数据源")
    is_fallback: bool = Field(True, description="是否使用了无真实行情的兜底数据")
    is_live_auction: bool = Field(False, description="评估时是否处于09:15-09:25集合竞价窗口")
    data_warnings: List[str] = Field(default_factory=list, description="数据质量与口径告警")


class BatchCallAuctionRequest(BaseModel):
    stock_codes: List[str] = Field(..., description="股票代码列表")


class BatchCallAuctionResponse(BaseModel):
    results: Dict[str, CallAuctionEvaluationItem] = Field(..., description="股票代码 -> 竞价评估结果")
