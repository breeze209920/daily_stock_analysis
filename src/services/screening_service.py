"""
选股流水线服务

架构说明：
- submit_screening_task_async：FastAPI 事件循环中运行，先写入 pending 记录再提交后台线程
- _run_screening_pipeline_sync：在 TaskQueue 线程池中运行，创建独立事件循环
- _run_screening_pipeline_async：在后台线程的独立事件循环中运行，使用独立 Motor client
  避免与 FastAPI 主事件循环中的 Motor client 发生 "Future attached to different loop" 问题

关键：后台线程与 FastAPI 主 event loop 隔离，litellm 依赖全局 os.environ 获取 API Key。
为保证 Key 可用，pipeline 启动时调用 _inject_llm_env_keys() 将系统配置的 Key 注入
当前线程环境变量，执行完毕后通过 _restore_env_keys() 还原，与 AlphaSiftService 保持一致。
"""
import asyncio
import json
import logging
import os
import uuid
from contextlib import contextmanager
from datetime import datetime
from typing import List, Dict, Any, Optional, Iterator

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
        model_type: Optional[str] = None,
        weather: Optional[Dict[str, str]] = None,
    ) -> str:
        """
        在 FastAPI event loop 中提交任务：
        1. 先写入 pending 记录（消除轮询 404 竞态）
        2. 再提交后台线程（有自己的 event loop 和 Motor client）
        """
        # 清洗："default" 或空字符串 → None（让 llm_manager 动态解析系统配置的主模型）
        if not model_type or model_type.strip().lower() in ("default", "auto", ""):
            model_type = None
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
            lambda: self._run_screening_pipeline_sync(task_id, prompt_ids, model_type, weather),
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
        model_type: Optional[str],
        weather: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """
        TaskQueue 线程池入口：创建独立事件循环，避免与 FastAPI 主 loop 冲突。
        所有 Motor 操作都在这个新 loop 中通过独立 AsyncIOMotorClient 执行。
        """
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            return loop.run_until_complete(
                self._run_screening_pipeline_async(task_id, prompt_ids, model_type, loop, weather)
            )
        except Exception as e:
            logger.error(f"[Screening] Pipeline sync wrapper error: {e}")
            # 尝试用 pymongo（同步）更新失败状态
            self._mark_task_failed_sync(task_id, str(e))
            raise
        finally:
            loop.close()

    # ──────────────────────────────────────────────
    # LLM Key 注入辅助（供后台线程使用）
    # ──────────────────────────────────────────────

    @staticmethod
    def _inject_llm_env_keys() -> Dict[str, Optional[str]]:
        """
        从系统配置读取所有有效 API Key，注入 os.environ，返回注入前的原始值（用于恢复）。
        参照 AlphaSiftService._alphasift_runtime_env 的做法。
        """
        original: Dict[str, Optional[str]] = {}
        try:
            from src.config import get_config
            c = get_config()

            # 构建 key_map：环境变量名 → config 属性名/获取方式
            candidate_keys: Dict[str, Optional[str]] = {}

            # Gemini
            for attr in ("gemini_api_keys", "gemini_api_key"):
                val = getattr(c, attr, None)
                if val and str(val).strip():
                    first = str(val).split(",")[0].strip()
                    candidate_keys.setdefault("GEMINI_API_KEY", first)
                    break

            # Anthropic
            for attr in ("anthropic_api_keys", "anthropic_api_key"):
                val = getattr(c, attr, None)
                if val and str(val).strip():
                    first = str(val).split(",")[0].strip()
                    candidate_keys.setdefault("ANTHROPIC_API_KEY", first)
                    break

            # DeepSeek
            for attr in ("deepseek_api_keys", "deepseek_api_key"):
                val = getattr(c, attr, None)
                if val and str(val).strip():
                    first = str(val).split(",")[0].strip()
                    candidate_keys.setdefault("DEEPSEEK_API_KEY", first)
                    break

            # OpenAI / AIHubMix
            for attr in ("openai_api_keys", "aihubmix_key", "openai_api_key",
                         "llm_openai_api_keys", "llm_openai_api_key"):
                val = getattr(c, attr, None)
                if val and str(val).strip():
                    first = str(val).split(",")[0].strip()
                    candidate_keys.setdefault("OPENAI_API_KEY", first)
                    break

            # OpenAI Base URL（AIHubMix 等中转服务）
            for attr in ("openai_base_url", "llm_openai_api_base", "aihubmix_base_url"):
                val = getattr(c, attr, None)
                if val and str(val).strip():
                    candidate_keys.setdefault("OPENAI_BASE_URL", str(val).strip())
                    candidate_keys.setdefault("OPENAI_API_BASE", str(val).strip())
                    break

            # DashScope (Qwen)
            for attr in ("dashscope_api_key", "qwen_api_key"):
                val = getattr(c, attr, None)
                if val and str(val).strip():
                    candidate_keys.setdefault("DASHSCOPE_API_KEY", str(val).strip())
                    break

            # 从多渠道配置 (llm_model_list) 提取
            llm_model_list = getattr(c, "llm_model_list", []) or []
            for model_info in llm_model_list:
                params = model_info.get("litellm_params", {})
                model_name = params.get("model") or ""
                provider = model_name.split("/")[0] if "/" in model_name else "openai"
                
                api_key = (params.get("api_key") or "").strip()
                api_base = (params.get("api_base") or "").strip()
                
                if api_key:
                    if provider == "openai":
                        candidate_keys.setdefault("OPENAI_API_KEY", api_key)
                    elif provider == "gemini":
                        candidate_keys.setdefault("GEMINI_API_KEY", api_key)
                    elif provider == "anthropic":
                        candidate_keys.setdefault("ANTHROPIC_API_KEY", api_key)
                    elif provider == "deepseek":
                        candidate_keys.setdefault("DEEPSEEK_API_KEY", api_key)
                    elif provider == "dashscope":
                        candidate_keys.setdefault("DASHSCOPE_API_KEY", api_key)
                        
                if api_base and provider == "openai":
                    candidate_keys.setdefault("OPENAI_BASE_URL", api_base)
                    candidate_keys.setdefault("OPENAI_API_BASE", api_base)

            # 注入并记录原始值
            for env_key, env_val in candidate_keys.items():
                if env_val:
                    original[env_key] = os.environ.get(env_key)
                    os.environ[env_key] = env_val

            injected = [k for k in candidate_keys if candidate_keys[k]]
            if injected:
                logger.info(f"[Screening] Injected LLM env keys: {injected}")
            else:
                logger.warning("[Screening] No LLM API keys found in system config — LLM calls may fail")
        except Exception as e:
            logger.warning(f"[Screening] Failed to inject LLM env keys: {e}")
        return original

    @staticmethod
    def _restore_env_keys(original: Dict[str, Optional[str]]) -> None:
        """恢复 os.environ 到注入前的状态"""
        for key, val in original.items():
            if val is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = val

    # ──────────────────────────────────────────────
    # 核心 pipeline（运行于后台线程的独立 loop）
    # ──────────────────────────────────────────────

    async def _run_screening_pipeline_async(
        self,
        task_id: str,
        prompt_ids: Optional[List[str]],
        model_type: Optional[str] = None,
        loop: asyncio.AbstractEventLoop = None,
        weather: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        """
        完整筛选流水线。
        关键：使用独立的 AsyncIOMotorClient，绑定到当前后台线程的新 loop，
        不复用 FastAPI 主 loop 绑定的 mongo_manager.db。
        同时在 LLM 调用前注入系统配置的 API Key 到 os.environ。
        """
        from motor.motor_asyncio import AsyncIOMotorClient
        from bson import ObjectId

        mongo_url = settings.mongo.url
        db_name = settings.mongo.database

        # 创建独立 Motor 客户端
        # 注意：Motor 4.x 已废弃 io_loop 参数，asyncio.set_event_loop(loop) 已在调用方设置，
        # Motor 会自动绑定到当前线程的事件循环。
        client = AsyncIOMotorClient(mongo_url)
        db = client[db_name]

        # ── 注入 LLM API Key（核心修复：确保 litellm 能读取到凭证）──
        _env_backup = {}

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
            # === [NEW] 注入真实量化数据底座 ===
            self.task_queue.update_task_progress(task_id, 8, "正在采集合并 AlphaSift 量化全景数据池...")
            await db.screening_tasks.update_one(
                {"_id": task_id},
                {"$set": {"message": "正在采集合并 AlphaSift 量化全景数据池...", "updated_at": datetime.utcnow()}}
            )
            base_data_str = "【实时 AlphaSift 量化股票池（包含双低/动量因子高分标的）】\n"
            # data_context 用于前端展示采集过程详情
            data_context: Dict[str, Any] = {
                "stock_count": 0,
                "hotspot_count": 0,
                "hotspots": [],
                "top_stocks": [],
                "source": "alphasift",
                "status": "collecting",
                "error": None,
            }
            try:
                from src.services.alphasift_service import AlphaSiftService
                from src.config import Config

                temp_config = Config()
                temp_config.alphasift_enabled = True
                sift_svc = AlphaSiftService(temp_config)

                # 获取优选池
                strategy = getattr(temp_config, "alphasift_default_strategy", "dual_low")
                market = getattr(temp_config, "alphasift_default_market", "cn")
                max_results = getattr(temp_config, "alphasift_default_max_results", 50)
                screen_res = await asyncio.to_thread(
                    sift_svc.screen,
                    strategy=strategy,
                    market=market,
                    max_results=max_results
                )
                items = screen_res.get("items", [])
                if items:
                    for idx, item in enumerate(items[:30]):
                        code = item.get("code", "")
                        name = item.get("name", "")
                        score = item.get("score", 0)
                        base_data_str += f"{idx+1}. {code} {name} (量化评分: {score:.1f})\n"
                        if idx < 10:  # 前端只展示前 10 条
                            data_context["top_stocks"].append(
                                {"code": code, "name": name, "score": round(score, 1)}
                            )
                    data_context["stock_count"] = len(items)
                else:
                    base_data_str += "（当前未获取到有效的高分股票，请自行判断）\n"

                # 获取近期热点
                base_data_str += "\n【当前市场核心概念与热点题材】\n"
                hotspots_res = await asyncio.to_thread(sift_svc.hotspots, top=5)
                hotspots = hotspots_res.get("hotspots", [])
                if hotspots:
                    for h in hotspots:
                        topic = h.get("topic", "")
                        summary = h.get("summary_detail", {}).get("summary", "")
                        if not summary:
                            summary = "近期资金活跃"
                        base_data_str += f"- 热点：{topic}。简述：{summary}\n"
                        data_context["hotspots"].append({"topic": topic, "summary": summary})
                    data_context["hotspot_count"] = len(hotspots)
                else:
                    base_data_str += "（当前暂无突出的热点数据）\n"

                conversation_history = (
                    f"【系统前置注入的实时客观数据底座】\n"
                    f"请务必基于以下真实市场数据进行分析和筛选，严禁凭空捏造股票：\n"
                    f"{base_data_str}\n\n"
                )
                data_context["status"] = "success"

                success_msg = f"✅ 已采集 {data_context['stock_count']} 只量化标的、{data_context['hotspot_count']} 个热点题材"
                self.task_queue.update_task_progress(task_id, 8, success_msg)
                await db.screening_tasks.update_one(
                    {"_id": task_id},
                    {"$set": {"message": success_msg, "data_context": data_context, "updated_at": datetime.utcnow()}}
                )
            except Exception as e:
                err_msg = str(e)
                logger.warning(f"[Screening] Failed to fetch base AlphaSift data: {err_msg}")
                data_context["status"] = "error"
                data_context["error"] = err_msg
                self.task_queue.update_task_progress(task_id, 8, f"⚠️ 采集量化数据失败，已降级执行")
                await db.screening_tasks.update_one(
                    {"_id": task_id},
                    {"$set": {
                        "message": f"⚠️ 采集数据异常，已降级执行",
                        "data_context": data_context,
                        "updated_at": datetime.utcnow(),
                    }}
                )
                conversation_history = f"（获取量化初始池失败，原因是: {err_msg}。请完全依赖当前市场情况分析）\n"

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

                # 先写入 running 占位记录，前端据此展示「正在分析」动画
                step_running: Dict[str, Any] = {
                    "prompt_id": prompt["_id"],
                    "prompt_name": prompt["name"],
                    "status": "running",
                    "started_at": datetime.utcnow().isoformat(),
                    "duration_seconds": 0,
                    "response": None,
                    "error": None,
                }
                await db.screening_tasks.update_one(
                    {"_id": task_id},
                    {"$push": {"steps": step_running},
                     "$set": {"message": f"正在执行 {step_name}", "updated_at": datetime.utcnow()}}
                )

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
                    # missing credentials/forbidden → 给出中文友好提示
                    err_lower = str(e).lower()
                    if any(kw in err_lower for kw in (
                        "missing credentials", "no available", "no model",
                        "not configured", "api key", "apikey", "forbidden", "403"
                    )):
                        raise ValueError(
                            f"LLM_KEY_MISSING: AI 模型凭证缺失或无权限，请在【设置 → 模型配置】中配置有效的 API Key "
                            f"（支持 DeepSeek / Gemini / Qwen / OpenAI 等）后重试。\n原始错误：{e}"
                        )

                duration = (datetime.utcnow() - start_time).total_seconds()
                step_record = {
                    "prompt_id": prompt["_id"],
                    "prompt_name": prompt["name"],
                    "status": "error" if error_msg else "done",
                    "started_at": step_running["started_at"],
                    "duration_seconds": duration,
                    "response": response_text,
                    "error": error_msg,
                }
                # 更新最后一条 step（将 running 占位替换为最终结果）
                await db.screening_tasks.update_one(
                    {"_id": task_id},
                    {"$set": {f"steps.{i}": step_record}}
                )
                all_results.append(step_record)

                # 将当前步骤的结果追加到上下文中，形成漏斗递进。
                # 注意：只追加一次，避免成功路径下重复写入导致 LLM 上下文冗余。
                step_label = f"=== 第 {i+1} 步：{prompt['name']} ==="
                if response_text and not error_msg:
                    conversation_history += f"\n{step_label}\n{response_text}\n\n"
                else:
                    conversation_history += f"\n{step_label}\n（本轮未输出有效标的，请继续参考上一轮筛选结果）\n\n"

            # ── Step 2: 聚合打分 ──
            self.task_queue.update_task_progress(task_id, 85, "正在进行多维交叉验证与量化打分...")
            await db.screening_tasks.update_one(
                {"_id": task_id},
                {"$set": {"message": "正在进行多维交叉验证与量化打分...", "updated_at": datetime.utcnow()}}
            )

            final_stocks = await self._aggregate_results(all_results, model_type, weather)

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
            # 恢复环境变量，避免污染其他任务
            self._restore_env_keys(_env_backup)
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

    async def _aggregate_results(self, all_results: List[Dict], model_type: str, weather: Optional[Dict[str, str]] = None) -> List[Dict]:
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
        
        if weather:
            weather_desc = weather.get("description", "")
            weather_status = weather.get("status", "")
            status_zh = {"sunny": "晴天", "cloudy": "多云", "rain": "雨天", "storm": "暴风雨"}.get(weather_status, "未知")
            agg_system += (
                f"\n\n【重要气象防御系数】：当前大盘处于「{status_zh}」状态，具体描述为：{weather_desc}。\n"
                "请将此宏观市场环境作为最高优先级的风控依据：\n"
                "- 若为恶劣天气（雨天/暴风雨），请极大提高抗风险指标权重，严控激进型标的评分，并在 advice 中强调防御属性。\n"
                "- 若为良好天气（晴天/多云），可适当放宽进攻型、成长型标的的容忍度，调高其最终 score。\n"
                "请确保最终的打分和 advice 切实反映出大盘天气的融合判断。"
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
                            # 在线程池中执行同步行情获取，避免阻塞 async 事件循环
                            loop = asyncio.get_event_loop()
                            quote = await loop.run_in_executor(
                                None, _fetch_realtime_quote, code
                            )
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
