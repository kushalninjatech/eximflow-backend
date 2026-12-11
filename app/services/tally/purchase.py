"""Tally purchase and payment vouchers (ADR 0732): an approved supplier bill posts a purchase
voucher, a recorded supplier payment a payment voucher. The engine's `reconcile` and `build` call
these; they follow the same rules as invoices and receipts (deterministic keys, idempotent
reconcile, payloads built from the current records when a bridge leases the item).
"""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from app.core import copy
from app.core.buying_constants import VendorBillKind, VendorBillStatus
from app.core.money_constants import OutgoingPaymentStatus
from app.core.tally_constants import SyncKind, SyncSource, TallySyncStatus, purchase_key
from app.models.buying import VendorBill
from app.models.tally import TallySyncItem
from app.schemas.tally import VoucherItem
from app.services.tally import vouchers as v
from app.services.tally.vouchers import BuildProblemError

if TYPE_CHECKING:
    from app.services.tally.engine import Mapping, TallySyncEngine

BILL = SyncSource.VENDOR_BILL.value
PAYMENT = SyncSource.OUTGOING_PAYMENT.value
LIVE_BILL = frozenset(
    {
        VendorBillStatus.APPROVED.value,
        VendorBillStatus.PARTIALLY_PAID.value,
        VendorBillStatus.PAID.value,
    }
)
ZERO = Decimal(0)


def payment_key(payment_id: uuid.UUID) -> str:
    return f"payment:{payment_id}"


def _cancelled_before_sent() -> Exception:
    from app.services.tally.engine import ResolvedError

    return ResolvedError(
        TallySyncStatus.CANCELLED,
        "cancelled_before_sent",
        copy.TALLY_SYNC_ERRORS["cancelled_before_sent"],
    )


# ================================================================ reconcile


async def reconcile_vendor_bill(
    engine: TallySyncEngine, bill_id: uuid.UUID, sync_from: date | None
) -> TallySyncItem | None:
    """One purchase item for the bill's current approval; older approvals' items are dropped (or
    cancelled in Tally when they got there); a draft or cancelled bill has none."""
    bill = await engine._r.purchase.bill(bill_id)
    if bill is None:
        return None
    current: str | None = None
    if bill.status in LIVE_BILL and bill.approved_at is not None:
        current = purchase_key(bill.id, bill.approved_at)
    items = await engine._r.items.for_source(
        BILL, bill_id, kind=SyncKind.PURCHASE_VOUCHER.value, lock=True
    )
    existing: TallySyncItem | None = None
    for item in items:
        if item.idempotency_key == current:
            existing = item
        else:
            await engine._drop_or_cancel(item, reason_ref=bill.ref)
    if current is None:
        return None
    if existing is None and sync_from is not None and bill.bill_date < sync_from:
        return None
    ensured, _ = await engine._ensure(
        kind=SyncKind.PURCHASE_VOUCHER,
        source_type=BILL,
        source_id=bill_id,
        key=current,
        ref=bill.ref,
        party_id=bill.supplier_id,
    )
    # The supplier's ledger goes first, as a new customer's own event would have queued it.
    await engine.reconcile_party(bill.supplier_id, needed=True)
    return ensured


async def reconcile_outgoing_payment(
    engine: TallySyncEngine, payment_id: uuid.UUID, sync_from: date | None
) -> TallySyncItem | None:
    payment = await engine._r.purchase.payment(payment_id)
    if payment is None:
        return None
    existing = await engine._r.items.by_key(payment_key(payment_id), lock=True)
    if payment.status == OutgoingPaymentStatus.CANCELLED.value:
        if existing is not None:
            await engine._drop_or_cancel(existing, reason_ref=payment.ref)
        return existing
    if payment.status != OutgoingPaymentStatus.RECORDED.value:
        return existing
    if existing is None and sync_from is not None and payment.payment_date < sync_from:
        return None
    ensured, _ = await engine._ensure(
        kind=SyncKind.PAYMENT_VOUCHER,
        source_type=PAYMENT,
        source_id=payment_id,
        key=payment_key(payment_id),
        ref=payment.ref,
        party_id=payment.payee_party_id,
    )
    await engine.reconcile_party(payment.payee_party_id, needed=True)
    return ensured


