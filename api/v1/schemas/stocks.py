# -*- coding: utf-8 -*-
"""
===================================
股票数据相关模型
===================================

职责：
1. 定义股票实时行情模型
2. 定义历史 K 线数据模型
"""

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field


class StockQuote(BaseModel):
    """股票实时行情"""

    stock_code: str = Field(..., description="股票代码")
    stock_name: Optional[str] = Field(None, description="股票名称")
    current_price: float = Field(..., description="当前价格")
    change: Optional[float] = Field(None, description="涨跌额")
    change_percent: Optional[float] = Field(None, description="涨跌幅 (%)")
    open: Optional[float] = Field(None, description="开盘价")
    high: Optional[float] = Field(None, description="最高价")
    low: Optional[float] = Field(None, description="最低价")
    prev_close: Optional[float] = Field(None, description="昨收价")
    volume: Optional[float] = Field(None, description="成交量（股）")
    amount: Optional[float] = Field(None, description="成交额（元）")
    update_time: Optional[str] = Field(None, description="更新时间")
    pool_data_ts: Optional[str] = Field(None, description="公共池数据时间戳（全用户共享池）")
    pool_status: Optional[str] = Field(None, description="公共池分析状态：idle / refreshing")
    predicted_close: Optional[float] = Field(None, description="与本次行情对齐的次日预测收盘价（全用户共享）")

    model_config = ConfigDict(json_schema_extra={
        "example": {
            "stock_code": "600519",
            "stock_name": "贵州茅台",
            "current_price": 1800.00,
            "change": 15.00,
            "change_percent": 0.84,
            "open": 1785.00,
            "high": 1810.00,
            "low": 1780.00,
            "prev_close": 1785.00,
            "volume": 10000000,
            "amount": 18000000000,
            "update_time": "2024-01-01T15:00:00"
        }
    })


class KLineData(BaseModel):
    """K 线数据点"""

    date: str = Field(..., description="日期")
    open: float = Field(..., description="开盘价")
    high: float = Field(..., description="最高价")
    low: float = Field(..., description="最低价")
    close: float = Field(..., description="收盘价")
    volume: Optional[float] = Field(None, description="成交量")
    amount: Optional[float] = Field(None, description="成交额")
    change_percent: Optional[float] = Field(None, description="涨跌幅 (%)")

    model_config = ConfigDict(json_schema_extra={
        "example": {
            "date": "2024-01-01",
            "open": 1785.00,
            "high": 1810.00,
            "low": 1780.00,
            "close": 1800.00,
            "volume": 10000000,
            "amount": 18000000000,
            "change_percent": 0.84
        }
    })


class ExtractItem(BaseModel):
    """单条提取结果（代码、名称、置信度）"""

    code: Optional[str] = Field(None, description="股票代码，None 表示解析失败")
    name: Optional[str] = Field(None, description="股票名称（如有）")
    confidence: str = Field("medium", description="置信度：high/medium/low")


class ExtractFromImageResponse(BaseModel):
    """图片股票代码提取响应"""

    codes: List[str] = Field(..., description="提取的股票代码（已去重，向后兼容）")
    items: List[ExtractItem] = Field(default_factory=list, description="提取结果明细（代码+名称+置信度）")
    raw_text: Optional[str] = Field(None, description="原始 LLM 响应（调试用）")


class StockHistoryResponse(BaseModel):
    """股票历史行情响应"""

    stock_code: str = Field(..., description="股票代码")
    stock_name: Optional[str] = Field(None, description="股票名称")
    period: str = Field(..., description="K 线周期")
    data: List[KLineData] = Field(default_factory=list, description="K 线数据列表")

    model_config = ConfigDict(json_schema_extra={
        "example": {
            "stock_code": "600519",
            "stock_name": "贵州茅台",
            "period": "daily",
            "data": []
        }
    })


