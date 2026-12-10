"""Building Tally vouchers and ledgers from EximFlow records (ADR 0117). Pure and deterministic.

Everything is posted in the workspace's base currency (the only form verified against Tally's
documentation; foreign-currency vouchers are TODO(verify)):

- A foreign invoice is booked at one rate (`Booking`), chosen when its sales voucher is built and
  reused by its notes and receipts, so the bill they adjust is the bill that was booked.
- Bill-side amounts telescope: an event that moves the invoice's balance from `a` to `a + x` (in
  the invoice's currency) posts `V(a + x) - V(a)` in base, where `V` converts once and rounds to
  the base currency's minor unit. The charges (invoice total, debit notes) and the clearances
  (credit notes, receipts) each sum to `V(their total)`, so an invoice that is fully settled in
  EximFlow nets to exactly zero in Tally, whatever the rounding of each step.
- A receipt's bank side is what the bank credited (telescoped over the payment's allocations the
  same way), its charges are converted at the receipt's own rate, and the difference from the
  booked bill is forex gain or loss; a residue in an all-base receipt goes to round-off.

Amounts in the output are positive with a side; the bridge applies Tally's sign convention.
Nothing here reads the database or the clock.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from enum import StrEnum

from app.core import copy
from app.core.tally_constants import (
    DEFAULT_LEDGER_NAME_TEMPLATE,
    LEDGER_NAME_TOKENS,
    TALLY_NAME_MAX,
    BillType,
    EntrySide,
    LedgerAction,
)
from app.schemas.tally import (
    BillAllocation,
    CancelBody,
    LedgerBody,
    VoucherBody,
    VoucherEntry,
)
from app.services.payments.money import ZERO, fmt, round_money

_TOKEN = re.compile(r"\{([^{}]*)\}")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
_SPACES = re.compile(r"\s+")
VOUCHER_NUMBER_MAX = 64
NARRATION_MAX = 500


class BuildProblemError(Exception):
    """A voucher can't be built yet: a mapping, a rate or a record is missing. `code` keys
    `copy.TALLY_SYNC_ERRORS`; the item waits with that message instead of inventing a value."""

    def __init__(self, code: str, **params: str) -> None:
        super().__init__(code)
        self.code = code
        self.params = params

    @property
    def message(self) -> str:
        return copy.TALLY_SYNC_ERRORS[self.code].format(**self.params)


def missing(field_name: str, tax_label: str = "Tax") -> BuildProblemError:
    label = copy.TALLY_MAPPING_LABELS[field_name].format(tax=tax_label)
    return BuildProblemError("mapping_missing", field=label)


# ================================================================ inputs


@dataclass(frozen=True)
class Ledgers:
    sales: str | None = None
    credit_note: str | None = None
    debit_note: str | None = None
    bank: str | None = None
    bank_by_account: Mapping[str, str] = field(default_factory=dict)
    bank_charges: str | None = None
    forex: str | None = None
    round_off: str | None = None
    tax: str | None = None
    tax_label: str = "Tax"
    # --- #654 purchase vouchers
    purchase: str | None = None
    expense: str | None = None
    input_tax: str | None = None
    input_igst: str | None = None
    input_cgst: str | None = None
    input_sgst: str | None = None
    # --- end #654

    def bank_for(self, account_id: uuid.UUID | None) -> str:
        if account_id is not None and str(account_id) in self.bank_by_account:
            return self.bank_by_account[str(account_id)]
        if self.bank is None:
            raise missing("bank_ledger")
        return self.bank


@dataclass(frozen=True)
class VoucherTypes:
    sales: str = "Sales"
    receipt: str = "Receipt"
    credit_note: str = "Credit Note"
    debit_note: str = "Debit Note"
    # --- #654 purchase vouchers
    purchase: str = "Purchase"
    payment: str = "Payment"
    # --- end #654


@dataclass(frozen=True)
class Booking:
    """How an invoice's currency became base: `rate` base per 1 unit (None when it is base)."""

    currency: str
    base: str
    rate: Decimal | None = None
    rate_date: date | None = None
    source: str | None = None
    fx_rate_id: uuid.UUID | None = None

    def value(self, amount: Decimal) -> Decimal:
        """`V`: an invoice-currency amount in base, converted once."""
        if self.rate is None:
            return round_money(amount, self.base)
        return round_money(amount * self.rate, self.base)

    def step(self, before: Decimal, amount: Decimal) -> Decimal:
        """The base amount of a step from `before` to `before + amount` (telescoping)."""
        return self.value(before + amount) - self.value(before)

    def as_basis(self) -> dict[str, str | None]:
        return {
            "currency": self.currency,
            "base": self.base,
            "rate": None if self.rate is None else format(self.rate, "f"),
            "rate_date": None if self.rate_date is None else self.rate_date.isoformat(),
            "source": self.source,
            "fx_rate_id": None if self.fx_rate_id is None else str(self.fx_rate_id),
        }

    @classmethod
    def from_basis(cls, data: Mapping[str, object]) -> Booking:
        rate = data.get("rate")
        rate_date = data.get("rate_date")
        fx_rate_id = data.get("fx_rate_id")
        source = data.get("source")
        return cls(
            currency=str(data["currency"]),
            base=str(data["base"]),
            rate=Decimal(str(rate)) if rate is not None else None,
            rate_date=date.fromisoformat(str(rate_date)) if rate_date is not None else None,
            source=str(source) if source is not None else None,
            fx_rate_id=uuid.UUID(str(fx_rate_id)) if fx_rate_id is not None else None,
        )


