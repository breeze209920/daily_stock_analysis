# -*- coding: utf-8 -*-
"""
===================================
股票数据接口
===================================

职责：
1. POST /api/v1/stocks/extract-from-image 从图片提取股票代码
2. POST /api/v1/stocks/parse-import 解析 CSV/Excel/剪贴板
3. GET /api/v1/stocks/{code}/quote 实时行情接口
4. GET /api/v1/stocks/{code}/history 历史行情接口
"""

import logging
import re
import threading
import time
from datetime import datetime
from typing import Any, Callable, Dict, Optional

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile

from api.deps import get_system_config_service
from api.v1.schemas.common import ErrorResponse
from api.v1.schemas.history import WatchlistRequest, WatchlistResponse
from api.v1.schemas.stocks import (
    DividendOpportunitiesResponse,
    DividendOpportunityItem,
    EngineEvaluationStartRequest,
    EngineEvaluationStatusResponse,
    EngineSignalsResponse,
    ExtractFromImageResponse,
    ExtractItem,
    KLineData,
    StockHistoryResponse,
    StockQuote,
    TrendForecastItem,
    TrendForecastsResponse,
)
from data_provider.base import normalize_stock_code
from src.services.dividend_opportunity_service import get_dividend_opportunity_service
from src.services.engine_signal_service import get_instance as get_engine_signal_service
from src.services.image_stock_extractor import (
    ALLOWED_MIME,
    MAX_SIZE_BYTES,
    extract_stock_codes_from_image,
)
from src.services.import_parser import (
    MAX_FILE_BYTES,
    parse_import_from_bytes,
    parse_import_from_text,
)
from src.services.stock_list_parser import split_stock_list
from src.services.stock_service import StockService
from src.services.system_config_service import SystemConfigService
from src.services.trend_forecast_service import get_trend_forecast_service
from src.services.unified_stock_engine_service import get_unified_stock_engine_service
from src.stock_platform.user_context import get_user_data_user_id
from src.stock_platform.user_settings import PlatformUserSettingsService

logger = logging.getLogger(__name__)

router = APIRouter()

# 两个批量接口（趋势预测 / 分红机会）都要按 50 只股票算一遍，单次 10s+；
# 首屏会重复请求同一批 code，这里按 code 组合做 60s TTL 缓存，避免重复计算。
_BATCH_ENRICH_TTL = 60.0
_batch_enrich_cache: Dict[str, tuple[float, Any]] = {}
_batch_enrich_lock = threading.Lock()


def _batch_has_pending(value: Any) -> bool:
    """批量结果里只要还有 pending 占位，就不进 TTL 缓存。

    服务层到预算上限会先返回已完成部分、其余标 pending；这类结果需要前端下一轮
    补齐。若按 60s TTL 缓存，「计算中」会被钉死一分钟，反而比不缓存更慢。
    """
    if not isinstance(value, list):
        return False
    return any(isinstance(item, dict) and item.get("pending") for item in value)


def _cached_batch_enrich(key: str, builder: Callable[[], Any]) -> Any:
    now = time.monotonic()
    with _batch_enrich_lock:
        hit = _batch_enrich_cache.get(key)
        if hit is not None and now - hit[0] < _BATCH_ENRICH_TTL:
            return hit[1]
    value = builder()
    if _batch_has_pending(value):
        return value
    with _batch_enrich_lock:
        _batch_enrich_cache[key] = (now, value)
        if len(_batch_enrich_cache) > 256:
            for stale_key in list(_batch_enrich_cache.keys())[:64]:
                _batch_enrich_cache.pop(stale_key, None)
    return value

# 须在 /{stock_code} 路由之前定义
ALLOWED_MIME_STR = ", ".join(ALLOWED_MIME)


def _read_watchlist_codes(
    service: SystemConfigService,
    user_id: Optional[int] = None,
) -> list:
    """Read STOCK_LIST codes as-is (no normalization)."""
    if user_id is not None:
        value = PlatformUserSettingsService().get_decrypted_settings(int(user_id)).get(
            "STOCK_LIST",
            "",
        )
        return split_stock_list(value)

    config_data = service.get_config(include_schema=False)
    stock_list_str = ""
    for item in config_data.get("items", []):
        if item.get("key") == "STOCK_LIST":
            stock_list_str = str(item.get("value", ""))
            break
    return split_stock_list(stock_list_str)


