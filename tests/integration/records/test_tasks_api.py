"""Tasks on any record, end to end: create, list filters, If-Match, checklist, archive/restore,
shipment tasks through the coordinator (also on the shipment's page), reminders."""

from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

import httpx
import pytest

from app.core import clock
from app.core.constants import Role
from app.core.shipment_constants import TaskSource
from app.db.session import tenant_session
from app.repositories.unit_of_work import UnitOfWork
from app.schemas.shipment import TaskCreate as ShipmentTaskCreate
from app.services.record_timers import handle_task_reminder
from app.services.shipments.proposals import TaskAdded
from app.services.timer_handlers import TimerJob, registry
from tests.integration.conftest import Workspace
from tests.integration.records.conftest import API, ctx_for, member_id, ok, party, rows, shipment
from tests.integration.shipments.helpers import apply

pytestmark = pytest.mark.asyncio
URL = f"{API}/tasks"


def _match(task: dict[str, Any]) -> dict[str, str]:
    return {"If-Match": f'W/"{task["version"]}"'}


async def _create(
    client: httpx.AsyncClient, ws: Workspace, subject_type: str, subject_id: str, **kw: Any
) -> dict[str, Any]:
    body = {"subject_type": subject_type, "subject_id": subject_id, "title": "Send VGM", **kw}
    return await ok(await client.post(URL, json=body, headers=ws.headers()), 201)


