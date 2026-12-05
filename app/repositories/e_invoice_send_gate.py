"""Reads for the e-invoice send/share gate (#496, ADR 0453).

An "invoice document" is a commercial invoice (`CI`) document on a shipment that has an issued
commercial invoice; a merged document set (`DOCUMENT_SET`) counts through its items. The gate
judges the invoices' snapshots in Python (`invoice_tax.checks.send_reference_problem`).

Every read here is `.execution_options(entity_scope=False)` on purpose: a member limited to one
legal entity must not send another entity's gated commercial invoice because they can't see the
invoice (LESSONS "Lists must respect the member's entity scope", deliberate exception). RLS still
keeps every read inside the tenant.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.payment_constants import InvoiceKind, InvoiceStatus
from app.models.document import Document
from app.models.document_set import DocumentSet, DocumentSetItem
from app.models.payments import Invoice

CI = "CI"


@dataclass(frozen=True, slots=True)
class InvoiceGateRow:
    id: uuid.UUID
    ref: str | None
    shipment_id: uuid.UUID
    kind: str
    status: str
    tax_treatment: dict[str, Any] | None
    e_invoice_scheme: str | None
    e_invoice_reference: str | None


class EInvoiceSendGateRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def ci_documents(
        self, ids: Sequence[uuid.UUID]
    ) -> dict[uuid.UUID, builtins.set[uuid.UUID]]:
        """Input id → the shipments of the commercial invoice documents it is or carries.

        A direct id counts when it is a CI document on a shipment, whatever its state: an earlier
        (superseded) or archived version prints the same invoice number, and an approval's
        attachments aren't refused for their state (#496 review, ADR 0453). A merged document
        set's id (`document_sets.merged_document_id`) counts through its items' CI documents, also
        whatever their state: the merged file already shows them. One query."""
        if not ids:
            return {}
        wanted = set(ids)
        direct = select(Document.id.label("input_id"), Document.shipment_id).where(
            Document.id.in_(wanted),
            Document.document_type_code == CI,
            Document.shipment_id.is_not(None),
        )
        item = aliased(Document)
        via_set = (
            select(DocumentSet.merged_document_id.label("input_id"), item.shipment_id)
            .join(DocumentSetItem, DocumentSetItem.set_id == DocumentSet.id)
            .join(item, item.id == DocumentSetItem.document_id)
            .where(
                DocumentSet.merged_document_id.in_(wanted),
                item.document_type_code == CI,
                item.shipment_id.is_not(None),
            )
        )
        out: dict[uuid.UUID, set[uuid.UUID]] = {}
        result = await self.db.execute(
            direct.union_all(via_set), execution_options={"entity_scope": False}
        )
        for input_id, shipment_id in result.all():
            if shipment_id is not None:  # filtered in SQL; narrows the type
                out.setdefault(input_id, set()).add(shipment_id)
        return out

    async def shipment_ci_documents(self, shipment_id: uuid.UUID) -> builtins.list[uuid.UUID]:
        """The shipment's current, not archived CI documents."""
        stmt = (
            select(Document.id)
            .where(
                Document.shipment_id == shipment_id,
                Document.document_type_code == CI,
                Document.is_current.is_(True),
                Document.archived_at.is_(None),
            )
            .order_by(Document.id)
            .execution_options(entity_scope=False)
        )
        return list((await self.db.execute(stmt)).scalars())

    async def issued_commercial_invoices(
        self, shipment_ids: Sequence[uuid.UUID]
    ) -> builtins.list[InvoiceGateRow]:
        """The shipments' issued (not draft, not cancelled) commercial invoices."""
        if not shipment_ids:
            return []
        stmt = (
            select(
                Invoice.id,
                Invoice.ref,
                Invoice.shipment_id,
                Invoice.kind,
                Invoice.status,
                Invoice.tax_treatment,
                Invoice.e_invoice_scheme,
                Invoice.e_invoice_reference,
            )
            .where(
                Invoice.shipment_id.in_(set(shipment_ids)),
                Invoice.kind == InvoiceKind.COMMERCIAL.value,
                Invoice.status.not_in((InvoiceStatus.DRAFT.value, InvoiceStatus.CANCELLED.value)),
            )
            .order_by(Invoice.id)
            .execution_options(entity_scope=False)
        )
        return [
            InvoiceGateRow(
                id=r[0],
                ref=r[1],
                shipment_id=r[2],
                kind=r[3],
                status=r[4],
                tax_treatment=r[5],
                e_invoice_scheme=r[6],
                e_invoice_reference=r[7],
            )
            for r in (await self.db.execute(stmt)).all()
        ]
