"""Contact support: a member's message to the EximFlow team (ST-02, SH-05). Thin: the service
stores it and queues the email. Any signed-in member may send; 10 per member per hour."""

from __future__ import annotations

from typing import Final

from fastapi import APIRouter, Depends, Request, status

from app.api.deps import get_current_user, get_support_request_service
from app.api.ratelimits import LimitScope, enforce, get_request_rate_limiter
from app.api.screens import screens
from app.clients.ratelimit.base import RateLimiter
from app.core.config import get_settings
from app.schemas.auth import CurrentUser
from app.schemas.support_request import SupportRequestCreate, SupportRequestRead
from app.services.support_request_service import SupportRequestService

router = APIRouter(prefix="/support", tags=["workspace"])


async def support_request_limit(
    current: CurrentUser = Depends(get_current_user),
    limiter: RateLimiter = Depends(get_request_rate_limiter),
) -> None:
    """Per tenant and member, per hour. Fails open: a person reporting an error must get through
    when the counter store is down (each request is still one row and one email)."""
    await enforce(
        limiter,
        f"{LimitScope.SENSITIVE}:support-request:{current.tenant_id}:{current.user_id}",
        limit=get_settings().support_requests_per_hour,
        window_s=3600,
        fail_open=True,
    )


@router.post(
    "/requests",
    response_model=SupportRequestRead,
    status_code=status.HTTP_201_CREATED,
    operation_id="create_support_request",
    dependencies=[Depends(support_request_limit)],
    summary="Contact support",
    description=(
        "Sends a short message to the EximFlow team with the workspace, the member, the page and "
        "the error's request reference. Returns the reference to quote."
    ),
    openapi_extra=screens("ST-02", "SH-05"),
)
async def create_support_request(
    body: SupportRequestCreate,
    request: Request,
    service: SupportRequestService = Depends(get_support_request_service),
) -> SupportRequestRead:
    return await service.create(body, user_agent=request.headers.get("user-agent"))


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1120
