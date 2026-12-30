# -*- coding: utf-8 -*-
"""
===================================
股票分析接口
===================================

职责：
1. 提供 POST /api/v1/analysis/analyze 触发分析接口
2. 提供 GET /api/v1/analysis/status/{task_id} 查询任务状态接口
3. 提供 GET /api/v1/analysis/tasks 获取任务列表接口
4. 提供 GET /api/v1/analysis/tasks/stream SSE 实时推送接口

特性：
- 异步任务队列：分析任务异步执行，不阻塞请求
- 防重复提交：相同股票代码正在分析时返回 409
- SSE 实时推送：任务状态变化实时通知前端
"""

import asyncio
import copy
import json
import logging
import re
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Optional, Union

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool

from api.deps import get_config_dep, get_platform_actor_optional
from api.v1.errors import api_error
from api.v1.schemas.analysis import (
    AnalysisResultResponse,
    AnalyzeRequest,
    BatchDuplicateTaskItem,
    BatchTaskAcceptedItem,
    BatchTaskAcceptedResponse,
    CancelTaskResponse,
    DuplicateTaskErrorResponse,
    ForecastEvaluateRequest,
    ForecastEvaluateResponse,
    ForecastRequest,
    ForecastResponse,
    MarketReviewAccepted,
    MarketReviewRequest,
    TaskAccepted,
    TaskInfo,
    TaskListResponse,
    TaskStatus,
)
from api.v1.schemas.common import ErrorResponse
from api.v1.schemas.history import (
    AnalysisReport,
    ReportDetails,
    ReportMeta,
    ReportStrategy,
    ReportSummary,
)
from api.v1.schemas.run_flow import RunFlowSnapshot
from data_provider.base import canonical_stock_code, normalize_stock_code
from src.analysis_context_pack_overview import (
    extract_analysis_context_pack_overview,
    sanitize_context_snapshot_for_api,
)
from src.config import Config, get_config
from src.core.market_review_lock import (
    MarketReviewExecutionLock as _MarketReviewExecutionLock,
)
from src.core.market_review_lock import (
    market_review_lock_path,
)
from src.core.market_review_lock import (
    release_market_review_lock as _release_market_review_lock,
)
from src.core.market_review_lock import (
    try_acquire_market_review_lock as _try_acquire_market_review_lock,
)
from src.core.market_review_runtime import (
    build_market_review_runtime as _runtime_build_market_review_runtime,
)
from src.data.stock_index_loader import resolve_index_stock_code
from src.market_phase_summary import rebuild_market_phase_summary_for_stock_code
from src.report_language import get_localized_stock_name, normalize_report_language
from src.schemas.decision_action import build_action_fields
from src.services.name_to_code_resolver import resolve_name_to_code
from src.services.run_diagnostics import build_run_diagnostic_summary
from src.services.run_flow import build_task_run_flow_snapshot
from src.services.stock_code_utils import is_code_like, resolve_index_stock_code_for_analysis
from src.services.task_queue import (
    TaskStatus as TaskStatusEnum,
)
from src.services.task_queue import (
    get_task_queue,
)
from src.utils.data_processing import (
    extract_board_detail_fields,
    extract_fundamental_detail_fields,
    extract_guardrail_reason,
    extract_realtime_detail_fields,
    normalize_model_used,
    parse_json_field,
)
from src.utils.sniper_points import resolve_sniper_point_values

logger = logging.getLogger(__name__)

router = APIRouter()

_SUPPORTED_FREE_TEXT_RE = re.compile(r"^[A-Za-z0-9.*\-+\u3400-\u9fff\s]+$")


def _actor_user_id(actor: Any) -> Optional[int]:
    """Return a real platform user id; direct function calls may pass Depends()."""
    raw_id = getattr(actor, "id", None)
    if raw_id is None:
        return None
    try:
        return int(raw_id)
    except (TypeError, ValueError):
        return None


def _task_owner_user_id(task: Any) -> Optional[int]:
    raw_id = getattr(task, "owner_user_id", None)
    if raw_id is None:
        return None
    try:
        return int(raw_id)
    except (TypeError, ValueError):
        return None


def _task_is_visible_to_actor(task: Any, actor_user_id: Optional[int]) -> bool:
    if actor_user_id is None:
        return True
    return _task_owner_user_id(task) == actor_user_id


def _get_task_trace_id(task: Any) -> Optional[str]:
    trace_id = getattr(task, "trace_id", None)
    if isinstance(trace_id, str) and trace_id.strip():
        return trace_id
    task_id = getattr(task, "task_id", None)
    if isinstance(task_id, str) and task_id.strip():
        return task_id
    return None


def _market_review_lock_path(config: Config) -> Path:
    return market_review_lock_path(config)


def _build_market_review_runtime(config: Config, source_message: Optional[Any] = None) -> tuple[Any, Any, Any]:
    return _runtime_build_market_review_runtime(config, source_message)


def _with_request_report_language(config: Config, report_language: Optional[str]) -> Config:
    """Return a request-scoped config copy when the caller overrides report language."""
    normalized = normalize_report_language(report_language, default="")
    if not normalized:
        return config

    scoped_config = copy.copy(config)
    scoped_config.report_language = normalized
    return scoped_config


def _run_market_review_background(
    send_notification: bool,
    override_region: Optional[str] = None,
    lock_token: Optional[_MarketReviewExecutionLock] = None,
    config: Optional[Config] = None,
    query_id: Optional[str] = None,
    task_queue: Optional[Any] = None,
) -> None:
    """Run market review after the API response has been accepted."""
    from src.core.market_review import run_market_review
    from src.services.task_queue import get_task_queue

    # Use the passed-in task_queue or fall back to the singleton
    tq = task_queue or get_task_queue()

    runtime_config = config or get_config()

    def _update_progress(progress: int, message: str) -> None:
        """汇报进度给任务队列，让前端轮询能感知任务在运行。"""
        if query_id:
            try:
                tq.update_task_progress(query_id, progress, message)
            except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
                logger.debug("任务进度更新失败（尽力而为，不影响主流程）: %s", exc)

    try:
        _update_progress(20, "正在初始化大盘复盘运行时...")
        notifier, analyzer, search_service = _build_market_review_runtime(runtime_config)
        review_kwargs = {
            "notifier": notifier,
            "analyzer": analyzer,
            "search_service": search_service,
            "config": runtime_config,
            "send_notification": send_notification,
            "override_region": override_region,
            "return_structured": True,
            "trigger_source": "api",
        }
        if query_id:
            review_kwargs["query_id"] = query_id
        logger.info(
            "[MarketReview] component=market_review action=background_start "
            "trigger_source=api task_id=%s region=%s",
            query_id or "-",
            override_region or getattr(runtime_config, "market_review_region", "cn") or "cn",
        )
        _update_progress(30, "正在获取市场数据与新闻...")
        report = run_market_review(**review_kwargs)
        if not report:
            raise RuntimeError("大盘复盘未返回可持久化报告")
        _update_progress(90, "正在保存复盘报告...")
        if hasattr(report, "report"):
            return {
                "result": report.report,
                "market_review_payload": getattr(report, "market_review_payload", None),
            }
        return {"result": report}
    finally:
        _release_market_review_lock(lock_token)



def _invalid_analysis_input_error() -> HTTPException:
    return api_error(400, "validation_error", "请输入有效的股票代码或股票名称")


def _is_obviously_invalid_analysis_input(text: str) -> bool:
    """Reject mixed alphanumeric noise and unsupported symbols early."""
    if not text or is_code_like(text):
        return False

    if not _SUPPORTED_FREE_TEXT_RE.fullmatch(text):
        return True

    has_letters = any(ch.isalpha() and ch.isascii() for ch in text)
    has_digits = any(ch.isdigit() for ch in text)
    return has_letters and has_digits


def _resolve_and_normalize_input(raw_value: str) -> str:
    """
    Resolve and normalize a stock input for analysis requests.

    Code-like values keep the existing canonical path.
    Non-code inputs must resolve to a known stock code. Obvious garbage
    input is rejected before expensive resolver and task-queue work.
    """
    text = (raw_value or "").strip()
    if not text:
        return ""

    if is_code_like(text):
        return resolve_index_stock_code_for_analysis(text)

    if text.isdigit() and len(text) == 4:
        resolved_index_code = resolve_index_stock_code_for_analysis(text)
        if resolved_index_code != canonical_stock_code(text):
            return resolved_index_code

    if _is_obviously_invalid_analysis_input(text):
        raise _invalid_analysis_input_error()

    resolved = resolve_name_to_code(text)
    if resolved:
        return canonical_stock_code(resolved)

    raise _invalid_analysis_input_error()


def _sync_forecast_to_pool(stock_code: str, summary_raw: Optional[dict], result: dict) -> None:
    """「查看个股 = 同时刷新该股分析」：把这次预测合并进公共池，并在过期时投递一次完整分析刷新。

    2026-10-16 全链路盘查发现：这条**打开个股必走**的接口此前完全不碰公共池，
    于是用户看过的票在池子里可能一直是旧数据、下一个访客也享受不到这次计算。
    这里做两件小事（都不改预测响应）：
      ① 把本次四价/目标日/引擎档合并进池内 payload 的 ``forecast`` 子对象
         （``merge_payload`` 读-改-写，不覆盖行情与分析字段）；
      ② 池内该票过期时，投递一次**独立进程**的完整分析（CPUQuota 40% + nice 19），
         刷新器自带「按日/按新鲜度去重 + 同码单飞 + 并发上限 2」，重复访问不会重复投递。
    """
    from src.services import stock_pool as _pool
    from src.services import stock_pool_refresher as _ref

    summary = summary_raw or {}
    forecast = {
        "open": summary.get("next_day_open"),
        "high": summary.get("next_day_high"),
        "low": summary.get("next_day_low"),
        "close": summary.get("next_day_close"),
        "prev_close": summary.get("last_close"),
        "target_date": summary.get("next_day_target_date") or summary.get("target_date"),
        "as_of_date": summary.get("next_day_as_of_date") or summary.get("as_of_date"),
        "engine_tier": result.get("engine_tier") or result.get("model_type"),
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "source": "forecast",
    }
    _pool.merge_payload(stock_code, {"forecast": forecast})
    # 过期才投递（刷新器去重）；行情字段不在这里写——那是行情链路的职责，各写各的、互不覆盖
    _ref.refresh_if_stale(stock_code, _ref.analyze_one_runner)


