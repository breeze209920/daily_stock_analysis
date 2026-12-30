"""Authentication endpoints for the multi-user stock platform."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time
from collections import deque
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from api.platform_session import (
    forget_platform_session,
    resolve_account_license_machine_code,
    session_payload_is_active,
)
from api.v1.schemas.platform import (
    PlatformAccessInfo,
    PlatformActivationRequest,
    PlatformAuthorizationDetailResponse,
    PlatformAuthorizationRecord,
    PlatformAuthStatusResponse,
    PlatformBootstrapRequest,
    PlatformChangePasswordRequest,
    PlatformDeviceInfo,
    PlatformLoginRequest,
    PlatformMembershipNoticeItem,
    PlatformMembershipNoticeResponse,
    PlatformRegisterRequest,
    PlatformTrialRequest,
    PlatformUserItem,
    PlatformVendorInfo,
)
from src.config import get_config
from src.stock_platform.license_activation import (
    LicenseActivationError,
    LicenseActivationService,
    license_center_offline,
)
from src.stock_platform.machine_identity import (
    get_device_info,
    normalize_machine_code,
    resolve_request_machine_code,
)
from src.stock_platform.models import PlatformContactBook
from src.stock_platform.security import (
    SESSION_COOKIE_NAME,
    SESSION_TTL_SECONDS,
    create_session_token,
    verify_session_token,
)
from src.stock_platform.sessions import (
    PlatformSessionService,
    normalize_session_limit,
)
from src.stock_platform.users import (
    PlatformUserError,
    PlatformUserService,
    serialize_user,
)
from src.utils.shared_attempt_limiter import get_shared_attempt_limiter

router = APIRouter()
logger = logging.getLogger(__name__)  # 审计 H3 第三批：授权链路降级留痕
_attempt_lock = threading.Lock()
_attempts: dict[str, deque[float]] = {}
# 惰性全局清扫：登录限流的 key 是 IP（外部可控），过期 bucket 若只在自身被
# 访问时清理，探测过接口的 IP 会永久残留。对标成熟限流器（limits/fastapi-limiter
# 均带 TTL 过期），每隔 SWEEP_INTERVAL 做一次全表淘汰。调用方须持 _attempt_lock。
_ATTEMPT_SWEEP_INTERVAL = 300.0
_LAST_ATTEMPT_SWEEP = 0.0


def _sweep_attempts_locked(now: float) -> None:
    global _LAST_ATTEMPT_SWEEP
    if now - _LAST_ATTEMPT_SWEEP < _ATTEMPT_SWEEP_INTERVAL:
        return
    _LAST_ATTEMPT_SWEEP = now
    # 空 bucket 或最新一次尝试已过 60s 窗口的 IP 全部回收
    expired = [k for k, b in _attempts.items() if not b or now - b[-1] > 60]
    for k in expired:
        _attempts.pop(k, None)


def _enforce_attempt_limit(request: Request, *, limit: int = 10) -> None:
    key = _client_ip(request)
    # 多进程/重启后仍生效的共享滑动窗口（opt-in，SQLite 不可用时降级内存）
    shared = get_shared_attempt_limiter()
    if shared is not None:
        allowed = shared.allow(key, limit=limit, window_sec=60)
        if allowed is False:
            raise HTTPException(
                status_code=429,
                detail={"error": "rate_limited", "message": "尝试次数过多，请稍后再试"},
            )
        if allowed is True:
            return
    now = time.monotonic()
    with _attempt_lock:
        _sweep_attempts_locked(now)
        bucket = _attempts.setdefault(key, deque())
        while bucket and now - bucket[0] > 60:
            bucket.popleft()
        if len(bucket) >= limit:
            raise HTTPException(
                status_code=429,
                detail={"error": "rate_limited", "message": "尝试次数过多，请稍后再试"},
            )
        bucket.append(now)


def _client_ip(request: Request) -> str:
    if os.getenv("TRUST_X_FORWARDED_FOR", "false").lower() == "true":
        forwarded = request.headers.get("X-Forwarded-For")
        if forwarded:
            return forwarded.split(",")[-1].strip()
    return request.client.host if request.client else "127.0.0.1"


def _request_id(request: Request) -> str:
    return str(getattr(request.state, "request_id", "") or "")


_HEARTBEAT_RATE_LOCK = asyncio.Lock()
_HEARTBEAT_LAST_SENT: dict[tuple[int, str, str], float] = {}
# 同理回收换设备/重装遗留的 (user, machine, app) 条目；调用方须持 _HEARTBEAT_RATE_LOCK。
_HEARTBEAT_SWEEP_INTERVAL = 300.0
_LAST_HEARTBEAT_SWEEP = 0.0


def _sweep_heartbeat_locked(now: float, interval: float) -> None:
    global _LAST_HEARTBEAT_SWEEP
    if now - _LAST_HEARTBEAT_SWEEP < _HEARTBEAT_SWEEP_INTERVAL:
        return
    _LAST_HEARTBEAT_SWEEP = now
    expired = [k for k, last_ts in _HEARTBEAT_LAST_SENT.items() if now - last_ts > interval]
    for k in expired:
        _HEARTBEAT_LAST_SENT.pop(k, None)


def _heartbeat_report_interval_seconds() -> float:
    try:
        return max(
            0.0,
            float(
                os.getenv(
                    "STOCK_PLATFORM_HEARTBEAT_REPORT_INTERVAL_SECONDS",
                    "60",
                )
                or 60
            ),
        )
    except (TypeError, ValueError):
        return 60.0


async def _should_report_heartbeat(
    *,
    user_id: int,
    machine_code: str,
    app_code: str,
) -> bool:
    interval = _heartbeat_report_interval_seconds()
    if interval <= 0:
        return True
    key = (int(user_id), str(machine_code).strip(), str(app_code).strip().upper())
    now = time.monotonic()
    async with _HEARTBEAT_RATE_LOCK:
        _sweep_heartbeat_locked(now, interval)
        last = _HEARTBEAT_LAST_SENT.get(key, 0.0)
        if now - last < interval:
            return False
        _HEARTBEAT_LAST_SENT[key] = now
    return True


def _secure_request(request: Request) -> bool:
    forwarded = (request.headers.get("X-Forwarded-Proto") or "").lower()
    if forwarded:
        return forwarded.split(",")[0].strip() == "https"
    return (request.url.scheme or "").lower() == "https"


def _set_session_cookie(
    response: Response,
    token: str,
    request: Request,
    *,
    ttl_seconds: int | None = None,
) -> None:
    secure = _secure_request(request)
    ttl_seconds = int(
        ttl_seconds
        if ttl_seconds is not None
        else getattr(get_config(), "stock_platform_session_ttl_seconds", SESSION_TTL_SECONDS)
    )
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="lax",
        secure=secure,
        path="/",
        max_age=ttl_seconds,
    )


def _session_token_for(
    user,
    request: Request,
    *,
    machine_code: str = "",
    session_id: str = "",
    ttl_seconds: int | None = None,
) -> str:
    ttl_seconds = int(
        ttl_seconds
        if ttl_seconds is not None
        else getattr(get_config(), "stock_platform_session_ttl_seconds", SESSION_TTL_SECONDS)
    )
    resolved_machine_code = resolve_request_machine_code(request, machine_code)
    return create_session_token(
        user_id=int(user.id),
        role=user.role,
        token_version=int(user.token_version or 1),
        ttl_seconds=ttl_seconds,
        machine_code=resolved_machine_code,
        session_id=session_id,
    )


def _max_sessions_from_license_payload(payload: object) -> int:
    if not isinstance(payload, dict):
        return 1
    license_info = _field(payload, "LicenseInfo")
    source = license_info if isinstance(license_info, dict) else payload
    value = _field(source, "MaxSessions") if isinstance(source, dict) else None
    return normalize_session_limit(value if value is not None else 1)


def _account_license_machine_codes(user) -> list[str]:
    """Return the account's own license-bearing machine codes, primary first."""
    if user.legacy_source == "trial":
        return []
    return PlatformUserService().owned_machine_codes(user)


