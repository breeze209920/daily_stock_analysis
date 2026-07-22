"""
LLM 管理器 (Integrated with DSA src.llm)

负责:
- 多 Provider 支持 (通过 DSA src.llm 路由)
- 并发控制
- Token 统计
"""

import asyncio
from typing import Optional, List, Dict, Any, AsyncGenerator
import logging

from src.agent_core.base import BaseManager
from src.agent_core.settings import settings

from src.llm.backend_registry import resolve_generation_backend_id
from src.llm.litellm_backend import LiteLLMGenerationBackend
from src.llm.generation_backend import GenerationResult

class LLMManager(BaseManager):
    def __init__(self):
        super().__init__()
        self._config = settings.llm
        self._semaphore: Optional[asyncio.Semaphore] = None
        self._total_prompt_tokens = 0
        self._total_completion_tokens = 0
        import litellm
        self._backend = LiteLLMGenerationBackend(completion_callable=litellm.completion)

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
        
        target_model = model or self._config.model_name
        generation_config = {
            "model": target_model,
            "temperature": temperature or self._config.temperature,
            "max_tokens": max_tokens or self._config.max_tokens,
            **kwargs
        }

        async with self._semaphore:
            try:
                import litellm
                response = await litellm.acompletion(
                    messages=messages,
                    **generation_config
                )
                
                # 统计
                if hasattr(response, "usage") and response.usage:
                    self._total_prompt_tokens += getattr(response.usage, "prompt_tokens", 0)
                    self._total_completion_tokens += getattr(response.usage, "completion_tokens", 0)

                return response.choices[0].message.content or ""
            except Exception as e:
                self.logger.error(f"DSA LLM Generation failed: {e}")
                return ""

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
        
        target_model = model or self._config.model_name
        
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
                return {"content": "", "tool_calls": [], "usage": {}}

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
