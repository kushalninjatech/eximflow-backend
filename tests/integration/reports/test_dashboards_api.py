"""Dashboards (ADR 0392) end to end: create, visibility, widget validation against the report
catalogue, the workspace default, widgets hidden for a role, archive and restore, tenant
isolation. All data is synthetic."""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from app.core.constants import ActorType, Role
from app.core.tenancy import TenantContext
from app.db.session import tenant_session
from tests.integration.conftest import Workspace
from tests.integration.reports.support import API, ok

pytestmark = pytest.mark.asyncio

URL = f"{API}/dashboards"
Headers = dict[str, str]


def kpi(**kw: Any) -> dict[str, Any]:
    return {
        "kind": "kpi",
        "title": "Open order value",
        "report_key": "order-book",
        "saved_view_id": None,
        "filters": {},
        "measure": "balance_value_base",
        "group_by": None,
        "chart_kind": None,
        "compare": "previous_period",
        "size": "s",
        **kw,
    }


def overdue(**kw: Any) -> dict[str, Any]:
    return {
        "kind": "chart",
        "title": "Overdue by buyer",
        "report_key": "receivables-ageing",
        "saved_view_id": None,
        "filters": {"overdue_only": True},
        "measure": "outstanding_base",
        "group_by": "customer",
        "chart_kind": "bar",
        "compare": None,
        "size": "l",
        **kw,
    }


def body(name: str = "Monday review", **kw: Any) -> dict[str, Any]:
    return {"name": name, "widgets": [kpi()], **kw}


def etag(version: int) -> str:
    return f'W/"{version}"'


async def make(
    client: httpx.AsyncClient, headers: Headers, name: str = "Monday review", **kw: Any
) -> dict[str, Any]:
    return await ok(await client.post(URL, json=body(name, **kw), headers=headers), 201)


async def archive(client: httpx.AsyncClient, headers: Headers, d: dict[str, Any]) -> None:
    r = await client.delete(f"{URL}/{d['id']}", headers={**headers, "If-Match": etag(d["version"])})
    assert r.status_code == 204, r.text


async def names(client: httpx.AsyncClient, headers: Headers, **params: Any) -> list[str]:
    data = await ok(await client.get(URL, params=params, headers=headers))
    return [d["name"] for d in data["items"]]


async def sql(ws: Workspace, statement: str, **params: Any) -> list[Any]:
    ctx = TenantContext(tenant_id=ws.tenant_id, actor_type=ActorType.SYSTEM)
    async with tenant_session(ctx, ws.sessions) as session:
        return list((await session.execute(text(statement), params)).all())


async def test_ac1_create(client: httpx.AsyncClient, ws: Workspace) -> None:
    sales = ws.headers()
    r = await client.post(
        URL,
        json=body(description="Every Monday", widgets=[kpi(), overdue()]),
        headers={**sales, "Idempotency-Key": "dash-1"},
    )
    made = await ok(r, 201)
    assert r.headers["ETag"] == etag(1)
    assert (made["version"], made["scope"], made["is_default"]) == (1, "user", False)
    assert made["owner_user_id"] is not None
    assert made["archived_at"] is None
    assert made["description"] == "Every Monday"
    ids = [w["id"] for w in made["widgets"]]
    assert len(set(ids)) == 2
    assert all(ids)
    first = made["widgets"][0]
    assert (first["kind"], first["report_key"], first["measure"], first["size"]) == (
        "kpi",
        "order-book",
        "balance_value_base",
        "s",
    )
    assert made["widgets"][1]["filters"] == {"overdue_only": True}
    audit = await sql(
        ws,
        "SELECT action, summary FROM audit_log WHERE subject_type = 'dashboard' AND subject_id = :i",
        i=made["id"],
    )
    assert audit == [("create", "Added dashboard Monday review")]
    events = await sql(
        ws,
        "SELECT type FROM domain_events WHERE subject_type = 'dashboard' AND subject_id = :i",
        i=made["id"],
    )
    assert events == [("dashboard.created",)]
    # Redelivery with the same key returns the same dashboard and writes nothing more.
    again = await client.post(
        URL,
        json=body(description="Every Monday", widgets=[kpi(), overdue()]),
        headers={**sales, "Idempotency-Key": "dash-1"},
    )
    assert (await ok(again, 201))["id"] == made["id"]
    assert len(await names(client, sales)) == 1
    other = await client.post(
        URL, json=body("Other"), headers={**sales, "Idempotency-Key": "dash-1"}
    )
    assert other.status_code == 409


