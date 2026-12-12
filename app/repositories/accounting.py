"""Accounting sync storage (ADR 0395). Tenant-scoped like every repository: RLS filters each query.

The records documents are built from are read through the same reads Tally's vouchers use
(`TallySourceRepository`: invoices, notes, payments, allocations, parties, rates, the
opening-balance import check), so both ledgers see a record the same way.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import copy
from app.core.accounting_constants import AccountingSyncStatus, ConnectionStatus
from app.core.exceptions import ConflictError
from app.core.ids import new_id
from app.models.accounting import AccountingConnection, AccountingMapping, AccountingSyncItem
from app.models.tally import TallySettings
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.base import BaseRepository
from app.repositories.tally import TallySourceRepository

ALREADY_CONNECTED = "accounting_already_connected"
_ACTIVE_INDEX = "uq_accounting_connections_active"


def _one_ledger(exc: IntegrityError) -> Exception:
    """Another connection became active between the service's check and this write (the partial
    unique index caught it): the same 409 the check gives."""
    if _ACTIVE_INDEX not in str(exc.orig):
        return exc
    return ConflictError(
        copy.ACCOUNTING["already_connected_race"], details={"code": ALREADY_CONNECTED}
    )


class AccountingConnectionRepository(BaseRepository[AccountingConnection]):
    model = AccountingConnection

    async def add(self, obj: AccountingConnection) -> AccountingConnection:
        try:
            return await super().add(obj)
        except IntegrityError as exc:
            raise _one_ledger(exc) from exc

    async def flush(self) -> None:
        try:
            await super().flush()
        except IntegrityError as exc:
            raise _one_ledger(exc) from exc

    async def active(self, *, lock: bool = False) -> AccountingConnection | None:
        """The workspace's books: the one connection that is not disconnected."""
        stmt = select(AccountingConnection).where(
            AccountingConnection.status != ConnectionStatus.DISCONNECTED.value
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def by_provider(
        self, provider: str, *, lock: bool = False
    ) -> AccountingConnection | None:
        stmt = select(AccountingConnection).where(AccountingConnection.provider == provider)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()


class AccountingMappingRepository(BaseRepository[AccountingMapping]):
    model = AccountingMapping

    async def lookup(self, provider: str, kind: str, local_key: str) -> AccountingMapping | None:
        stmt = select(AccountingMapping).where(
            AccountingMapping.provider == provider,
            AccountingMapping.kind == kind,
            AccountingMapping.local_key == local_key,
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def for_provider(self, provider: str) -> builtins.list[AccountingMapping]:
        stmt = (
            select(AccountingMapping)
            .where(AccountingMapping.provider == provider)
            .order_by(AccountingMapping.kind, AccountingMapping.local_key)
        )
        return list((await self.db.execute(stmt)).scalars())


class AccountingSyncItemRepository(BaseRepository[AccountingSyncItem]):
    model = AccountingSyncItem

    async def get_one(self, item_id: uuid.UUID, *, lock: bool = False) -> AccountingSyncItem | None:
        stmt = select(AccountingSyncItem).where(AccountingSyncItem.id == item_id)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def by_key(self, key: str, *, lock: bool = False) -> AccountingSyncItem | None:
        stmt = select(AccountingSyncItem).where(AccountingSyncItem.idempotency_key == key)
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def ensure(self, values: dict[str, Any]) -> tuple[AccountingSyncItem, bool]:
        """Insert once per idempotency key; (item, created). Ids are UUIDv7, so items queued
        in one transaction (same `created_at`) still sort in the order they were queued."""
        stmt = (
            insert(AccountingSyncItem)
            .values(id=new_id(), **values)
            .on_conflict_do_nothing(index_elements=["idempotency_key"])
            .returning(AccountingSyncItem.id)
        )
        inserted = (await self.db.execute(stmt)).scalar_one_or_none()
        if inserted is None:
            existing = await self.by_key(str(values["idempotency_key"]), lock=True)
            assert existing is not None
            return existing, False
        item = await self.db.get(AccountingSyncItem, inserted)
        assert item is not None
        return item, True

    async def for_record(
        self,
        provider: str,
        record_type: str,
        record_id: uuid.UUID,
        *,
        action: str | None = None,
        lock: bool = False,
    ) -> builtins.list[AccountingSyncItem]:
        """The record's items at one provider, oldest first."""
        stmt = select(AccountingSyncItem).where(
            AccountingSyncItem.record_type == record_type,
            AccountingSyncItem.record_id == record_id,
            AccountingSyncItem.provider == provider,
        )
        if action is not None:
            stmt = stmt.where(AccountingSyncItem.action == action)
        stmt = stmt.order_by(AccountingSyncItem.created_at, AccountingSyncItem.id)
        if lock:
            stmt = stmt.with_for_update()
        return list((await self.db.execute(stmt)).scalars())

    async def requeue_waiting(self, provider: str, codes: Iterable[str], now: datetime) -> int:
        """Items waiting for one of these reasons try again (after a mapping or a reconnect)."""
        stmt = (
            update(AccountingSyncItem)
            .where(
                AccountingSyncItem.provider == provider,
                AccountingSyncItem.status == AccountingSyncStatus.WAITING.value,
                AccountingSyncItem.error_code.in_(list(codes)),
            )
            .values(
                status=AccountingSyncStatus.PENDING.value,
                next_attempt_at=now,
                error_code=None,
                error_message=None,
            )
            .returning(AccountingSyncItem.id)
            .execution_options(synchronize_session="fetch")
        )
        return len((await self.db.execute(stmt)).all())


class AccountingSourceRepository(TallySourceRepository):
    """The records documents are built from (the reads Tally's vouchers use), and whether Tally
    sync is on (one ledger at a time)."""

    async def tally_enabled(self) -> bool:
        stmt = select(TallySettings.enabled).limit(1)
        return bool((await self.db.execute(stmt)).scalar_one_or_none())


@dataclass(frozen=True)
class AccountingRepositories:
    connections: AccountingConnectionRepository
    mappings: AccountingMappingRepository
    items: AccountingSyncItemRepository
    sources: AccountingSourceRepository
    # A connection's changes are audited and announced (the engine flags `needs_reconnect`).
    audit: AuditRepository
    events: EventRepository

    @classmethod
    def on(cls, db: AsyncSession) -> AccountingRepositories:
        return cls(
            connections=AccountingConnectionRepository(db),
            mappings=AccountingMappingRepository(db),
            items=AccountingSyncItemRepository(db),
            sources=AccountingSourceRepository(db),
            audit=AuditRepository(db),
            events=EventRepository(db),
        )


# --- #329 accounting integrations API
class AccountingSyncLogRepository(AccountingSyncItemRepository):
    """The accounting page's reads (status counts, the sync log) and the sender's queue."""

    async def counts(self, provider: str, *, done_since: datetime) -> dict[str, int]:
        """Items per status at `provider`, plus `done_today` (done since `done_since`)."""
        from sqlalchemy import func

        stmt = (
            select(AccountingSyncItem.status, func.count())
            .where(AccountingSyncItem.provider == provider)
            .group_by(AccountingSyncItem.status)
        )
        out = {str(s): int(n) for s, n in (await self.db.execute(stmt)).all()}
        done = select(func.count()).where(
            AccountingSyncItem.provider == provider,
            AccountingSyncItem.status == AccountingSyncStatus.DONE.value,
            AccountingSyncItem.done_at >= done_since,
        )
        out["done_today"] = int((await self.db.execute(done)).scalar_one())
        return out

    async def last_success_at(self, provider: str) -> datetime | None:
        from sqlalchemy import func

        stmt = select(func.max(AccountingSyncItem.done_at)).where(
            AccountingSyncItem.provider == provider,
            AccountingSyncItem.status == AccountingSyncStatus.DONE.value,
        )
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self, provider: str, *, status: str | None, cursor: str | None, limit: int | None
    ) -> tuple[builtins.list[AccountingSyncItem], str | None]:
        """The provider's items, newest first (keyset pages)."""
        stmt = select(AccountingSyncItem).where(AccountingSyncItem.provider == provider)
        if status is not None:
            stmt = stmt.where(AccountingSyncItem.status == status)
        return await self.page(
            stmt,
            sort=[AccountingSyncItem.created_at, AccountingSyncItem.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    async def due(
        self, provider: str, *, now: datetime, limit: int
    ) -> builtins.list[AccountingSyncItem]:
        """Pending items due now, oldest first, locked (concurrent senders skip them)."""
        stmt = (
            select(AccountingSyncItem)
            .where(
                AccountingSyncItem.provider == provider,
                AccountingSyncItem.status == AccountingSyncStatus.PENDING.value,
                AccountingSyncItem.next_attempt_at <= now,
            )
            .order_by(AccountingSyncItem.next_attempt_at, AccountingSyncItem.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def record_refs(self, items: Iterable[AccountingSyncItem]) -> dict[uuid.UUID, str]:
        """Human references of the items' records in one query per kind: invoice and note
        numbers, the customer's name for a contact."""
        from app.models.party import Party
        from app.models.payments import Invoice, InvoiceNote

        by_type: dict[str, set[uuid.UUID]] = {}
        for item in items:
            by_type.setdefault(item.record_type, set()).add(item.record_id)
        out: dict[uuid.UUID, str] = {}
        invoices = by_type.get("invoice")
        if invoices:
            rows = await self.db.execute(
                select(Invoice.id, Invoice.ref).where(Invoice.id.in_(list(invoices)))
            )
            out.update({i: r for i, r in rows.all() if r})
        notes = by_type.get("credit_note", set()) | by_type.get("debit_note", set())
        if notes:
            rows = await self.db.execute(
                select(InvoiceNote.id, InvoiceNote.ref).where(InvoiceNote.id.in_(list(notes)))
            )
            out.update({i: r for i, r in rows.all() if r})
        contacts = by_type.get("contact")
        if contacts:
            rows = await self.db.execute(
                select(Party.id, Party.legal_name).where(Party.id.in_(list(contacts)))
            )
            out.update({i: r for i, r in rows.all() if r})
        return out

    async def outbox_attempts(self, idempotency_key: str) -> int:
        """Attempts the outbox has made on the item sending `idempotency_key` (0 if none)."""
        from app.models.outbox import OutboxItem

        stmt = select(OutboxItem.attempts).where(OutboxItem.idempotency_key == idempotency_key)
        return int((await self.db.execute(stmt)).scalar_one_or_none() or 0)

    async def outbox_key_taken(self, key: str) -> bool:
        from app.models.outbox import OutboxItem

        stmt = select(OutboxItem.id).where(OutboxItem.idempotency_key == key).limit(1)
        return (await self.db.execute(stmt)).first() is not None

    @staticmethod
    def _live_push(item_key: object) -> Any:
        """An outbox item still to be sent (pending or being sent) for the sync item's key:
        its own key, or `<key>#<suffix>` for a later send."""
        from sqlalchemy import exists, func, or_

        from app.core.constants import OutboxStatus
        from app.models.outbox import OutboxItem

        prefix = func.concat(item_key, "#")
        return exists().where(
            OutboxItem.status.in_([OutboxStatus.PENDING.value, OutboxStatus.DISPATCHING.value]),
            or_(
                OutboxItem.idempotency_key == item_key,
                func.left(OutboxItem.idempotency_key, func.length(prefix)) == prefix,
            ),
        )

    async def has_live_push(self, item: AccountingSyncItem) -> bool:
        stmt = select(self._live_push(item.idempotency_key))
        return bool((await self.db.execute(stmt)).scalar())

    async def stuck_sending(
        self, provider: str, *, limit: int
    ) -> builtins.list[AccountingSyncItem]:
        """Items left `sending` with no outbox item still to send them (the outbox gave up, or
        its item is gone): nothing will ever record their answer. Locked, skip-locked."""
        stmt = (
            select(AccountingSyncItem)
            .where(
                AccountingSyncItem.provider == provider,
                AccountingSyncItem.status == AccountingSyncStatus.SENDING.value,
                ~self._live_push(AccountingSyncItem.idempotency_key),
            )
            .order_by(AccountingSyncItem.updated_at, AccountingSyncItem.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        return list((await self.db.execute(stmt)).scalars())


# --- end #329
