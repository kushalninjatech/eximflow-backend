"""Products and dangerous-goods details through the API."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.core.constants import Role
from tests.integration.conftest import Workspace

URL = "/api/v1/products"


def product(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "sku": "CHEM-ACETONE-200L",
        "name": "Acetone 99.5% (synthetic)",
        "category": "chemicals",
        "hs_code": "29141100",
        "hs_country": "IN",
        "unit": "KGM",
        "net_weight_per_unit": "160",
        "weight_unit": "KGM",
        "origin_country": "IN",
    }
    body.update(overrides)
    return body


async def create(client: httpx.AsyncClient, ws: Workspace, **overrides: Any) -> dict[str, Any]:
    r = await client.post(URL, json=product(**overrides), headers=ws.headers())
    assert r.status_code == 201, r.text
    return r.json()


async def test_create_and_get(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await create(client, ws, attributes={"grade": "industrial", "purity_pct": "99.5"})
    assert p["net_weight_per_unit"] == "160.0000"
    assert p["attributes"] == {"grade": "industrial", "purity_pct": "99.5"}
    r = await client.get(f"{URL}/{p['id']}", headers=ws.headers())
    assert r.status_code == 200
    assert r.headers["etag"] == 'W/"1"'


async def test_duplicate_sku_is_409_and_freed_after_delete(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await create(client, ws)
    r = await client.post(URL, json=product(), headers=ws.headers())
    assert r.status_code == 409
    assert r.json()["details"] == {"sku": "CHEM-ACETONE-200L"}
    await client.delete(f"{URL}/{p['id']}", headers={**ws.headers(), "If-Match": 'W/"1"'})
    assert (await client.post(URL, json=product(), headers=ws.headers())).status_code == 201


async def test_same_sku_in_two_tenants_is_fine(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    await create(client, ws)
    assert (await client.post(URL, json=product(), headers=other_ws.headers())).status_code == 201


@pytest.mark.parametrize(
    "overrides",
    [
        {"sku": "has space"},
        {"hs_code": "29.14"},
        {"unit": "kilograms"},
        {"net_weight_per_unit": "-1"},
        {"net_weight_per_unit": "10", "weight_unit": None},
        {"category": "weapons"},
        {"net_weight_per_unit": 1.5},
    ],
)
async def test_validation(
    client: httpx.AsyncClient, ws: Workspace, overrides: dict[str, Any]
) -> None:
    assert (
        await client.post(URL, json=product(**overrides), headers=ws.headers())
    ).status_code == 422


async def test_search_and_filters(client: httpx.AsyncClient, ws: Workspace) -> None:
    await create(client, ws)
    await create(
        client,
        ws,
        sku="SPICE-CUMIN-25",
        name="Cumin seeds (synthetic)",
        category="agri",
        hs_code="09093129",
    )
    await create(
        client,
        ws,
        sku="TEX-YARN-30",
        name="Combed cotton yarn Ne 30/1",
        category="textiles",
        hs_code="52052300",
    )
    h = ws.headers()

    def skus(resp: httpx.Response) -> set[str]:
        return {p["sku"] for p in resp.json()["items"]}

    assert skus(await client.get(URL, params={"category": "agri"}, headers=h)) == {"SPICE-CUMIN-25"}
    assert skus(await client.get(URL, params={"q": "5205"}, headers=h)) == {"TEX-YARN-30"}
    assert skus(await client.get(URL, params={"q": "cumin"}, headers=h)) == {"SPICE-CUMIN-25"}
    assert skus(await client.get(URL, params={"q": "SPICE-"}, headers=h)) == {"SPICE-CUMIN-25"}


async def test_update_sku_conflict_and_versioning(client: httpx.AsyncClient, ws: Workspace) -> None:
    a = await create(client, ws)
    await create(client, ws, sku="OTHER-1", name="Other")
    h = {**ws.headers(), "If-Match": 'W/"1"'}
    assert (
        await client.patch(f"{URL}/{a['id']}", json={"sku": "OTHER-1"}, headers=h)
    ).status_code == 409
    r = await client.patch(f"{URL}/{a['id']}", json={"name": "Acetone tech grade"}, headers=h)
    assert r.status_code == 200
    assert r.json()["version"] == 2
    assert (
        await client.patch(f"{URL}/{a['id']}", json={"name": "again"}, headers=h)
    ).status_code == 412


async def test_dangerous_goods_lifecycle(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await create(client, ws)
    h = ws.headers()
    assert (await client.get(f"{URL}/{p['id']}/dangerous-goods", headers=h)).status_code == 404
    dg = {
        "un_number": "1090",
        "proper_shipping_name": "ACETONE",
        "imdg_class": "3",
        "packing_group": "II",
        "flash_point_c": "-20",
        "ems": "F-E, S-D",
    }
    r = await client.put(f"{URL}/{p['id']}/dangerous-goods", json=dg, headers=h)
    assert r.status_code == 200, r.text
    assert r.json()["un_number"] == "1090"
    refreshed = (await client.get(f"{URL}/{p['id']}", headers=h)).json()
    assert refreshed["is_dg"] is True
    assert refreshed["version"] == 2

    r = await client.put(
        f"{URL}/{p['id']}/dangerous-goods", json={**dg, "packing_group": "III"}, headers=h
    )
    assert r.json()["packing_group"] == "III"

    r = await client.patch(
        f"{URL}/{p['id']}", json={"is_dg": False}, headers={**h, "If-Match": 'W/"2"'}
    )
    assert r.status_code == 200
    assert (await client.get(f"{URL}/{p['id']}/dangerous-goods", headers=h)).status_code == 404
    dg_only = (await client.get(URL, params={"is_dg": True}, headers=h)).json()["items"]
    assert dg_only == []


@pytest.mark.parametrize(
    "overrides",
    [
        {"un_number": "109"},
        {"imdg_class": "10"},
        {"packing_group": "IV"},
        {"subsidiary_risks": ["6.1", "8", "9", "4.1"]},
    ],
)
async def test_dangerous_goods_validation(
    client: httpx.AsyncClient, ws: Workspace, overrides: dict[str, Any]
) -> None:
    p = await create(client, ws)
    dg = {"un_number": "1090", "proper_shipping_name": "ACETONE", "imdg_class": "3", **overrides}
    assert (
        await client.put(f"{URL}/{p['id']}/dangerous-goods", json=dg, headers=ws.headers())
    ).status_code == 422


async def test_tenant_isolation_and_permissions(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    p = await create(client, ws)
    assert (await client.get(f"{URL}/{p['id']}", headers=other_ws.headers())).status_code == 404
    assert (
        await client.put(
            f"{URL}/{p['id']}/dangerous-goods",
            json={"un_number": "1090", "proper_shipping_name": "A", "imdg_class": "3"},
            headers=other_ws.headers(),
        )
    ).status_code == 404
    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.get(f"{URL}/{p['id']}", headers=viewer)).status_code == 200
    assert (await client.post(URL, json=product(sku="V-1"), headers=viewer)).status_code == 403
