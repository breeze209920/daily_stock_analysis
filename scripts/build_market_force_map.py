#!/usr/bin/env python3
"""Rebuild the cached market-force snapshot from local + AkShare sources."""

import os
import sys

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

from src.services.market_force_map_service import build_snapshot, latest_trade_date


def main() -> None:
    trade_date = latest_trade_date()
    snapshot = build_snapshot(trade_date, write=True)
    print(
        f"market force map rebuilt: trade_date={snapshot.get('trade_date')} "
        f"industries={len(snapshot.get('industries') or [])} "
        f"edges={len(snapshot.get('edges') or [])}"
    )


if __name__ == "__main__":
    main()
