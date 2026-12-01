"""`POST /api/v1/webhooks/tracking/{provider}` — container tracking updates (signed, idempotent).

No bearer auth: the provider's signature is the authentication (401 when invalid). A replay of a
handled delivery answers `200 duplicate`; a delivery for no known subscription `200 ignored`.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request

from app.api.deps import get_tracking_sync_service
from app.api.screens import screens
from app.schemas.integration import WebhookReceipt
from app.services.tracking_sync_service import TrackingSyncService

router = APIRouter(prefix="/webhooks", tags=["webhooks"])


@router.post(
    "/tracking/{provider}", response_model=WebhookReceipt, openapi_extra=screens("SHP-03h")
)
async def tracking_webhook(
    provider: str,
    request: Request,
    service: TrackingSyncService = Depends(get_tracking_sync_service),
) -> WebhookReceipt:
    ack = await service.webhook(provider, await request.body(), dict(request.headers))
    return WebhookReceipt(status=ack.status)
