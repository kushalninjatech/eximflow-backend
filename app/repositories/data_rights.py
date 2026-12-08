"""Tenant data rights (ADR 0068): requests, the per-table export reader and the workspace purge.

Everything here runs inside one tenant's RLS transaction (`tenant_session`), so a statement can
only ever see or delete that tenant's rows; the purge also names the tenant id in every DELETE as a
second guard. Tables are discovered from the model metadata: every table with a `tenant_id` column
is exported and purged, so a module added later is covered without changes here (a test checks
that every tenant table is listed).
"""

from __future__ import annotations

import base64
import uuid
from collections.abc import AsyncIterator, Callable, Iterable, Sequence
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import Enum
from typing import Any

from sqlalchemy import Table, delete, func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Mapper

from app.core.constants import DataRequestKind, DataRequestStatus, TenantStatus
from app.core.document_constants import DocumentStatus
from app.core.tenancy import TenantContext
from app.db.base import Base
from app.db.session import SessionMaker, tenant_session
from app.models.data_rights import TenantDataRequest
from app.models.document import Document
from app.models.membership import Membership
from app.models.tenant import Tenant
from app.models.user import User
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.base import BaseRepository
from app.repositories.reliability import TimerRepository

# Kept by the purge: the deletion request is the record that the workspace was deleted.
PURGE_KEEPS = frozenset({TenantDataRequest.__tablename__})
# Not exported: the export bookkeeping itself.
EXPORT_SKIPS = frozenset({TenantDataRequest.__tablename__})
# Credentials are never exported (ADR 0146-0147): the column is written as null.
EXPORT_OMITS: dict[str, frozenset[str]] = {
    "webhook_subscriptions": frozenset({"secret", "previous_secret"}),
    "api_keys": frozenset({"secret_hash"}),
    # --- #108 phone approval buttons: the hash of a one-time token never leaves (ADR 0463)
    "approval_action_tokens": frozenset({"token_hash"}),
}
# Documents that are only placeholders, with no file of record.
_NOT_RECORDS = (DocumentStatus.NOT_STARTED, DocumentStatus.REQUESTED, DocumentStatus.DRAFT)


def tenant_tables() -> list[Table]:
    """Every tenant-owned table, parents before children (FK order)."""
    return [t for t in Base.metadata.sorted_tables if "tenant_id" in t.c]


def _mappers_by_table() -> dict[str, Mapper[Any]]:
    out: dict[str, Mapper[Any]] = {}
    for mapper in Base.registry.mappers:
        table = mapper.local_table
        if isinstance(table, Table):
            out.setdefault(table.name, mapper)
    return out


def jsonable(value: Any) -> Any:
    """One column value as JSON (ids and timestamps as strings, money as a decimal string)."""
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, uuid.UUID | Decimal):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, bytes | bytearray | memoryview):
        return base64.b64encode(bytes(value)).decode()
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [jsonable(v) for v in value]
    return str(value)


class TenantDataRequestRepository(BaseRepository[TenantDataRequest]):
    model = TenantDataRequest

    async def list_recent(self, *, limit: int = 50) -> Sequence[TenantDataRequest]:
        stmt = (
            select(TenantDataRequest)
            .order_by(TenantDataRequest.created_at.desc(), TenantDataRequest.id.desc())
            .limit(limit)
        )
        return (await self.db.execute(stmt)).scalars().all()

    async def active(self, kind: DataRequestKind) -> TenantDataRequest | None:
        live = (
            (DataRequestStatus.QUEUED, DataRequestStatus.RUNNING)
            if kind is DataRequestKind.EXPORT
            else (DataRequestStatus.SCHEDULED, DataRequestStatus.RUNNING)
        )
        stmt = select(TenantDataRequest).where(
            TenantDataRequest.kind == kind.value,
            TenantDataRequest.status.in_([s.value for s in live]),
        )
        return (await self.db.execute(stmt)).scalars().first()


@dataclass(frozen=True)
class TableDump:
    table: str
    rows: list[dict[str, Any]]


@dataclass(frozen=True)
class ExportedDocument:
    id: uuid.UUID
    storage_key: str
    filename: str


