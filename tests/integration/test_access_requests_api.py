"""POST /access-requests (#36): a member asks owners and admins for access to a page. One test
per acceptance criterion, through the real API, rules table, preferences and outbox."""

from __future__ import annotations

import httpx
import pytest

from app.core.constants import Role
from app.core.record_constants import NOTIFICATION_EMAIL_KIND
from tests.integration.conftest import Workspace
from tests.integration.records.conftest import API, member_id, ok, rows

pytestmark = pytest.mark.asyncio
URL = f"{API}/access-requests"
BODY = {"path": "/payments/margin", "what": "Margins", "message": "Need it for the monthly review"}


async def _kind_rows(ws: Workspace, user: object) -> list[tuple[str, str | None, bool, bool]]:
    found = await rows(
        ws,
        "SELECT title, body, in_app, emailed FROM notifications"
        " WHERE recipient_id = :u AND kind = 'access_request' ORDER BY created_at",
        u=user,
    )
    return [(r[0], r[1], r[2], r[3]) for r in found]


async def test_ac1_owners_and_admins_notified(client: httpx.AsyncClient, ws: Workspace) -> None:
    admin = await ws.add_member(Role.ADMIN)
    ops = await ws.add_member(Role.OPS, name="Ravi Menon")
    other_ops = await ws.add_member(Role.OPS)

    data = await ok(await client.post(URL, json=BODY, headers=ops), 202)

    assert data["notified"] == 2
    assert data["already_requested"] is False
    assert data["requested_at"]
    assert await _kind_rows(ws, ws.owner_id) == [
        ("Ravi Menon asked for access", "Margins: Need it for the monthly review", True, True)
    ]
    assert len(await _kind_rows(ws, await member_id(ws, admin))) == 1
    # Not the requester, and not a member who cannot decide.
    assert await _kind_rows(ws, await member_id(ws, ops)) == []
    assert await _kind_rows(ws, await member_id(ws, other_ops)) == []
    [(count,)] = await rows(
        ws,
        "SELECT count(*) FROM domain_events WHERE type = 'access.requested'"
        " AND payload->>'path' = :p AND payload->>'requester_name' = 'Ravi Menon'",
        p=BODY["path"],
    )
    assert count == 1


async def test_ac1_owner_asking_notifies_the_other_admins_only(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    admin = await ws.add_member(Role.ADMIN)
    data = await ok(await client.post(URL, json={"path": "/settings"}, headers=ws.headers()), 202)
    assert data["notified"] == 1
    [(title, body, _in_app, _emailed)] = await _kind_rows(ws, await member_id(ws, admin))
    assert title.endswith("asked for access")
    assert body == "/settings"
    assert await _kind_rows(ws, ws.owner_id) == []


async def test_ac2_repeat_within_a_day_notifies_nobody(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    ops = await ws.add_member(Role.OPS)
    first = await ok(await client.post(URL, json=BODY, headers=ops), 202)
    again = await ok(await client.post(URL, json=BODY, headers=ops), 202)

    assert again["already_requested"] is True
    assert again["notified"] == 0
    assert again["requested_at"] == first["requested_at"]
    assert len(await _kind_rows(ws, ws.owner_id)) == 1
    [(events,)] = await rows(
        ws, "SELECT count(*) FROM domain_events WHERE type = 'access.requested'"
    )
    assert events == 1

    # Another page is a new request; so is the same page from another member.
    other_page = await ok(await client.post(URL, json={"path": "/quotes"}, headers=ops), 202)
    assert other_page["already_requested"] is False
    other_member = await ws.add_member(Role.SALES)
    same_page = await ok(await client.post(URL, json=BODY, headers=other_member), 202)
    assert same_page["already_requested"] is False
    assert len(await _kind_rows(ws, ws.owner_id)) == 3


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"path": "https://evil.example/x"}, "path"),
        ({"path": "//evil.example"}, "path"),
        ({"path": "payments"}, "path"),
        ({"path": "/a b"}, "path"),
        ({"path": "/" + "a" * 201}, "path"),
        ({"path": "/ok", "what": "x" * 81}, "what"),
        ({"path": "/ok", "message": "x" * 501}, "message"),
        ({}, "path"),
    ],
)
async def test_ac3_bad_input_is_422_naming_the_field(
    client: httpx.AsyncClient, ws: Workspace, body: dict[str, str], field: str
) -> None:
    response = await client.post(URL, json=body, headers=ws.headers())
    assert response.status_code == 422, response.text
    assert field in {str(part) for e in response.json()["errors"] for part in e["loc"]}
    assert await _kind_rows(ws, ws.owner_id) == []


