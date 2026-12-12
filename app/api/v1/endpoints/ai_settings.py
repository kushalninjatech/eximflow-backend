"""Workspace AI limits (ADR 0210 §5.2-5.3): the daily cap on automatic outward actions, the
anomaly hold, the "done automatically" digest and the budget per desk case. Thin."""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Response

from app.api.deps import get_ai_settings_service, require
from app.api.screens import screens
from app.core.http import etag_for, parse_if_match
from app.core.permissions import Permission
from app.schemas.ai_settings import AIWorkspaceSettingsRead, AIWorkspaceSettingsUpdate
from app.services.ai_settings_service import AISettingsService

router = APIRouter(prefix="/ai", tags=["ai settings"])

Service = Annotated[AISettingsService, Depends(get_ai_settings_service)]


@router.get(
    "/settings",
    response_model=AIWorkspaceSettingsRead,
    dependencies=[Depends(require(Permission.TRADE_READ))],
    openapi_extra=screens("AI-06"),
)
async def get_ai_settings(response: Response, service: Service) -> AIWorkspaceSettingsRead:
    """This workspace's AI limits. A workspace that never saved them gets the defaults."""
    result = await service.get()
    response.headers["ETag"] = etag_for(result.version)
    return result


@router.put(
    "/settings",
    response_model=AIWorkspaceSettingsRead,
    dependencies=[Depends(require(Permission.SETTINGS_MANAGE))],
    openapi_extra=screens("AI-06"),
)
async def put_ai_settings(
    body: AIWorkspaceSettingsUpdate,
    response: Response,
    service: Service,
    if_match: Annotated[str | None, Header()] = None,
) -> AIWorkspaceSettingsRead:
    """Save all four limits. Send the `ETag` from your last read as `If-Match`
    (428 without it, 412 when someone saved in between)."""
    result = await service.update(body, expected_version=parse_if_match(if_match))
    response.headers["ETag"] = etag_for(result.version)
    return result


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1570
