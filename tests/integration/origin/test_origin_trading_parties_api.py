"""#739 over HTTP: the agreement's accepted price bases, the worksheet's trading pair
(`exporting_country`, `importing_country`) and per-party entry into force; the refusals, audit,
permissions and tenant isolation. Agreements are built in each test from the synthetic one and
installed with a dependency override (the synthetic file never changes). Synthetic data."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.api.deps import get_origin_agreements
from app.core import clock
from app.core.constants import Role
from app.rules.origin.loader import AgreementCatalog
from app.rules.origin.model import Agreement
from tests.integration.conftest import Workspace, WorkspaceFactory
from tests.integration.origin.conftest import (
    API,
    SYNTHETIC,
    error_code,
    make_product,
    ok,
)
from tests.integration.origin.test_origin_worksheets_api import (
    AGREEMENTS,
    WORKSHEETS,
    audit,
    confirm,
    create,
    methanol,
    patch,
    row,
)

NOW = datetime(2026, 12, 4, 10, 0, tzinfo=UTC)


@pytest.fixture(autouse=True)
def frozen() -> Iterator[None]:
    with clock.frozen_at(NOW):
        yield


def variant(**changes: Any) -> Agreement:
    """The synthetic agreement (parties IN and EU, in force from 2020-01-01) with `changes`."""
    synthetic = SYNTHETIC.get("SYNTH-FTA")
    assert synthetic is not None
    return Agreement.model_validate({**synthetic.model_dump(), **changes})


def install(app: FastAPI, *agreements: Agreement) -> None:
    catalog = AgreementCatalog(agreements)
    app.dependency_overrides[get_origin_agreements] = lambda: catalog


def dated(**changes: Any) -> Agreement:
    """Japan joined later (2024-06-01): the trading pair is required."""
    fields: dict[str, Any] = {
        "parties": ["IN", "EU", "JP"],
        "party_entry_into_force": {"JP": "2024-06-01", "DE": "2021-01-01"},
    }
    return variant(**{**fields, **changes})


def refused(r: httpx.Response, code: str) -> dict[str, Any]:
    assert r.status_code == 422, r.text
    assert error_code(r) == code
    details: dict[str, Any] = r.json()["details"]
    return details


async def sheet_on(client: httpx.AsyncClient, ws: Workspace, **body: Any) -> dict[str, Any]:
    product_id = await make_product(client, ws)
    return ok(await create(client, ws, product_id, methanol(**body)), 201)


# ================================================================ AC4: price basis


async def test_fob_on_an_exw_only_agreement_is_422_on_create_and_update(
    app: FastAPI, client: httpx.AsyncClient, ws: Workspace
) -> None:
    install(app, variant(price_bases=["EXW"]))
    product_id = await make_product(client, ws)
    r = await create(client, ws, product_id, methanol(price_basis="FOB"), code=422)
    assert refused(r, "origin_price_basis_not_accepted")["agreement_code"] == "SYNTH-FTA"
    assert r.json()["detail"] == (
        "Synthetic test agreement measures value on the EXW price. Enter the price on that basis."
    )

    sheet = ok(await create(client, ws, product_id, methanol(price_basis="EXW")), 201)
    assert sheet["price_basis"] == "EXW"
    r = await patch(client, ws, sheet, {"price_basis": "FOB"})
    refused(r, "origin_price_basis_not_accepted")
    stored = await row(ws, sheet["id"])
    assert (stored.price_basis, stored.version) == ("EXW", 1)


async def test_confirm_of_a_worksheet_on_a_refused_basis_is_422(
    app: FastAPI, client: httpx.AsyncClient, ws: Workspace
) -> None:
    # Stored on FOB while the agreement accepted it; the agreement now measures on EXW only.
    sheet = await sheet_on(client, ws, price_basis="FOB")
    assert sheet["result_status"] == "pass"
    install(app, variant(price_bases=["EXW"]))
    r = await confirm(client, ws, sheet)
    refused(r, "origin_price_basis_not_accepted")
    stored = await row(ws, sheet["id"])
    assert (stored.confirmed_at, stored.version) == (None, 1)


# ================================================================ AC5: trading pair stored


async def test_exporting_country_defaults_to_the_workspace_country_when_a_party(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    # The workspace is in India, a party of the synthetic agreement.
    sheet = await sheet_on(client, ws)
    assert (sheet["exporting_country"], sheet["importing_country"]) == ("IN", None)
    assert (await row(ws, sheet["id"])).exporting_country == "IN"
    # Sending it explicitly as null keeps it null.
    cleared = await sheet_on(client, ws, exporting_country=None)
    assert cleared["exporting_country"] is None


async def test_exporting_country_stays_null_when_the_workspace_country_is_not_a_party(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    us = await make_workspace(country="US", currency="USD", fiscal_year_start_month=1)
    sheet = await sheet_on(client, us)
    assert (sheet["exporting_country"], sheet["importing_country"]) == (None, None)


async def test_countries_are_stored_audited_and_patchable(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    # A member state of a region party (EU) is a party country.
    sheet = await sheet_on(client, ws, importing_country="de")
    assert (sheet["exporting_country"], sheet["importing_country"]) == ("IN", "DE")
    created = (await audit(ws, sheet["id"]))[0]
    assert created.changes["exporting_country"] == {"from": None, "to": "IN"}
    assert created.changes["importing_country"] == {"from": None, "to": "DE"}

    changed = ok(await patch(client, ws, sheet, {"importing_country": "FR"}))
    assert changed["importing_country"] == "FR"
    assert (await audit(ws, sheet["id"]))[-1].changes["importing_country"] == {
        "from": "DE",
        "to": "FR",
    }

    cleared = ok(await patch(client, ws, changed, {"exporting_country": None}))
    assert (cleared["exporting_country"], cleared["importing_country"]) == (None, "FR")
    assert (await audit(ws, sheet["id"]))[-1].changes["exporting_country"] == {
        "from": "IN",
        "to": None,
    }
    read = ok(await client.get(f"{WORKSHEETS}/{sheet['id']}", headers=ws.headers()))
    assert (read["exporting_country"], read["importing_country"]) == (None, "FR")
    stored = await row(ws, sheet["id"])
    assert (stored.exporting_country, stored.importing_country) == (None, "FR")


async def test_a_country_outside_the_agreement_is_422(
    app: FastAPI, client: httpx.AsyncClient, ws: Workspace
) -> None:
    product_id = await make_product(client, ws)
    r = await create(client, ws, product_id, methanol(importing_country="US"), code=422)
    details = refused(r, "origin_country_not_party")
    assert details == {
        "code": "origin_country_not_party",
        "field": "importing_country",
        "agreement_code": "SYNTH-FTA",
    }
    assert r.json()["detail"] == "US isn't a party to Synthetic test agreement."
    r = await create(client, ws, product_id, methanol(exporting_country="CN"), code=422)
    assert refused(r, "origin_country_not_party")["field"] == "exporting_country"

    sheet = ok(await create(client, ws, product_id), 201)
    r = await patch(client, ws, sheet, {"importing_country": "US"})
    assert refused(r, "origin_country_not_party")["field"] == "importing_country"
    # Moving to an agreement the stored exporter (IN) isn't a party of.
    install(app, variant(), variant(code="SYNTH-EJ", parties=["EU", "JP"]))
    r = await patch(client, ws, sheet, {"agreement_code": "SYNTH-EJ"})
    details = refused(r, "origin_country_not_party")
    assert (details["field"], details["agreement_code"]) == ("exporting_country", "SYNTH-EJ")
    assert (await row(ws, sheet["id"])).version == 1


# ================================================================ AC6: per-party entry into force


async def test_trading_parties_required_when_dates_differ_by_party(
    app: FastAPI, client: httpx.AsyncClient, ws: Workspace
) -> None:
    install(app, dated())
    product_id = await make_product(client, ws)
    # The exporter defaults to IN; the importer is missing.
    r = await create(client, ws, product_id, methanol(), code=422)
    details = refused(r, "origin_trading_parties_required")
    assert details == {
        "code": "origin_trading_parties_required",
        "field": "importing_country",
        "agreement_code": "SYNTH-FTA",
    }
    assert "entered into force on different dates for different countries" in r.json()["detail"]
    r = await create(
        client, ws, product_id, methanol(exporting_country=None, importing_country="JP"), code=422
    )
    assert refused(r, "origin_trading_parties_required")["field"] == "exporting_country"

    sheet = ok(await create(client, ws, product_id, methanol(importing_country="JP")), 201)
    r = await patch(client, ws, sheet, {"importing_country": None})
    assert refused(r, "origin_trading_parties_required")["field"] == "importing_country"
    assert (await row(ws, sheet["id"])).importing_country == "JP"


async def test_valid_from_before_the_later_party_date_is_422_and_on_it_passes(
    app: FastAPI, client: httpx.AsyncClient, ws: Workspace
) -> None:
    install(app, dated())
    product_id = await make_product(client, ws)
    early = methanol(importing_country="JP", valid_from="2024-05-31")
    r = await create(client, ws, product_id, early, code=422)
    assert refused(r, "origin_agreement_not_in_force")["agreement_code"] == "SYNTH-FTA"
    assert r.json()["detail"].startswith("Synthetic test agreement applies from 2024-06-01.")
    # Exactly on the later party's date passes; the other party's (DE) earlier date doesn't help.
    on = ok(
        await create(
            client, ws, product_id, methanol(importing_country="JP", valid_from="2024-06-01")
        ),
        201,
    )
    assert on["valid_from"] == "2024-06-01"
    # Between two dated parties the later one counts: DE 2021-01-01 to JP 2024-06-01.
    r = await create(
        client,
        ws,
        product_id,
        methanol(exporting_country="DE", importing_country="JP", valid_from="2023-01-01"),
        code=422,
    )
    assert "2024-06-01" in r.json()["detail"]
    r = await create(
        client,
        ws,
        product_id,
        methanol(exporting_country="DE", importing_country="IN", valid_from="2020-06-01"),
        code=422,
    )
    assert "2021-01-01" in r.json()["detail"]
    # PATCH moving the start before the date is refused the same way.
    r = await patch(client, ws, on, {"valid_from": "2024-05-01"})
    refused(r, "origin_agreement_not_in_force")


async def test_a_party_not_in_force_is_422(
    app: FastAPI, client: httpx.AsyncClient, ws: Workspace
) -> None:
    install(app, dated(party_entry_into_force={"JP": "2024-06-01", "FR": None}))
    product_id = await make_product(client, ws)
    r = await create(client, ws, product_id, methanol(importing_country="FR"), code=422)
    details = refused(r, "origin_party_not_in_force")
    assert details == {
        "code": "origin_party_not_in_force",
        "country": "FR",
        "agreement_code": "SYNTH-FTA",
    }
    assert r.json()["detail"] == (
        "Synthetic test agreement isn't in force for FR. A preference can't be claimed under it"
        " for this trade."
    )


async def test_agreement_without_party_dates_keeps_countries_optional(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    product_id = await make_product(client, ws)
    sheet = ok(await create(client, ws, product_id, methanol(exporting_country=None)), 201)
    assert (sheet["exporting_country"], sheet["importing_country"]) == (None, None)
    # Only effective_from applies.
    r = await create(client, ws, product_id, methanol(valid_from="2019-12-31"), code=422)
    refused(r, "origin_agreement_not_in_force")
    assert r.json()["detail"].startswith("Synthetic test agreement applies from 2020-01-01.")
    ok(await create(client, ws, product_id, methanol(valid_from="2020-01-01")), 201)


# ================================================================ AC7: list, permission, isolation


async def test_agreements_list_the_new_fields(
    app: FastAPI, client: httpx.AsyncClient, ws: Workspace
) -> None:
    install(
        app,
        variant(),
        dated(code="SYNTH-DATED", price_bases=["EXW", "FOB"], fob_rvc_uplift_pct="5"),
        variant(code="SYNTH-EXW", price_bases=["EXW"]),
    )
    viewer = await ws.add_member(Role.VIEWER)
    r = await client.get(AGREEMENTS, headers=viewer)
    assert r.status_code == 200, r.text
    listed: list[dict[str, Any]] = r.json()
    items = {a["code"]: a for a in listed}
    plain = items["SYNTH-FTA"]
    assert (plain["price_bases"], plain["fob_rvc_uplift_pct"]) == (["EXW", "FOB"], "0")
    assert plain["party_entry_into_force"] == {}
    dated_item = items["SYNTH-DATED"]
    assert dated_item["fob_rvc_uplift_pct"] == "5"
    assert dated_item["party_entry_into_force"] == {"JP": "2024-06-01", "DE": "2021-01-01"}
    assert items["SYNTH-EXW"]["price_bases"] == ["EXW"]


async def test_viewer_cannot_set_countries(client: httpx.AsyncClient, ws: Workspace) -> None:
    sheet = await sheet_on(client, ws)
    viewer = await ws.add_member(Role.VIEWER)
    r = await patch(client, ws, sheet, {"importing_country": "DE"}, headers=viewer)
    assert r.status_code == 403
    stored = await row(ws, sheet["id"])
    assert (stored.importing_country, stored.version) == (None, 1)


async def test_another_workspace_cannot_change_the_countries(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    sheet = await sheet_on(client, ws, importing_country="DE")
    theirs = other_ws.headers()
    assert (await client.get(f"{WORKSHEETS}/{sheet['id']}", headers=theirs)).status_code == 404
    r = await patch(
        client,
        ws,
        sheet,
        {"exporting_country": None, "importing_country": "FR"},
        headers=theirs,
    )
    assert r.status_code == 404
    stored = await row(ws, sheet["id"])
    assert (stored.exporting_country, stored.importing_country, stored.version) == (
        "IN",
        "DE",
        1,
    )
    listed = await client.get(
        f"{API}/products/{sheet['product_id']}/origin-worksheets", headers=theirs
    )
    assert listed.status_code == 404
