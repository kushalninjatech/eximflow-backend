"""Row-level security for every record-framework table: a row written in one workspace is
invisible to, and can't be written into, another (beyond the schema-wide check in
test_rls_all_tables)."""

from __future__ import annotations

import uuid

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.records.conftest import API, ctx_for, member_id, ok, party
from tests.synthetic_documents import pdf

pytestmark = pytest.mark.asyncio

TABLES = (
    "tasks",
    "task_checklist_items",
    "comments",
    "comment_revisions",
    "file_links",
    "interactions",
    "notifications",
    "notification_preferences",
    "exports",
)


async def _fill(client: httpx.AsyncClient, ws: Workspace) -> None:
    from app.core.constants import Role

    ops = await ws.add_member(Role.OPS)
    ops_id = await member_id(ws, ops)
    p = await party(client, ws)
    h = ws.headers()
    task = await ok(
        await client.post(
            f"{API}/tasks",
            json={"subject_type": "party", "subject_id": p["id"], "title": "t", "checklist": ["a"]},
            headers=h,
        ),
        201,
    )
    c = await ok(
        await client.post(
            f"{API}/comments",
            json={
                "subject_type": "task",
                "subject_id": task["id"],
                "body": "b",
                "mentioned_user_ids": [str(ops_id)],
            },
            headers=h,
        ),
        201,
    )
    await ok(
        await client.patch(
            f"{API}/comments/{c['id']}",
            json={"body": "b2"},
            headers={**h, "If-Match": 'W/"1"'},
        )
    )
    await ok(
        await client.post(
            f"{API}/files",
            files={"file": ("f.pdf", pdf([[f"rls {uuid.uuid4()}"]]), "application/pdf")},
            data={"subject_type": "party", "subject_id": p["id"]},
            headers=h,
        ),
        201,
    )
    await ok(
        await client.post(
            f"{API}/interactions",
            json={
                "subject_type": "party",
                "subject_id": p["id"],
                "kind": "note",
                "occurred_at": "2026-11-30T10:00:00Z",
                "summary": "s",
            },
            headers=h,
        ),
        201,
    )
    await ok(await client.put(f"{API}/me/notification-preferences", json={}, headers=ops))
    await ok(await client.post(f"{API}/exports", json={"resource": "parties"}, headers=h), 202)


async def _count(ws: Workspace, table: str) -> int:
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        return int((await s.execute(text(f"SELECT count(*) FROM {table}"))).scalar_one())


async def test_every_record_table_is_tenant_isolated(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    await _fill(client, ws)
    for table in TABLES:
        assert await _count(ws, table) >= 1, table
        assert await _count(other_ws, table) == 0, table


@pytest.mark.parametrize("table", ["comments", "notifications", "exports", "file_links"])
async def test_rows_cannot_be_moved_into_another_workspace(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, table: str
) -> None:
    await _fill(client, ws)
    with pytest.raises(DBAPIError):
        async with tenant_session(ctx_for(ws), ws.sessions) as s:
            await s.execute(text(f"UPDATE {table} SET tenant_id = :t"), {"t": other_ws.tenant_id})
