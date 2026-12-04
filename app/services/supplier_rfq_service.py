"""Supplier RFQs (RFQ-01): ask several suppliers for a price on one product and quantity, record
each supplier's quote, compare, award one and optionally create the draft purchase order.

Statuses move along `SUPPLIER_RFQ_TRANSITIONS`: draft -> sent -> quoted -> awarded -> closed, and
`cancelled` (with a reason) from draft, sent or quoted. Sending proposes one `send_message`
approval per supplier through `ApprovalService.propose` (hard rule 2): the RFQ becomes `sent` when
the proposals exist, and nothing reaches the outbox until a person approves each one. Recipients
come from master data (the supplier's own email contacts), never from typed text. Awarding can
create a *draft* purchase order through `PurchaseOrderService`; it is never issued from here.

Order of answers in a write (lessons from review): 404, then status (409), then `If-Match` (412).
Every write records an audit entry and a domain event; events carry the reference and the status,
never prices (the activity feed is workspace-wide), the audit trail keeps what a quote said.
"""

from __future__ import annotations

import builtins
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.core import clock, copy
from app.core.approval_constants import ActionType, AutomationKey
from app.core.constants import AuditAction, Channel
from app.core.diff import changes_between
from app.core.exceptions import ConflictError, NotFoundError, UnprocessableError
from app.core.http import ensure_version
from app.core.ids import new_id
from app.core.order_constants import (
    SUPPLIER_RFQ_LOCKED,
    SUPPLIER_RFQ_SERIES,
    SUPPLIER_RFQ_SUBJECT,
    SUPPLIER_RFQ_TRANSITIONS,
    SupplierRfqStatus,
)
from app.core.tenancy import TenantContext
from app.models.supplier_rfq import SupplierRfq, SupplierRfqQuote
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.supplier_rfq import (
    ProductLabel,
    SupplierLabel,
    SupplierRfqRepository,
)
from app.schemas.approval import ProposalCreate
from app.schemas.orders import PurchaseOrderCreate, PurchaseOrderLineIn
from app.schemas.pagination import Page
from app.schemas.supplier_rfq import (
    SupplierRfqAward,
    SupplierRfqCreate,
    SupplierRfqFilter,
    SupplierRfqQuoteIn,
    SupplierRfqQuoteRead,
    SupplierRfqRead,
    SupplierRfqTransition,
    SupplierRfqUpdate,
)
from app.services.approval_service import ApprovalService
from app.services.numbering_service import NumberingService
from app.services.order_support import costs_hidden_error
from app.services.purchase_order_service import PurchaseOrderService
from app.validators.iso import validate_currency

SUBJECT = SUPPLIER_RFQ_SUBJECT
_AUDITED = (
    "product_id",
    "quantity",
    "unit",
    "needed_by",
    "supplier_ids",
    "status",
    "status_reason",
)
_QUOTE_AUDITED = (
    "unit_price",
    "currency",
    "lead_time_days",
    "valid_until",
    "incoterm",
    "notes",
)


@dataclass(frozen=True)
class SupplierRfqRepositories:
    rfqs: SupplierRfqRepository
    audit: AuditRepository
    events: EventRepository


# ================================================================ pure rules


def transition_allowed(status: str, to: str) -> bool:
    return SupplierRfqStatus(to) in SUPPLIER_RFQ_TRANSITIONS[SupplierRfqStatus(status)]


def is_locked(status: str) -> bool:
    """Awarded, closed and cancelled requests accept no quote, edit or award."""
    return SupplierRfqStatus(status) in SUPPLIER_RFQ_LOCKED


def unique_in_order(ids: Sequence[uuid.UUID]) -> builtins.list[uuid.UUID]:
    """The suppliers named, each once, in the order the buyer listed them."""
    return list(dict.fromkeys(ids))


def check_price(unit_price: Decimal, currency: str) -> str:
    """A quote's price is above zero and its currency a real, tradeable ISO 4217 code; returns the
    code normalised (422 `amount_positive`, 422 `unknown_currency`)."""
    if unit_price <= 0:
        raise _unprocessable("amount_positive")
    checked = validate_currency(currency, tradable=True)
    if not checked.ok or checked.value is None:
        raise _unprocessable("unknown_currency")
    return checked.value


