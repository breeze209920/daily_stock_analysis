"""
WebSocket 端点

负责:
- 实时推送任务进度
- 推送分析结果
- 心跳保活
"""

import asyncio
import json
import logging
import time
from typing import Dict, Optional, Set

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from jose import JWTError, jwt

from src.agent_core.settings import settings
from src.auth import COOKIE_NAME, is_auth_enabled, verify_session
from src.config import get_config
from src.stock_platform.security import SESSION_COOKIE_NAME, verify_session_token
from src.stock_platform.users import PlatformUserService

logger = logging.getLogger(__name__)

router = APIRouter()

# stock_code -> 正在跑的采集任务（同一只股票并发订阅只跑一次）
_CRAWLER_TASKS: Dict[str, "asyncio.Task"] = {}
# id(websocket) -> 天气推送任务（跟随连接生命周期）
_WEATHER_TASKS: Dict[int, "asyncio.Task"] = {}
# 其他 fire-and-forget 任务强引用集（asyncio 只持弱引用，不持会被 GC）
_BG_TASKS: set = set()
# 推理中枢协议版本：hello / hello_ack 握手使用
_REASONING_PROTOCOL = 1


# 连接管理
class ConnectionManager:
    """WebSocket 连接管理器"""

    def __init__(self):
        # user_id -> [websocket, ...]
        self._connections: Dict[str, Set[WebSocket]] = {}
        # task_id -> [user_id, ...]
        self._task_subscribers: Dict[str, Set[str]] = {}
        # stock_code -> [user_id, ...]
        self._stock_subscribers: Dict[str, Set[str]] = {}
        # stock_code -> [user_id, ...]（爬虫 OHLC 产物订阅）
        self._crawler_subscribers: Dict[str, Set[str]] = {}
        # user_id -> 中控台当前查看的个股（空表示未聚焦）
        self._focus_stocks: Dict[str, str] = {}
        # user_id -> 是否开启爬虫推送（前端 crawler_control）
        self._crawler_enabled: Dict[str, bool] = {}

    async def connect(self, websocket: WebSocket, user_id: str) -> None:
        """连接"""
        await websocket.accept()

        if user_id not in self._connections:
            self._connections[user_id] = set()
        self._connections[user_id].add(websocket)

    def disconnect(self, websocket: WebSocket, user_id: str) -> None:
        """断开连接"""
        if user_id in self._connections:
            self._connections[user_id].discard(websocket)
            if not self._connections[user_id]:
                del self._connections[user_id]

        # Cleanup user subscriptions
        for task_id in list(self._task_subscribers.keys()):
            self.unsubscribe_task(user_id, task_id)
        for stock_code in list(self._stock_subscribers.keys()):
            self.unsubscribe_stock(user_id, stock_code)
        for stock_code in list(self._crawler_subscribers.keys()):
            self.unsubscribe_crawler(user_id, stock_code)
        self._crawler_enabled.pop(user_id, None)
        self._focus_stocks.pop(user_id, None)

    async def send_to_user(self, user_id: str, message: dict) -> None:
        """发送消息给用户"""
        if user_id in self._connections:
            for ws in list(self._connections[user_id]):
                try:
                    await ws.send_json(message)
                except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第九批）
                    logger.debug("连接清理失败（跳过）")
                    self._connections[user_id].discard(ws)

    def subscribe_task(self, user_id: str, task_id: str) -> None:
        """订阅任务"""
        if task_id not in self._task_subscribers:
            self._task_subscribers[task_id] = set()
        self._task_subscribers[task_id].add(user_id)

    def unsubscribe_task(self, user_id: str, task_id: str) -> None:
        """取消订阅"""
        if task_id in self._task_subscribers:
            self._task_subscribers[task_id].discard(user_id)
            if not self._task_subscribers[task_id]:
                del self._task_subscribers[task_id]

    def subscribe_stock(self, user_id: str, stock_code: str) -> None:
        """订阅行情"""
        if stock_code not in self._stock_subscribers:
            self._stock_subscribers[stock_code] = set()
        self._stock_subscribers[stock_code].add(user_id)

    def unsubscribe_stock(self, user_id: str, stock_code: str) -> None:
        """取消订阅行情"""
        if stock_code in self._stock_subscribers:
            self._stock_subscribers[stock_code].discard(user_id)
            if not self._stock_subscribers[stock_code]:
                del self._stock_subscribers[stock_code]

    def get_all_subscribed_stocks(self) -> Set[str]:
        """获取当前所有被订阅的股票"""
        return set(self._stock_subscribers.keys())

    # ── 聚焦个股（中控台当前查看的那只）────────────────────────────────────
    # 全量订阅超过 20 只时，行情循环会退到「5s 一轮 + 10s 快照缓存」，
    # 中控台的价格因此要 10s 以上才跳一次。前端把当前查看的个股报上来，
    # 行情循环就能给它单独走 0.5s 快通道，其余股票维持廉价节奏。
    def set_focus_stock(self, user_id: str, stock_code: Optional[str]) -> None:
        """记录用户正在查看的个股；传空值即清除（同一用户同一时刻只看一只）。"""
        code = str(stock_code or "").strip()
        if code:
            self._focus_stocks[user_id] = code
        else:
            self._focus_stocks.pop(user_id, None)

    def get_focus_stocks(self) -> Set[str]:
        """当前所有用户正在查看的个股（自动去重）。"""
        return set(self._focus_stocks.values())

    # ── 爬虫 OHLC 推送 ────────────────────────────────────────────────────
    def set_crawler_enabled(self, user_id: str, enabled: bool) -> None:
        """前端 crawler_control：关闭时同时清空该用户的爬虫订阅（与前端行为一致）。"""
        self._crawler_enabled[user_id] = bool(enabled)
        if not enabled:
            for code in list(self._crawler_subscribers.keys()):
                self.unsubscribe_crawler(user_id, code)

    def subscribe_crawler(self, user_id: str, stock_code: str) -> None:
        if self._crawler_enabled.get(user_id, True) is False:
            return
        if stock_code not in self._crawler_subscribers:
            self._crawler_subscribers[stock_code] = set()
        self._crawler_subscribers[stock_code].add(user_id)

    def unsubscribe_crawler(self, user_id: str, stock_code: str) -> None:
        if stock_code in self._crawler_subscribers:
            self._crawler_subscribers[stock_code].discard(user_id)
            if not self._crawler_subscribers[stock_code]:
                del self._crawler_subscribers[stock_code]

    async def broadcast_crawler_ohlc(self, stock_code: str, payload: dict) -> None:
        """把一次爬取产物推给订阅该股的客户端（``crawler_ohlc``）。"""
        if stock_code not in self._crawler_subscribers:
            return
        message = {"type": "crawler_ohlc", "code": stock_code, "data": payload}
        for user_id in list(self._crawler_subscribers[stock_code]):
            await self.send_to_user(user_id, message)

    async def broadcast_crawler_error(self, stock_code: str, error: str) -> None:
        """爬取失败时通知订阅者（``crawler_error``），前端据此把状态置为 error。"""
        if stock_code not in self._crawler_subscribers:
            return
        message = {"type": "crawler_error", "code": stock_code, "error": str(error)[:300]}
        for user_id in list(self._crawler_subscribers[stock_code]):
            await self.send_to_user(user_id, message)

    async def broadcast_task_update(self, task_id: str, message: dict) -> None:
        """广播任务更新"""
        if task_id in self._task_subscribers:
            for user_id in list(self._task_subscribers[task_id]):
                await self.send_to_user(user_id, message)

    async def broadcast_stock_quote(self, stock_code: str, quote_data: dict) -> None:
        """广播行情更新"""
        if stock_code in self._stock_subscribers:
            message = {"type": "quote", "code": stock_code, "data": quote_data}
            for user_id in list(self._stock_subscribers[stock_code]):
                await self.send_to_user(user_id, message)

    async def broadcast_system_notification(self, message_content: str, source: str = "JIAYI_ROBOT") -> None:
        """广播系统通知到所有已连接的客户端"""
        message = {
            "type": "system_notification",
            "content": message_content,
            "source": source
        }
        # 向所有有连接的 user_id 发送
        for user_id in list(self._connections.keys()):
            await self.send_to_user(user_id, message)


