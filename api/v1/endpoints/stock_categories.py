# -*- coding: utf-8 -*-
"""
===================================
股票分类体系与个股类别标记 API 路由
===================================

职责：
1. 分类体系列表、新增、修改、删除规则接口
2. 个股分类查询、批量标签获取、手动设置分类
3. 批量算法判定、全量分类同步
4. 分类体系与映射数据导入导出 (JSON / CSV)
"""

import json
import logging
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query, Response

from api.v1.schemas.common import ErrorResponse
from api.v1.schemas.stock_categories import (
    BatchClassifyRequest,
    BatchStockCategoryTagsRequest,
    BatchStockCategoryTagsResponse,
    BatchUpdateCategoryRequest,
    BatchUpdateCustomTagsRequest,
    CategoryInsightItem,
    CategoryInsightsRequest,
    CategoryInsightsResponse,
    CategoryTrendItem,
    CategoryTrendsResponse,
    CreateStockCategoryRequest,
    ListMappingsResponse,
    ManualStockCategoryRequest,
    RulePlaygroundRequest,
    RulePlaygroundResponse,
    StockCategoryImportRequest,
    StockCategoryItem,
    StockCategoryMappingItem,
    StockCategoryTag,
    UpdateCustomTagsRequest,
    UpdateStockCategoryRequest,
)
from src.services.stock_category_service import StockCategoryService

logger = logging.getLogger(__name__)

router = APIRouter()


def _get_service() -> StockCategoryService:
    return StockCategoryService()


# ----------------------------------------------------------------------
# 1. 分类体系规则管理
# ----------------------------------------------------------------------
@router.get(
    "/categories",
    response_model=List[StockCategoryItem],
    summary="获取所有股票分类体系",
    description="返回系统所有已启用的股票分类定义（科技、农业、建筑、计算机、通信等），附带各类别下的股票总数",
)
def list_categories(
    active_only: bool = Query(True, description="是否仅获取启用的分类"),
) -> List[StockCategoryItem]:
    service = _get_service()
    categories = service.get_categories(active_only=active_only)
    return [StockCategoryItem(**c) for c in categories]


@router.get(
    "/categories/{code}",
    response_model=StockCategoryItem,
    responses={404: {"description": "分类不存在", "model": ErrorResponse}},
    summary="获取单个股票分类详情",
)
def get_category(code: str) -> StockCategoryItem:
    service = _get_service()
    cat = service.get_category(code)
    if not cat:
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": f"分类 '{code}' 不存在"})
    return StockCategoryItem(**cat)


