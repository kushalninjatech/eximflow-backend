"""Integration connections (tenant-scoped) and the global webhook replay log."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert

from app.core.integration_constants import ConnectionStatus, WebhookEventStatus
from app.models.integration import IntegrationConnection, WebhookEvent
from app.repositories.base import BaseRepository


class IntegrationConnectionRepository(BaseRepository[IntegrationConnection]):
    model = IntegrationConnection

    async def list_all(self) -> list[IntegrationConnection]:
        stmt = select(IntegrationConnection).order_by(
            IntegrationConnection.provider,
            IntegrationConnection.created_at,
            IntegrationConnection.id,
        )
        return list((await self.db.execute(stmt)).scalars())

    async def for_provider(
        self, provider: str, *, statuses: tuple[str, ...] | None = None, lock: bool = False
    ) -> list[IntegrationConnection]:
        stmt = select(IntegrationConnection).where(IntegrationConnection.provider == provider)
        if statuses:
            stmt = stmt.where(IntegrationConnection.status.in_(statuses))
        if lock:
            stmt = stmt.with_for_update()
        stmt = stmt.order_by(IntegrationConnection.created_at, IntegrationConnection.id)
        return list((await self.db.execute(stmt)).scalars())

    async def get_by_account(
        self, account_id: str, *, lock: bool = False
    ) -> IntegrationConnection | None:
        stmt = select(IntegrationConnection).where(
            IntegrationConnection.composio_account_id == account_id
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def own_addresses(self) -> list[str]:
        """Mailbox addresses / numbers of live connections (the tenant's own identities)."""
        stmt = select(IntegrationConnection.account_address).where(
            IntegrationConnection.account_address.is_not(None),
            IntegrationConnection.status != ConnectionStatus.DISCONNECTED.value,
        )
        return [a for a in (await self.db.execute(stmt)).scalars() if a]

    async def tenant_for_account(self, account_id: str) -> uuid.UUID | None:
        """Cross-tenant lookup through a SECURITY DEFINER function: returns the tenant id only."""
        row = await self.db.execute(
            text("SELECT tenant_for_composio_account(:account)"), {"account": account_id}
        )
        value = row.scalar_one_or_none()
        return value if isinstance(value, uuid.UUID) else None


class WebhookEventRepository(BaseRepository[WebhookEvent]):
    """Global table: used in sessions without a tenant."""

    model = WebhookEvent

    async def claim(
        self,
        *,
        source: str,
        event_id: str,
        event_type: str | None,
        body_sha256: str,
        now: datetime,
    ) -> tuple[WebhookEvent, bool]:
        """Record a delivery and lock its row. Returns (event, first_time)."""
        stmt = (
            insert(WebhookEvent)
            .values(
                source=source,
                event_id=event_id,
                event_type=event_type,
                status=WebhookEventStatus.RECEIVED.value,
                body_sha256=body_sha256,
                received_at=now,
                attempts=1,
            )
            .on_conflict_do_nothing(index_elements=["source", "event_id"])
            .returning(WebhookEvent.id)
        )
        new_id = (await self.db.execute(stmt)).scalar_one_or_none()
        locked = select(WebhookEvent).where(
            WebhookEvent.source == source, WebhookEvent.event_id == event_id
        )
        event = (await self.db.execute(locked.with_for_update())).scalar_one()
        if new_id is None:
            event.attempts += 1
            await self.db.flush()
        return event, new_id is not None

    async def finish(
        self, event: WebhookEvent, status: WebhookEventStatus, *, now: datetime, error: str | None
    ) -> None:
        event.status = status.value
        event.processed_at = now
        event.error = error[:500] if error else None
        await self.db.flush()

    async def get_by_event_id(self, source: str, event_id: str) -> WebhookEvent | None:
        stmt = select(WebhookEvent).where(
            WebhookEvent.source == source, WebhookEvent.event_id == event_id
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()