class TenantExportReader:
    """Reads every tenant table as entities (so encrypted columns come back decrypted, ADR 0067)."""

    def __init__(self, db: AsyncSession, *, batch: int = 1000) -> None:
        self.db = db
        self.batch = batch

    async def tables(self, ctx: TenantContext) -> AsyncIterator[TableDump]:
        mappers = _mappers_by_table()
        for table in tenant_tables():
            if table.name in EXPORT_SKIPS:
                continue
            mapper = mappers.get(table.name)
            if mapper is None:
                continue
            omit = EXPORT_OMITS.get(table.name, frozenset())
            columns = [(attr.key, attr) for attr in mapper.column_attrs]
            entity = mapper.class_
            pk = list(mapper.primary_key)
            stmt = (
                select(entity)
                .where(table.c.tenant_id == ctx.tenant_id)
                .order_by(*pk)
                .execution_options(yield_per=self.batch)
            )
            result = await self.db.stream_scalars(stmt)
            chunk: list[dict[str, Any]] = []
            async for row in result:
                chunk.append(
                    {
                        key: None if key in omit else jsonable(getattr(row, key))
                        for key, _ in columns
                    }
                )
                if len(chunk) >= self.batch:
                    yield TableDump(table.name, chunk)
                    chunk = []
            yield TableDump(table.name, chunk)

    async def workspace(self, ctx: TenantContext) -> dict[str, Any]:
        tenant = await self.db.get(Tenant, ctx.tenant_id)
        assert tenant is not None
        return {c.key: jsonable(getattr(tenant, c.key)) for c in Tenant.__mapper__.column_attrs}

    async def members(self) -> list[dict[str, Any]]:
        """The workspace's people (from the global users table, only those with a membership)."""
        stmt = select(User.id, User.email, User.full_name).join(
            Membership, Membership.user_id == User.id
        )
        return [
            {"id": str(r.id), "email": r.email, "full_name": r.full_name}
            for r in (await self.db.execute(stmt)).all()
        ]

    async def documents(self) -> list[ExportedDocument]:
        stmt = select(Document.id, Document.storage_key, Document.original_filename).order_by(
            Document.id
        )
        return [
            ExportedDocument(r.id, r.storage_key, r.original_filename)
            for r in (await self.db.execute(stmt)).all()
        ]


@dataclass(frozen=True)
class RetainedDocument:
    id: uuid.UUID
    storage_key: str
    retain_until: date


