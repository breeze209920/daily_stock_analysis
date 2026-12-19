# -*- coding: utf-8 -*-
"""
多周期 K 线与技术指标 Schema 定义

对应 GET /api/v1/analysis/kline/{stock_code} 接口的数据结构。
"""

from typing import List, Optional

from pydantic import BaseModel, Field


class ChipPricePoint(BaseModel):
    """单个价格档位的筹码占比"""
    price: float = Field(..., description="价格（桶中心）")
    ratio: float = Field(..., description="该价位筹码占比(0-1)，全档位归一化和≈1")


class ChipDistributionInfo(BaseModel):
    """筹码分布摘要（用于 K 线图叠加显示）"""
    avg_cost: Optional[float] = Field(None, description="平均持仓成本")
    profit_ratio: Optional[float] = Field(None, description="获利比例(0-1)")
    cost_90_low: Optional[float] = Field(None, description="90%筹码成本下限")
    cost_90_high: Optional[float] = Field(None, description="90%筹码成本上限")
    cost_70_low: Optional[float] = Field(None, description="70%筹码成本下限")
    cost_70_high: Optional[float] = Field(None, description="70%筹码成本上限")
    concentration_90: Optional[float] = Field(None, description="90%筹码集中度")
    source: Optional[str] = Field(None, description="数据来源：akshare/estimated_from_kline")
    date: Optional[str] = Field(None, description="数据日期")
    main_force_trend: Optional[str] = Field(None, description="主力持仓动向：accumulating/distributing/neutral")
    main_force_desc: Optional[str] = Field(None, description="主力持仓动向描述")
    main_force_score: Optional[float] = Field(None, description="主力动向评分：-1（派发）~ +1（吸筹）")
    distribution: Optional[List[ChipPricePoint]] = Field(None, description="筹码分布直方图（价格→占比），用于 K 线图右侧叠加")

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
    kdj_k: Optional[float] = Field(None, description="KDJ K 值")
    kdj_d: Optional[float] = Field(None, description="KDJ D 值")
    kdj_j: Optional[float] = Field(None, description="KDJ J 值")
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
    macd_status: Optional[str] = Field(None, description="MACD 状态：golden_cross/death_cross/neutral（金叉/死叉以 DIF 与 DEA 相对位置判定）")
    rsi_status: Optional[str] = Field(None, description="RSI 状态：overbought/oversold/bullish/bearish/neutral")
    kdj_status: Optional[str] = Field(None, description="KDJ 状态：golden_cross/death_cross/overbought/oversold/neutral")


class KLinePeriodData(BaseModel):
    """单个周期的 K 线数据集"""
    period: str = Field(..., description="周期标识：day/week/month/60min/30min/15min/5min")
    period_label: str = Field(..., description="周期展示名：日线/周线/月线/60分钟...")
    bars: List[KLineBar] = Field(default_factory=list, description="K 线数据列表（按日期升序）")
    technical_score: Optional[TechnicalScore] = Field(None, description="该周期的技术指标综合评分")
    data_source: Optional[str] = Field(None, description="数据来源")
    fetched_at: Optional[str] = Field(None, description="数据获取时间")
    is_partial: bool = Field(False, description="数据是否不完整（如盘中未收盘）")
    adjustment_note: Optional[str] = Field(
        None,
        description=(
            "该周期序列的复权口径提示。当数据源的前复权与标准口径（新浪/证券宝/Yahoo "
            "三家互相吻合的口径）存在系统性偏差时给出，用于避免把不同口径的序列放在一起对比。"
        ),
    )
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
    recommended_entry_price: Optional[float] = Field(None, description="当日建议入场点")
    best_target_price: Optional[float] = Field(None, description="最佳入手价")
    chip: Optional[ChipDistributionInfo] = Field(None, description="筹码分布数据（用于 K 线图叠加）")
    generated_at: str = Field(..., description="响应生成时间")


# 架构复查 2026-12-19：实时行情 schema 下沉到 src/schemas 唯一定义，
# 此处 re-export 保持对象身份与 FastAPI response_model 契约不变。
from src.schemas.realtime_quote import RealtimeQuote, RealtimeQuoteResponse  # noqa: F401,E402
