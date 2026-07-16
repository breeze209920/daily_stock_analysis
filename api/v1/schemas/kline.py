# -*- coding: utf-8 -*-
"""
多周期 K 线与技术指标 Schema 定义

对应 GET /api/v1/analysis/kline/{stock_code} 接口的数据结构。
"""

from typing import List, Optional, Dict
from pydantic import BaseModel, Field


class KLineBar(BaseModel):
    """单根 K 线数据"""
    date: str = Field(..., description="日期，格式 YYYY-MM-DD 或 YYYY-MM-DD HH:MM")
    open: Optional[float] = Field(None, description="开盘价")
    high: Optional[float] = Field(None, description="最高价")
    low: Optional[float] = Field(None, description="最低价")
    close: Optional[float] = Field(None, description="收盘价")
    volume: Optional[float] = Field(None, description="成交量（手）")
    amount: Optional[float] = Field(None, description="成交额（元）")
    pct_chg: Optional[float] = Field(None, description="涨跌幅 %")
    # 技术指标
    ma5: Optional[float] = Field(None, description="5日均线")
    ma10: Optional[float] = Field(None, description="10日均线")
    ma20: Optional[float] = Field(None, description="20日均线")
    macd: Optional[float] = Field(None, description="MACD DIF 线")
    macd_signal: Optional[float] = Field(None, description="MACD DEA 信号线")
    macd_hist: Optional[float] = Field(None, description="MACD 柱（MACD Bar）")
    rsi: Optional[float] = Field(None, description="RSI(14)")
    volume_ratio: Optional[float] = Field(None, description="量比")
    # 分析结果标注（可选，有历史分析记录时填充）
    sentiment_score: Optional[int] = Field(None, description="AI 情绪分值（0-100）")
    action: Optional[str] = Field(None, description="操作建议（buy/hold/sell 等）")
    report_id: Optional[int] = Field(None, description="对应历史分析记录 ID，可用于跳转")


class TechnicalScore(BaseModel):
    """周期维度的技术面综合评分"""
    trend_score: Optional[float] = Field(None, description="趋势得分（0-100）")
    momentum_score: Optional[float] = Field(None, description="动量得分（0-100）")
    volume_score: Optional[float] = Field(None, description="量能得分（0-100）")
    composite_score: Optional[float] = Field(None, description="综合得分（0-100）")
    bias_pct: Optional[float] = Field(None, description="最新收盘价相对 MA20 的乖离率 %")
    ma_alignment: Optional[str] = Field(None, description="均线排列状态：bullish/bearish/mixed")
    macd_status: Optional[str] = Field(None, description="MACD 状态：golden_cross/death_cross/bullish_diverge/bearish_diverge/neutral")
    rsi_status: Optional[str] = Field(None, description="RSI 状态：overbought/oversold/bullish/bearish/neutral")


class KLinePeriodData(BaseModel):
    """单个周期的 K 线数据集"""
    period: str = Field(..., description="周期标识：day/week/month/60min/30min/15min/5min")
    period_label: str = Field(..., description="周期展示名：日线/周线/月线/60分钟...")
    bars: List[KLineBar] = Field(default_factory=list, description="K 线数据列表（按日期升序）")
    technical_score: Optional[TechnicalScore] = Field(None, description="该周期的技术指标综合评分")
    data_source: Optional[str] = Field(None, description="数据来源")
    fetched_at: Optional[str] = Field(None, description="数据获取时间")
    is_partial: bool = Field(False, description="数据是否不完整（如盘中未收盘）")
    error: Optional[str] = Field(None, description="获取失败时的错误信息")


class MultiPeriodKLineResponse(BaseModel):
    """多周期 K 线聚合响应"""
    stock_code: str = Field(..., description="股票代码")
    stock_name: Optional[str] = Field(None, description="股票名称")
    market: Optional[str] = Field(None, description="市场标识：cn/hk/us/jp/kr/tw")
    periods: List[KLinePeriodData] = Field(default_factory=list, description="各周期数据")
    latest_price: Optional[float] = Field(None, description="最新价格")
    latest_change_pct: Optional[float] = Field(None, description="最新涨跌幅 %")
    # 最近一次历史 AI 分析（若存在）
    latest_sentiment_score: Optional[int] = Field(None, description="最近一次 AI 情绪分值")
    latest_action: Optional[str] = Field(None, description="最近一次操作建议")
    latest_report_id: Optional[int] = Field(None, description="最近一次历史记录 ID")
    generated_at: str = Field(..., description="响应生成时间")


class RealtimeQuote(BaseModel):
    """实时行情快照"""
    stock_code: str = Field(..., description="股票代码")
    stock_name: Optional[str] = Field(None, description="股票名称")
    price: Optional[float] = Field(None, description="最新价格")
    open: Optional[float] = Field(None, description="今日开盘价")
    high: Optional[float] = Field(None, description="今日最高价")
    low: Optional[float] = Field(None, description="今日最低价")
    prev_close: Optional[float] = Field(None, description="昨日收盘价")
    change: Optional[float] = Field(None, description="涨跌额")
    change_pct: Optional[float] = Field(None, description="涨跌幅 %")
    volume: Optional[float] = Field(None, description="成交量（手）")
    amount: Optional[float] = Field(None, description="成交额（元）")
    turnover_rate: Optional[float] = Field(None, description="换手率 %")
    volume_ratio: Optional[float] = Field(None, description="量比")
    market_phase: Optional[str] = Field(None, description="当前市场阶段：premarket/intraday/postmarket/non_trading")
    is_trading: bool = Field(False, description="当前是否在交易时间内")
    updated_at: str = Field(..., description="行情更新时间")
    data_source: Optional[str] = Field(None, description="数据来源")


class RealtimeQuoteResponse(BaseModel):
    """实时行情响应（支持批量）"""
    items: List[RealtimeQuote] = Field(default_factory=list)
    total: int = Field(0)
    fetched_at: str = Field(..., description="批量获取完成时间")