# ============================================================
# POST /analyze - 触发股票分析
# ============================================================
@router.post(
    "/analyze",
    response_model=AnalysisResultResponse,
    responses={
        200: {"description": "分析完成（同步模式）", "model": AnalysisResultResponse},
        202: {
            "description": "分析任务已接受（异步模式）",
            "model": Union[TaskAccepted, BatchTaskAcceptedResponse],
        },
        400: {"description": "请求参数错误", "model": ErrorResponse},
        409: {"description": "股票正在分析中，拒绝重复提交", "model": DuplicateTaskErrorResponse},
        500: {"description": "分析失败", "model": ErrorResponse},
    },
    summary="触发股票分析",
    description="启动 AI 智能分析任务，支持同步和异步模式。异步模式下相同股票代码不允许重复提交。"
)
def trigger_analysis(
        request: AnalyzeRequest,
        config: Config = Depends(get_config_dep),
        actor=Depends(get_platform_actor_optional),
) -> Union[AnalysisResultResponse, JSONResponse]:
    """
    触发股票分析
    
    启动 AI 智能分析任务，支持单只或多只股票批量分析
    
    流程：
    1. 校验请求参数
    2. 异步模式：检查重复 -> 提交任务队列 -> 返回 202
    3. 同步模式：直接执行分析 -> 返回 200
    
    Args:
        request: 分析请求参数
        config: 配置依赖
        
    Returns:
        AnalysisResultResponse: 分析结果（同步模式）
        TaskAccepted | BatchTaskAcceptedResponse: 任务已接受（异步模式，返回 202）
        
    Raises:
        HTTPException: 400 - 请求参数错误
        HTTPException: 409 - 股票正在分析中
        HTTPException: 500 - 分析失败
    """
    # 校验请求参数
    stock_codes = []
    if request.stock_code:
        stock_codes.append(request.stock_code)
    if request.stock_codes:
        stock_codes.extend(request.stock_codes)

    if not stock_codes:
        raise api_error(400, "validation_error", "必须提供 stock_code 或 stock_codes 参数")

    # Normalize and de-duplicate inputs while preserving compatibility.
    resolved = [_resolve_and_normalize_input(c) for c in stock_codes]

    seen = set()
    unique_codes = []
    for code in resolved:
        if not code:
            continue
        # Use normalize_stock_code to ensure '600519' and '600519.SH' are merged
        norm = normalize_stock_code(code)
        if norm not in seen:
            seen.add(norm)
            unique_codes.append(code)

    stock_codes = unique_codes

    # Limit the number of stocks in a single request to prevent DoS
    MAX_BATCH_SIZE = 50
    if len(stock_codes) > MAX_BATCH_SIZE:
        raise api_error(400, "validation_error", f"单次分析请求最多支持 {MAX_BATCH_SIZE} 只股票")

    if not stock_codes:
        raise api_error(400, "validation_error", "股票代码不能为空或仅包含空白字符")

    # Sync mode only supports single-stock analysis.
    if not request.async_mode:
        if len(stock_codes) > 1:
            raise api_error(
                400,
                "validation_error",
                "同步模式仅支持单只股票分析，请使用 async_mode=true 进行批量分析",
            )
        return _handle_sync_analysis(stock_codes[0], request, config)

    # Async mode submits one task per stock.
    return _handle_async_analysis_batch(
        stock_codes,
        request,
        config=config,
        owner_user_id=_actor_user_id(actor),
    )


def _handle_async_analysis_batch(
    stock_codes: list,
    request: AnalyzeRequest,
    *,
    config: Optional[Config] = None,
    owner_user_id: Optional[int] = None,
) -> JSONResponse:
    """
    Handle asynchronous analysis requests, including batch submission.
    """
    task_queue = get_task_queue()

    # Preserve metadata for single-stock requests. For batch requests,
    # only carry through metadata that semantically applies to the whole
    # batch, such as import/image source tracking.
    is_single = len(stock_codes) == 1
    preserve_batch_metadata = request.selection_source in {"import", "image"}

    stock_name = request.stock_name if is_single else None
    original_query = request.original_query if (is_single or preserve_batch_metadata) else None
    selection_source = request.selection_source if (is_single or preserve_batch_metadata) else None
    notify = getattr(request, "notify", True)
    skills = getattr(request, "skills", None)
    analysis_phase = request.analysis_phase
    report_language = normalize_report_language(getattr(request, "report_language", None), default="")

    submit_kwargs = dict(
        stock_codes=stock_codes,
        stock_name=stock_name,
        original_query=original_query,
        selection_source=selection_source,
        report_type=request.report_type,
        analysis_phase=analysis_phase,
        force_refresh=request.force_refresh,
        notify=notify,
    )
    if report_language:
        submit_kwargs["report_language"] = report_language
    if skills is not None:
        submit_kwargs["skills"] = skills
    if config is not None:
        submit_kwargs["config"] = config
    if owner_user_id is not None:
        submit_kwargs["owner_user_id"] = owner_user_id

    accepted_tasks, duplicate_errors = task_queue.submit_tasks_batch(**submit_kwargs)

    accepted = [
        BatchTaskAcceptedItem(
            task_id=task.task_id,
            trace_id=_get_task_trace_id(task),
            stock_code=task.stock_code,
            status="pending",
            message=f"分析任务已加入队列: {task.stock_code}",
            analysis_phase=task.analysis_phase,
        )
        for task in accepted_tasks
    ]
    duplicates = [
        BatchDuplicateTaskItem(
            stock_code=dup.stock_code,
            existing_task_id=dup.existing_task_id,
            message=str(dup),
        )
        for dup in duplicate_errors
    ]

    # 单只股票且被拒绝：保持 409 兼容性
    if len(stock_codes) == 1 and duplicates:
        dup = duplicates[0]
        error_response = DuplicateTaskErrorResponse(
            error="duplicate_task",
            message=dup.message,
            stock_code=dup.stock_code,
            existing_task_id=dup.existing_task_id,
        )
        return JSONResponse(
            status_code=409,
            content=error_response.model_dump()
        )

    # 单只股票成功：保持原有响应格式兼容性
    if len(stock_codes) == 1 and accepted:
        task_accepted = TaskAccepted(
            task_id=accepted[0].task_id,
            trace_id=accepted[0].trace_id,
            status="pending",
            message=accepted[0].message,
            analysis_phase=accepted[0].analysis_phase,
        )
        return JSONResponse(
            status_code=202,
            content=task_accepted.model_dump()
        )

    # 批量：返回汇总结果
    batch_response = BatchTaskAcceptedResponse(
        accepted=accepted,
        duplicates=duplicates,
        message=f"已提交 {len(accepted)} 个任务，{len(duplicates)} 个重复跳过",
    )
    return JSONResponse(
        status_code=202,
        content=batch_response.model_dump()
    )


def _handle_sync_analysis(
    stock_code: str,
    request: AnalyzeRequest,
    config: Optional[Config] = None,
) -> AnalysisResultResponse:
    """
    处理同步分析请求
    
    直接执行分析，等待完成后返回结果
    """
    import uuid

    from src.services.analysis_service import AnalysisService

    query_id = uuid.uuid4().hex

    try:
        service = AnalysisService()
        result = service.analyze_stock(
            stock_code=stock_code,
            report_type=request.report_type,
            force_refresh=request.force_refresh,
            query_id=query_id,
            send_notification=getattr(request, "notify", True),
            skills=getattr(request, "skills", None),
            analysis_phase=request.analysis_phase,
            report_language=getattr(request, "report_language", None),
            config=config,
        )

        if result is None:
            error_message = service.last_error or f"分析股票 {stock_code} 失败"
            raise api_error(500, "analysis_failed", error_message)

        # 构建报告结构
        report_data = result.get("report", {})
        context_snapshot, fundamental_snapshot = _load_sync_fundamental_sources(
            query_id=query_id,
            stock_code=result.get("stock_code", stock_code),
        )
        report = _build_analysis_report(
            report_data,
            query_id,
            stock_code,
            result.get("stock_name"),
            context_snapshot=context_snapshot,
            fallback_fundamental_payload=fundamental_snapshot,
        )

        return AnalysisResultResponse(
            query_id=query_id,
            trace_id=result.get("trace_id") or query_id,
            stock_code=result.get("stock_code", stock_code),
            stock_name=result.get("stock_name"),
            report=report.model_dump() if report else None,
            diagnostic_summary=result.get("diagnostic_summary"),
            created_at=datetime.now().isoformat()
        )

    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"分析失败: {e}", exc_info=True)
        raise api_error(500, "internal_error", f"分析过程发生错误: {e!s}")


# ============================================================
# POST /market-review - 触发大盘复盘
# ============================================================

@router.post(
    "/market-review",
    response_model=MarketReviewAccepted,
    status_code=202,
    responses={
        202: {"description": "大盘复盘任务已接受", "model": MarketReviewAccepted},
        409: {"description": "大盘复盘正在执行", "model": ErrorResponse},
        500: {"description": "提交失败", "model": ErrorResponse},
    },
    summary="触发大盘复盘",
    description="提交一个后台大盘复盘任务，复用 CLI 的大盘复盘运行时装配并保存报告。该人工触发入口不按交易日检查跳过；接口内部仅提供进程内/单机防重，如多实例（多 Worker/多容器）部署，需结合外部幂等机制避免重复触发。",
)
def trigger_market_review(
    request: Optional[MarketReviewRequest] = Body(None),
    config: Config = Depends(get_config_dep),
) -> MarketReviewAccepted:
    """Trigger market review from Web/API without blocking the request."""
    request = request or MarketReviewRequest()

    runtime_config = _with_request_report_language(
        config,
        getattr(request, "report_language", None),
    )

    lock_token = _try_acquire_market_review_lock(runtime_config)
    if lock_token is None:
        raise api_error(409, "duplicate_market_review", "大盘复盘正在执行中，请稍后再试。若任务已异常退出仍提示此错误，可调用 DELETE /api/v1/analysis/market-review/lock 强制解锁后重试")

    try:
        task_id = uuid.uuid4().hex
        logger.info(
            "[MarketReview] component=market_review action=submit trigger_source=api "
            "task_id=%s region=%s send_notification=%s",
            task_id,
            getattr(runtime_config, "market_review_region", "cn") or "cn",
            request.send_notification,
        )
        task_queue = get_task_queue()
        task = task_queue.submit_background_task(
            lambda: _run_market_review_background(
                request.send_notification,
                override_region=None,
                lock_token=lock_token,
                config=runtime_config,
                query_id=task_id,
                task_queue=task_queue,
            ),
            stock_code="market_review",
            stock_name="大盘复盘",
            message="大盘复盘任务已提交",
            task_id=task_id,
        )
    except Exception:
        _release_market_review_lock(lock_token)
        raise

    return MarketReviewAccepted(
        status="accepted",
        message="大盘复盘任务已提交，完成后会保存报告并按配置推送通知",
        send_notification=request.send_notification,
        task_id=task.task_id,
        trace_id=_get_task_trace_id(task),
    )


# ============================================================
# DELETE /market-review/lock - 强制释放大盘复盘锁
# ============================================================

@router.delete(
    "/market-review/lock",
    responses={
        200: {"description": "锁已成功释放"},
    },
    summary="强制释放大盘复盘锁",
    description="当大盘复盘任务异常退出但锁未被释放（重启后仍 409）时，调用此接口强制解锁。",
)
def force_release_market_review_lock(
    config: Config = Depends(get_config_dep),
) -> dict:
    """强制释放大盘复盘执行锁（紧急解锁用）。"""
    import src.core.market_review_lock as _lock_module

    lock_path = _market_review_lock_path(config)
    was_running = _lock_module._market_review_running

    # 强制重置内存标志
    with _lock_module._market_review_lock:
        _lock_module._market_review_running = False

    # 尝试解除文件锁
    try:
        import fcntl as _fcntl
        if lock_path.exists():
            handle = open(lock_path, "a+", encoding="utf-8")
            try:
                _fcntl.flock(handle.fileno(), _fcntl.LOCK_UN)
            finally:
                handle.close()
    except Exception as _flock_err:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
        logger.warning("[MarketReview] force-release flock error: %s", _flock_err, exc_info=True)

    # 清理锁文件
    if lock_path.exists():
        try:
            lock_path.unlink()
            logger.info("[MarketReview] force-release: lock file removed")
        except OSError as _unlink_err:
            logger.warning("[MarketReview] force-release: lock file removal error: %s", _unlink_err)

    logger.info(
        "[MarketReview] component=market_review action=force_release was_running=%s",
        was_running,
    )
    return {
        "status": "released",
        "was_locked": was_running,
        "message": "大盘复盘锁已强制释放，现在可以重新发起复盘任务",
    }


# ============================================================
# GET /tasks - 获取任务列表
# ============================================================