manager = ConnectionManager()


async def dispatch_crawler(stock_code: str) -> None:
    """订阅后产出（或复用）一份 OHLC 产物并推给订阅者。

    前端 ``CrawlerSpiderController`` 只发 ``subscribe_crawler``、不主动调 ``/run``，
    所以订阅成功必须由后端在这里驱动一次采集，否则 ``crawler_ohlc`` 永远没有生产者。
    - 同一只股票并发订阅只跑一次（``_CRAWLER_TASKS`` 去重）；
    - 命中自动窗口（``AUTO_TTL_SECONDS``）内的缓存直接推，不重复取数与渲染；
    - 全局采集闸门忙时先推旧缓存，绝不排队：一次 Playwright 渲染在 2 核机器上
      要吃掉 30%+ CPU 好几秒，堆两三个就会把首页其它接口全部拖慢。
    """
    running = _CRAWLER_TASKS.get(stock_code)
    if running is not None and not running.done():
        return

    async def _run() -> None:
        try:
            from fastapi.concurrency import run_in_threadpool

            from api.v1.endpoints.crawler import (
                AUTO_TTL_SECONDS,
                acquire_build_slot,
                build_ohlc_payload,
                cached_age_seconds,
                cached_payload,
                release_build_slot,
            )

            cached = await run_in_threadpool(cached_payload, stock_code)
            age = cached_age_seconds(cached)
            if cached is not None and (age is None or age <= AUTO_TTL_SECONDS):
                await manager.broadcast_crawler_ohlc(stock_code, cached)
                return
            if not acquire_build_slot():
                if cached is not None:
                    await manager.broadcast_crawler_ohlc(stock_code, cached)
                return
            try:
                payload = await run_in_threadpool(
                    lambda: build_ohlc_payload(stock_code, allow_browser=False)
                )
            finally:
                release_build_slot()
            # 通道键沿用订阅时的 code，保证前端 setData(code) 能对上
            await manager.broadcast_crawler_ohlc(stock_code, payload)
        except Exception as exc:  # noqa: BLE001 - 失败推错误帧，前端自行重试
            logger.warning("[crawler] 后台采集失败 %s: %s", stock_code, exc)
            await manager.broadcast_crawler_error(stock_code, str(exc))
        finally:
            _CRAWLER_TASKS.pop(stock_code, None)

    _CRAWLER_TASKS[stock_code] = asyncio.create_task(_run())


