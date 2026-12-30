"""Opt-in dynamic forecast routing: regime/tier aware, load aware, with circuit breakers.

Design sources: vLLM Router's power-of-two/least-loaded and circuit-breaker ideas,
Ray Serve's imbalance fallback, and KServe's explicit choice/fallback semantics.
The production default remains the repository's strict single-engine mode.
"""
from __future__ import annotations

import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from src.stock_platform.users import ROLE_RANK

AUTO_ROUTE_ENV = "FORECAST_AUTO_ROUTE"
MODE_KRONOS = "kronos"
MODE_ENGINE = "engine"
MODE_RANDOM = "random"
MODES = (MODE_KRONOS, MODE_ENGINE, MODE_RANDOM)

# In-process concurrency budgets. They are deliberately conservative: a single
# process must not start an unbounded number of 60-180s Kronos inferences.
CAPACITY = {MODE_KRONOS: 2, MODE_ENGINE: 4, MODE_RANDOM: 8}
FAILURE_THRESHOLD = 3
COOLDOWN_SECONDS = 30.0

REGIME_BULL = {"trend_up", "bull"}
REGIME_BEAR = {"trend_down", "bear", "crash"}
EXPENSIVE_MODES = {MODE_KRONOS}


@dataclass
class RouteDecision:
    mode: str
    candidates: List[str]
    reasons: List[str] = field(default_factory=list)
    regime: Optional[str] = None
    role: str = "viewer"
    load: Dict[str, int] = field(default_factory=dict)
    failover: bool = False
    probe: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "enabled": True,
            "selected_mode": self.mode,
            "candidates": list(self.candidates),
            "regime": self.regime,
            "role": self.role,
            "load": dict(self.load),
            "reasons": list(self.reasons),
            "failover": self.failover,
            "probe": self.probe,
        }


class _BackendState:
    def __init__(self, mode: str) -> None:
        self._mode = mode
        self._lock = threading.Lock()
        self._in_flight = 0
        self._failures = 0
        self._open_until = 0.0

    def stats(self, now: float) -> Dict[str, Any]:
        with self._lock:
            return {
                "in_flight": self._in_flight,
                "circuit_open": self._open_until > now,
                "failures": self._failures,
            }

    def is_available(self, now: float) -> bool:
        with self._lock:
            if self._open_until > now or self._in_flight >= CAPACITY[self._mode]:
                return False
            # After cooldown, wait for pre-open work to drain before permitting
            # one half-open request. That request itself occupies the sole slot.
            return self._failures < FAILURE_THRESHOLD or self._in_flight == 0

    def is_half_open_probe(self, now: float) -> bool:
        with self._lock:
            return (
                self._failures >= FAILURE_THRESHOLD
                and self._open_until <= now
                and self._in_flight == 0
            )

    def acquire(self, now: float) -> bool:
        with self._lock:
            if self._open_until > now:
                return False
            if self._in_flight >= CAPACITY[self._mode]:
                return False
            if self._failures >= FAILURE_THRESHOLD and self._in_flight > 0:
                return False
            self._in_flight += 1
            return True

    def release(self, success: bool, now: float) -> None:
        with self._lock:
            self._in_flight = max(0, self._in_flight - 1)
            if success:
                # A request started before the breaker opened must not cancel
                # an active cooldown merely because it finished successfully.
                if self._open_until <= now:
                    self._failures = 0
                    self._open_until = 0.0
            else:
                self._failures += 1
                if self._failures >= FAILURE_THRESHOLD:
                    self._open_until = now + COOLDOWN_SECONDS


