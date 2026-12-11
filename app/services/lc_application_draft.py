"""Draft with AI, the `lc_application` kind (#200; ADR 0397, AI-agentic row 128).

The model reads only text terms from the supplier's terms (documents required, ports, latest
shipment date, partial shipments, transhipment). Everything that commits money or names a party
comes from the import purchase order the draft is for, never from the source: role `applicant`,
status `application_draft`, the PO, the supplier as beneficiary, currency and amount (the PO
total), the applicant (our legal entity), the beneficiary's name and address, the goods, and the
PO's ports when it has them. The same pre-fill as `ImportLCService.create_from_po`.

`load_import_po` refuses an export PO (422 `purchase_order_not_import`) or a cancelled one (409
`purchase_order_cancelled`); an unpriced PO leaves `amount` missing (`purchase_order_not_priced`).
Without a PO subject, the PO paths are missing (`purchase_order_required`).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date

from pydantic import JsonValue

from app.ai.drafts import checks
from app.ai.drafts.checks import Evidence, Gap, Offer
from app.core import copy
from app.core.constants import TradeDirection
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.order_constants import PurchaseOrderStatus
from app.core.rules_constants import LCRole, LCStatus
from app.repositories.letter_of_credit import LCTradeRepository
from app.services.import_lc_service import applicant_text, beneficiary_text, goods_text

# Paths only the PO fills; the model can't name them (not read paths), and a read value for one
# would be dropped all the same.
PO_PATHS = (
    "role",
    "status",
    "purchase_order_id",
    "beneficiary_party_id",
    "currency",
    "amount",
    "applicant",
    "beneficiary",
    "goods_description",
)
# The PO's ports win over the source's wording where the PO has them; the latest shipment date
# is the source's, else the PO's cargo-ready date.


@dataclass(frozen=True, slots=True)
class ImportPOFacts:
    id: uuid.UUID
    ref: str
    supplier_id: uuid.UUID
    supplier_name: str | None
    currency: str
    total_amount: str | None  # exact decimal string; None when the PO is not priced
    applicant: str | None
    beneficiary: str | None
    goods: str | None
    port_of_loading: str | None
    port_of_discharge: str | None
    cargo_ready_date: date | None


async def load_import_po(trade: LCTradeRepository, po_id: uuid.UUID) -> ImportPOFacts:
    po = await trade.purchase_order(po_id)
    if po is None:  # pragma: no cover - the subject access check found it
        raise NotFoundError(copy.RECORDS["subject_not_found"])
    if po.trade_direction != TradeDirection.IMPORT.value:
        raise UnprocessableError(
            copy.LETTERS_OF_CREDIT["purchase_order_not_import"].format(ref=po.ref),
            details={"code": "purchase_order_not_import", "trade_direction": po.trade_direction},
        )
    if po.status == PurchaseOrderStatus.CANCELLED.value:
        raise ConflictError(
            copy.LETTERS_OF_CREDIT["purchase_order_cancelled"].format(ref=po.ref),
            details={"code": "purchase_order_cancelled"},
        )
    supplier = await trade.party(po.supplier_id)
    address = await trade.party_address(po.supplier_id)
    entity = await trade.legal_entity(po.entity_id)
    lines = await trade.purchase_order_lines(po.id)
    priced = po.total_amount is not None and po.total_amount > 0
    return ImportPOFacts(
        id=po.id,
        ref=po.ref,
        supplier_id=po.supplier_id,
        supplier_name=supplier.legal_name if supplier else None,
        currency=po.currency,
        total_amount=format(po.total_amount, "f") if priced and po.total_amount else None,
        applicant=applicant_text(entity),
        beneficiary=beneficiary_text(supplier, address),
        goods=goods_text(po, lines),
        port_of_loading=po.port_of_loading,
        port_of_discharge=po.port_of_discharge,
        cargo_ready_date=po.cargo_ready_date,
    )


def import_po_terms(
    po: ImportPOFacts | None,
    offers: dict[str, Offer],
    current: dict[str, JsonValue] | None,
) -> list[Gap]:
    """Fill the PO paths from the PO (record evidence, confidence 1); runs after the person's
    filled paths were dropped from the offers, so their value is never overwritten."""
    for path in PO_PATHS:
        offers.pop(path, None)  # never from the source
    if po is None:
        return [
            Gap(p, "purchase_order_required")
            for p in ("purchase_order_id", "currency", "amount")
            if not checks.is_filled(current, p)
        ]
    label = copy.AI_DRAFTS["source_purchase_order"].format(ref=po.ref)
    evidence = [
        Evidence(
            kind="record", source_label=label, record_type="purchase_order", record_id=str(po.id)
        )
    ]
    values: dict[str, tuple[str | None, str | None]] = {
        "role": (LCRole.APPLICANT.value, None),
        "status": (LCStatus.APPLICATION_DRAFT.value, None),
        "purchase_order_id": (str(po.id), po.ref),
        "beneficiary_party_id": (str(po.supplier_id), po.supplier_name),
        "currency": (po.currency, None),
        "amount": (
            po.total_amount,
            f"{po.currency} {po.total_amount}" if po.total_amount else None,
        ),
        "applicant": (po.applicant, None),
        "beneficiary": (po.beneficiary, None),
        "goods_description": (po.goods, None),
        "port_of_loading": (po.port_of_loading, None),
        "port_of_discharge": (po.port_of_discharge, None),
    }
    if (
        po.cargo_ready_date is not None
        and "latest_shipment_date" not in offers
        and not checks.is_filled(current, "latest_shipment_date")
    ):
        values["latest_shipment_date"] = (po.cargo_ready_date.isoformat(), None)
    gaps: list[Gap] = []
    for path, (value, display) in values.items():
        if checks.is_filled(current, path):
            continue
        if value is None:
            if path == "amount":
                gaps.append(Gap(path, "purchase_order_not_priced"))
            continue
        offers[path] = Offer(path, value, 1.0, list(evidence), display=display or value)
    return gaps


__all__ = ["PO_PATHS", "ImportPOFacts", "import_po_terms", "load_import_po"]
