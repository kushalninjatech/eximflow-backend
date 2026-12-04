"""Sales representatives and commission agreements over HTTP (ADR 0411): the `agent` party role and
an agreement's basis fields, picking the agreement when an order's representative is set (one,
several, none), an explicit pick validated against scope, dates and status, archiving an agreement
an open order uses, terms hidden from roles without cost visibility, and tenant isolation.
Synthetic data only."""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.core import clock
from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.commission import CommissionAgreement
from app.models.orders import SalesOrder
from app.repositories.commission import CommissionAgreementRepository
from tests.integration.conftest import Workspace
from tests.integration.orders_support import SO, line, party, product, transition
from tests.integration.platform_access.support import SALES_NO_COSTS, create_role, member_with_role
from tests.integration.sales.support import API, ok, problem

AGREEMENTS = f"{API}/commission-agreements"


def _ctx(ws: Workspace) -> TenantContext:
    return TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)


def _if(ws: Workspace, version: int, headers: dict[str, str] | None = None) -> dict[str, str]:
    return {**(headers or ws.headers()), "If-Match": f'W/"{version}"'}


async def representative(client: httpx.AsyncClient, ws: Workspace, name: str = "Gulf") -> str:
    tag = uuid.uuid4().hex[:6]
    return await party(client, ws, f"{name} Trade Reps Synthetic {tag}", ["agent"], country="AE")


async def buyer(client: httpx.AsyncClient, ws: Workspace, country: str = "AE") -> str:
    tag = uuid.uuid4().hex[:6]
    return await party(client, ws, f"Dubai Foods Synthetic {tag}", ["customer"], country=country)


def agreement_body(agent_id: str, **kw: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "agent_id": agent_id,
        "name": "GCC 2027",
        "scope_countries": ["AE", "SA", "OM"],
        "basis": "fob_value",
        "rate_pct": "2.5000",
        "earned_on": "payment_received",
        "valid_from": "2020-01-01",
    }
    body.update(kw)
    return body


async def agreement(
    client: httpx.AsyncClient, ws: Workspace, agent_id: str, **kw: Any
) -> dict[str, Any]:
    r = await client.post(AGREEMENTS, json=agreement_body(agent_id, **kw), headers=ws.headers())
    return await ok(r, 201)


async def order(client: httpx.AsyncClient, ws: Workspace, customer: str) -> dict[str, Any]:
    item = await product(client, ws, f"CUM-{uuid.uuid4().hex[:6]}", "Cumin seeds (synthetic)")
    body = {"customer_id": customer, "currency": "USD", "incoterm": "FOB", "lines": [line(item)]}
    return await ok(await client.post(SO, json=body, headers=ws.headers()), 201)


