"""Price lists import (ADR 0112): rows are lines grouped by list name; the list's own columns come
from its first row; one bad line holds back the list; created through the price-list service."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from decimal import Decimal

from app.core.exceptions import ConflictError
from app.core.integration_constants import ImportedSubject, ImportKind, ImportRowStatus
from app.core.pricing_constants import PriceListStatus
from app.services.imports.importers import RowInput
from app.services.imports.kinds import EXAMPLE_SKU
from tests.services.imports.opening_fakes import (
    BUYER_ID,
    LIST_ID,
    World,
    codes,
    example,
    rows,
)

K = ImportKind.PRICE_LISTS


@asynccontextmanager
async def savepoint() -> AsyncIterator[None]:
    yield


def line(**changes: str | None) -> dict:  # type: ignore[type-arg]
    return example(K, **changes)


async def test_the_example_world_line_is_valid() -> None:
    importer = await World().importer(K)
    decisions = importer.assess_rows(rows(line()))
    assert decisions[2].status is ImportRowStatus.VALID, codes(decisions[2])


async def test_lines_of_one_list_take_its_columns_from_the_first_row() -> None:
    world = World()
    importer = await world.importer(K)
    second = {"price_list_name": "spring LIST synthetic", "sku": "VALVE-1", "unit_price": "12"}
    decisions = importer.assess_rows(rows(line(), {**second}))  # type: ignore[arg-type]
    assert [d.status for d in decisions.values()] == [ImportRowStatus.VALID] * 2
    created = await importer.commit_rows(rows(line(), second), savepoint)  # type: ignore[arg-type]
    assert {d.status for d in created.values()} == {ImportRowStatus.CREATED}
    assert len({d.entity_id for d in created.values()}) == 1
    names = world.recorder.names()
    assert names == ["price_list.create", "price_list.lines", "price_list.update"]
    header = world.recorder.data("price_list.create")[0]
    assert (header.name, header.currency, header.buyer_ids) == (
        "Spring list synthetic",
        "USD",
        [BUYER_ID],
    )
    grid = world.recorder.data("price_list.lines")[0]
    first, other = grid.lines
    assert (first.unit, first.unit_price, first.moq) == ("KGM", Decimal("2.45"), Decimal(500))
    assert [(b.min_quantity, b.unit_price) for b in first.breaks] == [
        (Decimal(1000), Decimal("2.40")),
        (Decimal(5000), Decimal("2.35")),
    ]
    assert (other.unit, other.unit_price) == ("H87", Decimal(12))
    assert world.recorder.data("price_list.update")[0].status is PriceListStatus.ACTIVE
    assert world.recorder.marks == [(ImportedSubject.PRICE_LIST, created[2].entity_id, [2, 3])]


async def test_inactive_lists_stay_drafts() -> None:
    world = World()
    importer = await world.importer(K)
    await importer.commit_rows(rows(line(active="No")), savepoint)
    assert world.recorder.names() == ["price_list.create", "price_list.lines"]


async def test_a_different_header_value_on_a_later_row_is_a_mismatch() -> None:
    importer = await World().importer(K)
    second = line(sku="VALVE-1", unit=None, currency="EUR")
    decisions = importer.assess_rows(rows(line(), second))
    assert codes(decisions[3]) == [("currency", "group_mismatch")]
    assert "row 2" in decisions[3].errors[0].message
    # The first row is held back with its list.
    assert codes(decisions[2]) == [("price_list_name", "group_has_errors")]
    assert "3" in decisions[2].errors[0].message


async def test_one_bad_line_holds_back_the_whole_list_and_nothing_is_created() -> None:
    world = World()
    importer = await world.importer(K)
    bad = line(sku="NOPE-1")
    decisions = await importer.commit_rows(rows(line(), bad), savepoint)
    assert codes(decisions[3]) == [("sku", "product_not_found")]
    assert codes(decisions[2]) == [("price_list_name", "group_has_errors")]
    assert world.recorder.calls == []


async def test_same_product_and_unit_twice_is_a_duplicate_line() -> None:
    importer = await World().importer(K)
    decisions = importer.assess_rows(rows(line(), line(unit_price="2.30")))
    assert codes(decisions[3]) == [("sku", "line_duplicate")]


async def test_values_are_checked() -> None:
    importer = await World().importer(K)
    decisions = importer.assess_rows(
        rows(
            line(
                currency="ZZZ",
                valid_from="31/03/2027",
                valid_to="01/04/2026",
                unit="pcs",
                price_breaks="100=1",
                countries="Germany, Atlantis",
                active="maybe",
            )
        )
    )
    assert sorted(codes(decisions[2])) == sorted(
        [
            ("currency", "currency_unknown"),
            ("valid_to", "date_order"),
            ("countries", "country_unknown"),
            ("active", "not_yes_no"),
            ("unit", "unit_not_convertible"),
            ("price_breaks", "breaks_below_moq"),
        ]
    )


async def test_buyers_resolve_exactly() -> None:
    importer = await World().importer(K)
    unknown = importer.assess_rows(rows(line(buyer="Nobody Synthetic")))
    assert codes(unknown[2]) == [("buyer", "party_not_found")]
    archived = importer.assess_rows(rows(line(buyer="Gone Buyer Synthetic")))
    assert codes(archived[2]) == [("buyer", "buyer_archived")]
    by_tax = importer.assess_rows(rows(line(buyer=None, buyer_tax_id="DE 111 111 111")))
    assert by_tax[2].status is ImportRowStatus.VALID
    general = importer.assess_rows(rows(line(buyer=None)))
    assert general[2].status is ImportRowStatus.VALID


async def test_archived_products_are_refused() -> None:
    importer = await World().importer(K)
    decisions = importer.assess_rows(rows(line(sku="OLD-1")))
    assert codes(decisions[2]) == [("sku", "product_archived")]


async def test_a_live_list_with_the_same_name_is_a_duplicate() -> None:
    importer = await World().importer(K)
    decisions = importer.assess_rows(rows(line(price_list_name="EXISTING list")))
    assert decisions[2].status is ImportRowStatus.DUPLICATE
    assert decisions[2].entity_id == LIST_ID
    assert decisions[2].reason == "Same name as price list PRL-0001 Existing list"


async def test_the_template_example_is_refused() -> None:
    importer = await World().importer(K)
    example_row = example(K)
    example_row[next(iter(example_row))] = "Example price list (synthetic)"
    decisions = importer.assess_rows(rows(example_row))
    assert ("price_list_name", "template_example") in codes(decisions[2])


async def test_rows_without_a_list_name_are_invalid_on_their_own() -> None:
    importer = await World().importer(K)
    decisions = importer.assess_rows(rows(line(price_list_name=None), line()))
    assert codes(decisions[2]) == [("price_list_name", "required")]
    assert decisions[3].status is ImportRowStatus.VALID


async def test_a_row_added_to_a_list_already_imported_is_refused() -> None:
    importer = await World().importer(K)
    done = RowInput(2, line(), ImportRowStatus.CREATED, LIST_ID)
    later = RowInput(3, line(sku="VALVE-1"), ImportRowStatus.PENDING)
    decisions = importer.assess_rows([done, later])
    assert 2 not in decisions
    assert codes(decisions[3]) == [("price_list_name", "group_already_imported")]
    assert await importer.commit_rows([done, later], savepoint) == decisions


async def test_a_refusal_by_the_service_makes_every_row_of_the_list_not_created() -> None:
    world = World()
    world.recorder.fail_with = ConflictError("The list can't be saved.")
    importer = await world.importer(K)
    decisions = await importer.commit_rows(rows(line(), line(sku="VALVE-1", unit=None)), savepoint)
    assert [codes(d) for d in decisions.values()] == [[(None, "not_created")]] * 2
    assert "can't be saved" in decisions[2].errors[0].message


async def test_single_row_assess_is_a_group_of_one() -> None:
    importer = await World().importer(K)
    assert importer.assess(line(), 7).status is ImportRowStatus.VALID


async def test_sku_with_spaces_matches_the_hyphenated_sku() -> None:
    importer = await World().importer(K)
    decisions = importer.assess_rows(rows(line(sku=EXAMPLE_SKU.replace("-", " ").lower())))
    assert decisions[2].status is ImportRowStatus.VALID
