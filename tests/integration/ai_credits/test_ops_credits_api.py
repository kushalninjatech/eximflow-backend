"""Operator credit changes, account and rate card reads, workspace targeting and permissions
(#711, ADR 0702)."""

from __future__ import annotations

import uuid
from decimal import Decimal

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.ai_credits import DEFAULT_RATES, CreditEntryKind
from app.core.platform_ops_constants import PLATFORM_TENANT_ID, OperatorRole
from app.db.session import system_session
from app.models.tenant import Tenant
from tests.integration.ai_credits.ops_support import add_request, ops_audits
from tests.integration.ai_credits.support import balance, entries, grant
from tests.integration.conftest import Workspace
from tests.integration.ops.conftest import PersonFactory

D = Decimal


def credits_url(ws: Workspace) -> str:
    return f"/ops/v1/workspaces/{ws.tenant_id}/credits"


def key() -> dict[str, str]:
    return {"Idempotency-Key": f"k-{uuid.uuid4()}"}


async def test_top_up_and_replay(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    headers = {**operator.headers(staff_org), **key()}
    body = {"kind": "top_up", "amount": "250", "reason": "Goodwill"}
    r = await client.post(credits_url(ws), headers=headers, json=body)
    assert r.status_code == 201, r.text
    first = r.json()
    assert first["kind"] == "top_up"
    assert (D(first["amount"]), D(first["balance_after"])) == (D(250), D(250))
    assert (first["reason"], first["actor_label"]) == ("Goodwill", "operator")
    again = await client.post(credits_url(ws), headers=headers, json=body)
    assert again.status_code == 200, again.text
    assert again.json() == first
    # Same key, different body: still the first entry, nothing written.
    other = await client.post(
        credits_url(ws),
        headers=headers,
        json={"kind": "top_up", "amount": "999", "reason": "Different"},
    )
    assert other.status_code == 200
    assert other.json() == first
    assert await balance(ws) == D(250)
    assert len(await entries(ws, CreditEntryKind.TOP_UP)) == 1
    [ops] = await ops_audits(ws)
    assert ops.action == "credits.topped_up"
    assert ops.actor_user_id == operator.user_id
    assert ops.details["entry_id"] == first["id"]
    # A new key is a new top-up; an adjustment audits as `credits.adjusted`.
    r = await client.post(
        credits_url(ws),
        headers={**operator.headers(staff_org), **key()},
        json={"kind": "adjustment", "amount": "-50", "reason": "Duplicate grant"},
    )
    assert r.status_code == 201, r.text
    assert D(r.json()["amount"]) == -50
    assert await balance(ws) == D(200)
    assert [a.action for a in await ops_audits(ws)] == ["credits.topped_up", "credits.adjusted"]


async def test_deduct_below_zero_409(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    await grant(ws, 100)
    r = await client.post(
        credits_url(ws),
        headers={**operator.headers(staff_org), **key()},
        json={"kind": "adjustment", "amount": "-101", "reason": "Too much"},
    )
    assert r.status_code == 409, r.text
    assert r.json()["details"]["code"] == "credits_would_go_negative"
    assert await balance(ws) == D(100)
    assert await ops_audits(ws) == []
    # A zero adjustment is refused by the ledger; a zero top-up is malformed.
    r = await client.post(
        credits_url(ws),
        headers={**operator.headers(staff_org), **key()},
        json={"kind": "adjustment", "amount": "0", "reason": "Nothing"},
    )
    assert r.status_code == 400
    assert r.json()["details"]["code"] == "credit_amount_invalid"
    r = await client.post(
        credits_url(ws),
        headers={**operator.headers(staff_org), **key()},
        json={"kind": "top_up", "amount": "0", "reason": "Nothing"},
    )
    assert r.status_code == 422


async def test_missing_idempotency_key_400(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    r = await client.post(
        credits_url(ws),
        headers=operator.headers(staff_org),
        json={"kind": "top_up", "amount": "10", "reason": "x"},
    )
    assert r.status_code == 400, r.text
    assert r.json()["details"]["code"] == "idempotency_key_required"
    assert await balance(ws) is None


async def test_account_read(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    reviewer = await make_person(OperatorRole.REVIEWER)
    r = await client.get(credits_url(ws), headers=reviewer.headers(staff_org))
    assert r.status_code == 200, r.text
    assert r.json()["state"] == "not_metered"
    assert (r.json()["balance"], r.json()["entries"]) == (None, [])
    assert r.json()["workspace"]["tenant_id"] == str(ws.tenant_id)
    await grant(ws, 1500)
    r = await client.get(credits_url(ws), headers=reviewer.headers(staff_org), params={"limit": 1})
    body = r.json()
    assert body["state"] == "ok"
    assert (D(body["balance"]), D(body["cycle_credited"])) == (D(1500), D(1500))
    assert D(body["used_this_cycle"]) == D(0)
    assert len(body["entries"]) == 1
    assert body["entries"][0]["kind"] == "grant"


async def test_rates_read(
    client: httpx.AsyncClient, staff_org: str, make_person: PersonFactory
) -> None:
    reviewer = await make_person(OperatorRole.REVIEWER)
    r = await client.get("/ops/v1/credits/rates", headers=reviewer.headers(staff_org))
    assert r.status_code == 200, r.text
    body = r.json()
    assert len(body["current"]) == len(DEFAULT_RATES)  # the seeded card: one per meter
    assert {x["meter"] for x in body["current"]} >= {"document_pages_read", "ai_drafts"}
    assert len(body["history"]) >= len(body["current"])


async def test_platform_and_unknown_workspace_404(
    client: httpx.AsyncClient,
    api_sessions: async_sessionmaker[AsyncSession],
    staff_org: str,
    make_person: PersonFactory,
) -> None:
    operator = await make_person(OperatorRole.OPERATOR)
    async with system_session(api_sessions) as s:
        platform = await s.get(Tenant, PLATFORM_TENANT_ID)
    assert platform is not None  # it exists, and is still refused
    for tenant in (PLATFORM_TENANT_ID, uuid.uuid4()):
        target = f"/ops/v1/workspaces/{tenant}/credits"
        r = await client.get(target, headers=operator.headers(staff_org))
        assert r.status_code == 404, r.text
        assert r.json()["details"]["code"] == "workspace_not_found"
        r = await client.post(
            target,
            headers={**operator.headers(staff_org), **key()},
            json={"kind": "top_up", "amount": "10", "reason": "x"},
        )
        assert r.status_code == 404
        r = await client.post(
            f"/ops/v1/workspaces/{tenant}/credit-requests/{uuid.uuid4()}/decline",
            headers={**operator.headers(staff_org), "If-Match": '"1"'},
            json={"note": "x"},
        )
        assert r.status_code == 404


async def test_member_token_403(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    req = await add_request(ws)
    stranger = await make_person()  # signed up, but not an operator
    tenant = {**key(), "If-Match": '"1"'}
    routes = [
        ("GET", "/ops/v1/credits/requests", None),
        ("GET", "/ops/v1/credits/rates", None),
        ("GET", credits_url(ws), None),
        ("POST", credits_url(ws), {"kind": "top_up", "amount": "10", "reason": "x"}),
        (
            "POST",
            f"/ops/v1/workspaces/{ws.tenant_id}/credit-requests/{req.id}/grant",
            {"amount": "10"},
        ),
        (
            "POST",
            f"/ops/v1/workspaces/{ws.tenant_id}/credit-requests/{req.id}/decline",
            {"note": "x"},
        ),
    ]
    for method, path, body in routes:
        for headers in (
            {**ws.headers(), **tenant},  # a workspace member's token
            {**stranger.headers(staff_org), **tenant},  # in the staff org, not an operator
        ):
            r = await client.request(method, path, headers=headers, json=body)
            assert r.status_code == 403, (method, path, r.text)
            assert r.json()["details"] == {"code": "operator_only"}
    assert await balance(ws) is None


async def test_reviewer_cannot_write(
    client: httpx.AsyncClient, ws: Workspace, staff_org: str, make_person: PersonFactory
) -> None:
    reviewer = await make_person(OperatorRole.REVIEWER)
    req = await add_request(ws)
    h = {**reviewer.headers(staff_org), **key(), "If-Match": '"1"'}
    assert (await client.get("/ops/v1/credits/requests", headers=h)).status_code == 200
    assert (await client.get(credits_url(ws), headers=h)).status_code == 200
    for path, body in (
        (credits_url(ws), {"kind": "top_up", "amount": "10", "reason": "x"}),
        (
            f"/ops/v1/workspaces/{ws.tenant_id}/credit-requests/{req.id}/grant",
            {"amount": "10"},
        ),
        (
            f"/ops/v1/workspaces/{ws.tenant_id}/credit-requests/{req.id}/decline",
            {"note": "x"},
        ),
    ):
        r = await client.post(path, headers=h, json=body)
        assert r.status_code == 403, r.text
        assert r.json()["details"] == {"code": "operator_only"}
    assert await balance(ws) is None
    assert await ops_audits(ws) == []
