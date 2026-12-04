"""Building provider documents from EximFlow records (ADR 0395). Pure and deterministic: nothing
here reads the database or the clock.

A document goes in its own currency with EximFlow's exchange rate; lines are tax-inclusive, one
per document (EximFlow invoices carry a total, not priced lines), so the provider's total is what
the customer owes in EximFlow.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from app.clients.accounting.base import (
    AccountingAddress,
    AccountingContact,
    AccountingCreditNote,
    AccountingInvoice,
    AccountingLine,
    AccountingPayment,
    AccountingVoid,
    ExternalKind,
    ExternalRef,
)
from app.core import copy
from app.core.accounting_constants import (
    ERROR_MESSAGE_MAX,
    MappingKind,
    SyncErrorCode,
    SyncRecordType,
)
from app.models.payments import Invoice, InvoiceNote, PaymentAllocation, PaymentReceived
from app.repositories.tally import PartyRow

ONE = Decimal(1)
LINE_UNIT = "EA"


class BuildProblemError(Exception):
    """The document can't be built until a person acts (a mapping, a rate): the item waits with
    `message`, which names what is missing."""

    def __init__(self, code: SyncErrorCode, message: str) -> None:
        super().__init__(code.value)
        self.code = code
        self.message = message[:ERROR_MESSAGE_MAX]


def provider_label(provider: str) -> str:
    return copy.ACCOUNTING_PROVIDER_LABELS.get(provider, provider)


def idempotency_key(
    provider: str, record_type: str, record_id: uuid.UUID, action: str, record_version: int
) -> str:
    """The item's key (ADR 0395): one item per record, action and record version."""
    return f"{provider}:{record_type}:{record_id}:{action}:{record_version}"


def missing_mapping(
    kind: MappingKind, provider: str, *, label: str = "", currency: str = ""
) -> BuildProblemError:
    template = copy.ACCOUNTING_SYNC_ERRORS[f"mapping_missing_{kind.value}"]
    return BuildProblemError(
        SyncErrorCode.MAPPING_MISSING,
        template.format(label=label, provider=provider_label(provider), currency=currency),
    )


def rate_missing(
    provider: str, *, what: str, currency: str, base: str, on: date
) -> BuildProblemError:
    return BuildProblemError(
        SyncErrorCode.RATE_MISSING,
        copy.ACCOUNTING_SYNC_ERRORS["rate_missing"].format(
            what=what,
            currency=currency,
            base=base,
            date=on.isoformat(),
            provider=provider_label(provider),
        ),
    )


def describe(record_type: str, ref: str | None) -> str:
    """'Invoice EXP-INV-0098' — how a record is named in messages."""
    label = copy.ACCOUNTING_RECORD_LABELS.get(record_type, record_type)
    return f"{label} {ref}" if ref else label


def booked_rate(invoice: Invoice, base: str) -> Decimal | None:
    """EximFlow's rate for an invoice (and its notes): the one it was booked at when issued
    (ADR 0123). None for a base-currency invoice; a foreign one without it can't be built."""
    if invoice.currency == base:
        return None
    if invoice.booked_fx_rate is not None and invoice.booked_base_currency == base:
        return invoice.booked_fx_rate
    raise LookupError(invoice.currency)


def payment_rate(
    payment: PaymentReceived, invoice_currency: str, base: str, recorded: Decimal | None
) -> Decimal | None:
    """EximFlow's rate for a receipt, base per 1 unit of the invoice's currency: what the bank
    converted the credit at, else the rate recorded on or before the value date."""
    if invoice_currency == base:
        return None
    if (
        payment.currency == invoice_currency
        and payment.converted_currency == base
        and payment.fx_rate is not None
    ):
        return payment.fx_rate
    if recorded is not None:
        return recorded
    raise LookupError(invoice_currency)


@dataclass(frozen=True)
class LineRefs:
    """The mapped provider ids a document's line posts to."""

    account: str
    tax: str
    item: str | None = None


def contact(row: PartyRow, *, key: str, existing: ExternalRef | None = None) -> AccountingContact:
    party = row.party
    address = row.address
    lines: tuple[str, ...] = ()
    if address is not None:
        lines = tuple(x for x in (address.line1, address.line2) if x)
    tax_ids = tuple(
        (str(t.get("type", "")), str(t.get("value", "")))
        for t in (party.tax_ids or [])
        if isinstance(t, dict) and t.get("value")
    )
    return AccountingContact(
        local_id=party.id,
        name=party.legal_name,
        display_name=party.display_name,
        country=party.country,
        currency=party.default_currency,
        email=row.email,
        address=(
            AccountingAddress(
                lines=lines,
                city=address.city,
                region=address.region,
                postal_code=address.postal_code,
                country=party.country,
            )
            if address is not None
            else None
        ),
        tax_ids=tax_ids,
        existing=existing,
        idempotency_key=key,
    )