@dataclass(frozen=True)
class InvoiceFacts:
    id: uuid.UUID
    ref: str
    currency: str
    issue_date: date
    total: Decimal
    buyer_reference: str | None = None


@dataclass(frozen=True)
class NoteFacts:
    id: uuid.UUID
    ref: str
    kind: str  # credit | debit
    note_date: date
    amount: Decimal  # invoice currency, tax included
    tax_amount: Decimal | None
    reason: str


@dataclass(frozen=True)
class PaymentFacts:
    id: uuid.UUID
    currency: str
    amount: Decimal
    value_date: date
    bank_reference: str | None
    bank_account_id: uuid.UUID | None
    converted_amount: Decimal | None = None
    converted_currency: str | None = None


@dataclass(frozen=True)
class AllocationFacts:
    id: uuid.UUID
    amount: Decimal  # payment currency
    invoice_amount: Decimal  # invoice currency
    bank_charges: Decimal  # invoice currency


@dataclass(frozen=True)
class PartyFacts:
    id: uuid.UUID
    legal_name: str
    display_name: str | None
    country: str
    country_name: str | None
    default_currency: str | None
    address: Sequence[str] = ()
    region: str | None = None
    postal_code: str | None = None
    email: str | None = None
    domestic: bool = False


# ================================================================ helpers


def _amount(value: Decimal, base: str) -> Decimal:
    return round_money(value, base)


def _clean(text: str, limit: int) -> str:
    return _SPACES.sub(" ", _CONTROL.sub(" ", text)).strip()[:limit]


def _balanced(entries: Sequence[VoucherEntry]) -> list[VoucherEntry]:
    """Drop zero lines and refuse a voucher whose sides differ (a bug, never sent)."""
    kept = [e for e in entries if e.amount != ZERO]
    if any(e.amount < ZERO for e in kept):
        raise AssertionError("a voucher line can't be negative")
    debit = sum((e.amount for e in kept if e.side is EntrySide.DEBIT), ZERO)
    credit = sum((e.amount for e in kept if e.side is EntrySide.CREDIT), ZERO)
    if debit != credit or debit == ZERO:
        raise AssertionError(f"unbalanced voucher: debit {debit} credit {credit}")
    return kept


