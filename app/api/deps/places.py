"""#895 place picker provider."""

from __future__ import annotations

from functools import partial

from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps.base import DB
from app.repositories.places import search_custom_places
from app.repositories.reference import PortRepository
from app.services.place_search_service import PlaceSearchService


def get_place_search_service(db: AsyncSession = DB) -> PlaceSearchService:
    return PlaceSearchService(ports=PortRepository(db), custom=partial(search_custom_places, db))
