"""Data access for realisation requests (ADR 0375). Tenant-scoped by RLS; the list is
keyset-paginated newest first; a page loads its invoices, links, record references and credit
notes in a fixed number of queries."""

from __future__ import annotations

import builtins
import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import select

from app.models.payments import Invoice, InvoiceNote, RealisationRecord
from app.models.realisation_request import (
    RealisationRequest,
    RealisationRequestInvoice,
    RealisationRequestLink,
)
from app.repositories.base import BaseRepository


@dataclass(frozen=True)
class LiveConflict:
    """A draft or sent request of the same kind that already covers an invoice or a record."""

    request_ref: str
    request_status: str
    invoice_id: uuid.UUID | None = None
    realisation_id: uuid.UUID | None = None


class RealisationRequestRepository(BaseRepository[RealisationRequest]):
    model = RealisationRequest

    async def get_one(
        self, request_id: uuid.UUID, *, lock: bool = False
    ) -> RealisationRequest | None:
        stmt = select(RealisationRequest).where(
            RealisationRequest.id == request_id, RealisationRequest.archived_at.is_(None)
        )
        if lock:
            stmt = stmt.with_for_update()
        return (await self.db.execute(stmt)).scalar_one_or_none()

    async def search(
        self,
        *,
        kind: str | None,
        statuses: Sequence[str] | None,
        realisation_id: uuid.UUID | None,
        invoice_id: uuid.UUID | None,
        cursor: str | None,
        limit: int | None,
    ) -> tuple[builtins.list[RealisationRequest], str | None]:
        stmt = select(RealisationRequest).where(RealisationRequest.archived_at.is_(None))
        if kind is not None:
            stmt = stmt.where(RealisationRequest.kind == kind)
        if statuses:
            stmt = stmt.where(RealisationRequest.status.in_(statuses))
        if realisation_id is not None:
            linked = select(RealisationRequestLink.request_id).where(
                RealisationRequestLink.realisation_id == realisation_id
            )
            stmt = stmt.where(RealisationRequest.id.in_(linked))
        if invoice_id is not None:
            covered = select(RealisationRequestInvoice.request_id).where(
                RealisationRequestInvoice.invoice_id == invoice_id
            )
            stmt = stmt.where(RealisationRequest.id.in_(covered))
        return await self.page(
            stmt,
            sort=[RealisationRequest.created_at, RealisationRequest.id],
            cursor=cursor,
            limit=limit,
            descending=True,
        )

    # ---------------------------------------------------------------- what a request covers

    async def add_invoice(self, row: RealisationRequestInvoice) -> None:
        self.db.add(row)

    async def add_link(self, row: RealisationRequestLink) -> None:
        self.db.add(row)

    async def invoice_rows(
        self, request_ids: Sequence[uuid.UUID], *, lock: bool = False
    ) -> dict[uuid.UUID, builtins.list[RealisationRequestInvoice]]:
        out: dict[uuid.UUID, builtins.list[RealisationRequestInvoice]] = defaultdict(list)
        if not request_ids:
            return out
        stmt = (
            select(RealisationRequestInvoice)
            .where(RealisationRequestInvoice.request_id.in_(request_ids))
            .order_by(RealisationRequestInvoice.request_id, RealisationRequestInvoice.position)
        )
        if lock:
            stmt = stmt.with_for_update()
        for row in (await self.db.execute(stmt)).scalars():
            out[row.request_id].append(row)
        return out

    async def link_rows(
        self, request_ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.list[RealisationRequestLink]]:
        out: dict[uuid.UUID, builtins.list[RealisationRequestLink]] = defaultdict(list)
        if not request_ids:
            return out
        stmt = (
            select(RealisationRequestLink)
            .where(RealisationRequestLink.request_id.in_(request_ids))
            .order_by(RealisationRequestLink.created_at, RealisationRequestLink.id)
        )
        for row in (await self.db.execute(stmt)).scalars():
            out[row.request_id].append(row)
        return out

    async def live_conflicts(
        self,
        *,
        kind: str,
        statuses: Sequence[str],
        invoice_ids: Sequence[uuid.UUID],
        realisation_ids: Sequence[uuid.UUID],
        exclude: uuid.UUID | None = None,
    ) -> builtins.list[LiveConflict]:
        """Live requests of `kind` that already cover one of these invoices or records."""
        out: builtins.list[LiveConflict] = []
        live = [
            RealisationRequest.kind == kind,
            RealisationRequest.status.in_(statuses),
            RealisationRequest.archived_at.is_(None),
        ]
        if exclude is not None:
            live.append(RealisationRequest.id != exclude)
        if invoice_ids:
            stmt = (
                select(
                    RealisationRequest.ref,
                    RealisationRequest.status,
                    RealisationRequestInvoice.invoice_id,
                )
                .join(
                    RealisationRequestInvoice,
                    RealisationRequestInvoice.request_id == RealisationRequest.id,
                )
                .where(*live, RealisationRequestInvoice.invoice_id.in_(invoice_ids))
                .order_by(RealisationRequest.ref)
            )
            out += [
                LiveConflict(r[0], r[1], invoice_id=r[2])
                for r in (await self.db.execute(stmt)).all()
            ]
        if realisation_ids:
            stmt2 = (
                select(
                    RealisationRequest.ref,
                    RealisationRequest.status,
                    RealisationRequestLink.realisation_id,
                )
                .join(
                    RealisationRequestLink,
                    RealisationRequestLink.request_id == RealisationRequest.id,
                )
                .where(*live, RealisationRequestLink.realisation_id.in_(realisation_ids))
                .order_by(RealisationRequest.ref)
            )
            out += [
                LiveConflict(r[0], r[1], realisation_id=r[2])
                for r in (await self.db.execute(stmt2)).all()
            ]
        return out

    # ---------------------------------------------------------------- other modules' rows

    async def invoices(
        self, ids: Sequence[uuid.UUID], *, lock: bool = False
    ) -> dict[uuid.UUID, Invoice]:
        """Invoices by id; locked in id order (the order the payments module locks them in)."""
        if not ids:
            return {}
        stmt = select(Invoice).where(Invoice.id.in_(ids)).order_by(Invoice.id)
        if lock:
            stmt = stmt.with_for_update()
        return {i.id: i for i in (await self.db.execute(stmt)).scalars()}

    async def records(
        self, ids: Sequence[uuid.UUID], *, lock: bool = False
    ) -> dict[uuid.UUID, RealisationRecord]:
        if not ids:
            return {}
        stmt = (
            select(RealisationRecord)
            .where(RealisationRecord.id.in_(ids))
            .order_by(RealisationRecord.id)
        )
        if lock:
            stmt = stmt.with_for_update()
        return {r.id: r for r in (await self.db.execute(stmt)).scalars()}

    async def note_refs(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str]:
        if not ids:
            return {}
        stmt = select(InvoiceNote.id, InvoiceNote.ref).where(InvoiceNote.id.in_(ids))
        return {r[0]: r[1] for r in (await self.db.execute(stmt)).all()}

    async def invoice_refs(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str | None]:
        if not ids:
            return {}
        stmt = select(Invoice.id, Invoice.ref).where(Invoice.id.in_(ids))
        return {r[0]: r[1] for r in (await self.db.execute(stmt)).all()}

    async def record_refs(self, ids: Sequence[uuid.UUID]) -> dict[uuid.UUID, str | None]:
        """Realisation record id -> its shipping bill (declaration reference)."""
        if not ids:
            return {}
        stmt = select(RealisationRecord.id, RealisationRecord.declaration_ref).where(
            RealisationRecord.id.in_(ids)
        )
        return {r[0]: r[1] for r in (await self.db.execute(stmt)).all()}
