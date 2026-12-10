"""The collections desk's open items (#82, ADR 0456): one table-driven case per rule code over
synthetic snapshots, with deterministic deadlines from records and packs, and exact amounts."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest

from app.ai.desks.candidates import OpenItem
from app.ai.desks.collections import CollectionsDesk
from app.ai.desks.collections.snapshot import pack_realisation
from app.ai.desks.snapshot import FactValue, Snapshot, fact
from app.core.constants import TradeDirection
from app.core.desk_constants import DeskKey, Provenance
from app.packs.base import add_months
from app.packs.registry import get_pack

NOW = datetime(2026, 12, 10, 9, 0, tzinfo=UTC)
INVOICE = uuid.UUID("01900000-0000-7000-8000-0000000000a1")
BUYER = "01900000-0000-7000-8000-0000000000b1"
BUYER_CONTACT = "01900000-0000-7000-8000-0000000000c1"
BANK = "01900000-0000-7000-8000-0000000000b2"
BANK_CONTACT = "01900000-0000-7000-8000-0000000000c2"
PAYMENT = "01900000-0000-7000-8000-0000000000d1"
ADVANCE = "01900000-0000-7000-8000-0000000000d2"
CLAIM = "01900000-0000-7000-8000-0000000000e1"
INCENTIVE = "01900000-0000-7000-8000-0000000000e2"
SUBMISSION = "01900000-0000-7000-8000-0000000000e3"
ISSUED = date(2026, 12, 1)
LATER = date(2027, 1, 30)  # a due date far enough away to raise nothing by itself
DESK = CollectionsDesk()


def provenance(key: str) -> Provenance:
    if key.startswith("party."):
        return Provenance.MASTER_DATA
    if key.startswith(
        ("receipt.", "charges.", "realisation.rule", "realisation.months", "realisation.pack")
    ):
        return Provenance.DETERMINISTIC
    if key in ("invoice.status", "invoice.outstanding", "realisation.realised"):
        return Provenance.DETERMINISTIC
    return Provenance.PERSON


BASE: dict[str, FactValue] = {
    "invoice.id": str(INVOICE),
    "invoice.ref": "INV-26-0311",
    "invoice.status": "open",
    "invoice.kind": "commercial",
    "invoice.direction": "export",
    "invoice.currency": "USD",
    "invoice.total": Decimal("18400.0000"),
    "invoice.outstanding": Decimal("18400.0000"),
    "invoice.issue_date": ISSUED,
    "invoice.due_date": LATER,
    "invoice.shipment": None,
    "tenant.timezone": "UTC",
    "receipt.count": 0,
    "receipt.received": Decimal(0),
    "receipt.charges": Decimal(0),
    "receipt.cross_currency": False,
    "charges.band": Decimal("100.00"),
    "advice.count": 0,
    "advance.count": 0,
    "realisation.rule": False,
    "incentive.count": 0,
    "lc.present": False,
    "complaint.count": 0,
}


def snap(**facts: FactValue) -> Snapshot:
    """`a__b` in a keyword is the fact key `a.b`."""
    merged = {**BASE, **{k.replace("__", "."): v for k, v in facts.items()}}
    return Snapshot(
        desk=DeskKey.COLLECTIONS,
        subject_type="invoice",
        subject_id=INVOICE,
        taken_at=NOW,
        facts={k: fact(v, provenance(k)) for k, v in merged.items()},
    )


def buyer() -> dict[str, Any]:
    return {
        "party__buyer__id": BUYER,
        "party__buyer__name": "Rhein Chemie Synthetic GmbH",
        "party__buyer__contact": BUYER_CONTACT,
        "party__buyer__channel": "email",
    }


def bank() -> dict[str, Any]:
    return {
        "party__bank__id": BANK,
        "party__bank__name": "Synthetic Trade Bank",
        "party__bank__contact": BANK_CONTACT,
        "party__bank__channel": "email",
    }


def short_paid() -> dict[str, Any]:
    """USD 18,355.00 received against 18,400.00: 45.00 left, within the 100.00 band."""
    return {
        "invoice__status": "partially_paid",
        "invoice__outstanding": Decimal("45.0000"),
        "invoice__due_date": date(2026, 12, 12),
        "receipt__count": 1,
        "receipt__received": Decimal("18355.0000"),
    }


def in_pack(issued: date = ISSUED, currency: str = "USD") -> dict[str, Any]:
    """The IN pack's realisation facts, as the snapshot reads them from the pack."""
    facts = pack_realisation("IN", "export", issued, currency)
    return {k.replace(".", "__"): f.value for k, f in facts.items()}


def in_months(issued: date = ISSUED, currency: str = "USD") -> int:
    scheme = get_pack("IN").realisation_for(TradeDirection.EXPORT)
    assert scheme is not None
    months = scheme.deadline_months_for(issued, currency)
    assert months is not None
    return months


