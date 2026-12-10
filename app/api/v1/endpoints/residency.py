"""Data-residency notes (ONB-02, SET-01; ADR 0230): a country's rules before the workspace exists,
and the workspace's entities with their suggested cells. Read-only and thin."""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Depends, Path

from app.api.deps import get_current_user, get_residency_service, require
from app.api.screens import screens
from app.core.permissions import Permission
from app.schemas.residency import CountryResidencyRead, WorkspaceResidencyRead
from app.services.residency_service import ResidencyService

router = APIRouter(tags=["workspace"])


@router.get(
    "/workspace/residency",
    response_model=WorkspaceResidencyRead,
    dependencies=[Depends(require(Permission.TENANT_READ))],
    openapi_extra=screens("ONB-02", "SET-01"),
    operation_id="get_workspace_residency",
    summary="Get the workspace's data-residency notes",
)
async def get_workspace_residency(
    service: ResidencyService = Depends(get_residency_service),
) -> WorkspaceResidencyRead:
    """The workspace's hosting cell and, per legal entity, its country's suggested cells and
    residency rules with their sources and verification status."""
    return await service.for_workspace()


@router.get(
    "/country-packs/{code}/residency",
    response_model=CountryResidencyRead,
    dependencies=[Depends(get_current_user)],
    openapi_extra=screens("ONB-02", "SET-01"),
    operation_id="get_country_pack_residency",
    summary="Get a country's data-residency notes",
)
async def get_country_pack_residency(
    code: Annotated[str, Path(pattern=r"^([A-Za-z]{2}|_global)$")],
    service: ResidencyService = Depends(get_residency_service),
) -> CountryResidencyRead:
    """Any signed-in caller: a country's suggested cells and rules (empty when its pack has none).
    404 for an unknown country."""
    return await service.for_country(code)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1380
