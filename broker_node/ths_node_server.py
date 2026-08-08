# -*- coding: utf-8 -*-
"""
THS Broker Node Server (Windows Only)
=====================================

说明
----
本脚本必须在安装了「同花顺交易中心 / 同花顺网上交易系统」的 Windows 机器（或虚拟机）上运行。
它使用 easytrader 对同花顺桌面客户端做 UI 自动化，通过 HTTP API 向 Mac 主系统提供
真实账户数据读取与买卖下单能力。

首次部署
--------
1. Windows 机器上安装同花顺交易客户端并手动登录一次，保持客户端在线；
2. 安装依赖：
       pip install fastapi uvicorn easytrader pydantic
3. 确认客户端可执行文件路径（默认 C:\\ths\\xiadan.exe），可用
       GET /api/node/detect
   自动扫描常见安装目录；
4. 启动服务（请务必修改默认账号密码与 Token）：
       set THS_CLIENT_TYPE=universal
       set THS_CLIENT_EXE=C:\\同花顺\\xiadan.exe
       set THS_NODE_USER=broker
       set THS_NODE_PASS=change-me
       set THS_NODE_TOKEN=change-me-token
       uvicorn ths_node_server:app --host 0.0.0.0 --port 8001

环境变量
--------
THS_CLIENT_TYPE      客户端类型: ths(网上交易系统/券商定制版) 或 universal(通用同花顺交易中心),
                      默认 ths
THS_CLIENT_EXE       客户端可执行文件路径, 默认 C:\\ths\\xiadan.exe
THS_NODE_USER        HTTP Basic 用户名, 默认 admin（生产必须修改）
THS_NODE_PASS        HTTP Basic 密码, 默认 admin（生产必须修改）
THS_NODE_TOKEN       可选 Token, 设置后请求须携带 X-Node-Token 请求头
THS_CONNECT_TIMEOUT  启动连接客户端超时秒数, 默认 10

注意
----
- easytrader 通过 pywinauto 按「进程路径」连接客户端，窗口标题字符串无法直接连接；
  请用 GET /api/node/detect 确认真实 exe 路径。
- 所有交易接口都是真实委托，具备真实资金风险；请先在小额账户上验证。
- 券商可能检测 UI 自动化操作，存在账号风控风险，请知悉并自担。
"""

from __future__ import annotations

import os
import sys
import threading
from contextlib import asynccontextmanager
from typing import Any, List, Optional

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel, Field

# ---------------------------------------------------------------- 配置
NODE_USER = os.getenv("THS_NODE_USER", "admin")
NODE_PASS = os.getenv("THS_NODE_PASS", "admin")
NODE_TOKEN = os.getenv("THS_NODE_TOKEN", "")
CLIENT_TYPE = os.getenv("THS_CLIENT_TYPE", "ths").strip().lower()
CLIENT_EXE = os.getenv("THS_CLIENT_EXE", r"C:\ths\xiadan.exe")
CONNECT_TIMEOUT = float(os.getenv("THS_CONNECT_TIMEOUT", "10"))

# ---------------------------------------------------------------- easytrader 客户端
user: Any = None
connect_error: Optional[str] = None
# 下单串行锁：同花顺客户端 UI 自动化非线程安全，所有委托类操作排队执行
order_lock = threading.Lock()


def _build_client():
    """创建并连接 easytrader 客户端实例。"""
    global connect_error
    if sys.platform != "win32":
        connect_error = "必须在 Windows 系统上运行才能连接同花顺客户端"
        return None
    try:
        import easytrader  # 延迟导入，非 Windows 环境下允许服务启动

        if CLIENT_TYPE == "universal":
            client = easytrader.use("universal_client")
        else:
            client = easytrader.use("ths")
        client.connect(exe_path=CLIENT_EXE, timeout=int(CONNECT_TIMEOUT))
        # 立即做一次真实读取，确认客户端已登录且交易窗口可用
        _ = client.balance
        connect_error = None
        return client
    except Exception as exc:  # noqa: BLE001 - 启动阶段收集错误信息
        connect_error = f"连接同花顺客户端失败: {exc}"
        return None


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global user, connect_error
    if sys.platform == "win32":
        user = _build_client()
    else:
        connect_error = "当前非 Windows 系统，无法连接同花顺客户端"
    yield
    user = None


app = FastAPI(title="THS Broker Node", version="1.2.0", lifespan=lifespan)
security = HTTPBasic(auto_error=False)


# ---------------------------------------------------------------- 鉴权
def _auth_ok(credentials: Optional[HTTPBasicCredentials], token: Optional[str]) -> bool:
    basic_ok = (
        credentials is not None
        and credentials.username == NODE_USER
        and credentials.password == NODE_PASS
    )
    token_ok = (not NODE_TOKEN) or (token == NODE_TOKEN)
    return basic_ok and token_ok


def require_auth(
    credentials: Optional[HTTPBasicCredentials] = Depends(security),
    x_node_token: Optional[str] = Header(default=None),
) -> None:
    if not _auth_ok(credentials, x_node_token):
        raise HTTPException(status_code=401, detail="Unauthorized")


def _require_user() -> Any:
    if user is None:
        detail = connect_error or "客户端未连接，请确认已在 Windows 上登录同花顺并检查 THS_CLIENT_EXE"
        raise HTTPException(status_code=503, detail=detail)
    return user


