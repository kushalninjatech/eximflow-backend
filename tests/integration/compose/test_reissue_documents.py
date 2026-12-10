"""Reissue out-of-date documents, one or a whole document set (#681, ADR 0711).

Documents are issued and flagged straight in the database (the finalise and the staleness timer
have their own tests); what is under test is the reissue itself: a new `proposed` version in the
same lineage drawn from today's master data, the preconditions, the set swap and its rollback.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
from sqlalchemy import text

from app.core.constants import Role
from app.db.session import tenant_session
from tests.integration.compose.support import GENERATED, World, generate, get, world
from tests.integration.conftest import Workspace
from tests.integration.payments.money_support import ctx
from tests.integration.platform_access.support import assign, create_role, member_id

API = "/api/v1"
SETS = f"{API}/document-sets"
OLD_DATE = "2020-01-01"
NEW_CONSIGNEE = "Synthetic Receivers BV"


def match(version: int) -> dict[str, str]:
    return {"If-Match": f'W/"{version}"'}


async def sql(ws: Workspace, statement: str, **params: Any) -> list[Any]:
    async with tenant_session(ctx(ws), ws.sessions) as s:
        result = await s.execute(text(statement), params)
        return list(result.all()) if result.returns_rows else []


async def issue_and_flag(ws: Workspace, generated_id: str, *, flag: bool = True) -> None:
    await sql(
        ws,
        "UPDATE generated_documents SET status = 'issued', out_of_date = :f, "
        "changed_fields = CASE WHEN :f THEN ARRAY['master.consignee_lines.0'] "
        "ELSE ARRAY[]::varchar[] END WHERE id = :i",
        i=uuid.UUID(generated_id),
        f=flag,
    )


async def change_consignee(client: httpx.AsyncClient, ws: Workspace, shipment_id: str) -> None:
    url = f"{API}/shipments/{shipment_id}"
    current = await get(client, ws, url)
    r = await client.patch(
        url,
        json={"consignee_text": f"{NEW_CONSIGNEE}\nQuay 9, Rotterdam"},
        headers={**ws.headers(), **match(current["version"])},
    )
    assert r.status_code == 200, r.text


async def issued(
    client: httpx.AsyncClient, ws: Workspace, w: World, doc_type: str = "CI", *, flag: bool = True
) -> dict[str, Any]:
    gen = await generate(client, ws, doc_type, shipment_id=w.shipment["id"], doc_date=OLD_DATE)
    await issue_and_flag(ws, gen["id"], flag=flag)
    return gen


async def reissue(
    client: httpx.AsyncClient,
    ws: Workspace,
    generated_id: str,
    *,
    version: int = 1,
    body: dict[str, Any] | None = None,
    **headers: str,
) -> httpx.Response:
    return await client.post(
        f"{GENERATED}/{generated_id}/reissue",
        json=body,
        headers={**ws.headers(), **match(version), **headers},
    )


async def count(ws: Workspace, table: str, **where: Any) -> int:
    clause = " AND ".join(f"{k} = :{k}" for k in where) or "true"
    rows = await sql(ws, f"SELECT count(*) FROM {table} WHERE {clause}", **where)
    return int(rows[0][0])


# ---------------------------------------------------------------- AC1


async def test_reissue_an_out_of_date_invoice(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    sid = w.shipment["id"]
    old = await issued(client, ws, w)
    await sql(
        ws,
        "UPDATE generated_documents SET overrides = CAST(:o AS jsonb) WHERE id = :i",
        i=uuid.UUID(old["id"]),
        o='{"master.lines.0.marks": "X"}',
    )
    await change_consignee(client, ws, sid)
    detail = await get(client, ws, f"{GENERATED}/{old['id']}")
    assert detail["version"] == 1

    r = await reissue(client, ws, old["id"])
    assert r.status_code == 201, r.text
    body = r.json()
    new = body["generated_document"]
    assert r.headers["etag"] == 'W/"1"'
    assert new["status"] == "proposed"
    assert new["id"] != old["id"]
    assert new["lineage_id"] == old["lineage_id"]
    assert new["document_type_code"] == "CI"
    assert new["version"] == 1
    assert new["out_of_date"] is False
    assert body["dropped_overrides"] == ["master.lines.0.marks"]
    html = await client.get(f"{GENERATED}/{new['id']}/html", headers=ws.headers())
    assert NEW_CONSIGNEE in html.text
    # The old version is history now: still issued, no longer current.
    assert (await get(client, ws, f"{GENERATED}/{old['id']}"))["status"] == "issued"
    current = await sql(
        ws, "SELECT is_current FROM documents WHERE id = :i", i=uuid.UUID(old["document_id"])
    )
    assert current[0][0] is False
    assert await count(ws, "audit_log", action="generated_document.reissued") == 1
    audit = await sql(
        ws,
        "SELECT subject_id, changes FROM audit_log WHERE action = 'generated_document.reissued'",
    )
    assert str(audit[0][0]) == new["id"]
    assert audit[0][1]["from_generated_document_id"] == old["id"]
    assert audit[0][1]["out_of_date"] is True
    events = await sql(
        ws, "SELECT subject_id, payload FROM domain_events WHERE type = 'document.reissued'"
    )
    assert len(events) == 1
    assert str(events[0][0]) == new["document_id"]
    assert events[0][1] == {
        "generated_document_id": new["id"],
        "previous_generated_document_id": old["id"],
        "document_type_code": "CI",
        "shipment_id": sid,
        "was_out_of_date": True,
    }


async def test_reissue_an_up_to_date_document_with_a_new_date(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    old = await issued(client, ws, w, flag=False)
    r = await reissue(client, ws, old["id"], body={"doc_date": "2021-02-03"})
    assert r.status_code == 201, r.text
    assert r.json()["generated_document"]["doc_date"] == "2021-02-03"
    event = await sql(ws, "SELECT payload FROM domain_events WHERE type = 'document.reissued'")
    assert event[0][0]["was_out_of_date"] is False


# ---------------------------------------------------------------- AC2


async def test_reissue_preconditions(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    sid = w.shipment["id"]
    proposed = await generate(client, ws, "CI", shipment_id=sid, doc_date=OLD_DATE)
    r = await reissue(client, ws, proposed["id"])
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "document_not_issued"

    await issue_and_flag(ws, proposed["id"])
    before = await count(ws, "generated_documents")
    assert (await reissue(client, ws, proposed["id"], version=7)).status_code == 412
    missing = await client.post(f"{GENERATED}/{proposed['id']}/reissue", headers=ws.headers())
    assert missing.status_code == 428
    assert await count(ws, "generated_documents") == before

    await sql(
        ws,
        "UPDATE generated_documents SET document_type_code = 'LABELS' WHERE id = :i",
        i=uuid.UUID(proposed["id"]),
    )
    r = await reissue(client, ws, proposed["id"])
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "reissue_not_supported"
    await sql(
        ws,
        "UPDATE generated_documents SET document_type_code = 'CI' WHERE id = :i",
        i=uuid.UUID(proposed["id"]),
    )

    newer = await generate(client, ws, "CI", shipment_id=sid, doc_date="2020-02-02")
    assert newer["lineage_id"] == proposed["lineage_id"]
    r = await reissue(client, ws, proposed["id"])
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "document_superseded"


async def test_reissue_is_idempotent(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    old = await issued(client, ws, w)
    key = {"Idempotency-Key": f"reissue-{uuid.uuid4().hex}"}
    first = await reissue(client, ws, old["id"], **key)
    second = await reissue(client, ws, old["id"], **key)
    assert first.status_code == 201, first.text
    assert second.status_code == 201, second.text
    assert first.json()["generated_document"]["id"] == second.json()["generated_document"]["id"]
    assert await count(ws, "generated_documents", lineage_id=uuid.UUID(old["lineage_id"])) == 2
    assert await count(ws, "domain_events", type="document.reissued") == 1


# ---------------------------------------------------------------- AC3, AC4: document sets


async def a_set(
    client: httpx.AsyncClient, ws: Workspace, w: World
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """CI and PL issued and out of date, SI not issued, in this order (originals 3/2, 1/0, 2/1)."""
    docs = {
        "CI": await issued(client, ws, w, "CI"),
        "PL": await issued(client, ws, w, "PL"),
        "SI": await generate(client, ws, "SI", shipment_id=w.shipment["id"], doc_date=OLD_DATE),
    }
    items = [
        {"document_id": docs["CI"]["document_id"], "originals": 3, "copies": 2},
        {"document_id": docs["PL"]["document_id"], "originals": 1, "copies": 0},
        {"document_id": docs["SI"]["document_id"], "originals": 2, "copies": 1},
    ]
    r = await client.post(
        SETS,
        json={
            "name": "Presentation",
            "shipment_id": w.shipment["id"],
            "purpose": "buyer",
            "items": items,
        },
        headers=ws.headers(),
    )
    assert r.status_code == 201, r.text
    return r.json(), docs


async def test_set_items_show_out_of_date(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    made, docs = await a_set(client, ws, w)
    read = await get(client, ws, f"{SETS}/{made['id']}")
    flags = {i["document_id"]: i for i in read["items"]}
    ci = flags[docs["CI"]["document_id"]]
    assert ci["out_of_date"] is True
    assert ci["changed_fields"] == ["master.consignee_lines.0"]
    si = flags[docs["SI"]["document_id"]]
    assert si["out_of_date"] is False
    assert si["changed_fields"] == []


async def test_reissue_a_document_set(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    await change_consignee(client, ws, w.shipment["id"])
    made, docs = await a_set(client, ws, w)
    await sql(
        ws, "UPDATE document_sets SET status = 'merged' WHERE id = :i", i=uuid.UUID(made["id"])
    )
    r = await client.post(
        f"{SETS}/{made['id']}/reissue", headers={**ws.headers(), **match(made["version"])}
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert r.headers["etag"] == f'W/"{made["version"] + 1}"'
    pairs = {p["previous_document_id"]: p for p in body["reissued"]}
    assert set(pairs) == {docs["CI"]["document_id"], docs["PL"]["document_id"]}
    read = body["document_set"]
    assert read["status"] == "draft"
    assert read["version"] == made["version"] + 1
    assert [
        (i["position"], i["originals"], i["copies"], i["document_type_code"]) for i in read["items"]
    ] == [(1, 3, 2, "CI"), (2, 1, 0, "PL"), (3, 2, 1, "SI")]
    assert [i["document_id"] for i in read["items"]] == [
        pairs[docs["CI"]["document_id"]]["document_id"],
        pairs[docs["PL"]["document_id"]]["document_id"],
        docs["SI"]["document_id"],
    ]
    for pair in pairs.values():
        new = await get(client, ws, f"{GENERATED}/{pair['generated_document_id']}")
        assert new["status"] == "proposed"
        assert new["document_id"] == pair["document_id"]
    assert await count(ws, "domain_events", type="document.reissued") == 2
    updated = await sql(ws, "SELECT payload FROM domain_events WHERE type = 'document_set.updated'")
    assert updated[-1][0]["reissued"] == 2


async def test_set_with_nothing_out_of_date_is_409(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    w = await world(client, ws)
    made, _ = await a_set(client, ws, w)
    await sql(ws, "UPDATE generated_documents SET out_of_date = false")
    r = await client.post(
        f"{SETS}/{made['id']}/reissue", headers={**ws.headers(), **match(made["version"])}
    )
    assert r.status_code == 409, r.text
    assert r.json()["details"]["code"] == "nothing_out_of_date"
    stale = await client.post(f"{SETS}/{made['id']}/reissue", headers={**ws.headers(), **match(9)})
    assert stale.status_code == 412


async def test_a_failing_item_rolls_back_the_set(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    await change_consignee(client, ws, w.shipment["id"])
    made, docs = await a_set(client, ws, w)
    # The second item can't be reissued; the first one already was when it fails.
    await sql(
        ws,
        "UPDATE generated_documents SET document_type_code = 'LABELS' WHERE id = :i",
        i=uuid.UUID(docs["PL"]["id"]),
    )
    before = await count(ws, "generated_documents")
    r = await client.post(
        f"{SETS}/{made['id']}/reissue", headers={**ws.headers(), **match(made["version"])}
    )
    assert r.status_code == 422, r.text
    assert r.json()["details"]["document_id"] == docs["PL"]["document_id"]
    assert await count(ws, "generated_documents") == before
    again = await get(client, ws, f"{SETS}/{made['id']}")
    assert again["version"] == made["version"]
    assert [i["document_id"] for i in again["items"]] == [i["document_id"] for i in made["items"]]


# ---------------------------------------------------------------- AC6


async def test_other_tenant_gets_404(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    w = await world(client, ws)
    old = await issued(client, ws, w)
    made, _ = await a_set(client, ws, await world(client, ws))
    before = await count(ws, "generated_documents")
    r = await reissue(client, other_ws, old["id"])
    assert r.status_code == 404
    r = await client.post(
        f"{SETS}/{made['id']}/reissue", headers={**other_ws.headers(), **match(1)}
    )
    assert r.status_code == 404
    assert await count(ws, "generated_documents") == before


async def test_reissue_needs_documents_write(client: httpx.AsyncClient, ws: Workspace) -> None:
    w = await world(client, ws)
    old = await issued(client, ws, w)
    made, _ = await a_set(client, ws, await world(client, ws))
    role = await create_role(
        client, ws, {"name": "Master data only", "permissions": ["tenant:read", "master:read"]}
    )
    member = await ws.add_member(Role.SALES)
    assert (
        await assign(client, ws, await member_id(client, ws, member), str(role["id"]))
    ).status_code == 200
    r = await client.post(f"{GENERATED}/{old['id']}/reissue", headers={**member, **match(1)})
    assert r.status_code == 403, r.text
    r = await client.post(f"{SETS}/{made['id']}/reissue", headers={**member, **match(1)})
    assert r.status_code == 403, r.text
