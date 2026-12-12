"""`GET /api/v1/invitations/{invitation_id}/preview`: the public accept-invitation page (ACC-03,
#61) — thin.

No auth: the invitation's id from the emailed link is the only key, and the answer carries display
data only (`InvitationPreviewService`). Each client IP may ask 30 times a minute (429 past that),
counted before anything is looked up, so unknown ids are throttled too. The id is taken as text
so a malformed one gets the same 404 as an unknown one, not a 422.
"""

from __future__ import annotations

from typing import Annotated, Final

from fastapi import APIRouter, Depends, Request

from app.api.deps import get_invitation_preview_service
from app.api.ratelimits import client_ip, enforce, get_request_rate_limiter
from app.api.screens import screens
from app.clients.ratelimit.base import RateLimiter
from app.schemas.invitation_preview import InvitationPreview
from app.services.invitation_preview_service import InvitationPreviewService

router = APIRouter(prefix="/invitations", tags=["workspace"])

PREVIEWS_PER_MINUTE = 30
LIMIT_SCOPE = "invitation-preview"


async def limit_previews(
    request: Request, limiter: RateLimiter = Depends(get_request_rate_limiter)
) -> None:
    """Per client IP. Fails open like the sign-in failure limit: the ids are random UUIDs, and a
    counter outage should not break the invitation page."""
    await enforce(
        limiter,
        f"{LIMIT_SCOPE}:{client_ip(request)}",
        limit=PREVIEWS_PER_MINUTE,
        window_s=60,
        fail_open=True,
    )


@router.get(
    "/{invitation_id}/preview",
    response_model=InvitationPreview,
    dependencies=[Depends(limit_previews)],
    summary="Preview an invitation",
    openapi_extra=screens("ACC-03"),
)
async def preview_invitation(
    invitation_id: str,
    service: Annotated[InvitationPreviewService, Depends(get_invitation_preview_service)],
) -> InvitationPreview:
    """The inviting workspace's name, initial and country, the role, the inviter's first name, the
    invited address masked, the status (`pending`, `expired`, `accepted`, `revoked`) and the expiry.
    404 `invitation_not_found` for an unknown or malformed id or a deleted workspace; 429 past 30
    requests a minute from one address."""
    return await service.preview(invitation_id)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1550