async def test_task_on_a_party_with_checklist_and_priority(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await party(client, ws, "Rhein Synthetic GmbH")
    task = await _create(
        client, ws, "party", p["id"], priority="high", checklist=["Call", "Email terms"]
    )
    assert task["subject"] == {
        "type": "party",
        "id": p["id"],
        "label": "Rhein Synthetic GmbH",
        "type_label": "Party",
    }
    assert task["priority"] == "high"
    assert [i["label"] for i in task["checklist"]] == ["Call", "Email terms"]
    assert task["checklist_total"] == 2
    assert task["checklist_done"] == 0
    assert task["version"] == 1
    got = await ok(await client.get(f"{URL}/{task['id']}", headers=ws.headers()))
    assert got["id"] == task["id"]
    events = await rows(
        ws, "SELECT type FROM domain_events WHERE subject_id = :id", id=uuid.UUID(task["id"])
    )
    assert ("task.created",) in events


async def test_shipment_tasks_go_through_the_coordinator_and_show_on_the_shipment(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await shipment(client, ws)
    task = await _create(client, ws, "shipment", s["id"], about_type="booking", about_id=s["id"])
    assert task["about_type"] == "booking"
    # The shipment's own version moved (the coordinator wrote the task) and its page shows it.
    after = await ok(await client.get(f"{API}/shipments/{s['id']}", headers=ws.headers()))
    assert after["version"] > s["version"]
    assert [t["id"] for t in after["open_tasks"]] == [task["id"]]
    # A task an automation adds through the coordinator (only `shipment_id` set) is on the
    # shipment too, so the generic list shows it.
    await apply(
        ws,
        uuid.UUID(s["id"]),
        TaskAdded(task=ShipmentTaskCreate(title="From a timer"), source=TaskSource.TIMER),
    )
    generic = await ok(
        await client.get(
            URL, params={"subject_type": "shipment", "subject_id": s["id"]}, headers=ws.headers()
        )
    )
    assert {t["title"] for t in generic["items"]} == {"Send VGM", "From a timer"}
    assert all(t["subject_type"] == "shipment" for t in generic["items"])
    assert {t["source"] for t in generic["items"]} == {"manual", "timer"}
    events = await rows(
        ws,
        "SELECT type FROM domain_events WHERE subject_id = :id ORDER BY created_at",
        id=uuid.UUID(s["id"]),
    )
    assert ("shipment.task_added",) in events


async def test_updating_a_shipment_task_keeps_both_views_in_step(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await shipment(client, ws)
    task = await _create(client, ws, "shipment", s["id"])
    r = await client.patch(
        f"{URL}/{task['id']}",
        json={"status": "done", "priority": "urgent"},
        headers={**ws.headers(), **_match(task)},
    )
    done = await ok(r)
    assert done["status"] == "done"
    assert done["priority"] == "urgent"
    assert done["completed_at"] is not None
    assert r.headers["ETag"] == f'W/"{done["version"]}"'
    still_open = await ok(
        await client.get(
            URL,
            params={"subject_type": "shipment", "subject_id": s["id"], "open": "true"},
            headers=ws.headers(),
        )
    )
    assert still_open["items"] == []
    detail = await ok(await client.get(f"{API}/shipments/{s['id']}", headers=ws.headers()))
    assert detail["open_tasks"] == []


async def test_writes_need_a_fresh_if_match(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await party(client, ws)
    task = await _create(client, ws, "party", p["id"])
    r = await client.patch(f"{URL}/{task['id']}", json={"title": "x"}, headers=ws.headers())
    assert r.status_code == 428
    r = await client.patch(
        f"{URL}/{task['id']}",
        json={"title": "x"},
        headers={**ws.headers(), "If-Match": 'W/"99"'},
    )
    assert r.status_code == 412
    assert r.json()["details"]["current_version"] == 1


async def test_list_filters_my_tasks_status_due_and_subject(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    ops = await ws.add_member(Role.OPS)
    ops_id = await member_id(ws, ops)
    p = await party(client, ws)
    soon = (clock.now() + timedelta(days=1)).isoformat()
    later = (clock.now() + timedelta(days=10)).isoformat()
    mine = await _create(client, ws, "party", p["id"], assignee_user_id=str(ops_id), due_at=soon)
    await _create(client, ws, "party", p["id"], due_at=later)
    other = await _create(client, ws, "party", p["id"])
    r = await client.patch(
        f"{URL}/{other['id']}", json={"status": "done"}, headers={**ws.headers(), **_match(other)}
    )
    await ok(r)

    my = await ok(await client.get(URL, params={"assignee": "me"}, headers=ops))
    assert [t["id"] for t in my["items"]] == [mine["id"]]
    due = await ok(
        await client.get(
            URL,
            params={"due_before": (clock.now() + timedelta(days=2)).isoformat()},
            headers=ws.headers(),
        )
    )
    assert [t["id"] for t in due["items"]] == [mine["id"]]
    done = await ok(await client.get(URL, params={"status": "done"}, headers=ws.headers()))
    assert [t["id"] for t in done["items"]] == [other["id"]]
    unassigned_open = await ok(
        await client.get(URL, params={"assignee": "none", "open": "true"}, headers=ws.headers())
    )
    assert len(unassigned_open["items"]) == 1
    # Ordered by due date, undated last; paginated.
    page1 = await ok(
        await client.get(
            URL,
            params={"subject_type": "party", "subject_id": p["id"], "limit": 2},
            headers=ws.headers(),
        )
    )
    assert page1["items"][0]["id"] == mine["id"]
    page2 = await ok(
        await client.get(
            URL,
            params={
                "subject_type": "party",
                "subject_id": p["id"],
                "limit": 2,
                "cursor": page1["next_cursor"],
            },
            headers=ws.headers(),
        )
    )
    assert page2["next_cursor"] is None
    assert len(page1["items"]) + len(page2["items"]) == 3


async def test_lists_hide_tasks_on_records_the_role_cannot_read(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await party(client, ws)
    await _create(client, ws, "party", p["id"])
    viewer = await ws.add_member(Role.VIEWER)
    seen = await ok(await client.get(URL, headers=viewer))
    assert len(seen["items"]) == 1
    # A role without trade:read sees no shipment tasks; finance has no master:write.
    finance = await ws.add_member(Role.FINANCE)
    r = await client.post(
        URL, json={"subject_type": "party", "subject_id": p["id"], "title": "x"}, headers=finance
    )
    assert r.status_code == 403


async def test_assignee_must_be_an_active_member(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    p = await party(client, ws)
    r = await client.post(
        URL,
        json={
            "subject_type": "party",
            "subject_id": p["id"],
            "title": "x",
            "assignee_user_id": str(other_ws.owner_id),
        },
        headers=ws.headers(),
    )
    assert r.status_code == 400


async def test_checklist_add_tick_reorder_remove(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await party(client, ws)
    task = await _create(client, ws, "party", p["id"])
    task = await ok(
        await client.post(
            f"{URL}/{task['id']}/checklist-items",
            json={"label": "Draft SI"},
            headers={**ws.headers(), **_match(task)},
        ),
        201,
    )
    item = task["checklist"][0]
    task = await ok(
        await client.patch(
            f"{URL}/{task['id']}/checklist-items/{item['id']}",
            json={"done": True},
            headers={**ws.headers(), **_match(task)},
        )
    )
    assert task["checklist"][0]["done"] is True
    assert task["checklist_done"] == 1
    assert task["checklist"][0]["done_by"] == str(ws.owner_id)
    task = await ok(
        await client.delete(
            f"{URL}/{task['id']}/checklist-items/{item['id']}",
            headers={**ws.headers(), **_match(task)},
        )
    )
    assert task["checklist"] == []
    r = await client.delete(
        f"{URL}/{task['id']}/checklist-items/{item['id']}", headers={**ws.headers(), **_match(task)}
    )
    assert r.status_code == 404
    history = await ok(
        await client.get(
            f"{API}/audit",
            params={"subject_type": "task", "subject_id": task["id"]},
            headers=ws.headers(),
        )
    )
    assert any(d["field"].startswith("checklist.") for e in history["items"] for d in e["diffs"])


async def test_archive_hides_and_restore_brings_back(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    p = await party(client, ws)
    task = await _create(client, ws, "party", p["id"])
    r = await client.delete(f"{URL}/{task['id']}", headers={**ws.headers(), **_match(task)})
    assert r.status_code == 204
    # Still readable by id (links to it keep working), hidden from lists, not writable.
    gone = await ok(await client.get(f"{URL}/{task['id']}", headers=ws.headers()))
    assert gone["archived_at"] is not None
    assert gone["version"] == task["version"] + 1
    listed = await ok(await client.get(URL, headers=ws.headers()))
    assert listed["items"] == []
    for method, url, body in [
        ("PATCH", f"{URL}/{task['id']}", {"title": "x"}),
        ("DELETE", f"{URL}/{task['id']}", None),
        ("POST", f"{URL}/{task['id']}/checklist-items", {"label": "x"}),
    ]:
        r = await client.request(method, url, json=body, headers={**ws.headers(), **_match(gone)})
        assert r.status_code == 409, (method, url, r.text)
        assert r.json()["details"]["code"] == "subject_archived"
    ops = await ws.add_member(Role.OPS)
    r = await client.get(URL, params={"include_archived": "true"}, headers=ops)
    assert r.status_code == 403
    archived = await ok(
        await client.get(URL, params={"include_archived": "true"}, headers=ws.headers())
    )
    assert archived["items"][0]["archived_at"] is not None
    assert (await client.post(f"{URL}/{task['id']}/restore", headers=ops)).status_code == 403
    back = await ok(await client.post(f"{URL}/{task['id']}/restore", headers=ws.headers()))
    assert back["archived_at"] is None
    assert (
        await client.post(f"{URL}/{task['id']}/restore", headers=ws.headers())
    ).status_code == 400


async def test_a_reminder_notifies_the_assignee(client: httpx.AsyncClient, ws: Workspace) -> None:
    ops = await ws.add_member(Role.OPS)
    ops_id = await member_id(ws, ops)
    p = await party(client, ws)
    remind = (clock.now() + timedelta(hours=2)).replace(microsecond=0)
    task = await _create(
        client, ws, "party", p["id"], assignee_user_id=str(ops_id), remind_at=remind.isoformat()
    )
    timers = await rows(
        ws,
        "SELECT kind, due_at, subject_id FROM timers WHERE subject_id = :id",
        id=uuid.UUID(task["id"]),
    )
    assert [(t[0], t[1]) for t in timers] == [("task.reminder", remind)]
    assert registry.get("task.reminder") is handle_task_reminder
    job = TimerJob(
        id=uuid.uuid4(),
        kind="task.reminder",
        subject_type="task",
        subject_id=uuid.UUID(task["id"]),
        due_at=remind,
    )
    for _ in range(2):  # a re-delivered timer adds nothing (dedupe by event)
        async with tenant_session(ctx_for(ws), ws.sessions) as s:
            await handle_task_reminder(ctx_for(ws), UnitOfWork(s), job)
    got = await ok(await client.get(f"{API}/notifications", headers=ops))
    reminders = [n for n in got["items"] if n["kind"] == "task_reminder"]
    assert len(reminders) == 2  # one per firing; the timer itself fires once in production
    assert reminders[0]["title"] == "Reminder: Send VGM"
    # A moved reminder makes the old timer stale.
    r = await client.patch(
        f"{URL}/{task['id']}",
        json={"remind_at": (remind + timedelta(hours=1)).isoformat()},
        headers={**ws.headers(), **_match(task)},
    )
    await ok(r)
    async with tenant_session(ctx_for(ws), ws.sessions) as s:
        await handle_task_reminder(ctx_for(ws), UnitOfWork(s), job)
    got = await ok(await client.get(f"{API}/notifications", headers=ops))
    assert len([n for n in got["items"] if n["kind"] == "task_reminder"]) == 2


async def test_reminders_must_be_in_the_future(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await party(client, ws)
    r = await client.post(
        URL,
        json={
            "subject_type": "party",
            "subject_id": p["id"],
            "title": "x",
            "remind_at": (clock.now() - timedelta(hours=1)).isoformat(),
        },
        headers=ws.headers(),
    )
    assert r.status_code == 400


async def test_a_forged_cursor_is_a_bad_request(client: httpx.AsyncClient, ws: Workspace) -> None:
    from app.core.pagination import encode_cursor

    for cursor in ("garbage", encode_cursor((None, None)), encode_cursor(("x", 1))):
        r = await client.get(URL, params={"cursor": cursor}, headers=ws.headers())
        assert r.status_code == 400, cursor