async def test_ac3_dynamic_paths_are_accepted(client: httpx.AsyncClient, ws: Workspace) -> None:
    admin = await ws.add_member(Role.ADMIN)
    for path in ("/", "/shipments/[id]", "/settings/users_and-roles"):
        data = await ok(await client.post(URL, json={"path": path}, headers=admin), 202)
        assert data["already_requested"] is False


async def test_unauthenticated_is_refused(client: httpx.AsyncClient) -> None:
    assert (await client.post(URL, json=BODY)).status_code == 401


async def test_ac4_other_workspaces_never_receive_it(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    other_admin = await other_ws.add_member(Role.ADMIN)
    ops = await ws.add_member(Role.OPS)
    data = await ok(await client.post(URL, json=BODY, headers=ops), 202)
    # Only this workspace's owner: a leak to the other workspace's admin would make it 2.
    assert data["notified"] == 1
    # Queried under this workspace's RLS, by the other admin as recipient: a notification
    # written with this tenant but addressed to them would show here.
    assert await _kind_rows(ws, await member_id(other_ws, other_admin)) == []
    [(n,)] = await rows(
        other_ws, "SELECT count(*) FROM notifications WHERE kind = 'access_request'"
    )
    assert n == 0
    [(events,)] = await rows(
        other_ws, "SELECT count(*) FROM domain_events WHERE type = 'access.requested'"
    )
    assert events == 0
    # The other workspace's owner asking for the same path is its own request.
    again = await ok(await client.post(URL, json=BODY, headers=other_ws.headers()), 202)
    assert again["already_requested"] is False
    assert again["notified"] == 1


async def test_ac5_switched_off_email_still_gets_the_in_app_notification(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    admin = await ws.add_member(Role.ADMIN)
    ops = await ws.add_member(Role.OPS)
    await ok(
        await client.put(
            f"{API}/me/notification-preferences",
            json={"channels": {"access_request": {"in_app": True, "email": False}}},
            headers=ws.headers(),
        )
    )

    data = await ok(await client.post(URL, json=BODY, headers=ops), 202)

    assert data["notified"] == 2
    [(_t, _b, owner_in_app, owner_emailed)] = await _kind_rows(ws, ws.owner_id)
    assert (owner_in_app, owner_emailed) == (True, False)
    [(_t, _b, admin_in_app, admin_emailed)] = await _kind_rows(ws, await member_id(ws, admin))
    assert (admin_in_app, admin_emailed) == (True, True)
    queued = await rows(
        ws,
        "SELECT n.recipient_id FROM outbox o JOIN notifications n ON n.id = o.subject_id"
        " WHERE o.kind = :k AND n.kind = 'access_request'",
        k=NOTIFICATION_EMAIL_KIND,
    )
    assert [r[0] for r in queued] == [await member_id(ws, admin)]


async def test_all_off_still_answers_202_with_nobody_notified(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    ops = await ws.add_member(Role.OPS)
    await ok(
        await client.put(
            f"{API}/me/notification-preferences",
            json={"channels": {"access_request": {"in_app": False, "email": False}}},
            headers=ws.headers(),
        )
    )
    data = await ok(await client.post(URL, json=BODY, headers=ops), 202)
    assert data["notified"] == 0
    assert data["already_requested"] is False