@router.get(
    "/tasks",
    response_model=TaskListResponse,
    responses={
        200: {"description": "任务列表"},
    },
    summary="获取分析任务列表",
    description="获取当前所有分析任务，可按状态筛选"
)
def get_task_list(
    status: Optional[str] = Query(
        None,
        description="筛选状态：pending, processing, completed, failed, cancel_requested, cancelled（支持逗号分隔多个）"
    ),
    limit: int = Query(20, description="返回数量限制", ge=1, le=100),
    actor=Depends(get_platform_actor_optional),
) -> TaskListResponse:
    """
    获取分析任务列表
    
    Args:
        status: 状态筛选（可选）
        limit: 返回数量限制
        
    Returns:
        TaskListResponse: 任务列表响应
    """
    task_queue = get_task_queue()

    # 获取所有任务
    all_tasks = task_queue.list_all_tasks(limit=100)
    actor_user_id = _actor_user_id(actor)
    if actor_user_id is not None:
        all_tasks = [
            task for task in all_tasks
            if _task_owner_user_id(task) == actor_user_id
        ]
    all_tasks = all_tasks[:limit]

    # 状态筛选
    if status:
        status_list = [s.strip().lower() for s in status.split(",")]
        all_tasks = [t for t in all_tasks if t.status.value in status_list]

    # 统计信息
    stats = {
        "total": len(all_tasks),
        "pending": sum(task.status == TaskStatusEnum.PENDING for task in all_tasks),
        "processing": sum(task.status == TaskStatusEnum.PROCESSING for task in all_tasks),
    }

    # 转换为 Schema
    task_infos = [
        TaskInfo(
            task_id=t.task_id,
            trace_id=_get_task_trace_id(t),
            stock_code=t.stock_code,
            stock_name=t.stock_name,
            status=t.status.value,
            progress=t.progress,
            message=t.message,
            report_type=t.report_type,
            created_at=t.created_at.isoformat(),
            started_at=t.started_at.isoformat() if t.started_at else None,
            completed_at=t.completed_at.isoformat() if t.completed_at else None,
            error=t.error,
            original_query=t.original_query,
            selection_source=t.selection_source,
            analysis_phase=t.analysis_phase,
            skills=getattr(t, "skills", None),
        )
        for t in all_tasks
    ]

    return TaskListResponse(
        total=stats["total"],
        pending=stats["pending"],
        processing=stats["processing"],
        tasks=task_infos,
    )


# ============================================================
# GET /tasks/stream - SSE 实时推送
# ============================================================

@router.get(
    "/tasks/stream",
    responses={
        200: {"description": "SSE 事件流", "content": {"text/event-stream": {}}},
    },
    summary="任务状态 SSE 流",
    description="通过 Server-Sent Events 实时推送任务状态变化"
)
async def task_stream(actor=Depends(get_platform_actor_optional)):
    """
    SSE 任务状态流
    
    事件类型：
    - connected: 连接成功
    - task_created: 新任务创建
    - task_started: 任务开始执行
    - task_progress: 任务阶段进度更新
    - task_completed: 任务完成
    - task_failed: 任务失败
    - heartbeat: 心跳（每 5 秒）
    
    Returns:
        StreamingResponse: SSE 事件流
    """
    actor_user_id = _actor_user_id(actor)

    async def event_generator():
        task_queue = get_task_queue()
        event_queue: asyncio.Queue = asyncio.Queue()
        subscribed = False

        # 初始化（下发 connected、补发进行中任务、订阅事件）必须包在 try 内：
        # 一旦这里抛错，连接会在 connected 之后立即断开，而客户端看到 connected
        # 会认为“连上过”，若再叠加“连上即断”的重连策略就会形成紧凑重连环。
        # 因此统一兜底为「记录日志 + 规范收尾」，绝不静默崩溃。
        try:
            # 发送连接成功事件
            yield _format_sse_event("connected", {"message": "Connected to task stream"})

            # 发送当前进行中的任务
            pending_tasks = task_queue.list_pending_tasks()
            for task in pending_tasks:
                if not _task_is_visible_to_actor(task, actor_user_id):
                    continue
                yield _format_sse_event("task_created", task.to_dict())

            # 订阅任务事件
            task_queue.subscribe(event_queue)
            subscribed = True

            while True:
                try:
                    # 等待事件，超时发送心跳（5s）。
                    # 缩短到 5s 以应对各种代理（Nginx/SLB）默认闲置连接超时（往往是15s或更短）的情形
                    # 确保代理层或浏览器在检测到无字节传输之前就能收到心跳，避免触发 ERR_INCOMPLETE_CHUNKED_ENCODING。
                    event = await asyncio.wait_for(event_queue.get(), timeout=5)
                    if actor_user_id is not None:
                        payload = event.get("data") if isinstance(event, dict) else None
                        if not isinstance(payload, dict) or payload.get("owner_user_id") != actor_user_id:
                            continue
                    # 单个事件序列化失败不应拖垮整条长连接：记录后跳过，保持连接存活。
                    try:
                        frame = _format_sse_event(event["type"], event["data"])
                    except Exception:
                        logger.warning(
                            "跳过无法序列化的 SSE 事件: type=%s",
                            event.get("type") if isinstance(event, dict) else "?",
                            exc_info=True,
                        )
                        continue
                    yield frame
                except asyncio.TimeoutError:
                    # 心跳
                    yield _format_sse_event("heartbeat", {
                        "timestamp": datetime.now().isoformat()
                    })
        except asyncio.CancelledError:
            logger.debug("SSE client disconnected, cancelling event generator")
            raise
        except Exception:
            logger.exception("SSE 任务流异常，主动结束该连接")
            try:
                yield _format_sse_event("error", {"message": "任务流异常，请刷新重试"})
            except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
                logger.debug("SSE 任务流异常收尾时无法下发 error 帧（客户端可能已断开）")
        finally:
            if subscribed:
                task_queue.unsubscribe(event_queue)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",  # 禁用 Nginx 缓冲
        }
    )


def _format_sse_event(event_type: str, data: Dict[str, Any]) -> str:
    """
    格式化 SSE 事件
    
    Args:
        event_type: 事件类型
        data: 事件数据
        
    Returns:
        SSE 格式字符串
    """
    if event_type == "heartbeat":
        return ": heartbeat\n\n"
    return f"event: {event_type}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _load_history_run_flow_by_query_id(
    query_id: str,
    *,
    code: Optional[str] = None,
    report_type: Optional[str] = None,
    fail_open: bool = False,
) -> Optional[RunFlowSnapshot]:
    try:
        from src.services.history_service import HistoryService
        from src.storage import DatabaseManager

        service = HistoryService(DatabaseManager.get_instance())
        return service.resolve_and_get_run_flow(
            query_id,
            code=code,
            report_type=report_type,
        )
    except Exception as e:
        if fail_open:
            logger.debug(
                "load history run-flow failed, falling back to task skeleton: query_id=%s err=%s",
                query_id,
                e,
            )
            return None
        raise


@router.get(
    "/tasks/{task_id}/flow",
    response_model=RunFlowSnapshot,
    responses={
        200: {"description": "任务运行流快照"},
        404: {"description": "任务不存在", "model": ErrorResponse},
        500: {"description": "服务器错误", "model": ErrorResponse},
    },
    summary="获取分析任务运行流",
    description="根据 task_id 查询任务数据流/信息流快照；活跃任务缺少诊断时返回骨架流。",
)
def get_task_run_flow(
    task_id: str,
    actor=Depends(get_platform_actor_optional),
) -> RunFlowSnapshot:
    """
    查询分析任务运行流。

    Active tasks are served from the in-memory task queue. Completed tasks try
    to hydrate from persisted history diagnostics using the same task_id/query_id.
    """
    task_queue = get_task_queue()
    task = task_queue.get_task(task_id)
    actor_user_id = _actor_user_id(actor)

    if task:
        if not _task_is_visible_to_actor(task, actor_user_id):
            raise api_error(404, "not_found", f"任务 {task_id} 不存在或已过期")
        if task.status == TaskStatusEnum.COMPLETED:
            task_report_type = _history_report_type_for_task_flow(
                getattr(task, "report_type", None)
            )
            task_stock_code = _safe_task_flow_text(getattr(task, "stock_code", None), max_length=32)
            if task_report_type == "market_review":
                task_stock_code = "MARKET"
            history_snapshot = _load_history_run_flow_by_query_id(
                task_id,
                code=task_stock_code,
                report_type=task_report_type,
                fail_open=True,
            )
            if history_snapshot is not None:
                return history_snapshot
        return build_task_run_flow_snapshot(task)

    if actor_user_id is not None:
        raise api_error(404, "not_found", f"任务 {task_id} 不存在或已过期")

    try:
        history_snapshot = _load_history_run_flow_by_query_id(task_id)
        if history_snapshot is not None:
            return history_snapshot
    except Exception as e:
        logger.error(f"查询任务运行流失败: {e}", exc_info=True)
        raise api_error(500, "internal_error", f"查询任务运行流失败: {e!s}")

    raise api_error(404, "not_found", f"任务 {task_id} 不存在或已过期")


def _safe_task_flow_text(value: Any, *, max_length: int) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    return text[:max_length]


def _history_report_type_for_task_flow(value: Any) -> Optional[str]:
    text = _safe_task_flow_text(value, max_length=64)
    if text is None:
        return None
    normalized = text.lower().strip().replace("-", "_")
    aliases = {
        "detailed": "full",
        "simple": "simple",
        "full": "full",
        "brief": "brief",
        "market": "market_review",
        "market_review": "market_review",
    }
    return aliases.get(normalized, normalized)


def _datetime_to_iso(value: Any) -> Optional[str]:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, str) and value.strip():
        return value
    return None


def _extract_report_created_at(payload: Dict[str, Any]) -> Optional[str]:
    report = payload.get("report")
    if not isinstance(report, dict):
        return None

    meta = report.get("meta")
    if not isinstance(meta, dict):
        return None

    return _datetime_to_iso(meta.get("created_at"))


def _display_stock_code_from_index(stock_code: Any) -> str:
    code = str(stock_code or "").strip()
    if not code:
        return code
    return resolve_index_stock_code(code) or code


def _display_market_phase_summary(stock_code: Any, context_snapshot: Any) -> Any:
    return rebuild_market_phase_summary_for_stock_code(
        _display_stock_code_from_index(stock_code),
        context_snapshot,
    )


def _prepare_report_for_task_enrichment(
    report_data: Dict[str, Any],
    created_at: Optional[str],
) -> Dict[str, Any]:
    enriched_report = dict(report_data)
    meta = dict(enriched_report.get("meta") or {})
    if created_at and not _datetime_to_iso(meta.get("created_at")):
        meta["created_at"] = created_at
    enriched_report["meta"] = meta
    return enriched_report


def _first_non_empty_report_value(*values: Any) -> Any:
    for value in values:
        if value is None:
            continue
        if isinstance(value, str) and not value.strip():
            continue
        return value
    return None


def _ensure_report_action_fields(report_data: Dict[str, Any]) -> Dict[str, Any]:
    enriched_report = dict(report_data)
    meta = dict(enriched_report.get("meta") or {})
    summary = dict(enriched_report.get("summary") or {})
    details = enriched_report.get("details") if isinstance(enriched_report.get("details"), dict) else {}
    raw_result = details.get("raw_result") if isinstance(details.get("raw_result"), dict) else {}
    report_language = normalize_report_language(
        meta.get("report_language") or raw_result.get("report_language")
    )
    action_fields = build_action_fields(
        operation_advice=raw_result.get("operation_advice") or summary.get("operation_advice"),
        explicit_action=raw_result.get("action") or summary.get("action"),
        report_type=meta.get("report_type"),
        report_language=report_language,
        sentiment_score=_first_non_empty_report_value(
            summary.get("sentiment_score"),
            raw_result.get("sentiment_score"),
        ),
        guardrail_reason=extract_guardrail_reason(raw_result),
        align_with_score=True,
    )
    summary["action"] = action_fields["action"]
    summary["action_label"] = action_fields["action_label"]
    enriched_report["summary"] = summary
    return enriched_report


