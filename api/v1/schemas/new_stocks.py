# -*- coding: utf-8 -*-
"""
===================================
新股识别与提醒 API 响应/请求模型
===================================

职责：
1. 定义 /api/v1/new-stocks 前缀下 6 个端点的响应与请求结构（对外 camelCase）
"""

from typing import List, Optional

from pydantic import BaseModel, Field


class NewStockSourceItem(BaseModel):
    """单一证据源状态。"""

    key: str = Field(..., description="证据源标识")
    label: str = Field(..., description="证据源中文标签")
    value: Optional[str] = Field(None, description="证据源取值（无则为 null）")
    ok: bool = Field(..., description="该源是否可用")


class NewStockEvidence(BaseModel):
    """日线仓库原始证据。"""

    firstBar: Optional[str] = Field(None, description="仓库首个行情日")
    barsCount: Optional[int] = Field(None, description="仓库行情条数")
    ipoDate: Optional[str] = Field(None, description="baostock 上市日")


class NewStockItem(BaseModel):
    """新股台账条目。"""

    code: str
    name: Optional[str] = None
    listingDate: Optional[str] = None
    firstTradingDate: Optional[str] = None
    regularStartDate: Optional[str] = None
    tradingDaysElapsed: int = 0
    remainingWindowDays: int = 0
    state: str
    stateLabel: str
    board: str = Field(..., description="板块：main | gem | star | bse")
    boardLabel: str = Field(..., description="板块中文名：主板 | 创业板 | 科创板 | 北交所")
    noLimitTradingDays: int = Field(
        ..., description="无涨跌幅期的交易日数（主板 0 / 创业板·科创板 5 / 北交所 1）"
    )
    afterLimitPct: float = Field(
        ..., description="恢复正常后的涨跌幅限制百分比（主板 10 / 创业板·科创板 20 / 北交所 30）"
    )
    verified: bool
    verifiedBy: Optional[str] = Field(
        None,
        description="验证依据：exchange（交易所名录权威命中）| multi_source（多源一致）| null",
    )
    conflict: bool
    conflictDetail: Optional[str] = None
    reviewStatus: str = "none"
    reviewNote: Optional[str] = None
    reviewedAt: Optional[str] = None
    lastComputedAt: Optional[str] = None
    sources: List[NewStockSourceItem] = Field(default_factory=list)
    evidence: NewStockEvidence = Field(default_factory=NewStockEvidence)


class NewStockListData(BaseModel):
    items: List[NewStockItem]
    updatedAt: Optional[str] = None
    windowTradingDays: int


class NewStockListResponse(BaseModel):
    success: bool = True
    data: NewStockListData


class NewStockDetailResponse(BaseModel):
    success: bool = True
    data: NewStockItem


class NewStockRefreshRequest(BaseModel):
    lookbackDays: Optional[int] = Field(None, description="回看自然日，缺省 90")


class NewStockRefreshData(BaseModel):
    scanned: int
    upserted: int
    conflicts: int
    verified: int
    durationMs: int
    tradingDate: str


class NewStockRefreshResponse(BaseModel):
    success: bool = True
    data: NewStockRefreshData


class NewStockNoticeItem(BaseModel):
    key: str
    code: str
    name: str
    noticeType: str
    title: str
    message: str
    severity: str


class NewStockTodayAlertsData(BaseModel):
    tradingDate: str
    notices: List[NewStockNoticeItem]


class NewStockTodayAlertsResponse(BaseModel):
    success: bool = True
    data: NewStockTodayAlertsData


class NewStockStatsData(BaseModel):
    total: int
    verified: int
    conflicts: int
    unverified: int
    reviewed: int
    corrected: int
    accuracyPct: float
    windowDays: int
    generatedAt: str
    suggestions: List[str]


class NewStockStatsResponse(BaseModel):
    success: bool = True
    data: NewStockStatsData


class NewStockReviewRequest(BaseModel):
    decision: str = Field(..., description="confirm | reject | correct")
    listingDate: Optional[str] = Field(None, description="correct 时的 YYYY-MM-DD 上市日")
    note: Optional[str] = Field(None, description="复核备注")


class NewStockReviewResponse(BaseModel):
    success: bool = True
    data: NewStockItem