async def test_ac2_visibility(client: httpx.AsyncClient, ws: Workspace) -> None:
    owner = ws.headers()
    sales = await ws.add_member(Role.SALES)
    viewer = await ws.add_member(Role.VIEWER)
    mine = await make(client, owner, "Owner personal")
    theirs = await make(client, sales, "Sales personal")
    team = await make(client, owner, "team board", scope="team")
    assert team["owner_user_id"] is None
    assert team["scope"] == "team"

    assert await names(client, owner) == ["Owner personal", "team board"]
    assert await names(client, sales) == ["Sales personal", "team board"]
    assert await names(client, viewer) == ["team board"]
    assert await names(client, sales, scope="team") == ["team board"]
    assert await names(client, sales, scope="user") == ["Sales personal"]

    # Another member's personal dashboard is a 404 by id, for read and write alike.
    for method in ("GET", "PATCH", "DELETE"):
        r = await client.request(
            method,
            f"{URL}/{theirs['id']}",
            json={"name": "x"} if method == "PATCH" else None,
            headers={**owner, "If-Match": etag(1)},
        )
        assert r.status_code == 404, method
    assert (await client.get(f"{URL}/{mine['id']}", headers=sales)).status_code == 404

    # Archived ones only with include_archived (workspace admins).
    await archive(client, owner, team)
    assert await names(client, owner) == ["Owner personal"]
    assert await names(client, owner, include_archived="true") == ["Owner personal", "team board"]
    assert (
        await client.get(URL, params={"include_archived": "true"}, headers=sales)
    ).status_code == 403
    # GET by id still returns an archived team dashboard.
    assert (await ok(await client.get(f"{URL}/{team['id']}", headers=sales)))["archived_at"]


async def test_ac2_pages_by_name_with_a_cursor(client: httpx.AsyncClient, ws: Workspace) -> None:
    h = ws.headers()
    for name in ("beta", "Alpha", "gamma", "Delta"):
        await make(client, h, name)
    seen: list[str] = []
    cursor: str | None = None
    while True:
        params: dict[str, Any] = {"limit": 3}
        if cursor:
            params["cursor"] = cursor
        data = await ok(await client.get(URL, params=params, headers=h))
        seen += [d["name"] for d in data["items"]]
        cursor = data["next_cursor"]
        if cursor is None:
            break
    assert seen == ["Alpha", "beta", "Delta", "gamma"]
    assert (await client.get(URL, params={"cursor": "nope"}, headers=h)).status_code == 400


