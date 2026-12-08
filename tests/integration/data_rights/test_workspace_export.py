"""Workspace export (ADR 0068): owner only, one archive per request with every table as JSON lines
and the files, nothing from another workspace."""

from __future__ import annotations

import io
import json
import uuid
import zipfile
from typing import Any

import httpx
from sqlalchemy import text

from app.clients.queue.fake import FakeTaskQueue
from app.clients.storage.base import tenant_key
from app.clients.storage.fake import FakeStorage
from app.core import clock
from app.core.constants import Role
from app.core.data_rights_constants import DATA_RIGHTS_TASK
from app.db.session import system_session, tenant_session
from app.db.vectors import VectorRepository
from app.repositories.data_rights import tenant_tables
from tests.integration.conftest import Workspace
from tests.integration.data_rights.conftest import ctx_of, jobs_for, seed

EXPORT = "/api/v1/workspace/exports"
REQUESTS = "/api/v1/workspace/data-requests"


async def _export(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage, vectors: VectorRepository
) -> tuple[dict[str, Any], zipfile.ZipFile]:
    r = await client.post(EXPORT, headers=ws.headers())
    assert r.status_code == 202, r.text
    request = r.json()
    assert request["status"] == "queued"
    assert r.headers["location"] == f"{REQUESTS}/{request['id']}"
    status = await jobs_for(ws, storage, vectors).export(ctx_of(ws), uuid.UUID(request["id"]))
    assert status == "ready"
    r = await client.get(f"{REQUESTS}/{request['id']}", headers=ws.headers())
    assert r.status_code == 200, r.text
    body: dict[str, Any] = r.json()
    data = storage.objects[tenant_key(ctx_of(ws), f"exports/{request['id']}.zip")][0]
    return body, zipfile.ZipFile(io.BytesIO(data))


async def _approval_token(ws: Workspace) -> str:
    """A pending approval with a phone button token (#108): returns the stored token hash."""
    token_hash = uuid.uuid4().hex * 2
    async with tenant_session(ctx_of(ws), ws.sessions) as s:
        membership = (
            await s.execute(text("SELECT id FROM memberships ORDER BY created_at LIMIT 1"))
        ).scalar_one()
        approval = uuid.uuid4()
        await s.execute(
            text(
                "INSERT INTO approvals (id, tenant_id, automation, action_type, summary,"
                " recipient_contact_ids, recipient_class, first_contact, payload, reasoning,"
                " risk_flags, scan_findings, inbound_excerpts, route, route_reason, status,"
                " version) VALUES (:id, :t, 'manual', 'send_message', 'Synthetic follow-up',"
                " CAST('{}' AS uuid[]), 'customer', false, CAST(:payload AS jsonb),"
                " CAST('{}' AS jsonb), CAST('{}' AS varchar[]), CAST('[]' AS jsonb),"
                " CAST('{}' AS text[]), 'require_approval', 'no_policy', 'pending', 1)"
            ),
            {
                "id": approval,
                "t": ws.tenant_id,
                "payload": json.dumps({"subject": "Hello", "body": "Synthetic"}),
            },
        )
        await s.execute(
            text(
                "INSERT INTO approval_action_tokens (id, tenant_id, approval_id,"
                " approval_version, membership_id, action, token_hash, expires_at)"
                " VALUES (gen_random_uuid(), :t, :a, 1, :m, 'approve', :h,"
                " now() + interval '15 minutes')"
            ),
            {"t": ws.tenant_id, "a": approval, "m": membership, "h": token_hash},
        )
    return token_hash


async def test_export_contains_every_record_of_the_workspace_and_nothing_else(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    storage: FakeStorage,
    vectors: VectorRepository,
) -> None:
    mine = await seed(client, ws, vectors, storage)
    await seed(client, other_ws, vectors, storage)
    token_hash = await _approval_token(ws)
    body, archive = await _export(client, ws, storage, vectors)

    assert body["status"] == "ready"
    assert body["download_url"].startswith("fake://")
    assert body["size_bytes"] > 0
    assert len(body["sha256"]) == 64
    names = set(archive.namelist())
    assert {"manifest.json", "workspace.json", "members.json"} <= names
    manifest = json.loads(archive.read("manifest.json"))
    assert manifest["tenant_id"] == str(ws.tenant_id)
    assert manifest["documents"] == 2
    for expected in ("parties", "shipments", "documents", "document_fields", "audit_log"):
        assert manifest["tables"][expected] > 0, expected
    other = str(other_ws.tenant_id).encode()
    for name in names:
        content = archive.read(name)
        assert other not in content, name  # nothing of the other workspace, anywhere
        if name.startswith("tables/"):
            for line in content.decode().splitlines():
                assert json.loads(line)["tenant_id"] == str(ws.tenant_id)
    assert any(n.startswith(f"documents/{mine['invoice']['id']}/") for n in names)
    # Bank details are exported decrypted for their owner (ADR 0067).
    fields = archive.read("tables/document_fields.jsonl").decode()
    assert "DE00 1234 5678 9012" in fields
    # Phone approval tokens are exported without their hash: EXPORT_OMITS writes null (#108).
    tokens = archive.read("tables/approval_action_tokens.jsonl").decode().splitlines()
    assert len(tokens) == 1
    assert json.loads(tokens[0])["token_hash"] is None
    assert all(token_hash.encode() not in archive.read(name) for name in names)
    members = json.loads(archive.read("members.json"))
    assert [m["email"] for m in members] == [
        m["email"] for m in members if "example.test" in m["email"]
    ]


