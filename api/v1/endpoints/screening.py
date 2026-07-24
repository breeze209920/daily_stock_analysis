from fastapi import APIRouter, HTTPException, Depends
from fastapi.responses import StreamingResponse
from typing import Optional, List, Dict, Any
from pydantic import BaseModel, Field
from datetime import datetime
import asyncio
import json
from bson import ObjectId

from api.v1.schemas.screening import (
    ScreeningPromptCreate,
    ScreeningPromptUpdate,
    ScreeningPromptResponse,
    ScreeningExecutionRequest
)
from src.agent_core.managers.mongo_manager import get_mongo_manager

router = APIRouter()

PRESET_PROMPTS = [
    {
        "name": "进阶量化初筛",
        "category": "quantitative",
        "content": "叠加估值、价值、质量、成长四维因子筛选A股，剔除暴雷股，完整输出筛选出的潜力个股清单+筛选打分依据",
        "is_active": True,
        "is_system": True,
        "sort_order": 1
    },
    {
        "name": "杜邦深度基本面核验",
        "category": "financial",
        "content": "对筛选出全部个股拆解杜邦财务复盘3年盈利、现金流、负债数据，逐条输出每只股票财务健康评级与优劣拐点",
        "is_active": True,
        "is_system": True,
        "sort_order": 2
    },
    {
        "name": "全周期资金筹码研判",
        "category": "funds",
        "content": "结合大盘板块行情，分析个股30日主力、北向资金流向，解析量比、换手、筹码结构，输出每只标的资金面健康评分",
        "is_active": True,
        "is_system": True,
        "sort_order": 3
    },
    {
        "name": "行业壁垒政策成长预判",
        "category": "sentiment",
        "content": "逐一分析个股行业护城河、市场份额、配套扶持政策，输出各股1-2年成长空间量化预估与利好催化点",
        "is_active": True,
        "is_system": True,
        "sort_order": 4
    },
    {
        "name": "多维风险排雷+最终选股推荐",
        "category": "technical",
        "content": "排查财务、减持、政策、流动性等全部风险并分级标注，综合前五轮所有数据打分排序，输出最终优选股票名单、买入逻辑与简要操作参考",
        "is_active": True,
        "is_system": True,
        "sort_order": 5
    }
]

async def ensure_presets():
    """系统启动时确保预设提示词存在"""
    mongo = get_mongo_manager()
    if not mongo.is_initialized:
        return
    db = mongo.db
    if db is None:
        return
        
    collection = db.screening_prompts
    now = datetime.utcnow()
    for p in PRESET_PROMPTS:
        # 检查是否已经存在同名系统提示词
        existing = await collection.find_one({"name": p["name"], "is_system": True})
        if not existing:
            new_p = dict(p)
            new_p["created_at"] = now
            new_p["updated_at"] = now
            await collection.insert_one(new_p)
        else:
            # Optionally update the content if we want to force the system prompts to be up-to-date
            # But the user might have modified them. Let's just update the content if they haven't disabled it
            pass

@router.get("/prompts", response_model=List[ScreeningPromptResponse])
async def list_prompts():
    """获取所有提示词列表"""
    await ensure_presets()
    mongo = get_mongo_manager()
    db = mongo.db
    if db is None:
        raise HTTPException(status_code=500, detail="Database not connected")
        
    prompts = []
    cursor = db.screening_prompts.find().sort("sort_order", 1)
    async for doc in cursor:
        doc["_id"] = str(doc["_id"])
        prompts.append(doc)
    return prompts

@router.post("/prompts", response_model=ScreeningPromptResponse)
async def create_prompt(prompt: ScreeningPromptCreate):
    """创建自定义提示词"""
    mongo = get_mongo_manager()
    db = mongo.db
    if db is None:
        raise HTTPException(status_code=500, detail="Database not connected")
        
    doc = prompt.model_dump()
    doc["is_system"] = False
    doc["created_at"] = datetime.utcnow()
    doc["updated_at"] = datetime.utcnow()
    
    # 查找最大的 sort_order，使得新建的提示词默认在最后面
    last_prompt = await db.screening_prompts.find_one(sort=[("sort_order", -1)])
    next_order = (last_prompt.get("sort_order", 0) + 1) if last_prompt else 1
    doc["sort_order"] = next_order
    
    result = await db.screening_prompts.insert_one(doc)
    doc["_id"] = str(result.inserted_id)
    return doc

@router.put("/prompts/{prompt_id}", response_model=ScreeningPromptResponse)
async def update_prompt(prompt_id: str, prompt: ScreeningPromptUpdate):
    """更新提示词"""
    mongo = get_mongo_manager()
    db = mongo.db
    if db is None:
        raise HTTPException(status_code=500, detail="Database not connected")
        
    if not ObjectId.is_valid(prompt_id):
        raise HTTPException(status_code=400, detail="Invalid prompt ID")
        
    existing = await db.screening_prompts.find_one({"_id": ObjectId(prompt_id)})
    if not existing:
        raise HTTPException(status_code=404, detail="Prompt not found")
        
    if existing.get("is_system") and (prompt.content is not None or prompt.name is not None):
        # 系统提示词可以禁用和排序，但不建议修改内容（或者允许修改，根据需求定）
        # 这里为了灵活，允许用户修改预设的内容，但依然保留 system 标记
        pass
        
    update_data = {k: v for k, v in prompt.model_dump(exclude_unset=True).items() if v is not None}
    update_data["updated_at"] = datetime.utcnow()
    
    await db.screening_prompts.update_one(
        {"_id": ObjectId(prompt_id)},
        {"$set": update_data}
    )
    
    updated = await db.screening_prompts.find_one({"_id": ObjectId(prompt_id)})
    updated["_id"] = str(updated["_id"])
    return updated

