"""Isolated execution for QuantDinger-style Python strategies."""

from __future__ import annotations

import ast
import multiprocessing
import types
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional


class StrategyExecutionError(RuntimeError):
    pass


# 进程隔离 + 超时只能防死循环，不能防 ``().__class__.__base__.__subclasses__()``
# 这类属性链逃逸，因此在编译前必须先做 AST 白名单校验。
_FORBIDDEN_ATTRIBUTES = {"format", "format_map"}
_FORBIDDEN_CALL_NAMES = {
    "compile",
    "delattr",
    "eval",
    "exec",
    "globals",
    "input",
    "locals",
    "memoryview",
    "open",
    "setattr",
    "type",
    "vars",
    "__import__",
}


def _validate_strategy_code(code: str) -> None:
    """拒绝一切可能逃出沙箱的语法结构（导入、dunder 访问、格式化取属性）。"""
    try:
        tree = ast.parse(code, filename="<strategy>", mode="exec")
    except SyntaxError as exc:
        raise StrategyExecutionError(f"Strategy syntax error: {exc.msg}") from exc

    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            raise StrategyExecutionError("Strategy code must not import modules")
        if isinstance(node, (ast.Global, ast.Nonlocal)):
            raise StrategyExecutionError("Strategy code must not use global/nonlocal")
        if isinstance(node, ast.Name) and node.id.startswith("__"):
            raise StrategyExecutionError(f"Strategy code must not access {node.id}")
        if isinstance(node, ast.Attribute):
            if node.attr.startswith("_") or node.attr in _FORBIDDEN_ATTRIBUTES:
                raise StrategyExecutionError(
                    f"Strategy code must not access attribute {node.attr}"
                )
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in _FORBIDDEN_CALL_NAMES:
                raise StrategyExecutionError(f"Strategy code must not call {node.func.id}")
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if "__" in node.value:
                raise StrategyExecutionError("Strategy code must not contain dunder strings")


def _safe_getattr(obj: Any, name: str, *default: Any) -> Any:
    """受限 getattr：只允许读取公开属性，堵住 getattr(x, "__class__") 的绕过。"""
    if not isinstance(name, str) or name.startswith("_") or name in _FORBIDDEN_ATTRIBUTES:
        raise StrategyExecutionError(f"Strategy code must not access attribute {name}")
    return getattr(obj, name, *default)


@dataclass(frozen=True)
class StrategySignal:
    action: str
    quantity: Optional[float] = None
    target_percent: Optional[float] = None
    reason: str = ""
    raw: Optional[dict[str, Any]] = None


class StrategyEvaluationSession:
    """Keep a strategy loaded in an isolated child process for repeated evaluations."""

    def __init__(self, *, code: str, timeout_seconds: float = 5.0):
        self.code = code
        self.timeout_seconds = max(0.1, float(timeout_seconds))
        # 先在父进程校验，非法代码不必拉起子进程
        _validate_strategy_code(code)
        context = multiprocessing.get_context("spawn")
        parent_connection, child_connection = context.Pipe()
        self._connection = parent_connection
        self._process = context.Process(
            target=_strategy_process_main,
            args=(code, child_connection),
            daemon=True,
        )
        self._process.start()
        child_connection.close()
        if not self._connection.poll(min(self.timeout_seconds, 3.0)):
            self.close()
            raise StrategyExecutionError("Strategy process failed to start")
        message = self._connection.recv()
        if message != {"ready": True}:
            self.close()
            raise StrategyExecutionError(f"Strategy initialization failed: {message}")

    def evaluate(self, context: dict[str, Any]) -> StrategySignal:
        if not self._process.is_alive():
            raise StrategyExecutionError("Strategy process is not running")
        self._connection.send(context)
        if not self._connection.poll(self.timeout_seconds):
            self.close()
            raise StrategyExecutionError("Strategy evaluation timed out")
        message = self._connection.recv()
        if not isinstance(message, dict):
            raise StrategyExecutionError("Strategy returned an invalid response")
        if not message.get("ok"):
            raise StrategyExecutionError(str(message.get("error") or "Strategy failed"))
        return _normalize_signal(message.get("result"))

    def close(self) -> None:
        process = getattr(self, "_process", None)
        connection = getattr(self, "_connection", None)
        if process is not None and process.is_alive():
            process.terminate()
            process.join(timeout=1.0)
        if connection is not None:
            connection.close()

    def __enter__(self) -> "StrategyEvaluationSession":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        del exc_type, exc, traceback
        self.close()


def execute_strategy_code(
    *,
    code: str,
    context: dict[str, Any],
    timeout_seconds: float = 5.0,
) -> StrategySignal:
    with StrategyEvaluationSession(
        code=code,
        timeout_seconds=timeout_seconds,
    ) as session:
        return session.evaluate(context)