def _entry(
    ledger: str,
    side: EntrySide,
    amount: Decimal,
    *,
    bill: tuple[str, BillType] | None = None,
) -> VoucherEntry:
    bills = (
        [BillAllocation(name=bill[0], type=bill[1], amount=amount)]
        if bill is not None and amount > ZERO
        else []
    )
    return VoucherEntry.model_construct(
        ledger=ledger, side=side, amount=amount, is_party=bill is not None, bills=bills
    )


def _foreign(booking: Booking, amount: Decimal) -> str:
    """The narration part saying how a foreign amount was converted."""
    if booking.rate is None:
        return ""
    return copy.TALLY_NARRATIONS["foreign"].format(
        amount=fmt(amount, booking.currency),
        rate=format(booking.rate.normalize(), "f"),
        base=booking.base,
        source=booking.source or "recorded",
        rate_date=booking.rate_date.isoformat() if booking.rate_date else "",
    )


def _narration(*parts: str) -> str:
    return _clean(" · ".join(p for p in parts if p), NARRATION_MAX)


# ================================================================ party ledgers


def validate_template(template: str) -> str:
    """The template's problem as a `copy.TALLY` key, or "" when it is usable."""
    tokens = _TOKEN.findall(template)
    if template.count("{") != len(tokens) or template.count("}") != len(tokens):
        return "template_braces"
    if any(t not in LEDGER_NAME_TOKENS for t in tokens):
        return "template_tokens"
    if not {"legal_name", "display_name"} & set(tokens):
        return "template_needs_name"
    return ""


def ledger_name(party: PartyFacts, template: str = DEFAULT_LEDGER_NAME_TEMPLATE) -> str:
    """The name a new customer ledger gets in Tally."""
    if validate_template(template):
        template = DEFAULT_LEDGER_NAME_TEMPLATE
    values = {
        "legal_name": party.legal_name,
        "display_name": party.display_name or party.legal_name,
        "country": party.country,
        "currency": party.default_currency or "",
    }
    name = _TOKEN.sub(lambda m: values[m.group(1)], template)
    name = _clean(name.replace("()", ""), TALLY_NAME_MAX)
    return name or _clean(party.legal_name, TALLY_NAME_MAX)


def ledger_body(party: PartyFacts, *, name: str, action: LedgerAction, group: str) -> LedgerBody:
    address = [_clean(line, 200) for line in party.address if line and line.strip()]
    return LedgerBody(
        name=name,
        action=action,
        parent=group,
        mailing_name=_clean(party.legal_name, TALLY_NAME_MAX),
        address=address[:5],
        country=party.country_name or party.country,
        # Tally's state list is the home country's; a foreign region would not match it.
        state=_clean(party.region, 100) if party.domestic and party.region else None,
        pincode=_clean(party.postal_code, 32) if party.postal_code else None,
        email=party.email,
        bill_wise=True,
    )


# ================================================================ vouchers


def sales_voucher(
    invoice: InvoiceFacts,
    *,
    party_ledger: str,
    booking: Booking,
    ledgers: Ledgers,
    types: VoucherTypes,
) -> VoucherBody:
    """Dr the customer (a new bill named after the invoice), Cr sales."""
    if ledgers.sales is None:
        raise missing("sales_ledger")
    amount = booking.value(invoice.total)
    narration = _narration(
        copy.TALLY_NARRATIONS["sales"].format(ref=invoice.ref),
        _foreign(booking, invoice.total),
    )
    entries = _balanced(
        [
            _entry(party_ledger, EntrySide.DEBIT, amount, bill=(invoice.ref, BillType.NEW_REF)),
            _entry(ledgers.sales, EntrySide.CREDIT, amount),
        ]
    )
    return VoucherBody(
        type=types.sales,
        number=invoice.ref[:VOUCHER_NUMBER_MAX],
        date=invoice.issue_date,
        narration=narration,
        entries=entries,
    )