def _line(description: str, amount: Decimal, refs: LineRefs) -> AccountingLine:
    return AccountingLine(
        description=description[:500],
        quantity=ONE,
        unit=LINE_UNIT,
        unit_price=amount,
        account_ref=refs.account,
        tax_ref=refs.tax,
        item_ref=refs.item,
    )


def invoice(
    inv: Invoice,
    *,
    contact_ref: ExternalRef,
    base: str,
    rate: Decimal | None,
    refs: LineRefs,
    key: str,
) -> AccountingInvoice:
    assert inv.ref is not None
    return AccountingInvoice(
        local_id=inv.id,
        number=inv.ref,
        contact=contact_ref,
        issue_date=inv.issue_date,
        due_date=inv.due_date,
        currency=inv.currency,
        base_currency=base,
        exchange_rate=rate,
        lines=(_line(copy.ACCOUNTING["invoice_line"].format(ref=inv.ref), inv.total_amount, refs),),
        total=inv.total_amount,
        reference=inv.buyer_reference,
        idempotency_key=key,
    )


def debit_note(
    note: InvoiceNote,
    inv: Invoice,
    *,
    contact_ref: ExternalRef,
    base: str,
    rate: Decimal | None,
    refs: LineRefs,
    key: str,
) -> AccountingInvoice:
    """A debit note is an extra charge on the customer: an invoice of its own in the books."""
    description = copy.ACCOUNTING["debit_note_line"].format(ref=note.ref, invoice=inv.ref)
    return AccountingInvoice(
        local_id=note.id,
        number=note.ref,
        contact=contact_ref,
        issue_date=note.note_date,
        due_date=max(inv.due_date, note.note_date),
        currency=note.currency,
        base_currency=base,
        exchange_rate=rate,
        lines=(_line(f"{description}: {note.reason}", note.amount, refs),),
        total=note.amount,
        reference=inv.ref,
        idempotency_key=key,
    )


def credit_note(
    note: InvoiceNote,
    inv: Invoice,
    *,
    contact_ref: ExternalRef,
    invoice_ref: ExternalRef,
    base: str,
    rate: Decimal | None,
    refs: LineRefs,
    key: str,
) -> AccountingCreditNote:
    description = copy.ACCOUNTING["credit_note_line"].format(
        ref=note.ref, invoice=inv.ref, reason=note.reason
    )
    return AccountingCreditNote(
        local_id=note.id,
        number=note.ref,
        contact=contact_ref,
        note_date=note.note_date,
        currency=note.currency,
        base_currency=base,
        exchange_rate=rate,
        lines=(_line(description, note.amount, refs),),
        total=note.amount,
        applies_to=invoice_ref,
        reason=note.reason,
        idempotency_key=key,
    )


def payment(
    allocation: PaymentAllocation,
    paid: PaymentReceived,
    inv: Invoice,
    *,
    invoice_ref: ExternalRef,
    base: str,
    rate: Decimal | None,
    deposit_account: str,
    bank_charges_account: str | None,
    key: str,
) -> AccountingPayment:
    return AccountingPayment(
        local_id=allocation.id,
        invoice=invoice_ref,
        paid_on=paid.value_date,
        currency=inv.currency,
        base_currency=base,
        exchange_rate=rate,
        amount=allocation.invoice_amount,
        deposit_account_ref=deposit_account,
        bank_charges=allocation.bank_charges,
        bank_charges_account_ref=bank_charges_account,
        reference=paid.bank_reference,
        idempotency_key=key,
    )


def external_kind(record_type: str) -> str:
    """What a record becomes in the books (a debit note is an invoice there)."""
    match record_type:
        case SyncRecordType.CONTACT.value:
            return ExternalKind.CONTACT
        case SyncRecordType.CREDIT_NOTE.value:
            return ExternalKind.CREDIT_NOTE
        case SyncRecordType.PAYMENT.value:
            return ExternalKind.PAYMENT
    return ExternalKind.INVOICE


def void(ref: ExternalRef, reason: str | None, *, key: str) -> AccountingVoid:
    text = (
        copy.ACCOUNTING["void_reason"].format(reason=reason)
        if reason
        else copy.ACCOUNTING["void_reason_none"]
    )
    return AccountingVoid(ref=ref, reason=text[:500], idempotency_key=key)
