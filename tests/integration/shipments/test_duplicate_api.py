"""Duplicate a shipment (BM-92, SHP-22): POST /shipments/{id}/duplicate."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
from sqlalchemy import select, text

from app.core.constants import Role
from app.db.session import tenant_session
from app.models.audit import DomainEvent
from tests.integration.conftest import Workspace
from tests.integration.shipments.conftest import (
    URL,
    add_booking,
    add_line,
    make_party,
    make_shipment,
)
from tests.integration.shipments.helpers import system_ctx


def dup(shipment_id: str) -> str:
    return f"{URL}/{shipment_id}/duplicate"


async def post(
    client: httpx.AsyncClient,
    ws: Workspace,
    shipment_id: str,
    body: dict[str, Any] | None = None,
    key: str | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    h = {**(headers or ws.headers()), **({"Idempotency-Key": key} if key else {})}
    return await client.post(dup(shipment_id), json=body or {}, headers=h)


async def sql(ws: Workspace, statement: str, **params: Any) -> None:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        await s.execute(text(statement), params)


async def parties_shipment(
    client: httpx.AsyncClient, ws: Workspace
) -> tuple[dict[str, Any], dict[str, str]]:
    ids = {
        "customer_id": await make_party(client, ws),
        "consignee_id": await make_party(client, ws, name="Synthetic Consignee BV", country="NL"),
        "notify_party_id": await make_party(client, ws, name="Synthetic Notify SA", country="FR"),
        "forwarder_id": await make_party(
            client, ws, name="Synthetic Forwarding", roles=["freight_forwarder"], country="IN"
        ),
    }
    shipment = await make_shipment(client, ws, ids.pop("customer_id"), **ids)
    return shipment, ids


async def test_ac1_defaults_copy_parties_and_route(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    source, ids = await parties_shipment(client, ws)
    await add_booking(client, ws, source["id"])
    await client.post(
        f"{URL}/{source['id']}/containers",
        json={"container_number": "CSQU3054383"},
        headers=ws.headers(),
    )
    await add_line(client, ws, source["id"])

    r = await post(client, ws, source["id"])

    assert r.status_code == 201, r.text
    body = r.json()
    new = body["shipment"]
    assert body["skipped"] == []
    assert new["id"] != source["id"]
    assert new["ref"] != source["ref"]
    assert new["tracks"]["ops"]["state"] == "planning"
    assert new["status"] == "open"
    assert new["customer_id"] == source["customer_id"]
    for name in ids:
        assert new[name] == source[name]
    for name in ("pol", "pod", "mode", "incoterm", "incoterm_place", "destination_country"):
        assert new[name] == source[name]
    assert new["freight_terms"] == source["freight_terms"]
    assert new["sales_order_id"] is None
    assert new["etd"] is None
    assert r.headers["etag"] == 'W/"1"'

    nid = new["id"]
    for sub in ("lines", "bookings", "containers"):
        got = await client.get(f"{URL}/{nid}/{sub}", headers=ws.headers())
        assert got.status_code == 200, got.text
        assert got.json() == []
    detail = (await client.get(f"{URL}/{nid}", headers=ws.headers())).json()
    assert detail["milestones"] == []
    assert detail["open_tasks"] == []


async def test_ac1_flags_off_and_etd(client: httpx.AsyncClient, ws: Workspace) -> None:
    source, _ = await parties_shipment(client, ws)
    r = await post(
        client,
        ws,
        source["id"],
        {"copy_parties": False, "copy_route": False, "etd": "2027-01-15"},
    )
    assert r.status_code == 201, r.text
    new = r.json()["shipment"]
    assert new["customer_id"] == source["customer_id"]  # required on every shipment
    assert new["consignee_id"] is None
    assert new["forwarder_id"] is None
    assert new["pol"] is None
    assert new["incoterm_place"] is None
    assert new["incoterm"] == source["incoterm"]
    assert new["etd"].startswith("2027-01-15")


async def test_ac2_copy_lines(client: httpx.AsyncClient, ws: Workspace) -> None:
    source, _ = await parties_shipment(client, ws)
    product = (
        await client.post(
            "/api/v1/products",
            json={"sku": "RESIN-1", "name": "Resin", "category": "chemicals", "unit": "KGM"},
            headers=ws.headers(),
        )
    ).json()["id"]
    await add_line(
        client,
        ws,
        source["id"],
        product_id=product,
        volume="12.5",
        volume_unit="MTQ",
        origin_country="IN",
        marks_and_numbers="SYN/1-800",
    )
    await add_line(client, ws, source["id"], description="Synthetic second line", quantity="50")

    r = await post(client, ws, source["id"], {"copy_lines": True})

    assert r.status_code == 201, r.text
    nid = r.json()["shipment"]["id"]
    old = (await client.get(f"{URL}/{source['id']}/lines", headers=ws.headers())).json()
    new = (await client.get(f"{URL}/{nid}/lines", headers=ws.headers())).json()
    assert len(new) == 2
    keep = [
        "product_id",
        "description",
        "hs_code",
        "quantity",
        "quantity_unit",
        "packages_count",
        "package_type",
        "net_weight",
        "gross_weight",
        "weight_unit",
        "volume",
        "volume_unit",
        "value_amount",
        "value_currency",
        "origin_country",
        "marks_and_numbers",
        "line_no",
    ]
    for a, b in zip(old, new, strict=True):
        assert {k: a[k] for k in keep} == {k: b[k] for k in keep}
        assert b["id"] != a["id"]
        assert b["shipment_id"] == nid
        assert b["sales_order_line_id"] is None
    assert r.json()["shipment"]["value_amount"] is not None


async def test_ac3_archived_skipped(client: httpx.AsyncClient, ws: Workspace) -> None:
    source, ids = await parties_shipment(client, ws)
    product = (
        await client.post(
            "/api/v1/products",
            json={"sku": "OLD-1", "name": "Old", "category": "chemicals", "unit": "KGM"},
            headers=ws.headers(),
        )
    ).json()["id"]
    await add_line(client, ws, source["id"], product_id=product)
    await sql(ws, "UPDATE parties SET archived_at = now() WHERE id = :id", id=ids["consignee_id"])
    await sql(ws, "UPDATE products SET archived_at = now() WHERE id = :id", id=product)

    r = await post(client, ws, source["id"], {"copy_lines": True})

    assert r.status_code == 201, r.text
    body = r.json()
    assert body["shipment"]["consignee_id"] is None
    assert body["shipment"]["forwarder_id"] == ids["forwarder_id"]
    assert sorted((s["kind"], s["id"], s["reason"]) for s in body["skipped"]) == sorted(
        [
            ("party", ids["consignee_id"], "archived"),
            ("product", product, "archived"),
        ]
    )
    lines = (await client.get(f"{URL}/{body['shipment']['id']}/lines", headers=ws.headers())).json()
    assert len(lines) == 1
    assert lines[0]["product_id"] is None


async def test_ac3_archived_customer_is_refused(client: httpx.AsyncClient, ws: Workspace) -> None:
    source, _ = await parties_shipment(client, ws)
    await sql(ws, "UPDATE parties SET archived_at = now() WHERE id = :id", id=source["customer_id"])
    r = await post(client, ws, source["id"])
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "customer_archived"


async def test_ac4_idempotent(client: httpx.AsyncClient, ws: Workspace) -> None:
    source, _ = await parties_shipment(client, ws)
    first = await post(client, ws, source["id"], {"copy_lines": True}, key="d1")
    second = await post(client, ws, source["id"], {"copy_lines": True}, key="d1")
    assert first.status_code == second.status_code == 201
    assert first.json()["shipment"]["id"] == second.json()["shipment"]["id"]
    assert first.json()["shipment"]["ref"] == second.json()["shipment"]["ref"]

    listed = (await client.get(URL, headers=ws.headers())).json()["items"]
    assert len(listed) == 2  # the source and one copy
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        events = (
            (await s.execute(select(DomainEvent).where(DomainEvent.type == "shipment.duplicated")))
            .scalars()
            .all()
        )
    assert len(events) == 1
    assert events[0].payload == {
        "source_id": source["id"],
        "created_id": first.json()["shipment"]["id"],
    }
    assert str(events[0].subject_id) == first.json()["shipment"]["id"]


async def test_ac4_key_reuse_with_other_body_conflicts(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    source, _ = await parties_shipment(client, ws)
    assert (await post(client, ws, source["id"], key="d2")).status_code == 201
    assert (await post(client, ws, source["id"], {"copy_lines": True}, key="d2")).status_code == 409


async def test_ac5_tenant_and_permissions(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    source, _ = await parties_shipment(client, ws)

    foreign = await post(client, other_ws, source["id"])
    assert foreign.status_code == 404

    unknown = await post(client, ws, str(uuid.uuid4()))
    assert unknown.status_code == 404

    viewer = await ws.add_member(Role.VIEWER)
    denied = await post(client, ws, source["id"], headers=viewer)
    assert denied.status_code == 403

    ops = await ws.add_member(Role.OPS)
    assert (await post(client, ws, source["id"], headers=ops)).status_code == 201


async def test_validation_rejects_unknown_fields(client: httpx.AsyncClient, ws: Workspace) -> None:
    source, _ = await parties_shipment(client, ws)
    r = await post(client, ws, source["id"], {"copy_everything": True})
    assert r.status_code == 422
