from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from typing import Dict, Any, Optional

# 懒加载 Celery 相关模块，避免未安装 celery 时阻断服务启动
def _get_run_backtest_task():
    from src.core.backtest.tasks import run_backtest_task
    return run_backtest_task

def _get_async_result():
    from celery.result import AsyncResult
    return AsyncResult


router = APIRouter()

class BacktestSubmitRequest(BaseModel):
    strategy_name: str = Field(..., description="策略名称: macd, boll, kdj")
    code: str = Field(..., description="股票代码")
    start_date: str = Field(..., description="回测开始日期 YYYY-MM-DD")
    end_date: str = Field(..., description="回测结束日期 YYYY-MM-DD")
    params: Optional[Dict[str, Any]] = Field(None, description="策略超参数")

@router.post("/submit")
async def submit_backtest(req: BacktestSubmitRequest):
    """
    异步提交回测任务到 Celery 队列
    """
    run_backtest_task = _get_run_backtest_task()
    task = run_backtest_task.delay(
        req.strategy_name,
        req.code,
        req.start_date,
        req.end_date,
        req.params
    )
    return {"task_id": task.id, "status": "submitted"}

@router.get("/status/{task_id}")
async def get_backtest_status(task_id: str):
    """
    查询回测任务状态与结果
    """
    AsyncResult = _get_async_result()
    task_result = AsyncResult(task_id)

    if task_result.state == 'PENDING':
        return {"status": "pending"}
    elif task_result.state == 'STARTED':
        return {"status": "started"}
    elif task_result.state == 'SUCCESS':
        return {"status": "success", "result": task_result.result}
    elif task_result.state == 'FAILURE':
        return {"status": "failure", "error": str(task_result.info)}
    else:
        return {"status": task_result.state}