async def test_ac3_widget_validation(client: httpx.AsyncClient, ws: Workspace) -> None:
    h = ws.headers()

    async def refused(widgets: list[dict[str, Any]]) -> dict[str, Any]:
        r = await client.post(URL, json=body(widgets=widgets), headers=h)
        assert r.status_code == 422, r.text
        data: dict[str, Any] = r.json()
        return data

    unknown = await refused([kpi(), kpi(report_key="profit-and-loss")])
    assert unknown["details"]["code"] == "unknown_report"
    assert unknown["details"]["widget_index"] == 1

    for widget, reason in (
        (kpi(measure="customer"), "unknown_measure"),
        (kpi(measure="order_status"), "unknown_measure"),
        (kpi(measure="nope"), "unknown_measure"),
        (kpi(measure=None), "kpi_needs_measure"),
        (overdue(group_by="planet"), "unknown_group"),
        (overdue(chart_kind=None), "chart_needs_fields"),
        (overdue(group_by=None), "chart_needs_fields"),
    ):
        bad = await refused([kpi(), widget])
        assert bad["details"]["code"] == "widget_invalid", widget
        assert bad["details"]["widget_index"] == 1
        assert bad["details"]["reason"] == reason

    # The engine's own filter checks answer for the widget's filters.
    for filters, code in (
        ({"planet": "mars"}, "unknown_filter"),
        ({"currency": "x"}, "invalid_filter"),
    ):
        bad = await refused([kpi(filters=filters)])
        assert (bad["details"]["code"], bad["details"]["widget_index"]) == (code, 0)

    # Schema limits: chart kinds, sizes, title length, at most 24 widgets.
    for widget in (kpi(chart_kind="donut"), kpi(size="xl"), kpi(title="x" * 121)):
        assert (await client.post(URL, json=body(widgets=[widget]), headers=h)).status_code == 422
    too_many = await client.post(URL, json=body(widgets=[kpi()] * 25), headers=h)
    assert too_many.status_code == 422
    assert (await client.post(URL, json=body(widgets=[kpi()] * 24), headers=h)).status_code == 201
    assert (await client.post(URL, json=body(name="  "), headers=h)).status_code == 422

    # A saved view must be a view of the widget's own report.
    ageing_view = await ok(
        await client.post(
            f"{API}/saved-views",
            json={"page": "report:receivables-ageing", "name": "Late"},
            headers=h,
        ),
        201,
    )
    order_view = await ok(
        await client.post(
            f"{API}/saved-views", json={"page": "report:order-book", "name": "Open"}, headers=h
        ),
        201,
    )
    mismatch = await refused([kpi(saved_view_id=ageing_view["id"])])
    assert mismatch["details"] == {"code": "saved_view_mismatch", "widget_index": 0}
    assert (await refused([kpi(saved_view_id=str(uuid.uuid4()))]))["details"]["code"] == (
        "saved_view_mismatch"
    )
    good = await make(client, h, widgets=[kpi(saved_view_id=order_view["id"])])
    assert good["widgets"][0]["saved_view_id"] == order_view["id"]

    # The same checks run on update, and a failed update changes nothing.
    r = await client.patch(
        f"{URL}/{good['id']}",
        json={"widgets": [kpi(measure="customer")]},
        headers={**h, "If-Match": etag(good["version"])},
    )
    assert r.status_code == 422
    assert (await ok(await client.get(f"{URL}/{good['id']}", headers=h)))["version"] == 1


async def test_ac3_update_keeps_sent_widget_ids(client: httpx.AsyncClient, ws: Workspace) -> None:
    h = ws.headers()
    made = await make(client, h, widgets=[kpi(), kpi(title="Second")])
    keep = made["widgets"][1]["id"]
    r = await client.patch(
        f"{URL}/{made['id']}",
        json={
            "name": "Renamed",
            "widgets": [{**made["widgets"][1], "size": "l"}, kpi(title="New")],
        },
        headers={**h, "If-Match": etag(1)},
    )
    updated = await ok(r)
    assert r.headers["ETag"] == etag(2)
    assert updated["name"] == "Renamed"
    assert updated["version"] == 2
    assert updated["widgets"][0]["id"] == keep
    assert updated["widgets"][0]["size"] == "l"
    assert updated["widgets"][1]["id"] not in {w["id"] for w in made["widgets"]}
    events = await sql(
        ws,
        "SELECT type FROM domain_events WHERE subject_id = :i ORDER BY created_at, type",
        i=made["id"],
    )
    assert [e[0] for e in events] == ["dashboard.created", "dashboard.updated"]
    stale = await client.patch(
        f"{URL}/{made['id']}", json={"name": "x"}, headers={**h, "If-Match": etag(1)}
    )
    assert stale.status_code == 412
    assert (
        await client.patch(f"{URL}/{made['id']}", json={"name": "x"}, headers=h)
    ).status_code == 428
    assert (
        await client.patch(
            f"{URL}/{made['id']}", json={"name": None}, headers={**h, "If-Match": etag(2)}
        )
    ).status_code == 422