class EngineSignalItem(BaseModel):
    """单只股票的 K 线引擎评分信号（做T/盯盘卡片引擎列）"""

    stock_code: str = Field(..., description="股票代码")
    available: bool = Field(False, description="是否成功计算引擎信号")
    score: Optional[float] = Field(None, description="引擎综合评分 0-100（50 中性）")
    confidence: Optional[float] = Field(None, description="信号置信度 0-100")
    bias: Optional[str] = Field(None, description="方向研判：看多/中性/看空")
    action: Optional[str] = Field(None, description="动作：strong_buy/buy/hold/watch/reduce/sell/strong_sell")
    action_label: Optional[str] = Field(None, description="动作中文标签")
    reason: Optional[str] = Field(None, description="一句话判定理由")
    price: Optional[float] = Field(None, description="引擎计算时的收盘/最新价，用于选出最近支撑压力位")
    stop_loss: Optional[float] = Field(None, description="建议止损价")
    target_price: Optional[float] = Field(None, description="建议目标价")
    rr_ratio: Optional[float] = Field(None, description="盈亏比")
    support_levels: List[float] = Field(default_factory=list, description="支撑位")
    resistance_levels: List[float] = Field(default_factory=list, description="压力位")
    weekly_trend: Optional[str] = Field(None, description="周线趋势：up/down/flat/None")
    medium_score: Optional[float] = Field(None, description="中期（5 日口径）引擎评分：同一引擎叠加 5d 校准步进重算，无落地时与 score 一致")
    medium_bias: Optional[str] = Field(None, description="中期方向研判：看多/中性/看空")
    medium_adjustments: Dict[str, int] = Field(default_factory=dict, description="中期生效的权重校准步进（5d 口径，candle_bias/weekly/macd2d）")
    error: Optional[str] = Field(None, description="失败原因（available=False 时）")
    pending: bool = Field(False, description="是否因批量预算到点尚未算完（前端可稍后刷新补齐）")
    updated_at: Optional[str] = Field(None, description="信号计算时间")

    model_config = ConfigDict(json_schema_extra={
        "example": {
            "stock_code": "600519",
            "available": True,
            "score": 72.0,
            "confidence": 66.4,
            "bias": "看多",
            "action": "strong_buy",
            "action_label": "强买",
            "reason": "K线形态与指标共振，强力看多(RR=2.1)",
            "price": 1798.0,
            "stop_loss": 1750.0,
            "target_price": 1880.0,
            "rr_ratio": 2.1,
            "support_levels": [1760.0, 1785.0],
            "resistance_levels": [1810.0, 1830.0],
            "weekly_trend": "up",
            "error": None,
            "updated_at": "2026-08-06T09:00:00",
        }
    })


class EngineSignalsResponse(BaseModel):
    """批量引擎评分信号响应"""

    items: List[EngineSignalItem] = Field(default_factory=list, description="各股票引擎信号列表")
    cached: bool = Field(False, description="本次响应是否命中缓存")
    generated_at: str = Field(..., description="响应生成时间")

    model_config = ConfigDict(json_schema_extra={
        "example": {
            "items": [],
            "cached": False,
            "generated_at": "2026-08-06T09:00:00",
        }
    })


# ──────────────────────────────────────────────────────────
# 未来3天上涨趋势预测与涨幅模型
# ──────────────────────────────────────────────────────────

