"""Unit conversions and packing configurations (PRD-03c, PRD-04, ADR 0082), and the packing-plan
seam the packing-list builder calls."""

from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Any

import httpx
import pytest

from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.repositories.activity import AuditRepository, EventRepository
from app.repositories.product import ProductRepository
from app.repositories.product_catalog import (
    CatalogReferenceRepository,
    ProductClassificationRepository,
    ProductPackingRepository,
    ProductUnitRepository,
)
from app.services.product_catalog_service import CatalogRepositories, ProductCatalogService
from tests.integration.conftest import Workspace
from tests.integration.products.support import (
    LISTS,
    PRODUCTS,
    code,
    drum,
    line,
    match,
    ok,
    ok_list,
    packing,
    price_list,
    product,
    save_lines,
)

pytestmark = pytest.mark.asyncio


async def _units(
    client: httpx.AsyncClient, ws: Workspace, pid: str, rows: list[dict[str, Any]]
) -> httpx.Response:
    current = await ok(await client.get(f"{PRODUCTS}/{pid}/units", headers=ws.headers()))
    return await client.put(
        f"{PRODUCTS}/{pid}/units",
        json={"conversions": rows},
        headers={**ws.headers(), **match(current["version"])},
    )


# ---------------------------------------------------------------- units


async def test_units_fill_fixed_factors_and_bump_the_product_version(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(client, ws)
    empty = await ok(await client.get(f"{PRODUCTS}/{p['id']}/units", headers=ws.headers()))
    assert (empty["base_unit"], empty["base_unit_name"], empty["conversions"]) == (
        "KGM",
        "kilogram",
        [],
    )
    r = await _units(client, ws, p["id"], [{"unit": "TNE"}, {"unit": "XBG", "factor": "25"}])
    body = await ok(r)
    assert r.headers["etag"] == f'W/"{body["version"]}"'
    assert [(c["unit"], c["factor"], c["fixed"]) for c in body["conversions"]] == [
        ("TNE", "1000", True),
        ("XBG", "25", False),
    ]
    assert body["version"] == 2
    product_now = await ok(await client.get(f"{PRODUCTS}/{p['id']}", headers=ws.headers()))
    assert product_now["version"] == 2


@pytest.mark.parametrize(
    ("rows", "error"),
    [
        ([{"unit": "TNE", "factor": "999"}], "factor_fixed"),
        ([{"unit": "KGM", "factor": "1"}], "unit_is_base"),
        ([{"unit": "XBG"}], "factor_required"),
        ([{"unit": "XBG", "factor": "25"}, {"unit": "XBG", "factor": "50"}], "unit_duplicate"),
        ([{"unit": "QQQ", "factor": "1"}], "unit_unknown"),
    ],
)
async def test_bad_conversions_are_422_with_each_problem(
    client: httpx.AsyncClient, ws: Workspace, rows: list[dict[str, Any]], error: str
) -> None:
    p = await product(client, ws)
    r = await _units(client, ws, p["id"], rows)
    assert (r.status_code, code(r)) == (422, "units_invalid")
    assert [e["code"] for e in r.json()["details"]["errors"]] == [error]


async def test_units_need_the_product_if_match(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await product(client, ws)
    url = f"{PRODUCTS}/{p['id']}/units"
    body = {"conversions": [{"unit": "XBG", "factor": "25"}]}
    assert (await client.put(url, json=body, headers=ws.headers())).status_code == 428
    r = await client.put(url, json=body, headers={**ws.headers(), **match(7)})
    assert r.status_code == 412


async def test_removing_a_conversion_a_packing_counts_in_is_409(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(client, ws)
    await ok(await _units(client, ws, p["id"], [{"unit": "XBG", "factor": "25"}]))
    await packing(
        client,
        ws,
        p["id"],
        name="25 kg bag",
        package_type="BG",
        quantity_per_package="1",
        quantity_unit="XBG",
    )
    r = await _units(client, ws, p["id"], [])
    assert (r.status_code, code(r)) == (409, "unit_in_use")


# ---------------------------------------------------------------- packings


async def test_packing_derives_gross_and_volume_and_becomes_default(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(client, ws)
    first = await packing(client, ws, p["id"])
    assert (first["gross_weight"], first["weight_unit"], first["volume_cbm"]) == (
        "180.0000",
        "KGM",
        "0.319580",
    )
    assert (first["quantity_unit"], first["dimension_unit"], first["is_default"]) == (
        "KGM",
        "CMT",
        True,
    )
    assert first["package_type_name"] == "Drum"
    assert first["container_fill"] == [{"container_type": "22G1", "packages": 80}]
    second = await packing(
        client, ws, p["id"], name="IBC", package_type="WA", quantity_per_package="1000",
        net_weight="1000", tare_weight=None, gross_weight="1060", is_default=True,
    )  # fmt: skip
    assert (second["tare_weight"], second["is_default"]) == ("60.0000", True)
    listed = await ok_list(await client.get(f"{PRODUCTS}/{p['id']}/packings", headers=ws.headers()))
    assert [(x["name"], x["is_default"]) for x in listed] == [("IBC", True), ("200 L drum", False)]


async def test_packing_update_rederives_and_checks_version(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(client, ws)
    d = await packing(client, ws, p["id"])
    url = f"{PRODUCTS}/{p['id']}/packings/{d['id']}"
    h = ws.headers()
    assert (await client.patch(url, json={"tare_weight": "22"}, headers=h)).status_code == 428
    r = await client.patch(url, json={"tare_weight": "22"}, headers={**h, **match(5)})
    assert r.status_code == 412
    updated = await ok(
        await client.patch(url, json={"tare_weight": "22"}, headers={**h, **match(1)})
    )
    assert (updated["net_weight"], updated["gross_weight"], updated["version"]) == (
        "160.0000",
        "182.0000",
        2,
    )
    updated = await ok(
        await client.patch(
            url, json={"length": "60", "dimension_unit": "CMT"}, headers={**h, **match(2)}
        )
    )
    assert updated["volume_cbm"] == "0.330600"
    r = await client.patch(
        url, json={"net_weight": "100", "tare_weight": "20", "gross_weight": "150"},
        headers={**h, **match(3)},
    )  # fmt: skip
    assert (r.status_code, code(r)) == (422, "weights_disagree")
    got = await ok(await client.get(url, headers=h))
    assert got["version"] == 3


@pytest.mark.parametrize(
    ("overrides", "error"),
    [
        ({"package_type": "0Z"}, "package_type_unknown"),
        ({"quantity_unit": "C62"}, "quantity_unit_not_convertible"),
        ({"weight_unit": "MTR"}, "weight_unit_invalid"),
        ({"dimension_unit": "KGM"}, "dimension_unit_invalid"),
        ({"height": None}, "dimensions_incomplete"),
        ({"container_fill": [{"container_type": "99Z9", "packages": 3}]}, "container_type_unknown"),
        (
            {"container_fill": [{"container_type": "22G1", "packages": 3}] * 2},
            "container_type_duplicate",
        ),
        ({"gross_weight": "150"}, "weights_disagree"),
        ({"inner_package_type": "BX"}, "inner_incomplete"),
    ],
)
async def test_packing_validation(
    client: httpx.AsyncClient, ws: Workspace, overrides: dict[str, Any], error: str
) -> None:
    p = await product(client, ws)
    r = await client.post(
        f"{PRODUCTS}/{p['id']}/packings", json=drum(**overrides), headers=ws.headers()
    )
    assert (r.status_code, code(r)) == (422, error), r.text


async def test_packing_create_is_idempotent(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await product(client, ws)
    h = {**ws.headers(), "Idempotency-Key": f"pk-{uuid.uuid4().hex}"}
    a = await ok(await client.post(f"{PRODUCTS}/{p['id']}/packings", json=drum(), headers=h), 201)
    b = await ok(await client.post(f"{PRODUCTS}/{p['id']}/packings", json=drum(), headers=h), 201)
    assert a["id"] == b["id"]
    listed = await ok_list(await client.get(f"{PRODUCTS}/{p['id']}/packings", headers=ws.headers()))
    assert len(listed) == 1


async def test_archive_packing_blocked_by_live_price_lists_then_allowed(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(client, ws)
    d = await packing(client, ws, p["id"])
    pl = await price_list(client, ws)
    await save_lines(client, ws, pl, [line(p["id"], packing_id=d["id"])])
    url = f"{PRODUCTS}/{p['id']}/packings/{d['id']}"
    h = ws.headers()
    r = await client.delete(url, headers={**h, **match(1)})
    assert (r.status_code, code(r)) == (409, "has_dependents")
    (dep,) = r.json()["details"]["dependents"]
    assert (dep["subject_type"], dep["refs"]) == ("price_list", [pl["ref"]])
    detail = await ok(await client.get(f"{LISTS}/{pl['id']}", headers=h))
    await ok(
        await client.delete(f"{LISTS}/{pl['id']}", headers={**h, **match(detail["version"])}), 204
    )
    await ok(await client.delete(url, headers={**h, **match(1)}), 204)
    assert await ok_list(await client.get(f"{PRODUCTS}/{p['id']}/packings", headers=h)) == []
    archived = await ok(await client.get(url, headers=h))
    assert (archived["archived_at"] is not None, archived["is_default"]) == (True, False)
    r = await client.patch(url, json={"name": "x"}, headers={**h, **match(archived["version"])})
    assert (r.status_code, code(r)) == (409, "subject_archived")
    shown = await ok_list(
        await client.get(
            f"{PRODUCTS}/{p['id']}/packings", params={"include_archived": "true"}, headers=h
        )
    )
    assert len(shown) == 1
    sales = await ws.add_member(Role.SALES)
    r = await client.get(
        f"{PRODUCTS}/{p['id']}/packings", params={"include_archived": "true"}, headers=sales
    )
    assert r.status_code == 403


async def test_packings_are_per_product_and_per_workspace(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    p = await product(client, ws)
    q = await product(client, ws)
    d = await packing(client, ws, p["id"])
    assert (
        await client.get(f"{PRODUCTS}/{q['id']}/packings/{d['id']}", headers=ws.headers())
    ).status_code == 404
    r = await client.get(f"{PRODUCTS}/{p['id']}/packings/{d['id']}", headers=other_ws.headers())
    assert r.status_code == 404
    viewer = await ws.add_member(Role.VIEWER)
    assert (
        await client.post(f"{PRODUCTS}/{p['id']}/packings", json=drum(), headers=viewer)
    ).status_code == 403


# ---------------------------------------------------------------- packing plan (seam)


def _service(ws: Workspace, session: Any) -> ProductCatalogService:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    return ProductCatalogService(
        ctx,
        ProductRepository(session),
        CatalogRepositories(
            classifications=ProductClassificationRepository(session),
            units=ProductUnitRepository(session),
            packings=ProductPackingRepository(session),
            reference=CatalogReferenceRepository(session),
        ),
        AuditRepository(session),
        EventRepository(session),
    )


async def test_plan_packing_converts_units_and_counts_packages(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await product(client, ws)
    await ok(await _units(client, ws, p["id"], [{"unit": "TNE"}]))
    d = await packing(client, ws, p["id"])
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        plan = await _service(ws, s).plan_packing(
            uuid.UUID(p["id"]), uuid.UUID(d["id"]), Decimal(1), "TNE"
        )
    assert (plan.quantity, plan.unit, plan.packages, plan.full_packages) == (
        Decimal(1000),
        "KGM",
        7,
        6,
    )
    assert (plan.last_package_quantity, plan.gross_weight, plan.pallets) == (
        Decimal(40),
        Decimal(1140),
        2,
    )
    assert plan.containers == {"22G1": 1}
    async with tenant_session(ctx, ws.sessions) as s:
        with pytest.raises(Exception, match="convert"):
            await _service(ws, s).plan_packing(
                uuid.UUID(p["id"]), uuid.UUID(d["id"]), Decimal(1), "C62"
            )