def verify_token(token: str) -> str:
    """验证 Token 并返回 user_id"""
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret.get_secret_value(),
            algorithms=[settings.jwt_algorithm],
        )
        user_id = payload.get("sub")
        if user_id:
            return user_id
    except JWTError:
        pass
    return ""


def _auth_user_id(websocket: WebSocket) -> str:
    """按优先级尝试认证：管理员会话 Cookie -> JWT access_token。

    支持 dsa-web（Cookie 会话）与 dsa-vue（?token= 查询参数）两种前端约定，
    Authorization: Bearer <token> 头亦可用。
    认证失败返回空字符串。
    """
    session_cookie = websocket.cookies.get(COOKIE_NAME)
    if session_cookie and verify_session(session_cookie):
        return "default_user"

    platform_cookie = websocket.cookies.get(SESSION_COOKIE_NAME)
    payload = verify_session_token(platform_cookie or "")
    if payload:
        user_id = int(payload.get("sub") or 0)
        service = PlatformUserService()
        user = service.get_user(user_id)
        if (
            user is not None
            and user.status == "active"
            and int(payload.get("ver") or 0) == int(user.token_version or 1)
            and str(payload.get("role") or "") == str(user.role)
        ):
            try:
                service.ensure_user_access(user)
            except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第九批）
                logger.debug("用户 ID 解析失败（返回空）")
                return ""
            return f"platform_{user_id}"

    token = websocket.query_params.get("token") or ""
    if not token:
        auth_header = websocket.headers.get("authorization") or ""
        if auth_header.lower().startswith("bearer "):
            token = auth_header[7:].strip()
    if token:
        user_id = verify_token(token)
        if user_id:
            return user_id
    return ""


async def listen_redis_results(user_id: str, websocket: WebSocket):
    """监听 Redis 结果并推送"""
    # 这里简化实现，实际应该使用 Pub/Sub
    # 为了演示，我们使用轮询


async def _weather_push_loop(websocket: WebSocket, interval: float) -> None:
    """推理中枢天气通道：按订阅周期把大盘天气快照推给当前连接。

    天气计算走 ``weather_pool``（全站共享的快照 + 单飞计算），这里只做定时取用，
    不会因为多个前端订阅而重复计算。
    """
    from fastapi.concurrency import run_in_threadpool

    from api.v1.endpoints.weather import _compute_market_weather
    from src.services import weather_pool
    from src.services.dashboard_features import weather_enabled

    if not weather_enabled():
        return

    try:
        while True:
            payload = await run_in_threadpool(
                lambda: weather_pool.get_snapshot(
                    weather_pool.KEY_CURRENT, _compute_market_weather
                )[0]
            )
            await websocket.send_json({"type": "weather", "data": payload})
            await asyncio.sleep(interval)
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - 连接断开/上游异常都停止推送
        logger.warning("[reasoning] 天气推送停止: %s", exc)


