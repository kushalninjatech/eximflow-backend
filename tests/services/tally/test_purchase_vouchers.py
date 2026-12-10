"""Purchase and payment vouchers (ADR 0732): exact Decimal, base currency, GST split. All parties
and numbers are synthetic."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

import pytest

from app.core.tally_constants import EntrySide
from app.schemas.tally import VoucherBody
from app.services.tally.vouchers import (
    BillFacts,
    Booking,
    BuildProblemError,
    Ledgers,
    SupplierPaymentFacts,
    TaxRoute,
    VoucherTypes,
    gst_route,
    payment_bank,
    payment_voucher,
    purchase_voucher,
)

D = Decimal
LEDGERS = Ledgers(
    bank="HDFC Current A/c",
    bank_charges="Bank Charges",
    forex="Forex Gain/Loss",
    round_off="Round Off",
    purchase="Purchases",
    expense="Freight Expenses",
    input_tax="Input VAT",
    input_igst="Input IGST",
    input_cgst="Input CGST",
    input_sgst="Input SGST",
)
TYPES = VoucherTypes()
INR = Booking("INR", "INR")
USD_AT_83 = Booking("USD", "INR", D("83"), date(2026, 12, 1), "manual", uuid.uuid4())
SUPPLIER = "Shree Polymers Pvt Ltd"


def bill(
    *,
    subtotal: str = "100000.00",
    freight: str = "2000.00",
    tax: str = "18360.00",
    currency: str = "INR",
    service: bool = False,
    supplier_ref: str = "GJ/1188",
) -> BillFacts:
    return BillFacts(
        uuid.uuid4(),
        "VB-26-0007",
        supplier_ref,
        currency,
        date(2026, 12, 8),
        service,
        D(subtotal),
        D(freight),
        D("0"),
        D(tax),
    )


def lines(v: VoucherBody) -> list[tuple[str, str, str]]:
    return [(e.ledger, e.side.value, format(e.amount, "f")) for e in v.entries]


def balanced(v: VoucherBody) -> bool:
    debit = sum(e.amount for e in v.entries if e.side is EntrySide.DEBIT)
    credit = sum(e.amount for e in v.entries if e.side is EntrySide.CREDIT)
    return debit == credit


def route(**kw: object) -> TaxRoute:
    args: dict[str, object] = {
        "country": "IN",
        "supplier_country": "IN",
        "supplier_gstin": "24AAACS1234F1Z5",
        "our_state": "24",
        "tax": D("100"),
        "supplier": SUPPLIER,
        "ref": "VB-26-0007",
    } | kw
    return gst_route(**args)  # type: ignore[arg-type]


def test_intra_state_splits_cgst_sgst() -> None:
    r = route()
    assert r is TaxRoute.CGST_SGST
    v = purchase_voucher(
        bill(), party_ledger=SUPPLIER, booking=INR, route=r, ledgers=LEDGERS, types=TYPES
    )
    assert v.type == "Purchase"
    assert v.number == "VB-26-0007"
    assert lines(v) == [
        ("Purchases", "debit", "102000.00"),
        ("Input CGST", "debit", "9180.00"),
        ("Input SGST", "debit", "9180.00"),
        (SUPPLIER, "credit", "120360.00"),
    ]
    party = v.entries[-1]
    assert party.is_party
    assert [(b.name, b.type.value, format(b.amount, "f")) for b in party.bills] == [
        ("GJ/1188", "New Ref", "120360.00")
    ]
    assert "GJ/1188" in (v.narration or "")
    assert balanced(v)


def test_inter_state_is_igst() -> None:
    r = route(supplier_gstin="27AAACS1234F1Z5")
    assert r is TaxRoute.IGST
    v = purchase_voucher(
        bill(), party_ledger=SUPPLIER, booking=INR, route=r, ledgers=LEDGERS, types=TYPES
    )
    assert lines(v) == [
        ("Purchases", "debit", "102000.00"),
        ("Input IGST", "debit", "18360.00"),
        (SUPPLIER, "credit", "120360.00"),
    ]


def test_odd_paise_go_to_sgst() -> None:
    # tax 0.01: CGST rounds half up to 0.01, SGST is the zero rest and is dropped.
    v = purchase_voucher(
        bill(subtotal="100.00", freight="0.00", tax="0.01"),
        party_ledger=SUPPLIER,
        booking=INR,
        route=TaxRoute.CGST_SGST,
        ledgers=LEDGERS,
        types=TYPES,
    )
    assert lines(v) == [
        ("Purchases", "debit", "100.00"),
        ("Input CGST", "debit", "0.01"),
        (SUPPLIER, "credit", "100.01"),
    ]
    v = purchase_voucher(
        bill(subtotal="100.00", freight="0.00", tax="0.05"),
        party_ledger=SUPPLIER,
        booking=INR,
        route=TaxRoute.CGST_SGST,
        ledgers=LEDGERS,
        types=TYPES,
    )
    cgst, sgst = (e.amount for e in v.entries if e.ledger.startswith("Input"))
    assert (cgst, sgst) == (D("0.03"), D("0.02"))
    assert balanced(v)


def test_foreign_bill_uses_recorded_rate() -> None:
    v = purchase_voucher(
        bill(subtotal="1000.00", freight="0.00", tax="0.00", currency="USD"),
        party_ledger=SUPPLIER,
        booking=USD_AT_83,
        route=TaxRoute.IGST,
        ledgers=LEDGERS,
        types=TYPES,
    )
    assert lines(v) == [
        ("Purchases", "debit", "83000.00"),
        (SUPPLIER, "credit", "83000.00"),
    ]
    assert "83" in (v.narration or "")
    assert "USD" in (v.narration or "")


def test_service_bill_and_non_india_tax() -> None:
    assert route(country="AE") is TaxRoute.INPUT_TAX
    v = purchase_voucher(
        bill(service=True, subtotal="500.00", freight="0.00", tax="25.00"),
        party_ledger=SUPPLIER,
        booking=INR,
        route=TaxRoute.INPUT_TAX,
        ledgers=LEDGERS,
        types=TYPES,
    )
    assert lines(v) == [
        ("Freight Expenses", "debit", "500.00"),
        ("Input VAT", "debit", "25.00"),
        (SUPPLIER, "credit", "525.00"),
    ]
    assert route(supplier_country="CN") is TaxRoute.IGST  # an import


def test_missing_mapping_and_gst_problems() -> None:
    with pytest.raises(BuildProblemError) as no_gstin:
        route(supplier_gstin=None)
    assert no_gstin.value.code == "supplier_gstin_missing"
    assert SUPPLIER in no_gstin.value.message
    with pytest.raises(BuildProblemError) as no_state:
        route(our_state=None)
    assert no_state.value.code == "gst_state_unknown"
    assert route(supplier_gstin=None, tax=D("0")) is TaxRoute.IGST  # no tax, nothing to split
    with pytest.raises(BuildProblemError) as bare:
        purchase_voucher(
            bill(),
            party_ledger=SUPPLIER,
            booking=INR,
            route=TaxRoute.IGST,
            ledgers=Ledgers(),
            types=TYPES,
        )
    assert bare.value.code == "mapping_missing"
    assert "purchase ledger" in bare.value.message
    with pytest.raises(BuildProblemError) as tax_less:
        purchase_voucher(
            bill(),
            party_ledger=SUPPLIER,
            booking=INR,
            route=TaxRoute.CGST_SGST,
            ledgers=Ledgers(purchase="Purchases", input_cgst="Input CGST"),
            types=TYPES,
        )
    assert "input SGST ledger" in tax_less.value.message


def pay(
    *,
    amount: str = "1000.00",
    currency: str = "USD",
    converted: str | None = "83500.00",
    converted_currency: str | None = "INR",
    charges: str | None = None,
) -> SupplierPaymentFacts:
    return SupplierPaymentFacts(
        uuid.uuid4(),
        "OP-26-0003",
        date(2026, 12, 20),
        currency,
        D(amount),
        D(charges) if charges else None,
        D(converted) if converted else None,
        converted_currency,
        None,
    )


def test_payment_against_bill_with_forex() -> None:
    p = pay()
    bank = payment_bank(p, base="INR", rate=None, rate_age_days=31)
    v = payment_voucher(
        p,
        supplier="Acme Resins Inc",
        party_ledger="Acme Resins Inc",
        bank=bank,
        bill=("AR-5521", USD_AT_83, D("0")),
        base="INR",
        ledgers=LEDGERS,
        types=TYPES,
    )
    assert v.type == "Payment"
    assert lines(v) == [
        ("Acme Resins Inc", "debit", "83000.00"),
        ("Forex Gain/Loss", "debit", "500.00"),
        ("HDFC Current A/c", "credit", "83500.00"),
    ]
    assert [(b.name, b.type.value) for b in v.entries[0].bills] == [("AR-5521", "Agst Ref")]
    assert balanced(v)


def test_payment_on_account() -> None:
    p = pay(
        amount="5000.00", currency="INR", converted=None, converted_currency=None, charges="25.00"
    )
    bank = payment_bank(p, base="INR", rate=None, rate_age_days=31)
    v = payment_voucher(
        p,
        supplier=SUPPLIER,
        party_ledger=SUPPLIER,
        bank=bank,
        bill=None,
        base="INR",
        ledgers=LEDGERS,
        types=TYPES,
    )
    assert lines(v) == [
        (SUPPLIER, "debit", "5000.00"),
        ("Bank Charges", "debit", "25.00"),
        ("HDFC Current A/c", "credit", "5025.00"),
    ]
    assert [(b.name, b.type.value) for b in v.entries[0].bills] == [("OP-26-0003", "New Ref")]
    with pytest.raises(BuildProblemError) as no_rate:
        payment_bank(
            pay(converted=None, converted_currency=None), base="INR", rate=None, rate_age_days=7
        )
    assert no_rate.value.code == "rate_missing"


def test_partial_payments_telescope() -> None:
    booking = Booking("USD", "INR", D("83.333"), date(2026, 12, 1), "manual", uuid.uuid4())
    total = D("100.00")
    first, second, third = D("33.33"), D("33.33"), D("33.34")
    debits = []
    before = D("0")
    for amount in (first, second, third):
        p = pay(amount=str(amount), converted=None, converted_currency=None)
        v = payment_voucher(
            p,
            supplier=SUPPLIER,
            party_ledger=SUPPLIER,
            bank=payment_bank(p, base="INR", rate=D("83.333"), rate_age_days=31),
            bill=("AR-1", booking, before),
            base="INR",
            ledgers=LEDGERS,
            types=TYPES,
        )
        assert balanced(v)
        debits.append(v.entries[0].amount)
        before += amount
    assert sum(debits) == booking.value(total)