@router.post(
    "/categories",
    response_model=StockCategoryItem,
    responses={400: {"description": "参数错误", "model": ErrorResponse}},
    summary="创建新股票分类（预留扩展）",
)
def create_category(request: CreateStockCategoryRequest) -> StockCategoryItem:
    service = _get_service()
    try:
        cat = service.create_category(
            code=request.code,
            name=request.name,
            color=request.color,
            icon=request.icon,
            description=request.description,
            keywords=request.keywords,
            priority=request.priority,
            sort_order=request.sort_order,
            is_active=request.is_active,
        )
        if not cat:
            raise HTTPException(status_code=400, detail={"error": "create_failed", "message": f"创建分类 '{request.code}' 失败，可能已存在"})
        return StockCategoryItem(**cat)
    except ValueError as e:
        raise HTTPException(status_code=400, detail={"error": "bad_request", "message": str(e)})
    except Exception as e:
        logger.error(f"创建分类失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail={"error": "internal_error", "message": f"创建分类失败: {str(e)}"})


@router.put(
    "/categories/{code}",
    response_model=StockCategoryItem,
    responses={404: {"description": "分类不存在", "model": ErrorResponse}},
    summary="更新股票分类及规则标准",
)
def update_category(code: str, request: UpdateStockCategoryRequest) -> StockCategoryItem:
    service = _get_service()
    try:
        cat = service.update_category(
            code=code,
            name=request.name,
            color=request.color,
            icon=request.icon,
            description=request.description,
            keywords=request.keywords,
            priority=request.priority,
            sort_order=request.sort_order,
            is_active=request.is_active,
        )
        if not cat:
            raise HTTPException(status_code=404, detail={"error": "not_found", "message": f"分类 '{code}' 不存在"})
        return StockCategoryItem(**cat)
    except Exception as e:
        logger.error(f"更新分类失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail={"error": "internal_error", "message": f"更新分类失败: {str(e)}"})


@router.delete(
    "/categories/{code}",
    responses={404: {"description": "分类不存在", "model": ErrorResponse}},
    summary="删除/停用股票分类",
)
def delete_category(code: str) -> Dict[str, Any]:
    service = _get_service()
    success = service.delete_category(code)
    if not success:
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": f"分类 '{code}' 不存在或删除失败"})
    return {"success": True, "message": f"分类 '{code}' 已删除或停用"}


# ----------------------------------------------------------------------
# 2. 个股分类与标签获取
# ----------------------------------------------------------------------
@router.post(
    "/mappings/batch-tags",
    response_model=BatchStockCategoryTagsResponse,
    summary="批量获取股票类别标签",
    description="批量查询传入股票代码列表的类别标签（名称、颜色、置信度、依据与当期板块涨跌态势），供列表和看板快速渲染",
)
def batch_get_category_tags(request: BatchStockCategoryTagsRequest) -> BatchStockCategoryTagsResponse:
    service = _get_service()
    tags = service.get_stock_category_tags(request.stock_codes)
    return BatchStockCategoryTagsResponse(
        tags={k: StockCategoryTag(**v) for k, v in tags.items()}
    )


@router.get(
    "/trends",
    response_model=CategoryTrendsResponse,
    summary="获取基于大盘与全球联动市场的板块涨跌态势",
    description="基于 A 股大盘、美/日/韩主要市场、大宗商品与汇率多维联动表现，计算各大板块分类的涨跌动量分与直观市场态势标签（如 🔥 强势领涨）",
)
def get_category_trends() -> CategoryTrendsResponse:
    service = _get_service()
    trends = service.get_category_market_trends()
    return CategoryTrendsResponse(
        trends={k: CategoryTrendItem(**v) for k, v in trends.items()}
    )


@router.get(
    "/mappings",
    response_model=ListMappingsResponse,
    summary="分页查询股票分类映射列表",
)
def list_mappings(
    category_code: Optional[str] = Query(None, description="按分类筛选"),
    source: Optional[str] = Query(None, description="按来源筛选: auto/manual"),
    search: Optional[str] = Query(None, description="搜索股票代码/名称/行业"),
    page: int = Query(1, ge=1, description="页码"),
    page_size: int = Query(50, ge=1, le=200, description="每页数量"),
) -> ListMappingsResponse:
    service = _get_service()
    res = service.list_mappings(
        category_code=category_code,
        source=source,
        search=search,
        page=page,
        page_size=page_size,
    )
    return ListMappingsResponse(
        items=[StockCategoryMappingItem(**item) for item in res["items"]],
        total=res["total"],
        page=res["page"],
        page_size=res["page_size"],
        total_pages=res["total_pages"],
    )


@router.get(
    "/mappings/{stock_code}",
    response_model=StockCategoryMappingItem,
    summary="获取单个股票分类信息",
)
def get_stock_mapping(stock_code: str) -> StockCategoryMappingItem:
    service = _get_service()
    res = service.classify_and_save_stock(stock_code)
    return StockCategoryMappingItem(**res)


@router.post(
    "/mappings/manual",
    response_model=StockCategoryTag,
    summary="手动指定/修改单个股票分类",
    description="用户手动设置个股类别，将锁定为 manual 模式，定期自动同步时不被覆盖",
)
def set_manual_category(request: ManualStockCategoryRequest) -> StockCategoryTag:
    service = _get_service()
    try:
        res = service.set_manual_category(
            stock_code=request.stock_code,
            category_code=request.category_code,
            stock_name=request.stock_name,
            reason=request.reason,
        )
        if not res:
            raise HTTPException(status_code=400, detail={"error": "update_failed", "message": "手动设置分类失败"})
        return StockCategoryTag(**res)
    except ValueError as e:
        raise HTTPException(status_code=400, detail={"error": "bad_request", "message": str(e)})
    except Exception as e:
        logger.error(f"手动修改分类失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail={"error": "internal_error", "message": f"设置分类失败: {str(e)}"})


@router.post(
    "/classify/batch",
    response_model=List[StockCategoryTag],
    summary="批量执行分类算法判定",
)
def batch_classify(request: BatchClassifyRequest) -> List[StockCategoryTag]:
    service = _get_service()
    results = service.batch_classify_stocks(
        stock_codes=request.stock_codes,
        overwrite_manual=request.overwrite_manual,
    )
    return [StockCategoryTag(**r) for r in results]


@router.post(
    "/auto-sync",
    summary="一键同步全量/自选股票分类",
    description="自动抓取自选股与已有股票元信息，重新运行多维分类判定算法",
)
def auto_sync_categories(
    overwrite_manual: bool = Query(False, description="是否覆盖手动分类标记"),
) -> Dict[str, Any]:
    service = _get_service()
    try:
        return service.auto_sync_all_stocks(overwrite_manual=overwrite_manual)
    except Exception as e:
        logger.error(f"分类自动同步失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail={"error": "internal_error", "message": f"分类自动同步失败: {str(e)}"})


@router.post(
    "/mappings/custom-tags",
    response_model=StockCategoryTag,
    summary="更新单只股票的自定义个性化标签",
    description="支持为个股添加/移除个性化标签（如 做T首选、重点关注、高股息 等）",
)
def update_stock_custom_tags(request: UpdateCustomTagsRequest) -> StockCategoryTag:
    service = _get_service()
    res = service.update_custom_tags(
        stock_code=request.stock_code,
        custom_tags=request.custom_tags,
        tags_to_add=request.tags_to_add,
        tags_to_remove=request.tags_to_remove,
    )
    if not res:
        raise HTTPException(status_code=404, detail={"error": "not_found", "message": f"更新股票 {request.stock_code} 自定义标签失败"})
    return StockCategoryTag(**res)


@router.post(
    "/mappings/batch-custom-tags",
    summary="批量为股票添加/移除自定义标签",
)
def batch_update_custom_tags(request: BatchUpdateCustomTagsRequest) -> Dict[str, Any]:
    service = _get_service()
    res = service.batch_update_custom_tags(
        stock_codes=request.stock_codes,
        tags_to_add=request.tags_to_add,
        tags_to_remove=request.tags_to_remove,
        replace_tags=request.replace_tags,
    )
    return res


@router.post(
    "/mappings/batch-category",
    summary="批量修改股票的主分类",
)
def batch_update_category(request: BatchUpdateCategoryRequest) -> Dict[str, Any]:
    service = _get_service()
    res = service.batch_update_category(
        stock_codes=request.stock_codes,
        category_code=request.category_code,
        reason=request.reason,
    )
    return res


@router.post(
    "/rules/test-playground",
    response_model=RulePlaygroundResponse,
    summary="分类规则调试沙盒即时测试",
    description="输入任意公司行业、主营业务与概念信息，即时查看算法判定结果及得分明细",
)
def test_rule_playground(request: RulePlaygroundRequest) -> RulePlaygroundResponse:
    service = _get_service()
    res = service.test_rule_matching(
        stock_code=request.stock_code,
        stock_name=request.stock_name,
        industry=request.industry,
        business_summary=request.business_summary,
        concepts=request.concepts,
    )
    return RulePlaygroundResponse(**res)


@router.get(
    "/insights",
    response_model=CategoryInsightsResponse,
    summary="获取各分类板块实时聚合行情雷达",
    description="返回各分类下的股票总数、平均涨跌幅、涨跌家数与领涨强势股",
)
def get_category_insights() -> CategoryInsightsResponse:
    service = _get_service()
    # 尝试从 DataFetcherManager 或行情缓存获取实时 quotes
    quotes = {}
    try:
        from data_provider.base import DataFetcherManager
        manager = DataFetcherManager()
        if hasattr(manager, "get_batch_stock_realtime_quotes"):
            mappings = service.repo.get_all_mappings()
            codes = [m.stock_code for m in mappings]
            if codes:
                quotes = manager.get_batch_stock_realtime_quotes(codes[:100]) or {}
    except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
        logger.debug(f"获取实时行情用于分类概览失败: {e}")

    insights = service.get_category_market_insights(quotes)
    return CategoryInsightsResponse(
        insights=[CategoryInsightItem(**item) for item in insights]
    )


@router.post(
    "/insights",
    response_model=CategoryInsightsResponse,
    summary="按传入行情计算各分类板块聚合行情雷达",
)
def calculate_category_insights(request: CategoryInsightsRequest) -> CategoryInsightsResponse:
    service = _get_service()
    insights = service.get_category_market_insights(quotes_map=request.quotes_map)
    return CategoryInsightsResponse(
        insights=[CategoryInsightItem(**item) for item in insights]
    )



# ----------------------------------------------------------------------
# 3. 导入与导出
# ----------------------------------------------------------------------
@router.get(
    "/export",
    summary="导出分类体系与股票映射数据 (JSON / CSV)",
)
def export_categories(
    format: str = Query("json", description="导出格式: json 或 csv"),
) -> Response:
    service = _get_service()
    data = service.export_data(export_format=format)
    if format.lower() == "csv":
        return Response(
            content=data["content"],
            media_type="text/csv",
            headers={"Content-Disposition": f"attachment; filename={data['filename']}"},
        )
    return Response(
        content=json.dumps(data, ensure_ascii=False, indent=2),
        media_type="application/json",
        headers={"Content-Disposition": f"attachment; filename={data['filename']}"},
    )


@router.post(
    "/import",
    summary="导入分类规则及股票映射数据 (JSON / CSV)",
)
def import_categories(request: StockCategoryImportRequest) -> Dict[str, Any]:
    service = _get_service()
    try:
        return service.import_data(
            raw_data=request.raw_data,
            import_format=request.import_format,
            overwrite_manual=request.overwrite_manual,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail={"error": "invalid_data", "message": str(e)})
    except Exception as e:
        logger.error(f"导入分类数据失败: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail={"error": "internal_error", "message": f"导入失败: {str(e)}"})
