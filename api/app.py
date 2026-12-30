# -*- coding: utf-8 -*-
"""
===================================
FastAPI 应用工厂模块
===================================

职责：
1. 创建和配置 FastAPI 应用实例
2. 配置 CORS 中间件
3. 注册路由和异常处理器
4. 托管前端静态文件（生产模式）

使用方式：
    from api.app import create_app
    app = create_app()
"""

import asyncio
import concurrent.futures
import json
import logging
import math
import mimetypes
import os
import re
from contextlib import asynccontextmanager, suppress
from datetime import datetime
from pathlib import Path
from typing import List, Optional
from urllib.parse import unquote

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.openapi.utils import get_openapi
from fastapi.responses import HTMLResponse, JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from src.core.mini_racer_guard import install as install_mini_racer_guard
from src.utils.simple_ttl_cache import TTLCache

# 进程级保护：串行化 py_mini_racer(V8) 的 isolate 构造，规避并发初始化原生崩溃。
install_mini_racer_guard()

logger = logging.getLogger(__name__)

# Match src="/assets/foo.js" / href="/assets/foo.css" produced by the
# vite build. Used by the startup self-check to surface packaging
# mismatches early (see GitHub #1064 / #1065 / #1050).
_INDEX_ASSET_REF_PATTERN = re.compile(
    r"""(?:src|href)\s*=\s*["'](/assets/[^"']+)["']""",
    re.IGNORECASE,
)
_FRONTEND_ASSET_MEDIA_TYPES = {
    ".css": "text/css",
    ".js": "text/javascript",
    ".mjs": "text/javascript",
}
_SAFE_MISSING_ASSET_MEDIA_TYPES = frozenset(_FRONTEND_ASSET_MEDIA_TYPES.values())
_FRONTEND_INDEX_NO_CACHE_HEADERS = {
    "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
    "Pragma": "no-cache",
    "Expires": "0",
}

# 构建产物长缓存：vite 产出的 /assets/* 文件名自带内容 hash（如 index-<hash>.js），
# 内容一变文件名就变，因此可以安全地给一年 immutable。
# 价值在跨网络链路上尤其明显：此前静态资源只带 ETag，浏览器每次访问都要发一次
# 条件请求，而跨境往返本身就是 200ms 起步；加长缓存后回访基本不再触碰网络。
# 只作用于 /assets/*（全部带 hash）；index.html 与 sw.js 仍走上面的 no-cache。
_FRONTEND_ASSET_LONG_CACHE_HEADERS = {
    "Cache-Control": "public, max-age=31536000, immutable",
}

# PWA 更新保障：sw.js / registerSW.js 永不缓存，否则浏览器可能复用旧
# Service Worker，导致其预缓存的旧 index.html / 旧 bundle 长期不更新。
_SW_NO_CACHE_FILENAMES = frozenset({"sw.js", "registerSW.js"})
_SW_KILL_SWITCH_JS = """
self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (event) => {
  event.waitUntil((async () => {
    await self.registration.unregister();
    const keys = await caches.keys();
    await Promise.all(keys.map((key) => caches.delete(key)));
    const clients = await self.clients.matchAll({ type: 'window' });
    for (const client of clients) {
      try { await client.navigate(client.url); } catch (_) {}
    }
  })());
});
""".strip()


# 静态文件读取走独立线程池。运行时默认执行器只有本文件 _tune_concurrency_limits()
# 调优过的 24 个槽位，而行情/K线/引擎信号这类同步 handler 单个要几十秒到几分钟；
# 一旦被占满，静态资源（SPA 外壳）请求就排在它们后面，表现为整站首页无响应
# （直连 / 与 /index.html 30s 超时、ttfb=0，而纯 async 的 /docs 只要 0.12s——见
# 2026-09-17 线上故障）。给静态文件单开 4 个线程后，界面外壳不再依赖 API 的并发额度。
_STATIC_FILE_EXECUTOR = concurrent.futures.ThreadPoolExecutor(
    max_workers=4,
    thread_name_prefix="static-file",
)


def _read_static_payload(path: Path) -> tuple:
    """读盘并取 ETag 素材：stat 与读文件放在同一次线程内完成，不额外往返。"""
    stat = path.stat()
    return path.read_bytes(), f'"{stat.st_mtime_ns:x}-{stat.st_size:x}"'


# 预压缩缓存：ETag -> (gzip, brotli)。
# 选股索引 3.3MB、入口 JS ~500KB、主 CSS ~410KB，原先每个请求都要 GZipMiddleware
# 现压一遍（2 核机器上 1s 级 CPU），按 ETag 缓存后命中直接发预压缩字节。
# 之前只给大 JSON 用、缓存槽 8 个；现在 JS/CSS 也走预压缩，首屏就有 vendor-react /
# vendor-router / index / 主 CSS 等十来个文件，8 个槽位会频繁淘汰重压缩。
# 扩到 48：覆盖首屏全部静态资源 + 常用懒加载 chunk，内存占用 ~10-15MB（压缩后体积）。
# 审计 M12：收敛到标准 TTLCache。TTL=inf 保留原"无时间过期"语义——key 是
# 文件 ETag（mtime+size），文件变更即换 key，旧条目天然失活；容量淘汰由
# max_entries 承担（原为插入序 FIFO，标准实现按到期时间淘汰最旧，等价）。
_ENCODED_PAYLOAD_CACHE_MAX = 48
_encoded_payload_cache = TTLCache(
    ttl_seconds=math.inf, max_entries=_ENCODED_PAYLOAD_CACHE_MAX
)


def _encoded_payload(etag: str, payload: bytes) -> tuple:
    """返回该 payload 的 (gzip, brotli) 字节；按 ETag 复用，省掉重复压缩。"""
    hit = _encoded_payload_cache.get(etag)
    if hit is not None:
        return hit
    # 压缩在锁外执行（TTLCache 计算不持锁），并发未命中最多重复压一次
    encoded = encode_payloads(payload)
    _encoded_payload_cache.set(etag, encoded)
    return encoded


async def _static_file_response(
    path: Path,
    request: Optional[Request] = None,
    media_type: Optional[str] = None,
    headers: Optional[dict] = None,
    precompress: bool = False,
) -> Response:
    """读取静态文件并直接作为响应体返回（自带 ETag / 304 / HEAD 语义）。

    刻意不用 ``FileResponse``：它内部取 stat 与读文件都走 ``run_in_threadpool``，
    也就是那 24 个槽位——而「静态请求抢不到槽位」正是本函数要解决的问题。
    代价是不再支持 Range 断点续传；对前端资源（JS/CSS/JSON，浏览器整文件获取）
    没有影响，若将来需要支持大文件断点续传，应在网关层而不是这里做。

    ``precompress=True`` 时按 ``Accept-Encoding`` 返回缓存的 gzip/brotli 字节，
    只给 MB 级 JSON（选股索引）用，避免每次请求都现压一遍。
    """
    payload, etag = await asyncio.get_running_loop().run_in_executor(
        _STATIC_FILE_EXECUTOR, _read_static_payload, path
    )
    response_headers = dict(headers or {})
    response_headers["ETag"] = etag

    # 304 不可携带 Content-Length：响应无 body，若声明了长度，uvicorn 会因为
    # 「已发送字节数(0) 小于声明值」抛 "Response content shorter than
    # Content-Length"。故仅在 200/HEAD 分支才补 Content-Length。
    if request is not None and request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=response_headers)

    encoding = pick_encoding(request.headers.get("accept-encoding")) if (
        precompress and request is not None
    ) else None
    if encoding is not None:
        gz, br = await asyncio.get_running_loop().run_in_executor(
            _STATIC_FILE_EXECUTOR, _encoded_payload, etag, payload
        )
        if encoding == "br" and br is not None:
            payload = br
        else:
            encoding, payload = "gzip", gz
        response_headers["Content-Encoding"] = encoding
        response_headers["Vary"] = "Accept-Encoding"

    response_headers["Content-Length"] = str(len(payload))
    if request is not None and request.method.upper() == "HEAD":
        # HEAD 只回头、不带体（Starlette 的 FileResponse 也是这么做的，
        # 基类 Response 不会替我们剥离，必须显式处理）
        return Response(status_code=200, media_type=media_type, headers=response_headers)
    return Response(content=payload, media_type=media_type, headers=response_headers)


async def _frontend_index_response(static_dir: Path, request: Optional[Request] = None) -> Response:
    # media_type 必须显式给：原先用 FileResponse 时它会按扩展名猜出 text/html，
    # 换成基类 Response 后不传就没有 Content-Type，浏览器可能直接下载而不渲染。
    return await _static_file_response(
        static_dir / "index.html",
        request=request,
        media_type="text/html",
        headers=_FRONTEND_INDEX_NO_CACHE_HEADERS,
    )


def _check_frontend_assets_consistency(static_dir: Path) -> List[str]:
    """
    Verify that ``index.html`` only references assets that actually exist
    under ``static_dir``. Returns the list of missing references; an empty
    list means the bundle is consistent.

    Logs an actionable error when a mismatch is detected so the root cause
    is visible in ``logs/desktop.log`` instead of surfacing as a silent
    blank page.
    """
    index_html = static_dir / "index.html"
    if not index_html.is_file():
        return []
    try:
        html = index_html.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        logger.warning("Failed to read %s for asset check: %s", index_html, exc)
        return []

    missing: List[str] = []
    for match in _INDEX_ASSET_REF_PATTERN.finditer(html):
        ref = match.group(1)
        candidate = static_dir / ref.lstrip("/")
        if not candidate.is_file() and ref not in missing:
            missing.append(ref)

    if missing:
        logger.error(
            "Frontend bundle is inconsistent: index.html references %d asset(s) "
            "that are not present on disk under %s. This will surface as a "
            "blank page in the desktop app (see GitHub #1064 / #1065). "
            "Missing: %s. Re-run the frontend build and make sure the packaging "
            "step copies the freshly generated static/ directory.",
            len(missing),
            static_dir,
            ", ".join(missing),
        )
    return missing


