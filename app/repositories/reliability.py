"""Outbox, timers and idempotency records (tenant-scoped), plus the cross-tenant due-work lookups
that go through SECURITY DEFINER functions (they return tenant ids only)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert

from app.core.constants import OutboxStatus, TimerStatus
from app.models.outbox import IdempotencyRecord, OutboxItem, Timer
from app.repositories.base import BaseRepository


class OutboxRepository(BaseRepository[OutboxItem]):
    model = OutboxItem

    async def enqueue(
        self,
        *,
        tenant_id: uuid.UUID,
        kind: str,
        payload: dict[str, Any],
        idempotency_key: str,
        now: datetime,
        not_before: datetime | None = None,
        approval_id: uuid.UUID | None = None,
        subject_type: str | None = None,
        subject_id: uuid.UUID | None = None,
    ) -> OutboxItem:
        """Insert once per idempotency key; a repeat returns the existing item unchanged."""
        stmt = (
            insert(OutboxItem)
            .values(
                tenant_id=tenant_id,
                kind=kind,
                payload=payload,
                idempotency_key=idempotency_key,
                status=OutboxStatus.PENDING.value,
                attempts=0,
                next_attempt_at=not_before or now,
                not_before=not_before,
                approval_id=approval_id,
                subject_type=subject_type,
                subject_id=subject_id,
            )
            .on_conflict_do_nothing(index_elements=["tenant_id", "idempotency_key"])
            .returning(OutboxItem.id)
        )
        new_id = (await self.db.execute(stmt)).scalar_one_or_none()
        if new_id is None:
            existing = select(OutboxItem).where(OutboxItem.idempotency_key == idempotency_key)
            return (await self.db.execute(existing)).scalar_one()
        item = await self.db.get(OutboxItem, new_id)
        assert item is not None
        return item

    async def claim_due(self, *, now: datetime, limit: int) -> list[OutboxItem]:
        """Lock due items for this transaction; concurrent dispatchers skip locked rows."""
        stmt = (
            select(OutboxItem)
            .where(
                OutboxItem.status == OutboxStatus.PENDING.value,
                OutboxItem.next_attempt_at <= now,
                (OutboxItem.not_before.is_(None)) | (OutboxItem.not_before <= now),
            )
            .order_by(OutboxItem.next_attempt_at, OutboxItem.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def cancel(self, item_id: uuid.UUID) -> bool:
        """Undo: only a still-pending item can be cancelled."""
        stmt = (
            update(OutboxItem)
            .where(OutboxItem.id == item_id, OutboxItem.status == OutboxStatus.PENDING.value)
            .values(status=OutboxStatus.CANCELLED.value)
            .returning(OutboxItem.id)
        )
        return (await self.db.execute(stmt)).scalar_one_or_none() is not None

    async def tenants_with_due(self, *, now: datetime, max_tenants: int) -> list[uuid.UUID]:
        rows = await self.db.execute(
            text("SELECT due_outbox_tenants(:at, :n)"), {"at": now, "n": max_tenants}
        )
        return [r[0] for r in rows]


class TimerRepository(BaseRepository[Timer]):
    model = Timer

    async def schedule(
        self,
        *,
        tenant_id: uuid.UUID,
        kind: str,
        subject_type: str,
        subject_id: uuid.UUID,
        due_at: datetime,
        payload: dict[str, Any] | None = None,
        dedupe_key: str | None = None,
    ) -> Timer:
        """Schedule a timer. With a dedupe key, re-scheduling moves the pending timer instead of
        creating a second one."""
        if dedupe_key is not None:
            stmt = select(Timer).where(Timer.dedupe_key == dedupe_key)
            existing = (await self.db.execute(stmt)).scalar_one_or_none()
            if existing is not None:
                if existing.status == TimerStatus.PENDING.value:
                    existing.due_at = due_at
                    existing.payload = payload or {}
                    await self.db.flush()
                return existing
        return await self.add(
            Timer(
                tenant_id=tenant_id,
                kind=kind,
                subject_type=subject_type,
                subject_id=subject_id,
                due_at=due_at,
                payload=payload or {},
                dedupe_key=dedupe_key,
            )
        )

    async def cancel_for_subject(self, subject_type: str, subject_id: uuid.UUID) -> int:
        stmt = (
            update(Timer)
            .where(
                Timer.subject_type == subject_type,
                Timer.subject_id == subject_id,
                Timer.status == TimerStatus.PENDING.value,
            )
            .values(status=TimerStatus.CANCELLED.value)
            .returning(Timer.id)
        )
        return len((await self.db.execute(stmt)).all())

    async def claim_due(self, *, now: datetime, limit: int) -> list[Timer]:
        stmt = (
            select(Timer)
            .where(Timer.status == TimerStatus.PENDING.value, Timer.due_at <= now)
            .order_by(Timer.due_at, Timer.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def mark_fired(self, timer: Timer, *, now: datetime) -> None:
        timer.status = TimerStatus.FIRED.value
        timer.fired_at = now
        await self.db.flush()

    async def pending_for_subject(self, subject_type: str, subject_id: uuid.UUID) -> list[Timer]:
        stmt = (
            select(Timer)
            .where(
                Timer.subject_type == subject_type,
                Timer.subject_id == subject_id,
                Timer.status == TimerStatus.PENDING.value,
            )
            .order_by(Timer.due_at)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def tenants_with_due(self, *, now: datetime, max_tenants: int) -> list[uuid.UUID]:
        rows = await self.db.execute(
            text("SELECT due_timer_tenants(:at, :n)"), {"at": now, "n": max_tenants}
        )
        return [r[0] for r in rows]


class IdempotencyRepository(BaseRepository[IdempotencyRecord]):
    model = IdempotencyRecord

    async def find_live(self, key: str, *, now: datetime) -> IdempotencyRecord | None:
        stmt = select(IdempotencyRecord).where(
            IdempotencyRecord.key == key, IdempotencyRecord.expires_at > now
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def purge_expired(self, *, now: datetime) -> int:
        stmt = (
            delete(IdempotencyRecord)
            .where(IdempotencyRecord.expires_at <= now)
            .returning(IdempotencyRecord.id)
        )
        return len((await self.db.execute(stmt)).all())

    async def count(self) -> int:
        return (await self.db.execute(select(func.count(IdempotencyRecord.id)))).scalar_one()
