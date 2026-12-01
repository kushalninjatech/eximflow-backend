"""Payment matching matrix (ADR 0043): exact, bank charges, partial, several invoices, overpayment,
wrong currency, FX, duplicate references, buyer signals. Pure, Decimal only."""

from __future__ import annotations

import random
import uuid
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.core.payment_constants import MatchKind, MatchReason
from app.services.payments.matching import (
    FxRate,
    IncomingPayment,
    MatchSettings,
    OpenInvoice,
    Suggestion,
    charges_band,
    find_rate,
    suggest,
)

D = Decimal
TODAY = date(2026, 11, 30)
RHEIN = uuid.uuid4()
BUSAN = uuid.uuid4()


def inv(
    ref: str,
    outstanding: str,
    *,
    currency: str = "USD",
    customer: uuid.UUID = RHEIN,
    name: str = "Rhein Chemie Synthetic GmbH",
    due_days_ago: int = 0,
    references: tuple[str, ...] = (),
) -> OpenInvoice:
    due = TODAY - timedelta(days=due_days_ago)
    return OpenInvoice(
        id=uuid.uuid4(),
        ref=ref,
        customer_id=customer,
        customer_name=name,
        currency=currency,
        outstanding=D(outstanding),
        issue_date=due - timedelta(days=30),
        due_date=due,
        references=references,
    )


def pay(
    amount: str,
    *,
    currency: str = "USD",
    payer: uuid.UUID | None = RHEIN,
    payer_name: str | None = None,
    text: str | None = None,
    bank_ref: str | None = "FT26332ABC01",
    charges: str | None = None,
) -> IncomingPayment:
    return IncomingPayment(
        id=uuid.uuid4(),
        amount=D(amount),
        currency=currency,
        value_date=TODAY,
        payer_party_id=payer,
        payer_name=payer_name,
        remitter_text=text,
        bank_reference=bank_ref,
        bank_charges=D(charges) if charges is not None else None,
    )


def codes(s: Suggestion) -> set[MatchReason]:
    return {r.code for r in s.reasons}


def best(payment: IncomingPayment, invoices: list[OpenInvoice], **kw: object) -> Suggestion:
    found = suggest(payment, invoices, **kw)  # type: ignore[arg-type]
    assert found, "expected a suggestion"
    return found[0]


# ---------------------------------------------------------------- single invoice


def test_exact_amount_reference_and_buyer_is_near_certain() -> None:
    i = inv("INV/26-27/0418", "12450.00")
    s = best(pay("12450.00", text="INV 26-27 0418 PI 088"), [i])
    assert s.kind is MatchKind.EXACT
    assert s.allocatable
    assert s.confidence >= D("0.95")
    assert s.confidence < 1
    assert codes(s) == {
        MatchReason.AMOUNT_EXACT,
        MatchReason.REFERENCE_MATCH,
        MatchReason.BUYER_MATCH,
    }
    (line,) = s.lines
    assert (line.invoice_id, line.amount, line.invoice_amount, line.bank_charges) == (
        i.id,
        D("12450.00"),
        D("12450.00"),
        D(0),
    )
    assert s.unallocated == 0


def test_short_by_bank_charges_within_band() -> None:
    i = inv("INV/26-27/0418", "12450.00")
    s = best(pay("12405.00", text="INV/26-27/0418"), [i])
    assert s.kind is MatchKind.BANK_CHARGES
    assert MatchReason.SHORT_BANK_CHARGES in codes(s)
    (line,) = s.lines
    assert line.invoice_amount == D("12405.00")
    assert line.bank_charges == D("45.00")
    assert line.invoice_amount + line.bank_charges == i.outstanding
    reason = next(r for r in s.reasons if r.code is MatchReason.SHORT_BANK_CHARGES)
    assert reason.params == {"shortfall": "USD 45.00"}


