"""Which model families can be called (plan §7 "Two model families").

A real-model eval needs keys for the generator's family and for a second family, which supplies
second opinions and judges. Without both, the real-model suites are skipped and recorded "not
run", never passed. Families come from `tasks.yaml` (`family`, default: the provider); a family
counts when a provider that serves one of its models has an API key.

Jev answers decision fields only (ADR 0013): it is neither a generator nor a judge for the eval
suites, so it never counts as one of the two families.
"""

from __future__ import annotations

from collections.abc import Collection

from app.ai.evals.results import REQUIRED_FAMILIES
from app.ai.router.config import RouterConfig, get_router_config
from app.clients.llm.base import ProviderName
from app.core.config import Settings

NOT_EVAL_FAMILIES = frozenset({ProviderName.JEV.value})


def configured_providers(settings: Settings) -> frozenset[str]:
    """Providers with an API key, read from settings without building any SDK client."""
    keys = {
        ProviderName.ANTHROPIC.value: settings.anthropic_api_key,
        ProviderName.OPENAI.value: settings.openai_api_key,
        ProviderName.GOOGLE.value: settings.google_api_key,
        ProviderName.JEV.value: settings.jev_api_key,
    }
    return frozenset(
        name for name, key in keys.items() if key is not None and key.get_secret_value().strip()
    )


def families_with_keys(config: RouterConfig, providers: Collection[str]) -> frozenset[str]:
    """Families with at least one model whose provider is configured (Jev excluded)."""
    return frozenset(
        spec.model_family
        for spec in config.models.values()
        if spec.provider in providers and spec.model_family not in NOT_EVAL_FAMILIES
    )


def live_families(settings: Settings | None = None) -> frozenset[str]:
    """The families a real-model eval could call right now (`LLM_PROVIDER_MODE=live` keys)."""
    live = settings or Settings(llm_provider_mode="live")
    return families_with_keys(get_router_config(), configured_providers(live))


def real_models_allowed(families: Collection[str]) -> bool:
    return len(set(families)) >= REQUIRED_FAMILIES


def missing_families_reason(families: Collection[str]) -> str:
    have = ", ".join(sorted(families)) or "none"
    return f"real-model evals need API keys for {REQUIRED_FAMILIES} model families (have: {have})"