async def test_export_is_owner_only(client: httpx.AsyncClient, ws: Workspace) -> None:
    for role in (Role.ADMIN, Role.OPS, Role.FINANCE, Role.VIEWER):
        headers = await ws.add_member(role)
        assert (await client.post(EXPORT, headers=headers)).status_code == 403, role
        assert (await client.get(REQUESTS, headers=headers)).status_code == 403, role


async def test_one_export_at_a_time_and_it_is_queued(
    client: httpx.AsyncClient, ws: Workspace, queue: FakeTaskQueue
) -> None:
    first = await client.post(EXPORT, headers=ws.headers())
    assert first.status_code == 202
    second = await client.post(EXPORT, headers=ws.headers())
    assert second.status_code == 409
    [task] = [t for t in queue.enqueued if t.task == DATA_RIGHTS_TASK]
    assert task.payload == {"request_id": first.json()["id"], "phase": "export"}
    assert task.ctx.tenant_id == ws.tenant_id
    listed = (await client.get(REQUESTS, headers=ws.headers())).json()
    assert [r["id"] for r in listed] == [first.json()["id"]]


async def test_other_workspace_cannot_see_the_request(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    created = (await client.post(EXPORT, headers=ws.headers())).json()
    r = await client.get(f"{REQUESTS}/{created['id']}", headers=other_ws.headers())
    assert r.status_code == 404
    assert (await client.get(REQUESTS, headers=other_ws.headers())).json() == []


async def test_an_expired_archive_is_removed(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage, vectors: VectorRepository
) -> None:
    body, _ = await _export(client, ws, storage, vectors)
    jobs = jobs_for(ws, storage, vectors)
    assert await jobs.expire_export(ctx_of(ws), uuid.UUID(body["id"])) == "expired"
    assert not await storage.list_keys(ctx_of(ws), "exports/")
    r = await client.get(f"{REQUESTS}/{body['id']}", headers=ws.headers())
    assert r.json()["status"] == "expired"
    assert r.json()["download_url"] is None
    # Running it again changes nothing.
    assert await jobs.expire_export(ctx_of(ws), uuid.UUID(body["id"])) == "expired"


async def test_a_ready_export_past_its_expiry_is_refused(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage, vectors: VectorRepository
) -> None:
    from datetime import timedelta

    body, _ = await _export(client, ws, storage, vectors)
    with clock.frozen_at(clock.now() + timedelta(days=8)):
        r = await client.get(f"{REQUESTS}/{body['id']}", headers=ws.headers())
    assert r.status_code == 409


async def test_every_rls_table_is_exported_and_purged(ws: Workspace) -> None:
    """The export and the purge discover tables from the models; the database must agree."""
    async with system_session(ws.sessions) as s:
        rls = set(
            (
                await s.execute(
                    text(
                        "SELECT tablename FROM pg_policies WHERE policyname = 'tenant_isolation'"
                        " AND tablename NOT LIKE '%\\_p______' AND tablename NOT LIKE '%\\_default'"
                    )
                )
            ).scalars()
        )
    assert rls, "expected tenant tables"
    assert rls <= {t.name for t in tenant_tables()}


async def test_a_missing_file_is_listed_not_fatal(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage, vectors: VectorRepository
) -> None:
    mine = await seed(client, ws, vectors, storage)
    async with tenant_session(ctx_of(ws), ws.sessions) as s:
        key = (
            await s.execute(
                text("SELECT storage_key FROM documents WHERE id = :d"),
                {"d": mine["msds"]["id"]},
            )
        ).scalar_one()
    await storage.delete(ctx_of(ws), [key])
    _, archive = await _export(client, ws, storage, vectors)
    manifest = json.loads(archive.read("manifest.json"))
    assert manifest["documents_missing"] == [mine["msds"]["id"]]
    assert manifest["documents"] == 1