def _resolve_asset_path(assets_dir: Path, asset_path: str) -> Optional[Path]:
    """Resolve a requested asset path while keeping it confined to assets_dir."""
    decoded_path = unquote(asset_path)
    if not decoded_path or decoded_path.startswith(("/", "\\")):
        return None
    if "\x00" in decoded_path:
        return None
    if "\\" in decoded_path:
        return None
    if ":" in decoded_path.split("/", 1)[0]:
        return None

    assets_root = assets_dir.resolve()
    candidate = (assets_root / decoded_path).resolve()
    if not candidate.is_relative_to(assets_root):
        return None
    return candidate


def _register_frontend_asset_mime_types() -> None:
    """Keep Vite module assets loadable even when OS MIME maps are wrong."""
    for suffix, media_type in _FRONTEND_ASSET_MEDIA_TYPES.items():
        mimetypes.add_type(media_type, suffix)


def _frontend_asset_media_type(asset_path: str) -> Optional[str]:
    suffix = Path(asset_path).suffix.lower()
    if suffix in _FRONTEND_ASSET_MEDIA_TYPES:
        return _FRONTEND_ASSET_MEDIA_TYPES[suffix]
    content_type, _ = mimetypes.guess_type(asset_path)
    return content_type


def _missing_asset_media_type(asset_path: str) -> str:
    """Return a safe media type for a missing asset response."""
    content_type = _frontend_asset_media_type(asset_path)
    if content_type in _SAFE_MISSING_ASSET_MEDIA_TYPES:
        return content_type
    return "text/plain"


def _api_docs_enabled() -> bool:
    """Whether FastAPI's /docs, /redoc and /openapi.json are exposed.

    默认开启，但开启管理员鉴权后这三个路径会被鉴权中间件保护（需登录会话）；
    生产环境如需彻底关闭文档，设置 ``API_DOCS_ENABLED=false``。
    """
    raw = (os.getenv("API_DOCS_ENABLED", "true") or "true").strip().lower()
    return raw not in {"0", "false", "no", "off"}


def _warn_if_open_cors_without_auth() -> None:
    if is_auth_enabled():
        return
    logger.warning(
        "CORS_ALLOW_ALL=true is enabled while ADMIN_AUTH_ENABLED is false. "
        "The API will accept browser requests from any origin; only use this "
        "on trusted local networks or enable admin authentication."
    )


def _warn_if_open_cors_on_public_bind() -> None:
    """CORS_ALLOW_ALL=true 又监听非回环地址时给出显式部署风险告警（C-10）。"""
    host = os.environ.get("WEBUI_HOST", "127.0.0.1").strip().lower()
    if host in {"127.0.0.1", "localhost", "::1"}:
        return
    logger.warning(
        "CORS_ALLOW_ALL=true with WEBUI_HOST=%s (non-loopback bind). "
        "For production set CORS_PRODUCTION_LOCKDOWN=true, CORS_ALLOW_ALL=false "
        "and an explicit CORS_ORIGINS whitelist.",
        host,
    )


def _assert_cors_production_lockdown() -> None:
    """生产锁定：显式开启时禁止以 CORS_ALLOW_ALL=true 启动，强制走白名单。"""
    lockdown = os.getenv("CORS_PRODUCTION_LOCKDOWN", "").strip().lower()
    if lockdown not in {"1", "true", "yes", "on"}:
        return
    if os.getenv("CORS_ALLOW_ALL", "").strip().lower() == "true":
        raise RuntimeError(
            "CORS_PRODUCTION_LOCKDOWN=true forbids CORS_ALLOW_ALL=true; "
            "set CORS_ALLOW_ALL=false and list trusted origins in CORS_ORIGINS"
        )

from api.middlewares.auth import add_auth_middleware
from api.middlewares.error_handler import add_error_handlers
from api.middlewares.request_context import add_request_context_middleware
from api.middlewares.response_envelope import add_response_envelope_middleware
from api.middlewares.security_headers import add_security_headers_middleware
from api.middlewares.user_data_scope import add_platform_user_data_scope_middleware
from api.v1 import api_v1_router
from api.v1.schemas.common import HealthResponse

# --- Added for Web Node Integration ---
from src.agent_core.managers import mongo_manager, redis_manager
from src.auth import is_auth_enabled
from src.data.stock_index_loader import find_existing_stock_index_path

# 仅保留量化回测相关的 Web Node 路由。
# auth/user/task/stock/market/subscription/report 仅服务已停更的 dsa-vue 前端，
# 且 auth 三端点与 v1 同路径（v1 先注册，sa 版不可达），不再挂载到主 API。
from src.nodes.web.api import backtest_router as sa_backtest_router
from src.nodes.web.websocket import websocket_router as sa_websocket_router
from src.services.runtime_scheduler import (
    CLI_SCHEDULER_OWNER_ENV,
    RUNTIME_SCHEDULER_ARGS_ENV,
    RUNTIME_SCHEDULER_FORCE_ENABLED_ENV,
    RUNTIME_SCHEDULER_RUN_IMMEDIATELY_ENV,
    RUNTIME_SCHEDULER_SUPPRESS_START_ENV,
    RuntimeSchedulerService,
    pop_runtime_scheduler_handoff,
)
from src.services.stock_index_remote_service import (
    get_remote_stock_index_cache_path,
    refresh_remote_stock_index_cache,
    settings_from_config,
)
from src.services.system_config_service import SystemConfigService
from src.utils.http_compression import encode_payloads, pick_encoding

# --------------------------------------


_STOCK_INDEX_FILENAME = "stocks.index.json"
_STOCK_INDEX_HEADERS = {
    "Cache-Control": "no-cache",
}


async def _reconcile_orphaned_screening_tasks() -> None:
    """启动时把上一个进程遗留的选股任务改判为「因重启中断」。

    选股任务跑在本进程的后台线程里，进程一停就没了；不清理的话这些任务会永远停在
    pending/processing，前端表现为进度卡住不动。
    """
    try:
        db = mongo_manager.db
        if db is None:
            return
        result = await db.screening_tasks.update_many(
            {"status": {"$in": ["pending", "processing"]}},
            {"$set": {
                "status": "failed",
                "message": "任务因服务重启而中断",
                "error": "服务（dsa-api）在筛选执行期间重启，任务已中断，请重新发起筛选。",
                "completed_at": datetime.utcnow(),
            }},
        )
        if getattr(result, "modified_count", 0):
            logger.warning(
                "[screening] 启动清理：%d 个孤儿选股任务已标记为中断",
                result.modified_count,
            )
    except Exception as exc:  # noqa: BLE001 - 清理失败不能影响启动
        logger.warning("[screening] 启动清理孤儿任务失败（忽略）: %s", exc)


async def _refresh_stock_index_cache_in_background(reason: str) -> None:
    try:
        from src.config import get_config

        settings = settings_from_config(get_config())
        result = await run_in_threadpool(refresh_remote_stock_index_cache, settings)
        if result.refreshed:
            logger.info("[stock-index] background refresh completed (%s): %s", reason, result.cache_path)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - index refresh must stay best-effort.
        logger.warning("[stock-index] background refresh failed (%s): %s", reason, exc)


async def _stock_value_assessment_window_loop() -> None:
    """每 60s 检查一次评估窗口（开盘后 09:30-09:55 / 收盘后 15:00-15:30）。

    命中窗口且本交易日该窗口尚未自动运行 → 触发个股栏批量价值评估。
    """
    from src.services.stock_value_service import (
        StockValueService,
        current_assessment_session,
    )

    service = StockValueService()
    while True:
        await asyncio.sleep(60)
        try:
            session = current_assessment_session()
            if not session:
                continue
            if not await service.should_run_session(session):
                continue
            summary = await service.assess_bar_stocks(session=session)
            if summary.get("assessed", 0) > 0:
                await service.mark_session_run(session)
                logger.info("[StockValue] auto window %s done: %s", session, summary)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("[StockValue] assessment window loop error")


async def _market_quant_precompute_loop() -> None:
    """每个交易日到达配置时间后预计算一次全市场量化快照。"""
    from zoneinfo import ZoneInfo

    from src.config import get_config
    from src.core.trading_calendar import is_market_open
    from src.scheduler import normalize_schedule_times
    from src.services.market_quant_service import refresh_market_quant_snapshot

    last_run_keys: set[str] = set()
    while True:
        await asyncio.sleep(60)
        try:
            config = get_config()
            if not bool(getattr(config, "market_quant_precompute_enabled", False)):
                continue
            now = datetime.now(ZoneInfo("Asia/Shanghai"))
            raw_times = str(
                getattr(config, "market_quant_precompute_time", "08:30") or "08:30"
            ).strip()
            schedule_times = normalize_schedule_times(raw_times, fallback_time="08:30")
            current_minutes = now.hour * 60 + now.minute
            due_times = []
            for scheduled in schedule_times:
                hour, minute = (int(part) for part in scheduled.split(":", 1))
                if current_minutes >= hour * 60 + minute:
                    due_times.append(scheduled)
            if not due_times:
                continue
            run_key = f"{now.date().isoformat()}:{due_times[-1]}"
            if run_key in last_run_keys:
                continue
            if not is_market_open("cn", now.date()):
                last_run_keys.add(run_key)
                continue
            snapshot = await run_in_threadpool(
                refresh_market_quant_snapshot,
                force=False,
                async_refresh=False,
                refresh_warehouse=True,
            )
            logger.info(
                "[MarketQuant] 开盘前预计算完成: trade_date=%s source=%s universe=%s",
                snapshot.get("trade_date"),
                snapshot.get("data_source"),
                snapshot.get("universe_size"),
            )
            last_run_keys.add(run_key)
            if len(last_run_keys) > 32:
                last_run_keys = set(sorted(last_run_keys)[-16:])
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 预计算失败不阻断 API
            logger.warning("[MarketQuant] 开盘前预计算失败: %s", exc)


