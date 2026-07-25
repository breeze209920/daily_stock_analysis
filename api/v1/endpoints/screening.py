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
        "name": "进阶四维量化初筛",
        "category": "quantitative",
        "content": "核心定位：全A股批量海选，通过多因子量化模型过滤垃圾股、暴雷股，锁定基础优质标的池，为后续深度复盘缩减样本范围，保障选股效率。\n筛选维度与执行规则\n1. 估值因子：筛选市盈率、市净率、市销率处于行业合理分位，剔除高估泡沫股、持续低估僵尸股，匹配行业估值中枢标准；\n2. 价值因子：考核股息率、净资产收益率基础值、股东回报能力，筛选具备长期投资价值、基本面扎实的标的；\n3. 质量因子：筛查财报合规性、商誉规模、质押比例、审计意见，强制剔除ST/*ST、业绩预亏、财务造假、大额减持暴雷标的；\n4. 成长因子：参考营收、净利润、扣非净利润季度同比/环比增速，筛选业绩稳步修复、成长性稳定的个股；\n5. 基础剔除规则：剔除流动性极差、日均成交额过低、停牌风险较高的标的。\n输出结果：初筛潜力个股清单、单股四维因子打分明细、标的入选/剔除核心依据。",
        "is_active": True,
        "is_system": True,
        "sort_order": 1
    },
    {
        "name": "杜邦深度基本面核验",
        "category": "financial",
        "content": "核心定位：针对初筛标的池，通过杜邦分析体系拆解核心财务逻辑，穿透盈利、资产、现金流本质，区分优质成长股与短期题材股，完成第一轮精筛。\n复盘维度与执行规则\n1. 三年盈利拆解：连续复盘3年净利率、毛利率、净资产收益率（ROE）变化趋势，判断盈利稳定性、盈利能力拐点，规避业绩大起大落标的；\n2. 现金流核验：对比净利润与经营现金流净额匹配度，筛选盈利有真实现金流支撑的标的，排除账面盈利、现金流枯竭的虚增业绩股；\n3. 负债安全排查：分析资产负债率、有息负债占比、短期偿债压力，筛选负债结构合理、无债务暴雷风险的企业；\n4. 财务评级判定：结合数据波动、拐点变化，对每只标的划分「优秀、良好、一般、风险」四级财务评级，标注核心优势与潜在短板。\n输出结果：单股3年杜邦财务复盘报告、财务健康评级、业绩优劣拐点、财务不合格标的剔除清单。",
        "is_active": True,
        "is_system": True,
        "sort_order": 2
    },
    {
        "name": "全周期资金筹码研判",
        "category": "funds",
        "content": "核心定位：立足技术面与资金面，验证基本面优质标的的短期上涨动能，解决“基本面好但不涨”的核心问题，贴合短期波段选股需求。\n研判维度与执行规则\n1. 资金流向分析：统计30日主力资金、北向资金、散户资金净流入/流出趋势，锁定主力持续加仓、资金抱团标的，规避资金持续出逃个股；\n2. 盘口动能指标：结合实时量比、区间换手率、振幅变化，判断个股活跃度与资金参与度，筛选量能稳步放大、趋势走强标的；\n3. 筹码结构解析：分析筹码集中度、套牢盘比例、获利盘分布，优选低位筹码集中、无大量套牢盘、拉升阻力小的标的；\n4. 行情联动校验：结合大盘趋势、所属板块轮动节奏，筛选贴合当下市场热点、板块共振性强的个股，规避逆趋势弱势标的。\n输出结果：单股资金面健康评分、筹码结构分析报告、资金动能强弱判定、短期上涨动力评级。",
        "is_active": True,
        "is_system": True,
        "sort_order": 3
    },
    {
        "name": "行业壁垒政策成长预判",
        "category": "sentiment",
        "content": "核心定位：从个股基本面延伸至赛道层面，判断标的中长期成长天花板，挖掘政策、行业红利催化机会，实现“个股+赛道”双重优选。\n预判维度与执行规则\n1. 行业壁垒分析：核查企业技术壁垒、品牌优势、市场占有率、行业竞争格局，筛选具备核心护城河、抗风险能力强的龙头及潜力细分标的；\n2.政策红利解读：梳理所属行业扶持政策、监管规则、行业利好/利空消息，判断赛道政策景气度；\n3. 成长空间量化：结合行业增速、企业扩张节奏、业绩预期，量化预估未来1-2年业绩成长空间与估值提升空间；\n4. 催化点挖掘：梳理个股潜在利好催化（订单落地、技术突破、政策落地、业绩预增等），标注短期、中长期催化时间窗口。\n输出结果：单股行业竞争力分析、1-2年量化成长空间、核心利好催化点、赛道景气度评级。",
        "is_active": True,
        "is_system": True,
        "sort_order": 4
    },
    {
        "name": "多维风险排雷+综合打分排序",
        "category": "technical",
        "content": "核心定位：全维度风险兜底，整合前四轮所有基本面、资金面、赛道面数据，建立统一打分模型，完成优质标的排序，剔除高风险个股。\n风控与打分规则\n1. 全维度风险排查：覆盖财务风险、股东减持/解禁风险、政策监管风险、流动性风险、舆情风险、商誉风险等，对风险进行「低、中、高」三级标注；\n2. 综合量化打分：加权整合量化因子得分、财务健康得分、资金动能得分、赛道成长得分、风险扣分项，生成个股综合总分；\n3. 标的分层筛选：根据总分将标的分为「优选、备选、观察、剔除」四个层级，优先保留高分低风险标的。\n输出结果：全标的风险分级清单、综合打分排名、核心优选备选标的名单、个股核心买入逻辑与风险提示。",
        "is_active": True,
        "is_system": True,
        "sort_order": 5
    },
    {
        "name": "短期行情优选",
        "category": "strategy",
        "content": "核心定位：体系最终落地环节，聚焦短期3-5天上涨行情，摒弃纯中长期价值滞后性，以「强者恒强、趋势为王」为核心，从优选标的池中锁定短期高胜率交易标的。\n终选核心规则（优化升级）\n1. 趋势优先原则：筛选短期均线多头排列、股价沿趋势上行、阶段性跑赢大盘及所属板块的强势标的，剔除震荡走弱、趋势破位个股；\n2. 动能延续校验：结合近期量能、资金流向、筹码稳定性，确认短期上涨动能充足，无高位放量出货、筹码松动信号；\n3. 上下文全局联动：严格承接前五轮数据，优先选择「基本面健康+资金抱团+赛道景气+无重大风险+短期趋势走强」的共振标的，杜绝纯题材、无逻辑炒作个股；\n4. 短期胜率筛选：结合市场轮动节奏、板块热度、个股利好催化窗口，筛选未来3-5天上涨概率、盈亏比最优的核心标的。\n输出结果：短期3-5天优选上涨个股最终名单、短期上涨核心逻辑、入场参考区间、止损风控参考、持仓周期建议。",
        "is_active": True,
        "is_system": True,
        "sort_order": 6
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
        existing = await collection.find_one({"sort_order": p["sort_order"], "is_system": True})
        if not existing:
            new_p = dict(p)
            new_p["created_at"] = now
            new_p["updated_at"] = now
            await collection.insert_one(new_p)
        else:
            # 强制更新名称和内容，以便应用最新的个性化默认词
            await collection.update_one(
                {"_id": existing["_id"]},
                {"$set": {
                    "name": p["name"],
                    "content": p["content"],
                    "category": p["category"],
                    "updated_at": now
                }}
            )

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

@router.get("/tasks/latest")
async def get_latest_screening_task():
    """查询最新的一条筛选任务（无论状态）"""
    mongo = get_mongo_manager()
    db = mongo.db
    if db is None:
        raise HTTPException(status_code=500, detail="Database not connected")
        
    task = await db.screening_tasks.find_one({}, sort=[("created_at", -1)])
    if not task:
        raise HTTPException(status_code=404, detail="No tasks found")
    
    # serialize _id
    task["_id"] = str(task["_id"])
    return task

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