def _build_task_analysis_result(task: Any) -> AnalysisResultResponse:
    """
    Normalize an in-memory completed task result to the public API contract.

    Older AnalysisService payloads contain stock_code/stock_name/report only.
    The status endpoint owns the task metadata, so it can supply the missing
    response fields without waiting for the database fallback path.
    """
    payload = dict(task.result)
    if not payload.get("query_id"):
        payload["query_id"] = task.task_id
    if not payload.get("trace_id"):
        payload["trace_id"] = _get_task_trace_id(task) or task.task_id
    if not payload.get("stock_code"):
        payload["stock_code"] = task.stock_code
    display_stock_code = _display_stock_code_from_index(payload.get("stock_code"))
    if display_stock_code:
        payload["stock_code"] = display_stock_code

    if not payload.get("stock_name") and getattr(task, "stock_name", None):
        payload["stock_name"] = task.stock_name

    if not payload.get("created_at"):
        payload["created_at"] = (
            _extract_report_created_at(payload)
            or _datetime_to_iso(getattr(task, "created_at", None))
            or _datetime_to_iso(getattr(task, "completed_at", None))
            or datetime.now().isoformat()
        )

    report_data = payload.get("report")
    stock_code = payload.get("stock_code")
    query_id = payload.get("query_id")
    report_enriched = False

    if isinstance(report_data, dict) and stock_code and query_id:
        context_snapshot, fundamental_snapshot = _load_sync_fundamental_sources(
            query_id=query_id,
            stock_code=stock_code,
        )
        if context_snapshot is not None or fundamental_snapshot is not None:
            try:
                report = _build_analysis_report(
                    _prepare_report_for_task_enrichment(
                        report_data,
                        payload.get("created_at"),
                    ),
                    query_id,
                    stock_code,
                    payload.get("stock_name") or getattr(task, "stock_name", None),
                    context_snapshot=context_snapshot,
                    fallback_fundamental_payload=fundamental_snapshot,
                )
                payload["report"] = report.model_dump()
                report_enriched = True
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
                logger.debug(
                    "enrich in-memory task report failed (fail-open): task_id=%s err=%s",
                    getattr(task, "task_id", None),
                    e,
                )

    if not report_enriched and isinstance(report_data, dict):
        meta = report_data.get("meta")
        if isinstance(meta, dict) and display_stock_code:
            raw_meta_code = meta.get("stock_code") or getattr(task, "stock_code", None)
            meta["stock_code"] = display_stock_code
            meta["market_phase_summary"] = _display_market_phase_summary(
                raw_meta_code,
                {"market_phase_summary": meta.get("market_phase_summary")},
            )
        payload["report"] = _ensure_report_action_fields(report_data)

    return AnalysisResultResponse.model_validate(payload)


# ============================================================
# GET /status/{task_id} - 查询单个任务状态
# ============================================================

@router.get(
    "/status/{task_id}",
    response_model=TaskStatus,
    responses={
        200: {"description": "任务状态"},
        404: {"description": "任务不存在", "model": ErrorResponse},
    },
    summary="查询分析任务状态",
    description="根据 task_id 查询单个任务的状态"
)
def get_analysis_status(
    task_id: str,
    actor=Depends(get_platform_actor_optional),
) -> TaskStatus:
    """
    查询分析任务状态
    
    优先从任务队列查询，如果不存在则从数据库查询历史记录
    
    Args:
        task_id: 任务 ID
        
    Returns:
        TaskStatus: 任务状态信息
        
    Raises:
        HTTPException: 404 - 任务不存在
    """
    # 1. 先从任务队列查询
    task_queue = get_task_queue()
    task = task_queue.get_task(task_id)
    actor_user_id = _actor_user_id(actor)

    if task:
        if not _task_is_visible_to_actor(task, actor_user_id):
            raise api_error(404, "not_found", f"任务 {task_id} 不存在或已过期")
        result: Optional[AnalysisResultResponse] = None
        market_review_report = None
        market_review_payload = None

        if task.status == TaskStatusEnum.COMPLETED and isinstance(task.result, dict):
            if task.stock_code == "market_review":
                report_text = task.result.get("result")
                if isinstance(report_text, str) and report_text.strip():
                    market_review_report = report_text
                payload = task.result.get("market_review_payload")
                if isinstance(payload, dict):
                    market_review_payload = payload
            else:
                try:
                    result = _build_task_analysis_result(task)
                except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
                    logger.warning(
                        "解析任务结果失败，回退为空返回: task_id=%s",
                        task.task_id,
                    )

        return TaskStatus(
            task_id=task.task_id,
            trace_id=_get_task_trace_id(task),
            status=task.status.value,
            progress=task.progress,
            result=result,
            market_review_report=market_review_report,
            market_review_payload=market_review_payload,
            error=task.error,
            stock_name=task.stock_name,
            original_query=task.original_query,
            selection_source=task.selection_source,
            analysis_phase=task.analysis_phase,
            skills=getattr(task, "skills", None),
        )

    if actor_user_id is not None:
        raise api_error(404, "not_found", f"任务 {task_id} 不存在或已过期")

    # 2. 从数据库查询已完成的记录
    try:
        from src.storage import DatabaseManager
        db = DatabaseManager.get_instance()
        records = db.get_analysis_history(query_id=task_id, limit=1)

        if records:
            record = records[0]
            raw_result = parse_json_field(record.raw_result)
            if getattr(record, "report_type", None) == "market_review":
                market_review_report = None
                context_snapshot = parse_json_field(getattr(record, "context_snapshot", None))
                market_review_payload = None
                if isinstance(context_snapshot, dict):
                    payload = context_snapshot.get("market_review_payload")
                    if isinstance(payload, dict):
                        market_review_payload = payload
                if isinstance(raw_result, dict):
                    report_text = raw_result.get("raw_response") or raw_result.get("market_review_report")
                    if isinstance(report_text, str) and report_text.strip():
                        market_review_report = report_text
                if not market_review_report and record.news_content:
                    market_review_report = record.news_content

                return TaskStatus(
                    task_id=task_id,
                    trace_id=task_id,
                    status="completed",
                    progress=100,
                    result=None,
                    market_review_report=market_review_report,
                    market_review_payload=market_review_payload,
                    error=None,
                    stock_name=record.name,
                )

            model_used = normalize_model_used(
                (raw_result or {}).get("model_used") if isinstance(raw_result, dict) else None
            )
            report_language = normalize_report_language(
                (raw_result or {}).get("report_language") if isinstance(raw_result, dict) else None
            )
            stock_name = get_localized_stock_name(record.name, record.code, report_language)
            display_stock_code = _display_stock_code_from_index(record.code)

            # Extract current_price / change_pct from context_snapshot
            skills = None
            context_snapshot = parse_json_field(getattr(record, 'context_snapshot', None))
            analysis_context_pack_overview = extract_analysis_context_pack_overview(context_snapshot)
            market_phase_summary = _display_market_phase_summary(record.code, context_snapshot)
            api_context_snapshot = sanitize_context_snapshot_for_api(context_snapshot)
            if context_snapshot and isinstance(context_snapshot, dict):
                raw_skills = context_snapshot.get("skills")
                if isinstance(raw_skills, list):
                    skills = [str(skill) for skill in raw_skills]
            realtime_fields = extract_realtime_detail_fields(context_snapshot)
            current_price = realtime_fields.get("current_price")
            change_pct = realtime_fields.get("change_pct")
            fallback_fundamental = db.get_latest_fundamental_snapshot(
                query_id=task_id,
                code=record.code,
            )
            extracted_fundamental = extract_fundamental_detail_fields(
                context_snapshot=context_snapshot,
                fallback_fundamental_payload=fallback_fundamental,
            )
            extracted_boards = extract_board_detail_fields(
                context_snapshot=context_snapshot,
                fallback_fundamental_payload=fallback_fundamental,
            )
            has_board_details = (
                bool(extracted_boards.get("belong_boards"))
                or extracted_boards.get("sector_rankings") is not None
                or extracted_boards.get("concept_rankings") is not None
            )
            details = None
            if any(extracted_fundamental.values()) or has_board_details or context_snapshot is not None or analysis_context_pack_overview is not None:
                details = ReportDetails(
                    news_content=getattr(record, "news_content", None),
                    raw_result=raw_result,
                    context_snapshot=api_context_snapshot,
                    analysis_context_pack_overview=analysis_context_pack_overview,
                    financial_report=extracted_fundamental.get("financial_report"),
                    dividend_metrics=extracted_fundamental.get("dividend_metrics"),
                    belong_boards=extracted_boards.get("belong_boards"),
                    sector_rankings=extracted_boards.get("sector_rankings"),
                    concept_rankings=extracted_boards.get("concept_rankings"),
                )

            raw_dict = raw_result if isinstance(raw_result, dict) else {}
            comprehensive_analysis = raw_dict.get("comprehensive_analysis")
            if comprehensive_analysis is None and isinstance(context_snapshot, dict):
                enhanced_context = context_snapshot.get("enhanced_context")
                if isinstance(enhanced_context, dict):
                    comprehensive_analysis = enhanced_context.get("comprehensive_analysis")
            action_fields = build_action_fields(
                operation_advice=raw_dict.get("operation_advice") or record.operation_advice,
                explicit_action=raw_dict.get("action"),
                report_type=getattr(record, 'report_type', None),
                report_language=report_language,
                sentiment_score=record.sentiment_score if record.sentiment_score is not None else raw_dict.get("sentiment_score"),
                guardrail_reason=extract_guardrail_reason(raw_dict),
                align_with_score=True,
            )

            # Build report from DB record so completed tasks return real data
            report_dict = AnalysisReport(
                meta=ReportMeta(
                    id=record.id,
                    query_id=task_id,
                    stock_code=display_stock_code,
                    stock_name=stock_name,
                    report_type=getattr(record, 'report_type', None),
                    report_language=report_language,
                    created_at=record.created_at.isoformat() if record.created_at else None,
                    model_used=model_used,
                    current_price=current_price,
                    change_pct=change_pct,
                    market_phase_summary=market_phase_summary,
                ),
                summary=ReportSummary(
                    sentiment_score=record.sentiment_score,
                    operation_advice=record.operation_advice,
                    action=action_fields["action"],
                    action_label=action_fields["action_label"],
                    trend_prediction=record.trend_prediction,
                    analysis_summary=record.analysis_summary,
                ),
                strategy=_build_report_strategy(
                    {
                        "ideal_buy": getattr(record, 'ideal_buy', None),
                        "secondary_buy": getattr(record, 'secondary_buy', None),
                        "stop_loss": getattr(record, 'stop_loss', None),
                        "take_profit": getattr(record, 'take_profit', None),
                    },
                    current_price=current_price,
                    fallback_sources=[raw_dict, context_snapshot],
                ),
                comprehensive_analysis=comprehensive_analysis,
                details=details,
            ).model_dump()
            return TaskStatus(
                task_id=task_id,
                trace_id=task_id,
                status="completed",
                progress=100,
                result=AnalysisResultResponse(
                    query_id=task_id,
                    trace_id=task_id,
                    stock_code=display_stock_code,
                    stock_name=stock_name,
                    report=report_dict,
                    diagnostic_summary=build_run_diagnostic_summary(
                        context_snapshot=context_snapshot,
                        raw_result=raw_result,
                        report_saved=True,
                        query_id=task_id,
                        stock_code=display_stock_code,
                    ),
                    created_at=record.created_at.isoformat() if record.created_at else datetime.now().isoformat()
                ),
                error=None,
                skills=skills,
            )

    except Exception as e:
        logger.error(f"查询任务状态失败: {e}", exc_info=True)
        raise api_error(500, "internal_error", f"查询任务状态失败: {e!s}")

    # 3. 任务不存在
    raise api_error(404, "not_found", f"任务 {task_id} 不存在或已过期")


# ============================================================
# POST /cancel/{task_id} - 取消分析任务
# ============================================================

