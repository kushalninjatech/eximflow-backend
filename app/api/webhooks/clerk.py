"""`POST /api/v1/webhooks/clerk` — user/organization provisioning from Clerk (Svix-signed).

Verified with the endpoint's signing secret (`AUTH_WEBHOOK_SECRET`, `whsec_...`). Invalid or stale
signature -> 401. A replay of the same `svix-id` -> 200 `duplicate`. Unhandled types -> `ignored`.
Errors are non-2xx so Svix retries.
"""

from __future__ import annotations

from typing import Any, Final

from fastapi import APIRouter, Depends, Request

from app.api.deps import get_webhook_service
from app.api.ratelimits import webhook_limit
from app.api.screens import screens
from app.schemas.integration import WebhookReceipt
from app.services.webhook_service import WebhookService

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


@router.post(
    "/clerk",
    response_model=WebhookReceipt,
    openapi_extra=screens("ACC-01", "ACC-02", "ACC-03", "ACC-04"),
)
async def clerk_webhook(
    request: Request, service: WebhookService = Depends(get_webhook_service)
) -> WebhookReceipt:
    ack = await service.clerk(await request.body(), dict(request.headers))
    return WebhookReceipt(status=ack.status)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1030
ROUTER_INCLUDE: Final[dict[str, Any]] = {"dependencies": [Depends(webhook_limit("clerk"))]}
