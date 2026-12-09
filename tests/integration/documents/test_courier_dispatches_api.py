"""Courier dispatches over HTTP (ADR 0357, DOC-11): recording one with its tracking link, the
shipment checks (documents, set, courier name), the status transitions and their date stamps,
newest-first keyset lists, entity scope, If-Match / Idempotency-Key, permissions and tenant
isolation (RLS on the table). Synthetic data."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
from sqlalchemy import func, select

from app.core import clock
from app.core.constants import Role
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.courier_dispatch import CourierDispatch
from tests.integration.conftest import Workspace
from tests.integration.documents.conftest import ctx_for, uploaded
from tests.integration.masters.support import dubai_entity, member_headers
from tests.integration.shipments.conftest import make_party, make_shipment, shipment_body
from tests.synthetic_documents import pdf

API = "/api/v1"
URL = f"{API}/courier-dispatches"
SETS = f"{API}/document-sets"


def if_match(headers: dict[str, str], version: int) -> dict[str, str]:
    return {**headers, "If-Match": f'W/"{version}"'}


def problem(r: httpx.Response, status: int, code: str | None = None) -> dict[str, Any]:
    assert r.status_code == status, r.text
    body: dict[str, Any] = r.json()
    if code is not None:
        assert (body.get("details") or {}).get("code") == code, body
    return body


async def ok(r: httpx.Response, status: int = 200) -> dict[str, Any]:
    assert r.status_code == status, r.text
    body: dict[str, Any] = r.json()
    return body


async def shipment_doc(
    client: httpx.AsyncClient, ws: Workspace, sid: str, code: str = "BL"
) -> dict[str, Any]:
    return await uploaded(
        client,
        ws,
        pdf([[f"{code} {sid[-6:]}"]]),
        filename=f"{code.lower()}.pdf",
        shipment_id=sid,
        document_type_code=code,
        doc_number=f"{code}-SYN-{sid[-4:]}",
    )


def body(sid: str, *contents: dict[str, Any], **kw: Any) -> dict[str, Any]:
    return {
        "shipment_id": sid,
        "courier": "dhl",
        "awb": "1234567890",
        "recipient_name": "Synthetic Bank, Trade Services",
        "recipient_country": "DE",
        "contents": list(contents)
        or [{"document_id": None, "label": "Covering letter", "originals": 1, "copies": 0}],
        **kw,
    }


def row(document_id: str | None, label: str, originals: int = 1, copies: int = 0) -> dict[str, Any]:
    return {"document_id": document_id, "label": label, "originals": originals, "copies": copies}


async def create(
    client: httpx.AsyncClient, ws: Workspace, payload: dict[str, Any], **headers: str
) -> dict[str, Any]:
    return await ok(await client.post(URL, json=payload, headers={**ws.headers(), **headers}), 201)


async def subject_rows(ws: Workspace, subject_id: str) -> tuple[list[str], list[str]]:
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        events = (
            await s.execute(
                select(DomainEvent.type)
                .where(DomainEvent.subject_id == uuid.UUID(subject_id))
                .order_by(DomainEvent.created_at, DomainEvent.id)
            )
        ).scalars()
        audit = (
            await s.execute(
                select(AuditLog.action)
                .where(AuditLog.subject_id == uuid.UUID(subject_id))
                .order_by(AuditLog.created_at, AuditLog.id)
            )
        ).scalars()
        return list(events), list(audit)


# ---------------------------------------------------------------- AC1


async def test_ac1_create_with_tracking_url(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = str((await make_shipment(client, ws))["id"])
    bl = await shipment_doc(client, ws, sid)
    made_set = await ok(
        await client.post(
            SETS,
            json={
                "name": "LC presentation",
                "shipment_id": sid,
                "purpose": "bank_presentation",
                "items": [{"document_id": bl["id"], "originals": 3, "copies": 0}],
            },
            headers=ws.headers(),
        ),
        201,
    )
    payload = body(
        sid,
        row(bl["id"], "Bill of lading", originals=3),
        row(None, "Covering letter"),
        document_set_id=made_set["id"],
    )
    r = await client.post(URL, json=payload, headers={**ws.headers(), "Idempotency-Key": "cd-1"})
    created = await ok(r, 201)
    assert r.headers["ETag"] == 'W/"1"'
    assert created["status"] == "prepared"
    assert created["shipment_id"] == sid
    assert created["shipment_ref"]
    assert created["document_set_id"] == made_set["id"]
    assert created["courier"] == "dhl"
    assert created["courier_name"] is None
    assert created["awb"] == "1234567890"
    assert created["recipient_country"] == "DE"
    assert created["sent_at"] is None
    assert created["delivered_at"] is None
    assert created["archived_at"] is None
    assert created["tracking_url"].startswith("https://www.dhl.com/")
    assert created["tracking_url"].endswith("tracking-id=1234567890")
    assert created["contents"] == [
        {"document_id": bl["id"], "label": "Bill of lading", "originals": 3, "copies": 0},
        {"document_id": None, "label": "Covering letter", "originals": 1, "copies": 0},
    ]
    # The same Idempotency-Key replays the first answer; nothing new is made.
    again = await ok(
        await client.post(URL, json=payload, headers={**ws.headers(), "Idempotency-Key": "cd-1"}),
        201,
    )
    assert again["id"] == created["id"]
    got = await client.get(f"{URL}/{created['id']}", headers=ws.headers())
    assert (await ok(got)) == created
    assert got.headers["ETag"] == 'W/"1"'
    assert await subject_rows(ws, created["id"]) == (["courier_dispatch.created"], ["create"])
    listed = await ok(await client.get(f"{URL}?shipment_id={sid}", headers=ws.headers()))
    assert [d["id"] for d in listed["items"]] == [created["id"]]


# ---------------------------------------------------------------- AC2


async def test_ac2_validation(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = str((await make_shipment(client, ws))["id"])
    other = str((await make_shipment(client, ws))["id"])
    mine = await shipment_doc(client, ws, sid)
    foreign = await shipment_doc(client, ws, other)
    foreign_set = await ok(
        await client.post(
            SETS,
            json={
                "name": "Other",
                "shipment_id": other,
                "purpose": "buyer",
                "items": [{"document_id": foreign["id"]}],
            },
            headers=ws.headers(),
        ),
        201,
    )
    r = await client.post(
        URL,
        json=body(sid, row(mine["id"], "BL"), row(foreign["id"], "Foreign")),
        headers=ws.headers(),
    )
    assert problem(r, 422, "dispatch_document_foreign")["details"]["document_ids"] == [
        foreign["id"]
    ]
    r = await client.post(
        URL, json=body(sid, row(str(uuid.uuid4()), "Unknown")), headers=ws.headers()
    )
    problem(r, 422, "dispatch_document_foreign")
    r = await client.post(
        URL, json=body(sid, document_set_id=foreign_set["id"]), headers=ws.headers()
    )
    problem(r, 422, "dispatch_set_foreign")
    r = await client.post(
        URL, json=body(sid, document_set_id=str(uuid.uuid4())), headers=ws.headers()
    )
    problem(r, 422, "dispatch_set_foreign")
    r = await client.post(URL, json=body(sid, courier="other"), headers=ws.headers())
    problem(r, 422, "courier_name_required")
    other_courier = await create(
        client, ws, body(sid, courier="other", courier_name="Synthetic Post")
    )
    assert other_courier["courier_name"] == "Synthetic Post"
    assert other_courier["tracking_url"] is None
    problem(
        await client.post(URL, json=body(str(uuid.uuid4())), headers=ws.headers()),
        422,
        "shipment_not_found",
    )
    no_name = body(sid)
    del no_name["recipient_name"]
    problem(
        await client.post(URL, json=no_name, headers=ws.headers()), 422, "recipient_name_required"
    )
    problem(
        await client.post(
            URL, json=body(sid, recipient_party_id=str(uuid.uuid4())), headers=ws.headers()
        ),
        422,
        "recipient_not_found",
    )
    party = await make_party(client, ws, name="Synthetic Negotiating Bank", roles=["bank"])
    from_party = await create(client, ws, {**no_name, "recipient_party_id": party})
    assert from_party["recipient_name"] == "Synthetic Negotiating Bank"
    for bad in (
        body(sid, recipient_country="DEU"),
        body(sid, awb="x"),
        body(sid, courier="pigeon"),
        {**body(sid), "contents": []},
        body(sid, row(None, "", 1)),
        body(sid, row(None, "X", 100)),
    ):
        assert (await client.post(URL, json=bad, headers=ws.headers())).status_code == 422
    # A PATCH that brings in another shipment's document or set is refused the same way.
    made = await create(client, ws, body(sid))
    one = f"{URL}/{made['id']}"
    problem(
        await client.patch(
            one, json={"contents": [row(foreign["id"], "F")]}, headers=if_match(ws.headers(), 1)
        ),
        422,
        "dispatch_document_foreign",
    )
    problem(
        await client.patch(
            one, json={"document_set_id": foreign_set["id"]}, headers=if_match(ws.headers(), 1)
        ),
        422,
        "dispatch_set_foreign",
    )
    problem(
        await client.patch(one, json={"courier": "other"}, headers=if_match(ws.headers(), 1)),
        422,
        "courier_name_required",
    )


# ---------------------------------------------------------------- AC3


async def test_ac3_transitions(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = str((await make_shipment(client, ws))["id"])
    made = await create(client, ws, body(sid))
    one = f"{URL}/{made['id']}"
    sent = await ok(
        await client.patch(one, json={"status": "sent"}, headers=if_match(ws.headers(), 1))
    )
    assert (sent["status"], sent["version"], sent["delivered_at"]) == ("sent", 2, None)
    stamped = datetime.fromisoformat(sent["sent_at"])
    assert abs((clock.now() - stamped).total_seconds()) < 600
    # Backwards: 409 before the version is looked at (version 1 is stale).
    for target in ("prepared",):
        problem(
            await client.patch(one, json={"status": target}, headers=if_match(ws.headers(), 1)),
            409,
            "dispatch_transition_invalid",
        )
    # Dates the status doesn't have: 422.
    problem(
        await client.patch(
            one, json={"delivered_at": "2026-12-12T09:00:00Z"}, headers=if_match(ws.headers(), 2)
        ),
        422,
        "dispatch_dates_invalid",
    )
    problem(
        await client.patch(
            one,
            json={"status": "delivered", "delivered_at": "2000-01-01T00:00:00Z"},
            headers=if_match(ws.headers(), 2),
        ),
        422,
        "dispatch_dates_invalid",
    )
    delivered = await ok(
        await client.patch(
            one,
            json={"status": "delivered", "delivered_at": "2099-01-01T09:00:00Z"},
            headers=if_match(ws.headers(), 2),
        )
    )
    assert delivered["status"] == "delivered"
    assert delivered["sent_at"] == sent["sent_at"]
    assert delivered["delivered_at"].startswith("2099-01-01T09:00:00")
    for target in ("prepared", "sent", "returned"):
        problem(
            await client.patch(one, json={"status": target}, headers=if_match(ws.headers(), 3)),
            409,
            "dispatch_transition_invalid",
        )
    events, audit = await subject_rows(ws, made["id"])
    assert events == [
        "courier_dispatch.created",
        "courier_dispatch.sent",
        "courier_dispatch.delivered",
    ]
    assert audit == ["create", "update", "update"]

    # Skipping `sent` is refused; `sent_at` is given at the move; `returned` stamps `delivered_at`.
    second = await create(client, ws, body(sid, awb="BD-9988776655", courier="bluedart"))
    two = f"{URL}/{second['id']}"
    problem(
        await client.patch(two, json={"status": "delivered"}, headers=if_match(ws.headers(), 1)),
        409,
        "dispatch_transition_invalid",
    )
    moved = await ok(
        await client.patch(
            two,
            json={"status": "sent", "sent_at": "2026-12-01T08:30:00+05:30"},
            headers=if_match(ws.headers(), 1),
        )
    )
    assert datetime.fromisoformat(moved["sent_at"]) == datetime(2026, 12, 1, 3, 0, tzinfo=UTC)
    back = await ok(
        await client.patch(two, json={"status": "returned"}, headers=if_match(ws.headers(), 2))
    )
    assert back["status"] == "returned"
    assert back["delivered_at"] is not None


# ---------------------------------------------------------------- AC4


async def test_ac4_list(client: httpx.AsyncClient, ws: Workspace) -> None:
    sid = str((await make_shipment(client, ws))["id"])
    other = str((await make_shipment(client, ws))["id"])
    first = await create(client, ws, body(sid, awb="AWB-0001"))
    second = await create(client, ws, body(sid, awb="AWB-0002"))
    third = await create(client, ws, body(sid, awb="AWB-0003"))
    elsewhere = await create(client, ws, body(other, awb="AWB-0004"))
    page = await ok(await client.get(f"{URL}?shipment_id={sid}&limit=2", headers=ws.headers()))
    assert [d["id"] for d in page["items"]] == [third["id"], second["id"]]
    assert page["next_cursor"]
    rest = await ok(
        await client.get(
            f"{URL}?shipment_id={sid}&limit=2&cursor={page['next_cursor']}", headers=ws.headers()
        )
    )
    assert [d["id"] for d in rest["items"]] == [first["id"]]
    assert rest["next_cursor"] is None
    everything = await ok(await client.get(URL, headers=ws.headers()))
    assert [d["id"] for d in everything["items"]] == [
        elsewhere["id"],
        third["id"],
        second["id"],
        first["id"],
    ]
    assert (await client.get(f"{URL}?limit=0", headers=ws.headers())).status_code == 422
    # Archived ones leave the list.
    assert (
        await client.delete(f"{URL}/{second['id']}", headers=if_match(ws.headers(), 1))
    ).status_code == 204
    after = await ok(await client.get(f"{URL}?shipment_id={sid}", headers=ws.headers()))
    assert [d["id"] for d in after["items"]] == [third["id"], first["id"]]


async def test_a_member_limited_to_an_entity_sees_only_its_dispatches(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    sid = str((await make_shipment(client, ws))["id"])
    dxb = await dubai_entity(client, ws)
    customer = await make_party(client, ws)
    r = await client.post(
        f"{API}/shipments",
        json=shipment_body(customer),
        headers={**ws.headers(), "X-Entity-Id": dxb["id"]},
    )
    dubai_sid = str((await ok(r, 201))["id"])
    home = await create(client, ws, body(sid))
    dubai = await create(client, ws, body(dubai_sid, awb="DXB-123456"))
    ops, member_id = await member_headers(client, ws, Role.OPS)
    await ok(
        await client.put(
            f"{API}/workspace/members/{member_id}/entities",
            json={"entity_ids": [dxb["id"]]},
            headers=ws.headers(),
        )
    )
    listed = await ok(await client.get(URL, headers=ops))
    assert [d["id"] for d in listed["items"]] == [dubai["id"]]
    problem(await client.get(f"{URL}/{home['id']}", headers=ops), 404)
    problem(
        await client.patch(f"{URL}/{home['id']}", json={"note": "x"}, headers=if_match(ops, 1)),
        404,
    )
    await ok(await client.get(f"{URL}/{dubai['id']}", headers=ops))
    # Nor can the member record one on a shipment of an entity it can't see.
    problem(await client.post(URL, json=body(sid), headers=ops), 422, "shipment_not_found")


# ---------------------------------------------------------------- AC5


async def test_ac5_concurrency_tenant_permissions(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    sid = str((await make_shipment(client, ws))["id"])
    made = await create(client, ws, body(sid))
    one = f"{URL}/{made['id']}"
    patch = {"note": "Courier Monday"}
    # If-Match: required (428) and checked (412) on PATCH and DELETE.
    problem(await client.patch(one, json=patch, headers=ws.headers()), 428)
    problem(await client.patch(one, json=patch, headers=if_match(ws.headers(), 9)), 412)
    problem(await client.delete(one, headers=ws.headers()), 428)
    problem(await client.delete(one, headers=if_match(ws.headers(), 9)), 412)
    updated = await ok(await client.patch(one, json=patch, headers=if_match(ws.headers(), 1)))
    assert (updated["version"], updated["note"]) == (2, "Courier Monday")
    # Idempotency-Key: the same key with another body is refused, not replayed.
    keyed = {**ws.headers(), "Idempotency-Key": "cd-key"}
    await ok(await client.post(URL, json=body(sid), headers=keyed), 201)
    assert (
        await client.post(URL, json=body(sid, awb="OTHER-1234"), headers=keyed)
    ).status_code in (409, 422)

    # Viewers read, never write.
    viewer = await ws.add_member(Role.VIEWER)
    await ok(await client.get(one, headers=viewer))
    await ok(await client.get(URL, headers=viewer))
    problem(await client.post(URL, json=body(sid), headers=viewer), 403)
    problem(await client.patch(one, json=patch, headers=if_match(viewer, 2)), 403)
    problem(await client.delete(one, headers=if_match(viewer, 2)), 403)

    # Another workspace sees nothing and can't touch it.
    problem(await client.get(one, headers=other_ws.headers()), 404)
    problem(await client.patch(one, json=patch, headers=if_match(other_ws.headers(), 2)), 404)
    problem(await client.delete(one, headers=if_match(other_ws.headers(), 2)), 404)
    assert (await ok(await client.get(URL, headers=other_ws.headers())))["items"] == []
    problem(
        await client.post(URL, json=body(sid), headers=other_ws.headers()),
        422,
        "shipment_not_found",
    )
    # RLS: the other tenant's session counts no rows.
    for tenant, expected in ((ws, 1), (other_ws, 0)):
        async with tenant_session(ctx_for(tenant), tenant.sessions) as session:
            count = await session.scalar(
                select(func.count())
                .select_from(CourierDispatch)
                .where(CourierDispatch.id == uuid.UUID(made["id"]))
            )
        assert count == expected

    # Archive: 204, then 409 `dispatch_archived` for writes (before the version), gone from lists.
    assert (await client.delete(one, headers=if_match(ws.headers(), 2))).status_code == 204
    archived = await ok(await client.get(one, headers=ws.headers()))
    assert archived["archived_at"]
    assert archived["version"] == 3
    problem(
        await client.patch(one, json=patch, headers=if_match(ws.headers(), 2)),
        409,
        "dispatch_archived",
    )
    problem(await client.delete(one, headers=if_match(ws.headers(), 3)), 409, "dispatch_archived")
    assert made["id"] not in [
        d["id"]
        for d in (await ok(await client.get(f"{URL}?shipment_id={sid}", headers=ws.headers())))[
            "items"
        ]
    ]
    events, audit = await subject_rows(ws, made["id"])
    assert events == [
        "courier_dispatch.created",
        "courier_dispatch.updated",
        "courier_dispatch.archived",
    ]
    assert audit == ["create", "update", "archive"]
