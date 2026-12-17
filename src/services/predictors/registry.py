# -*- coding: utf-8 -*-
"""Predictor 注册表：按 name 查找统一预测实现。"""
from __future__ import annotations

import threading
from typing import Dict, Iterable, List, Optional

from src.services.predictors.protocol import Predictor


class PredictorRegistry:
    """线程安全的 predictor 注册表（纯增量）。"""

    def __init__(self) -> None:
        self._items: Dict[str, Predictor] = {}
        self._lock = threading.RLock()

    def register(self, predictor: Predictor, *, replace: bool = False) -> Predictor:
        name = str(getattr(predictor, "name", "") or "").strip()
        if not name:
            raise ValueError("predictor.name must not be empty")
        with self._lock:
            if name in self._items and not replace:
                raise ValueError(f"predictor already registered: {name}")
            self._items[name] = predictor
        return predictor

    def get(self, name: str) -> Optional[Predictor]:
        with self._lock:
            return self._items.get(str(name).strip())

    def require(self, name: str) -> Predictor:
        predictor = self.get(name)
        if predictor is None:
            raise KeyError(f"unknown predictor: {name}")
        return predictor

    def names(self) -> List[str]:
        with self._lock:
            return sorted(self._items)

    def register_many(self, predictors: Iterable[Predictor], *, replace: bool = False) -> None:
        for predictor in predictors:
            self.register(predictor, replace=replace)

    def clear(self) -> None:
        """仅供测试隔离；生产路径不调用。"""
        with self._lock:
            self._items.clear()


registry = PredictorRegistry()
