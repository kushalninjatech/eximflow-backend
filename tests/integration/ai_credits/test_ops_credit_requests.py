"""The operator's top-up request queue (#711, ADR 0702): list across workspaces, grant,
decline, closed and stale requests, and workspace isolation."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

import httpx
from sqlalchemy import select

from app.core.ai_credits import CreditEntryKind
from app.core.constants import Role
from app.core.platform_ops_constants import OperatorRole
from app.db.session import system_session
from app.models.user import User
from tests.integration.ai_credits.ops_support import (
    add_request,
    get_request,
    ops_audits,
    request_audits,
    request_events,
)
from tests.integration.ai_credits.support import balance, entries, notifications
from tests.integration.conftest import Workspace
from tests.integration.ops.conftest import PersonFactory

D = Decimal
QUEUE = "/ops/v1/credits/requests"


def url(ws: Workspace, request_id: uuid.UUID, action: str) -> str:
    return f"/ops/v1/workspaces/{ws.tenant_id}/credit-requests/{request_id}/{action}"


def etag(version: int) -> dict[str, str]:
    return {"If-Match": f'"{version}"'}


async def test_queue_spans_workspaces(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    operator = await make_person(OperatorRole.REVIEWER)
    later = await add_request(ws, created_at=datetime(2027, 1, 21, tzinfo=UTC))
    earlier = await add_request(other_ws, reason="Need more", balance=3)
    r = await client.get(QUEUE, headers=operator.headers(staff_org), params={"limit": 200})
    assert r.status_code == 200, r.text
    ours = [x for x in r.json() if x["id"] in (str(later.id), str(earlier.id))]
    assert [x["id"] for x in ours] == [str(earlier.id), str(later.id)]  # oldest first
    first = ours[0]
    assert first["workspace"]["tenant_id"] == str(other_ws.tenant_id)
    assert first["status"] == "open"
    assert first["reference"] == earlier.reference
    assert first["reason"] == "Need more"
    assert D(first["balance_at_request"]) == D(3)
    assert (first["balance_now"], first["version"]) == (None, 1)
    assert first["requested_by_email"] is not None
    assert first["resolved_at"] is None
    # Other statuses are separate lists.
    r = await client.get(QUEUE, headers=operator.headers(staff_org), params={"status": "granted"})
    assert r.status_code == 200
    assert str(later.id) not in [x["id"] for x in r.json()]


async def test_grant_tops_up_and_resolves(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    admin = await ws.add_member(Role.ADMIN)
    req = await add_request(ws)
    r = await client.post(
        url(ws, req.id, "grant"),
        headers={**operator.headers(staff_org), **etag(1)},
        json={"amount": "1000", "note": "Onboarding month"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "granted"
    assert (D(body["granted_amount"]), D(body["balance_now"])) == (D(1000), D(1000))
    assert body["version"] == 2
    assert (body["resolved_by_label"], body["resolution_note"]) == ("operator", "Onboarding month")
    assert body["resolved_at"] is not None
    assert await balance(ws) == D(1000)

    [entry] = await entries(ws, CreditEntryKind.TOP_UP)
    assert entry.credit_request_id == req.id
    assert (entry.source_key, entry.reason, entry.actor_label) == (
        f"request:{req.id}",
        "Onboarding month",
        "operator",
    )
    saved = await get_request(ws, req.id)
    assert (saved.status, saved.granted_amount, saved.version) == ("granted", D(1000), 2)

    [audit] = await request_audits(ws)
    assert audit.subject_id == req.id
    [event] = await request_events(ws)
    assert event.payload["reference"] == req.reference
    assert (event.payload["status"], event.payload["granted_amount"]) == ("granted", "1000")
    [ops] = await ops_audits(ws)
    assert ops.action == "credit_request.granted"
    assert ops.actor_user_id == operator.user_id
    assert ops.actor_label == operator.email
    assert ops.details == {"request_id": str(req.id), "amount": "1000"}
    notes = await notifications(ws)
    # The requester hears the answer (#711's notice) and the credits (#706's); the settings
    # managers hear the credits once.
    answered = [n for n in notes if n.title == "AI credits: request approved"]
    assert [n.recipient_id for n in answered] == [ws.owner_id]
    assert "1,000 AI credits were added" in (answered[0].body or "")
    added = [n for n in notes if n.title == "AI credits: credits added"]
    assert len(added) == 2  # owner and admin
    admin_id = await _admin_ids(ws, admin)
    assert sum(1 for n in notes if n.recipient_id == admin_id) == 1


async def test_decline_resolves_without_credit(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    req = await add_request(ws)
    r = await client.post(
        url(ws, req.id, "decline"),
        headers={**operator.headers(staff_org), **etag(1)},
        json={"note": "Please use your monthly grant first"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert (body["status"], body["granted_amount"], body["version"]) == ("declined", None, 2)
    assert body["resolution_note"] == "Please use your monthly grant first"
    assert await entries(ws) == []
    assert await balance(ws) is None
    assert len(await request_audits(ws)) == 1
    [event] = await request_events(ws)
    assert event.payload["status"] == "declined"
    [ops] = await ops_audits(ws)
    assert ops.action == "credit_request.declined"
    notes = await notifications(ws)
    declined = [n for n in notes if n.title == "AI credits: request declined"]
    assert [n.recipient_id for n in declined] == [ws.owner_id]
    assert "was not approved" in (declined[0].body or "")
    # A decline needs a note.
    again = await add_request(ws)
    r = await client.post(
        url(ws, again.id, "decline"),
        headers={**operator.headers(staff_org), **etag(1)},
        json={"note": ""},
    )
    assert r.status_code == 422


async def test_closed_request_409(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    req = await add_request(ws)
    headers = operator.headers(staff_org)
    ok = await client.post(
        url(ws, req.id, "decline"), headers={**headers, **etag(1)}, json={"note": "No"}
    )
    assert ok.status_code == 200
    # Closed wins over stale: the racing operator's old If-Match (1) still gets 409.
    for action, payload in (("grant", {"amount": "10"}), ("decline", {"note": "Again"})):
        r = await client.post(url(ws, req.id, action), headers={**headers, **etag(1)}, json=payload)
        assert r.status_code == 409, r.text
        assert r.json()["details"]["code"] == "credit_request_closed"
        r = await client.post(url(ws, req.id, action), headers={**headers, **etag(2)}, json=payload)
        assert r.status_code == 409, r.text
        assert r.json()["details"]["code"] == "credit_request_closed"
    assert await entries(ws) == []
    assert len(await ops_audits(ws)) == 1


async def test_stale_if_match_412(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    req = await add_request(ws)
    headers = operator.headers(staff_org)
    r = await client.post(
        url(ws, req.id, "grant"), headers={**headers, **etag(7)}, json={"amount": "10"}
    )
    assert r.status_code == 412, r.text
    r = await client.post(url(ws, req.id, "grant"), headers=headers, json={"amount": "10"})
    assert r.status_code == 428, r.text
    assert await entries(ws) == []
    assert (await get_request(ws, req.id)).status == "open"
    # Amounts outside 0 < amount <= 1,000,000 are malformed.
    for amount in ("0", "-5", "1000001"):
        r = await client.post(
            url(ws, req.id, "grant"), headers={**headers, **etag(1)}, json={"amount": amount}
        )
        assert r.status_code == 422, (amount, r.text)


async def test_request_under_other_workspace_404(
    client: httpx.AsyncClient,
    ws: Workspace,
    other_ws: Workspace,
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    req = await add_request(ws)
    wrong = f"/ops/v1/workspaces/{other_ws.tenant_id}/credit-requests/{req.id}/grant"
    r = await client.post(
        wrong, headers={**operator.headers(staff_org), **etag(1)}, json={"amount": "10"}
    )
    assert r.status_code == 404, r.text
    assert r.json()["details"]["code"] == "credit_request_not_found"
    assert await balance(ws) is None
    assert await balance(other_ws) is None
    assert (await get_request(ws, req.id)).status == "open"
    assert await ops_audits(other_ws) == []


async def _admin_ids(ws: Workspace, headers: dict[str, str]) -> uuid.UUID:
    """The user id behind a member's fake token (`fake:<org>:<subject>`; email `<subject>@…`)."""
    subject = headers["Authorization"].rsplit(":", 1)[1]
    async with system_session(ws.sessions) as s:
        return (
            await s.execute(select(User.id).where(User.email == f"{subject}@example.test"))
        ).scalar_one()
