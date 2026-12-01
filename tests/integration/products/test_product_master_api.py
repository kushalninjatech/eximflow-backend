"""Product master fields (PRD-03a), the board (PRD-01), images as files and duplicate-as-variant
(PRD-03), over HTTP on the real database (ADR 0082)."""

from __future__ import annotations

import uuid

import httpx
import pytest

from app.core.constants import Role
from tests.access_support import png
from tests.integration.conftest import Workspace
from tests.integration.products.support import (
    API,
    PRODUCTS,
    code,
    match,
    ok,
    ok_list,
    packing,
    product,
)
from tests.synthetic_documents import pdf

pytestmark = pytest.mark.asyncio


async def test_new_fields_round_trip_and_cas_is_normalised(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(
        client,
        ws,
        customs_description="Acetone, for industrial use",
        technical_name="Propan-2-one",
        cas_number="CAS 67641",
        grade="Industrial 99.5%",
    )
    assert p["cas_number"] == "67-64-1"
    assert (p["customs_description"], p["technical_name"], p["grade"]) == (
        "Acetone, for industrial use",
        "Propan-2-one",
        "Industrial 99.5%",
    )
    assert p["variant_of_id"] is None
    got = await ok(await client.get(f"{PRODUCTS}/{p['id']}", headers=ws.headers()))
    assert got["cas_number"] == "67-64-1"
    assert got["images"] == []
    r = await client.patch(
        f"{PRODUCTS}/{p['id']}",
        json={"cas_number": "108-88-3", "grade": None},
        headers={**ws.headers(), **match(1)},
    )
    assert (await ok(r))["cas_number"] == "108-88-3"
    history = await ok(
        await client.get(
            f"{API}/audit",
            params={"subject_type": "product", "subject_id": p["id"]},
            headers=ws.headers(),
        )
    )
    fields = {d["field"] for e in history["items"] for d in e.get("diffs", [])}
    assert {"cas_number", "grade"} <= fields


@pytest.mark.parametrize("cas", ["67-64-2", "67-6-41", "acetone"])
async def test_bad_cas_numbers_are_422(client: httpx.AsyncClient, ws: Workspace, cas: str) -> None:
    r = await client.post(
        PRODUCTS,
        json={"sku": f"X-{uuid.uuid4().hex[:6]}", "name": "x", "unit": "KGM", "cas_number": cas},
        headers=ws.headers(),
    )
    assert r.status_code == 422, r.text


async def test_board_by_category_hs_chapter_dg_and_origin(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await product(client, ws, name="Acetone A")
    await product(client, ws, name="Toluene", hs_code="29023000")
    await product(
        client, ws, name="Cumin", category="agri", hs_code="09093129", origin_country="IN"
    )
    await product(
        client, ws, name="Loose item", category="other", hs_code=None, origin_country=None
    )
    h = ws.headers()
    board = await ok(await client.get(PRODUCTS, params={"group_by": "category"}, headers=h))
    groups = {g["key"]: g for g in board["groups"]}
    assert groups["chemicals"]["count"] == 2
    assert [i["name"] for i in groups["chemicals"]["items"]] == ["Acetone A", "Toluene"]
    board = await ok(await client.get(PRODUCTS, params={"group_by": "hs_chapter"}, headers=h))
    groups = {g["key"]: g for g in board["groups"]}
    assert (groups["29"]["count"], groups["09"]["count"], groups["none"]["count"]) == (2, 1, 1)
    assert groups["none"]["label"] == "Not set"
    assert groups["29"]["label"] == "Chapter 29"
    board = await ok(
        await client.get(PRODUCTS, params={"group_by": "dg", "show_empty": "true"}, headers=h)
    )
    groups = {g["key"]: g for g in board["groups"]}
    assert (groups["not_dg"]["count"], groups["dg"]["count"]) == (4, 0)
    board = await ok(await client.get(PRODUCTS, params={"group_by": "origin_country"}, headers=h))
    assert {g["key"] for g in board["groups"]} == {"IN", "none"}
    # The plain list filters the same way a group does.
    page = await ok(await client.get(PRODUCTS, params={"hs_chapter": "none"}, headers=h))
    assert [i["name"] for i in page["items"]] == ["Loose item"]
    page = await ok(await client.get(PRODUCTS, params={"origin_country": "in"}, headers=h))
    assert len(page["items"]) == 3


async def test_board_group_cursor_continues_on_the_list(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    for n in range(22):
        await product(client, ws, name=f"Chem {n:02d}")
    h = ws.headers()
    board = await ok(await client.get(PRODUCTS, params={"group_by": "category"}, headers=h))
    (group,) = board["groups"]
    assert (group["count"], len(group["items"])) == (22, 20)
    rest = await ok(
        await client.get(
            PRODUCTS,
            params={"category": "chemicals", "cursor": group["next_cursor"]},
            headers=h,
        )
    )
    assert [i["name"] for i in rest["items"]] == ["Chem 20", "Chem 21"]
    r = await client.get(
        PRODUCTS, params={"group_by": "category", "cursor": group["next_cursor"]}, headers=h
    )
    assert r.status_code == 400


async def test_board_of_archived_needs_admin(client: httpx.AsyncClient, ws: Workspace) -> None:
    sales = await ws.add_member(Role.SALES)
    r = await client.get(
        PRODUCTS, params={"group_by": "category", "include_archived": "true"}, headers=sales
    )
    assert r.status_code == 403


async def test_images_are_image_files_on_the_product(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(client, ws)
    h = ws.headers()
    for name, data, mime in (
        ("front.png", png(), "image/png"),
        ("sds.pdf", pdf([["Safety data sheet (synthetic)"]]), "application/pdf"),
    ):
        r = await client.post(
            f"{API}/files",
            files={"file": (name, data, mime)},
            data={"subject_type": "product", "subject_id": p["id"], "label": "photo"},
            headers=h,
        )
        assert r.status_code == 201, r.text
    detail = await ok(await client.get(f"{PRODUCTS}/{p['id']}", headers=h))
    assert [i["original_filename"] for i in detail["images"]] == ["front.png"]
    image = detail["images"][0]
    assert (image["mime_type"], image["label"]) == ("image/png", "photo")
    # Removing the file link removes the image.
    r = await client.delete(f"{API}/file-links/{image['file_link_id']}", headers=h)
    assert r.status_code in (200, 204), r.text
    detail = await ok(await client.get(f"{PRODUCTS}/{p['id']}", headers=h))
    assert detail["images"] == []


async def test_duplicate_copies_master_data_dg_codes_units_and_packings(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    h = ws.headers()
    p = await product(client, ws, cas_number="67-64-1", grade="Tech", attributes={"purity": "99"})
    await ok(
        await client.put(
            f"{PRODUCTS}/{p['id']}/dangerous-goods",
            json={"un_number": "1090", "proper_shipping_name": "ACETONE", "imdg_class": "3"},
            headers=h,
        )
    )
    await ok(
        await client.put(
            f"{PRODUCTS}/{p['id']}/classifications/IN",
            json={"export_code": "2914.11.00"},
            headers=h,
        ),
        201,
    )
    current = await ok(await client.get(f"{PRODUCTS}/{p['id']}", headers=h))
    await ok(
        await client.put(
            f"{PRODUCTS}/{p['id']}/units",
            json={"conversions": [{"unit": "XDR", "factor": "160"}]},
            headers={**h, **match(current["version"])},
        )
    )
    await packing(client, ws, p["id"])
    archived = await packing(client, ws, p["id"], name="IBC 1000 L", package_type="WA")
    await ok(
        await client.delete(
            f"{PRODUCTS}/{p['id']}/packings/{archived['id']}",
            headers={**h, **match(archived["version"])},
        ),
        204,
    )
    sku = f"ACE-V-{uuid.uuid4().hex[:4]}"
    r = await client.post(
        f"{PRODUCTS}/{p['id']}/duplicate",
        json={"sku": sku, "name": "Acetone 99.8% (synthetic)"},
        headers={**h, "Idempotency-Key": f"dup-{sku}"},
    )
    variant = await ok(r, 201)
    assert r.headers["location"].endswith(variant["id"])
    assert (variant["sku"], variant["variant_of_id"], variant["is_dg"]) == (sku, p["id"], True)
    assert (variant["cas_number"], variant["grade"], variant["attributes"]) == (
        "67-64-1",
        "Tech",
        {"purity": "99"},
    )
    vid = variant["id"]
    dg = await ok(await client.get(f"{PRODUCTS}/{vid}/dangerous-goods", headers=h))
    assert dg["un_number"] == "1090"
    codes = await ok_list(await client.get(f"{PRODUCTS}/{vid}/classifications", headers=h))
    assert [c["export_tariff"]["code"] for c in codes] == ["29141100"]
    units = await ok(await client.get(f"{PRODUCTS}/{vid}/units", headers=h))
    assert [(u["unit"], u["factor"]) for u in units["conversions"]] == [("XDR", "160")]
    packings = await ok_list(await client.get(f"{PRODUCTS}/{vid}/packings", headers=h))
    assert [(x["name"], x["is_default"]) for x in packings] == [("200 L drum", True)]
    # Idempotent replay returns the same variant; a reused SKU is a conflict.
    again = await client.post(
        f"{PRODUCTS}/{p['id']}/duplicate",
        json={"sku": sku, "name": "Acetone 99.8% (synthetic)"},
        headers={**h, "Idempotency-Key": f"dup-{sku}"},
    )
    assert (await ok(again, 201))["id"] == vid
    r = await client.post(f"{PRODUCTS}/{p['id']}/duplicate", json={"sku": sku}, headers=h)
    assert r.status_code == 409


async def test_duplicate_permissions_and_missing_product(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    p = await product(client, ws)
    viewer = await ws.add_member(Role.VIEWER)
    r = await client.post(f"{PRODUCTS}/{p['id']}/duplicate", json={"sku": "V-1"}, headers=viewer)
    assert r.status_code == 403
    r = await client.post(
        f"{PRODUCTS}/{p['id']}/duplicate", json={"sku": "V-1"}, headers=other_ws.headers()
    )
    assert r.status_code == 404
    r = await client.post(
        f"{PRODUCTS}/{p['id']}/duplicate", json={"sku": "has space"}, headers=ws.headers()
    )
    assert r.status_code == 422


async def test_archived_product_can_be_duplicated_but_not_changed(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(client, ws)
    h = ws.headers()
    await ok(await client.delete(f"{PRODUCTS}/{p['id']}", headers={**h, **match(1)}), 204)
    r = await client.put(
        f"{PRODUCTS}/{p['id']}/classifications/IN", json={"export_code": "29141100"}, headers=h
    )
    assert (r.status_code, code(r)) == (409, "subject_archived")
    variant = await ok(
        await client.post(f"{PRODUCTS}/{p['id']}/duplicate", json={"sku": "REVIVED-1"}, headers=h),
        201,
    )
    assert variant["archived_at"] is None