def note_voucher(
    note: NoteFacts,
    invoice: InvoiceFacts,
    *,
    party_ledger: str,
    booking: Booking,
    before: Decimal,
    ledgers: Ledgers,
    types: VoucherTypes,
) -> VoucherBody:
    """A credit note clears part of the bill (Cr customer, Dr the note ledger and the tax part);
    a debit note adds to it (Dr customer, Cr the note ledger and the tax part).

    `before` is, in the invoice's currency, what the same side of the bill had moved before this
    note: earlier clearances for a credit note, the total plus earlier debit notes for a debit
    note."""
    credit = note.kind == "credit"
    note_ledger = ledgers.credit_note if credit else ledgers.debit_note
    if note_ledger is None:
        raise missing("credit_note_ledger" if credit else "debit_note_ledger")
    party_amount = booking.step(before, note.amount)
    tax = note.tax_amount or ZERO
    # Never more than the note itself (a note that is all tax, rounded on its own).
    tax_amount = min(booking.value(tax), party_amount) if tax > ZERO else ZERO
    if tax_amount > ZERO and ledgers.tax is None:
        raise missing("tax_ledger", ledgers.tax_label)
    net = party_amount - tax_amount
    party_side, other_side = (
        (EntrySide.CREDIT, EntrySide.DEBIT) if credit else (EntrySide.DEBIT, EntrySide.CREDIT)
    )
    entries = [_entry(note_ledger, other_side, net)]
    if tax_amount > ZERO:
        assert ledgers.tax is not None
        entries.append(_entry(ledgers.tax, other_side, tax_amount))
    entries.append(
        _entry(party_ledger, party_side, party_amount, bill=(invoice.ref, BillType.AGST_REF))
    )
    narration = _narration(
        copy.TALLY_NARRATIONS["credit_note" if credit else "debit_note"].format(
            ref=note.ref, invoice=invoice.ref, reason=note.reason
        ),
        _foreign(booking, note.amount),
    )
    return VoucherBody(
        type=types.credit_note if credit else types.debit_note,
        number=note.ref[:VOUCHER_NUMBER_MAX],
        date=note.note_date,
        narration=narration,
        entries=_balanced(entries),
    )


@dataclass(frozen=True)
class BankSide:
    """What the bank credited for one allocation, in base, and how it was worked out."""

    amount: Decimal


def bank_side(
    payment: PaymentFacts,
    allocation: AllocationFacts,
    *,
    allocated_before: Decimal,
    base: str,
    payment_rate: Decimal | None,
    label: str,
    rate_age_days: int = 0,
) -> BankSide:
    """The base amount the bank credited for `allocation`, telescoped over the payment's
    allocations (`allocated_before` in the payment's currency) so they add up to what the bank
    credited for the whole payment.

    - a payment in base: its own amount;
    - converted by the bank into base: its share of `converted_amount`;
    - otherwise (held in a foreign-currency account): at `payment_rate` (base per unit on the
      value date), which the caller looked up; None means no rate was found."""
    if payment.currency == base:
        return BankSide(_amount(allocation.amount, base))
    if payment.converted_currency == base and payment.converted_amount is not None:
        total, whole = payment.converted_amount, payment.amount

        def share(y: Decimal) -> Decimal:
            return round_money(total * y / whole, base)

    elif payment_rate is not None:
        rate = payment_rate

        def share(y: Decimal) -> Decimal:
            return round_money(y * rate, base)

    else:
        raise BuildProblemError(
            "rate_missing",
            currency=payment.currency,
            base=base,
            date=payment.value_date.isoformat(),
            days=str(rate_age_days),
            ref=label,
        )
    after = allocated_before + allocation.amount
    return BankSide(share(after) - share(allocated_before))


