"""#894 custom package types on product packings: a workspace's own package type (CRT-L "Large
crate", 120 x 80 x 100 cm, tare 12.5 kg) as outer and inner package type, its tare and size as
defaults on new packings, archived types, tenant isolation, permissions and the code length rule."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.masters.support import with_etag
from tests.integration.products.support import PRODUCTS, code, match, ok, ok_list, product

pytestmark = pytest.mark.asyncio

LISTS = "/api/v1/master-lists"
CRATE = {
    "code": "CRT-L",
    "name": "Large crate",
    "length_cm": "120",
    "width_cm": "80",
    "height_cm": "100",
    "tare_kg": "12.5",
}
PACKING = {
    "name": "Crate of 500 kg",
    "package_type": "crt-l",
    "quantity_per_package": "500",
    "net_weight": "500",
}


async def add_crate(client: httpx.AsyncClient, ws: Workspace, **kw: Any) -> dict[str, Any]:
    body = {**CRATE, **kw}
    return await ok(
        await client.post(f"{LISTS}/package_types", json=body, headers=ws.headers()), 201
    )


async def archive_crate(client: httpx.AsyncClient, ws: Workspace, entry: dict[str, Any]) -> None:
    r = await client.delete(
        f"{LISTS}/package_types/{entry['id']}", headers=with_etag(ws.headers(), entry["version"])
    )
    assert r.status_code == 204, r.text


async def post_packing(
    client: httpx.AsyncClient,
    ws: Workspace,
    pid: str,
    headers: dict[str, str] | None = None,
    **kw: Any,
) -> httpx.Response:
    return await client.post(
        f"{PRODUCTS}/{pid}/packings", json={**PACKING, **kw}, headers=headers or ws.headers()
    )


async def test_ac1_packing_in_custom_package_type(client: httpx.AsyncClient, ws: Workspace) -> None:
    await add_crate(client, ws)
    p = await product(client, ws)
    made = await ok(await post_packing(client, ws, p["id"]), 201)
    assert (made["package_type"], made["package_type_name"]) == ("CRT-L", "Large crate")
    listed = await ok_list(await client.get(f"{PRODUCTS}/{p['id']}/packings", headers=ws.headers()))
    assert [(x["package_type"], x["package_type_name"]) for x in listed] == [
        ("CRT-L", "Large crate")
    ]
    got = await ok(
        await client.get(f"{PRODUCTS}/{p['id']}/packings/{made['id']}", headers=ws.headers())
    )
    assert got["package_type_name"] == "Large crate"


async def test_ac1_inner_package_type_custom(client: httpx.AsyncClient, ws: Workspace) -> None:
    await add_crate(client, ws)
    p = await product(client, ws)
    made = await ok(
        await post_packing(
            client,
            ws,
            p["id"],
            name="Pallet of crates",
            package_type="PX",
            inner_package_type="crt-l",
            inner_count=4,
        ),
        201,
    )
    assert (made["package_type"], made["inner_package_type"], made["inner_count"]) == (
        "PX",
        "CRT-L",
        4,
    )
    # A standard outer type keeps its Rec 21 name and gets no custom defaults.
    assert made["package_type_name"] not in (None, "Large crate")
    assert made["tare_weight"] is None
    assert made["length"] is None


async def test_ac2_custom_type_fills_tare_and_size(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await add_crate(client, ws)
    p = await product(client, ws)
    made = await ok(await post_packing(client, ws, p["id"]), 201)
    assert {
        k: made[k]
        for k in (
            "net_weight",
            "tare_weight",
            "gross_weight",
            "weight_unit",
            "length",
            "width",
            "height",
            "dimension_unit",
            "volume_cbm",
        )
    } == {
        "net_weight": "500.0000",
        "tare_weight": "12.5000",
        "gross_weight": "512.5000",
        "weight_unit": "KGM",
        "length": "120.0000",
        "width": "80.0000",
        "height": "100.0000",
        "dimension_unit": "CMT",
        "volume_cbm": "0.960000",
    }
    # The packing's own tare (or gross) wins over the type's.
    tare = await ok(await post_packing(client, ws, p["id"], name="T", tare_weight="10"), 201)
    assert (tare["tare_weight"], tare["gross_weight"]) == ("10.0000", "510.0000")
    gross = await ok(await post_packing(client, ws, p["id"], name="G", gross_weight="515"), 201)
    assert (gross["tare_weight"], gross["gross_weight"]) == ("15.0000", "515.0000")
    # Another weight unit: no tare is filled (no conversion).
    lbr = await ok(await post_packing(client, ws, p["id"], name="L", weight_unit="LBR"), 201)
    assert (lbr["weight_unit"], lbr["tare_weight"], lbr["gross_weight"]) == ("LBR", None, None)
    # A size the packing sends wins over the type's.
    sized = await ok(
        await post_packing(client, ws, p["id"], name="S", length="10", width="10", height="10"),
        201,
    )
    assert (sized["length"], sized["dimension_unit"], sized["volume_cbm"]) == (
        "10.0000",
        "CMT",
        "0.001000",
    )
    assert sized["tare_weight"] == "12.5000"
    # Updates never auto-fill: clearing the tare keeps it cleared.
    updated = await client.patch(
        f"{PRODUCTS}/{p['id']}/packings/{made['id']}",
        json={"name": "Crate renamed"},
        headers={**ws.headers(), **match(made["version"])},
    )
    body = await ok(updated)
    assert (body["tare_weight"], body["gross_weight"]) == ("12.5000", "512.5000")


async def test_ac3_archived_type_refused_for_new_packings(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    entry = await add_crate(client, ws)
    p = await product(client, ws)
    other = await ok(await post_packing(client, ws, p["id"], name="Drum", package_type="DR"), 201)
    await archive_crate(client, ws, entry)
    r = await post_packing(client, ws, p["id"])
    assert r.status_code == 422, r.text
    assert code(r) == "package_type_unknown"
    inner = await post_packing(
        client, ws, p["id"], package_type="PX", inner_package_type="CRT-L", inner_count=2
    )
    assert inner.status_code == 422
    assert code(inner) == "package_type_unknown"
    changed = await client.patch(
        f"{PRODUCTS}/{p['id']}/packings/{other['id']}",
        json={"package_type": "CRT-L"},
        headers={**ws.headers(), **match(other["version"])},
    )
    assert changed.status_code == 422, changed.text
    assert code(changed) == "package_type_unknown"


async def test_ac3_archived_type_keeps_existing_packing(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    entry = await add_crate(client, ws)
    p = await product(client, ws)
    made = await ok(await post_packing(client, ws, p["id"]), 201)
    await archive_crate(client, ws, entry)
    r = await client.patch(
        f"{PRODUCTS}/{p['id']}/packings/{made['id']}",
        json={"name": "Crate of 500 kg (old)"},
        headers={**ws.headers(), **match(made["version"])},
    )
    body = await ok(r)
    assert (body["name"], body["package_type"], body["package_type_name"]) == (
        "Crate of 500 kg (old)",
        "CRT-L",
        "Large crate",
    )
    got = await ok(
        await client.get(f"{PRODUCTS}/{p['id']}/packings/{made['id']}", headers=ws.headers())
    )
    assert got["package_type_name"] == "Large crate"


async def test_ac4_other_tenant_cannot_use_custom_type(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    await add_crate(client, ws)
    p = await product(client, other_ws)
    r = await post_packing(client, other_ws, p["id"])
    assert r.status_code == 422, r.text
    assert code(r) == "package_type_unknown"
    # Tenant B's reads never show tenant A's names (B has its own crate, named differently).
    await add_crate(client, other_ws, name="Tenant B crate")
    made = await ok(await post_packing(client, other_ws, p["id"]), 201)
    assert made["package_type_name"] == "Tenant B crate"
    listed = await ok_list(
        await client.get(f"{PRODUCTS}/{p['id']}/packings", headers=other_ws.headers())
    )
    assert {x["package_type_name"] for x in listed} == {"Tenant B crate"}
    # And tenant A cannot see tenant B's product at all.
    hidden = await client.get(f"{PRODUCTS}/{p['id']}/packings", headers=ws.headers())
    assert hidden.status_code == 404


async def test_ac5_viewer_cannot_add_custom_type_packing(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await add_crate(client, ws)
    p = await product(client, ws)
    viewer = await ws.add_member(Role.VIEWER)
    r = await post_packing(client, ws, p["id"], headers=viewer)
    assert r.status_code == 403, r.text


async def test_ac6_package_type_code_too_long(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.post(
        f"{LISTS}/package_types", json={**CRATE, "code": "CRATE-L09"}, headers=ws.headers()
    )
    assert r.status_code == 422, r.text
    body = r.json()
    assert body["detail"] == "A package type code can be at most 8 characters."
    assert code(r) == "package_type_code_too_long"
    [err] = body["errors"]
    assert err["loc"] == ["body", "code"]
    assert err["type"] == "package_type_code_too_long"
    assert err["msg"] == "A package type code can be at most 8 characters."
    # Eight characters fit; a rename to nine is refused too.
    entry = await add_crate(client, ws, code="CRATE-L8")
    patched = await client.patch(
        f"{LISTS}/package_types/{entry['id']}",
        json={"code": "CRATE-L09"},
        headers=with_etag(ws.headers(), entry["version"]),
    )
    assert patched.status_code == 422, patched.text
    assert code(patched) == "package_type_code_too_long"
    assert patched.json()["errors"][0]["loc"] == ["body", "code"]
