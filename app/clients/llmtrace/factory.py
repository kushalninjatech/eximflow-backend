"""LLM tracer factory — `LLM_TRACING=none | langfuse`."""

from __future__ import annotations

from functools import lru_cache

from app.clients.llmtrace.base import LLMTracer, NoopTracer
from app.core.config import Settings, get_settings
from app.core.exceptions import ConfigError


def build_llm_tracer(settings: Settings) -> LLMTracer:
    match settings.llm_tracing:
        case "none":
            return NoopTracer()
        case "langfuse" if settings.langfuse_public_key and settings.langfuse_secret_key:
            from langfuse import Langfuse

            from app.clients.llmtrace.langfuse import LangfuseTracer

            client = Langfuse(
                public_key=settings.langfuse_public_key.get_secret_value(),
                secret_key=settings.langfuse_secret_key.get_secret_value(),
                base_url=settings.langfuse_base_url,
                environment=settings.app_env.value,
            )
            return LangfuseTracer(client, capture_content=settings.langfuse_capture_content)
    raise ConfigError(f"Unsupported or unconfigured LLM tracing: {settings.llm_tracing!r}")


@lru_cache
def get_llm_tracer() -> LLMTracer:
    return build_llm_tracer(get_settings())
