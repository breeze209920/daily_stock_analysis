"""
LLM 管理器 (Integrated with DSA src.llm)

负责:
- 多 Provider 支持 (通过 DSA src.llm 路由)
- 并发控制
- Token 统计
"""

import asyncio
import logging
from typing import Any, Dict, List, Optional

from src.agent_core.base import BaseManager
from src.agent_core.settings import settings
from src.llm.litellm_backend import LiteLLMGenerationBackend

logger = logging.getLogger(__name__)  # 审计 H3 第七批：降级留痕


def _litellm_completion(*args, **kwargs):
    """延迟导入 litellm：该 SDK 导入约 6s，而本模块在 API 启动时就会被实例化。"""
    import litellm

    return litellm.completion(*args, **kwargs)


# 「换模型、重试都不会成功」的错误特征：账户欠费 / 额度耗尽 / 鉴权失效。
# 触发后每个模型每次都以同样原因失败，继续 fallback 只会把失败日志与
# litellm 的脱敏正则、traceback 采集成倍放大（同步跑在事件循环里）。
_NON_RETRYABLE_ERROR_MARKERS = (
    "insufficient balance",
    "insufficient_quota",
    "insufficient_user_quota",
    "exceeded your current quota",
    "invalid api key",
    "incorrect api key",
    "authentication_error",
    "invalid_api_key",
    "billing_hard_limit_reached",
)


def is_non_retryable_llm_error(exc: BaseException) -> bool:
    """判断异常是否属于「重试/换模型都无意义」的欠费或鉴权错误。"""
    status = getattr(exc, "status_code", None)
    if status is None:
        status = getattr(getattr(exc, "response", None), "status_code", None)
    try:
        if int(status) in (401, 402, 403):
            return True
    except (TypeError, ValueError):
        pass

    text = f"{type(exc).__name__} {exc}".lower()
    return any(marker in text for marker in _NON_RETRYABLE_ERROR_MARKERS)


