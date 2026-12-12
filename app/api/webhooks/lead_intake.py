"""`POST /api/v1/lead-intake/{source_token}`: a website form or marketplace posts a buyer lead
(ticket #316).

No user auth: the source's secret signs the body (`X-EximFlow-Signature: sha256=<hex>`), or, for a
source in `token` mode, the long random token in the path is the only credential. Every request is
counted against the source's rate limit first (60 a minute, at most 10 in 10 seconds), so wrong
signatures and unknown tokens are throttled too. Bodies over 64 KB are refused unread (413).
"""

from __future__ import annotations

import hashlib
from typing import Annotated, Final

from fastapi import APIRouter, Depends, Header, Request, status

from app.api.deps import get_lead_intake_service
from app.api.ratelimits import enforce, get_request_rate_limiter
from app.clients.ratelimit.base import RateLimiter
from app.core import copy
from app.core.exceptions import PayloadTooLargeError
from app.core.order_constants import (
    LEAD_MAX_BODY_BYTES,
    LEAD_RATE_BURST,
    LEAD_RATE_BURST_WINDOW_S,
    LEAD_RATE_PER_MINUTE,
)
from app.schemas.lead_source import LeadIntakeReceipt
from app.services.lead_intake_service import LeadIntakeService

router = APIRouter(prefix="/lead-intake", tags=["webhooks"])


async def limit_source(
    source_token: str, limiter: RateLimiter = Depends(get_request_rate_limiter)
) -> None:
    """Per source token (hashed: in `token` mode it is the credential). Fails open, like the
    other inbound webhooks: dropping a lead loses a buyer."""
    key = "lead-intake:" + hashlib.sha256(source_token.encode()).hexdigest()[:32]
    message = copy.LEADS["too_many"]
    await enforce(
        limiter,
        f"{key}:burst",
        limit=LEAD_RATE_BURST,
        window_s=LEAD_RATE_BURST_WINDOW_S,
        fail_open=True,
        message=message,
    )
    await enforce(
        limiter,
        f"{key}:minute",
        limit=LEAD_RATE_PER_MINUTE,
        window_s=60,
        fail_open=True,
        message=message,
    )


async def read_limited(request: Request, limit: int = LEAD_MAX_BODY_BYTES) -> bytes:
    too_large = PayloadTooLargeError(
        copy.LEADS["too_large"].format(limit_kb=limit // 1024),
        details={"code": "lead_too_large", "limit_bytes": limit},
    )
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        raise too_large
    body = bytearray()
    async for chunk in request.stream():
        body.extend(chunk)
        if len(body) > limit:
            raise too_large
    return bytes(body)


@router.post(
    "/{source_token}",
    response_model=LeadIntakeReceipt,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(limit_source)],
    summary="Receive a lead from a website form or marketplace",
)
async def receive_lead(
    source_token: str,
    request: Request,
    service: Annotated[LeadIntakeService, Depends(get_lead_intake_service)],
    x_eximflow_signature: Annotated[str | None, Header()] = None,
) -> LeadIntakeReceipt:
    """JSON object or form-encoded body, mapped through the source's field map. `accepted`: a new
    enquiry with no customer; `duplicate`: the same lead was already received (counted on its
    enquiry). 401 `lead_signature_invalid`; 404 unknown or disabled source."""
    body = await read_limited(request)
    result = await service.intake(
        source_token,
        body,
        content_type=request.headers.get("content-type"),
        signature=x_eximflow_signature,
    )
    return LeadIntakeReceipt(status=result)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1400
