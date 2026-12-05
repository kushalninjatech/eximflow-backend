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
from typing import Any, cast

from sqlalchemy import Table, bindparam, delete, func, select, text, update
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


# --- #73 retention per record type (ADR 0282)
# isort: split
from app.models.customs import CustomsDeclaration  # noqa: E402
from app.models.document import DocumentType  # noqa: E402
from app.models.entity import LegalEntity  # noqa: E402
from app.models.orders import PurchaseOrder, SalesOrder  # noqa: E402
from app.models.shipment import Shipment  # noqa: E402
from app.models.shipment_execution import TransportDocument  # noqa: E402

_CANCELLED_DECLARATION = "cancelled"


@dataclass(frozen=True)
class RetentionRecord:
    """A current document of record, with what its retention depends on."""

    id: uuid.UUID
    document_type: str
    category: str
    record_date: date
    direction: str | None  # of its shipment, else its sales or purchase order
    entity_country: str | None  # the legal entity of its shipment or order
    fiscal_year_start_month: int | None
    shipment_id: uuid.UUID | None


@dataclass(frozen=True)
class DeclarationDates:
    shipment_id: uuid.UUID
    country: str
    direction: str
    declared_on: date | None
    cleared_on: date | None
    exited_on: date | None


@dataclass(frozen=True)
class StoredRetention:
    id: uuid.UUID
    retain_until: date
    basis: str
    start_assumed: bool


@dataclass(frozen=True)
class RetentionSummaryRow:
    document_type: str
    basis: str
    count: int
    retain_until_max: date
    start_assumed: bool