async def set_agent(
    client: httpx.AsyncClient,
    ws: Workspace,
    so: dict[str, Any],
    body: dict[str, Any],
    *,
    version: int | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    return await client.put(
        f"{SO}/{so['id']}/agent",
        json=body,
        headers=_if(ws, so["version"] if version is None else version, headers),
    )


# ---------------------------------------------------------------- AC1


async def test_ac1_agent_role_and_basis(client: httpx.AsyncClient, ws: Workspace) -> None:
    agent = await representative(client, ws)
    roles = (await ok(await client.get(f"{API}/parties/{agent}", headers=ws.headers())))["roles"]
    assert roles == ["agent"]

    key = {**ws.headers(), "Idempotency-Key": f"agr-{uuid.uuid4().hex}"}
    r = await client.post(AGREEMENTS, json=agreement_body(agent), headers=key)
    created = await ok(r, 201)
    assert r.headers["ETag"] == 'W/"1"'
    assert created["rate_pct"] == "2.5000"
    assert created["amount"] is None
    assert created["scope_countries"] == ["AE", "SA", "OM"]
    assert created["earned_on"] == "payment_received"
    assert created["status"] == "active"
    assert created["agent_name"].startswith("Gulf Trade Reps Synthetic")
    again = await ok(await client.post(AGREEMENTS, json=agreement_body(agent), headers=key), 201)
    assert again["id"] == created["id"]  # the same request, replayed

    fixed = await agreement(
        client,
        ws,
        agent,
        name="Per drum",
        basis="fixed_per_unit",
        rate_pct=None,
        amount="0.7500",
        currency="usd",
        earned_on="invoice_finalised",
    )
    assert (fixed["amount"], fixed["currency"], fixed["rate_pct"]) == ("0.7500", "USD", None)

    # A party that isn't a sales representative.
    not_agent = await buyer(client, ws)
    r = await client.post(AGREEMENTS, json=agreement_body(not_agent), headers=ws.headers())
    problem(r, 422, "party_role_mismatch")
    # Basis fields that don't fit.
    for wrong in (
        {"rate_pct": None},
        {"amount": "100.0000", "currency": "USD"},
        {"basis": "fixed_per_order"},
        {"basis": "fixed_per_order", "rate_pct": None, "amount": "100"},
        {"rate_pct": "250"},
    ):
        r = await client.post(AGREEMENTS, json=agreement_body(agent, **wrong), headers=ws.headers())
        problem(r, 422, "basis_fields_invalid")

    # Reads, filters and edits.
    listed = await ok(
        await client.get(AGREEMENTS, params={"agent_id": agent}, headers=ws.headers())
    )
    assert {a["id"] for a in listed["items"]} == {created["id"], fixed["id"]}
    page = await ok(
        await client.get(AGREEMENTS, params={"agent_id": agent, "limit": 1}, headers=ws.headers())
    )
    assert len(page["items"]) == 1
    assert page["next_cursor"]
    url = f"{AGREEMENTS}/{created['id']}"
    r = await client.get(url, headers=ws.headers())
    assert r.headers["ETag"] == 'W/"1"'
    problem(await client.patch(url, json={"name": "GCC"}, headers=ws.headers()), 428)
    edited = await ok(
        await client.patch(url, json={"rate_pct": "3", "status": "suspended"}, headers=_if(ws, 1))
    )
    assert (edited["rate_pct"], edited["status"], edited["version"]) == ("3.0000", "suspended", 2)
    problem(await client.patch(url, json={"name": "GCC"}, headers=_if(ws, 1)), 412)
    listed = await ok(
        await client.get(AGREEMENTS, params={"status": "suspended"}, headers=ws.headers())
    )
    assert [a["id"] for a in listed["items"]] == [created["id"]]

    # A record subject: notes can be left on it.
    comment = {"subject_type": "commission_agreement", "subject_id": created["id"], "body": "Hi"}
    await ok(await client.post(f"{API}/comments", json=comment, headers=ws.headers()), 201)

    # History records that a term changed, never its value; events carry no terms.
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        audits = (
            await s.execute(select(AuditLog).where(AuditLog.subject_id == uuid.UUID(created["id"])))
        ).scalars()
        changes = [a.changes or {} for a in audits]
        events = list(
            (
                await s.execute(
                    select(DomainEvent).where(DomainEvent.subject_id == uuid.UUID(created["id"]))
                )
            ).scalars()
        )
        types = sorted(e.type for e in events if e.type.startswith("commission_agreement."))
        payloads = [e.payload for e in events]
    assert any(c.get("rate_pct") == {"changed": True} for c in changes)
    assert not [c for c in changes if "3" in str(c.get("rate_pct"))]
    assert types == ["commission_agreement.created", "commission_agreement.updated"]
    assert not [p for p in payloads if p and ("rate_pct" in p or "amount" in p)]


# ---------------------------------------------------------------- AC2


async def test_ac2_auto_match(client: httpx.AsyncClient, ws: Workspace) -> None:
    agent = await representative(client, ws)
    gulf_buyer = await buyer(client, ws, "AE")
    gcc = await agreement(client, ws, agent)
    await agreement(client, ws, agent, name="Europe 2027", scope_countries=["DE", "FR"])
    await agreement(client, ws, agent, name="Old GCC", valid_to="2020-12-31")
    await agreement(client, ws, agent, name="Paused GCC", status="suspended")

    so = await order(client, ws, gulf_buyer)
    r = await set_agent(client, ws, so, {"agent_id": agent})
    body = await ok(r)
    assert body["agent_id"] == agent
    assert body["agent_name"].startswith("Gulf Trade Reps")
    assert body["commission_agreement_id"] == gcc["id"]
    assert body["warnings"] == []
    assert body["version"] == so["version"] + 1
    assert r.headers["ETag"] == f'W/"{body["version"]}"'

    detail = await ok(await client.get(f"{SO}/{so['id']}", headers=ws.headers()))
    assert detail["agent_name"] == body["agent_name"]
    assert detail["commission_agreement_id"] == gcc["id"]
    listed = await ok(
        await client.get(SO, params={"customer_id": gulf_buyer}, headers=ws.headers())
    )
    assert [(o["agent_name"], o["commission_agreement_id"]) for o in listed["items"]] == [
        (body["agent_name"], gcc["id"])
    ]

    # Setting the same again changes nothing; a stale version is refused.
    same = await ok(await set_agent(client, ws, so, {"agent_id": agent}, version=body["version"]))
    assert same["version"] == body["version"]
    problem(await set_agent(client, ws, so, {"agent_id": agent}, version=1), 412)

    # Several agreements cover the order: 409 with the candidates, no terms.
    buyer_deal = await agreement(
        client, ws, agent, name="Dubai Foods 2027", scope_countries=[], scope_buyer_ids=[gulf_buyer]
    )
    second = await order(client, ws, gulf_buyer)
    err = problem(
        await set_agent(client, ws, second, {"agent_id": agent}), 409, "agreement_ambiguous"
    )
    candidates = err["details"]["candidates"]
    assert {c["id"] for c in candidates} == {gcc["id"], buyer_deal["id"]}
    assert all("rate_pct" not in c and "amount" not in c for c in candidates)
    # ... and the person picks one.
    picked = await ok(
        await set_agent(
            client, ws, second, {"agent_id": agent, "commission_agreement_id": buyer_deal["id"]}
        )
    )
    assert picked["commission_agreement_id"] == buyer_deal["id"]

    # None covers the order: the representative is set, with a warning.
    europe_only = await representative(client, ws, "Rhine")
    await agreement(client, ws, europe_only, name="Europe", scope_countries=["DE"])
    third = await order(client, ws, gulf_buyer)
    none = await ok(await set_agent(client, ws, third, {"agent_id": europe_only}))
    assert none["agent_id"] == europe_only
    assert none["commission_agreement_id"] is None
    assert [w["code"] for w in none["warnings"]] == ["no_agreement"]
    assert "agent" not in none["warnings"][0]["message"].lower()

    # Removing the representative clears the agreement too.
    cleared = await ok(await set_agent(client, ws, so, {"agent_id": None}, version=body["version"]))
    assert (cleared["agent_id"], cleared["agent_name"], cleared["commission_agreement_id"]) == (
        None,
        None,
        None,
    )

    # A party that isn't a representative; one that doesn't exist.
    problem(
        await set_agent(client, ws, third, {"agent_id": gulf_buyer}, version=none["version"]),
        422,
        "party_role_mismatch",
    )
    problem(
        await set_agent(
            client, ws, third, {"agent_id": str(uuid.uuid4())}, version=none["version"]
        ),
        422,
        "agent_not_found",
    )

    async with tenant_session(_ctx(ws), ws.sessions) as s:
        events = (
            await s.execute(
                select(DomainEvent).where(
                    DomainEvent.subject_id == uuid.UUID(so["id"]),
                    DomainEvent.type == "sales_order.agent_set",
                )
            )
        ).scalars()
        payloads = [e.payload for e in events]
        audits = (
            await s.execute(
                select(AuditLog).where(
                    AuditLog.subject_id == uuid.UUID(so["id"]),
                    AuditLog.subject_type == "sales_order",
                )
            )
        ).scalars()
        summaries = [a.summary or "" for a in audits]
    assert {"agent_id": agent, "commission_agreement_id": gcc["id"]} in payloads
    assert {"agent_id": None, "commission_agreement_id": None} in payloads
    assert any("Sales representative" in s for s in summaries)


# ---------------------------------------------------------------- AC3


async def test_ac3_explicit_pick_validated(client: httpx.AsyncClient, ws: Workspace) -> None:
    agent = await representative(client, ws)
    other_agent = await representative(client, ws, "Levant")
    gulf_buyer = await buyer(client, ws, "AE")
    future = await agreement(client, ws, agent, name="From 2099", valid_from="2099-01-01")
    europe = await agreement(client, ws, agent, name="Europe", scope_countries=["DE"])
    suspended = await agreement(client, ws, agent, name="Paused", status="suspended")
    elsewhere_buyer = await agreement(
        client,
        ws,
        agent,
        name="Another buyer",
        scope_countries=[],
        scope_buyer_ids=[await buyer(client, ws)],
    )
    theirs = await agreement(client, ws, other_agent, name="Levant GCC")
    so = await order(client, ws, gulf_buyer)
    for bad in (future, europe, suspended, elsewhere_buyer, theirs):
        r = await set_agent(
            client, ws, so, {"agent_id": agent, "commission_agreement_id": bad["id"]}
        )
        problem(r, 422, "agreement_not_applicable")
    r = await set_agent(
        client, ws, so, {"agent_id": agent, "commission_agreement_id": str(uuid.uuid4())}
    )
    problem(r, 404, "agreement_not_found")
    r = await set_agent(client, ws, so, {"agent_id": None, "commission_agreement_id": europe["id"]})
    problem(r, 422, "agreement_not_applicable")
    # Nothing was written.
    detail = await ok(await client.get(f"{SO}/{so['id']}", headers=ws.headers()))
    assert detail["version"] == so["version"]
    assert detail["agent_id"] is None
    # An explicit pick that covers the order is taken even when it isn't the only match.
    good = await agreement(client, ws, agent, name="GCC")
    picked = await ok(
        await set_agent(client, ws, so, {"agent_id": agent, "commission_agreement_id": good["id"]})
    )
    assert picked["commission_agreement_id"] == good["id"]


# ---------------------------------------------------------------- AC4


async def test_ac4_archive_in_use(client: httpx.AsyncClient, ws: Workspace) -> None:
    agent = await representative(client, ws)
    gulf_buyer = await buyer(client, ws, "AE")
    gcc = await agreement(client, ws, agent)
    so = await order(client, ws, gulf_buyer)
    so = await ok(await set_agent(client, ws, so, {"agent_id": agent}))
    url = f"{AGREEMENTS}/{gcc['id']}"

    err = problem(await client.delete(url, headers=_if(ws, 1)), 409, "agreement_in_use")
    assert err["details"]["sales_orders"] == [so["ref"]]
    # The meaningful 409 even with a stale version.
    problem(await client.delete(url, headers=_if(ws, 7)), 409, "agreement_in_use")

    cancelled = await ok(
        await transition(client, ws, f"{SO}/{so['id']}", "cancelled", reason="Lost")
    )
    # A cancelled order can't take a representative (status before version).
    problem(await set_agent(client, ws, cancelled, {"agent_id": None}, version=1), 409)

    problem(await client.delete(url, headers=ws.headers()), 428)
    problem(await client.delete(url, headers=_if(ws, 7)), 412)
    r = await client.delete(url, headers=_if(ws, 1))
    assert r.status_code == 204, r.text
    problem(await client.get(url, headers=ws.headers()), 404, "agreement_not_found")
    listed = await ok(
        await client.get(AGREEMENTS, params={"agent_id": agent}, headers=ws.headers())
    )
    assert listed["items"] == []
    problem(await client.delete(url, headers=_if(ws, 2)), 404)


async def test_ac4_archive_and_set_agent_at_the_same_time(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    """The order side locks the agreement FOR SHARE: an archive waits for it and then sees the
    order (409), and an order waiting on an archive no longer finds the agreement."""
    agent = await representative(client, ws)
    gulf_buyer = await buyer(client, ws, "AE")
    gcc = await agreement(client, ws, agent)
    url = f"{AGREEMENTS}/{gcc['id']}"

    # An order is being pointed at the agreement (as set_agent does) while it is archived.
    so = await order(client, ws, gulf_buyer)
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        picked = await CommissionAgreementRepository(s).active_for_agent(
            uuid.UUID(agent), share=True
        )
        assert [str(a.id) for a in picked] == [gcc["id"]]
        row = await s.get(SalesOrder, uuid.UUID(so["id"]))
        assert row is not None
        row.agent_id, row.commission_agreement_id = uuid.UUID(agent), picked[0].id
        await s.flush()
        archiving = asyncio.create_task(client.delete(url, headers=_if(ws, 1)))
        await asyncio.sleep(0.5)
        assert not archiving.done()
    err = problem(await archiving, 409, "agreement_in_use")
    assert err["details"]["sales_orders"] == [so["ref"]]

    # Once no open order uses it, the agreement is being archived (archive's own lock and write,
    # after its check) while other orders' representative is set: they wait, then don't find it.
    so = await ok(await client.get(f"{SO}/{so['id']}", headers=ws.headers()))
    await ok(await set_agent(client, ws, so, {"agent_id": None}))
    other, third = await order(client, ws, gulf_buyer), await order(client, ws, gulf_buyer)
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        locked = await CommissionAgreementRepository(s).get_one(uuid.UUID(gcc["id"]), lock=True)
        assert locked is not None
        locked.archived_at = clock.now()
        await s.flush()
        picking = asyncio.create_task(set_agent(client, ws, other, {"agent_id": agent}))
        explicit = asyncio.create_task(
            set_agent(client, ws, third, {"agent_id": agent, "commission_agreement_id": gcc["id"]})
        )
        await asyncio.sleep(0.5)
        assert not picking.done()
        assert not explicit.done()
    read = await ok(await picking)
    assert read["agent_id"] == agent
    assert read["commission_agreement_id"] is None
    assert [w["code"] for w in read["warnings"]] == ["no_agreement"]
    problem(await explicit, 404, "agreement_not_found")


# ---------------------------------------------------------------- AC5


async def test_ac5_hidden_for_roles_without_costs(client: httpx.AsyncClient, ws: Workspace) -> None:
    agent = await representative(client, ws)
    gulf_buyer = await buyer(client, ws, "AE")
    gcc = await agreement(client, ws, agent)
    fixed = await agreement(
        client,
        ws,
        agent,
        name="Per order",
        basis="fixed_per_order",
        rate_pct=None,
        amount="150.00",
        currency="USD",
        scope_countries=["DE"],
    )
    so = await order(client, ws, gulf_buyer)
    so = await ok(await set_agent(client, ws, so, {"agent_id": agent}))

    viewer = await ws.add_member(Role.VIEWER)
    role = await create_role(client, ws, SALES_NO_COSTS)
    no_costs = await member_with_role(client, ws, role)
    margin_hidden = await member_with_role(
        client,
        ws,
        await create_role(
            client,
            ws,
            SALES_NO_COSTS,
            name="Sales without order margins",
            hidden_fields=[{"field_class": "margin", "resource": "sales_order"}],
        ),
    )
    for headers in (viewer, no_costs, margin_hidden):
        listed = await ok(await client.get(AGREEMENTS, params={"agent_id": agent}, headers=headers))
        assert {(a["name"], a["rate_pct"], a["amount"]) for a in listed["items"]} == {
            ("GCC 2027", None, None),
            ("Per order", None, None),
        }
        one = await ok(await client.get(f"{AGREEMENTS}/{fixed['id']}", headers=headers))
        assert one["amount"] is None
        assert one["basis"] == "fixed_per_order"
        # The order still says who brought it and under which agreement.
        detail = await ok(await client.get(f"{SO}/{so['id']}", headers=headers))
        assert detail["agent_name"] == so["agent_name"]
        assert detail["commission_agreement_id"] == gcc["id"]

    # Viewers can't write master data at all; roles that hide costs can't write agreements.
    r = await client.post(AGREEMENTS, json=agreement_body(agent), headers=viewer)
    problem(r, 403)
    for headers in (no_costs, margin_hidden):
        problem(
            await client.post(AGREEMENTS, json=agreement_body(agent), headers=headers),
            403,
            "costs_hidden",
        )
        url = f"{AGREEMENTS}/{gcc['id']}"
        problem(
            await client.patch(url, json={"rate_pct": "9"}, headers=_if(ws, 1, headers)),
            403,
            "costs_hidden",
        )
        problem(await client.delete(url, headers=_if(ws, 1, headers)), 403, "costs_hidden")
    problem(await set_agent(client, ws, so, {"agent_id": None}, headers=viewer), 403)

    # A role that sees costs reads the terms.
    sales = await ws.add_member(Role.SALES)
    seen = await ok(await client.get(f"{AGREEMENTS}/{gcc['id']}", headers=sales))
    assert seen["rate_pct"] == "2.5000"
    finance = await ws.add_member(Role.FINANCE)
    seen = await ok(await client.get(f"{AGREEMENTS}/{fixed['id']}", headers=finance))
    assert seen["amount"] == "150.0000"


# ---------------------------------------------------------------- AC6


async def test_ac6_isolation(client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace) -> None:
    agent = await representative(client, ws)
    gcc = await agreement(client, ws, agent)
    url = f"{AGREEMENTS}/{gcc['id']}"
    other = other_ws.headers()
    problem(await client.get(url, headers=other), 404)
    problem(await client.patch(url, json={"name": "Mine"}, headers=_if(other_ws, 1)), 404)
    problem(await client.delete(url, headers=_if(other_ws, 1)), 404)
    assert (await ok(await client.get(AGREEMENTS, headers=other)))["items"] == []
    # Another workspace can't name this workspace's representative or agreement.
    problem(
        await client.post(AGREEMENTS, json=agreement_body(agent), headers=other),
        422,
        "agent_not_found",
    )
    their_agent = await representative(client, other_ws)
    their_order = await order(client, other_ws, await buyer(client, other_ws))
    r = await set_agent(client, other_ws, their_order, {"agent_id": agent})
    problem(r, 422, "agent_not_found")
    r = await set_agent(
        client,
        other_ws,
        their_order,
        {"agent_id": their_agent, "commission_agreement_id": gcc["id"]},
    )
    problem(r, 404, "agreement_not_found")
    # And their agreement can't be scoped to this workspace's buyer.
    mine = await buyer(client, ws)
    r = await client.post(
        AGREEMENTS,
        json=agreement_body(their_agent, scope_buyer_ids=[mine]),
        headers=other,
    )
    problem(r, 422, "scope_buyer_invalid")
    # RLS: the row is invisible to the other tenant's session.
    async with tenant_session(_ctx(other_ws), other_ws.sessions) as s:
        found = (
            await s.execute(
                select(CommissionAgreement).where(CommissionAgreement.id == uuid.UUID(gcc["id"]))
            )
        ).scalar_one_or_none()
    assert found is None
    async with tenant_session(_ctx(ws), ws.sessions) as s:
        assert (await s.get(CommissionAgreement, uuid.UUID(gcc["id"]))) is not None


@pytest.mark.parametrize("country", ["QQ", "ZZZ"])
async def test_scope_countries_are_validated(
    client: httpx.AsyncClient, ws: Workspace, country: str
) -> None:
    agent = await representative(client, ws)
    r = await client.post(
        AGREEMENTS, json=agreement_body(agent, scope_countries=[country]), headers=ws.headers()
    )
    problem(r, 422, "scope_country_invalid")
