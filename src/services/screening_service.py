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
import re
import time
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from src.agent_core.managers.llm_manager import llm_manager
from src.agent_core.managers.mongo_manager import get_mongo_manager
from src.agent_core.settings import settings
from src.services.task_queue import get_task_queue

logger = logging.getLogger(__name__)


# ── 筛选方向识别（妖股/稳步上涨/T+0/自定义，与快捷方向模板对齐）──
SCREENING_DIRECTION_LABELS = {
    "yaogu": "妖股",
    "steady": "稳步上涨",
    "t0": "T+0",
    "custom": "自定义",
    "sparrow": "麻雀战法",
}

_SCREENING_DIRECTION_KEYWORDS = {
    "yaogu": ("妖股",),
    "steady": ("稳步", "稳涨", "平稳上涨"),
    "t0": ("T+0", "T0", "日内"),
    "custom": ("自定义",),
    "sparrow": ("麻雀", "尾盘低吸", "小利复利", "次日套利"),
}


def normalize_screening_direction(direction: Optional[str]) -> Optional[str]:
    """把用户/前端传入的方向归一化为标准 key（yaogu/steady/t0/custom）。"""
    if not direction:
        return None
    text = str(direction).strip()
    low = text.lower().replace(" ", "")
    if low in ("yaogu", "yaogupiao"):
        return "yaogu"
    if low in ("steady", "wenbu", "wending"):
        return "steady"
    if low in ("t0", "t+0", "rinei"):
        return "t0"
    if low in ("custom", "customize"):
        return "custom"
    if low in ("sparrow", "queque"):
        return "sparrow"
    for key, keywords in _SCREENING_DIRECTION_KEYWORDS.items():
        if any(kw.lower() in low for kw in keywords):
            return key
    return None


def infer_direction_from_custom(custom_instructions: Optional[str]) -> Optional[str]:
    """从自定义指令文本识别方向（快捷方向模板以『妖股方向。』等前缀开头）。"""
    if not custom_instructions:
        return None
    return normalize_screening_direction(custom_instructions)


def infer_direction_from_result(text: Optional[str]) -> Optional[str]:
    """从聚合输出『本次锁定方向：A/B/C/D』识别方向。"""
    if not text:
        return None
    match = re.search(r"本次锁定方向\s*[:：]\s*([ABCD])", text)
    if not match:
        return None
    return {"A": "yaogu", "B": "steady", "C": "t0", "D": "custom"}[match.group(1)]


def resolve_screening_direction(
    explicit: Optional[str],
    custom_instructions: Optional[str],
    result_texts: Optional[List[str]] = None,
) -> Optional[str]:
    """方向解析优先级：显式指定 > 自定义指令 > 聚合输出声明 > None。"""
    direction = normalize_screening_direction(explicit)
    if direction:
        return direction
    direction = infer_direction_from_custom(custom_instructions)
    if direction:
        return direction
    for text in result_texts or []:
        direction = infer_direction_from_result(text)
        if direction:
            return direction
    return None


# ── 聚合阶段常量与工具（1.2 打磨：集中管理，避免函数内重复定义/导入）──

# A 股代码正则（沪主板 600/601/603/605、深主板 000/001/002/003、创业板 300/301、
# 科创板 688/689、北交所 43/83/87/88/92），用于兜底从 LLM 文本抓取股票代码。
# 原写法漏了北交所与 301xxx / 605xxx / 689xxx，LLM 输出非法 JSON 时兜底名单抓不到这些标的。
AGG_JSON_CODE_PATTERN = re.compile(
    r"\b(00[0-3]\d{3}|30[01]\d{3}|60[0-35]\d{3}|68[89]\d{3}|(?:43|83|87|88|92)\d{4})\b"
)

# 行业分散化软约束：同一行业最多入选数量
MAX_PER_INDUSTRY = 5

# 并发行情/名称增强的最大并发数（避免一次性打爆行情源）
QUOTE_FETCH_CONCURRENCY = 8

# 行业关键词（从 reason 文本提取行业标签用）。与聚合提示词的「行业分散性」约束对齐。
INDUSTRY_KEYWORDS = [
    "金融", "银行", "保险", "证券", "科技", "半导体", "软件", "互联网",
    "医药", "生物", "医疗", "健康", "能源", "电力", "新能源", "光伏",
    "消费", "食品", "零售", "制造", "机械", "化工", "建材",
    "地产", "房地产", "农业", "交通", "运输",
    "军工", "通信", "传媒", "教育", "汽车", "家电", "有色",
]

# 兜底样本池：LLM 与正则均无法产出代码时使用（覆盖多行业中小盘，避免白马堆叠；
# 该场景极为罕见，reason 中会明确标注「系统硬兜底」）
FALLBACK_STOCK_CODES = [
    ("300308", "中际旭创", "通信-光模块"),
    ("002475", "立讯精密", "消费电子"),
    ("600585", "海螺水泥", "建材"),
    ("300760", "迈瑞医疗", "医疗器械"),
    ("601012", "隆基绿能", "光伏"),
]


def describe_screening_failure(exc: BaseException):
    """把底层异常翻译成用户能看懂的话（原始异常仍留在服务日志里）。

    典型场景：选股任务跑在本进程的后台线程，进程被 systemctl restart 停掉时，
    Python 解释器会先 shutdown 掉 concurrent.futures 的线程池；任务线程随后再调
    实时行情就会抛 "cannot schedule new futures after shutdown"，用户看到这句完全
    不知道发生了什么。
    """
    text = str(exc)
    if "cannot schedule new futures after shutdown" in text or "Event loop is closed" in text:
        return (
            "服务在筛选执行期间被重启（通常是部署或手动重启），任务已中断，请重新发起筛选。",
            "任务因服务重启而中断",
        )
    # 服务商账户/凭证类错误：用户最常卡在这里，必须先翻译
    t_lower = text.lower()
    if "insufficient balance" in t_lower or "余额不足" in text:
        return (
            "AI 模型服务商返回账户余额不足（Insufficient Balance）。请登录服务商后台充值，"
            "或前往【设置 → 模型配置】切换到其它已配额的通道（如 Qwen / Gemini / OpenAI）后重试。\n"
            f"原始错误：{text}",
            "AI 模型账户余额不足，全部筛选步骤失败",
        )
    if "authentication" in t_lower and ("api key" in t_lower or "invalid" in t_lower):
        return (
            "AI 模型 API Key 认证失败。请前往【设置 → 模型配置】核对 Key 是否填写正确、"
            "是否对应到所选模型通道（DeepSeek / Qwen / Gemini / OpenAI 等）。\n"
            f"原始错误：{text}",
            "AI 模型凭证认证失败，全部筛选步骤失败",
        )
    if "llmmanager not initialized" in t_lower:
        return (
            "AI 模型管理器未初始化（服务启动阶段的初始化异常），任务无法调用模型。"
            "请重新发起筛选；若持续出现，请检查服务启动日志中 LLMManager 的初始化报错。\n"
            f"原始错误：{text}",
            "AI 模型管理器未就绪，全部筛选步骤失败",
        )
    if "llm provider not provided" in t_lower:
        return (
            "模型名缺少服务商前缀（格式应为「服务商/模型名」，例如 deepseek/deepseek-chat）。"
            "请前往【设置 → 模型配置】核对模型名称格式后重试。\n"
            f"原始错误：{text}",
            "模型名格式不正确，全部筛选步骤失败",
        )
    if "403" in t_lower or "forbidden" in t_lower:
        return (
            "模型服务商拒绝访问 (403 Forbidden)。通常是因为：1. 账户余额不足；2. API Key 已失效或被封禁；"
            "3. 触发了服务商风控限制。请登录服务商后台核实。\n"
            f"原始错误：{text}",
            "AI 模型服务被拒绝访问，全部筛选步骤失败",
        )
    return text, "任务执行失败"


