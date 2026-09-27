"""Runtime health endpoints for the multi-process stock platform."""

from __future__ import annotations

import os
from datetime import timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import select

from api.deps import require_platform_user
from api.v1.schemas.platform import (
    PlatformRuntimeHealthResponse,
    WorkerHealthItem,
)
from src.stock_platform.database import StockPlatformDatabase
from src.stock_platform.models import WorkerHeartbeatRecord, utcnow_naive

router = APIRouter()


@router.get("/health", response_model=PlatformRuntimeHealthResponse)
async def platform_runtime_health(
    _actor=Depends(require_platform_user),
) -> PlatformRuntimeHealthResponse:
    db = StockPlatformDatabase.get_instance()
    cutoff = utcnow_naive() - timedelta(minutes=2)
    with db.session() as session:
        workers = list(
            session.scalars(
                select(WorkerHeartbeatRecord).order_by(
                    WorkerHeartbeatRecord.heartbeat_at.desc()
                )
            ).all()
        )
    active = any(worker.heartbeat_at and worker.heartbeat_at >= cutoff for worker in workers)
    return PlatformRuntimeHealthResponse(
        status="ok" if active else "degraded",
        process_role=(os.getenv("STOCK_PLATFORM_PROCESS_ROLE") or "api").strip().lower(),
        database_backend=db.engine.url.get_backend_name(),
        workers=[
            WorkerHealthItem(
                worker_id=worker.worker_id,
                role=worker.role,
                status=worker.status,
                heartbeat_at=worker.heartbeat_at.isoformat() if worker.heartbeat_at else None,
                started_at=worker.started_at.isoformat() if worker.started_at else None,
            )
            for worker in workers
        ],
    )
