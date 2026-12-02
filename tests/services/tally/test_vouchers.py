"""Voucher and ledger building (ADR 0117): exact Decimal, base currency, telescoped bill sides.
All parties and numbers are synthetic."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.core.tally_constants import BillType, EntrySide, LedgerAction
from app.schemas.tally import VoucherBody
from app.services.tally.vouchers import (
    AllocationFacts,
    BankSide,
    Booking,
    BuildProblemError,
    InvoiceFacts,
    Ledgers,
    NoteFacts,
    PartyFacts,
    PaymentFacts,
    VoucherTypes,
    bank_side,
    cancel_body,
    ledger_body,
    ledger_name,
    note_voucher,
    receipt_number,
    receipt_voucher,
    sales_voucher,
    validate_template,
)

D = Decimal
LEDGERS = Ledgers(
    sales="Export Sales",
    credit_note="Sales Returns",
    debit_note="Other Income",
    bank="HDFC Current A/c",
    bank_charges="Bank Charges",
    forex="Forex Gain/Loss",
    round_off="Round Off",
    tax="GST",
    tax_label="GST",
)
TYPES = VoucherTypes()
USD_AT_84_25 = Booking("USD", "INR", D("84.25"), date(2026, 11, 19), "reference", uuid.uuid4())
INR = Booking("INR", "INR")
PARTY = "Rhein Chemie Synthetic GmbH"


def invoice(
    total: str = "12450.00", currency: str = "USD", ref: str = "INV/26-27/0001"
) -> InvoiceFacts:
    return InvoiceFacts(uuid.uuid4(), ref, currency, date(2026, 11, 20), D(total))


def lines(voucher: VoucherBody) -> list[tuple[str, str, str, list[tuple[str, str, str]]]]:
    return [
        (
            e.ledger,
            e.side.value,
            format(e.amount, "f"),
            [(b.name, b.type.value, format(b.amount, "f")) for b in e.bills],
        )
        for e in voucher.entries
    ]


def balanced(voucher: VoucherBody) -> bool:
    debit = sum(e.amount for e in voucher.entries if e.side is EntrySide.DEBIT)
    credit = sum(e.amount for e in voucher.entries if e.side is EntrySide.CREDIT)
    return debit == credit


# ================================================================ sales


def test_sales_voucher_in_base_currency_at_the_booking_rate() -> None:
    v = sales_voucher(
        invoice(), party_ledger=PARTY, booking=USD_AT_84_25, ledgers=LEDGERS, types=TYPES
    )
    assert v.type == "Sales"
    assert v.number == "INV/26-27/0001"
    assert v.date == date(2026, 11, 20)
    assert lines(v) == [
        (PARTY, "debit", "1048912.50", [("INV/26-27/0001", "New Ref", "1048912.50")]),
        ("Export Sales", "credit", "1048912.50", []),
    ]
    assert "USD 12,450.00 at 84.25 INR (reference rate of 2026-11-19)" in v.narration


def test_sales_voucher_in_base_has_no_conversion_note() -> None:
    v = sales_voucher(
        invoice("118000.00", "INR"), party_ledger=PARTY, booking=INR, ledgers=LEDGERS, types=TYPES
    )
    assert lines(v)[0][2] == "118000.00"
    assert v.narration == "EximFlow invoice INV/26-27/0001"


def test_sales_voucher_needs_the_sales_ledger() -> None:
    with pytest.raises(BuildProblemError) as err:
        sales_voucher(invoice(), party_ledger=PARTY, booking=INR, ledgers=Ledgers(), types=TYPES)
    assert err.value.code == "mapping_missing"
    assert (
        err.value.message
        == "Choose the sales ledger in Tally settings, then this is sent by itself."
    )


def test_amounts_serialise_as_plain_decimal_strings() -> None:
    v = sales_voucher(
        invoice("1000000"), party_ledger=PARTY, booking=INR, ledgers=LEDGERS, types=TYPES
    )
    dumped = v.model_dump(mode="json")
    assert dumped["entries"][0]["amount"] == "1000000.00"
    assert dumped["date"] == "2026-11-20"


# ================================================================ notes


def note(kind: str, amount: str, tax: str | None = None) -> NoteFacts:
    ref = "CN/26-27/0001" if kind == "credit" else "DN/26-27/0001"
    return NoteFacts(
        uuid.uuid4(),
        ref,
        kind,
        date(2026, 11, 28),
        D(amount),
        D(tax) if tax else None,
        "short supply",
    )


def test_credit_note_with_a_tax_part() -> None:
    inv = invoice("118000.00", "INR", ref="INV/26-27/0002")
    v = note_voucher(
        note("credit", "11800.00", "1800.00"),
        inv,
        party_ledger=PARTY,
        booking=INR,
        before=D(0),
        ledgers=LEDGERS,
        types=TYPES,
    )
    assert v.type == "Credit Note"
    assert lines(v) == [
        ("Sales Returns", "debit", "10000.00", []),
        ("GST", "debit", "1800.00", []),
        (PARTY, "credit", "11800.00", [("INV/26-27/0002", "Agst Ref", "11800.00")]),
    ]
    assert v.narration.startswith("EximFlow credit note CN/26-27/0001 against INV/26-27/0002")


def test_debit_note_adds_to_the_bill() -> None:
    inv = invoice("118000.00", "INR")
    v = note_voucher(
        note("debit", "590.00", "90.00"),
        inv,
        party_ledger=PARTY,
        booking=INR,
        before=inv.total,
        ledgers=LEDGERS,
        types=TYPES,
    )
    assert v.type == "Debit Note"
    assert lines(v) == [
        ("Other Income", "credit", "500.00", []),
        ("GST", "credit", "90.00", []),
        (PARTY, "debit", "590.00", [("INV/26-27/0001", "Agst Ref", "590.00")]),
    ]


def test_a_tax_part_needs_the_tax_ledger_named_by_the_pack() -> None:
    ledgers = Ledgers(credit_note="Sales Returns", tax_label="GST")
    with pytest.raises(BuildProblemError) as err:
        note_voucher(
            note("credit", "100.00", "18.00"),
            invoice("1000.00", "INR"),
            party_ledger=PARTY,
            booking=INR,
            before=D(0),
            ledgers=ledgers,
            types=TYPES,
        )
    assert "Choose the GST ledger" in err.value.message


def test_a_note_without_tax_needs_no_tax_ledger() -> None:
    v = note_voucher(
        note("credit", "100.00"),
        invoice("1000.00", "INR"),
        party_ledger=PARTY,
        booking=INR,
        before=D(0),
        ledgers=Ledgers(credit_note="Sales Returns"),
        types=TYPES,
    )
    assert [line[0] for line in lines(v)] == ["Sales Returns", PARTY]


def test_a_note_that_is_all_tax_never_goes_negative() -> None:
    booking = Booking("USD", "INR", D("83.333333"))
    v = note_voucher(
        note("credit", "0.03", "0.03"),
        invoice("10.00"),
        party_ledger=PARTY,
        booking=booking,
        before=D("0.01"),
        ledgers=LEDGERS,
        types=TYPES,
    )
    assert balanced(v)
    assert all(e.amount > 0 for e in v.entries)


def test_foreign_credit_note_telescopes_on_earlier_clearances() -> None:
    booking = Booking("USD", "INR", D("83.3333"))
    first = note_voucher(
        note("credit", "0.01"),
        invoice("1.00"),
        party_ledger=PARTY,
        booking=booking,
        before=D(0),
        ledgers=LEDGERS,
        types=TYPES,
    )
    second = note_voucher(
        note("credit", "0.01"),
        invoice("1.00"),
        party_ledger=PARTY,
        booking=booking,
        before=D("0.01"),
        ledgers=LEDGERS,
        types=TYPES,
    )
    # V(0.01)=0.83, V(0.02)=1.67: the second step carries the rounding.
    assert lines(first)[-1][2] == "0.83"
    assert lines(second)[-1][2] == "0.84"


# ================================================================ receipts


def payment(**kw: object) -> PaymentFacts:
    base: dict[str, object] = {
        "id": uuid.uuid4(),
        "currency": "USD",
        "amount": D("12430.00"),
        "value_date": date(2026, 12, 1),
        "bank_reference": "SWIFT-SYN-001",
        "bank_account_id": None,
        "converted_amount": D("1046606.00"),
        "converted_currency": "INR",
    }
    base.update(kw)
    return PaymentFacts(**base)  # type: ignore[arg-type]


def test_receipt_with_bank_charges_and_a_forex_loss() -> None:
    pay = payment()
    alloc = AllocationFacts(uuid.uuid4(), D("12430.00"), D("12430.00"), D("20.00"))
    bank = bank_side(
        pay, alloc, allocated_before=D(0), base="INR", payment_rate=None, label="INV/26-27/0001"
    )
    assert bank.amount == D("1046606.00")
    v = receipt_voucher(
        alloc,
        pay,
        invoice(),
        number="INV/26-27/0001/R1",
        party_ledger=PARTY,
        booking=USD_AT_84_25,
        cleared_before=D(0),
        bank=bank,
        ledgers=LEDGERS,
        types=TYPES,
    )
    assert v.type == "Receipt"
    assert v.number == "INV/26-27/0001/R1"
    assert v.date == date(2026, 12, 1)
    assert lines(v) == [
        ("HDFC Current A/c", "debit", "1046606.00", []),
        ("Bank Charges", "debit", "1684.00", []),
        ("Forex Gain/Loss", "debit", "622.50", []),
        (PARTY, "credit", "1048912.50", [("INV/26-27/0001", "Agst Ref", "1048912.50")]),
    ]
    assert "bank ref SWIFT-SYN-001" in v.narration


def test_receipt_with_a_forex_gain_is_a_credit() -> None:
    pay = payment(amount=D("12450.00"), converted_amount=D("1050090.00"))
    alloc = AllocationFacts(uuid.uuid4(), D("12450.00"), D("12450.00"), D(0))
    bank = bank_side(pay, alloc, allocated_before=D(0), base="INR", payment_rate=None, label="x")
    v = receipt_voucher(
        alloc,
        pay,
        invoice(),
        number="INV/26-27/0001/R1",
        party_ledger=PARTY,
        booking=USD_AT_84_25,
        cleared_before=D(0),
        bank=bank,
        ledgers=LEDGERS,
        types=TYPES,
    )
    assert lines(v) == [
        ("HDFC Current A/c", "debit", "1050090.00", []),
        ("Forex Gain/Loss", "credit", "1177.50", []),
        (PARTY, "credit", "1048912.50", [("INV/26-27/0001", "Agst Ref", "1048912.50")]),
    ]


def test_receipt_in_base_needs_no_forex_ledger() -> None:
    pay = payment(
        currency="INR", amount=D("117500.00"), converted_amount=None, converted_currency=None
    )
    alloc = AllocationFacts(uuid.uuid4(), D("117500.00"), D("117500.00"), D("500.00"))
    bank = bank_side(pay, alloc, allocated_before=D(0), base="INR", payment_rate=None, label="x")
    v = receipt_voucher(
        alloc,
        pay,
        invoice("118000.00", "INR"),
        number="INV/26-27/0001/R1",
        party_ledger=PARTY,
        booking=INR,
        cleared_before=D(0),
        bank=bank,
        ledgers=Ledgers(bank="Bank", bank_charges="Charges"),
        types=TYPES,
    )
    assert lines(v) == [
        ("Bank", "debit", "117500.00", []),
        ("Charges", "debit", "500.00", []),
        (PARTY, "credit", "118000.00", [("INV/26-27/0001", "Agst Ref", "118000.00")]),
    ]


def test_receipt_into_a_mapped_bank_account() -> None:
    account = uuid.uuid4()
    ledgers = Ledgers(bank="Default Bank", bank_by_account={str(account): "EEFC USD A/c"})
    assert ledgers.bank_for(account) == "EEFC USD A/c"
    assert ledgers.bank_for(uuid.uuid4()) == "Default Bank"
    assert ledgers.bank_for(None) == "Default Bank"
    with pytest.raises(BuildProblemError):
        Ledgers().bank_for(None)


def test_foreign_payment_held_in_a_foreign_account_uses_the_value_date_rate() -> None:
    pay = payment(converted_amount=None, converted_currency=None)
    alloc = AllocationFacts(uuid.uuid4(), D("12430.00"), D("12430.00"), D(0))
    bank = bank_side(
        pay, alloc, allocated_before=D(0), base="INR", payment_rate=D("84.10"), label="x"
    )
    assert bank.amount == D("1045363.00")
    with pytest.raises(BuildProblemError) as err:
        bank_side(
            pay,
            alloc,
            allocated_before=D(0),
            base="INR",
            payment_rate=None,
            label="R1",
            rate_age_days=31,
        )
    assert err.value.code == "rate_missing"
    assert "USD to INR exchange rate for 2026-12-01 (or up to 31 days before)" in err.value.message


def test_bank_side_of_a_split_payment_adds_up_to_what_the_bank_credited() -> None:
    pay = payment(amount=D("100.00"), converted_amount=D("8333.33"))
    a1 = AllocationFacts(uuid.uuid4(), D("33.33"), D("33.33"), D(0))
    a2 = AllocationFacts(uuid.uuid4(), D("33.33"), D("33.33"), D(0))
    a3 = AllocationFacts(uuid.uuid4(), D("33.34"), D("33.34"), D(0))
    parts = []
    before = D(0)
    for a in (a1, a2, a3):
        parts.append(
            bank_side(pay, a, allocated_before=before, base="INR", payment_rate=None, label="x")
        )
        before += a.amount
    assert sum(p.amount for p in parts) == D("8333.33")


def test_receipt_charges_need_their_ledger() -> None:
    pay = payment()
    alloc = AllocationFacts(uuid.uuid4(), D("12430.00"), D("12430.00"), D("20.00"))
    with pytest.raises(BuildProblemError) as err:
        receipt_voucher(
            alloc,
            pay,
            invoice(),
            number="R1",
            party_ledger=PARTY,
            booking=USD_AT_84_25,
            cleared_before=D(0),
            bank=BankSide(D("1046606.00")),
            ledgers=Ledgers(bank="Bank"),
            types=TYPES,
        )
    assert "bank charges ledger" in err.value.message


def test_receipt_difference_needs_the_forex_ledger() -> None:
    pay = payment(amount=D("12450.00"), converted_amount=D("1050090.00"))
    alloc = AllocationFacts(uuid.uuid4(), D("12450.00"), D("12450.00"), D(0))
    with pytest.raises(BuildProblemError) as err:
        receipt_voucher(
            alloc,
            pay,
            invoice(),
            number="R1",
            party_ledger=PARTY,
            booking=USD_AT_84_25,
            cleared_before=D(0),
            bank=BankSide(D("1050090.00")),
            ledgers=Ledgers(bank="Bank"),
            types=TYPES,
        )
    assert "forex gain/loss ledger" in err.value.message


def test_receipt_numbers() -> None:
    allocation = uuid.uuid4()
    assert receipt_number("INV/26-27/0001", 2, allocation) == "INV/26-27/0001/R2"
    assert receipt_number("X" * 62, 1, allocation) == f"R-{allocation.hex[:12]}"


# ================================================================ telescoping


@settings(max_examples=200, deadline=None)
@given(
    total=st.decimals(min_value=D("0.01"), max_value=D("9999999.99"), places=2),
    rate=st.decimals(min_value=D("0.0001"), max_value=D("999.9999"), places=4),
    cuts=st.lists(st.integers(min_value=1, max_value=10_000), min_size=1, max_size=8),
)
def test_clearances_of_a_settled_invoice_add_up_to_its_booked_value(
    total: Decimal, rate: Decimal, cuts: list[int]
) -> None:
    booking = Booking("USD", "INR", rate)
    weights = sum(cuts)
    parts = [(total * c / weights).quantize(D("0.01")) for c in cuts[:-1]]
    parts.append(total - sum(parts, D(0)))
    if any(p <= 0 for p in parts):
        return
    before = D(0)
    posted = D(0)
    for part in parts:
        posted += booking.step(before, part)
        before += part
    assert posted == booking.value(total)


@settings(max_examples=100, deadline=None)
@given(
    total=st.decimals(min_value=D("0.01"), max_value=D("999999.99"), places=2),
    debits=st.lists(st.decimals(min_value=D("0.01"), max_value=D("9999.99"), places=2), max_size=5),
    rate=st.decimals(min_value=D("0.0001"), max_value=D("999.9999"), places=4),
)
def test_charges_add_up_to_the_value_of_total_plus_debit_notes(
    total: Decimal, debits: list[Decimal], rate: Decimal
) -> None:
    booking = Booking("USD", "INR", rate)
    charged = booking.value(total)
    before = total
    for d in debits:
        charged += booking.step(before, d)
        before += d
    assert charged == booking.value(total + sum(debits, D(0)))


def test_booking_round_trips_through_its_basis() -> None:
    assert Booking.from_basis(USD_AT_84_25.as_basis()) == USD_AT_84_25
    assert Booking.from_basis(INR.as_basis()) == INR


# ================================================================ ledgers


def party(**kw: object) -> PartyFacts:
    base: dict[str, object] = {
        "id": uuid.uuid4(),
        "legal_name": "Rhein Chemie Synthetic GmbH",
        "display_name": "Rhein Chemie",
        "country": "DE",
        "country_name": "Germany",
        "default_currency": "EUR",
        "address": ["Industriestr. 5", "", "Köln"],
        "region": "NRW",
        "postal_code": "50667",
        "email": "ap@rhein-synthetic.example",
    }
    base.update(kw)
    return PartyFacts(**base)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("template", "expected"),
    [
        ("{legal_name}", "Rhein Chemie Synthetic GmbH"),
        ("{display_name}", "Rhein Chemie"),
        ("{legal_name} ({country})", "Rhein Chemie Synthetic GmbH (DE)"),
        ("{display_name} - {currency}", "Rhein Chemie - EUR"),
        ("{nonsense}", "Rhein Chemie Synthetic GmbH"),  # an unusable template falls back
    ],
)
def test_ledger_names(template: str, expected: str) -> None:
    assert ledger_name(party(), template) == expected


def test_ledger_name_without_a_display_name_or_currency() -> None:
    p = party(display_name=None, default_currency=None)
    assert ledger_name(p, "{display_name} ({currency})") == "Rhein Chemie Synthetic GmbH"


def test_ledger_names_are_cleaned_and_capped() -> None:
    p = party(legal_name="  Sharma\t&  Sons\n" + "x" * 300)
    name = ledger_name(p)
    assert name.startswith("Sharma & Sons x")
    assert len(name) == 200


@pytest.mark.parametrize(
    ("template", "problem"),
    [
        ("{legal_name}", ""),
        ("{display_name} [{country}]", ""),
        ("{country}", "template_needs_name"),
        ("{legal_name} {iban}", "template_tokens"),
        ("{legal_name", "template_braces"),
        ("legal_name}", "template_braces"),
    ],
)
def test_validate_template(template: str, problem: str) -> None:
    assert validate_template(template) == problem


def test_foreign_ledger_has_no_state_and_skips_empty_address_lines() -> None:
    body = ledger_body(party(), name="Rhein", action=LedgerAction.CREATE, group="Sundry Debtors")
    assert body.address == ["Industriestr. 5", "Köln"]
    assert body.state is None
    assert body.country == "Germany"
    assert body.bill_wise is True
    assert body.mailing_name == "Rhein Chemie Synthetic GmbH"


def test_domestic_ledger_carries_the_state() -> None:
    p = party(country="IN", country_name="India", region="Maharashtra", domestic=True)
    body = ledger_body(p, name="Sharma", action=LedgerAction.ALTER, group="Sundry Debtors")
    assert body.state == "Maharashtra"
    assert body.action is LedgerAction.ALTER


def test_cancel_body() -> None:
    body = cancel_body(
        voucher_type="Sales", number="INV/1", voucher_date=date(2026, 11, 25), reason="withdrawn"
    )
    assert body.narration == "Cancelled in EximFlow: withdrawn"
    assert (
        cancel_body(
            voucher_type="Sales", number="INV/1", voucher_date=date(2026, 11, 25), reason=None
        ).narration
        == "Cancelled in EximFlow"
    )


def test_bill_type_values_match_tally() -> None:
    assert BillType.NEW_REF.value == "New Ref"
    assert BillType.AGST_REF.value == "Agst Ref"