def _unprocessable(code: str, **params: object) -> UnprocessableError:
    return UnprocessableError(copy.SUPPLIER_RFQS[code].format(**params), details={"code": code})


def _not_found(code: str) -> NotFoundError:
    return NotFoundError(copy.SUPPLIER_RFQS[code], details={"code": code})


def _conflict(code: str, **params: object) -> ConflictError:
    return ConflictError(
        copy.SUPPLIER_RFQS[code].format(**params), details={"code": code, **params}
    )


def _snapshot(rfq: SupplierRfq) -> dict[str, Any]:
    return {
        "product_id": str(rfq.product_id),
        "quantity": str(rfq.quantity),
        "unit": rfq.unit,
        "needed_by": rfq.needed_by.isoformat() if rfq.needed_by else None,
        "supplier_ids": [str(s) for s in rfq.supplier_ids],
        "status": rfq.status,
        "status_reason": rfq.status_reason,
    }


def _quote_snapshot(quote: SupplierRfqQuote | None) -> dict[str, Any]:
    if quote is None:
        return {}
    return {
        "unit_price": str(quote.unit_price),
        "currency": quote.currency,
        "lead_time_days": quote.lead_time_days,
        "valid_until": quote.valid_until.isoformat() if quote.valid_until else None,
        "incoterm": quote.incoterm,
        "notes": quote.notes,
    }