def _account_max_sessions(user) -> int:
    """Resolve the account-level concurrent session limit from owned licenses."""
    override = PlatformSessionService().session_limit_override(user_id=int(user.id))
    if override is not None:
        return override
    if user.legacy_source == "trial":
        return 1

    from src.stock_platform.license_guard import PlatformLicenseGuard

    best = 1
    for machine_code in _account_license_machine_codes(user):
        try:
            resolution = PlatformLicenseGuard().resolve_entitlement(
                user,
                current_machine_code=machine_code,
                allow_account_primary=False,
            )
        except Exception as exc:  # noqa: BLE001 - 授权探测降级留痕（审计 H3 第三批）
            logger.debug("许可证解析失败（跳过该候选）: %s", exc)
            continue
        if resolution.valid:
            best = max(best, _max_sessions_from_license_payload(resolution.payload))
    return best


def _current_session_id(request: Request) -> str:
    token = request.cookies.get(SESSION_COOKIE_NAME)
    payload = verify_session_token(token or "")
    return str(payload.get("sid") or "").strip() if payload else ""


def _request_machine_code(request: Request) -> str:
    headers = getattr(request, "headers", None)
    if headers is not None:
        header_machine = normalize_machine_code(
            headers.get("X-Device-Machine-Code")
        )
        if header_machine:
            return header_machine
    cookies = getattr(request, "cookies", None) or {}
    token = cookies.get(SESSION_COOKIE_NAME)
    payload = verify_session_token(token or "")
    return resolve_request_machine_code(
        request,
        payload.get("machine", "") if payload else "",
    )


def _current_user(request: Request, *, force_guard: bool = False):
    token = request.cookies.get(SESSION_COOKIE_NAME)
    payload = verify_session_token(token or "")
    if not payload:
        return None
    user = PlatformUserService().get_user(int(payload["sub"]))
    if user is None or user.status != "active":
        return None
    try:
        PlatformUserService().ensure_user_access(user)
        from src.stock_platform.license_guard import PlatformLicenseGuard

        machine_code = resolve_account_license_machine_code(
            user,
            request,
            payload.get("machine", ""),
        )
        PlatformLicenseGuard().verify(
            user,
            force=force_guard,
            machine_code=machine_code,
        )
    except PlatformUserError:
        return None
    except Exception as exc:  # noqa: BLE001 - 会话解析降级留痕（审计 H3 第三批）
        logger.debug("平台会话解析失败（按未登录处理）: %s", exc)
        return None
    if int(payload.get("ver") or 0) != int(user.token_version or 1):
        return None
    if payload.get("role") != user.role:
        return None
    if not session_payload_is_active(payload):
        return None
    return user


def _raise_platform_error(exc: PlatformUserError) -> None:
    raise HTTPException(
        status_code=exc.status_code,
        detail={"error": exc.code, "message": str(exc)},
    ) from exc


@router.get("/status", response_model=PlatformAuthStatusResponse)
async def platform_auth_status(request: Request) -> PlatformAuthStatusResponse:
    # 同步读库 + 授权中心网络校验（冷缓存/刷新时单次最长数秒）不能在事件循环里跑。
    return await run_in_threadpool(_platform_auth_status_sync, request)


def _platform_auth_status_sync(request: Request) -> PlatformAuthStatusResponse:
    service = PlatformUserService()
    user = _current_user(request)
    machine_code = _request_machine_code(request)
    access = (
        _remote_aware_access_info(user, service, machine_code)
        if user is not None
        else None
    )
    account_machine_code = (
        service.primary_device_machine_code(user)
        if user is not None
        else ""
    )
    license_service = LicenseActivationService()
    if (
        user is not None
        and user.legacy_source != "trial"
        and license_service.is_configured()
    ):
        try:
            from src.stock_platform.license_guard import PlatformLicenseGuard

            resolution = PlatformLicenseGuard().resolve_entitlement(
                user,
                current_machine_code=machine_code,
            )
            if resolution.valid and resolution.machine_code:
                primary_machine_code = service.primary_device_machine_code(user)
                primary_valid = False
                if primary_machine_code and primary_machine_code != resolution.machine_code:
                    try:
                        primary_payload = license_service.status(
                            machine_code=primary_machine_code
                        )
                        primary_valid = PlatformLicenseGuard()._evaluate(
                            primary_payload
                        )[0]
                    except Exception as exc:  # noqa: BLE001 - 授权探测降级留痕（审计 H3 第三批）
                        logger.debug("主设备授权复核失败（按无效处理）: %s", exc)
                        primary_valid = False
                if not primary_machine_code or not primary_valid:
                    account_machine_code = resolution.machine_code
                    service.bind_device(
                        user,
                        account_machine_code,
                        is_primary=True,
                        request_id=_request_id(request),
                        client_ip=_client_ip(request),
                    )
        except Exception as exc:  # noqa: BLE001 - 设备绑定降级留痕（审计 H3 第三批）
            logger.debug("主设备绑定失败（引导流程继续）: %s", exc)
    return PlatformAuthStatusResponse(
        bootstrap_required=service.bootstrap_required(),
        authenticated=user is not None,
        machine_code=machine_code,
        account_machine_code=account_machine_code,
        user=PlatformUserItem(**serialize_user(user)) if user is not None else None,
        access=access,
    )


