"""Place picker (#895): UN/LOCODE locations and the workspace's own places in one lookup."""

from __future__ import annotations

from typing import Any

import httpx

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.masters.support import with_etag
from tests.integration.platform_access.support import create_role, member_with_role

URL = "/api/v1/places"
LISTS = "/api/v1/master-lists/ports"
CFS = {
    "code": "NHAVA-CFS1",
    "name": "Nhava Sheva CFS One",
    "country_code": "IN",
    "place_kind": "cfs",
    "nearest_port": "INNSA",
}


async def _add(client: httpx.AsyncClient, ws: Workspace, **changes: Any) -> dict[str, Any]:
    r = await client.post(LISTS, json={**CFS, **changes}, headers=ws.headers())
    assert r.status_code == 201, r.text
    body: dict[str, Any] = r.json()
    return body


async def _get(client: httpx.AsyncClient, ws: Workspace, **params: Any) -> list[dict[str, Any]]:
    r = await client.get(URL, params=params, headers=ws.headers())
    assert r.status_code == 200, r.text
    out: list[dict[str, Any]] = r.json()
    return out


async def test_ac1_custom_places_first_then_unlocode(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await _add(client, ws)
    items = await _get(client, ws, q="nhava", country="IN")
    first, second = items[0], items[1]
    assert first["code"] == "NHAVA-CFS1"
    assert first["source"] == "custom"
    assert first["place_kind"] == "cfs"
    assert first["nearest_port"] == "INNSA"
    assert first["functions"] == []
    assert second["code"] == "INNSA"
    assert second["source"] == "unlocode"
    assert second["place_kind"] is None
    assert second["nearest_port"] is None
    assert "seaport" in second["functions"]
    assert [i["source"] for i in items].count("custom") == 1


async def test_ac2_code_prefix_and_country_filter(client: httpx.AsyncClient, ws: Workspace) -> None:
    await _add(client, ws)
    assert "NHAVA-CFS1" in [i["code"] for i in await _get(client, ws, q="nhava-c")]
    assert "INTKD" in [i["code"] for i in await _get(client, ws, q="intkd")]
    codes = [i["code"] for i in await _get(client, ws, q="nhava", country="DE")]
    assert "NHAVA-CFS1" not in codes
    assert "INNSA" not in codes
    spaced = await _get(client, ws, q="  nhava   ", country="in")
    assert spaced[0]["code"] == "NHAVA-CFS1"
    assert await _get(client, ws, q="%") == []


async def test_ac2_limit_and_archived_hidden(client: httpx.AsyncClient, ws: Workspace) -> None:
    entry = await _add(client, ws)
    only = await _get(client, ws, q="nhava", limit=1)
    assert [i["code"] for i in only] == ["NHAVA-CFS1"]
    r = await client.delete(
        f"{LISTS}/{entry['id']}", headers=with_etag(ws.headers(), entry["version"])
    )
    assert r.status_code == 204, r.text
    codes = [i["code"] for i in await _get(client, ws, q="nhava")]
    assert "NHAVA-CFS1" not in codes
    assert "INNSA" in codes


async def test_ac3_other_tenant_never_sees_custom_places(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    await _add(client, ws)
    items = await _get(client, other_ws, q="nhava")
    assert items
    assert {i["source"] for i in items} == {"unlocode"}
    assert "NHAVA-CFS1" not in [i["code"] for i in items]


async def test_ac4_needs_trade_read(client: httpx.AsyncClient, ws: Workspace) -> None:
    assert (await client.get(URL)).status_code == 401
    role = await create_role(
        client, ws, name="No trade", description="No trade access", permissions=["tenant:read"]
    )
    headers = await member_with_role(client, ws, role, base=Role.VIEWER)
    assert (await client.get(URL, headers=headers)).status_code == 403
    assert (await client.get(URL, headers=await ws.add_member(Role.VIEWER))).status_code == 200


async def test_ac5_bad_query_is_422(client: httpx.AsyncClient, ws: Workspace) -> None:
    for params in ({"country": "IND"}, {"limit": 51}, {"limit": 0}, {"q": "x" * 101}):
        r = await client.get(URL, params=params, headers=ws.headers())
        assert r.status_code == 422, (params, r.text)
