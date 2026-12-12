"""#896 archive and edit guards: a custom entry that records still use answers 409 `in_use`."""

from __future__ import annotations

from typing import Any

import httpx

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.masters.support import ok, problem, with_etag
from tests.integration.products.support import PRODUCTS, drum, match, packing, product
from tests.integration.products.support import ok as pok
from tests.integration.shipments.conftest import add_line, make_shipment, transition

URL = "/api/v1/master-lists"
UNIT = {
    "code": "BAG50",
    "name": "Bag of 50 kg",
    "unit_kind": "weight",
    "base_code": "KGM",
    "factor_to_base": "50",
}
CRATE = {
    "code": "CRT-L",
    "name": "Large crate",
    "length_cm": "120.0",
    "width_cm": "80",
    "height_cm": "100",
    "tare_kg": "35.5",
}
PLACE = {
    "code": "NHAVA-CFS1",
    "name": "Nhava Sheva CFS 1",
    "country_code": "IN",
    "place_kind": "cfs",
    "nearest_port": "INNSA",
}


async def _add(
    client: httpx.AsyncClient, ws: Workspace, kind: str, body: dict[str, Any]
) -> dict[str, Any]:
    return await ok(await client.post(f"{URL}/{kind}", json=body, headers=ws.headers()), 201)


async def _delete(
    client: httpx.AsyncClient, ws: Workspace, kind: str, entry: dict[str, Any], version: int = 1
) -> httpx.Response:
    return await client.delete(
        f"{URL}/{kind}/{entry['id']}", headers=with_etag(ws.headers(), version)
    )


async def _patch(
    client: httpx.AsyncClient, ws: Workspace, kind: str, entry: dict[str, Any], body: dict[str, Any]
) -> httpx.Response:
    return await client.patch(
        f"{URL}/{kind}/{entry['id']}", json=body, headers=with_etag(ws.headers(), entry["version"])
    )


async def _use_as_master_data(client: httpx.AsyncClient, ws: Workspace) -> None:
    """BAG50 on a product's unit conversion and on a live packing (two master-data references)."""
    p = await product(client, ws)
    current = await pok(await client.get(f"{PRODUCTS}/{p['id']}/units", headers=ws.headers()))
    r = await client.put(
        f"{PRODUCTS}/{p['id']}/units",
        json={"conversions": [{"unit": "BAG50"}]},
        headers={**ws.headers(), **match(current["version"])},
    )
    assert r.status_code == 200, r.text
    await packing(client, ws, p["id"], **drum(quantity_unit="BAG50", quantity_per_package="3"))


async def test_ac1_unit_on_open_shipment_blocks_archive_until_cancelled(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    unit = await _add(client, ws, "units", UNIT)
    shp = await make_shipment(client, ws)
    await add_line(client, ws, shp["id"], quantity_unit="BAG50")
    body = problem(await _delete(client, ws, "units", unit), 409, "in_use")
    assert body["details"]["count"] == 1
    assert body["detail"] == (
        "1 open records use BAG50. Finish or change them first, then archive it."
    )
    listed = await ok(await client.get(f"{URL}/units", headers=ws.headers()))
    assert [(i["code"], i["version"]) for i in listed["items"]] == [("BAG50", 1)]
    cancelled = await transition(client, ws, shp["id"], "shipment", "cancelled", reason="test")
    assert cancelled.status_code == 200, cancelled.text
    assert (await _delete(client, ws, "units", unit)).status_code == 204


async def test_ac2_package_type_on_shipment_line_blocks_archive(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    crate = await _add(client, ws, "package_types", CRATE)
    shp = await make_shipment(client, ws)
    await add_line(client, ws, shp["id"], package_type="CRT-L")
    body = problem(await _delete(client, ws, "package_types", crate), 409, "in_use")
    assert body["details"]["count"] == 1


async def test_ac2_place_on_open_shipment_blocks_archive(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    place = await _add(client, ws, "ports", PLACE)
    await make_shipment(client, ws, place_of_receipt="NHAVA-CFS1")
    body = problem(await _delete(client, ws, "ports", place), 409, "in_use")
    assert body["details"]["count"] == 1


async def test_ac2_unused_entries_archive(client: httpx.AsyncClient, ws: Workspace) -> None:
    for kind, body in (("units", UNIT), ("package_types", CRATE), ("ports", PLACE)):
        entry = await _add(client, ws, kind, body)
        assert (await _delete(client, ws, kind, entry)).status_code == 204


async def test_ac3_master_data_does_not_block_archive(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    unit = await _add(client, ws, "units", UNIT)
    await _use_as_master_data(client, ws)
    assert (await _delete(client, ws, "units", unit)).status_code == 204


async def test_ac3_guarded_edits_refused_while_used(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    unit = await _add(client, ws, "units", UNIT)
    await _use_as_master_data(client, ws)
    body = problem(await _patch(client, ws, "units", unit, {"factor_to_base": "40"}), 409, "in_use")
    assert body["details"]["count"] == 2
    assert body["details"]["fields"] == ["factor_to_base"]
    body = problem(await _patch(client, ws, "units", unit, {"code": "BAG55"}), 409, "in_use")
    assert body["details"]["fields"] == ["code"]
    assert (await _patch(client, ws, "units", unit, {"name": "Bag (50 kg)"})).status_code == 200
    unchanged = await ok(
        await _patch(client, ws, "units", {**unit, "version": 2}, {"factor_to_base": "50"})
    )
    assert unchanged["factor_to_base"] == "50"


async def test_ac4_other_tenant_usage_never_blocks(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    mine = await _add(client, ws, "units", UNIT)
    theirs = await _add(client, other_ws, "units", UNIT)
    shp = await make_shipment(client, other_ws)
    await add_line(client, other_ws, shp["id"], quantity_unit="BAG50")
    assert (await _delete(client, other_ws, "units", theirs)).status_code == 409
    assert (await _delete(client, ws, "units", mine)).status_code == 204


async def test_ac5_permission_and_version_before_in_use(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    unit = await _add(client, ws, "units", UNIT)
    shp = await make_shipment(client, ws)
    await add_line(client, ws, shp["id"], quantity_unit="BAG50")
    viewer = await ws.add_member(Role.VIEWER)
    url = f"{URL}/units/{unit['id']}"
    assert (await client.delete(url, headers=with_etag(viewer, 1))).status_code == 403
    assert (
        await client.patch(url, json={"code": "BAG51"}, headers=with_etag(viewer, 1))
    ).status_code == 403
    assert (await client.delete(url, headers=with_etag(ws.headers(), 9))).status_code == 412
    stale = await client.patch(url, json={"code": "BAG51"}, headers=with_etag(ws.headers(), 9))
    assert stale.status_code == 412
