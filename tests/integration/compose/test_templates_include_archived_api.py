"""`GET /document-templates?include_archived=true` against a real database (ADR 0074)."""

from __future__ import annotations

import httpx

from app.core.constants import Role
from tests.integration.compose.support import TEMPLATES, get, post
from tests.integration.conftest import Workspace


async def _body(client: httpx.AsyncClient, ws: Workspace, code: str) -> dict[str, str]:
    """The built-in source for `code` always validates."""
    builtins = await get(client, ws, f"{TEMPLATES}/builtin")
    source = next(b["source"] for b in builtins if b["document_type_code"] == code)
    return {"document_type_code": code, "name": f"Our {code}", "source": source}


async def _two(client: httpx.AsyncClient, ws: Workspace) -> tuple[str, str]:
    """A live VGM and an archived PL template; returns their ids."""
    live = await post(client, ws, TEMPLATES, await _body(client, ws, "VGM"))
    gone = await post(client, ws, TEMPLATES, await _body(client, ws, "PL"))
    r = await client.delete(
        f"{TEMPLATES}/{gone['id']}", headers={**ws.headers(), "If-Match": 'W/"1"'}
    )
    assert r.status_code == 204, r.text
    return str(live["id"]), str(gone["id"])


async def test_ac1_include_archived_lists_live_and_archived(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    live, gone = await _two(client, ws)
    page = await get(client, ws, f"{TEMPLATES}?include_archived=true")
    by_id = {t["id"]: t for t in page["items"]}
    assert set(by_id) == {live, gone}
    assert by_id[live]["archived_at"] is None
    assert by_id[gone]["archived_at"] is not None
    assert by_id[gone]["is_default"] is False


async def test_ac2_default_hides_archived_and_type_filter_combines(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    live, gone = await _two(client, ws)
    for url in (TEMPLATES, f"{TEMPLATES}?include_archived=false"):
        assert {t["id"] for t in (await get(client, ws, url))["items"]} == {live}
    only = await get(client, ws, f"{TEMPLATES}?include_archived=true&type=PL")
    assert {t["id"] for t in only["items"]} == {gone}


async def test_ac4_tenant_isolation_and_permissions(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    live, gone = await _two(client, ws)
    theirs = await get(client, other_ws, f"{TEMPLATES}?include_archived=true")
    assert not {t["id"] for t in theirs["items"]} & {live, gone}
    ops = await ws.add_member(Role.OPERATIONS)
    for query in ("", "?include_archived=true"):
        r = await client.get(f"{TEMPLATES}{query}", headers=ops)
        assert r.status_code == 403
    assert (await client.get(TEMPLATES)).status_code == 401
