"""Purser API edges and the earned-autonomy suggestions endpoint."""

from __future__ import annotations

import uuid

import httpx

from app.core.approval_constants import AutomationKey
from app.core.constants import Role
from app.db.session import tenant_session
from app.models.approval import AutonomyPolicy
from tests.integration.conftest import Workspace
from tests.integration.purser.conftest import system_ctx


async def test_unknown_conversation_and_validation(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    missing = f"/api/v1/purser/conversations/{uuid.uuid4()}"
    assert (await client.get(missing, headers=ws.headers())).status_code == 404
    assert (await client.get(f"{missing}/messages", headers=ws.headers())).status_code == 404
    r = await client.post(f"{missing}/messages", json={"content": "x"}, headers=ws.headers())
    assert r.status_code == 404
    r = await client.post("/api/v1/purser/conversations", json={"extra": 1}, headers=ws.headers())
    assert r.status_code == 422
    cid = (await client.post("/api/v1/purser/conversations", json={}, headers=ws.headers())).json()[
        "id"
    ]
    r = await client.post(
        f"/api/v1/purser/conversations/{cid}/messages", json={"content": ""}, headers=ws.headers()
    )
    assert r.status_code == 422
    assert (await client.get("/api/v1/purser/conversations")).status_code == 401


async def test_a_viewer_can_use_purser(client: httpx.AsyncClient, ws: Workspace) -> None:
    viewer = await ws.add_member(Role.VIEWER)
    r = await client.post("/api/v1/purser/conversations", json={"title": "Mine"}, headers=viewer)
    assert r.status_code == 201
    assert r.json()["title"] == "Mine"


async def test_other_tenant_cannot_see_a_conversation(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    cid = (await client.post("/api/v1/purser/conversations", json={}, headers=ws.headers())).json()[
        "id"
    ]
    r = await client.get(f"/api/v1/purser/conversations/{cid}", headers=other_ws.headers())
    assert r.status_code == 404


async def test_autonomy_suggestions_are_listed_never_applied(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    async with tenant_session(system_ctx(ws), ws.sessions) as s:
        s.add_all(
            [
                AutonomyPolicy(
                    tenant_id=ws.tenant_id,
                    automation=AutomationKey.FOLLOW_UPS.value,
                    action_type="send_reminder",
                    recipient_class="customer",
                    level="always_ask",
                    conditions={},
                    consecutive_approved_as_is=25,
                    approved_as_is_total=25,
                    edited_total=0,
                    rejected_total=0,
                ),
                AutonomyPolicy(
                    tenant_id=ws.tenant_id,
                    automation=AutomationKey.SMART_INBOX.value,
                    action_type="send_message",
                    recipient_class="regular_forwarder",
                    level="ask_if_unsure",
                    conditions={},
                    consecutive_approved_as_is=0,
                    approved_as_is_total=3,
                    edited_total=0,
                    rejected_total=1,
                ),
            ]
        )
    r = await client.get("/api/v1/automations/suggestions", headers=ws.headers())
    assert r.status_code == 200
    items = r.json()
    assert next((i["automation"], i["direction"], i["to_level"]) for i in items) == (
        "follow_ups",
        "raise",
        "ask_if_unsure",
    )
    assert "approved the last 25" in items[0]["message"]
    levels = {
        p["action_type"]: p["level"]
        for a in (await client.get("/api/v1/automations", headers=ws.headers())).json()
        for p in a["policies"]
    }
    assert levels["send_reminder"] == "always_ask"  # never auto-raised
