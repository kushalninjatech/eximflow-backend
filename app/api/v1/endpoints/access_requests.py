"""Ask for access: a member tells the workspace's owners and admins they could not open a page
(ST-03). Any active member may ask; the rate limit is the per-member sensitive-action one."""

from __future__ import annotations

from typing import Final

from fastapi import APIRouter, Depends, status

from app.api.deps import get_access_request_service
from app.api.ratelimits import sensitive_action_limit
from app.api.screens import screens
from app.schemas.access_request import AccessRequestCreate, AccessRequestRead
from app.services.access_request_service import AccessRequestService

router = APIRouter(prefix="/access-requests", tags=["workspace"])


@router.post(
    "",
    response_model=AccessRequestRead,
    status_code=status.HTTP_202_ACCEPTED,
    operation_id="create_access_request",
    dependencies=[Depends(sensitive_action_limit("access_requests"))],
    summary="Ask for access",
    description=(
        "Tells the workspace's active owners and admins (never the requester) that the member "
        "asked for access to a page, in the app and by email under their notification "
        "preferences. It changes no role; owners and admins decide in Settings. The same page "
        "asked again within 24 hours answers with `already_requested` and notifies nobody."
    ),
    openapi_extra=screens("ST-03"),
)
async def create_access_request(
    body: AccessRequestCreate,
    service: AccessRequestService = Depends(get_access_request_service),
) -> AccessRequestRead:
    return await service.create(body)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1230
