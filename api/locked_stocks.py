import asyncio
import csv
import io
import logging
from datetime import date, datetime
from typing import Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from src.repositories.locked_stock_repo import LockedStockRepository
from src.repositories.stock_repo import StockRepository
from src.services.locked_stock_service import LockedStockService
from src.services.t0_signal_engine import T0SignalEngine

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/locked-stocks", tags=["Locked Stocks"])

class LockStockRequest(BaseModel):
    code: str
    name: str
    lock_price: float
    buy_price: float
    volume: float
    priority: Optional[str] = "N1"
    value_level: Optional[str] = None
    is_today: Optional[bool] = False
    industry: Optional[str] = None

class UpdatePriorityRequest(BaseModel):
    priority: str

class UpdateStockRequest(BaseModel):
    buy_price: float
    lock_price: float
    volume: float
    target_price: Optional[float] = None
    stop_loss_price: Optional[float] = None

class UnlockStockRequest(BaseModel):
    """平仓解锁请求。settle_price 为剩余持仓的结算价，缺省使用锁定价。"""
    settle_price: Optional[float] = None

class UpdateThresholdsRequest(BaseModel):
    custom_stop_pct: Optional[float] = None
    custom_take_profit_pct: Optional[float] = None

class AddTransactionRequest(BaseModel):
    transaction_type: str
    trade_date: Optional[datetime] = None
    price: float
    volume: float
    fee: Optional[float] = 0.0
    notes: Optional[str] = ""

def get_locked_stock_repo() -> LockedStockRepository:
    return LockedStockRepository()

def get_stock_repo() -> StockRepository:
    return StockRepository()

def get_locked_stock_service(
    ls_repo: LockedStockRepository = Depends(get_locked_stock_repo),
    stock_repo: StockRepository = Depends(get_stock_repo),
) -> LockedStockService:
    return LockedStockService(locked_stock_repo=ls_repo, stock_repo=stock_repo)


def _fetch_stock_industry(code: str) -> Optional[str]:
    """仅查询板块归属以补全行业字段。

    旧实现走 `_handle_get_stock_info`（完整基本面上下文：估值/成长/财报/资金流
    多次网络请求），但锁定操作只用到 belong_boards 一个字段，导致接口明显变慢。
    这里直接调用 manager.get_belong_boards，把多次网络请求收敛为一次。
    """
    from src.agent.tools.data_tools import _get_fetcher_manager

    boards = _get_fetcher_manager().get_belong_boards(code)
    if not boards or not isinstance(boards, list):
        return None
    first = boards[0]
    if isinstance(first, dict):
        name = first.get("name") or first.get("board_name") or first.get("板块名称")
        return str(name).strip() if name else None
    return str(first).strip() or None


INDUSTRY_FETCH_TIMEOUT_SECONDS = 8.0


@router.post("/lock")
async def lock_stock(
    req: LockStockRequest,
    background_tasks: BackgroundTasks,
    ls_repo: LockedStockRepository = Depends(get_locked_stock_repo),
):
    try:
        # 尝试自动补充行业信息：线程池执行避免阻塞事件循环，超时则放弃（行业为可选增强字段）
        industry = req.industry
        if not industry:
            try:
                industry = await asyncio.wait_for(
                    asyncio.to_thread(_fetch_stock_industry, req.code),
                    timeout=INDUSTRY_FETCH_TIMEOUT_SECONDS,
                )
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
                logger.warning(f"Failed to auto-fetch industry for {req.code}: {e}")

        row = ls_repo.lock_stock(
            code=req.code,
            name=req.name,
            lock_price=req.lock_price,
            buy_price=req.buy_price,
            volume=req.volume,
            priority=req.priority,
            value_level=req.value_level,
            is_today=req.is_today,
            industry=industry,
        )

        async def _run_initial_t0():
            try:
                engine = T0SignalEngine()
                # Just trigger the engine to run on all active stocks, which will now include this one
                await engine.generate_signals_for_locked_stocks()
                logger.info(f"Triggered initial T0 signals after locking {req.code}")
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
                logger.error(f"Failed to generate initial T0 signal for {req.code}: {e}")

        background_tasks.add_task(_run_initial_t0)

        return {"success": True, "data": row.to_dict()}
    except Exception as e:  # noqa: BLE001 - API 边界转 HTTP 4xx/5xx（审计 H3 第八批）
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/{stock_id}/unlock")
async def unlock_stock(
    stock_id: int,
    req: UnlockStockRequest,
    ls_repo: LockedStockRepository = Depends(get_locked_stock_repo),
):
    try:
        row = ls_repo.unlock_stock(stock_id, settle_price=req.settle_price)
        if not row:
            raise HTTPException(status_code=404, detail="Locked stock not found")
        return {"success": True, "data": row.to_dict()}
    except Exception as e:  # noqa: BLE001 - API 边界转 HTTP 4xx/5xx（审计 H3 第八批）
        raise HTTPException(status_code=500, detail=str(e))