async def test_ac4_default_switch_and_permissions(client: httpx.AsyncClient, ws: Workspace) -> None:
    owner = ws.headers()
    admin = await ws.add_member(Role.ADMIN)
    sales = await ws.add_member(Role.SALES)

    first = await make(client, owner, "First", scope="team", is_default=True)
    assert first["is_default"] is True
    second = await make(client, admin, "Second", scope="team", is_default=True)
    assert second["is_default"] is True
    cleared = await ok(await client.get(f"{URL}/{first['id']}", headers=owner))
    assert (cleared["is_default"], cleared["version"]) == (False, 2)
    third = await make(client, owner, "Third", scope="team")
    switched = await ok(
        await client.patch(
            f"{URL}/{third['id']}",
            json={"is_default": True},
            headers={**owner, "If-Match": etag(1)},
        )
    )
    assert switched["is_default"] is True
    live = await sql(ws, "SELECT name FROM dashboards WHERE is_default AND archived_at IS NULL")
    assert live == [("Third",)]

    # Clearing it is for admins too.
    unset = await ok(
        await client.patch(
            f"{URL}/{third['id']}",
            json={"is_default": False},
            headers={**owner, "If-Match": etag(2)},
        )
    )
    assert unset["is_default"] is False

    # Members without settings:manage.
    denied = await client.post(URL, json=body("Mine", scope="team"), headers=sales)
    assert denied.status_code == 403
    assert denied.json()["details"]["code"] == "team_dashboard_not_allowed"
    denied = await client.post(URL, json=body("Mine", is_default=True), headers=sales)
    assert denied.status_code == 403
    assert denied.json()["details"]["code"] == "default_not_allowed"
    for patch in ({"is_default": True}, {"name": "x"}, {"widgets": []}):
        r = await client.patch(
            f"{URL}/{third['id']}", json=patch, headers={**sales, "If-Match": etag(3)}
        )
        assert r.status_code == 403, patch
        if patch != {"is_default": True}:
            assert r.json()["details"]["code"] == "team_dashboard_not_allowed"
    assert (
        await client.delete(f"{URL}/{third['id']}", headers={**sales, "If-Match": etag(3)})
    ).status_code == 403
    # ... and they manage their own, but a personal dashboard can't be the default.
    own = await make(client, sales, "Sales own")
    r = await client.patch(
        f"{URL}/{own['id']}", json={"is_default": True}, headers={**sales, "If-Match": etag(1)}
    )
    assert r.status_code == 403
    r = await client.post(URL, json=body("Mine", is_default=True), headers=owner)
    assert r.status_code == 422
    assert r.json()["details"]["code"] == "default_needs_team"

    # Archiving the default frees the slot, and restoring never brings the flag back.
    current = await ok(await client.get(f"{URL}/{second['id']}", headers=owner))
    assert current["is_default"] is False  # cleared when Third became the default
    fourth = await make(client, owner, "Fourth", scope="team", is_default=True)
    await archive(client, owner, fourth)
    archived = await ok(await client.get(f"{URL}/{fourth['id']}", headers=owner))
    assert archived["is_default"] is False
    fifth = await make(client, owner, "Fifth", scope="team", is_default=True)
    restored = await ok(
        await client.post(
            f"{URL}/{fourth['id']}/restore",
            headers={**owner, "If-Match": etag(archived["version"])},
        )
    )
    assert restored["is_default"] is False
    assert restored["archived_at"] is None
    live = await sql(ws, "SELECT name FROM dashboards WHERE is_default AND archived_at IS NULL")
    assert live == [("Fifth",)]
    assert fifth["is_default"] is True


async def test_ac5_unavailable_widget(client: httpx.AsyncClient, ws: Workspace) -> None:
    owner = ws.headers()
    viewer = await ws.add_member(Role.VIEWER)
    finance = await ws.add_member(Role.FINANCE)
    team = await make(client, owner, "Receivables", scope="team", widgets=[kpi(), overdue()])
    assert [w["unavailable"] for w in team["widgets"]] == [False, False]

    seen = await ok(await client.get(f"{URL}/{team['id']}", headers=viewer))
    assert [w["unavailable"] for w in seen["widgets"]] == [False, True]
    assert seen["widgets"][1]["report_key"] == "receivables-ageing"  # the layout holds
    listed = await ok(await client.get(URL, headers=viewer))
    assert [w["unavailable"] for w in listed["items"][0]["widgets"]] == [False, True]
    fin = await ok(await client.get(f"{URL}/{team['id']}", headers=finance))
    assert [w["unavailable"] for w in fin["widgets"]] == [False, False]
    # What the viewer was shown can be sent back by an admin unchanged.
    r = await client.patch(
        f"{URL}/{team['id']}",
        json={"widgets": seen["widgets"]},
        headers={**owner, "If-Match": etag(1)},
    )
    assert r.status_code == 200, r.text


