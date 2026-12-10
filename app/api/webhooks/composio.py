"""`POST /api/v1/webhooks/composio` — new email / WhatsApp message events (signed, idempotent).

No bearer auth: the HMAC signature is the authentication. Invalid or stale signature -> 401; a
replay of a handled event -> 200 `duplicate`; unknown connected account -> 200 `ignored`.
"""

from __future__ import annotations

from typing import Any, Final

from fastapi import APIRouter, Depends, Request

from app.api.deps import get_webhook_service
from app.api.ratelimits import webhook_limit
from app.schemas.integration import WebhookReceipt
from app.services.webhook_service import WebhookService

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


@router.post("/composio", response_model=WebhookReceipt)
async def composio_webhook(
    request: Request, service: WebhookService = Depends(get_webhook_service)
) -> WebhookReceipt:
    ack = await service.composio(await request.body(), dict(request.headers))
    return WebhookReceipt(status=ack.status)


# Where app/api/v1/router.py includes this module's routers (#799).
ROUTER_ORDER: Final[int] = 1020
ROUTER_INCLUDE: Final[dict[str, Any]] = {"dependencies": [Depends(webhook_limit("composio"))]}
