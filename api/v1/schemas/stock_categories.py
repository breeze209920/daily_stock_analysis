# -*- coding: utf-8 -*-
"""
===================================
股票分类体系 Pydantic 模型
===================================
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class StockCategoryItem(BaseModel):
    id: Optional[int] = Field(None, description="分类ID")
    code: str = Field(..., description="分类唯一英文代码")
    name: str = Field(..., description="分类名称")
    color: str = Field("#8B5CF6", description="专属色彩Hex")
    icon: Optional[str] = Field(None, description="图标标识")
    description: Optional[str] = Field(None, description="分类描述")
    keywords: List[str] = Field(default_factory=list, description="匹配关键词列表")
    priority: int = Field(10, description="优先级")
    sort_order: int = Field(0, description="展示排序")
    is_system: bool = Field(False, description="是否系统内置")
    is_active: bool = Field(True, description="是否启用")
    stock_count: int = Field(0, description="该分类下的股票总数")
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class CreateStockCategoryRequest(BaseModel):
    code: str = Field(..., description="分类代码，如 tech, agri, computer, comm")
    name: str = Field(..., description="分类名称")
    color: str = Field("#8B5CF6", description="专属颜色代码")
    icon: Optional[str] = Field(None, description="图标名")
    description: Optional[str] = Field(None, description="描述")
    keywords: List[str] = Field(default_factory=list, description="关键词规则")
    priority: int = Field(10, description="匹配优先级")
    sort_order: int = Field(0, description="排序序号")
    is_active: bool = Field(True, description="是否启用")


class UpdateStockCategoryRequest(BaseModel):
    name: Optional[str] = Field(None, description="分类名称")
    color: Optional[str] = Field(None, description="专属颜色代码")
    icon: Optional[str] = Field(None, description="图标名")
    description: Optional[str] = Field(None, description="描述")
    keywords: Optional[List[str]] = Field(None, description="关键词规则")
    priority: Optional[int] = Field(None, description="匹配优先级")
    sort_order: Optional[int] = Field(None, description="排序序号")
    is_active: Optional[bool] = Field(None, description="是否启用")


class StockCategoryTag(BaseModel):
    stock_code: str = Field(..., description="股票代码")
    stock_name: Optional[str] = Field(None, description="股票名称")
    category_code: str = Field(..., description="分类代码")
    category_name: str = Field(..., description="分类名称")
    category_color: str = Field(..., description="分类颜色")
    category_icon: Optional[str] = Field(None, description="分类图标")
    source: str = Field("auto", description="来源：auto/manual")
    confidence: float = Field(1.0, description="置信度 0.0-1.0")
    reason: Optional[str] = Field(None, description="分类依据")
    concept_tags: List[str] = Field(default_factory=list, description="算法提取的概念题材标签列表")
    custom_tags: List[str] = Field(default_factory=list, description="用户自定义个性化标签列表")
    trend_status: Optional[str] = Field(None, description="板块当期态势状态：leading_bull/moderate_bull/neutral_divergent/moderate_bear/defensive_bear")
    trend_label: Optional[str] = Field(None, description="板块当期涨跌表现标签（如 🔥 强势领涨）")
    trend_direction: Optional[str] = Field(None, description="板块当期涨跌方向：up/down/flat")
    trend_reason: Optional[str] = Field(None, description="板块涨跌研判驱动源说明")
    momentum_score: Optional[float] = Field(None, description="板块多维联动共振动量分")


class CategoryTrendItem(BaseModel):
    category_code: str = Field(..., description="分类代码")
    momentum_score: float = Field(..., description="多维联动共振动量分")
    trend_status: str = Field(..., description="态势状态")
    trend_label: str = Field(..., description="涨跌表现标签（如 🔥 强势领涨）")
    trend_direction: str = Field(..., description="涨跌方向：up/down/flat")
    trend_reason: str = Field(..., description="驱动源依据")


class CategoryTrendsResponse(BaseModel):
    trends: Dict[str, CategoryTrendItem] = Field(..., description="分类代码 -> 涨跌态势详情")


class StockCategoryMappingItem(StockCategoryTag):
    id: Optional[int] = None
    industry: Optional[str] = Field(None, description="原始行业")
    business_summary: Optional[str] = Field(None, description="主营业务摘要")
    created_at: Optional[str] = None
    updated_at: Optional[str] = None


class BatchStockCategoryTagsRequest(BaseModel):
    stock_codes: List[str] = Field(..., description="股票代码列表")


class BatchStockCategoryTagsResponse(BaseModel):
    tags: Dict[str, StockCategoryTag] = Field(..., description="代码 -> 类别标签字典")


class ManualStockCategoryRequest(BaseModel):
    stock_code: str = Field(..., description="股票代码")
    category_code: str = Field(..., description="目标分类代码")
    stock_name: Optional[str] = Field(None, description="股票名称（可选）")
    reason: Optional[str] = Field(None, description="修改备注/理由")


class UpdateCustomTagsRequest(BaseModel):
    stock_code: str = Field(..., description="股票代码")
    custom_tags: Optional[List[str]] = Field(None, description="覆盖的自定义标签列表")
    tags_to_add: Optional[List[str]] = Field(None, description="要添加的标签")
    tags_to_remove: Optional[List[str]] = Field(None, description="要移除的标签")


class BatchUpdateCustomTagsRequest(BaseModel):
    stock_codes: List[str] = Field(..., description="股票代码列表")
    tags_to_add: Optional[List[str]] = Field(None, description="要添加的标签")
    tags_to_remove: Optional[List[str]] = Field(None, description="要移除的标签")
    replace_tags: Optional[List[str]] = Field(None, description="覆盖为指定标签列表")


class BatchUpdateCategoryRequest(BaseModel):
    stock_codes: List[str] = Field(..., description="股票代码列表")
    category_code: str = Field(..., description="目标分类代码")
    reason: Optional[str] = Field("用户批量手动修改分类", description="修改原因")


class BatchClassifyRequest(BaseModel):
    stock_codes: List[str] = Field(..., description="股票代码列表")
    overwrite_manual: bool = Field(False, description="是否覆盖手动标记")


class ListMappingsResponse(BaseModel):
    items: List[StockCategoryMappingItem]
    total: int
    page: int
    page_size: int
    total_pages: int


class StockCategoryImportRequest(BaseModel):
    raw_data: str = Field(..., description="导入文本内容（JSON或CSV字符串）")
    import_format: str = Field("json", description="格式: json | csv")
    overwrite_manual: bool = Field(False, description="是否覆盖已有手动分类")


class RulePlaygroundRequest(BaseModel):
    stock_code: Optional[str] = Field("600000", description="测试股票代码")
    stock_name: Optional[str] = Field(None, description="公司名称")
    industry: Optional[str] = Field(None, description="所属行业")
    business_summary: Optional[str] = Field(None, description="主营业务与产品描述")
    concepts: Optional[List[str]] = Field(default_factory=list, description="概念题材列表")


class RulePlaygroundResponse(BaseModel):
    category_code: str
    category_name: str
    category_color: str
    confidence: float
    reason: str
    concept_tags: List[str]
    scores: Dict[str, float]


class StrongStockInsight(BaseModel):
    code: str
    name: str
    change_pct: float


class CategoryInsightItem(BaseModel):
    category_code: str
    category_name: str
    category_color: str
    category_icon: Optional[str] = None
    stock_count: int
    avg_change_pct: float
    up_count: int
    down_count: int
    strong_stocks: List[StrongStockInsight] = Field(default_factory=list)


class CategoryInsightsRequest(BaseModel):
    quotes_map: Optional[Dict[str, Any]] = Field(None, description="外部传入的个股行情字典")


class CategoryInsightsResponse(BaseModel):
    insights: List[CategoryInsightItem]
