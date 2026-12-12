"""#124 owner channel on WhatsApp: the linking service and the inbound webhook."""

from __future__ import annotations

from fastapi import Depends

from app.api.deps.base import (
    get_current_user,
    get_object_storage,
    get_queue,
    get_session_factory,
    get_tenant_context,
)
from app.api.ratelimits import get_request_rate_limiter
from app.clients.owner_whatsapp.base import OwnerWhatsApp
from app.clients.owner_whatsapp.factory import get_owner_whatsapp
from app.clients.queue.base import TaskQueue
from app.clients.ratelimit.base import RateLimiter
from app.clients.storage.base import ObjectStorage
from app.core.config import get_settings
from app.core.tenancy import TenantContext
from app.db.session import SessionMaker
from app.repositories.owner_channel import owner_channel_scope
from app.schemas.auth import CurrentUser
from app.services.owner_channel_inbound import OwnerWhatsAppInbound
from app.services.owner_channel_service import OwnerChannelService


def get_owner_whatsapp_port() -> OwnerWhatsApp | None:
    """None when the channel is off (`OWNER_WHATSAPP_PROVIDER=none`). Overridden in tests."""
    return get_owner_whatsapp()


def get_owner_channel_service(
    ctx: TenantContext = Depends(get_tenant_context),
    current: CurrentUser = Depends(get_current_user),
    sessions: SessionMaker = Depends(get_session_factory),
    limiter: RateLimiter = Depends(get_request_rate_limiter),
    port: OwnerWhatsApp | None = Depends(get_owner_whatsapp_port),
) -> OwnerChannelService:
    return OwnerChannelService(
        ctx,
        current.user_id,
        current.membership_id,
        owner_channel_scope(sessions),
        port=port,
        limiter=limiter,
        settings=get_settings(),
    )


def get_owner_whatsapp_inbound(
    sessions: SessionMaker = Depends(get_session_factory),
    port: OwnerWhatsApp | None = Depends(get_owner_whatsapp_port),
    storage: ObjectStorage = Depends(get_object_storage),
    queue: TaskQueue = Depends(get_queue),
) -> OwnerWhatsAppInbound:
    return OwnerWhatsAppInbound(sessions, port=port, storage=storage, queue=queue)
