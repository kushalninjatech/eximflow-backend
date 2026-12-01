"""Shared FastAPI dependencies — assemble services (service ← repositories ← db session).

Endpoints depend on services from here; they never construct repositories or touch the DB directly.
"""

from __future__ import annotations

from sqlalchemy import text

from app.clients.storage.factory import get_storage
from app.clients.vectors.factory import get_vector_store
from app.core.config import get_settings
from app.core.constants import DependencyName
from app.core.redis import get_redis
from app.db.session import engine
from app.services.health_service import HealthService


async def _ping_postgres() -> None:
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))


async def _ping_redis() -> None:
    await get_redis().ping()


def get_health_service() -> HealthService:
    settings = get_settings()
    return HealthService(
        {
            DependencyName.POSTGRES: _ping_postgres,
            DependencyName.REDIS: _ping_redis,
            DependencyName.VECTORS: get_vector_store().ping,
            DependencyName.STORAGE: get_storage().ping,
        },
        cell_id=settings.cell_id,
        timeout_s=settings.readiness_timeout_s,
    )
