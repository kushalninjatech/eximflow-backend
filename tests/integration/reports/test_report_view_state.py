"""Saved report views keep sort, visible columns and display hints (#603, ADR 0111)."""

from __future__ import annotations

import httpx
import pytest

from app.core.constants import Role
from tests.integration.conftest import Workspace
from tests.integration.reports.support import API, ok

pytestmark = pytest.mark.asyncio
SAVED = f"{API}/saved-views"
PAGE = "report:order-book"
STATE = {
    "filters": {"currency": "USD", "late_only": True},
    "group_by": "customer",
    "sort": "-days_late",
    "columns": ["order_ref", "customer", "days_late"],
    "display": {"show": "both", "chart": {"kind": "hbar", "measure": "balance_value", "top": 10}},
}


def _match(version: int) -> dict[str, str]:
    return {"If-Match": f'W/"{version}"'}


async def test_create_and_read_view_state(client: httpx.AsyncClient, ws: Workspace) -> None:
    h = ws.headers()
    r = await client.post(SAVED, json={"page": PAGE, "name": "State", **STATE}, headers=h)
    view = await ok(r, 201)
    assert r.headers["ETag"]
    for key, value in STATE.items():
        assert view[key] == value
    assert (await ok(await client.get(f"{SAVED}/{view['id']}", headers=h)))["columns"] == STATE[
        "columns"
    ]
    [listed] = await ok_list(client, h)
    assert (listed["sort"], listed["display"]) == (STATE["sort"], STATE["display"])
    plain = await ok(await client.post(SAVED, json={"page": PAGE, "name": "Plain"}, headers=h), 201)
    assert (plain["sort"], plain["columns"], plain["display"]) == (None, None, {})


async def ok_list(client: httpx.AsyncClient, h: dict[str, str]) -> list[dict]:  # type: ignore[type-arg]
    r = await client.get(SAVED, params={"page": PAGE}, headers=h)
    assert r.status_code == 200, r.text
    return list(r.json())


async def test_list_page_accepts_state_without_catalogue_check(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    body = {
        "page": "shipments",
        "name": "Any",
        "group_by": "phase",
        "sort": "whatever",
        "columns": ["nothing", "here"],
        "display": {"x": 1},
    }
    view = await ok(await client.post(SAVED, json=body, headers=ws.headers()), 201)
    assert (view["sort"], view["columns"], view["display"]) == (
        "whatever",
        ["nothing", "here"],
        {"x": 1},
    )


async def test_sort_and_columns_are_checked_against_the_report(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    h = ws.headers()
    r = await client.post(SAVED, json={"page": PAGE, "name": "x", "sort": "planet"}, headers=h)
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "unknown_sort"
    r = await client.post(
        SAVED, json={"page": PAGE, "name": "x", "columns": ["order_ref", "planet"]}, headers=h
    )
    assert r.status_code == 422
    assert r.json()["details"] == {
        "field": "columns",
        "code": "unknown_column",
        "unknown": ["planet"],
    }
    old = {"rf": {"currency": "USD"}, "show": "both"}
    r = await client.post(SAVED, json={"page": PAGE, "name": "x", "filters": old}, headers=h)
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "unknown_filter"
    r = await client.post(SAVED, json={"page": "report:ageing", "name": "x"}, headers=h)
    assert r.status_code == 422


async def test_cost_columns_only_in_personal_views_of_roles_that_see_costs(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    h = ws.headers()
    for field, value, code in (
        ("sort", "unit_cost", "unknown_sort"),
        ("columns", ["order_ref", "supplier"], "unknown_column"),
    ):
        body = {"page": PAGE, "name": "Costs", field: value}
        team = await client.post(SAVED, json={**body, "scope": "team"}, headers=h)
        assert team.status_code == 422, (field, team.text)
        assert team.json()["details"]["code"] == code
        assert (await client.post(SAVED, json=body, headers=h)).status_code == 201
        viewer = await ws.add_member(Role.VIEWER)
        denied = await client.post(SAVED, json=body, headers=viewer)
        assert denied.status_code == 422
        assert denied.json()["details"]["code"] == code
        refused = await client.post(
            SAVED, json={"page": PAGE, "name": "T", "scope": "team", **STATE}, headers=viewer
        )
        assert refused.status_code == 403


async def test_update_sets_and_clears_state(client: httpx.AsyncClient, ws: Workspace) -> None:
    h = ws.headers()
    view = await ok(await client.post(SAVED, json={"page": PAGE, "name": "U"}, headers=h), 201)
    url = f"{SAVED}/{view['id']}"
    upd = await ok(
        await client.patch(
            url,
            json={"sort": "-days_late", "columns": ["order_ref"], "display": {"show": "chart"}},
            headers={**h, **_match(1)},
        )
    )
    assert (upd["sort"], upd["columns"], upd["display"], upd["version"]) == (
        "-days_late",
        ["order_ref"],
        {"show": "chart"},
        2,
    )
    for bad in ({"sort": "planet"}, {"columns": ["planet"]}, {"display": None}):
        r = await client.patch(url, json=bad, headers={**h, **_match(2)})
        assert r.status_code == 422, bad
    stale = await client.patch(url, json={"sort": None}, headers={**h, **_match(1)})
    assert stale.status_code == 412
    cleared = await ok(
        await client.patch(url, json={"sort": None, "columns": None}, headers={**h, **_match(2)})
    )
    assert (cleared["sort"], cleared["columns"], cleared["display"]) == (
        None,
        None,
        {"show": "chart"},
    )


async def test_team_view_state_changes_are_audited(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    h = ws.headers()
    view = await ok(
        await client.post(SAVED, json={"page": PAGE, "name": "T", "scope": "team"}, headers=h),
        201,
    )
    await ok(
        await client.patch(
            f"{SAVED}/{view['id']}",
            json={"sort": "-days_late", "columns": ["order_ref"], "display": {"show": "chart"}},
            headers={**h, **_match(1)},
        )
    )
    audit = (
        await client.get(
            f"{API}/audit",
            params={"subject_type": "saved_view", "subject_id": view["id"]},
            headers=h,
        )
    ).json()["items"]
    assert audit[0]["action"] == "update"
    changes = audit[0]["changes"]
    assert changes["sort"] == {"from": None, "to": "-days_late"}
    assert changes["columns"] == {"from": None, "to": ["order_ref"]}
    assert changes["display"] == {"from": {}, "to": {"show": "chart"}}


async def test_other_workspace_cannot_read_or_change_view_state(
    client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace
) -> None:
    view = await ok(
        await client.post(
            SAVED, json={"page": PAGE, "name": "Mine", **STATE}, headers=ws.headers()
        ),
        201,
    )
    o = other_ws.headers()
    assert (await client.get(f"{SAVED}/{view['id']}", headers=o)).status_code == 404
    patched = await client.patch(
        f"{SAVED}/{view['id']}", json={"sort": None}, headers={**o, **_match(1)}
    )
    assert patched.status_code == 404
    assert await ok_list(client, o) == []
