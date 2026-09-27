#!/usr/bin/env python3
"""Import QuantDinger stock symbols into the stock platform instrument catalog."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Iterable

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.stock_platform.database import StockPlatformDatabase  # noqa: E402
from src.stock_platform.instruments import InstrumentService  # noqa: E402

MARKET_MAP = {
    "CNStock": "cn",
    "HKStock": "hk",
    "USStock": "us",
}


def parse_sql_tuple(line: str) -> tuple[Any, ...]:
    """Parse one generated SQL VALUES tuple without evaluating arbitrary SQL."""
    value = line.strip()
    if value.endswith(","):
        value = value[:-1].rstrip()
    if not value.startswith("(") or not value.endswith(")"):
        raise ValueError(f"Not a SQL tuple: {line[:80]}")
    body = value[1:-1]
    fields: list[str] = []
    current: list[str] = []
    in_quote = False
    index = 0
    while index < len(body):
        char = body[index]
        if char == "'":
            if in_quote and index + 1 < len(body) and body[index + 1] == "'":
                current.append("'")
                index += 2
                continue
            in_quote = not in_quote
            current.append(char)
        elif char == "," and not in_quote:
            fields.append("".join(current).strip())
            current = []
        else:
            current.append(char)
        index += 1
    if in_quote:
        raise ValueError(f"Unterminated SQL string: {line[:80]}")
    fields.append("".join(current).strip())

    parsed: list[Any] = []
    for field in fields:
        if field.startswith("'") and field.endswith("'"):
            parsed.append(field[1:-1])
            continue
        if field.upper() in {"NULL", "NONE"}:
            parsed.append(None)
            continue
        try:
            parsed.append(int(field))
        except ValueError as exc:
            raise ValueError(f"Unsupported SQL value: {field!r}") from exc
    return tuple(parsed)


def iter_stock_rows(
    source: Path,
    *,
    markets: Iterable[str],
    limit: int = 0,
) -> Iterable[dict[str, Any]]:
    selected = {str(market).strip() for market in markets if str(market).strip()}
    emitted = 0
    with source.open("r", encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line.startswith("(") or not line.endswith("),"):
                continue
            try:
                row = parse_sql_tuple(line)
            except ValueError:
                continue
            if len(row) < 8:
                continue
            source_market = str(row[0])
            if selected and source_market not in selected:
                continue
            market = MARKET_MAP.get(source_market)
            if market is None:
                continue
            yield {
                "market": market,
                "symbol": str(row[1]),
                "name": str(row[2] or ""),
                "exchange": str(row[3] or ""),
                "currency": str(row[4] or ""),
                "is_active": bool(row[5]),
                "is_hot": bool(row[6]),
                "sort_order": int(row[7] or 0),
                "legacy_id": f"{source_market}:{row[1]}",
            }
            emitted += 1
            if limit > 0 and emitted >= limit:
                return


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, help="QuantDinger market_symbols_master.sql")
    parser.add_argument(
        "--markets",
        default="CNStock,HKStock,USStock",
        help="Comma-separated source markets",
    )
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--chunk-size", type=int, default=1000)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    source = Path(args.source).expanduser().resolve()
    if not source.is_file():
        print(f"Source SQL file not found: {source}", file=sys.stderr)
        return 2

    markets = [item.strip() for item in args.markets.split(",") if item.strip()]
    rows = list(iter_stock_rows(source, markets=markets, limit=max(0, int(args.limit))))
    if args.dry_run:
        counts: dict[str, int] = {}
        for row in rows:
            counts[row["market"]] = counts.get(row["market"], 0) + 1
        print(json.dumps({"dry_run": True, "total": len(rows), "markets": counts}, ensure_ascii=False))
        return 0

    database = StockPlatformDatabase.get_instance()
    result = InstrumentService(database).upsert_many(
        rows=rows,
        chunk_size=max(1, int(args.chunk_size)),
        legacy_source="quantdinger-5.2.2",
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
