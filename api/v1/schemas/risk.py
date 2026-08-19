# -*- coding: utf-8 -*-
"""
持仓风险简报 Schema（GET /api/v1/risk/history）
"""

from typing import List, Optional

from pydantic import BaseModel, Field


class RiskCaseStats(BaseModel):
    """历史类似案例对比统计"""
    sample_count: int = Field(..., description="类似案例样本数")
    forward_avg_pct: Optional[float] = Field(None, description="案例后 5 日累计涨跌幅均值 %")
    forward_win_rate: Optional[int] = Field(None, description="案例后 5 日累计涨跌幅为正的比例 0-100")
    used_fallback_threshold: bool = Field(False, description="样本不足时是否使用了放宽阈值 -5%")


class RiskHistoryResult(RiskCaseStats):
    """历史案例 + 极端统计"""
    max_single_day_drop: Optional[float] = Field(None, description="历史最大单日跌幅 %")
    max_drawdown: Optional[float] = Field(None, description="历史最大回撤 %")


class MarketTrendResult(BaseModel):
    """近 5/20 日趋势评级"""
    pct5d: Optional[float] = Field(None, description="近 5 日涨跌幅 %")
    pct20d: Optional[float] = Field(None, description="近 20 日涨跌幅 %")
    trend_level: int = Field(..., description="趋势评级 1（强势上行）~ 5（深度下行）")
    trend_label: str = Field(..., description="趋势文案")


class StockSectorInfo(BaseModel):
    """个股行业归属（精确行业匹配用）"""
    industries: List[str] = Field(default_factory=list, description="所属行业板（可能多个层级）")
    primary_industry: Optional[str] = Field(None, description="主行业（优先一级行业）")
    regions: List[str] = Field(default_factory=list, description="所属地域板块")
    concepts: List[str] = Field(default_factory=list, description="所属概念/风格板块")
    source: Optional[str] = Field(None, description="数据来源")


class RiskHistoryResponse(BaseModel):
    """风险简报聚合响应"""
    stock_code: str = Field(..., description="股票代码")
    stock_name: Optional[str] = Field(None, description="股票名称")
    history: RiskHistoryResult = Field(..., description="历史案例对比")
    market: MarketTrendResult = Field(..., description="市场趋势评级")
    sector: Optional[StockSectorInfo] = Field(None, description="个股行业归属（可能为空）")