async def _daily_analysis_loop() -> None:
    """每个交易日 15:40 对自选股（STOCK_LIST）跑一次完整分析 —— 落库并推送通知。

    为什么另起一个循环、而不是打开全局运行时调度（`SCHEDULE_ENABLED=true`）：
    后者会连带启用麻雀尾盘跑池、推荐推送、机器人、playbook 等一整串附加任务，
    而这里只需要「每个交易日收盘后把自选股的分析报告刷新一遍」这一件事，避免副作用。

    复用 `RuntimeSchedulerService` 的理由：
    1. 它自带全局分析锁（`_RUNTIME_ANALYSIS_LOCK`），与手动「重新分析」互斥，
       不会出现两份分析同时写 `analysis_history`；
    2. 它构造的参数与 Web 端一致；这里显式用 `no_notify=False`，即分析完成后
       按已配置的通知渠道推送（若要静默，把该值改回 True 即可）。

    配置（均为可选，缺省即启用）::

        DAILY_ANALYSIS_ENABLED=1        # 0/false/no/off 关闭
        DAILY_ANALYSIS_TIME=15:40       # 触发时间（交易日；收盘后）
    """
    enabled = str(os.getenv("DAILY_ANALYSIS_ENABLED", "1")).strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }
    if not enabled:
        logger.info("[DailyAnalysis] 每日自动分析未启用（DAILY_ANALYSIS_ENABLED=0）")
        return

    from zoneinfo import ZoneInfo

    from src.core.trading_calendar import is_market_open
    from src.services.runtime_scheduler import RuntimeSchedulerService

    raw_time = str(os.getenv("DAILY_ANALYSIS_TIME", "15:40") or "15:40").strip()
    try:
        hour, minute = (int(part) for part in raw_time.split(":", 1))
    except (TypeError, ValueError):
        logger.warning("[DailyAnalysis] DAILY_ANALYSIS_TIME=%r 非法，回退 15:40", raw_time)
        hour, minute = 15, 40
    due_minutes = hour * 60 + minute

    service = RuntimeSchedulerService(schedule_args_overrides={"no_notify": False})
    logger.info(
        "[DailyAnalysis] 每日自动分析调度已启动（交易日 %02d:%02d；标的=自选股 STOCK_LIST；含通知推送）",
        hour,
        minute,
    )

    last_run_keys: set[str] = set()
    while True:
        await asyncio.sleep(60)
        try:
            now = datetime.now(ZoneInfo("Asia/Shanghai"))
            if now.hour * 60 + now.minute < due_minutes:
                continue
            run_key = now.date().isoformat()
            if run_key in last_run_keys:
                continue
            if not is_market_open("cn", now.date()):
                # 非交易日不跑，但要标记当日已判，避免每分钟空转
                last_run_keys.add(run_key)
                continue
            # 抢不到分析锁（此刻正在手动分析/其它调度）时返回 False，
            # 不标记 run_key，下一分钟自然重试。
            started = await run_in_threadpool(service._run_analysis_once, None)
            if started:
                last_run_keys.add(run_key)
                logger.info("[DailyAnalysis] 收盘后自选股分析已触发（落库 + 通知推送）（%s）", run_key)
            if len(last_run_keys) > 32:
                last_run_keys = set(sorted(last_run_keys)[-16:])
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - 分析失败不阻断 API
            logger.warning("[DailyAnalysis] 每日自动分析失败: %s", exc)


def _schedule_stock_index_background_refresh(app: FastAPI, reason: str) -> None:
    task = getattr(app.state, "stock_index_refresh_task", None)
    if task is not None and not task.done():
        return

    app.state.stock_index_refresh_task = asyncio.create_task(
        _refresh_stock_index_cache_in_background(reason)
    )


def _load_runtime_scheduler_args() -> dict:
    raw_value = os.getenv(RUNTIME_SCHEDULER_ARGS_ENV)
    if not raw_value:
        return {}
    try:
        parsed = json.loads(raw_value)
    except json.JSONDecodeError:
        logger.warning("Invalid %s payload; runtime scheduler uses default args", RUNTIME_SCHEDULER_ARGS_ENV)
        return {}
    if not isinstance(parsed, dict):
        logger.warning("%s payload is not an object; runtime scheduler uses default args", RUNTIME_SCHEDULER_ARGS_ENV)
        return {}
    return parsed


def _tune_concurrency_limits() -> None:
    """
    放大低配机器上的后台线程池。

    这里有两类独立的同步工作队列，并发稍高都会排队并最终触发前端 90s 超时：
    - 事件循环默认执行器（``asyncio.to_thread`` / ``run_in_executor(None, ...)``），
      承接行情取数、K 线、预测里的同步抓取，单个动辄 20~48 秒；
    - anyio 线程池（``run_in_threadpool`` 派的同步 handler），默认 40 个槽位。

    默认执行器原先固定 24 个槽位，几个慢请求就能占满，后续请求（连健康检查）
    一起排队超时。现把它放宽到可用 ``API_EXECUTOR_MAX_WORKERS`` 调整、默认 96
    （网络 IO 为主，内存开销很小）；anyio 线程池给一个不低于 24 的下限兜底。
    """
    try:
        import anyio

        limiter = anyio.to_thread.current_default_thread_limiter()
        limiter.total_tokens = max(int(limiter.total_tokens), 24)
        logger.info("[api] anyio 线程池 = %s", limiter.total_tokens)
    except Exception as exc:  # noqa: BLE001 - 调优失败不影响启动
        logger.warning("anyio 线程池调优失败（忽略）: %s", exc)
    try:
        import asyncio
        import concurrent.futures

        loop = asyncio.get_running_loop()
        # 默认执行器承载所有同步 handler（行情取数、K 线、预测等）。原先固定 24 个线程：
        # 单只行情/预测动辄 20~48 秒，几个并发就把 24 个槽位占满，后续请求（连健康检查）
        # 一起排队超时 —— 2026-10-13 线上「一直跳请求超时」就是这个模式。
        # 改为可用 env 调整、默认放宽到 96，避免少数慢请求把整站拖死。
        executor_workers = max(8, int(os.getenv("API_EXECUTOR_MAX_WORKERS", "96") or 96))
        loop.set_default_executor(
            concurrent.futures.ThreadPoolExecutor(
                max_workers=executor_workers,
                thread_name_prefix="api-worker",
            )
        )
        logger.info("[api] 默认执行器线程数 = %s", executor_workers)
    except Exception as exc:  # noqa: BLE001
        logger.warning("事件循环默认执行器调优失败（忽略）: %s", exc)


