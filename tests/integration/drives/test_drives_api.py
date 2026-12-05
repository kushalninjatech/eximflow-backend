"""Cloud drives (ADR 0418) end to end on the real database: connect and browse (AC1), save a
shipment's final documents through Approvals and the outbox (AC2), keep in sync with new final
versions (AC3), import a file from the drive (AC4), unverified providers, permissions and tenant
isolation (AC5)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.clients.drives.base import DriveUnavailableError
from app.clients.scanning.fake import MARKER
from app.core.constants import Role
from app.db.session import tenant_session
from app.models.approval import Approval
from app.models.outbox import OutboxItem
from tests.integration.conftest import Workspace
from tests.integration.drives.conftest import (
    API,
    DRIVES,
    Rig,
    account_of,
    connect,
    dispatch,
    finalize,
    ok,
    problem_code,
    upload,
)
from tests.integration.inbox_support import ctx_of
from tests.integration.shipments.conftest import make_shipment
from tests.synthetic_documents import pdf

pytestmark = pytest.mark.asyncio


def if_match(ws: Workspace, version: int) -> dict[str, str]:
    return {**ws.headers(), "If-Match": f'W/"{version}"'}


async def outbox_items(ws: Workspace) -> list[OutboxItem]:
    async with tenant_session(ctx_of(ws), ws.sessions) as s:
        return list((await s.execute(select(OutboxItem).order_by(OutboxItem.created_at))).scalars())


async def saves(ws: Workspace) -> list[str]:
    """The status of each `approval.save_to_drive` outbox item, oldest first."""
    return [i.status for i in await outbox_items(ws) if i.kind == "approval.save_to_drive"]


async def approvals(ws: Workspace) -> list[Approval]:
    async with tenant_session(ctx_of(ws), ws.sessions) as s:
        rows = await s.execute(
            select(Approval)
            .where(Approval.action_type == "save_to_drive")
            .order_by(Approval.created_at)
        )
        return list(rows.scalars())


async def approve(client: httpx.AsyncClient, ws: Workspace, approval_id: str | uuid.UUID) -> None:
    await ok(
        await client.post(f"{API}/approvals/{approval_id}/approve", json={}, headers=ws.headers())
    )


async def shipment_with_documents(
    client: httpx.AsyncClient, ws: Workspace
) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """A shipment with a final commercial invoice and packing list and a draft BL."""
    shipment = await make_shipment(client, ws)
    sid = str(shipment["id"])
    docs = {
        "CI": await upload(client, ws, shipment_id=sid, code="CI", number="CI/26/0311"),
        "PL": await upload(client, ws, shipment_id=sid, code="PL", number="PL-26-0311"),
        "BL": await upload(client, ws, shipment_id=sid, code="BL", number="MAEU123"),
    }
    await finalize(client, ws, docs["CI"]["id"])
    await finalize(client, ws, docs["PL"]["id"])
    return shipment, docs


def folder(shipment: dict[str, Any]) -> str:
    year = datetime.fromisoformat(str(shipment["created_at"])).year
    return f"/EximFlow/{year}/{shipment['ref']}"


# ---------------------------------------------------------------- AC1 connect, root, browse


async def test_ac1_connect_set_root_and_browse(
    client: httpx.AsyncClient, ws: Workspace, rig: Rig
) -> None:
    h = ws.headers()
    listed = await ok(await client.get(DRIVES, headers=h))
    # AC5: only verified providers are offered.
    assert [p["provider"] for p in listed["providers"]] == ["google_drive"]
    assert listed["providers"][0]["available"] is True
    assert listed["providers"][0]["connection"] is None

    start = await ok(await client.post(DRIVES, json={"provider": "google_drive"}, headers=h), 201)
    assert start["status"] == "pending"
    assert start["redirect_url"].startswith("https://connect.composio.example/")
    account = account_of(rig, start["connection_id"], ws)
    assert rig.composio.accounts[account].toolkit == "ac_gdrive"

    # Not signed in yet: browsing is refused.
    r = await client.get(f"{DRIVES}/{start['connection_id']}/browse", headers=h)
    assert problem_code(r, 409) == "not_connected"
    pending = (await ok(await client.get(DRIVES, headers=h)))["providers"][0]["connection"]
    assert pending["status"] == "pending"

    rig.composio.activate(account)
    root = rig.drive.add_folder(account, "EximFlow")
    rig.drive.add_file(account, "readme.pdf", b"%PDF-1")
    active = (await ok(await client.get(DRIVES, headers=h)))["providers"][0]["connection"]
    assert active["status"] == "active"
    assert "composio_connection_id" not in active  # never exposed

    top = await ok(await client.get(f"{DRIVES}/{active['id']}/browse", headers=h))
    assert top["folders"] == [{"id": root, "name": "EximFlow"}]
    assert [f["name"] for f in top["files"]] == ["readme.pdf"]
    assert top["files"][0]["size"] == 6

    # The root folder: If-Match is required and checked.
    body = {"root_folder_id": root, "root_folder_name": "EximFlow"}
    r = await client.patch(f"{DRIVES}/{active['id']}", json=body, headers=h)
    assert r.status_code == 428, r.text
    r = await client.patch(f"{DRIVES}/{active['id']}", json=body, headers=if_match(ws, 99))
    assert r.status_code == 412, r.text
    r = await client.patch(
        f"{DRIVES}/{active['id']}",
        json={"root_folder_id": "no-such-folder"},
        headers=if_match(ws, active["version"]),
    )
    assert problem_code(r, 422) == "folder_not_found"
    r = await client.patch(
        f"{DRIVES}/{active['id']}", json=body, headers=if_match(ws, active["version"])
    )
    updated = await ok(r)
    assert r.headers["ETag"] == f'W/"{updated["version"]}"'
    assert (updated["root_folder_id"], updated["root_folder_name"]) == (root, "EximFlow")
    inside = await ok(
        await client.get(f"{DRIVES}/{active['id']}/browse", params={"folder_id": root}, headers=h)
    )
    assert inside == {"folder_id": root, "folders": [], "files": [], "next_page_token": None}

    # A second connection of the same provider is refused while this one works.
    r = await client.post(DRIVES, json={"provider": "google_drive"}, headers=h)
    assert problem_code(r, 409) == "already_connected"


async def test_ac1_disconnect_revokes_through_the_outbox(
    client: httpx.AsyncClient, ws: Workspace, rig: Rig
) -> None:
    connection = await connect(client, ws, rig)
    r = await client.delete(f"{DRIVES}/{connection['id']}", headers=ws.headers())
    assert r.status_code == 204, r.text
    listed = await ok(await client.get(DRIVES, headers=ws.headers()))
    assert listed["providers"][0]["connection"] is None
    [item] = [i for i in await outbox_items(ws) if i.kind == "integration.disconnect"]
    assert item.idempotency_key == f"drive.disconnect:{connection['id']}"
    assert item.payload["account_id"] == account_of(rig, connection["id"], ws)
    assert rig.composio.deleted == []  # revoked by the dispatcher, not inline
    r = await client.delete(f"{DRIVES}/{connection['id']}", headers=ws.headers())
    assert r.status_code == 404
    # Connecting again after a disconnect works.
    await ok(
        await client.post(DRIVES, json={"provider": "google_drive"}, headers=ws.headers()), 201
    )


async def test_ac1_an_unfinished_sign_in_is_replaced(
    client: httpx.AsyncClient, ws: Workspace, rig: Rig
) -> None:
    first = await ok(
        await client.post(DRIVES, json={"provider": "google_drive"}, headers=ws.headers()), 201
    )
    second = await ok(
        await client.post(DRIVES, json={"provider": "google_drive"}, headers=ws.headers()), 201
    )
    assert first["connection_id"] != second["connection_id"]
    listed = await ok(await client.get(DRIVES, headers=ws.headers()))
    assert listed["providers"][0]["connection"]["id"] == second["connection_id"]


async def test_ac1_not_configured_and_unreachable(
    client: httpx.AsyncClient, ws: Workspace, rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.clients.composio.base import ComposioUnavailableError
    from app.core.config import get_settings

    async def down(**_: Any) -> Any:
        raise ComposioUnavailableError("timeout")

    monkeypatch.setattr(rig.composio, "create_connect_link", down)
    r = await client.post(DRIVES, json={"provider": "google_drive"}, headers=ws.headers())
    assert r.status_code == 503, r.text
    monkeypatch.setattr(get_settings(), "composio_auth_configs", {})
    r = await client.post(DRIVES, json={"provider": "google_drive"}, headers=ws.headers())
    assert problem_code(r, 400) == "not_configured"


# ---------------------------------------------------------------- AC2 first save


async def test_ac2_first_save_proposes_then_uploads_each_final_document_once(
    client: httpx.AsyncClient, ws: Workspace, rig: Rig
) -> None:
    connection = await connect(client, ws, rig)
    account = account_of(rig, connection["id"], ws)
    shipment, docs = await shipment_with_documents(client, ws)
    url = f"{API}/shipments/{shipment['id']}/drive-sync"

    r = await client.post(url, json={"connection_id": connection["id"]}, headers=ws.headers())
    started = await ok(r, 202)
    assert started["status"] == "pending_approval"
    # Final documents only: the draft BL is not proposed.
    assert set(started["document_ids"]) == {docs["CI"]["id"], docs["PL"]["id"]}
    assert started["sync"]["keep_in_sync"] is False
    assert started["sync"]["folder_id"] is None  # nothing created before the approval
    [approval] = await approvals(ws)
    assert (approval.action_type, approval.recipient_class) == ("save_to_drive", "own_storage")
    assert (approval.status, approval.route_reason) == ("pending", "no_policy")
    assert approval.automation == "document_drafting"
    assert rig.drive.uploads == []

    # Asking again while it waits doesn't make a second proposal.
    again = await ok(
        await client.post(url, json={"connection_id": connection["id"]}, headers=ws.headers()), 202
    )
    assert (again["status"], again["approval_id"]) == ("pending_approval", str(approval.id))
    assert len(await approvals(ws)) == 1

    # Nothing is uploaded until a person approves.
    await dispatch(ws, rig)
    assert await saves(ws) == []
    assert rig.drive.uploads == []
    await approve(client, ws, approval.id)
    [item] = [i for i in await outbox_items(ws) if i.kind == "approval.save_to_drive"]
    assert item.idempotency_key == f"approval:{approval.id}"
    await dispatch(ws, rig)
    assert await saves(ws) == ["sent"]
    files = rig.drive.files_under(account)
    base = folder(shipment)
    assert set(files) == {f"{base}/CI-CI-26-0311-v1.pdf", f"{base}/PL-PL-26-0311-v1.pdf"}
    assert all(content.startswith(b"%PDF") for content in files.values())

    read = await ok(await client.get(url, headers=ws.headers()))
    [sync] = read["syncs"]
    assert sync["folder_id"] is not None
    assert sync["last_synced_at"] is not None
    assert sync["pending_approval_ids"] == []
    assert sorted((u["document_id"], u["status"]) for u in sync["uploads"]) == sorted(
        [(docs["CI"]["id"], "uploaded"), (docs["PL"]["id"], "uploaded")]
    )
    assert all(u["drive_file_id"] for u in sync["uploads"])

    # Dispatching again uploads nothing; saving again has nothing to propose.
    await dispatch(ws, rig)
    assert await saves(ws) == ["sent"]
    up_to_date = await ok(
        await client.post(url, json={"connection_id": connection["id"]}, headers=ws.headers()), 202
    )
    assert (up_to_date["status"], up_to_date["approval_id"]) == ("up_to_date", None)
    assert len(rig.drive.uploads) == 2


async def test_ac2_a_lost_answer_is_not_uploaded_twice(
    client: httpx.AsyncClient, ws: Workspace, rig: Rig
) -> None:
    connection = await connect(client, ws, rig)
    account = account_of(rig, connection["id"], ws)
    shipment, _ = await shipment_with_documents(client, ws)
    started = await ok(
        await client.post(
            f"{API}/shipments/{shipment['id']}/drive-sync",
            json={"connection_id": connection["id"]},
            headers=ws.headers(),
        ),
        202,
    )
    await approve(client, ws, started["approval_id"])
    # The first file lands but the answer is lost: the item is retried.
    rig.drive.fail("after_upload", DriveUnavailableError("timeout"))
    await dispatch(ws, rig)
    assert await saves(ws) == ["pending"]  # retried
    await dispatch(ws, rig)
    assert await saves(ws) == ["sent"]
    names = sorted(p.rsplit("/", 1)[-1] for p in rig.drive.files_under(account))
    assert names == ["CI-CI-26-0311-v1.pdf", "PL-PL-26-0311-v1.pdf"]  # each once
    # The year and shipment folders were found again, not created twice.
    tree = rig.drive.nodes[account]
    assert sum(1 for n in tree.values() if n.folder and n.name == shipment["ref"]) == 1


async def test_ac2_needs_a_root_folder_and_a_working_connection(
    client: httpx.AsyncClient, ws: Workspace, rig: Rig
) -> None:
    shipment, _ = await shipment_with_documents(client, ws)
    url = f"{API}/shipments/{shipment['id']}/drive-sync"
    start = await ok(
        await client.post(DRIVES, json={"provider": "google_drive"}, headers=ws.headers()), 201
    )
    body = {"connection_id": start["connection_id"]}
    r = await client.post(url, json=body, headers=ws.headers())
    assert problem_code(r, 409) == "not_connected"
    rig.composio.activate(account_of(rig, start["connection_id"], ws))
    r = await client.post(url, json=body, headers=ws.headers())
    assert problem_code(r, 409) == "root_not_set"
    r = await client.post(url, json={"connection_id": str(uuid.uuid4())}, headers=ws.headers())
    assert r.status_code == 404, r.text


async def test_ac2_rejected_save_uploads_nothing_and_disconnect_fails_the_item(
    client: httpx.AsyncClient, ws: Workspace, rig: Rig
) -> None:
    connection = await connect(client, ws, rig)
    shipment, _ = await shipment_with_documents(client, ws)
    url = f"{API}/shipments/{shipment['id']}/drive-sync"
    started = await ok(
        await client.post(url, json={"connection_id": connection["id"]}, headers=ws.headers()), 202
    )
    r = await client.post(
        f"{API}/approvals/{started['approval_id']}/reject",
        json={"reason": "Not this one"},
        headers=ws.headers(),
    )
    await ok(r)
    await dispatch(ws, rig)
    assert await saves(ws) == []
    assert rig.drive.uploads == []
    # Asking again proposes again; disconnecting before dispatch fails the item visibly.
    again = await ok(
        await client.post(url, json={"connection_id": connection["id"]}, headers=ws.headers()), 202
    )
    assert again["status"] == "pending_approval"
    assert again["approval_id"] != started["approval_id"]
    await approve(client, ws, again["approval_id"])
    await ok(await client.delete(f"{DRIVES}/{connection['id']}", headers=ws.headers()), 204)
    await dispatch(ws, rig)
    assert await saves(ws) == ["failed"]
    assert rig.drive.uploads == []


async def test_ac2_a_file_too_large_for_the_drive_is_marked_failed(
    client: httpx.AsyncClient, ws: Workspace, rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.clients.drives import base

    monkeypatch.setitem(base.MAX_UPLOAD_BYTES, base.DriveProvider.GOOGLE_DRIVE, 10)
    connection = await connect(client, ws, rig)
    shipment, _ = await shipment_with_documents(client, ws)
    url = f"{API}/shipments/{shipment['id']}/drive-sync"
    started = await ok(
        await client.post(url, json={"connection_id": connection["id"]}, headers=ws.headers()), 202
    )
    await approve(client, ws, started["approval_id"])
    await dispatch(ws, rig)
    assert await saves(ws) == ["sent"]
    [sync] = (await ok(await client.get(url, headers=ws.headers())))["syncs"]
    assert {u["status"] for u in sync["uploads"]} == {"failed"}
    assert "5 MB" in sync["uploads"][0]["error"]
    assert rig.drive.uploads == []


# ---------------------------------------------------------------- AC3 keep in sync


async def test_ac3_new_final_versions_are_proposed_and_uploaded_drafts_never(
    client: httpx.AsyncClient, ws: Workspace, rig: Rig
) -> None:
    connection = await connect(client, ws, rig)
    account = account_of(rig, connection["id"], ws)
    shipment, docs = await shipment_with_documents(client, ws)
    url = f"{API}/shipments/{shipment['id']}/drive-sync"
    started = await ok(
        await client.post(
            url,
            json={"connection_id": connection["id"], "keep_in_sync": True},
            headers=ws.headers(),
        ),
        202,
    )
    assert started["sync"]["keep_in_sync"] is True
    await approve(client, ws, started["approval_id"])
    await dispatch(ws, rig)

    # A new version of the commercial invoice: a draft first, nothing is proposed.
    v2 = await upload(
        client,
        ws,
        shipment_id=str(shipment["id"]),
        code="CI",
        number="CI/26/0311",
        replaces=docs["CI"]["id"],
        text="v2",
    )
    assert v2["version"] == 2
    assert len(await approvals(ws)) == 1
    # Finalised: proposed for upload as a new file.
    await finalize(client, ws, v2["id"])
    pending = [a for a in await approvals(ws) if a.status == "pending"]
    [proposal] = pending
    assert proposal.dedupe_key == f"drive:{started['sync']['id']}:{v2['id']}"
    assert proposal.trigger_provenance == "deterministic"
    assert [d["document_id"] for d in proposal.payload["documents"]] == [v2["id"]]
    read = await ok(await client.get(url, headers=ws.headers()))
    assert read["syncs"][0]["pending_approval_ids"] == [str(proposal.id)]

    await approve(client, ws, proposal.id)
    await dispatch(ws, rig)
    assert await saves(ws) == ["sent", "sent"]
    base = folder(shipment)
    assert set(rig.drive.files_under(account)) == {
        f"{base}/CI-CI-26-0311-v1.pdf",
        f"{base}/CI-CI-26-0311-v2.pdf",  # nothing on the drive is replaced or deleted
        f"{base}/PL-PL-26-0311-v1.pdf",
    }
    # The draft BL was never uploaded; finalising it is proposed like any final version.
    assert not any("BL-" in p for p in rig.drive.files_under(account))
    await finalize(client, ws, docs["BL"]["id"])
    assert len([a for a in await approvals(ws) if a.status == "pending"]) == 1


async def test_ac3_without_keep_in_sync_new_finals_wait_for_a_person(
    client: httpx.AsyncClient, ws: Workspace, rig: Rig
) -> None:
    connection = await connect(client, ws, rig)
    shipment, docs = await shipment_with_documents(client, ws)
    url = f"{API}/shipments/{shipment['id']}/drive-sync"
    started = await ok(
        await client.post(url, json={"connection_id": connection["id"]}, headers=ws.headers()), 202
    )
    await approve(client, ws, started["approval_id"])
    await dispatch(ws, rig)
    await finalize(client, ws, docs["BL"]["id"])
    assert [a.status for a in await approvals(ws)] == ["approved"]
    # The person saves again by hand: only the new final document is proposed.
    again = await ok(
        await client.post(url, json={"connection_id": connection["id"]}, headers=ws.headers()), 202
    )
    assert again["document_ids"] == [docs["BL"]["id"]]


# ---------------------------------------------------------------- AC4 import from the drive


async def test_ac4_import_creates_a_normal_scanned_document(
    client: httpx.AsyncClient, ws: Workspace, rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    connection = await connect(client, ws, rig)
    account = account_of(rig, connection["id"], ws)
    shipment = await make_shipment(client, ws)
    file_id = rig.drive.add_file(account, "bl-draft.pdf", pdf())
    url = f"{API}/documents/import-from-drive"
    body = {
        "connection_id": connection["id"],
        "file_id": file_id,
        "file_name": "bl-draft.pdf",
        "shipment_id": str(shipment["id"]),
        "document_type_code": "BL",
        "doc_number": "MAEU-1",
    }
    result = await ok(await client.post(url, json=body, headers=ws.headers()), 201)
    assert result["created"] is True
    document = result["document"]
    assert (document["shipment_id"], document["document_type_code"]) == (
        str(shipment["id"]),
        "BL",
    )
    assert document["original_filename"] == "bl-draft.pdf"
    assert document["status"] == "in_review"  # a received document, like any upload
    assert rig.scanner.scanned == ["bl-draft.pdf"]
    # The same file again is the same document.
    same = await ok(await client.post(url, json=body, headers=ws.headers()), 201)
    assert (same["created"], same["document"]["id"]) == (False, document["id"])

    # Infected: refused by the scan like any upload.
    bad = rig.drive.add_file(account, "bad.pdf", pdf() + MARKER)
    r = await client.post(url, json={**body, "file_id": bad}, headers=ws.headers())
    assert r.status_code == 422, r.text
    # Missing on the drive.
    r = await client.post(url, json={**body, "file_id": "gone"}, headers=ws.headers())
    assert problem_code(r, 422) == "file_unavailable"
    # Larger than the document cap: 413, nothing stored.
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "document_max_bytes", 100)
    r = await client.post(url, json={**body, "file_id": file_id}, headers=ws.headers())
    assert r.status_code == 413, r.text


async def test_ac4_import_onto_any_record_checks_access(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, rig: Rig
) -> None:
    connection = await connect(client, ws, rig)
    account = account_of(rig, connection["id"], ws)
    file_id = rig.drive.add_file(account, "scan.pdf", pdf())
    foreign = await make_shipment(client, other_ws)
    r = await client.post(
        f"{API}/documents/import-from-drive",
        json={
            "connection_id": connection["id"],
            "file_id": file_id,
            "subject_type": "shipment",
            "subject_id": str(foreign["id"]),
        },
        headers=ws.headers(),
    )
    assert r.status_code == 404, r.text


# ---------------------------------------------------------------- AC5 providers, permissions, isolation


async def test_ac5_unverified_providers_are_refused(
    client: httpx.AsyncClient, ws: Workspace, rig: Rig
) -> None:
    for provider in ("onedrive", "dropbox"):
        r = await client.post(DRIVES, json={"provider": provider}, headers=ws.headers())
        assert problem_code(r, 422) == "provider_unsupported"
    r = await client.post(DRIVES, json={"provider": "box"}, headers=ws.headers())
    assert r.status_code == 422


async def test_ac5_permissions_per_role(client: httpx.AsyncClient, ws: Workspace, rig: Rig) -> None:
    connection = await connect(client, ws, rig)
    shipment, _ = await shipment_with_documents(client, ws)
    viewer = await ws.add_member(Role.VIEWER)
    sales = await ws.add_member(Role.OPERATIONS)
    finance = await ws.add_member(Role.FINANCE)
    cid = connection["id"]
    sync_url = f"{API}/shipments/{shipment['id']}/drive-sync"
    # Only integrations:manage connects, sets the root and disconnects.
    for h in (viewer, sales, finance):
        r = await client.post(DRIVES, json={"provider": "google_drive"}, headers=h)
        assert r.status_code == 403, r.text
        r = await client.patch(
            f"{DRIVES}/{cid}", json={"root_folder_id": "x"}, headers={**h, "If-Match": 'W/"1"'}
        )
        assert r.status_code == 403, r.text
        assert (await client.delete(f"{DRIVES}/{cid}", headers=h)).status_code == 403
    # Everyone in the workspace sees which drive is connected.
    assert (await client.get(DRIVES, headers=viewer)).status_code == 200
    # Members who upload documents browse and save; viewers and finance (no documents:write) don't.
    assert (await client.get(f"{DRIVES}/{cid}/browse", headers=sales)).status_code == 200
    for h in (viewer, finance):
        assert (await client.get(f"{DRIVES}/{cid}/browse", headers=h)).status_code == 403
        r = await client.post(sync_url, json={"connection_id": cid}, headers=h)
        assert r.status_code == 403, r.text
        r = await client.post(
            f"{API}/documents/import-from-drive",
            json={"connection_id": cid, "file_id": "f"},
            headers=h,
        )
        assert r.status_code == 403, r.text
    assert (await client.get(sync_url, headers=viewer)).status_code == 200
    started = await ok(await client.post(sync_url, json={"connection_id": cid}, headers=sales), 202)
    assert started["status"] == "pending_approval"


async def test_ac5_tenant_isolation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, rig: Rig
) -> None:
    connection = await connect(client, ws, rig)
    shipment, _ = await shipment_with_documents(client, ws)
    cid = connection["id"]
    oh = other_ws.headers()
    # The other workspace sees no connection and can't use this one.
    listed = await ok(await client.get(DRIVES, headers=oh))
    assert listed["providers"][0]["connection"] is None
    assert (await client.get(f"{DRIVES}/{cid}/browse", headers=oh)).status_code == 404
    r = await client.patch(
        f"{DRIVES}/{cid}", json={"root_folder_id": "x"}, headers={**oh, "If-Match": 'W/"2"'}
    )
    assert r.status_code == 404
    assert (await client.delete(f"{DRIVES}/{cid}", headers=oh)).status_code == 404
    r = await client.post(
        f"{API}/documents/import-from-drive",
        json={"connection_id": cid, "file_id": "f"},
        headers=oh,
    )
    assert r.status_code == 404
    # Nor this workspace's shipment, even with its own drive.
    own = await connect(client, other_ws, rig)
    url = f"{API}/shipments/{shipment['id']}/drive-sync"
    assert (
        await client.post(url, json={"connection_id": own["id"]}, headers=oh)
    ).status_code == 404
    assert (await client.get(url, headers=oh)).status_code == 404
    # And this workspace can't save to the other workspace's drive.
    r = await client.post(url, json={"connection_id": own["id"]}, headers=ws.headers())
    assert r.status_code == 404
    started = await ok(
        await client.post(url, json={"connection_id": cid}, headers=ws.headers()), 202
    )
    await approve(client, ws, started["approval_id"])
    await dispatch(ws, rig)
    # The other workspace's dispatcher finds nothing of this save, and its tables show nothing.
    await dispatch(other_ws, rig)
    assert await saves(other_ws) == []
    assert await saves(ws) == ["sent"]
    other_sync = await ok(
        await client.get(
            f"{API}/shipments/{(await make_shipment(client, other_ws))['id']}/drive-sync",
            headers=oh,
        )
    )
    assert other_sync == {"syncs": []}


# ---------------------------------------------------------------- AC2 through the production wiring


async def test_ac2_the_registered_sender_uploads_an_approved_save(
    client: httpx.AsyncClient, ws: Workspace, rig: Rig, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The sender `build_action_senders` registers with a Composio key (its kind, the sessions it
    is given and the stored files it reads) carries an approved save; without a key the item
    fails visibly instead of waiting forever."""
    import app.clients.drives.factory as drive_factory
    import app.clients.storage.factory as storage_factory
    from app.clients.drives.base import DriveProvider
    from app.clients.messaging.factory import build_action_senders
    from app.clients.messaging.fake import FakeMessagingSender
    from app.clients.ratelimit.fake import MemoryRateLimiter
    from app.core.config import AppEnv, Settings
    from app.services.outbox_dispatcher import DispatchSettings, OutboxDispatcher

    # Only the vendor edges are swapped: the drive clients the factory builds and the store.
    monkeypatch.setattr(
        drive_factory, "build_drive_clients", lambda _: {DriveProvider.GOOGLE_DRIVE: rig.drive}
    )
    monkeypatch.setattr(storage_factory, "get_storage", lambda: rig.storage)

    def wired(**overrides: Any) -> OutboxDispatcher:
        settings = Settings(  # type: ignore[call-arg]
            _env_file=None,
            app_env=AppEnv.TEST,
            messaging_provider="fake",
            mailer_provider="none",
            **overrides,
        )
        return OutboxDispatcher.on_sessions(
            ws.sessions,
            FakeMessagingSender(),
            MemoryRateLimiter(),
            settings=DispatchSettings(backoff_base_s=0, backoff_cap_s=0),
            rand=lambda: 0.0,
            actions=dict(build_action_senders(settings, sessions=ws.sessions)),
        )

    connection = await connect(client, ws, rig)
    account = account_of(rig, connection["id"], ws)
    shipment, docs = await shipment_with_documents(client, ws)
    url = f"{API}/shipments/{shipment['id']}/drive-sync"

    # With a real Composio account the registered sender uploads each final document.
    started = await ok(
        await client.post(url, json={"connection_id": connection["id"]}, headers=ws.headers()), 202
    )
    await approve(client, ws, started["approval_id"])
    await wired(composio_provider="composio", composio_api_key="ak_x").dispatch_tenant(ws.tenant_id)
    assert await saves(ws) == ["sent"]
    base = folder(shipment)
    assert set(rig.drive.files_under(account)) == {
        f"{base}/CI-CI-26-0311-v1.pdf",
        f"{base}/PL-PL-26-0311-v1.pdf",
    }

    # Without one (COMPOSIO_PROVIDER=fake) no sender carries the kind: the item fails visibly.
    await finalize(client, ws, docs["BL"]["id"])
    again = await ok(
        await client.post(url, json={"connection_id": connection["id"]}, headers=ws.headers()), 202
    )
    await approve(client, ws, again["approval_id"])
    await wired(composio_provider="fake").dispatch_tenant(ws.tenant_id)
    assert await saves(ws) == ["sent", "failed"]
    [failed] = [
        i
        for i in await outbox_items(ws)
        if i.kind == "approval.save_to_drive" and i.status == "failed"
    ]
    assert failed.last_error == "no_handler"
    assert len(rig.drive.uploads) == 2


async def test_ac3_turning_keep_in_sync_on_audits_the_previous_setting(
    client: httpx.AsyncClient, ws: Workspace, rig: Rig
) -> None:
    from app.models.audit import AuditLog

    connection = await connect(client, ws, rig)
    shipment = await make_shipment(client, ws)
    url = f"{API}/shipments/{shipment['id']}/drive-sync"
    for keep in (False, True, True):
        body = {"connection_id": connection["id"], "keep_in_sync": keep}
        await ok(await client.post(url, json=body, headers=ws.headers()), 202)
    async with tenant_session(ctx_of(ws), ws.sessions) as s:
        rows = await s.execute(
            select(AuditLog.changes)
            .where(AuditLog.subject_type == "shipment_drive_sync")
            .order_by(AuditLog.created_at, AuditLog.id)
        )
        changes = [c["keep_in_sync"] for c in rows.scalars()]
    assert changes == [
        {"from": None, "to": False},  # a new sync
        {"from": False, "to": True},
        {"from": True, "to": True},
    ]
