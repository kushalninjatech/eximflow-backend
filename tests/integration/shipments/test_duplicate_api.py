"""Duplicate a shipment (BM-92, SHP-22): POST /shipments/{id}/duplicate."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
from sqlalchemy import select, text

from app.core.constants import Role
from app.db.session import tenant_session
from app.models.audit import DomainEvent
from app.models.document import Document
from tests.integration.conftest import Workspace
from tests.integration.shipments.conftest import (
    TASKS,
    URL,
    add_booking,
    add_line,
    make_party,
    make_shipment,
    task_body,
)
from tests.integration.shipments.helpers import system_ctx
from tests.integration.shipments.test_requirements_api import confirmed_order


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


PARTY_VALUES = {"insurance_responsibility": "buyer"}
ROUTE_VALUES = {
    "mode": "air",
    "incoterm": "CIP",
    "place_of_receipt": "Synthetic Receipt CFS",
    "place_of_delivery": "Synthetic Delivery Hub",
    "freight_terms": "collect",
}


async def full_shipment(
    client: httpx.AsyncClient, ws: Workspace
) -> tuple[dict[str, Any], dict[str, str]]:
    """A source whose party and route fields all hold non-default values."""
    ids = {
        "customer_id": await make_party(client, ws),
        "shipper_id": await make_party(
            client, ws, name="Synthetic Shipper Ltd", roles=["supplier"], country="IN"
        ),
        "consignee_id": await make_party(client, ws, name="Synthetic Consignee BV", country="NL"),
        "notify_party_id": await make_party(client, ws, name="Synthetic Notify SA", country="FR"),
        "forwarder_id": await make_party(
            client, ws, name="Synthetic Forwarding", roles=["freight_forwarder"], country="IN"
        ),
        "cha_id": await make_party(
            client, ws, name="Synthetic CHA", roles=["customs_broker"], country="IN"
        ),
    }
    shipment = await make_shipment(
        client, ws, ids.pop("customer_id"), **ids, **PARTY_VALUES, **ROUTE_VALUES
    )
    for name, value in {**PARTY_VALUES, **ROUTE_VALUES}.items():
        assert shipment[name] == value, name
    return shipment, ids


async def test_ac1_defaults_copy_parties_and_route(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    source, ids = await full_shipment(client, ws)
    await add_booking(client, ws, source["id"])
    r_container = await client.post(
        f"{URL}/{source['id']}/containers",
        json={"container_number": "CSQU3054383"},
        headers=ws.headers(),
    )
    assert r_container.status_code == 201, r_container.text
    r_task = await client.post(
        TASKS, json=task_body(source["id"], title="Send SI draft"), headers=ws.headers()
    )
    assert r_task.status_code == 201, r_task.text
    async with tenant_session(system_ctx(ws), ws.sessions) as db:
        doc = Document(
            tenant_id=ws.tenant_id,
            document_type_code="CI",
            source="received",
            status="in_review",
            shipment_id=uuid.UUID(source["id"]),
            storage_key="k",
            sha256="0" * 64,
            mime_type="application/pdf",
            size_bytes=10,
            original_filename="ci.pdf",
        )
        doc.lineage_id = doc.id = uuid.uuid4()
        db.add(doc)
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
    assert set(ids) == {"shipper_id", "consignee_id", "notify_party_id", "forwarder_id", "cha_id"}
    for name in ids:
        assert new[name] == source[name] is not None
    for name in (
        "pol",
        "pod",
        "mode",
        "incoterm",
        "incoterm_place",
        "destination_country",
        "origin_country",
        "place_of_receipt",
        "place_of_delivery",
        "freight_terms",
        "insurance_responsibility",
    ):
        assert new[name] == source[name] is not None, name
    assert (new["mode"], new["freight_terms"]) == ("air", "collect")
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
    tasks = (await client.get(TASKS, headers=ws.headers())).json()
    assert [t["subject_id"] for t in tasks["items"]].count(nid) == 0
    async with tenant_session(system_ctx(ws), ws.sessions) as db:
        docs = (await db.execute(select(Document.shipment_id))).scalars().all()
    assert uuid.UUID(source["id"]) in docs
    assert uuid.UUID(nid) not in docs


async def test_flag_combinations_split_parties_and_route(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    source, ids = await full_shipment(client, ws)
    party_names = [*ids, "insurance_responsibility"]
    route_names = ["mode", "place_of_receipt", "place_of_delivery", "freight_terms", "pol", "pod"]

    only_parties = (
        await post(client, ws, source["id"], {"copy_parties": True, "copy_route": False})
    ).json()["shipment"]
    for name in party_names:
        assert only_parties[name] == source[name], name
    assert only_parties["mode"] == "sea" != source["mode"]
    assert only_parties["place_of_receipt"] is None
    assert only_parties["pol"] is None

    only_route = (
        await post(client, ws, source["id"], {"copy_parties": False, "copy_route": True})
    ).json()["shipment"]
    for name in route_names:
        assert only_route[name] == source[name], name
    for name in ids:
        assert only_route[name] is None, name
    assert only_route["insurance_responsibility"] != "buyer"
    assert only_route["customer_id"] == source["customer_id"]


async def test_ac1_flags_off_and_etd(client: httpx.AsyncClient, ws: Workspace) -> None:
    source, _ = await full_shipment(client, ws)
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
    assert new["shipper_id"] is None
    assert new["cha_id"] is None
    assert new["pol"] is None
    assert new["incoterm_place"] is None
    assert new["incoterm"] == source["incoterm"]
    assert new["place_of_receipt"] is None
    assert new["place_of_delivery"] is None
    assert new["freight_terms"] != "collect"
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


async def test_ac2_sales_order_links_are_never_copied(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    so_id, _ = await confirmed_order(client, ws)
    made = await client.post(
        f"/api/v1/orders/sales-orders/{so_id}/shipments",
        json={"pol": "INNSA", "pod": "DEHAM", "origin_country": "IN"},
        headers={**ws.headers(), "Idempotency-Key": "dup-so-1"},
    )
    assert made.status_code == 201, made.text
    source = made.json()
    assert source["sales_order_id"] == so_id
    old = (await client.get(f"{URL}/{source['id']}/lines", headers=ws.headers())).json()
    assert old
    assert all(ln["sales_order_line_id"] for ln in old)

    r = await post(client, ws, source["id"], {"copy_lines": True})

    assert r.status_code == 201, r.text
    new = r.json()["shipment"]
    assert new["sales_order_id"] is None
    lines = (await client.get(f"{URL}/{new['id']}/lines", headers=ws.headers())).json()
    assert len(lines) == len(old)
    assert all(ln["sales_order_line_id"] is None for ln in lines)