@router.websocket("/ws")
async def websocket_endpoint(
    websocket: WebSocket
):
    """WebSocket 端点"""
    user_id = "default_user"
    platform_enabled = bool(getattr(get_config(), "stock_platform_enabled", False))
    if is_auth_enabled() or platform_enabled:
        user_id = _auth_user_id(websocket)
        if not user_id:
            # 先 accept 再以 4401 关闭：若在 accept 前 close，uvicorn 会退化为
            # HTTP 403 握手失败，浏览器侧只能观察到 1006 而无法识别认证拒绝，
            # 前端也就无法停止重连。accept 后立即关闭仍是安全终止（不交换数据）。
            await websocket.accept()
            await websocket.close(code=4401, reason="Invalid or missing session")
            return

    # 连接
    # await manager.connect(websocket, user_id)

    # 连接
    await manager.connect(websocket, user_id)

    # 发送连接确认
    await websocket.send_json({
        "type": "connected",
        "user_id": user_id,
    })

    try:
        while True:
            # 接收消息
            data = await websocket.receive_text()
            message = json.loads(data)

            msg_type = message.get("type")

            if msg_type == "ping":
                await websocket.send_json({"type": "pong"})

            elif msg_type == "hello":
                # 推理中枢握手：客户端声明协议版本与启用模块，服务端回能力清单
                from src.services.dashboard_features import weather_enabled

                weather_ok = weather_enabled()
                await websocket.send_json({
                    "type": "hello_ack",
                    "protocol": _REASONING_PROTOCOL,
                    "server_time": int(time.time()),
                    "capabilities": (
                        ["ohlc", "crawler", "task"]
                        + (["weather"] if weather_ok else [])
                    ),
                    "features": {
                        "weather_enabled": weather_ok,
                        "ohlc_schema_version": 1,
                    },
                    "ohlc_contract": {
                        "version": "v1",
                        "fields": ["date", "open", "high", "low", "close", "volume"],
                    },
                })

            elif msg_type == "weather_subscribe":
                from src.services.dashboard_features import weather_enabled

                if not weather_enabled():
                    await websocket.send_json({
                        "type": "weather_disabled",
                        "reason": "DSA_WEATHER_ENABLED=false",
                    })
                    continue
                try:
                    interval = float(message.get("interval") or 60)
                except (TypeError, ValueError):
                    interval = 60.0
                interval = max(10.0, min(interval, 600.0))
                key = id(websocket)
                current = _WEATHER_TASKS.get(key)
                if current is None or current.done():
                    _WEATHER_TASKS[key] = asyncio.create_task(
                        _weather_push_loop(websocket, interval)
                    )
                await websocket.send_json({
                    "type": "weather_subscribed",
                    "interval": interval,
                })

            elif msg_type == "weather_unsubscribe":
                task = _WEATHER_TASKS.pop(id(websocket), None)
                if task is not None and not task.done():
                    task.cancel()

            elif msg_type == "subscribe":
                task_id = message.get("task_id")
                if task_id:
                    manager.subscribe_task(user_id, task_id)
                    await websocket.send_json({
                        "type": "subscribed",
                        "task_id": task_id,
                    })

            elif msg_type == "unsubscribe":
                task_id = message.get("task_id")
                if task_id:
                    manager.unsubscribe_task(user_id, task_id)

            elif msg_type == "subscribe_stock":
                codes = message.get("codes", [])
                for code in codes:
                    manager.subscribe_stock(user_id, code)
                await websocket.send_json({
                    "type": "stock_subscribed",
                    "codes": codes,
                })

            elif msg_type == "unsubscribe_stock":
                codes = message.get("codes", [])
                for code in codes:
                    manager.unsubscribe_stock(user_id, code)

            elif msg_type == "focus_stock":
                # 中控台聚焦个股：只影响推送节奏，不代替 subscribe_stock
                code = str(message.get("code") or "").strip()
                manager.set_focus_stock(user_id, code or None)
                await websocket.send_json({"type": "focus_stock_ack", "code": code})

            elif msg_type == "crawler_control":
                enabled = bool(message.get("enabled"))
                manager.set_crawler_enabled(user_id, enabled)
                await websocket.send_json({"type": "crawler_control_ack", "enabled": enabled})

            elif msg_type == "subscribe_crawler":
                # 前端 CrawlerSpiderController 在聚焦个股时发这条；回 crawler_subscribed
                # 让它把状态置为 running，再在后台采集并推 crawler_ohlc。
                code = str(message.get("code") or "").strip()
                if code:
                    manager.subscribe_crawler(user_id, code)
                    await websocket.send_json({"type": "crawler_subscribed", "code": code})
                    _bg = asyncio.create_task(dispatch_crawler(code))
                    _BG_TASKS.add(_bg)
                    _bg.add_done_callback(_BG_TASKS.discard)

            elif msg_type == "unsubscribe_crawler":
                code = str(message.get("code") or "").strip()
                if code:
                    manager.unsubscribe_crawler(user_id, code)

    except WebSocketDisconnect:
        manager.disconnect(websocket, user_id)
    finally:
        # 连接生命周期结束：停掉该连接的天气推送，避免任务泄漏
        weather_task = _WEATHER_TASKS.pop(id(websocket), None)
        if weather_task is not None and not weather_task.done():
            weather_task.cancel()


# 导出路由
websocket_router = router