def test_shortfall_beyond_band_is_a_partial_payment() -> None:
    i = inv("INV/26-27/0418", "12450.00")
    s = best(pay("6000.00", text="INV/26-27/0418 first half"), [i])
    assert s.kind is MatchKind.PARTIAL
    (line,) = s.lines
    assert (line.invoice_amount, line.bank_charges) == (D("6000.00"), D(0))
    reason = next(r for r in s.reasons if r.code is MatchReason.PARTIAL_PAYMENT)
    assert reason.params == {"remaining": "USD 6,450.00"}


def test_reported_bank_charges_widen_the_band() -> None:
    i = inv("INV-1", "1000.00")
    s = best(pay("850.00", text="INV-1", charges="150.00"), [i])
    assert s.kind is MatchKind.BANK_CHARGES
    assert s.lines[0].bank_charges == D("150.00")


def test_overpayment_keeps_the_excess_unallocated() -> None:
    i = inv("INV-7", "12450.00")
    s = best(pay("13000.00", text="INV-7"), [i])
    assert s.kind is MatchKind.OVERPAYMENT
    (line,) = s.lines
    assert line.amount == D("12450.00")
    assert line.invoice_amount == D("12450.00")
    assert s.unallocated == D("550.00")
    reason = next(r for r in s.reasons if r.code is MatchReason.OVERPAYMENT)
    assert reason.params == {"excess": "USD 550.00"}


def test_amount_only_exact_match_is_weak_but_offered() -> None:
    s = best(pay("777.00", payer=None, bank_ref=None), [inv("INV-9", "777.00")])
    assert s.kind is MatchKind.EXACT
    assert codes(s) == {MatchReason.AMOUNT_EXACT}
    assert s.confidence < D("0.5")


def test_amount_only_partial_is_not_offered() -> None:
    assert suggest(pay("100.00", payer=None, bank_ref=None), [inv("INV-9", "777.00")]) == []


def test_payer_name_matches_when_no_party_is_known() -> None:
    i = inv("INV-11", "500.00", name="Busan Textile Synthetic Co., Ltd.", customer=BUSAN)
    s = best(pay("500.00", payer=None, payer_name="BUSAN TEXTILE SYNTHETIC CO"), [i])
    assert MatchReason.PAYER_NAME_MATCH in codes(s)


def test_known_other_buyer_lowers_confidence() -> None:
    mine = inv("INV-1", "500.00")
    theirs = inv("INV-2", "500.00", customer=BUSAN, name="Busan Textile Synthetic")
    found = suggest(pay("500.00", text="INV-2"), [mine, theirs])
    by_invoice = {s.lines[0].invoice_id: s for s in found}
    assert MatchReason.OTHER_BUYER in codes(by_invoice[theirs.id])
    assert by_invoice[mine.id].confidence > by_invoice[theirs.id].confidence - D("0.5")


def test_reference_wins_between_equal_amounts() -> None:
    a = inv("INV/26-27/0101", "900.00", due_days_ago=40)
    b = inv("INV/26-27/0102", "900.00")
    found = suggest(pay("900.00", text="payment inv 26-27/0102"), [a, b])
    assert found[0].lines[0].invoice_id == b.id
    assert found[0].confidence > found[1].confidence


def test_other_references_on_the_invoice_count() -> None:
    i = inv("INV/26-27/0420", "100.00", references=("PI/26-27/088", "PO-55821"))
    s = best(pay("100.00", payer=None, bank_ref=None, text="against your PO 55821"), [i])
    assert MatchReason.REFERENCE_MATCH in codes(s)


def test_short_references_never_match_by_accident() -> None:
    i = inv("A1", "100.00", references=("12",))
    s = best(pay("100.00", payer=None, bank_ref=None, text="A1 12"), [i])
    assert MatchReason.REFERENCE_MATCH not in codes(s)


def test_duplicate_bank_reference_caps_confidence() -> None:
    i = inv("INV-1", "500.00")
    s = best(pay("500.00", text="INV-1"), [i], duplicate_reference=True)
    assert s.confidence <= D("0.3")
    assert MatchReason.DUPLICATE_REFERENCE in s.warnings


# ---------------------------------------------------------------- several invoices


