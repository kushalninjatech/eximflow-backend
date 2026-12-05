"""Workspace deletion (ADR 0068): owner only with typed confirmation, scheduled after a grace
period, cancellable; the purge removes every row and file of the workspace except statutory
documents until their retention date, and touches nothing of any other workspace."""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.clients.storage.base import tenant_root
from app.clients.storage.fake import FakeStorage
from app.core import clock
from app.core.constants import Role
from app.core.data_rights_constants import DataRightsTimer
from app.db.session import system_session, tenant_session
from app.db.vectors import VectorCollection, VectorRepository
from tests.integration.conftest import Workspace
from tests.integration.data_rights.conftest import counts, ctx_of, jobs_for, seed

DELETION = "/api/v1/workspace/deletion-request"


async def _name(client: httpx.AsyncClient, ws: Workspace) -> str:
    name: str = (await client.get("/api/v1/workspace", headers=ws.headers())).json()["name"]
    return name


async def _schedule(client: httpx.AsyncClient, ws: Workspace) -> dict[str, Any]:
    r = await client.post(
        DELETION, json={"confirm_name": await _name(client, ws)}, headers=ws.headers()
    )
    assert r.status_code == 202, r.text
    body: dict[str, Any] = r.json()
    return body


def _objects(storage: FakeStorage, ws: Workspace) -> set[str]:
    root = tenant_root(ctx_of(ws))
    return {k for k in storage.objects if k.startswith(root)}


