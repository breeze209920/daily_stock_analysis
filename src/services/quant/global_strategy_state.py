# -*- coding: utf-8 -*-
"""P1 动态线跨周期状态：吊灯止损 / 移动止盈峰值只上移，跨盯盘周期保留。

问题背景
--------
P0 ``evaluate_dynamic_exit`` 的吊灯线依赖 ``peak_price``（持仓期最高价）、移动止盈
依赖近 N 日高点。这两者是**路径依赖**状态：本次盯盘算出的峰值若不保存，下次进程
重启/下一轮盯盘就会丢失，导致止损线后退（本该只上移却下移）——这是实盘大忌。

设计（遵循仓库「复用 + 依赖注入 + 最小改动」约束）
------------------------------------------------
* :class:`PeakState`  —— 单票可序列化状态（峰值、动态止损线、动态止盈线、版本、时间）
* :class:`StateStore` —— 抽象接口（get/upsert/delete/all），调用方注入实现
* :class:`InMemoryStateStore` —— 进程内实现，便于单测/回测
* :class:`JsonFileStateStore` —— 落 ``data/*.json``，与仓库其他轻量状态文件同惯例；
  原子写（临时文件 + 替换），避免盯盘进程崩溃写坏状态
* :func:`advance_peaks` —— 用最新 HLC 更新峰值（**只上移**），并把更新后的峰值
  回填给 P0 的 ``evaluate_dynamic_exit``；本模块不重复实现任何止盈止损判定。

不写死路径、不碰网络、不引入 ORM；状态键为 ``stock_code``，天然支持逐票调参共存。
"""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
import threading
import time
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from typing import Any, Iterator, Mapping, MutableMapping, Optional

try:  # pragma: no cover - POSIX 分支
    import fcntl as _fcntl
except ImportError:  # pragma: no cover - Windows 分支
    _fcntl = None

try:  # pragma: no cover - Windows 分支
    import msvcrt as _msvcrt
except ImportError:  # pragma: no cover - POSIX 分支
    _msvcrt = None

from src.services.quant.global_strategy import _num, _opt_num


@dataclass
class PeakState:
    """单票动态线状态（可 JSON 序列化）。

    ``peak_price``   —— 持仓期最高价（吊灯线基准），只上移；
    ``dynamic_stop`` —— 上次生效的止损线，只上移（防止吊灯线回撤）；
    ``dynamic_target``—— 上次生效的止盈目标（预测高位随批次刷新，允许上下调整）；
    ``peak_ts``      —— 峰值更新时间（毫秒），供审计与 staleness 判定。
    """

    stock_code: str
    peak_price: float = 0.0
    dynamic_stop: float = 0.0
    dynamic_target: Optional[float] = None
    peak_ts: Optional[int] = None
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "PeakState":
        return cls(
            stock_code=str(data.get("stock_code") or ""),
            peak_price=_num(data.get("peak_price")),
            dynamic_stop=_num(data.get("dynamic_stop")),
            dynamic_target=_opt_num(data.get("dynamic_target")),
            peak_ts=int(_num(data.get("peak_ts"))) or None,
            meta=dict(data.get("meta") or {}),
        )


class StateStore(ABC):
    """状态存储抽象（依赖注入点）。"""

    @abstractmethod
    def get(self, stock_code: str) -> Optional[PeakState]:
        ...

    @abstractmethod
    def upsert(self, state: PeakState) -> None:
        ...

    @abstractmethod
    def delete(self, stock_code: str) -> None:
        ...

    @abstractmethod
    def all(self) -> dict[str, PeakState]:
        ...


class InMemoryStateStore(StateStore):
    """进程内状态存储；单测/回测用，天然线程安全。"""

    def __init__(self) -> None:
        self._data: MutableMapping[str, PeakState] = {}
        self._lock = threading.RLock()

    def get(self, stock_code: str) -> Optional[PeakState]:
        with self._lock:
            state = self._data.get(stock_code)
            return PeakState.from_dict(state.to_dict()) if state else None  # 返回副本

    def upsert(self, state: PeakState) -> None:
        with self._lock:
            self._data[state.stock_code] = PeakState.from_dict(state.to_dict())

    def delete(self, stock_code: str) -> None:
        with self._lock:
            self._data.pop(stock_code, None)

    def all(self) -> dict[str, PeakState]:
        with self._lock:
            return {k: PeakState.from_dict(v.to_dict()) for k, v in self._data.items()}

    def __len__(self) -> int:
        with self._lock:
            return len(self._data)


