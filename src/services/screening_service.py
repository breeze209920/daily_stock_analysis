"""
选股流水线服务

架构说明：
- submit_screening_task_async：FastAPI 事件循环中运行，先写入 pending 记录再提交后台线程
- _run_screening_pipeline_sync：在 TaskQueue 线程池中运行，创建独立事件循环
- _run_screening_pipeline_async：在后台线程的独立事件循环中运行，使用独立 Motor client
  避免与 FastAPI 主事件循环中的 Motor client 发生 "Future attached to different loop" 问题
"""
import asyncio
import json
import logging
import uuid
from datetime import datetime
from typing import List, Dict, Any, Optional

from src.agent_core.managers.mongo_manager import get_mongo_manager
from src.agent_core.managers.llm_manager import llm_manager
from src.services.task_queue import get_task_queue
from src.agent_core.settings import settings

logger = logging.getLogger(__name__)


class ScreeningService:
    def __init__(self):
        self.mongo = get_mongo_manager()
        self.task_queue = get_task_queue()

    # ──────────────────────────────────────────────
    # 公共查询接口（运行于 FastAPI event loop）
    # ──────────────────────────────────────────────

    async def get_prompts_to_execute(self, prompt_ids: Optional[List[str]] = None) -> List[Dict]:
        """获取要执行的提示词列表（从 FastAPI loop 调用）"""
        from bson import ObjectId
        db = self.mongo.db
        if db is None:
            raise RuntimeError("Database not connected")

        query: Dict[str, Any] = {"is_active": True}
        if prompt_ids:
            valid_ids = []
            for pid in prompt_ids:
                if ObjectId.is_valid(pid):
                    valid_ids.append(ObjectId(pid))
                else:
                    # prompt_ids 可能是普通字符串（系统预设用字符串 _id）
                    valid_ids.append(pid)
            query["_id"] = {"$in": valid_ids}

        cursor = db.screening_prompts.find(query).sort("sort_order", 1)
        prompts = []
        async for doc in cursor:
            doc["_id"] = str(doc["_id"])
            prompts.append(doc)
        return prompts

    # ──────────────────────────────────────────────
    # 任务提交（async，运行于 FastAPI event loop）
    # ──────────────────────────────────────────────

    async def submit_screening_task_async(
        self,
        prompt_ids: Optional[List[str]] = None,
        model_type: str = "kronos-mini",
    ) -> str:
        """
        在 FastAPI event loop 中提交任务：
        1. 先写入 pending 记录（消除轮询 404 竞态）
        2. 再提交后台线程（有自己的 event loop 和 Motor client）
        """
        task_id = uuid.uuid4().hex

        # Step1：在当前 FastAPI loop 里立即写入 pending 记录
        db = self.mongo.db
        if db is not None:
            try:
                await db.screening_tasks.insert_one({
                    "_id": task_id,
                    "status": "pending",
                    "created_at": datetime.utcnow(),
                    "model_type": model_type,
                    "prompt_ids": prompt_ids or [],
                    "steps": [],
                })
                logger.info(f"[Screening] Task {task_id} pre-created as pending")
            except Exception as e:
                logger.warning(f"[Screening] Pre-create task record failed (non-fatal): {e}")

        # Step2：提交到线程池，线程里有自己的 event loop
        self.task_queue.submit_background_task(
            lambda: self._run_screening_pipeline_sync(task_id, prompt_ids, model_type),
            stock_code="SCREENING",
            stock_name="大盘量化多维筛选",
            message="筛选任务初始化中...",
            task_id=task_id,
        )
        return task_id

    # ──────────────────────────────────────────────
    # 同步包装（线程池入口）
    # ──────────────────────────────────────────────

    def _run_screening_pipeline_sync(
        self,
        task_id: str,
        prompt_ids: Optional[List[str]],
        model_type: str,
    ) -> Dict[str, Any]:
        """
        TaskQueue 线程池入口：创建独立事件循环，避免与 FastAPI 主 loop 冲突。
        所有 Motor 操作都在这个新 loop 中通过独立 AsyncIOMotorClient 执行。
        """
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            return loop.run_until_complete(
                self._run_screening_pipeline_async(task_id, prompt_ids, model_type, loop)
            )
        except Exception as e:
            logger.error(f"[Screening] Pipeline sync wrapper error: {e}")
            # 尝试用 pymongo（同步）更新失败状态
            self._mark_task_failed_sync(task_id, str(e))
            raise
        finally:
            loop.close()

    # ──────────────────────────────────────────────
    # 核心 pipeline（运行于后台线程的独立 loop）
    # ──────────────────────────────────────────────

    async def _run_screening_pipeline_async(
        self,
        task_id: str,
        prompt_ids: Optional[List[str]],
        model_type: str,
        loop: asyncio.AbstractEventLoop,
    ) -> Dict[str, Any]:
        """
        完整筛选流水线。
        关键：使用独立的 AsyncIOMotorClient，绑定到当前后台线程的新 loop，
        不复用 FastAPI 主 loop 绑定的 mongo_manager.db。
        """
        from motor.motor_asyncio import AsyncIOMotorClient
        from bson import ObjectId

        mongo_url = settings.mongo.url
        db_name = settings.mongo.database

        # 创建独立 Motor 客户端（绑定到当前新 loop）
        client = AsyncIOMotorClient(mongo_url, io_loop=loop)
        db = client[db_name]

        try:
            # 更新任务状态为 processing
            await db.screening_tasks.update_one(
                {"_id": task_id},
                {"$set": {"status": "processing", "updated_at": datetime.utcnow()}},
                upsert=True,
            )

            # 读取提示词
            prompts = await self._load_prompts_in_loop(db, prompt_ids)
            if not prompts:
                raise ValueError("未找到任何处于激活状态的提示词，请在左侧面板启用至少一条提示词")

            logger.info(f"[Screening] Task {task_id} loaded {len(prompts)} prompts, starting pipeline")
            self.task_queue.update_task_progress(task_id, 5, f"已加载 {len(prompts)} 条筛选提示词，开始执行")

            await db.screening_tasks.update_one(
                {"_id": task_id},
                {"$set": {"prompt_count": len(prompts)}},
            )

            conversation_history = ""
            all_results = []

            # ── Step 1: 串行执行各提示词 ──
            for i, prompt in enumerate(prompts):
                # 检查控制标记
                control = await self._check_control_flag(db, task_id)
                if control == "stop":
                    await db.screening_tasks.update_one(
                        {"_id": task_id},
                        {"$set": {"status": "failed", "error": "被用户手动停止", "control_flag": None}}
                    )
                    raise RuntimeError("Task was stopped by user")
                elif control == "skip":
                    await db.screening_tasks.update_one({"_id": task_id}, {"$set": {"control_flag": None}})
                    self.task_queue.update_task_progress(task_id, 10 + int(70 * (i / len(prompts))), f"已跳过: {prompt['name']}")
                    continue
                elif control == "paused":
                    self.task_queue.update_task_progress(task_id, 10 + int(70 * (i / len(prompts))), "任务已暂停，等待继续...")
                    while True:
                        await asyncio.sleep(2)
                        ct = await db.screening_tasks.find_one({"_id": task_id})
                        if ct and ct.get("status") != "paused":
                            break

                progress = 10 + int(70 * (i / len(prompts)))
                step_name = f"第 {i+1}/{len(prompts)} 步：{prompt['name']}"
                self.task_queue.update_task_progress(task_id, progress, f"正在执行 {step_name}")

                # 构建带上下文的提示
                system_msg = (
                    "你是一个专业的量化选股 AI 分析师。"
                    "请严格按照用户指令执行，直接输出符合条件的股票代码和简要理由，不要废话。"
                    "格式：每行一只股票，格式为「代码 名称 — 理由」。"
                )
                user_msg = prompt["content"]
                if conversation_history:
                    user_msg = (
                        f"【前几轮筛选结果（请在此基础上进行交叉叠加筛选）】：\n\n{conversation_history}\n\n"
                        f"---\n【本轮筛选指令】：\n{user_msg}"
                    )

                messages = [
                    {"role": "system", "content": system_msg},
                    {"role": "user", "content": user_msg},
                ]

                start_time = datetime.utcnow()
                response_text = ""
                error_msg = None
                try:
                    response_text = await llm_manager.chat(
                        messages=messages,
                        model=model_type,
                        temperature=0.2,
                    )
                except Exception as e:
                    error_msg = str(e)
                    logger.error(f"[Screening] Step {i+1} LLM call failed: {e}")
                    # 如果 LLM 未配置，提前结束
                    if "no available" in str(e).lower() or "no model" in str(e).lower() or "not configured" in str(e).lower():
                        raise ValueError(f"AI 模型未配置：{e}\n请在设置中配置 LLM API Key（如 DeepSeek、Gemini 等）后再使用选股功能")

                duration = (datetime.utcnow() - start_time).total_seconds()
                step_record = {
                    "prompt_id": prompt["_id"],
                    "prompt_name": prompt["name"],
                    "duration_seconds": duration,
                    "response": response_text,
                    "error": error_msg,
                }
                all_results.append(step_record)
                await db.screening_tasks.update_one(
                    {"_id": task_id}, {"$push": {"steps": step_record}}
                )

                if response_text:
                    conversation_history += f"=== 第 {i+1} 步：{prompt['name']} ===\n{response_text}\n\n"
                else:
                    conversation_history += f"=== 第 {i+1} 步：{prompt['name']} ===\n（本轮未输出有效标的）\n\n"

            # ── Step 2: 聚合打分 ──
            self.task_queue.update_task_progress(task_id, 85, "正在进行多维交叉验证与量化打分...")

            final_stocks = await self._aggregate_results(all_results, model_type)

            self.task_queue.update_task_progress(task_id, 100, f"筛选完成，精选出 {len(final_stocks)} 只标的")

            result_payload = {
                "status": "completed",
                "completed_at": datetime.utcnow(),
                "final_stocks": final_stocks,
                "result": f"筛选完成，共提取出 {len(final_stocks)} 只有效标的",
            }
            await db.screening_tasks.update_one({"_id": task_id}, {"$set": result_payload})
            return result_payload

        except Exception as e:
            logger.error(f"[Screening] Pipeline error for task {task_id}: {e}")
            try:
                await db.screening_tasks.update_one(
                    {"_id": task_id},
                    {"$set": {"status": "failed", "error": str(e), "completed_at": datetime.utcnow()}},
                )
            except Exception as db_err:
                logger.error(f"[Screening] Failed to update task status in DB: {db_err}")
            raise
        finally:
            client.close()

    # ──────────────────────────────────────────────
    # 内部辅助方法
    # ──────────────────────────────────────────────

    async def _load_prompts_in_loop(self, db, prompt_ids: Optional[List[str]]) -> List[Dict]:
        """在后台 loop 的独立 Motor db 上读取提示词"""
        from bson import ObjectId

        query: Dict[str, Any] = {"is_active": True}
        if prompt_ids:
            object_ids = []
            str_ids = []
            for pid in prompt_ids:
                if ObjectId.is_valid(pid):
                    object_ids.append(ObjectId(pid))
                else:
                    str_ids.append(pid)
            if object_ids and str_ids:
                query["_id"] = {"$in": object_ids + str_ids}
            elif object_ids:
                query["_id"] = {"$in": object_ids}
            else:
                query["_id"] = {"$in": str_ids}

        cursor = db.screening_prompts.find(query).sort("sort_order", 1)
        prompts = []
        async for doc in cursor:
            doc["_id"] = str(doc["_id"])
            prompts.append(doc)
        return prompts

    async def _check_control_flag(self, db, task_id: str) -> Optional[str]:
        """检查任务控制标记"""
        task = await db.screening_tasks.find_one({"_id": task_id}, {"status": 1, "control_flag": 1})
        if not task:
            return None
        if task.get("status") == "paused":
            return "paused"
        return task.get("control_flag")

    async def _aggregate_results(self, all_results: List[Dict], model_type: str) -> List[Dict]:
        """聚合多维筛选结果，输出最终股票列表"""
        if not any(r.get("response") for r in all_results):
            return []

        agg_system = (
            "你是一个高级量化股票主理人。请对以下多维筛选结果进行交叉分析、去重、打分排序。\n"
            "输出要求：纯 JSON 数组，每个元素包含以下字段：\n"
            "  code（股票代码，6位数字）\n"
            "  name（股票名称）\n"
            "  score（0-100 整数综合评分）\n"
            "  stars（星级，1-5的整数，对应推荐等级）\n"
            "  reason（不超过80字的综合筛选依据）\n"
            "  short_term（短期1-3个月走势预测，如'震荡上行'等）\n"
            "  mid_term（中期3-6个月走势预测）\n"
            "  long_term（长期6个月以上走势预测）\n"
            "  risk（核心风险因素，精简）\n"
            "  advice（一句话投资建议）\n"
            "注意：只返回 JSON，不要有任何 Markdown 标记或说明文字。"
        )
        agg_user_parts = ["以下是各维度筛选输出（请综合分析并生成详尽的量化报告数据）：\n"]
        for res in all_results:
            if res.get("response"):
                agg_user_parts.append(f"--- 维度：{res['prompt_name']} ---\n{res['response']}\n")
        agg_user = "\n".join(agg_user_parts)

        try:
            final_response = await llm_manager.chat(
                messages=[
                    {"role": "system", "content": agg_system},
                    {"role": "user", "content": agg_user},
                ],
                model=model_type,
                temperature=0.1,
            )
            clean = final_response.strip()
            for marker in ["```json", "```"]:
                clean = clean.replace(marker, "")
            clean = clean.strip()
            bracket_start = clean.find("[")
            if bracket_start >= 0:
                clean = clean[bracket_start:]
            
            parsed = json.loads(clean)
            if not isinstance(parsed, list):
                return []
                
            # 导入行情获取方法
            try:
                from api.v1.endpoints.kline import _fetch_realtime_quote
            except ImportError:
                _fetch_realtime_quote = None

            result = []
            for item in parsed:
                if isinstance(item, dict):
                    code = str(item.get("code", ""))
                    
                    price = 0.0
                    change_pct = 0.0
                    
                    if _fetch_realtime_quote and code:
                        try:
                            # 尝试获取实时行情
                            quote = _fetch_realtime_quote(code)
                            if quote:
                                price = quote.price
                                change_pct = quote.change_percent
                        except Exception as e:
                            logger.warning(f"Failed to fetch quote for {code}: {e}")

                    result.append({
                        "code": code,
                        "name": str(item.get("name", "")),
                        "score": int(item.get("score", 50)),
                        "stars": int(item.get("stars", 3)),
                        "reason": str(item.get("reason", "")),
                        "short_term": str(item.get("short_term", "暂无")),
                        "mid_term": str(item.get("mid_term", "暂无")),
                        "long_term": str(item.get("long_term", "暂无")),
                        "risk": str(item.get("risk", "暂无")),
                        "advice": str(item.get("advice", "暂无")),
                        "price": price,
                        "change_pct": change_pct
                    })
            return result
        except Exception as e:
            logger.error(f"[Screening] Aggregation failed: {e}")
            return []

    def _mark_task_failed_sync(self, task_id: str, error: str) -> None:
        """用同步 pymongo 标记任务失败（兜底，当 motor loop 已关闭时使用）"""
        try:
            import pymongo
            client = pymongo.MongoClient(settings.mongo.url, serverSelectionTimeoutMS=3000)
            db = client[settings.mongo.database]
            db.screening_tasks.update_one(
                {"_id": task_id},
                {"$set": {"status": "failed", "error": error, "completed_at": datetime.utcnow()}},
            )
            client.close()
        except Exception as e:
            logger.error(f"[Screening] Sync fallback mark-failed also failed: {e}")
