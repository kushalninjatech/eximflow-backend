"""Whether EximFlow has put the workspace on hold (ADR 0704; screen ST-04) — thin.

Works while every other route answers 403 `workspace_<hold>`, so the app can explain why.
"""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Depends

from app.api.deps import get_current_user, get_workspace_hold_service
from app.api.screens import screens
from app.schemas.auth import CurrentUser
from app.schemas.workspace_access import WorkspaceAccessRead
from app.services.workspace_hold_service import WorkspaceHoldService

router = APIRouter(tags=["workspace"])


@router.get(
    "/workspace/access",
    response_model=WorkspaceAccessRead,
    summary="Whether EximFlow has put this workspace on hold, and what happens next",
    openapi_extra=screens("ST-04"),
)
async def get_workspace_access(
    current: Annotated[CurrentUser, Depends(get_current_user)],
    service: Annotated[WorkspaceHoldService, Depends(get_workspace_hold_service)],
) -> WorkspaceAccessRead:
    """Any member, the hold on or not. `hold` null means the workspace works as usual; otherwise
    `pending_approval` (sign-up under review), `suspended` (paused) or `declined` (sign-up not
    approved), with `since`, the copy to show and whom to contact."""
    return await service.access(current.tenant_id)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1650
