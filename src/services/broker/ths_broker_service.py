# -*- coding: utf-8 -*-
"""
THS Broker 主系统侧服务
======================
负责与 Windows 节点（broker_node/ths_node_server.py）通信，提供：
- 账户/持仓/委托/成交数据读取（真实数据，无 mock 兜底）
- 限价买入/卖出/撤单

节点地址通过环境变量配置：
    THS_BROKER_NODE_URL   节点 HTTP 地址, 默认 http://127.0.0.1:8001
    THS_BROKER_NODE_USER  节点 Basic 用户名, 默认 admin
    THS_BROKER_NODE_PASS  节点 Basic 密码, 默认 admin
    THS_BROKER_NODE_TOKEN 可选节点 Token（与节点 THS_NODE_TOKEN 一致）
"""

from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

import requests

from api.v1.schemas.broker import (
    BrokerAccountInfo,
    BrokerCancelRequest,
    BrokerEntrust,
    BrokerLoginRequest,
    BrokerOrderRequest,
    BrokerOrderResponse,
    BrokerPosition,
    BrokerTrade,
)
from src.services.broker.ths_risk_controller import RiskControlError, ths_risk_controller

NODE_URL = os.getenv("THS_BROKER_NODE_URL", "http://127.0.0.1:8001").rstrip("/")
NODE_USER = os.getenv("THS_BROKER_NODE_USER", "admin")
NODE_PASS = os.getenv("THS_BROKER_NODE_PASS", "admin")
NODE_TOKEN = os.getenv("THS_BROKER_NODE_TOKEN", "")


class BrokerNodeError(Exception):
    """节点调用失败（网络/业务错误）。"""


def _norm_key(key: str) -> str:
    """统一中文键名，兼容全角括号/空格/百分号差异。"""
    return (
        key.replace(" ", "")
        .replace("\u3000", "")
        .replace("（", "(")
        .replace("）", ")")
        .replace("％", "%")
    )


def _find(item: Dict[str, Any], *candidates: str) -> Any:
    """按规范化后的键名取第一个存在的字段。"""
    normed = {_norm_key(k): v for k, v in item.items()}
    for cand in candidates:
        if _norm_key(cand) in normed:
            return normed[_norm_key(cand)]
    raise BrokerNodeError(
        f"节点返回数据缺少字段 {candidates[0]}，实际字段: {sorted(normed)}"
    )


def _find_optional(item: Dict[str, Any], default: Any, *candidates: str) -> Any:
    normed = {_norm_key(k): v for k, v in item.items()}
    for cand in candidates:
        if _norm_key(cand) in normed:
            return normed[_norm_key(cand)]
    return default


