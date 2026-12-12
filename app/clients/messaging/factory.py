"""Messaging sender factory — `MESSAGING_PROVIDER=composio|fake` (fake: development/test only).

`composio` (ADR 0040) sends through the integrations module's channel adapters
(`app.clients.channels`) on the tenant's connected Gmail/Outlook/WhatsApp account, with a durable
sent-key record (`outbound_sends`) because Composio's send tools take no idempotency key.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import timedelta
from functools import lru_cache
from typing import TYPE_CHECKING

from app.clients.channels.base import INTEGRATION_DISCONNECT
from app.clients.channels.base import MessagingSender as ChannelSender
from app.clients.mailer.factory import build_mailer
from app.clients.mailer.sender import (
    NotificationEmailSender,
    OperatorEmailSender,
    SupportEmailSender,
)
from app.clients.messaging.base import MessagingSender
from app.core.config import Settings, get_settings
from app.core.exceptions import ConfigError
from app.core.platform_ops_constants import OPERATOR_EMAIL_KIND
from app.core.record_constants import NOTIFICATION_EMAIL_KIND, SUPPORT_EMAIL_KIND

if TYPE_CHECKING:
    from app.db.session import SessionMaker


def _sessions(sessions: SessionMaker | None) -> SessionMaker:
    if sessions is not None:
        return sessions
    from app.db.session import SessionFactory

    return SessionFactory


def _channel_sender(sessions: SessionMaker) -> ChannelSender:
    from app.clients.channels.composio import ComposioMessagingSender
    from app.clients.composio.factory import get_composio
    from app.clients.storage.factory import get_storage
    from app.services.delivery_service import DocumentAttachments
    from app.services.integration_service import connection_resolver

    return ComposioMessagingSender(
        get_composio(),
        connection_resolver(sessions),
        DocumentAttachments(sessions, get_storage()),
    )


def build_messaging_sender(
    settings: Settings, sessions: SessionMaker | None = None
) -> MessagingSender:
    match settings.messaging_provider:
        case "composio":
            sessions = _sessions(sessions)
            from app.clients.messaging.composio import ComposioOutboundSender
            from app.services.delivery_service import SendingConnections, SentKeyService

            return ComposioOutboundSender(
                _channel_sender(sessions),
                SendingConnections(sessions),
                SentKeyService(sessions, stale_after=timedelta(seconds=settings.outbox_lease_s)),
            )
        case "fake" if settings.allows_fakes:
            from app.clients.messaging.fake import FakeMessagingSender

            return FakeMessagingSender()
    raise ConfigError(f"Unsupported messaging provider: {settings.messaging_provider!r}")


def build_action_senders(
    settings: Settings, sessions: SessionMaker | None = None
) -> dict[str, ChannelSender]:
    """Outbox kinds other than messages that an adapter carries out: connection revocation (only
    with Composio; with the fake messaging provider those items wait for a real one),
    notification emails to members, and the auth provider's invitations and memberships
    (ADR 0077)."""
    senders: dict[str, ChannelSender] = {}
    mailer = build_mailer(settings)
    if mailer is not None:
        from app.clients.storage.factory import get_storage

        senders[NOTIFICATION_EMAIL_KIND] = NotificationEmailSender(mailer, storage=get_storage)
        # --- #55 support requests: the support inbox only, never an address from a request.
        senders[SUPPORT_EMAIL_KIND] = SupportEmailSender(mailer, settings.support_inbox_address)
        # --- end #55
        # --- #713 sign-up approval: the decline notice from the platform workspace's outbox.
        senders[OPERATOR_EMAIL_KIND] = OperatorEmailSender(mailer)
        # --- end #713
    if settings.messaging_provider == "composio":
        senders[INTEGRATION_DISCONNECT] = _channel_sender(_sessions(sessions))
    from app.clients.auth.factory import build_organization_directory

    directory = build_organization_directory(settings)
    if directory is not None:
        from app.clients.auth.sender import OrganizationActionSender

        auth_sender = OrganizationActionSender(directory)
        for kind in auth_sender.kinds:
            senders[kind] = auth_sender
    # Outbound webhooks to customers' endpoints (ADR 0147): always wired, so their outbox items
    # are delivered (or fail visibly), never left without a sender.
    from app.clients.webhooks.factory import build_webhook_transport
    from app.services.webhooks.sender import SenderSettings, WebhookDeliverySender

    webhook_sender = WebhookDeliverySender(
        _sessions(sessions),
        build_webhook_transport(settings),
        SenderSettings(
            timeout_s=settings.webhook_delivery_timeout_s,
            disable_after=settings.webhook_disable_after_failures,
            min_failing=timedelta(seconds=settings.webhook_disable_min_failing_s),
        ),
    )
    for kind in webhook_sender.kinds:
        senders[kind] = webhook_sender
    # --- #98 web push (ADR 0432): wired only with VAPID keys; without them nothing is enqueued.
    from app.clients.push.factory import build_push_client

    push_client = build_push_client(settings)
    if push_client is not None:
        from app.services.push_sender import PushDeliverySender

        push_sender = PushDeliverySender(_sessions(sessions), push_client)
        for kind in push_sender.kinds:
            senders[kind] = push_sender
    # --- end #98
    # --- #332 drives: approved saves to the workspace's drive (ADR 0418), wired only with a real
    # Composio account; without one an approved save fails visibly (`no_handler`): the in-memory
    # drive lives in each process, so a worker's upload would never show in the API's drive.
    if settings.composio_provider == "composio" and settings.composio_api_key is not None:
        from app.clients.drives.factory import build_drive_clients

        drive_clients = build_drive_clients(settings)
        from app.clients.storage.factory import get_storage
        from app.services.delivery_service import DocumentAttachments
        from app.services.drive_service import DriveSaveSender

        drive_sessions = _sessions(sessions)
        drive_sender = DriveSaveSender(
            drive_sessions, drive_clients, DocumentAttachments(drive_sessions, get_storage())
        )
        for kind in drive_sender.kinds:
            senders[kind] = drive_sender
    # --- end #332
    # --- #329 accounting: pushes to the workspace's books (ADR 0395), wired once the provider
    # adapters can be built (the fake in development and test; the vendor adapters when they
    # exist). Without them no books can be connected, so nothing is queued.
    from app.clients.accounting.factory import build_accounting_provider
    from app.core.accounting_constants import AccountingProviderKey

    try:
        for provider_key in AccountingProviderKey:
            build_accounting_provider(settings, provider_key)
    except ConfigError:
        pass
    else:
        from app.services.accounting.sender import AccountingPushSender

        accounting_sender = AccountingPushSender(
            _sessions(sessions),
            lambda key: build_accounting_provider(settings, key),
            max_attempts=settings.outbox_max_attempts,
        )
        for kind in accounting_sender.kinds:
            senders[kind] = accounting_sender
    # --- end #329
    # --- #124 owner WhatsApp: messages to a member's own phone, wired only with the channel on.
    from app.clients.owner_whatsapp.factory import build_owner_whatsapp

    owner_port = build_owner_whatsapp(settings)
    if owner_port is not None:
        from app.services.owner_channel_delivery import OwnerWhatsAppSender

        owner_sender = OwnerWhatsAppSender(
            _sessions(sessions), owner_port, language=settings.owner_whatsapp_template_language
        )
        for kind in owner_sender.kinds:
            senders[kind] = owner_sender
    # --- end #124
    return senders


@lru_cache
def get_messaging_sender() -> MessagingSender:
    return build_messaging_sender(get_settings())


@lru_cache
def get_action_senders() -> Mapping[str, ChannelSender]:
    return build_action_senders(get_settings())
