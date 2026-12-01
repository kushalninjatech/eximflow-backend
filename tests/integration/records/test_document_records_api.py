"""Documents as records over HTTP (ADR 0094): attach to any record, edit metadata with If-Match,
archive the whole document, and every refusal on the way."""

from __future__ import annotations

import uuid
from typing import Any

import httpx

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.records.conftest import API, ok, party, shipment
from tests.synthetic_documents import pdf

DOCS = f"{API}/documents"


async def upload(
    client: httpx.AsyncClient,
    ws: Workspace,
    *,
    lines: tuple[str, ...] = ("Synthetic certificate",),
    headers: dict[str, str] | None = None,
    **data: str,
) -> httpx.Response:
    return await client.post(
        DOCS,
        files={"file": ("doc.pdf", pdf((lines,)), "application/pdf")},
        data=data,
        headers=headers or ws.headers(),
    )


async def etag(client: httpx.AsyncClient, ws: Workspace, document_id: str) -> str:
    r = await client.get(f"{DOCS}/{document_id}", headers=ws.headers())
    assert r.status_code == 200, r.text
    return r.headers["etag"]


async def patch(
    client: httpx.AsyncClient,
    ws: Workspace,
    document_id: str,
    body: dict[str, Any],
    *,
    tag: str | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    h = dict(headers or ws.headers())
    h["If-Match"] = tag or await etag(client, ws, document_id)
    return await client.patch(f"{DOCS}/{document_id}", json=body, headers=h)


# ---------------------------------------------------------------- attach to any record


async def test_a_document_attaches_to_a_party_through_a_file_link(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await party(client, ws)
    r = await upload(
        client, ws, subject_type="party", subject_id=p["id"], document_type_code="OTHER"
    )
    doc = await ok(r, 201)
    assert doc["shipment_id"] is None
    files = await ok(
        await client.get(
            f"{API}/files?subject_type=party&subject_id={p['id']}", headers=ws.headers()
        )
    )
    assert [f["document_id"] for f in files["items"]] == [doc["id"]]
    # The same file again on the same party is the same document (200).
    again = await upload(
        client, ws, subject_type="party", subject_id=p["id"], document_type_code="OTHER"
    )
    assert again.status_code == 200
    assert again.json()["id"] == doc["id"]


async def test_a_shipment_subject_uses_the_document_column(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await shipment(client, ws)
    doc = await ok(
        await upload(
            client, ws, subject_type="shipment", subject_id=s["id"], document_type_code="BL"
        ),
        201,
    )
    assert doc["shipment_id"] == s["id"]


async def test_subject_refusals(client: httpx.AsyncClient, ws: Workspace) -> None:
    s = await shipment(client, ws)
    # Half a subject.
    r = await upload(client, ws, subject_type="party")
    assert r.status_code == 422
    # A subject and the old columns together.
    r = await upload(
        client, ws, subject_type="party", subject_id=str(uuid.uuid4()), shipment_id=s["id"]
    )
    assert r.status_code == 422
    # A record that isn't there.
    r = await upload(client, ws, subject_type="party", subject_id=str(uuid.uuid4()))
    assert r.status_code == 404
    # No access to that kind of record: invoices need finance.
    ops = await ws.add_member(Role.OPERATIONS)
    r = await upload(client, ws, subject_type="invoice", subject_id=str(uuid.uuid4()), headers=ops)
    assert r.status_code == 403


# ---------------------------------------------------------------- edit metadata


async def test_metadata_edit_with_if_match_and_audit(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await shipment(client, ws)
    issuer = await party(client, ws, roles=["other"])
    doc = await ok(await upload(client, ws), 201)
    tag = await etag(client, ws, doc["id"])
    assert tag == 'W/"1"'
    r = await patch(
        client,
        ws,
        doc["id"],
        {
            "document_type_code": "coo",
            "doc_number": "COO-77",
            "issued_on": "2026-11-28",
            "issuer_party_id": issuer["id"],
            "shipment_id": s["id"],
        },
        tag=tag,
    )
    body = await ok(r)
    assert r.headers["etag"] == 'W/"2"'
    assert body["document_type_code"] == "COO"
    assert body["doc_number"] == "COO-77"
    assert body["issuer_party_id"] == issuer["id"]
    assert body["shipment_id"] == s["id"]
    # The shipment lists it now.
    listed = await ok(await client.get(f"{DOCS}?shipment_id={s['id']}", headers=ws.headers()))
    assert [d["id"] for d in listed["items"]] == [doc["id"]]
    audit = await ok(
        await client.get(
            f"{API}/audit?subject_type=document&subject_id={doc['id']}", headers=ws.headers()
        )
    )
    assert any(e["action"] == "update" for e in audit["items"])
    # Stale and missing ETags.
    stale = await patch(client, ws, doc["id"], {"doc_number": "X"}, tag='W/"1"')
    assert stale.status_code == 412
    r = await client.patch(f"{DOCS}/{doc['id']}", json={"doc_number": "X"}, headers=ws.headers())
    assert r.status_code == 428
    # Clearing a field with null.
    cleared = await ok(await patch(client, ws, doc["id"], {"issuer_party_id": None}))
    assert cleared["issuer_party_id"] is None


async def test_metadata_refusals(client: httpx.AsyncClient, ws: Workspace) -> None:
    doc = await ok(await upload(client, ws), 201)
    # Nothing to change, an unknown type, a link to a missing record, an unknown issuer.
    assert (await patch(client, ws, doc["id"], {})).status_code == 422
    r = await patch(client, ws, doc["id"], {"document_type_code": "NOPE"})
    assert r.status_code == 422
    r = await patch(client, ws, doc["id"], {"shipment_id": str(uuid.uuid4())})
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "linked_record"
    r = await patch(client, ws, doc["id"], {"issuer_party_id": str(uuid.uuid4())})
    assert r.status_code == 422
    # Unknown fields are an error, not ignored.
    r = await patch(client, ws, doc["id"], {"sha256": "0" * 64})
    assert r.status_code == 422
    # Permissions and other workspaces.
    viewer = await ws.add_member(Role.VIEWER)
    r = await patch(client, ws, doc["id"], {"doc_number": "X"}, headers=viewer)
    assert r.status_code == 403
    assert (
        await client.patch(
            f"{DOCS}/{uuid.uuid4()}",
            json={"doc_number": "X"},
            headers={**ws.headers(), "If-Match": 'W/"1"'},
        )
    ).status_code == 404


async def test_one_current_document_per_record_and_type(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await shipment(client, ws)
    first = await ok(
        await upload(client, ws, lines=("one",), document_type_code="BL", shipment_id=s["id"]), 201
    )
    other = await ok(await upload(client, ws, lines=("two",), document_type_code="BL"), 201)
    r = await patch(client, ws, other["id"], {"shipment_id": s["id"]})
    assert r.status_code == 409
    assert r.json()["details"] == {"code": "duplicate_document", "document_id": first["id"]}


async def test_only_the_current_version_is_edited_and_type_follows_the_lineage(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await shipment(client, ws)
    v1 = await ok(
        await upload(client, ws, lines=("v1",), document_type_code="BL", shipment_id=s["id"]), 201
    )
    v2 = await ok(
        await upload(client, ws, lines=("v2",), document_type_code="BL", shipment_id=s["id"]), 201
    )
    assert v2["version"] == 2
    r = await patch(client, ws, v1["id"], {"doc_number": "OLD"})
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "not_current"
    await ok(await patch(client, ws, v2["id"], {"document_type_code": "BL_DRAFT"}))
    old = await ok(await client.get(f"{DOCS}/{v1['id']}", headers=ws.headers()))
    assert old["document_type_code"] == "BL_DRAFT"


# ---------------------------------------------------------------- archive


async def test_archive_hides_the_document_and_makes_it_read_only(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await shipment(client, ws)
    doc = await ok(await upload(client, ws, document_type_code="BL", shipment_id=s["id"]), 201)
    r = await client.delete(f"{DOCS}/{doc['id']}", headers=ws.headers())
    assert r.status_code == 204
    listed = await ok(await client.get(f"{DOCS}?shipment_id={s['id']}", headers=ws.headers()))
    assert listed["items"] == []
    got = await ok(await client.get(f"{DOCS}/{doc['id']}", headers=ws.headers()))
    assert got["archived_at"] is not None
    assert got["is_current"] is False
    # Owners see archived documents when they ask; others may not ask.
    shown = await ok(
        await client.get(
            f"{DOCS}?shipment_id={s['id']}&include_archived=true", headers=ws.headers()
        )
    )
    assert [d["id"] for d in shown["items"]] == [doc["id"]]
    ops = await ws.add_member(Role.OPERATIONS)
    r = await client.get(f"{DOCS}?include_archived=true", headers=ops)
    assert r.status_code == 403
    # Read-only: edit, archive again, review, new version.
    r = await patch(client, ws, doc["id"], {"doc_number": "X"})
    assert r.status_code == 409
    assert r.json()["details"]["code"] == "subject_archived"
    assert (await client.delete(f"{DOCS}/{doc['id']}", headers=ws.headers())).status_code == 409
    r = await client.post(
        f"{DOCS}/{doc['id']}/review", json={"decision": "approve"}, headers=ws.headers()
    )
    assert r.status_code == 409
    r = await upload(client, ws, lines=("v2",), replaces_document_id=doc["id"])
    assert r.status_code == 409
    # A new upload of the same type starts a new document (the archived one isn't current).
    fresh = await ok(
        await upload(client, ws, lines=("new",), document_type_code="BL", shipment_id=s["id"]),
        201,
    )
    assert fresh["version"] == 1


async def test_archive_permissions_and_isolation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    doc = await ok(await upload(client, ws), 201)
    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.delete(f"{DOCS}/{doc['id']}", headers=viewer)).status_code == 403
    assert (
        await client.delete(f"{DOCS}/{doc['id']}", headers=other_ws.headers())
    ).status_code == 404
    r = await client.patch(
        f"{DOCS}/{doc['id']}",
        json={"doc_number": "X"},
        headers={**other_ws.headers(), "If-Match": 'W/"1"'},
    )
    assert r.status_code == 404
