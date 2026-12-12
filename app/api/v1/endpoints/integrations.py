"""Integrations endpoints — thin: list connections + health, connect, sync, disconnect."""

from __future__ import annotations

from typing import Final

from fastapi import APIRouter, Depends, status

from app.api.deps import get_integration_service, require
from app.api.ratelimits import sensitive_action_limit
from app.api.screens import screens
from app.core.integration_constants import IntegrationProvider
from app.core.permissions import Permission
from app.schemas.integration import ConnectStart, IntegrationsRead
from app.services.integration_service import IntegrationService

router = APIRouter(prefix="/integrations", tags=["integrations"])

READ = [Depends(require(Permission.TENANT_READ))]
MANAGE = [Depends(require(Permission.INTEGRATIONS_MANAGE))]
# Connecting and disconnecting accounts is auth-sensitive (ADR 0066).
MANAGE_LIMITED = [*MANAGE, Depends(sensitive_action_limit("integrations"))]


@router.get("", response_model=IntegrationsRead, dependencies=READ, openapi_extra=screens("SET-13"))
async def list_integrations(
    service: IntegrationService = Depends(get_integration_service),
) -> IntegrationsRead:
    return await service.overview()


@router.post(
    "/{provider}/connect",
    response_model=ConnectStart,
    status_code=status.HTTP_201_CREATED,
    dependencies=MANAGE_LIMITED,
    openapi_extra=screens("SET-13"),
)
async def connect(
    provider: IntegrationProvider, service: IntegrationService = Depends(get_integration_service)
) -> ConnectStart:
    return await service.connect(provider)


@router.post(
    "/{provider}/sync",
    response_model=IntegrationsRead,
    dependencies=MANAGE,
    openapi_extra=screens("SET-13"),
)
async def sync(
    provider: IntegrationProvider, service: IntegrationService = Depends(get_integration_service)
) -> IntegrationsRead:
    """Call after the person returns from the provider's sign-in page."""
    return await service.sync(provider)


@router.delete(
    "/{provider}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=MANAGE_LIMITED,
    openapi_extra=screens("SET-13"),
)
async def disconnect(
    provider: IntegrationProvider, service: IntegrationService = Depends(get_integration_service)
) -> None:
    await service.disconnect(provider)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 570