def _strategy_process_main(code: str, connection) -> None:
    try:
        namespace = _load_strategy_namespace(code)
        runtime = _StrategyRuntime(namespace)
        connection.send({"ready": True})
        while True:
            try:
                context = connection.recv()
            except EOFError:
                return
            if context is None:
                return
            try:
                result = runtime.evaluate(context)
                connection.send({"ok": True, "result": result})
            except Exception as exc:
                connection.send({"ok": False, "error": f"{type(exc).__name__}: {exc}"})
    except Exception as exc:
        try:
            connection.send({"ready": False, "error": f"{type(exc).__name__}: {exc}"})
        except Exception:
            pass
    finally:
        connection.close()


def _load_strategy_namespace(code: str) -> dict[str, Any]:
    safe_builtins = {
        "abs": abs,
        "all": all,
        "any": any,
        "bool": bool,
        "dict": dict,
        "enumerate": enumerate,
        "float": float,
        "getattr": _safe_getattr,
        "int": int,
        "len": len,
        "list": list,
        "max": max,
        "min": min,
        "range": range,
        "round": round,
        "set": set,
        "sorted": sorted,
        "str": str,
        "sum": sum,
        "tuple": tuple,
        "zip": zip,
        "isinstance": isinstance,
        "Exception": Exception,
        "ValueError": ValueError,
        "RuntimeError": RuntimeError,
    }
    namespace: dict[str, Any] = {"__builtins__": safe_builtins}
    _validate_strategy_code(code)
    compiled = compile(code, "<strategy>", "exec")
    exec(compiled, namespace, namespace)
    return namespace


def _normalize_signal(value: Any) -> StrategySignal:
    if value is None:
        return StrategySignal(action="hold")
    if isinstance(value, str):
        action = value.strip().lower()
        if action not in {"buy", "sell", "hold"}:
            raise StrategyExecutionError(f"Unsupported strategy action: {action}")
        return StrategySignal(action=action)
    if not isinstance(value, dict):
        raise StrategyExecutionError("Strategy result must be a dict or action string")
    action = str(value.get("action") or value.get("signal") or "hold").strip().lower()
    if action not in {"buy", "sell", "hold"}:
        raise StrategyExecutionError(f"Unsupported strategy action: {action}")
    quantity = value.get("quantity")
    if quantity is not None:
        try:
            quantity = float(quantity)
        except (TypeError, ValueError) as exc:
            raise StrategyExecutionError("Strategy quantity must be numeric") from exc
        if quantity <= 0:
            raise StrategyExecutionError("Strategy quantity must be positive")
    target_percent = value.get("target_percent")
    if target_percent is not None:
        try:
            target_percent = float(target_percent)
        except (TypeError, ValueError) as exc:
            raise StrategyExecutionError("Strategy target percent must be numeric") from exc
        if not 0.0 <= target_percent <= 1.0:
            raise StrategyExecutionError("Strategy target percent must be between 0 and 1")
    return StrategySignal(
        action=action,
        quantity=quantity,
        target_percent=target_percent,
        reason=str(value.get("reason") or ""),
        raw=value,
    )


class _PortfolioView:
    def __init__(
        self,
        *,
        starting_cash: float,
        available_cash: float,
        total_value: float,
        position: dict[str, Any],
    ):
        self.starting_cash = float(starting_cash)
        self.available_cash = float(available_cash)
        self.total_value = float(total_value)
        self.positions = {
            "__single__": types.SimpleNamespace(**position),
        }


class _StrategyContext:
    def __init__(self):
        self.params: dict[str, Any] = {}
        self.current_dt: Any = None
        self.previous_trading_date: Any = None
        self.portfolio = _PortfolioView(
            starting_cash=0.0,
            available_cash=0.0,
            total_value=0.0,
            position={"quantity": 0.0, "average_entry_price": 0.0},
        )
        self.data: Any = None
        self.universe: list[str] = []
        self.subscriptions: list[dict[str, Any]] = []
        self.warmup = 0
        self.metadata: dict[str, Any] = {}
        self.benchmark = ""

    def set_universe(self, symbols) -> None:
        self.universe = [str(symbol) for symbol in (symbols or [])]

    def subscribe(self, *, frequency: str = "1d", **kwargs) -> None:
        item = {"frequency": frequency, **kwargs}
        if item not in self.subscriptions:
            self.subscriptions.append(item)

    def set_warmup(self, bars: int) -> None:
        self.warmup = max(0, int(bars))

    def set_metadata(self, **kwargs) -> None:
        self.metadata.update(kwargs)

    def set_benchmark(self, symbol: str) -> None:
        self.benchmark = str(symbol)