@asynccontextmanager
async def app_lifespan(app: FastAPI):
    """Initialize and release shared services for the app lifecycle."""
    _tune_concurrency_limits()
    from src.config import get_config

    platform_config = get_config()
    if getattr(platform_config, "stock_platform_enabled", False):
        try:
            from src.stock_platform.database import StockPlatformDatabase

            app.state.stock_platform_database = StockPlatformDatabase.get_instance()
            logger.info("Stock platform schema initialized")
        except Exception as exc:  # noqa: BLE001 - API remains available in degraded mode.
            logger.error("Stock platform database initialization failed: %s", exc)
            app.state.stock_platform_database_error = str(exc)
    runtime_owns_schedule = os.getenv(CLI_SCHEDULER_OWNER_ENV, "").strip().lower() not in {
        "1",
        "true",
        "yes",
        "on",
    }
    # 审计 M9：同进程交接优先走 main 写入的显式 handoff；env 变量保留一个
    # 版本做兼容回落（跨进程部署或旧版 main 未写 handoff 时仍可读取）。
    handoff = pop_runtime_scheduler_handoff()
    if handoff is not None:
        runtime_force_enabled = handoff.force_enabled
        runtime_suppress_start = handoff.suppress_start
        runtime_run_immediately_override = handoff.run_immediately
        runtime_scheduler_args = dict(handoff.args)
    else:
        runtime_force_enabled = os.getenv(RUNTIME_SCHEDULER_FORCE_ENABLED_ENV, "").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        runtime_suppress_start = os.getenv(RUNTIME_SCHEDULER_SUPPRESS_START_ENV, "").strip().lower() in {
            "1",
            "true",
            "yes",
            "on",
        }
        runtime_run_immediately_env = os.getenv(RUNTIME_SCHEDULER_RUN_IMMEDIATELY_ENV)
        runtime_run_immediately_override = (
            None
            if runtime_run_immediately_env is None
            else runtime_run_immediately_env.strip().lower()
            in {"1", "true", "yes", "on"}
        )
        runtime_scheduler_args = _load_runtime_scheduler_args()
    if runtime_suppress_start or not runtime_owns_schedule:
        runtime_run_immediately = False
    elif runtime_run_immediately_override is None:
        runtime_run_immediately = bool(
            getattr(platform_config, "schedule_run_immediately", False)
        )
    else:
        runtime_run_immediately = runtime_run_immediately_override
    os.environ.pop(RUNTIME_SCHEDULER_FORCE_ENABLED_ENV, None)
    os.environ.pop(RUNTIME_SCHEDULER_RUN_IMMEDIATELY_ENV, None)
    os.environ.pop(RUNTIME_SCHEDULER_SUPPRESS_START_ENV, None)
    os.environ.pop(RUNTIME_SCHEDULER_ARGS_ENV, None)
    runtime_scheduler_service = RuntimeSchedulerService(
        owns_schedule=runtime_owns_schedule,
        force_enabled=runtime_force_enabled,
        run_immediately_in_background=True,
        schedule_args_overrides=runtime_scheduler_args,
    )
    app.state.runtime_scheduler_service = runtime_scheduler_service
    if not runtime_suppress_start:
        app.state.runtime_scheduler_service.reconcile_from_config(
            run_immediately=runtime_run_immediately,
        )
    app.state.system_config_service = SystemConfigService(
        runtime_scheduler=app.state.runtime_scheduler_service,
    )

    # --- 开盘前市场分析调度：交易日 08:00-09:30 窗口内自动执行一次 ---
    # 同一交易日通过数据库唯一键去重，多进程并发启动也只生成一份结果。
    try:
        from src.services.pre_market_service import PreMarketAnalysisService

        if PreMarketAnalysisService.is_pre_market_enabled():
            app.state.pre_market_scheduler_thread = (
                PreMarketAnalysisService().start_background_scheduler()
            )
            logger.info("[PreMarket] 开盘前市场分析调度已启动（交易日 08:00-09:30）")
    except Exception as exc:  # noqa: BLE001 - 调度失败不应阻塞服务启动
        logger.warning("[PreMarket] 开盘前市场分析调度启动失败: %s", exc)

    # --- 新股识别与提醒调度：交易日 15:05 后刷新台账并产出窗口提醒 ---
    # 后台线程启动即先休眠，启动路径不同步执行全量仓库扫描。
    try:
        from src.services.new_stock_service import NewStockService

        app.state.new_stock_scheduler_thread = (
            NewStockService().start_background_scheduler()
        )
        logger.info("[NewStock] 新股识别与提醒调度已启动（交易日 15:05 后）")
    except Exception as exc:  # noqa: BLE001 - 调度失败不应阻塞服务启动
        logger.warning("[NewStock] 新股识别与提醒调度启动失败: %s", exc)

    # --- 公共池滚动预热：任何账户点开个股都能直接看到报告 ---
    # 每 900s（可配）在**任务队列空闲**时补一批池子：候选取四价台账最新目标日的全量样本，
    # 跳过仍新鲜的；队列忙则跳过，绝不与用户主动提交的分析抢 FIFO 队列。
    try:
        from src.services.pool_analysis_cache import start_background_scheduler as _start_pool_warmup

        app.state.pool_analysis_scheduler_thread = _start_pool_warmup()
    except Exception as exc:  # noqa: BLE001 - 调度失败不应阻塞服务启动
        logger.warning("[pool] 公共池预热调度启动失败: %s", exc)

    # --- 模拟量化交易：全自动操盘盯盘调度（交易时段内按间隔轮询已开启自动操盘的账户）---
    try:
        from src.sim_trading.scheduler import start_sim_scheduler

        app.state.sim_auto_scheduler = start_sim_scheduler()
        logger.info("[SimTrading] 全自动操盘盯盘调度已启动")
    except Exception as exc:  # noqa: BLE001 - 调度失败不应阻塞服务启动
        logger.warning("[SimTrading] 全自动操盘调度启动失败: %s", exc)

    # --- 智能提醒：告警规则后台评测（原先只在 main.py --schedule 里跑，
    #     --serve-only 部署下规则建了却从不评测，这里补进 API 进程；默认关闭）---
    try:
        from src.services.alert_worker import start_alert_worker

        app.state.alert_worker_thread = start_alert_worker()
    except Exception as exc:  # noqa: BLE001 - 调度失败不应阻塞服务启动
        logger.warning("[AlertWorker] 后台评测启动失败: %s", exc)

    # --- 交易数据监控：LC + 实际/预测 OHLC 偏差三级提醒（默认关闭，交易时段内轮询）---
    try:
        from src.services.trading_monitor import start_trading_monitor

        app.state.trading_monitor_thread = start_trading_monitor()
    except Exception as exc:  # noqa: BLE001 - 调度失败不应阻塞服务启动
        logger.warning("[TradingMonitor] 监控线程启动失败: %s", exc)

    # --- 吸筹秒级监控：盯「现价 vs 吸筹区间」动作（默认关闭，交易时段内轮询）---
    # 与交易监控共用关注池（持仓 ∪ 四价选股 ∪ 自选）和统一提醒总线。
    try:
        from src.services.accumulation_monitor import start_accumulation_monitor

        app.state.accumulation_monitor_thread = start_accumulation_monitor()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[AccumMonitor] 监控线程启动失败: %s", exc)

    # --- 开盘前综合研判（MARKET REVIEW）已移出 API 进程 ---
    # 原先在这里起 `MarketReviewService().start_background_scheduler()`，由 API 进程内的
    # 守护线程在交易日 08:05-09:30（含 09:30 后的 catch-up）执行大盘复盘。该复盘会调用
    # `get_market_stats()`，在东财 spot 接口受限时会回退到新浪全市场分页抓取（约 70 页、
    # 单次约 1 分钟）。2026-10-14 线上事故：重启后调度线程与手动触发并发回退，把 2 核 /
    # 3.5G 的机器打到 load 6+、内存换页，API 全线超时。
    # 现改为由 OS 级计划任务执行（cron / systemd timer 调 `python main.py --market-review`），
    # 与 jiayi 快照、全市场四价等重活保持同一「独立进程」模式；API 只读结果缓存。
    # 手动触发入口（POST /api/v1/analysis/market-review）仍保留，但受共享锁 + 单飞 + 熔断约束。

    # --- 趋势评估台账调度（交易日收盘后 15:05-23:59 生成当日回放台账）---
    # 用于持续校准 K 线走势判断与个股分析预测精准度（walk-forward 回放）。
    try:
        from src.services.trend_evaluation_service import TrendEvaluationService

        if TrendEvaluationService.is_enabled():
            app.state.trend_eval_scheduler_thread = (
                TrendEvaluationService().start_background_scheduler()
            )
            logger.info("[TrendEval] 趋势评估台账调度已启动（交易日 15:05-23:59）")
    except Exception as exc:  # noqa: BLE001 - 调度失败不应阻塞服务启动
        logger.warning("[TrendEval] 趋势评估台账调度启动失败: %s", exc)

    # --- 分钟级预测回放台账调度（交易日收盘后 15:05-23:59 生成当日台账）---
    # walk-forward 回放分钟K线，验证引擎方向命中率与评分分桶校准，驱动阈值再校准。
    try:
        from src.services.intraday_verification_service import IntradayVerificationService

        if IntradayVerificationService.is_enabled():
            app.state.intraday_eval_scheduler_thread = (
                IntradayVerificationService().start_background_scheduler()
            )
            logger.info("[IntradayEval] 分钟级回放台账调度已启动（交易日 15:05-23:59）")
    except Exception as exc:  # noqa: BLE001 - 调度失败不应阻塞服务启动
        logger.warning("[IntradayEval] 分钟级台账调度启动失败: %s", exc)

    # --- 「下一交易日预测」收盘后回测调度（交易日 18:40 起，每个交易日一次）---
    # 回填真实 OHLC 与逐字段偏离、汇总精度与定级（精准/标准/偏离/错误），
    # 并导出当日 CSV 快照。台账不可修改、滚动保留一月。
    try:
        from src.services.kronos import next_day_ledger as _next_day_ledger

        if _next_day_ledger.is_backtest_enabled():
            app.state.next_day_backtest_scheduler_thread = _next_day_ledger.start_backtest_scheduler()
            logger.info("[NDL] 下一交易日预测回测调度已启动（交易日 18:40 起）")
    except Exception as exc:  # noqa: BLE001 - 调度失败不应阻塞服务启动
        logger.warning("[NDL] 下一交易日预测回测调度启动失败: %s", exc)

    # --- 全盘留存调度（交易日 19:10 起跑一遍全市场 Tier 2，约 1 小时）---
    # 目的：攒全市场「预测 vs 实际」样本做历史回测。Kronos 单只 ~37 秒跑不完全盘，
    # 所以全盘走 Tier 2（engine-v3，~0.73 秒/只），行里用 engine_tier 标注来源，
    # 回测时按来源分别统计偏离，不和 Kronos 的留存混算。
    try:
        from src.services.kronos import next_day_ledger as _ndl_market

        if _ndl_market.is_market_retention_enabled():
            app.state.market_retention_scheduler_thread = _ndl_market.start_market_retention_scheduler()
            logger.info("[NDL] 全盘留存调度已启动（交易日 19:10 起，约 1 小时）")
    except Exception as exc:  # noqa: BLE001 - 调度失败不应阻塞服务启动
        logger.warning("[NDL] 全盘留存调度启动失败: %s", exc)

    # --- 分钟级动态预测执行调度（交易日盘中 09:30-11:30 / 13:00-15:00）---
    # 周期轮询盯盘池（锁仓 + INTRADAY_WATCH_CODES），生成入场/离场/止损/止盈信号并推送。
    # 必须与 /api/v1/intraday/watch 端点共用同一实例：否则面板读不到调度写下的观测，
    # 「引擎已完成 N 轮」会永远显示 0，且每次轮询都对整池重抓分钟K/行情。
    try:
        from src.services.intraday_execution_service import (
            IntradayExecutionService,
            get_shared_service,
        )

        if IntradayExecutionService.is_enabled():
            app.state.intraday_exec_scheduler_thread = (
                get_shared_service().start_background_scheduler()
            )
            logger.info("[IntradayExec] 盘中分钟级盯盘调度已启动（交易日 09:30-11:30 / 13:00-15:00）")
    except Exception as exc:  # noqa: BLE001 - 调度失败不应阻塞服务启动
        logger.warning("[IntradayExec] 盘中盯盘调度启动失败: %s", exc)

    # --- 盘后信号统计台账调度（交易日 15:05-23:59，每日一次）---
    # 复用信号复盘口径聚合多日命中率，出现「建议收紧/调参草案」时推送提醒，
    # 驱动执行门槛调优（INTRADAY_SIGNAL_STATS_ENABLED=true 开启）。
    try:
        from src.services.signal_stats_service import SignalStatsService

        if SignalStatsService.is_enabled():
            app.state.signal_stats_scheduler_thread = (
                SignalStatsService().start_background_scheduler()
            )
            logger.info("[SignalStats] 盘后信号统计台账调度已启动（交易日 15:05-23:59）")
    except Exception as exc:  # noqa: BLE001 - 调度失败不应阻塞服务启动
        logger.warning("[SignalStats] 盘后台账调度启动失败: %s", exc)

    # --- 验证→学习 影子提案调度（智能系统 S2，默认关闭）---
    # 从决策信号 outcome 台账装配样本，跑出影子权重提案写入独立账本；
    # 绝不改生产权重、不提供 apply 入口（SHADOW_LEARNING_ENABLED=true 开启）。
    try:
        from src.services.outcome_learning_service import OutcomeLearningService

        if OutcomeLearningService.is_enabled():
            app.state.shadow_learning_scheduler_thread = (
                OutcomeLearningService().start_background_scheduler()
            )
            logger.info("[ShadowLearning] 验证→学习影子提案调度已启动（仅写影子账本）")
    except Exception as exc:  # noqa: BLE001 - 调度失败不应阻塞服务启动
        logger.warning("[ShadowLearning] 影子提案调度启动失败: %s", exc)

    # --- 影子权重 A/B 对照调度（智能系统 S3，默认关闭）---
    # 门槛判定通过的影子提案才进入 A/B 对照，仅记录分数差、绝不改生产权重；
    # 关开关即回滚（SHADOW_AB_ENABLED=true 开启）。
    try:
        from src.services.shadow_ab_service import ShadowABService

        if ShadowABService.is_enabled():
            app.state.shadow_ab_scheduler_thread = (
                ShadowABService().start_background_scheduler()
            )
            logger.info("[ShadowAB] 影子权重 A/B 对照调度已启动（仅对照不改生产）")
    except Exception as exc:  # noqa: BLE001 - 调度失败不应阻塞服务启动
        logger.warning("[ShadowAB] A/B 对照调度启动失败: %s", exc)

    # --- 融合预测验证调度（交易日收盘后 15:05-23:59）---
    # 同步开盘前综合研判个股预测并用未来真实收盘价验证方向命中，
    # 形成「技术×资讯×价值」融合预测的独立命中率台账。
    try:
        from src.services.prediction_verification_service import PredictionVerificationService

        if PredictionVerificationService.is_enabled():
            app.state.pred_verify_scheduler_thread = (
                PredictionVerificationService().start_background_scheduler()
            )
            logger.info("[PredVerify] 融合预测验证调度已启动（交易日 15:05-23:59）")
    except Exception as exc:  # noqa: BLE001 - 调度失败不应阻塞服务启动
        logger.warning("[PredVerify] 融合预测验证调度启动失败: %s", exc)

    # --- 预测漂移告警调度（交易日收盘后，默认15:10起）---
    try:
        from src.services.prediction_drift_alert_service import PredictionDriftAlertService
        if os.getenv("DRIFT_ALERT_ENABLED", "true").lower() in ("true", "1", "yes", "on"):
            app.state.drift_alert_scheduler_thread = (
                PredictionDriftAlertService().start_scheduler()
            )
            logger.info("[DriftAlert] 预测漂移告警调度已启动")
    except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第九批）
        logger.warning("[DriftAlert] 预测漂移告警调度启动失败: %s", exc)

    # --- 开盘后 25 分钟预测偏差校验 + 二次推演（交易日 09:55-14:50）---
    # 固定预测 vs 实际开盘/高低/现价对照；超阈值 → 告警 + 用盘中量能/资金流重算
    # 当日剩余时段四价，并向盘中交易模块推送「预测不准」提醒（PREDICTION_DEVIATION_GUARD_ENABLED）。
    try:
        from src.services.prediction_deviation_guard import start_background_scheduler

        app.state.deviation_guard_scheduler_thread = start_background_scheduler()
        if app.state.deviation_guard_scheduler_thread is not None:
            logger.info("[DeviationGuard] 开盘 25 分钟预测偏差校验调度已启动（交易日 09:55-14:50）")
    except Exception as exc:  # noqa: BLE001 - 调度失败不应阻塞服务启动
        logger.warning("[DeviationGuard] 偏差校验调度启动失败: %s", exc)

    # --- 大盘天气 / 次日预报公共池的后台刷新 ---
    # 全站共用一份快照（落 data/weather_pool.db）：读的人零计算，没人看的时候也在更新；
    # 用户点「刷新」会把最新结果写回这一份，所有用户立刻看到同一份数据（2026-10-16 用户要求）。
    try:
        from api.v1.endpoints.weather import weather_pool_jobs
        from src.services.weather_pool import start_weather_pool_scheduler

        app.state.weather_pool_scheduler_thread = start_weather_pool_scheduler(weather_pool_jobs())
        if app.state.weather_pool_scheduler_thread is not None:
            logger.info("[WeatherPool] 大盘天气/次日预报公共池后台刷新已启动")
    except Exception as exc:  # noqa: BLE001 - 调度失败不应阻塞服务启动
        logger.warning("[WeatherPool] 公共池后台刷新启动失败: %s", exc)

    # --- 盘中「动态四价」留痕的盘后闭环：回填当日实际 + 逐检查点精度汇总 ---
    # 留痕只是原料，"回填+汇总"才是可读结论；靠人工想起来跑必然会断档（2026-10-16 收尾）。
    try:
        from src.services.intraday_four_price_ledger import start_verify_scheduler

        app.state.intraday_ledger_scheduler_thread = start_verify_scheduler()
        if app.state.intraday_ledger_scheduler_thread is not None:
            logger.info("[intraday-ledger] 盘后自动回填/汇总已启动")
    except Exception as exc:  # noqa: BLE001
        logger.warning("[intraday-ledger] 盘后闭环启动失败: %s", exc)

    # --- 模块自动验收闭环：全市场台账 / 下一交易日预测 ---
    # 定时自检 → 自动修复（补写台账 / 回填实际 / 重算四价）→ 复检 → 审计留痕。
    # 数据断档、字段缺失不再依赖人肉发现（ACCEPTANCE_ENABLED=false 可整体关闭）。
    try:
        from src.services.acceptance import start_acceptance_scheduler

        app.state.acceptance_scheduler_thread = start_acceptance_scheduler()
        if app.state.acceptance_scheduler_thread is not None:
            logger.info("[acceptance] 模块自动验收闭环已启动")
    except Exception as exc:  # noqa: BLE001 - 调度失败不应阻塞服务启动
        logger.warning("[acceptance] 自动验收调度启动失败: %s", exc)

    # Initialize managers for Web node logic
    try:
        await redis_manager.initialize()
        app.state.redis_available = True
    except Exception as redis_error:  # noqa: BLE001 - 降级已留痕（审计 H3 第九批）
        app.state.redis_available = False
        logger.warning(
            "Redis is unavailable; starting API with degraded cache/task coordination: %s",
            redis_error,
        )
    await mongo_manager.initialize()
    await _reconcile_orphaned_screening_tasks()

    # --- Agent Nodes（后台异步启动，不阻塞端口就绪） ---
    # 节点启动会把整条 src.agent_core 链拉进来（导入约 2s）+ 逐个 start()，
    # 原先全部卡在 lifespan 的 yield 之前，直接拉长发布重启的不可用窗口。
    # 这些节点只服务后台任务，HTTP 接口不依赖它们「已就绪」，故放到后台任务里，
    # 并通过 app.state.agent_nodes_ready 暴露就绪状态。
    app.state.agent_nodes = []
    app.state.agent_tasks = []
    app.state.agent_nodes_ready = False

    async def _start_agent_nodes_background(app) -> None:
        import importlib

        # 节点按需导入：被 DSA_DISABLED_AGENT_NODES 关掉的节点连 import 都不做，
        # 避免把 DataSync 那一整条 collector 链拉进 API 进程。
        node_modules = {
            "ListenerNode": "src.nodes.listener.node",
            "DataSyncNode": "src.nodes.data_sync.node",
            "InferenceNode": "src.nodes.inference.node",
            "BacktestNode": "src.nodes.backtest_engine.node",
            "MCPNode": "src.nodes.mcp.node",
        }

        raw_disabled = os.getenv("DSA_DISABLED_AGENT_NODES", "") or ""
        disabled = {item.strip().lower() for item in raw_disabled.split(",") if item.strip()}

        app.state.agent_nodes = []
        for class_name, module_path in node_modules.items():
            if class_name.lower() in disabled:
                logger.info(
                    "Agent Node %s 已通过 DSA_DISABLED_AGENT_NODES 跳过启动（由外部服务承载）",
                    class_name,
                )
                continue
            try:
                node_cls = getattr(importlib.import_module(module_path), class_name)
                app.state.agent_nodes.append(node_cls())
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第九批）
                logger.warning(f"Failed to import Agent Node {class_name}: {e}")

        for node in app.state.agent_nodes:
            try:
                await node.start()
                hb_task = asyncio.create_task(node._start_heartbeat())
                run_task = asyncio.create_task(node.run())
                app.state.agent_tasks.append(hb_task)
                app.state.agent_tasks.append(run_task)
                logger.info(f"Agent Node {node.__class__.__name__} started successfully.")
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第九批）
                # 可选节点（如依赖 Milvus 的 Inference/MCP）未配置时失败属预期降级，不视为错误
                logger.warning(f"Failed to start Agent Node {node.__class__.__name__}: {e}")
        app.state.agent_nodes_ready = True
        logger.info("Agent Nodes 后台启动完成")

    app.state.agent_bootstrap_task = asyncio.create_task(_start_agent_nodes_background(app))

    _schedule_stock_index_background_refresh(app, "startup")

    async def _prewarm_market_force_payloads() -> None:
        """启动后在后台预热势力图快照的内存缓存与预压缩字节。

        不预热的话，服务重启后第一次点「行业势力图」会走线程池冷路径
        （读 2.3MB JSON + 序列化 + 压缩），在 2 核机器上与其它重接口一起
        排队时实测可达 5-8s；预热后这次请求命中内存，直接同步返回。
        """
        await asyncio.sleep(3)
        try:
            from src.services.market_force_map_service import (
                load_snapshot,
                load_snapshot_payloads,
            )

            await asyncio.to_thread(load_snapshot)
            payloads = await asyncio.to_thread(load_snapshot_payloads, False)
            if payloads:
                logger.info(
                    "[market-force] 势力图瘦包预热完成: raw=%dB br=%dB etag=%s",
                    len(payloads[1]),
                    len(payloads[3] or b""),
                    payloads[0],
                )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[market-force] 势力图快照预热失败: %s", exc)

    app.state.market_force_prewarm_task = asyncio.create_task(
        _prewarm_market_force_payloads()
    )

    async def _prewarm_industry_flow_loop() -> None:
        """预热行业资金流默认视图（1d / min_members=3），并在面板打开期间保持热缓存。

        该接口结果缓存 60s，前端打开资金流视图时每 15s 轮询一次；不保活的话每次
        缓存过期都会让下一次轮询重读仓库并重建聚合（线上实测 ~0.6~1.2s）。
        这里只在最近 180s 内有真实访问时才强制重建（45s 一次，留出 TTL 余量），
        面板关闭后自动停手，避免常态占 CPU。
        """
        import time

        from src.services.industry_flow_service import (
            build_industry_flow_graph,
            user_access_age_seconds,
        )

        await asyncio.sleep(5)
        try:
            await build_industry_flow_graph(period="1d", min_members=3)
            logger.info("[industry-flow] 行业资金流默认视图预热完成")
        except Exception as exc:  # noqa: BLE001
            logger.warning("[industry-flow] 行业资金流预热失败: %s", exc)

        while True:
            await asyncio.sleep(45)
            age = user_access_age_seconds()
            if age is None or age > 180:
                continue
            started = time.monotonic()
            try:
                await build_industry_flow_graph(
                    period="1d", min_members=3, force_refresh=True
                )
                logger.info(
                    "[industry-flow] 保活预热完成: build=%.2fs",
                    time.monotonic() - started,
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("[industry-flow] 行业资金流保活预热失败: %s", exc)

    app.state.industry_flow_prewarm_task = asyncio.create_task(
        _prewarm_industry_flow_loop()
    )
    app.state.stock_value_assessment_task = asyncio.create_task(
        _stock_value_assessment_window_loop()
    )
    app.state.market_quant_precompute_task = asyncio.create_task(
        _market_quant_precompute_loop()
    )
    # 每交易日 15:40 刷新一遍自选股分析报告（静默落库，不推送）
    app.state.daily_analysis_task = asyncio.create_task(_daily_analysis_loop())
    # WebSocket 实时行情推送循环：订阅股票 → 批量拉取 → 广播推送
    from src.nodes.web.market_ticker import market_ticker_loop

    app.state.market_ticker_task = asyncio.create_task(market_ticker_loop())
    try:
        yield
    finally:
        # --- Stop Agent Nodes ---
        # 先取消后台 bootstrap（可能还在导入/启动），避免节点刚起来就漏进关闭流程
        bootstrap_task = getattr(app.state, "agent_bootstrap_task", None)
        if bootstrap_task is not None and not bootstrap_task.done():
            bootstrap_task.cancel()
            with suppress(asyncio.CancelledError):
                await bootstrap_task

        agent_tasks = getattr(app.state, "agent_tasks", [])
        for task in agent_tasks:
            if not task.done():
                task.cancel()

        market_ticker_task = getattr(app.state, "market_ticker_task", None)
        if market_ticker_task is not None and not market_ticker_task.done():
            market_ticker_task.cancel()

        agent_nodes = getattr(app.state, "agent_nodes", [])
        for node in agent_nodes:
            try:
                await node.stop()
                logger.info(f"Agent Node {node.__class__.__name__} stopped.")
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第九批）
                logger.error(f"Error stopping Agent Node {node.__class__.__name__}: {e}")

        await mongo_manager.shutdown()
        await redis_manager.shutdown()

        refresh_task = getattr(app.state, "stock_index_refresh_task", None)
        if refresh_task is not None and not refresh_task.done():
            refresh_task.cancel()
            with suppress(asyncio.CancelledError):
                await refresh_task
        value_assessment_task = getattr(app.state, "stock_value_assessment_task", None)
        if value_assessment_task is not None and not value_assessment_task.done():
            value_assessment_task.cancel()
            with suppress(asyncio.CancelledError):
                await value_assessment_task
        market_quant_task = getattr(app.state, "market_quant_precompute_task", None)
        if market_quant_task is not None and not market_quant_task.done():
            market_quant_task.cancel()
            with suppress(asyncio.CancelledError):
                await market_quant_task
        daily_analysis_task = getattr(app.state, "daily_analysis_task", None)
        if daily_analysis_task is not None and not daily_analysis_task.done():
            daily_analysis_task.cancel()
            with suppress(asyncio.CancelledError):
                await daily_analysis_task
        prewarm_task = getattr(app.state, "market_force_prewarm_task", None)
        if prewarm_task is not None and not prewarm_task.done():
            prewarm_task.cancel()
            with suppress(asyncio.CancelledError):
                await prewarm_task
        if hasattr(app.state, "system_config_service"):
            delattr(app.state, "system_config_service")
        runtime_scheduler = getattr(app.state, "runtime_scheduler_service", None)
        if runtime_scheduler is not None:
            runtime_scheduler.stop()
            delattr(app.state, "runtime_scheduler_service")

        # --- Stop Acceptance Scheduler ---
        # 自动验收调度会启动子线程执行全市场修复，其中部分路径会重新调用
        # DatabaseManager.get_instance()；若不在 shutdown 停止，遗留线程会在
        # 后续测试 chdir 后在临时目录创建并锁定 stock_analysis.db（WinError 32）。
        try:
            from src.services.acceptance import stop_acceptance_scheduler

            stop_acceptance_scheduler(timeout=5.0)
        except Exception as exc:  # noqa: BLE001 - shutdown 阶段不抛异常
            logger.warning("[acceptance] 停止自动验收调度失败: %s", exc)

        # --- Stop Pool Warmup Scheduler ---
        # 公共池预热同样会在循环内调用 get_global_instance()，需在 shutdown 停止
        # 并让其使用首次缓存的 db，避免 chdir 后在临时目录建库锁库。
        try:
            from src.services.pool_analysis_cache import stop_warmup_scheduler

            stop_warmup_scheduler()
        except Exception as exc:  # noqa: BLE001 - shutdown 阶段不抛异常
            logger.warning("[pool] 停止公共池预热调度失败: %s", exc)


def create_app(static_dir: Optional[Path] = None) -> FastAPI:
    """
    创建并配置 FastAPI 应用实例
    
    Args:
        static_dir: 静态文件目录路径（可选，默认为项目根目录下的 static）
        
    Returns:
        配置完成的 FastAPI 应用实例
    """
    # 默认静态文件目录
    _register_frontend_asset_mime_types()

    if static_dir is None:
        static_dir = Path(__file__).parent.parent / "static"

    # 创建 FastAPI 实例
    docs_enabled = _api_docs_enabled()
    app = FastAPI(
        title="Daily Stock Analysis API",
        description=(
            "A股/港股/美股自选股智能分析系统 API\n\n"
            "## 功能模块\n"
            "- 股票分析：触发 AI 智能分析\n"
            "- 历史记录：查询历史分析报告\n"
            "- 股票数据：获取行情数据\n\n"
            "## 认证方式\n"
            "支持可选管理员认证：ADMIN_AUTH_ENABLED=true 时，除登录、状态、健康检查外，"
            "/api/v1/*、/docs、/openapi.json 需要有效管理员会话 Cookie；关闭时不强制认证。"
        ),
        version="1.0.0",
        lifespan=app_lifespan,
        docs_url="/docs" if docs_enabled else None,
        redoc_url="/redoc" if docs_enabled else None,
        openapi_url="/openapi.json" if docs_enabled else None,
    )

    # ============================================================
    # CORS 配置
    # ============================================================

    allowed_origins = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "capacitor://localhost",
    ]

    # 从环境变量添加额外的允许来源
    extra_origins = os.environ.get("CORS_ORIGINS", "")
    if extra_origins:
        allowed_origins.extend([o.strip() for o in extra_origins.split(",") if o.strip()])

    # 允许所有来源（开发/演示用）
    _assert_cors_production_lockdown()
    allow_all_origins = os.environ.get("CORS_ALLOW_ALL", "").lower() == "true"
    allow_credentials = not allow_all_origins
    if allow_all_origins:
        _warn_if_open_cors_without_auth()
        _warn_if_open_cors_on_public_bind()
        allowed_origins = ["*"]

    app.add_middleware(
        CORSMiddleware,
        allow_origins=allowed_origins,
        allow_credentials=allow_credentials,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ============================================================
    # GZip Compression (Skip for SSE streams)
    # ============================================================
    class SSECompatibleGZipMiddleware:
        """GZip 中间件：对 SSE(text/event-stream) 流式响应跳过压缩。

        判定改为「请求 Accept 头 + 响应 Content-Type」，不再依赖 URL 子串
        （/stream、/tasks/）——后者会漏掉 /api/v1/platform/events 这类名称
        不含关键字的 SSE 端点。命中 SSE 时完全透传，避免流式响应被 GZip
        缓冲/改写 Content-Length；其余响应仍由 GZipMiddleware 压缩，其内部
        已按响应 Content-Type 排除 text/event-stream。
        """

        def __init__(self, app, minimum_size: int = 500):
            self.app = app
            self.gzip = GZipMiddleware(app, minimum_size=minimum_size)

        async def __call__(self, scope, receive, send):
            if scope["type"] == "http":
                accept = dict(scope.get("headers") or ()).get(b"accept", b"").decode("latin-1")
                if "text/event-stream" in accept.lower():
                    await self.app(scope, receive, send)
                    return
            await self.gzip(scope, receive, send)

    app.add_middleware(SSECompatibleGZipMiddleware, minimum_size=500)

    # 统一响应包络（opt-in）：默认关闭，零行为变化。开启时对 /api/v1/ 的 2xx
    # JSON 响应统一包 {success,message,data}；需在 GZip 之后注册使其位于压缩
    # 外层之前，拿到未压缩 body。前端配套双模解包拦截器可透明还原。
    add_response_envelope_middleware(app)

    add_auth_middleware(app)
    add_platform_user_data_scope_middleware(app)

    # 请求上下文中间件最后注册 => 位于调用栈最外层，
    # 保证鉴权 401 / CORS 预检等响应同样带上 X-Request-ID。
    add_request_context_middleware(app)
    # 安全响应头注册在最外层，确保 401 / 404 / 静态资源等响应也带 nosniff 等头。
    add_security_headers_middleware(app)

    # 注册路由
    # ============================================================

    app.include_router(api_v1_router, prefix="/api/v1")
    add_error_handlers(app)

    # --- Register Web Node Routers ---
    # 量化回测由 src/nodes/web/api/backtest.py 提供（dsa-web 使用）
    app.include_router(sa_backtest_router, prefix="/api/v1", tags=["量化回测"])
    app.include_router(sa_websocket_router)
    # ---------------------------------

    # ============================================================
    # 根路由和健康检查
    # ============================================================

    has_frontend = static_dir.exists() and (static_dir / "index.html").exists()

    if has_frontend:
        # Surface bundle inconsistencies as soon as the app starts so that
        # blank-page reports (#1064 / #1065 / #1050) can be diagnosed from
        # logs/desktop.log instead of via browser devtools.
        _check_frontend_assets_consistency(static_dir)

        @app.get("/", include_in_schema=False)
        async def root(request: Request):
            """根路由 - 返回前端页面；产物在运行期被移除时回退到 API 引导页"""
            if not (static_dir / "index.html").exists():
                return HTMLResponse(
                    "<html><head><meta charset='utf-8'><title>DSA API</title></head><body>"
                    "<h1>DSA API</h1><p>Web UI is not available. "
                    "Visit <a href='/docs'>/docs</a> for the API documentation.</p>"
                    "</body></html>"
                )
            return await _frontend_index_response(static_dir, request)
    else:
        _FRONTEND_NOT_BUILT_HTML = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>DSA API</title>
<style>
  *{margin:0;padding:0;box-sizing:border-box}
  body{min-height:100vh;display:flex;align-items:center;justify-content:center;
       background:#0a0e17;color:#e2e8f0;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,monospace}
  .card{max-width:580px;padding:2.5rem;border:1px solid #1e293b;border-radius:12px;background:#111827}
  h1{font-size:1.25rem;color:#38bdf8;margin-bottom:.75rem}
  p{font-size:.9rem;line-height:1.7;color:#94a3b8;margin-bottom:.5rem}
  code{background:#1e293b;padding:2px 8px;border-radius:4px;font-size:.85rem;color:#67e8f9}
  .hint{margin-top:1.25rem;padding:.75rem 1rem;border-left:3px solid #f59e0b;background:#1c1917;border-radius:0 6px 6px 0}
  .hint p{color:#fbbf24;margin:0}
  a{color:#38bdf8;text-decoration:none}
  a:hover{text-decoration:underline}
  .status{margin-top:1rem;font-size:.8rem;color:#475569}
</style></head><body><div class="card">
<h1>DSA API</h1>
<p>API is running. The Web UI source has been removed from this repository.</p>
<p>Use the interactive API documentation below.</p>
<div class="hint"><p>Visit <a href="/docs">/docs</a> for the interactive API documentation.</p></div>
<p class="status">API Version 1.0.0 &bull; <a href="/api/health">/api/health</a></p>
</div></body></html>"""

        @app.get("/", include_in_schema=False)
        async def root():
            """根路由 - 无前端构建产物时返回 API 引导页面"""
            return HTMLResponse(content=_FRONTEND_NOT_BUILT_HTML)

    @app.get(
        "/health",
        response_model=HealthResponse,
        tags=["Health"],
        summary="健康检查",
        description="用于负载均衡器或监控系统检查服务状态（主探针）"
    )
    @app.get(
        "/api/health",
        response_model=HealthResponse,
        tags=["Health"],
        summary="健康检查（兼容入口，已弃用）",
        description="兼容旧客户端；请使用 /health 或 /api/v1/health",
        deprecated=True,
        include_in_schema=True,
    )
    async def health_check() -> HealthResponse:
        """健康检查接口"""
        return HealthResponse(
            status="ok",
            timestamp=datetime.now().isoformat()
        )

    def _stock_index_candidate_paths() -> tuple[Path, ...]:
        local_candidates = (static_dir / _STOCK_INDEX_FILENAME,)
        local_path = next((path for path in local_candidates if path.is_file()), None)
        if local_path is None:
            return (get_remote_stock_index_cache_path(),)
        return (
            get_remote_stock_index_cache_path(),
            local_path,
        )

    def _find_existing_stock_index_path() -> Optional[Path]:
        remote_cache_path = get_remote_stock_index_cache_path()
        return find_existing_stock_index_path(
            _stock_index_candidate_paths(),
            remote_cache_path=remote_cache_path,
        )

    @app.api_route(
        f"/{_STOCK_INDEX_FILENAME}",
        methods=["GET", "HEAD"],
        include_in_schema=False,
    )
    async def serve_stock_index(request: Request):
        """Serve the freshest available stock autocomplete index."""
        _schedule_stock_index_background_refresh(app, "serve-stock-index")

        index_path = _find_existing_stock_index_path()
        if index_path is None:
            return Response(
                content="stock index not found",
                status_code=404,
                media_type="text/plain",
            )
        return await _static_file_response(
            index_path,
            request=request,
            media_type="application/json",
            headers=_STOCK_INDEX_HEADERS,
            precompress=True,
        )

    def custom_openapi():
        if app.openapi_schema:
            return app.openapi_schema
        schema = get_openapi(
            title=app.title,
            version=app.version,
            description=app.description,
            routes=app.routes,
        )
        components = schema.setdefault("components", {})
        components.setdefault("securitySchemes", {})["AdminSessionCookie"] = {
            "type": "apiKey",
            "in": "cookie",
            "name": "dsa_session",
        }
        for path, path_item in schema.get("paths", {}).items():
            if not path.startswith("/api/v1/decision-signals"):
                continue
            for operation in path_item.values():
                if isinstance(operation, dict):
                    operation["security"] = [{"AdminSessionCookie": []}]
        app.openapi_schema = schema
        return schema

    app.openapi = custom_openapi

    # 按市场切分的索引分片：core = 非美股，us = 美股。
    # 前端首屏只拉 core，美股部分在用户聚焦搜索框时再拉，避免首屏就付整包。
    # 之所以在后端过滤而不是拆数据文件：索引由上游仓库每 48 小时刷新覆盖
    # （见 src/services/stock_index_remote_service.py），拆本地文件会被刷新抹掉。
    _STOCK_INDEX_PART_MARKETS = {
        "core": frozenset({"CN", "HK", "BSE", "JP", "KR"}),
        "us": frozenset({"US"}),
    }
    _stock_index_part_cache: dict = {}

    def _read_stock_index_part(index_path: Path, part: str) -> tuple:
        """读取完整索引并按市场过滤；结果按源文件 stat 缓存，避免每次重解析。

        同时缓存 gzip / brotli 预压缩字节：整包 3.3MB，压缩一次留用比每个请求
        现压（GZipMiddleware 默认 9 级）省下 1s 级 CPU；br 还能再少传 15%。
        """
        stat = index_path.stat()
        cache_key = (str(index_path), stat.st_mtime_ns, stat.st_size, part)
        cached = _stock_index_part_cache.get(cache_key)
        if cached is not None:
            return cached
        rows = json.loads(index_path.read_bytes())
        markets = _STOCK_INDEX_PART_MARKETS[part]

        def _market_of(row) -> Optional[str]:
            if isinstance(row, dict):
                return row.get("market")
            if isinstance(row, (list, tuple)) and len(row) > 6:
                return row[6]
            return None

        kept = [row for row in rows if _market_of(row) in markets] if isinstance(rows, list) else []
        payload = json.dumps(kept, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        etag = f'"{stat.st_mtime_ns:x}-{stat.st_size:x}-{part}"'
        gz, br = encode_payloads(payload)
        _stock_index_part_cache.clear()
        _stock_index_part_cache[cache_key] = (payload, etag, gz, br)
        return payload, etag, gz, br

    @app.api_route(
        "/stocks.index.{part}.json",
        methods=["GET", "HEAD"],
        include_in_schema=False,
    )
    async def serve_stock_index_part(part: str, request: Request):
        """按市场过滤的索引分片（core / us），供前端按需加载。"""
        if part not in _STOCK_INDEX_PART_MARKETS:
            return Response(
                content="unknown stock index part",
                status_code=404,
                media_type="text/plain",
            )
        index_path = _find_existing_stock_index_path()
        if index_path is None:
            return Response(
                content="stock index not found",
                status_code=404,
                media_type="text/plain",
            )
        try:
            payload, etag, gz, br = await asyncio.get_running_loop().run_in_executor(
                _STATIC_FILE_EXECUTOR, _read_stock_index_part, index_path, part
            )
        except (OSError, ValueError) as exc:
            logger.warning("[stock-index] failed to build part %r: %s", part, exc)
            return Response(
                content="stock index unreadable",
                status_code=500,
                media_type="text/plain",
            )
        headers = dict(_STOCK_INDEX_HEADERS)
        headers["ETag"] = etag
        # 304 无响应体，不得携带 Content-Length（否则 uvicorn 抛
        # "Response content shorter than Content-Length"）。
        if request.headers.get("if-none-match") == etag:
            return Response(status_code=304, headers=headers)
        encoding = pick_encoding(request.headers.get("accept-encoding"))
        if encoding == "br" and br is not None:
            payload = br
        elif encoding == "gzip":
            payload = gz
        else:
            encoding = None
        headers["Content-Length"] = str(len(payload))
        if encoding is not None:
            headers["Content-Encoding"] = encoding
            headers["Vary"] = "Accept-Encoding"
        if request.method == "HEAD":
            return Response(status_code=200, headers=headers)
        return Response(content=payload, media_type="application/json", headers=headers)

    # ============================================================
    # 静态文件托管（前端 SPA）
    # ============================================================

    if has_frontend:
        # Serve `/assets/*` explicitly so that misses return a plain-text
        # 404 with the correct Content-Type instead of the default JSON
        # error response. JSON for a JS/CSS request is what masked the
        # blank-page root cause in #1064; here we make it obvious that the
        # static file simply does not exist on disk.
        assets_dir = static_dir / "assets"

        # 不再用 StaticFiles：它内部取 stat / 读文件同样要抢那 24 个槽位，
        # 统一改由 _static_file_response 走静态专用线程池。

        # 生产环境禁止暴露 source map：
        # 149 个 .map 文件共 15.88 MB（占静态目录 76%），且会把未压缩源码
        # 直接暴露给任何能访问站点的人。vite 构建仍保留 sourceMappingURL 注释，
        # 浏览器打开 DevTools 会自动请求；这里统一返回 404，既堵住源码泄露，
        # 也省掉跨境链路上 15.88 MB 的无意义下载。
        _BLOCKED_ASSET_SUFFIXES = frozenset({".map"})

        def _is_blocked_asset(asset_path: str) -> bool:
            return Path(asset_path).suffix.lower() in _BLOCKED_ASSET_SUFFIXES

        @app.api_route(
            "/assets/{asset_path:path}",
            methods=["GET", "HEAD"],
            include_in_schema=False,
        )
        async def serve_asset(request: Request, asset_path: str):
            if _is_blocked_asset(asset_path):
                return Response(
                    content="not found",
                    status_code=404,
                    media_type="text/plain",
                )
            file_path = _resolve_asset_path(assets_dir, asset_path)
            if file_path is None:
                return Response(
                    content="not found",
                    status_code=404,
                    media_type="text/plain",
                )
            if file_path.is_file():
                # JS/CSS 走预压缩缓存：文件名自带内容 hash（immutable），
                # 按 ETag 缓存 gzip/brotli 字节后，命中即直发，避免每次请求
                # 都让 GZipMiddleware 现压一遍（大文件在 2 核机器上 1s 级 CPU）。
                media_type = _frontend_asset_media_type(asset_path)
                precompress = media_type in _FRONTEND_ASSET_MEDIA_TYPES.values()
                return await _static_file_response(
                    file_path,
                    request=request,
                    media_type=media_type,
                    headers=_FRONTEND_ASSET_LONG_CACHE_HEADERS,
                    precompress=precompress,
                )
            return Response(
                content="asset not found",
                status_code=404,
                media_type=_missing_asset_media_type(asset_path),
            )

        # GET /api/... 未命中任何路由时会被 SPA fallback 捕获，使 Starlette 的
        # 方法不匹配（Match.PARTIAL）无法自动转成 405。惰性缓存一次 OpenAPI
        # 路径→允许方法映射，仅当路径命中已注册 API 模板但当前方法不被允许时
        # 返回标准 405 + Allow；其余仍保持原 404 not_found 语义，不破坏既有契约。
        _api_allowed_methods_cache: List = []

        def _api_allowed_methods_for(path: str):
            if not _api_allowed_methods_cache:
                from starlette.routing import compile_path
                compiled = []
                _http_methods = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}
                for tpl, ops in app.openapi().get("paths", {}).items():
                    regex, _, _ = compile_path(tpl)
                    methods = {m.upper() for m in ops if m.upper() in _http_methods}
                    if methods:
                        compiled.append((regex, methods))
                _api_allowed_methods_cache.append(compiled)
            target = "/" + path.lstrip("/")
            allowed = set()
            for regex, methods in _api_allowed_methods_cache[0]:
                if regex.match(target):
                    allowed |= methods
            return allowed or None

        # SPA 路由回退
        @app.get("/{full_path:path}", include_in_schema=False)
        async def serve_spa(request: Request, full_path: str):
            """SPA 路由回退 - 非 API 路由返回 index.html"""
            if full_path == "api" or full_path.startswith("api/"):
                allowed = _api_allowed_methods_for(full_path)
                if allowed and request.method.upper() not in allowed:
                    return JSONResponse(
                        status_code=405,
                        content={
                            "error": "method_not_allowed",
                            "message": f"Method {request.method} not allowed on /{full_path}",
                        },
                        headers={"Allow": ", ".join(sorted(allowed))},
                    )
                return JSONResponse(
                    status_code=404,
                    content={"error": "not_found", "message": f"API endpoint /{full_path} not found"}
                )

            # 旧版前端可能已经注册了长期缓存 Service Worker。即使当前已经停用
            # PWA，也必须返回可执行脚本让旧 Worker 注销并清理缓存，不能回退成
            # index.html，否则浏览器会一直用旧 bundle 遮挡新版本。
            if full_path == "sw.js":
                return Response(
                    content=_SW_KILL_SWITCH_JS,
                    media_type="text/javascript",
                    headers=_FRONTEND_INDEX_NO_CACHE_HEADERS,
                )
            if full_path == "registerSW.js":
                return Response(
                    content="/* Service Worker registration disabled */",
                    media_type="text/javascript",
                    headers=_FRONTEND_INDEX_NO_CACHE_HEADERS,
                )

            # Reuse the same containment check as /assets/* so that requests
            # like `/%2e%2e/%2e%2e/etc/passwd` cannot escape static_dir via
            # the SPA fallback. Starlette's :path converter does not collapse
            # `..` segments, so static_dir / full_path can resolve outside
            # the bundle root if served unchecked.
            if _is_blocked_asset(full_path):
                return Response(
                    content="not found",
                    status_code=404,
                    media_type="text/plain",
                )
            file_path = _resolve_asset_path(static_dir, full_path) if full_path else None
            if file_path is not None and file_path.is_file():
                if file_path == (static_dir / "index.html").resolve():
                    return await _frontend_index_response(static_dir, request)
                # Issue #520: Explicitly resolve MIME type to avoid
                # browsers rejecting JS modules served as text/plain.
                content_type = _frontend_asset_media_type(str(file_path))
                if file_path.name in _SW_NO_CACHE_FILENAMES:
                    return await _static_file_response(
                        file_path,
                        request=request,
                        media_type=content_type,
                        headers=_FRONTEND_INDEX_NO_CACHE_HEADERS,
                    )
                return await _static_file_response(
                    file_path,
                    request=request,
                    media_type=content_type,
                )

            return await _frontend_index_response(static_dir, request)

    return app


def _prewarm_litellm_log_filters() -> None:
    """把 litellm 日志脱敏过滤器里的惰性 import 提前到单线程启动阶段。

    litellm（实测 1.105.1）会给 ``uvicorn.access`` 装上
    ``AccessLogRedactionFilter`` / ``SecretRedactionFilter``，这两个过滤器在
    **每一条日志**里执行 ``from litellm.rust_bridge... import ...``（见
    ``litellm/_logging.py`` 的 ``_process_record`` / ``AccessLogRedactionFilter``）。
    并发请求时这条惰性 import 会和其它线程的首次 litellm import 抢 import 锁，实测抛
    ``KeyError: 'litellm'``，并在 logging handler 内自锁，最终整个事件循环卡死
    （表现为前端“网络连接异常 / 请求超时”，``/api/v1/health`` 60s 无响应）。

    这里在启动时（此时还没有并发请求）先跑一次 ``diagnostics.run``，让相关模块、
    原生桥与内部缓存全部就位；之后过滤器只走 ``sys.modules`` 命中路径，不再触发
    import 机制。任何失败都不应影响服务启动，因此整体吞掉异常。
    """
    try:
        from litellm.rust_bridge.diagnostics import run as _litellm_diagnostics_run

        _litellm_diagnostics_run(lambda _native: None, lambda: None)
    except Exception:  # noqa: BLE001 - 纯预热，失败时保持原有惰性行为
        pass


# 默认应用实例（供 uvicorn 直接使用）
app = create_app()
_prewarm_litellm_log_filters()
