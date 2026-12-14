# -*- coding: utf-8 -*-
"""关注池（watch universe）：把「我的持仓 ∪ 四价强弱榜选股 ∪ 自选盯盘」统一成一份代码集。

其中「我的持仓」= portfolio 非零持仓 ∪ lockedStocks 标记买入（active 且 volume>0）。


这是「选股 → 持仓 → 盯盘 → 交易监控」打通对齐的唯一数据源，设计原则：

- **只做交集，不引场外标的**：关注池代码最终必须与当日预测四价（predictions）取交集，
  没有预测的票不参与评测（否则 LC/偏差无从计算）。所以本模块只负责「想要看哪些票」，
  是否可评测由 service 层 intersect 决定。
- **来源可追溯**：每只票带 ``source`` 标签（holding / pick / watch），前端可展示「为什么在这」，
  提醒记录也带上，方便事后区分「持仓信号」和「选股信号」。
- **慢变量 + 缓存**：持仓在库里、选股在台账里、自选在配置里，都不是秒级变化，
  进程内按 ``universe_cache_s`` 缓存，避免 1s 评测每轮都读库/读台账。
- **只读 + 静默降级**：任一来源失败（无持仓库、台账为空、代码非法）只丢弃该来源，
  其余来源照常；全部为空时返回空池，service 层会退回全市场或给出明确提示。
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple

from src.services.trading_monitor.config import MonitorConfig

logger = logging.getLogger(__name__)

# 来源优先级：同一只票同时是持仓+选股时，展示为 holding（持仓信号权重最高）。
_SOURCE_PRIORITY = {"holding": 3, "pick": 2, "watch": 1}


@dataclass
class WatchUniverse:
    """关注池快照。"""

    codes: List[str] = field(default_factory=list)
    """有序代码列表（裸 6 位），source 优先级高者在前，代码升序。"""
    sources: Dict[str, str] = field(default_factory=dict)
    """code -> 主来源（holding / pick / watch）。"""
    all_sources: Dict[str, List[str]] = field(default_factory=dict)
    """code -> 全部来源（一只票可同时属于多个）。"""
    counts: Dict[str, int] = field(default_factory=dict)
    """来源计数：holding / pick / watch / total。"""
    errors: List[str] = field(default_factory=list)
    """来源读取失败的说明（前端可提示，但不阻断）。"""
    cached_at: float = 0.0
    mode: str = "all"

    def as_dict(self) -> Dict[str, Any]:
        return {
            "mode": self.mode,
            "codes": list(self.codes),
            "sources": dict(self.sources),
            "all_sources": {k: list(v) for k, v in self.all_sources.items()},
            "counts": dict(self.counts),
            "errors": list(self.errors),
            "cached_at": self.cached_at,
        }


def _valid_a_share(code: str) -> bool:
    text = str(code or "").strip()
    return len(text) == 6 and text.isdigit()


def _portfolio_holding_codes() -> Tuple[Set[str], Optional[str]]:
    """从 portfolio 持仓快照缓存读非零持仓代码（A 股裸 6 位）。"""
    try:
        from src.repositories.portfolio_repo import PortfolioRepository

        identities = PortfolioRepository().list_cached_position_identities()
        codes: Set[str] = set()
        for market, symbol in identities:
            if str(market or "").strip().lower() != "cn":
                continue
            text = str(symbol or "").strip()
            # symbol 可能带 sh/sz 前缀或 .SH 后缀，统一抽裸 6 位
            digits = "".join(ch for ch in text if ch.isdigit())
            if _valid_a_share(digits):
                codes.add(digits)
        return codes, None
    except Exception as exc:  # noqa: BLE001 - 无持仓库/读库失败都静默降级
        return set(), f"holdings: {type(exc).__name__}: {exc}"


def _locked_holding_codes() -> Tuple[Set[str], Optional[str]]:
    """从「标记买入」的 active locked stocks 读持仓代码（A 股裸 6 位）。

    新增持仓与个股「标记已买入」统一走 ``lockedStocks.lockStock``，盯盘信号池
    必须同时认这份数据，否则刚标记买入的票进不了 LC/偏差/做T 评测。
    已清仓（volume<=0）或非 A 股代码一律跳过，口径与 portfolio 的非零持仓对齐。
    """
    try:
        from src.repositories.locked_stock_repo import LockedStockRepository

        rows = LockedStockRepository().list_locked_stocks(status="active") or []
        codes: Set[str] = set()
        for row in rows:
            try:
                volume = float(getattr(row, "volume", 0) or 0)
            except (TypeError, ValueError):
                continue
            if volume <= 0:
                continue
            text = str(getattr(row, "code", "") or "").strip()
            digits = "".join(ch for ch in text if ch.isdigit())
            if _valid_a_share(digits):
                codes.add(digits)
        return codes, None
    except Exception as exc:  # noqa: BLE001 - 无持仓库/读库失败都静默降级
        return set(), f"locked_holdings: {type(exc).__name__}: {exc}"


def _holding_codes() -> Tuple[Set[str], Optional[str]]:
    """持仓代码 = portfolio 非零持仓 ∪ lockedStocks 标记买入（两侧各自静默降级）。

    任一侧读库失败仅丢弃该来源并留痕，另一侧照常返回；这样即使 portfolio
    账户尚未创建，标记买入的票仍然能进入盯盘信号评测。
    """
    codes: Set[str] = set()
    errors: List[str] = []
    for collector in (_portfolio_holding_codes, _locked_holding_codes):
        subset, error = collector()
        codes |= subset
        if error:
            errors.append(error)
    return codes, "; ".join(errors) if errors else None


def _pick_codes(limit: int, basis: str = "composite") -> Tuple[Set[str], Optional[str]]:
    """从四价强弱榜取前 N（默认综合强度口径，与前端榜单默认一致）。"""
    try:
        from src.services.ledger_four_price_rank import rank

        result = rank(limit=max(1, min(int(limit), 50)), basis=basis)
        codes: Set[str] = set()
        for group in ("gainers", "losers"):
            for item in result.get(group) or []:
                if not isinstance(item, dict):
                    continue
                code = str(item.get("stock_code") or "").strip()
                if _valid_a_share(code):
                    codes.add(code)
        if result.get("error"):
            return codes, f"picks: {result.get('error_code') or result['error']}"
        return codes, None
    except Exception as exc:  # noqa: BLE001
        return set(), f"picks: {type(exc).__name__}: {exc}"


def _watch_codes(raw: str) -> Tuple[Set[str], Optional[str]]:
    codes: Set[str] = set()
    bad: List[str] = []
    for part in (raw or "").split(","):
        text = part.strip()
        if not text:
            continue
        digits = "".join(ch for ch in text if ch.isdigit())
        if _valid_a_share(digits):
            codes.add(digits)
        else:
            bad.append(text)
    error = f"watch: 忽略非法代码 {','.join(bad)}" if bad else None
    return codes, error


def build_universe(config: MonitorConfig) -> WatchUniverse:
    """按配置构建关注池；``all`` 模式返回空 codes（表示不过滤）。"""
    universe = WatchUniverse(mode=config.universe_mode, cached_at=time.time())
    if config.universe_mode != "focused":
        universe.counts = {"holding": 0, "pick": 0, "watch": 0, "total": 0}
        return universe

    source_sets: Dict[str, Set[str]] = {}
    if config.include_holdings:
        codes, err = _holding_codes()
        source_sets["holding"] = codes
        if err:
            universe.errors.append(err)
    if config.include_picks:
        codes, err = _pick_codes(config.picks_limit)
        source_sets["pick"] = codes
        if err:
            universe.errors.append(err)
    watch, err = _watch_codes(config.watch_codes)
    source_sets["watch"] = watch
    if err:
        universe.errors.append(err)

    all_sources: Dict[str, List[str]] = {}
    for source, codes in source_sets.items():
        for code in codes:
            all_sources.setdefault(code, []).append(source)

    def _rank(code: str) -> Tuple[int, str]:
        sources = all_sources.get(code) or []
        primary = max(sources, key=lambda s: _SOURCE_PRIORITY.get(s, 0))
        return (-_SOURCE_PRIORITY.get(primary, 0), code)

    ordered = sorted(all_sources.keys(), key=_rank)
    universe.codes = ordered
    universe.sources = {
        code: max(all_sources[code], key=lambda s: _SOURCE_PRIORITY.get(s, 0))
        for code in ordered
    }
    universe.all_sources = {code: sorted(all_sources[code], key=lambda s: -_SOURCE_PRIORITY.get(s, 0)) for code in ordered}
    universe.counts = {
        "holding": len(source_sets.get("holding", set())),
        "pick": len(source_sets.get("pick", set())),
        "watch": len(watch),
        "total": len(ordered),
    }
    return universe


class UniverseProvider:
    """带 TTL 缓存的关注池提供者，供秒级评测线程复用。"""

    def __init__(
        self,
        config: MonitorConfig,
        *,
        clock=time.time,
        builder=build_universe,
    ) -> None:
        self.config = config
        self.clock = clock
        self.builder = builder
        self._cache: Optional[WatchUniverse] = None
        self._lock = threading.RLock()

    def get(self, *, refresh: bool = False) -> WatchUniverse:
        now = self.clock()
        with self._lock:
            if (
                not refresh
                and self._cache is not None
                and now - self._cache.cached_at <= self.config.universe_cache_s
            ):
                return self._cache
        universe = self.builder(self.config)
        universe.cached_at = now
        with self._lock:
            self._cache = universe
        return universe

    def intersect_predictions(
        self,
        predictions: Dict[str, Dict[str, Any]],
        *,
        refresh: bool = False,
    ) -> Tuple[Dict[str, Dict[str, Any]], WatchUniverse]:
        """关注池与 predictions 取交集；all 模式原样返回全部 predictions。"""
        universe = self.get(refresh=refresh)
        if universe.mode != "focused":
            return predictions, universe
        allowed = set(universe.codes)
        filtered = {code: item for code, item in predictions.items() if code in allowed}
        return filtered, universe
