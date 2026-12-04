"""GET /exceptions: every exception across the workspace with its shipment ref (BM-197, AIA-07)."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncEngine

from app.core import clock
from app.core.ai_features import AIFeature
from app.core.constants import Role
from app.db.session import tenant_session
from app.models.shipment import Shipment
from tests.ai_switches import turn_off
from tests.integration.conftest import Workspace
from tests.integration.messages.support import system
from tests.integration.platform_access.support import create_role, member_with_role
from tests.integration.test_query_counts import counting
from tests.integration.tracking.api_support import URL, booked_shipment

LIST = "/api/v1/exceptions"


async def _plan(
    client: httpx.AsyncClient, ws: Workspace, kind: str = "eta_slip"
) -> tuple[dict[str, Any], dict[str, Any]]:
    s = await booked_shipment(client, ws)
    r = await client.post(
        f"{URL}/{s['id']}/exceptions/plan", json={"kind": kind}, headers=ws.headers()
    )
    assert r.status_code == 201, r.text
    return s, r.json()


async def test_ac1_list_with_refs(client: httpx.AsyncClient, ws: Workspace) -> None:
    made = [await _plan(client, ws) for _ in range(3)]

    r = await client.get(LIST, headers=ws.headers())
    assert r.status_code == 200, r.text
    body = r.json()
    assert [i["id"] for i in body["items"]] == [p["id"] for _, p in reversed(made)]
    assert [i["shipment_ref"] for i in body["items"]] == [s["ref"] for s, _ in reversed(made)]
    first = body["items"][0]
    assert first["shipment_id"] == made[-1][0]["id"]
    assert first["kind"] == "eta_slip"
    assert first["options"]
    assert first["wording"] == "template"
    assert body["next_cursor"] is None

    page1 = (await client.get(LIST, params={"limit": 2}, headers=ws.headers())).json()
    assert len(page1["items"]) == 2
    assert page1["next_cursor"]
    page2 = (
        await client.get(
            LIST, params={"limit": 2, "cursor": page1["next_cursor"]}, headers=ws.headers()
        )
    ).json()
    assert [i["id"] for i in page1["items"] + page2["items"]] == [i["id"] for i in body["items"]]
    assert page2["next_cursor"] is None


async def test_ac2_filters(client: httpx.AsyncClient, ws: Workspace) -> None:
    (s1, p1), (_s2, p2) = await _plan(client, ws), await _plan(client, ws)
    chosen = await client.post(
        f"{URL}/{s1['id']}/exceptions/{p1['id']}/choose",
        json={"option": p1["options"][0]["key"]},
        headers=ws.headers(),
    )
    assert chosen.status_code == 200, chosen.text

    open_ = (await client.get(LIST, params={"status": "open"}, headers=ws.headers())).json()
    assert [i["id"] for i in open_["items"]] == [p2["id"]]
    resolved = (await client.get(LIST, params={"status": "resolved"}, headers=ws.headers())).json()
    assert [i["id"] for i in resolved["items"]] == [p1["id"]]
    dismissed = (
        await client.get(LIST, params={"status": "dismissed"}, headers=ws.headers())
    ).json()
    assert dismissed["items"] == []
    one = (await client.get(LIST, params={"shipment_id": s1["id"]}, headers=ws.headers())).json()
    assert [i["shipment_ref"] for i in one["items"]] == [s1["ref"]]
    assert (
        await client.get(LIST, params={"status": "bogus"}, headers=ws.headers())
    ).status_code == 422


async def test_ac3_tenant_and_permission(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    _, mine = await _plan(client, ws)
    _, theirs = await _plan(client, other_ws)

    ids = [i["id"] for i in (await client.get(LIST, headers=ws.headers())).json()["items"]]
    assert ids == [mine["id"]]
    other_ids = [
        i["id"] for i in (await client.get(LIST, headers=other_ws.headers())).json()["items"]
    ]
    assert other_ids == [theirs["id"]]

    viewer = await ws.add_member(Role.VIEWER)
    assert (await client.get(LIST, headers=viewer)).status_code == 403  # cost access denied
    role = await create_role(client, ws, {"name": "Settings only", "permissions": ["tenant:read"]})
    nobody = await member_with_role(client, ws, role)
    assert (await client.get(LIST, headers=nobody)).status_code == 403  # no trade:read
    assert (await client.get(LIST)).status_code == 401


async def test_archived_shipment_exceptions_hidden(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    kept, kept_plan = await _plan(client, ws)
    gone, _ = await _plan(client, ws)
    async with tenant_session(system(ws), ws.sessions) as s:
        row = await s.get(Shipment, uuid.UUID(gone["id"]))
        assert row is not None
        row.archived_at = clock.now()

    ids = [i["id"] for i in (await client.get(LIST, headers=ws.headers())).json()["items"]]
    assert ids == [kept_plan["id"]]
    one = await client.get(LIST, params={"shipment_id": gone["id"]}, headers=ws.headers())
    assert one.status_code == 200, one.text
    assert one.json()["items"] == []
    assert kept["id"]


async def test_ac4_query_count(
    client: httpx.AsyncClient, ws: Workspace, api_engine: AsyncEngine
) -> None:
    for _ in range(4):
        await _plan(client, ws)

    async def queries(limit: int) -> int:
        with counting(api_engine) as statements:
            r = await client.get(LIST, params={"limit": limit}, headers=ws.headers())
        assert r.status_code == 200
        assert len(r.json()["items"]) == limit
        return len(statements)

    assert await queries(1) == await queries(4)


async def test_ac5_ai_off_still_lists(client: httpx.AsyncClient, ws: Workspace) -> None:
    _, plan = await _plan(client, ws)
    await turn_off(ws.sessions, ws.tenant_id, AIFeature.LIVE_TRACKING)
    r = await client.get(LIST, headers=ws.headers())
    assert r.status_code == 200, r.text
    assert [i["id"] for i in r.json()["items"]] == [plan["id"]]