def _write_watchlist_codes(
    service: SystemConfigService,
    codes: list,
    user_id: Optional[int] = None,
) -> None:
    """Persist stock codes to STOCK_LIST as-is (no normalization)."""
    if user_id is not None:
        settings = PlatformUserSettingsService()
        current = settings.get_settings(int(user_id))
        settings.update_settings(
            int(user_id),
            expected_version=current["config_version"],
            items=[{"key": "STOCK_LIST", "value": ",".join(codes)}],
        )
        return

    config_data = service.get_config(include_schema=False)
    config_version = config_data.get("config_version", "")
    service.update(
        config_version=config_version,
        items=[{"key": "STOCK_LIST", "value": ",".join(codes)}],
        mask_token="******",
        reload_now=True,
    )


# Stock code validation patterns (aligned with frontend validateStockCode)
_STOCK_CODE_RE = re.compile(
    r"^(?:\d{6}"                              # A-share 6-digit
    r"|(?:SH|SZ|BJ)\d{6}"                     # exchange-prefixed A-share
    r"|\d{6}\.(?:SH|SZ|SS|BJ)"                # exchange-suffixed A-share
    r"|\d{1,5}\.HK"                           # HK suffix format
    r"|HK\d{1,5}"                             # HK prefix format
    r"|\d{5}"                                 # bare 5-digit HK code
    r"|[A-Z]{1,5}(?:\.(?:US|[A-Z]))?"         # US ticker
    r")$",
    re.IGNORECASE,
)


def _validate_and_normalize_stock_code(code: str) -> str:
    """Validate stock code format and return canonical form.

    Raises HTTPException(400) if the code does not match supported formats.
    """
    stripped = code.strip()
    if not stripped:
        raise HTTPException(
            status_code=400,
            detail={"error": "invalid_stock_code", "message": "股票代码不能为空"},
        )
    if not _STOCK_CODE_RE.match(stripped):
        raise HTTPException(
            status_code=400,
            detail={
                "error": "invalid_stock_code",
                "message": f"'{stripped}' 不是合法的股票代码格式",
            },
        )
    return normalize_stock_code(stripped)


def _watchlist_match_key(code: str) -> str:
    """Return the equivalence key used for watchlist add/remove matching."""
    normalized = normalize_stock_code(code.strip())
    if re.fullmatch(r"\d{5}", normalized):
        return f"HK{normalized}"
    return normalized.upper()


@router.post(
    "/extract-from-image",
    response_model=ExtractFromImageResponse,
    responses={
        200: {"description": "提取的股票代码"},
        400: {"description": "图片无效", "model": ErrorResponse},
        500: {"description": "服务器错误", "model": ErrorResponse},
    },
    summary="从图片提取股票代码",
    description="上传截图/图片，通过 Vision LLM 提取股票代码。支持 JPEG、PNG、WebP、GIF，最大 5MB。",
)
def extract_from_image(
    file: Optional[UploadFile] = File(None, description="图片文件（表单字段名 file）"),
    include_raw: bool = Query(False, description="是否在结果中包含原始 LLM 响应"),
) -> ExtractFromImageResponse:
    """
    从上传的图片中提取股票代码（使用 Vision LLM）。

    表单字段请使用 file 上传图片。优先级：Gemini / Anthropic / OpenAI（首个可用）。
    """
    if not file or not file.filename:
        raise HTTPException(
            status_code=400,
            detail={"error": "bad_request", "message": "未提供文件，请使用表单字段 file 上传图片"},
        )

    content_type = (file.content_type or "").split(";")[0].strip().lower()
    if content_type not in ALLOWED_MIME:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "unsupported_type",
                "message": f"不支持的类型: {content_type}。允许: {ALLOWED_MIME_STR}",
            },
        )

    try:
        # 先读取限定大小，再检查是否还有剩余（语义清晰：超出则拒绝）
        data = file.file.read(MAX_SIZE_BYTES)
        if file.file.read(1):
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "file_too_large",
                    "message": f"图片超过 {MAX_SIZE_BYTES // (1024 * 1024)}MB 限制",
                },
            )
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
        logger.warning(f"读取上传文件失败: {e}", exc_info=True)
        raise HTTPException(
            status_code=400,
            detail={"error": "read_failed", "message": "读取上传文件失败"},
        )

    try:
        items, raw_text = extract_stock_codes_from_image(data, content_type)
        extract_items = [
            ExtractItem(code=code, name=name, confidence=conf) for code, name, conf in items
        ]
        codes = [i.code for i in extract_items]
        return ExtractFromImageResponse(
            codes=codes,
            items=extract_items,
            raw_text=raw_text if include_raw else None,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail={"error": "extract_failed", "message": str(e)})
    except Exception as e:
        logger.error(f"图片提取失败: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={"error": "internal_error", "message": "图片提取失败"},
        )