class SupplierRfqService:
    def __init__(
        self,
        ctx: TenantContext,
        repos: SupplierRfqRepositories,
        numbering: NumberingService,
        approvals: ApprovalService,
        purchase_orders: PurchaseOrderService,
        *,
        costs_visible: bool = True,
        suppliers_visible: bool = True,
    ) -> None:
        # Roles whose policy hides costs or suppliers get quote prices and supplier names as null,
        # as freight quotes and samples do (ADR 0025, ADR 0145).
        self._costs_visible = costs_visible
        self._suppliers_visible = suppliers_visible
        self._ctx = ctx
        self._r = repos
        self._numbering = numbering
        self._approvals = approvals
        self._purchase_orders = purchase_orders

    # ================================================================ reads

    async def list(
        self, *, filters: SupplierRfqFilter, cursor: str | None, limit: int | None
    ) -> Page[SupplierRfqRead]:
        rows, next_cursor = await self._r.rfqs.search(filters, cursor=cursor, limit=limit)
        return Page(items=await self._reads(rows), next_cursor=next_cursor)

    async def get(self, rfq_id: uuid.UUID) -> SupplierRfqRead:
        rfq = await self._r.rfqs.get_one(rfq_id)
        if rfq is None:
            raise _not_found("rfq_not_found")
        return (await self._reads([rfq]))[0]

    async def _reads(self, rows: Sequence[SupplierRfq]) -> builtins.list[SupplierRfqRead]:
        if not rows:
            return []
        quotes = await self._r.rfqs.quotes_for(r.id for r in rows)
        products = await self._r.rfqs.products(r.product_id for r in rows)
        supplier_ids = {s for r in rows for s in r.supplier_ids}
        supplier_ids |= {q.supplier_id for qs in quotes.values() for q in qs}
        suppliers = await self._r.rfqs.suppliers(supplier_ids)
        return [self._read(r, quotes[r.id], products, suppliers) for r in rows]

    def _read(
        self,
        rfq: SupplierRfq,
        quotes: Sequence[SupplierRfqQuote],
        products: dict[uuid.UUID, ProductLabel],
        suppliers: dict[uuid.UUID, SupplierLabel],
    ) -> SupplierRfqRead:
        product = products.get(rfq.product_id)
        quote_reads = []
        for q in quotes:
            supplier = suppliers.get(q.supplier_id)
            quote_reads.append(
                SupplierRfqQuoteRead(
                    id=q.id,
                    supplier_id=q.supplier_id,
                    supplier_name=(supplier.name if supplier else "")
                    if self._suppliers_visible
                    else None,
                    supplier_country=supplier.country
                    if supplier and self._suppliers_visible
                    else None,
                    unit_price=q.unit_price if self._costs_visible else None,
                    currency=q.currency,
                    lead_time_days=q.lead_time_days,
                    valid_until=q.valid_until,
                    incoterm=q.incoterm,
                    notes=q.notes,
                    received_at=q.received_at,
                )
            )
        return SupplierRfqRead(
            id=rfq.id,
            ref=rfq.ref,
            status=SupplierRfqStatus(rfq.status),
            product_id=rfq.product_id,
            sku=product.sku if product else "",
            product_name=product.name if product else "",
            quantity=rfq.quantity,
            unit=rfq.unit,
            needed_by=rfq.needed_by,
            supplier_ids=list(rfq.supplier_ids),
            quotes=quote_reads,
            awarded_quote_id=rfq.awarded_quote_id,
            purchase_order_id=rfq.purchase_order_id,
            status_reason=rfq.status_reason,
            entity_id=rfq.entity_id,
            created_at=rfq.created_at,
            version=rfq.version,
            costs_visible=self._costs_visible,
            suppliers_visible=self._suppliers_visible,
        )

    async def _fresh(self, rfq: SupplierRfq) -> SupplierRfqRead:
        await self._r.rfqs.flush()
        await self._r.rfqs.refresh(rfq)
        return (await self._reads([rfq]))[0]

    # ================================================================ create, edit

    async def create(self, data: SupplierRfqCreate) -> SupplierRfqRead:
        await self._product(data.product_id)
        supplier_ids = unique_in_order(data.supplier_ids)
        await self._suppliers(supplier_ids)
        rfq = await self._r.rfqs.add(
            SupplierRfq(
                id=new_id(),
                tenant_id=self._ctx.tenant_id,
                ref=await self._numbering.next(SUPPLIER_RFQ_SERIES),
                status=SupplierRfqStatus.DRAFT.value,
                product_id=data.product_id,
                quantity=data.quantity,
                unit=data.unit,
                needed_by=data.needed_by,
                supplier_ids=supplier_ids,
                version=1,
                created_by=self._ctx.actor_id,
                updated_by=self._ctx.actor_id,
            )
        )
        await self._audit(
            rfq,
            AuditAction.CREATE,
            copy.SUPPLIER_RFQS["created"].format(ref=rfq.ref),
            changes_between({}, _snapshot(rfq), _AUDITED),
        )
        await self._event(rfq, "supplier_rfq.created", suppliers=len(supplier_ids))
        if data.send:
            await self._send(rfq)
        return await self._fresh(rfq)

    async def update(
        self, rfq_id: uuid.UUID, data: SupplierRfqUpdate, *, expected_version: int
    ) -> SupplierRfqRead:
        rfq = await self._locked(rfq_id)
        self._ensure_editable(rfq)
        self._ensure_draft(rfq)
        ensure_version(expected_version, rfq.version)
        before = _snapshot(rfq)
        sent = data.model_fields_set
        if "product_id" in sent and data.product_id is not None:
            await self._product(data.product_id)
            rfq.product_id = data.product_id
        if "quantity" in sent and data.quantity is not None:
            rfq.quantity = data.quantity
        if "unit" in sent and data.unit is not None:
            rfq.unit = data.unit
        if "needed_by" in sent:
            rfq.needed_by = data.needed_by
        if "supplier_ids" in sent and data.supplier_ids is not None:
            supplier_ids = unique_in_order(data.supplier_ids)
            await self._suppliers(supplier_ids)
            rfq.supplier_ids = supplier_ids
        changes = changes_between(before, _snapshot(rfq), _AUDITED)
        if changes:
            rfq.version += 1
            rfq.updated_by = self._ctx.actor_id
            await self._r.rfqs.flush()
            await self._audit(
                rfq, AuditAction.UPDATE, copy.SUPPLIER_RFQS["updated"].format(ref=rfq.ref), changes
            )
            await self._event(rfq, "supplier_rfq.updated")
        return await self._fresh(rfq)

    # ================================================================ send

    async def send(self, rfq_id: uuid.UUID, *, expected_version: int) -> SupplierRfqRead:
        rfq = await self._locked(rfq_id)
        self._ensure_draft(rfq)
        ensure_version(expected_version, rfq.version)
        await self._send(rfq)
        return await self._fresh(rfq)

    async def _send(self, rfq: SupplierRfq) -> None:
        """One pending `send_message` approval per supplier, then `sent`. Every supplier needs a
        contact with an email address first, so a refusal leaves nothing half-proposed."""
        product = (await self._r.rfqs.products([rfq.product_id]))[rfq.product_id]
        suppliers = await self._r.rfqs.suppliers(rfq.supplier_ids)
        plan = []
        for supplier_id in rfq.supplier_ids:
            supplier = suppliers[supplier_id]
            contacts = await self._r.rfqs.email_contacts(supplier_id)
            if not contacts:
                raise _unprocessable("supplier_no_contact", name=supplier.name)
            plan.append((supplier_id, contacts[0]))
        needed = (
            copy.SUPPLIER_RFQS["message_needed"].format(date=rfq.needed_by.isoformat())
            if rfq.needed_by
            else ""
        )
        for supplier_id, contact in plan:
            values = {
                "name": contact.name,
                "ref": rfq.ref,
                "product": product.name,
                "quantity": f"{rfq.quantity.normalize():f}",
                "unit": rfq.unit,
                "needed": needed,
            }
            subject = copy.SUPPLIER_RFQS["message_subject"].format(**values)[:300]
            await self._approvals.propose(
                ProposalCreate(
                    # Unstated provenance: such a proposal always waits for a person (ADR 0213).
                    # Open product question (see PR): no automation key fits a send a person starts, and a new key
                    # needs the approvals CHECK (outside Owns). FOLLOW_UPS shows these approvals in
                    # the follow-ups inbox and counts them in its earned-autonomy figures.
                    automation=AutomationKey.FOLLOW_UPS,
                    action_type=ActionType.SEND_MESSAGE,
                    summary=subject,
                    subject_type=SUBJECT,
                    subject_id=rfq.id,
                    channel=Channel.EMAIL,
                    recipient_party_id=supplier_id,
                    recipient_contact_ids=[contact.id],
                    payload={
                        "subject": subject,
                        "body": copy.SUPPLIER_RFQS["message_body"].format(**values),
                    },
                    reasoning={
                        "trigger": subject,
                        "reasoning": copy.SUPPLIER_RFQS["message_reasoning"],
                        "if_approved": copy.SUPPLIER_RFQS["message_if_approved"].format(
                            name=contact.name
                        ),
                    },
                    dedupe_key=f"supplier-rfq:{rfq.id}:{supplier_id}",
                )
            )
        before = _snapshot(rfq)
        rfq.status = SupplierRfqStatus.SENT.value
        rfq.version += 1
        rfq.updated_by = self._ctx.actor_id
        await self._r.rfqs.flush()
        await self._audit(
            rfq,
            AuditAction.UPDATE,
            copy.SUPPLIER_RFQS["sent"].format(ref=rfq.ref, count=len(plan)),
            changes_between(before, _snapshot(rfq), _AUDITED),
        )
        await self._event(rfq, "supplier_rfq.sent", suppliers=len(plan))

    # ================================================================ quotes

    async def add_quote(self, rfq_id: uuid.UUID, data: SupplierRfqQuoteIn) -> SupplierRfqRead:
        if not self._costs_visible:
            raise costs_hidden_error()
        rfq = await self._locked(rfq_id)
        self._ensure_editable(rfq)
        if rfq.status == SupplierRfqStatus.DRAFT:
            raise _conflict("rfq_not_sent")
        if data.supplier_id not in rfq.supplier_ids:
            if not await self._r.rfqs.suppliers([data.supplier_id]):
                raise _not_found("supplier_not_found")
            raise _unprocessable("supplier_not_invited")
        currency = check_price(data.unit_price, data.currency)
        supplier = (await self._r.rfqs.suppliers([data.supplier_id]))[data.supplier_id]
        existing = await self._r.rfqs.quote_of(rfq.id, data.supplier_id, lock=True)
        before = _quote_snapshot(existing)
        now = clock.now()
        if existing is None:
            quote = await self._r.rfqs.add_quote(
                SupplierRfqQuote(
                    id=new_id(),
                    tenant_id=self._ctx.tenant_id,
                    rfq_id=rfq.id,
                    supplier_id=data.supplier_id,
                    unit_price=data.unit_price,
                    currency=currency,
                    lead_time_days=data.lead_time_days,
                    valid_until=data.valid_until,
                    incoterm=data.incoterm.value if data.incoterm else None,
                    notes=data.notes,
                    received_at=now,
                )
            )
        else:
            # The supplier's second quote replaces their first; the audit entry keeps the first.
            quote = existing
            quote.unit_price = data.unit_price
            quote.currency = currency
            quote.lead_time_days = data.lead_time_days
            quote.valid_until = data.valid_until
            quote.incoterm = data.incoterm.value if data.incoterm else None
            quote.notes = data.notes
            quote.received_at = now
            await self._r.rfqs.flush()
        status_before = rfq.status
        rfq.status = SupplierRfqStatus.QUOTED.value
        rfq.version += 1
        rfq.updated_by = self._ctx.actor_id
        await self._r.rfqs.flush()
        changes = changes_between(before, _quote_snapshot(quote), _QUOTE_AUDITED)
        changes["quote_id"] = {"from": None, "to": str(quote.id)}
        changes["supplier_id"] = {"from": None, "to": str(supplier.id)}
        if status_before != rfq.status:
            changes["status"] = {"from": status_before, "to": rfq.status}
        key = "quote_replaced" if existing is not None else "quote_added"
        await self._audit(
            rfq,
            AuditAction.UPDATE,
            copy.SUPPLIER_RFQS[key].format(ref=rfq.ref, supplier=supplier.name),
            changes,
        )
        await self._event(
            rfq,
            "supplier_rfq.quote_added",
            supplier_id=str(supplier.id),
            replaced=existing is not None,
        )
        return await self._fresh(rfq)

    # ================================================================ award

    async def award(
        self, rfq_id: uuid.UUID, data: SupplierRfqAward, *, expected_version: int
    ) -> SupplierRfqRead:
        rfq = await self._locked(rfq_id)
        self._ensure_editable(rfq)
        ensure_version(expected_version, rfq.version)
        quote = await self._r.rfqs.quote(rfq.id, data.quote_id)
        if quote is None:
            raise _not_found("quote_not_found")
        supplier = (await self._r.rfqs.suppliers([quote.supplier_id]))[quote.supplier_id]
        purchase_order_id: uuid.UUID | None = None
        if data.create_purchase_order:
            purchase_order_id = await self._draft_purchase_order(rfq, quote)
        before = _snapshot(rfq)
        rfq.status = SupplierRfqStatus.AWARDED.value
        rfq.awarded_quote_id = quote.id
        rfq.purchase_order_id = purchase_order_id
        rfq.version += 1
        rfq.updated_by = self._ctx.actor_id
        await self._r.rfqs.flush()
        changes = changes_between(before, _snapshot(rfq), _AUDITED)
        changes["awarded_quote_id"] = {"from": None, "to": str(quote.id)}
        if purchase_order_id is not None:
            changes["purchase_order_id"] = {"from": None, "to": str(purchase_order_id)}
        await self._audit(
            rfq,
            AuditAction.UPDATE,
            copy.SUPPLIER_RFQS["awarded"].format(ref=rfq.ref, supplier=supplier.name),
            changes,
        )
        await self._event(
            rfq,
            "supplier_rfq.awarded",
            supplier_id=str(quote.supplier_id),
            purchase_order_id=str(purchase_order_id) if purchase_order_id else None,
        )
        return await self._fresh(rfq)

    async def _draft_purchase_order(self, rfq: SupplierRfq, quote: SupplierRfqQuote) -> uuid.UUID:
        """The winning quote as a draft purchase order (never issued from here)."""
        product = (await self._r.rfqs.products([rfq.product_id]))[rfq.product_id]
        created = await self._purchase_orders.create(
            PurchaseOrderCreate.model_validate(
                {
                    "supplier_id": quote.supplier_id,
                    "entity_id": rfq.entity_id,
                    "currency": quote.currency,
                    "incoterm": quote.incoterm,
                    "notes": copy.SUPPLIER_RFQS["po_notes"].format(ref=rfq.ref),
                    "lines": [
                        PurchaseOrderLineIn(
                            product_id=rfq.product_id,
                            description=product.name[:1000],
                            quantity=rfq.quantity,
                            unit=rfq.unit,
                            unit_price=quote.unit_price,
                            currency=quote.currency,
                        )
                    ],
                }
            )
        )
        return created.id

    # ================================================================ cancel, close

    async def transition(
        self, rfq_id: uuid.UUID, data: SupplierRfqTransition, *, expected_version: int
    ) -> SupplierRfqRead:
        rfq = await self._locked(rfq_id)
        if not transition_allowed(rfq.status, data.to.value):
            raise _conflict("invalid_transition", status=rfq.status, to=data.to.value)
        if data.to is SupplierRfqStatus.CANCELLED and not (data.reason or "").strip():
            raise _unprocessable("reason_required")
        ensure_version(expected_version, rfq.version)
        before = _snapshot(rfq)
        previous = rfq.status
        rfq.status = data.to.value
        rfq.status_reason = (data.reason or "").strip() or None
        rfq.version += 1
        rfq.updated_by = self._ctx.actor_id
        await self._r.rfqs.flush()
        if data.to is SupplierRfqStatus.CANCELLED:
            # The supplier emails not yet approved must not go out for a cancelled request.
            await self._approvals.close_pending(
                SUBJECT,
                rfq.id,
                ActionType.SEND_MESSAGE,
                actor=None,
                done=False,
                reason=copy.SUPPLIER_RFQS["approval_cancelled"],
            )
        await self._audit(
            rfq,
            AuditAction.UPDATE,
            copy.SUPPLIER_RFQS["status_changed"].format(
                ref=rfq.ref, status=previous, to=rfq.status
            ),
            changes_between(before, _snapshot(rfq), _AUDITED),
        )
        await self._event(rfq, f"supplier_rfq.{rfq.status}", **{"from": previous})
        return await self._fresh(rfq)

    # ================================================================ guards and helpers

    async def _locked(self, rfq_id: uuid.UUID) -> SupplierRfq:
        rfq = await self._r.rfqs.get_one(rfq_id, lock=True)
        if rfq is None:
            raise _not_found("rfq_not_found")
        return rfq

    @staticmethod
    def _ensure_editable(rfq: SupplierRfq) -> None:
        """Awarded, closed and cancelled requests are locked (409 `not_editable`)."""
        if is_locked(rfq.status):
            raise _conflict("not_editable", status=rfq.status)

    @staticmethod
    def _ensure_draft(rfq: SupplierRfq) -> None:
        if rfq.status != SupplierRfqStatus.DRAFT:
            raise _conflict("rfq_not_draft")

    async def _product(self, product_id: uuid.UUID) -> None:
        if product_id not in await self._r.rfqs.products([product_id], live_only=True):
            raise _not_found("product_not_found")

    async def _suppliers(self, supplier_ids: Sequence[uuid.UUID]) -> None:
        found = await self._r.rfqs.suppliers(supplier_ids, live_only=True)
        for supplier_id in supplier_ids:
            supplier = found.get(supplier_id)
            if supplier is None or not supplier.is_active:
                raise _not_found("supplier_not_found")
            if "supplier" not in supplier.roles:
                raise _unprocessable("not_a_supplier", name=supplier.name)

    async def _audit(
        self,
        rfq: SupplierRfq,
        action: AuditAction,
        summary: str,
        changes: dict[str, dict[str, Any]],
    ) -> None:
        await self._r.audit.record(
            self._ctx,
            action=action,
            subject_type=SUBJECT,
            subject_id=rfq.id,
            summary=summary[:500],
            changes=changes,
        )

    async def _event(self, rfq: SupplierRfq, type_: str, **extra: Any) -> None:
        await self._r.events.append(
            self._ctx,
            type=type_,
            subject_type=SUBJECT,
            subject_id=rfq.id,
            payload={
                "label": copy.SUPPLIER_RFQ_EVENTS[type_],
                "ref": rfq.ref,
                "status": rfq.status,
                **extra,
            },
        )


__all__ = ["SupplierRfqRepositories", "SupplierRfqService", "check_price"]
