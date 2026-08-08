# -*- coding: utf-8 -*-
"""
THS 自动交易服务端风控
=====================
在服务端强制约束自动委托，防止绕过前端开关直接调用下单接口：
- 单笔最大金额（元）
- 每日自动委托次数上限
- 每日自动委托总金额上限
- 同股同向冷却时间（秒）
- 可选股票白名单（6 位代码，逗号分隔）

状态持久化到 JSON 文件，服务重启后当日计数不重置。
自动委托全程持有锁（校验 → 下单 → 登记），既防止并发绕过额度，
也避免多个自动委托同时驱动同一同花顺客户端（UI 自动化非线程安全）。

配置环境变量：
    THS_RISK_MAX_AMOUNT_PER_ORDER   默认 20000
    THS_RISK_DAILY_ORDER_LIMIT      默认 10
    THS_RISK_DAILY_AMOUNT_LIMIT     默认 100000
    THS_RISK_COOLDOWN_SEC           默认 300
    THS_RISK_ALLOWED_STOCKS         可选，逗号分隔 6 位代码白名单
    THS_RISK_STATE_FILE             默认 data/ths_risk_state.json
"""

from __future__ import annotations

import json
import os
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Set

MAX_AMOUNT_PER_ORDER = float(os.getenv("THS_RISK_MAX_AMOUNT_PER_ORDER", "20000"))
DAILY_ORDER_LIMIT = int(os.getenv("THS_RISK_DAILY_ORDER_LIMIT", "10"))
DAILY_AMOUNT_LIMIT = float(os.getenv("THS_RISK_DAILY_AMOUNT_LIMIT", "100000"))
COOLDOWN_SEC = int(os.getenv("THS_RISK_COOLDOWN_SEC", "300"))
ALLOWED_STOCKS: Set[str] = {
    s.strip()
    for s in os.getenv("THS_RISK_ALLOWED_STOCKS", "").split(",")
    if s.strip()
}
STATE_FILE = os.getenv("THS_RISK_STATE_FILE", "data/ths_risk_state.json")


class RiskControlError(Exception):
    """自动委托被风控拦截。"""