def receipt_number(invoice_ref: str, sequence: int, allocation_id: uuid.UUID) -> str:
    """`<invoice>/R<n>`: the n-th receipt against the invoice (reversed ones keep their number)."""
    number = f"{invoice_ref}/R{sequence}"
    if len(number) <= VOUCHER_NUMBER_MAX:
        return number
    return f"R-{allocation_id.hex[:12]}"


def receipt_voucher(
    allocation: AllocationFacts,
    payment: PaymentFacts,
    invoice: InvoiceFacts,
    *,
    number: str,
    party_ledger: str,
    booking: Booking,
    cleared_before: Decimal,
    bank: BankSide,
    ledgers: Ledgers,
    types: VoucherTypes,
) -> VoucherBody:
    """Dr bank (what the bank credited), Dr bank charges, Cr the customer against the invoice's
    bill at its booking rate; the difference is forex gain or loss (or round-off when nothing was
    foreign)."""
    base = booking.base
    bank_ledger = ledgers.bank_for(payment.bank_account_id)
    cleared = allocation.invoice_amount + allocation.bank_charges
    party_amount = booking.step(cleared_before, cleared)
    charges = ZERO
    if allocation.bank_charges > ZERO:
        if ledgers.bank_charges is None:
            raise missing("bank_charges_ledger")
        if invoice.currency == base:
            charges = _amount(allocation.bank_charges, base)
        else:
            # At the receipt's own rate: what the bank credited per unit of invoice currency.
            charges = round_money(
                allocation.bank_charges * bank.amount / allocation.invoice_amount, base
            )
    difference = party_amount - bank.amount - charges
    entries = [
        _entry(bank_ledger, EntrySide.DEBIT, bank.amount),
        _entry(ledgers.bank_charges or "", EntrySide.DEBIT, charges),
    ]
    if difference != ZERO:
        foreign = invoice.currency != base or payment.currency != base
        ledger = ledgers.forex if foreign else ledgers.round_off
        if ledger is None:
            raise missing("forex_gain_loss_ledger" if foreign else "round_off_ledger")
        side = EntrySide.DEBIT if difference > ZERO else EntrySide.CREDIT
        entries.append(_entry(ledger, side, abs(difference)))
    entries.append(
        _entry(party_ledger, EntrySide.CREDIT, party_amount, bill=(invoice.ref, BillType.AGST_REF))
    )
    reference = (
        copy.TALLY_NARRATIONS["bank_reference"].format(reference=payment.bank_reference)
        if payment.bank_reference
        else ""
    )
    narration = _narration(
        copy.TALLY_NARRATIONS["receipt"].format(invoice=invoice.ref),
        fmt(allocation.amount, payment.currency),
        reference,
        _foreign(booking, cleared),
    )
    return VoucherBody(
        type=types.receipt,
        number=number,
        date=payment.value_date,
        narration=narration,
        entries=_balanced(entries),
    )


def cancel_body(
    *, voucher_type: str, number: str, voucher_date: date, reason: str | None
) -> CancelBody:
    narration = (
        copy.TALLY_NARRATIONS["cancel"].format(reason=reason)
        if reason
        else copy.TALLY_NARRATIONS["cancel_default"]
    )
    return CancelBody(
        type=voucher_type,
        number=number,
        date=voucher_date,
        narration=_clean(narration, NARRATION_MAX),
    )


# --- #654 purchase vouchers (ADR 0732)
@dataclass(frozen=True)
class BillFacts:
    """A supplier bill as a voucher needs it (amounts in the bill's currency)."""

    id: uuid.UUID
    ref: str
    supplier_ref: str  # the supplier's own bill number
    currency: str
    bill_date: date
    service: bool
    subtotal: Decimal
    freight: Decimal
    other_charges: Decimal
    tax: Decimal

    @property
    def net(self) -> Decimal:
        return self.subtotal + self.freight + self.other_charges

    @property
    def total(self) -> Decimal:
        return self.net + self.tax