async def test_deletion_needs_the_exact_workspace_name(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    name = await _name(client, ws)
    for wrong in (name.upper(), name + " ", "delete", ""):
        r = await client.post(DELETION, json={"confirm_name": wrong}, headers=ws.headers())
        assert r.status_code == 422, wrong


async def test_deletion_is_owner_only(client: httpx.AsyncClient, ws: Workspace) -> None:
    name = await _name(client, ws)
    for role in (Role.ADMIN, Role.OPS, Role.FINANCE, Role.VIEWER):
        headers = await ws.add_member(role)
        r = await client.post(DELETION, json={"confirm_name": name}, headers=headers)
        assert r.status_code == 403, role


async def test_the_deletion_request_reads_404_until_scheduled_then_shows_it(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    missing = await client.get(DELETION, headers=ws.headers())
    assert missing.status_code == 404
    assert missing.headers["content-type"].startswith("application/problem+json")
    assert (await client.delete(DELETION, headers=ws.headers())).status_code == 404
    body = await _schedule(client, ws)
    r = await client.get(DELETION, headers=ws.headers())
    assert r.status_code == 200, r.text
    read = r.json()
    assert read["id"] == body["id"]
    assert read["kind"] == "delete"
    assert read["status"] == "scheduled"
    assert read["retention_basis"] == body["retention_basis"]


async def test_reading_and_cancelling_the_deletion_are_owner_only(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await _schedule(client, ws)
    for role in (Role.ADMIN, Role.OPS, Role.FINANCE, Role.VIEWER):
        headers = await ws.add_member(role)
        assert (await client.get(DELETION, headers=headers)).status_code == 403, role
        assert (await client.delete(DELETION, headers=headers)).status_code == 403, role
    assert (await client.get(DELETION, headers=ws.headers())).json()["status"] == "scheduled"


async def test_a_deletion_that_has_started_cannot_be_cancelled(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    body = await _schedule(client, ws)
    async with tenant_session(ctx_of(ws), ws.sessions) as s:
        await s.execute(
            text("UPDATE tenant_data_requests SET status = 'running' WHERE id = :id"),
            {"id": body["id"]},
        )
    r = await client.delete(DELETION, headers=ws.headers())
    assert r.status_code == 409, r.text
    assert (await client.get(DELETION, headers=ws.headers())).json()["status"] == "running"


async def test_the_deletion_request_is_per_workspace(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    await _schedule(client, ws)
    assert (await client.get(DELETION, headers=other_ws.headers())).status_code == 404
    assert (await client.delete(DELETION, headers=other_ws.headers())).status_code == 404
    assert (await client.get(DELETION, headers=ws.headers())).status_code == 200


async def test_deletion_is_scheduled_after_the_grace_period_with_a_timer(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    before = clock.now()
    body = await _schedule(client, ws)
    assert body["status"] == "scheduled"
    assert body["retention_basis"].startswith("Invoices")  # the IN pack's rule
    scheduled = body["scheduled_for"]
    assert scheduled > (before + timedelta(days=13)).isoformat()
    async with tenant_session(ctx_of(ws), ws.sessions) as s:
        timer = (
            await s.execute(
                text("SELECT kind, status FROM timers WHERE subject_id = :id"), {"id": body["id"]}
            )
        ).one()
    assert timer.kind == DataRightsTimer.PURGE.value
    assert timer.status == "pending"
    again = await client.post(
        DELETION, json={"confirm_name": await _name(client, ws)}, headers=ws.headers()
    )
    assert again.status_code == 409


async def test_a_scheduled_deletion_can_be_cancelled(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage, vectors: VectorRepository
) -> None:
    body = await _schedule(client, ws)
    r = await client.delete(DELETION, headers=ws.headers())
    assert r.status_code == 200
    assert r.json()["status"] == "cancelled"
    # Cancelled: the resource is gone.
    assert (await client.delete(DELETION, headers=ws.headers())).status_code == 404
    assert (await client.get(DELETION, headers=ws.headers())).status_code == 404
    async with tenant_session(ctx_of(ws), ws.sessions) as s:
        status = (
            await s.execute(
                text("SELECT status FROM timers WHERE subject_id = :id"), {"id": body["id"]}
            )
        ).scalar_one()
    assert status == "cancelled"
    # A cancelled request is never purged, even if its task arrives late.
    with clock.frozen_at(clock.now() + timedelta(days=30)):
        result = await jobs_for(ws, storage, vectors).purge(ctx_of(ws), uuid.UUID(body["id"]))
    assert result == "cancelled"
    assert (await client.get("/api/v1/me", headers=ws.headers())).status_code == 200


async def test_purge_before_the_date_does_nothing(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage, vectors: VectorRepository
) -> None:
    body = await _schedule(client, ws)
    result = await jobs_for(ws, storage, vectors).purge(ctx_of(ws), uuid.UUID(body["id"]))
    assert result == "not_due"
    assert (await client.get("/api/v1/me", headers=ws.headers())).status_code == 200


async def test_purge_removes_the_workspace_keeps_statutory_documents_and_spares_others(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    storage: FakeStorage,
    vectors: VectorRepository,
) -> None:
    mine = await seed(client, ws, vectors, storage)
    await seed(client, other_ws, vectors, storage)
    other_rows = await counts(other_ws)
    other_files = {k: v for k, v in storage.objects.items() if k in _objects(storage, other_ws)}
    other_vectors = await vectors.count(ctx_of(other_ws), VectorCollection.PRODUCTS)
    my_rows = await counts(ws)
    populated = {t for t, n in my_rows.items() if n}
    assert len(populated) >= 15, populated  # the seed reaches many modules

    body = await _schedule(client, ws)
    jobs = jobs_for(ws, storage, vectors)
    with clock.frozen_at(clock.now() + timedelta(days=15)):
        result = await jobs.purge(ctx_of(ws), uuid.UUID(body["id"]))
    assert result == "retaining"

    # Nothing of the other workspace changed: rows in every table, files, vectors.
    assert await counts(other_ws) == other_rows
    assert {k: v for k, v in storage.objects.items() if k in _objects(storage, other_ws)} == (
        other_files
    )
    assert await vectors.count(ctx_of(other_ws), VectorCollection.PRODUCTS) == other_vectors
    assert (await client.get("/api/v1/me", headers=other_ws.headers())).status_code == 200

    # This workspace: only the deletion record and the statutory invoice are left.
    left = {t: n for t, n in (await counts(ws)).items() if n}
    # (and the timer that will remove the invoice when its retention ends)
    assert left == {"tenant_data_requests": 1, "documents": 1, "timers": 1}, left
    async with tenant_session(ctx_of(ws), ws.sessions) as s:
        doc = (
            await s.execute(
                text(
                    "SELECT id, document_type_code, retain_until, shipment_id, storage_key"
                    " FROM documents"
                )
            )
        ).one()
    assert str(doc.id) == mine["invoice"]["id"]
    assert doc.document_type_code == "CI"
    assert doc.shipment_id is None  # unlinked from everything that was deleted
    # IN pack: books of account 8 years from the close of the financial year (April-March).
    today = clock.now().date()
    fy_close = date(today.year + 1 if today.month >= 4 else today.year, 3, 31)
    assert doc.retain_until == date(fy_close.year + 8, 3, 31)
    files = _objects(storage, ws)
    assert files == {tenant_root(ctx_of(ws)) + doc.storage_key}
    assert await vectors.count(ctx_of(ws), VectorCollection.PRODUCTS) == 0

    # The workspace is a tombstone nobody can sign in to.
    async with system_session(ws.sessions) as s:
        tenant = (
            await s.execute(
                text("SELECT status, name, external_org_id FROM tenants WHERE id = :id"),
                {"id": ws.tenant_id},
            )
        ).one()
    assert tenant.status == "deleted"
    assert tenant.external_org_id is None
    assert "Synthetic" not in tenant.name
    assert (await client.get("/api/v1/me", headers=ws.headers())).status_code in (401, 403)

    # The request records counts only, and a timer waits for the retention date.
    async with tenant_session(ctx_of(ws), ws.sessions) as s:
        summary, status = (
            await s.execute(
                text("SELECT summary, status FROM tenant_data_requests WHERE id = :id"),
                {"id": body["id"]},
            )
        ).one()
        timer = (
            await s.execute(
                text(
                    "SELECT kind, due_at FROM timers WHERE subject_id = :id AND status = 'pending'"
                ),
                {"id": body["id"]},
            )
        ).one()
    assert status == "retaining"
    assert summary["documents_retained"] == 1
    assert summary["rows_deleted"] > 50
    assert timer.kind == DataRightsTimer.RETENTION_PURGE.value

    # Running the purge again is harmless.
    with clock.frozen_at(clock.now() + timedelta(days=16)):
        assert await jobs.purge(ctx_of(ws), uuid.UUID(body["id"])) == "retaining"
    assert await counts(other_ws) == other_rows

    # After the retention date the last document and its file go.
    with clock.frozen_at(clock.now() + timedelta(days=366 * 9)):
        assert await jobs.retention_purge(ctx_of(ws), uuid.UUID(body["id"])) == "completed"
    left = {t: n for t, n in (await counts(ws)).items() if n}
    assert left == {"tenant_data_requests": 1}, left
    assert _objects(storage, ws) == set()
    assert await counts(other_ws) == other_rows


async def test_retention_purge_keeps_documents_not_yet_due(
    client: httpx.AsyncClient, ws: Workspace, storage: FakeStorage, vectors: VectorRepository
) -> None:
    await seed(client, ws, vectors, storage)
    body = await _schedule(client, ws)
    jobs = jobs_for(ws, storage, vectors)
    with clock.frozen_at(clock.now() + timedelta(days=15)):
        await jobs.purge(ctx_of(ws), uuid.UUID(body["id"]))
        assert await jobs.retention_purge(ctx_of(ws), uuid.UUID(body["id"])) == "retaining"
    assert (await counts(ws))["documents"] == 1


async def test_frozen_rule_packs_stay_frozen_outside_a_purge_of_their_workspace(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    """The purge switch only opens deletes for the tenant it names (migration 0031)."""
    r = await client.post("/api/v1/rule-packs/install-starter", headers=ws.headers())
    assert r.status_code == 200

    async def delete_versions(switch: str) -> None:
        async with tenant_session(ctx_of(ws), ws.sessions) as s:
            await s.execute(text("SELECT set_config('app.tenant_purge', :t, true)"), {"t": switch})
            await s.execute(text("DELETE FROM rule_pack_versions"))

    for switch in ("", str(other_ws.tenant_id)):
        with pytest.raises(DBAPIError, match="published"):
            await delete_versions(switch)
    async with tenant_session(ctx_of(ws), ws.sessions) as s:
        await s.execute(
            text("SELECT set_config('app.tenant_purge', :t, true)"), {"t": str(ws.tenant_id)}
        )
        await s.execute(text("DELETE FROM doc_requirement_rules"))
        await s.execute(text("DELETE FROM document_dependencies"))
        deleted = (await s.execute(text("DELETE FROM rule_pack_versions"))).rowcount
    assert deleted > 0
