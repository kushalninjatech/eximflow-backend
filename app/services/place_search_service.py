"""One place picker over UN/LOCODE locations and the workspace's own places (SHP-02, SET-10)."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from app.core.master_list_constants import PlaceKind
from app.core.place_constants import PlaceSource
from app.models.master_list import MasterListEntry
from app.repositories.reference import PortRepository
from app.schemas.places import PlaceRead
from app.services.reference_service import _port, normalise_query

CustomSearch = Callable[..., Awaitable[list[MasterListEntry]]]


class PlaceSearchService:
    def __init__(self, *, ports: PortRepository, custom: CustomSearch) -> None:
        self._ports = ports
        self._custom = custom

    async def search(self, *, q: str | None, country: str | None, limit: int) -> list[PlaceRead]:
        """Own places first (by code), then UN/LOCODE ports fill the remaining slots."""
        text = " ".join(q.split()) if q else None
        text = text or None
        code = country.upper() if country else None
        own = await self._custom(q=text, country=code, limit=limit)
        out = [
            PlaceRead(
                code=e.code,
                name=e.name,
                country_code=e.country_code or "",
                subdivision=e.subdivision,
                source=PlaceSource.CUSTOM,
                place_kind=PlaceKind(e.place_kind) if e.place_kind else None,
                functions=[],
                nearest_port=e.nearest_port,
            )
            for e in own
        ]
        remaining = limit - len(out)
        if remaining <= 0:
            return out
        ports, _ = await self._ports.search(
            q=normalise_query(text), country=code, function=None, cursor=None, limit=remaining
        )
        for p in ports:
            r = _port(p)
            out.append(
                PlaceRead(
                    code=r.unlocode,
                    name=r.name,
                    country_code=r.country_code,
                    subdivision=r.subdivision,
                    source=PlaceSource.UNLOCODE,
                    place_kind=None,
                    functions=r.functions,
                    nearest_port=None,
                )
            )
        return out
