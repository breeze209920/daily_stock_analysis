# -*- coding: utf-8 -*-
"""
Sparrow tools — 麻雀战法确定性筛选工具。

Tools:
- run_sparrow_screen: 对候选池批量执行尾盘低吸判定，返回大盘环境 + 带操盘卡的候选列表
"""

import logging

from src.agent.tools.registry import ToolDefinition, ToolParameter

logger = logging.getLogger(__name__)


def _get_fetcher_manager():
    """Lazy import to avoid circular deps."""
    from data_provider import DataFetcherManager
    return DataFetcherManager()


def _split_codes(codes: str) -> list:
    if not codes:
        return []
    seen: list = []
    for part in str(codes).replace("，", ",").replace("、", ",").split(","):
        code = part.strip()
        if code and code not in seen:
            seen.append(code)
    return seen


def _handle_run_sparrow_screen(codes: str = "", top_n: int = 10, history_days: int = 60) -> dict:
    """Run the deterministic Sparrow Playbook screen over a candidate pool.

    Fetches market indices to classify the regime (strong/weak/bad), evaluates
    each candidate with realtime quote + K-line history, and returns ranked
    candidates with a trade card (buy range / take-profit / stop-loss).
    """
    from src.services.sparrow_service import (
        fetch_market_regime,
        fetch_stock_evaluation,
        rank_candidates,
    )

    pool = _split_codes(codes)
    if not pool:
        return {
            "error": "codes is required. Pass a comma-separated stock code list, e.g. codes='600519,000858'.",
        }

    fetcher = _get_fetcher_manager()
    regime_info = fetch_market_regime(fetcher)
    regime = regime_info.get("regime", "weak")

    evaluations = []
    for code in pool:
        evaluations.append(
            fetch_stock_evaluation(
                fetcher,
                code,
                regime=regime,
                history_days=int(history_days) or 60,
            )
        )

    ranked = rank_candidates(evaluations, top_n=int(top_n) or 10)
    hold_count = sum(1 for e in evaluations if e.get("signal") == "hold")
    return {
        "strategy": "sparrow_playbook",
        "strategy_name": "麻雀战法",
        "market_regime": regime_info,
        "candidate_count": len(ranked),
        "hold_count": hold_count,
        "candidates": ranked,
    }


run_sparrow_screen_tool = ToolDefinition(
    name="run_sparrow_screen",
    description=(
        "Run the deterministic Sparrow Playbook (麻雀战法) screen: classify market regime "
        "from major indices, evaluate a candidate pool with realtime quote + K-line history, "
        "and return ranked tail-end dip-buy candidates with trade cards "
        "(buy price range, next-day take-profit, break-cost stop-loss). "
        "Use this to find 尾盘低吸 candidates instead of reasoning purely from prompts."
    ),
    parameters=[
        ToolParameter(
            name="codes",
            type="string",
            description="Comma-separated stock codes of the candidate pool, e.g. '600519,000858'.",
            required=True,
        ),
        ToolParameter(
            name="top_n",
            type="integer",
            description="Max number of candidates to return (default: 10).",
            required=False,
            default=10,
        ),
        ToolParameter(
            name="history_days",
            type="integer",
            description="Trading days of K-line history to evaluate (default: 60).",
            required=False,
            default=60,
        ),
    ],
    handler=_handle_run_sparrow_screen,
    category="strategy",
)


ALL_SPARROW_TOOLS = [
    run_sparrow_screen_tool,
]