@dataclass(frozen=True)
class SupplierPaymentFacts:
    """A recorded supplier payment (amounts in the payment's currency)."""

    id: uuid.UUID
    ref: str
    payment_date: date
    currency: str
    amount: Decimal
    bank_charges: Decimal | None
    converted_amount: Decimal | None
    converted_currency: str | None
    bank_account_id: uuid.UUID | None


class TaxRoute(StrEnum):
    INPUT_TAX = "input_tax"  # outside India: one input tax ledger
    IGST = "igst"
    CGST_SGST = "cgst_sgst"


def gst_route(
    *,
    country: str,
    supplier_country: str,
    supplier_gstin: str | None,
    our_state: str | None,
    tax: Decimal,
    supplier: str,
    ref: str,
) -> TaxRoute:
    """Which input tax ledgers a bill's tax goes to.

    TODO(verify): IN-TALLY-GST-SPLIT. Same state as the supplier (first two characters of its
    GSTIN) is CGST + SGST, another state or an import is IGST (CGST Act s.9; IGST Act ss.5, 7-8,
    10). A V1 default for a tax adviser to confirm (place of supply is not modelled)."""
    if country != "IN":
        return TaxRoute.INPUT_TAX
    if supplier_country != "IN" or tax == ZERO:
        return TaxRoute.IGST
    if not supplier_gstin or not supplier_gstin[:2].isdigit():
        raise BuildProblemError("supplier_gstin_missing", supplier=supplier)
    if our_state is None:
        raise BuildProblemError("gst_state_unknown", ref=ref)
    return TaxRoute.CGST_SGST if supplier_gstin[:2] == our_state else TaxRoute.IGST


def purchase_voucher(
    bill: BillFacts,
    *,
    party_ledger: str,
    booking: Booking,
    route: TaxRoute,
    ledgers: Ledgers,
    types: VoucherTypes,
) -> VoucherBody:
    """Dr purchases (goods) or expenses (service), Dr input tax, Cr the supplier (a new bill named
    after the supplier's bill number). The voucher totals `V(total)`."""
    base = booking.base
    if bill.service:
        if ledgers.expense is None:
            raise missing("expense_ledger")
        cost_ledger = ledgers.expense
    else:
        if ledgers.purchase is None:
            raise missing("purchase_ledger")
        cost_ledger = ledgers.purchase
    net = booking.value(bill.net)
    tax = booking.step(bill.net, bill.tax)
    entries = [_entry(cost_ledger, EntrySide.DEBIT, net)]
    if tax > ZERO:
        entries.extend(_tax_entries(tax, route, ledgers, base))
    entries.append(
        _entry(
            party_ledger,
            EntrySide.CREDIT,
            net + tax,
            bill=(_clean(bill.supplier_ref, TALLY_NAME_MAX), BillType.NEW_REF),
        )
    )
    narration = _narration(
        copy.TALLY_NARRATIONS["purchase"].format(
            supplier_ref=bill.supplier_ref, bill_date=bill.bill_date.isoformat(), ref=bill.ref
        ),
        _foreign(booking, bill.total),
    )
    return VoucherBody(
        type=types.purchase,
        number=bill.ref[:VOUCHER_NUMBER_MAX],
        date=bill.bill_date,
        narration=narration,
        entries=_balanced(entries),
    )


def _tax_entries(tax: Decimal, route: TaxRoute, ledgers: Ledgers, base: str) -> list[VoucherEntry]:
    if route is TaxRoute.INPUT_TAX:
        if ledgers.input_tax is None:
            raise missing("input_tax_ledger")
        return [_entry(ledgers.input_tax, EntrySide.DEBIT, tax)]
    if route is TaxRoute.IGST:
        if ledgers.input_igst is None:
            raise missing("input_igst_ledger")
        return [_entry(ledgers.input_igst, EntrySide.DEBIT, tax)]
    cgst = round_money(tax / 2, base)
    sgst = tax - cgst
    if ledgers.input_cgst is None:
        raise missing("input_cgst_ledger")
    if sgst > ZERO and ledgers.input_sgst is None:
        raise missing("input_sgst_ledger")
    out = [_entry(ledgers.input_cgst, EntrySide.DEBIT, cgst)]
    if ledgers.input_sgst is not None:
        out.append(_entry(ledgers.input_sgst, EntrySide.DEBIT, sgst))
    return out


