"""Split a shipment and merge shipments (#199, BM-92, SHP-17, ADR 0351):
POST /shipments/{id}/split and POST /shipments/merge."""

from __future__ import annotations

import asyncio
import uuid
from decimal import Decimal
from typing import Any

import httpx
from sqlalchemy import select, text

from app.clients.messaging.fake import FakeMessagingSender
from app.clients.ratelimit.fake import MemoryRateLimiter
from app.core.constants import Role
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.document import Document
from app.services.outbox_dispatcher import OutboxDispatcher
from tests.integration.compose.support import generate, world
from tests.integration.conftest import Workspace
from tests.integration.shipments.conftest import (
    TASKS,
    URL,
    add_booking,
    add_line,
    detail,
    make_party,
    make_shipment,
    task_body,
    transition,
)
from tests.integration.shipments.helpers import system_ctx
from tests.integration.shipments.test_requirements_api import confirmed_order

MERGE = f"{URL}/merge"
D = Decimal


def split_url(shipment_id: str) -> str:
    return f"{URL}/{shipment_id}/split"


async def split(
    client: httpx.AsyncClient,
    ws: Workspace,
    shipment_id: str,
    body: dict[str, Any],
    *,
    version: int | None = None,
    key: str | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    h = dict(headers or ws.headers())
    if version is not None:
        h["If-Match"] = f'W/"{version}"'
    if key is not None:
        h["Idempotency-Key"] = key
    return await client.post(split_url(shipment_id), json=body, headers=h)


async def split_now(
    client: httpx.AsyncClient, ws: Workspace, shipment_id: str, body: dict[str, Any], **kw: Any
) -> httpx.Response:
    """Split with the shipment's current version as If-Match."""
    version = (await detail(client, ws, shipment_id))["version"]
    return await split(client, ws, shipment_id, body, version=version, **kw)


async def merge(
    client: httpx.AsyncClient,
    ws: Workspace,
    into: str,
    sources: list[str],
    *,
    reason: str = "One sailing",
    version: int | None = None,
    key: str | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    if version is None:
        version = (await detail(client, ws, into))["version"]
    h = dict(headers or ws.headers())
    if key is not None:
        h["Idempotency-Key"] = key
    body = {
        "into_shipment_id": into,
        "from_shipment_ids": sources,
        "reason": reason,
        "into_version": version,
    }
    return await client.post(MERGE, json=body, headers=h)


async def lines_of(client: httpx.AsyncClient, ws: Workspace, shipment_id: str) -> list[Any]:
    r = await client.get(f"{URL}/{shipment_id}/lines", headers=ws.headers())
    assert r.status_code == 200, r.text
    return list(r.json())


async def sql(ws: Workspace, statement: str, **params: Any) -> None:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        await s.execute(text(statement), params)


async def rows_for(ws: Workspace, model: Any, subject_ids: list[str]) -> list[Any]:
    ids = [uuid.UUID(i) for i in subject_ids]
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        result = await s.execute(select(model).where(model.subject_id.in_(ids)))
        return list(result.scalars().all())


def code(r: httpx.Response) -> str:
    return str(r.json()["details"]["code"])


def line_a(**overrides: Any) -> dict[str, Any]:
    """100 KGM in 7 packages, with weights, volume and value (the ticket's AC1 line)."""
    body: dict[str, Any] = {
        "description": "Synthetic pigment, line A",
        "quantity": "100",
        "quantity_unit": "KGM",
        "packages_count": 7,
        "package_type": "BG",
        "net_weight": "100",
        "gross_weight": "104.5",
        "weight_unit": "KGM",
        "volume": "1.25",
        "volume_unit": "MTQ",
        "value_amount": "1000.00",
        "value_currency": "USD",
    }
    body.update(overrides)
    return body


async def two_line_shipment(
    client: httpx.AsyncClient, ws: Workspace, customer_id: str | None = None, **overrides: Any
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    shipment = await make_shipment(client, ws, customer_id, **overrides)
    a = await add_line(client, ws, shipment["id"], **line_a())
    b = await add_line(client, ws, shipment["id"], description="Synthetic pigment, line B")
    return shipment, a, b


def figures(line: dict[str, Any]) -> tuple[Any, ...]:
    def dec(v: Any) -> Decimal | None:
        return None if v is None else D(str(v))

    return (
        dec(line["quantity"]),
        line["packages_count"],
        dec(line["net_weight"]),
        dec(line["gross_weight"]),
        dec(line["volume"]),
        dec(line["value_amount"]),
    )


# ---------------------------------------------------------------- AC1 split


async def test_ac1_split_partial(client: httpx.AsyncClient, ws: Workspace) -> None:
    source, a, b = await two_line_shipment(client, ws)
    version = (await detail(client, ws, source["id"]))["version"]

    r = await split(
        client,
        ws,
        source["id"],
        {"lines": [{"line_id": a["id"], "quantity": "40"}], "reason": "Part cargo not ready"},
        version=version,
    )

    assert r.status_code == 201, r.text
    body = r.json()
    new, old = body["created"], body["source"]
    assert r.headers["ETag"] == f'W/"{new["version"]}"'
    assert new["id"] != source["id"]
    assert new["ref"] != source["ref"]
    assert new["split_from_shipment_id"] == source["id"]
    assert new["status"] == "open"
    assert new["tracks"]["ops"]["state"] == "planning"
    for field in ("customer_id", "incoterm", "incoterm_place", "pol", "pod", "payment_method"):
        assert new[field] == source[field], field
    assert (new["value_currency"], D(new["value_amount"])) == ("USD", D("400"))

    assert [ln["line_no"] for ln in new["lines"]] == [1]
    moved = new["lines"][0]
    assert moved["id"] != a["id"]
    assert moved["description"] == a["description"]
    assert figures(moved) == (D("40"), 3, D("40"), D("41.8"), D("0.5"), D("400"))
    assert (moved["quantity_unit"], moved["value_currency"]) == ("KGM", "USD")

    assert old["id"] == source["id"]
    assert old["version"] == version + 1
    kept = {ln["id"]: ln for ln in old["lines"]}
    assert set(kept) == {a["id"], b["id"]}
    assert figures(kept[a["id"]]) == (D("60"), 4, D("60"), D("62.7"), D("0.75"), D("600"))
    assert figures(kept[b["id"]]) == figures(b)

    # What the API reads back afterwards agrees with the response.
    assert (await detail(client, ws, new["id"]))["split_from_shipment_id"] == source["id"]
    assert figures((await lines_of(client, ws, source["id"]))[0]) == figures(kept[a["id"]])
    events = await rows_for(ws, DomainEvent, [source["id"], new["id"]])
    split_events = [e for e in events if e.type == "shipment.split"]
    assert {str(e.subject_id) for e in split_events} == {source["id"], new["id"]}
    for e in split_events:
        assert e.payload["source_id"] == source["id"]
        assert e.payload["created_id"] == new["id"]
        assert e.payload["line_ids"] == [a["id"]]


async def test_ac1_whole_line_moves_with_its_id(client: httpx.AsyncClient, ws: Workspace) -> None:
    source, a, b = await two_line_shipment(client, ws)
    r = await split_now(
        client, ws, source["id"], {"lines": [{"line_id": b["id"], "quantity": "20000"}]}
    )
    assert r.status_code == 201, r.text
    new = r.json()["created"]
    assert [(ln["id"], ln["line_no"]) for ln in new["lines"]] == [(b["id"], 1)]
    assert figures(new["lines"][0]) == figures(b)
    assert [ln["id"] for ln in r.json()["source"]["lines"]] == [a["id"]]


async def test_ac1_split_keeps_the_sales_order_link_and_entity(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    so_id, _ = await confirmed_order(client, ws)
    made = await client.post(
        f"/api/v1/orders/sales-orders/{so_id}/shipments",
        json={"pol": "INNSA", "pod": "DEHAM", "origin_country": "IN"},
        headers={**ws.headers(), "Idempotency-Key": "split-so-link"},
    )
    assert made.status_code == 201, made.text
    source = made.json()
    first = (await lines_of(client, ws, source["id"]))[0]
    r = await split_now(
        client, ws, source["id"], {"lines": [{"line_id": first["id"], "quantity": "1000"}]}
    )
    assert r.status_code == 201, r.text
    new = r.json()["created"]
    assert new["sales_order_id"] == so_id
    assert new["lines"][0]["sales_order_line_id"] == first["sales_order_line_id"]
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        entities = (
            await s.execute(
                text("SELECT id, entity_id FROM shipments WHERE id IN (:a, :b)"),
                {"a": source["id"], "b": new["id"]},
            )
        ).all()
    assert len({row.entity_id for row in entities}) == 1


# ---------------------------------------------------------------- AC2 order quantities


async def fulfilment(client: httpx.AsyncClient, ws: Workspace, so_id: str) -> dict[str, Any]:
    r = await client.get(f"/api/v1/orders/sales-orders/{so_id}/fulfilment", headers=ws.headers())
    assert r.status_code == 200, r.text
    return {
        ln["line_id"]: (
            D(ln["allocated"]),
            D(ln["shipped"]),
            D(ln["unallocated"]),
            D(ln["balance"]),
        )
        for ln in r.json()["lines"]
    }


async def test_ac2_order_quantities_invariant(client: httpx.AsyncClient, ws: Workspace) -> None:
    so_id, _ = await confirmed_order(client, ws)
    made = await client.post(
        f"/api/v1/orders/sales-orders/{so_id}/shipments",
        json={"pol": "INNSA", "pod": "DEHAM", "origin_country": "IN"},
        headers={**ws.headers(), "Idempotency-Key": "split-so-1"},
    )
    assert made.status_code == 201, made.text
    source = made.json()
    lines = await lines_of(client, ws, source["id"])
    assert all(ln["sales_order_line_id"] for ln in lines)
    before = await fulfilment(client, ws, so_id)
    assert any(v[0] > 0 for v in before.values())

    half = D(lines[0]["quantity"]) / 2
    r = await split_now(
        client,
        ws,
        source["id"],
        {"lines": [{"line_id": lines[0]["id"], "quantity": format(half, "f")}]},
    )
    assert r.status_code == 201, r.text
    created = r.json()["created"]
    assert await fulfilment(client, ws, so_id) == before

    m = await merge(client, ws, source["id"], [created["id"]], reason="Back to one sailing")
    assert m.status_code == 200, m.text
    assert await fulfilment(client, ws, so_id) == before


# ---------------------------------------------------------------- AC3 split guards


async def test_ac3_split_guards(client: httpx.AsyncClient, ws: Workspace) -> None:
    cancelled, a, _ = await two_line_shipment(client, ws)
    t = await transition(
        client, ws, cancelled["id"], "shipment", "cancelled", reason="Buyer cancelled"
    )
    assert t.status_code == 200, t.text
    r = await split_now(
        client, ws, cancelled["id"], {"lines": [{"line_id": a["id"], "quantity": "1"}]}
    )
    assert r.status_code == 409, r.text
    assert code(r) == "shipment_not_splittable"
    assert r.json()["details"]["reason"] == "closed"

    sailed, a2, _ = await two_line_shipment(client, ws)
    await sql(ws, "UPDATE shipments SET ops_state = 'sailed' WHERE id = :id", id=sailed["id"])
    r = await split_now(
        client, ws, sailed["id"], {"lines": [{"line_id": a2["id"], "quantity": "1"}]}
    )
    assert r.status_code == 409, r.text
    assert code(r) == "shipment_not_splittable"
    assert r.json()["details"]["reason"] == "sailed"
    # A stale If-Match still gets the meaningful 409 (status before version).
    r = await split(
        client, ws, sailed["id"], {"lines": [{"line_id": a2["id"], "quantity": "1"}]}, version=999
    )
    assert r.status_code == 409


async def test_ac3_finalised_document_blocks_split(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    sid = w.shipment["id"]
    gen = await generate(client, ws, "PL", shipment_id=sid)
    approved = await client.post(
        f"/api/v1/approvals/{gen['approval_id']}/approve", json={}, headers=ws.headers()
    )
    assert approved.status_code == 200, approved.text
    await OutboxDispatcher.on_sessions(
        ws.sessions, FakeMessagingSender(), MemoryRateLimiter()
    ).dispatch_tenant(ws.tenant_id)
    line = w.lines[0]
    r = await split_now(client, ws, sid, {"lines": [{"line_id": line["id"], "quantity": "1"}]})
    assert r.status_code == 409, r.text
    assert code(r) == "shipment_not_splittable"
    assert r.json()["details"]["reason"] == "final_document"


async def test_ac3_line_packed(client: httpx.AsyncClient, ws: Workspace) -> None:
    source, a, b = await two_line_shipment(client, ws)
    c = await client.post(f"{URL}/{source['id']}/containers", json={}, headers=ws.headers())
    assert c.status_code == 201, c.text
    container_id = c.json()["id"]
    packed = await client.post(
        f"{URL}/{source['id']}/containers/{container_id}/contents",
        json={"shipment_line_id": a["id"], "packages_count": 3},
        headers=ws.headers(),
    )
    assert packed.status_code == 201, packed.text

    r = await split_now(
        client, ws, source["id"], {"lines": [{"line_id": a["id"], "quantity": "40"}]}
    )
    assert r.status_code == 409, r.text
    assert code(r) == "line_packed"
    assert r.json()["details"]["container_ids"] == [container_id]
    # An unpacked line of the same shipment can still be split off.
    ok = await split_now(
        client, ws, source["id"], {"lines": [{"line_id": b["id"], "quantity": "10"}]}
    )
    assert ok.status_code == 201, ok.text


async def test_ac3_split_takes_everything(client: httpx.AsyncClient, ws: Workspace) -> None:
    source, a, b = await two_line_shipment(client, ws)
    r = await split_now(
        client,
        ws,
        source["id"],
        {
            "lines": [
                {"line_id": a["id"], "quantity": "100"},
                {"line_id": b["id"], "quantity": "20000"},
            ]
        },
    )
    assert r.status_code == 422, r.text
    assert code(r) == "split_takes_everything"
    assert len(await lines_of(client, ws, source["id"])) == 2


async def test_ac3_split_quantity_invalid(client: httpx.AsyncClient, ws: Workspace) -> None:
    source, a, b = await two_line_shipment(client, ws)
    cases = [
        ([{"line_id": a["id"], "quantity": "0"}], "not_positive"),
        ([{"line_id": a["id"], "quantity": "-5"}], "not_positive"),
        ([{"line_id": a["id"], "quantity": "100.5"}], "above_line"),
        ([{"line_id": a["id"], "quantity": "40.00001"}], "precision"),
        ([{"line_id": a["id"], "quantity": "40", "packages_count": 8}], "packages"),
        ([{"line_id": str(uuid.uuid4()), "quantity": "1"}], "unknown_line"),
        (
            [{"line_id": b["id"], "quantity": "1"}, {"line_id": b["id"], "quantity": "2"}],
            "duplicate_line",
        ),
    ]
    for lines, problem in cases:
        r = await split_now(client, ws, source["id"], {"lines": lines})
        assert r.status_code == 422, (problem, r.text)
        assert code(r) == "split_quantity_invalid", problem
        assert r.json()["details"]["problem"] == problem
    # Nothing changed.
    assert [figures(ln) for ln in await lines_of(client, ws, source["id"])] == [
        figures(a),
        figures(b),
    ]


async def test_ac3_counted_units_split_in_whole_numbers(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    source = await make_shipment(client, ws)
    pieces = await add_line(
        client, ws, source["id"], quantity="10", quantity_unit="C62", packages_count=None
    )
    await add_line(client, ws, source["id"])
    r = await split_now(
        client, ws, source["id"], {"lines": [{"line_id": pieces["id"], "quantity": "2.5"}]}
    )
    assert r.status_code == 422, r.text
    assert r.json()["details"]["problem"] == "precision"
    ok = await split_now(
        client, ws, source["id"], {"lines": [{"line_id": pieces["id"], "quantity": "3"}]}
    )
    assert ok.status_code == 201, ok.text


# ---------------------------------------------------------------- AC4 merge


async def test_ac4_merge(client: httpx.AsyncClient, ws: Workspace) -> None:
    customer = await make_party(client, ws)
    target = await make_shipment(client, ws, customer)
    t1 = await add_line(client, ws, target["id"], description="Target line")
    s1 = await make_shipment(client, ws, customer)
    s1a = await add_line(client, ws, s1["id"], description="S1 line 1")
    s1b = await add_line(client, ws, s1["id"], description="S1 line 2")
    s2 = await make_shipment(client, ws, customer)
    s2a = await add_line(client, ws, s2["id"], description="S2 line 1")
    version = (await detail(client, ws, target["id"]))["version"]

    r = await merge(client, ws, target["id"], [s1["id"], s2["id"]], version=version)

    assert r.status_code == 200, r.text
    body = r.json()
    shipment = body["shipment"]
    assert shipment["id"] == target["id"]
    assert shipment["version"] == version + 1
    assert r.headers["ETag"] == f'W/"{shipment["version"]}"'
    assert [(ln["id"], ln["line_no"]) for ln in shipment["lines"]] == [
        (t1["id"], 1),
        (s1a["id"], 2),
        (s1b["id"], 3),
        (s2a["id"], 4),
    ]
    assert body["merged"] == [
        {"id": s1["id"], "ref": s1["ref"]},
        {"id": s2["id"], "ref": s2["ref"]},
    ]
    assert (shipment["value_currency"], D(shipment["value_amount"])) == (
        "USD",
        D("45000.50") * 4,
    )
    for src in (s1, s2):
        after = await detail(client, ws, src["id"])
        assert after["status"] == "cancelled"
        assert after["cancel_reason"] == f"Merged into {target['ref']}: One sailing"
        assert after["merged_into_shipment_id"] == target["id"]
        assert after["lines"] == []
        assert after["value_amount"] is None

    events = await rows_for(ws, DomainEvent, [target["id"], s1["id"], s2["id"]])
    merged = [e for e in events if e.type == "shipment.merged"]
    assert {str(e.subject_id) for e in merged} == {target["id"], s1["id"], s2["id"]}
    for e in merged:
        assert e.payload["into_id"] == target["id"]
        assert e.payload["from_ids"] == [s1["id"], s2["id"]]
    cancelled = [e for e in events if e.type == "shipment.status_changed"]
    assert {str(e.subject_id) for e in cancelled} == {s1["id"], s2["id"]}


async def test_ac4_merge_into_a_booked_target(client: httpx.AsyncClient, ws: Workspace) -> None:
    customer = await make_party(client, ws)
    target = await make_shipment(client, ws, customer)
    await add_line(client, ws, target["id"])
    await sql(ws, "UPDATE shipments SET ops_state = 'booked' WHERE id = :id", id=target["id"])
    src = await make_shipment(client, ws, customer)
    await add_line(client, ws, src["id"])
    r = await merge(client, ws, target["id"], [src["id"]])
    assert r.status_code == 200, r.text
    assert len(r.json()["shipment"]["lines"]) == 2


# ---------------------------------------------------------------- AC5 merge guards


async def test_ac5_merge_guards(client: httpx.AsyncClient, ws: Workspace) -> None:
    customer = await make_party(client, ws)
    target = await make_shipment(client, ws, customer)
    await add_line(client, ws, target["id"])

    other_customer = await make_shipment(client, ws)
    consignee = await make_party(client, ws, name="Synthetic Consignee BV", country="NL")
    other_consignee = await make_shipment(client, ws, customer, consignee_id=consignee)
    fob_eur = await make_shipment(
        client, ws, customer, incoterm="FOB", incoterm_place="Nhava Sheva"
    )
    await add_line(client, ws, fob_eur["id"], value_currency="EUR")
    imported = await make_shipment(client, ws, customer, trade_direction="import")

    r = await merge(
        client,
        ws,
        target["id"],
        [other_customer["id"], other_consignee["id"], fob_eur["id"], imported["id"]],
    )
    assert r.status_code == 409, r.text
    assert code(r) == "merge_incompatible"
    fields = r.json()["details"]["fields"]
    assert {"customer", "consignee", "trade_direction", "currency", "incoterm"} <= set(fields)

    booked = await make_shipment(client, ws, customer)
    await sql(ws, "UPDATE shipments SET ops_state = 'booked' WHERE id = :id", id=booked["id"])
    r = await merge(client, ws, target["id"], [booked["id"]])
    assert r.status_code == 409, r.text
    assert code(r) == "merge_source_not_planning"
    assert r.json()["details"]["shipment_id"] == booked["id"]

    busy = await make_shipment(client, ws, customer)
    await add_booking(client, ws, busy["id"])
    c = await client.post(f"{URL}/{busy['id']}/containers", json={}, headers=ws.headers())
    assert c.status_code == 201, c.text
    task = await client.post(
        TASKS, json=task_body(busy["id"], title="Chase SI"), headers=ws.headers()
    )
    assert task.status_code == 201, task.text
    async with tenant_session(system_ctx(ws), ws.sessions) as db:
        doc = Document(
            tenant_id=ws.tenant_id,
            document_type_code="CI",
            source="received",
            status="in_review",
            shipment_id=uuid.UUID(busy["id"]),
            storage_key="k",
            sha256="1" * 64,
            mime_type="application/pdf",
            size_bytes=10,
            original_filename="ci.pdf",
        )
        doc.lineage_id = doc.id = uuid.uuid4()
        db.add(doc)
    r = await merge(client, ws, target["id"], [busy["id"]])
    assert r.status_code == 409, r.text
    assert code(r) == "merge_has_children"
    assert r.json()["details"]["shipment_id"] == busy["id"]
    assert r.json()["details"]["kinds"] == ["booking", "container", "document", "task"]

    only_task = await make_shipment(client, ws, customer)
    task = await client.post(
        TASKS, json=task_body(only_task["id"], title="Chase SI"), headers=ws.headers()
    )
    assert task.status_code == 201, task.text
    r = await merge(client, ws, target["id"], [only_task["id"]])
    assert r.status_code == 409, r.text
    assert r.json()["details"]["kinds"] == ["task"]

    # Nothing moved and nothing was cancelled.
    assert len(await lines_of(client, ws, target["id"])) == 1
    for sid in (other_customer["id"], booked["id"], busy["id"]):
        assert (await detail(client, ws, sid))["status"] == "open"


async def test_ac5_merge_request_validation(client: httpx.AsyncClient, ws: Workspace) -> None:
    target = await make_shipment(client, ws)
    for sources in ([], [target["id"]], [str(uuid.uuid4())] * 2):
        r = await merge(client, ws, target["id"], sources)
        assert r.status_code == 422, r.text
    r = await merge(client, ws, target["id"], [str(uuid.uuid4())], reason="no")
    assert r.status_code == 422, r.text


# ---------------------------------------------------------------- AC6 concurrency and versions


async def test_ac6_concurrency_and_versions(client: httpx.AsyncClient, ws: Workspace) -> None:
    source, a, _ = await two_line_shipment(client, ws)
    body = {"lines": [{"line_id": a["id"], "quantity": "10"}]}

    missing = await split(client, ws, source["id"], body)
    assert missing.status_code == 428, missing.text
    version = (await detail(client, ws, source["id"]))["version"]
    stale = await split(client, ws, source["id"], body, version=version - 1)
    assert stale.status_code == 412, stale.text

    first = await split(client, ws, source["id"], body, version=version, key="split-k1")
    again = await split(client, ws, source["id"], body, version=version, key="split-k1")
    assert first.status_code == again.status_code == 201
    assert first.json()["created"]["id"] == again.json()["created"]["id"]
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        children = (
            await s.execute(
                text("SELECT count(*) FROM shipments WHERE split_from_shipment_id = :id"),
                {"id": source["id"]},
            )
        ).scalar_one()
    assert children == 1
    assert figures((await lines_of(client, ws, source["id"]))[0])[0] == D("90")

    # Merge: a stale into_version is refused; a repeated key replays the first answer.
    customer = await make_party(client, ws)
    target = await make_shipment(client, ws, customer)
    src = await make_shipment(client, ws, customer)
    await add_line(client, ws, src["id"])
    tv = (await detail(client, ws, target["id"]))["version"]
    r = await merge(client, ws, target["id"], [src["id"]], version=tv + 5)
    assert r.status_code == 412, r.text
    m1 = await merge(client, ws, target["id"], [src["id"]], version=tv, key="merge-k1")
    m2 = await merge(client, ws, target["id"], [src["id"]], version=tv, key="merge-k1")
    assert m1.status_code == m2.status_code == 200
    assert m1.json() == m2.json()
    events = await rows_for(ws, DomainEvent, [target["id"]])
    assert len([e for e in events if e.type == "shipment.merged"]) == 1


async def test_ac6_concurrent_crossing_merges_never_deadlock(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """A into B and B into A at the same time: without one lock order they deadlock."""
    customer = await make_party(client, ws)
    for _ in range(3):
        a = await make_shipment(client, ws, customer)
        b = await make_shipment(client, ws, customer)
        await add_line(client, ws, a["id"])
        await add_line(client, ws, b["id"])
        va = (await detail(client, ws, a["id"]))["version"]
        vb = (await detail(client, ws, b["id"]))["version"]

        results = await asyncio.wait_for(
            asyncio.gather(
                merge(client, ws, a["id"], [b["id"]], version=va),
                merge(client, ws, b["id"], [a["id"]], version=vb),
            ),
            timeout=60,
        )

        assert sorted(r.status_code for r in results) == [200, 409], [r.text for r in results]
        loser = next(r for r in results if r.status_code == 409)
        assert code(loser) in {"shipment_not_splittable", "merge_source_not_planning"}
        states = sorted([(await detail(client, ws, s["id"]))["status"] for s in (a, b)])
        assert states == ["cancelled", "open"]


async def test_ac6_overlapping_merges_one_wins(client: httpx.AsyncClient, ws: Workspace) -> None:
    customer = await make_party(client, ws)
    t1 = await make_shipment(client, ws, customer)
    t2 = await make_shipment(client, ws, customer)
    shared = await make_shipment(client, ws, customer)
    for s in (t1, t2, shared):
        await add_line(client, ws, s["id"])
    results = await asyncio.wait_for(
        asyncio.gather(
            merge(client, ws, t1["id"], [shared["id"]]),
            merge(client, ws, t2["id"], [shared["id"]]),
        ),
        timeout=60,
    )
    assert sorted(r.status_code for r in results) == [200, 409], [r.text for r in results]
    assert code(next(r for r in results if r.status_code == 409)) == "merge_source_not_planning"
    sizes = sorted([len(await lines_of(client, ws, t["id"])) for t in (t1, t2)])
    assert sizes == [1, 2]


# ---------------------------------------------------------------- AC7 tenants and permissions


async def test_ac7_tenant_and_permissions(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    customer = await make_party(client, ws)
    mine, a, _ = await two_line_shipment(client, ws, customer)
    target = await make_shipment(client, ws, customer)
    await add_line(client, ws, target["id"])
    theirs, their_line, _ = await two_line_shipment(client, other_ws)

    r = await split(
        client,
        ws,
        theirs["id"],
        {"lines": [{"line_id": their_line["id"], "quantity": "1"}]},
        version=1,
    )
    assert r.status_code == 404, r.text
    r = await split_now(
        client, ws, mine["id"], {"lines": [{"line_id": their_line["id"], "quantity": "1"}]}
    )
    assert r.status_code == 422, r.text
    assert r.json()["details"]["problem"] == "unknown_line"
    r = await merge(client, ws, target["id"], [theirs["id"]])
    assert r.status_code == 404, r.text
    r = await merge(client, ws, theirs["id"], [mine["id"]], version=1)
    assert r.status_code == 404, r.text
    their_after = await detail(client, other_ws, theirs["id"])
    assert (their_after["status"], len(their_after["lines"])) == ("open", 2)
    assert (await detail(client, ws, mine["id"]))["status"] == "open"

    viewer = await ws.add_member(Role.VIEWER)
    r = await split_now(
        client, ws, mine["id"], {"lines": [{"line_id": a["id"], "quantity": "1"}]}, headers=viewer
    )
    assert r.status_code == 403, r.text
    r = await merge(client, ws, target["id"], [mine["id"]], headers=viewer)
    assert r.status_code == 403, r.text
    ops = await ws.add_member(Role.OPERATIONS)

    s = await split_now(
        client, ws, mine["id"], {"lines": [{"line_id": a["id"], "quantity": "1"}]}, headers=ops
    )
    assert s.status_code == 201, s.text
    created = s.json()["created"]["id"]
    m = await merge(client, ws, target["id"], [mine["id"], created], headers=ops)
    assert m.status_code == 200, m.text

    touched = [mine["id"], created, target["id"]]
    audit = await rows_for(ws, AuditLog, touched)
    summaries = {sid: [x.summary for x in audit if str(x.subject_id) == sid] for sid in touched}
    assert any("split" in (x or "") for x in summaries[mine["id"]])
    assert any("Merged into" in (x or "") for x in summaries[mine["id"]])
    assert any("split from" in (x or "") for x in summaries[created])
    assert any("merged" in (x or "") for x in summaries[target["id"]])
    events = await rows_for(ws, DomainEvent, touched)
    kinds = {(str(e.subject_id), e.type) for e in events}
    assert {
        (mine["id"], "shipment.split"),
        (created, "shipment.split"),
        (mine["id"], "shipment.merged"),
        (created, "shipment.merged"),
        (target["id"], "shipment.merged"),
    } <= kinds
    async with tenant_session(system_ctx(other_ws), other_ws.sessions) as session:
        leaked = (
            (
                await session.execute(
                    select(DomainEvent).where(
                        DomainEvent.type.in_(["shipment.split", "shipment.merged"])
                    )
                )
            )
            .scalars()
            .all()
        )
    assert leaked == []
