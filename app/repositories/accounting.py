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
from app.core.accounting_constants import ConnectionStatus, SyncStatus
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
                AccountingSyncItem.status == SyncStatus.WAITING.value,
                AccountingSyncItem.error_code.in_(list(codes)),
            )
            .values(
                status=SyncStatus.PENDING.value,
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
