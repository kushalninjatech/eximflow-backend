"""Automations: stats and approval level per automation (BUILD_PROMPT §1.4, §10)."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.deps import get_automation_service, require
from app.core.approval_constants import AutomationKey
from app.core.permissions import Permission
from app.schemas.automation import AutomationRead, PolicyRead, PolicyWrite
from app.services.automation_service import AutomationService

router = APIRouter(prefix="/automations", tags=["automations"])


@router.get(
    "", response_model=list[AutomationRead], dependencies=[Depends(require(Permission.TRADE_READ))]
)
async def list_automations(
    service: AutomationService = Depends(get_automation_service),
) -> list[AutomationRead]:
    return await service.list()


@router.put(
    "/{key}/policy",
    response_model=PolicyRead,
    dependencies=[Depends(require(Permission.AUTOMATIONS_MANAGE))],
)
async def put_policy(
    key: AutomationKey,
    body: PolicyWrite,
    service: AutomationService = Depends(get_automation_service),
) -> PolicyRead:
    return await service.put_policy(key, body)
