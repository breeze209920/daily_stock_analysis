# -*- coding: utf-8 -*-
"""实时行情快照 schema（业务契约，唯一定义）。

架构复查 2026-12-19（重构第三步）：
    ``RealtimeQuote`` / ``RealtimeQuoteResponse`` 原定义在 ``api/v1/schemas/kline.py``，
    但 ``src/services/kline_service.py`` 构造并返回该对象——业务层反向依赖接口层 schema，
    守护测试（原仅覆盖 api.v1.endpoints）未能拦截。本模块作为**唯一定义**下沉到
    ``src/schemas``；api 层 re-export 同名符号，对象身份不变，FastAPI response_model
    契约零变化。
"""
from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, Field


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
    trade_date: Optional[str] = Field(None, description="当前市场所处交易日 YYYY-MM-DD（上海时区）")

    is_trading: bool = Field(False, description="当前是否在交易时间内")
    updated_at: str = Field(..., description="行情更新时间")
    data_source: Optional[str] = Field(None, description="数据来源")


class RealtimeQuoteResponse(BaseModel):
    """实时行情响应（支持批量）"""

    items: List[RealtimeQuote] = Field(default_factory=list)
    total: int = Field(0)
    fetched_at: str = Field(..., description="批量获取完成时间")
