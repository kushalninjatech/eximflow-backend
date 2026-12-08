"""`GET /reports/{key}?groups_only=true`: every group's subtotals and no rows (#603)."""

from __future__ import annotations

import uuid

import httpx
import pytest

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.platform_access.support import create_role, member_with_role
from tests.integration.reports.support import REPORTS, book_data, ok

pytestmark = pytest.mark.asyncio
AMOUNTS = {"outstanding", "bucket_current", "bucket_1_30", "outstanding_base", "base_rate"}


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
    # A custom role without trade:read can't open any report: 403 with and without groups_only.
    role = await create_role(
        client,
        ws,
        name=f"Tenant only {uuid.uuid4().hex[:6]}",
        permissions=["tenant:read"],
        hidden_fields=[],
    )
    member = await member_with_role(client, ws, role)
    for params in ({"group_by": "customer"}, {"group_by": "customer", "groups_only": "true"}):
        denied = await client.get(f"{REPORTS}/order-book", params=params, headers=member)
        assert denied.status_code == 403, denied.text
    # A viewer opens the ageing report but sees no receivable amounts, also in groups_only.
    viewer = await ws.add_member(Role.VIEWER)
    data = await report(client, viewer, "receivables-ageing", group_by="customer", groups_only=True)
    assert data["amounts_visible"] is False
    assert data["rows"] == []
    assert data["totals"]["values"] == {}
    for g in data["groups"]:
        assert not AMOUNTS & set(g["values"])
    missing = await client.get(
        f"{REPORTS}/nope-report", params={"groups_only": "true"}, headers=ws.headers()
    )
    assert missing.status_code == 404
