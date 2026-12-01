"""LLM provider factory — one adapter per configured provider, per process (ADR 0004).

A provider without an API key is left out; the router treats its models as unavailable and falls
back. `LLM_PROVIDER_MODE=fake` (development/test only) registers a scripted fake under every
provider name.
"""

from __future__ import annotations

from functools import lru_cache

from app.clients.llm.base import LLMProvider, ProviderName
from app.core.config import Settings, get_settings
from app.core.exceptions import ConfigError


def build_llm_providers(settings: Settings) -> dict[str, LLMProvider]:
    match settings.llm_provider_mode:
        case "fake" if settings.allows_fakes:
            from app.clients.llm.fake import FakeLLMProvider

            return {p.value: FakeLLMProvider(provider_name=p.value) for p in ProviderName}
        case "live":
            return _live(settings)
    raise ConfigError(f"Unsupported LLM provider mode: {settings.llm_provider_mode!r}")


def _live(settings: Settings) -> dict[str, LLMProvider]:
    providers: dict[str, LLMProvider] = {}
    retries = settings.llm_max_sdk_retries
    if settings.anthropic_api_key:
        from app.clients.llm.anthropic import AnthropicProvider

        providers[ProviderName.ANTHROPIC] = AnthropicProvider.from_api_key(
            settings.anthropic_api_key.get_secret_value(), max_retries=retries
        )
    if settings.openai_api_key:
        from app.clients.llm.openai import OpenAIProvider

        providers[ProviderName.OPENAI] = OpenAIProvider.from_api_key(
            settings.openai_api_key.get_secret_value(), max_retries=retries
        )
    if settings.google_api_key:
        from app.clients.llm.google import GoogleProvider

        providers[ProviderName.GOOGLE] = GoogleProvider.from_api_key(
            settings.google_api_key.get_secret_value()
        )
    if settings.jev_api_key:
        from app.clients.llm.jev import JevProvider

        providers[ProviderName.JEV] = JevProvider.from_api_key(
            settings.jev_api_key.get_secret_value(), settings.jev_base_url
        )
    return providers


@lru_cache
def get_llm_providers() -> dict[str, LLMProvider]:
    return build_llm_providers(get_settings())


async def close_llm_providers() -> None:
    if get_llm_providers.cache_info().currsize:
        for provider in get_llm_providers().values():
            await provider.close()
        get_llm_providers.cache_clear()
