"""Shared FastAPI dependencies — assemble services (service ← repositories ← db session).

Endpoints depend on services from here; they never construct repositories or touch the DB directly.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

from fastapi import Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients.storage.factory import get_storage
from app.clients.vectors.factory import get_vector_store
from app.core.config import get_settings
from app.core.constants import DependencyName
from app.core.redis import get_redis
from app.db.session import engine, system_session
from app.repositories.reference import (
    ContainerTypeRepository,
    CountryRepository,
    CurrencyRepository,
    HsRepository,
    ImdgClassRepository,
    IncotermRepository,
    PackageTypeRepository,
    PortRepository,
    UnitRepository,
)
from app.services.health_service import HealthService
from app.services.reference_service import ReferenceRepositories, ReferenceService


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


async def get_reference_db() -> AsyncIterator[AsyncSession]:
    """A session with no tenant, for global reference data only (tenant tables return nothing)."""
    async with system_session() as session:
        yield session


def get_reference_service(db: AsyncSession = Depends(get_reference_db)) -> ReferenceService:
    return ReferenceService(
        ReferenceRepositories(
            countries=CountryRepository(db),
            currencies=CurrencyRepository(db),
            ports=PortRepository(db),
            incoterms=IncotermRepository(db),
            units=UnitRepository(db),
            package_types=PackageTypeRepository(db),
            container_types=ContainerTypeRepository(db),
            imdg_classes=ImdgClassRepository(db),
            hs=HsRepository(db),
        )
    )
