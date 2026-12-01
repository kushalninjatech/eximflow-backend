"""Files on any record (upload, link, label, unlink, documents' own subject columns) and logged
interactions."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import httpx
import pytest

from app.core import clock
from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.records.conftest import API, ok, party, shipment
from tests.synthetic_documents import pdf

pytestmark = pytest.mark.asyncio
FILES = f"{API}/files"
FILE_LINKS = f"{API}/file-links"


async def _upload(
    client: httpx.AsyncClient,
    ws: Workspace,
    subject_type: str,
    subject_id: str,
    data: bytes | None = None,
    headers: dict[str, str] | None = None,
    **form: str,
) -> httpx.Response:
    return await client.post(
        FILES,
        files={"file": ("signed-contract.pdf", data or pdf(), "application/pdf")},
        data={"subject_type": subject_type, "subject_id": subject_id, **form},
        headers=headers or ws.headers(),
    )


async def _files(
    client: httpx.AsyncClient, ws: Workspace, kind: str, sid: str
) -> list[dict[str, Any]]:
    page = await ok(
        await client.get(
            FILES, params={"subject_type": kind, "subject_id": sid}, headers=ws.headers()
        )
    )
    items: list[dict[str, Any]] = page["items"]
    return items


async def test_upload_list_relabel_and_unlink(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await party(client, ws)
    f = await ok(await _upload(client, ws, "party", p["id"], label="Contract"), 201)
    assert f["via"] == "link"
    assert f["label"] == "Contract"
    assert f["original_filename"] == "signed-contract.pdf"
    assert f["mime_type"] == "application/pdf"
    # The same bytes again: the existing file, not a second one.
    again = await ok(await _upload(client, ws, "party", p["id"]), 200)
    assert again["link_id"] == f["link_id"]
    assert [x["link_id"] for x in await _files(client, ws, "party", p["id"])] == [f["link_id"]]
    relabelled = await ok(
        await client.patch(
            f"{FILE_LINKS}/{f['link_id']}", json={"label": "Signed"}, headers=ws.headers()
        )
    )
    assert relabelled["label"] == "Signed"
    assert (
        await client.delete(f"{FILE_LINKS}/{f['link_id']}", headers=ws.headers())
    ).status_code == 204
    assert await _files(client, ws, "party", p["id"]) == []
    assert (
        await client.delete(f"{FILE_LINKS}/{f['link_id']}", headers=ws.headers())
    ).status_code == 404
    # The document itself is kept.
    assert (
        await client.get(f"{API}/documents/{f['document_id']}", headers=ws.headers())
    ).status_code == 200
    history = await ok(
        await client.get(
            f"{API}/audit",
            params={"subject_type": "party", "subject_id": p["id"]},
            headers=ws.headers(),
        )
    )
    fields = {(d["field"], str(d["new"])) for e in history["items"] for d in e["diffs"]}
    assert ("file", "signed-contract.pdf") in fields
    assert ("label", "Signed") in fields


async def test_a_document_can_be_on_several_records(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await party(client, ws)
    s = await shipment(client, ws, p["id"])
    f = await ok(await _upload(client, ws, "party", p["id"]), 201)
    linked = await ok(
        await client.post(
            FILE_LINKS,
            json={
                "document_id": f["document_id"],
                "subject_type": "shipment",
                "subject_id": s["id"],
            },
            headers=ws.headers(),
        ),
        201,
    )
    assert linked["subject_type"] == "shipment"
    r = await client.post(
        FILE_LINKS,
        json={"document_id": f["document_id"], "subject_type": "shipment", "subject_id": s["id"]},
        headers=ws.headers(),
    )
    assert r.status_code == 409


async def test_documents_naming_a_shipment_are_its_files(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await shipment(client, ws)
    r = await client.post(
        f"{API}/documents",
        files={"file": ("bl.pdf", pdf([["BILL OF LADING", "synthetic"]]), "application/pdf")},
        data={"shipment_id": s["id"], "document_type_code": "BL"},
        headers=ws.headers(),
    )
    doc = await ok(r, 201)
    [f] = await _files(client, ws, "shipment", s["id"])
    assert f["via"] == "document"
    assert f["link_id"] is None
    assert f["document_id"] == doc["id"]
    assert f["document_type_code"] == "BL"


async def test_viewers_cannot_attach_and_other_workspaces_cannot_see(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    s = await shipment(client, ws)
    viewer = await ws.add_member(Role.VIEWER)
    assert (await _upload(client, ws, "shipment", s["id"], headers=viewer)).status_code == 403
    f = await ok(await _upload(client, ws, "shipment", s["id"]), 201)
    r = await client.patch(
        f"{FILE_LINKS}/{f['link_id']}", json={"label": "x"}, headers=other_ws.headers()
    )
    assert r.status_code == 404
    mine = await shipment(client, other_ws)
    r = await client.post(
        FILE_LINKS,
        json={
            "document_id": f["document_id"],
            "subject_type": "shipment",
            "subject_id": mine["id"],
        },
        headers=other_ws.headers(),
    )
    assert r.status_code == 404


async def test_files_paginate_newest_first(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await party(client, ws)
    ids = []
    for i in range(3):
        data = pdf([[f"Synthetic page {i}"]])
        ids.append(
            (await ok(await _upload(client, ws, "party", p["id"], data=data), 201))["document_id"]
        )
    page = await ok(
        await client.get(
            FILES,
            params={"subject_type": "party", "subject_id": p["id"], "limit": 2},
            headers=ws.headers(),
        )
    )
    rest = await ok(
        await client.get(
            FILES,
            params={
                "subject_type": "party",
                "subject_id": p["id"],
                "limit": 2,
                "cursor": page["next_cursor"],
            },
            headers=ws.headers(),
        )
    )
    assert [f["document_id"] for f in page["items"] + rest["items"]] == list(reversed(ids))


# ---------------------------------------------------------------- interactions


async def test_log_and_list_interactions(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await party(client, ws)
    contact = await ok(
        await client.post(
            f"{API}/parties/{p['id']}/contacts",
            json={"name": "Synthetic Buyer", "email": "buyer@example.test"},
            headers=ws.headers(),
        ),
        201,
    )
    body = {
        "subject_type": "party",
        "subject_id": p["id"],
        "kind": "call",
        "occurred_at": (clock.now() - timedelta(hours=2)).isoformat(),
        "duration_minutes": 15,
        "contact_id": contact["id"],
        "summary": "Agreed CIF Hamburg",
        "next_step": "Send revised quotation",
    }
    first = await ok(await client.post(f"{API}/interactions", json=body, headers=ws.headers()), 201)
    assert first["kind_label"] == "Call"
    second = await ok(
        await client.post(
            f"{API}/interactions",
            json={
                **body,
                "kind": "meeting",
                "occurred_at": clock.now().isoformat(),
                "contact_id": None,
            },
            headers=ws.headers(),
        ),
        201,
    )
    listed = await ok(
        await client.get(
            f"{API}/interactions",
            params={"subject_type": "party", "subject_id": p["id"]},
            headers=ws.headers(),
        )
    )
    assert [i["id"] for i in listed["items"]] == [second["id"], first["id"]]
    events = await ok(
        await client.get(
            f"{API}/activity",
            params={"subject_type": "party", "subject_id": p["id"]},
            headers=ws.headers(),
        )
    )
    assert any(
        e["type"] == "interaction.logged" and e["line"] == "Logged: Call" for e in events["items"]
    )


async def test_interaction_validation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    p = await party(client, ws)
    base = {
        "subject_type": "party",
        "subject_id": p["id"],
        "kind": "visit",
        "summary": "Plant visit",
    }
    r = await client.post(
        f"{API}/interactions",
        json={**base, "occurred_at": (clock.now() + timedelta(days=3)).isoformat()},
        headers=ws.headers(),
    )
    assert r.status_code == 400
    theirs = await party(client, other_ws)
    contact = await ok(
        await client.post(
            f"{API}/parties/{theirs['id']}/contacts",
            json={"name": "X", "email": "x@example.test"},
            headers=other_ws.headers(),
        ),
        201,
    )
    r = await client.post(
        f"{API}/interactions",
        json={**base, "occurred_at": clock.now().isoformat(), "contact_id": contact["id"]},
        headers=ws.headers(),
    )
    assert r.status_code == 400
    viewer = await ws.add_member(Role.VIEWER)
    r = await client.post(
        f"{API}/interactions", json={**base, "occurred_at": clock.now().isoformat()}, headers=viewer
    )
    assert r.status_code == 403