@router.post(
    "/cancel/{task_id}",
    response_model=CancelTaskResponse,
    responses={
        200: {"description": "任务取消成功或已被取消"},
        404: {"description": "任务不存在"},
    },
    summary="取消分析任务",
    description="取消一个正在进行中的分析任务"
)
def cancel_task(
    task_id: str,
    actor=Depends(get_platform_actor_optional),
) -> CancelTaskResponse:
    """
    取消指定的分析任务
    
    Args:
        task_id: 任务 ID
        
    Returns:
        CancelTaskResponse: 取消结果
    """
    task_queue = get_task_queue()
    task = task_queue.get_task(task_id)
    actor_user_id = _actor_user_id(actor)

    if not task:
        raise api_error(404, "not_found", "任务不存在")
    if not _task_is_visible_to_actor(task, actor_user_id):
        raise api_error(404, "not_found", "任务不存在")

    # 如果任务已经处于结束状态，直接返回当前状态
    if task.status in (TaskStatusEnum.COMPLETED, TaskStatusEnum.FAILED, TaskStatusEnum.CANCELLED):
        return CancelTaskResponse(
            task_id=task_id,
            status=task.status.value,
            message=f"任务状态为 {task.status.value}，无需取消"
        )

    # 执行取消
    success = task_queue.cancel_task(task_id)
    if success:
        return CancelTaskResponse(
            task_id=task_id,
            status="cancelled",
            message="任务已成功取消"
        )
    else:
        # 并发导致状态改变而无法取消
        current_task = task_queue.get_task(task_id)
        current_status = current_task.status.value if current_task else "unknown"
        return CancelTaskResponse(
            task_id=task_id,
            status=current_status,
            message="任务无法被取消，可能刚好已完成或失败"
        )


# ============================================================
# 辅助函数
# ============================================================

def _load_sync_fundamental_sources(
    query_id: str,
    stock_code: str,
) -> tuple[Optional[Any], Optional[Dict[str, Any]]]:
    """
    Load context_snapshot and fallback fundamental snapshot for sync analyze response.
    """
    try:
        from src.storage import DatabaseManager

        db = DatabaseManager.get_instance()
        records = db.get_analysis_history(query_id=query_id, code=stock_code, limit=1)
        context_snapshot = None
        if records:
            context_snapshot = parse_json_field(getattr(records[0], "context_snapshot", None))

        fallback_fundamental = db.get_latest_fundamental_snapshot(
            query_id=query_id,
            code=stock_code,
        )
        return context_snapshot, fallback_fundamental
    except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
        logger.debug(
            "load sync fundamental sources failed (fail-open): query_id=%s stock_code=%s err=%s",
            query_id,
            stock_code,
            e,
        )
        return None, None


def _build_report_strategy(
    strategy_data: Optional[Dict[str, Any]],
    *,
    current_price: Any = None,
    fallback_sources: Optional[list[Any]] = None,
) -> ReportStrategy:
    """构造策略点位，模型值优先，缺失时用趋势/ATR/支撑压力补齐。"""
    values = resolve_sniper_point_values(
        strategy_data,
        fallback_sources=fallback_sources,
        current_price=current_price,
    )
    return ReportStrategy(**values)


def _build_analysis_report(
        report_data: Dict[str, Any],
        query_id: str,
        stock_code: str,
        stock_name: Optional[str] = None,
        context_snapshot: Optional[Any] = None,
        fallback_fundamental_payload: Optional[Dict[str, Any]] = None,
) -> AnalysisReport:
    """
    构建符合 API 规范的分析报告
    
    Args:
        report_data: 原始报告数据
        query_id: 查询 ID
        stock_code: 股票代码
        stock_name: 股票名称
        context_snapshot: 上下文快照（可选）
        fallback_fundamental_payload: 基本面快照 payload（可选）
        
    Returns:
        AnalysisReport: 结构化的分析报告
    """
    meta_data = report_data.get("meta", {})
    summary_data = report_data.get("summary", {})
    strategy_data = report_data.get("strategy", {})
    details_data = report_data.get("details", {})
    report_language = normalize_report_language(
        meta_data.get("report_language")
        or (context_snapshot or {}).get("report_language")
        or getattr(get_config(), "report_language", "zh")
    )
    display_stock_code = _display_stock_code_from_index(meta_data.get("stock_code", stock_code))
    localized_stock_name = get_localized_stock_name(
        meta_data.get("stock_name", stock_name),
        display_stock_code,
        report_language,
    )
    realtime_fields = extract_realtime_detail_fields(context_snapshot)
    current_price = meta_data.get("current_price")
    if current_price is None:
        current_price = realtime_fields.get("current_price")
    change_pct = meta_data.get("change_pct")
    if change_pct is None:
        change_pct = realtime_fields.get("change_pct")
    raw_stock_code = meta_data.get("stock_code", stock_code)
    market_phase_summary = _display_market_phase_summary(raw_stock_code, context_snapshot)
    if market_phase_summary is None:
        meta_phase_summary = meta_data.get("market_phase_summary")
        if meta_phase_summary is not None:
            market_phase_summary = _display_market_phase_summary(
                raw_stock_code,
                {"market_phase_summary": meta_phase_summary},
            )

    meta = ReportMeta(
        query_id=meta_data.get("query_id", query_id),
        stock_code=display_stock_code,
        stock_name=localized_stock_name,
        report_type=meta_data.get("report_type", "detailed"),
        report_language=report_language,
        created_at=meta_data.get("created_at", datetime.now().isoformat()),
        current_price=current_price,
        change_pct=change_pct,
        model_used=normalize_model_used(meta_data.get("model_used")),
        market_phase_summary=market_phase_summary,
    )

    raw_result_data = details_data.get("raw_result") if isinstance(details_data.get("raw_result"), dict) else {}
    action_fields = build_action_fields(
        operation_advice=(
            raw_result_data.get("operation_advice")
            or details_data.get("operation_advice")
            or summary_data.get("operation_advice")
        ),
        explicit_action=raw_result_data.get("action") or details_data.get("action") or summary_data.get("action"),
        report_type=meta.report_type,
        report_language=report_language,
        sentiment_score=_first_non_empty_report_value(
            summary_data.get("sentiment_score"),
            raw_result_data.get("sentiment_score"),
            details_data.get("sentiment_score"),
        ),
        guardrail_reason=extract_guardrail_reason(raw_result_data),
        align_with_score=True,
    )

    summary = ReportSummary(
        analysis_summary=summary_data.get("analysis_summary"),
        operation_advice=summary_data.get("operation_advice"),
        action=action_fields["action"],
        action_label=action_fields["action_label"],
        trend_prediction=summary_data.get("trend_prediction"),
        sentiment_score=summary_data.get("sentiment_score"),
        sentiment_label=summary_data.get("sentiment_label")
    )

    strategy = _build_report_strategy(
        strategy_data,
        current_price=current_price,
        fallback_sources=[raw_result_data, details_data, context_snapshot],
    )

    extracted_fundamental = extract_fundamental_detail_fields(
        context_snapshot=context_snapshot,
        fallback_fundamental_payload=fallback_fundamental_payload,
    )
    extracted_boards = extract_board_detail_fields(
        context_snapshot=context_snapshot,
        fallback_fundamental_payload=fallback_fundamental_payload,
    )
    analysis_context_pack_overview = extract_analysis_context_pack_overview(context_snapshot)
    api_context_snapshot = sanitize_context_snapshot_for_api(context_snapshot)
    details = None
    has_board_details = (
        bool(extracted_boards.get("belong_boards"))
        or extracted_boards.get("sector_rankings") is not None
        or extracted_boards.get("concept_rankings") is not None
    )
    if details_data or any(extracted_fundamental.values()) or has_board_details or context_snapshot is not None or analysis_context_pack_overview is not None:
        details = ReportDetails(
            news_content=details_data.get("news_summary") or details_data.get("news_content"),
            raw_result=details_data,
            context_snapshot=api_context_snapshot,
            analysis_context_pack_overview=analysis_context_pack_overview,
            financial_report=extracted_fundamental.get("financial_report"),
            dividend_metrics=extracted_fundamental.get("dividend_metrics"),
            belong_boards=extracted_boards.get("belong_boards"),
            sector_rankings=extracted_boards.get("sector_rankings"),
            concept_rankings=extracted_boards.get("concept_rankings"),
        )

    return AnalysisReport(
        meta=meta,
        summary=summary,
        strategy=strategy,
        comprehensive_analysis=report_data.get("comprehensive_analysis"),
        details=details
    )




def _is_kronos_dependency_missing(error: str) -> bool:
    """判断错误是否由 Kronos 依赖缺失（未安装 requirements-ml）引起。"""
    if not error:
        return False
    markers = ("requirements-ml", "依赖未满足", "Kronos 服务未安装", "ModuleNotFoundError", "No module named 'torch'")
    return any(m in error for m in markers)


def _ensure_display_recorded(stock_code: str, item: Dict[str, Any]) -> None:
    """展示即落库（P0f）：兜底展示的四价若台账没有，就补一条带 provenance 的记录。

    夜间全量生成本应已写台账；这里覆盖「文件由小样本/手工跑产生」或「台账写入失败」
    造成的缺口，保证页面上出现过的预测次日都能被核对。任何失败都静默，不影响展示。
    """
    try:
        from src.services.kronos.next_day_ledger import (
            _anchor_is_unfinished,
            forecast_for_day,
            record_forecast,
        )

        anchor = str(item.get("as_of_date") or "")[:10]
        target = str(item.get("target_date") or "")[:10]
        if not anchor or not target or _anchor_is_unfinished(anchor, "cn"):
            return
        if forecast_for_day(stock_code, target):
            return
        open_px = item.get("open")
        high_px = item.get("high")
        low_px = item.get("low")
        close_px = item.get("close")
        record_forecast(
            stock_code=stock_code,
            stock_name=item.get("name") or None,
            as_of_date=anchor,
            target_date=target,
            summary={
                "last_close": item.get("prev_close"),
                "next_day_open": open_px,
                "next_day_high": high_px,
                "next_day_low": low_px,
                "next_day_close": close_px,
                # 与展示值同源：不让台账按收缩系数反推一个从未存在过的原始价。
                "next_day_raw_open": open_px,
                "next_day_raw_high": high_px,
                "next_day_raw_low": low_px,
                "next_day_raw_close": close_px,
                "next_day_model_raw_close": item.get("model_raw_close"),
                "next_day_band_mode": item.get("band_mode"),
                "next_day_band_width_pre_pct": item.get("band_width_pre_pct"),
            },
            market="cn",
            engine_tier=str(item.get("source") or "engine"),
            verify_on_record=False,
            model_version=str(item.get("source") or "engine"),
            source_path="fourprice-file-fallback",
        )
    except Exception as exc:  # noqa: BLE001 - 落库失败不影响展示
        logger.debug("[forecast] 展示四价补写台账失败 %s: %s", stock_code, exc)


