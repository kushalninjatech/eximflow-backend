"""Automations: stats and approval level per automation (BUILD_PROMPT §1.4, §10)."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.deps import get_automation_service, require
from app.api.screens import screens
from app.core.approval_constants import AutomationKey
from app.core.permissions import Permission
from app.schemas.automation import (
    AutomationRead,
    AutonomySuggestionRead,
    PolicyRead,
    PolicyWrite,
)
from app.services.automation_service import AutomationService

router = APIRouter(prefix="/automations", tags=["automations"])


@router.get(
    "",
    response_model=list[AutomationRead],
    dependencies=[Depends(require(Permission.TRADE_READ))],
    openapi_extra=screens("AI-02", "AI-03", "AI-04", "AI-05", "AI-06"),
)
async def list_automations(
    service: AutomationService = Depends(get_automation_service),
) -> list[AutomationRead]:
    return await service.list()


@router.get(
    "/suggestions",
    response_model=list[AutonomySuggestionRead],
    dependencies=[Depends(require(Permission.TRADE_READ))],
)
async def list_autonomy_suggestions(
    service: AutomationService = Depends(get_automation_service),
) -> list[AutonomySuggestionRead]:
    """Earned autonomy: suggested level changes. Suggestions only; nothing is raised on its own."""
    return await service.suggestions()


@router.put(
    "/{key}/policy",
    response_model=PolicyRead,
    dependencies=[Depends(require(Permission.AUTOMATIONS_MANAGE))],
    openapi_extra=screens("AI-02", "AI-03", "AI-04", "AI-05", "AI-06"),
)
async def put_policy(
    key: AutomationKey,
    body: PolicyWrite,
    service: AutomationService = Depends(get_automation_service),
) -> PolicyRead:
    return await service.put_policy(key, body)
