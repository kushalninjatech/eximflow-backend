"""Read-only access to the global reference data. Returns schemas, never ORM rows."""

from __future__ import annotations

from dataclasses import dataclass

from app.core import copy
from app.core.exceptions import NotFoundError
from app.core.reference_constants import HsLevel, PortFunction, UnitKind
from app.core.text import ascii_fold
from app.models.reference import Port
from app.repositories.reference import (
    ContainerTypeRepository,
    CountryRepository,
    CurrencyRepository,
    HsRepository,
    ImdgClassRepository,
    IncotermRepository,
    PackageTypeRepository,
    PortRepository,
    TariffRepository,
    UnitRepository,
)
from app.schemas.pagination import Page
from app.schemas.reference import (
    ContainerTypeRead,
    CountryRead,
    CurrencyRead,
    HsEntryRead,
    ImdgClassRead,
    IncotermRead,
    PackageTypeRead,
    PortRead,
    TariffLineRead,
    UnitRead,
)
from app.validators.hs import format_hs_code


@dataclass(frozen=True)
class ReferenceRepositories:
    countries: CountryRepository
    currencies: CurrencyRepository
    ports: PortRepository
    incoterms: IncotermRepository
    units: UnitRepository
    package_types: PackageTypeRepository
    container_types: ContainerTypeRepository
    imdg_classes: ImdgClassRepository
    hs: HsRepository
    tariff: TariffRepository | None = None


def normalise_query(q: str | None) -> str | None:
    """Trim, collapse spaces and ASCII-fold a search string; None when nothing is left."""
    if q is None:
        return None
    folded = " ".join(ascii_fold(q).split())
    return folded or None


def _port(p: Port) -> PortRead:
    functions = [
        fn
        for fn, flag in (
            (PortFunction.SEAPORT, p.is_seaport),
            (PortFunction.RAIL, p.is_rail),
            (PortFunction.ROAD, p.is_road),
            (PortFunction.AIRPORT, p.is_airport),
            (PortFunction.ICD, p.is_icd),
        )
        if flag
    ]
    return PortRead(
        unlocode=p.unlocode,
        name=p.name,
        country_code=p.country_code,
        subdivision=p.subdivision,
        functions=functions,
        function_code=p.function_code,
        iata_code=p.iata_code,
        status=p.status,
        latitude=float(p.latitude) if p.latitude is not None else None,
        longitude=float(p.longitude) if p.longitude is not None else None,
        coordinates_source=p.coordinates_source,
        time_zone=p.time_zone,
    )


class ReferenceService:
    def __init__(self, repos: ReferenceRepositories) -> None:
        self._r = repos

    async def countries(self) -> list[CountryRead]:
        return [CountryRead.model_validate(c) for c in await self._r.countries.list_all()]

    async def currencies(self) -> list[CurrencyRead]:
        return [CurrencyRead.model_validate(c) for c in await self._r.currencies.list_all()]

    async def ports(
        self,
        *,
        q: str | None = None,
        country: str | None = None,
        function: PortFunction | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[PortRead]:
        rows, next_cursor = await self._r.ports.search(
            q=normalise_query(q),
            country=country.upper() if country else None,
            function=function,
            cursor=cursor,
            limit=limit,
        )
        return Page[PortRead](items=[_port(p) for p in rows], next_cursor=next_cursor)

    async def port(self, unlocode: str) -> PortRead:
        row = await self._r.ports.get_by_code(unlocode.upper())
        if row is None:
            raise NotFoundError(copy.REFERENCE["port_not_found"], context={"unlocode": unlocode})
        return _port(row)

    async def incoterms(self) -> list[IncotermRead]:
        return [IncotermRead.model_validate(i) for i in await self._r.incoterms.list_all()]

    async def units(self, kind: UnitKind | None = None) -> list[UnitRead]:
        return [UnitRead.model_validate(u) for u in await self._r.units.list_by_kind(kind)]

    async def package_types(self) -> list[PackageTypeRead]:
        rows = await self._r.package_types.list_all()
        return [PackageTypeRead.model_validate(p) for p in rows]

    async def container_types(self) -> list[ContainerTypeRead]:
        rows = await self._r.container_types.list_all()
        return [ContainerTypeRead.model_validate(c) for c in rows]

    async def imdg_classes(self) -> list[ImdgClassRead]:
        return [ImdgClassRead.model_validate(c) for c in await self._r.imdg_classes.list_all()]

    async def hs(
        self,
        *,
        q: str | None = None,
        level: HsLevel | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[HsEntryRead]:
        rows, next_cursor = await self._r.hs.search(
            q=normalise_query(q), level=level, cursor=cursor, limit=limit
        )
        return Page[HsEntryRead](
            items=[HsEntryRead.model_validate(r) for r in rows], next_cursor=next_cursor
        )

    async def tariff(
        self,
        country: str,
        *,
        q: str | None = None,
        cursor: str | None = None,
        limit: int | None = None,
    ) -> Page[TariffLineRead]:
        """National tariff lines of `country` (PRD-05): by code prefix (dots and spaces ignored)
        or by words of our description. Empty for a country whose lines aren't loaded."""
        if self._r.tariff is None:
            return Page[TariffLineRead](items=[], next_cursor=None)
        rows, next_cursor = await self._r.tariff.search(
            country=country.upper(), q=normalise_query(q), cursor=cursor, limit=limit
        )
        return Page[TariffLineRead](
            items=[
                TariffLineRead(
                    country=r.country,
                    code=r.code,
                    formatted=format_hs_code(r.code),
                    schedule=r.schedule,
                    hs6=r.hs6,
                    description=r.description,
                    unit=r.unit,
                    edition=r.edition,
                )
                for r in rows
            ],
            next_cursor=next_cursor,
        )