# ================================================================ build


def _gstin_of(tax_ids: list[dict[str, Any]]) -> str | None:
    for entry in tax_ids:
        if str(entry.get("type", "")).upper() == "GSTIN" and entry.get("value"):
            return str(entry["value"]).strip().upper()
    return None


async def _our_state(engine: TallySyncEngine, bill: VendorBill) -> str | None:
    """The state code of our GSTIN this bill belongs to: the one at the purchase order's delivery
    location; for a bill without an order (a service bill) the entity's primary GSTIN (the
    supplier bill carries no recipient GSTIN to read); else the only state all the entity's GSTINs
    share."""
    gstins = await engine._r.purchase.gstins(bill.entity_id)
    ship_to = await engine._r.purchase.ship_to_location(bill.purchase_order_id)
    if ship_to is not None:
        for number, location in gstins:
            if location == ship_to:
                return number[:2]
    if bill.purchase_order_id is None:
        primary = await engine._r.purchase.primary_gstin(bill.entity_id)
        if primary:
            return primary[:2]
    states = {number[:2] for number, _ in gstins}
    return next(iter(states)) if len(states) == 1 else None


async def build_purchase(
    engine: TallySyncEngine,
    item: TallySyncItem,
    batch: dict[uuid.UUID, TallySyncItem],
    mapping: Mapping,
) -> tuple[VoucherItem, dict[str, Any]]:
    bill = await engine._r.purchase.bill(item.source_id)
    if bill is None:
        raise BuildProblemError("source_missing")
    if (
        bill.status not in LIVE_BILL
        or bill.approved_at is None
        or item.idempotency_key != purchase_key(bill.id, bill.approved_at)
    ):
        raise _cancelled_before_sent()
    await _wait_for_older_cancellations(engine, bill)
    row = await engine._r.sources.party(bill.supplier_id)
    if row is None:
        raise BuildProblemError("source_missing")
    ledger = await engine.party_ledger(bill.supplier_id, batch)
    booking = await engine._booking_for(bill.currency, bill.bill_date, bill.ref, mapping)
    our_state = await _our_state(engine, bill) if mapping.country == "IN" else None
    route = v.gst_route(
        country=mapping.country,
        supplier_country=row.party.country,
        supplier_gstin=_gstin_of(row.party.tax_ids),
        our_state=our_state,
        tax=bill.tax_amount,
        supplier=row.party.legal_name,
        ref=bill.ref,
    )
    facts = v.BillFacts(
        id=bill.id,
        ref=bill.ref,
        supplier_ref=bill.supplier_bill_number,
        currency=bill.currency,
        bill_date=bill.bill_date,
        service=bill.kind == VendorBillKind.SERVICE.value,
        subtotal=bill.subtotal_amount,
        freight=bill.freight_amount,
        other_charges=bill.other_charges_amount,
        tax=bill.tax_amount,
    )
    body = v.purchase_voucher(
        facts,
        party_ledger=ledger,
        booking=booking,
        route=route,
        ledgers=mapping.ledgers,
        types=mapping.types,
    )
    basis = {
        "booking": booking.as_basis(),
        "party": ledger,
        "bill_name": bill.supplier_bill_number,
    }
    return engine._set_voucher(item, body), basis


async def _wait_for_older_cancellations(engine: TallySyncEngine, bill: VendorBill) -> None:
    """A bill approved again reuses its voucher number: the earlier voucher is cancelled first."""
    from app.services.tally.engine import WaitForError, cancel_key

    for older in await engine._r.items.for_source(
        BILL, bill.id, kind=SyncKind.PURCHASE_VOUCHER.value
    ):
        if bill.approved_at is not None and older.idempotency_key == purchase_key(
            bill.id, bill.approved_at
        ):
            continue
        cancel = await engine._r.items.by_key(cancel_key(older.id))
        if cancel is None or cancel.status in (
            TallySyncStatus.SUCCEEDED.value,
            TallySyncStatus.CANCELLED.value,
        ):
            continue
        engine._wait_or_fail(cancel)
        raise WaitForError(cancel)


