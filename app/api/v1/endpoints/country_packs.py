"""Country packs on the settings screen (SET-11; ADR 0105) — thin. Any member reads them; owners
and admins choose the destination packs."""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Depends, Path

from app.api.deps import get_country_pack_service, require
from app.api.screens import screens
from app.core.permissions import Permission
from app.schemas.country_pack import CountryPackDetail, CountryPackList, WorkspacePacksUpdate
from app.services.country_pack_service import CountryPackService

READ = [Depends(require(Permission.TENANT_READ))]
MANAGE = [Depends(require(Permission.SETTINGS_MANAGE))]

router = APIRouter(tags=["workspace"])


@router.get(
    "/country-packs",
    response_model=CountryPackList,
    dependencies=READ,
    openapi_extra=screens("SET-11"),
)
async def list_country_packs(
    service: CountryPackService = Depends(get_country_pack_service),
) -> CountryPackList:
    """Every country pack, the workspace's own first, with whether it is enabled."""
    return await service.list()


@router.get(
    "/country-packs/{code}",
    response_model=CountryPackDetail,
    dependencies=READ,
    openapi_extra=screens("SET-11"),
)
async def get_country_pack(
    code: Annotated[str, Path(pattern=r"^([A-Za-z]{2}|_global)$")],
    service: CountryPackService = Depends(get_country_pack_service),
) -> CountryPackDetail:
    """A pack's effective-dated parameters (realisation periods, ...), schemes and programmes, and
    its facts with their sources and verification status (ADR 0230): tax treatments and invoice
    legends, e-invoice schemes, record retention, customs value, advance filings, calendar,
    residency, document languages and numbering. EU member states return the union-wide facts
    plus their own."""
    return await service.get(code)


@router.put(
    "/workspace/country-packs",
    response_model=CountryPackList,
    dependencies=MANAGE,
    openapi_extra=screens("SET-11"),
)
async def set_workspace_country_packs(
    body: WorkspacePacksUpdate,
    service: CountryPackService = Depends(get_country_pack_service),
) -> CountryPackList:
    """Replace the destination packs this workspace enables (its home pack is always on)."""
    return await service.set_enabled(body)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 960