def test_one_payment_settles_several_invoices_exactly() -> None:
    a = inv("INV/26-27/0410", "5000.00", due_days_ago=20)
    b = inv("INV/26-27/0411", "7450.00", due_days_ago=5)
    c = inv("INV/26-27/0412", "999.00")
    s = best(pay("12450.00", text="INV 0410 + 0411"), [a, b, c])
    assert s.kind is MatchKind.MULTI_INVOICE
    assert {line.invoice_id for line in s.lines} == {a.id, b.id}
    assert sum(line.amount for line in s.lines) == D("12450.00")
    assert all(line.bank_charges == 0 for line in s.lines)


def test_several_invoices_short_by_charges_put_charges_on_the_newest() -> None:
    a = inv("INV-A", "5000.00", due_days_ago=20)
    b = inv("INV-B", "7450.00", due_days_ago=5)
    s = best(pay("12420.00", text="INV-A INV-B"), [a, b])
    assert s.kind is MatchKind.MULTI_INVOICE
    lines = {line.invoice_id: line for line in s.lines}
    assert lines[a.id].bank_charges == 0
    assert lines[b.id].bank_charges == D("30.00")
    assert lines[b.id].invoice_amount == D("7420.00")
    assert sum(line.amount for line in s.lines) == D("12420.00")


def test_several_invoices_never_mix_buyers() -> None:
    a = inv("INV-A", "5000.00")
    b = inv("INV-B", "7450.00", customer=BUSAN, name="Busan Textile Synthetic")
    found = suggest(pay("12450.00", payer=None, text="INV-A INV-B"), [a, b])
    assert all(s.kind is not MatchKind.MULTI_INVOICE for s in found)


def test_several_invoices_need_a_buyer_or_reference_signal() -> None:
    a = inv("INV-A", "5000.00")
    b = inv("INV-B", "7450.00")
    found = suggest(pay("12450.00", payer=None, bank_ref=None), [a, b])
    assert found == []


# ---------------------------------------------------------------- currencies


def test_wrong_currency_without_rate_cannot_be_allocated() -> None:
    i = inv("INV-1", "1000.00")
    s = best(pay("920.00", currency="EUR", text="INV-1"), [i])
    assert s.kind is MatchKind.CURRENCY_MISMATCH
    assert not s.allocatable
    assert MatchReason.NO_FX_RATE in codes(s)
    assert s.confidence <= D("0.2")
    assert s.lines == ()


def test_fx_rate_converts_the_payment() -> None:
    i = inv("INV-1", "10850.00")
    rate = FxRate(base="EUR", quote="USD", rate_date=TODAY, rate=D("1.08500000"), id=uuid.uuid4())
    s = best(pay("10000.00", currency="EUR", text="INV-1"), [i], fx_rates=[rate])
    assert s.kind is MatchKind.EXACT
    assert MatchReason.FX_CONVERTED in codes(s)
    (line,) = s.lines
    assert (line.amount, line.invoice_amount) == (D("10000.00"), D("10850.00"))
    assert (line.fx_rate, line.fx_rate_date, line.fx_rate_id) == (rate.rate, TODAY, rate.id)


def test_fx_inverse_rate_is_used() -> None:
    i = inv("INV-1", "100.00", currency="EUR")
    rate = FxRate(base="EUR", quote="USD", rate_date=TODAY, rate=D("1.25"))
    s = best(pay("125.00", currency="USD", text="INV-1"), [i], fx_rates=[rate])
    assert s.kind is MatchKind.EXACT
    assert s.lines[0].fx_rate == D("0.80000000")


def test_fx_rate_must_be_recent() -> None:
    old = FxRate(base="EUR", quote="USD", rate_date=TODAY - timedelta(days=30), rate=D("1.085"))
    assert find_rate([old], "EUR", "USD", TODAY, max_age_days=7) is None
    future = FxRate(base="EUR", quote="USD", rate_date=TODAY + timedelta(days=1), rate=D("1.1"))
    assert find_rate([future], "EUR", "USD", TODAY, max_age_days=7) is None
    newer = FxRate(base="EUR", quote="USD", rate_date=TODAY - timedelta(days=1), rate=D("1.2"))
    assert find_rate([old, newer], "EUR", "USD", TODAY, max_age_days=7) == newer