def _field(payload: dict, name: str, default=None):
    lowered = {str(key).lower(): value for key, value in payload.items()}
    return lowered.get(name.lower(), default)


def _parse_datetime(value):
    if not value:
        return None
    if hasattr(value, "isoformat"):
        return value
    text = str(value).strip()
    if not text:
        return None
    try:
        from datetime import datetime

        return datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None


def _registration_status(
    *,
    access: dict,
    remote: dict,
) -> tuple[str, str]:
    access_type = str(access.get("access_type") or "none")
    if access_type == "trial":
        return "trial", "试用中"
    if access_type == "none":
        return "none", "未授权"

    registered = _field(remote, "registered")
    revoked = bool(_field(remote, "revoked", False))
    not_found = bool(_field(remote, "notFound", False))
    permanent = bool(
        _field(remote, "isPermanent", access.get("is_permanent", False))
    )
    days_remaining = _field(remote, "daysRemaining")
    expires_at = _parse_datetime(
        _field(remote, "expiryDate", access.get("expires_at"))
    )
    if not_found or registered is False:
        return "unregistered", "未在授权中心注册"
    if revoked:
        return "revoked", "已吊销"
    if not permanent:
        try:
            if days_remaining is not None and int(days_remaining) < 0:
                return "expired", "已过期"
        except (TypeError, ValueError):
            pass
        if expires_at is not None:
            from datetime import datetime, timezone

            if expires_at.tzinfo is not None:
                now = datetime.now(timezone.utc)
            else:
                now = datetime.utcnow()
            if expires_at < now:
                return "expired", "已过期"
    return "active", "授权有效"


def _remote_aware_access_info(
    user,
    service: PlatformUserService,
    machine_code: str,
) -> PlatformAccessInfo:
    """Use the remote machine license for status display without weakening admin bypass."""
    access = service.access_info(user)
    license_service = LicenseActivationService()
    if user.legacy_source == "trial" or not license_service.is_configured():
        return PlatformAccessInfo(**access)

    try:
        from src.stock_platform.license_guard import PlatformLicenseGuard

        resolution = PlatformLicenseGuard().resolve_entitlement(
            user,
            current_machine_code=machine_code,
        )
        if resolution.error:
            raise LicenseActivationError(resolution.error)
        remote = resolution.payload
    except Exception as exc:  # noqa: BLE001 - 授权中心不可达留痕（审计 H3 第三批）
        logger.warning("授权中心访问失败（返回 unknown 授权状态）: %s", exc, exc_info=True)
        return PlatformAccessInfo(
            access_type="unknown",
            label="授权中心暂不可用",
            expires_at=None,
            remaining_seconds=None,
            is_permanent=False,
            plan=str(access.get("plan") or ""),
        )

    status, status_label = _registration_status(access=access, remote=remote)
    remote_plan = str(
        _field(remote, "licenseType", access.get("plan", "")) or ""
    )
    if status != "active":
        return PlatformAccessInfo(
            access_type=status if status in {"revoked", "expired"} else "none",
            label=status_label,
            expires_at=None,
            remaining_seconds=None,
            is_permanent=False,
            plan=remote_plan,
        )

    permanent = bool(_field(remote, "isPermanent", access.get("is_permanent", False)))
    expires_at = _parse_datetime(
        _field(remote, "expiryDate", access.get("expires_at"))
    )
    remaining_seconds = None
    days_remaining = _field(remote, "daysRemaining")
    try:
        if not permanent and days_remaining is not None:
            remaining_seconds = max(0, int(days_remaining) * 86400)
    except (TypeError, ValueError):
        remaining_seconds = None
    return PlatformAccessInfo(
        access_type="licensed",
        label=str(access.get("label") or "注册版"),
        expires_at=None if permanent else (
            expires_at.isoformat() if expires_at is not None else None
        ),
        remaining_seconds=remaining_seconds,
        is_permanent=permanent,
        plan=remote_plan,
    )


def _clean_notice_text(value, *, limit: int = 5000) -> str:
    text = str(value or "").strip()
    return text[:limit]


def _membership_notice_item(raw) -> PlatformMembershipNoticeItem:
    if isinstance(raw, dict):
        return PlatformMembershipNoticeItem(
            title=_clean_notice_text(
                raw.get("title") or raw.get("name") or raw.get("subject"),
                limit=200,
            ),
            content=_clean_notice_text(
                raw.get("content")
                or raw.get("message")
                or raw.get("text")
                or raw.get("body")
                or raw.get("description"),
            ),
            date=_clean_notice_text(
                raw.get("date")
                or raw.get("updated_at")
                or raw.get("updatedAt")
                or raw.get("time"),
                limit=80,
            ),
        )
    return PlatformMembershipNoticeItem(content=_clean_notice_text(raw))


def _notice_timestamp(value) -> float:
    text = str(value or "").strip()
    if not text or text.startswith(("http://", "https://")):
        return 0.0
    parsed = None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = parsedate_to_datetime(text)
        except (TypeError, ValueError, OverflowError):
            parsed = None
    if parsed is None:
        return 0.0
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def _notice_payload_timestamp(payload) -> float:
    if not isinstance(payload, dict):
        return 0.0
    return _notice_timestamp(
        payload.get("updated_at")
        or payload.get("updatedAt")
        or payload.get("date")
        or payload.get("time")
    )


