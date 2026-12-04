"""Calls and meetings log (BM-165, ADR 0398): follow-up task from `next_step_at`, edit by the
author within 7 days, archive, the workspace-wide list, isolation and migration 0499."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.core import clock
from app.core.config import Settings
from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.orders_support import requirement
from tests.integration.records.conftest import API, member_id, ok, party, rows, shipment
from tests.integration.test_migrations import _with_db, empty_db

__all__ = ["empty_db"]

URL = f"{API}/interactions"


def _body(subject_type: str, subject_id: str, **kw: Any) -> dict[str, Any]:
    return {
        "subject_type": subject_type,
        "subject_id": subject_id,
        "kind": "call",
        "occurred_at": (clock.now() - timedelta(hours=1)).isoformat(),
        "duration_minutes": 12,
        "summary": "Buyer wants 5% lower on 2 containers",
        **kw,
    }


async def _log(
    client: httpx.AsyncClient, headers: dict[str, str], body: dict[str, Any], status: int = 201
) -> dict[str, Any]:
    return await ok(await client.post(URL, json=body, headers=headers), status)


def _if_match(version: int) -> str:
    return f'W/"{version}"'


async def _patch(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    iid: str,
    version: int | None,
    **fields: Any,
) -> httpx.Response:
    h = dict(headers)
    if version is not None:
        h["If-Match"] = _if_match(version)
    return await client.patch(f"{URL}/{iid}", json=fields, headers=h)


async def _task(client: httpx.AsyncClient, ws: Workspace, task_id: str) -> dict[str, Any]:
    return await ok(await client.get(f"{API}/tasks/{task_id}", headers=ws.headers()))


async def _age(ws: Workspace, iid: str, days: int) -> None:
    await rows(
        ws,
        "UPDATE interactions SET created_at = created_at - make_interval(days => :d)"
        " WHERE id = CAST(:i AS uuid) RETURNING id",
        d=days,
        i=iid,
    )


# ------------------------------------------------------------------ AC1, AC2


@pytest.mark.asyncio
async def test_ac1_follow_up_task(client: httpx.AsyncClient, ws: Workspace) -> None:
    due = (clock.now() + timedelta(days=1)).replace(microsecond=0)
    owner = await member_id(ws, ws.headers())

    p = await party(client, ws)
    made = await _log(
        client,
        ws.headers(),
        _body(
            "party",
            p["id"],
            next_step="Send revised quote",
            next_step_at=due.isoformat(),
            create_task=True,
        ),
    )
    assert made["task_id"] is not None
    assert made["version"] == 1
    assert made["archived_at"] is None
    task = await _task(client, ws, made["task_id"])
    assert task["title"] == "Send revised quote"
    assert datetime.fromisoformat(task["due_at"]) == due
    assert task["assignee_user_id"] == str(owner)
    assert (task["subject_type"], task["subject_id"]) == ("party", p["id"])
    listed = await ok(
        await client.get(
            f"{API}/tasks",
            params={"subject_type": "party", "subject_id": p["id"]},
            headers=ws.headers(),
        )
    )
    assert [t["id"] for t in listed["items"]] == [made["task_id"]]

    # The enquiry screen (ENQ-05): the subject is the requirement.
    req = await requirement(client, ws, p["id"])
    enq = await _log(
        client,
        ws.headers(),
        _body(
            "requirement",
            req["id"],
            next_step="Send revised quote",
            next_step_at=due.isoformat(),
            create_task=True,
        ),
    )
    enq_task = await _task(client, ws, enq["task_id"])
    assert (enq_task["subject_type"], enq_task["subject_id"]) == ("requirement", req["id"])
    assert datetime.fromisoformat(enq_task["due_at"]) == due

    # No task unless asked, even with a date.
    plain = await _log(client, ws.headers(), _body("party", p["id"], next_step_at=due.isoformat()))
    assert plain["task_id"] is None

    # No next step: the task is named after the kind.
    unnamed = await _log(
        client,
        ws.headers(),
        _body("party", p["id"], kind="meeting", next_step_at=due.isoformat(), create_task=True),
    )
    assert (await _task(client, ws, unnamed["task_id"]))["title"] == "Follow up: Meeting"


@pytest.mark.asyncio
async def test_ac1_follow_up_task_on_a_shipment_goes_through_the_coordinator(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    s = await shipment(client, ws)
    due = (clock.now() + timedelta(days=2)).replace(microsecond=0)
    before = await ok(await client.get(f"{API}/shipments/{s['id']}", headers=ws.headers()))
    made = await _log(
        client,
        ws.headers(),
        _body(
            "shipment",
            s["id"],
            kind="meeting",
            next_step="Confirm the booking",
            next_step_at=due.isoformat(),
            create_task=True,
        ),
    )
    after = await ok(await client.get(f"{API}/shipments/{s['id']}", headers=ws.headers()))
    assert made["task_id"] in [t["id"] for t in after["open_tasks"]]
    # The coordinator wrote it: the shipment's own version moved and it announced the task.
    assert after["version"] > before["version"]
    events = await ok(
        await client.get(
            f"{API}/activity",
            params={"subject_type": "shipment", "subject_id": s["id"]},
            headers=ws.headers(),
        )
    )
    assert any(e["type"] == "shipment.task_added" for e in events["items"])

    # Moving the date later goes through the same coordinator (AC3 on a shipment).
    later = due + timedelta(days=3)
    moved = await _patch(client, ws.headers(), made["id"], 1, next_step_at=later.isoformat())
    await ok(moved)
    task = await _task(client, ws, made["task_id"])
    assert datetime.fromisoformat(task["due_at"]) == later
    final = await ok(await client.get(f"{API}/shipments/{s['id']}", headers=ws.headers()))
    assert final["version"] > after["version"]


@pytest.mark.asyncio
async def test_ac2_task_needs_date(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await party(client, ws)
    r = await client.post(
        URL,
        json=_body("party", p["id"], next_step="Send quote", create_task=True),
        headers=ws.headers(),
    )
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "next_step_at_required"
    # Nothing was left behind: no interaction, no task.
    assert (
        await ok(
            await client.get(
                URL, params={"subject_type": "party", "subject_id": p["id"]}, headers=ws.headers()
            )
        )
    )["items"] == []
    assert (
        await ok(
            await client.get(
                f"{API}/tasks",
                params={"subject_type": "party", "subject_id": p["id"]},
                headers=ws.headers(),
            )
        )
    )["items"] == []


# ------------------------------------------------------------------ AC3, AC4


@pytest.mark.asyncio
async def test_ac3_author_edit_moves_task(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await party(client, ws)
    due = (clock.now() + timedelta(days=1)).replace(microsecond=0)
    made = await _log(
        client,
        ws.headers(),
        _body(
            "party", p["id"], next_step="Send quote", next_step_at=due.isoformat(), create_task=True
        ),
    )
    later = due + timedelta(days=2)
    r = await _patch(
        client,
        ws.headers(),
        made["id"],
        1,
        summary="Buyer agreed 3%",
        outcome="Positive",
        next_step_at=later.isoformat(),
    )
    updated = await ok(r)
    assert r.headers["ETag"] == _if_match(2)
    assert updated["version"] == 2
    assert updated["summary"] == "Buyer agreed 3%"
    assert updated["outcome"] == "Positive"
    assert updated["created_by_name"]
    assert datetime.fromisoformat((await _task(client, ws, made["task_id"]))["due_at"]) == later
    got = await client.get(f"{URL}/{made['id']}", headers=ws.headers())
    assert got.headers["ETag"] == _if_match(2)
    # Audit row with the field changes; event for the feed.
    audit = await rows(
        ws,
        "SELECT action, changes FROM audit_log WHERE subject_type = 'party'"
        " AND subject_id = CAST(:s AS uuid) AND action = 'update'",
        s=p["id"],
    )
    assert len(audit) == 1
    changes = audit[0].changes
    assert set(changes) == {"summary", "outcome", "next_step_at"}
    assert changes["summary"] == {
        "from": "Buyer wants 5% lower on 2 containers",
        "to": "Buyer agreed 3%",
    }
    events = await ok(
        await client.get(
            f"{API}/activity",
            params={"subject_type": "party", "subject_id": p["id"]},
            headers=ws.headers(),
        )
    )
    assert any(e["type"] == "interaction.updated" for e in events["items"])
    # A done task keeps its date when the next step moves again.
    await ok(
        await client.patch(
            f"{API}/tasks/{made['task_id']}",
            json={"status": "done"},
            headers={
                **ws.headers(),
                "If-Match": _if_match((await _task(client, ws, made["task_id"]))["version"]),
            },
        )
    )
    again = await ok(
        await _patch(
            client,
            ws.headers(),
            made["id"],
            2,
            next_step_at=(later + timedelta(days=1)).isoformat(),
        )
    )
    assert again["version"] == 3
    assert datetime.fromisoformat((await _task(client, ws, made["task_id"]))["due_at"]) == later


@pytest.mark.asyncio
async def test_ac4_edit_rules(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await party(client, ws)
    made = await _log(client, ws.headers(), _body("party", p["id"]))
    iid = made["id"]
    other = await ws.add_member(Role.ADMIN)

    # Not the author (even an admin).
    r = await _patch(client, other, iid, 1, summary="Rewritten")
    assert r.status_code == 403
    assert r.json()["details"]["code"] == "interaction_not_author"

    # If-Match missing: 428; stale: 412.
    assert (await _patch(client, ws.headers(), iid, None, summary="x")).status_code == 428
    stale = await _patch(client, ws.headers(), iid, 7, summary="x")
    assert stale.status_code == 412

    # Validation of what is sent.
    assert (await _patch(client, ws.headers(), iid, 1, summary=None)).status_code == 422
    assert (
        await _patch(
            client, ws.headers(), iid, 1, occurred_at=(clock.now() + timedelta(days=5)).isoformat()
        )
    ).status_code == 400
    assert (
        await _patch(client, ws.headers(), iid, 1, contact_id=str(uuid.uuid4()))
    ).status_code == 400

    # Inside the window the edit works; a day short of the end still does.
    await _age(ws, iid, 6)
    assert (await _patch(client, ws.headers(), iid, 1, summary="Still fine")).status_code == 200

    # After 7 days: 409, and the meaningful 409 comes before the version check (stale ETag too).
    await _age(ws, iid, 2)
    closed = await _patch(client, ws.headers(), iid, 2, summary="Too late")
    assert closed.status_code == 409
    assert closed.json()["details"]["code"] == "interaction_edit_window_closed"
    assert (await _patch(client, ws.headers(), iid, 1, summary="Too late")).status_code == 409
    got = await ok(await client.get(f"{URL}/{iid}", headers=ws.headers()))
    assert got["summary"] == "Still fine"

    # Someone without write access to the record can't edit even their own log.
    viewer = await ws.add_member(Role.VIEWER)
    # The record's own write check answers first: a plain 403 (the author check never runs).
    assert (await _patch(client, viewer, iid, 2, summary="x")).status_code == 403


# ------------------------------------------------------------------ AC5


@pytest.mark.asyncio
async def test_ac5_archive(client: httpx.AsyncClient, ws: Workspace) -> None:
    p = await party(client, ws)
    due = (clock.now() + timedelta(days=1)).replace(microsecond=0)
    mine = await _log(
        client,
        ws.headers(),
        _body("party", p["id"], next_step="Chase", next_step_at=due.isoformat(), create_task=True),
    )
    theirs_h = await ws.add_member(Role.SALES)
    theirs = await _log(client, theirs_h, _body("party", p["id"], summary="Sales call"))
    third = await _log(client, ws.headers(), _body("party", p["id"], summary="Third"))

    def delete(iid: str, headers: dict[str, str], version: int | None) -> Any:
        h = dict(headers)
        if version is not None:
            h["If-Match"] = _if_match(version)
        return client.delete(f"{URL}/{iid}", headers=h)

    # A member who neither wrote it nor manages settings can't remove it.
    sales2 = await ws.add_member(Role.SALES)
    r = await delete(theirs["id"], sales2, 1)
    assert r.status_code == 403
    assert r.json()["details"]["code"] == "interaction_not_author"
    # If-Match is required and checked.
    assert (await delete(mine["id"], ws.headers(), None)).status_code == 428
    assert (await delete(mine["id"], ws.headers(), 9)).status_code == 412

    # The author archives their own, however old; an admin archives anyone's.
    await _age(ws, mine["id"], 30)
    assert (await delete(mine["id"], ws.headers(), 1)).status_code == 204
    assert (await delete(theirs["id"], ws.headers(), 1)).status_code == 204

    params = {"subject_type": "party", "subject_id": p["id"]}
    listed = await ok(await client.get(URL, params=params, headers=ws.headers()))
    assert [i["id"] for i in listed["items"]] == [third["id"]]
    with_archived = await ok(
        await client.get(URL, params={**params, "include_archived": "true"}, headers=ws.headers())
    )
    assert {i["id"] for i in with_archived["items"]} == {mine["id"], theirs["id"], third["id"]}
    archived = next(i for i in with_archived["items"] if i["id"] == mine["id"])
    assert archived["archived_at"] is not None
    assert archived["version"] == 2
    # include_archived is for admins (same guard as every archived listing).
    assert (
        await client.get(URL, params={**params, "include_archived": "true"}, headers=sales2)
    ).status_code == 403

    # The linked task stays, open.
    task = await _task(client, ws, mine["task_id"])
    assert task["archived_at"] is None
    assert task["status"] == "open"
    # An archived log is final: no edit, no second archive.
    assert (await _patch(client, ws.headers(), mine["id"], 2, summary="x")).status_code == 409
    assert (await delete(mine["id"], ws.headers(), 2)).status_code == 409
    # Still readable by id.
    assert (await client.get(f"{URL}/{mine['id']}", headers=ws.headers())).status_code == 200
    events = await ok(await client.get(f"{API}/activity", params=params, headers=ws.headers()))
    assert [e["type"] for e in events["items"]].count("interaction.archived") == 2


# ------------------------------------------------------------------ AC6


@pytest.mark.asyncio
async def test_ac6_workspace_list(client: httpx.AsyncClient, ws: Workspace) -> None:
    p1, p2 = await party(client, ws), await party(client, ws)
    finance = await ws.add_member(Role.FINANCE)
    sales = await ws.add_member(Role.SALES)
    sales_id = await member_id(ws, sales)
    now = clock.now()
    day = now.date()

    def at(days: int) -> str:
        return (now - timedelta(days=days)).isoformat()

    c1 = await _log(client, sales, _body("party", p1["id"], occurred_at=at(1), kind="call"))
    c2 = await _log(client, sales, _body("party", p2["id"], occurred_at=at(3), kind="meeting"))
    old = await _log(client, sales, _body("party", p1["id"], occurred_at=at(30), kind="call"))
    mine_other = await _log(client, ws.headers(), _body("party", p1["id"], occurred_at=at(2)))
    # A log on a record only finance may read (the record needn't be real for the list).
    await rows(
        ws,
        "INSERT INTO interactions (id, tenant_id, subject_type, subject_id, kind, direction,"
        " occurred_at, summary, created_by, updated_by)"
        " VALUES (CAST(:i AS uuid), CAST(:t AS uuid), 'vendor_bill', gen_random_uuid(), 'note',"
        " 'outbound', now(), 'Supplier bill query', CAST(:u AS uuid), CAST(:u AS uuid))"
        " RETURNING id",
        i=str(uuid.uuid4()),
        t=str(ws.tenant_id),
        u=str(sales_id),
    )

    params = {
        "created_by": "me",
        "from": (day - timedelta(days=7)).isoformat(),
        "to": day.isoformat(),
    }
    mine = await ok(await client.get(URL, params=params, headers=sales))
    # Newest first, only mine, only the week, and nothing on a record this role can't read.
    assert [i["id"] for i in mine["items"]] == [c1["id"], c2["id"]]
    assert all(i["created_by"] == str(sales_id) for i in mine["items"])
    assert mine["next_cursor"] is None

    # Finance (reads vendor bills) sees that one for the same author; sales did not.
    seen = await ok(await client.get(URL, params={"created_by": str(sales_id)}, headers=finance))
    assert "Supplier bill query" in {i["summary"] for i in seen["items"]}
    sales_view = await ok(
        await client.get(URL, params={"created_by": str(sales_id)}, headers=sales)
    )
    assert "Supplier bill query" not in {i["summary"] for i in sales_view["items"]}
    assert old["id"] in {i["id"] for i in sales_view["items"]}

    # Everyone's, kinds (several), contact, paging.
    everyone = await ok(await client.get(URL, headers=ws.headers()))
    assert mine_other["id"] in {i["id"] for i in everyone["items"]}
    kinds = await ok(
        await client.get(URL, params=[("kind", "meeting"), ("kind", "note")], headers=ws.headers())
    )
    assert {i["kind"] for i in kinds["items"]} == {"meeting", "note"}
    first = await ok(await client.get(URL, params={"limit": 2}, headers=ws.headers()))
    assert len(first["items"]) == 2
    assert first["next_cursor"]
    second = await ok(
        await client.get(
            URL, params={"limit": 2, "cursor": first["next_cursor"]}, headers=ws.headers()
        )
    )
    assert not {i["id"] for i in first["items"]} & {i["id"] for i in second["items"]}
    contact = await ok(
        await client.post(
            f"{API}/parties/{p1['id']}/contacts",
            json={"name": "Synthetic Buyer", "email": "buyer@example.test"},
            headers=ws.headers(),
        ),
        201,
    )
    with_contact = await _log(
        client, ws.headers(), _body("party", p1["id"], contact_id=contact["id"])
    )
    by_contact = await ok(
        await client.get(URL, params={"contact_id": contact["id"]}, headers=ws.headers())
    )
    assert [i["id"] for i in by_contact["items"]] == [with_contact["id"]]

    # A role-restricted subject type is refused outright; a viewer's list is theirs to read.
    r = await client.get(URL, params={"subject_type": "vendor_bill"}, headers=sales)
    assert r.status_code == 403
    # Existing behaviour: one record's list.
    one = await ok(
        await client.get(
            URL, params={"subject_type": "party", "subject_id": p2["id"]}, headers=ws.headers()
        )
    )
    assert [i["id"] for i in one["items"]] == [c2["id"]]
    assert (
        await client.get(URL, params={"created_by": "someone"}, headers=ws.headers())
    ).status_code == 422


# ------------------------------------------------------------------ AC8


@pytest.mark.asyncio
async def test_ac8_isolation_and_migration(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    p = await party(client, ws)
    made = await _log(client, ws.headers(), _body("party", p["id"]))
    theirs = other_ws.headers()
    assert (await client.get(f"{URL}/{made['id']}", headers=theirs)).status_code == 404
    assert (await _patch(client, theirs, made["id"], 1, summary="x")).status_code == 404
    gone = await client.delete(f"{URL}/{made['id']}", headers={**theirs, "If-Match": _if_match(1)})
    assert gone.status_code == 404
    assert (
        await client.get(
            URL, params={"subject_type": "party", "subject_id": p["id"]}, headers=theirs
        )
    ).status_code == 404
    # Their workspace-wide list never shows ours.
    assert (await ok(await client.get(URL, headers=theirs)))["items"] == []
    # Untouched on our side.
    got = await ok(await client.get(f"{URL}/{made['id']}", headers=ws.headers()))
    assert got["version"] == 1
    assert got["archived_at"] is None


def _superuser_dsn(settings: Settings) -> str:
    return _with_db(
        settings.postgres_migrate_dsn, user="postgres", password="postgres", database="__db__"
    )


async def _sql(dsn: str, sql: str, **params: Any) -> list[Any]:
    engine = create_async_engine(dsn)
    try:
        async with engine.begin() as conn:
            # Foreign keys are not what is under test; the rows predate the migration.
            await conn.execute(text("SET LOCAL session_replication_role = replica"))
            result = await conn.execute(text(sql), params)
            return list(result.all()) if result.returns_rows else []
    finally:
        await engine.dispose()


def test_ac8_migration_0499_backfills_and_reverses(
    empty_db: Config, stack_settings: Settings
) -> None:
    owner = empty_db.attributes["dsn"]
    assert isinstance(owner, SecretStr)
    owner_dsn = owner.get_secret_value()
    database = owner_dsn.rsplit("/", 1)[1]
    dsn = _superuser_dsn(stack_settings).replace("__db__", database)

    command.upgrade(empty_db, "0493")
    existing = uuid.uuid4()
    asyncio.run(
        _sql(
            dsn,
            "INSERT INTO interactions (id, tenant_id, subject_type, subject_id, kind, direction,"
            " occurred_at, summary, created_at, updated_at)"
            " VALUES (:i, :t, 'party', :s, 'call', 'outbound', :o, 'Old call', :o, :o)",
            i=existing,
            t=uuid.uuid4(),
            s=uuid.uuid4(),
            o=datetime(2026, 11, 1, tzinfo=UTC),
        )
    )
    command.upgrade(empty_db, "0499")
    [row] = asyncio.run(
        _sql(
            dsn,
            "SELECT version, archived_at, task_id FROM interactions WHERE id = :i",
            i=existing,
        )
    )
    assert (row.version, row.archived_at, row.task_id) == (1, None, None)
    [(index,)] = asyncio.run(
        _sql(dsn, "SELECT indexdef FROM pg_indexes WHERE indexname = 'ix_interactions_author'")
    )
    assert "(tenant_id, created_by, occurred_at DESC)" in index

    command.downgrade(empty_db, "0493")
    columns = {
        r.column_name
        for r in asyncio.run(
            _sql(
                dsn,
                "SELECT column_name FROM information_schema.columns"
                " WHERE table_name = 'interactions'",
            )
        )
    }
    assert not columns & {"version", "archived_at", "task_id"}
    [(summary,)] = asyncio.run(
        _sql(dsn, "SELECT summary FROM interactions WHERE id = :i", i=existing)
    )
    assert summary == "Old call"
    command.upgrade(empty_db, "head")
