"""The outbound webhook event catalogue (ADR 0147). Pure.

Each public event is fed by one or more domain events. Payloads are *thin*: the object's type,
id and public API path, plus a short allow-list of fields from the domain event (domain events
never carry costs or margins, ADR 0025). A receiver that needs the whole record fetches it with an
API key, through the same field policy. Allow-listing (not deny-listing) means a field added to a
domain event later never leaks into webhooks by accident.

Before a delivery is written, the subscription's role must be allowed to read the event
(`requires`), may need to see supplier-cost documents (`cost_document`), and the projected data
passes through `redact` for the event's resource.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Final

from app.core.access_policy import (
    AccessPolicy,
    SensitiveResource,
    cost_documents_visible,
    payables_visible,
    redact,
)
from app.core.permissions import Permission

SCHEMA_VERSION: Final = "2026-12-04"
TEST_EVENT: Final = "webhook.test"


@dataclass(frozen=True)
class EventSpec:
    key: str
    sources: frozenset[str]
    subject_type: str
    requires: Permission
    # Fields copied from the domain event's payload (everything else is dropped).
    fields: tuple[str, ...] = ()
    # The public API path of the object; `{id}` is the subject id.
    path: str | None = None
    resource: SensitiveResource | None = None
    # Supplier-cost documents reach only roles that may open them (ADR 0025, 0145).
    cost_document: bool = False
    # What we pay suppliers (bills, payments out): only policies that see both cost and supplier
    # on `resource` receive the event at all (ADR 0145, `payables_visible`). This is the gate for
    # vendor bills; `cost_document` does not apply to them (it resolves ids through `Document`).
    payables: bool = False
    # Payload key holding the id of the object to link when the domain event's subject is another
    # record (an advance event is logged on the receipt that holds the advance).
    subject_from: str | None = None
    # Fields derived from which domain event fired (`approval.approved` -> decision approved).
    derived: Mapping[str, Mapping[str, str]] = field(default_factory=dict)


CATALOGUE: Final[tuple[EventSpec, ...]] = (
    EventSpec(
        "shipment.created",
        frozenset({"shipment.created"}),
        "shipment",
        Permission.TRADE_READ,
        fields=("ref", "trade_direction"),
        path="/shipments/{id}",
    ),
    EventSpec(
        "shipment.track_changed",
        frozenset({"shipment.track_changed", "shipment.status_changed"}),
        "shipment",
        Permission.TRADE_READ,
        fields=("track", "from", "to", "reason"),
        path="/shipments/{id}",
    ),
    EventSpec(
        "document.finalized",
        frozenset({"document.finalized", "document.issued"}),
        "document",
        Permission.TRADE_READ,
        fields=("document_type_code", "doc_number", "shipment_id", "generated_document_id"),
        path="/documents/{id}",
        resource=SensitiveResource.DOCUMENT,
        cost_document=True,
    ),
    EventSpec(
        "invoice.finalized",
        frozenset({"invoice.issued"}),
        "invoice",
        Permission.FINANCE_READ,
        fields=("ref",),
        path="/invoices/{id}",
    ),
    EventSpec(
        "payment.received",
        frozenset({"payment.recorded"}),
        "payment",
        Permission.FINANCE_READ,
        fields=("source",),
        path="/payments/{id}",
    ),
    EventSpec(
        "approval.decided",
        frozenset({"approval.approved", "approval.rejected"}),
        "approval",
        Permission.TRADE_READ,
        fields=("action_type", "automation", "status"),
        path="/approvals/{id}",
        resource=SensitiveResource.APPROVAL,
        derived={
            "decision": {"approval.approved": "approved", "approval.rejected": "rejected"},
        },
    ),
    EventSpec(
        "goods_receipt.posted",
        frozenset({"goods_receipt.posted"}),
        "goods_receipt",
        Permission.TRADE_READ,
        fields=("ref", "purchase_order_id", "lines"),
        path="/goods-receipts/{id}",
        resource=SensitiveResource.STOCK,
    ),
    EventSpec(
        "party.created",
        frozenset({"party.created"}),
        "party",
        Permission.MASTER_READ,
        fields=("legal_name", "roles"),
        path="/parties/{id}",
    ),
    EventSpec(
        "party.updated",
        frozenset({"party.updated"}),
        "party",
        Permission.MASTER_READ,
        fields=("fields",),
        path="/parties/{id}",
    ),
    EventSpec(
        "quotation.created",
        frozenset({"quotation.created"}),
        "quotation",
        Permission.TRADE_READ,
        fields=("ref", "revision"),
        path="/orders/quotations/{id}",
        resource=SensitiveResource.QUOTATION,
    ),
    EventSpec(
        "sales_order.created",
        frozenset({"sales_order.created"}),
        "sales_order",
        Permission.TRADE_READ,
        fields=("ref",),
        path="/orders/sales-orders/{id}",
        resource=SensitiveResource.SALES_ORDER,
    ),
    EventSpec(
        "vendor_bill.created",
        frozenset({"vendor_bill.created"}),
        "vendor_bill",
        Permission.TRADE_READ,
        fields=("ref", "purchase_order_id", "kind", "match_status"),
        path="/vendor-bills/{id}",
        resource=SensitiveResource.VENDOR_BILL,
        payables=True,
    ),
    EventSpec(
        "vendor_bill.matched",
        frozenset({"vendor_bill.matched"}),
        "vendor_bill",
        Permission.TRADE_READ,
        fields=("ref", "match_status", "from", "to"),
        path="/vendor-bills/{id}",
        resource=SensitiveResource.VENDOR_BILL,
        payables=True,
    ),
    EventSpec(
        "payment_out.created",
        frozenset({"outgoing_payment.drafted"}),
        "outgoing_payment",
        Permission.FINANCE_READ,
        fields=("ref", "status"),
        path="/outgoing-payments/{id}",
        resource=SensitiveResource.OUTGOING_PAYMENT,
        payables=True,
    ),
    EventSpec(
        "lot.allocated",
        frozenset({"lot.allocated"}),
        "lot",
        Permission.TRADE_READ,
        fields=("ref", "allocation_id", "target", "target_ref", "quantity", "unit"),
        path="/lots/{id}",
        resource=SensitiveResource.STOCK,
    ),
    EventSpec(
        "lot.allocation_released",
        frozenset({"lot.allocation_released"}),
        "lot",
        Permission.TRADE_READ,
        fields=("ref", "allocation_id", "target_ref", "quantity", "unit", "reason"),
        path="/lots/{id}",
        resource=SensitiveResource.STOCK,
    ),
    EventSpec(
        "advance.applied",
        frozenset({"advance.applied"}),
        "advance",
        Permission.FINANCE_READ,
        fields=("advance_id", "invoices"),
        path="/advances/{id}",
        subject_from="advance_id",
    ),
    EventSpec(
        "advance.released",
        frozenset({"advance.released"}),
        "advance",
        Permission.FINANCE_READ,
        fields=("advance_id",),
        path="/advances/{id}",
        subject_from="advance_id",
    ),
    EventSpec(
        "sample.dispatched",
        frozenset({"sample.dispatched"}),
        "sample",
        Permission.TRADE_READ,
        fields=("courier", "tracking_number", "dispatched_on", "feedback_due_on"),
        path="/samples/{id}",
        resource=SensitiveResource.SAMPLE,
    ),
)

BY_KEY: Final[Mapping[str, EventSpec]] = {s.key: s for s in CATALOGUE}
# Domain event type -> the public events it feeds.
BY_SOURCE: Final[Mapping[str, tuple[EventSpec, ...]]] = {
    src: tuple(s for s in CATALOGUE if src in s.sources)
    for src in sorted({src for s in CATALOGUE for src in s.sources})
}
SOURCE_TYPES: Final = frozenset(BY_SOURCE)
# What a subscription may name: the catalogue plus the test ping.
SUBSCRIBABLE: Final = frozenset(BY_KEY)


def readable(spec: EventSpec, policy: AccessPolicy) -> bool:
    """May a subscription seeing through `policy` receive this kind of event at all?"""
    if not policy.can(spec.requires):
        return False
    return not spec.payables or spec.resource is None or payables_visible(policy, spec.resource)


def project(
    spec: EventSpec,
    *,
    source_type: str,
    subject_id: uuid.UUID | None,
    payload: Mapping[str, Any],
    policy: AccessPolicy,
    api_prefix: str,
) -> dict[str, Any]:
    """The `data` of a delivery: the object reference plus allow-listed, policy-redacted fields."""
    data: dict[str, Any] = {k: payload[k] for k in spec.fields if k in payload}
    for name, values in spec.derived.items():
        if source_type in values:
            data[name] = values[source_type]
    if spec.resource is not None:
        data = redact(policy, spec.resource, data)
    if spec.subject_from is not None:
        # Never fall back to the logged subject (the receipt): a wrong link is worse than none.
        subject_id = _as_uuid(payload.get(spec.subject_from))
    obj: dict[str, Any] = {"type": spec.subject_type, "id": str(subject_id) if subject_id else None}
    if spec.path and subject_id is not None:
        obj["url"] = api_prefix + spec.path.format(id=subject_id)
    return {"object": obj, **data}


def _as_uuid(value: object) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def blocked_by_cost(spec: EventSpec, policy: AccessPolicy, *, cost_bearing: bool) -> bool:
    return spec.cost_document and cost_bearing and not cost_documents_visible(policy)


def envelope(
    *,
    event_id: uuid.UUID,
    event_type: str,
    occurred_at: datetime,
    workspace_id: uuid.UUID,
    data: Mapping[str, Any],
) -> dict[str, Any]:
    """The JSON body of every delivery (documented in ADR 0147)."""
    return {
        "id": str(event_id),
        "type": event_type,
        "created_at": occurred_at.isoformat(),
        "workspace_id": str(workspace_id),
        "schema_version": SCHEMA_VERSION,
        "data": dict(data),
    }


def sample(spec: EventSpec) -> dict[str, Any]:
    """A synthetic example of the event's `data`, for the catalogue."""
    example_id = "01936b2e-0000-7000-8000-000000000000"
    data: dict[str, Any] = {f: f"<{f}>" for f in spec.fields}
    for name, values in spec.derived.items():
        data[name] = sorted(values.values())[0]
    obj: dict[str, Any] = {"type": spec.subject_type, "id": example_id}
    if spec.path:
        obj["url"] = "/api/v1" + spec.path.format(id=example_id)
    return {"object": obj, **data}
