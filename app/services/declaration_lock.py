"""The declaration lock (#650, ADR 0102 "Declaration lock").

Once a shipment's export declaration is filed (India: the shipping bill), the shipment's export
commercial invoice and its generated commercial-invoice document must keep matching it, so drafts
can't be edited, finalised under a new date or revised any more. A change then cites an amendment
recorded on that declaration (`effect = amended`), and each amendment allows one change round.

The lock is computed, never stored: a live (`filed`, `cleared`, `completed`) export declaration
whose pack schema says `locks_invoice`. Cancelling the declaration lifts it. Reads go through the
caller's tenant session, so another workspace's records are simply not found (RLS).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date, datetime

from app.core import copy
from app.core.constants import TradeDirection
from app.core.customs_constants import LIVE_DECLARATION_STATUSES, CustomsEffect
from app.core.exceptions import ConflictError, UnprocessableError
from app.core.payment_constants import InvoiceKind
from app.db.session import DbSession
from app.models.customs import CustomsDeclaration, CustomsDeclarationEvent
from app.models.payments import Invoice
from app.packs.customs import declaration_type, schema_for
from app.packs.registry import get_pack
from app.repositories.customs import (
    CustomsDeclarationEventRepository,
    CustomsDeclarationRepository,
)

INVOICE_LOCKED = "invoice_locked_by_declaration"
DOCUMENT_LOCKED = "document_locked_by_declaration"
AMENDMENT_INVALID = "declaration_amendment_invalid"
AMENDMENT_FIELD = "declaration_amendment_event_id"


@dataclass(frozen=True)
class DeclarationLock:
    declaration_id: uuid.UUID  # the earliest filed locking declaration: the one named
    number: str | None
    type_code: str
    status: str
    shipment_id: uuid.UUID
    # Every live locking declaration of the shipment (a split shipment can have two): an
    # amendment recorded on any of them unlocks.
    declaration_ids: tuple[uuid.UUID, ...] = ()


def _locks(d: CustomsDeclaration) -> bool:
    if d.trade_direction != TradeDirection.EXPORT.value:
        return False
    if d.status not in LIVE_DECLARATION_STATUSES:
        return False
    dtype = declaration_type(get_pack(d.country), d.type_code)
    return dtype is not None and schema_for(dtype).locks_invoice


async def lock_for_shipment(db: DbSession, shipment_id: uuid.UUID) -> DeclarationLock | None:
    rows = [
        d for d in await CustomsDeclarationRepository(db).for_shipment(shipment_id) if _locks(d)
    ]
    if not rows:
        return None
    rows.sort(key=lambda d: (d.declaration_date or date.max, d.created_at, d.id))
    first = rows[0]
    return DeclarationLock(
        declaration_id=first.id,
        number=first.number,
        type_code=first.type_code,
        status=first.status,
        shipment_id=shipment_id,
        declaration_ids=tuple(d.id for d in rows),
    )


def lockable(invoice: Invoice, *, shipment_id: uuid.UUID | None = None) -> bool:
    """Only an export commercial invoice of a shipment is ever locked by its declaration
    (`shipment_id`: the shipment it is being moved to, else its own)."""
    return (
        invoice.kind == InvoiceKind.COMMERCIAL.value
        and invoice.trade_direction == TradeDirection.EXPORT.value
        and (shipment_id or invoice.shipment_id) is not None
    )


async def lock_for_invoice(db: DbSession, invoice: Invoice) -> DeclarationLock | None:
    if not lockable(invoice) or invoice.shipment_id is None:
        return None
    return await lock_for_shipment(db, invoice.shipment_id)


def locked_error(lock: DeclarationLock, code: str = INVOICE_LOCKED) -> ConflictError:
    texts = copy.DOCUMENT_RECORDS if code == DOCUMENT_LOCKED else copy.PAYMENTS
    text = texts[code].format(number=lock.number or "").replace("  ", " ")
    return ConflictError(
        text,
        details={
            "code": code,
            "declaration_id": str(lock.declaration_id),
            "declaration_number": lock.number,
        },
    )


def _invalid() -> UnprocessableError:
    return UnprocessableError(
        copy.PAYMENTS[AMENDMENT_INVALID],
        details={"code": AMENDMENT_INVALID, "field": AMENDMENT_FIELD},
    )


async def check_amendment(
    db: DbSession,
    lock: DeclarationLock,
    event_id: uuid.UUID | None,
    *,
    after: datetime,
    code: str = INVOICE_LOCKED,
) -> CustomsDeclarationEvent:
    """The amendment that allows this change: 409 `code` when none is cited, 422
    `declaration_amendment_invalid` unless it is an `amended` event of a locking declaration of
    this shipment recorded after `after` (the record's last change), so it is used once."""
    if event_id is None:
        raise locked_error(lock, code)
    event = await CustomsDeclarationEventRepository(db).get(event_id)
    allowed = lock.declaration_ids or (lock.declaration_id,)
    if (
        event is None
        or event.declaration_id not in allowed
        or event.effect != CustomsEffect.AMENDED.value
        or not event.created_at > after
    ):
        raise _invalid()
    return event