@router.post(
    "/parse-import",
    response_model=ExtractFromImageResponse,
    responses={
        200: {"description": "解析结果"},
        400: {"description": "未提供数据或解析失败", "model": ErrorResponse},
        500: {"description": "服务器错误", "model": ErrorResponse},
    },
    summary="解析 CSV/Excel/剪贴板",
    description="上传 CSV/Excel 文件或粘贴文本，自动解析股票代码。文件上限 2MB，文本上限 100KB。",
)
async def parse_import(request: Request) -> ExtractFromImageResponse:
    """
    解析 CSV/Excel 文件或剪贴板文本。

    - multipart/form-data + file: 上传文件
    - application/json + {"text": "..."}: 粘贴文本
    - 优先使用 file，若同时提供则忽略 text
    """
    content_type = (request.headers.get("content-type") or "").lower()

    if "application/json" in content_type:
        try:
            body = await request.json()
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
            logger.warning("[parse_import] JSON parse failed: %s", e, exc_info=True)
            raise HTTPException(
                status_code=400,
                detail={"error": "invalid_json", "message": f"JSON 解析失败: {e}"},
            )
        text = body.get("text") if isinstance(body, dict) else None
        if not text or not isinstance(text, str):
            raise HTTPException(
                status_code=400,
                detail={"error": "bad_request", "message": "未提供 text，请使用 {\"text\": \"...\"}"},
            )
        try:
            items = parse_import_from_text(text)
        except ValueError as e:
            text_bytes = len(text.encode("utf-8"))
            logger.warning(
                "[parse_import] parse_import_from_text failed: text_bytes=%d, error=%s",
                text_bytes,
                e,
            )
            raise HTTPException(status_code=400, detail={"error": "parse_failed", "message": str(e)})
    elif "multipart" in content_type:
        form = await request.form()
        file = form.get("file")
        if not file or not hasattr(file, "read"):
            raise HTTPException(
                status_code=400,
                detail={"error": "bad_request", "message": "未提供文件，请使用表单字段 file"},
            )
        file_size = getattr(file, "size", None)
        if isinstance(file_size, int) and file_size > MAX_FILE_BYTES:
            raise HTTPException(
                status_code=400,
                detail={
                    "error": "file_too_large",
                    "message": f"文件超过 {MAX_FILE_BYTES // (1024 * 1024)}MB 限制",
                },
            )
        try:
            data = file.file.read(MAX_FILE_BYTES)
            if file.file.read(1):
                raise HTTPException(
                    status_code=400,
                    detail={
                        "error": "file_too_large",
                        "message": f"文件超过 {MAX_FILE_BYTES // (1024 * 1024)}MB 限制",
                    },
                )
        except HTTPException:
            raise
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
            filename = getattr(file, "filename", None) or ""
            size = getattr(file, "size", None)
            logger.warning(
                "[parse_import] file read failed: filename=%r, size=%s, error=%s",
                filename,
                size,
                e,
            )
            raise HTTPException(
                status_code=400,
                detail={"error": "read_failed", "message": "读取文件失败"},
            )
        filename = getattr(file, "filename", None) or ""
        try:
            items = parse_import_from_bytes(data, filename=filename)
        except ValueError as e:
            ext = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
            logger.warning(
                "[parse_import] parse_import_from_bytes failed: filename=%r, ext=%r, bytes=%d, error=%s",
                filename,
                ext,
                len(data),
                e,
            )
            raise HTTPException(status_code=400, detail={"error": "parse_failed", "message": str(e)})
    else:
        raise HTTPException(
            status_code=400,
            detail={
                "error": "bad_request",
                "message": "请使用 multipart/form-data 上传文件，或 application/json 提交 {\"text\": \"...\"}",
            },
        )

    extract_items = [
        ExtractItem(code=code, name=name, confidence=conf)
        for code, name, conf in items
    ]
    codes = list(dict.fromkeys(i.code for i in extract_items if i.code))
    return ExtractFromImageResponse(codes=codes, items=extract_items, raw_text=None)