class _StrategyRuntime:
    def __init__(self, namespace: dict[str, Any]):
        self.namespace = namespace
        self.evaluate_function = namespace.get("evaluate")
        self.initialize_function = namespace.get("initialize")
        self.handle_data_function = namespace.get("handle_data")
        if not callable(self.evaluate_function) and not callable(self.handle_data_function):
            raise StrategyExecutionError(
                "Strategy must define evaluate(context) or handle_data(context, data)"
            )
        self.g = types.SimpleNamespace(
            symbol=self.namespace.get("symbol") or "USStock:SPY"
        )
        self.context = _StrategyContext()
        self._initialized = False
        self._bars: list[dict[str, Any]] = []
        self._pending_action: Optional[dict[str, Any]] = None
        self.namespace.update(
            {
                "g": self.g,
                "get_history": self.get_history,
                "get_position": self.get_position,
                "order": self.order,
                "order_target": self.order_target,
                "order_target_percent": self.order_target_percent,
            }
        )

    def evaluate(self, context_payload: dict[str, Any]) -> Any:
        if callable(self.evaluate_function):
            return self.evaluate_function(context_payload)
        return self._evaluate_quantdinger(context_payload)

    def _evaluate_quantdinger(self, context_payload: dict[str, Any]) -> dict[str, Any]:
        self._bars = list(context_payload.get("bars") or [])
        self._pending_action = None
        self._update_context(context_payload)
        if not self._initialized:
            if callable(self.initialize_function):
                try:
                    self.initialize_function(self.context)
                except TypeError:
                    self.initialize_function()
            self._initialized = True
        data = _market_data_view(self._bars)
        try:
            self.handle_data_function(self.context, data)
        except TypeError:
            self.handle_data_function(self.context)
        return self._pending_action or {"action": "hold"}

    def _update_context(self, payload: dict[str, Any]) -> None:
        position = dict(payload.get("position") or {})
        portfolio = dict(payload.get("portfolio") or {})
        bars = payload.get("bars") or []
        current_bar = bars[-1] if bars else {}
        current_dt = (
            datetime.fromtimestamp(
                int(current_bar.get("time") or 0),
                tz=timezone.utc,
            )
            if current_bar.get("time")
            else None
        )
        self.context.previous_trading_date = self.context.current_dt
        self.context.current_dt = current_dt
        self.context.params = dict(payload.get("params") or {})
        self.context.data = _market_data_view(bars)
        self.context.portfolio = _PortfolioView(
            starting_cash=float(portfolio.get("initial_capital") or 0.0),
            available_cash=float(portfolio.get("cash") or 0.0),
            total_value=float(portfolio.get("equity") or 0.0),
            position=position,
        )

    def get_history(
        self,
        count: int,
        frequency: str,
        field: str,
        symbol: str = "",
    ):
        del frequency, symbol
        try:
            import pandas as pd
        except ImportError as exc:
            raise StrategyExecutionError("pandas is required by get_history") from exc
        rows = self._bars[-max(0, int(count)):]
        if not rows:
            return pd.DataFrame(columns=[field])
        payload = []
        for bar in rows:
            item = {field: bar.get(field)}
            item["time"] = bar.get("time")
            payload.append(item)
        return pd.DataFrame(payload)

    def get_position(self, symbol: str = ""):
        del symbol
        position = self.context.portfolio.positions["__single__"]
        return types.SimpleNamespace(
            quantity=float(getattr(position, "quantity", 0.0)),
            average_entry_price=float(
                getattr(position, "average_entry_price", 0.0)
            ),
        )

    def order(
        self,
        symbol: str,
        quantity: float,
        *,
        side: str = "",
        reason: str = "",
        **kwargs,
    ) -> None:
        del symbol, kwargs
        action = str(side or ("buy" if float(quantity) > 0 else "sell")).lower()
        self._pending_action = {
            "action": action,
            "quantity": abs(float(quantity)),
            "reason": reason,
        }

    def order_target(
        self,
        symbol: str,
        quantity: float,
        *,
        reason: str = "",
        **kwargs,
    ) -> None:
        del symbol, kwargs
        current = self.get_position().quantity
        target = max(0.0, float(quantity))
        if target > current:
            action = "buy"
            amount = target - current
        elif target < current:
            action = "sell"
            amount = current - target
        else:
            action = "hold"
            amount = 0.0
        self._pending_action = {
            "action": action,
            "quantity": amount,
            "reason": reason,
        }

    def order_target_percent(
        self,
        symbol: str,
        target_percent: float,
        *,
        reason: str = "",
        **kwargs,
    ) -> None:
        del symbol, kwargs
        current = self.get_position().quantity
        target = min(1.0, max(0.0, float(target_percent)))
        if target <= 0 and current > 0:
            action = "sell"
        elif target > 0 and current <= 0:
            action = "buy"
        else:
            action = "hold"
        self._pending_action = {
            "action": action,
            "target_percent": target,
            "reason": reason,
        }


def _market_data_view(bars: list[dict[str, Any]]) -> types.SimpleNamespace:
    current = bars[-1] if bars else {}
    return types.SimpleNamespace(
        bars=bars,
        current=current,
        close=current.get("close"),
        open=current.get("open"),
        high=current.get("high"),
        low=current.get("low"),
        volume=current.get("volume"),
    )
