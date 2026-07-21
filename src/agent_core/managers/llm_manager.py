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
        
        # 将 messages 转换为 prompt
        # 简单处理：如果是 list，提取最后一个 user 的 content
        # 或者直接合并
        prompt = ""
        system_prompt = ""
        for m in messages:
            if m.get("role") == "system":
                system_prompt += m.get("content", "") + "\n"
            else:
                prompt += f"{m.get('role', 'user')}: {m.get('content', '')}\n"

        target_model = model or self._config.model_name
        generation_config = {
            "model": target_model,
            "temperature": temperature or self._config.temperature,
            "max_tokens": max_tokens or self._config.max_tokens,
            **kwargs
        }

        async with self._semaphore:
            # DSA backend 是同步的
            def sync_generate() -> GenerationResult:
                return self._backend.generate(
                    prompt=prompt.strip(),
                    system_prompt=system_prompt.strip() if system_prompt else None,
                    generation_config=generation_config
                )
            
            try:
                result = await asyncio.to_thread(sync_generate)
                
                # 统计
                if result.usage:
                    self._total_prompt_tokens += result.usage.get("prompt_tokens", 0)
                    self._total_completion_tokens += result.usage.get("completion_tokens", 0)

                return result.text
            except Exception as e:
                self.logger.error(f"DSA LLM Generation failed: {e}")
                return ""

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
