"""Shared helpers for advances, realised FX and payments out (ADR 0121-0123): balance statuses,
read builders (amount visibility applied once, ADR 0044) and the booked-rate stamp."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from decimal import Decimal

from app.core import copy
from app.core.money_constants import AdvanceStatus, RealisedFxKind
from app.core.payment_constants import FxRateSource, PaymentStatus
from app.models.money import OrderAdvance
from app.models.payments import Invoice, PaymentReceived
from app.models.tenant import Tenant
from app.repositories.payments import FxRateRepository
from app.schemas.money import AdvanceRead, FxRateUsed, MissingRate, RealisedFxLine
from app.services.payments.ageing import REPORT_RATE_MAX_AGE_DAYS, RateRow
from app.services.payments.realised_fx import BaseRate, FxResult, table_rate

ADVANCE = "order_advance"


def advance_status(advance: OrderAdvance) -> AdvanceStatus:
    """The status its balance implies (a released advance stays released)."""
    if advance.status == AdvanceStatus.RELEASED.value:
        return AdvanceStatus.RELEASED
    if advance.applied_amount == 0:
        return AdvanceStatus.HELD
    if advance.applied_amount == advance.amount:
        return AdvanceStatus.APPLIED
    return AdvanceStatus.PARTIALLY_APPLIED


def payment_status(payment: PaymentReceived) -> PaymentStatus:
    if payment.allocated_amount == 0:
        return PaymentStatus.UNALLOCATED
    if payment.allocated_amount == payment.amount:
        return PaymentStatus.ALLOCATED
    return PaymentStatus.PARTIALLY_ALLOCATED


def advance_read(
    a: OrderAdvance,
    *,
    order_refs: Mapping[uuid.UUID, str],
    names: Mapping[uuid.UUID, str],
    invoice_refs: Mapping[uuid.UUID, tuple[str | None, str]],
    visible: bool,
) -> AdvanceRead:
    proforma_ref = (
        invoice_refs.get(a.proforma_invoice_id, (None, ""))[0]
        if a.proforma_invoice_id is not None
        else None
    )
    return AdvanceRead(
        id=a.id,
        payment_id=a.payment_id,
        sales_order_id=a.sales_order_id,
        sales_order_ref=order_refs.get(a.sales_order_id),
        customer_id=a.customer_id,
        customer_name=names.get(a.customer_id),
        proforma_invoice_id=a.proforma_invoice_id,
        proforma_ref=proforma_ref,
        currency=a.currency,
        received_on=a.received_on,
        status=AdvanceStatus(a.status),
        status_label=copy.ADVANCE_STATUS_LABELS[a.status],
        amounts_visible=visible,
        amount=a.amount if visible else None,
        applied_amount=a.applied_amount if visible else None,
        remaining_amount=(
            (
                Decimal(0)
                if a.status == AdvanceStatus.RELEASED.value
                else a.amount - a.applied_amount
            )
            if visible
            else None
        ),
        released_at=a.released_at,
        release_reason=a.release_reason,
        created_at=a.created_at,
        version=a.version,
    )


def rate_used(rate: BaseRate) -> FxRateUsed:
    return FxRateUsed(
        currency=rate.currency,
        base_currency=rate.base,
        rate=rate.rate,
        rate_date=rate.rate_date,
        basis=rate.basis,
        basis_label=copy.FX_BASIS_LABELS[rate.basis.value],
        source=rate.source,
        fx_rate_id=rate.fx_rate_id,
        inverse=rate.inverse,
    )


def fx_line(
    *,
    allocation_id: uuid.UUID,
    payment: PaymentReceived,
    invoice: Invoice,
    advance_id: uuid.UUID | None,
    amount: Decimal,
    invoice_amount: Decimal,
    bank_charges: Decimal,
    base: str,
    kind: RealisedFxKind,
    booked: BaseRate | None,
    realised: BaseRate | None,
    result: FxResult,
    missing: MissingRate | None,
) -> RealisedFxLine:
    return RealisedFxLine(
        allocation_id=allocation_id,
        payment_id=payment.id,
        payment_reference=payment.bank_reference,
        invoice_id=invoice.id,
        invoice_ref=invoice.ref,
        customer_id=invoice.customer_id,
        shipment_id=invoice.shipment_id,
        advance_id=advance_id,
        kind=kind,
        kind_label=copy.REALISED_FX_KIND_LABELS[kind.value],
        realised_on=payment.value_date,
        invoice_currency=invoice.currency,
        invoice_amount=invoice_amount,
        bank_charges=bank_charges,
        payment_currency=payment.currency,
        amount=amount,
        base_currency=base,
        booked_rate=rate_used(booked) if booked is not None else None,
        realised_rate=rate_used(realised) if realised is not None else None,
        booked_base=result.booked_base,
        realised_base=result.realised_base,
        gain=result.gain,
        status=result.status,
        status_label=copy.REALISED_FX_STATUS_LABELS[result.status.value],
        missing=missing,
    )


async def stamp_booked_rate(
    invoice: Invoice, tenant: Tenant | None, fx_rates: FxRateRepository
) -> None:
    """Copy the rate a foreign-currency invoice is booked at when it is issued (ADR 0123 §1).
    Nothing for an invoice in the base currency, or when no rate is recorded yet."""
    base = tenant.base_currency if tenant is not None else None
    if base is None or invoice.currency == base:
        return
    rows = [
        RateRow(r.id, r.base, r.quote, r.rate_date, r.rate, FxRateSource(r.source))
        for r in await fx_rates.around(
            [invoice.currency, base], on=invoice.issue_date, max_age_days=REPORT_RATE_MAX_AGE_DAYS
        )
    ]
    found = table_rate(rows, invoice.currency, base, invoice.issue_date)
    if found is None:
        return
    invoice.booked_fx_rate = found.rate
    invoice.booked_fx_rate_date = found.rate_date
    invoice.booked_fx_rate_source = found.source.value if found.source is not None else None
    invoice.booked_fx_rate_id = found.fx_rate_id
    invoice.booked_base_currency = base