def _today_prediction_for(stock_code: str) -> Optional[Dict[str, Any]]:
    """本交易日（今天）的预测四价：上一交易日**收盘后**已生成的那份。

    背景（2026-10-28）：盘中锚点未收盘时，``dataFreshness.anchorUnfinishedToday`` 会硬性
    拦截「下一交易日预测」，前端改展示「今天该有的四价」。此前这一份只能来自评分快照
    （``jiayiScoreItem.prediction``），而**从未分析过的个股没有评分快照**——于是打开个股页
    只看到「今日尚未收盘，下一交易日预测将在收盘后生成」，四价全空。

    这里把同源、且同样在上一交易日收盘后写入的两种产物作为兜底：
      · 全量四价文件（夜间全量跑，覆盖全部 A 股；目标日=今天才算数）；
      · 次日预测台账（``next_day_forecasts``，目标日=今天）。
    两者都只在「目标日 == 今天」时采用，**不做任何外推**；都取不到时返回 None。
    """
    raw = str(stock_code or "").strip().upper()
    if not raw:
        return None
    try:
        from zoneinfo import ZoneInfo

        today = datetime.now(ZoneInfo("Asia/Shanghai")).date().isoformat()
    except Exception:  # noqa: BLE001 - 缺 tzdata 时退回本地时间（与台账写入口径一致）
        today = datetime.now().date().isoformat()

    bare = raw
    for suffix in (".SH", ".SZ", ".BJ", ".SS"):
        if bare.endswith(suffix):
            bare = bare[: -len(suffix)]
            break
    if len(bare) == 8 and bare[:2] in ("SH", "SZ", "BJ"):
        bare = bare[2:]

    # 1) 全量四价文件（覆盖全部 A 股，夜间生成，展示口径与详情页引擎档一致）
    try:
        from src.services.quant.next_day_four_price_all import load_all

        item = (load_all() or {}).get(bare)
        if item and str(item.get("target_date") or "")[:10] == today:
            prices = [item.get(k) for k in ("open", "high", "low", "close")]
            if all(isinstance(v, (int, float)) and v == v and v > 0 for v in prices):
                _ensure_display_recorded(bare, item)
                return {
                    "open": item.get("open"),
                    "high": item.get("high"),
                    "low": item.get("low"),
                    "close": item.get("close"),
                    "prev_close": item.get("prev_close"),
                    "target_date": today,
                    "as_of_date": item.get("as_of_date"),
                    "source": item.get("source") or "engine",
                    # L3/L4 追加字段：四价结构不变，区间/概率/强弱作为旁路读数，
                    # 缺失时为 None，不影响旧客户端。
                    "range_low": item.get("range_low"),
                    "range_high": item.get("range_high"),
                    "range_level": item.get("range_level"),
                    "prob_up": item.get("prob_up"),
                    "prob_raw": item.get("prob_raw"),
                    "rel_strength_pct": item.get("rel_strength_pct"),
                    "rel_strength_rank": item.get("rel_strength_rank"),
                    "rel_strength_band": item.get("rel_strength_band"),
                    "rel_strength_n": item.get("rel_strength_n"),
                }
    except Exception as exc:  # noqa: BLE001 - 兜底失败不影响主预测
        logger.debug("[forecast] 今日预测（全量文件）不可用 %s: %s", bare, exc)

    # 2) 次日预测台账（写入时序更严格：含 anchor_close 与预测时间）
    try:
        from src.services.kronos.next_day_ledger import forecast_for_day

        row = forecast_for_day(raw, today)
        if row:
            return {
                "open": row.get("open"),
                "high": row.get("high"),
                "low": row.get("low"),
                "close": row.get("close"),
                "prev_close": row.get("prev_close"),
                "target_date": today,
                "as_of_date": row.get("as_of_date"),
                "source": row.get("source") or "engine",
                # 台账行同样只追加旁路读数（range 为 L3 覆盖率口径）。
                "range_low": row.get("range_low"),
                "range_high": row.get("range_high"),
                "range_level": row.get("range_level"),
                "prob_up": row.get("prob_up"),
                "prob_raw": row.get("prob_raw"),
            }
    except Exception as exc:  # noqa: BLE001 - 兜底失败不影响主预测
        logger.debug("[forecast] 今日预测（台账）不可用 %s: %s", bare, exc)
    return None


# Forecast executor deadline; kept at module scope so timeout/capacity behavior is testable.
_FORECAST_TIMEOUT_S = 240

# AI 综合趋势判定：总时限（含多模型回退与重试）。必须在工作线程执行，
# 否则 LLM 网关异常（如 403 遍历全部模型）会阻塞事件循环拖垮健康检查。
# 25s 足够正常调用（秒级返回）；LLM 网关不稳时快速降级，避免拖长 forecast 响应。
_AI_JUDGMENT_TIMEOUT_S = 25

# 次日「方向 / 上涨概率 / 动作」是否进入 AI 综合趋势判定的核心结论与涨跌驱动力。
# 2026-10-07 置 False：1 日回测（100 只 / 792 条）显示 next_day_prob_up 与实际上涨几乎零相关
# （r ≈ -0.02）、next_day_direction 标签甚至反向，故不再作为交易建议对外表述。
# 采用开关而非删除以保留回滚能力；置 True 即可恢复原「{action_label}。{action_reason}。」
# 结论结构与「Kronos 下一交易日方向X」「上涨概率 X%」两项驱动力。
ENABLE_NEXT_DAY_TRADING_SEMANTICS_IN_JUDGMENT = False

# 引擎 v3.x「评分 / 动作 / 方向偏置」是否进入 AI 综合趋势判定（含确定性正文与 LLM 提示词）。
# 2026-10-07 置 False：与次日方向同属交易语义，为避免继续输出可执行交易建议，统一从对外表述下线。
# 注意：engine_signal 数据本身仍保留在 /forecast 响应中，前端历史列表与选股面板另经
# /engine-signals 接口独立消费，不受本开关影响。
# 采用开关而非删除以保留回滚能力；置 True 即可恢复原「引擎评分 X / 动作 Y」及提示词引擎段。
ENABLE_ENGINE_SIGNAL_IN_JUDGMENT = False

# 开盘前作战指引的「行动指引」(open_action) 是否注入 AI 综合趋势判定提示词。
# 2026-10-07 置 False：该文本含「高抛低吸」等可执行交易动作，故仅保留「大盘基调」作为市场环境上下文，
# 不再把行动指引喂给 LLM。Pre-Market Playbook 功能本身、其推送文案与交易手册页面均不受影响。
# 采用开关而非删除以保留回滚能力；置 True 即可恢复原「- 开盘动作指引: ...」行。
INCLUDE_PLAYBOOK_OPEN_ACTION_IN_PROMPT = False


def _build_deterministic_forecast_judgment(
    summary_raw: dict,
    engine_signal: Optional[dict],
    ma5_strategy: Optional[dict] = None,
) -> str:
    """Build a deterministic next-day judgment from calibrated Kronos statistics."""
    action_label = str(summary_raw.get("next_day_action_label") or "震荡观望")
    action_reason = str(summary_raw.get("next_day_action_reason") or "下一交易日方向尚不明确。")
    direction = str(summary_raw.get("next_day_direction") or "range")
    confidence = summary_raw.get("next_day_confidence")
    probability = summary_raw.get("next_day_prob_up")
    consensus = summary_raw.get("next_day_consensus_score")
    calibrated = bool(summary_raw.get("path_calibrated"))

    direction_label = {"up": "偏多", "down": "偏弱", "range": "震荡"}.get(direction, "震荡")
    # 方向 / 上涨概率 已于 2026-10-07 从对外表述中下线，见 ENABLE_NEXT_DAY_TRADING_SEMANTICS_IN_JUDGMENT。
    driver_parts = (
        [f"Kronos 下一交易日方向{direction_label}"]
        if ENABLE_NEXT_DAY_TRADING_SEMANTICS_IN_JUDGMENT
        else []
    )
    if summary_raw.get("next_day_change_pct") is not None:
        driver_parts.append(f"预测涨跌幅 {float(summary_raw['next_day_change_pct']):+.2f}%")
    if ENABLE_NEXT_DAY_TRADING_SEMANTICS_IN_JUDGMENT and probability is not None:
        driver_parts.append(f"上涨概率 {float(probability):.0f}%")
    if confidence is not None:
        driver_parts.append(f"置信度 {float(confidence):.0f}")
    if consensus is not None:
        driver_parts.append(f"技术共识 {float(consensus):.0f} 分")
    if calibrated:
        driver_parts.append("原始极值路径已按技术共识收敛")

    if ENABLE_ENGINE_SIGNAL_IN_JUDGMENT and engine_signal:
        driver_parts.append(
            f"引擎评分 {engine_signal.get('score', '--')} / 动作 {engine_signal.get('action_cn', '--')}"
        )

    risk_parts: list[str] = []
    if confidence is not None and float(confidence) < 55:
        risk_parts.append("模型置信度不足，次日仍可能出现方向反转")
    if consensus is not None and float(consensus) < 50:
        risk_parts.append("技术面共识偏弱，建议等待开盘量价确认")
    dispersion = summary_raw.get("dispersion_pct")
    if dispersion is not None and float(dispersion) < 0.05:
        risk_parts.append("集成样本高度一致，概率不可视为过度确定")
    regime = summary_raw.get("next_day_data_quality_score")
    if regime is not None and float(regime) < 80:
        risk_parts.append("历史输入数据质量存在扣分，需降低仓位或等待确认")
    if ma5_strategy:
        bias = ma5_strategy.get("ma5_bias_pct")
        consecutive = ma5_strategy.get("consecutive_below_ma5")
        if isinstance(bias, (int, float)):
            risk_parts.append(f"当前价偏离 MA5 {float(bias):+.1f}%")
        if isinstance(consecutive, (int, float)) and float(consecutive) > 0:
            risk_parts.append(f"连续跌破 MA5 {float(consecutive):.0f} 天，等待企稳")
    if not risk_parts:
        risk_parts.append("预测仍受盘中量价与突发消息影响，严格按预设价位控制风险")

    # 方向 / 动作 下线后核心结论改为中性表述；同时 driver_parts 可能为空（如引擎降级），需跳过该段。
    conclusion = (
        f"{action_label}。{action_reason}。"
        if ENABLE_NEXT_DAY_TRADING_SEMANTICS_IN_JUDGMENT
        else "次日方向 / 动作经 1 日回测无预测力（方向甚至相反），已不作为交易建议，本判定仅供研究参考。"
    )
    driver_text = "；".join(driver_parts)
    return (
        f"**核心结论**：{conclusion}\n\n"
        + (f"**涨跌驱动力**：{driver_text}。\n\n" if driver_text else "")
        + f"**潜在风险提示**：{'；'.join(risk_parts)}。"
    )


