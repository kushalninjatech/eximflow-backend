"""Platform holds at the API (#714, ADR 0704): while EximFlow holds a workspace its members reach
only `GET /me`, `GET /workspace/access` and `GET /me/workspaces` (#931); every other route, the workspace's API keys included,
answers 403 `workspace_<hold>`, before any permission check; another workspace is untouched."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import httpx
import pytest

from app.core import copy
from app.core.constants import Role
from app.core.platform_ops_constants import PlatformHold
from app.services.provisioning_service import ProvisioningService
from app.services.workspace_hold_service import WorkspaceHoldService
from tests.integration.conftest import Workspace
from tests.integration.platform_access.support import (
    API,
    bearer,
    create_key,
    customer,
    ok,
    problem,
)

ME = f"{API}/me"
ACCESS = f"{API}/workspace/access"
MY_WORKSPACES = f"{API}/me/workspaces"
PARTIES = f"{API}/parties"
SHIPMENTS = f"{API}/shipments"
AI_DRAFTS = f"{API}/ai/drafts"
SECRET_REASON = "Chargeback pattern flagged by finance (internal)"
CODES = {
    PlatformHold.PENDING_APPROVAL: "workspace_pending_approval",
    PlatformHold.SUSPENDED: "workspace_suspended",
    PlatformHold.DECLINED: "workspace_declined",
}


async def _hold(ws: Workspace, hold: PlatformHold, reason: str | None = SECRET_REASON) -> None:
    await WorkspaceHoldService(ws.sessions).hold(
        ws.tenant_id, hold, reason=reason, actor_label="ops:test"
    )


async def _release(ws: Workspace, hold: PlatformHold) -> None:
    await WorkspaceHoldService(ws.sessions).release(
        ws.tenant_id, expected=hold, note="cleared", actor_label="ops:test"
    )


async def _refused(
    client: httpx.AsyncClient, headers: dict[str, str], hold: PlatformHold
) -> list[dict[str, Any]]:
    """A list, a write and an AI route all answer the hold's 403."""
    party = {"legal_name": "Held Synthetic GmbH", "roles": ["customer"], "country": "DE"}
    responses = [
        await client.get(SHIPMENTS, headers=headers),
        await client.post(PARTIES, json=party, headers=headers),
        await client.post(AI_DRAFTS, json={}, headers=headers),
    ]
    return [problem(r, 403, CODES[hold]) for r in responses]


@pytest.mark.parametrize("hold", list(PlatformHold))
async def test_held_workspace_routes_403(
    client: httpx.AsyncClient, ws: Workspace, hold: PlatformHold
) -> None:
    await ok(await client.get(SHIPMENTS, headers=ws.headers()))
    await _hold(ws, hold)
    for body in await _refused(client, ws.headers(), hold):
        assert body["detail"] == copy.WORKSPACE_HOLD[hold.value]["refused"]
        assert body["status"] == 403
        assert SECRET_REASON not in str(body)
    # Nothing was written while held.
    await _release(ws, hold)
    parties = await ok(await client.get(PARTIES, headers=ws.headers()))
    assert all(p["legal_name"] != "Held Synthetic GmbH" for p in parties["items"])
    # Released: everything works again at once.
    await ok(await client.get(SHIPMENTS, headers=ws.headers()))


async def test_me_and_access_allowed(client: httpx.AsyncClient, ws: Workspace) -> None:
    me = await ok(await client.get(ME, headers=ws.headers()))
    assert me["workspace_hold"] is None
    await _hold(ws, PlatformHold.PENDING_APPROVAL)
    me = await ok(await client.get(ME, headers=ws.headers()))
    assert me["workspace_hold"] == "pending_approval"
    assert me["tenant"]["id"] == str(ws.tenant_id)
    access = await ok(await client.get(ACCESS, headers=ws.headers()))
    assert access["hold"] == "pending_approval"
    # The profile write next to `/me` is not one of the allowed routes.
    problem(
        await client.patch(ME, json={"full_name": "X"}, headers=ws.headers()),
        403,
        "workspace_pending_approval",
    )


@pytest.mark.parametrize("hold", list(PlatformHold))
async def test_access_read_per_hold(
    client: httpx.AsyncClient, ws: Workspace, hold: PlatformHold
) -> None:
    none = await ok(await client.get(ACCESS, headers=ws.headers()))
    assert none["hold"] is None
    assert none["since"] is None
    assert none["contact_email"] == "hello@eximflow.online"
    await _hold(ws, hold)
    state = await WorkspaceHoldService(ws.sessions).state(ws.tenant_id)
    access = await ok(await client.get(ACCESS, headers=ws.headers()))
    assert access == {
        "hold": hold.value,
        "title": copy.WORKSPACE_HOLD[hold.value]["title"],
        "message": copy.WORKSPACE_HOLD[hold.value]["message"],
        "since": access["since"],
        "contact_email": "hello@eximflow.online",
    }
    assert state.since is not None
    assert datetime.fromisoformat(access["since"]) == state.since