def _load_published_notice(
    *,
    env_name: str,
    default_path: str,
    url_env_name: str,
) -> PlatformMembershipNoticeResponse:
    configured = (os.getenv(env_name) or "").strip()
    # 显式配置了发布文件时**只**读该文件；内置默认路径仅在未配置时作为兜底。
    # 原实现无论是否配置都会把默认路径一并作为候选，于是服务器上真实存在的默认文件
    # 会按 mtime 压过显式配置/远端更新（"远程更新"永远不生效，测试与运维都不可预期）。
    candidates = [Path(configured)] if configured else [Path(default_path)]
    payload = None
    payload_freshness = 0.0
    for notice_file in candidates:
        if notice_file is None or not notice_file.is_file():
            continue
        try:
            candidate_payload = json.loads(notice_file.read_text(encoding="utf-8"))
            freshness = max(
                notice_file.stat().st_mtime,
                _notice_payload_timestamp(candidate_payload),
            )
            if payload is None or freshness > payload_freshness:
                payload = candidate_payload
                payload_freshness = freshness
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue

    remote_url = (os.getenv(url_env_name) or "").strip()
    if remote_url:
        try:
            import httpx

            with httpx.Client(timeout=6.0, follow_redirects=True) as client:
                response = client.get(
                    remote_url,
                    params={"_published_at": str(int(time.time()))},
                    headers={"Cache-Control": "no-cache", "Pragma": "no-cache"},
                )
                response.raise_for_status()
                content_type = response.headers.get("content-type", "").lower()
                text = response.text.lstrip()
                if "json" in content_type or text.startswith(("{", "[")):
                    candidate_payload = json.loads(text)
                    freshness = max(
                        _notice_timestamp(response.headers.get("last-modified")),
                        _notice_payload_timestamp(candidate_payload),
                    )
                    if freshness <= 0:
                        freshness = time.time()
                    if payload is None or freshness >= payload_freshness:
                        payload = candidate_payload
                        payload_freshness = freshness
        except (httpx.HTTPError, ValueError, json.JSONDecodeError):
            pass

    if payload is None:
        return PlatformMembershipNoticeResponse(available=False)

    if isinstance(payload, list):
        items = [_membership_notice_item(item) for item in payload[:10]]
        return PlatformMembershipNoticeResponse(
            enabled=any(item.content or item.title for item in items),
            available=bool(items),
            title="会员信息",
            items=items,
        )
    if not isinstance(payload, dict):
        return PlatformMembershipNoticeResponse(available=False)

    raw_items = (
        payload.get("items")
        or payload.get("notices")
        or payload.get("messages")
        or payload.get("list")
        or []
    )
    items = (
        [_membership_notice_item(item) for item in raw_items[:10]]
        if isinstance(raw_items, list)
        else []
    )
    title = _clean_notice_text(
        payload.get("title") or payload.get("name") or "会员信息",
        limit=200,
    )
    content = _clean_notice_text(
        payload.get("content")
        or payload.get("message")
        or payload.get("text")
        or payload.get("body")
        or payload.get("description")
    )
    enabled = bool(payload.get("enabled", True))
    available = enabled and bool(title or content or items)
    return PlatformMembershipNoticeResponse(
        enabled=enabled,
        available=available,
        title=title,
        content=content,
        badge=_clean_notice_text(
            payload.get("badge") or payload.get("label") or payload.get("tag"),
            limit=40,
        ),
        updated_at=_clean_notice_text(
            payload.get("updated_at")
            or payload.get("updatedAt")
            or payload.get("date")
            or payload.get("time"),
            limit=80,
        )
        or None,
        link_text=_clean_notice_text(
            payload.get("link_text") or payload.get("linkText"),
            limit=100,
        ),
        link_url=_clean_notice_text(
            payload.get("link_url") or payload.get("linkUrl") or payload.get("url"),
            limit=2000,
        ),
        items=items,
    )


def _load_membership_notice() -> PlatformMembershipNoticeResponse:
    return _load_published_notice(
        env_name="STOCK_PLATFORM_MEMBERSHIP_INFO_FILE",
        default_path="/var/www/jiayiai/download/stock.json",
        url_env_name="STOCK_PLATFORM_MEMBERSHIP_INFO_URL",
    )


def _load_authorization_notice() -> PlatformMembershipNoticeResponse:
    return _load_published_notice(
        env_name="STOCK_PLATFORM_AUTHORIZATION_NOTICE_FILE",
        default_path="/var/www/jiayiai/download/stock1.json",
        url_env_name="STOCK_PLATFORM_AUTHORIZATION_NOTICE_URL",
    )


@router.get("/membership", response_model=PlatformMembershipNoticeResponse)
async def platform_membership_notice(
    request: Request,
) -> PlatformMembershipNoticeResponse:
    """Return file-published membership information for the task panel."""
    # 会话解析会读库并按需同步校验授权，同样不能留在事件循环里。
    if await run_in_threadpool(_current_user, request) is None:
        raise HTTPException(
            status_code=401,
            detail={"error": "unauthorized", "message": "Valid platform session required"},
        )
    # 全局核查 2026-12-01 P2：_load_published_notice 里是同步 httpx.Client
    # （timeout=6.0）远程拉取——本端点被前端轮询，授权中心不可达时每次轮询
    # 都把事件循环冻 6s。与 heartbeat 端点同款，整体丢线程池执行。
    return await asyncio.to_thread(_load_membership_notice)


@router.get("/authorization-notice", response_model=PlatformMembershipNoticeResponse)
async def platform_authorization_notice(
    request: Request,
) -> PlatformMembershipNoticeResponse:
    """Return file-published information for the authorization detail footer."""
    if await run_in_threadpool(_current_user, request) is None:
        raise HTTPException(
            status_code=401,
            detail={"error": "unauthorized", "message": "Valid platform session required"},
        )
    # 全局核查 2026-12-01 P2：同 membership 端点——同步 httpx 轮询阻塞事件循环。
    return await asyncio.to_thread(_load_authorization_notice)


@router.get("/authorization", response_model=PlatformAuthorizationDetailResponse)
async def platform_authorization_detail(
    request: Request,
    refresh: bool = False,
) -> PlatformAuthorizationDetailResponse:
    # refresh=true 会强制走同步 httpx 访问授权中心，必须移出事件循环。
    return await run_in_threadpool(_platform_authorization_detail_sync, request, refresh)