class LLMManager(BaseManager):
    def __init__(self):
        super().__init__()
        self._config = settings.llm
        self._semaphore: Optional[asyncio.Semaphore] = None
        self._total_prompt_tokens = 0
        self._total_completion_tokens = 0
        self._backend = LiteLLMGenerationBackend(completion_callable=_litellm_completion)

    async def initialize(self) -> None:
        if self._initialized:
            return
        self.logger.info("Initializing LLMManager (DSA src.llm bridged)")
        self._semaphore = asyncio.Semaphore(self._config.max_concurrent_requests)
        self._initialized = True

    async def shutdown(self) -> None:
        self._initialized = False

    async def health_check(self) -> bool:
        return self._initialized

    async def chat(
        self,
        messages: List[Dict[str, str]],
        model: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        **kwargs,
    ) -> str:
        self._ensure_initialized()

        target_model = model
        if not target_model or str(target_model).strip().lower() in ("default", "auto", ""):
            target_model = None

        if not target_model:
            try:
                from src.agent.litellm_route_resolution import resolve_agent_litellm_route
                from src.config import get_config

                c = get_config()
                route_res = resolve_agent_litellm_route(c)
                if route_res.available and route_res.primary_model:
                    target_model = route_res.primary_model
                    self.logger.info(f"[LLMManager] 动态路由解析到主模型: {target_model}")
                else:
                    # 尝试直接读取 config 的 litellm_model 字段（来自用户在WebUI保存的设置）
                    litellm_model = getattr(c, "litellm_model", None)
                    if litellm_model and str(litellm_model).strip():
                        target_model = str(litellm_model).strip()
                        self.logger.info(f"[LLMManager] 从系统配置读取主模型: {target_model}")
                    else:
                        target_model = self._config.model_name
                        self.logger.warning(f"[LLMManager] 动态路由不可用，回退到静态配置: {target_model}")
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第七批）
                self.logger.warning(f"[LLMManager] 动态路由解析异常 ({e})，回退到静态配置: {self._config.model_name}")
                target_model = self._config.model_name


        # litellm requires dashscope/ prefix for qwen models
        if target_model and target_model.startswith("qwen-") and not target_model.startswith("dashscope/"):
            target_model = f"dashscope/{target_model}"

        # litellm requires deepseek/ prefix for deepseek models if using deepseek provider
        if target_model and target_model.startswith("deepseek-") and not target_model.startswith("deepseek/"):
            target_model = f"deepseek/{target_model}"

        generation_config = {
            "model": target_model,
            "temperature": temperature or self._config.temperature,
            "max_tokens": max_tokens or self._config.max_tokens,
            **kwargs
        }

        # 尝试从配置中提取 api_key 和 api_base，避免全局环境变量污染带来的并发覆盖问题
        if "api_key" not in generation_config:
            try:
                from src.config import get_config
                c = get_config()
                llm_model_list = getattr(c, "llm_model_list", []) or []
                for model_info in llm_model_list:
                    params = model_info.get("litellm_params", {})
                    cfg_model = params.get("model") or ""
                    # 匹配完整模型名或去掉 provider 前缀后的模型名
                    if target_model and (cfg_model == target_model or target_model.endswith(f"/{cfg_model}") or cfg_model.endswith(f"/{target_model.split('/')[-1]}")):
                        if params.get("api_key"):
                            generation_config["api_key"] = params.get("api_key").strip()
                        if params.get("api_base"):
                            generation_config["api_base"] = params.get("api_base").strip()
                        break
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第七批）
                self.logger.debug(f"[LLMManager] 提取 API 凭证失败: {e}")

        async with self._semaphore:
            import litellm

            # 准备待选模型列表 (包含目标模型和所有可能的备用模型)
            fallback_models = []
            if target_model:
                fallback_models.append((target_model, generation_config.get("api_key"), generation_config.get("api_base")))

            try:
                from src.config import get_config
                c = get_config()
                llm_model_list = getattr(c, "llm_model_list", []) or []
                for model_info in llm_model_list:
                    params = model_info.get("litellm_params", {})
                    cfg_model = params.get("model") or ""

                    if cfg_model.startswith("qwen-") and not cfg_model.startswith("dashscope/"):
                        cfg_model = f"dashscope/{cfg_model}"
                    elif cfg_model.startswith("deepseek-") and not cfg_model.startswith("deepseek/"):
                        cfg_model = f"deepseek/{cfg_model}"

                    if cfg_model and cfg_model != target_model:
                        fallback_models.append((cfg_model, params.get("api_key"), params.get("api_base")))
            except Exception:  # noqa: BLE001 - 降级已留痕（审计 H3 第七批）
                pass

            if not fallback_models:
                fallback_models.append((target_model, generation_config.get("api_key"), generation_config.get("api_base")))

            last_error = None
            for fb_model, fb_key, fb_base in fallback_models:
                try:
                    current_config = generation_config.copy()
                    current_config["model"] = fb_model
                    if fb_key:
                        current_config["api_key"] = fb_key
                    if fb_base:
                        current_config["api_base"] = fb_base

                    response = await litellm.acompletion(
                        messages=messages,
                        **current_config
                    )

                    # 统计
                    if hasattr(response, "usage") and response.usage:
                        self._total_prompt_tokens += getattr(response.usage, "prompt_tokens", 0)
                        self._total_completion_tokens += getattr(response.usage, "completion_tokens", 0)

                    if last_error:
                        self.logger.info(f"[LLMManager] 成功通过备用模型 {fb_model} 完成请求")

                    return response.choices[0].message.content or ""
                except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第七批）
                    last_error = e
                    self.logger.warning(f"[LLMManager] 模型 {fb_model} 请求失败: {e}")
                    # 欠费/鉴权类错误对所有模型都一样，继续 fallback 纯属放大失败开销
                    if is_non_retryable_llm_error(e):
                        self.logger.error(
                            f"[LLMManager] 模型 {fb_model} 返回不可重试错误（欠费/鉴权/额度），"
                            "中止 fallback 链"
                        )
                        break
                    # 如果是致命错误，且还有备用模型，则继续尝试
                    continue

            self.logger.error(f"DSA LLM Generation failed completely after trying all fallbacks. Last error: {last_error}")
            raise last_error

    async def chat_with_tools(
        self,
        messages: List[Dict[str, str]],
        tools: Optional[List[Dict[str, Any]]] = None,
        model: Optional[str] = None,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        **kwargs,
    ) -> Dict[str, Any]:
        """
        原生支持 tool calling 的聊天接口。
        保留原始 messages 结构，并返回完整的 OpenAI 风格响应字典。
        """
        self._ensure_initialized()
        import litellm

        target_model = model
        if not target_model:
            try:
                from src.agent.litellm_route_resolution import resolve_agent_litellm_route
                from src.config import get_config

                c = get_config()
                route_res = resolve_agent_litellm_route(c)
                if route_res.available and route_res.primary_model:
                    target_model = route_res.primary_model
                else:
                    target_model = self._config.model_name
            except ImportError:
                target_model = self._config.model_name

        # litellm requires dashscope/ prefix for qwen models
        if target_model and target_model.startswith("qwen-") and not target_model.startswith("dashscope/"):
            target_model = f"dashscope/{target_model}"

        # litellm requires deepseek/ prefix for deepseek models if using deepseek provider
        if target_model and target_model.startswith("deepseek-") and not target_model.startswith("deepseek/"):
            target_model = f"deepseek/{target_model}"

        # 尝试从配置中提取 api_key 和 api_base
        if "api_key" not in kwargs:
            try:
                from src.config import get_config
                c = get_config()
                llm_model_list = getattr(c, "llm_model_list", []) or []
                for model_info in llm_model_list:
                    params = model_info.get("litellm_params", {})
                    cfg_model = params.get("model") or ""
                    # 匹配完整模型名或去掉 provider 前缀后的模型名
                    if target_model and (cfg_model == target_model or target_model.endswith(f"/{cfg_model}") or cfg_model.endswith(f"/{target_model.split('/')[-1]}")):
                        if params.get("api_key"):
                            kwargs["api_key"] = params.get("api_key").strip()
                        if params.get("api_base"):
                            kwargs["api_base"] = params.get("api_base").strip()
                        break
            except Exception as e:  # noqa: BLE001 - 降级已留痕（审计 H3 第七批）
                self.logger.debug(f"[LLMManager] 提取 API 凭证失败: {e}")

        async with self._semaphore:
            try:
                response = await asyncio.to_thread(
                    litellm.completion,
                    model=target_model,
                    messages=messages,
                    tools=tools,
                    temperature=temperature or self._config.temperature,
                    max_tokens=max_tokens or self._config.max_tokens,
                    **kwargs
                )

                # 更新 token 统计
                if hasattr(response, "usage") and response.usage:
                    self._total_prompt_tokens += getattr(response.usage, "prompt_tokens", 0)
                    self._total_completion_tokens += getattr(response.usage, "completion_tokens", 0)

                # 转换响应格式为标准字典
                message = response.choices[0].message

                tool_calls = []
                if hasattr(message, "tool_calls") and message.tool_calls:
                    for tc in message.tool_calls:
                        tool_calls.append({
                            "id": tc.id,
                            "type": "function",
                            "name": tc.function.name,
                            "arguments": tc.function.arguments if isinstance(tc.function.arguments, dict) else __import__('json').loads(tc.function.arguments)
                        })

                return {
                    "content": message.content or "",
                    "tool_calls": tool_calls,
                    "usage": dict(response.usage) if hasattr(response, "usage") else {}
                }

            except Exception as e:
                self.logger.error(f"DSA LLM Tool Generation failed: {e}")
                raise

    async def chat_stream(self, *args, **kwargs):
        raise NotImplementedError("chat_stream not supported in bridged mode")

    async def embedding(self, texts: List[str], model: Optional[str] = None) -> List[List[float]]:
        # DSA src.llm 没有专门的 embedding，回退到原生的 AsyncOpenAI
        from openai import AsyncOpenAI
        client = AsyncOpenAI(
            api_key=settings.llm.embedding_api_key.get_secret_value() if settings.llm.embedding_api_key else "ollama",
            base_url=settings.llm.embedding_api_base or "https://api.openai.com/v1"
        )
        async with self._semaphore:
            response = await client.embeddings.create(
                model=model or settings.llm.embedding_model,
                input=texts,
            )
        return [item.embedding for item in response.data]

llm_manager = LLMManager()
