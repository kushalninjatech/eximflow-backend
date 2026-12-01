"""Comments with @mentions: create, edit history, permissions, archive, and mention notifications
pushed live to the mentioned member only."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest

from app.clients.auth.fake import FakeAuthProvider
from app.clients.stream.factory import get_stream_bus
from app.clients.stream.fake import MemoryStreamBus
from app.core.constants import Role
from app.services.auth_service import AuthService
from app.services.stream_service import visible_to
from tests.integration.conftest import Workspace
from tests.integration.records.conftest import API, member_id, ok, party, rows, shipment

pytestmark = pytest.mark.asyncio
URL = f"{API}/comments"


async def _comment(
    client: httpx.AsyncClient,
    ws: Workspace,
    subject: dict[str, Any],
    kind: str,
    headers: dict[str, str] | None = None,
    **kw: Any,
) -> dict[str, Any]:
    body = {"subject_type": kind, "subject_id": subject["id"], "body": "Please check", **kw}
    return await ok(await client.post(URL, json=body, headers=headers or ws.headers()), 201)


async def test_comment_with_a_mention_notifies_only_that_member(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    ops = await ws.add_member(Role.OPS, name="Asha Ops")
    other = await ws.add_member(Role.OPS)
    ops_id = await member_id(ws, ops)
    s = await shipment(client, ws)
    bus = get_stream_bus()
    assert isinstance(bus, MemoryStreamBus)
    before = len(bus.published)
    c = await _comment(client, ws, s, "shipment", mentioned_user_ids=[str(ops_id)])
    assert c["mentioned_user_ids"] == [str(ops_id)]

    mine = await ok(await client.get(f"{API}/notifications", headers=ops))
    assert mine["unread_count"] == 1
    n = mine["items"][0]
    assert n["kind"] == "mention"
    assert n["title"] == "Synthetic Owner mentioned you"
    assert n["subject_type"] == "shipment"
    assert n["subject_id"] == s["id"]
    assert s["ref"] in n["body"]
    assert "Please check" in n["body"]
    theirs = await ok(await client.get(f"{API}/notifications", headers=other))
    assert theirs["items"] == []

    # Pushed live, to the recipient only; never in the shared activity feed.
    pushed = [m for m in bus.published[before:] if m.type == "notification.created"]
    assert len(pushed) == 1
    who = await AuthService(ws.sessions).resolve(
        await FakeAuthProvider().verify(ops["Authorization"].removeprefix("Bearer "))
    )
    bystander = await AuthService(ws.sessions).resolve(
        await FakeAuthProvider().verify(other["Authorization"].removeprefix("Bearer "))
    )
    assert visible_to(pushed[0], who)
    assert not visible_to(pushed[0], bystander)
    feed = await ok(await client.get(f"{API}/activity", headers=ws.headers()))
    assert not [e for e in feed["items"] if e["type"].startswith("notification.")]
    # Comment text stays out of events and audit.
    payloads = await rows(
        ws,
        "SELECT payload::text FROM domain_events WHERE type = 'comment.created' AND subject_id = :id",
        id=uuid.UUID(s["id"]),
    )
    assert "Please check" not in payloads[0][0]


async def test_mentioning_someone_outside_the_workspace_is_refused(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    p = await party(client, ws)
    r = await client.post(
        URL,
        json={
            "subject_type": "party",
            "subject_id": p["id"],
            "body": "hi",
            "mentioned_user_ids": [str(other_ws.owner_id)],
        },
        headers=ws.headers(),
    )
    assert r.status_code == 400
    assert r.json()["details"]["code"] == "mention_not_member"


async def test_edits_keep_history_and_notify_new_mentions_only(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    a = await ws.add_member(Role.OPS)
    b = await ws.add_member(Role.OPS)
    a_id, b_id = await member_id(ws, a), await member_id(ws, b)
    p = await party(client, ws)
    c = await _comment(client, ws, p, "party", mentioned_user_ids=[str(a_id)])
    r = await client.patch(
        f"{URL}/{c['id']}",
        json={"body": "Updated text", "mentioned_user_ids": [str(a_id), str(b_id)]},
        headers={**ws.headers(), "If-Match": f'W/"{c["version"]}"'},
    )
    edited = await ok(r)
    assert edited["body"] == "Updated text"
    assert edited["edited_at"] is not None
    assert edited["version"] == 2
    revisions = await ok(await client.get(f"{URL}/{c['id']}/revisions", headers=ws.headers()))
    assert [(x["body"], x["replaced_by_version"]) for x in revisions] == [("Please check", 2)]
    assert len((await ok(await client.get(f"{API}/notifications", headers=a)))["items"]) == 1
    assert len((await ok(await client.get(f"{API}/notifications", headers=b)))["items"]) == 1
    # Same text again: nothing changes.
    same = await ok(
        await client.patch(
            f"{URL}/{c['id']}",
            json={"body": "Updated text", "mentioned_user_ids": [str(a_id), str(b_id)]},
            headers={**ws.headers(), "If-Match": 'W/"2"'},
        )
    )
    assert same["version"] == 2
    history = await ok(
        await client.get(
            f"{API}/audit",
            params={"subject_type": "party", "subject_id": p["id"]},
            headers=ws.headers(),
        )
    )
    body_changes = [d for e in history["items"] for d in e["diffs"] if d["field"] == "body"]
    assert body_changes
    assert body_changes[0]["masked"] is True


async def test_only_the_author_edits_and_only_author_or_admin_removes(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    ops = await ws.add_member(Role.OPS)
    other_ops = await ws.add_member(Role.OPS)
    p = await party(client, ws)
    c = await _comment(client, ws, p, "party", headers=ops)
    match = {"If-Match": f'W/"{c["version"]}"'}
    r = await client.patch(
        f"{URL}/{c['id']}", json={"body": "x"}, headers={**ws.headers(), **match}
    )
    assert r.status_code == 403
    r = await client.delete(f"{URL}/{c['id']}", headers={**other_ops, **match})
    assert r.status_code == 403
    r = await client.delete(f"{URL}/{c['id']}", headers={**ws.headers(), **match})
    assert r.status_code == 204
    listed = await ok(
        await client.get(URL, params={"subject_type": "party", "subject_id": p["id"]}, headers=ops)
    )
    assert listed["items"] == []
    assert (await client.get(f"{URL}/{c['id']}/revisions", headers=ops)).status_code == 404


async def test_comments_list_oldest_first_with_pagination(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await party(client, ws)
    ids = [(await _comment(client, ws, p, "party", body=f"n{i}"))["id"] for i in range(3)]
    page = await ok(
        await client.get(
            URL,
            params={"subject_type": "party", "subject_id": p["id"], "limit": 2},
            headers=ws.headers(),
        )
    )
    assert [c["id"] for c in page["items"]] == ids[:2]
    rest = await ok(
        await client.get(
            URL,
            params={
                "subject_type": "party",
                "subject_id": p["id"],
                "limit": 2,
                "cursor": page["next_cursor"],
            },
            headers=ws.headers(),
        )
    )
    assert [c["id"] for c in rest["items"]] == ids[2:]


async def test_comments_on_a_task_follow_the_tasks_record(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await shipment(client, ws)
    task = await ok(
        await client.post(
            f"{API}/tasks",
            json={"subject_type": "shipment", "subject_id": s["id"], "title": "VGM"},
            headers=ws.headers(),
        ),
        201,
    )
    await _comment(client, ws, task, "task")
    finance = await ws.add_member(Role.FINANCE)
    r = await client.get(
        URL, params={"subject_type": "task", "subject_id": task["id"]}, headers=finance
    )
    assert r.status_code == 200
    r = await client.post(
        URL, json={"subject_type": "task", "subject_id": task["id"], "body": "x"}, headers=finance
    )
    assert r.status_code == 403