@router.get(
    "/watchlist",
    response_model=WatchlistResponse,
    responses={
        200: {"description": "当前自选队列"},
        500: {"description": "服务器错误", "model": ErrorResponse},
    },
    summary="获取自选队列",
    description="返回当前 STOCK_LIST 配置中的所有股票代码。",
)
def get_watchlist(
    service: SystemConfigService = Depends(get_system_config_service),
) -> WatchlistResponse:
    try:
        codes = _read_watchlist_codes(service, get_user_data_user_id())
        return WatchlistResponse(stock_codes=codes, message=f"当前自选 {len(codes)} 只股票")
    except Exception as e:
        logger.error(f"获取自选队列失败: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={"error": "internal_error", "message": f"获取自选队列失败: {str(e)}"},
        )


@router.post(
    "/watchlist/add",
    response_model=WatchlistResponse,
    responses={
        200: {"description": "已加入自选"},
        400: {"description": "参数错误", "model": ErrorResponse},
        500: {"description": "服务器错误", "model": ErrorResponse},
    },
    summary="加入自选队列",
    description="将指定股票代码加入 STOCK_LIST。",
)
def add_to_watchlist(
    body: WatchlistRequest,
    service: SystemConfigService = Depends(get_system_config_service),
) -> WatchlistResponse:
    try:
        user_id = get_user_data_user_id()
        validated = _validate_and_normalize_stock_code(body.stock_code)
        codes = _read_watchlist_codes(service, user_id)
        existing_keys = [_watchlist_match_key(c) for c in codes]
        if _watchlist_match_key(validated) not in existing_keys:
            codes.append(body.stock_code.strip())
            _write_watchlist_codes(service, codes, user_id)

            # Sync to Virtual Portfolio Account
            from src.services.watchlist_sync import WatchlistSyncService
            WatchlistSyncService().sync_upsert(body.stock_code.strip())

        return WatchlistResponse(stock_codes=codes, message=f"已加入 {body.stock_code.strip()}")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"加入自选失败: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={"error": "internal_error", "message": f"加入自选失败: {str(e)}"},
        )


@router.post(
    "/watchlist/remove",
    response_model=WatchlistResponse,
    responses={
        200: {"description": "已从自选删除"},
        400: {"description": "参数错误", "model": ErrorResponse},
        500: {"description": "服务器错误", "model": ErrorResponse},
    },
    summary="从自选队列删除",
    description="从 STOCK_LIST 中移除指定股票代码。",
)
def remove_from_watchlist(
    body: WatchlistRequest,
    service: SystemConfigService = Depends(get_system_config_service),
) -> WatchlistResponse:
    try:
        user_id = get_user_data_user_id()
        validated = _validate_and_normalize_stock_code(body.stock_code)
        codes = _read_watchlist_codes(service, user_id)
        existing_keys = [_watchlist_match_key(c) for c in codes]
        requested_key = _watchlist_match_key(validated)
        if requested_key in existing_keys:
            idx = existing_keys.index(requested_key)
            codes.pop(idx)
            _write_watchlist_codes(service, codes, user_id)

            # Sync to Virtual Portfolio Account
            from src.services.watchlist_sync import WatchlistSyncService
            WatchlistSyncService().sync_delete(body.stock_code.strip())

        return WatchlistResponse(stock_codes=codes, message=f"已移除 {body.stock_code.strip()}")
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"从自选删除失败: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={"error": "internal_error", "message": f"从自选删除失败: {str(e)}"},
        )