async def test_access_hides_internal_reason(client: httpx.AsyncClient, ws: Workspace) -> None:
    await _hold(ws, PlatformHold.SUSPENDED)
    assert (await WorkspaceHoldService(ws.sessions).state(ws.tenant_id)).reason == SECRET_REASON
    access = await client.get(ACCESS, headers=ws.headers())
    me = await client.get(ME, headers=ws.headers())
    assert access.status_code == me.status_code == 200
    assert "reason" not in access.json()
    assert SECRET_REASON not in access.text
    assert SECRET_REASON not in me.text
    assert access.json()["title"] == "This workspace is paused"


async def test_api_key_refused_while_held(client: httpx.AsyncClient, ws: Workspace) -> None:
    key = await create_key(client, ws, ["shipments:read"])
    await ok(await client.get(SHIPMENTS, headers=bearer(key["token"])))
    await _hold(ws, PlatformHold.SUSPENDED)
    body = problem(
        await client.get(SHIPMENTS, headers=bearer(key["token"])), 403, "workspace_suspended"
    )
    assert body["detail"] == "This workspace is paused by EximFlow."
    # A wrong secret for the same key learns nothing about the hold.
    wrong = key["token"][:-4] + ("aaaa" if not key["token"].endswith("aaaa") else "bbbb")
    assert (await client.get(SHIPMENTS, headers=bearer(wrong))).status_code == 401
    await _release(ws, PlatformHold.SUSPENDED)
    await ok(await client.get(SHIPMENTS, headers=bearer(key["token"])))


async def test_hold_on_a_does_not_affect_b(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    a_party = await customer(client, ws)
    b_party = await customer(client, other_ws)
    await _hold(ws, PlatformHold.SUSPENDED)
    # B works normally: reads, writes, its own `/me` and access read.
    await ok(await client.get(SHIPMENTS, headers=other_ws.headers()))
    await customer(client, other_ws)
    me = await ok(await client.get(ME, headers=other_ws.headers()))
    assert me["workspace_hold"] is None
    assert (await ok(await client.get(ACCESS, headers=other_ws.headers())))["hold"] is None
    # B still can't see A's records (RLS unchanged), and A's hold doesn't leak to B.
    problem(await client.get(f"{PARTIES}/{a_party}", headers=other_ws.headers()), 404)
    # A member of A is refused by the hold before anything about B is looked up.
    problem(
        await client.get(f"{PARTIES}/{b_party}", headers=ws.headers()), 403, "workspace_suspended"
    )
    await _release(ws, PlatformHold.SUSPENDED)
    # Released, A's member still gets 404 for B's records.
    problem(await client.get(f"{PARTIES}/{b_party}", headers=ws.headers()), 404)
    await ok(await client.get(f"{PARTIES}/{a_party}", headers=ws.headers()))


async def test_viewer_same_hold_code(client: httpx.AsyncClient, ws: Workspace) -> None:
    viewer = await ws.add_member(Role.VIEWER)
    party = {"legal_name": "Viewer Synthetic GmbH", "roles": ["customer"], "country": "DE"}
    # Without a hold a viewer can't write (permission check).
    problem(await client.post(PARTIES, json=party, headers=viewer), 403)
    await _hold(ws, PlatformHold.DECLINED)
    owner_body = problem(
        await client.post(PARTIES, json=party, headers=ws.headers()), 403, "workspace_declined"
    )
    viewer_body = problem(
        await client.post(PARTIES, json=party, headers=viewer), 403, "workspace_declined"
    )
    assert (owner_body["detail"], owner_body["details"]) == (
        viewer_body["detail"],
        viewer_body["details"],
    )
    await _refused(client, viewer, PlatformHold.DECLINED)
    access = await ok(await client.get(ACCESS, headers=viewer))
    assert access["hold"] == "declined"
    me = await ok(await client.get(ME, headers=viewer))
    assert me["workspace_hold"] == "declined"
    assert me["role"] == "viewer"


@pytest.mark.parametrize("hold", list(PlatformHold))
async def test_my_workspaces_allowed_while_held(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace, hold: PlatformHold
) -> None:
    """#931: a held member still lists their workspaces (the hold screen's switcher)."""
    # AC3: only the held workspace.
    await _hold(ws, hold)
    rows = await ok(await client.get(MY_WORKSPACES, headers=ws.headers()))
    assert [r["tenant_id"] for r in rows] == [str(ws.tenant_id)]
    assert rows[0]["is_current"] is True
    # AC1: also a member of active workspace B.
    me = await ok(await client.get(ME, headers=ws.headers()))
    await ProvisioningService(other_ws.sessions).add_member(
        other_ws.tenant_id,
        email=me["email"],
        full_name="Synthetic Owner",
        role=Role.FINANCE,
        auth_provider="fake",
        auth_subject=ws.owner_subject,
    )
    rows = await ok(await client.get(MY_WORKSPACES, headers=ws.headers()))
    assert {r["tenant_id"] for r in rows} == {str(ws.tenant_id), str(other_ws.tenant_id)}
    assert SECRET_REASON not in str(rows)
    # AC2: every other route stays refused.
    for body in await _refused(client, ws.headers(), hold):
        assert body["status"] == 403
    problem(await client.patch(ME, json={"full_name": "X"}, headers=ws.headers()), 403, CODES[hold])
