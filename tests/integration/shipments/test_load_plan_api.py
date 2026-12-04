"""The container load plan endpoint (SHP-03e, ADR 0356) on the real test database."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
from sqlalchemy import text

from app.core.constants import Role
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.execution.conftest import booked, call, container
from tests.integration.platform_access.support import assign, create_role, member_id
from tests.integration.shipments.conftest import URL, add_line, make_shipment
from tests.integration.shipments.helpers import system_ctx

NUM_A, NUM_B = "CSQU3054383", "MSKU1234565"


def package_row(
    line_id: str,
    container_id: str | None,
    start: int,
    count: int,
    *,
    gross: str | None = "1000",
    dims: tuple[str, str, str] | None = ("100", "100", "120"),
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "shipment_line_id": line_id,
        "container_id": container_id,
        "package_from": start,
        "package_to": start + count - 1,
        "package_type": "PX",
    }
    if gross is not None:
        row |= {"gross_weight_per_package": gross, "weight_unit": "KGM"}
    if dims is not None:
        row |= dict(zip(("length", "width", "height"), dims, strict=True)) | {
            "dimension_unit": "CMT"
        }
    return row


async def save(
    client: httpx.AsyncClient, ws: Workspace, sid: str, packages: list[dict[str, Any]]
) -> None:
    await call(client, ws, "PUT", f"{URL}/{sid}/packing-list", {"packages": packages})


async def load_plan(client: httpx.AsyncClient, ws: Workspace, sid: str) -> dict[str, Any]:
    data: dict[str, Any] = await call(client, ws, "GET", f"{URL}/{sid}/load-plan")
    return data


async def test_ac1_sums_and_utilisation(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await booked(client, ws)
    sid, line = w["id"], w["line"]
    box = await container(client, ws, sid, NUM_A)
    await save(client, ws, sid, [package_row(line["id"], box["id"], 1, 20)])

    plan = await load_plan(client, ws, sid)
    assert plan["shipment_id"] == sid
    assert plan["packing_list_id"]
    assert plan["unassigned_packages"] == 0
    assert plan["warnings"] == []
    assert plan["generated_at"]
    [c] = plan["containers"]
    assert (c["container_id"], c["container_number"], c["size_type"]) == (box["id"], NUM_A, "22G1")
    assert c["capacity_source"] == "typical"
    assert (c["max_payload_kg"], c["internal_volume_cbm"]) == ("28300.00", "33.200")
    assert (c["packages"], c["gross_weight_kg"], c["volume_cbm"]) == (20, "20000.00", "24.000")
    assert (c["payload_utilisation_pct"], c["volume_utilisation_pct"]) == ("70.7", "72.3")
    assert c["warnings"] == []
    [row] = c["lines"]
    assert row == {
        "line_id": line["id"],
        "line_no": 1,
        "description": line["description"],
        "packages": 20,
        "gross_weight_kg": "20000.00",
        "volume_cbm": "24.000",
        "imdg_class": None,
    }


async def test_a_shipment_without_a_packing_list_shows_empty_containers(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await booked(client, ws)
    sid = w["id"]
    box = await container(client, ws, sid, NUM_A, size_type="22T0")
    plan = await load_plan(client, ws, sid)
    assert plan["packing_list_id"] is None
    [c] = plan["containers"]
    assert c["container_id"] == box["id"]
    assert (c["packages"], c["gross_weight_kg"]) == (0, "0.00")
    # A type with no published capacity: no figures, no utilisation, never a guess.
    assert (c["capacity_source"], c["max_payload_kg"], c["payload_utilisation_pct"]) == (
        None,
        None,
        None,
    )
    assert plan["unassigned_packages"] == 0


async def test_ac2_payload_warnings_and_missing_dims(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await booked(client, ws)
    sid, line = w["id"], w["line"]
    over = await container(client, ws, sid, NUM_A)
    near = await container(client, ws, sid, NUM_B)
    await save(
        client,
        ws,
        sid,
        [
            package_row(line["id"], over["id"], 1, 30),  # 30 000 kg of 28 300
            package_row(line["id"], near["id"], 31, 27, gross="1000", dims=None),  # 95.4 %
        ],
    )
    plan = await load_plan(client, ws, sid)
    by_id = {c["container_id"]: c for c in plan["containers"]}
    assert set(by_id[over["id"]]["warnings"]) == {"over_payload", "over_volume"}
    assert by_id[over["id"]]["payload_utilisation_pct"] == "106.0"
    assert set(by_id[near["id"]]["warnings"]) == {"near_payload", "missing_dimensions"}
    assert by_id[near["id"]]["volume_cbm"] is None
    assert by_id[near["id"]]["volume_utilisation_pct"] is None
    assert by_id[near["id"]]["lines"][0]["volume_cbm"] is None
    assert by_id[near["id"]]["gross_weight_kg"] == "27000.00"
    assert {(x["code"], x["container_id"]) for x in plan["warnings"]} == {
        ("over_payload", over["id"]),
        ("over_volume", over["id"]),
        ("near_payload", near["id"]),
        ("missing_dimensions", near["id"]),
    }


async def dg_product(client: httpx.AsyncClient, ws: Workspace, imdg_class: str) -> str:
    tag = uuid.uuid4().hex[:6]
    r = await client.post(
        "/api/v1/products",
        json={"sku": f"DG-{tag}", "name": f"DG {imdg_class} {tag}", "unit": "KGM"},
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    pid = str(r.json()["id"])
    dg = {"un_number": "1090", "proper_shipping_name": "SYNTHETIC", "imdg_class": imdg_class}
    r = await client.put(f"/api/v1/products/{pid}/dangerous-goods", json=dg, headers=ws.headers())
    assert r.status_code == 200, r.text
    return pid


async def test_ac3_unassigned_and_dg_mixed(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await make_shipment(client, ws)
    sid = s["id"]
    flammable = await add_line(client, ws, sid, product_id=await dg_product(client, ws, "3"))
    corrosive = await add_line(client, ws, sid, product_id=await dg_product(client, ws, "8"))
    box = await container(client, ws, sid, NUM_A)
    await save(
        client,
        ws,
        sid,
        [
            package_row(flammable["id"], box["id"], 1, 5, gross="100"),
            package_row(corrosive["id"], box["id"], 6, 5, gross="100"),
            package_row(corrosive["id"], None, 11, 4, gross="100"),
        ],
    )
    plan = await load_plan(client, ws, sid)
    assert plan["unassigned_packages"] == 4
    [c] = plan["containers"]
    assert c["warnings"] == ["dg_mixed_classes"]
    assert {x["line_no"]: x["imdg_class"] for x in c["lines"]} == {1: "3", 2: "8"}
    shipment_level = [x for x in plan["warnings"] if x["container_id"] is None]
    assert shipment_level == [
        {
            "code": "unassigned_packages",
            "container_id": None,
            "detail": "4 packages not in a container",
        }
    ]
    assert any(
        x["code"] == "dg_mixed_classes" and x["container_id"] == box["id"] for x in plan["warnings"]
    )


async def test_ac6_seed_and_tenant(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        found = await s.execute(
            text(
                "SELECT code, max_payload_kg, internal_volume_cbm FROM container_types"
                " WHERE max_payload_kg IS NOT NULL OR internal_volume_cbm IS NOT NULL"
            )
        )
        seeded = {r[0]: (str(r[1]), str(r[2]) if r[2] is not None else None) for r in found}
    assert seeded == {
        "22G1": ("28300.00", "33.200"),
        "42G1": ("28870.00", "67.700"),
        "45G1": ("28690.00", "76.400"),
        "L5G1": ("27650.00", "86.000"),
        "22R1": ("27770.00", "28.300"),
        "45R1": ("29670.00", "67.500"),
        "22U1": ("28310.00", None),
        "45U1": ("28400.00", None),
    }
    s = await make_shipment(client, ws)
    r = await client.get(f"{URL}/{s['id']}/load-plan", headers=other_ws.headers())
    assert r.status_code == 404
    missing = await client.get(f"{URL}/{uuid.uuid4()}/load-plan", headers=ws.headers())
    assert missing.status_code == 404
    unauthenticated = await client.get(f"{URL}/{s['id']}/load-plan")
    assert unauthenticated.status_code in (401, 403)


async def test_the_load_plan_needs_trade_read(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await make_shipment(client, ws)
    role = await create_role(
        client, ws, {"name": "Master data only", "permissions": ["master:read"]}
    )
    headers = await ws.add_member(Role.OPERATIONS)
    allowed = await client.get(f"{URL}/{s['id']}/load-plan", headers=headers)
    assert allowed.status_code == 200, allowed.text
    assigned = await assign(client, ws, await member_id(client, ws, headers), role["id"])
    assert assigned.status_code == 200, assigned.text
    denied = await client.get(f"{URL}/{s['id']}/load-plan", headers=headers)
    assert denied.status_code == 403
