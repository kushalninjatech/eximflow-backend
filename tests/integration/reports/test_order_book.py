"""Order book (RPT-03) on the real database: open lines only, shipped quantities converted
exactly to the line's unit, balance value per currency and in the base currency at the listed
rate, lateness against the ship-by date, filters, grouping with exact subtotals, keyset pages,
and cost columns only for roles that may see costs (ADR 0109, 0110)."""

from __future__ import annotations

from collections.abc import Iterator

import httpx
import pytest

from app.core import clock
from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.reports.support import (
    NOW,
    REPORTS,
    book_data,
    every_row,
    fx,
    report,
    total,
    values,
)

pytestmark = pytest.mark.asyncio
KEY = "order-book"
COSTS = {"supplier", "unit_cost", "balance_cost", "margin_pct"}


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


async def test_balances_values_lateness_and_totals(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    book = await book_data(client, ws)
    await fx(client, ws, "USD", "INR", "84.00", "2026-11-30")
    data = await report(client, ws.headers(), KEY)
    assert data["as_of"] == "2026-12-01"
    assert data["base_currency"] == "INR"
    assert data["costs_visible"] is True
    rows = {(r["values"]["order_ref"], r["values"]["line_no"]): r for r in data["rows"]}
    assert set(rows) == {(book.so1["ref"], 1), (book.so1["ref"], 2), (book.so2["ref"], 1)}
    first = rows[(book.so1["ref"], 1)]["values"]
    assert (first["ordered_qty"], first["shipped_qty"], first["balance_qty"]) == (
        "1000.0000",
        "400.0000",
        "600.0000",
    )
    assert (first["balance_value"], first["currency"]) == ("1500.00", "USD")
    assert first["balance_value_base"] == "126000.00"
    assert (first["balance_cost"], first["unit_cost"]) == ("1080.00", "1.8000")
    assert first["supplier"].startswith("Gujarat Solvents Synthetic")
    assert (first["latest_ship_date"], first["days_late"]) == ("2026-11-20", 11)
    assert rows[(book.so1["ref"], 1)]["links"]["order_ref"] == book.so1["id"]
    # 500 KGM shipped against a line in tonnes: exactly 0.5 t.
    second = rows[(book.so1["ref"], 2)]["values"]
    assert (second["unit"], second["shipped_qty"], second["balance_qty"]) == (
        "TNE",
        "0.5000",
        "1.5000",
    )
    assert second["balance_value"] == "2250.00"
    third = rows[(book.so2["ref"], 1)]["values"]
    assert (third["days_late"], third["balance_value"], third["balance_value_base"]) == (
        0,
        "1500.00",
        None,
    )
    # Totals per currency and unit, never summed across them; the base total is blank while
    # the EUR rate is missing, and the response says so.
    totals = data["totals"]
    assert totals["count"] == 3
    assert total(totals, "balance_value") == [("EUR", "1500.00"), ("USD", "3750.00")]
    assert total(totals, "balance_qty") == [("KGM", "1100.0000"), ("TNE", "1.5000")]
    assert total(totals, "balance_value_base") == [("INR", None)]
    assert data["missing_rates"] == ["EUR"]
    assert data["rates"][0]["currency"] == "USD"
    assert data["rates"][0]["rate"] == "84.00000000"
    assert data["notes"]
    await fx(client, ws, "EUR", "INR", "90.00", "2026-11-28")
    data = await report(client, ws.headers(), KEY)
    assert total(data["totals"], "balance_value_base") == [("INR", "450000.00")]
    assert data["missing_rates"] == []


async def test_filters_grouping_and_subtotals(client: httpx.AsyncClient, ws: Workspace) -> None:
    book = await book_data(client, ws)
    h = ws.headers()
    late = await report(client, h, KEY, filters={"late_only": True})
    assert {r["values"]["order_ref"] for r in late["rows"]} == {book.so1["ref"]}
    eur = await report(client, h, KEY, filters={"currency": "EUR"})
    assert values(eur, "order_ref") == [book.so2["ref"]]
    by_customer = await report(client, h, KEY, filters={"customer_id": book.busan})
    assert by_customer["totals"]["count"] == 1
    window = await report(
        client, h, KEY, filters={"latest_ship_date": {"from": "2026-12-01", "to": "2026-12-31"}}
    )
    assert values(window, "order_ref") == [book.so2["ref"]]
    search = await report(client, h, KEY, filters={"q": book.so1["ref"][-4:]})
    assert book.so1["ref"] in values(search, "order_ref")
    assert (await report(client, h, KEY, filters={"q": "%"}))["rows"] == []
    grouped = await report(client, h, KEY, group_by="customer")
    assert grouped["group_by"] == "customer"
    keys = [g["key"] for g in grouped["groups"]]
    assert set(keys) == {book.alpha, book.busan}
    alpha = next(g for g in grouped["groups"] if g["key"] == book.alpha)
    assert alpha["label"].startswith("Alpha Chemie Synthetic GmbH")
    assert alpha["count"] == 2
    assert total(alpha, "balance_value") == [("USD", "3750.00")]
    # Rows come grouped: every row of a group before the next group.
    groups_in_order = [r["group"] for r in grouped["rows"]]
    assert groups_in_order == sorted(groups_in_order, key=keys.index)
    by_supplier = await report(client, h, KEY, group_by="supplier")
    assert {g["key"] for g in by_supplier["groups"]} == {book.supplier, None}
    ordered = await report(client, h, KEY, sort="-balance_value")
    assert values(ordered, "balance_value") == ["2250.00", "1500.00", "1500.00"]


async def test_keyset_pages_cover_every_row_once(client: httpx.AsyncClient, ws: Workspace) -> None:
    await book_data(client, ws)
    h = ws.headers()
    everything = await report(client, h, KEY, sort="balance_qty")
    for sort, group in (("balance_qty", None), ("-latest_ship_date", "customer"), ("sku", None)):
        rows = await every_row(client, h, KEY, sort=sort, group_by=group, limit=1)
        assert len(rows) == 3
        assert {r["id"] for r in rows} == {r["id"] for r in everything["rows"]}
    first = await report(client, h, KEY, limit=1)
    assert first["next_cursor"]
    # A cursor belongs to its query: another sort, grouping or filter is refused.
    bad = await client.get(
        f"{REPORTS}/{KEY}",
        params={"cursor": first["next_cursor"], "sort": "-balance_value"},
        headers=h,
    )
    assert bad.status_code == 400
    garbage = await client.get(f"{REPORTS}/{KEY}", params={"cursor": "not-a-cursor"}, headers=h)
    assert garbage.status_code == 400


async def test_cost_columns_only_for_roles_that_see_costs(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    book = await book_data(client, ws)
    viewer = await ws.add_member(Role.VIEWER)
    data = await report(client, viewer, KEY)
    keys = {c["key"] for c in data["columns"]}
    assert not keys & COSTS
    assert data["costs_visible"] is False
    for row in data["rows"]:
        assert not set(row["values"]) & COSTS
    assert data["totals"]["values"].keys() >= {"balance_value"}
    assert "balance_cost" not in data["totals"]["values"]
    # Hidden columns can't be sorted, filtered or grouped by either.
    for params in (
        {"sort": "unit_cost"},
        {"group_by": "supplier"},
        {"filters": f'{{"supplier_id": "{book.supplier}"}}'},
    ):
        r = await client.get(f"{REPORTS}/{KEY}", params=params, headers=viewer)
        assert r.status_code == 422, (params, r.text)
    catalogue = await client.get(REPORTS, headers=viewer)
    book_def = next(i for i in catalogue.json()["items"] if i["key"] == KEY)
    assert not {c["key"] for c in book_def["columns"]} & COSTS
    assert "supplier" not in {g["key"] for g in book_def["group_by"]}
    finance = await ws.add_member(Role.FINANCE)
    seen = await report(client, finance, KEY)
    assert {c["key"] for c in seen["columns"]} >= COSTS
    restricted = {c["key"]: c["restricted"] for c in seen["columns"]}
    assert restricted["unit_cost"] == "costs"
    assert restricted["balance_value"] is None


async def test_validation_errors(client: httpx.AsyncClient, ws: Workspace) -> None:
    h = ws.headers()
    for params, code in (
        ({"filters": '{"nope": 1}'}, "unknown_filter"),
        ({"filters": "[1, 2]"}, "not_json"),
        ({"filters": "{not json"}, "not_json"),
        ({"filters": '{"currency": "dollars"}'}, "invalid_filter"),
        ({"filters": '{"customer_id": "x"}'}, "invalid_filter"),
        ({"filters": '{"order_status": ["shipped"]}'}, "invalid_filter"),
        ({"filters": '{"late_only": "yes"}'}, "invalid_filter"),
        (
            {"filters": '{"latest_ship_date": {"from": "2026-12-31", "to": "2026-01-01"}}'},
            "invalid_filter",
        ),
        ({"group_by": "planet"}, "unknown_group"),
        ({"sort": "unconverted_units"}, "unknown_sort"),
    ):
        r = await client.get(f"{REPORTS}/{KEY}", params=params, headers=h)
        assert r.status_code == 422, (params, r.text)
        assert r.json()["details"]["code"] == code, (params, r.json())
    assert (await client.get(f"{REPORTS}/profit-and-loss", headers=h)).status_code == 404
    assert (await client.get(f"{REPORTS}/{KEY}")).status_code == 401