def _platform_authorization_detail_sync(
    request: Request,
    refresh: bool = False,
) -> PlatformAuthorizationDetailResponse:
    """Return machine, registration, device and vendor details for the task panel."""
    user = _current_user(request, force_guard=refresh)
    if user is None:
        raise HTTPException(
            status_code=401,
            detail={"error": "unauthorized", "message": "Valid platform session required"},
        )

    service = PlatformUserService()
    machine_code = _request_machine_code(request)
    entitlement_machine_code = resolve_account_license_machine_code(
        user,
        request,
        machine_code,
    )
    local_registration = service.machine_license_info(user)
    remote: dict = {}
    remote_error = ""
    license_service = LicenseActivationService()
    if user.legacy_source != "trial" and license_service.is_configured():
        try:
            from src.stock_platform.license_guard import PlatformLicenseGuard

            resolution = PlatformLicenseGuard().resolve_entitlement(
                user,
                current_machine_code=entitlement_machine_code,
            )
            remote = resolution.payload
            entitlement_machine_code = (
                resolution.machine_code or entitlement_machine_code
            )
            remote_error = resolution.error
        except Exception as exc:  # noqa: BLE001 - 错误已随响应返回（审计 H3 第三批）
            remote_error = str(exc)

    access = service.access_info(user)
    status, status_label = _registration_status(
        access=access,
        remote=remote,
    )
    registered = _field(remote, "registered")
    revoked = _field(remote, "revoked")
    is_permanent = bool(
        _field(remote, "isPermanent", access.get("is_permanent", False))
    )
    expires_value = _field(remote, "expiryDate", access.get("expires_at"))
    expires_at = _parse_datetime(expires_value)
    days_remaining = _field(remote, "daysRemaining")
    try:
        days_remaining = int(days_remaining) if days_remaining is not None else None
    except (TypeError, ValueError):
        days_remaining = None

    checked_at = None
    if remote:
        from datetime import datetime, timezone

        checked_at = datetime.now(timezone.utc).isoformat()
    created_value = _parse_datetime(_field(remote, "createdAt"))
    created_at = (
        created_value.isoformat()
        if created_value is not None
        else local_registration.get("created_at")
    )
    max_sessions = _max_sessions_from_license_payload(remote) if remote else 1
    override = PlatformSessionService().session_limit_override(user_id=int(user.id))
    if override is not None:
        max_sessions = override

    registration = PlatformAuthorizationRecord(
        status=status,
        status_label=status_label,
        max_sessions=max_sessions,
        registration_code_status=str(
            local_registration.get("registration_code_status") or "unknown"
        ),
        registration_code_label=(
            "已绑定本机"
            if local_registration.get("registration_code_status") == "bound"
            else "试用注册"
            if local_registration.get("registration_code_status") == "trial"
            else "未记录"
        ),
        registered=bool(registered) if registered is not None else None,
        revoked=bool(revoked) if revoked is not None else None,
        is_permanent=is_permanent,
        license_id=str(_field(remote, "licenseId", "") or ""),
        license_type=str(
            _field(remote, "licenseType", access.get("plan", "")) or ""
        ),
        license_user_name=str(_field(remote, "userName", "") or ""),
        company_name=str(_field(remote, "companyName", "") or ""),
        contact_phone=str(_field(remote, "contactPhone", "") or ""),
        email=str(_field(remote, "email", "") or ""),
        remark=str(_field(remote, "remark", "") or ""),
        created_at=created_at,
        expires_at=expires_at.isoformat() if expires_at else None,
        days_remaining=days_remaining,
        remaining_seconds=access.get("remaining_seconds"),
        last_checked_at=checked_at,
        remote_error=remote_error,
    )

    return PlatformAuthorizationDetailResponse(
        machine_code=machine_code,
        entitlement_machine_code=entitlement_machine_code,
        machine_matches_entitlement=(
            # Account-level licenses authorize secondary devices without
            # forcing a rebind of the primary licensed host.
            service.user_owns_machine_license(user, entitlement_machine_code)
            or not entitlement_machine_code
            or entitlement_machine_code == machine_code
        ),
        device=PlatformDeviceInfo(**get_device_info()),
        user=PlatformUserItem(**serialize_user(user)),
        access=PlatformAccessInfo(**access),
        registration=registration,
        vendor=PlatformVendorInfo(
            app_code=license_service.app_code(),
            license_service=(
                "授权中心已连接"
                if license_service.is_configured()
                else "授权中心未配置"
            ),
            support_channel="注册机管理端",
            license_service_configured=license_service.is_configured(),
        ),
    )


@router.post("/rebind-current", response_model=PlatformAuthorizationDetailResponse)
async def platform_rebind_current_device(
    request: Request,
) -> PlatformAuthorizationDetailResponse:
    return await run_in_threadpool(_platform_rebind_current_device_sync, request)


def _platform_rebind_current_device_sync(
    request: Request,
) -> PlatformAuthorizationDetailResponse:
    """Move an authenticated account's remote entitlement to the current device."""
    _enforce_attempt_limit(request, limit=5)
    user = _current_user(request, force_guard=True)
    if user is None:
        raise HTTPException(
            status_code=401,
            detail={"error": "unauthorized", "message": "Valid platform session required"},
        )

    service = PlatformUserService()
    current_machine_code = _request_machine_code(request)
    if not current_machine_code:
        raise HTTPException(
            status_code=400,
            detail={"error": "invalid_machine_code", "message": "机器码格式无效"},
        )

    license_service = LicenseActivationService()
    if not license_service.is_configured():
        raise HTTPException(
            status_code=503,
            detail={"error": "license_service_unavailable", "message": "授权中心未配置"},
        )

    from src.stock_platform.license_guard import PlatformLicenseGuard

    resolution = PlatformLicenseGuard().resolve_entitlement(
        user,
        current_machine_code=current_machine_code,
        force=True,
    )
    if resolution.error or not resolution.valid:
        raise HTTPException(
            status_code=403,
            detail={
                "error": "platform_access_expired",
                "message": resolution.reason or "授权无效，无法迁移",
            },
        )

    source_machine_code = resolution.machine_code
    license_payload = dict(resolution.payload)
    if source_machine_code != current_machine_code:
        try:
            bind_result = license_service.bind_machine(
                machine_code=current_machine_code,
                payload=license_payload,
            )
        except LicenseActivationError as exc:
            raise HTTPException(
                status_code=502,
                detail={"error": "device_rebind_failed", "message": str(exc)},
            ) from exc
        for key in (
            "LicenseId",
            "licenseId",
            "ExpirationDate",
            "expirationDate",
            "IsPermanent",
            "isPermanent",
        ):
            if key in bind_result:
                license_payload[key] = bind_result[key]

    try:
        service.rebind_primary_device(
            user,
            current_machine_code,
            license_payload=license_payload,
            request_id=_request_id(request),
            client_ip=_client_ip(request),
        )
    except PlatformUserError as exc:
        _raise_platform_error(exc)

    PlatformLicenseGuard.clear_for_user(user)
    return _platform_authorization_detail_sync(request, refresh=True)


