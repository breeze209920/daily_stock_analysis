# -*- coding: utf-8 -*-
"""LiteLLM generation backend wrapper."""

from __future__ import annotations

from typing import Any, Callable, Dict, Optional, Tuple

from src.llm.generation_backend import (
    GenerationBackend,
    GenerationCapabilities,
    GenerationResult,
)


import hashlib
import time

_LLM_RESPONSE_CACHE = {}
CACHE_TTL_SECONDS = 3600 * 12  # 12 hours cache

LiteLLMCallable = Callable[..., Tuple[str, str, Dict[str, Any]]]


def _provider_from_model(model: str) -> str:
    if not model:
        return ""
    if "/" in model:
        return model.split("/", 1)[0]
    return "openai"


class LiteLLMGenerationBackend(GenerationBackend):
    """Thin adapter around the existing LiteLLM analyzer call path."""

    backend_id = "litellm"
    capabilities = GenerationCapabilities(
        supports_json=True,
        supports_tools=True,
        supports_stream=True,
        supports_vision=False,
        supports_health_check=False,
        supports_smoke_test=False,
    )

    def __init__(self, completion_callable: LiteLLMCallable):
        self._completion_callable = completion_callable

    def generate(
        self,
        prompt: str,
        generation_config: Dict[str, Any],
        *,
        system_prompt: Optional[str] = None,
        stream: bool = False,
        stream_progress_callback: Optional[Callable[[int], None]] = None,
        response_validator: Optional[Callable[[str], None]] = None,
        audit_context: Optional[Dict[str, Any]] = None,
    ) -> GenerationResult:
        cache_key = hashlib.md5(f"{prompt}_{system_prompt}_{generation_config.get('model')}".encode()).hexdigest()
        
        # Check cache if not streaming
        if not stream:
            now = time.time()
            if cache_key in _LLM_RESPONSE_CACHE:
                cached_data, timestamp = _LLM_RESPONSE_CACHE[cache_key]
                if now - timestamp < CACHE_TTL_SECONDS:
                    return cached_data
                    
        text, model, usage = self._completion_callable(
            prompt,
            generation_config,
            system_prompt=system_prompt,
            stream=stream,
            stream_progress_callback=stream_progress_callback,
            response_validator=response_validator,
            audit_context=audit_context,
        )
        provider = str((usage or {}).get("provider") or _provider_from_model(model))
        result = GenerationResult(
            text=text,
            model=model,
            provider=provider,
            backend=self.backend_id,
            usage=usage or {},
            raw=None,
            diagnostics={},
        )
        
        # Save to cache if not streaming
        if not stream:
            _LLM_RESPONSE_CACHE[cache_key] = (result, time.time())
            
        return result