@router.get(
    "/engine-signals",
    response_model=EngineSignalsResponse,
    responses={
        200: {"description": "批量引擎评分信号"},
        400: {"description": "参数错误", "model": ErrorResponse},
        500: {"description": "服务器错误", "model": ErrorResponse},
    },
    summary="批量 K 线引擎评分信号",
    description="对多只股票批量计算本系统 KLinePredictor v3 引擎评分（score/action/bias/支撑压力），供做T/盯盘卡片展示。支持逗号分隔代码，最多 50 只；单只失败返回 available=false 不阻断整批。",
)
def get_engine_signals(
    codes: str = Query(..., description="逗号分隔的股票代码，最多 50 只"),
) -> EngineSignalsResponse:
    """
    批量计算 K 线引擎评分信号（做T/盯盘卡片引擎列）。

    引擎：本系统 KLinePredictor v3.x（0-100 对称评分 + 多周期共振）。
    缓存：服务层内存 TTL 缓存（10 分钟），前端轮询不会打爆数据源。
    """
    try:
        raw_codes = [c.strip() for c in codes.split(",") if c.strip()]
        if not raw_codes:
            raise HTTPException(
                status_code=400,
                detail={"error": "bad_request", "message": "codes 不能为空，请传入逗号分隔的股票代码"},
            )
        normalized: list = []
        seen: set = set()
        for c in raw_codes[:50]:
            key = _watchlist_match_key(c)
            if key in seen:
                continue
            seen.add(key)
            normalized.append(_validate_and_normalize_stock_code(c))
        # 模块级单例：跨请求复用 10 分钟 TTL 缓存与预测器，冷缓存才需要真实计算
        service = get_engine_signal_service()
        items = service.get_signals(normalized)
        return EngineSignalsResponse(
            items=items,
            cached=False,
            generated_at=datetime.now().isoformat(timespec="seconds"),
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"批量引擎信号计算失败: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={"error": "internal_error", "message": f"批量引擎信号计算失败: {str(e)}"},
        )


@router.get(
    "/trend-forecasts",
    response_model=TrendForecastsResponse,
    summary="批量未来 3 天上涨趋势与涨幅预测",
    description="基于 KLinePredictor 多周期价格外推与多维度形态量能共振，预测未来 3 个交易日的上涨概率、期望涨幅及依据",
)
def get_trend_forecasts(
    codes: str = Query(..., description="逗号分隔的股票代码，最多 50 只"),
) -> TrendForecastsResponse:
    try:
        raw_codes = [c.strip() for c in codes.split(",") if c.strip()]
        if not raw_codes:
            raise HTTPException(
                status_code=400,
                detail={"error": "bad_request", "message": "codes 不能为空"},
            )
        normalized: list = []
        seen: set = set()
        for c in raw_codes[:50]:
            key = _watchlist_match_key(c)
            if key in seen:
                continue
            seen.add(key)
            normalized.append(_validate_and_normalize_stock_code(c))

        service = get_trend_forecast_service()
        items = _cached_batch_enrich(
            "trend|" + ",".join(normalized),
            lambda: service.get_forecasts(normalized),
        )
        return TrendForecastsResponse(
            items=[TrendForecastItem(**item) for item in items],
            generated_at=datetime.now().isoformat(timespec="seconds"),
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"批量未来 3 天涨幅预测失败: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={"error": "internal_error", "message": f"批量未来 3 天涨幅预测失败: {str(e)}"},
        )


@router.get(
    "/dividend-opportunities",
    response_model=DividendOpportunitiesResponse,
    summary="批量获取个股分红红利机会与获取条件",
    description="筛选当前入场即可获取红利的个股（含未来 3 天内股权登记派现），明确标注红利类型、金额及获取条件",
)
def get_dividend_opportunities(
    codes: str = Query(..., description="逗号分隔的股票代码，最多 50 只"),
) -> DividendOpportunitiesResponse:
    try:
        raw_codes = [c.strip() for c in codes.split(",") if c.strip()]
        if not raw_codes:
            raise HTTPException(
                status_code=400,
                detail={"error": "bad_request", "message": "codes 不能为空"},
            )
        normalized: list = []
        seen: set = set()
        for c in raw_codes[:50]:
            key = _watchlist_match_key(c)
            if key in seen:
                continue
            seen.add(key)
            normalized.append(_validate_and_normalize_stock_code(c))

        service = get_dividend_opportunity_service()
        items = _cached_batch_enrich(
            "div|" + ",".join(normalized),
            lambda: service.get_opportunities(normalized),
        )
        return DividendOpportunitiesResponse(
            items=[DividendOpportunityItem(**item) for item in items],
            generated_at=datetime.now().isoformat(timespec="seconds"),
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"批量获取分红红利机会失败: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={"error": "internal_error", "message": f"批量获取分红红利机会失败: {str(e)}"},
        )