async def _report_heartbeat(user, machine_code: str) -> None:
    # 授权中心离线时跳过 entitlement 解析（避免访问不可达的 5041 阻塞心跳 4~5s），
    # 但本地中控监控心跳（STOCK_PLATFORM_MONITOR_API_URL）仍须继续上报，
    # 否则中控面板会把股票系统判定为心跳中断。
    offline = license_center_offline()
    service = PlatformUserService()
    access = service.access_info(user)
    license_service = LicenseActivationService()
    app_code = license_service.app_code()
    if not offline:
        try:
            from src.stock_platform.license_guard import PlatformLicenseGuard

            resolution = await asyncio.to_thread(
                PlatformLicenseGuard().resolve_entitlement,
                user,
                current_machine_code=machine_code,
            )
            if resolution.error:
                raise LicenseActivationError(resolution.error)
            resolved = resolution.payload
            machine_code = resolution.machine_code
            app_code = str(
                _field(resolved, "legacyAppCode", resolved.get("appCode", app_code))
                or app_code
            )
        except LicenseActivationError:
            pass
    if not await _should_report_heartbeat(
        user_id=int(user.id),
        machine_code=machine_code,
        app_code=app_code,
    ):
        return
    await license_service.heartbeat(
        machine_code=machine_code,
        # 中控面板按登录账号识别会员，避免与“股票会员账户管理”列表口径不一致
        user_name=user.username or user.display_name or "",
        status=access.get("label", ""),
        app_code=app_code,
    )


@router.post("/heartbeat", status_code=204)
async def platform_heartbeat(request: Request) -> Response:
    user = await asyncio.to_thread(_current_user, request, force_guard=False)
    if user is None:
        raise HTTPException(
            status_code=401,
            detail={"error": "unauthorized", "message": "Valid platform session required"},
        )
    # touch() 是一次 SQLite 写事务；直接在事件循环里 commit，一旦别的进程占着写锁
    # （例如在生产机上跑测试），整个 API 会连同 /health 一起冻住（2026-10-17 实测 20s+）。
    await asyncio.to_thread(
        PlatformSessionService().touch,
        session_id=_current_session_id(request),
        user_id=int(user.id),
        token_version=int(user.token_version or 1),
    )
    # 心跳上报涉及授权中心/中控外呼（远端不可达时可达数秒），不能阻塞心跳响应：
    # 放进后台任务执行，请求立即返回 204。持有任务引用避免被 GC 提前回收。
    _schedule_background(_report_heartbeat(user, _request_machine_code(request)))
    return Response(status_code=204)


# 后台心跳上报任务引用集合（避免 asyncio 任务被提前 GC）。
_BACKGROUND_HEARTBEAT_TASKS: set = set()


def _schedule_background(coro) -> None:
    """调度一个后台协程任务；无运行中事件循环时安静丢弃。"""
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        close = getattr(coro, "close", None)
        if callable(close):
            close()
        return
    task = loop.create_task(coro)
    _BACKGROUND_HEARTBEAT_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_HEARTBEAT_TASKS.discard)


@router.post("/activate", response_model=PlatformUserItem)
async def platform_activate_machine(
    request: Request,
    body: PlatformActivationRequest,
) -> JSONResponse:
    _enforce_attempt_limit(request)
    # The licensed device is this host; a client-supplied code is only a hint,
    # so activation can no longer bind a seat the caller does not run on.
    local_machine_code = _request_machine_code(request)
    if not local_machine_code:
        raise HTTPException(
            status_code=400,
            detail={"error": "invalid_machine_code", "message": "机器码格式无效"},
        )

    try:
        payload = await LicenseActivationService().activate(
            machine_code=local_machine_code,
            registration_code=body.registration_code,
        )
        user = PlatformUserService().activate_licensed_machine(
            machine_code=local_machine_code,
            registration_code=body.registration_code,
            username=body.username or "",
            password=body.password or "",
            license_payload=payload,
            request_id=_request_id(request),
            client_ip=_client_ip(request),
        )
    except LicenseActivationError as exc:
        raise HTTPException(
            status_code=401,
            detail={"error": "activation_failed", "message": str(exc)},
        ) from exc
    except PlatformUserError as exc:
        _raise_platform_error(exc)

    from src.stock_platform.license_guard import PlatformLicenseGuard

    PlatformLicenseGuard.clear_for_user(user)
    max_sessions = _max_sessions_from_license_payload(payload)
    override = PlatformSessionService().session_limit_override(user_id=int(user.id))
    if override is not None:
        max_sessions = override
    session_id = PlatformSessionService().start_session(
        user_id=int(user.id),
        token_version=int(user.token_version or 1),
        machine_code=local_machine_code,
        max_sessions=max_sessions,
    )
    response = JSONResponse(content=serialize_user(user))
    _set_session_cookie(
        response,
        _session_token_for(
            user,
            request,
            machine_code=local_machine_code,
            session_id=session_id,
        ),
        request,
    )
    await _report_heartbeat(user, local_machine_code)
    return response


