"""Portal endpoints for outside people (ADR 0410 §5) — thin. Every route depends on the portal
session, never on a member's `get_current_user`; later portal tickets append their routes here."""

from __future__ import annotations

from typing import Final

from fastapi import APIRouter, Depends

from app.api.deps import (
    get_object_storage,
    get_portal_session,
    get_portal_session_service,
)
from app.api.screens import screens
from app.clients.storage.base import ObjectStorage
from app.core.portal import PortalSession
from app.schemas.portal import PortalMeRead
from app.services.portal_session_service import PortalSessionService

router = APIRouter(prefix="/portal", tags=["portal"], dependencies=[Depends(get_portal_session)])


@router.get(
    "/me",
    response_model=PortalMeRead,
    operation_id="get_portal_me",
    summary=(
        "The signed-in outside person, their company, the workspace and what the portal lets "
        "them do (401 `portal_sign_in_required`, 403 `portal_not_invited` / "
        "`portal_access_suspended`, 409 `portal_workspace_required`)"
    ),
    openapi_extra=screens("POR-02"),
)
async def get_portal_me(
    portal: PortalSession = Depends(get_portal_session),
    service: PortalSessionService = Depends(get_portal_session_service),
    storage: ObjectStorage = Depends(get_object_storage),
) -> PortalMeRead:
    return await service.me(portal, storage)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1730
