#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""命令行入口：输出单只股票 3/5/7 日确定性预测走查指标。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.services.kronos.horizon_validation import backtest_horizon_history
from src.services.kronos.service import _prepare_history_df


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("stock_code", help="股票代码，如 600519")
    parser.add_argument("--lookback", type=int, default=240)
    parser.add_argument("--stride", type=int, default=3)
    parser.add_argument("--max-windows", type=int, default=60)
    args = parser.parse_args()

    df, source = _prepare_history_df(args.stock_code, lookback=args.lookback)
    if df is None or df.empty:
        print(json.dumps({"success": False, "error": "history unavailable"}, ensure_ascii=False))
        return 1
    result = backtest_horizon_history(
        df,
        stock_code=args.stock_code,
        stride=args.stride,
        max_windows=args.max_windows,
    )
    result["data_source"] = source
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    return 0 if result.get("success") else 1


if __name__ == "__main__":
    raise SystemExit(main())
