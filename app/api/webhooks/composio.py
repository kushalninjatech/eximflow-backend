"""`POST /api/v1/webhooks/composio` — new email / WhatsApp message events (signed, idempotent).

No bearer auth: the HMAC signature is the authentication. Invalid or stale signature -> 401; a
replay of a handled event -> 200 `duplicate`; unknown connected account -> 200 `ignored`.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app.api.deps import get_webhook_service
from app.schemas.integration import WebhookReceipt
from app.services.webhook_service import WebhookService

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


@router.post("/composio", response_model=WebhookReceipt)
async def composio_webhook(
    request: Request, service: WebhookService = Depends(get_webhook_service)
) -> WebhookReceipt:
    ack = await service.composio(await request.body(), dict(request.headers))
    return WebhookReceipt(status=ack.status)
