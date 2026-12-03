"""Skeleton packs (#25) declare no customs declaration types of their own: a workspace in one of
those countries lists and files `_global`'s generic types, validated against its own pack."""

from __future__ import annotations

import httpx
import pytest

from tests.integration.conftest import WorkspaceFactory
from tests.integration.customs.conftest import API, code, event, make_shipment, ok, sb_date

pytestmark = pytest.mark.asyncio
URL = f"{API}/customs-declarations"
TYPES = f"{API}/customs-declaration-types"

# country: (currency, fiscal-year start month, a port of loading)
SKELETONS = {"HK": ("HKD", 4, "HKHKG"), "SG": ("SGD", 1, "SGSIN")}


def generic_export(shipment_id: str, **overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "shipment_id": shipment_id,
        "type_code": "EXPORT_DECLARATION",
        "number": "SYN-EXP-0001",
        "declaration_date": sb_date().isoformat(),
        "customs_office": "SYN-OFFICE-1",
        "currency": "USD",
        "value": "45000.50",
        "exchange_rate": "7.80",
        "lines": [
            {
                "description": "Synthetic resin, 25 kg bags",
                "tariff_code": "39073000",
                "quantity": "20000",
                "quantity_unit": "KGM",
                "value": "45000.50",
            }
        ],
    }
    body.update(overrides)
    return body


@pytest.mark.parametrize("country", sorted(SKELETONS))
async def test_a_skeleton_workspace_lists_and_files_the_generic_types(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory, country: str
) -> None:
    currency, fy_start, pol = SKELETONS[country]
    ws = await make_workspace(country=country, currency=currency, fiscal_year_start_month=fy_start)

    # The workspace's country, both directions: `_global`'s generic types in its currency.
    types = await ok(await client.get(TYPES, headers=ws.headers()))
    assert {(t["code"], t["name"], t["direction"]) for t in types} == {
        ("EXPORT_DECLARATION", "Export declaration", "export"),
        ("IMPORT_DECLARATION", "Import declaration", "import"),
    }
    assert {t["country"] for t in types} == {country}
    assert {t["base_currency"] for t in types} == {currency}
    export_only = await ok(
        await client.get(TYPES, params={"direction": "export"}, headers=ws.headers())
    )
    assert [t["code"] for t in export_only] == ["EXPORT_DECLARATION"]
    assert export_only[0]["value_basis"] == "FOB"
    assert {e["code"] for e in export_only[0]["events"]} == {"release", "exit", "amendment"}

    # Filing one: the generic schema applies, the country's own pack and currency stay.
    sid = (await make_shipment(client, ws, origin_country=country, pol=pol))["id"]
    d = await ok(await client.post(URL, json=generic_export(sid), headers=ws.headers()), 201)
    assert (d["country"], d["type_code"], d["type_name"]) == (
        country,
        "EXPORT_DECLARATION",
        "Export declaration",
    )
    assert (d["base_currency"], d["value_basis"]) == (currency, "FOB")
    assert d["lines"][0]["tariff_code"] == "39073000"

    # The schema survives a re-read and drives events.
    again = await ok(await client.get(f"{URL}/{d['id']}", headers=ws.headers()))
    assert again["type_name"] == "Export declaration"
    released = await event(client, ws, d["id"], "release", ref="SYN-REL-1")
    assert released.status_code in (200, 201), released.text


async def test_a_skeleton_workspace_refuses_another_packs_type(
    client: httpx.AsyncClient, make_workspace: WorkspaceFactory
) -> None:
    ws = await make_workspace(country="SG", currency="SGD", fiscal_year_start_month=1)
    sid = (await make_shipment(client, ws, origin_country="SG", pol="SGSIN"))["id"]
    r = await client.post(
        URL, json=generic_export(sid, type_code="SHIPPING_BILL"), headers=ws.headers()
    )
    assert r.status_code == 422, r.text
    assert code(r) == "declaration_type_unknown"
    assert r.json()["details"]["allowed"] == ["EXPORT_DECLARATION", "IMPORT_DECLARATION"]