@router.post("/trial", response_model=PlatformUserItem)
async def platform_start_trial(
    request: Request,
    body: PlatformTrialRequest,
) -> JSONResponse:
    _enforce_attempt_limit(request, limit=3)
    # Trials bind to this host for the same reason activation does.
    local_machine_code = _request_machine_code(request)
    if not local_machine_code:
        raise HTTPException(
            status_code=400,
            detail={"error": "invalid_machine_code", "message": "机器码格式无效"},
        )

    service = PlatformUserService()
    try:
        user = service.start_machine_trial(
            machine_code=local_machine_code,
            request_id=_request_id(request),
            client_ip=_client_ip(request),
        )
    except PlatformUserError as exc:
        _raise_platform_error(exc)

    remaining = service.remaining_access_seconds(user)
    session_id = PlatformSessionService().start_session(
        user_id=int(user.id),
        token_version=int(user.token_version or 1),
        machine_code=local_machine_code,
        max_sessions=1,
        ttl_seconds=remaining or 60,
    )
    response = JSONResponse(content=serialize_user(user))
    _set_session_cookie(
        response,
        _session_token_for(
            user,
            request,
            machine_code=local_machine_code,
            session_id=session_id,
            ttl_seconds=remaining,
        ),
        request,
        ttl_seconds=remaining,
    )
    await _report_heartbeat(user, local_machine_code)
    return response


@router.post("/bootstrap", response_model=PlatformUserItem)
def platform_bootstrap(
    request: Request,
    body: PlatformBootstrapRequest,
) -> JSONResponse:
    service = PlatformUserService()
    try:
        user = service.bootstrap(
            username=body.username,
            password=body.password,
            display_name=body.display_name,
            email=body.email,
            request_id=_request_id(request),
            client_ip=_client_ip(request),
        )
    except PlatformUserError as exc:
        _raise_platform_error(exc)
    session_id = PlatformSessionService().start_session(
        user_id=int(user.id),
        token_version=int(user.token_version or 1),
        max_sessions=1,
    )
    response = JSONResponse(content=serialize_user(user))
    _set_session_cookie(
        response,
        _session_token_for(user, request, session_id=session_id),
        request,
    )
    return response


@router.post("/register", response_model=PlatformUserItem)
def platform_register(
    request: Request,
    body: PlatformRegisterRequest,
) -> JSONResponse:
    """Public self-registration. Creates a new account with role='viewer'
    and starts a session immediately, so the caller is signed-in right away.
    No machine_code or registration_code is required.
    """
    _enforce_attempt_limit(request, limit=10)
    service = PlatformUserService()
    try:
        user = service.register(
            username=body.username,
            password=body.password,
            display_name=body.display_name,
            email=body.email,
            role="viewer",
            request_id=_request_id(request),
            client_ip=_client_ip(request),
        )
    except PlatformUserError as exc:
        _raise_platform_error(exc)
    session_id = PlatformSessionService().start_session(
        user_id=int(user.id),
        token_version=int(user.token_version or 1),
        max_sessions=1,
    )
    response = JSONResponse(content=serialize_user(user))
    _set_session_cookie(
        response,
        _session_token_for(user, request, session_id=session_id),
        request,
    )
    return response


@router.post("/login", response_model=PlatformUserItem)
async def platform_login(
    request: Request,
    body: PlatformLoginRequest,
) -> JSONResponse:
    # PBKDF2 口令校验 + 读库 + 授权中心同步校验（force=True）组合，必须移出事件循环。
    return await run_in_threadpool(_platform_login_sync, request, body)


def _platform_login_sync(
    request: Request,
    body: PlatformLoginRequest,
) -> JSONResponse:
    service = PlatformUserService()
    try:
        user = service.authenticate(
            username=body.username,
            password=body.password,
            request_id=_request_id(request),
            client_ip=_client_ip(request),
        )
    except PlatformUserError as exc:
        _raise_platform_error(exc)
    try:
        service.ensure_user_access(user)
        from src.stock_platform.license_guard import PlatformLicenseGuard

        current_machine_code = _request_machine_code(request)
        license_machine_code = resolve_account_license_machine_code(
            user,
            request,
            current_machine_code,
        )
        PlatformLicenseGuard().verify(
            user,
            force=True,
            machine_code=license_machine_code,
        )
        primary_machine_code = service.primary_device_machine_code(user)
        service.bind_device(
            user,
            current_machine_code,
            is_primary=not bool(primary_machine_code),
            request_id=_request_id(request),
            client_ip=_client_ip(request),
        )
        max_sessions = _account_max_sessions(user)
        session_id = PlatformSessionService().start_session(
            user_id=int(user.id),
            token_version=int(user.token_version or 1),
            machine_code=current_machine_code,
            max_sessions=max_sessions,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=403,
            detail={"error": "platform_access_expired", "message": str(exc)},
        ) from exc
    response = JSONResponse(content=serialize_user(user))
    _set_session_cookie(
        response,
        _session_token_for(
            user,
            request,
            machine_code=current_machine_code,
            session_id=session_id,
        ),
        request,
    )
    return response


@router.post("/logout", status_code=204)
async def platform_logout(request: Request) -> Response:
    # 先让本进程的会话解析缓存失效，保证"退出后旧 Cookie 立刻不可用"，
    # 而不是等 10 秒 TTL（2026-10-17 会话解析缓存上线配套）。
    forget_platform_session(request.cookies.get(SESSION_COOKIE_NAME))
    # 会话解析 + 会话吊销都是同步读库/写库，移出事件循环。
    user = await run_in_threadpool(_current_user, request)
    if user is not None:
        await run_in_threadpool(
            PlatformSessionService().revoke,
            session_id=_current_session_id(request),
            reason="logout",
        )
    response = Response(status_code=204)
    response.delete_cookie(SESSION_COOKIE_NAME, path="/")
    return response


@router.post("/change-password", status_code=204)
async def platform_change_password(
    request: Request,
    body: PlatformChangePasswordRequest,
) -> Response:
    return await run_in_threadpool(_platform_change_password_sync, request, body)