class TrendForecastItem(BaseModel):
    """单只股票未来 3 天上涨趋势与涨幅预测"""

    stock_code: str = Field(..., description="股票代码")
    available: bool = Field(False, description="是否成功完成预测")
    current_price: Optional[float] = Field(None, description="当前基准价格")
    predicted_change_pct_3d: float = Field(0.0, description="未来 3 天基准期望涨幅 (%)")
    optimistic_change_pct_3d: Optional[float] = Field(None, description="未来 3 天乐观预测涨幅 (%)")
    pessimistic_change_pct_3d: Optional[float] = Field(None, description="未来 3 天悲观预测涨幅 (%)")
    up_probability: float = Field(50.0, description="未来 3 天上涨概率 (0-100%)")
    forecast_trend: str = Field("震荡", description="预测走势：强烈看多/看多/震荡/看空/强烈看空")
    reasons: List[str] = Field(default_factory=list, description="关键预测依据列表")
    target_price_3d: Optional[float] = Field(None, description="未来 3 天目标预测价")
    score: Optional[float] = Field(None, description="引擎评分")
    action: Optional[str] = Field(None, description="操作建议")
    bias: Optional[str] = Field(None, description="多空研判")
    confidence: Optional[float] = Field(None, description="周期证据校准后的置信度 0-100")
    confidence_components: Optional[Dict[str, Any]] = Field(None, description="置信度证据分解")
    horizon_profile: Optional[Dict[str, Any]] = Field(None, description="3 日预测使用的参数档位")
    horizon_forecasts: Optional[Dict[str, Any]] = Field(None, description="同一路径的 1/3 日预测摘要")
    interval_width_pct: Optional[float] = Field(None, description="预测区间宽度占现价百分比")
    bull_bear_ratio: Optional[float] = Field(None, description="实体强度与量能加权多空比")
    bull_score: Optional[float] = Field(None, description="加权多头强度")
    bear_score: Optional[float] = Field(None, description="加权空头强度")
    data_freshness: Optional[Dict[str, Any]] = Field(None, description="数据截止日与新鲜度")
    as_of_date: Optional[str] = Field(None, description="预测采用的历史数据截止交易日")
    generated_at: Optional[str] = Field(None, description="预测生成时间")
    model_source: Optional[str] = Field(None, description="预测来源：engine-v3 等")
    error: Optional[str] = Field(None, description="失败原因")
    pending: bool = Field(False, description="是否因批量预算到点尚未算完（前端可稍后刷新补齐）")
    updated_at: Optional[str] = Field(None, description="预测计算时间")


class TrendForecastsResponse(BaseModel):
    """批量未来 3 天上涨趋势与涨幅预测响应"""

    items: List[TrendForecastItem] = Field(default_factory=list, description="预测项列表")
    generated_at: str = Field(..., description="响应生成时间")


# ──────────────────────────────────────────────────────────
# 分红红利机会与权益模型
# ──────────────────────────────────────────────────────────

class DividendOpportunityItem(BaseModel):
    """单只股票红利机会与权益详情"""

    stock_code: str = Field(..., description="股票代码")
    stock_name: Optional[str] = Field(None, description="股票名称")
    has_dividend_opportunity: bool = Field(False, description="当前入场是否有可获取红利")
    is_near_term_3d: bool = Field(False, description="是否在未来 3 天内可实现红利派现")
    dividend_type: str = Field("暂无近期分红", description="红利类型：现金分红/高股息回报/实施派现/送转股")
    dividend_amount_text: str = Field("", description="红利金额说明（如 10派5.20元 / 每股派0.52元）")
    dividend_yield_pct: float = Field(0.0, description="TTM 股息率 (%)")
    ttm_cash_per_share: float = Field(0.0, description="近12个月每股分红 (元)")
    harvest_condition: str = Field("", description="精确获取条件（如 股权登记日前买入可享）")
    record_date: Optional[str] = Field(None, description="股权登记日")
    ex_dividend_date: Optional[str] = Field(None, description="除权除息日")
    plan_text: Optional[str] = Field(None, description="分红方案原始说明")
    pending: bool = Field(False, description="是否因批量预算到点尚未算完（前端可稍后刷新补齐）")
    updated_at: Optional[str] = Field(None, description="数据更新时间")


class DividendOpportunitiesResponse(BaseModel):
    """批量红利机会响应"""

    items: List[DividendOpportunityItem] = Field(default_factory=list, description="红利机会列表")
    generated_at: str = Field(..., description="响应生成时间")


# ──────────────────────────────────────────────────────────
# 个股评估预测系统 (Engine Evaluation) 模型
# ──────────────────────────────────────────────────────────

class EngineEvaluationStartRequest(BaseModel):
    """开始个股评估请求"""

    codes: Optional[List[str]] = Field(default=None, description="指定待评估股票代码列表（为空时自动取全部自选与分析池股票）")
    force: bool = Field(True, description="是否强制重新评估")


class EngineEvaluationStatusResponse(BaseModel):
    """个股评估任务状态与进度响应"""

    is_running: bool = Field(False, description="当前是否正在评估")
    progress: Dict[str, Any] = Field(default_factory=dict, description="评估进度：done/total/current_stock")
    started_at: Optional[str] = Field(None, description="任务开始时间")
    finished_at: Optional[str] = Field(None, description="任务结束时间")
    summary: Optional[Dict[str, Any]] = Field(None, description="评估结果汇总统计")