@router.put("/{stock_id}/priority")
async def update_priority(
    stock_id: int,
    req: UpdatePriorityRequest,
    ls_repo: LockedStockRepository = Depends(get_locked_stock_repo),
):
    try:
        row = ls_repo.update_priority(stock_id, req.priority)
        if not row:
            raise HTTPException(status_code=404, detail="Stock not found")
        return {"success": True, "data": row.to_dict()}
    except Exception as e:  # noqa: BLE001 - API 边界转 HTTP 4xx/5xx（审计 H3 第八批）
        raise HTTPException(status_code=500, detail=str(e))

@router.put("/{stock_id}")
async def update_stock(
    stock_id: int,
    req: UpdateStockRequest,
    ls_repo: LockedStockRepository = Depends(get_locked_stock_repo),
):
    try:
        row = ls_repo.update_stock(
            stock_id,
            req.buy_price,
            req.volume,
            req.lock_price,
            target_price=req.target_price,
            stop_loss_price=req.stop_loss_price,
        )
        if not row:
            raise HTTPException(status_code=404, detail="Stock not found")
        return {"success": True, "data": row.to_dict()}
    except Exception as e:  # noqa: BLE001 - API 边界转 HTTP 4xx/5xx（审计 H3 第八批）
        raise HTTPException(status_code=500, detail=str(e))

@router.delete("/{stock_id}")
async def delete_stock(
    stock_id: int,
    ls_repo: LockedStockRepository = Depends(get_locked_stock_repo),
):
    try:
        success = ls_repo.delete_stock(stock_id)
        if not success:
            raise HTTPException(status_code=404, detail="Stock not found")
        return {"success": True}
    except Exception as e:  # noqa: BLE001 - API 边界转 HTTP 4xx/5xx（审计 H3 第八批）
        raise HTTPException(status_code=500, detail=str(e))

@router.get("")
async def get_locked_stocks(
    status: Optional[str] = None,
    value_level: Optional[str] = None,
    is_today: Optional[bool] = None,
    ls_repo: LockedStockRepository = Depends(get_locked_stock_repo),
):
    try:
        rows = ls_repo.list_locked_stocks(status=status, value_level=value_level, is_today=is_today)
        return {"success": True, "data": [r.to_dict() for r in rows]}
    except Exception as e:  # noqa: BLE001 - API 边界转 HTTP 4xx/5xx（审计 H3 第八批）
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/{stock_id}/reconciliations")
async def get_reconciliations(
    stock_id: int,
    ls_repo: LockedStockRepository = Depends(get_locked_stock_repo),
):
    try:
        rows = ls_repo.get_reconciliations(stock_id)
        return {"success": True, "data": [r.to_dict() for r in rows]}
    except Exception as e:  # noqa: BLE001 - API 边界转 HTTP 4xx/5xx（审计 H3 第八批）
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/{stock_id}/transactions")
async def add_transaction(
    stock_id: int,
    req: AddTransactionRequest,
    svc: LockedStockService = Depends(get_locked_stock_service),
):
    try:
        trade_date = req.trade_date or datetime.now()
        tx = svc.add_transaction(
            locked_stock_id=stock_id,
            transaction_type=req.transaction_type,
            trade_date=trade_date,
            price=req.price,
            volume=req.volume,
            fee=req.fee,
            notes=req.notes
        )
        return {"success": True, "data": tx.to_dict()}
    except Exception as e:  # noqa: BLE001 - API 边界转 HTTP 4xx/5xx（审计 H3 第八批）
        raise HTTPException(status_code=400, detail=str(e))

