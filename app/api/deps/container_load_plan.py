"""#274 container load plan

Moved from `app/api/deps.py` by #799; unchanged."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB
from app.repositories.product import ProductDGRepository
from app.repositories.reference import ContainerTypeRepository
from app.repositories.shipment import ShipmentRepositories
from app.services.load_plan_service import LoadPlanService


def get_load_plan_service(db: AsyncSession = DB) -> LoadPlanService:
    return LoadPlanService(
        ShipmentRepositories.from_session(db), ProductDGRepository(db), ContainerTypeRepository(db)
    )