def test_fx_overpayment_converts_back() -> None:
    i = inv("INV-1", "1085.00")
    rate = FxRate(base="EUR", quote="USD", rate_date=TODAY, rate=D("1.085"))
    s = best(pay("2000.00", currency="EUR", text="INV-1"), [i], fx_rates=[rate])
    assert s.kind is MatchKind.OVERPAYMENT
    assert s.lines[0].amount == D("1000.00")
    assert s.unallocated == D("1000.00")


def test_zero_decimal_currency() -> None:
    i = inv("INV-1", "1250000", currency="JPY")
    s = best(pay("1249000", currency="JPY", text="INV-1"), [i])
    assert s.kind is MatchKind.BANK_CHARGES
    assert s.lines[0].bank_charges == D("1000")


# ---------------------------------------------------------------- settings and safety


def test_charges_band_is_percentage_capped_per_currency() -> None:
    settings = MatchSettings()
    assert charges_band(D("500.00"), "USD", settings) == D("25.00")
    assert charges_band(D("100000.00"), "USD", settings) == D("100.00")
    custom = MatchSettings(charges_tolerance_pct=D("1"), charges_tolerance_abs={})
    assert charges_band(D("100000.00"), "USD", custom) == D("1000.00")


def test_band_setting_changes_classification() -> None:
    i = inv("INV-1", "1000.00")
    strict = MatchSettings(charges_tolerance_pct=D("1"), charges_tolerance_abs={})
    assert best(pay("970.00", text="INV-1"), [i], settings=strict).kind is MatchKind.PARTIAL
    assert best(pay("995.00", text="INV-1"), [i], settings=strict).kind is MatchKind.BANK_CHARGES


def test_floats_are_refused() -> None:
    with pytest.raises(TypeError):
        suggest(
            IncomingPayment(
                id=uuid.uuid4(),
                amount=12.5,  # type: ignore[arg-type]
                currency="USD",
                value_date=TODAY,
            ),
            [inv("INV-1", "12.50")],
        )


def test_no_invoices_no_suggestions() -> None:
    assert suggest(pay("10.00"), []) == []


def test_suggestions_are_limited_and_sorted() -> None:
    invoices = [inv(f"INV-{n}", "100.00") for n in range(10)]
    found = suggest(pay("100.00"), invoices)
    assert len(found) == MatchSettings().max_suggestions
    confidences = [s.confidence for s in found]
    assert confidences == sorted(confidences, reverse=True)


@pytest.mark.parametrize("seed", range(40))
def test_allocations_always_balance(seed: int) -> None:
    rng = random.Random(seed)
    currency = rng.choice(["USD", "EUR", "JPY", "KWD"])
    places = {"USD": 2, "EUR": 2, "JPY": 0, "KWD": 3}[currency]
    q = D(1).scaleb(-places)
    invoices = [
        inv(
            f"INV-{seed}-{n}",
            str((D(rng.randint(100, 2_000_000)) * q).quantize(q)),
            currency=currency,
            due_days_ago=rng.randint(-10, 120),
        )
        for n in range(rng.randint(1, 6))
    ]
    target = rng.choice(invoices)
    amount = (target.outstanding * D(rng.choice(["1", "0.999", "0.5", "1.1", "0.97"]))).quantize(q)
    payment = pay(str(amount), currency=currency, text=f"{target.ref} payment")
    for s in suggest(payment, invoices):
        assert 0 <= s.confidence < 1
        if not s.allocatable:
            continue
        assert sum(line.amount for line in s.lines) + s.unallocated == payment.amount
        assert s.unallocated >= 0
        by_id = {i.id: i for i in invoices}
        for line in s.lines:
            invoice = by_id[line.invoice_id]
            assert line.invoice_amount > 0
            assert line.bank_charges >= 0
            assert line.invoice_amount + line.bank_charges <= invoice.outstanding
            assert line.bank_charges <= charges_band(invoice.outstanding, currency, MatchSettings())
            assert line.invoice_amount == line.invoice_amount.quantize(q)