def describe_all_steps_failure(all_results: List[Dict]) -> tuple[str, str]:
    """当主流程所有 LLM 步骤都失败时，把首条错误翻译成人话。

    入参是 _run_screening_pipeline_async 的 all_results（每项含 status/error/response）。
    返回 (friendly_error, friendly_message)，与 describe_screening_failure 同形。
    """
    first_err = ""
    for r in all_results:
        if r.get("status") == "error" and r.get("error"):
            first_err = str(r["error"])
            break
    if not first_err:
        return "全部筛选步骤均未产出有效响应，且未捕获到具体错误。", "全部筛选步骤失败，未选出任何标的"
    # 复用 describe_screening_failure 的翻译规则（用 RuntimeError 包一下以匹配签名）
    return describe_screening_failure(RuntimeError(first_err))


def _safe_int(val: Any, default: int) -> int:
    """把 LLM 输出的 score/stars 安全转成 int；无法解析时返回默认值。"""
    try:
        if isinstance(val, (int, float)):
            return int(val)
        match = re.search(r"\d+", str(val))
        return int(match.group()) if match else default
    except Exception:  # noqa: BLE001 - 单字段解析失败不影响整条结果
        return default


def _parse_llm_json_array(raw_text: Optional[str]) -> Optional[List[Any]]:
    """从 LLM 聚合输出中提取 JSON 数组。

    依次尝试：直接 json.loads → 剥离 ```json 代码块标记 → 正则截取首尾方括号 → ast.literal_eval。
    解析失败返回 None（调用方决定重试或走兜底）。
    """
    if not raw_text:
        return None
    clean = raw_text.strip()
    for marker in ("```json", "```"):
        clean = clean.replace(marker, "")
    clean = clean.strip()

    match = re.search(r"\[\s*\{.*\}\s*\]", clean, re.DOTALL)
    if match:
        clean = match.group(0)
    else:
        bracket_start = clean.find("[")
        if bracket_start >= 0:
            clean = clean[bracket_start:]
            bracket_end = clean.rfind("]")
            if bracket_end >= 0:
                clean = clean[: bracket_end + 1]

    try:
        parsed = json.loads(clean)
        return parsed if isinstance(parsed, list) else None
    except json.JSONDecodeError:
        pass

    try:
        import ast

        parsed = ast.literal_eval(clean)
        return parsed if isinstance(parsed, list) else None
    except Exception:  # noqa: BLE001 - 兜底解析失败由调用方处理
        return None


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
        price_min: Optional[float] = None,
        price_max: Optional[float] = None,
        custom_instructions: Optional[str] = None,
        direction: Optional[str] = None,
    ) -> str:
        """
        在 FastAPI event loop 中提交任务：
        1. 先写入 pending 记录（消除轮询 404 竞态）
        2. 再提交后台线程（有自己的 event loop 和 Motor client）
        """
        # 清洗："default" 或空字符串 → None（让 llm_manager 动态解析系统配置的主模型）
        if not model_type or model_type.strip().lower() in ("default", "auto", ""):
            model_type = None
        # 方向归一化：显式 > 自定义指令文本识别
        direction = resolve_screening_direction(direction, custom_instructions)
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
                    "weather": weather,
                    "price_min": price_min,
                    "price_max": price_max,
                    "custom_instructions": custom_instructions,
                    "direction": direction,
                    "steps": [],
                })
                logger.info(f"[Screening] Task {task_id} pre-created as pending")
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                logger.warning(f"[Screening] Pre-create task record failed (non-fatal): {e}")

        # Step2：提交到线程池，线程里有自己的 event loop
        self.task_queue.submit_background_task(
            lambda: self._run_screening_pipeline_sync(
                task_id, prompt_ids, model_type, weather, price_min, price_max, custom_instructions, direction
            ),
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
        price_min: Optional[float] = None,
        price_max: Optional[float] = None,
        custom_instructions: Optional[str] = None,
        direction: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        TaskQueue 线程池入口：创建独立事件循环，避免与 FastAPI 主 loop 冲突。
        所有 Motor 操作都在这个新 loop 中通过独立 AsyncIOMotorClient 执行。
        """
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            return loop.run_until_complete(
                self._run_screening_pipeline_async(
                    task_id, prompt_ids, model_type, loop, weather, price_min, price_max, custom_instructions, direction
                )
            )
        except Exception as e:
            logger.error(f"[Screening] Pipeline sync wrapper error: {e}")
            # 尝试用 pymongo（同步）更新失败状态
            self._mark_task_failed_sync(task_id, describe_screening_failure(e)[0])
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
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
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
        price_min: Optional[float] = None,
        price_max: Optional[float] = None,
        custom_instructions: Optional[str] = None,
        direction: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        完整筛选流水线。
        关键：使用独立的 AsyncIOMotorClient，绑定到当前后台线程的新 loop，
        不复用 FastAPI 主 loop 绑定的 mongo_manager.db。
        同时在 LLM 调用前注入系统配置的 API Key 到 os.environ。
        """
        from motor.motor_asyncio import AsyncIOMotorClient

        mongo_url = settings.mongo.url
        db_name = settings.mongo.database

        # 创建独立 Motor 客户端
        # 注意：Motor 4.x 已废弃 io_loop 参数，asyncio.set_event_loop(loop) 已在调用方设置，
        # Motor 会自动绑定到当前线程的事件循环。
        client = AsyncIOMotorClient(
            mongo_url,
            serverSelectionTimeoutMS=settings.mongo.server_selection_timeout_ms,
        )
        db = client[db_name]

        # ── 注入 LLM API Key（核心修复：确保 litellm 能读取到凭证）──
        _env_backup = self._inject_llm_env_keys()

        try:
            # 更新任务状态为 processing
            #
            # $setOnInsert.created_at：只有 upsert 真的新建记录时才写创建时间。
            # 盘后自动筛选（market_review 直接调用本函数，task_id 形如 auto_market_review_*）
            # 不走 start_screening_task 里"预建 pending 记录"那一支，此前 upsert 出来的文档
            # 没有 created_at —— 于是 GET /screening/tasks/latest 按 created_at 排序时
            # 命中随机一条（实测返回 9/29 的中断任务），首页「选股成果」整块空白、
            # 且任务无法回测（evaluate 依赖 created_at）。2026-10-16 修复。
            await db.screening_tasks.update_one(
                {"_id": task_id},
                {
                    "$set": {"status": "processing", "weather": weather, "updated_at": datetime.utcnow()},
                    "$setOnInsert": {"created_at": datetime.utcnow()},
                },
                upsert=True,
            )

            # 麻雀战法方向：走确定性筛选（无需提示词与 LLM）
            if direction == "sparrow":
                return await self._run_sparrow_screening_async(
                    task_id=task_id,
                    db=db,
                    loop=loop,
                    weather=weather,
                    price_min=price_min,
                    price_max=price_max,
                    custom_instructions=custom_instructions,
                )

            # 读取提示词
            prompts = await self._load_prompts_in_loop(db, prompt_ids)
            if not prompts:
                raise ValueError("未找到任何处于激活状态的提示词，请在左侧面板启用至少一条提示词")

            logger.info(f"[Screening] Task {task_id} loaded {len(prompts)} prompts, starting pipeline")
            self.task_queue.update_task_progress(task_id, 5, f"已加载 {len(prompts)} 条筛选提示词，开始执行")

            await db.screening_tasks.update_one(
                {"_id": task_id},
                {"$set": {
                    "prompt_count": len(prompts),
                    "price_min": price_min,
                    "price_max": price_max,
                    "custom_instructions": custom_instructions,
                }},
            )

            # ── 检查点：启动后立即检查是否已被停止 ──
            if await self._should_stop(db, task_id):
                await self._mark_stopped(db, task_id)
                logger.info(f"[Screening] Task {task_id} stopped before AlphaSift collection")
                return {"status": "stopped"}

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
            # 市场全景快照（涨跌家数/核心指数），持久化到任务记录用于复盘归因
            market_snapshot: Dict[str, Any] = {}
            try:
                from src.config import Config
                from src.services.alphasift_service import AlphaSiftService
                from src.services.daily_bar_fetch import fetch_daily_bars as _fetch_daily_bars
                from src.services.quant.quant_data_engine import QuantDataEngine

                temp_config = Config()
                temp_config.alphasift_enabled = True
                sift_svc = AlphaSiftService(temp_config)

                # [NEW] Load global Quant Config
                quant_config_doc = await db.quant_configs.find_one({"_id": "global_quant_config"}) or {}
                quant_engine = QuantDataEngine(quant_config_doc)

                # 获取优选池（放大样本，为了硬过滤）
                strategy = getattr(temp_config, "alphasift_default_strategy", "dual_low")
                market = getattr(temp_config, "alphasift_default_market", "cn")
                max_results = 100  # 获取更多用于量化过滤

                self.task_queue.update_task_progress(task_id, 8, "正在从底层数据源获取股票全集，准备量化硬过滤...")
                await db.screening_tasks.update_one(
                    {"_id": task_id},
                    {"$set": {"message": "正在从底层数据源获取股票全集，准备量化硬过滤...", "updated_at": datetime.utcnow()}}
                )
                try:
                    screen_res = await asyncio.wait_for(
                        asyncio.to_thread(sift_svc.screen, strategy=strategy, market=market, max_results=max_results),
                        timeout=120.0,
                    )
                except asyncio.TimeoutError:
                    logger.warning("[Screening] AlphaSift screen timed out after 120s, skipping")
                    screen_res = {}

                # AlphaSift screen() 返回 candidates 字段，兼容 items 旧别名，避免候选池永远为空
                items = screen_res.get("candidates") or screen_res.get("items") or []
                pool_source = "alphasift" if items else "none"

                # --- 核心兜底逻辑：如果 AlphaSift 超时或未能选出底层票，迅速切回行情源直接拉取全市场活跃标的 ---
                if not items:
                    logger.warning("[Screening] AlphaSift candidates is empty, falling back to DataFetcherManager.get_hot_stocks")
                    try:
                        from data_provider.base import DataFetcherManager
                        fallback_fetcher = DataFetcherManager()
                        hot_stocks = await asyncio.wait_for(asyncio.to_thread(fallback_fetcher.get_hot_stocks, 150), timeout=20.0)
                        if hot_stocks:
                            items = hot_stocks
                            pool_source = "hot_stocks"
                            logger.info(f"[Screening] Fallback success, loaded {len(items)} hot stocks")
                    except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                        logger.warning(f"[Screening] Fallback fetch failed: {e}")
                data_context["source"] = pool_source

                # 用户价格条件前置过滤：有实时价格数据的候选直接筛掉，避免浪费 LLM 额度
                if items and (price_min is not None or price_max is not None):
                    items, dropped_by_price = self._prefilter_pool_by_price(items, price_min, price_max)
                    if dropped_by_price:
                        logger.info(f"[Screening] Price pre-filter dropped {dropped_by_price} candidates")

                filtered_items = []

                if items:
                    self.task_queue.update_task_progress(task_id, 8, f"基础池 {len(items)} 只就绪，正在进行 K线拉取与 Quant Engine 指标计算...")
                    await db.screening_tasks.update_one(
                        {"_id": task_id},
                        {"$set": {"message": f"基础池 {len(items)} 只就绪，正在进行 K线拉取与 Quant Engine 指标计算...", "updated_at": datetime.utcnow()}}
                    )

                    # 批量拉取与指标计算
                    valid_data_count = 0
                    passed_scores = []
                    for idx, item in enumerate(items):
                        code = item.get("code", "")
                        name = item.get("name", "")

                        # 同步拉取K线（放到线程池执行避免阻塞）
                        try:
                            df, _ = await asyncio.wait_for(
                                asyncio.to_thread(_fetch_daily_bars, code, 80),
                                timeout=10.0
                            )
                        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                            logger.warning(f"Fetch bar failed for {code}: {e}")
                            continue

                        is_passed, q_score, features, fail_reason = quant_engine.evaluate_stock(code, name, df)

                        if fail_reason not in ("FAIL_DATA_INCOMPLETE", "FAIL_DATA_ANOMALY"):
                            valid_data_count += 1
                        else:
                            logger.info(f"[QuantEngine] {code} {name} rejected due to data anomaly.")

                        if is_passed:
                            item["quant_score"] = q_score
                            item["quant_features"] = features
                            filtered_items.append(item)
                            passed_scores.append(q_score)
                        else:
                            logger.debug(f"[QuantEngine] {code} {name} rejected: {fail_reason}")

                        # 检查停止
                        if idx % 10 == 0 and await self._should_stop(db, task_id):
                            await self._mark_stopped(db, task_id)
                            return {"status": "stopped"}

                    # 按照 Quant Score 排序
                    filtered_items.sort(key=lambda x: x.get("quant_score", 0), reverse=True)

                    data_quality_pct = (valid_data_count / max(len(items), 1)) * 100
                    avg_score = sum(passed_scores) / max(len(passed_scores), 1) if passed_scores else 0
                    quality_msg = f"本次共扫描 {len(items)} 只活跃标的，其中 {valid_data_count} 只通过数据完整性与断层清洗（置信度: {data_quality_pct:.1f}%）。最终量化引擎严格选出 {len(filtered_items)} 只候选股票，平均量化得分 {avg_score:.1f} 分。"
                    base_data_str = f"【量化引擎双端严筛报告】\n{quality_msg}\n\n" + base_data_str

                    logger.info(quality_msg)

                    for idx, item in enumerate(filtered_items[:30]):
                        code = item.get("code", "")
                        name = item.get("name", "")
                        score = item.get("quant_score", 0)
                        features_str = " | ".join(item.get("quant_features", []))

                        base_data_str += f"{idx+1}. {code} {name} (量化引擎评分: {score:.1f}) [特征: {features_str}]\n"
                        if idx < 10:  # 前端只展示前 10 条
                            data_context["top_stocks"].append(
                                {"code": code, "name": name, "score": round(score, 1), "features": item.get("quant_features", [])}
                            )
                    data_context["stock_count"] = len(filtered_items)
                else:
                    base_data_str += "（当前未获取到有效的高分股票，请自行判断）\n"

                # ── 检查点：AlphaSift 股票获取完毕后立即检查停止指令 ──
                if await self._should_stop(db, task_id):
                    await self._mark_stopped(db, task_id)
                    logger.info(f"[Screening] Task {task_id} stopped after stock fetch")
                    return {"status": "stopped"}

                # 获取近期热点（带 30s 超时）
                base_data_str += "\n【当前市场核心概念与热点题材】\n"
                try:
                    hotspots_res = await asyncio.wait_for(
                        asyncio.to_thread(sift_svc.hotspots, top=5),
                        timeout=30.0,
                    )
                except asyncio.TimeoutError:
                    logger.warning("[Screening] AlphaSift hotspots timed out after 30s, skipping")
                    hotspots_res = {}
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
                try:
                    from data_provider.base import DataFetcherManager
                    fetcher = DataFetcherManager()
                    base_data_str += "\n【今日市场真实异动与宏观情绪全景快照】\n"

                    stats = await asyncio.wait_for(asyncio.to_thread(fetcher.get_market_stats, purpose="screening"), timeout=10.0)
                    if stats:
                        up_count = stats.get("up_count", 0)
                        down_count = stats.get("down_count", 0)
                        base_data_str += f"- 全市场情绪: 上涨 {up_count} 家 / 下跌 {down_count} 家\n"
                        market_snapshot["up_count"] = up_count
                        market_snapshot["down_count"] = down_count

                    indices = await asyncio.wait_for(asyncio.to_thread(fetcher.get_main_indices, "cn"), timeout=10.0)
                    if indices:
                        base_data_str += "- 核心指数表现: " + ", ".join([f"{idx_val.get('name', '')}({idx_val.get('change_percent', 0):.2f}%)" for idx_val in indices]) + "\n"
                        market_snapshot["indices"] = [
                            {
                                "name": idx_val.get("name", ""),
                                "change_percent": round(float(idx_val.get("change_percent", 0) or 0), 2),
                            }
                            for idx_val in indices
                        ]


                    sectors, _ = await asyncio.wait_for(asyncio.to_thread(fetcher.get_sector_rankings, 5), timeout=10.0)
                    if sectors:
                        base_data_str += "- 领涨行业板块: " + ", ".join([f"{s.get('name', '')}({s.get('change_percent', 0):.2f}%)" for s in sectors]) + "\n"

                    concepts, _ = await asyncio.wait_for(asyncio.to_thread(fetcher.get_concept_rankings, 5), timeout=10.0)
                    if concepts:
                        base_data_str += "- 领涨概念板块: " + ", ".join([f"{c.get('name', '')}({c.get('change_percent', 0):.2f}%)" for c in concepts]) + "\n"

                    hot_stocks = await asyncio.wait_for(asyncio.to_thread(fetcher.get_hot_stocks, 10), timeout=10.0)
                    if hot_stocks:
                        base_data_str += "- 热门异动个股Top10: " + ", ".join([f"{s.get('name', '')}({s.get('code', '')})" for s in hot_stocks]) + "\n"

                    limit_up = await asyncio.wait_for(asyncio.to_thread(fetcher.get_limit_up_pool), timeout=15.0)
                    if limit_up is not None and not limit_up.empty:
                        limit_up_list = limit_up.head(15).to_dict('records')
                        base_data_str += "- 强势涨停标的摘录: " + ", ".join([f"{s.get('名称', '')}({s.get('代码', '')})" for s in limit_up_list]) + "\n"
                        data_context["hotspot_count"] += len(limit_up_list)
                except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                    logger.warning(f"[Screening] Failed to fetch market snapshot: {e}")
                    base_data_str += "（当前暂无涨停异动数据快照）\n"

                # Inject weather context for all LLM steps if available
                weather_str = ""
                if weather:
                    weather_desc = weather.get("description", "")
                    weather_status = weather.get("status", "")
                    status_zh = {"sunny": "晴天", "cloudy": "多云", "rain": "雨天", "storm": "暴风雨"}.get(weather_status, "未知")
                    weather_str = (
                        f"【大盘宏观气象（最高级别风控因子）】\n"
                        f"当前大盘处于「{status_zh}」状态，具体描述为：{weather_desc}。\n"
                        f"（注：若为恶劣天气，请严格提升防守指标权重，剔除高波幅激进标的；若为良好天气，可适度放宽成长股估值容忍度）\n\n"
                    )

                # 注入用户自定义股价筛选条件（最高优先级硬约束，硬过滤兜底在聚合阶段执行）
                price_condition_str = ""
                if price_min is not None or price_max is not None:
                    price_parts = []
                    if price_min is not None:
                        price_parts.append(f"不低于 {price_min:g} 元")
                    if price_max is not None:
                        price_parts.append(f"不高于 {price_max:g} 元")
                    price_condition_str = (
                        "【用户自定义股价筛选条件（最高优先级硬约束）】\n"
                        f"本次筛选必须只保留最新股价{'、'.join(price_parts)}的股票（以最新实时股价为准，单位：元）。\n"
                        "任何超出该价格区间的股票一律剔除，不得以任何理由放宽，也不得为凑数回退到区间外标的。\n\n"
                    )

                # 注入用户自定义筛选指令（最高优先级硬约束，自由文本；如方向指定、行业/市值/题材约束等）
                custom_instructions_str = ""
                if custom_instructions and custom_instructions.strip():
                    custom_instructions_str = (
                        "【用户自定义筛选指令（最高优先级硬约束，其余规则不得与之冲突）】\n"
                        f"{custom_instructions.strip()}\n"
                        "若指令中指定了筛选方向（妖股/稳步上涨/T+0/自定义），本次筛选必须严格按该方向执行；"
                        "若指令包含行业、市值、题材、财务等硬性条件，一律作为一票否决或强制保留条件处理。\n\n"
                    )

                conversation_history = (
                    f"【系统前置注入的实时客观数据底座】\n"
                    f"请务必基于以下真实市场数据进行分析和筛选，严禁凭空捏造股票：\n"
                    f"{custom_instructions_str}"
                    f"{price_condition_str}"
                    f"{weather_str}"
                    f"{base_data_str}\n\n"
                )
                data_context["status"] = "success"

                success_msg = f"✅ 已采集 {data_context['stock_count']} 只量化标的、{data_context['hotspot_count']} 个热点题材"
                self.task_queue.update_task_progress(task_id, 8, success_msg)
                await db.screening_tasks.update_one(
                    {"_id": task_id},
                    {"$set": {
                        "message": success_msg,
                        "data_context": data_context,
                        "weather": weather,
                        "market_snapshot": market_snapshot,
                        "updated_at": datetime.utcnow(),
                    }}
                )
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                err_msg = str(e)
                logger.warning(f"[Screening] Failed to fetch base AlphaSift data: {err_msg}")
                data_context["status"] = "error"
                data_context["error"] = err_msg
                self.task_queue.update_task_progress(task_id, 8, "⚠️ 采集量化数据失败，已降级执行")
                await db.screening_tasks.update_one(
                    {"_id": task_id},
                    {"$set": {
                        "message": "⚠️ 采集数据异常，已降级执行",
                        "data_context": data_context,
                        "weather": weather,
                        "market_snapshot": market_snapshot,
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
                    await self._mark_stopped(db, task_id)
                    logger.info(f"[Screening] Task {task_id} stopped at prompt {i+1}")
                    return {"status": "stopped"}
                elif control == "skip":
                    await db.screening_tasks.update_one({"_id": task_id}, {"$set": {"control_flag": None}})
                    self.task_queue.update_task_progress(task_id, 10 + int(70 * (i / len(prompts))), f"已跳过: {prompt['name']}")
                    continue
                elif control == "paused":
                    self.task_queue.update_task_progress(task_id, 10 + int(70 * (i / len(prompts))), "任务已暂停，等待继续...")
                    while True:
                        await asyncio.sleep(2)
                        ct = await db.screening_tasks.find_one({"_id": task_id})
                        if not ct:
                            break
                        # 恢复（status 变回 processing/completed）或收到 skip/stop 指令均可退出
                        if ct.get("status") != "paused" or ct.get("control_flag") in ("skip", "stop"):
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
                    "你是一个专业的量化选股 AI 分析师。\n"
                    "请严格按照用户指令执行，直接输出符合条件的股票代码和简要理由，不要废话。\n"
                    "【量化风控与多样性约束】：\n"
                    "1. 你必须首先分析【全市场情绪】（涨跌家数比、指数表现）。若市场情绪冰点（跌多涨少），请优先寻找抗风险标的或逆势妖股；若情绪火热，可挖掘高弹性进攻标的。\n"
                    "2. 严禁无脑推荐贵州茅台、宁德时代、比亚迪等大盘白马股，除非它们完美契合本轮极度严苛的量化筛选条件！你需要发散思维，挖掘细分行业龙头、中盘股或高弹性标的。\n"
                    "3. 在给出的理由中，必须详细说明该股票是如何严格满足用户条件，并结合今日真实热点、涨停或大盘情绪来说明其【动量逻辑】。\n"
                    "4. 【极限指令】：即使大盘环境恶劣或用户设定的过滤条件过于苛刻，你也**严禁交白卷或回复没有符合条件的股票**！你必须从全A股数据底座中，挑选出【今日最佳买入（TOP 1）】的个股，并可辅以 1-2 只备选！并在理由中指出这是绝对最优解。\n"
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

                # Solidify: Add retry mechanism for LLM network jitters
                max_retries = 3
                for attempt in range(max_retries):
                    try:
                        chat_task = asyncio.create_task(llm_manager.chat(
                            messages=messages,
                            model=model_type,
                            temperature=0.7,
                        ))
                        # Poll for cancellation every second with a hard timeout of 180 seconds
                        poll_start = time.time()
                        while not chat_task.done():
                            if await self._should_stop(db, task_id):
                                chat_task.cancel()
                                await self._mark_stopped(db, task_id)
                                logger.info(f"[Screening] Task {task_id} stopped during Step {i+1} LLM call")
                                return {"status": "stopped"}
                            if time.time() - poll_start > 180:
                                chat_task.cancel()
                                raise TimeoutError("LLM Provider Timeout (180s)")
                            await asyncio.sleep(1.0)

                        response_text = chat_task.result()
                        error_msg = None
                        break  # success
                    except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                        error_msg = str(e)
                        logger.warning(f"[Screening] Step {i+1} LLM call failed (attempt {attempt+1}/{max_retries}): {e}")

                        # Stop retrying on permanent auth errors
                        err_lower = error_msg.lower()
                        if any(kw in err_lower for kw in ("401", "unauthorized", "403", "forbidden", "missing credentials", "api key")):
                            break

                        if attempt < max_retries - 1:
                            await asyncio.sleep(2 ** attempt) # Exponential backoff

                if error_msg:
                    logger.error(f"[Screening] Step {i+1} LLM call totally failed after {max_retries} attempts: {error_msg}")
                    err_lower = error_msg.lower()

                    if "403" in err_lower or "forbidden" in err_lower:
                        raise ValueError(
                            f"模型服务商拒绝访问 (403 Forbidden)。您的 API Key 已被服务商拒绝，通常是因为：\n"
                            f"1. 账户余额不足；\n"
                            f"2. API Key 已失效或被封禁；\n"
                            f"3. 触发了服务商风控限制。\n"
                            f"请登录服务商后台核实。\n原始错误：{error_msg}"
                        )
                    elif "401" in err_lower or "unauthorized" in err_lower:
                        raise ValueError(
                            f"API Key 认证失败 (401 Unauthorized)。请前往【设置】检查 API Key 是否填写完全正确。\n原始错误：{error_msg}"
                        )
                    elif any(kw in err_lower for kw in (
                        "missing credentials", "no available", "no model",
                        "not configured", "api key", "apikey"
                    )):
                        raise ValueError(
                            f"AI 模型凭证未配置。请前往【设置 → 模型配置】中配置有效的 API Key "
                            f"（支持 DeepSeek / Gemini / Qwen / OpenAI 等）后重试。\n原始错误：{error_msg}"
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

            final_stocks = await self._aggregate_results(
                all_results,
                model_type,
                weather,
                db=db,
                task_id=task_id,
                price_min=price_min,
                price_max=price_max,
                custom_instructions=custom_instructions,
            )

            # ── 关键修复：所有 LLM 步骤都失败时（余额不足 / Key 失效 / 服务商拒绝），
            #    不应静默标 completed，否则用户会看到「没报错但没结果」的困惑。
            #    这里直接标 failed 并给友好错误消息。
            all_steps_failed = bool(all_results) and all(
                r.get("status") == "error" for r in all_results
            )
            if all_steps_failed:
                friendly_error, friendly_message = describe_all_steps_failure(all_results)
                logger.error(
                    f"[Screening] Task {task_id} all {len(all_results)} steps failed; marking task as failed. "
                    f"first_error={all_results[0].get('error') if all_results else None}"
                )
                fail_payload = {
                    "status": "failed",
                    "completed_at": datetime.utcnow(),
                    "final_stocks": [],
                    "result": friendly_error,
                    "message": friendly_message,
                    "direction": direction,
                }
                await db.screening_tasks.update_one({"_id": task_id}, {"$set": fail_payload})
                self.task_queue.update_task_progress(task_id, 100, friendly_message)
                return fail_payload

            self.task_queue.update_task_progress(task_id, 100, f"筛选完成，精选出 {len(final_stocks)} 只标的")

            # 完成时若仍无法确定方向，尝试从聚合输出『本次锁定方向：A/B/C/D』识别
            resolved_direction = resolve_screening_direction(
                direction,
                custom_instructions,
                [r.get("response", "") for r in all_results],
            )
            result_payload = {
                "status": "completed",
                "completed_at": datetime.utcnow(),
                "final_stocks": final_stocks,
                "result": f"筛选完成，共提取出 {len(final_stocks)} 只有效标的",
                "message": f"筛选完成，精选出 {len(final_stocks)} 只标的",
                "direction": resolved_direction,
            }
            await db.screening_tasks.update_one({"_id": task_id}, {"$set": result_payload})
            return result_payload

        except Exception as e:
            logger.error(f"[Screening] Pipeline error for task {task_id}: {e}")
            friendly_error, friendly_message = describe_screening_failure(e)
            try:
                await db.screening_tasks.update_one(
                    {"_id": task_id},
                    {"$set": {"status": "failed", "error": friendly_error, "message": friendly_message, "completed_at": datetime.utcnow()}},
                )
            except Exception as db_err:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                logger.error(f"[Screening] Failed to update task status in DB: {db_err}")
            raise
        finally:
            # 恢复环境变量，避免污染其他任务
            self._restore_env_keys(_env_backup)
            client.close()

    # ──────────────────────────────────────────────
    # 麻雀战法确定性筛选（不依赖 LLM / 提示词）
    # ──────────────────────────────────────────────

    async def _run_sparrow_screening_async(
        self,
        task_id: str,
        db,
        loop: asyncio.AbstractEventLoop = None,
        weather: Optional[Dict[str, str]] = None,
        price_min: Optional[float] = None,
        price_max: Optional[float] = None,
        custom_instructions: Optional[str] = None,
    ) -> Dict[str, Any]:
        """麻雀战法：大盘定仓 + 候选池逐票打分 + 操盘卡输出。

        与主流水线不同，本路径完全确定性执行（无 LLM 调用），
        可直接产出可复现的尾盘低吸候选，并落到 final_stocks 供个股栏「今日推荐」消费。
        """
        from data_provider.base import DataFetcherManager
        from src.services.sparrow_service import (
            build_sparrow_final_stocks,
            fetch_market_regime,
            fetch_stock_evaluation,
        )

        try:
            await db.screening_tasks.update_one(
                {"_id": task_id},
                {"$set": {"message": "麻雀战法：正在采集候选池与大盘环境...", "updated_at": datetime.utcnow()}},
            )
            self.task_queue.update_task_progress(task_id, 10, "麻雀战法：采集候选池...")

            # ── 候选池：AlphaSift 量化池优先，行情源活跃股兜底 ──
            pool: List[Dict[str, Any]] = []
            pool_source = "none"
            try:
                from src.config import Config
                from src.services.alphasift_service import AlphaSiftService

                temp_config = Config()
                temp_config.alphasift_enabled = True
                sift_svc = AlphaSiftService(temp_config)
                screen_res = await asyncio.wait_for(
                    asyncio.to_thread(
                        sift_svc.screen,
                        strategy=getattr(temp_config, "alphasift_default_strategy", "dual_low"),
                        market=getattr(temp_config, "alphasift_default_market", "cn"),
                        max_results=100,
                    ),
                    timeout=120.0,
                )
                pool = screen_res.get("candidates") or screen_res.get("items") or []
                pool_source = "alphasift" if pool else "none"
            except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                logger.warning(f"[Sparrow] AlphaSift pool failed: {exc}")

            if not pool:
                try:
                    fallback_fetcher = DataFetcherManager()
                    hot_stocks = await asyncio.wait_for(
                        asyncio.to_thread(fallback_fetcher.get_hot_stocks, 150),
                        timeout=20.0,
                    )
                    if hot_stocks:
                        pool = hot_stocks
                        pool_source = "hot_stocks"
                except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                    logger.warning(f"[Sparrow] Hot-stocks fallback failed: {exc}")

            if not pool:
                try:
                    fallback_fetcher = DataFetcherManager()
                    limit_up = await asyncio.wait_for(
                        asyncio.to_thread(fallback_fetcher.get_limit_up_pool),
                        timeout=20.0,
                    )
                    if limit_up is not None and not limit_up.empty:
                        records = limit_up.to_dict('records')
                        pool = []
                        for r in records:
                            pool.append({
                                "code": r.get("代码"),
                                "name": r.get("名称"),
                                "price": r.get("最新价", 0)
                            })
                        pool_source = "limit_up"
                except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                    logger.warning(f"[Sparrow] Limit-up fallback failed: {exc}")
                    
            if not pool:
                try:
                    import akshare as ak
                    df = await asyncio.to_thread(ak.stock_zh_a_spot_em)
                    if not df.empty:
                        df = df.sort_values(by="成交额", ascending=False).head(200)
                        records = df.to_dict('records')
                        pool = []
                        for r in records:
                            pool.append({
                                "code": r.get("代码"),
                                "name": r.get("名称"),
                                "price": r.get("最新价", 0)
                            })
                        pool_source = "akshare_spot"
                except Exception as exc:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                    logger.warning(f"[Sparrow] AKShare spot fallback failed: {exc}")

            if not pool:
                raise ValueError("麻雀战法筛选未获取到任何候选股票，请稍后重试")

            # 价格前置过滤
            if price_min is not None or price_max is not None:
                pool, dropped_by_price = self._prefilter_pool_by_price(pool, price_min, price_max)
                if dropped_by_price:
                    logger.info(f"[Sparrow] Price pre-filter dropped {dropped_by_price} candidates")

            await db.screening_tasks.update_one(
                {"_id": task_id},
                {"$set": {"message": f"麻雀战法：候选池 {len(pool)} 只，正在判定大盘环境...", "updated_at": datetime.utcnow()}},
            )
            self.task_queue.update_task_progress(task_id, 20, f"麻雀战法：候选池 {len(pool)} 只，判定大盘环境...")

            if await self._should_stop(db, task_id):
                await self._mark_stopped(db, task_id)
                return {"status": "stopped"}

            # ── 大盘定仓 ──
            fetcher = DataFetcherManager()
            regime_info = await asyncio.to_thread(fetch_market_regime, fetcher)
            regime = regime_info.get("regime", "weak")
            logger.info(f"[Sparrow] market regime: {regime} ({regime_info.get('basis')})")

            if regime == "bad":
                # 极差普跌 → 空仓观望：完成任务但不产出候选
                result_payload = {
                    "status": "completed",
                    "completed_at": datetime.utcnow(),
                    "final_stocks": [],
                    "result": f"麻雀战法：{regime_info.get('label')}，空仓观望，不强行交易",
                    "message": f"麻雀战法：{regime_info.get('label')}，空仓观望",
                    "direction": "sparrow",
                    "strategy": "sparrow_playbook",
                    "strategy_name": "麻雀战法",
                    "market_regime": regime_info,
                    "pool_source": pool_source,
                }
                await db.screening_tasks.update_one({"_id": task_id}, {"$set": result_payload})
                return result_payload

            # ── 逐票评估（并发限流）──
            await db.screening_tasks.update_one(
                {"_id": task_id},
                {"$set": {"message": f"麻雀战法：{regime_info.get('label')}，正在逐票打分 {len(pool)} 只...", "updated_at": datetime.utcnow()}},
            )
            self.task_queue.update_task_progress(task_id, 40, f"麻雀战法：{regime_info.get('label')}，逐票打分中...")

            sem = asyncio.Semaphore(QUOTE_FETCH_CONCURRENCY)

            async def _evaluate(item: Dict[str, Any]) -> Optional[Dict[str, Any]]:
                code = str(item.get("code", "")).strip()
                if not code:
                    return None
                async with sem:
                    return await asyncio.to_thread(
                        fetch_stock_evaluation,
                        fetcher,
                        code,
                        regime=regime,
                        history_days=60,
                    )

            evaluations = await asyncio.gather(*(_evaluate(item) for item in pool))
            evaluations = [e for e in evaluations if e]

            if await self._should_stop(db, task_id):
                await self._mark_stopped(db, task_id)
                return {"status": "stopped"}

            # ── 排序与操盘卡输出（契约转换见 sparrow_service.build_sparrow_final_stocks）──
            final_stocks = build_sparrow_final_stocks(evaluations, top_n=10)

            result_payload = {
                "status": "completed",
                "completed_at": datetime.utcnow(),
                "final_stocks": final_stocks,
                "result": f"麻雀战法筛选完成，共精选 {len(final_stocks)} 只尾盘低吸候选",
                "message": f"麻雀战法：{regime_info.get('label')}，精选 {len(final_stocks)} 只候选",
                "direction": "sparrow",
                "strategy": "sparrow_playbook",
                "strategy_name": "麻雀战法",
                "market_regime": regime_info,
                "pool_source": pool_source,
                "custom_instructions": custom_instructions,
            }
            await db.screening_tasks.update_one({"_id": task_id}, {"$set": result_payload})
            return result_payload

        except Exception as exc:
            logger.error(f"[Sparrow] Pipeline error for task {task_id}: {exc}")
            try:
                await db.screening_tasks.update_one(
                    {"_id": task_id},
                    {"$set": {"status": "failed", "error": str(exc), "message": "麻雀战法筛选失败", "completed_at": datetime.utcnow()}},
                )
            except Exception as db_err:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                logger.error(f"[Sparrow] Failed to update task status in DB: {db_err}")
            raise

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

    async def _should_stop(self, db, task_id: str) -> bool:
        """快速检查是否收到停止指令（用于长时间操作中的中断点）"""
        try:
            control = await self._check_control_flag(db, task_id)
            return control == "stop"
        except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.debug("披露检查失败（按 False 处理）")
            return False

    async def _mark_stopped(self, db, task_id: str) -> None:
        """将任务标记为已停止（stopped 状态，前端 SSE 可正常结束）"""
        await db.screening_tasks.update_one(
            {"_id": task_id},
            {"$set": {
                "status": "stopped",
                "control_flag": None,
                "error": "被用户手动停止",
                "message": "任务已停止",
                "completed_at": datetime.utcnow(),
            }}
        )

    @staticmethod
    def _prefilter_pool_by_price(
        items: List[Dict],
        price_min: Optional[float],
        price_max: Optional[float],
    ) -> tuple:
        """候选池价格前置过滤：仅剔除能确认价格且超出区间的标的，未知价格保留由量化引擎与聚合阶段兜底。

        Returns: (过滤后列表, 被剔除数量)
        """
        pre_filtered = []
        dropped = 0
        for item in items:
            raw_price = item.get("price")
            try:
                item_price = float(raw_price) if raw_price is not None else 0.0
            except (TypeError, ValueError):
                item_price = 0.0
            if item_price > 0:
                if price_min is not None and item_price < price_min:
                    dropped += 1
                    continue
                if price_max is not None and item_price > price_max:
                    dropped += 1
                    continue
            pre_filtered.append(item)
        return pre_filtered, dropped

    async def _aggregate_results(
        self,
        all_results: List[Dict],
        model_type: str,
        weather: Optional[Dict[str, str]] = None,
        db=None,
        task_id: str = "",
        price_min: Optional[float] = None,
        price_max: Optional[float] = None,
        custom_instructions: Optional[str] = None,
    ) -> List[Dict]:
        """聚合多维筛选结果，输出最终股票列表

        price_min/price_max：用户自定义股价筛选区间（元）。条件存在时：
        1. 注入聚合提示词作为硬约束；
        2. 最终以实时行情价格做硬过滤兜底（LLM 可能不严格遵守数字区间）。
        """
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
            "【极端重要原则与多样性约束】：\n"
            "1. 你必须结合【全市场情绪】（涨跌家数）与【气象防御系数】来决定最终名单的攻守属性，并在 reason 中明确指出量化逻辑。\n"
            "2. 你的选股清单必须具有行业分散性，不得出现同行业或高度相似的标的堆叠。\n"
            "3. 严禁无脑使用超级大盘白马股（如贵州茅台、宁德时代等）凑数。请重点挖掘真正具备爆发潜力的中小盘或题材股。\n"
            "4. 如果用户条件与今日真实量化风口严重背离，你可以主动指出风险并挑选“相对最优”的标的，但必须在 reason 中给出充分的逻辑自洽证明。\n"
            "5. 【红线铁律】：你的核心任务是从全A股的数据池中，打磨迭代出唯一一只【今日最佳入手买入（TOP 1）】的个股！该股票必须获得最高分（例如99分）及5星推荐，其 reason 必须开头注明【今日最佳买入】。你可在此基础上再精选 1-3 只作为备选。绝对不允许交白卷！\n"
            "注意：只返回 JSON，不要有任何 Markdown 标记或说明文字。"
        )

        if weather:
            weather_desc = weather.get("description", "")
            weather_status = weather.get("status", "")
            status_zh = {"sunny": "晴天", "cloudy": "多云", "rain": "雨天", "storm": "暴风雨"}.get(weather_status, "未知")
            agg_system += (
                f"\n\n【重要气象防御系数】：当前大盘处于「{status_zh}」状态，具体描述为：{weather_desc}。\n"
                "请将此宏观市场环境作为最高优先级的风控依据：\n"
                "- 若为恶劣天气（雨天/暴风雨），请提高抗风险指标权重，并在 advice 中强调防御属性。但**不要因此淘汰所有股票**，可以推荐防守型标的或逆市妖股。\n"
                "- 若为良好天气（晴天/多云），可适当放宽进攻型、成长型标的、爆涨猛股的容忍度，调高其最终 score。\n"
                "请确保最终的打分和 advice 切实反映出大盘天气的融合判断。"
            )

        if price_min is not None or price_max is not None:
            price_parts = []
            if price_min is not None:
                price_parts.append(f"不低于 {price_min:g} 元")
            if price_max is not None:
                price_parts.append(f"不高于 {price_max:g} 元")
            agg_system += (
                f"\n\n【用户自定义股价筛选条件（硬约束）】：本次最终名单必须只保留最新股价"
                f"{'、'.join(price_parts)}的股票，以最新实时股价为准；任何超出价格区间的标的一律剔除。"
            )

        if custom_instructions and custom_instructions.strip():
            agg_system += (
                "\n\n【用户自定义筛选指令（最高优先级硬约束，一票否决）】：\n"
                f"{custom_instructions.strip()}\n"
                "最终名单必须严格满足上述全部自定义条件；若包含方向指定（妖股/稳步上涨/T+0/自定义），"
                "名单构成与评分逻辑必须与该方向一致；存在冲突时以用户指令为准。"
            )

        agg_user_parts = ["以下是各维度筛选输出（请综合分析并生成详尽的量化报告数据）：\n"]
        for res in all_results:
            if res.get("response"):
                agg_user_parts.append(f"--- 维度：{res['prompt_name']} ---\n{res['response']}\n")
        agg_user = "\n".join(agg_user_parts)

        try:
            # Solidify: Retry mechanism for final aggregation to guarantee JSON format
            max_retries = 3
            final_response = ""
            for attempt in range(max_retries):
                try:
                    chat_task = asyncio.create_task(llm_manager.chat(
                        messages=[
                            {"role": "system", "content": agg_system},
                            {"role": "user", "content": agg_user},
                        ],
                        model=model_type,
                        temperature=0.4,
                    ))
                    # Poll for cancellation every second with a hard timeout of 180 seconds
                    poll_start = time.time()
                    while not chat_task.done():
                        if await self._should_stop(db, task_id):
                            chat_task.cancel()
                            await self._mark_stopped(db, task_id)
                            logger.info(f"[Screening] Task {task_id} stopped during aggregation LLM call")
                            return []
                        if time.time() - poll_start > 180:
                            chat_task.cancel()
                            raise TimeoutError("LLM Provider Timeout (180s)")
                        await asyncio.sleep(1.0)

                    final_response = chat_task.result()

                    parsed = _parse_llm_json_array(final_response)
                    if parsed is not None:
                        break

                    if attempt == max_retries - 1:
                        logger.error(f"[Screening] Aggregation failed to produce valid JSON after {max_retries} attempts.")
                        parsed = []
                    else:
                        logger.warning(f"[Screening] Aggregation output not valid JSON, retrying (attempt {attempt+1}/{max_retries})")
                except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                    logger.warning(f"[Screening] Aggregation LLM call failed (attempt {attempt+1}/{max_retries}): {e}")
                    if attempt == max_retries - 1:
                        parsed = []
                    else:
                        await asyncio.sleep(2 ** attempt)

            # 极限兜底：如果解析后依然是空数组，从 all_results 文本中强行正则抓取代码
            if not parsed:
                logger.warning("[Screening] Parsed JSON is empty, forcing regex fallback extraction.")
                fallback_codes = set()
                for res in all_results:
                    txt = res.get("response", "") or ""
                    fallback_codes.update(AGG_JSON_CODE_PATTERN.findall(txt))

                for code in list(fallback_codes)[:10]:
                    parsed.append({
                        "code": code,
                        "name": "",
                        "score": 70,
                        "stars": 3,
                        "reason": "大模型在严格模式下未输出有效筛选规范数据，此为系统基于量化过滤过程的底层硬兜底。请结合实际盘面谨慎判断。",
                        "short_term": "观察", "mid_term": "观察", "long_term": "观察",
                        "risk": "强制兜底推荐，注意大盘系统性风险", "advice": "建议控制仓位谨慎跟踪"
                    })

                # 连正则也抓不到代码时（极为罕见），用覆盖多行业的中小盘样本池硬兜底，
                # 直接携带名称与行业说明，避免依赖行情补名。
                if not parsed:
                    for code, name, _industry in FALLBACK_STOCK_CODES:
                        parsed.append({
                            "code": code,
                            "name": name,
                            "score": 70,
                            "stars": 3,
                            "reason": f"系统硬兜底（{_industry}）：大模型与量化过滤均未产出有效名单，此为兜底样本，请结合实际盘面谨慎判断。",
                            "short_term": "观察", "mid_term": "观察", "long_term": "观察",
                            "risk": "强制兜底推荐，注意大盘系统性风险", "advice": "建议控制仓位谨慎跟踪"
                        })

            result = await self._enrich_stock_details(parsed, price_min, price_max)

            # ── 价格硬过滤兜底（以实时行情/最近收盘价为准，保证用户条件被严格执行）──
            if price_min is not None or price_max is not None:
                filtered_result = []
                for s in result:
                    s_price = s.get("price") or 0.0
                    if s_price <= 0:
                        # 无法确认价格时，在设置价格条件的情况下不冒险保留
                        logger.warning(f"[Screening] Drop {s.get('code')} due to missing price under price filter")
                        continue
                    if price_min is not None and s_price < price_min:
                        continue
                    if price_max is not None and s_price > price_max:
                        continue
                    filtered_result.append(s)
                result = filtered_result

            # ── 结果质量加固：按代码去重（保留最高分）、按综合分降序、控制输出规模 ──
            deduped: Dict[str, Dict] = {}
            for s in result:
                s_code = str(s.get("code", ""))
                if not s_code:
                    continue
                existing = deduped.get(s_code)
                if existing is None or (s.get("score") or 0) > (existing.get("score") or 0):
                    deduped[s_code] = s
            sorted_result = sorted(deduped.values(), key=lambda s: s.get("score") or 0, reverse=True)

            # 行业分散化软约束：同一行业标识最多入选 MAX_PER_INDUSTRY 只（复用模块级常量）
            industry_counts: Dict[str, int] = {}
            diversified_result = []
            for s in sorted_result:
                # 从 reason 文本中提取行业标签：匹配模块级行业关键词，无法识别则归入 'unknown'
                reason_text = str(s.get("reason", ""))
                industry_tag = "unknown"
                for kw in INDUSTRY_KEYWORDS:
                    if kw in reason_text:
                        industry_tag = kw
                        break
                cnt = industry_counts.get(industry_tag, 0)
                if cnt < MAX_PER_INDUSTRY:
                    diversified_result.append(s)
                    industry_counts[industry_tag] = cnt + 1
                else:
                    logger.debug(f"[Screening] Diversity filter: skipped {s.get('code')} ({industry_tag} already has {cnt} stocks)")
            result = diversified_result[:30]

            for s in result:
                s["_diversity_tag"] = next(
                    (kw for kw in INDUSTRY_KEYWORDS if kw in str(s.get("reason", ""))), "unknown"
                ) if INDUSTRY_KEYWORDS else "unknown"

            return result
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.error(f"[Screening] Aggregation failed: {e}")
            return []

    async def _enrich_stock_details(
        self,
        parsed: List[Dict],
        price_min: Optional[float],
        price_max: Optional[float],
    ) -> List[Dict]:
        """并发增强解析后的股票明细：实时行情 / 真实名称 / 缺价兜底。

        1.2 打磨：由逐只串行获取改为按 code 去重后的并发批量获取（信号量限流），
        显著缩短多标的任务的聚合耗时；名称缺失时同样并发补全；设置了价格条件但
        行情缺价时回退日K最近收盘价，避免误剔除。
        """
        if not parsed:
            return []

        try:
            from src.services.daily_bar_fetch import (
                fetch_daily_bars as _fetch_daily_bars,
            )
            from src.services.daily_bar_fetch import (
                get_stock_name as _get_stock_name,
            )
            from src.services.kline_service import fetch_realtime_quote as _fetch_realtime_quote
        except ImportError:  # pragma: no cover - 运行环境始终可导入
            _fetch_realtime_quote = None
            _get_stock_name = None
            _fetch_daily_bars = None

        # 按 code 去重（保留首次出现顺序），避免同一 code 重复请求行情
        codes: List[str] = []
        seen: set = set()
        for item in parsed:
            if not isinstance(item, dict):
                continue
            code = str(item.get("code", "") or "").strip()
            if code and code not in seen:
                seen.add(code)
                codes.append(code)
        if not codes:
            return []

        semaphore = asyncio.Semaphore(QUOTE_FETCH_CONCURRENCY)

        async def _get_quote(code: str):
            if not _fetch_realtime_quote:
                return None
            try:
                async with semaphore:
                    return await asyncio.to_thread(_fetch_realtime_quote, code)
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                logger.warning("Failed to fetch quote for %s: %s", code, e)
                return None

        async def _get_name(code: str):
            if not _get_stock_name:
                return None
            try:
                async with semaphore:
                    return (await asyncio.to_thread(_get_stock_name, code)) or None
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                logger.warning("Failed to resolve stock name for %s: %s", code, e)
                return None

        async def _get_fallback_price(code: str):
            if not _fetch_daily_bars:
                return 0.0
            try:
                async with semaphore:
                    bars_df, _ = await asyncio.to_thread(_fetch_daily_bars, code, 5)
                if bars_df is not None and not bars_df.empty:
                    last_close = float(bars_df.iloc[-1]["close"])
                    return last_close if last_close > 0 else 0.0
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
                logger.warning("Failed to fetch fallback price for %s: %s", code, e)
            return 0.0

        # 并发拉取行情（失败降级为空行情，不影响其他标的）
        quotes: Dict[str, Any] = dict(
            zip(
                codes,
                await asyncio.gather(*[_get_quote(c) for c in codes]),
                strict=False,
            )
        )

        # 需要名称补全的 code（LLM 输出缺失或占位名）
        name_by_code: Dict[str, str] = {
            str(item.get("code", "") or "").strip(): str(item.get("name", "") or "").strip()
            for item in parsed
            if isinstance(item, dict) and str(item.get("code", "") or "").strip()
        }
        name_missing = [
            c for c in codes
            if not name_by_code.get(c) or name_by_code.get(c) in ("优选标的", "—", "-")
        ]
        resolved_names: Dict[str, Optional[str]] = dict(
            zip(
                name_missing,
                await asyncio.gather(*[_get_name(c) for c in name_missing]),
                strict=False,
            )
        )

        # 设置了价格条件且行情缺价时，回退日K最近收盘价
        price_fallback_codes = [
            c for c in codes
            if (price_min is not None or price_max is not None)
            and not (getattr(quotes.get(c), "price", None) or 0) > 0
        ]
        fallback_prices: Dict[str, float] = dict(
            zip(
                price_fallback_codes,
                await asyncio.gather(*[_get_fallback_price(c) for c in price_fallback_codes]),
                strict=False,
            )
        )

        result: List[Dict[str, Any]] = []
        for item in parsed:
            if not isinstance(item, dict):
                continue
            code = str(item.get("code", "") or "").strip()
            if not code:
                continue

            quote = quotes.get(code)
            try:
                price = float(getattr(quote, "price", 0.0) or 0.0)
            except (TypeError, ValueError):
                price = 0.0
            try:
                change_pct = float(getattr(quote, "change_pct", 0.0) or 0.0)
            except (TypeError, ValueError):
                change_pct = 0.0

            raw_name = name_by_code.get(code) or ""
            resolved_name = raw_name
            if not resolved_name or resolved_name in ("优选标的", "—", "-"):
                resolved_name = ""
                if quote and getattr(quote, "stock_name", None):
                    resolved_name = str(quote.stock_name).strip()
                if not resolved_name:
                    resolved_name = resolved_names.get(code) or ""
            if not resolved_name:
                resolved_name = raw_name

            if price <= 0:
                price = fallback_prices.get(code, 0.0) or 0.0

            result.append({
                "code": code,
                "name": resolved_name,
                "score": _safe_int(item.get("score"), 50),
                "stars": _safe_int(item.get("stars"), 3),
                "reason": str(item.get("reason", "")),
                "short_term": str(item.get("short_term", "暂无")),
                "mid_term": str(item.get("mid_term", "暂无")),
                "long_term": str(item.get("long_term", "暂无")),
                "risk": str(item.get("risk", "暂无")),
                "advice": str(item.get("advice", "暂无")),
                "price": price,
                "change_pct": change_pct,
            })
        return result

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
        except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第五批）
            logger.error(f"[Screening] Sync fallback mark-failed also failed: {e}")


def compute_screening_stats(docs: List[Dict], total_tasks: int) -> Dict[str, Any]:
    """从已评测筛选任务的投影文档计算绩效聚合统计（纯函数，便于单元测试）。

    Args:
        docs: 按 created_at 降序排列的投影文档列表，每项包含
              win_rate_1d/3d/5d、avg_return_1d/3d/5d、created_at、weather.status。
        total_tasks: 全部筛选任务总数。

    Returns:
        与前端绩效总览面板对应的聚合统计字典；无有效评测数据时返回 status=no_data。
    """
    evaluated = [d for d in docs if d.get("win_rate_3d") is not None]
    if not evaluated:
        return {
            "status": "no_data",
            "total_tasks": total_tasks,
            "evaluated_count": 0,
        }

    n = len(evaluated)

    def avg(key: str) -> float:
        vals = [d.get(key) for d in evaluated]
        vals = [v for v in vals if isinstance(v, (int, float))]
        if not vals:
            return 0.0
        return sum(vals) / len(vals)

    best = max(evaluated, key=lambda d: d.get("win_rate_3d") or -1)

    weather_buckets = []
    for status, label in (("sunny", "晴天"), ("cloudy", "多云"), ("rain", "雨天"), ("storm", "暴风雨")):
        tasks = [d for d in evaluated if (d.get("weather") or {}).get("status") == status]
        if not tasks:
            continue
        vals = [d.get("win_rate_3d") or 0 for d in tasks]
        weather_buckets.append({
            "status": status,
            "label": label,
            "count": len(tasks),
            "win3d": round(sum(vals) / len(vals), 1),
        })

    return {
        "status": "success",
        "total_tasks": total_tasks,
        "evaluated_count": n,
        "avg_win_rate_1d": round(avg("win_rate_1d"), 1),
        "avg_win_rate_3d": round(avg("win_rate_3d"), 1),
        "avg_win_rate_5d": round(avg("win_rate_5d"), 1),
        "avg_return_1d": round(avg("avg_return_1d"), 2),
        "avg_return_3d": round(avg("avg_return_3d"), 2),
        "avg_return_5d": round(avg("avg_return_5d"), 2),
        "best_task": {
            "win_rate_3d": round(best.get("win_rate_3d") or 0, 1),
            "created_at": best.get("created_at"),
        },
        "weather_buckets": weather_buckets,
        "recent_win_rate_3d": [round(d.get("win_rate_3d") or 0, 1) for d in evaluated[:10]],
    }