@router.post(
    "/engine-evaluation/start",
    summary="一键触发高效并发个股智能评估",
    description="异步高并发流水线启动个股技术引擎、3日预测、分红与时效价值评估",
)
def start_engine_evaluation(
    request: Optional[EngineEvaluationStartRequest] = None,
) -> Dict[str, Any]:
    try:
        codes = request.codes if request else None
        force = request.force if request else True
        service = get_unified_stock_engine_service()
        return service.start_evaluation(codes=codes, force=force)
    except Exception as e:
        logger.error(f"启动个股智能评估失败: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={"error": "internal_error", "message": f"启动个股智能评估失败: {str(e)}"},
        )


@router.get(
    "/engine-evaluation/status",
    response_model=EngineEvaluationStatusResponse,
    summary="查询个股智能评估任务进度与汇总",
)
def get_engine_evaluation_status() -> EngineEvaluationStatusResponse:
    service = get_unified_stock_engine_service()
    status_data = service.get_status()
    return EngineEvaluationStatusResponse(**status_data)


@router.get(
    "/{stock_code}/quote",
    response_model=StockQuote,
    responses={
        200: {"description": "行情数据"},
        404: {"description": "股票不存在", "model": ErrorResponse},
        500: {"description": "服务器错误", "model": ErrorResponse},
    },
    summary="获取股票实时行情",
    description="获取指定股票的最新行情数据"
)
def get_stock_quote(stock_code: str) -> StockQuote:
    """
    获取股票实时行情
    
    获取指定股票的最新行情数据
    
    Args:
        stock_code: 股票代码（如 600519、00700、AAPL）
        
    Returns:
        StockQuote: 实时行情数据
        
    Raises:
        HTTPException: 404 - 股票不存在
    """
    try:
        service = StockService()

        # 使用 def 而非 async def，FastAPI 自动在线程池中执行
        # 公共池只读命中：新鲜且带行情 → 直接秒回（不查上游、不写库、不建表）
        try:
            from src.services import stock_pool as _pool

            _snap = _pool.get_stock_snapshot_readonly(stock_code)
            _pooled = _snap.get("quote")
            _forecast = _snap.get("forecast") or {}
            if _pooled:
                _payload = _pooled.get("payload") or {}
                # 池内有两族 payload 形状（price / current_price，change_pct / change_percent）：
                # 用访问器都认，否则只命中一族、另一半行白白回落抓上游（全链路盘查 2026-10-16）。
                _pool_price = _pool.pooled_price(_payload)
                _pool_change_pct = _pool.pooled_change_pct(_payload)
                _ts = _pooled.get("data_ts") or _pooled.get("updated_at")
                # 新鲜度口径与 K 线侧共用 stock_pool.pooled_quote_usable：
                # 盘中 60s、收盘后放宽（当日价不再变），窗口可配——两处不再各写一份。
                _fresh, _pool_age = _pool.pooled_quote_usable(_payload, _ts)
                if _fresh and _pool_price is not None:
                    return StockQuote(
                        pool_data_ts=_ts,
                        pool_status=_pooled.get("analysis_status"),
                        predicted_close=_forecast.get("pred_close"),
                        stock_code=_pooled.get("code") or stock_code,
                        stock_name=_pooled.get("name") or _payload.get("stock_name"),
                        current_price=_pool_price or 0.0,
                        change=_payload.get("change"),
                        change_percent=_pool_change_pct,
                        open=_payload.get("open"),
                        high=_payload.get("high"),
                        low=_payload.get("low"),
                        prev_close=_payload.get("prev_close"),
                        volume=_payload.get("volume"),
                        amount=_payload.get("amount"),
                        update_time=_payload.get("update_time"),
                    )
        except Exception as exc:  # noqa: BLE001 - 只读命中失败必须回落到正常取数
            # warning 而非 debug：这条池优先捷径的静默失败曾让「读了池却命中不到」长期无人察觉
            logger.warning("[pool] 池优先读取失败，回落到上游取数 %s: %s", stock_code, exc)

        # 过期/未命中的个股：投递到**独立进程**做全量分析（限核 + 最低优先级）。
        # 请求内只投递、不等待；结果由外部进程写回公共池，下一个访客即可秒开。
        try:
            from src.services import stock_pool_refresher as _ref

            # 刷新执行体收敛在 stock_pool_refresher.analyze_one_runner（与预测端点共用一条链路）
            _ref.refresh_if_stale(stock_code, _ref.analyze_one_runner)
        except Exception as exc:  # noqa: BLE001 - 投递失败不影响行情返回
            logger.debug("stock_pool trigger skipped for %s: %s", stock_code, exc)

        result = service.get_realtime_quote(stock_code)

        if result is None:
            raise HTTPException(
                status_code=404,
                detail={
                    "error": "not_found",
                    "message": f"未找到股票 {stock_code} 的行情数据"
                }
            )
        # 后台回填公共池（请求返回后才在守护线程里做，请求路径零重活）：
        # 让池逐步带上真实行情 payload，① 的"只读秒开"才有数据可用。
        try:
            import threading as _threading

            from src.services import stock_pool as _pool_write

            _code = result.get("stock_code", stock_code)
            _name = result.get("stock_name")
            _payload = {
                _k: result.get(_k)
                for _k in (
                    "current_price",
                    "change",
                    "change_percent",
                    "open",
                    "high",
                    "low",
                    "prev_close",
                    "volume",
                    "amount",
                    "update_time",
                )
            }
            # 带上市场阶段/交易日：池内「行情秒回」靠它判断「是否已收盘（时效可放宽）」
            try:
                from src.services.kline_service import market_phase_snapshot

                _payload.update({k: v for k, v in market_phase_snapshot(stock_code).items() if v is not None})
            except Exception:  # noqa: BLE001 - 阶段判断失败不影响行情回填
                pass

            def _pool_backfill() -> None:
                if _payload.get("current_price") is None:
                    return  # ??/???????????
                try:
                    _pool_write.upsert_stock(
                        _code, name=_name, payload=_payload, source="quote"
                    )
                except Exception:  # noqa: BLE001 - 后台回填失败只丢弃
                    pass

            _threading.Thread(
                target=_pool_backfill, name="pool-quote-backfill", daemon=True
            ).start()
        except Exception as exc:  # noqa: BLE001 - 回填调度失败不影响行情
            logger.debug("stock_pool backfill skipped for %s: %s", stock_code, exc)

        return StockQuote(
            stock_code=result.get("stock_code", stock_code),
            stock_name=result.get("stock_name"),
            current_price=result.get("current_price", 0.0),
            change=result.get("change"),
            change_percent=result.get("change_percent"),
            open=result.get("open"),
            high=result.get("high"),
            low=result.get("low"),
            prev_close=result.get("prev_close"),
            volume=result.get("volume"),
            amount=result.get("amount"),
            update_time=result.get("update_time")
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取实时行情失败: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={
                "error": "internal_error",
                "message": f"获取实时行情失败: {str(e)}"
            }
        )


