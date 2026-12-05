"""The e-invoice send/share gate (#496, ADR 0453).

An invoice issued by an entity in scope of an e-invoicing scheme isn't valid without its
reference (IN CGST r.48(5) for the IRN, and its kin elsewhere). Its commercial invoice document
can't leave the company until the reference is recorded (`PUT /invoices/{id}/e-invoice`):

- a person's send (`MessageService.send`, which document-set sends go through) and a person's
  approval of a drafted message (`ApprovalService._check_attachments`) raise the 409;
- a share link (`ShareLinkService.create`) raises the 409;
- an automation's proposal gets the risk flag instead, so it always waits for a person, whose
  approval then raises the 409 until the reference is recorded.

The fact read is the invoice's snapshot (`invoices.tax_treatment.e_invoice`), never the live scope.
The public share page (#222) and the portal reads must call `documents_problem` /
`shipment_problem` when they serve a document.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from app.core import copy
from app.core.exceptions import ConflictError
from app.db.session import DbSession
from app.repositories.e_invoice_send_gate import EInvoiceSendGateRepository, InvoiceGateRow
from app.services.invoice_tax.checks import ProblemKind, send_reference_problem

CODE: Final = ProblemKind.E_INVOICE_REFERENCE_MISSING.value


@dataclass(frozen=True, slots=True)
class GateRefusal:
    """The gated invoices (`invoice_id`, `ref`, `scheme`, `label`; sorted by ref then id) and the
    offending document ids as the caller named them (sorted as strings)."""

    invoices: list[dict[str, str]]
    document_ids: list[str]


def _gated(rows: Sequence[InvoiceGateRow]) -> dict[uuid.UUID, list[dict[str, str]]]:
    """Shipment id → its gated invoices."""
    out: dict[uuid.UUID, list[dict[str, str]]] = {}
    for row in rows:
        found = send_reference_problem(
            kind=row.kind,
            status=row.status,
            snapshot=row.tax_treatment,
            recorded_scheme=row.e_invoice_scheme,
            reference=row.e_invoice_reference,
        )
        if found is None:
            continue
        scheme = str(found["scheme"])
        out.setdefault(row.shipment_id, []).append(
            {
                "invoice_id": str(row.id),
                "ref": row.ref or "",
                "scheme": scheme,
                "label": str(found.get("label") or scheme),
            }
        )
    return out


def _refusal(invoices: list[dict[str, str]], document_ids: set[str]) -> GateRefusal | None:
    if not invoices:
        return None
    unique = {i["invoice_id"]: i for i in invoices}
    ordered = sorted(unique.values(), key=lambda i: (i["ref"], i["invoice_id"]))
    return GateRefusal(invoices=ordered, document_ids=sorted(document_ids))


def refusal_error(refusal: GateRefusal) -> ConflictError:
    """The 409 `e_invoice_reference_missing` problem for a refusal."""
    first = refusal.invoices[0]
    refs = ", ".join(i["ref"] for i in refusal.invoices)
    return ConflictError(
        copy.PAYMENTS[CODE].format(label=first["label"], refs=refs),
        details={
            "code": CODE,
            "scheme": first["scheme"],
            "label": first["label"],
            "invoices": [dict(i) for i in refusal.invoices],
            "document_ids": list(refusal.document_ids),
        },
    )


class EInvoiceSendGate:
    """Built on the session the caller already holds (no dependency of its own)."""

    def __init__(self, db: DbSession) -> None:
        self._repo = EInvoiceSendGateRepository(db)

    async def documents_problem(self, document_ids: Sequence[uuid.UUID]) -> GateRefusal | None:
        """The refusal when any of these documents is (or carries) a gated invoice's CI."""
        if not document_ids:
            return None
        cis = await self._repo.ci_documents(list(dict.fromkeys(document_ids)))
        if not cis:
            return None
        shipments = {s for ids in cis.values() for s in ids}
        gated = _gated(await self._repo.issued_commercial_invoices(sorted(shipments)))
        if not gated:
            return None
        invoices: list[dict[str, str]] = []
        offending: set[str] = set()
        for document_id, shipment_ids in cis.items():
            hits = [i for s in shipment_ids for i in gated.get(s, [])]
            if hits:
                invoices.extend(hits)
                offending.add(str(document_id))
        return _refusal(invoices, offending)

    async def shipment_problem(self, shipment_id: uuid.UUID) -> GateRefusal | None:
        """The refusal for a whole-shipment share: the shipment has a CI document and a gated
        invoice. `document_ids` are its current CI documents."""
        cis = await self._repo.shipment_ci_documents(shipment_id)
        if not cis:
            return None
        gated = _gated(await self._repo.issued_commercial_invoices([shipment_id]))
        return _refusal(gated.get(shipment_id, []), {str(d) for d in cis})

    async def require_documents(self, document_ids: Sequence[uuid.UUID]) -> None:
        refusal = await self.documents_problem(document_ids)
        if refusal is not None:
            raise refusal_error(refusal)

    async def require_shipment(self, shipment_id: uuid.UUID) -> None:
        refusal = await self.shipment_problem(shipment_id)
        if refusal is not None:
            raise refusal_error(refusal)