class ThsRiskController:
    def __init__(
        self,
        state_file: str = STATE_FILE,
        max_amount_per_order: Optional[float] = None,
        daily_order_limit: Optional[int] = None,
        daily_amount_limit: Optional[float] = None,
        cooldown_sec: Optional[int] = None,
        allowed_stocks: Optional[List[str]] = None,
    ) -> None:
        self.state_file = Path(state_file)
        self.max_amount_per_order = (
            max_amount_per_order if max_amount_per_order is not None else MAX_AMOUNT_PER_ORDER
        )
        self.daily_order_limit = (
            daily_order_limit if daily_order_limit is not None else DAILY_ORDER_LIMIT
        )
        self.daily_amount_limit = (
            daily_amount_limit if daily_amount_limit is not None else DAILY_AMOUNT_LIMIT
        )
        self.cooldown_sec = cooldown_sec if cooldown_sec is not None else COOLDOWN_SEC
        self.allowed_stocks: Set[str] = (
            set(allowed_stocks) if allowed_stocks is not None else ALLOWED_STOCKS
        )
        self._lock = threading.Lock()
        self._state: Dict[str, object] = self._load()

    # ------------------------------------------------------------ 状态持久化
    def _load(self) -> Dict[str, object]:
        try:
            if self.state_file.exists():
                raw = json.loads(self.state_file.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return raw
        except Exception:  # noqa: BLE001 - 状态文件损坏时从头开始
            pass
        return {"date": "", "order_count": 0, "total_amount": 0.0, "last_trades": {}}

    def _save(self) -> None:
        try:
            self.state_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_file.with_suffix(".tmp")
            tmp.write_text(json.dumps(self._state, ensure_ascii=False), encoding="utf-8")
            tmp.replace(self.state_file)
        except Exception:  # noqa: BLE001 - 持久化失败不阻塞交易，但内存状态仍生效
            pass

    @staticmethod
    def _today() -> str:
        return time.strftime("%Y-%m-%d")

    def _rollover_locked(self) -> None:
        today = self._today()
        if self._state.get("date") != today:
            self._state["date"] = today
            self._state["order_count"] = 0
            self._state["total_amount"] = 0.0
            self._state["last_trades"] = {}
            self._save()

    # ------------------------------------------------------------ 校验与登记
    def _check_locked(self, code: str, price: float, amount: int, side: str) -> None:
        order_amount = round(price * amount, 2)
        if order_amount <= 0:
            raise RiskControlError("自动委托金额非法")
        if order_amount > self.max_amount_per_order:
            raise RiskControlError(
                f"单笔自动委托金额 {order_amount:.2f} 元超过上限 {self.max_amount_per_order:.0f} 元，已拦截"
            )
        self._rollover_locked()
        count = int(self._state.get("order_count") or 0)
        total = float(self._state.get("total_amount") or 0.0)
        if count >= self.daily_order_limit:
            raise RiskControlError(
                f"今日自动委托次数已达上限 {self.daily_order_limit} 次，已拦截"
            )
        if total + order_amount > self.daily_amount_limit:
            raise RiskControlError(
                f"今日自动委托金额将超过上限 {self.daily_amount_limit:.0f} 元，已拦截"
            )
        last_trades = self._state.get("last_trades")
        if not isinstance(last_trades, dict):
            last_trades = {}
        last = last_trades.get(f"{code}:{side}")
        now = int(time.time())
        if isinstance(last, dict) and now - int(last.get("ts", 0)) < self.cooldown_sec:
            raise RiskControlError(f"{code} 同向冷却中，请稍后再试")

    def _commit_locked(self, code: str, price: float, amount: int, side: str) -> None:
        order_amount = round(price * amount, 2)
        self._state["order_count"] = int(self._state.get("order_count") or 0) + 1
        self._state["total_amount"] = round(
            float(self._state.get("total_amount") or 0.0) + order_amount, 2
        )
        last_trades = self._state.get("last_trades")
        if not isinstance(last_trades, dict):
            last_trades = {}
        last_trades[f"{code}:{side}"] = {"ts": int(time.time())}
        self._state["last_trades"] = last_trades
        self._save()

    # ------------------------------------------------------------ 对外接口
    def check_auto_trade(self, security: str, price: float, amount: int, side: str) -> None:
        """独立校验（不登记），供测试与只读场景使用。"""
        code = str(security)[-6:]
        if self.allowed_stocks and code not in self.allowed_stocks:
            raise RiskControlError(f"自动交易白名单未包含 {code}，已拦截")
        with self._lock:
            self._check_locked(code, price, amount, side)

    @contextmanager
    def auto_trade_guard(
        self, security: str, price: float, amount: int, side: str
    ) -> Iterator[None]:
        """自动委托全程守卫：校验通过 → yield（下单）→ 成功登记额度/冷却。

        若下单抛异常则不登记（失败不占用额度），异常向上传播。
        """
        code = str(security)[-6:]
        if self.allowed_stocks and code not in self.allowed_stocks:
            raise RiskControlError(f"自动交易白名单未包含 {code}，已拦截")
        with self._lock:
            self._check_locked(code, price, amount, side)
            try:
                yield
            except BaseException:
                raise
            else:
                self._commit_locked(code, price, amount, side)

    def status(self) -> Dict[str, object]:
        with self._lock:
            self._rollover_locked()
            return {
                "date": self._state.get("date") or self._today(),
                "order_count": int(self._state.get("order_count") or 0),
                "total_amount": round(float(self._state.get("total_amount") or 0.0), 2),
                "daily_order_limit": self.daily_order_limit,
                "daily_amount_limit": self.daily_amount_limit,
                "max_amount_per_order": self.max_amount_per_order,
                "cooldown_sec": self.cooldown_sec,
                "allowed_stocks": sorted(self.allowed_stocks) if self.allowed_stocks else None,
            }


ths_risk_controller = ThsRiskController()
