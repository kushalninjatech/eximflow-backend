"""Budget store factory — `AI_BUDGET_STORE=redis | memory` (memory: development/test only)."""

from __future__ import annotations

from functools import lru_cache

from app.clients.budget.base import BudgetStore
from app.core.config import Settings, get_settings
from app.core.exceptions import ConfigError


def build_budget_store(settings: Settings) -> BudgetStore:
    match settings.ai_budget_store:
        case "redis":
            from app.clients.budget.redis import RedisBudgetStore
            from app.core.redis import get_redis

            return RedisBudgetStore(get_redis())
        case "memory" if settings.allows_fakes:
            from app.clients.budget.fake import MemoryBudgetStore

            return MemoryBudgetStore()
    raise ConfigError(f"Unsupported AI budget store: {settings.ai_budget_store!r}")


@lru_cache
def get_budget_store() -> BudgetStore:
    return build_budget_store(get_settings())
