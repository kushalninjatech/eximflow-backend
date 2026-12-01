"""Outbound sent-key records (ADR 0040) and the sending account per channel."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.core.constants import OutboundSendStatus
from app.core.integration_constants import ConnectionStatus
from app.models.delivery import OutboundSend
from app.models.integration import IntegrationConnection
from app.repositories.base import BaseRepository


class OutboundSendRepository(BaseRepository[OutboundSend]):
    model = OutboundSend

    async def get_or_create_locked(
        self, *, tenant_id: uuid.UUID, idempotency_key: str, channel: str, now: datetime
    ) -> tuple[OutboundSend, bool]:
        """The record for this key, row-locked; True when this call created it (status
        `sending`). Concurrent first claims serialise on the unique key."""
        stmt = (
            insert(OutboundSend)
            .values(
                tenant_id=tenant_id,
                idempotency_key=idempotency_key,
                channel=channel,
                status=OutboundSendStatus.SENDING.value,
                attempts=1,
                started_at=now,
            )
            .on_conflict_do_nothing(index_elements=["tenant_id", "idempotency_key"])
            .returning(OutboundSend.id)
        )
        created = (await self.db.execute(stmt)).scalar_one_or_none() is not None
        row = await self.by_key(idempotency_key, lock=True)
        assert row is not None
        return row, created

    async def by_key(self, idempotency_key: str, *, lock: bool = False) -> OutboundSend | None:
        stmt = select(OutboundSend).where(OutboundSend.idempotency_key == idempotency_key)
        if lock:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return (await self.db.execute(stmt)).scalar_one_or_none()


class SendingConnectionRepository(BaseRepository[IntegrationConnection]):
    model = IntegrationConnection

    async def first_active(self, providers: tuple[str, ...]) -> IntegrationConnection | None:
        """The longest-connected active account among `providers`, in the order given."""
        rows = (
            await self.db.execute(
                select(IntegrationConnection)
                .where(
                    IntegrationConnection.provider.in_(providers),
                    IntegrationConnection.status == ConnectionStatus.ACTIVE.value,
                )
                .order_by(IntegrationConnection.connected_at, IntegrationConnection.id)
            )
        ).scalars()
        ranked = sorted(rows, key=lambda c: providers.index(c.provider))
        return ranked[0] if ranked else None
