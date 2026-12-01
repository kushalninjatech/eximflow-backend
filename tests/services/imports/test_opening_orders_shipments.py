"""Open orders and open shipments imports (ADR 0112-0114): grouped lines, exact references, kept
numbers guarded against the series, shipped-before quantities, track states that fit together."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from decimal import Decimal

from app.core.constants import NumberingReset
from app.core.integration_constants import ImportedSubject, ImportKind, ImportRowStatus
from app.core.order_constants import PaymentMethod
from app.core.shipment_constants import Track
from app.repositories.imports import SeriesFact, ShipmentFact
from tests.services.imports.opening_fakes import (
    BUYER_ID,
    DRAFT_ORDER_ID,
    ORDER_ID,
    ORDER_LINE_ID,
    PIECES_ID,
    SHIPMENT_ID,
    TERM_ID,
    World,
    codes,
    example,
    rows,
)

ORDERS = ImportKind.OPEN_ORDERS
SHIPMENTS = ImportKind.OPEN_SHIPMENTS


@asynccontextmanager
async def savepoint() -> AsyncIterator[None]:
    yield


# ---------------------------------------------------------------- open orders


async def test_an_order_with_two_lines_is_created_once_with_shipped_quantities() -> None:
    world = World()
    importer = await world.importer(ORDERS)
    second = example(ORDERS, sku="VALVE-1", unit=None, quantity="50", unit_price="12.5")
    second.pop(next(f for f in second if f.value == "shipped_quantity"))
    decisions = await importer.commit_rows(rows(example(ORDERS), second), savepoint)
    assert {d.status for d in decisions.values()} == {ImportRowStatus.CREATED}
    [data] = world.recorder.data("order.open")
    assert (data.ref, data.order.customer_id, data.order.currency) == ("OLD-SO-77", BUYER_ID, "USD")
    assert data.shipped == [Decimal(4000), Decimal(0)]
    assert [ln.unit for ln in data.order.lines] == ["KGM", "H87"]
    assert data.order.lines[1].product_id == PIECES_ID
    assert data.order.payment_method is PaymentMethod.CAD
    # Not in the catalogue: kept as the order's wording.
    assert (data.order.payment_term_id, data.order.payment_terms) == (
        None,
        "30% advance, 70% against BL copy",
    )
    assert world.recorder.marks[0][0] is ImportedSubject.SALES_ORDER


async def test_a_catalogue_payment_term_is_linked() -> None:
    world = World()
    importer = await world.importer(ORDERS)
    await importer.commit_rows(rows(example(ORDERS, payment_term="net 60")), savepoint)
    [data] = world.recorder.data("order.open")
    assert (data.order.payment_term_id, data.order.payment_terms) == (TERM_ID, None)


async def test_an_order_shipped_in_full_is_not_open() -> None:
    importer = await World().importer(ORDERS)
    decisions = importer.assess_rows(rows(example(ORDERS, shipped_quantity="10000")))
    assert codes(decisions[2]) == [("shipped_quantity", "nothing_open")]


async def test_order_rows_are_checked() -> None:
    importer = await World().importer(ORDERS)
    decisions = importer.assess_rows(
        rows(
            example(
                ORDERS,
                buyer="Spice Supplier Synthetic",
                incoterm="FOOB",
                quantity="12,500",
                shipped_quantity="20000",
                payment_method="cheque",
                customer_po_date="12/31/2026",
            )
        )
    )
    assert sorted(codes(decisions[2])) == sorted(
        [
            ("buyer", "buyer_role"),
            ("incoterm", "incoterm_unknown"),
            ("quantity", "number_ambiguous"),
            ("payment_method", "choice_unknown"),
            ("customer_po_date", "date_month_first"),
        ]
    )


async def test_shipped_above_ordered() -> None:
    importer = await World().importer(ORDERS)
    decisions = importer.assess_rows(rows(example(ORDERS, shipped_quantity="10001")))
    assert codes(decisions[2]) == [("shipped_quantity", "shipped_above_ordered")]


async def test_an_existing_order_number_is_a_duplicate() -> None:
    importer = await World().importer(ORDERS)
    decisions = importer.assess_rows(rows(example(ORDERS, order_number="so-draft-1")))
    assert decisions[2].status is ImportRowStatus.DUPLICATE
    assert decisions[2].entity_id == DRAFT_ORDER_ID
    assert decisions[2].reason == "Same number as sales order SO-DRAFT-1"


async def test_a_number_the_series_could_still_issue_is_refused() -> None:
    world = World()
    world.lookup.series_ = [
        SeriesFact("sales_order", "SO/{fy}/{seq:4}", NumberingReset.FISCAL_YEAR, 12, "26-27")
    ]
    importer = await world.importer(ORDERS)
    clash = importer.assess_rows(rows(example(ORDERS, order_number="SO/26-27/0040")))
    assert codes(clash[2]) == [("order_number", "number_in_series")]
    assert "SO/26-27/0012" in clash[2].errors[0].message
    past = importer.assess_rows(rows(example(ORDERS, order_number="SO/25-26/0040")))
    assert past[2].status is ImportRowStatus.VALID


async def test_a_pi_number_already_used_is_refused() -> None:
    importer = await World().importer(ORDERS)
    decisions = importer.assess_rows(rows(example(ORDERS, pi_number="pi/26-27/001")))
    assert codes(decisions[2]) == [("pi_number", "number_taken")]


# ---------------------------------------------------------------- open shipments


async def test_an_in_flight_shipment_is_created_through_the_coordinator() -> None:
    world = World()
    importer = await world.importer(SHIPMENTS)
    second = example(SHIPMENTS, sku=None, quantity=None, unit=None)
    decisions = await importer.commit_rows(rows(example(SHIPMENTS), second), savepoint)
    assert {d.status for d in decisions.values()} == {ImportRowStatus.CREATED}
    names = world.recorder.names()
    assert names == [
        "shipment.create",
        "shipment.line_added",
        "shipment.opening_balance",
        "shipment.container_added",
        "shipment.transport_document_recorded",
    ]
    data, ref = world.recorder.data("shipment.create")[0]
    assert ref == "OLD-EXP-501"
    assert (data.customer_id, data.sales_order_id, data.pol, data.pod) == (
        BUYER_ID,
        ORDER_ID,
        "INNSA",
        "DEHAM",
    )
    assert data.etd is not None
    assert data.etd.hour == 12
    line = world.recorder.data("shipment.line_added")[0].line
    assert (line.sales_order_line_id, line.quantity, line.quantity_unit) == (
        ORDER_LINE_ID,
        Decimal(3000),
        "KGM",
    )
    opening = world.recorder.data("shipment.opening_balance")[0]
    assert opening.states == {
        Track.OPS: "sailed",
        Track.DOCUMENTS: "in_progress",
        Track.MONEY: "invoiced",
        Track.REGULATORY: "post_shipment",
    }
    assert "book.xlsx" in opening.reason
    container = world.recorder.data("shipment.container_added")[0].container
    assert container.container_number == "MSCU1234566"
    bl = world.recorder.data("shipment.transport_document_recorded")[0].document
    assert bl.number == "EXAMPLEBL0001"


async def test_a_blank_customs_status_follows_the_cargo() -> None:
    world = World()
    importer = await world.importer(SHIPMENTS)
    await importer.commit_rows(
        rows(example(SHIPMENTS, regulatory_state=None, documents_state=None, money_state=None)),
        savepoint,
    )
    opening = world.recorder.data("shipment.opening_balance")[0]
    assert opening.states == {Track.OPS: "sailed", Track.REGULATORY: "cleared"}


async def test_planning_needs_no_opening_balance() -> None:
    world = World()
    importer = await world.importer(SHIPMENTS)
    values = example(
        SHIPMENTS,
        ops_state="Planning",
        documents_state=None,
        money_state=None,
        regulatory_state=None,
        container_numbers=None,
        bl_number=None,
    )
    await importer.commit_rows(rows(values), savepoint)
    assert world.recorder.names() == ["shipment.create", "shipment.line_added"]


async def test_states_that_contradict_each_other_are_refused() -> None:
    importer = await World().importer(SHIPMENTS)
    decisions = importer.assess_rows(
        rows(example(SHIPMENTS, ops_state="Booked", documents_state="Released"))
    )
    assert codes(decisions[2]) == [("ops_state", "states_conflict")]
    sailed = importer.assess_rows(rows(example(SHIPMENTS, regulatory_state="Filed")))
    assert codes(sailed[2]) == [("regulatory_state", "states_conflict")]


async def test_realised_needs_a_pack_that_realises() -> None:
    world = World(country="DE")
    importer = await world.importer(SHIPMENTS)
    decisions = importer.assess_rows(rows(example(SHIPMENTS, money_state="Realised")))
    assert codes(decisions[2]) == [("money_state", "state_not_available")]


async def test_shipment_rows_are_checked() -> None:
    importer = await World().importer(SHIPMENTS)
    decisions = importer.assess_rows(
        rows(
            example(
                SHIPMENTS,
                pol="XXXXX",
                container_numbers="MSCU1234567",
                ops_state="flying",
                mode="teleport",
                eta="01/11/2026",
            )
        )
    )
    assert sorted(codes(decisions[2])) == sorted(
        [
            ("pol", "port_unknown"),
            ("container_numbers", "container_invalid"),
            ("ops_state", "choice_unknown"),
            ("mode", "choice_unknown"),
            ("eta", "date_order"),
        ]
    )


async def test_the_order_must_be_the_buyers_and_have_the_product() -> None:
    importer = await World().importer(SHIPMENTS)
    other = importer.assess_rows(rows(example(SHIPMENTS, buyer="Other Buyer Synthetic Ltd")))
    assert codes(other[2]) == [("order_number", "order_other_buyer")]
    missing = importer.assess_rows(rows(example(SHIPMENTS, sku="VALVE-1", unit=None)))
    assert codes(missing[2]) == [("sku", "order_line_not_found")]
    unknown = importer.assess_rows(rows(example(SHIPMENTS, order_number="SO-404")))
    assert codes(unknown[2]) == [("order_number", "order_not_found")]


async def test_cargo_without_an_order_needs_a_convertible_unit() -> None:
    importer = await World().importer(SHIPMENTS)
    decisions = importer.assess_rows(rows(example(SHIPMENTS, order_number=None, unit="pcs")))
    assert codes(decisions[2]) == [("unit", "unit_not_convertible")]
    fine = importer.assess_rows(rows(example(SHIPMENTS, order_number=None, unit="MT")))
    assert fine[2].status is ImportRowStatus.VALID


async def test_an_existing_shipment_number_is_a_duplicate() -> None:
    world = World()
    world.lookup.shipments_.append(ShipmentFact(SHIPMENT_ID, "EXP-0007", BUYER_ID, None, "open"))
    importer = await world.importer(SHIPMENTS)
    decisions = importer.assess_rows(rows(example(SHIPMENTS, shipment_number="exp-0007")))
    assert decisions[2].status is ImportRowStatus.DUPLICATE
    assert decisions[2].entity_id == SHIPMENT_ID


async def test_import_shipments_are_guarded_against_their_own_series() -> None:
    world = World()
    world.lookup.series_ = [
        SeriesFact("import_shipment", "IMP-{seq:4}", NumberingReset.NEVER, 3, None)
    ]
    importer = await world.importer(SHIPMENTS)
    decisions = importer.assess_rows(
        rows(
            example(
                SHIPMENTS,
                shipment_number="IMP-0009",
                trade_direction="Import",
                ops_state="Arrived",
                regulatory_state=None,
                documents_state=None,
                money_state=None,
                order_number=None,
            )
        )
    )
    assert codes(decisions[2]) == [("shipment_number", "number_in_series")]
