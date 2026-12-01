"""Outbox: undo an automatic action inside its undo window (BUILD_PROMPT §8.7)."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends

from app.api.deps import get_approval_service, require
from app.api.screens import screens
from app.core.permissions import Permission
from app.schemas.approval import UndoResult
from app.schemas.auth import CurrentUser
from app.services.approval_service import ApprovalService

# The deciding member (role + approval limit) is needed by the service, not just checked.
DECIDE = require(Permission.APPROVALS_DECIDE)

router = APIRouter(prefix="/outbox", tags=["outbox"])


@router.post("/{outbox_item_id}/undo", response_model=UndoResult, openapi_extra=screens("MSG-01"))
async def undo(
    outbox_item_id: uuid.UUID,
    actor: CurrentUser = Depends(DECIDE),
    service: ApprovalService = Depends(get_approval_service),
) -> UndoResult:
    return await service.undo(outbox_item_id, actor)
