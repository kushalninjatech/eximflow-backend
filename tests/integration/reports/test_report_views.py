"""Saved report views and remembered report settings (`page=report:<key>`, ADR 0111): filters
and grouping are checked against the report as the writer sees it; team views must work for
every member, so they can't filter or group by cost or receivable-amount columns."""

from __future__ import annotations

import uuid

import httpx
import pytest

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.reports.support import API, ok

pytestmark = pytest.mark.asyncio
SAVED = f"{API}/saved-views"
PAGE = "report:order-book"


async def test_saved_report_views_are_checked_against_the_catalogue(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    h = ws.headers()
    view = await ok(
        await client.post(
            SAVED,
            json={
                "page": PAGE,
                "name": "Late USD orders",
                "group_by": "customer",
                "filters": {"currency": "USD", "late_only": True},
            },
            headers=h,
        ),
        201,
    )
    assert (view["page"], view["group_by"]) == (PAGE, "customer")
    listed = await ok(await client.get(SAVED, params={"page": PAGE}, headers=h))
    assert [v["id"] for v in listed] == [view["id"]]
    for body in (
        {"page": PAGE, "name": "x", "filters": {"planet": "mars"}},
        {"page": PAGE, "name": "x", "group_by": "planet"},
        {"page": PAGE, "name": "x", "filters": {"currency": "dollars"}},
        {"page": "report:profit-and-loss", "name": "x"},
    ):
        r = await client.post(SAVED, json=body, headers=h)
        assert r.status_code == 422, (body, r.text)
    bad = await client.patch(
        f"{SAVED}/{view['id']}",
        json={"filters": {"late_only": "yes"}},
        headers={**h, "If-Match": f'W/"{view["version"]}"'},
    )
    assert bad.status_code == 422
    good = await ok(
        await client.patch(
            f"{SAVED}/{view['id']}",
            json={"group_by": "currency"},
            headers={**h, "If-Match": f'W/"{view["version"]}"'},
        )
    )
    assert good["group_by"] == "currency"


async def test_cost_groupings_only_in_personal_views_of_roles_that_see_costs(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    h = ws.headers()
    supplier = str(uuid.uuid4())
    mine = await client.post(
        SAVED,
        json={
            "page": PAGE,
            "name": "By supplier",
            "group_by": "supplier",
            "filters": {"supplier_id": supplier},
        },
        headers=h,
    )
    assert mine.status_code == 201, mine.text
    team = await client.post(
        SAVED,
        json={"page": PAGE, "name": "By supplier", "scope": "team", "group_by": "supplier"},
        headers=h,
    )
    assert team.status_code == 422
    team_amounts = await client.post(
        SAVED,
        json={
            "page": "report:receivables-ageing",
            "name": "Biggest first",
            "scope": "team",
            "group_by": "customer",
        },
        headers=h,
    )
    assert team_amounts.status_code == 201
    viewer = await ws.add_member(Role.VIEWER)
    refused = await client.post(
        SAVED, json={"page": PAGE, "name": "x", "group_by": "supplier"}, headers=viewer
    )
    assert refused.status_code == 422


async def test_remembered_report_settings(client: httpx.AsyncClient, ws: Workspace) -> None:
    h = ws.headers()
    url = f"{API}/me/view-preferences/{PAGE}"
    pref = await ok(
        await client.put(
            url, json={"group_by": "ship_month", "filters": {"late_only": True}}, headers=h
        )
    )
    assert (pref["page"], pref["group_by"], pref["source"]) == (PAGE, "ship_month", "user")
    assert (await ok(await client.get(url, headers=h)))["filters"] == {"late_only": True}
    bad = await client.put(url, json={"filters": {"planet": "mars"}}, headers=h)
    assert bad.status_code == 422
    team = await client.put(
        f"{API}/view-preferences/{PAGE}/team", json={"group_by": "supplier"}, headers=h
    )
    assert team.status_code == 422
    # An Indian workspace has the realisation report, so its page can be saved.
    other = await client.post(
        SAVED,
        json={"page": "report:realisation-pending", "name": "x"},
        headers=ws.headers(),
    )
    assert other.status_code == 201


async def test_report_pages_of_reports_the_pack_lacks(
    client: httpx.AsyncClient, other_ws: Workspace
) -> None:
    r = await client.post(
        SAVED,
        json={"page": "report:realisation-pending", "name": "x"},
        headers=other_ws.headers(),
    )
    assert r.status_code == 404
    shipments = await client.post(
        SAVED,
        json={"page": "shipments", "name": "x", "group_by": "phase"},
        headers=other_ws.headers(),
    )
    assert shipments.status_code == 201