class RetentionRepository:
    """Per-document retention of a workspace being deleted (ADR 0282): reads what the decision
    needs, stores `retain_until` with its basis, and keeps or releases the documents."""

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def records(self, *, missing_only: bool) -> list[RetentionRecord]:
        """Current documents of record (one query); `missing_only`: those without a decision."""
        entity_id = func.coalesce(Shipment.entity_id, SalesOrder.entity_id, PurchaseOrder.entity_id)
        stmt = (
            select(
                Document.id,
                Document.document_type_code,
                DocumentType.category,
                Document.issued_on,
                Document.received_at,
                Document.created_at,
                func.coalesce(
                    Shipment.trade_direction,
                    SalesOrder.trade_direction,
                    PurchaseOrder.trade_direction,
                ).label("direction"),
                LegalEntity.country,
                LegalEntity.fiscal_year_start_month,
                Document.shipment_id,
            )
            .join(DocumentType, DocumentType.code == Document.document_type_code)
            .outerjoin(Shipment, Shipment.id == Document.shipment_id)
            .outerjoin(SalesOrder, SalesOrder.id == Document.sales_order_id)
            .outerjoin(PurchaseOrder, PurchaseOrder.id == Document.purchase_order_id)
            .outerjoin(LegalEntity, LegalEntity.id == entity_id)
            .where(Document.is_current, Document.status.not_in([s.value for s in _NOT_RECORDS]))
        )
        if missing_only:
            stmt = stmt.where(Document.retain_until.is_(None))
        return [
            RetentionRecord(
                id=r.id,
                document_type=r.document_type_code,
                category=r.category,
                record_date=r.issued_on or (r.received_at or r.created_at).date(),
                direction=r.direction,
                entity_country=r.country,
                fiscal_year_start_month=r.fiscal_year_start_month,
                shipment_id=r.shipment_id,
            )
            for r in (await self.db.execute(stmt)).all()
        ]

    async def default_entity(self) -> tuple[str, int] | None:
        """(country, fiscal year start month) of the workspace's default legal entity."""
        row = (
            await self.db.execute(
                select(LegalEntity.country, LegalEntity.fiscal_year_start_month)
                .where(LegalEntity.is_default)
                .limit(1)
            )
        ).first()
        return (row.country, row.fiscal_year_start_month) if row is not None else None

    async def declarations(self, shipment_ids: Sequence[uuid.UUID]) -> list[DeclarationDates]:
        """The shipments' customs declarations that aren't cancelled."""
        if not shipment_ids:
            return []
        stmt = select(
            CustomsDeclaration.shipment_id,
            CustomsDeclaration.country,
            CustomsDeclaration.trade_direction,
            CustomsDeclaration.declaration_date,
            CustomsDeclaration.cleared_on,
            CustomsDeclaration.exited_on,
        ).where(
            CustomsDeclaration.shipment_id.in_(list(shipment_ids)),
            CustomsDeclaration.status != _CANCELLED_DECLARATION,
        )
        return [
            DeclarationDates(
                r.shipment_id,
                r.country,
                r.trade_direction,
                r.declaration_date,
                r.cleared_on,
                r.exited_on,
            )
            for r in (await self.db.execute(stmt)).all()
        ]

    async def on_board_dates(self, shipment_ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, date]:
        """The latest on-board date of each shipment's transport documents."""
        if not shipment_ids:
            return {}
        stmt = (
            select(TransportDocument.shipment_id, func.max(TransportDocument.on_board_date))
            .where(
                TransportDocument.shipment_id.in_(list(shipment_ids)),
                TransportDocument.on_board_date.is_not(None),
            )
            .group_by(TransportDocument.shipment_id)
        )
        return {r[0]: r[1] for r in (await self.db.execute(stmt)).all() if r[1] is not None}

    async def store(self, decisions: Sequence[StoredRetention]) -> None:
        table = cast(Table, Document.__table__)
        stmt = (
            update(table)
            .where(table.c.id == bindparam("b_id"))
            .values(
                retain_until=bindparam("b_until"),
                retention_basis=bindparam("b_basis"),
                retention_start_assumed=bindparam("b_assumed"),
            )
        )
        for start in range(0, len(decisions), 500):
            await self.db.execute(
                stmt,
                [
                    {
                        "b_id": d.id,
                        "b_until": d.retain_until,
                        "b_basis": d.basis,
                        "b_assumed": d.start_assumed,
                    }
                    for d in decisions[start : start + 500]
                ],
            )

    async def clear(self) -> int:
        """Forgets every stored decision (a cancelled deletion)."""
        result = await self.db.execute(
            update(Document)
            .where(Document.retain_until.is_not(None))
            .values(retain_until=None, retention_basis=None, retention_start_assumed=False)
        )
        return int(getattr(result, "rowcount", 0) or 0)

    async def keep(self, today: date) -> list[RetainedDocument]:
        """Current documents of record whose retention runs through `today` or later, unlinked from
        everything that is about to be deleted."""
        stmt = select(Document.id, Document.storage_key, Document.retain_until).where(
            Document.is_current,
            Document.status.not_in([s.value for s in _NOT_RECORDS]),
            Document.retain_until.is_not(None),
            Document.retain_until >= today,
        )
        kept = [
            RetainedDocument(r.id, r.storage_key, r.retain_until)
            for r in (await self.db.execute(stmt)).all()
        ]
        for start in range(0, len(kept), 500):
            await self.db.execute(
                update(Document)
                .where(Document.id.in_([d.id for d in kept[start : start + 500]]))
                .values(
                    shipment_id=None,
                    sales_order_id=None,
                    purchase_order_id=None,
                    quotation_id=None,
                    received_via_message_id=None,
                    supersedes_id=None,
                )
            )
        return kept

    async def expired(self, today: date) -> list[RetainedDocument]:
        """Retained documents whose retention ended before `today`."""
        stmt = select(Document.id, Document.storage_key, Document.retain_until).where(
            Document.retain_until.is_not(None), Document.retain_until < today
        )
        return [
            RetainedDocument(r.id, r.storage_key, r.retain_until)
            for r in (await self.db.execute(stmt)).all()
        ]

    async def kept_keys(self, today: date) -> set[str]:
        """Files of documents still retained on `today` (files are shared by content)."""
        stmt = select(Document.storage_key).where(
            Document.retain_until.is_not(None), Document.retain_until >= today
        )
        return set((await self.db.execute(stmt)).scalars())

    async def summary(self, today: date) -> list[RetentionSummaryRow]:
        """Documents kept per type and basis, counting retention that runs through `today`."""
        stmt = (
            select(
                Document.document_type_code,
                Document.retention_basis,
                func.count(),
                func.max(Document.retain_until),
                func.bool_or(Document.retention_start_assumed),
            )
            .where(Document.retain_until.is_not(None), Document.retain_until >= today)
            .group_by(Document.document_type_code, Document.retention_basis)
            .order_by(Document.document_type_code, Document.retention_basis)
        )
        return [
            RetentionSummaryRow(r[0], r[1] or "default", int(r[2]), r[3], bool(r[4]))
            for r in (await self.db.execute(stmt)).all()
        ]


# --- end #73
