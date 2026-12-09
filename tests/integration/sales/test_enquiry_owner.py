"""Enquiry owner (#653): set on create (person, explicit, lead source), changed with PATCH
(audited, event, notification), validated as an active member, filtered by `owner=`, isolated."""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.services.lead_intake_service import sign
from tests.integration.conftest import Workspace
from tests.integration.orders_support import REQ

pytestmark = pytest.mark.integration

API = "/api/v1"


async def _rows(ws: Workspace, sql: str, **params: Any) -> Sequence[Any]:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as s:
        return (await s.execute(text(sql), params)).all()


async def _uid(client: httpx.AsyncClient, headers: dict[str, str]) -> str:
    r = await client.get(f"{API}/me", headers=headers)
    assert r.status_code == 200, r.text
    return str(r.json()["user_id"])


async def _create(
    client: httpx.AsyncClient, headers: dict[str, str], **body: Any
) -> httpx.Response:
    return await client.post(REQ, json={"lines": [], **body}, headers=headers)


async def _make(client: httpx.AsyncClient, headers: dict[str, str], **body: Any) -> dict[str, Any]:
    r = await _create(client, headers, **body)
    assert r.status_code == 201, r.text
    data: dict[str, Any] = r.json()
    return data


def _assigned(ws: Workspace, enquiry_id: str) -> Any:
    return _rows(
        ws,
        "SELECT recipient_id, subject_type, emailed FROM notifications"
        " WHERE kind = 'enquiry_assigned' AND subject_id = :id",
        id=uuid.UUID(enquiry_id),
    )


async def _events(ws: Workspace, enquiry_id: str) -> list[str]:
    rows = await _rows(
        ws,
        "SELECT type FROM domain_events WHERE subject_id = :id ORDER BY created_at, id",
        id=uuid.UUID(enquiry_id),
    )
    return [r[0] for r in rows]


def _problem(r: httpx.Response, status: int, code: str | None = None) -> None:
    assert r.status_code == status, r.text
    if code is not None:
        assert (r.json().get("details") or {}).get("code") == code, r.text


# ---------------------------------------------------------------- AC1


async def test_ac1_owner_on_create_and_from_leads(client: httpx.AsyncClient, ws: Workspace) -> None:
    priya = await ws.add_member(Role.SALES, name="Priya Synthetic")
    arjun = await ws.add_member(Role.SALES, name="Arjun Synthetic")
    priya_id, arjun_id = await _uid(client, priya), await _uid(client, arjun)

    mine = await _make(client, priya)
    assert mine["owner_user_id"] == priya_id
    assert mine["owner_name"] == "Priya Synthetic"
    assert "requirement.owner_changed" not in await _events(ws, mine["id"])
    assert await _assigned(ws, mine["id"]) == []

    given = await _make(client, priya, owner_user_id=arjun_id)
    assert (given["owner_user_id"], given["owner_name"]) == (arjun_id, "Arjun Synthetic")
    assert "requirement.owner_changed" in await _events(ws, given["id"])
    rows = await _assigned(ws, given["id"])
    assert [(str(r[0]), r[1], r[2]) for r in rows] == [(arjun_id, "requirement", True)]
    notes = await client.get(f"{API}/notifications", headers=arjun)
    titles = [n["title"] for n in notes.json()["items"] if n["kind"] == "enquiry_assigned"]
    assert titles == [f"Priya Synthetic gave you enquiry {given['ref']}"]

    none = await _make(client, priya, owner_user_id=None)
    assert none["owner_user_id"] is None
    assert none["owner_name"] is None
    assert await _assigned(ws, none["id"]) == []

    # A lead through a source with a default owner: that member owns it, only lead_received.
    source = await client.post(
        f"{API}/lead-sources",
        json={"name": "Website form", "kind": "website", "default_owner_id": arjun_id},
        headers=ws.headers(),
    )
    assert source.status_code == 201, source.text
    src = source.json()
    body = json.dumps({"name": "Omar Synthetic", "email": "omar@synth.example"}).encode()
    headers = {"Content-Type": "application/json"}
    if src.get("secret"):
        headers["X-EximFlow-Signature"] = sign(src["secret"], body)
    r = await client.post(f"{API}{src['intake_path']}", content=body, headers=headers)
    assert r.status_code == 202, r.text
    unassigned = (await client.get(REQ, params={"owner": "none"}, headers=ws.headers())).json()
    assert [i["id"] for i in unassigned["items"]] == [none["id"]]  # the lead is owned
    items = (await client.get(REQ, params={"owner": arjun_id}, headers=ws.headers())).json()[
        "items"
    ]
    lead = next(i for i in items if i["lead_source_id"] == src["id"])
    assert lead["owner_user_id"] == arjun_id
    assert await _assigned(ws, lead["id"]) == []
    kinds = await _rows(ws, "SELECT recipient_id FROM notifications WHERE kind = 'lead_received'")
    assert [str(k[0]) for k in kinds] == [arjun_id]