@router.get("/{stock_id}/transactions")
async def get_transactions(
    stock_id: int,
    svc: LockedStockService = Depends(get_locked_stock_service),
):
    try:
        rows = svc.get_transactions(stock_id)
        return {"success": True, "data": [r.to_dict() for r in rows]}
    except Exception as e:  # noqa: BLE001 - API 边界转 HTTP 4xx/5xx（审计 H3 第八批）
        raise HTTPException(status_code=500, detail=str(e))

@router.post("/reconcile-all")
async def run_reconciliation(
    svc: LockedStockService = Depends(get_locked_stock_service),
):
    try:
        count = await svc.run_daily_reconciliation()
        return {"success": True, "reconciled_count": count}
    except Exception as e:  # noqa: BLE001 - API 边界转 HTTP 4xx/5xx（审计 H3 第八批）
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/{stock_id}/logs")
async def get_logs(
    stock_id: int,
    ls_repo: LockedStockRepository = Depends(get_locked_stock_repo),
):
    try:
        rows = ls_repo.get_logs(stock_id)
        return {"success": True, "data": [r.to_dict() for r in rows]}
    except Exception as e:  # noqa: BLE001 - API 边界转 HTTP 4xx/5xx（审计 H3 第八批）
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/export")
async def export_reconciliations(
    ls_repo: LockedStockRepository = Depends(get_locked_stock_repo),
):
    try:
        stocks = ls_repo.list_locked_stocks()

        output = io.StringIO()
        writer = csv.writer(output)

        writer.writerow([
            "Stock Code", "Stock Name", "Lock Date", "Buy Price",
            "Lock Price", "Volume", "Status", "Total PnL", "Cumulative Pct Chg"
        ])

        for st in stocks:
            recons = ls_repo.get_reconciliations(st.id)
            latest_pnl = 0.0
            latest_pct = 0.0
            if st.status == 'unlocked':
                # 已平仓：使用结算总盈亏（含费用，不重复扣除）
                latest_pnl = st.total_realized_pnl - st.buy_fee
            elif recons:
                latest_pnl = recons[-1].pnl_value
                latest_pct = recons[-1].cumulative_pct_chg

            writer.writerow([
                st.code, st.name, st.locked_at.strftime("%Y-%m-%d %H:%M:%S") if st.locked_at else "",
                st.buy_price, st.lock_price, st.volume, st.status,
                f"{latest_pnl:.2f}", f"{latest_pct:.2f}%"
            ])

        output.seek(0)
        return StreamingResponse(
            iter([output.getvalue()]),
            media_type="text/csv",
            headers={"Content-Disposition": f"attachment; filename=locked_stocks_{date.today().isoformat()}.csv"}
        )
    except Exception as e:  # noqa: BLE001 - API 边界转 HTTP 4xx/5xx（审计 H3 第八批）
        raise HTTPException(status_code=500, detail=str(e))

@router.patch("/{code}/thresholds")
async def update_stock_thresholds(
    code: str,
    req: UpdateThresholdsRequest,
    ls_repo: LockedStockRepository = Depends(get_locked_stock_repo),
):
    try:
        updated = ls_repo.update_thresholds(
            code=code,
            custom_stop_pct=req.custom_stop_pct,
            custom_take_profit_pct=req.custom_take_profit_pct,
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Active locked stock not found")
        return {"success": True, "data": updated.to_dict()}
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第八批）
        logger.error(f"Failed to update thresholds for {code}: {e}")
        raise HTTPException(status_code=500, detail=str(e))