async def _bill_basis(
    engine: TallySyncEngine,
    bill: VendorBill,
    batch: dict[uuid.UUID, TallySyncItem],
    mapping: Mapping,
) -> tuple[v.Booking, str, str]:
    """(booking, supplier ledger, supplier bill number) from the bill's purchase voucher: the
    payments adjust the bill that voucher created."""
    from app.services.tally.engine import WaitForError, basis_of

    if bill.approved_at is None:
        raise BuildProblemError("source_missing")
    purchase = await engine._r.items.by_key(purchase_key(bill.id, bill.approved_at))
    if purchase is None:
        sync_from = mapping.settings.sync_from
        if sync_from is not None and bill.bill_date < sync_from:
            raise BuildProblemError("bill_not_synced", ref=bill.ref, date=sync_from.isoformat())
        purchase = await reconcile_vendor_bill(engine, bill.id, sync_from)
        if purchase is None:
            raise BuildProblemError("source_missing")
        raise WaitForError(purchase)
    if purchase.status != TallySyncStatus.SUCCEEDED.value and purchase.id not in batch:
        engine._wait_or_fail(purchase)
        raise WaitForError(purchase)
    basis = basis_of(purchase)
    booking_data = basis.get("booking")
    party = basis.get("party")
    name = basis.get("bill_name")
    if not isinstance(booking_data, dict) or not isinstance(party, str):
        raise BuildProblemError("source_missing")
    return (
        v.Booking.from_basis(booking_data),
        party,
        name if isinstance(name, str) else bill.supplier_bill_number,
    )


async def build_payment(
    engine: TallySyncEngine,
    item: TallySyncItem,
    batch: dict[uuid.UUID, TallySyncItem],
    mapping: Mapping,
) -> tuple[VoucherItem, dict[str, Any]]:
    payment = await engine._r.purchase.payment(item.source_id)
    if payment is None:
        raise BuildProblemError("source_missing")
    if payment.status != OutgoingPaymentStatus.RECORDED.value:
        raise _cancelled_before_sent()
    base = mapping.base
    settings = mapping.settings
    rate: Decimal | None = None
    if payment.currency != base and payment.converted_currency != base:
        found = await engine._rate(
            payment.currency, base, payment.payment_date, settings.rate_max_age_days, settings
        )
        rate = None if found is None else found.rate
    facts = v.SupplierPaymentFacts(
        id=payment.id,
        ref=payment.ref,
        payment_date=payment.payment_date,
        currency=payment.currency,
        amount=payment.amount,
        bank_charges=payment.bank_charges,
        converted_amount=payment.converted_amount,
        converted_currency=payment.converted_currency,
        bank_account_id=payment.bank_account_id,
    )
    bank = v.payment_bank(facts, base=base, rate=rate, rate_age_days=settings.rate_max_age_days)
    against: tuple[str, v.Booking, Decimal] | None = None
    basis: dict[str, Any] = {}
    if payment.vendor_bill_id is not None:
        bill = await engine._r.purchase.bill(payment.vendor_bill_id)
        if bill is None:
            raise BuildProblemError("source_missing")
        booking, ledger, name = await _bill_basis(engine, bill, batch, mapping)
        paid_before = ZERO
        if payment.recorded_at is not None:
            until = (payment.recorded_at, payment.id)
            for other in await engine._r.purchase.recorded_payments_of_bill(bill.id):
                if (
                    other.id != payment.id
                    and other.recorded_at is not None
                    and (other.recorded_at, other.id) < until
                ):
                    paid_before += other.amount
        against = (name, booking, paid_before)
        basis["booking"] = booking.as_basis()
    else:
        ledger = await engine.party_ledger(payment.payee_party_id, batch)
    payee = await engine._r.sources.party(payment.payee_party_id)
    body = v.payment_voucher(
        facts,
        supplier=payee.party.legal_name if payee is not None else "",
        party_ledger=ledger,
        bank=bank,
        bill=against,
        base=base,
        ledgers=mapping.ledgers,
        types=mapping.types,
    )
    basis["party"] = ledger
    return engine._set_voucher(item, body), basis
