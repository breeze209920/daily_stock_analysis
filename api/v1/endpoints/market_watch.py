# -*- coding: utf-8 -*-
"""Market watching API endpoints for T0 signals."""

import logging

from fastapi import APIRouter, BackgroundTasks, HTTPException

from src.services.t0_signal_engine import T0SignalEngine

logger = logging.getLogger(__name__)

router = APIRouter()

def _internal_error(message: str, exc: Exception) -> HTTPException:
    logger.error("%s: %s", message, exc, exc_info=True)
    return HTTPException(
        status_code=500,
        detail={"error": "internal_error", "message": f"{message}: {str(exc)}"},
    )

@router.post("/generate-t0-signals", summary="Generate T0 signals for locked stocks")
async def generate_t0_signals(background_tasks: BackgroundTasks):
    """
    Trigger T0 signal generation for all active locked stocks.
    Runs asynchronously in the background.
    """
    async def _run():
        engine = T0SignalEngine()
        try:
            count = await engine.generate_signals_for_locked_stocks()
            logger.info(f"Generated {count} T0 signals.")
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第三批）
            logger.error(f"Error generating T0 signals: {e}", exc_info=True)

    background_tasks.add_task(_run)
    return {"message": "T0 signal generation started in background"}
