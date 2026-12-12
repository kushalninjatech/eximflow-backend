"""#655 AC1, AC4-AC6: the per-role gate on starting a Purser conversation and asking."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
from sqlalchemy import func, select

from app.core.ai_usage import AllowanceBehaviour, Meter
from app.core.constants import Role
from app.db.session import tenant_session
from app.models.audit import AuditLog, DomainEvent
from app.models.purser import PurserMessage
from tests.integration.ai_usage.support import set_allowance
from tests.integration.conftest import Workspace
from tests.integration.platform_access.support import create_role, member_with_role
from tests.integration.purser.conftest import ask, system_ctx
from tests.purser_support import PurserRouter, say

BASE = "/api/v1/purser/conversations"
SETTINGS = "/api/v1/ai/settings"
ROLE_OFF = "purser_not_enabled_for_role"


async def restrict(client: httpx.AsyncClient, ws: Workspace, **fields: Any) -> None:
    cur = await client.get(SETTINGS, headers=ws.headers())
    body = {
        "daily_auto_cap": 100,
        "anomaly_hold": True,
        "digest": "daily",
        "desk_case_budget_usd": "0.50",
        **fields,
    }
    r = await client.put(
        SETTINGS, json=body, headers={**ws.headers(), "If-Match": cur.headers["etag"]}
    )
    assert r.status_code == 200, r.text


async def counts(ws: Workspace) -> tuple[int, int, int]:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        msgs = (await s.execute(select(func.count()).select_from(PurserMessage))).scalar_one()
        audits = (await s.execute(select(func.count()).select_from(AuditLog))).scalar_one()
        events = (await s.execute(select(func.count()).select_from(DomainEvent))).scalar_one()
    return int(msgs), int(audits), int(events)


async def test_default_every_member_may_ask(
    client: httpx.AsyncClient, ws: Workspace, pr: PurserRouter
) -> None:
    pr.script(*[say("Fine.") for _ in range(8)])
    heads = [ws.headers()]
    for role in (
        Role.VIEWER,
        Role.SALES,
        Role.OPERATIONS,
        Role.PURCHASING,
        Role.FINANCE,
        Role.ADMIN,
    ):
        heads.append(await ws.add_member(role))
    heads.append(await member_with_role(client, ws, await create_role(client, ws)))
    for h in heads:
        await ask(client, ws, "Anything on hold?", h)


async def test_role_off_is_refused_and_writes_nothing(
    client: httpx.AsyncClient, ws: Workspace, pr: PurserRouter
) -> None:
    pr.script(say("Fine."))
    ops = await ws.add_member(Role.OPERATIONS)
    r = await client.post(BASE, json={}, headers=ops)
    cid = r.json()["id"]
    await restrict(client, ws, purser_roles=["owner", "sales"])
    before = await counts(ws)
    runs = len(pr.planner_calls())

    refused = await client.post(BASE, json={}, headers=ops)
    assert refused.status_code == 403, refused.text
    assert refused.json()["details"]["code"] == ROLE_OFF
    again = await client.post(f"{BASE}/{cid}/messages", json={"content": "hi"}, headers=ops)
    assert again.status_code == 403, again.text
    assert again.json()["details"]["code"] == ROLE_OFF
    assert await counts(ws) == before
    assert len(pr.planner_calls()) == runs
    listed = await client.get(BASE, headers=ops)
    assert [c["id"] for c in listed.json()["items"]] == [cid]


async def test_history_stays_readable(
    client: httpx.AsyncClient, ws: Workspace, pr: PurserRouter
) -> None:
    pr.script(say("Nothing on hold."))
    ops = await ws.add_member(Role.OPERATIONS)
    cid, _ = await ask(client, ws, "On hold?", ops)
    await restrict(client, ws, purser_roles=["sales"])
    assert (await client.get(BASE, headers=ops)).status_code == 200
    detail = await client.get(f"{BASE}/{cid}", headers=ops)
    assert detail.status_code == 200
    assert len(detail.json()["messages"]) == 2
    assert (await client.post(f"{BASE}/{cid}/archive", headers=ops)).status_code == 200
    assert (await client.post(f"{BASE}/{cid}/restore", headers=ops)).status_code == 200


async def test_listed_role_and_owner_may_ask(
    client: httpx.AsyncClient, ws: Workspace, pr: PurserRouter
) -> None:
    pr.script(say("One."), say("Two."))
    await restrict(client, ws, purser_roles=["sales"])
    await ask(client, ws, "Anything?", await ws.add_member(Role.SALES))
    await ask(client, ws, "Anything?", ws.headers())


async def test_custom_role_follows_its_own_switch(
    client: httpx.AsyncClient, ws: Workspace, pr: PurserRouter
) -> None:
    pr.script(say("Yes."))
    on = await create_role(client, ws)
    off = await create_role(client, ws)
    h_on = await member_with_role(client, ws, on, base=Role.VIEWER)
    h_off = await member_with_role(client, ws, off, base=Role.SALES)
    await restrict(client, ws, purser_roles=["sales"], purser_custom_role_ids=[on["id"]])
    await ask(client, ws, "Anything?", h_on)
    r = await client.post(BASE, json={}, headers=h_off)
    assert r.status_code == 403, r.text
    assert r.json()["details"]["code"] == ROLE_OFF


async def test_workspace_switch_answers_first(
    client: httpx.AsyncClient, ws: Workspace, pr: PurserRouter
) -> None:
    pr.script(say("Fine."))
    ops = await ws.add_member(Role.OPERATIONS)
    cid, _ = await ask(client, ws, "Hi", ops)
    await restrict(client, ws, purser_roles=["sales"])
    await set_allowance(ws, Meter.ASSISTANT_QUESTIONS, 1, AllowanceBehaviour.PAUSE)
    r = await client.post(f"{BASE}/{cid}/messages", json={"content": "x"}, headers=ops)
    assert r.status_code == 409, r.text
    assert r.json()["details"]["code"] == "ai_feature_disabled"


async def test_foreign_conversation_is_404_before_role_check(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    mine = await client.post(BASE, json={}, headers=ws.headers())
    await restrict(client, ws, purser_roles=["sales"])
    ops = await ws.add_member(Role.OPERATIONS)
    r = await client.post(
        f"{BASE}/{mine.json()['id']}/messages", json={"content": "x"}, headers=ops
    )
    assert r.status_code == 404, r.text
    missing = await client.post(
        f"{BASE}/{uuid.uuid4()}/messages", json={"content": "x"}, headers=ops
    )
    assert missing.status_code == 404


async def test_other_tenant_unaffected_and_404(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, pr: PurserRouter
) -> None:
    pr.script(say("Fine."))
    await restrict(client, ws, purser_roles=["sales"])
    other_ops = await other_ws.add_member(Role.OPERATIONS)
    cid, _ = await ask(client, other_ws, "Hi", other_ops)
    r = await client.post(f"{BASE}/{cid}/messages", json={"content": "x"}, headers=ws.headers())
    assert r.status_code == 404, r.text