def _platform_change_password_sync(
    request: Request,
    body: PlatformChangePasswordRequest,
) -> Response:
    user = _current_user(request)
    if user is None:
        raise HTTPException(
            status_code=401,
            detail={"error": "unauthorized", "message": "Valid platform session required"},
        )
    service = PlatformUserService()
    try:
        service.change_password(
            user_id=int(user.id),
            current_password=body.current_password,
            new_password=body.new_password,
            request_id=_request_id(request),
            client_ip=_client_ip(request),
        )
    except PlatformUserError as exc:
        _raise_platform_error(exc)
    refreshed = service.get_user(int(user.id))
    if refreshed is None:
        return Response(status_code=204)

    machine_code = _request_machine_code(request)
    max_sessions = _account_max_sessions(refreshed)
    session_id = PlatformSessionService().start_session(
        user_id=int(refreshed.id),
        token_version=int(refreshed.token_version or 1),
        machine_code=machine_code,
        max_sessions=max_sessions,
    )
    response = Response(status_code=204)
    _set_session_cookie(
        response,
        _session_token_for(
            refreshed,
            request,
            machine_code=machine_code,
            session_id=session_id,
        ),
        request,
    )
    return response


# ---------------------------------------------------------------------------
# Contact book (uploaded by the logged-in user through the browser Contacts
# picker).  A batch POST accepts the user's explicit selection, nothing is
# ever imported silently.  All calls require a valid platform session.
# ---------------------------------------------------------------------------

_MAX_CONTACT_BATCH = 200
_MAX_CONTACT_FETCH = 1000


def _require_user(request: Request):
    user = _current_user(request)
    if user is None:
        raise HTTPException(
            status_code=401,
            detail={"error": "unauthorized", "message": "Valid platform session required"},
        )
    return user


def _normalize_contact_input(item: dict) -> dict:
    display_name = str(item.get("display_name") or item.get("name") or "").strip()
    phone_raw = str(item.get("phone") or "").strip()
    # Web Contacts API returns "tel:" URIs occasionally.
    phone = phone_raw.replace("tel:", "").strip()
    email = str(item.get("email") or "").strip()
    if not any([display_name, phone, email]):
        return {}
    return {
        "display_name": display_name[:255],
        "phone": phone[:64],
        "email": email[:255],
    }


@router.post("/contacts")
async def platform_upload_contacts(request: Request) -> dict:
    user = _require_user(request)
    body = await request.json()
    items = body.get("contacts") if isinstance(body, dict) else None
    if not isinstance(items, list) or not items:
        raise HTTPException(
            status_code=400,
            detail={"error": "invalid_request", "message": "'contacts' must be a non-empty list"},
        )
    if len(items) > _MAX_CONTACT_BATCH:
        raise HTTPException(
            status_code=413,
            detail={
                "error": "too_many",
                "message": f"Batch exceeds limit of {_MAX_CONTACT_BATCH} contacts per request",
            },
        )

    cleaned = []
    for raw in items:
        if not isinstance(raw, dict):
            continue
        entry = _normalize_contact_input(raw)
        if entry:
            cleaned.append(entry)

    if not cleaned:
        return {"inserted": 0, "updated": 0, "skipped": len(items)}

    from sqlalchemy import or_

    from src.stock_platform.database import StockPlatformDatabase

    db = StockPlatformDatabase.get_instance()
    inserted = 0
    updated = 0
    with db.transaction(immediate=True) as session:
        for entry in cleaned:
            # 用 phone/email 做身份；两者都空则跳过。
            if not entry["phone"] and not entry["email"]:
                continue
            exists = session.query(PlatformContactBook).filter(
                PlatformContactBook.user_id == int(user.id),
                or_(
                    PlatformContactBook.phone == entry["phone"],
                    (PlatformContactBook.email != "") & (PlatformContactBook.email == entry["email"]),
                ),
            ).first()
            if exists is None:
                session.add(
                    PlatformContactBook(
                        user_id=int(user.id),
                        display_name=entry["display_name"],
                        phone=entry["phone"],
                        email=entry["email"],
                        source="web",
                    )
                )
                inserted += 1
            else:
                changed = False
                if entry["display_name"] and entry["display_name"] != exists.display_name:
                    exists.display_name = entry["display_name"]
                    changed = True
                if entry["phone"] and entry["phone"] != exists.phone:
                    exists.phone = entry["phone"]
                    changed = True
                if entry["email"] and entry["email"] != exists.email:
                    exists.email = entry["email"]
                    changed = True
                if changed:
                    updated += 1
    return {"inserted": inserted, "updated": updated, "skipped": len(items) - inserted - updated}


@router.get("/contacts")
def platform_list_contacts(request: Request, limit: int = 500) -> dict:
    user = _require_user(request)
    limit = max(1, min(limit, _MAX_CONTACT_FETCH))
    from src.stock_platform.database import StockPlatformDatabase

    db = StockPlatformDatabase.get_instance()
    with db.transaction() as session:
        rows = (
            session.query(PlatformContactBook)
            .filter(PlatformContactBook.user_id == int(user.id))
            .order_by(PlatformContactBook.id.desc())
            .limit(limit)
            .all()
        )
        total = (
            session.query(PlatformContactBook)
            .filter(PlatformContactBook.user_id == int(user.id))
            .count()
        )
    return {
        "total": total,
        "items": [
            {
                "id": int(r.id),
                "display_name": r.display_name,
                "phone": r.phone,
                "email": r.email,
                "source": r.source,
                "created_at": r.created_at.isoformat() if r.created_at else None,
                "updated_at": r.updated_at.isoformat() if r.updated_at else None,
            }
            for r in rows
        ],
    }


@router.delete("/contacts/{contact_id}", status_code=204)
def platform_delete_contact(request: Request, contact_id: int) -> Response:
    user = _require_user(request)
    from src.stock_platform.database import StockPlatformDatabase

    db = StockPlatformDatabase.get_instance()
    with db.transaction(immediate=True) as session:
        row = (
            session.query(PlatformContactBook)
            .filter(
                PlatformContactBook.id == contact_id,
                PlatformContactBook.user_id == int(user.id),
            )
            .first()
        )
        if row is None:
            raise HTTPException(status_code=404, detail={"error": "not_found"})
        session.delete(row)
    return Response(status_code=204)


@router.delete("/contacts", status_code=204)
def platform_clear_contacts(request: Request) -> Response:
    """Delete every contact the current user has uploaded."""
    user = _require_user(request)
    from src.stock_platform.database import StockPlatformDatabase

    db = StockPlatformDatabase.get_instance()
    with db.transaction(immediate=True) as session:
        session.query(PlatformContactBook).filter(
            PlatformContactBook.user_id == int(user.id),
        ).delete()
    return Response(status_code=204)