@dataclass(frozen=True)
class PaymentBank:
    """What left the bank for a supplier payment, in base: the payment and its charges."""

    amount: Decimal
    charges: Decimal


def payment_bank(
    payment: SupplierPaymentFacts, *, base: str, rate: Decimal | None, rate_age_days: int
) -> PaymentBank:
    """In base: the amount when it is base; the bank's converted amount when it converted into
    base; else at `rate` (base per unit on the payment date; None means none was found)."""
    charges = payment.bank_charges or ZERO
    if payment.currency == base:
        return PaymentBank(_amount(payment.amount, base), _amount(charges, base))
    if payment.converted_currency == base and payment.converted_amount is not None:
        total = payment.converted_amount
        return PaymentBank(
            _amount(total, base), round_money(charges * total / payment.amount, base)
        )
    if rate is None:
        raise BuildProblemError(
            "rate_missing",
            currency=payment.currency,
            base=base,
            date=payment.payment_date.isoformat(),
            days=str(rate_age_days),
            ref=payment.ref,
        )
    return PaymentBank(round_money(payment.amount * rate, base), round_money(charges * rate, base))


def payment_voucher(
    payment: SupplierPaymentFacts,
    *,
    supplier: str,
    party_ledger: str,
    bank: PaymentBank,
    bill: tuple[str, Booking, Decimal] | None,
    base: str,
    ledgers: Ledgers,
    types: VoucherTypes,
) -> VoucherBody:
    """Dr the supplier (against the bill at its booking rate, or a new reference), Dr bank
    charges, Cr the bank; the difference is forex gain or loss (round-off when all in base).

    `bill` is (the supplier's bill number, how it was booked, what other payments settled
    before this one, in the bill's currency)."""
    bank_ledger = ledgers.bank_for(payment.bank_account_id)
    if bill is None:
        supplier_debit = bank.amount
        allocation = (payment.ref, BillType.NEW_REF)
        foreign = payment.currency != base
    else:
        name, booking, paid_before = bill
        supplier_debit = booking.step(paid_before, payment.amount)
        allocation = (_clean(name, TALLY_NAME_MAX), BillType.AGST_REF)
        foreign = payment.currency != base or booking.currency != base
    if bank.charges > ZERO and ledgers.bank_charges is None:
        raise missing("bank_charges_ledger")
    difference = supplier_debit - bank.amount
    entries = [
        _entry(party_ledger, EntrySide.DEBIT, supplier_debit, bill=allocation),
        _entry(ledgers.bank_charges or "", EntrySide.DEBIT, bank.charges),
    ]
    if difference != ZERO:
        ledger = ledgers.forex if foreign else ledgers.round_off
        if ledger is None:
            raise missing("forex_gain_loss_ledger" if foreign else "round_off_ledger")
        entries.append(
            _entry(
                ledger, EntrySide.CREDIT if difference > ZERO else EntrySide.DEBIT, abs(difference)
            )
        )
    entries.append(_entry(bank_ledger, EntrySide.CREDIT, bank.amount + bank.charges))
    return VoucherBody(
        type=types.payment,
        number=payment.ref[:VOUCHER_NUMBER_MAX],
        date=payment.payment_date,
        narration=_narration(
            copy.TALLY_NARRATIONS["payment"].format(ref=payment.ref, supplier=supplier),
            _foreign(bill[1], payment.amount) if bill is not None else "",
        ),
        entries=_balanced(entries),
    )


# --- end #654