def _generate_ai_judgment(
    stock_code: str,
    summary_raw: dict,
    ma5_strategy: Optional[dict] = None,
    engine_signal: Optional[dict] = None,
) -> tuple:
    """在工作线程中生成「引擎-大模型」综合趋势判定（同步函数）。

    返回 (ai_judgment_text, engine_signal)：LLM 不可用/失败时 text 为 None，
    由调用方保留引擎或降级文案；engine_signal 为引擎 v3.x 信号快照。
    """
    from src.analyzer import GeminiAnalyzer
    from src.config import get_config
    from src.llm.backend_registry import resolve_generation_backend_id
    from src.services.kronos.deterministic import engine_signal_snapshot

    if engine_signal is None:
        try:
            engine_signal = engine_signal_snapshot(stock_code)
        except Exception:  # noqa: BLE001 - 快照失败仅缺一段提示词上下文
            engine_signal = None

    # New forecast responses already carry calibrated next-day statistics. Reusing
    # them avoids up to 25 seconds of LLM paraphrase latency while keeping the
    # displayed action consistent with the numeric evidence.
    if summary_raw.get("next_day_action") and summary_raw.get("next_day_action_reason"):
        return _build_deterministic_forecast_judgment(
            summary_raw,
            engine_signal,
            ma5_strategy,
        ), engine_signal

    config = get_config()
    llm = GeminiAnalyzer(config=config)._get_generation_backend(
        resolve_generation_backend_id(config)
    )
    # 仅使用模型真实输出的统计量，禁止虚构资金流/情绪等未经观测的数据
    up_ratio = summary_raw.get('up_ratio', 50)
    change_pct = summary_raw.get('pred_change_pct', 0)
    confidence = summary_raw.get('confidence')
    dispersion = summary_raw.get('dispersion_pct')

    # 引擎 v3.x 段与「结论须给交易动作」的强制要求已于 2026-10-07 下线，
    # 见 ENABLE_ENGINE_SIGNAL_IN_JUDGMENT / ENABLE_NEXT_DAY_TRADING_SEMANTICS_IN_JUDGMENT。
    engine_section = ""
    if ENABLE_ENGINE_SIGNAL_IN_JUDGMENT and engine_signal:
        engine_section = (
            f"【本系统引擎信号快照】（KLinePredictor v3.x 技术规则评分，独立于 Kronos）\n"
            f"- 引擎评分(0-100): {engine_signal['score']}，动作: {engine_signal['action_cn']}，"
            f"方向偏置: {engine_signal['bias']}\n"
            f"- 情绪高潮旗标: {engine_signal['climax_flags']}/4（{engine_signal['climax_detail']}），"
            f"周线趋势: {engine_signal.get('weekly_trend') or '未知'}\n\n"
        )
    engine_purpose_clause = (
        "，并结合本系统量化引擎的技术信号" if ENABLE_ENGINE_SIGNAL_IN_JUDGMENT else ""
    )
    if ENABLE_ENGINE_SIGNAL_IN_JUDGMENT:
        driver_requirement = (
            "优先基于模型统计量本身解读（如多空比、涨跌幅、区间位置），"
            "并以引擎信号（评分/旗标）作为技术面印证或反证，不虚构外部因素；"
        )
    else:
        driver_requirement = (
            "仅基于模型统计量本身解读（如多空比、涨跌幅、区间位置），"
            "不得引用或编造本系统未提供的技术信号，不虚构外部因素；"
        )
    if ENABLE_NEXT_DAY_TRADING_SEMANTICS_IN_JUDGMENT:
        conclusion_requirement = (
            "你的『核心结论』必须直接给出下一交易日可执行的明确动作："
            "『逢低买入（低吸）』/『逢高抛出（高抛）』/『观望』三者之一，"
            "不得使用『方向偏多/方向偏空/多空分歧』等模糊表述替代动作。\n"
        )
        output_conclusion = (
            "直接给出『逢低买入（低吸）/逢高抛出（高抛）/观望』的明确动作"
            "（依据模型统计量方向：偏多→低吸、偏空→高抛、分歧→观望），并结合置信度与离散度说明确定性；"
            "若引擎信号与 Kronos 统计量方向不一致，需明确指出分歧并给出审慎的中间结论；"
        )
    else:
        conclusion_requirement = (
            "你的『核心结论』须给出中性的趋势研判，"
            "不得输出『逢低买入（低吸）/逢高抛出（高抛）』等可执行交易动作"
            "（次日方向 / 动作经 1 日回测无预测力）。\n"
        )
        output_conclusion = (
            "给出中性的趋势研判，不得输出『逢低买入（低吸）/逢高抛出（高抛）』等可执行交易动作"
            "（次日方向 / 动作经 1 日回测无预测力），并结合置信度与离散度说明确定性；"
        )

    risk_requirement = (
        "结合置信区间宽窄、离散度、方向分歧与情绪高潮旗标，指出预测不确定性风险。"
        if ENABLE_ENGINE_SIGNAL_IN_JUDGMENT
        else "结合置信区间宽窄、离散度与数据质量，指出预测不确定性风险。"
    )

    ma5_section = ""
    if ma5_strategy:
        reason = ma5_strategy.get("entry_reason") or ""
        bias = ma5_strategy.get("ma5_bias_pct")
        consecutive = ma5_strategy.get("consecutive_below_ma5")
        bias_text = f"{bias:+.1f}%" if isinstance(bias, (int, float)) else "未知"
        consecutive_text = f"{consecutive}天" if isinstance(consecutive, (int, float)) else "未知"
        ma5_section = (
            f"【MA5 参数参考（前端实时计算，随预测请求透传）】\n"
            f"- 当前价偏离MA5: {bias_text}，连续跌破MA5: {consecutive_text}\n"
            f"- 规则理由: {reason}\n\n"
            f"【结论要求】\n"
            f"{conclusion_requirement}"
            f"MA5 参数仅作辅助参考：价格明显偏离MA5 或连续跌破时，在『潜在风险提示』中补充"
            f"『等待回踩/站回MA5』的风控说明即可，不得因 MA5 状态而否定模型统计量的方向结论。\n\n"
        )

    from src.services.pre_market_playbook_service import PreMarketPlaybookService
    playbook_section = ""
    try:
        playbook = PreMarketPlaybookService().get_latest_playbook()
        if playbook and "market_tone" in playbook:
            market_tone = playbook.get("tone_label", "")
            open_action = playbook.get("open_action", "")
            # 行动指引含「高抛低吸」等可执行交易动作，已于 2026-10-07 从提示词下线
            # （见 INCLUDE_PLAYBOOK_OPEN_ACTION_IN_PROMPT），仅保留大盘基调作为环境上下文。
            open_action_line = (
                f"- 开盘动作指引: {open_action}\n"
                if INCLUDE_PLAYBOOK_OPEN_ACTION_IN_PROMPT
                else ""
            )
            playbook_section = (
                f"【开盘前 30 分钟操盘作战指引 (Pre-Market Playbook)】\n"
                f"- 大盘基调: {market_tone}\n"
                f"{open_action_line}"
                f"特别注意：如果该个股存在多连跌风险，且当前市场多空分歧、暂无明确方向（震荡观望），"
                f"必须结合对齐此作战指引的基调来对多连跌加以分析预测。\n\n"
            )
    except Exception as exc:  # 审计 H3：提示词增强降级留痕  # noqa: BLE001
        logger.debug("[forecast] 盘前作战指引段落构建失败（跳过该段）: %s", exc)

    prompt = (
        f"你是一个资深的量化交易分析师。\n"
        f"请基于以下时序预测大模型（Kronos）对股票 {stock_code} 的真实输出统计量"
        f"{engine_purpose_clause}，给出“综合趋势判定”。\n"
        f"禁止编造资金流、市场情绪、成交量预测等模型未提供的信息；数据不足的维度应明确说明“无法从当前数据判断”。\n\n"
        f"{engine_section}"
        f"{ma5_section}"
        f"{playbook_section}"
        f"【模型输出统计量】\n"
        f"- 预测区间涨跌幅: {change_pct}%\n"
        f"- 预测收盘区间: {summary_raw.get('pred_min_close')} ~ {summary_raw.get('pred_max_close')}\n"
        f"- 阳线占比(多空比): {up_ratio}%\n"
        f"- 模型置信度(0-100): {confidence if confidence is not None else '未知'}\n"
        f"- 样本离散度(%): {dispersion if dispersion is not None else '未知（单次采样）'}，离散度越高预测越不可靠\n"
        f"- 最后收盘价: {summary_raw.get('last_close')}，预测终点价: {summary_raw.get('pred_final_close')}\n\n"
        f"【输出要求】\n"
        f"请严格按照以下三个小标题输出分析内容，语言专业且简练：\n"
        f"1. **核心结论**：{output_conclusion}\n"
        f"2. **涨跌驱动力**：{driver_requirement}\n"
        f"3. **潜在风险提示**：{risk_requirement}\n"
        f"注意：语气客观，不加任何免责声明，严格遵循小标题格式。"
    )

    gen_result = llm.generate(
        prompt=prompt,
        system_prompt="你是一个严谨的量化分析师。你只能基于输入数据做解读，禁止编造或推断数据中不存在的信息。",
        generation_config={
            "temperature": 0.3,
            "max_tokens": 600,
            "model_type": "standard",
            "timeout": 15,  # 单模型调用上限，避免网关异常时遍历模型拖长阻塞
        },
    )
    text = gen_result.text if gen_result and gen_result.text else None
    return text, engine_signal