def _call(method_name: str, *args, **kwargs) -> Any:
    """调用 easytrader 方法，统一把异常转为 500。"""
    client = _require_user()
    try:
        return getattr(client, method_name)(*args, **kwargs)
    except HTTPException:
        raise
    except Exception as exc:  # noqa: BLE001 - 向上层返回可读错误
        raise HTTPException(status_code=500, detail=f"{method_name} 失败: {exc}")


# ---------------------------------------------------------------- 请求/响应模型
class NodeResponse(BaseModel):
    success: bool
    data: Any = None
    message: str = ""


class OrderRequest(BaseModel):
    security: str = Field(..., description="6 位证券代码，如 600519")
    price: float = Field(..., gt=0, description="委托价格")
    amount: int = Field(..., gt=0, description="委托数量（股/份）")


class CancelRequest(BaseModel):
    entrust_no: str = Field(..., description="委托编号/合同编号")


# ---------------------------------------------------------------- 接口
@app.get("/api/node/ping", response_model=NodeResponse)
async def ping(_: None = Depends(require_auth)):
    return NodeResponse(success=True, message="pong")


@app.get("/api/node/status", response_model=NodeResponse)
async def status(_: None = Depends(require_auth)):
    """状态接口：会对客户端做一次真实资金读取，确保链路可用。"""
    if user is None:
        return NodeResponse(
            success=False,
            message=connect_error or "客户端未连接",
            data={"client_type": CLIENT_TYPE, "client_exe": CLIENT_EXE, "platform": sys.platform},
        )
    try:
        balance = user.balance
        connected = isinstance(balance, dict) and bool(balance)
        return NodeResponse(
            success=connected,
            message="Connected" if connected else "客户端已连接但资金读取为空",
            data={
                "client_type": CLIENT_TYPE,
                "client_exe": CLIENT_EXE,
                "platform": sys.platform,
                "balance": balance if connected else None,
            },
        )
    except Exception as exc:  # noqa: BLE001
        return NodeResponse(
            success=False,
            message=f"客户端连接异常: {exc}",
            data={"client_type": CLIENT_TYPE, "client_exe": CLIENT_EXE, "platform": sys.platform},
        )


@app.get("/api/node/account", response_model=NodeResponse)
async def account(_: None = Depends(require_auth)):
    return NodeResponse(success=True, data=_call("balance"))


@app.get("/api/node/positions", response_model=NodeResponse)
async def positions(_: None = Depends(require_auth)):
    return NodeResponse(success=True, data=_call("position"))


@app.get("/api/node/entrusts", response_model=NodeResponse)
async def entrusts(_: None = Depends(require_auth)):
    """当日委托。"""
    return NodeResponse(success=True, data=_call("today_entrusts"))


@app.get("/api/node/trades", response_model=NodeResponse)
async def trades(_: None = Depends(require_auth)):
    """当日成交。"""
    return NodeResponse(success=True, data=_call("today_trades"))


@app.post("/api/node/buy", response_model=NodeResponse)
async def buy(req: OrderRequest, _: None = Depends(require_auth)):
    """限价买入（真实委托）。"""
    with order_lock:
        return NodeResponse(success=True, data=_call("buy", req.security, req.price, req.amount))


@app.post("/api/node/sell", response_model=NodeResponse)
async def sell(req: OrderRequest, _: None = Depends(require_auth)):
    """限价卖出（真实委托）。"""
    with order_lock:
        return NodeResponse(success=True, data=_call("sell", req.security, req.price, req.amount))


@app.post("/api/node/cancel", response_model=NodeResponse)
async def cancel(req: CancelRequest, _: None = Depends(require_auth)):
    """按委托编号撤单。"""
    with order_lock:
        return NodeResponse(success=True, data=_call("cancel_entrust", req.entrust_no))


@app.post("/api/node/cancel_all", response_model=NodeResponse)
async def cancel_all(_: None = Depends(require_auth)):
    """撤销全部当日委托。"""
    with order_lock:
        return NodeResponse(success=True, data=_call("cancel_all_entrusts"))


_DETECT_ROOTS = (
    r"C:\ths",
    r"C:\同花顺",
    r"C:\hexin",
    r"C:\Program Files\同花顺",
    r"C:\Program Files (x86)\同花顺",
    r"C:\Program Files\hexin",
    r"C:\Program Files (x86)\hexin",
)
_DETECT_EXE_NAMES = ("xiadan.exe", "同花顺.exe", "hexin.exe", "tonghuashun.exe")


@app.get("/api/node/detect", response_model=NodeResponse)
async def detect(_: None = Depends(require_auth)):
    """扫描常见安装目录，帮助确认客户端 exe 路径。"""
    if sys.platform != "win32":
        return NodeResponse(success=True, data=[], message="非 Windows 系统，跳过扫描")
    env_roots = [
        os.environ.get("LOCALAPPDATA", ""),
        os.environ.get("ProgramFiles", ""),
        os.environ.get("ProgramFiles(x86)", ""),
    ]
    found: List[str] = []
    seen = set()
    for root in list(_DETECT_ROOTS) + env_roots:
        if not root or not os.path.isdir(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            for name in filenames:
                if name.lower() in _DETECT_EXE_NAMES:
                    path = os.path.join(dirpath, name)
                    if path not in seen:
                        seen.add(path)
                        found.append(path)
            # 控制扫描深度，避免全盘慢扫
            if dirpath.count(os.sep) - root.count(os.sep) >= 3:
                dirnames[:] = []
    return NodeResponse(success=True, data=sorted(found), message=f"发现 {len(found)} 个候选客户端")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8001)