@router.get(
    "/{stock_code}/history",
    response_model=StockHistoryResponse,
    responses={
        200: {"description": "历史行情数据"},
        422: {"description": "不支持的周期参数", "model": ErrorResponse},
        500: {"description": "服务器错误", "model": ErrorResponse},
    },
    summary="获取股票历史行情",
    description="获取指定股票的历史 K 线数据"
)
def get_stock_history(
    stock_code: str,
    period: str = Query("daily", description="K 线周期", pattern="^(daily|weekly|monthly)$"),
    days: int = Query(30, ge=1, le=365, description="获取天数")
) -> StockHistoryResponse:
    """
    获取股票历史行情
    
    获取指定股票的历史 K 线数据
    
    Args:
        stock_code: 股票代码
        period: K 线周期 (daily/weekly/monthly)
        days: 获取天数
        
    Returns:
        StockHistoryResponse: 历史行情数据
    """
    try:
        service = StockService()

        # 使用 def 而非 async def，FastAPI 自动在线程池中执行
        result = service.get_history_data(
            stock_code=stock_code,
            period=period,
            days=days
        )

        # 转换为响应模型
        data = [
            KLineData(
                date=item.get("date"),
                open=item.get("open"),
                high=item.get("high"),
                low=item.get("low"),
                close=item.get("close"),
                volume=item.get("volume"),
                amount=item.get("amount"),
                change_percent=item.get("change_percent")
            )
            for item in result.get("data", [])
        ]

        return StockHistoryResponse(
            stock_code=stock_code,
            stock_name=result.get("stock_name"),
            period=period,
            data=data
        )

    except ValueError as e:
        # period 参数不支持的错误（如 weekly/monthly）
        raise HTTPException(
            status_code=422,
            detail={
                "error": "unsupported_period",
                "message": str(e)
            }
        )
    except Exception as e:
        logger.error(f"获取历史行情失败: {e}", exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={
                "error": "internal_error",
                "message": f"获取历史行情失败: {str(e)}"
            }
        )