# ---------------------------------------------------------------- AC2


async def test_ac2_change_owner_audited_and_notified(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    priya = await ws.add_member(Role.SALES, name="Priya Synthetic")
    arjun = await ws.add_member(Role.SALES, name="Arjun Synthetic")
    priya_id, arjun_id = await _uid(client, priya), await _uid(client, arjun)
    enquiry = await _make(client, priya)
    url = f"{REQ}/{enquiry['id']}"

    r = await client.patch(url, json={"owner_user_id": arjun_id}, headers=if_match_as(priya, 1))
    assert r.status_code == 200, r.text
    assert (r.json()["owner_user_id"], r.json()["owner_name"]) == (arjun_id, "Arjun Synthetic")
    events = await _events(ws, enquiry["id"])
    assert "requirement.updated" in events
    assert "requirement.owner_changed" in events
    payload = (
        await _rows(
            ws,
            "SELECT payload FROM domain_events WHERE subject_id = :id"
            " AND type = 'requirement.updated'",
            id=uuid.UUID(enquiry["id"]),
        )
    )[0][0]
    assert "owner_user_id" in payload["fields"]
    audit = await _rows(
        ws,
        "SELECT changes FROM audit_log WHERE subject_id = :id AND action = 'update'",
        id=uuid.UUID(enquiry["id"]),
    )
    assert audit[0][0]["owner_user_id"] == {"from": priya_id, "to": arjun_id}
    assert [str(x[0]) for x in await _assigned(ws, enquiry["id"])] == [arjun_id]

    # Clearing the owner notifies nobody (there is no new owner).
    r = await client.patch(url, json={"owner_user_id": None}, headers=if_match_as(arjun, 2))
    assert r.status_code == 200, r.text
    assert r.json()["owner_user_id"] is None
    assert len(await _assigned(ws, enquiry["id"])) == 1

    # Not the actor: a member who makes themselves the owner gets no notification.
    r = await client.patch(url, json={"owner_user_id": arjun_id}, headers=if_match_as(arjun, 3))
    assert r.status_code == 200, r.text
    assert r.json()["owner_user_id"] == arjun_id
    assert len(await _assigned(ws, enquiry["id"])) == 1

    # A lost enquiry: the owner alone may change, other fields stay refused.
    won = await _make(client, priya)
    t = await client.post(
        f"{REQ}/{won['id']}/transitions", json={"to": "lost", "reason": "Price"}, headers=priya
    )
    assert t.status_code == 200, t.text
    lost = (await client.get(f"{REQ}/{won['id']}", headers=priya)).json()
    assert lost["status"] == "lost"
    r = await client.patch(
        f"{REQ}/{won['id']}",
        json={"owner_user_id": arjun_id},
        headers=if_match_as(priya, lost["version"]),
    )
    assert r.status_code == 200, r.text
    assert r.json()["owner_user_id"] == arjun_id
    r = await client.patch(
        f"{REQ}/{won['id']}", json={"notes": "x"}, headers=if_match_as(priya, lost["version"] + 1)
    )
    assert r.status_code == 409, r.text
    # Cancelled stays closed for every other field but allows reassigning.
    cancelled = await _make(client, priya)
    t = await client.post(
        f"{REQ}/{cancelled['id']}/transitions",
        json={"to": "cancelled", "reason": "Dup"},
        headers=priya,
    )
    assert t.status_code == 200, t.text
    v = t.json()["version"]
    r = await client.patch(
        f"{REQ}/{cancelled['id']}", json={"notes": "x"}, headers=if_match_as(priya, v)
    )
    assert r.status_code == 409, r.text
    r = await client.patch(
        f"{REQ}/{cancelled['id']}",
        json={"owner_user_id": arjun_id},
        headers=if_match_as(priya, v),
    )
    assert r.status_code == 200, r.text


def if_match_as(headers: dict[str, str], version: int) -> dict[str, str]:
    return {**headers, "If-Match": f'W/"{version}"'}


async def test_lead_with_departed_default_owner_is_taken_unassigned(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    gone = await ws.add_member(Role.SALES)
    gone_id = await _uid(client, gone)
    source = await client.post(
        f"{API}/lead-sources",
        json={"name": "Trade fair", "kind": "website", "default_owner_id": gone_id},
        headers=ws.headers(),
    )
    assert source.status_code == 201, source.text
    src = source.json()
    members = (await client.get(f"{API}/workspace/members", headers=ws.headers())).json()
    mid = next(m["membership_id"] for m in members if m["user_id"] == gone_id)
    r = await client.patch(
        f"{API}/workspace/members/{mid}", json={"status": "disabled"}, headers=ws.headers()
    )
    assert r.status_code == 200, r.text
    body = json.dumps({"name": "Lena Synthetic", "email": "lena@synth.example"}).encode()
    headers = {"Content-Type": "application/json"}
    if src.get("secret"):
        headers["X-EximFlow-Signature"] = sign(src["secret"], body)
    r = await client.post(f"{API}{src['intake_path']}", content=body, headers=headers)
    assert r.status_code == 202, r.text
    items = (await client.get(REQ, params={"owner": "none"}, headers=ws.headers())).json()["items"]
    assert [i["lead_source_id"] for i in items] == [src["id"]]


# ---------------------------------------------------------------- AC3


async def test_ac3_owner_must_be_a_member(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    priya = await ws.add_member(Role.SALES)
    gone = await ws.add_member(Role.SALES)
    gone_id = await _uid(client, gone)
    members = (await client.get(f"{API}/workspace/members", headers=ws.headers())).json()
    mid = next(m["membership_id"] for m in members if m["user_id"] == gone_id)
    r = await client.patch(
        f"{API}/workspace/members/{mid}", json={"status": "disabled"}, headers=ws.headers()
    )
    assert r.status_code == 200, r.text
    foreign = str(other_ws.owner_id)
    for bad in (foreign, gone_id, str(uuid.uuid4())):
        _problem(await _create(client, priya, owner_user_id=bad), 422, "owner_not_member")
    enquiry = await _make(client, priya)
    for bad in (foreign, gone_id, str(uuid.uuid4())):
        r = await client.patch(
            f"{REQ}/{enquiry['id']}", json={"owner_user_id": bad}, headers=if_match_as(priya, 1)
        )
        _problem(r, 422, "owner_not_member")
    again = (await client.get(f"{REQ}/{enquiry['id']}", headers=priya)).json()
    assert again["version"] == 1
    assert again["owner_user_id"] == enquiry["owner_user_id"]
    assert len((await client.get(REQ, headers=ws.headers())).json()["items"]) == 1


# ---------------------------------------------------------------- AC4


async def test_ac4_owner_filter_list_and_board(client: httpx.AsyncClient, ws: Workspace) -> None:
    a = await ws.add_member(Role.SALES, name="Owner A")
    b = await ws.add_member(Role.SALES, name="Owner B")
    b_id = await _uid(client, b)
    mine = [(await _make(client, a))["id"] for _ in range(2)]
    theirs = [(await _make(client, a, owner_user_id=b_id))["id"]]
    nobody = [(await _make(client, a, owner_user_id=None))["id"] for _ in range(3)]

    async def ids(owner: str | None, **extra: Any) -> set[str]:
        params = {**extra, **({"owner": owner} if owner else {})}
        r = await client.get(REQ, params=params, headers=a)
        assert r.status_code == 200, r.text
        return {i["id"] for i in r.json()["items"]}

    assert await ids("me") == set(mine)
    assert await ids(b_id) == set(theirs)
    assert await ids("none") == set(nobody)
    assert await ids(None) == set(mine + theirs + nobody)

    board = (await client.get(REQ, params={"group_by": "stage", "owner": "me"}, headers=a)).json()
    assert sum(g["count"] for g in board["groups"]) == len(mine)
    for bad in ("foo", "------------------------------------"):
        _problem(await client.get(REQ, params={"owner": bad}, headers=a), 422)


# ---------------------------------------------------------------- AC5


async def test_ac5_isolation_permission_entity_scope(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    priya = await ws.add_member(Role.SALES)
    enquiry = await _make(client, priya)
    outsider = await other_ws.add_member(Role.SALES)
    foreign_owner = await _uid(client, outsider)
    r = await client.patch(
        f"{REQ}/{enquiry['id']}",
        json={"owner_user_id": foreign_owner},
        headers=if_match_as(other_ws.headers(), 1),
    )
    assert r.status_code == 404, r.text
    theirs = await _make(client, outsider)
    assert theirs["owner_user_id"] == foreign_owner
    mine_a = (await client.get(REQ, params={"owner": "me"}, headers=priya)).json()["items"]
    assert [i["id"] for i in mine_a] == [enquiry["id"]]
    mine_b = (await client.get(REQ, params={"owner": "me"}, headers=outsider)).json()["items"]
    assert [i["id"] for i in mine_b] == [theirs["id"]]

    viewer = await ws.add_member(Role.VIEWER)
    r = await client.patch(
        f"{REQ}/{enquiry['id']}",
        json={"owner_user_id": await _uid(client, priya)},
        headers=if_match_as(viewer, 1),
    )
    assert r.status_code == 403, r.text

    # A member limited to entity A doesn't see entity B's unassigned enquiries.
    entities = (await client.get(f"{API}/entities", headers=ws.headers())).json()["items"]
    entity_a = next(e for e in entities if e["is_default"])["id"]
    made = await client.post(
        f"{API}/entities",
        json={
            "code": "GUJ",
            "legal_name": f"Synthetic Gujarat Exports {uuid.uuid4().hex[:6]}",
            "country": "IN",
            "base_currency": "INR",
            "timezone": "Asia/Kolkata",
        },
        headers=ws.headers(),
    )
    assert made.status_code == 201, made.text
    entity_b = made.json()["id"]
    in_b = {**ws.headers(), "X-Entity-Id": entity_b}
    in_a_enquiry = await _make(client, ws.headers(), owner_user_id=None)
    b_enquiry = await _make(client, in_b, owner_user_id=None)
    limited = await ws.add_member(Role.SALES)
    me = await _uid(client, limited)
    members = (await client.get(f"{API}/workspace/members", headers=ws.headers())).json()
    mid = next(m["membership_id"] for m in members if m["user_id"] == me)
    r = await client.put(
        f"{API}/workspace/members/{mid}/entities",
        json={"entity_ids": [entity_a]},
        headers=ws.headers(),
    )
    assert r.status_code == 200, r.text
    seen = (await client.get(REQ, params={"owner": "none"}, headers=limited)).json()["items"]
    assert {i["id"] for i in seen} == {in_a_enquiry["id"]}
    assert b_enquiry["id"] not in {i["id"] for i in seen}
