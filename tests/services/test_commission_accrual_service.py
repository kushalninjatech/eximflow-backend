"""The arithmetic of commission accruals (ADR 0411, #260): the FOB share of an invoice, pro rata
shares of receipts, rounding to the currency's minor unit, per-unit amounts and the hooks'
subscriptions. Pure: no database. Synthetic figures."""

from __future__ import annotations

from decimal import Decimal

import pytest

from app.services.commission_accrual_service import (
    fob_share,
    rate_commission,
    share_of,
    unit_commission,
)
from app.services.commission_hooks import EVENT_TYPES, HOOK_NAME, install

D = Decimal


def test_fob_share_takes_the_orders_freight_and_insurance_out_of_the_invoice() -> None:
    # CIF USD 40,000: freight 1,800 and insurance 200 are in the price.
    assert fob_share(D("40000"), D("40000"), D("1800"), D("200"), "USD") == D("38000.00")
    # An invoice for a quarter of the order carries a quarter of the charges.
    assert fob_share(D("10000"), D("40000"), D("1800"), D("200"), "USD") == D("9500.00")


def test_fob_share_without_charges_or_a_total_is_the_invoice_value() -> None:
    assert fob_share(D("12450"), D("12450"), None, None, "USD") == D("12450.00")
    assert fob_share(D("12450"), D("12450"), D("0"), D("0"), "USD") == D("12450.00")
    assert fob_share(D("500"), None, D("50"), None, "USD") == D("500.00")


def test_fob_share_rounds_once_to_the_minor_unit() -> None:
    assert fob_share(D("1000"), D("3000"), D("100"), None, "JPY") == D("967")
    assert fob_share(D("1000"), D("3000"), D("100"), None, "KWD") == D("966.667")


def test_ac1_arithmetic_two_halves_of_a_payment_received_commission() -> None:
    fob = fob_share(D("40000"), D("40000"), D("1800"), D("200"), "USD")
    half = share_of(D("20000"), D("40000"))
    assert half == D("0.5")
    first = rate_commission(fob, D("2.5"), half, "USD")
    second = rate_commission(fob, D("2.5"), half, "USD")
    assert (first, second) == (D("475.00"), D("475.00"))
    assert first + second == rate_commission(fob, D("2.5"), D(1), "USD") == D("950.00")


def test_a_share_is_never_more_than_the_invoice() -> None:
    assert share_of(D("50000"), D("40000")) == D(1)
    assert share_of(D("10"), D("0")) == D(0)


def test_rate_commission_rounds_half_up_in_the_currency() -> None:
    # 333.33 x 2.5% = 8.33325
    assert rate_commission(D("333.33"), D("2.5"), D(1), "USD") == D("8.33")
    assert rate_commission(D("0.01"), D("50"), D(1), "USD") == D("0.01")  # 0.005 rounds up
    assert rate_commission(D("1999"), D("2.5"), D(1), "JPY") == D("50")  # 49.975


def test_unit_commission_multiplies_units_and_share() -> None:
    assert unit_commission(D("0.0150"), D("20000"), D(1), "USD") == D("300.00")
    assert unit_commission(D("0.0150"), D("20000"), D("0.25"), "USD") == D("75.00")


def test_the_hook_listens_to_invoice_payment_note_and_settlement_events() -> None:
    assert {
        "invoice.issued",
        "invoice.cancelled",
        "invoice_note.issued",
        "invoice_note.updated",
        "invoice_note.cancelled",
        "outgoing_payment.updated",
        "payment.allocated",
        "payment.auto_allocated",
        "advance.applied",
        "payment.allocation_reversed",
        "advance.application_reversed",
        "outgoing_payment.recorded",
        "outgoing_payment.cancelled",
    } == set(EVENT_TYPES)


def test_installing_twice_keeps_one_hook_for_every_event_type() -> None:
    from app.repositories import event_hooks

    install()
    before = event_hooks.registered()
    install()
    assert event_hooks.registered() == before
    assert HOOK_NAME in before
    registered_types, _ = event_hooks._hooks[HOOK_NAME]
    assert registered_types == EVENT_TYPES


@pytest.mark.parametrize("currency", ["USD", "JPY", "KWD"])
def test_zero_basis_earns_zero(currency: str) -> None:
    assert rate_commission(D(0), D("2.5"), D(1), currency) == D(0)
