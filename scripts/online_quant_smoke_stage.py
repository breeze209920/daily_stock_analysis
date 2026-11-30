#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Collect one traceable online smoke-test stage for the quant workflow.

This script is intentionally read-only with respect to strategy logic. It
captures the same live inputs and stage outputs repeatedly so morning, lunch,
and close runs can be compared without hand-built command lines.
"""

from __future__ import annotations

import argparse
import copy
import json
import os
import subprocess
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from src.config import setup_env  # noqa: E402

PHASE_BY_STAGE = {
    "morning": "intraday",
    "lunch": "intraday",
    "close": "postmarket",
}


def _json_default(value: Any) -> Any:
    if hasattr(value, "isoformat"):
        return value.isoformat()
    if hasattr(value, "to_dict"):
        return value.to_dict()
    return str(value)


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, default=_json_default),
        encoding="utf-8",
    )


def _git_state() -> Dict[str, Any]:
    def run(*args: str) -> str:
        try:
            result = subprocess.run(
                ["git", *args],
                cwd=ROOT,
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
            )
            return result.stdout.strip()
        except Exception:  # noqa: BLE001 - CLI/CI 脚本有意 print 或探测降级（审计 H3 第九批）
            return ""

    return {
        "head": run("rev-parse", "HEAD"),
        "branch": run("branch", "--show-current"),
        "dirty": bool(run("status", "--short")),
        "status_short": run("status", "--short").splitlines(),
    }


def _split_codes(raw: str) -> List[str]:
    return [item.strip() for item in str(raw or "").replace("，", ",").split(",") if item.strip()]


def _load_baseline_codes(out_dir: Path, explicit: Optional[str]) -> List[str]:
    codes = _split_codes(explicit or "")
    if codes:
        return codes
    path = out_dir / "stage1" / "selected_stocks_baseline.json"
    if path.exists():
        rows = json.loads(path.read_text(encoding="utf-8"))
        return [str(row.get("code")) for row in rows if isinstance(row, dict) and row.get("code")]
    raise ValueError("No codes supplied and no stage1/selected_stocks_baseline.json found")


def _capture_quotes(codes: Iterable[str]) -> Dict[str, Any]:
    from data_provider.base import DataFetcherManager

    manager = DataFetcherManager()
    result: Dict[str, Any] = {}
    for code in codes:
        started = time.perf_counter()
        try:
            quote = manager.get_realtime_quote(
                code,
                force_refresh=True,
                return_on_first=True,
                log_final_failure=False,
            )
            payload = quote.to_dict() if hasattr(quote, "to_dict") else quote
            result[code] = {
                "ok": payload is not None,
                "elapsed_seconds": round(time.perf_counter() - started, 3),
                "quote": payload,
            }
        except Exception as exc:  # noqa: BLE001 - preserve a per-symbol failure
            result[code] = {
                "ok": False,
                "elapsed_seconds": round(time.perf_counter() - started, 3),
                "error": f"{type(exc).__name__}: {exc}",
            }
    return result


def _refresh_quant_snapshot() -> Dict[str, Any]:
    started = time.perf_counter()
    try:
        from src.services.market_quant_service import refresh_market_quant_snapshot

        snapshot = refresh_market_quant_snapshot(force=True, async_refresh=False)
        rankings = snapshot.get("rankings") or {}
        return {
            "ok": bool(snapshot.get("success")),
            "elapsed_seconds": round(time.perf_counter() - started, 3),
            "generated_at": snapshot.get("generated_at"),
            "trade_date": snapshot.get("trade_date"),
            "target_trade_date": snapshot.get("target_trade_date"),
            "data_source": snapshot.get("data_source"),
            "data_stale_days": snapshot.get("data_stale_days"),
            "universe_size": snapshot.get("universe_size"),
            "degraded_reason": snapshot.get("degraded_reason"),
            "strict_count": len(rankings.get("strict_opportunity") or []),
            "strict_opportunity": (rankings.get("strict_opportunity") or [])[:10],
        }
    except Exception as exc:  # noqa: BLE001 - keep the stage moving with evidence
        return {
            "ok": False,
            "elapsed_seconds": round(time.perf_counter() - started, 3),
            "error": f"{type(exc).__name__}: {exc}",
        }


def _capture_analysis(
    codes: Iterable[str],
    *,
    stage: str,
    phase: str,
    output_dir: Path,
) -> Dict[str, Any]:
    from src.config import get_config
    from src.services.analysis_service import AnalysisService

    result: Dict[str, Any] = {}
    for code in codes:
        started = time.perf_counter()
        service = AnalysisService()
        config = copy.copy(get_config())
        config.daily_market_context_enabled = False
        config.market_review_enabled = False
        try:
            payload = service.analyze_stock(
                code,
                report_type="detailed",
                force_refresh=True,
                send_notification=False,
                analysis_phase=phase,
                query_source=f"online_quant_smoke_{stage}",
                config=config,
            )
            result[code] = {
                "ok": bool(payload),
                "elapsed_seconds": round(time.perf_counter() - started, 3),
                "error": service.last_error,
                "result": payload,
            }
        except Exception as exc:  # noqa: BLE001 - preserve the exact failure boundary
            result[code] = {
                "ok": False,
                "elapsed_seconds": round(time.perf_counter() - started, 3),
                "error": f"{type(exc).__name__}: {exc}",
                "traceback": traceback.format_exc(),
                "result": None,
            }
        _write_json(output_dir / f"analysis_{code}.json", result[code])
    return result


def _capture_sim_account(account_id: int) -> Dict[str, Any]:
    from src.sim_trading.accounts import SimAccountService
    from src.sim_trading.orders import SimOrderService
    from src.sim_trading.strategies import SimStrategyService

    account_service = SimAccountService()
    order_service = SimOrderService()
    strategy_service = SimStrategyService()
    account = account_service.get_account(account_id=account_id, user_id=2)
    return {
        "account": account,
        "invariant": account_service.verify_invariant(account_id=account_id, user_id=2),
        "strategies": strategy_service.list_strategies(account_id=account_id, user_id=2),
        "positions": order_service.refresh_position_prices(account_id=account_id, user_id=2),
        "orders": order_service.list_orders(account_id=account_id, user_id=2, limit=50),
        "trades": order_service.list_trades(account_id=account_id, user_id=2, limit=50),
    }


def _extract_comparison_value(stage_payload: Dict[str, Any], code: str) -> Dict[str, Any]:
    stock = next(
        (item for item in stage_payload.get("watch_snapshot", {}).get("stocks", [])
         if str(item.get("code")) == code),
        {},
    )
    analysis = (stage_payload.get("analysis") or {}).get(code) or {}
    summary = (((analysis.get("result") or {}).get("report") or {}).get("summary") or {})
    return {
        "price": stock.get("price"),
        "score": stock.get("score"),
        "action": stock.get("action"),
        "bias": stock.get("bias"),
        "probability_up": stock.get("probability_up"),
        "pattern": stock.get("pattern"),
        "vol_ratio": stock.get("vol_ratio"),
        "analysis_ok": analysis.get("ok"),
        "analysis_action": summary.get("action"),
        "analysis_action_label": summary.get("action_label"),
        "analysis_summary": summary.get("analysis_summary"),
    }


def _write_comparison(out_dir: Path, stage: str, payload: Dict[str, Any]) -> None:
    if stage == "morning":
        return
    previous_stage = "morning" if stage == "lunch" else "lunch"
    previous_path = out_dir / f"stage{1 if previous_stage == 'morning' else 2}" / "stage.json"
    if not previous_path.exists():
        return
    previous = json.loads(previous_path.read_text(encoding="utf-8"))
    codes = payload.get("codes") or []
    comparison = {
        "baseline_stage": previous_stage,
        "current_stage": stage,
        "generated_at": payload.get("captured_at"),
        "stocks": {
            code: {
                "before": _extract_comparison_value(previous, code),
                "after": _extract_comparison_value(payload, code),
            }
            for code in codes
        },
    }
    _write_json(
        out_dir / f"stage{2 if stage == 'lunch' else 3}" / "comparison.json",
        comparison,
    )


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Capture one online quant smoke stage")
    parser.add_argument("--stage", required=True, choices=sorted(PHASE_BY_STAGE))
    parser.add_argument("--out-dir", default=str(ROOT / "data" / "online_smoke"))
    parser.add_argument("--codes", default="", help="Comma-separated codes; defaults to stage1 baseline")
    parser.add_argument("--analysis-mode", choices=("none", "all"), default="all")
    parser.add_argument("--account-id", type=int, default=0)
    args = parser.parse_args(argv)

    setup_env()
    out_dir = Path(args.out_dir).resolve()
    stage_number = {"morning": 1, "lunch": 2, "close": 3}[args.stage]
    stage_dir = out_dir / f"stage{stage_number}"
    codes = _load_baseline_codes(out_dir, args.codes)
    captured_at = datetime.now().astimezone().isoformat(timespec="seconds")

    payload: Dict[str, Any] = {
        "stage": args.stage,
        "stage_number": stage_number,
        "captured_at": captured_at,
        "codes": codes,
        "git": _git_state(),
        "environment": {
            "python": sys.version,
            "cwd": str(Path.cwd()),
            "timezone": os.environ.get("TZ", ""),
        },
    }

    try:
        from src.services.intraday_execution_service import IntradayExecutionService

        payload["watch_snapshot"] = IntradayExecutionService().watch_snapshot(codes=codes)
    except Exception as exc:  # noqa: BLE001
        payload["watch_snapshot"] = {
            "error": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc(),
        }

    payload["quotes"] = _capture_quotes(codes)
    payload["market_quant"] = _refresh_quant_snapshot()
    _write_json(stage_dir / "stage_partial.json", payload)
    payload["analysis"] = (
        _capture_analysis(
            codes,
            stage=args.stage,
            phase=PHASE_BY_STAGE[args.stage],
            output_dir=stage_dir,
        )
        if args.analysis_mode == "all"
        else {}
    )
    if args.account_id:
        try:
            payload["simulation"] = _capture_sim_account(args.account_id)
        except Exception as exc:  # noqa: BLE001
            payload["simulation"] = {
                "error": f"{type(exc).__name__}: {exc}",
                "traceback": traceback.format_exc(),
            }

    _write_json(stage_dir / "stage.json", payload)
    _write_comparison(out_dir, args.stage, payload)
    print(json.dumps({
        "stage": args.stage,
        "output": str(stage_dir / "stage.json"),
        "codes": codes,
        "analysis_ok": {
            code: bool((payload.get("analysis") or {}).get(code, {}).get("ok"))
            for code in codes
        },
    }, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