async def test_ac6_archive_restore_and_owner_route(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    h = ws.headers()
    made = await make(client, h)
    path = f"{URL}/{made['id']}"
    assert (await client.delete(path, headers=h)).status_code == 428
    assert (await client.delete(path, headers={**h, "If-Match": etag(7)})).status_code == 412
    assert (await client.delete(path, headers={**h, "If-Match": "garbage"})).status_code == 412
    gone = await client.delete(path, headers={**h, "If-Match": etag(1)})
    assert gone.status_code == 204
    assert gone.content == b""

    archived = await ok(await client.get(path, headers=h))
    assert archived["archived_at"] is not None
    assert archived["version"] == 2
    assert await names(client, h) == []
    # An archived dashboard refuses changes (409 before the version is looked at).
    for headers in ({**h, "If-Match": etag(2)}, {**h, "If-Match": etag(1)}):
        r = await client.patch(path, json={"name": "x"}, headers=headers)
        assert r.status_code == 409
        assert r.json()["details"]["code"] == "subject_archived"
        assert (await client.delete(path, headers=headers)).status_code == 409

    restore = f"{path}/restore"
    assert (await client.post(restore, headers=h)).status_code == 428
    assert (await client.post(restore, headers={**h, "If-Match": etag(1)})).status_code == 412
    back = await client.post(restore, headers={**h, "If-Match": etag(2)})
    data = await ok(back)
    assert data["archived_at"] is None
    assert data["version"] == 3
    assert back.headers["ETag"] == etag(3)
    assert await names(client, h) == ["Monday review"]
    again = await client.post(restore, headers={**h, "If-Match": etag(3)})
    assert again.status_code == 409  # not archived

    kinds = await sql(
        ws,
        "SELECT action FROM audit_log WHERE subject_id = :i ORDER BY created_at, action",
        i=made["id"],
    )
    assert sorted(a[0] for a in kinds) == ["archive", "create", "restore"]
    events = await sql(ws, "SELECT type FROM domain_events WHERE subject_id = :i", i=made["id"])
    assert sorted(e[0] for e in events) == [
        "dashboard.archived",
        "dashboard.created",
        "dashboard.restored",
    ]

    # The owner dashboard (HOM-04) still resolves, and is not read as a dashboard id.
    owner = await ok(await client.get(f"{URL}/owner", headers=h))
    assert "order_book" in owner
    assert "id" not in owner
    assert (await client.get(f"{URL}/not-a-uuid", headers=h)).status_code == 422
    assert (await client.get(f"{URL}/{uuid.uuid4()}", headers=h)).status_code == 404


async def test_a_personal_dashboard_belongs_to_one_member(
    client: httpx.AsyncClient, ws: Workspace
) -> None:
    owner, sales = ws.headers(), await ws.add_member(Role.SALES)
    mine = await make(client, sales, "Mine")
    # Not even an admin sees or restores it.
    archived = await client.delete(f"{URL}/{mine['id']}", headers={**sales, "If-Match": etag(1)})
    assert archived.status_code == 204
    r = await client.post(f"{URL}/{mine['id']}/restore", headers={**owner, "If-Match": etag(2)})
    assert r.status_code == 404
    r = await client.post(f"{URL}/{mine['id']}/restore", headers={**sales, "If-Match": etag(2)})
    assert r.status_code == 200


async def test_ac7_isolation(client: httpx.AsyncClient, ws: Workspace, other_ws: Workspace) -> None:
    owner, theirs = ws.headers(), other_ws.headers()
    team = await make(client, owner, "Ours", scope="team", is_default=True)
    personal = await make(client, owner, "Ours alone")
    assert await names(client, theirs) == []
    assert await names(client, theirs, include_archived="true") == []
    for dashboard in (team, personal):
        path = f"{URL}/{dashboard['id']}"
        for r in (
            await client.get(path, headers=theirs),
            await client.patch(path, json={"name": "x"}, headers={**theirs, "If-Match": etag(1)}),
            await client.delete(path, headers={**theirs, "If-Match": etag(1)}),
            await client.post(f"{path}/restore", headers={**theirs, "If-Match": etag(1)}),
        ):
            assert r.status_code == 404, (r.request.method, r.text)
    # Each workspace has its own default.
    mine = await make(client, theirs, "Theirs", scope="team", is_default=True)
    assert mine["is_default"] is True
    assert (await ok(await client.get(f"{URL}/{team['id']}", headers=owner)))["is_default"] is True
    assert (await ok(await client.get(f"{URL}/{team['id']}", headers=owner)))["version"] == 1
