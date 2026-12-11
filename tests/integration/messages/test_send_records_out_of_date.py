"""A sent message remembers which attachments were out of date when the person sent (#681).

Sending is never blocked: the ids are stored on the message and in the approval payload, and the
attachment reads `out_of_date` as it was at send time, not as it is now.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
from sqlalchemy import text

from app.db.session import tenant_session
from tests.integration.compose.support import GENERATED, generate, world
from tests.integration.conftest import Workspace
from tests.integration.messages.support import API, Buyer, buyer, ok
from tests.integration.payments.money_support import ctx
from tests.synthetic_documents import pdf

OLD_DATE = "2020-01-01"


async def sql(ws: Workspace, statement: str, **params: Any) -> list[Any]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        result = await s.execute(text(statement), params)
        return list(result.all()) if result.returns_rows else []


def message(b: Buyer, shipment_id: str, document_ids: list[str]) -> dict[str, Any]:
    return {
        "subject_type": "shipment",
        "subject_id": shipment_id,
        "channel": "email",
        "party_id": b.party,
        "contact_ids": [b.email_contact],
        "subject": "Documents for your order",
        "body": "Dear Anna, please find the documents for your order. Regards",
        "confirm_first_contact": True,
        "document_ids": document_ids,
    }


async def flagged_and_current(
    client: httpx.AsyncClient, ws: Workspace, shipment_id: str
) -> tuple[dict[str, Any], dict[str, Any]]:
    """An issued, out-of-date packing list and an up-to-date shipping instruction."""
    stale = await generate(client, ws, "PL", shipment_id=shipment_id, doc_date=OLD_DATE)
    await sql(
        ws,
        "UPDATE generated_documents SET status = 'issued', out_of_date = true, "
        "changed_fields = ARRAY['master.consignee_lines.0'] WHERE id = :i",
        i=uuid.UUID(stale["id"]),
    )
    fresh = await generate(client, ws, "SI", shipment_id=shipment_id, doc_date=OLD_DATE)
    return stale, fresh


async def test_the_message_remembers_out_of_date_attachments(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    b = await buyer(client, ws)
    w = await world(client, ws)
    sid = w.shipment["id"]
    stale, fresh = await flagged_and_current(client, ws, sid)

    key = {"Idempotency-Key": f"send-{uuid.uuid4().hex}"}
    payload = message(b, sid, [stale["document_id"], fresh["document_id"]])
    r = await client.post(f"{API}/messages", json=payload, headers={**ws.headers(), **key})
    sent = await ok(r, 201)  # not blocked
    flags = {a["document_id"]: a["out_of_date"] for a in sent["attachments"]}
    assert flags == {stale["document_id"]: True, fresh["document_id"]: False}
    approval = await sql(
        ws, "SELECT payload FROM approvals WHERE id = :i", i=uuid.UUID(sent["approval_id"])
    )
    assert approval[0][0]["out_of_date_document_ids"] == [stale["document_id"]]

    # Reissued later: the message still says what was true when it was sent.
    new = await client.post(
        f"{GENERATED}/{stale['id']}/reissue",
        headers={**ws.headers(), "If-Match": 'W/"1"'},
    )
    assert new.status_code == 201, new.text
    stored = await sql(
        ws,
        "SELECT out_of_date_document_ids FROM outbound_messages WHERE id = :i",
        i=uuid.UUID(sent["id"]),
    )
    assert [str(i) for i in stored[0][0]] == [stale["document_id"]]

    # Read again after the reissue (the send, replayed): the flag is the send-time one.
    again = await ok(
        await client.post(f"{API}/messages", json=payload, headers={**ws.headers(), **key}), 201
    )
    assert again["id"] == sent["id"]
    assert {a["document_id"]: a["out_of_date"] for a in again["attachments"]} == flags

    # A message with only up-to-date files records nothing.
    clean = await ok(
        await client.post(
            f"{API}/messages",
            json=message(b, sid, [fresh["document_id"]]),
            headers=ws.headers(),
        ),
        201,
    )
    assert [a["out_of_date"] for a in clean["attachments"]] == [False]
    none = await sql(
        ws,
        "SELECT out_of_date_document_ids FROM outbound_messages WHERE id = :i",
        i=uuid.UUID(clean["id"]),
    )
    assert none[0][0] == []


async def test_a_document_set_send_records_its_out_of_date_items(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    b = await buyer(client, ws)
    w = await world(client, ws)
    sid = w.shipment["id"]
    stale, fresh = await flagged_and_current(client, ws, sid)
    made = await ok(
        await client.post(
            f"{API}/document-sets",
            json={
                "name": "Presentation",
                "shipment_id": sid,
                "purpose": "buyer",
                "items": [{"document_id": d["document_id"]} for d in (stale, fresh)],
            },
            headers=ws.headers(),
        ),
        201,
    )
    # Stand in for the merge (it needs PDF items): any current PDF of the shipment is the file.
    merged = await ok(
        await client.post(
            f"{API}/documents",
            files={"file": ("set.pdf", pdf((("merged",),)), "application/pdf")},
            data={"document_type_code": "BL", "shipment_id": sid},
            headers=ws.headers(),
        ),
        201,
    )
    await sql(
        ws,
        "UPDATE document_sets SET status = 'merged', merged_document_id = :m WHERE id = :i",
        m=uuid.UUID(merged["id"]),
        i=uuid.UUID(made["id"]),
    )
    sent = await ok(
        await client.post(
            f"{API}/document-sets/{made['id']}/send",
            json={
                "recipient_party_id": b.party,
                "recipient_contact_ids": [b.email_contact],
                "confirm_first_contact": True,
            },
            headers=ws.headers(),
        ),
        202,
    )
    assert [a["out_of_date"] for a in sent["attachments"]] == [True]
    stored = await sql(
        ws,
        "SELECT out_of_date_document_ids FROM outbound_messages WHERE id = :i",
        i=uuid.UUID(sent["id"]),
    )
    assert {str(i) for i in stored[0][0]} == {merged["id"], stale["document_id"]}


async def test_the_log_shows_out_of_date_when_sent_per_attachment(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    b = await buyer(client, ws)
    w = await world(client, ws)
    sid = w.shipment["id"]
    stale, fresh = await flagged_and_current(client, ws, sid)
    upload = await ok(
        await client.post(
            f"{API}/documents",
            files={"file": ("bl.pdf", pdf((("a bill",),)), "application/pdf")},
            data={"document_type_code": "BL", "shipment_id": sid},
            headers=ws.headers(),
        ),
        201,
    )
    ids = [stale["document_id"], fresh["document_id"], upload["id"]]
    await ok(
        await client.post(f"{API}/messages", json=message(b, sid, ids), headers=ws.headers()), 201
    )
    # Reissue later: the log keeps the send-time value.
    new = await client.post(
        f"{GENERATED}/{stale['id']}/reissue", headers={**ws.headers(), "If-Match": 'W/"1"'}
    )
    assert new.status_code == 201, new.text
    url = f"{API}/messages?subject_type=shipment&subject_id={sid}"
    log = await ok(await client.get(url, headers=ws.headers()))
    (entry,) = [e for e in log["items"] if e["direction"] == "outbound"]
    flags = {a["document_id"]: a["out_of_date_when_sent"] for a in entry["attachments"]}
    assert flags == {ids[0]: True, ids[1]: False, ids[2]: None}
    assert [a["document_id"] for a in entry["attachments"]] == ids
    assert entry["attachment_count"] == 3
    # Tenant isolation is unchanged.
    other = await client.get(url, headers=other_ws.headers())
    assert other.status_code in (403, 404) or other.json()["items"] == []


async def test_a_superseded_item_does_not_warn_at_send(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """#1045: an item reissued on its own leaves the set holding its old, superseded version
    (still flagged in the database). The set shows nothing out of date, a set reissue answers
    409, and sending the merged file warns about nothing either."""
    b = await buyer(client, ws)
    w = await world(client, ws)
    sid = w.shipment["id"]
    stale, fresh = await flagged_and_current(client, ws, sid)
    made = await ok(
        await client.post(
            f"{API}/document-sets",
            json={
                "name": "Presentation",
                "shipment_id": sid,
                "purpose": "buyer",
                "items": [{"document_id": d["document_id"]} for d in (stale, fresh)],
            },
            headers=ws.headers(),
        ),
        201,
    )
    reissued = await client.post(
        f"{GENERATED}/{stale['id']}/reissue", headers={**ws.headers(), "If-Match": 'W/"1"'}
    )
    assert reissued.status_code == 201, reissued.text
    old = await sql(
        ws,
        "SELECT d.is_current, g.out_of_date FROM documents d "
        "JOIN generated_documents g ON g.document_id = d.id WHERE d.id = :i",
        i=uuid.UUID(stale["document_id"]),
    )
    assert tuple(old[0]) == (False, True)

    read = await ok(await client.get(f"{API}/document-sets/{made['id']}", headers=ws.headers()))
    assert [(i["out_of_date"], i["changed_fields"]) for i in read["items"]] == [
        (False, []),
        (False, []),
    ]
    nothing = await client.post(
        f"{API}/document-sets/{made['id']}/reissue",
        headers={**ws.headers(), "If-Match": f'W/"{read["version"]}"'},
    )
    assert nothing.status_code == 409, nothing.text
    assert nothing.json()["details"]["code"] == "nothing_out_of_date"

    merged = await ok(
        await client.post(
            f"{API}/documents",
            files={"file": ("set.pdf", pdf((("merged",),)), "application/pdf")},
            data={"document_type_code": "BL", "shipment_id": sid},
            headers=ws.headers(),
        ),
        201,
    )
    await sql(
        ws,
        "UPDATE document_sets SET status = 'merged', merged_document_id = :m WHERE id = :i",
        m=uuid.UUID(merged["id"]),
        i=uuid.UUID(made["id"]),
    )
    sent = await ok(
        await client.post(
            f"{API}/document-sets/{made['id']}/send",
            json={
                "recipient_party_id": b.party,
                "recipient_contact_ids": [b.email_contact],
                "confirm_first_contact": True,
            },
            headers=ws.headers(),
        ),
        202,
    )
    assert [a["out_of_date"] for a in sent["attachments"]] == [False]
    stored = await sql(
        ws,
        "SELECT out_of_date_document_ids FROM outbound_messages WHERE id = :i",
        i=uuid.UUID(sent["id"]),
    )
    assert stored[0][0] == []