class JsonFileStateStore(StateStore):
    """JSON 文件状态存储；one file per store，原子替换写入 + 跨进程排他锁。

    ``path`` 由调用方给定（约定落在 data/ 下），本类不猜项目根目录。

    并发安全分两层：
    * 进程内 ``threading.RLock`` —— 保护同一实例的线程并发；
    * 跨进程 ``flock``(POSIX) / ``msvcrt.locking``(Windows) —— 锁在独立的
      ``<path>.lock`` 文件上，而不是会被引用的状态文件本身（后者会被 os.replace
      换掉，锁随之失效）。锁覆盖整个 read-modify-write 周期，避免多 worker
      或运维脚本并发写时互相覆盖丢失状态。
    """

    def __init__(self, path: str) -> None:
        self.path = os.fspath(path)
        self._lock = threading.RLock()
        self._lock_path = self.path + ".lock"
        parent = os.path.dirname(os.path.abspath(self.path))
        if parent:
            os.makedirs(parent, exist_ok=True)

    @contextlib.contextmanager
    def _cross_process_lock(self) -> Iterator[None]:
        """跨平台排他文件锁；无可用 FileLock 实现时退化为仅进程内锁。"""
        with open(self._lock_path, "a+b") as lock_fh:
            fd = lock_fh.fileno()
            locked = False
            try:
                if _fcntl is not None:
                    _fcntl.flock(fd, _fcntl.LOCK_EX)
                    locked = True
                elif _msvcrt is not None:
                    lock_fh.seek(0)
                    _msvcrt.locking(fd, _msvcrt.LK_LOCK, 1)
                    locked = True
                yield
            finally:
                if locked:
                    try:
                        if _fcntl is not None:
                            _fcntl.flock(fd, _fcntl.LOCK_UN)
                        else:
                            lock_fh.seek(0)
                            _msvcrt.locking(fd, _msvcrt.LK_UNLCK, 1)  # type: ignore[union-attr]
                    except OSError:  # pragma: no cover - 锁文件被外部移除
                        pass

    def _load_raw(self) -> dict[str, Any]:
        if not os.path.exists(self.path):
            return {}
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):  # 损坏/不可读 → 视作空，不中断盯盘；不静默丢弃原文件
            return {}

    def _write_raw(self, data: Mapping[str, Any]) -> None:
        parent = os.path.dirname(os.path.abspath(self.path))
        fd, tmp = tempfile.mkstemp(prefix=".peak_state_", suffix=".json", dir=parent)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(dict(data), fh, ensure_ascii=False, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
        finally:
            if os.path.exists(tmp):  # pragma: no cover - 异常清理
                os.unlink(tmp)

    def get(self, stock_code: str) -> Optional[PeakState]:
        with self._lock, self._cross_process_lock():
            raw = self._load_raw().get(stock_code)
            return PeakState.from_dict(raw) if isinstance(raw, dict) else None

    def upsert(self, state: PeakState) -> None:
        with self._lock, self._cross_process_lock():
            data = self._load_raw()
            data[state.stock_code] = state.to_dict()
            self._write_raw(data)

    def delete(self, stock_code: str) -> None:
        with self._lock, self._cross_process_lock():
            data = self._load_raw()
            if data.pop(stock_code, None) is not None:
                self._write_raw(data)

    def all(self) -> dict[str, PeakState]:
        with self._lock, self._cross_process_lock():
            return {
                k: PeakState.from_dict(v)
                for k, v in self._load_raw().items() if isinstance(v, dict)
            }

    def __len__(self) -> int:
        with self._lock, self._cross_process_lock():
            return len(self._load_raw())


def advance_peaks(
    stock_code: str,
    high: Optional[float],
    low: Optional[float],
    last: Optional[float],
    *,
    store: StateStore,
    prev_stop: Optional[float] = None,
    prev_target: Optional[float] = None,
    now_ms: Optional[int] = None,
    meta: Optional[Mapping[str, Any]] = None,
) -> PeakState:
    """用最新 HLC 推进单票峰值状态（只上移），返回更新后的状态。

    - ``peak_price = max(历史峰值, 本次 high, last)`` —— 只上移；
    - ``dynamic_stop = max(历史止损线, 新传入 prev_stop)`` —— 只上移（吊灯线防后退）；
    - ``dynamic_target`` 取新传入目标（预测高位随批次刷新，允许调整）；
    - 无有效价格时原样返回旧状态（或建空状态），不产生伪峰值。

    调用方拿到返回状态后，把 ``peak_price`` 回填给 P0 ``evaluate_dynamic_exit`` 的
    ``position['peak_price']``，即可让吊灯线跨周期只上移。
    """
    code = str(stock_code or "").strip()
    state = store.get(code) or PeakState(stock_code=code)

    hi = _opt_num(high)
    last_v = _opt_num(last)
    candidates = [v for v in (hi, last_v) if v is not None]
    if candidates:
        new_peak = max([state.peak_price] + candidates)
        if new_peak > state.peak_price + 1e-9:
            state.peak_price = round(new_peak, 4)
            state.peak_ts = int(now_ms if now_ms is not None else time.time() * 1000)

    stop_candidates = [v for v in (state.dynamic_stop, _opt_num(prev_stop)) if v is not None]
    if stop_candidates:
        state.dynamic_stop = round(max(stop_candidates), 4)
    if prev_target is not None:
        state.dynamic_target = prev_target
    if meta:
        state.meta.update(dict(meta))

    store.upsert(state)
    return state


def sync_position_with_state(
    position: Mapping[str, Any],
    state: Optional[PeakState],
) -> dict[str, Any]:
    """把持久化的峰值回填到 P0 输入（非破坏性，返回新 dict）。

    仅在 ``state.peak_price`` 高于持仓自带 ``peak_price`` 时回填——保证峰值不后退。
    """
    out = dict(position)
    if state is None:
        return out
    current = _opt_num(out.get("peak_price")) or 0.0
    if state.peak_price > current:
        out["peak_price"] = state.peak_price
    return out


def iter_state_codes(store: StateStore) -> Iterator[str]:
    """遍历当前所有有状态的标的（供批量盯盘/清理过期状态）。"""
    yield from sorted(store.all().keys())


__all__ = [
    "PeakState", "StateStore", "InMemoryStateStore", "JsonFileStateStore",
    "advance_peaks", "sync_position_with_state", "iter_state_codes",
]
