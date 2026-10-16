# -*- coding: utf-8 -*-
"""
================================================================================
全链路权重评分涨跌趋势日志 API Pydantic Schema
================================================================================
"""

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class WeightScoreItemSchema(BaseModel):
    dimension_key: str = Field(..., description="维度标识")
    dimension_name: str = Field(..., description="维度中文名")
    icon: str = Field(..., description="图标 Emoji")
    score: float = Field(..., description="当前得分")
    prev_score: float = Field(..., description="前值得分")
    delta_score: float = Field(..., description="变化差值")
    trend: str = Field(..., description="趋势方向 up/down/flat")
    weight_pct: float = Field(..., description="权重占比(%)")
    reason: str = Field(..., description="量化依据")


class ActiveAlertSchema(BaseModel):
    stock_code: str = Field(..., description="股票代码")
    stock_name: str = Field(..., description="股票名称")
    current_price: float = Field(..., description="当前价")
    cost_price: Optional[float] = Field(None, description="成本价")
    profit_pct: Optional[float] = Field(None, description="盈亏比例(%)")
    alert_title: str = Field(..., description="预警标题")
    alert_message: str = Field(..., description="预警依据正文")
    action_advice: str = Field(..., description="操作建议")
    timestamp: str = Field(..., description="触发时间")


class WeightTrendLogEntrySchema(BaseModel):
    log_id: str = Field(..., description="日志唯一ID")
    stock_code: str = Field(..., description="股票代码")
    stock_name: str = Field(..., description="股票名称")
    timestamp: str = Field(..., description="完整时间戳")
    time_label: str = Field(..., description="展示时间标签")
    current_price: float = Field(..., description="当前价格")
    cost_price: Optional[float] = Field(None, description="成本价")
    profit_pct: Optional[float] = Field(None, description="盈亏百分比")
    is_holding: bool = Field(..., description="是否为持仓股票")
    alert_type: Optional[str] = Field(None, description="预警类型")
    alert_title: Optional[str] = Field(None, description="预警标题")
    alert_message: Optional[str] = Field(None, description="预警信息")
    composite_score: float = Field(..., description="综合决策评分")
    composite_delta: float = Field(..., description="综合评分变化量")
    dimension_scores: List[WeightScoreItemSchema] = Field(..., description="各环节维度评分列表")
    action_advice: str = Field(..., description="操作策略建议")


class WeightTrendLogsResponse(BaseModel):
    evaluated_at: str = Field(..., description="评估时间")
    time_range: str = Field(..., description="时间范围")
    total_count: int = Field(..., description="日志总条数")
    active_alert: Optional[ActiveAlertSchema] = Field(None, description="置顶高优先级即时预警")
    logs: List[WeightTrendLogEntrySchema] = Field(..., description="时序日志列表")
    trend_series: List[Dict[str, Any]] = Field(..., description="趋势图表时序聚合数据")
    dimensions_meta: Dict[str, Any] = Field(..., description="维度元数据")