@router.delete("/prompts/{prompt_id}")
async def delete_prompt(prompt_id: str):
    """删除自定义提示词"""
    mongo = get_mongo_manager()
    db = mongo.db
    if db is None:
        raise HTTPException(status_code=500, detail="Database not connected")
        
    if not ObjectId.is_valid(prompt_id):
        raise HTTPException(status_code=400, detail="Invalid prompt ID")
        
    existing = await db.screening_prompts.find_one({"_id": ObjectId(prompt_id)})
    if not existing:
        raise HTTPException(status_code=404, detail="Prompt not found")
        
    if existing.get("is_system"):
        raise HTTPException(status_code=403, detail="Cannot delete system preset prompts. You can disable them instead.")
        
    await db.screening_prompts.delete_one({"_id": ObjectId(prompt_id)})
    return {"status": "success", "message": "Deleted successfully"}

@router.post("/execute")
async def execute_screening(request: ScreeningExecutionRequest):
    """提交筛选流水线任务"""
    from src.services.screening_service import ScreeningService
    service = ScreeningService()
    try:
        # 使用 async 版本：先写 pending 记录再提交后台线程，消除轮询 404 竞态
        task_id = await service.submit_screening_task_async(
            prompt_ids=request.prompt_ids,
            model_type=request.model_type,
            weather=request.weather
        )
        return {"status": "accepted", "task_id": task_id, "message": "筛选任务已提交，请通过 task_id 查询进度"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/tasks/{task_id}")
async def get_screening_task_status(task_id: str):
    """查询筛选任务的执行详情"""
    mongo = get_mongo_manager()
    db = mongo.db
    if db is None:
        raise HTTPException(status_code=500, detail="Database not connected")
        
    task = await db.screening_tasks.find_one({"_id": task_id})
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
        
    return task

@router.get("/tasks/{task_id}/stream")
async def stream_screening_task_status(task_id: str):
    """通过 SSE 实时流式推送任务状态"""
    mongo = get_mongo_manager()
    db = mongo.db
    if db is None:
        raise HTTPException(status_code=500, detail="Database not connected")

    async def event_generator():
        # 发送 padding 以冲刷 Nginx 缓冲区
        yield f": {' ' * 2048}\n\n"
        
        last_status = None
        while True:
            # 获取任务最新状态
            task = await db.screening_tasks.find_one({"_id": task_id})
            if not task:
                yield f"event: error\ndata: {json.dumps({'error': 'Task not found'})}\n\n"
                break
            
            # 将 MongoDB document 序列化（ObjectId/datetime 需处理）
            task["_id"] = str(task["_id"])
            if "created_at" in task and isinstance(task["created_at"], datetime):
                task["created_at"] = task["created_at"].isoformat()
            if "updated_at" in task and isinstance(task["updated_at"], datetime):
                task["updated_at"] = task["updated_at"].isoformat()
            if "completed_at" in task and isinstance(task["completed_at"], datetime):
                task["completed_at"] = task["completed_at"].isoformat()
                
            current_status = task.get("status")
            
            # 简化版：每次都推送全量状态（因为有打字机中间输出，状态变化频繁）
            def json_serial(obj):
                if isinstance(obj, ObjectId):
                    return str(obj)
                if isinstance(obj, datetime):
                    return obj.isoformat()
                raise TypeError(f"Type {type(obj)} not serializable")
                
            yield f"data: {json.dumps(task, default=json_serial, ensure_ascii=False)}\n\n"
            
            if current_status in ["completed", "failed", "stopped"]:
                break
                
            await asyncio.sleep(1)

    return StreamingResponse(
        event_generator(), 
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no"
        }
    )

class TaskControlRequest(BaseModel):
    action: str = Field(..., description="Action to perform: pause, resume, skip, stop")

@router.post("/tasks/{task_id}/control")
async def control_screening_task(task_id: str, req: TaskControlRequest):
    mongo = get_mongo_manager()
    db = mongo.db
    if db is None:
        raise HTTPException(status_code=500, detail="Database not connected")
    
    task = await db.screening_tasks.find_one({"_id": task_id})
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    
    if req.action not in ["pause", "resume", "skip", "stop"]:
        raise HTTPException(status_code=400, detail="Invalid action")
        
    update_data = {}
    if req.action == "pause":
        update_data = {"status": "paused"}
    elif req.action == "resume":
        update_data = {"status": "processing"}
    elif req.action == "skip":
        update_data = {"control_flag": "skip"}
    elif req.action == "stop":
        update_data = {"control_flag": "stop"}
        
    await db.screening_tasks.update_one({"_id": task_id}, {"$set": update_data})
    return {"status": "success", "action": req.action}

class ReorderRequest(BaseModel):
    prompt_ids: List[str]

@router.post("/prompts/reorder")
async def reorder_prompts(req: ReorderRequest):
    mongo = get_mongo_manager()
    db = mongo.db
    if db is None:
        raise HTTPException(status_code=500, detail="Database not connected")
    
    for idx, pid in enumerate(req.prompt_ids):
        if ObjectId.is_valid(pid):
            await db.screening_prompts.update_one(
                {"_id": ObjectId(pid)},
                {"$set": {"sort_order": idx + 1, "updated_at": datetime.utcnow()}}
            )
    return {"status": "success"}