class TenantPurgeRepository:
    """Deletes one workspace's rows. Statutory documents are kept, unlinked, until their date."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def allow_frozen_deletes(self, ctx: TenantContext) -> None:
        """Lets the rule-pack freeze triggers accept this tenant's deletes in this transaction."""
        await self.db.execute(
            text("SELECT set_config('app.tenant_purge', :t, true)"), {"t": str(ctx.tenant_id)}
        )

    async def retain_statutory(
        self, retain_until: Callable[[str, date], date | None], today: date
    ) -> list[RetainedDocument]:
        """Marks current statutory documents with their retention date and unlinks them from
        everything that is about to be deleted. Documents already past their date aren't kept."""
        stmt = select(
            Document.id,
            Document.storage_key,
            Document.document_type_code,
            Document.issued_on,
            Document.received_at,
            Document.created_at,
            Document.retain_until,
        ).where(Document.is_current, Document.status.not_in([s.value for s in _NOT_RECORDS]))
        kept: list[RetainedDocument] = []
        for row in (await self.db.execute(stmt)).all():
            until = row.retain_until
            if until is None:
                issued = row.issued_on or (row.received_at or row.created_at).date()
                until = retain_until(row.document_type_code, issued)
            if until is not None and until > today:
                kept.append(RetainedDocument(row.id, row.storage_key, until))
        for start in range(0, len(kept), 500):
            batch = kept[start : start + 500]
            for doc in batch:
                await self.db.execute(
                    update(Document)
                    .where(Document.id == doc.id)
                    .values(
                        retain_until=doc.retain_until,
                        shipment_id=None,
                        sales_order_id=None,
                        purchase_order_id=None,
                        received_via_message_id=None,
                        supersedes_id=None,
                    )
                )
        return kept

    async def delete_rows(
        self, ctx: TenantContext, *, keep_documents: Iterable[uuid.UUID]
    ) -> dict[str, int]:
        """Deletes every row of the tenant in every tenant table, children first. Returns rows
        deleted per table (counts only)."""
        keep = list(keep_documents)
        counts: dict[str, int] = {}
        for table in reversed(tenant_tables()):
            if table.name in PURGE_KEEPS:
                continue
            stmt = delete(table).where(table.c.tenant_id == ctx.tenant_id)
            if table.name == Document.__tablename__ and keep:
                stmt = stmt.where(table.c.id.not_in(keep))
            result = await self.db.execute(stmt)
            rowcount = getattr(result, "rowcount", 0) or 0
            if rowcount:
                counts[table.name] = int(rowcount)
        return counts

    async def tombstone_tenant(self, ctx: TenantContext) -> None:
        """The tenant row stays (ids in logs and the deletion record point at it) with nothing
        that identifies the company, and no way to sign in to it."""
        await self.db.execute(
            update(Tenant)
            .where(Tenant.id == ctx.tenant_id)
            .values(
                status=TenantStatus.DELETED.value,
                name="Deleted workspace",
                slug=f"deleted-{ctx.tenant_id}",
                external_org_id=None,
            )
        )

    async def expired_documents(self, today: date) -> list[RetainedDocument]:
        stmt = select(Document.id, Document.storage_key, Document.retain_until).where(
            Document.retain_until.is_not(None), Document.retain_until <= today
        )
        return [
            RetainedDocument(r.id, r.storage_key, r.retain_until)
            for r in (await self.db.execute(stmt)).all()
        ]

    async def delete_documents(self, ids: Sequence[uuid.UUID]) -> int:
        if not ids:
            return 0
        result = await self.db.execute(delete(Document).where(Document.id.in_(list(ids))))
        return int(getattr(result, "rowcount", 0) or 0)

    async def remaining_retained(self) -> tuple[int, date | None]:
        row = (
            await self.db.execute(
                select(func.count(), func.max(Document.retain_until)).where(
                    Document.retain_until.is_not(None)
                )
            )
        ).one()
        return int(row[0]), row[1]

    async def retained_keys(self) -> set[str]:
        stmt = select(Document.storage_key).where(Document.retain_until.is_not(None))
        return set((await self.db.execute(stmt)).scalars())

    async def count_rows(self, ctx: TenantContext) -> dict[str, int]:
        """Rows per tenant table (tests and the deletion summary)."""
        counts: dict[str, int] = {}
        for table in tenant_tables():
            n = await self.db.scalar(
                select(func.count()).select_from(table).where(table.c.tenant_id == ctx.tenant_id)
            )
            counts[table.name] = int(n or 0)
        return counts


@dataclass
class DataRightsRepositories:
    requests: TenantDataRequestRepository
    export: TenantExportReader
    purge: TenantPurgeRepository
    audit: AuditRepository
    events: EventRepository
    timers: TimerRepository
    db: AsyncSession

    @classmethod
    def on(cls, db: AsyncSession) -> DataRightsRepositories:
        return cls(
            TenantDataRequestRepository(db),
            TenantExportReader(db),
            TenantPurgeRepository(db),
            AuditRepository(db),
            EventRepository(db),
            TimerRepository(db),
            db,
        )

    async def tenant(self, tenant_id: uuid.UUID) -> Tenant | None:
        return await self.db.get(Tenant, tenant_id)

    async def flush(self) -> None:
        await self.db.flush()


type DataRightsScope = Callable[
    [TenantContext], AbstractAsyncContextManager[DataRightsRepositories]
]


def data_rights_scope(sessions: SessionMaker) -> DataRightsScope:
    """One short tenant transaction per `async with` (background export and purge)."""

    @asynccontextmanager
    async def scope(ctx: TenantContext) -> AsyncIterator[DataRightsRepositories]:
        async with tenant_session(ctx, sessions) as session:
            yield DataRightsRepositories.on(session)

    return scope
