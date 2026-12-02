"""Open invoices, realisation entries and letters of credit imports (ADR 0112, 0114): one row per
record, exact references, amounts to the currency's minor unit, in-file duplicates, FX rates
never overwritten, realised amounts within what was settled before, LC drawn within its limit."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date
from decimal import Decimal

from app.core.exceptions import ConflictError
from app.core.integration_constants import ImportedSubject, ImportKind, ImportRowStatus
from app.core.rules_constants import LCStatus, ShipmentTerm
from app.repositories.imports import RealisationFact
from tests.services.imports.opening_fakes import (
    INVOICE_ID,
    LC_ID,
    ORDER_ID,
    SHIPMENT_ID,
    TODAY,
    World,
    codes,
    example,
    rows,
)

INVOICES = ImportKind.OPEN_INVOICES
REALISATIONS = ImportKind.OPEN_REALISATIONS
LCS = ImportKind.OPEN_LCS


@asynccontextmanager
async def savepoint() -> AsyncIterator[None]:
    yield


# ---------------------------------------------------------------- invoices


async def test_an_open_invoice_with_its_rate() -> None:
    world = World()
    importer = await world.importer(INVOICES)
    decisions = await importer.commit_rows(rows(example(INVOICES), status="valid"), savepoint)
    assert decisions[2].status is ImportRowStatus.CREATED, codes(decisions[2])
    assert world.recorder.names() == ["fx.rate", "invoice.open"]
    rate = world.recorder.data("fx.rate")[0]
    assert (rate.base, rate.quote, rate.rate, rate.rate_date) == (
        "USD",
        "INR",
        Decimal("84.25"),
        TODAY,
    )
    invoice = world.recorder.data("invoice.open")[0]
    assert (invoice.ref, invoice.total_amount, invoice.outstanding_amount) == (
        "OLD-INV-901",
        Decimal("7350.00"),
        Decimal("5145.00"),
    )
    assert (invoice.sales_order_id, invoice.shipment_id) == (ORDER_ID, SHIPMENT_ID)
    assert invoice.due_date == date(2027, 1, 21)
    assert world.recorder.marks == [(ImportedSubject.INVOICE, decisions[2].entity_id, [2])]


async def test_invoice_rows_are_checked() -> None:
    importer = await World().importer(INVOICES)
    decisions = importer.assess_rows(
        rows(
            example(
                INVOICES,
                outstanding_amount="9000",
                invoice_amount="7350.005",
                due_date="01/11/2026",
                fx_rate="abc",
            )
        )
    )
    assert sorted(codes(decisions[2])) == sorted(
        [
            ("invoice_amount", "amount_precision"),
            ("due_date", "date_order"),
            ("fx_rate", "not_a_number"),
        ]
    )
    over = importer.assess_rows(rows(example(INVOICES, outstanding_amount="9000")))
    assert codes(over[2]) == [("outstanding_amount", "outstanding_above_total")]


async def test_a_paid_invoice_awaiting_realisation_has_zero_outstanding() -> None:
    world = World()
    importer = await world.importer(INVOICES)
    decisions = importer.assess_rows(rows(example(INVOICES, outstanding_amount="0")))
    assert decisions[2].status is ImportRowStatus.VALID


async def test_links_must_agree_with_the_buyer() -> None:
    importer = await World().importer(INVOICES)
    other = importer.assess_rows(rows(example(INVOICES, buyer="Other Buyer Synthetic Ltd")))
    assert codes(other[2]) == [
        ("order_number", "order_other_buyer"),
        ("shipment_number", "shipment_other_buyer"),
    ]
    currency = importer.assess_rows(rows(example(INVOICES, currency="EUR", fx_rate=None)))
    assert codes(currency[2]) == [("currency", "order_currency")]
    draft = importer.assess_rows(rows(example(INVOICES, order_number="SO-DRAFT-1")))
    assert codes(draft[2]) == [("order_number", "order_not_invoiceable")]


async def test_a_rate_in_the_base_currency_or_against_a_recorded_one_is_refused() -> None:
    world = World()
    world.lookup.rates_ = {("USD", TODAY): Decimal("83.00")}
    importer = await world.importer(INVOICES)
    clash = importer.assess_rows(rows(example(INVOICES)))
    assert codes(clash[2]) == [("fx_rate", "fx_rate_conflict")]
    assert "83" in clash[2].errors[0].message
    same = importer.assess_rows(rows(example(INVOICES, fx_rate="83.00")))
    assert same[2].status is ImportRowStatus.VALID
    base = importer.assess_rows(
        rows(example(INVOICES, currency="INR", order_number=None, shipment_number=None))
    )
    assert codes(base[2]) == [("fx_rate", "fx_same_currency")]


async def test_later_rows_see_an_earlier_rows_rate_and_number() -> None:
    importer = await World().importer(INVOICES)
    second = example(INVOICES, invoice_number="OLD-INV-902", fx_rate="85")
    third = example(INVOICES, invoice_number="old-inv-901")
    decisions = importer.assess_rows(rows(example(INVOICES), second, third))
    assert codes(decisions[3]) == [("fx_rate", "fx_rate_conflict")]
    assert decisions[4].status is ImportRowStatus.DUPLICATE
    assert decisions[4].reason == "Same number as invoice row 2 of this file"


async def test_an_existing_invoice_number_is_a_duplicate() -> None:
    importer = await World().importer(INVOICES)
    decisions = importer.assess_rows(rows(example(INVOICES, invoice_number="INV-UNPAID-1")))
    assert decisions[2].status is ImportRowStatus.DUPLICATE


async def test_a_service_refusal_is_not_created() -> None:
    world = World()
    world.recorder.fail_with = ConflictError("That would invoice more than the order total.")
    importer = await world.importer(INVOICES)
    decisions = await importer.commit_rows(rows(example(INVOICES), status="valid"), savepoint)
    assert codes(decisions[2]) == [(None, "not_created")]


# ---------------------------------------------------------------- realisation entries


async def test_a_realisation_entry_of_an_invoice_paid_before() -> None:
    world = World()
    importer = await world.importer(REALISATIONS)
    decisions = await importer.commit_rows(rows(example(REALISATIONS), status="valid"), savepoint)
    assert decisions[2].status is ImportRowStatus.CREATED, codes(decisions[2])
    entry = world.recorder.data("realisation.open")[0]
    assert (entry.invoice_id, entry.amount, entry.stage, entry.stage_reference) == (
        INVOICE_ID,
        Decimal("2205.00"),
        "bank_advice",
        "FIRA-0001",
    )
    assert (entry.declaration_ref, entry.declaration_date) == ("1234567", date(2026, 11, 20))
    assert world.recorder.marks[0][0] is ImportedSubject.REALISATION


async def test_stages_are_matched_by_code_or_name() -> None:
    for word in ("e-BRC filed", "EBRC_FILED", "bank_advice", "Payment received"):
        importer = await World().importer(REALISATIONS)  # one pass per import
        decision = importer.assess_rows(rows(example(REALISATIONS, realisation_stage=word)))[2]
        assert decision.status is ImportRowStatus.VALID, (word, codes(decision))
    importer = await World().importer(REALISATIONS)
    last = importer.assess_rows(rows(example(REALISATIONS, realisation_stage="e-BRC issued")))
    assert codes(last[2]) == [("realisation_stage", "stage_complete")]
    unknown = importer.assess_rows(rows(example(REALISATIONS, realisation_stage="shipped")))
    assert codes(unknown[2]) == [("realisation_stage", "stage_unknown")]
    assert "e-BRC filed" in unknown[2].errors[0].message


async def test_realised_amounts_stay_within_what_was_settled_before() -> None:
    importer = await World().importer(REALISATIONS)
    half = example(REALISATIONS, realised_amount="1200")
    rest = example(REALISATIONS, realised_amount="1100", payment_reference="SWIFT-2")
    decisions = importer.assess_rows(rows(half, rest))
    assert decisions[2].status is ImportRowStatus.VALID
    assert codes(decisions[3]) == [("realised_amount", "invoice_not_settled")]
    assert "1,005.00" in decisions[3].errors[0].message
    unpaid = importer.assess_rows(rows(example(REALISATIONS, invoice_number="INV-UNPAID-1")))
    assert codes(unpaid[2]) == [("realised_amount", "invoice_not_settled")]


async def test_realisation_needs_a_pack_that_realises() -> None:
    importer = await World(country="DE").importer(REALISATIONS)
    decisions = importer.assess_rows(rows(example(REALISATIONS)))
    assert ("invoice_number", "invoice_direction") in codes(decisions[2])


async def test_unknown_invoice_and_existing_entries() -> None:
    world = World()
    world.lookup.realisations_ = [
        RealisationFact(LC_ID, INVOICE_ID, "1234567", Decimal("2205.00"), date(2026, 11, 25))
    ]
    importer = await world.importer(REALISATIONS)
    unknown = importer.assess_rows(rows(example(REALISATIONS, invoice_number="INV-404")))
    assert codes(unknown[2]) == [("invoice_number", "invoice_not_found")]
    again = importer.assess_rows(rows(example(REALISATIONS)))
    assert again[2].status is ImportRowStatus.DUPLICATE
    assert again[2].entity_id == LC_ID


# ---------------------------------------------------------------- letters of credit


async def test_an_open_lc_with_what_was_drawn() -> None:
    world = World()
    importer = await world.importer(LCS)
    decisions = await importer.commit_rows(rows(example(LCS), status="valid"), savepoint)
    assert decisions[2].status is ImportRowStatus.CREATED, codes(decisions[2])
    lc, opening = world.recorder.data("lc.create")[0]
    assert (lc.lc_number, lc.amount, lc.tolerance_plus_pct, lc.sales_order_id) == (
        "LC-NEW-77",
        Decimal("24500.00"),
        Decimal(5),
        ORDER_ID,
    )
    assert lc.partial_shipments is ShipmentTerm.ALLOWED
    assert (opening.drawn, opening.settled, opening.status) == (
        Decimal("7350.00"),
        Decimal(0),
        LCStatus.ACCEPTED,
    )
    assert world.recorder.marks[0][0] is ImportedSubject.LETTER_OF_CREDIT


async def test_lc_rows_are_checked() -> None:
    importer = await World().importer(LCS)
    decisions = importer.assess_rows(
        rows(
            example(
                LCS,
                drawn_amount="30000",
                settled_amount="40000",
                latest_ship_date="28/02/2027",
                lc_status="expired",
            )
        )
    )
    assert sorted(codes(decisions[2])) == sorted(
        [
            ("drawn_amount", "drawn_above_maximum"),
            ("settled_amount", "settled_above_drawn"),
            ("latest_ship_date", "date_order"),
            ("lc_status", "choice_unknown"),
        ]
    )


async def test_drawn_within_the_tolerance_is_fine() -> None:
    importer = await World().importer(LCS)
    decisions = importer.assess_rows(rows(example(LCS, drawn_amount="25725.00")))
    assert decisions[2].status is ImportRowStatus.VALID


async def test_lc_numbers_dedupe_against_existing_and_earlier_rows() -> None:
    importer = await World().importer(LCS)
    decisions = importer.assess_rows(
        rows(example(LCS, lc_number="lc-existing-1"), example(LCS), example(LCS))
    )
    assert decisions[2].status is ImportRowStatus.DUPLICATE
    assert decisions[2].entity_id == LC_ID
    assert decisions[3].status is ImportRowStatus.VALID
    assert decisions[4].status is ImportRowStatus.DUPLICATE