class ForecastRouter:
    """Stateless selection plus per-process health/load state."""

    def __init__(self) -> None:
        self._states = {mode: _BackendState(mode) for mode in MODES}

    def enabled(self) -> bool:
        raw = str(os.getenv(AUTO_ROUTE_ENV, "false") or "").strip().lower()
        return raw in {"1", "true", "yes", "on"}

    def _preference(self, configured: str, regime: Optional[str], role: str,
                    allow_kronos: bool) -> List[str]:
        tier = ROLE_RANK.get(role, ROLE_RANK["viewer"])
        if tier >= ROLE_RANK["trader"] and allow_kronos:
            expensive_first = regime in REGIME_BULL or regime is None
        else:
            expensive_first = False
        if regime in REGIME_BEAR:
            order = [MODE_ENGINE, MODE_KRONOS if allow_kronos else MODE_RANDOM, MODE_RANDOM]
        elif regime == "range":
            order = [MODE_ENGINE, MODE_RANDOM, MODE_KRONOS if allow_kronos else MODE_ENGINE]
        elif expensive_first:
            order = [MODE_KRONOS, MODE_ENGINE, MODE_RANDOM]
        else:
            order = [MODE_ENGINE, MODE_RANDOM, MODE_KRONOS if allow_kronos else MODE_ENGINE]
        # An observed regime overrides the configured default; unknown regimes keep it first.
        ordered = ([configured] + [m for m in order if m != configured]) if regime is None else (
            [m for m in order if m != configured] + [configured]
        )
        seen, out = set(), []
        for mode in ordered:
            if mode in seen or (mode in EXPENSIVE_MODES and not allow_kronos):
                continue
            seen.add(mode)
            out.append(mode)
        return out or [MODE_ENGINE]

    def select(self, configured: str = MODE_KRONOS, *, regime: Optional[str] = None,
               role: str = "viewer", allow_kronos: bool = True,
               exclude: Optional[List[str]] = None) -> RouteDecision:
        now = time.monotonic()
        excluded = set(exclude or ())
        candidates = [m for m in self._preference(configured, regime, role, allow_kronos) if m not in excluded]
        if not candidates:
            candidates = [m for m in MODES if m not in excluded] or [MODE_ENGINE]
        reasons: List[str] = []
        eligible = [m for m in candidates if self._states[m].is_available(now)]
        if not eligible:
            # Keep the preferred order for diagnostics, but never bypass an open
            # circuit or a full capacity budget during candidate acquisition.
            eligible = list(candidates)
            reasons.append("all_backends_unavailable")
        # Power of two choices: policy preference first, then least in-flight usage.
        finalists = eligible[:2]
        load = {m: self.stats()[m]["in_flight"] for m in MODES}
        winner = min(finalists, key=lambda m: (load[m] / CAPACITY[m], candidates.index(m)))
        probe = self._states[winner].is_half_open_probe(now)
        if probe:
            reasons.append("half_open_probe")
        reasons.append(f"regime={regime or 'unknown'}")
        reasons.append(f"role={role}")
        reasons.append(f"load={load[winner]}/{CAPACITY[winner]}")
        return RouteDecision(winner, candidates, reasons, regime, role, load, probe=probe)

    def stats(self) -> Dict[str, Dict[str, Any]]:
        now = time.monotonic()
        return {mode: state.stats(now) for mode, state in self._states.items()}

    def acquire(self, mode: str) -> bool:
        return self._states[mode].acquire(time.monotonic())

    def release(self, mode: str, success: bool) -> None:
        self._states[mode].release(success, time.monotonic())


router = ForecastRouter()


def auto_route_enabled() -> bool:
    return router.enabled()


def request_role(request: Any) -> str:
    user = getattr(getattr(request, "state", None), "platform_user", None)
    if user is None:
        return "viewer"
    role = getattr(user, "role", None)
    if role is None and isinstance(user, dict):
        role = user.get("role")
    return str(role or "viewer")


def resolve_route_regime(stock_code: str) -> Optional[str]:
    """Offline regime classification from the shared local daily-bar store."""
    try:
        import pandas as pd

        from src.services.daily_bar_store import load_local_daily_rows
        from src.services.quant.market_regime import MarketRegimeService

        rows = load_local_daily_rows(stock_code, 120)
        if not rows or len(rows) < 60:
            return None
        frame = pd.DataFrame(rows).sort_values("date").reset_index(drop=True)
        return MarketRegimeService.classify(frame).get("regime")
    except Exception:  # noqa: BLE001 - routing must never break the forecast path
        return None
