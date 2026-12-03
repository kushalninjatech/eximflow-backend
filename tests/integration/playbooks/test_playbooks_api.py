"""Playbooks over HTTP (ADR 0390, TSK-03): create with server-set step ids, the name-ordered list
and its archive guard, the step-id merge on PATCH with If-Match, archive freeing the name, the error
codes, tenant isolation and permissions. Synthetic data."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
from sqlalchemy import select, text

from app.core.constants import Role
from app.core.pagination import encode_cursor
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from tests.integration.conftest import Workspace
from tests.integration.payments.money_support import ctx
from tests.integration.payments.support import API, if_match, ok

URL = f"{API}/playbooks"


def step(title: str = "Submit VGM", **kw: Any) -> dict[str, Any]:
    return {
        "title": title,
        "anchor": "vgm_cutoff",
        "offset_days": -1,
        "at_hour": 10,
        "priority": "high",
        "assignee": "owner",
        "checklist": ["Weighbridge slip", "Sign VGM"],
        **kw,
    }


def playbook(name: str = "FCL export, sea", **kw: Any) -> dict[str, Any]:
    """The ticket's example body, with changes."""
    return {
        "name": name,
        "description": "Standard export tasks",
        "applies_to": "Sea FCL exports",
        "steps": [
            step(),
            {
                "title": "Send SI to forwarder",
                "anchor": "si_cutoff",
                "offset_days": -2,
                "priority": "normal",
                "assignee": None,
                "checklist": [],
            },
        ],
        **kw,
    }


async def add(
    client: httpx.AsyncClient, headers: dict[str, str], body: dict[str, Any] | None = None
) -> dict[str, Any]:
    return ok(await client.post(URL, json=body or playbook(), headers=headers), 201)


async def user_id(client: httpx.AsyncClient, headers: dict[str, str]) -> str:
    return str(ok(await client.get(f"{API}/me", headers=headers))["user_id"])


# ---------------------------------------------------------------- AC1


async def test_ac1_create(client: httpx.AsyncClient, ws: Workspace) -> None:
    r = await client.post(URL, json=playbook(), headers={**ws.headers(), "Idempotency-Key": "pb-1"})
    made = ok(r, 201)
    assert r.headers["ETag"] == 'W/"1"'
    assert made["version"] == 1
    assert made["archived_at"] is None
    assert made["name"] == "FCL export, sea"
    assert made["applies_to"] == "Sea FCL exports"
    first, second = made["steps"]
    assert uuid.UUID(first["id"]).version == 7
    assert uuid.UUID(second["id"]).version == 7
    assert first["id"] != second["id"]
    assert first | {"id": None} == step() | {"id": None}
    # at_hour omitted defaults to 10; an empty checklist stays empty.
    assert second["at_hour"] == 10
    assert second["checklist"] == []
    assert second["assignee"] is None

    again = await client.post(
        URL, json=playbook(), headers={**ws.headers(), "Idempotency-Key": "pb-1"}
    )
    assert ok(again, 201) == made

    fetched = await client.get(f"{URL}/{made['id']}", headers=ws.headers())
    assert ok(fetched) == made
    assert fetched.headers["ETag"] == 'W/"1"'

    async with tenant_session(ctx(ws), ws.sessions) as s:
        events = (
            (
                await s.execute(
                    select(DomainEvent).where(DomainEvent.subject_id == uuid.UUID(made["id"]))
                )
            )
            .scalars()
            .all()
        )
        audit = (
            (await s.execute(select(AuditLog).where(AuditLog.subject_id == uuid.UUID(made["id"]))))
            .scalars()
            .all()
        )
    assert [e.type for e in events] == ["playbook.created"]
    assert events[0].payload["name"] == "FCL export, sea"
    assert events[0].payload["steps"] == 2
    assert [a.action for a in audit] == ["create"]
    assert audit[0].subject_type == "playbook"
    assert audit[0].changes["name"]["to"] == "FCL export, sea"


