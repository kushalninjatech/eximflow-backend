"""Integrations screen: connected apps and their health."""

from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.core.integration_constants import ConnectionHealth, ConnectionStatus, IntegrationProvider


class ConnectionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    provider: IntegrationProvider
    status: ConnectionStatus
    health: ConnectionHealth
    account_address: str | None
    connected_at: datetime | None
    disconnected_at: datetime | None
    last_sync_at: datetime | None
    last_event_at: datetime | None
    error_count: int
    last_error: str | None
    created_at: datetime


class ProviderStatus(BaseModel):
    provider: IntegrationProvider
    label: str
    description: str
    # Whether this cell has Composio set up for the provider (an auth config id).
    available: bool
    connected: bool
    connections: list[ConnectionRead]


class IntegrationsRead(BaseModel):
    providers: list[ProviderStatus]


class ConnectStart(BaseModel):
    """Send the person to `redirect_url`; the connection turns active once they finish."""

    connection_id: uuid.UUID
    provider: IntegrationProvider
    status: ConnectionStatus
    redirect_url: str | None


class WebhookReceipt(BaseModel):
    """`enqueued` | `processed` | `ignored` | `duplicate` (a replay; nothing was done)."""

    status: str
