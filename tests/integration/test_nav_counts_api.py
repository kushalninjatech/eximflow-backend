"""GET /me/nav-counts: the sidebar's waiting-work counts, each equal to its list screen (SH-01,
SH-02)."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import httpx

from app.core import clock
from app.core.constants import Role
from app.core.shipment_constants import TaskStatus
from app.db.session import tenant_session
from app.models.message import MessageThread
from app.models.task import Task
from tests.integration.approvals.conftest import (
    Recipient,
    make_recipient,
    mark_contacted,
    proposal,
    propose,
)
from tests.integration.conftest import Workspace
from tests.integration.messages.support import system, thread
from tests.integration.platform_access.support import create_role, member_with_role
from tests.integration.records.conftest import member_id

URL = "/api/v1/me/nav-counts"


async def counts(client: httpx.AsyncClient, headers: dict[str, str]) -> dict[str, int]:
    r = await client.get(URL, headers=headers)
    assert r.status_code == 200, r.text
    body: dict[str, int] = r.json()
    return body


async def pending_approval(ws: Workspace, r: Recipient, **overrides: Any) -> str:
    return str((await propose(ws, proposal(r, **overrides))).approval.id)


async def make_task(
    ws: Workspace,
    assignee: uuid.UUID | None,
    *,
    status: TaskStatus = TaskStatus.OPEN,
    record_type: str = "party",
    archived: bool = False,
) -> None:
    async with tenant_session(system(ws), ws.sessions) as s:
        s.add(
            Task(
                tenant_id=ws.tenant_id,
                record_type=record_type,
                record_id=uuid.uuid4(),
                title="Synthetic task",
                assignee_user_id=assignee,
                status=status.value,
                archived_at=clock.now() if archived else None,
            )
        )


async def mark_thread(
    ws: Workspace, thread_id: uuid.UUID, *, read: bool = False, archive_after: bool = False
) -> None:
    """Read the conversation now, or archive it after its newest message."""
    async with tenant_session(system(ws), ws.sessions) as s:
        row = await s.get(MessageThread, thread_id)
        assert row is not None
        assert row.last_message_at is not None
        if read:
            row.read_at = row.last_message_at + timedelta(minutes=1)
        if archive_after:
            row.archived_at = row.last_message_at + timedelta(minutes=1)


async def test_ac1_shape(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.get(URL, headers=ws.headers())
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/json")
    assert r.json() == {"approvals": 0, "inbox": 0, "tasks": 0}
    viewer = await ws.add_member(Role.VIEWER)
    assert await counts(client, viewer) == {"approvals": 0, "inbox": 0, "tasks": 0}


async def test_ac2_approvals_match_pending_tab(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await make_recipient(ws)
    await mark_contacted(ws, r)
    ids = [await pending_approval(ws, r) for _ in range(5)]
    for approval_id in ids[:2]:
        done = await client.post(
            f"/api/v1/approvals/{approval_id}/reject",
            json={"reason": "not now"},
            headers=ws.headers(),
        )
        assert done.status_code == 200, done.text
    # A pending approval past its deadline still counts.
    await pending_approval(ws, r, expires_at=clock.now() + timedelta(hours=1))
    with clock.frozen_at(clock.now() + timedelta(hours=2)):
        listed = await client.get(
            "/api/v1/approvals", params={"status": "pending"}, headers=ws.headers()
        )
        tab_all = listed.json()["counts"]["all"]
        assert tab_all == 4
        assert (await counts(client, ws.headers()))["approvals"] == tab_all
        other = await ws.add_member(Role.FINANCE)
        assert (await counts(client, other))["approvals"] == tab_all


async def test_ac3_inbox_matches_unread_filter(client: httpx.AsyncClient, ws: Workspace) -> None:
    for _ in range(2):
        await thread(ws, party_id=None)
    read, _, _ = await thread(ws, party_id=None)
    await mark_thread(ws, read, read=True)
    archived, _, _ = await thread(ws, party_id=None)
    await mark_thread(ws, archived, archive_after=True)
    listed = await client.get(
        "/api/v1/inbox/threads", params={"filter": "unread"}, headers=ws.headers()
    )
    assert listed.status_code == 200, listed.text
    assert len(listed.json()["items"]) == 2
    assert (await counts(client, ws.headers()))["inbox"] == 2


async def test_ac3_a_thread_archived_before_its_newest_message_counts_as_unread(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    tid, _, _ = await thread(ws, party_id=None)
    async with tenant_session(system(ws), ws.sessions) as s:
        row = await s.get(MessageThread, tid)
        assert row is not None
        assert row.last_message_at is not None
        row.archived_at = row.last_message_at - timedelta(minutes=5)
    assert (await counts(client, ws.headers()))["inbox"] == 1
    listed = await client.get(
        "/api/v1/inbox/threads", params={"filter": "unread"}, headers=ws.headers()
    )
    assert len(listed.json()["items"]) == 1


async def test_ac4_only_my_open_tasks(client: httpx.AsyncClient, ws: Workspace) -> None:
    me = ws.owner_id
    ops = await ws.add_member(Role.OPS)
    other = await member_id(ws, ops)
    for status in (
        TaskStatus.OPEN,
        TaskStatus.IN_PROGRESS,
        TaskStatus.WAITING_EXTERNAL,
        TaskStatus.BLOCKED,
        TaskStatus.DONE,
        TaskStatus.CANCELLED,
    ):
        await make_task(ws, me, status=status)
    await make_task(ws, other)
    await make_task(ws, None)
    await make_task(ws, me, archived=True)
    assert (await counts(client, ws.headers()))["tasks"] == 4
    listed = await client.get(
        "/api/v1/tasks", params={"assignee": str(me), "open": "true"}, headers=ws.headers()
    )
    assert len(listed.json()["items"]) == 4
    assert (await counts(client, ops))["tasks"] == 1


async def test_ac5_unreadable_record_types_not_counted(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    ops = await ws.add_member(Role.OPS)
    ops_id = await member_id(ws, ops)
    await make_task(ws, ops_id, record_type="party")
    await make_task(ws, ops_id, record_type="invoice")  # finance-only record
    assert (await counts(client, ops))["tasks"] == 1
    listed = await client.get(
        "/api/v1/tasks", params={"assignee": str(ops_id), "open": "true"}, headers=ops
    )
    assert len(listed.json()["items"]) == 1
    # A role that may read invoices does count them.
    finance = await ws.add_member(Role.FINANCE)
    finance_id = await member_id(ws, finance)
    await make_task(ws, finance_id, record_type="invoice")
    assert (await counts(client, finance))["tasks"] == 1


async def test_ac6_other_tenant_isolated(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    before = await counts(client, ws.headers())
    r = await make_recipient(other_ws)
    await mark_contacted(other_ws, r)
    await pending_approval(other_ws, r)
    await thread(other_ws, party_id=None)
    await make_task(other_ws, other_ws.owner_id)
    assert await counts(client, ws.headers()) == before
    assert await counts(client, other_ws.headers()) == {"approvals": 1, "inbox": 1, "tasks": 1}


async def test_ac7_auth_and_permission(client: httpx.AsyncClient, ws: Workspace) -> None:
    assert (await client.get(URL)).status_code == 401
    role = await create_role(client, ws, {"name": "Settings only", "permissions": ["tenant:read"]})
    nobody = await member_with_role(client, ws, role)
    r = await client.get(URL, headers=nobody)
    assert r.status_code == 403
    assert r.headers["content-type"].startswith("application/problem+json")


async def test_ac8_openapi_operation(client: httpx.AsyncClient) -> None:
    spec = (await client.get("/openapi.json")).json()
    op = spec["paths"]["/api/v1/me/nav-counts"]["get"]
    assert op["operationId"] == "get_my_nav_counts"
    assert op["summary"] == "Count my waiting work"
    assert op["tags"] == ["workspace"]
    assert op["x-screens"] == ["SH-01", "SH-02"]