@router.post(
    "/forecast",
    response_model=ForecastResponse,
    summary="Kronos K线预测",
    description=(
        "使用 Kronos 大模型预测未来股票 K 线序列。"
        "支持 temperature / top_p / sample_count 推理质量控制，"
        "以及 A 股涨跌停限制。推理在线程池中执行，不阻塞事件循环。"
    ),
)
async def forecast_klines(
    http_request: Request,
    request: ForecastRequest = Body(...),
):
    """
    调用 ForecastService 完成 K 线推理：
    - 透传 temperature / top_p / sample_count
    - 可选 A 股涨跌停限制（按板块自适应：主板 ±10% / 创业板·科创板 ±20% / 北交所 ±30%）
    - 返回预测摘要统计（summary）
    """
    import functools
    # 拦截大盘复盘伪代码，避免无效请求触发数据源熔断
    if (request.stock_code or "").upper() == "MARKET":
        return ForecastResponse(
            success=False,
            stock_code=request.stock_code,
            error="大盘复盘不支持 K 线预测，请切换到个股后使用此功能。",
        )
    # Kronos 推理（含首次模型加载）耗时较长：
    # · 首次加载 model 约 30-60s
    # · CPU 推理 120 根 K 线约 60-180s
    # 后端设 240s 硬上限，前端 axios 设 180s，保证后端先超时并返回友好报错。
    try:
        from api.v1.schemas.analysis import ForecastSummary
        from src.services.forecast_router import (
            auto_route_enabled,
            request_role,
            resolve_route_regime,
            router,
        )
        from src.services.kronos.forecast_mode import (
            MODE_ENGINE,
            MODE_KRONOS,
            MODE_RANDOM,
            get_forecast_mode,
        )
        from src.services.kronos.service import forecast_service

        loop = asyncio.get_event_loop()
        configured_mode = get_forecast_mode()
        auto_enabled = auto_route_enabled()
        route_decision = None
        if auto_enabled:
            regime = await run_in_threadpool(resolve_route_regime, request.stock_code)
            route_decision = router.select(
                configured_mode,
                regime=regime,
                role=request_role(http_request),
                allow_kronos=not request.fast_only,
            )
            mode = route_decision.mode
            logger.info(
                "[forecast] 动态路由 stock=%s mode=%s regime=%s role=%s",
                request.stock_code, mode, route_decision.regime, route_decision.role,
            )
        else:
            mode = configured_mode
            if mode == MODE_KRONOS and request.fast_only:
                # 严格单选模式：浏览态不静默换成引擎口径。
                logger.info(
                    "[forecast] 口径=kronos，浏览态快速预览跳过推理 stock=%s",
                    request.stock_code,
                )
                return ForecastResponse(
                    success=False,
                    stock_code=request.stock_code,
                    error="当前预测口径为 Kronos，浏览态快速预览已跳过；请打开详情页等待完整预测。",
                )

        def _call_for(mode_name: str):
            if mode_name == MODE_ENGINE or mode_name == MODE_RANDOM:
                from src.services.kronos.deterministic import (
                    deterministic_forecast,
                    fallback_forecast,
                )
                fn = deterministic_forecast if mode_name == MODE_ENGINE else fallback_forecast
                return functools.partial(
                    fn,
                    stock_code=request.stock_code,
                    lookback=request.lookback,
                    pred_len=request.pred_len,
                    apply_price_limit=request.apply_price_limit,
                )
            return functools.partial(
                forecast_service.forecast_klines,
                stock_code=request.stock_code,
                lookback=request.lookback,
                pred_len=request.pred_len,
                model_type=request.model_type,
                temperature=request.temperature,
                top_p=request.top_p,
                sample_count=request.sample_count,
                apply_price_limit=request.apply_price_limit,
            )

        def _release_router_slot_when_done(future: asyncio.Future, mode_name: str) -> None:
            """Keep timed-out/cancelled work counted until its executor task exits."""
            def _release(completed: asyncio.Future) -> None:
                try:
                    late_result = completed.result()
                    succeeded = bool(late_result.get("success")) if isinstance(late_result, dict) else False
                except Exception as exc:  # noqa: BLE001 - the request has already timed out/cancelled
                    logger.debug("[forecast] 超时任务结束时失败 mode=%s: %s", mode_name, exc)
                    succeeded = False
                router.release(mode_name, succeeded)

            future.add_done_callback(_release)

        deadline = loop.time() + _FORECAST_TIMEOUT_S
        attempt_modes = [mode]
        if auto_enabled and route_decision is not None:
            attempt_modes.extend(m for m in route_decision.candidates if m != mode)
        attempts = []
        result = None
        for attempt_mode in attempt_modes:
            acquired = router.acquire(attempt_mode) if auto_enabled else True
            if not acquired:
                attempts.append({"mode": attempt_mode, "status": "saturated"})
                continue
            attempt_future = None
            release_deferred = False
            try:
                remaining = max(1.0, deadline - loop.time())
                attempt_future = loop.run_in_executor(None, _call_for(attempt_mode))
                result = await asyncio.wait_for(
                    asyncio.shield(attempt_future),
                    timeout=remaining,
                )
            except asyncio.TimeoutError:
                if auto_enabled and attempt_future is not None:
                    _release_router_slot_when_done(attempt_future, attempt_mode)
                    release_deferred = True
                logger.error(
                    "[forecast] 推理超时 stock=%s mode=%s timeout=%ds",
                    request.stock_code, attempt_mode, _FORECAST_TIMEOUT_S,
                )
                result = {
                    "success": False,
                    "stock_code": request.stock_code,
                    "error": (
                        f"K 线预测超时（>{_FORECAST_TIMEOUT_S}s）。"
                        "首次运行需加载模型，请稍候 1-2 分钟后重试；"
                        "或切换为 kronos-mini 模型以加快速度。"
                    ),
                }
            except asyncio.CancelledError:
                if auto_enabled and attempt_future is not None:
                    _release_router_slot_when_done(attempt_future, attempt_mode)
                    release_deferred = True
                raise
            except ImportError as exc:
                logger.warning("[forecast] %s 依赖缺失: %s", attempt_mode, exc)
                result = {
                    "success": False,
                    "stock_code": request.stock_code,
                    "error": f"{attempt_mode} 预测依赖缺失：{exc}",
                }
            except Exception as exc:  # noqa: BLE001 - 路由故障降级需要记录原因
                logger.error(
                    "[forecast] 推理失败 stock=%s mode=%s: %s",
                    request.stock_code, attempt_mode, exc, exc_info=True,
                )
                result = {
                    "success": False,
                    "stock_code": request.stock_code,
                    "error": str(exc),
                }
            finally:
                if auto_enabled and not release_deferred:
                    router.release(attempt_mode, bool(result and result.get("success")))
            attempts.append({
                "mode": attempt_mode,
                "status": "success" if result.get("success") else "failed",
            })
            if result.get("success"):
                mode = attempt_mode
                break
            if not auto_enabled:
                # 严格单选：选中口径失败直接返回错误，不降级到其他口径。
                return ForecastResponse(**result, summary=None)

        if result is None:
            return ForecastResponse(
                success=False,
                stock_code=request.stock_code,
                error="所有预测引擎当前不可用（熔断冷却或并发已满），请稍后重试。",
                routing=route_decision.to_dict() if route_decision else None,
            )
        route_info = None
        if route_decision is not None:
            route_decision.failover = len(attempts) > 1
            route_info = route_decision.to_dict()
            route_info["attempts"] = attempts

        # 将嵌套 summary dict 转为 Pydantic 模型
        summary_raw = result.pop("summary", None)
        # 「查看个股 = 同时刷新该股分析」：把这次预测合并进公共池，过期时投递一次完整分析刷新。
        # 放在这里是因为此后 summary_raw 已被取出、四价/目标日/引擎档都可用；
        # 任何异常都不影响预测响应（池同步失败只记 debug）。
        if result.get("success") and request.stock_code:
            try:
                await run_in_threadpool(
                    _sync_forecast_to_pool,
                    request.stock_code,
                    summary_raw,
                    result,
                )
            except Exception as exc:  # noqa: BLE001 - 池同步失败绝不影响预测响应
                logger.debug("[forecast] 池同步跳过 %s: %s", request.stock_code, exc)
        summary = ForecastSummary(**summary_raw) if summary_raw else None
        # ai_judgment 单独透传（降级文案或 LLM 解读），从 dict 中移除避免重复传参
        # 注意：必须先取出再 pop，否则确定性降级文案会丢失
        ai_judgment = result.get("ai_judgment")
        result.pop("ai_judgment", None)
        # 「引擎-大模型」组合研判信号快照（Tier 1 路径初始化，失败不阻断主链路）
        # 工作线程执行 + 有界等待：LLM 网关异常时（如密钥 403 遍历全部模型）不阻塞事件循环。
        engine_signal: Optional[dict] = result.get("engine_signal")
        if request.fast_only:
            # 浏览态不进 LLM 判定：那里在当日无作战指引时会现场生成（A50 / 外围 / 板块排行），
            # 20s 起步；浏览态面板只展示当前单选口径，AI 综合研判留给深度报告。
            if mode == MODE_RANDOM:
                ai_judgment = "浏览态仅展示随机游走口径；AI 综合研判在深度分析报告中给出。"
            else:
                ai_judgment = "浏览态仅展示本系统确定性引擎口径；AI 综合研判在深度分析报告中给出。"
        elif result.get("success") and summary_raw:
            loop = asyncio.get_event_loop()
            try:
                judgment_text, engine_signal = await asyncio.wait_for(
                    loop.run_in_executor(
                        None,
                        functools.partial(
                            _generate_ai_judgment,
                            stock_code=request.stock_code,
                            summary_raw=summary_raw,
                            ma5_strategy=request.ma5_strategy,
                            engine_signal=engine_signal,
                        ),
                    ),
                    timeout=_AI_JUDGMENT_TIMEOUT_S,
                )
                if judgment_text:
                    ai_judgment = judgment_text
                logger.info(f"[forecast] AI 综合趋势判定生成成功: {str(ai_judgment)[:20]}...")
            except asyncio.TimeoutError:
                logger.warning(
                    "[forecast] AI 综合趋势判定超时（>%ds），保留引擎/降级文案", _AI_JUDGMENT_TIMEOUT_S,
                )
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
                logger.error("[forecast] AI 判定生成失败: stock=%s, %s", request.stock_code, e, exc_info=True)

        # 附加该股票最近一次自评估指标（内存缓存，命中则无需额外推理）
        evaluation = None
        if result.get("success"):
            try:
                from src.services.kronos.evaluation import get_cached_evaluation

                evaluation = get_cached_evaluation(
                    stock_code=result.get("stock_code") or request.stock_code,
                    model_type=request.model_type,
                    lookback=request.lookback,
                    pred_len=request.pred_len,
                    sample_count=request.sample_count,
                    temperature=request.temperature,
                    # 缓存键 v2 已含 top_p；此处不传会用默认 0.9，
                    # 导致非默认 top_p 请求永远查不到刚写入的评估结果。
                    top_p=request.top_p,
                )
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
                logger.debug("[forecast] 附加自评估缓存失败: %s", e)

        # 预测来源分层：Kronos 成功即 AI 大模型；降级路径自带 engine/fallback 标注
        if result.get("success") and not result.get("engine_tier"):
            result["engine_tier"] = "kronos"

        # 组合研判信号快照透传（Tier 1 路径，供前端展示「引擎-大模型」双信号）
        if result.get("success") and engine_signal:
            result["engine_signal"] = engine_signal

        # 本交易日预测四价：盘中锚点未收盘时次日预测会被拦截，前端用它展示「今天该有的四价」。
        # 未分析个股没有评分快照，缺失时从全量四价 / 台账补齐（目标日必须等于今天，不做外推）。
        today_prediction = None
        if result.get("success") and request.stock_code:
            try:
                today_prediction = await run_in_threadpool(
                    _today_prediction_for,
                    request.stock_code,
                )
            except Exception as exc:  # noqa: BLE001 - 兜底失败绝不影响主预测响应
                logger.debug("[forecast] 今日预测兜底失败 %s: %s", request.stock_code, exc)

        return ForecastResponse(
            **result,
            summary=summary,
            ai_judgment=ai_judgment,
            evaluation=evaluation,
            today_prediction=today_prediction,
            routing=route_info,
        )

    except ImportError:
        logger.warning(
            "[forecast] Kronos 服务导入失败，切换确定性引擎降级 stock=%s",
            request.stock_code,
        )
        try:
            from src.services.kronos.deterministic import deterministic_forecast

            result = await run_in_threadpool(
                deterministic_forecast,
                stock_code=request.stock_code,
                lookback=request.lookback,
                pred_len=request.pred_len,
                apply_price_limit=request.apply_price_limit,
            )
            return ForecastResponse(**result, summary=None)
        except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
            logger.error("[forecast] 确定性降级也失败: %s", exc, exc_info=True)
            return ForecastResponse(
                success=False,
                stock_code=request.stock_code,
                error="Kronos 服务未安装，请先安装 requirements-ml.txt 中的依赖。",
            )
    except Exception as e:
        logger.error("[forecast] 预测失败 stock=%s: %s", request.stock_code, e, exc_info=True)
        return ForecastResponse(
            success=False,
            stock_code=request.stock_code,
            error=str(e),
        )


@router.get(
    "/forecast/status",
    summary="Kronos 模型状态",
    description="查询 Kronos 预测模型的当前加载状态及可用模型列表。",
)
def forecast_status():
    """返回 ForecastService 的模型加载状态，前端可据此显示加载提示。"""
    try:
        from src.services.kronos.service import forecast_service
        return forecast_service.get_status()
    except Exception as e:  # noqa: BLE001 - 错误已随响应体返回（审计 H3 第三批）
        return {"loaded": False, "error": str(e)}


@router.post(
    "/forecast/evaluate",
    response_model=ForecastEvaluateResponse,
    summary="Kronos 预测自评估",
    description=(
        "对单只股票做滚动走查式自评估：用模型在历史尾部逐点预测并与真实走势对比，"
        "输出方向准确率、逐 horizon MAPE、次日命中率与置信区间覆盖率。"
        "结果带 30 分钟内存缓存，重复请求不重复推理。"
    ),
)
async def forecast_evaluate(
    request: ForecastEvaluateRequest = Body(...),
):
    """
    调用 ForecastService.evaluate_stock 完成走查式自评估：
    - 与线上预测共用同一数据预处理与推理路径
    - 在线程池中执行，不阻塞事件循环
    - 结果 TTL 缓存（默认 30 分钟）
    """
    import functools

    if (request.stock_code or "").upper() == "MARKET":
        return ForecastEvaluateResponse(
            success=False,
            stock_code=request.stock_code,
            error="大盘复盘不支持 K 线自评估，请切换到个股后使用此功能。",
        )

    _EVAL_TIMEOUT_S = 240
    try:
        from src.services.kronos.service import forecast_service

        loop = asyncio.get_event_loop()
        try:
            result = await asyncio.wait_for(
                loop.run_in_executor(
                    None,
                    functools.partial(
                        forecast_service.evaluate_stock,
                        stock_code=request.stock_code,
                        lookback=request.lookback,
                        pred_len=request.pred_len,
                        model_type=request.model_type,
                        temperature=request.temperature,
                        top_p=request.top_p,
                        sample_count=request.sample_count,
                        max_steps=request.max_steps,
                        eval_stride=request.eval_stride,
                        use_cache=True,
                    ),
                ),
                timeout=_EVAL_TIMEOUT_S,
            )
        except asyncio.TimeoutError:
            logger.error(
                "[forecast/evaluate] 自评估超时 stock=%s timeout=%ds",
                request.stock_code, _EVAL_TIMEOUT_S,
            )
            return ForecastEvaluateResponse(
                success=False,
                stock_code=request.stock_code,
                error=(
                    f"自评估超时（>{_EVAL_TIMEOUT_S}s）。"
                    "请减小 max_steps / pred_len 或增大 eval_stride 后重试。"
                ),
            )

        return ForecastEvaluateResponse(**result)

    except ImportError:
        return ForecastEvaluateResponse(
            success=False,
            stock_code=request.stock_code,
            error="Kronos 服务未安装，请先安装 requirements-ml.txt 中的依赖。",
        )
    except Exception as e:
        logger.error("[forecast/evaluate] 自评估失败 stock=%s: %s", request.stock_code, e, exc_info=True)
        return ForecastEvaluateResponse(
            success=False,
            stock_code=request.stock_code,
            error=str(e),
        )