def at(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


# code -> (facts, expected [(key, deadline)])
CASES: dict[str, tuple[dict[str, Any], list[tuple[str, datetime | None]]]] = {
    "invoice_due_soon": (
        {"invoice__due_date": date(2026, 12, 14)},
        [("invoice_due_soon", at(date(2026, 12, 14)))],
    ),
    "invoice_overdue": (
        # 39 days late on 10 Dec: 31-60; it turns 61-90 on 1 Jan (due + 61 days).
        {"invoice__due_date": date(2026, 11, 1)},
        [("invoice_overdue:31_60", at(date(2027, 1, 1)))],
    ),
    "payment_advice_unmatched": (
        {
            "advice__count": 1,
            "advice__0__id": PAYMENT,
            "advice__0__amount": Decimal("12000.0000"),
            "advice__0__currency": "USD",
            "advice__0__value_date": date(2026, 12, 8),
        },
        [(f"payment_advice_unmatched:{PAYMENT}", None)],
    ),
    "short_payment": (
        short_paid(),
        [("short_payment", at(date(2026, 12, 19)))],
    ),
    "advance_unapplied": (
        {
            "advance__count": 1,
            "advance__0__id": ADVANCE,
            "advance__0__amount": Decimal("5000.0000"),
            "advance__0__currency": "USD",
        },
        [(f"advance_unapplied:{ADVANCE}", None)],
    ),
    "proceeds_deadline": (
        {
            "invoice__status": "paid",
            "invoice__outstanding": Decimal(0),
            **in_pack(),
            "realisation__deadline": None,
            "realisation__realised": False,
        },
        [("proceeds_deadline", at(add_months(ISSUED, in_months())))],
    ),
    "incentive_blocker": (
        {
            "incentive__count": 1,
            "incentive__0__id": INCENTIVE,
            "incentive__0__programme": "RODTEP",
            "incentive__0__blockers": ["declaration_missing"],
            "incentive__0__deadline": date(2027, 3, 31),
        },
        [(f"incentive_blocker:{INCENTIVE}", at(date(2027, 3, 31)))],
    ),
    "lc_maturity": (
        {
            "lc__present": True,
            "lc__submission": SUBMISSION,
            "lc__ref": "BS-26-0042",
            "lc__maturity": date(2027, 1, 15),
            "lc__amount": Decimal("18400.0000"),
            "lc__currency": "USD",
        },
        [("lc_maturity", at(date(2027, 1, 15)))],
    ),
    "complaint_open": (
        {
            "complaint__count": 1,
            "complaint__0__id": CLAIM,
            "complaint__0__kind": "claim",
            "complaint__0__ref": "CLM-26-0007",
        },
        [(f"complaint_open:{CLAIM}", None)],
    ),
}


def keyed(items: list[OpenItem]) -> list[tuple[str, datetime | None]]:
    return [(i.key, i.deadline) for i in items]


@pytest.mark.parametrize("code", sorted(CASES))
def test_ac1_items(code: str) -> None:
    facts, expected = CASES[code]
    snapshot = snap(**facts)
    items = DESK.open_items(snapshot, now=NOW)
    assert keyed(items) == expected
    # Deterministic: the same snapshot gives the same plan.
    assert DESK.open_items(snap(**facts), now=NOW) == items
    assert all(i.title and "agent" not in i.title.lower() for i in items)
    # Every amount fact is an exact Decimal, never a float.
    for key, f in snapshot.facts.items():
        assert not isinstance(f.value, float), key
        if key.endswith((".total", ".outstanding", ".amount", ".received", ".band")):
            assert isinstance(f.value, Decimal), key
    for item in items:
        assert set(item.facts) <= set(snapshot.facts)


def test_ac1_amounts_in_titles_are_exact() -> None:
    [short] = DESK.open_items(snap(**short_paid()), now=NOW)
    assert short.title == "Received USD 18,355.00 of 18,400.00: 45.00 short (likely bank charges)"
    assert short.waiting_on == "person"
    [due] = DESK.open_items(snap(**CASES["invoice_due_soon"][0]), now=NOW)
    assert due.title == "Invoice INV-26-0311: USD 18,400.00 due on 2026-12-14"
    jpy = {"invoice__currency": "JPY", "invoice__outstanding": Decimal("1234567")}
    [overdue] = DESK.open_items(snap(**CASES["invoice_overdue"][0], **jpy), now=NOW)
    assert "JPY 1,234,567 open" in overdue.title
    [advice] = DESK.open_items(snap(**CASES["payment_advice_unmatched"][0]), now=NOW)
    assert "USD 12,000.00" in advice.title


@pytest.mark.parametrize("country", ["IN", "DE", "FR", "ZA"])
def test_ac1_proceeds_deadline_is_the_packs_period(country: str) -> None:
    """IN and EU (DE, FR) invoices, and ZA: the deadline is the invoice date plus the pack's
    period, read from the pack; a pack without a realisation rule raises no item."""
    facts = pack_realisation(country, "export", ISSUED, "USD")
    paid = {
        "invoice__status": "paid",
        "invoice__outstanding": Decimal(0),
        "realisation__deadline": None,
        "realisation__realised": False,
        **{k.replace(".", "__"): f.value for k, f in facts.items()},
    }
    items = DESK.open_items(snap(**paid), now=NOW)
    scheme = get_pack(country).realisation_for(TradeDirection.EXPORT)
    months = scheme.deadline_months_for(ISSUED, "USD") if scheme else None
    if scheme is None:
        assert items == []
        assert DESK.done(snap(**paid))
        return
    assert months is not None
    assert keyed(items) == [("proceeds_deadline", at(add_months(ISSUED, months)))]
    assert not DESK.done(snap(**paid))
    assert DESK.done(snap(**{**paid, "realisation__realised": True}))


def test_proceeds_deadline_uses_the_extended_record_deadline_and_moves_up() -> None:
    extended = date(2026, 12, 31)
    facts = {
        "invoice__status": "paid",
        "invoice__outstanding": Decimal(0),
        **in_pack(),
        "realisation__deadline": extended,
        "realisation__realised": False,
    }
    [item] = DESK.open_items(snap(**facts), now=NOW)
    assert item.deadline == at(extended)
    # 21 days left: it comes before the invoice's other items.
    assert item.priority < 20


def test_import_invoice_has_no_proceeds_deadline() -> None:
    facts = {**in_pack(), "invoice__direction": "import", "realisation__realised": False}
    assert DESK.open_items(snap(**facts), now=NOW) == []


def test_edge_cases() -> None:
    # A USD receipt converted to a EUR invoice: no short-payment guess across currencies.
    cross = {
        **short_paid(),
        "invoice__currency": "EUR",
        "receipt__cross_currency": True,
        "advice__count": 1,
        "advice__0__id": PAYMENT,
        "advice__0__amount": Decimal("200.0000"),
        "advice__0__currency": "USD",
        "advice__0__value_date": date(2026, 12, 8),
    }
    keys = [i.key for i in DESK.open_items(snap(**cross), now=NOW)]
    assert "short_payment" not in keys
    assert f"payment_advice_unmatched:{PAYMENT}" in keys
    # Short by more than the band: an ordinary overdue balance, not a short payment.
    above = {**short_paid(), "invoice__outstanding": Decimal("450.0000")}
    above["invoice__due_date"] = date(2026, 11, 20)
    assert [i.key for i in DESK.open_items(snap(**above), now=NOW)] == ["invoice_overdue:1_30"]
    # Due beyond a week: nothing yet.
    assert DESK.open_items(snap(), now=NOW) == []
    # Over 90 days: the last bucket has no next boundary.
    [old] = DESK.open_items(snap(invoice__due_date=date(2026, 8, 1)), now=NOW)
    assert (old.key, old.deadline) == ("invoice_overdue:90_plus", None)


def test_done_and_closed_invoices() -> None:
    assert DESK.open_items(snap(invoice__status="draft"), now=NOW) == []
    assert DESK.open_items(snap(invoice__status="cancelled"), now=NOW) == []
    assert DESK.done(snap(invoice__status="cancelled"))
    assert DESK.done(snap(invoice__status="credited"))
    assert DESK.done(snap(invoice__status="paid", invoice__outstanding=Decimal(0)))
    assert not DESK.done(snap())
    assert not DESK.done(snap(**short_paid()))


def test_ac1_empty_snapshot_has_no_items() -> None:
    empty = Snapshot(
        desk=DeskKey.COLLECTIONS, subject_type="invoice", subject_id=INVOICE, taken_at=NOW
    )
    assert DESK.open_items(empty, now=NOW) == []
    assert not DESK.done(empty)


def test_today_is_the_workspaces_local_date() -> None:
    # 10 Dec 09:00 UTC is already 11 Dec in Auckland: a 1 Dec due date is 10 days late there.
    late_utc = datetime(2026, 12, 10, 23, 0, tzinfo=UTC)
    nz = snap(invoice__due_date=date(2026, 11, 10), tenant__timezone="Pacific/Auckland")
    [item] = DESK.open_items(nz, now=late_utc)
    assert item.key == "invoice_overdue:31_60"
    utc = snap(invoice__due_date=date(2026, 11, 10))
    [item] = DESK.open_items(utc, now=late_utc)
    assert item.key == "invoice_overdue:1_30"
