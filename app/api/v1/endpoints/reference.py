"""Global reference data: countries, currencies, ports, Incoterms, units, packages, containers,
IMDG classes and the HS structure.

Public and read-only (no auth yet); the same for every tenant, so responses are cacheable.
"""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Depends, Path, Query, Response

from app.api.deps import get_reference_service
from app.api.screens import screens
from app.core.pagination import DEFAULT_LIMIT, MAX_LIMIT
from app.core.reference_constants import HsLevel, PortFunction, UnitKind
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
from app.services.reference_service import ReferenceService

CACHE_CONTROL = "public, max-age=86400"


def public_cache(response: Response) -> None:
    """Reference data changes only with a reload; let browsers and CDNs keep it for a day.

    Set on success only: error responses are built by the exception handlers without it.
    """
    response.headers["Cache-Control"] = CACHE_CONTROL


router = APIRouter(prefix="/reference", tags=["reference"], dependencies=[Depends(public_cache)])

Service = Annotated[ReferenceService, Depends(get_reference_service)]
Cursor = Annotated[
    str | None, Query(max_length=512, description="Opaque cursor from `next_cursor`.")
]
Limit = Annotated[int, Query(ge=1, le=MAX_LIMIT)]
Search = Annotated[str | None, Query(max_length=100, description="Name or code to search for.")]


@router.get("/countries", response_model=list[CountryRead])
async def list_countries(service: Service) -> list[CountryRead]:
    return await service.countries()


@router.get("/currencies", response_model=list[CurrencyRead])
async def list_currencies(service: Service) -> list[CurrencyRead]:
    return await service.currencies()


@router.get("/ports", response_model=Page[PortRead])
async def list_ports(
    service: Service,
    q: Search = None,
    country: Annotated[
        str | None, Query(pattern=r"^[A-Za-z]{2}$", description="ISO 3166-1 alpha-2")
    ] = None,
    function: PortFunction | None = None,
    cursor: Cursor = None,
    limit: Limit = DEFAULT_LIMIT,
) -> Page[PortRead]:
    return await service.ports(q=q, country=country, function=function, cursor=cursor, limit=limit)


@router.get("/ports/{unlocode}", response_model=PortRead)
async def get_port(
    service: Service,
    unlocode: Annotated[str, Path(pattern=r"^[A-Za-z]{2}[A-Za-z2-9]{3}$")],
) -> PortRead:
    return await service.port(unlocode)


@router.get("/incoterms", response_model=list[IncotermRead])
async def list_incoterms(service: Service) -> list[IncotermRead]:
    return await service.incoterms()


@router.get("/units", response_model=list[UnitRead])
async def list_units(service: Service, kind: UnitKind | None = None) -> list[UnitRead]:
    return await service.units(kind)


@router.get("/package-types", response_model=list[PackageTypeRead])
async def list_package_types(service: Service) -> list[PackageTypeRead]:
    return await service.package_types()


@router.get("/container-types", response_model=list[ContainerTypeRead])
async def list_container_types(service: Service) -> list[ContainerTypeRead]:
    return await service.container_types()


@router.get("/imdg-classes", response_model=list[ImdgClassRead])
async def list_imdg_classes(service: Service) -> list[ImdgClassRead]:
    return await service.imdg_classes()


@router.get("/hs", response_model=Page[HsEntryRead], openapi_extra=screens("PRD-05"))
async def search_hs(
    service: Service,
    q: Search = None,
    level: HsLevel | None = None,
    cursor: Cursor = None,
    limit: Limit = DEFAULT_LIMIT,
) -> Page[HsEntryRead]:
    return await service.hs(q=q, level=level, cursor=cursor, limit=limit)


@router.get(
    "/tariff/{country}",
    response_model=Page[TariffLineRead],
    summary="National tariff lines of a country, by code or words",
    openapi_extra=screens("PRD-05"),
)
async def search_tariff(
    service: Service,
    country: Annotated[str, Path(pattern=r"^[A-Za-z]{2}$", description="ISO 3166-1 alpha-2")],
    q: Search = None,
    cursor: Cursor = None,
    limit: Limit = DEFAULT_LIMIT,
) -> Page[TariffLineRead]:
    """ITC-HS 8 for India first; other countries' lines are added as reference data (ADR 0084).
    `q` is a code prefix (dots and spaces are fine) or words of the description."""
    return await service.tariff(country, q=q, cursor=cursor, limit=limit)


# --- #338 languages (ADR 0419)
from pydantic import BaseModel  # noqa: E402

from app.core import copy  # noqa: E402
from app.core.localization import api_languages  # noqa: E402
from app.services.compose.labels import available_languages as document_languages  # noqa: E402


class SupportedLanguageRead(BaseModel):
    code: str
    # In the request's language (the language picker shows it).
    name: str
    # API messages (errors, notifications) come in this language.
    api: bool
    # Generated documents can be printed in this language.
    documents: bool


@router.get(
    "/languages",
    response_model=list[SupportedLanguageRead],
    summary="Languages EximFlow speaks: API messages and generated documents",
)
async def list_supported_languages(response: Response) -> list[SupportedLanguageRead]:
    """English first. A member's profile language (`PATCH /me`) picks the API language; without
    one, `Accept-Language` does."""
    response.headers["Vary"] = "Accept-Language"
    api = api_languages()
    documents = document_languages()
    codes = [*api, *(code for code in documents if code not in api)]
    return [
        SupportedLanguageRead(
            code=code,
            name=copy.LANGUAGE_NAMES.get(code, code),
            api=code in api,
            documents=code in documents,
        )
        for code in codes
    ]


# --- end #338


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 20
