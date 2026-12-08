"""`GET /reports/{key}?groups_only=true`: every group's subtotals and no rows (#603)."""

from __future__ import annotations

import httpx
import pytest

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.reports.support import REPORTS, book_data, ok

pytestmark = pytest.mark.asyncio


async def report(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    key: str,
    *,
    groups_only: bool = False,
    status: int = 200,
    **kw: object,
) -> dict:  # type: ignore[type-arg]
    params = {k: str(v) for k, v in kw.items() if v is not None}
    if groups_only:
        params["groups_only"] = "true"
    return await ok(await client.get(f"{REPORTS}/{key}", params=params, headers=headers), status)


async def test_groups_only_returns_every_group_and_no_rows(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    await book_data(client, ws)
    h = ws.headers()
    full = await report(client, h, "order-book", group_by="customer", groups_only=True)
    assert (full["rows"], full["next_cursor"]) == ([], None)
    assert len(full["groups"]) >= 2
    paged: dict[str, dict] = {}  # type: ignore[type-arg]
    cursor = None
    while True:
        page = await report(client, h, "order-book", group_by="customer", limit=1, cursor=cursor)
        for g in page["groups"]:
            paged[g["key"]] = g
        cursor = page["next_cursor"]
        if cursor is None:
            break
        normal_totals = page["totals"]
    assert {g["key"] for g in full["groups"]} == set(paged)
    for g in full["groups"]:
        assert (g["count"], g["values"]) == (paged[g["key"]]["count"], paged[g["key"]]["values"])
    assert full["totals"] == normal_totals
    ignored = await report(
        client, h, "order-book", group_by="customer", groups_only=True, limit=1, cursor="junk"
    )
    assert ignored["groups"] == full["groups"]


async def test_groups_only_needs_a_grouping(client: httpx.AsyncClient, ws: Workspace) -> None:
    h = ws.headers()
    for key in ("order-book", "sales"):
        r = await report(client, h, key, groups_only=True, status=422)
        assert r["details"]["code"] == "group_by_required"


async def test_groups_only_refuses_too_many_groups(
    client: httpx.AsyncClient, ws: Workspace, monkeypatch: pytest.MonkeyPatch
) -> None:
    await book_data(client, ws)
    monkeypatch.setattr("app.services.report_service.REPORT_MAX_GROUPS", 1)
    r = await report(
        client, ws.headers(), "order-book", group_by="customer", groups_only=True, status=422
    )
    assert r["details"]["code"] == "too_many_groups"
    assert r["details"]["max"] == 1


async def test_groups_only_keeps_report_permissions(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    viewer = await ws.add_member(Role.VIEWER)
    r = await client.get(
        f"{REPORTS}/receivables-ageing",
        params={"group_by": "customer", "groups_only": "true"},
        headers=viewer,
    )
    plain = await client.get(
        f"{REPORTS}/receivables-ageing", params={"group_by": "customer"}, headers=viewer
    )
    assert r.status_code == plain.status_code
    missing = await client.get(
        f"{REPORTS}/nope-report", params={"groups_only": "true"}, headers=ws.headers()
    )
    assert missing.status_code == 404