class ThsBrokerService:
    def __init__(self) -> None:
        self.is_connected = False
        self.account_id: Optional[str] = None
        self.node_info: Dict[str, Any] = {}

    # ------------------------------------------------------------ 底层请求
    def _headers(self) -> Dict[str, str]:
        headers = {"Accept": "application/json"}
        if NODE_TOKEN:
            headers["X-Node-Token"] = NODE_TOKEN
        return headers

    def _request(self, method: str, path: str, timeout: int = 10, json: Any = None) -> Any:
        try:
            res = requests.request(
                method,
                f"{NODE_URL}{path}",
                auth=(NODE_USER, NODE_PASS),
                headers=self._headers(),
                timeout=timeout,
                json=json,
            )
        except requests.RequestException as exc:
            raise BrokerNodeError(f"节点不可达（{NODE_URL}）: {exc}")
        if res.status_code in (401, 403):
            raise BrokerNodeError("节点鉴权失败，请检查 THS_BROKER_NODE_USER/PASS/TOKEN 配置")
        if res.status_code >= 400:
            try:
                detail = res.json().get("detail", res.text)
            except Exception:  # noqa: BLE001
                detail = res.text
            raise BrokerNodeError(f"节点返回 {res.status_code}: {detail}")
        try:
            payload = res.json()
        except ValueError as exc:
            raise BrokerNodeError(f"节点响应不是合法 JSON: {exc}")
        if not payload.get("success"):
            raise BrokerNodeError(payload.get("message") or "节点操作失败")
        return payload.get("data")

    # ------------------------------------------------------------ 连接与状态
    def login(self, req: BrokerLoginRequest) -> bool:
        """校验节点连通性；节点侧会做一次真实资金读取验证客户端已登录。"""
        try:
            info = self._request("GET", "/api/node/status")
            if not info:
                return False
            self.is_connected = True
            self.account_id = req.account or "node_user"
            self.node_info = info
            return True
        except BrokerNodeError:
            self.is_connected = False
            return False

    def check_connection(self) -> bool:
        try:
            info = self._request("GET", "/api/node/status")
            self.is_connected = bool(info)
            self.node_info = info or {}
            return self.is_connected
        except BrokerNodeError:
            self.is_connected = False
            return False

    def _require_connected(self) -> None:
        if not self.is_connected:
            raise BrokerNodeError("Broker node not connected，请先调用 /login 或 /sync")

    # ------------------------------------------------------------ 数据读取
    def get_account_info(self) -> BrokerAccountInfo:
        self._require_connected()
        data = self._request("GET", "/api/node/account")
        if not isinstance(data, dict):
            raise BrokerNodeError(f"账户数据格式异常: {data!r}")
        total_asset = float(_find(data, "总资产", "资产总值"))
        available_cash = float(_find(data, "可用金额", "可用资金"))
        market_value = float(_find(data, "股票市值", "证券市值", "市值"))
        cash = float(_find_optional(data, 0.0, "资金余额", "余额"))
        # 浮动盈亏优先取客户端字段，缺省时由 总资产 - 资金 - 市值 推导
        total_profit = _find_optional(data, None, "浮动盈亏", "持仓盈亏")
        if total_profit is None:
            total_profit = total_asset - cash - market_value
        return BrokerAccountInfo(
            total_asset=total_asset,
            available_cash=available_cash,
            market_value=market_value,
            total_profit=float(total_profit),
        )

    def get_positions(self) -> List[BrokerPosition]:
        self._require_connected()
        rows = self._request("GET", "/api/node/positions") or []
        if not isinstance(rows, list):
            raise BrokerNodeError(f"持仓数据格式异常: {rows!r}")
        positions: List[BrokerPosition] = []
        for item in rows:
            if not isinstance(item, dict):
                raise BrokerNodeError(f"持仓记录格式异常: {item!r}")
            positions.append(
                BrokerPosition(
                    symbol=str(_find(item, "证券代码", "股票代码")),
                    name=str(_find(item, "证券名称", "股票名称")),
                    amount=int(_find(item, "股票余额", "持仓数量", "当前持仓")),
                    available_amount=int(_find(item, "可用余额", "可用数量")),
                    cost_price=float(_find(item, "成本价", "成本")),
                    current_price=float(_find(item, "市价", "现价", "最新价")),
                    market_value=float(_find(item, "市值", "股票市值")),
                    floating_profit=float(_find(item, "浮动盈亏", "盈亏")),
                    floating_profit_rate=float(
                        _find_optional(item, 0.0, "盈亏比例(%)", "盈亏比例", "收益率")
                    ),
                )
            )
        return positions

    def get_orders(self) -> List[BrokerEntrust]:
        self._require_connected()
        rows = self._request("GET", "/api/node/entrusts") or []
        if not isinstance(rows, list):
            raise BrokerNodeError(f"委托数据格式异常: {rows!r}")
        orders: List[BrokerEntrust] = []
        for item in rows:
            orders.append(
                BrokerEntrust(
                    symbol=str(_find(item, "证券代码", "股票代码")),
                    name=str(_find_optional(item, "", "证券名称", "股票名称")),
                    entrust_no=str(_find_optional(item, "", "委托编号", "合同编号", "委托号")),
                    entrust_time=str(_find_optional(item, "", "委托时间", "时间")),
                    operation=str(_find_optional(item, "", "操作", "买卖标志", "委托类别")),
                    price=float(_find_optional(item, 0.0, "委托价格", "价格")),
                    amount=int(_find_optional(item, 0, "委托数量", "数量")),
                    deal_amount=int(_find_optional(item, 0, "成交数量", "已成交量")),
                    status=str(_find_optional(item, "", "状态说明", "状态", "备注")),
                )
            )
        return orders

    def get_trades(self) -> List[BrokerTrade]:
        self._require_connected()
        rows = self._request("GET", "/api/node/trades") or []
        if not isinstance(rows, list):
            raise BrokerNodeError(f"成交数据格式异常: {rows!r}")
        trades: List[BrokerTrade] = []
        for item in rows:
            trades.append(
                BrokerTrade(
                    symbol=str(_find(item, "证券代码", "股票代码")),
                    name=str(_find_optional(item, "", "证券名称", "股票名称")),
                    deal_no=str(_find_optional(item, "", "成交编号", "成交号")),
                    deal_time=str(_find_optional(item, "", "成交时间", "时间")),
                    operation=str(_find_optional(item, "", "操作", "买卖标志", "委托类别")),
                    price=float(_find_optional(item, 0.0, "成交价格", "价格")),
                    amount=int(_find_optional(item, 0, "成交数量", "数量")),
                    amount_money=float(_find_optional(item, 0.0, "成交金额", "发生金额", "金额")),
                )
            )
        return trades

    # ------------------------------------------------------------ 交易
    def _place_order(
        self, req: BrokerOrderRequest, action: str, auto_trade: bool = False
    ) -> BrokerOrderResponse:
        self._require_connected()
        body = {"security": req.security, "price": req.price, "amount": req.amount}
        if auto_trade:
            side = "buy" if action == "buy" else "sell"
            with ths_risk_controller.auto_trade_guard(
                req.security, req.price, req.amount, side
            ):
                data = self._request("POST", f"/api/node/{action}", json=body)
        else:
            data = self._request("POST", f"/api/node/{action}", json=body)
        message = (
            data.get("message", "委托已提交")
            if isinstance(data, dict)
            else "委托已提交"
        )
        order_id = (
            str(data.get("entrust_no", ""))
            if isinstance(data, dict) and data.get("entrust_no")
            else None
        )
        return BrokerOrderResponse(success=True, message=message, order_id=order_id, data=data)

    def buy(self, req: BrokerOrderRequest, auto_trade: bool = False) -> BrokerOrderResponse:
        return self._place_order(req, "buy", auto_trade=auto_trade)

    def sell(self, req: BrokerOrderRequest, auto_trade: bool = False) -> BrokerOrderResponse:
        return self._place_order(req, "sell", auto_trade=auto_trade)

    def risk_status(self) -> dict:
        return ths_risk_controller.status()

    def cancel_order(self, req: BrokerCancelRequest) -> BrokerOrderResponse:
        self._require_connected()
        data = self._request("POST", "/api/node/cancel", json={"entrust_no": req.entrust_no})
        message = (
            data.get("message", "撤单请求已提交")
            if isinstance(data, dict)
            else "撤单请求已提交"
        )
        return BrokerOrderResponse(success=True, message=message, data=data)

    def cancel_all_orders(self) -> BrokerOrderResponse:
        self._require_connected()
        data = self._request("POST", "/api/node/cancel_all")
        message = (
            data.get("message", "已发起全部撤单")
            if isinstance(data, dict)
            else "已发起全部撤单"
        )
        return BrokerOrderResponse(success=True, message=message, data=data)

    def sync(self) -> bool:
        """刷新连接状态并触发一次账户读取，用于确认链路可用。"""
        if not self.check_connection():
            return False
        self.get_account_info()
        return True


ths_service_instance = ThsBrokerService()
