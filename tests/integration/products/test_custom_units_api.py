"""#47 custom units on products: a workspace's own unit (BAG50 = 50 KGM) in unit conversions and
packings; archived units, tenant isolation, permissions, and the unit-code length rule."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.masters.support import with_etag
from tests.integration.products.support import (
    PRODUCTS,
    code,
    drum,
    match,
    ok,
    product,
)

pytestmark = pytest.mark.asyncio

LISTS = "/api/v1/master-lists"
BAG50 = {
    "code": "BAG50",
    "name": "Bag of 50 kg",
    "unit_kind": "weight",
    "base_code": "KGM",
    "factor_to_base": "50",
}


async def _add_unit(client: httpx.AsyncClient, ws: Workspace, **kw: Any) -> dict[str, Any]:
    body = {**BAG50, **kw}
    return await ok(await client.post(f"{LISTS}/units", json=body, headers=ws.headers()), 201)


async def _archive(client: httpx.AsyncClient, ws: Workspace, entry: dict[str, Any]) -> None:
    r = await client.delete(
        f"{LISTS}/units/{entry['id']}", headers=with_etag(ws.headers(), entry["version"])
    )
    assert r.status_code == 204, r.text


async def _put_units(
    client: httpx.AsyncClient,
    ws: Workspace,
    pid: str,
    rows: list[dict[str, Any]],
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    current = await ok(await client.get(f"{PRODUCTS}/{pid}/units", headers=ws.headers()))
    return await client.put(
        f"{PRODUCTS}/{pid}/units",
        json={"conversions": rows},
        headers={**(headers or ws.headers()), **match(current["version"])},
    )


async def test_ac1_product_units_accept_custom_unit(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await _add_unit(client, ws)
    p = await product(client, ws)
    body = await ok(await _put_units(client, ws, p["id"], [{"unit": "bag50"}]))
    assert body["base_unit"] == "KGM"
    [row] = body["conversions"]
    assert (row["unit"], row["name"], row["kind"], row["fixed"]) == (
        "BAG50",
        "Bag of 50 kg",
        "weight",
        True,
    )
    assert row["factor"] == "50"
    again = await ok(await client.get(f"{PRODUCTS}/{p['id']}/units", headers=ws.headers()))
    assert again["conversions"][0]["name"] == "Bag of 50 kg"
    # A fixed ratio can't be retyped (as for TNE).
    wrong = await _put_units(client, ws, p["id"], [{"unit": "BAG50", "factor": "40"}])
    assert wrong.status_code == 422
    assert wrong.json()["details"]["errors"][0]["code"] == "factor_fixed"


async def test_ac1_packing_in_custom_unit(client: httpx.AsyncClient, ws: Workspace) -> None:
    await _add_unit(client, ws)
    p = await product(client, ws)
    r = await client.post(
        f"{PRODUCTS}/{p['id']}/packings",
        json=drum(quantity_unit="BAG50", quantity_per_package="3"),
        headers=ws.headers(),
    )
    made = await ok(r, 201)
    assert made["quantity_unit"] == "BAG50"


async def test_ac3_archived_unit_refused_for_new_conversions(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    entry = await _add_unit(client, ws)
    p = await product(client, ws)
    await _archive(client, ws, entry)
    r = await _put_units(client, ws, p["id"], [{"unit": "BAG50"}])
    assert r.status_code == 422
    assert code(r) == "units_invalid"
    assert r.json()["details"]["errors"][0]["code"] == "unit_unknown"


async def test_ac3_archived_unit_still_converts_existing_records(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    entry = await _add_unit(client, ws)
    p = await product(client, ws)
    packed = await ok(
        await client.post(
            f"{PRODUCTS}/{p['id']}/packings",
            json=drum(quantity_unit="BAG50", quantity_per_package="3"),
            headers=ws.headers(),
        ),
        201,
    )
    await _archive(client, ws, entry)
    # The product still reads and the packing is not stranded by a units write without BAG50.
    r = await _put_units(client, ws, p["id"], [{"unit": "TNE"}])
    assert r.status_code == 200, r.text
    assert code(r) != "unit_in_use"
    got = await client.get(f"{PRODUCTS}/{p['id']}/packings/{packed['id']}", headers=ws.headers())
    assert (await ok(got))["quantity_unit"] == "BAG50"


async def test_ac4_other_tenant_cannot_use_custom_unit(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    await _add_unit(client, ws)
    p = await product(client, other_ws)
    r = await _put_units(client, other_ws, p["id"], [{"unit": "BAG50"}])
    assert r.status_code == 422
    assert code(r) == "units_invalid"
    assert r.json()["details"]["errors"][0]["code"] == "unit_unknown"


async def test_ac5_viewer_cannot_set_custom_unit_conversion(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await _add_unit(client, ws)
    p = await product(client, ws)
    viewer = await ws.add_member(Role.VIEWER)
    r = await _put_units(client, ws, p["id"], [{"unit": "BAG50"}], headers=viewer)
    assert r.status_code == 403


async def test_ac6_unit_code_too_long(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.post(
        f"{LISTS}/units", json={**BAG50, "code": "BAGOF50KG"}, headers=ws.headers()
    )
    assert r.status_code == 422, r.text
    body = r.json()
    assert code(r) == "unit_code_too_long"
    [err] = body["errors"]
    assert err["loc"] == ["body", "code"]
    assert err["type"] == "unit_code_too_long"
    assert err["msg"] == "A unit code can be at most 8 characters."
    # Eight characters fit; a rename to a longer code is refused too.
    entry = await _add_unit(client, ws, code="BAGOF50K")
    patched = await client.patch(
        f"{LISTS}/units/{entry['id']}",
        json={"code": "BAGOF50KG"},
        headers=with_etag(ws.headers(), entry["version"]),
    )
    assert patched.status_code == 422
    assert code(patched) == "unit_code_too_long"
    # Package types keep the 16-character limit.
    nine = await client.post(
        f"{LISTS}/package_types",
        json={"code": "CRATE-L09", "name": "Large crate"},
        headers=ws.headers(),
    )
    assert nine.status_code == 201, nine.text