async def test_ac1_a_member_id_assignee_is_kept_in_canonical_form(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    ops = await user_id(client, await ws.add_member(Role.OPERATIONS))
    made = await add(client, ws.headers(), playbook(steps=[step(assignee=ops.upper())]))
    assert made["steps"][0]["assignee"] == ops


# ---------------------------------------------------------------- AC2


async def test_ac2_list_and_archived(client: httpx.AsyncClient, ws: Workspace) -> None:
    for name in ("charlie", "Alpha", "bravo", "Delta"):
        await add(client, ws.headers(), playbook(name))
    gone = await add(client, ws.headers(), playbook("Archived one"))
    assert (
        await client.delete(f"{URL}/{gone['id']}", headers=if_match(ws.headers(), 1))
    ).status_code == 204

    listed = ok(await client.get(URL, headers=ws.headers()))
    assert [p["name"] for p in listed["items"]] == ["Alpha", "bravo", "charlie", "Delta"]
    assert listed["next_cursor"] is None

    everything = ok(await client.get(f"{URL}?include_archived=true", headers=ws.headers()))
    assert [p["name"] for p in everything["items"]] == [
        "Alpha",
        "Archived one",
        "bravo",
        "charlie",
        "Delta",
    ]

    names: list[str] = []
    cursor: str | None = None
    pages = 0
    while True:
        suffix = f"&cursor={cursor}" if cursor else ""
        page = ok(await client.get(f"{URL}?limit=2{suffix}", headers=ws.headers()))
        names += [p["name"] for p in page["items"]]
        pages += 1
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert names == ["Alpha", "bravo", "charlie", "Delta"]
    assert pages == 2


async def test_ac2_archived_ones_are_for_admins_and_a_forged_cursor_is_a_400(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await add(client, ws.headers())
    ops = await ws.add_member(Role.OPERATIONS)
    refused = await client.get(f"{URL}?include_archived=true", headers=ops)
    assert refused.status_code == 403
    assert (await client.get(f"{URL}?cursor=not-a-cursor", headers=ops)).status_code == 400
    # A well-formed cursor with the wrong value types is refused, not a SQL error.
    forged = encode_cursor((1, uuid.uuid4()))
    assert (await client.get(f"{URL}?cursor={forged}", headers=ops)).status_code == 400


# ---------------------------------------------------------------- AC3


async def test_ac3_patch_steps_and_if_match(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await add(client, ws.headers())
    keep, drop = made["steps"]
    url = f"{URL}/{made['id']}"

    body = {
        "steps": [
            {**step("Brand new step", anchor="etd", offset_days=-7)},
            {**keep, "title": "Submit VGM (renamed)"},
        ]
    }
    r = await client.patch(url, json=body, headers=if_match(ws.headers(), 1))
    patched = ok(r)
    assert r.headers["ETag"] == 'W/"2"'
    assert patched["version"] == 2
    new, kept = patched["steps"]
    assert kept["id"] == keep["id"]
    assert kept["title"] == "Submit VGM (renamed)"
    assert new["title"] == "Brand new step"
    assert new["id"] not in (keep["id"], drop["id"])
    assert drop["id"] not in {s["id"] for s in patched["steps"]}
    assert ok(await client.get(url, headers=ws.headers())) == patched

    # Other fields change without touching the steps.
    renamed = ok(
        await client.patch(
            url,
            json={"name": "FCL export", "description": None},
            headers=if_match(ws.headers(), 2),
        )
    )
    assert renamed["version"] == 3
    assert renamed["description"] is None
    assert [s["id"] for s in renamed["steps"]] == [new["id"], kept["id"]]

    async with tenant_session(ctx(ws), ws.sessions) as s:
        types = (
            await s.execute(
                select(DomainEvent.type)
                .where(DomainEvent.subject_id == uuid.UUID(made["id"]))
                .order_by(DomainEvent.created_at, DomainEvent.id)
            )
        ).scalars()
        assert list(types) == ["playbook.created", "playbook.updated", "playbook.updated"]
        audit = (
            await s.execute(
                select(AuditLog.changes)
                .where(AuditLog.subject_id == uuid.UUID(made["id"]), AuditLog.action == "update")
                .order_by(AuditLog.created_at, AuditLog.id)
            )
        ).scalars()
        assert [sorted(c) for c in audit] == [["steps"], ["description", "name"]]


async def test_ac3_if_match_is_required_and_checked(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await add(client, ws.headers())
    url = f"{URL}/{made['id']}"
    assert (await client.patch(url, json={"name": "x"}, headers=ws.headers())).status_code == 428
    assert (
        await client.patch(url, json={"name": "x"}, headers=if_match(ws.headers(), 7))
    ).status_code == 412
    current = await client.get(url, headers=ws.headers())
    assert current.json()["name"] == "FCL export, sea"


async def test_ac3_an_unchanged_patch_keeps_the_version(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await add(client, ws.headers())
    r = await client.patch(
        f"{URL}/{made['id']}",
        json={"name": made["name"], "steps": made["steps"]},
        headers=if_match(ws.headers(), 1),
    )
    assert ok(r)["version"] == 1


async def test_ac3_an_unknown_or_repeated_step_id(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await add(client, ws.headers())
    url = f"{URL}/{made['id']}"
    keep = made["steps"][0]
    stranger = str(uuid.uuid4())
    # An id the playbook doesn't have is a new step with a fresh id: clients never pick ids.
    patched = ok(
        await client.patch(
            url,
            json={"steps": [{**keep}, {**step("Other"), "id": stranger}]},
            headers=if_match(ws.headers(), 1),
        )
    )
    assert patched["steps"][0]["id"] == keep["id"]
    assert patched["steps"][1]["id"] != stranger
    twice = await client.patch(url, json={"steps": [keep, keep]}, headers=if_match(ws.headers(), 2))
    assert ok(twice, 422)["details"]["code"] == "step_id_repeated"


async def test_ac3_patch_on_an_archived_playbook_is_409_before_the_version(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    made = await add(client, ws.headers())
    url = f"{URL}/{made['id']}"
    assert (await client.delete(url, headers=if_match(ws.headers(), 1))).status_code == 204
    # The old ETag still gets the meaningful answer, not 412.
    r = await client.patch(url, json={"name": "x"}, headers=if_match(ws.headers(), 1))
    assert ok(r, 409)["details"]["code"] == "playbook_archived"


# ---------------------------------------------------------------- AC4


async def test_ac4_archive_frees_name(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await add(client, ws.headers())
    url = f"{URL}/{made['id']}"
    assert (await client.delete(url, headers=ws.headers())).status_code == 428
    assert (await client.delete(url, headers=if_match(ws.headers(), 9))).status_code == 412
    assert (await client.delete(url, headers=if_match(ws.headers(), 1))).status_code == 204

    # Still readable by id, with the archive stamp and a new version; gone from the list.
    archived = ok(await client.get(url, headers=ws.headers()))
    assert archived["archived_at"] is not None
    assert archived["version"] == 2
    assert ok(await client.get(URL, headers=ws.headers()))["items"] == []
    # Archiving twice is a 404.
    assert (await client.delete(url, headers=if_match(ws.headers(), 2))).status_code == 404

    # The name is free again, in any case.
    again = await add(client, ws.headers(), playbook("fcl EXPORT, sea"))
    assert again["id"] != made["id"]

    async with tenant_session(ctx(ws), ws.sessions) as s:
        events = (
            await s.execute(
                select(DomainEvent.type)
                .where(DomainEvent.subject_id == uuid.UUID(made["id"]))
                .order_by(DomainEvent.created_at, DomainEvent.id)
            )
        ).scalars()
        assert list(events) == ["playbook.created", "playbook.archived"]
        actions = (
            await s.execute(
                select(AuditLog.action).where(AuditLog.subject_id == uuid.UUID(made["id"]))
            )
        ).scalars()
        assert sorted(actions) == ["archive", "create"]


# ---------------------------------------------------------------- AC5


async def test_ac5_errors(client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace) -> None:
    first = await add(client, ws.headers())
    # Same name, any case.
    for name in ("FCL export, sea", "fcl EXPORT, SEA", "  FCL export, sea  "):
        r = await client.post(URL, json=playbook(name), headers=ws.headers())
        body = ok(r, 409)
        assert body["details"]["code"] == "playbook_name_taken"
    # Renaming another playbook onto the name is the same 409; renaming onto its own name or case
    # is fine.
    second = await add(client, ws.headers(), playbook("Second"))
    clash = await client.patch(
        f"{URL}/{second['id']}", json={"name": "FCL EXPORT, SEA"}, headers=if_match(ws.headers(), 1)
    )
    assert ok(clash, 409)["details"]["code"] == "playbook_name_taken"
    recase = await client.patch(
        f"{URL}/{first['id']}",
        json={"name": "fcl export, sea"},
        headers=if_match(ws.headers(), 1),
    )
    assert ok(recase)["name"] == "fcl export, sea"

    # An assignee who isn't an active member of this workspace: a stranger, another workspace's
    # user, a disabled member.
    outsider = str(other_ws.owner_id)
    disabled_headers = await ws.add_member(Role.OPERATIONS)
    disabled = await user_id(client, disabled_headers)
    async with tenant_session(ctx(ws), ws.sessions) as s:
        await s.execute(
            text("UPDATE memberships SET status = 'disabled' WHERE user_id = :u"),
            {"u": uuid.UUID(disabled)},
        )
    for assignee in (str(uuid.uuid4()), outsider, disabled):
        r = await client.post(
            URL, json=playbook("Assigned", steps=[step(assignee=assignee)]), headers=ws.headers()
        )
        assert ok(r, 422)["details"]["code"] == "assignee_not_member", assignee
    r = await client.patch(
        f"{URL}/{second['id']}",
        json={"steps": [step(assignee=str(uuid.uuid4()))]},
        headers=if_match(ws.headers(), 1),
    )
    assert ok(r, 422)["details"]["code"] == "assignee_not_member"
    # Nothing was written by the refused calls.
    assert ok(await client.get(f"{URL}/{second['id']}", headers=ws.headers()))["version"] == 1
    # A member of this workspace is accepted.
    mine = await client.post(
        URL, json=playbook("Mine", steps=[step(assignee=str(ws.owner_id))]), headers=ws.headers()
    )
    assert mine.status_code == 201


async def test_ac5_validation(client: httpx.AsyncClient, ws: Workspace) -> None:
    def many(n: int) -> list[dict[str, Any]]:
        return [step(f"Step {i}") for i in range(n)]

    bad: dict[str, dict[str, Any]] = {
        "no steps": {"steps": []},
        "51 steps": {"steps": many(51)},
        "blank name": {"name": "   "},
        "long name": {"name": "x" * 121},
        "long applies_to": {"applies_to": "x" * 201},
        "offset too low": {"steps": [step(offset_days=-366)]},
        "offset too high": {"steps": [step(offset_days=366)]},
        "hour 24": {"steps": [step(at_hour=24)]},
        "hour -1": {"steps": [step(at_hour=-1)]},
        "bad anchor": {"steps": [step(anchor="whenever")]},
        "bad priority": {"steps": [step(priority="critical")]},
        "bad assignee": {"steps": [step(assignee="the boss")]},
        "blank title": {"steps": [step(title=" ")]},
        "long title": {"steps": [step(title="x" * 201)]},
        "31 checklist lines": {"steps": [step(checklist=[f"line {i}" for i in range(31)])]},
        "long checklist line": {"steps": [step(checklist=["x" * 201])]},
        "blank checklist line": {"steps": [step(checklist=[""])]},
        "client-chosen id on create": {"steps": [{**step(), "id": str(uuid.uuid4())}]},
        "unknown field": {"colour": "red"},
    }
    for label, extra in bad.items():
        r = await client.post(URL, json={**playbook(), **extra}, headers=ws.headers())
        assert r.status_code == 422, label
    assert ok(await client.get(URL, headers=ws.headers()))["items"] == []

    # The edges are fine: 50 steps, 30 checklist lines, offsets of -365, 0 and 365, hours 0 and 23.
    edges = [
        step("A", offset_days=-365, at_hour=0, checklist=[f"l{i}" for i in range(30)]),
        step("B", offset_days=0, at_hour=23),
        step("C", offset_days=365),
        *many(47),
    ]
    made = await add(client, ws.headers(), playbook("Edges", steps=edges))
    assert len(made["steps"]) == 50
    assert made["steps"][1]["offset_days"] == 0  # on the anchor day is valid

    made_patch = await client.patch(
        f"{URL}/{made['id']}", json={"steps": []}, headers=if_match(ws.headers(), 1)
    )
    assert made_patch.status_code == 422
    null_name = await client.patch(
        f"{URL}/{made['id']}", json={"name": None}, headers=if_match(ws.headers(), 1)
    )
    assert null_name.status_code == 422


# ---------------------------------------------------------------- AC6


async def test_ac6_other_tenant(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    mine = await add(client, ws.headers())
    url = f"{URL}/{mine['id']}"
    theirs = other_ws.headers()
    assert ok(await client.get(URL, headers=theirs))["items"] == []
    assert ok(await client.get(f"{URL}?include_archived=true", headers=theirs))["items"] == []
    assert (await client.get(url, headers=theirs)).status_code == 404
    patch = await client.patch(url, json={"name": "Stolen"}, headers=if_match(theirs, 1))
    assert patch.status_code == 404
    assert (await client.delete(url, headers=if_match(theirs, 1))).status_code == 404
    # Untouched, and the other workspace can use the same name.
    assert ok(await client.get(url, headers=ws.headers()))["name"] == "FCL export, sea"
    assert (await add(client, theirs))["id"] != mine["id"]


# ---------------------------------------------------------------- AC7


async def test_ac7_permissions(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = await add(client, ws.headers())
    url = f"{URL}/{made['id']}"
    for role in (Role.OPERATIONS, Role.SALES, Role.FINANCE, Role.VIEWER):
        member = await ws.add_member(role)
        post = await client.post(URL, json=playbook(f"By {role.value}"), headers=member)
        assert post.status_code == 403, role
        patch = await client.patch(url, json={"name": "x"}, headers=if_match(member, 1))
        assert patch.status_code == 403, role
        delete = await client.delete(url, headers=if_match(member, 1))
        assert delete.status_code == 403, role
        assert ok(await client.get(URL, headers=member))["items"][0]["id"] == made["id"]
        assert ok(await client.get(url, headers=member))["id"] == made["id"]
    # Admins hold settings:manage.
    admin = await ws.add_member(Role.ADMIN)
    made_by_admin = await add(client, admin, playbook("Admin's"))
    assert made_by_admin["version"] == 1
    # Unauthenticated: 401.
    assert (await client.get(URL)).status_code == 401
